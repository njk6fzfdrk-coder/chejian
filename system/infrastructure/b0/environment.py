"""Docker transport for the synthetic B0 Compose project."""
import contextlib
import fcntl
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import time
from urllib.parse import quote

HERE = Path(__file__).resolve().parent
SYSTEM = HERE.parents[1]
COMPOSE_FILE = HERE / "compose.yaml"
STATE = Path(tempfile.gettempdir()) / ("chejian-b0-" + str(os.getuid()))
NAMESPACE = re.compile(r"b0[a-z0-9]{4,16}\Z")


def run(args, *, data=None, check=True, env=None, timeout=120):
    result = subprocess.run(args, input=data if data is not None else b"", capture_output=True,
                            cwd=SYSTEM, env=env, timeout=timeout)
    if check and result.returncode:
        reason = (result.stderr or result.stdout).decode(errors="replace")[-3000:]
        raise RuntimeError(f"{args[0]} exited {result.returncode}: {reason}")
    return result


def wait_for(probe, seconds, message):
    deadline = time.monotonic() + seconds
    last = None
    while time.monotonic() < deadline:
        try:
            if value := probe():
                return value
        except (RuntimeError, OSError, ValueError, subprocess.TimeoutExpired) as exc:
            last = exc
        time.sleep(1)
    raise RuntimeError(f"{message}: {last or 'timed out'}")


class Project:
    def __init__(self, ns):
        if not NAMESPACE.fullmatch(ns):
            raise ValueError("invalid B0 namespace")
        self.ns = ns
        self.name = "b0-" + ns
        tree = run(["git", "rev-parse", "HEAD:system"]).stdout.decode().strip()
        self.image = "chejian-b0-preview:" + tree
        self.env = {k: os.environ[k] for k in ("PATH", "HOME", "LANG", "DOCKER_HOST", "DOCKER_CONFIG") if k in os.environ}
        self.env["B0_IMAGE"] = self.image
        self.base = ["docker", "compose", "--env-file", os.devnull, "-p", self.name, "-f", str(COMPOSE_FILE)]

    def compose(self, *args, **kwargs):
        return run([*self.base, *args], env=self.env, **kwargs)

    def docker(self, *args, **kwargs):
        return run(["docker", *args], env=self.env, **kwargs)

    def objects(self):
        label = "label=com.docker.compose.project=" + self.name
        return {kind: self.docker(*cmd, "--filter", label).stdout.decode().splitlines()
                for kind, cmd in (("containers", ("ps", "-aq")), ("networks", ("network", "ls", "-q")),
                                  ("volumes", ("volume", "ls", "-q")))}

    def validate_owners(self):
        for kind, suffixes in (("volume", ("database", "files")), ("network", ("default",))):
            for suffix in suffixes:
                name = f"{self.name}_{suffix}"
                r = self.docker(kind, "inspect", name, check=False)
                if r.returncode:
                    if b"no such" not in r.stderr.lower() and b"not found" not in r.stderr.lower():
                        raise RuntimeError(r.stderr.decode(errors="replace"))
                    continue
                labels = json.loads(r.stdout)[0].get("Labels") or {}
                if labels.get("com.docker.compose.project") != self.name:
                    raise RuntimeError(f"resource {name} belongs to another project")

    @contextlib.contextmanager
    def locked(self):
        STATE.mkdir(mode=0o700, exist_ok=True)
        info = STATE.lstat()
        if STATE.is_symlink() or info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise ValueError("namespace state directory must be private to the runner user")
        with (STATE / (self.ns + ".lock")).open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            self.validate_owners()
            yield

    @property
    def used(self):
        return STATE / (self.ns + ".used")

    def exec(self, service, *args, **kwargs):
        interactive = "true" if kwargs.get("data") is not None else "false"
        return self.compose("exec", "-T", "--interactive=" + interactive, service, *args, **kwargs)

    def helper(self, *args, **kwargs):
        return self.compose("run", "--rm", "--no-deps", "--pull", "never", "-T", "api", *args, **kwargs)

    def database_up(self):
        self.compose("up", "-d", "--no-build", "--pull", "never", "--wait", "--wait-timeout", "100", "db")

    def init(self):
        self.used.touch()
        self.database_up()
        self.helper("node", "infrastructure/b0/init.mjs")
        counts = self.sql("SELECT json_build_object('records',(SELECT count(*) FROM b0.records),"
                          "'probe_jobs',(SELECT count(*) FROM pgboss.job WHERE name='b0-probe'),"
                          "'effects',(SELECT count(*) FROM b0.side_effects))")
        files = self.helper("find", "/b0-files", "-type", "f").stdout.splitlines()
        print(json.dumps({**json.loads(counts), "files": len(files)}))

    def up(self, *services):
        self.compose("up", "-d", "--no-build", "--pull", "never", *(services or ("db", "api", "worker")))

    def down(self):
        self.compose("down", "--timeout", "8")

    def reset(self):
        self.compose("down", "--volumes", "--timeout", "8")
        if any(self.objects().values()):
            raise RuntimeError("project still owns Docker objects after reset")

    def running(self):
        return self.compose("ps", "--status", "running", "--services").stdout.decode().split()

    def sql(self, statement, database="b0"):
        return self.exec("db", "psql", "-X", "-qAt", "-v", "ON_ERROR_STOP=1", "-U", "b0", "-d", database,
                         "-c", statement).stdout.decode().strip()

    def http(self, method, route, data=None, check=True):
        return self.exec("api", "node", "infrastructure/b0/client.mjs", method, route, str(len(data or b"")),
                         data=data, check=check, timeout=14)

    def get(self, name, item):
        return self.http("GET", "/api/" + name + "/" + quote(item, safe="")).stdout

    def post(self, name, data):
        return json.loads(self.http("POST", "/api/" + name, data).stdout)

    def health(self):
        return json.loads(self.http("GET", "/api/health").stdout)

    def healthy(self):
        def all_up():
            info = self.health()
            return info if all(info[key]["ok"] for key in ("db", "queue", "worker")) else None
        try:
            return wait_for(all_up, 100, "services did not become healthy")
        except RuntimeError as exc:
            states = self.compose("ps", "-a", "--format", "{{.Service}} {{.State}}", check=False, timeout=10)
            logs = self.compose("logs", "--no-color", "--tail=6", "api", "worker", check=False, timeout=10)
            raise RuntimeError(f"{exc}\n{states.stdout.decode()}\n{logs.stdout.decode()[-2200:]}") from exc
