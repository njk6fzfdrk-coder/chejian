#!/usr/bin/env python3
"""Public B0 lab commands. Run from system/ inside the approved runner."""
import argparse
import json
from pathlib import Path
import platform
import re
import subprocess
import sys
import time

from backup import backup, output_path, restore
from environment import HERE, SYSTEM, Project


def prepare():
    project = Project("b0prepare")
    start = time.monotonic()
    config = json.loads(project.compose("config", "--format", "json").stdout)
    db_image = config["services"]["db"]["image"]
    if not re.search(r"@sha256:[0-9a-f]{64}$", db_image):
        raise ValueError("database image must be pinned")
    project.docker("pull", db_image, timeout=600)
    print("postgres pull rc=0", db_image, flush=True)
    project.docker("build", "--tag", project.image, "--file", str(HERE / "Dockerfile"), ".", timeout=2250)
    print("docker build rc=0", project.image, round(time.monotonic() - start, 2), "seconds")
    print(platform.platform(), platform.machine())
    print(project.docker("version", "--format", "{{.Server.Version}}").stdout.decode().strip(),
          project.compose("version", "--short").stdout.decode().strip())
    for image in (db_image, project.image):
        print(project.docker("image", "inspect", "--format", "{{.Id}} {{.Size}}", image).stdout.decode().strip())


def discover(directory):
    root = Path(directory).resolve()
    allowed = (SYSTEM / "tests/b0/extensions").resolve()
    if root != allowed and allowed not in root.parents:
        raise ValueError("expected the extension fixture directory")
    entries = []
    for child in sorted(root.iterdir()):
        if not child.is_dir() or child.is_symlink():
            continue
        try:
            manifest = child / "extension.json"
            if manifest.is_symlink() or manifest.stat().st_size > 16384:
                raise ValueError("invalid manifest")
            value = json.loads(manifest.read_bytes())["id"]
            if not isinstance(value, str) or not re.fullmatch("[a-z][a-z0-9-]{0,63}", value) or value != child.name:
                raise ValueError("ID must match directory")
            entries.append({"id": value, "valid": True})
        except (OSError, KeyError, ValueError, TypeError) as exc:
            entries.append({"id": child.name, "valid": False, "error": str(exc)})
    return {"extensions": entries}


def main(argv):
    parser = argparse.ArgumentParser(description=__doc__)
    subs = parser.add_subparsers(dest="op", required=True)
    args_by_op = {
        "prepare": [], "init": ["ns"], "up": ["ns"], "down": ["ns"], "reset": ["ns"],
        "backup": ["ns", "file"], "restore": ["file", "ns"], "test": ["ns"],
        "file_put": ["ns", "file"], "file_get": ["ns", "ref", "out"], "record_put": ["ns", "file"],
        "record_get": ["ns", "id"], "job_submit": ["ns", "kind", "key", "params"], "job_get": ["ns", "id"],
        "ext_discover": ["dir"], "preview": ["ns", "out"]
    }
    for name, fields in args_by_op.items():
        sub = subs.add_parser(name)
        for field in fields:
            sub.add_argument(field)
    a = parser.parse_args(argv)
    if a.op == "prepare":
        return prepare()
    if a.op == "ext_discover":
        print(json.dumps(discover(a.dir)))
        return
    project = Project(a.ns)
    if a.op in ("init", "up", "down", "reset", "backup", "restore"):
        with project.locked():
            if a.op == "backup":
                backup(project, a.file)
            elif a.op == "restore":
                restore(project, a.file)
            else:
                getattr(project, a.op)()
        return
    if a.op == "test":
        subprocess.run([sys.executable, str(SYSTEM / "tests/b0/selftest.py"), a.ns], check=True)
    elif a.op == "preview":
        output_path(a.out).write_bytes(page_snapshot(project))
    elif a.op == "file_put":
        print(json.dumps(project.post("files", Path(a.file).read_bytes())))
    elif a.op == "file_get":
        output_path(a.out).write_bytes(project.get("files", a.ref))
    elif a.op == "record_put":
        print(json.dumps(project.post("records", Path(a.file).read_bytes())))
    elif a.op == "record_get":
        sys.stdout.buffer.write(project.get("records", a.id))
    elif a.op == "job_submit":
        payload = json.loads(Path(a.params).read_bytes())
        payload.update(kind=a.kind, key=a.key)
        print(json.dumps(project.post("jobs", json.dumps(payload).encode())))
    elif a.op == "job_get":
        sys.stdout.buffer.write(project.get("jobs", a.id))


def page_snapshot(project):
    html = project.http("GET", "/").stdout
    main = re.search(rb"<main(?: [^>]*)?>.*?</main>", html, re.S)
    if not main:
        raise ValueError("status page missing")
    return (b'<!doctype html><html lang="zh"><meta charset="utf-8"><meta name="viewport" '
            b'content="width=device-width, initial-scale=1"><meta http-equiv="Content-Security-Policy" '
            b'content="default-src \'none\'; style-src \'unsafe-inline\'"><title>B0 status</title>'
            + main.group(0) + b"</html>")


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
        sys.exit(str(exc))
