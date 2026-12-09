"""Developer regression. Only operates on the caller's synthetic Compose project."""
import base64
import gzip
import hashlib
import json
from pathlib import Path
import secrets
import shutil
import subprocess
import sys
import tempfile
import time

SYSTEM = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(SYSTEM / "infrastructure/b0"))
from environment import Project, run, wait_for
from b0 import page_snapshot
from backup import digest, restore
from network_controls import verify_networks
from restore_target import RestoreTarget

TESTS = SYSTEM / "tests/b0"
CLI = SYSTEM / "infrastructure/b0/b0.py"
CONTROL = b"B0 synthetic file control\n"


def require(check, message):
    if not check:
        raise RuntimeError(message)


def note(test, **data):
    print(json.dumps({"test": test, **data}, ensure_ascii=False), flush=True)


def smoke(project, expected):
    require("db" in project.running(), "database is stopped")
    project.healthy()
    control = project.post("files", CONTROL)
    require(control["sha256"] == expected["file_sha256"], "known-byte checksum mismatch")


def hook(op, *args, check=True):
    return run([sys.executable, str(CLI), op, *map(str, args)], check=check, timeout=180)


def test_storage(p, work, prefix):
    # Distinct per run; the known-byte mutation control above is separate.
    data = b"".join(hashlib.sha256(f"{prefix}.{n}".encode()).digest() for n in range(32768))
    body = work / "bytes"
    body.write_bytes(data)
    file = json.loads(hook("file_put", p.ns, body).stdout)
    require(file["sha256"] == digest(data), "uploaded hash differs")
    record = {"b0_probe": prefix, "file_ref": file["ref"]}
    source = work / "record.json"
    source.write_text(json.dumps(record))
    rid = json.loads(hook("record_put", p.ns, source).stdout)["id"]

    def check_readback():
        result = json.loads(hook("record_get", p.ns, rid).stdout)
        require(result == record, "record mismatch")
        target = work / "returned"
        hook("file_get", p.ns, file["ref"], target)
        require(target.read_bytes() == data, "file changed")
        require(p.sql("SELECT count(*) FROM b0.records WHERE id='" + rid + "'") == "1", "record missing in SQL")

    check_readback()
    p.compose("stop", "--timeout", "5", "api")
    denied = hook("record_put", p.ns, source, check=False)
    require(denied.returncode != 0, "record writes must go through the API")
    p.up("api")
    p.healthy()
    hook("down", p.ns)
    hook("up", p.ns)
    p.healthy()
    check_readback()
    p.compose("kill", "api", "worker", "db")
    hook("up", p.ns)
    p.healthy()
    check_readback()
    note("persistence", normal_restart=0, hard_kill_restart=0, real_bytes=len(data),
         sha256=file["sha256"], direct_sql_rows=1, api_stopped_rc=denied.returncode)

    archive = work / "snapshot.zip"
    hook("backup", p.ns, archive)
    p.healthy()
    before = p.objects()
    refused = hook("restore", archive, p.ns, check=False)
    require(refused.returncode != 0 and p.objects() == before, "occupied restore target was touched")
    for invalid in ["main", "b0", "B0ABCDE", "b0x/../a", ""]:
        require(hook("reset", invalid, check=False).returncode != 0, "unsafe target accepted")
    require(p.objects() == before, "invalid reset changed project objects")

    # The caller owns exactly one Compose project. Use a second internal network,
    # new physical volumes and new service processes, all labelled with that owner.
    target = RestoreTarget(p, work)
    try:
        restore(target, archive)
        target.start_readers()
        saved = json.loads(target.get("records", rid))
        require(saved == record, "record mismatch through restored API")
        actual = digest(target.get("files", file["ref"]))
        require(actual == file["sha256"], "file mismatch through restored API")
        require(target.sql("SELECT count(*) FROM b0.records WHERE id='" + rid + "'") == "1",
                "restored record missing in fresh database")
        only_new = target.post("records", json.dumps({"fresh_target_only": prefix}).encode())["id"]
        require(p.sql("SELECT count(*) FROM b0.records WHERE id='" + only_new + "'") == "0",
                "write in restored target reached source")
        note("restore", archive_sha256=digest(archive.read_bytes()), archive_bytes=archive.stat().st_size,
             target_namespace=target.ns, fresh_named_volumes=2, restored_bytes_sha256=actual,
             target_only_record_absent_from_source=True, occupied_target_rc=refused.returncode,
             invalid_reset_rejections=5)
    finally:
        target.reset()
    require(p.objects() == before, "rehearsal changed source objects")
    check_readback()


def test_jobs(p, work, prefix):
    nonce = secrets.token_hex(16)
    def submit(kind, key, seconds=0, check=True):
        f = work / "params.json"
        f.write_text(json.dumps({"nonce": nonce, "sleep_s": seconds}))
        r = hook("job_submit", p.ns, kind, key, f, check=check)
        return json.loads(r.stdout)["job_id"] if check else r.returncode

    def state(job):
        return json.loads(p.get("jobs", job))

    def until(job, target, limit=110):
        def observe():
            s = state(job)
            if s["state"] in ("failed", "cancelled") and target != s["state"]:
                raise AssertionError(f"unexpected terminal state {s}")
            return s if s["state"] == target else None
        return wait_for(observe, limit, "job did not reach " + target)

    def effects(key):
        return int(p.sql("SELECT count(*) FROM b0.side_effects WHERE key='" + key + "'"))

    def value(key):
        return digest((nonce + ":" + key).encode())

    key = prefix + "-echo"
    p.compose("stop", "--timeout", "6", "worker")
    job = submit("echo", key)
    require(state(job)["state"] == "pending" and effects(key) == 0, "job should remain pending")
    wait_for(lambda: not p.health()["worker"]["ok"], 30, "stale heartbeat reported healthy")
    require(b'data-b0-worker-state="down"' in page_snapshot(p), "page missed worker stop")
    require(state(job)["state"] == "pending" and effects(key) == 0, "pending work changed while worker was down")
    p.compose("stop", "--timeout", "5", "api")
    denied = submit("echo", prefix + "-unavailable", check=False)
    require(denied != 0, "job submission worked without API")
    p.compose("start", "worker")
    wait_for(lambda: effects(key) == 1, 55, "worker did not run independently")
    p.compose("start", "api")
    p.healthy()
    result = until(job, "completed")
    require(result["attempts"] == 1 and result["output"]["value"] == value(key), "bad echo result")
    note("worker_without_api", attempts=1, effect_rows=1, api_stopped_submit_rc=denied)

    for kind in ["sleep", "effect_then_sleep"]:
        k = prefix + "-" + kind
        job = submit(kind, k, 60)
        until(job, "active", 30)
        if kind == "effect_then_sleep":
            wait_for(lambda: effects(k) == 1, 15, "effect did not commit before interruption")
        p.compose("kill", "worker")
        time.sleep(5)
        require(state(job)["state"] != "completed", "interrupted job reported complete")
        p.compose("start", "worker")
        result = until(job, "completed")
        rows = effects(k)
        require(result["attempts"] == 2 and result["output"]["value"] == value(k), "wrong redelivery")
        require(rows == (2 if kind == "effect_then_sleep" else 1), "wrong redelivered effects")
        note(kind + "_interrupted", sleep_s=60, attempts=result["attempts"], effect_rows=rows, output=result["output"])

    failed_key = prefix + "-fail"
    failed = submit("fail", failed_key)
    result = until(failed, "failed")
    require(result["attempts"] == 3 and result["error"] == "B0-synthetic-failure" and effects(failed_key) == 3,
            "failure/retry result differs: " + str(result))
    k = prefix + "-same"
    first, second = submit("echo", k), submit("echo", k)
    until(first, "completed")
    until(second, "completed")
    require(first != second and effects(k) == 2, "same-key submissions should be separate")
    note("failure_and_duplicate_submission", failed_attempts=result["attempts"], failure_effects=3,
         error=result["error"], distinct_jobs=2, same_key_effects=2)
    page = page_snapshot(p)
    for jobkey, status in ((key, "completed"), (failed_key, "failed")):
        require(f'data-b0-job-key="{jobkey}" data-b0-job-state="{status}"'.encode() in page, "page state mismatch")
    require(b'data-b0-worker-state="up"' in page, "page missed worker recovery")
    note("status_page", bytes=len(page), sha256=digest(page), html_gzip_b64=base64.b64encode(gzip.compress(page)).decode())


def test_extensions(p):
    root = TESTS / "extensions"
    sample = root / "sample-synthetic"
    def entries():
        return {r["id"]: r for r in json.loads(hook("ext_discover", root).stdout)["extensions"]}

    # The public case supplies an ASCII hex ID. tempfile's suffix alphabet
    # also contains "_" and is therefore only suitable for a negative case.
    identity = "devext" + secrets.token_hex(5)
    copy = root / identity
    copy.mkdir(mode=0o700)
    try:
        shutil.copytree(sample, copy, dirs_exist_ok=True)
        (copy / "extension.json").write_text(json.dumps({"id": identity}))
        (copy / "sample.mjs").write_text("throw new Error('metadata only')\n")
        observed = entries()
        require(observed[identity]["valid"] and observed[sample.name]["valid"],
                f"valid extension missing: {observed.get(identity)}")
        with tempfile.TemporaryDirectory(dir=root, prefix="devext_") as invalid:
            invalid_dir = Path(invalid)
            (invalid_dir / "extension.json").write_text(json.dumps({"id": invalid_dir.name}))
            require(not entries()[invalid_dir.name]["valid"], "invalid ID alphabet accepted")
        (copy / "extension.json").write_text("{}")
        require(not entries()[identity]["valid"], "extension without ID accepted")
    finally:
        shutil.rmtree(copy)
    require(identity not in entries(), "removed extension still listed")
    lock = json.loads(p.exec("worker", "node", "tests/b0/extension-lock.mjs").stdout)
    migration = (sample / "migrations/001.sql").read_text()
    probe = "BEGIN;\n" + migration + "\nINSERT INTO b0_ext_sample.probe VALUES ('sample'); SELECT value FROM b0_ext_sample.probe; ROLLBACK;"
    require(p.sql(probe) == "sample" and p.sql("SELECT to_regnamespace('b0_ext_sample') IS NULL") == "t",
            "isolated extension migration failed")
    note("extension", discovered_id=identity, discovery="valid hex ID, reject underscore, reject missing ID, remove", migration_rc=0, rollback_verified=True, **lock)


def inspect_project(p):
    ids = p.compose("ps", "-q").stdout.decode().split()
    require(len(ids) == 3, "expected three services")
    manifest = json.loads((SYSTEM / "infrastructure/b0/exam-hooks.json").read_bytes())
    allowed = set(manifest["synthetic_env"])
    rows = []
    for c in json.loads(p.docker("inspect", *ids).stdout):
        host = c["HostConfig"]
        nets = list(c["NetworkSettings"]["Networks"])
        require(not host["Privileged"] and not host["CapAdd"] and host["PidMode"] != "host" and
                host["IpcMode"] != "host" and host["NetworkMode"] != "host" and not host["PortBindings"],
                "unexpected privilege or published port")
        require(nets and all(json.loads(p.docker("network", "inspect", n).stdout)[0]["Internal"] for n in nets),
                "service joined a network with external egress")
        mounts = c["Mounts"]
        require(all(m["Type"] == "volume" and m["Name"].startswith(p.name + "_") for m in mounts), "unscoped mount")
        names = {v.split("=", 1)[0] for v in c["Config"]["Env"]}
        image_env = json.loads(p.docker("image","inspect",c["Image"]).stdout)[0]["Config"].get("Env") or []
        require(names <= allowed | {v.split("=", 1)[0] for v in image_env}, "unexpected environment name")
        rows.append({"service":c["Config"]["Labels"]["com.docker.compose.service"], "networks":nets,
                     "mounts":[m["Name"] for m in mounts], "env_names":sorted(names)})
    stats = p.docker("stats", "--no-stream", "--format", "{{.Name}} {{.CPUPerc}} {{.MemUsage}}", *ids).stdout.decode().splitlines()
    versions = p.exec("worker", "node", "-p", "JSON.stringify({node:process.version,...Object.fromEntries(['next','pg','pg-boss'].map(n=>[n,JSON.parse(require('fs').readFileSync('node_modules/'+n+'/package.json')).version]))})").stdout.decode().strip()
    note("runtime", services=rows, stats=stats, versions=json.loads(versions), postgres=p.sql("SHOW server_version"))


def main():
    p = Project(sys.argv[1])
    expected = json.loads((TESTS / "expectations.json").read_bytes())
    if len(sys.argv) > 2 and sys.argv[2] == "smoke":
        control = json.loads(Path(sys.argv[3]).read_bytes()) if len(sys.argv) > 3 else expected
        smoke(p, control)
        return
    smoke(p, expected)
    started = time.monotonic()
    event_start = str(int(time.time()))
    images_before = set(p.docker("image", "ls", "--no-trunc", "-q").stdout.splitlines())
    first_seen = p.health()["worker"]["last_seen"]
    time.sleep(15)
    second_seen = p.health()["worker"]["last_seen"]
    require(second_seen > first_seen, "worker heartbeat did not advance")
    note("heartbeat", first_seen=first_seen, second_seen=second_seen, interval_seconds=15)
    inspect_project(p)
    note("network_controls", **verify_networks(p))
    with tempfile.TemporaryDirectory(prefix="b0-dev-") as wd:
        prefix = "dev-" + secrets.token_hex(6)
        test_storage(p, Path(wd), prefix)
        test_jobs(p, Path(wd), prefix)
        test_extensions(p)
        altered = Path(wd) / "altered-expectation.json"
        altered.write_text(json.dumps(dict(expected, file_sha256=expected["file_sha256"] + "-changed")))
        mutation = run([sys.executable, str(Path(__file__).resolve()), p.ns, "smoke", str(altered)], check=False)
        require(mutation.returncode != 0 and b"known-byte checksum mismatch" in mutation.stderr,
                "changed expectation did not produce the expected test failure")
    p.compose("stop", "--timeout", "6", "db")
    try:
        negative = run([sys.executable, str(Path(__file__).resolve()), p.ns, "smoke"], check=False)
        require(negative.returncode != 0, "test passed with database stopped")
    finally:
        p.compose("start", "db")
    smoke(p, expected)
    images_after = set(p.docker("image", "ls", "--no-trunc", "-q").stdout.splitlines())
    pulls = p.docker("events", "--since", event_start, "--until", str(int(time.time()) + 1),
                     "--filter", "type=image", "--filter", "event=pull", "--format", "{{.Action}}").stdout.splitlines()
    require(not pulls and images_after == images_before, "image inventory changed during offline tests")
    note("offline_image_observation", pull_events=len(pulls), image_inventory_unchanged=True)
    note("regression", mutated_expectation_rc=mutation.returncode, db_stopped_rc=negative.returncode,
         restored_expected_and_db_rc=0, seconds=round(time.monotonic()-started, 2))


if __name__ == "__main__":
    main()
