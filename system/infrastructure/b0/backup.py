"""Logical database + byte-for-byte file snapshot from one quiescent project."""
import hashlib
import io
import json
import os
from pathlib import Path
import re
import tarfile
import tempfile
import zipfile

from environment import SYSTEM

LIMIT = 128 * 1024 * 1024
ENTRIES = {"manifest.json", "database.pgcustom", "files.tar"}


def digest(data):
    return hashlib.sha256(data).hexdigest()


def file_index(data):
    index = {}
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:") as tar:
        for entry in tar:
            if entry.name in (".", "./") and entry.isdir():
                continue
            name = entry.name.removeprefix("./")
            if not entry.isreg() or not re.fullmatch("[0-9a-f]{64}", name) or name in index:
                raise ValueError("unexpected file archive entry")
            if entry.size > 8 * 1024 * 1024 or digest(tar.extractfile(entry).read()) != name:
                raise ValueError("file contents differ from the stored reference")
            index[name] = entry.size
    return index


def output_path(value):
    path = Path(value).absolute()
    if path.is_symlink() or path.resolve().is_relative_to(SYSTEM.parent):
        raise ValueError("output must be a separate file outside the checkout")
    return path


def backup(project, filename):
    target = output_path(filename)
    live = project.running()
    if "db" not in live:
        raise ValueError("source database must be running")
    writers = [s for s in ("api", "worker") if s in live]
    try:
        if writers:
            project.compose("stop", "--timeout", "8", *writers)
        database = project.exec("db", "pg_dump", "-Fc", "--no-owner", "--no-acl", "-U", "b0", "b0").stdout
        files = project.helper("tar", "-C", "/b0-files", "--exclude=./.pending-*", "--exclude=./.b0-*",
                               "-cf", "-", ".").stdout
        if len(database) + len(files) > LIMIT:
            raise ValueError("snapshot exceeds synthetic laboratory limit")
        manifest = {"format": "b0-snapshot/1", "source": project.ns, "database_sha256": digest(database),
                    "archive_sha256": digest(files), "files": file_index(files)}
        with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as out:
            tmp = Path(out.name)
        try:
            with zipfile.ZipFile(tmp, "w") as archive:
                archive.writestr("manifest.json", json.dumps(manifest, sort_keys=True))
                archive.writestr("database.pgcustom", database)
                archive.writestr("files.tar", files)
            with tmp.open("rb") as saved:
                os.fsync(saved.fileno())
            os.replace(tmp, target)
        finally:
            tmp.unlink(missing_ok=True)
    finally:
        if writers:
            project.up(*writers)
    return manifest


def read_snapshot(filename):
    with zipfile.ZipFile(filename) as archive:
        if sorted(archive.namelist()) != sorted(ENTRIES) or sum(e.file_size for e in archive.infolist()) > LIMIT + 65536:
            raise ValueError("invalid synthetic snapshot structure")
        manifest = json.loads(archive.read("manifest.json"))
        database = archive.read("database.pgcustom")
        files = archive.read("files.tar")
    if (manifest.get("format") != "b0-snapshot/1" or manifest.get("database_sha256") != digest(database)
            or manifest.get("archive_sha256") != digest(files) or manifest.get("files") != file_index(files)):
        raise ValueError("snapshot integrity check failed")
    return database, files


def import_contents(project, snapshot, database="b0", directory="/b0-files"):
    dump, files = snapshot
    project.exec("db", "pg_restore", "--single-transaction", "--exit-on-error", "--no-owner", "--no-privileges",
                 "-U", "b0", "-d", database, data=dump)
    project.helper("tar", "-C", directory, "--no-same-owner", "-xf", "-", data=files)


def restore(project, filename):
    if project.used.exists() or any(project.objects().values()):
        raise ValueError("restore requires a fresh namespace")
    snapshot = read_snapshot(filename)
    # locked() serializes competing restore/init/reset calls in this checkout.
    project.used.touch(exist_ok=False)
    try:
        project.database_up()
        import_contents(project, snapshot)
    except BaseException:
        project.reset()
        project.used.unlink()
        raise
