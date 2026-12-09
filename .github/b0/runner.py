"""B0 cloud execution adapter (not product code or independent exam).

The cc runtime script is separately registered before use. It accepts
--repo, --exam-root, --phase (E1/E2), --evidence-dir and --hook-driver;
it imports HookSession from this file for all delivery hooks, executes the
unchanged registered exam and records its own verdict.json. No script yet:
acceptance fails closed. This adapter cannot certify independent authorship.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import shlex
import subprocess
import tempfile
import time

EXAM = "93003ac025e2f51bb60d661ccf3d451969570a94"
MANIFEST = "459900e05e3f983957752728cf5ebabd6e1dd7b568ca5526e1c325bcc4f12047"
TASK = "8109244b72f7b6a34a813feeac2957dc5a1ab463"
ORIGINAL_MAIN = "66f29467afef39013b39c40ab66dbb7e2a02c39d"
CHECKER = ".github/workflows/check_integrity.py"
WORKFLOW = ".github/workflows/b0-cloud-runner.yml"
DRIVER = ".github/b0/runner.py"
EXAM_RUNNER = "verification/runners/B0-001/b0_static_check.py"
RUNTIME_RUNNER = "verification/runners/B0-001/b0_runtime_check.py"
EXAM_MANIFEST = "verification/cases/B0-001/MANIFEST.sha256"
EXAM_FILES = {
    "verification/cases/B0-001/B0-001_独立考题_v1.0.md",
    "verification/fixtures/B0-001/exam-hooks.example.json",
    "verification/fixtures/B0-001/ext-canary.template.js",
    "verification/fixtures/B0-001/record.template.json", EXAM_RUNNER,
}
TIMEOUT = {"prepare": 2400, "init": 300, "up": 300, "down": 180,
           "reset": 600, "backup": 600, "restore": 600, "test": 1200}
HEX40 = re.compile(r"[0-9a-f]{40}")
HEX64 = re.compile(r"[0-9a-f]{64}")
SAFE_PATH = "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


def sha(path):
    require(path.is_file() and not path.is_symlink(), "missing/non-regular file")
    return hashlib.sha256(path.read_bytes()).hexdigest()


def git(repo, *args):
    return subprocess.check_output(["git", "-C", str(repo), *args],
                                   text=True, timeout=60).strip()


def git_bytes(repo, ref, path):
    return subprocess.check_output(["git", "-C", str(repo), "show", f"{ref}:{path}"], timeout=60)


def event_log(path, data):
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(data, ensure_ascii=False) + "\n")


def call(argv, *, cwd=None, env=None, timeout=60, log=None, check=True):
    start = time.time()
    r = subprocess.run(argv, cwd=cwd, env=env, timeout=timeout,
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                       errors="replace")
    if log:
        # Synthetic-only output; bound stored logs. Full required evidence is
        # cc's responsibility. A truncated log is an explicit limitation.
        event_log(log, {"argv": argv, "rc": r.returncode, "seconds": round(time.time()-start, 3),
                        "stdout": r.stdout[:65536], "stderr": r.stderr[:65536],
                        "truncated": len(r.stdout) > 65536 or len(r.stderr) > 65536})
    if check:
        require(r.returncode == 0, f"command failed ({r.returncode}): {argv[0]}")
    return r


def clean_environment():
    home = Path(tempfile.mkdtemp(prefix="b0-clean-"))
    config = home / "docker-config"
    config.mkdir(mode=0o700)
    # Only known runner binary directories, not workspace or inherited HOME.
    path = [p for p in os.environ.get("PATH", "").split(":")
            if p.startswith("/opt/hostedtoolcache/") and Path(p).is_dir()]
    return {"PATH": ":".join([SAFE_PATH, *path]), "HOME": str(home),
            "LANG": "C.UTF-8", "DOCKER_CONFIG": str(config),
            "B0_CANARY_" + secrets.token_hex(8).upper(): secrets.token_hex(16)}


def prepare_command(argv):
    # Dependency preparation may use the network, but not setuid elevation.
    require(os.getuid() != 0, "runner user must not be root")
    return ["setpriv", "--no-new-privs", "--", *argv]


def offline_command(argv, env):
    # unshare needs host privilege; drop back to the original runner user
    # and block new privileges BEFORE executing any delivery command.
    # The wrapper, not the delivery command, uses sudo.
    # The Docker daemon is outside this netns: container internal networks,
    # independent network/daemon-event observations and T5 are still required.
    require(os.getuid() != 0, "runner user must not be root")
    return ["sudo", "-n", "unshare", "--net", "--", "/bin/bash", "-ceu",
            'ip link set lo up; exec setpriv --reuid "$1" --regid "$2" --init-groups --no-new-privs -- "${@:3}"',
            "b0-netns", str(os.getuid()), str(os.getgid()), "/usr/bin/env", "-i",
            *[f"{k}={v}" for k, v in env.items()], *argv]


class HookSession:
    """Shared transport only; cc controls test inputs and pass/fail criteria."""
    def __init__(self, repo, evidence):
        self.repo = Path(repo).resolve()
        self.evidence = Path(evidence).resolve()
        self.evidence.mkdir(parents=True, exist_ok=True)
        self.environment = clean_environment()
        self.hooks = json.loads((self.repo / "system/infrastructure/b0/exam-hooks.json").read_text())
        self.workdir = (self.repo / self.hooks["workdir"]).resolve()
        system = self.repo / "system"
        require(self.workdir == system or system in self.workdir.parents, "hook workdir escapes system")
        self.prepared = False

    def call(self, name, *, check=True, **values):
        require(name == "prepare" or self.prepared, "prepare must finish first")
        if "ns" in values:
            require(re.fullmatch(r"b0[a-z0-9]{4,16}", values["ns"]) is not None, "invalid namespace")
        cmd = [re.sub(r"\{([a-z_]+)\}", lambda m: str(values[m.group(1)]), arg)
               for arg in self.hooks["commands"][name]]
        require(bool(cmd), "empty hook")
        env = self.environment
        if name != "prepare":
            cmd = offline_command(cmd, env)
            # Do not log the wrapper's environment assignments (incl. canary).
            actual = call(cmd, cwd=self.workdir, env={"PATH": SAFE_PATH, "LANG": "C.UTF-8"},
                          timeout=TIMEOUT.get(name, 60), check=False)
            event_log(self.evidence / "hooks.jsonl", {"hook": name, "values": values,
                "rc": actual.returncode, "stdout": actual.stdout[:65536], "stderr": actual.stderr[:65536],
                "truncated": len(actual.stdout) > 65536 or len(actual.stderr) > 65536})
            if check:
                require(actual.returncode == 0, f"{name} failed")
            return actual
        actual = call(prepare_command(cmd), cwd=self.workdir, env=env, timeout=TIMEOUT[name],
                      log=self.evidence / "hooks.jsonl", check=check)
        self.prepared = actual.returncode == 0
        return actual


def probe(evidence):
    evidence.mkdir(parents=True, exist_ok=True)
    log = evidence / "probe.jsonl"
    def run(*argv, check=True, timeout=45):
        return call(list(argv), log=log, check=check, timeout=timeout)
    run("uname", "-m")
    run("docker", "version")
    run("docker", "compose", "version")
    # Exercise the exact prepare and offline wrappers in a clean environment.
    # The negative control must run inside a working wrapper, not merely fail
    # because the wrapper itself failed to start.
    env = clean_environment()
    privilege_test = ('grep -Eq "^NoNewPrivs:[[:space:]]+1$" /proc/self/status; '
                      'command -v sudo >/dev/null; '
                      'if sudo -n true; then exit 22; fi; echo expected-sudo-denial; '
                      'docker version; docker compose version; docker buildx version')
    r = call(prepare_command(["/bin/sh", "-ceu", privilege_test]), env=env, timeout=45)
    event_log(log, {"test": "prepare-no-new-privileges-and-clean-docker-tools", "rc": r.returncode,
                    "stdout": r.stdout, "stderr": r.stderr})
    cmd = offline_command(["/bin/sh", "-ceu",
                           'test -z "$(ip route show default)"; ' + privilege_test], env)
    r = call(cmd, env={"PATH": SAFE_PATH}, timeout=45)
    event_log(log, {"test": "unshare-no-default-route-no-new-privileges-and-clean-docker-tools", "rc": r.returncode,
                    "stdout": r.stdout, "stderr": r.stderr})
    # Public probe image only. Resolve one tag to its digest before use.
    run("docker", "pull", "busybox:1.37.0", timeout=120)
    img = run("docker", "image", "inspect", "busybox:1.37.0", "--format", "{{index .RepoDigests 0}}").stdout.strip()
    require(re.search(r"@sha256:[0-9a-f]{64}$", img), "probe image digest unavailable")
    suffix = secrets.token_hex(5)
    outer, inner, target = (f"b0probe-{s}-{suffix}" for s in ("outer", "inner", "target"))
    try:
        run("docker", "network", "create", outer)
        run("docker", "network", "create", "--internal", inner)
        require(run("docker", "network", "inspect", inner, "--format", "{{.Internal}}").stdout.strip() == "true",
                "internal flag missing")
        nonce = secrets.token_hex(16)
        run("docker", "run", "-d", "--name", target, "--network", outer, img,
            "sh", "-ceu", 'mkdir -p /www; printf %s "$1" > /www/index.html; exec httpd -f -p 8080 -h /www', "probe", nonce)
        ip = run("docker", "inspect", target, "--format", "{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}").stdout.strip()
        require(bool(ip), "no synthetic target address")
        # A positive response is required; a failure alone proves nothing.
        pos = run("docker", "run", "--rm", "--network", outer, img,
                  "wget", "-q", "-T", "5", "-O", "-", f"http://{target}:8080/")
        require(pos.stdout == nonce, "positive control failed")
        for addr in (ip, target):
            # Failure of docker itself is not accepted as a negative control.
            run("docker", "run", "--rm", "--network", inner, img, "sh", "-ceu",
                'if wget -q -T 3 -O /dev/null "$1"; then exit 21; fi; echo expected-denial',
                "probe", f"http://{addr}:8080/")
        # DNS positive/negative pair using a reserved example domain, never
        # a business endpoint. A missing applet cannot pass the negative test.
        run("docker", "run", "--rm", "--network", outer, img,
            "timeout", "15", "nslookup", "example.com", timeout=25)
        run("docker", "run", "--rm", "--network", inner, img, "sh", "-ceu",
            'command -v nslookup >/dev/null; command -v timeout >/dev/null; '
            'if timeout 15 nslookup example.com; then exit 23; fi; echo expected-dns-denial',
            timeout=25)
        event_log(log, {"result": "preflight-pass-only", "image": img})
    finally:
        run("docker", "rm", "-f", target, check=False)
        for name in (inner, outer):
            run("docker", "network", "rm", name, check=False)


def verify_exam(root):
    require(git(root, "rev-parse", "HEAD") == EXAM, "exam commit mismatch")
    manifest = root / EXAM_MANIFEST
    require(sha(manifest) == MANIFEST, "registered manifest mismatch")
    items = {}
    for line in manifest.read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        digest, sep, rel = line.partition("  ")
        require(sep and HEX64.fullmatch(digest) and rel in EXAM_FILES and rel not in items, "invalid exam manifest")
        items[rel] = digest
    require(set(items) == EXAM_FILES, "exam files missing")
    for rel, digest in items.items():
        require(sha(root / rel) == digest, "exam file hash mismatch: " + rel)
    # Only execute cc's script after its bytes have been independently checked.
    call(["python3", "-I", str(root / EXAM_RUNNER), "--verify-exam", str(root), "--expect-manifest", MANIFEST])


def execute(a):
    repo, control, exam, evidence = (Path(getattr(a, k)).resolve() for k in ("repo", "control", "exam", "evidence"))
    evidence.mkdir(parents=True, exist_ok=True)
    require(HEX40.fullmatch(a.delivery) and HEX40.fullmatch(a.base), "invalid commit input")
    require(git(repo, "rev-parse", "HEAD") == a.delivery, "delivery checkout mismatch")
    require(git(control, "rev-parse", "HEAD") == a.base, "control checkout mismatch")
    require(git(repo, "merge-base", a.delivery, a.base) == a.base, "delivery must include current approved main")
    call(["git", "-C", str(repo), "merge-base", "--is-ancestor", TASK, a.delivery])
    require(git_bytes(repo, ORIGINAL_MAIN, CHECKER) == git_bytes(repo, a.base, CHECKER), "trusted checker changed")
    for path in (WORKFLOW, DRIVER):
        require(git_bytes(repo, a.base, path) == git_bytes(repo, a.delivery, path), "delivery changed cloud config")
    verify_exam(exam)
    static = evidence / "static.json"
    call(["python3", "-I", str(exam / EXAM_RUNNER), "--repo", str(repo), "--head", a.delivery,
          "--base", a.base, "--json", str(static)], timeout=180)
    # The registered examiner can exit 0 with unverified items: stop here.
    result = json.loads(static.read_text())
    require(result.get("verdict") == "pass" and not result.get("unverified"), "static gate is not fully verified")
    if a.phase == "SELFTEST":
        session = HookSession(repo, evidence)
        ns = "b0" + secrets.token_hex(6)
        session.call("prepare")
        try:
            session.call("init", ns=ns)
            session.call("up", ns=ns)
            session.call("test", ns=ns)
        finally:
            # Only the generated namespace, not global cleanup.
            session.call("down", ns=ns, check=False)
            session.call("reset", ns=ns)
        event_log(evidence / "result.jsonl", {"result": "developer-selftest-only", "delivery": a.delivery})
        return
    runtime = Path(a.runtime).resolve()
    require(a.phase in ("E1", "E2") and HEX40.fullmatch(a.runner_commit) and HEX64.fullmatch(a.runner_sha), "cc runtime registration missing")
    require(git(runtime, "rev-parse", "HEAD") == a.runner_commit, "cc runtime commit mismatch")
    call(["git", "-C", str(runtime), "merge-base", "--is-ancestor", EXAM, a.runner_commit])
    script = runtime / RUNTIME_RUNNER
    require(sha(script) == a.runner_sha, "cc runtime script fingerprint mismatch")
    # cc's standalone stdlib runner imports only the reviewed HookSession
    # adapter. Its own independent observations, limits and verdict are required.
    call(["python3", "-I", str(script), "--repo", str(repo), "--exam-root", str(exam),
          "--phase", a.phase, "--evidence-dir", str(evidence), "--hook-driver", str(Path(__file__).resolve())],
         env=clean_environment(), timeout=3300)
    verdict = json.loads((evidence / "verdict.json").read_text())
    require(verdict.get("phase") == a.phase and verdict.get("delivery") == a.delivery and
            verdict.get("manifest_sha256") == MANIFEST and verdict.get("verdict") == "pass",
            "independent runtime verdict missing or non-pass")


def check_evidence(path):
    path = path.resolve()
    require(path.is_dir(), "no evidence")
    size = 0
    count = 0
    for p in path.rglob("*"):
        require(not p.is_symlink(), "symlink in evidence")
        if p.is_file():
            require(p.suffix in {".json", ".jsonl", ".txt", ".log", ".png", ".html", ".sha256"}, "unexpected evidence file type")
            size += p.stat().st_size
            count += 1
        else:
            require(p.is_dir(), "non-regular evidence entry")
    require(0 < count <= 300 and size <= 20 * 1024 * 1024, "evidence budget exceeded or no evidence")
    print(f"synthetic evidence: {count} files, {size} bytes")


def main():
    p = argparse.ArgumentParser()
    p.add_argument("mode", choices=["probe", "execute", "evidence"])
    p.add_argument("--evidence", required=True)
    for name in ("repo", "control", "exam", "runtime", "delivery", "base", "phase", "runner-commit", "runner-sha"):
        p.add_argument("--" + name, default="")
    a = p.parse_args()
    if a.mode == "probe":
        probe(Path(a.evidence))
    elif a.mode == "execute":
        execute(a)
    else:
        check_evidence(Path(a.evidence))


if __name__ == "__main__":
    main()
