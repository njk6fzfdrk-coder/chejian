"""Cold restore rehearsal on fresh PGDATA and file volumes inside the calling Docker project."""
from contextlib import ExitStack
import json
import secrets

from environment import Project, wait_for


class RestoreTarget(Project):
    def __init__(self, owner, work):
        self.owner = owner
        self.ns = "b0" + secrets.token_hex(6)
        self.name = owner.name
        self.image = owner.image
        self.marker = work / (self.ns + ".used")
        self.prefix = self.name + "-restore-" + self.ns
        self.labels = ["--label", "com.docker.compose.project=" + self.name, "--label", "chejian.b0.restore=" + self.ns]
        self.ids = {}
        self.cleanup = ExitStack()

    @property
    def used(self):
        return self.marker

    def objects(self):
        f = ["--filter", "label=com.docker.compose.project=" + self.name,
             "--filter", "label=chejian.b0.restore=" + self.ns]
        return {kind: self.owner.docker(*cmd, *f).stdout.splitlines()
                for kind, cmd in (("containers", ["ps", "-aq"]), ("network", ["network", "ls", "-q"]),
                                  ("volumes", ["volume", "ls", "-q"]))}

    def volume(self, suffix):
        name = self.prefix + "-" + suffix
        if self.owner.docker("volume", "inspect", name, check=False).returncode == 0:
            raise ValueError("rehearsal volume already exists")
        self.owner.docker("volume", "create", *self.labels, name)
        self.cleanup.callback(self.owner.docker, "volume", "rm", name)
        return name

    def launch(self, service, options, image, *command):
        result = self.owner.docker("run", "-d", "--pull=never", *self.labels, "--network", self.network,
                                   "--network-alias", service, *options, image, *command)
        cid = result.stdout.decode().strip()
        self.ids[service] = cid
        self.cleanup.callback(self.owner.docker, "rm", "-f", cid)

    def database_up(self):
        config = json.loads(self.owner.compose("config", "--format", "json").stdout)
        self.network = self.owner.docker("network", "create", "--internal", *self.labels, self.prefix).stdout.decode().strip()
        self.cleanup.callback(self.owner.docker, "network", "rm", self.network)
        self.files = self.volume("files")
        data = self.volume("database")
        db = config["services"]["db"]
        options = ["-v", data + ":/var/lib/postgresql/data"]
        for name, value in db["environment"].items():
            options.extend(["-e", f"{name}={value}"])
        self.launch("db", options, db["image"])
        wait_for(lambda: self.exec("db", "pg_isready", "-h", "127.0.0.1", "-U", "b0", "-d", "b0",
                                   check=False).returncode == 0, 75, "fresh database not ready")
        self.connection = config["services"]["api"]["environment"]["DATABASE_URL"]

    def helper(self, *args, data=None):
        return self.owner.docker("run", "--rm", "-i", "--pull=never", *self.labels,
                                 "--network", self.network, "-v", self.files + ":/b0-files",
                                 self.image, *args, data=data)

    def start_readers(self):
        env = ["-e", "DATABASE_URL=" + self.connection]
        self.launch("api", [*env, "-v", self.files + ":/b0-files"], self.image)
        self.launch("worker", env, self.image, "node", "apps/b0-preview/worker.mjs")
        wait_for(lambda: all(v["ok"] for v in self.health().values()), 90, "restored services not healthy")

    def exec(self, service, *args, data=None, **kwargs):
        interactive = ["-i"] if data is not None else []
        return self.owner.docker("exec", *interactive, self.ids[service], *args, data=data, **kwargs)

    def reset(self):
        self.cleanup.close()
