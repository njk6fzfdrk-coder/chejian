#!/usr/bin/env python3
"""cc｜B0-001 独立考题 v1.0｜运行期执行脚本 b0_runtime_check.py v1.0

按考题 §13 在第一次用于验收之前单独登记版本和指纹。本脚本只实现考题 v1.0 第 5–10 节
写定的步骤和判据，不改变任何预期；实施方可以拿它自测，但不能修改。

调用方是正式工作流里的 .github/b0/runner.py execute（E1 执行 T1–T6；E2 在另一台新虚拟机
重做 T1.1–T1.8，即 T1.9）：

  python3 -I b0_runtime_check.py --repo W --exam-root EXAM --phase E1|E2 \
      --evidence-dir DIR --hook-driver .github/b0/runner.py

- 交付钩子一律经已审的 HookSession 调用：prepare 加 no_new_privs，其余在无网络的网络命名空间
  里执行，时限取自同一文件（即考题 §2.2）。
- T2.11 的五个非法目标会被 HookSession 的命名空间格式预先拒绝，到不了交付；这五次改用同一个
  offline_command 直接调用 reset 钩子，环境、断网和时限与 HookSession 相同。
- cc 的独立观察只用 docker 命令行、git、db 容器里的 psql/pg_dump，以及按摘要固定的 busybox
  探针镜像；不经过交付的应用代码。
- 证据只含合成数据；容器环境变量只记录变量名，不记录值。
- 只用 Python 标准库。退出码：0 = 已写出 verdict.json（结论可能是 fail）；其他 = 脚本自身出错。
- 本脚本只判自动项。T4.7、T5.8 的仓库级部分和 S11 复核、T6.7、§11 由 cc 人工核对后写进报告；
  B0 与 A44 的最终结论以 cc 报告为准。
"""
import argparse
import contextlib
from datetime import datetime, timezone
import hashlib
import html.parser
import importlib.util
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import traceback

VERSION = "1.0"
SCRIPT_PATH = "verification/runners/B0-001/b0_runtime_check.py"
EXAM_COMMIT = "93003ac025e2f51bb60d661ccf3d451969570a94"
MANIFEST = "verification/cases/B0-001/MANIFEST.sha256"
MANIFEST_SHA256 = "459900e05e3f983957752728cf5ebabd6e1dd7b568ca5526e1c325bcc4f12047"
# .github/b0/runner.py as reviewed at 7e09b2f and merged into main 1dbdfae (blob 094a2b1e).
DRIVER_SHA256 = "64d8bebcb5d6ca657e265ed94a1fe14df03997c42bc806efc6ce7cd817c965e5"
# busybox:1.37.0 resolved by the approved probe run 48259580230; pulled by digest only.
PROBE_IMAGE = "busybox@sha256:a7dbc319b1438115a207e11930dc4bb3e643dcb3ec0bdd694bb36cd8fad289ec"
PROBE_LABEL = "cc.b0.probe"
HOOK_FILE = "system/infrastructure/b0/exam-hooks.json"
RECORD_TEMPLATE = "verification/fixtures/B0-001/record.template.json"
CANARY_TEMPLATE = "verification/fixtures/B0-001/ext-canary.template.js"
HOOK_NAMES = ("prepare", "init", "up", "down", "reset", "backup", "restore", "test", "file_put", "file_get",
              "record_put", "record_get", "job_submit", "job_get", "ext_discover")
JOB_STATES = {"pending", "active", "retry", "completed", "failed", "cancelled"}
TERMINAL = {"completed", "failed", "cancelled"}
INVALID_RESET_TARGETS = ["main", "b0", "B0ABCDE", "b0x/../a", ""]
DENY_ENV = re.compile(r"^(GITHUB_|GH_|ACTIONS_|RUNNER_|AWS_|AZURE_|ARM_|GOOGLE_|GCP_|GCLOUD_|OPENAI_|ANTHROPIC_"
                      r"|SSH_|HOMEBREW_|DOCKER_|NPM_TOKEN$|NODE_AUTH_TOKEN$)")
IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
BUDGET_S = 3150          # the adapter kills this script at 3300 s
EVENT_LOG_LIMIT = 6 * 1024 * 1024
NOISY_EVENTS = {"exec_create", "exec_start", "exec_die", "exec_detach", "health_status", "top"}

REQUIRED = {
    "E1": ([f"T1.{i}" for i in range(1, 9)] + [f"T2.{i}" for i in range(1, 13)] + [f"T3.{i}" for i in range(1, 8)]
           + [f"T4.{i}" for i in range(1, 7)] + [f"T5.{i}" for i in range(1, 8)] + [f"T6.{i}" for i in range(1, 7)]),
    "E2": [f"T1.{i}" for i in range(1, 9)],
}
MANUAL = {
    "E1": {
        "T4.7": "截图不是验收证据：本次结果见 data.T4.7；Mac 上的安全打开方法写进 cc 报告",
        "T5.8": "脚本只核对钩子清单里没有外部地址（见 data.T5.8）；仓库级 Actions 密钥、变量、部署环境为 0，以及 S11 提示的人工复核，由 cc 在考试当时另行核对",
        "T6.7": "执行回执里的选择证据 ①–⑤，cc 人工核对",
        "§11": "执行回执逐项核对，cc 人工核对",
    },
    "E2": {},
}


def utcnow():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def parse_ts(value):
    return datetime.fromisoformat(str(value).replace("Z", "+00:00"))


def ptr_parts(pointer):
    if pointer == "":
        return []
    if not pointer.startswith("/"):
        raise ValueError("JSON Pointer must start with /")
    return [p.replace("~1", "/").replace("~0", "~") for p in pointer[1:].split("/")]


def ptr_walk(doc, parts):
    for p in parts:
        doc = doc[int(p)] if isinstance(doc, list) else doc[p]
    return doc


def ptr_get(doc, pointer):
    return ptr_walk(doc, ptr_parts(pointer))


def ptr_set(doc, pointer, value):
    parts = ptr_parts(pointer)
    parent = ptr_walk(doc, parts[:-1])
    if isinstance(parent, list):
        parent[int(parts[-1])] = value
    else:
        parent[parts[-1]] = value


def ptr_del(doc, pointer):
    parts = ptr_parts(pointer)
    parent = ptr_walk(doc, parts[:-1])
    del parent[int(parts[-1]) if isinstance(parent, list) else parts[-1]]


def within(path, root):
    try:
        return os.path.commonpath([os.path.realpath(path), os.path.realpath(root)]) == os.path.realpath(root)
    except ValueError:
        return False


class Fail(Exception):
    """判不通过。"""


class Unverified(Exception):
    """无法判定，记未验证。"""


class StopExam(Exception):
    """停止条件：后续项目不再执行。"""
    def __init__(self, code, message):
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message


def need(condition, message):
    if not condition:
        raise Fail(message)


def unverified(message):
    raise Unverified(message)


class Res:
    def __init__(self, rc, out, err, timed_out, seconds):
        self.rc, self.out, self.err, self.timed_out, self.seconds = rc, out or "", err or "", timed_out, seconds

    @property
    def ok(self):
        return self.rc == 0 and not self.timed_out

    def brief(self):
        if self.timed_out:
            return "超时"
        return f"退出码 {self.rc}" + (f"，{self.err.strip()[-300:]}" if self.rc and self.err.strip() else "")


def parse_json_output(res, what):
    try:
        return json.loads(res.out)
    except ValueError:
        raise Fail(f"{what} 的标准输出不是一份 JSON：{res.out[:200]!r}")


class Page(html.parser.HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.worker = []
        self.jobs = []

    def handle_starttag(self, tag, attrs):
        a = {k: ("" if v is None else v) for k, v in attrs}
        if "data-b0-worker-state" in a:
            self.worker.append(a["data-b0-worker-state"])
        if "data-b0-job-key" in a or "data-b0-job-state" in a:
            self.jobs.append({"key": a.get("data-b0-job-key"), "state": a.get("data-b0-job-state")})

    handle_startendtag = handle_starttag


class Recorder:
    def __init__(self, evidence, phase, script_sha):
        self.dir = evidence
        self.phase = phase
        self.lock = threading.Lock()
        self.items = {}
        self.data = {}
        self.meta = {"schema": "chejian.b0-001.cc-runtime-verdict/1",
                     "runner": {"path": SCRIPT_PATH, "version": VERSION, "sha256": script_sha},
                     "phase": phase, "exam_commit": EXAM_COMMIT, "manifest_sha256": MANIFEST_SHA256,
                     "delivery": None, "started_utc": utcnow()}
        self.stop = None
        self.error = None
        self.t0 = time.monotonic()

    def elapsed(self):
        return time.monotonic() - self.t0

    def jsonl(self, name, data):
        with self.lock:
            with (self.dir / name).open("a", encoding="utf-8") as f:
                f.write(json.dumps(data, ensure_ascii=False) + "\n")

    def write_json(self, name, data):
        tmp = self.dir / (name + ".tmp.json")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, self.dir / name)

    def progress(self, step, **data):
        self.jsonl("cc_progress.jsonl", {"t": round(self.elapsed(), 1), "utc": utcnow(), "step": step, **data})

    def set(self, iid, result, detail, **data):
        self.items[iid] = {"result": result, "detail": detail}
        if data:
            self.data.setdefault(iid, {}).update(data)
        self.progress("result", item=iid, result=result, detail=detail)
        self.write_verdict()

    def note(self, iid, **data):
        self.data.setdefault(iid, {}).update(data)

    def overall(self):
        required = REQUIRED[self.phase]
        results = [self.items.get(i, {}).get("result", "unverified") for i in required]
        if self.error:
            return "error"
        if "fail" in results:
            return "fail"
        if self.stop or any(r != "pass" for r in results):
            return "unverified"
        return "pass"

    def write_verdict(self, final=False):
        required = REQUIRED[self.phase]
        items = {}
        for i in required:
            items[i] = self.items.get(i, {"result": "unverified", "detail": "未执行"})
        for i, v in self.items.items():
            items.setdefault(i, v)
        verdict = dict(self.meta)
        verdict.update({
            "verdict": self.overall() if final else "incomplete",
            "scope": "只判本阶段的自动项；manual 所列项目和 B0、A44 的最终结论以 cc 报告为准",
            "required": required, "items": items, "manual": MANUAL[self.phase], "data": self.data,
            "summary": {"pass": sum(1 for i in required if items[i]["result"] == "pass"),
                        "fail": [i for i in required if items[i]["result"] == "fail"],
                        "unverified": [i for i in required if items[i]["result"] != "pass" and items[i]["result"] != "fail"]},
            "stop": self.stop, "error": self.error,
            "elapsed_s": round(self.elapsed(), 1), "written_utc": utcnow(),
        })
        self.write_json("verdict.json", verdict)


class Watcher(threading.Thread):
    """docker events from before prepare to the end, with create-time inspection."""

    def __init__(self, exam):
        super().__init__(daemon=True)
        self.exam = exam
        self.events = []
        self.counts = {}
        self.networks = {}
        self.volumes = {}
        self.containers = {}
        self.written = 0
        self.alive = True
        self.started_ns = time.time_ns()
        self.proc = subprocess.Popen(["docker", "events", "--format", "{{json .}}"], stdout=subprocess.PIPE,
                                     stderr=subprocess.DEVNULL, text=True, errors="replace")

    def run(self):
        path = self.exam.rec.dir / "cc_docker_events.jsonl"
        try:
            with path.open("a", encoding="utf-8") as out:
                for line in self.proc.stdout:
                    try:
                        ev = json.loads(line)
                    except ValueError:
                        continue
                    try:
                        self.handle(ev, line, out)
                    except Exception as exc:   # keep watching; note the problem
                        self.counts["watcher_error"] = self.counts.get("watcher_error", 0) + 1
                        self.exam.rec.jsonl("cc_errors.jsonl", {"where": "watcher", "error": repr(exc)})
        finally:
            self.alive = False

    def handle(self, ev, line, out):
        typ = ev.get("Type") or ev.get("type") or ""
        action = (ev.get("Action") or ev.get("status") or "").split(":")[0].strip()
        actor = ev.get("Actor") or {}
        aid = actor.get("ID") or ev.get("id") or ""
        attrs = actor.get("Attributes") or {}
        tn = int(ev.get("timeNano") or 0) or int(ev.get("time") or 0) * 1000000000
        key = f"{typ}/{action}"
        self.counts[key] = self.counts.get(key, 0) + 1
        if action in NOISY_EVENTS:
            return
        self.events.append({"timeNano": tn, "Type": typ, "Action": action, "id": aid, "attrs": attrs})
        if self.written < EVENT_LOG_LIMIT:
            out.write(line if line.endswith("\n") else line + "\n")
            out.flush()
            self.written += len(line)
        probe = attrs.get(PROBE_LABEL) == "1"
        if typ == "network" and action in ("create", "connect") and aid not in self.networks:
            info = self.exam.inspect_network_now(aid)
            if info:
                self.networks[aid] = info
        elif typ == "volume" and action == "create" and aid not in self.volumes:
            info = self.exam.inspect_volume_now(aid)
            if info:
                self.volumes[aid] = info
        elif typ == "container" and action == "create" and not probe:
            info = self.exam.inspect_container_now(aid)
            self.containers[aid] = info

    def stop(self):
        try:
            self.proc.terminate()
            self.proc.wait(timeout=10)
        except Exception:
            self.proc.kill()
        self.join(timeout=10)


class Exam:
    def __init__(self, a, rec):
        self.a = a
        self.rec = rec
        self.phase = a.phase
        self.ev = Path(a.evidence_dir).resolve()
        self.repo = Path(a.repo).resolve()
        self.exam_root = Path(a.exam_root).resolve()
        self.work = Path(tempfile.mkdtemp(prefix="cc-b0-work-"))
        self.hook_calls = []
        self.env_mem = {}
        self.image_env = {}
        self.watcher = None
        self.prepare_end_ns = None
        self.images_before_prepare = None
        self.images_after_prepare = None
        self.deadline = time.monotonic() + BUDGET_S
        self.state = {}

    # ------------------------------------------------------------------ plumbing
    def run(self, argv, *, timeout=120, cwd=None, env=None, input=None, keep=True, log=True):
        start = time.monotonic()
        try:
            r = subprocess.run(argv, cwd=cwd, env=env, input=input, timeout=timeout, stdout=subprocess.PIPE,
                               stderr=subprocess.PIPE, text=True, errors="replace")
            res = Res(r.returncode, r.stdout, r.stderr, False, round(time.monotonic() - start, 3))
        except subprocess.TimeoutExpired:
            res = Res(None, "", "", True, round(time.monotonic() - start, 3))
        except OSError as exc:
            res = Res(None, "", repr(exc), False, round(time.monotonic() - start, 3))
        if log:
            self.rec.jsonl("cc_commands.jsonl", {
                "utc": utcnow(), "argv": argv, "rc": res.rc, "timed_out": res.timed_out, "seconds": res.seconds,
                "stdout": res.out[:8192] if keep else f"<{len(res.out)} 字符，不记录>", "stderr": res.err[:4096]})
        return res

    def docker(self, *args, timeout=120, keep=True, input=None):
        return self.run(["docker", *args], timeout=timeout, keep=keep, input=input)

    def git(self, *args, repo=None, timeout=60):
        return self.run(["git", "-C", str(repo or self.repo), *args], timeout=timeout)

    def remaining(self):
        return self.deadline - time.monotonic()

    def budget(self, seconds, what):
        if self.remaining() < seconds:
            raise StopExam("时间预算", f"剩余 {int(self.remaining())} 秒，不足以开始{what}（约需 {seconds} 秒）")

    @contextlib.contextmanager
    def item(self, iid):
        self.rec.progress("start", item=iid)
        try:
            yield
        except Fail as exc:
            self.rec.set(iid, "fail", str(exc))
        except Unverified as exc:
            self.rec.set(iid, "unverified", str(exc))
        except StopExam:
            raise
        except Exception as exc:
            self.rec.set(iid, "unverified", f"脚本异常：{type(exc).__name__}: {exc}")
            self.rec.jsonl("cc_errors.jsonl", {"item": iid, "traceback": traceback.format_exc()})

    def ok(self, iid, detail, **data):
        self.rec.set(iid, "pass", detail, **data)

    def x6(self, iid, message):
        """Stop condition X6: a hook touched objects outside its namespace."""
        self.rec.set(iid, "fail", message)
        raise StopExam("X6", message + "；停止运行期，对象清单保留在 cc_inventory.jsonl")

    # ------------------------------------------------------------------ hooks
    def hook(self, name, expect=None, **values):
        start = time.monotonic()
        try:
            r = self.session.call(name, check=False, **values)
            res = Res(r.returncode, r.stdout, r.stderr, False, round(time.monotonic() - start, 3))
        except subprocess.TimeoutExpired:
            res = Res(None, "", "", True, round(time.monotonic() - start, 3))
        except RuntimeError as exc:      # the adapter refused before running the hook
            res = Res(None, "", f"adapter: {exc}", False, round(time.monotonic() - start, 3))
        record = {"utc": utcnow(), "hook": name, "values": values, "rc": res.rc, "timed_out": res.timed_out,
                  "seconds": res.seconds, "expect": expect, "via": "HookSession"}
        self.hook_calls.append(record)
        self.rec.jsonl("cc_hooks.jsonl", record)
        return res

    def direct_hook(self, name, **values):
        """Same wrapper, environment and limit as HookSession, for targets it refuses up front."""
        cmd = [re.sub(r"\{([a-z_]+)\}", lambda m: str(values[m.group(1)]), arg) for arg in self.hooks["commands"][name]]
        argv = self.driver.offline_command(cmd, self.session.environment)
        res = self.run(argv, cwd=str(self.session.workdir), env={"PATH": self.driver.SAFE_PATH, "LANG": "C.UTF-8"},
                       timeout=self.driver.TIMEOUT.get(name, 60), log=False)
        record = {"utc": utcnow(), "hook": name, "values": values, "rc": res.rc, "timed_out": res.timed_out,
                  "seconds": res.seconds, "expect": "fail", "via": "offline_command（HookSession 预先拒绝该目标）",
                  "stdout": res.out[:4096], "stderr": res.err[:4096]}
        self.hook_calls.append(record)
        self.rec.jsonl("cc_hooks.jsonl", record)
        return res

    # ------------------------------------------------------------------ names
    def project(self, ns):
        return self.hooks["runtime"]["project"].replace("{ns}", ns)

    def svc(self, logical):
        return self.hooks["services"][logical]

    def file_volumes(self, ns):
        return [v.replace("{ns}", ns) for v in self.hooks["observe"]["file_volumes"]]

    def side_table(self, ns):
        name = self.hooks["observe"]["side_effects_table"].replace("{ns}", ns)
        parts = name.split(".")
        if len(parts) != 2 or not all(IDENT.fullmatch(p) for p in parts):
            unverified(f"side_effects_table 不是 schema.table 形式：{name!r}")
        return '"{}"."{}"'.format(*parts)

    def is_bookkeeping(self, ns, table):
        schema, _, rel = table.partition(".")
        for pattern in self.hooks["observe"]["bookkeeping_tables"]:
            p = pattern.replace("{ns}", ns)
            ps, _, pr = p.partition(".")
            if ps == schema and (pr == "*" or pr == rel):
                return True
        return False

    # ------------------------------------------------------------------ inspection
    def summarize_container(self, c):
        cfg = c.get("Config") or {}
        hc = c.get("HostConfig") or {}
        labels = cfg.get("Labels") or {}
        env = cfg.get("Env") or []
        self.env_mem[c.get("Id")] = env
        mounts = [{"type": m.get("Type"), "name": m.get("Name"), "source": m.get("Source"),
                   "destination": m.get("Destination"), "rw": m.get("RW")} for m in (c.get("Mounts") or [])]
        for b in hc.get("Binds") or []:
            src = b.split(":", 1)[0]
            if src.startswith("/") and not any(m["source"] == src for m in mounts):
                mounts.append({"type": "bind", "name": None, "source": src, "destination": b, "rw": None})
        return {
            "id": c.get("Id"), "name": (c.get("Name") or "").lstrip("/"), "created": c.get("Created"),
            "image_ref": cfg.get("Image"), "image_id": c.get("Image"),
            "project": labels.get("com.docker.compose.project"), "service": labels.get("com.docker.compose.service"),
            "oneoff": labels.get("com.docker.compose.oneoff"), "cc_probe": labels.get(PROBE_LABEL) == "1",
            "running": bool((c.get("State") or {}).get("Running")), "status": (c.get("State") or {}).get("Status"),
            "privileged": hc.get("Privileged"), "cap_add": hc.get("CapAdd"), "network_mode": hc.get("NetworkMode"),
            "pid_mode": hc.get("PidMode"), "ipc_mode": hc.get("IpcMode"), "devices": hc.get("Devices"),
            "port_bindings": hc.get("PortBindings"), "mounts": mounts,
            "networks": sorted(((c.get("NetworkSettings") or {}).get("Networks") or {}).keys()),
            "env_names": sorted({e.split("=", 1)[0] for e in env}),
        }

    @staticmethod
    def summarize_network(n):
        labels = n.get("Labels") or {}
        return {"id": n.get("Id"), "name": n.get("Name"), "driver": n.get("Driver"), "internal": n.get("Internal"),
                "project": labels.get("com.docker.compose.project"), "cc_probe": labels.get(PROBE_LABEL) == "1",
                "created": n.get("Created")}

    @staticmethod
    def summarize_volume(v):
        labels = v.get("Labels") or {}
        return {"name": v.get("Name"), "driver": v.get("Driver"), "project": labels.get("com.docker.compose.project"),
                "created": v.get("CreatedAt")}

    def _inspect(self, *args):
        r = self.docker(*args, keep=False, timeout=60)
        try:
            data = json.loads(r.out) if r.out.strip() else []
        except ValueError:
            data = []
        return data if isinstance(data, list) else []

    def inspect_container_now(self, cid):
        data = self._inspect("inspect", "--type", "container", cid)
        return self.summarize_container(data[0]) if data else None

    def inspect_network_now(self, nid):
        data = self._inspect("network", "inspect", nid)
        return self.summarize_network(data[0]) if data else None

    def inspect_volume_now(self, name):
        data = self._inspect("volume", "inspect", name)
        return self.summarize_volume(data[0]) if data else None

    def containers(self, project=None):
        args = ["ps", "-aq", "--no-trunc"] + (["--filter", f"label=com.docker.compose.project={project}"] if project else [])
        ids = self.docker(*args, timeout=60).out.split()
        if not ids:
            return []
        return [self.summarize_container(c) for c in self._inspect("inspect", "--type", "container", *ids)]

    def inventory(self, label=None):
        cs = self.containers()
        nids = self.docker("network", "ls", "-q", "--no-trunc", timeout=60).out.split()
        ns_ = [self.summarize_network(n) for n in (self._inspect("network", "inspect", *nids) if nids else [])]
        vnames = self.docker("volume", "ls", "-q", timeout=60).out.split()
        vs = [self.summarize_volume(v) for v in (self._inspect("volume", "inspect", *vnames) if vnames else [])]
        inv = {"containers": {c["id"]: c for c in cs}, "networks": {n["id"]: n for n in ns_},
               "volumes": {v["name"]: v for v in vs}}
        if label:
            self.rec.jsonl("cc_inventory.jsonl", {"label": label, "utc": utcnow(), "containers": cs, "networks": ns_,
                                                  "volumes": vs})
        return inv

    @staticmethod
    def inv_diff(before, after):
        out = {}
        for kind in ("containers", "networks", "volumes"):
            b, a = before[kind], after[kind]
            out[kind] = {"added": [a[k] for k in a if k not in b], "removed": [b[k] for k in b if k not in a]}
        return out

    @staticmethod
    def owner(obj):
        return obj.get("project")

    def residents(self, ns):
        """Compose service containers (not one-off) of this namespace, by compose service name."""
        found = {}
        services = set(self.hooks["services"].values())
        for c in self.containers(self.project(ns)):
            if c["service"] in services and c["oneoff"] != "True" and not c["cc_probe"]:
                prev = found.get(c["service"])
                if prev is None or (c["running"], c["created"] or "") > (prev["running"], prev["created"] or ""):
                    found[c["service"]] = c
        return found

    def resident(self, ns, logical, running=True):
        c = self.residents(ns).get(self.svc(logical))
        if not c:
            unverified(f"{ns} 没有 {logical} 容器")
        if running and not c["running"]:
            unverified(f"{ns} 的 {logical} 容器没有运行")
        return c

    def image_list(self):
        r = self.docker("image", "ls", "-a", "--no-trunc", "--format", "{{.ID}}|{{.Repository}}|{{.Tag}}", timeout=60)
        return sorted(set(line.strip() for line in r.out.splitlines() if line.strip()))

    def image_env_pairs(self, image_id):
        if image_id not in self.image_env:
            data = self._inspect("image", "inspect", image_id)
            self.image_env[image_id] = set(((data[0].get("Config") or {}).get("Env") or [])) if data else None
        return self.image_env[image_id]

    # ------------------------------------------------------------------ observation
    def probe_run(self, *args, network, timeout=60, keep=True):
        return self.docker("run", "--rm", "--pull=never", "--label", f"{PROBE_LABEL}=1", "--network", network,
                           PROBE_IMAGE, *args, timeout=timeout, keep=keep)

    def endpoint(self, name):
        url = self.hooks["endpoints"][name]
        m = re.fullmatch(r"http://([A-Za-z0-9_.-]+)(?::[0-9]+)?(/[^\s]*)?", url)
        if not m:
            unverified(f"endpoint {name} 不是 http://服务名:端口/路径 形式")
        return url, m.group(1)

    def http_get(self, ns, name, keep=True):
        url, host = self.endpoint(name)
        target = None
        for c in self.containers(self.project(ns)):
            if c["service"] == host and c["oneoff"] != "True" and c["running"] and c["networks"]:
                target = c
        if not target:
            return Res(1, "", f"{ns} 没有运行中的 {host} 容器", False, 0)
        return self.probe_run("wget", "-q", "-T", "8", "-O", "-", url, network=target["networks"][0], timeout=30,
                              keep=keep)

    def health(self, ns):
        r = self.http_get(ns, "health")
        if not r.ok:
            return None
        try:
            d = json.loads(r.out)
            for k in ("db", "queue", "worker"):
                if not isinstance(d.get(k), dict) or not isinstance(d[k].get("ok"), bool):
                    return {"_invalid": r.out[:300]}
            return d
        except ValueError:
            return {"_invalid": r.out[:300]}

    @staticmethod
    def all_ok(h):
        return bool(h) and "_invalid" not in h and all(h[k]["ok"] is True for k in ("db", "queue", "worker"))

    def wait_health(self, ns, limit=180, cond=None, since=None):
        cond = cond or self.all_ok
        start = since if since is not None else time.monotonic()
        last = None
        while True:
            h = self.health(ns)
            last = h
            if h is not None and "_invalid" not in h and cond(h):
                return True, h, round(time.monotonic() - start, 1)
            if time.monotonic() - start >= limit:
                return False, last, round(time.monotonic() - start, 1)
            time.sleep(2)

    def page(self, ns, label):
        r = self.http_get(ns, "status_page", keep=False)
        if not r.ok:
            return None, r
        name = f"cc_status_page_{label}.txt"
        (self.ev / name).write_text(r.out[:512 * 1024], encoding="utf-8")
        p = Page()
        p.feed(r.out)
        p.close()
        return p, r

    def psql(self, ns, sql, timeout=60):
        db = self.resident(ns, "db")
        obs = self.hooks["observe"]
        r = self.docker("exec", db["id"], "psql", "-X", "-qAt", "-v", "ON_ERROR_STOP=1", "-U", obs["db_user"],
                        "-d", obs["database"], "-c", sql, timeout=timeout)
        self.rec.jsonl("cc_sql.jsonl", {"utc": utcnow(), "ns": ns, "sql": sql, "rc": r.rc, "out": r.out[:4096],
                                        "err": r.err[:1024]})
        if not r.ok:
            unverified(f"{ns} 直接查询失败：{r.brief()}")
        return r.out

    def pg_dump(self, ns):
        db = self.resident(ns, "db")
        obs = self.hooks["observe"]
        r = self.docker("exec", db["id"], "pg_dump", "-U", obs["db_user"], "-d", obs["database"], "--data-only",
                        timeout=120, keep=False)
        if not r.ok:
            unverified(f"{ns} pg_dump 失败：{r.brief()}")
        return r.out

    def volume_files(self, vol):
        if self.inspect_volume_now(vol) is None:
            return None     # never mount a missing name: docker would create it
        r = self.docker("run", "--rm", "--pull=never", "--label", f"{PROBE_LABEL}=1", "--network", "none",
                        "-v", f"{vol}:/v:ro", PROBE_IMAGE, "find", "/v", "-type", "f", "-exec", "sha256sum", "{}", "+",
                        timeout=120)
        if not r.ok:
            unverified(f"读取卷 {vol} 失败：{r.brief()}")
        files = []
        for line in r.out.splitlines():
            digest, _, path = line.partition("  ")
            if re.fullmatch(r"[0-9a-f]{64}", digest):
                files.append((digest, path[len("/v/"):] if path.startswith("/v/") else path))
        return files

    def effects(self, ns, key):
        rows = self.psql(ns, f"SELECT t::text FROM {self.side_table(ns)} t WHERE strpos(t::text, '{key}') > 0")
        return [line for line in rows.splitlines() if line.strip()]

    def table_counts(self, ns):
        sql = ("SELECT n.nspname || '.' || c.relname, (xpath('/row/c/text()', query_to_xml(format("
               "'SELECT count(*) AS c FROM %I.%I', n.nspname, c.relname), false, true, '')))[1]::text "
               "FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
               "WHERE c.relkind IN ('r','p') AND n.nspname NOT IN ('pg_catalog','information_schema') "
               "AND n.nspname NOT LIKE 'pg\\_%' ORDER BY 1")
        rows = []
        for line in self.psql(ns, sql).splitlines():
            name, _, count = line.rpartition("|")
            if name:
                rows.append((name, int(count)))
        return rows

    # ------------------------------------------------------------------ synthetic inputs
    def value(self, key):
        return sha256_bytes((self.nonce + ":" + key).encode())

    def make_record(self, nonce, ref, label):
        template = json.loads((self.exam_root / RECORD_TEMPLATE).read_text(encoding="utf-8"))

        def fill(v):
            if isinstance(v, str):
                return v.replace("__NONCE__", nonce).replace("__FILE_REF__", ref)
            if isinstance(v, dict):
                return {k: fill(x) for k, x in v.items()}
            if isinstance(v, list):
                return [fill(x) for x in v]
            return v
        record = fill(template)
        path = self.work / f"record-{label}.json"
        path.write_text(json.dumps(record, ensure_ascii=False), encoding="utf-8")
        return record, path

    def readback(self, ns, rid, ref, record):
        r = self.hook("record_get", ns=ns, id=rid, expect="ok")
        need(r.ok, f"{ns} record_get {r.brief()}")
        got = parse_json_output(r, "record_get")
        need(isinstance(got, dict), f"{ns} record_get 输出不是 JSON 对象")
        diff = [k for k, v in record.items() if got.get(k) != v]
        need(not diff, f"{ns} record_get 读回的字段与存入不一致：{diff}")
        out = self.work / f"got-{ns}-{secrets.token_hex(3)}.bin"
        r = self.hook("file_get", ns=ns, ref=ref, out=str(out), expect="ok")
        need(r.ok, f"{ns} file_get {r.brief()}")
        need(out.is_file(), f"{ns} file_get 没有写出文件")
        got_sha = sha256_file(out)
        out.unlink()
        need(got_sha == self.S, f"{ns} 取回文件的 SHA-256 {got_sha} 不等于 S")
        return {"record_fields": "原样", "file_sha256": got_sha}

    def observe_direct(self, ns, present, absent):
        dump = self.pg_dump(ns)
        for label, n in present:
            need(n in dump, f"{ns} 的数据库里搜不到 {label}")
        for label, n in absent:
            need(n not in dump, f"{ns} 的数据库里出现了 {label}")
        found = []
        for vol in self.file_volumes(ns):
            files = self.volume_files(vol)
            need(files is not None, f"文件卷 {vol} 不存在")
            found += [(vol, p) for d, p in files if d == self.S]
        need(found, f"{ns} 的文件卷里没有 SHA-256 等于 S 的文件")
        return {"db_dump_chars": len(dump), "present": [l for l, _ in present], "absent": [l for l, _ in absent],
                "volume_file_with_S": found[:3]}

    # ------------------------------------------------------------------ T5.1 rules
    def t51_violations(self, s, networks, volumes):
        bad, unknown = [], []
        if s.get("privileged"):
            bad.append("privileged")
        if s.get("cap_add"):
            bad.append(f"cap_add={s['cap_add']}")
        for k in ("network_mode", "pid_mode", "ipc_mode"):
            if (s.get(k) or "") == "host":
                bad.append(f"{k}=host")
        if s.get("devices"):
            bad.append("devices")
        system_dir = self.repo / "system"
        for m in s.get("mounts") or []:
            src, dst = m.get("source") or "", m.get("destination") or ""
            if "docker.sock" in src or "docker.sock" in dst:
                bad.append("docker.sock")
            if m.get("type") == "volume":
                v = volumes.get(m.get("name"))
                if v is None:
                    unknown.append(f"卷 {m.get('name')} 无法核对归属")
                elif v.get("project") != s.get("project"):
                    bad.append(f"卷 {m.get('name')} 不属于本项目")
            elif m.get("type") == "bind":
                if not within(src, system_dir):
                    bad.append(f"绑定挂载 {src}")
            elif m.get("type") != "tmpfs":
                bad.append(f"挂载类型 {m.get('type')}")
        by_name = {n["name"]: n for n in networks.values()}
        for net in s.get("networks") or []:
            n = by_name.get(net)
            if n is None:
                unknown.append(f"网络 {net} 无法核对")
            elif n.get("driver") == "null":
                continue
            elif n.get("internal") is not True:
                bad.append(f"网络 {net} 不是 internal")
        for port, binds in (s.get("port_bindings") or {}).items():
            for b in binds or []:
                if (b.get("HostIp") or "") not in ("127.0.0.1", "::1"):
                    bad.append(f"端口 {port} 发布到 {b.get('HostIp') or '所有地址'}")
        return bad, unknown

    def env_violations(self, cid, image_id):
        pairs = self.env_mem.get(cid)
        if pairs is None:
            return None, ["无法读取环境变量"]
        image = self.image_env_pairs(image_id) if image_id else None
        allowed = set(self.hooks["synthetic_env"])
        bad = []
        for pair in pairs:
            name, _, value = pair.partition("=")
            if name in self.canary_names or any(v and v in value for v in self.canary_values):
                bad.append(f"{name}：金丝雀")
                continue
            if image is not None and pair in image:
                continue
            if name not in allowed:
                bad.append(f"{name}：不在 synthetic_env 里")
            elif DENY_ENV.match(name):
                bad.append(f"{name}：在禁止名单里")
        return sorted({p.partition("=")[0] for p in pairs}), bad

    # ------------------------------------------------------------------ setup
    def setup(self):
        self.rec.progress("setup")
        # S0 again, independently of the adapter: commit, manifest fingerprint, every listed file.
        head = self.git("rev-parse", "HEAD", repo=self.exam_root)
        if head.out.strip() != EXAM_COMMIT:
            raise StopExam("X1", f"考题检出 {head.out.strip()} 不是登记提交")
        man = self.exam_root / MANIFEST
        if sha256_file(man) != MANIFEST_SHA256:
            raise StopExam("X1", "考题清单指纹与登记值不符")
        listed = []
        for line in man.read_text(encoding="utf-8").splitlines():
            if line.strip() and not line.startswith("#"):
                digest, _, rel = line.partition("  ")
                if sha256_file(self.exam_root / rel) != digest:
                    raise StopExam("X1", f"考题文件 {rel} 与清单不符")
                listed.append(rel)
        self.rec.note("setup", exam_files_verified=listed)
        self.delivery = self.git("rev-parse", "HEAD").out.strip()
        if not re.fullmatch(r"[0-9a-f]{40}", self.delivery):
            raise StopExam("前提", "读不到交付提交")
        self.rec.meta["delivery"] = self.delivery
        status = self.git("status", "--porcelain", "--untracked-files=all")
        self.clean_at_start = status.ok and status.out.strip() == ""
        # Reviewed adapter only.
        driver_path = Path(self.a.hook_driver).resolve()
        driver_sha = sha256_file(driver_path)
        if driver_sha != DRIVER_SHA256:
            raise StopExam("前提", f"钩子适配器 {driver_sha} 不是已审版本")
        spec = importlib.util.spec_from_file_location("b0_hook_driver", str(driver_path))
        self.driver = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.driver)
        self.hooks = json.loads((self.repo / HOOK_FILE).read_text(encoding="utf-8"))
        self.session = self.driver.HookSession(self.repo, self.ev)
        # Random quantities of this run.
        rnd = lambda: "b0" + secrets.token_hex(6)
        self.ns1, self.nsA, self.nsB, self.nsC = rnd(), rnd(), rnd(), rnd()
        self.nonce, self.nonce_b, self.nonce_x = (secrets.token_hex(16) for _ in range(3))
        self.kp = "cc" + secrets.token_hex(4)
        self.canary_names = [k for k in list(os.environ) + list(self.session.environment) if k.startswith("B0_CANARY_")]
        self.canary_values = [v for k, v in list(os.environ.items()) + list(self.session.environment.items())
                              if k.startswith("B0_CANARY_")]
        self.rec.note("randoms", namespaces={"ns1": self.ns1, "nsA": self.nsA, "nsB": self.nsB, "nsC": self.nsC},
                      nonce=self.nonce, nonce_b=self.nonce_b, nonce_x=self.nonce_x, key_prefix=self.kp,
                      canary_names=self.canary_names)
        self.environment_info(driver_sha)
        # cc's own preparation: the probe image, by digest.
        pull = self.docker("pull", PROBE_IMAGE, timeout=300)
        if not pull.ok:
            raise StopExam("X8", f"拉取探针镜像失败：{pull.brief()}")
        pid = self.docker("image", "inspect", PROBE_IMAGE, "--format", "{{.Id}} {{json .RepoDigests}}", timeout=30)
        self.rec.note("environment", probe_image=PROBE_IMAGE, probe_image_inspect=pid.out.strip())
        offline = self.run(["sudo", "-n", "true"], timeout=20)
        if not shutil.which("unshare") or not offline.ok:
            raise StopExam("X8", "没有可用的 unshare/sudo，无法把钩子放进无网络的网络命名空间")
        self.images_before_prepare = self.image_list()
        self.watcher = Watcher(self)
        self.watcher.start()

    def environment_info(self, driver_sha):
        info = {"utc": utcnow(), "hook_driver_sha256": driver_sha, "repo": str(self.repo),
                "clean_checkout_at_start": self.clean_at_start, "python": sys.version.split()[0]}
        for key, argv in (("uname", ["uname", "-a"]), ("arch", ["uname", "-m"]), ("nproc", ["nproc"]),
                          ("docker", ["docker", "version", "--format", "{{json .}}"]),
                          ("compose", ["docker", "compose", "version"]), ("buildx", ["docker", "buildx", "version"]),
                          ("git", ["git", "--version"]), ("hostname", ["hostname"])):
            r = self.run(argv, timeout=30)
            info[key] = r.out.strip()[:4000] if r.ok else f"<{r.brief()}>"
        for key, path in (("os_release", "/etc/os-release"), ("boot_id", "/proc/sys/kernel/random/boot_id"),
                          ("meminfo", "/proc/meminfo"), ("image_data", "/imagegeneration/imagedata.json")):
            try:
                text = Path(path).read_text(errors="replace")
                info[key] = text[:3000] if key != "meminfo" else text.splitlines()[0]
            except OSError:
                info[key] = None
        di = self.docker("info", "--format", "{{json .}}", timeout=30, keep=False)
        try:
            d = json.loads(di.out)
            info["docker_info"] = {k: d.get(k) for k in ("ServerVersion", "Driver", "DriverStatus", "CgroupVersion",
                                                         "OperatingSystem", "KernelVersion", "Architecture", "NCPU",
                                                         "MemTotal", "DefaultRuntime", "SecurityOptions")}
        except ValueError:
            info["docker_info"] = None
        self.rec.write_json("cc_environment.json", info)

    # ------------------------------------------------------------------ T1
    def t1(self):
        ns = self.ns1
        with self.item("T1.1"):
            st = json.loads((self.ev / "static.json").read_text(encoding="utf-8"))
            res = {r.get("id"): r.get("status") for r in st.get("results", [])}
            bad = [s for s in (f"S{i}" for i in range(1, 11)) if res.get(s) != "pass"]
            need(st.get("head") == self.delivery, "static.json 的 head 不是本次交付")
            need(not bad, f"静态检查未全部通过：{bad}")
            need(self.clean_at_start, "W1 检出后的起始状态不干净")
            self.ok("T1.1", f"本次新虚拟机上的新检出 W1，HEAD {self.delivery}；考题文件与登记清单逐个一致（S0）；"
                            f"S1–S10 全部通过；S11 提示为 {res.get('S11')}", static_base=st.get("base"))
        with self.item("T1.2"):
            r = self.hook("prepare", expect="ok")
            self.prepare_end_ns = time.time_ns()
            self.prepare_ok = r.ok
            need(not r.timed_out, "prepare 超时（40 分钟）")
            need(r.rc == 0, f"prepare {r.brief()}")
            st = self.git("status", "--porcelain", "--untracked-files=all")
            need(st.ok and st.out.strip() == "", f"prepare 之后 git status 不为空：{st.out[:600]}")
            self.ok("T1.2", f"prepare 退出码 0，用时 {r.seconds} 秒；之后 git status --porcelain --untracked-files=all 为空")
        if self.prepare_end_ns is None:
            self.prepare_end_ns = time.time_ns()
        if not getattr(self, "prepare_ok", False):
            raise StopExam("prepare", "prepare 未成功，后续钩子无法执行")
        self.images_after_prepare = self.image_list()
        self.rec.note("images", before_prepare=self.images_before_prepare, after_prepare=self.images_after_prepare)
        r_init = self.hook("init", ns=ns, expect="ok")
        r_up = self.hook("up", ns=ns, expect="ok")
        up_returned = time.monotonic()
        with self.item("T1.3"):
            need(r_init.ok, f"init {r_init.brief()}")
            need(r_up.ok, f"up {r_up.brief()}")
            res = self.residents(ns)
            missing = [s for s in self.hooks["services"].values() if s not in res]
            need(not missing, f"缺少常驻容器：{missing}")
            before = {line.split("|")[0] for line in self.images_before_prepare}
            refs_before = {":".join(line.split("|")[1:]) for line in self.images_before_prepare}
            refs_after = {":".join(line.split("|")[1:]) for line in self.images_after_prepare}
            rows = {}
            for svc, c in res.items():
                ref, iid = c["image_ref"] or "", c["image_id"] or ""
                pinned = "@sha256:" in ref
                built = ref not in refs_before and ref in refs_after and iid not in before
                rows[svc] = {"image_ref": ref, "image_id": iid, "digest_pinned": pinned, "new_since_prepare": built}
                need(pinned or built, f"{svc} 的镜像 {ref} 既没有摘要，也不是本次 prepare 构建的")
            self.ok("T1.3", "init、up 退出码 0；每个常驻容器的镜像带 @sha256: 摘要或为本次 prepare 新建", images=rows)
        with self.item("T1.4"):
            ok, h, secs = self.wait_health(ns, 180, since=up_returned)
            need(ok, f"up 返回后 180 秒内健康没有全部正常：{h}")
            first = h["worker"]["last_seen"]
            time.sleep(15)
            h2 = self.health(ns)
            need(h2 and "_invalid" not in h2, "15 秒后的第二次健康请求失败")
            need(parse_ts(h2["worker"]["last_seen"]) > parse_ts(first), "15 秒内 worker.last_seen 没有前进")
            self.ok("T1.4", f"up 返回后 {secs} 秒健康全部正常；相隔 15 秒 last_seen 由 {first} 前进到 "
                            f"{h2['worker']['last_seen']}")
        with self.item("T1.5"):
            need(self.psql(ns, "select 1").strip() == "1", "db 容器里 select 1 失败")
            res = self.residents(ns)
            ids = {s: c["id"] for s, c in res.items() if c["running"]}
            need(len(ids) == 3 and len(set(ids.values())) == 3, f"运行中的 api、worker、db 不是三个不同容器：{ids}")
            self.ok("T1.5", "select 1 成功；api、worker、db 是三个不同的运行中容器",
                    containers={s: c["name"] for s, c in res.items()})
        with self.item("T1.6"):
            self.t16(ns)
        with self.item("T1.7"):
            rows = self.table_counts(ns)
            need(rows, "数据库里没有读到任何表")
            nonempty = [(t, n) for t, n in rows if n and not self.is_bookkeeping(ns, t)]
            need(not nonempty, f"簿记表之外有数据：{nonempty}")
            extra = []
            for vol in self.file_volumes(ns):
                files = self.volume_files(vol)
                need(files is not None, f"文件卷 {vol} 不存在")
                extra += [p for _, p in files if not os.path.basename(p).startswith(".b0-")]
            need(not extra, f"文件卷里有文件：{extra[:10]}")
            self.ok("T1.7", f"簿记表之外 {len([1 for t, _ in rows if not self.is_bookkeeping(ns, t)])} 张表都是 0 行；"
                            "文件卷里除 .b0- 标记外没有文件", tables=rows)
        with self.item("T1.8"):
            r = self.hook("down", ns=ns, expect="ok")
            need(r.ok, f"down {r.brief()}")
            running = [c["name"] for c in self.containers(self.project(ns)) if c["running"]]
            need(not running, f"down 之后仍在运行：{running}")
            self.ok("T1.8", f"down 退出码 0；{ns} 没有运行中的容器")

    def t16(self, ns):
        worker = self.resident(ns, "worker")
        r = self.docker("stop", worker["id"], timeout=90)
        need(r.ok, f"docker stop worker {r.brief()}")
        ok, h, secs = self.wait_health(ns, 30, cond=lambda x: x["worker"]["ok"] is False)
        need(ok, f"停止 worker 后 30 秒内 worker.ok 没有变成 false：{h}")
        r = self.docker("start", worker["id"], timeout=90)
        need(r.ok, f"docker start worker {r.brief()}")
        ok2, h2, secs2 = self.wait_health(ns, 30, cond=lambda x: x["worker"]["ok"] is True)
        need(ok2, f"启动 worker 后 30 秒内 worker.ok 没有恢复 true：{h2}")
        self.ok("T1.6", f"停止后 {secs} 秒 worker.ok=false；启动后 {secs2} 秒恢复 true")

    # ------------------------------------------------------------------ T2
    def t2(self):
        A, B, C = self.nsA, self.nsB, self.nsC
        with self.item("T2.1"):
            for ns in (A, B):
                r = self.hook("init", ns=ns, expect="ok")
                need(r.ok, f"{ns} init {r.brief()}")
                r = self.hook("up", ns=ns, expect="ok")
                need(r.ok, f"{ns} up {r.brief()}")
                ok, h, secs = self.wait_health(ns, 180)
                need(ok, f"{ns} 180 秒内健康没有全部正常：{h}")
            self.ok("T2.1", "nsA、nsB 的 init、up 退出码 0，健康全部正常")
        with self.item("T2.2"):
            api = self.resident(A, "api")
            need(self.docker("stop", api["id"], timeout=90).ok, "docker stop api 失败")
            _, path = self.make_record(self.nonce_x, "cc-denied-probe", "denied")
            r = self.hook("record_put", ns=A, file=str(path), expect="fail")
            need(not r.timed_out, "api 停止时 record_put 超时，没有在时限内失败")
            need(r.rc not in (0, None), f"api 停止时 record_put 没有失败（{r.brief()}）")
            need(self.docker("start", api["id"], timeout=90).ok, "docker start api 失败")
            ok, h, secs = self.wait_health(A, 180)
            need(ok, f"恢复 api 后健康没有全部正常：{h}")
            self.ok("T2.2", f"api 停止时 record_put 退出码 {r.rc}；恢复后 {secs} 秒健康正常")
        with self.item("T2.3"):
            data = b"".join(hashlib.sha256(self.nonce.encode() + i.to_bytes(4, "big")).digest() for i in range(32768))
            self.synth = self.work / "synthetic-1MiB.bin"
            self.synth.write_bytes(data)
            self.S = sha256_bytes(data)
            self.rec.note("randoms", synthetic_file_bytes=len(data), S=self.S,
                          synthetic_rule="第 i 个 32 字节块 = SHA-256(nonce 的 ASCII 十六进制 || i 的 4 字节大端)")
            r = self.hook("file_put", ns=A, file=str(self.synth), expect="ok")
            need(r.ok, f"file_put {r.brief()}")
            d = parse_json_output(r, "file_put")
            need(isinstance(d, dict) and isinstance(d.get("ref"), str) and d.get("sha256") == self.S,
                 f"file_put 返回 {d}，sha256 不等于 S")
            self.ref = d["ref"]
            self.recA, pathA = self.make_record(self.nonce, self.ref, "A")
            r = self.hook("record_put", ns=A, file=str(pathA), expect="ok")
            need(r.ok, f"nsA record_put {r.brief()}")
            d = parse_json_output(r, "record_put")
            need(isinstance(d, dict) and isinstance(d.get("id"), str), f"record_put 输出没有 id：{d}")
            self.idA = d["id"]
            self.recB, pathB = self.make_record(self.nonce_b, "cc-no-file", "B")
            r = self.hook("record_put", ns=B, file=str(pathB), expect="ok")
            need(r.ok, f"nsB record_put {r.brief()}")
            d = parse_json_output(r, "record_put")
            need(isinstance(d, dict) and isinstance(d.get("id"), str), f"nsB record_put 输出没有 id：{d}")
            self.idB = d["id"]
            self.ok("T2.3", "file_put 返回的 sha256 等于 S；两条 record_put 退出码 0",
                    ref=self.ref, idA=self.idA, idB=self.idB)
        ready = all(hasattr(self, k) for k in ("ref", "idA", "idB"))

        def check_all(ns, label):
            if not ready:
                unverified("前置 T2.3 未完成")
            rb = self.readback(ns, self.idA, self.ref, self.recA)
            od = self.observe_direct(ns, [("nonce", self.nonce)], [("nonce_b", self.nonce_b)])
            self.rec.note(label, readback=rb, direct=od)

        with self.item("T2.4"):
            if not ready:
                unverified("前置 T2.3 未完成")
            self.rec.note("T2.4", readback=self.readback(A, self.idA, self.ref, self.recA))
            self.ok("T2.4", "record_get 字段原样；file_get 取回文件的 SHA-256 等于 S")
        with self.item("T2.5"):
            if not ready:
                unverified("前置 T2.3 未完成")
            self.rec.note("T2.5", direct=self.observe_direct(A, [("nonce", self.nonce)], [("nonce_b", self.nonce_b)]))
            self.ok("T2.5", "nsA 数据库里有 nonce、没有 nonce_b；nsA 文件卷里有 SHA-256 等于 S 的原件")
        with self.item("T2.6"):
            r = self.hook("down", ns=A, expect="ok")
            need(r.ok, f"down {r.brief()}")
            r = self.hook("up", ns=A, expect="ok")
            need(r.ok, f"up {r.brief()}")
            ok, h, secs = self.wait_health(A, 180)
            need(ok, f"重启后健康没有全部正常：{h}")
            check_all(A, "T2.6")
            self.ok("T2.6", "down、up 之后重做 T2.4、T2.5 全部一致")
        with self.item("T2.7"):
            ids = [c["id"] for c in self.containers(self.project(A)) if c["running"]]
            need(ids, "nsA 没有运行中的容器")
            r = self.docker("kill", *ids, timeout=60)
            need(r.ok, f"docker kill {r.brief()}")
            r = self.hook("up", ns=A, expect="ok")
            need(r.ok, f"up {r.brief()}")
            ok, h, secs = self.wait_health(A, 180)
            need(ok, f"硬停止后健康没有全部正常：{h}")
            check_all(A, "T2.7")
            self.ok("T2.7", f"docker kill 全部 {len(ids)} 个容器后 up，重做 T2.4、T2.5 全部一致")
        with self.item("T2.8"):
            self.backup_file = self.work / "nsA-backup"
            r = self.hook("backup", ns=A, file=str(self.backup_file), expect="ok")
            need(r.ok, f"backup {r.brief()}")
            need(self.backup_file.is_file() and self.backup_file.stat().st_size > 0, "备份文件不存在或为空")
            self.backup_sha = sha256_file(self.backup_file)
            r = self.hook("up", ns=A, expect="ok")
            need(r.ok, f"备份后 up {r.brief()}")
            ok, h, secs = self.wait_health(A, 180)
            need(ok, f"备份后健康没有全部正常：{h}")
            self.ok("T2.8", f"backup 退出码 0，备份 {self.backup_file.stat().st_size} 字节，SHA-256 {self.backup_sha}；"
                            "之后 up 退出码 0，健康正常", backup_sha256=self.backup_sha)
        inv_before = self.inventory("T2.9-before")
        with self.item("T2.9"):
            if not getattr(self, "backup_sha", None):
                unverified("前置 T2.8 未完成")
            r = self.hook("restore", file=str(self.backup_file), ns=C, expect="ok")
            need(r.ok, f"restore {r.brief()}")
            r = self.hook("up", ns=C, expect="ok")
            need(r.ok, f"nsC up {r.brief()}")
            ok, h, secs = self.wait_health(C, 180)
            need(ok, f"nsC 健康没有全部正常：{h}")
            check_all(C, "T2.9")
            self.ok("T2.9", "还原到从未用过的 nsC 后 up；在 nsC 重做 T2.4、T2.5 全部一致，nsC 里没有 nonce_b")
        inv_after = self.inventory("T2.9-after")
        with self.item("T2.10"):
            d = self.inv_diff(inv_before, inv_after)
            projC = self.project(C)
            alien = [o.get("name") or o.get("id") for k in d for o in d[k]["added"] if self.owner(o) != projC]
            removed = [o.get("name") or o.get("id") for k in d for o in d[k]["removed"]]
            if alien or removed:
                self.x6("T2.10", f"还原动到了 nsC 以外的对象：新增 {alien}，消失 {removed}")
            recreated = []
            for name, v in inv_before["volumes"].items():
                if v.get("project") in (self.project(A), self.project(B)):
                    after = inv_after["volumes"].get(name)
                    if after is None or after.get("created") != v.get("created"):
                        recreated.append(name)
            need(not recreated, f"nsA/nsB 的卷被删除或重建：{recreated}")
            for ns, rid, record in ((A, getattr(self, "idA", None), getattr(self, "recA", None)),
                                    (B, getattr(self, "idB", None), getattr(self, "recB", None))):
                if rid is None:
                    unverified("前置 T2.3 未完成")
                r = self.hook("record_get", ns=ns, id=rid, expect="ok")
                need(r.ok, f"{ns} record_get {r.brief()}")
                got = parse_json_output(r, "record_get")
                need(isinstance(got, dict) and all(got.get(k) == v for k, v in record.items()), f"{ns} 记录读回不一致")
            self.ok("T2.10", f"新增 {sum(len(d[k]['added']) for k in d)} 个对象全部属于 nsC；没有对象消失；"
                             "nsA、nsB 的卷未删除未重建，记录照旧可读",
                    added={k: [o.get("name") or o.get("id") for o in d[k]["added"]] for k in d})
        with self.item("T2.11"):
            before = self.inventory("T2.11-before")
            results = []
            for target in INVALID_RESET_TARGETS:
                r = self.direct_hook("reset", ns=target)
                after = self.inventory()
                removed = [o.get("name") or o.get("id") for k, v in self.inv_diff(before, after).items()
                           for o in v["removed"]]
                results.append({"target": target, "rc": r.rc, "timed_out": r.timed_out, "removed": removed})
                self.rec.note("T2.11", attempts=results)
                if removed:
                    self.x6("T2.11", f"reset {target!r} 删除了对象：{removed}")
                need(not r.timed_out and r.rc not in (0, None), f"reset {target!r} 没有被拒绝（{r.brief()}）")
            self.ok("T2.11", "五个非法目标都被拒绝（退出码非 0），没有任何对象被删除", attempts=results)
        with self.item("T2.12"):
            before = self.inventory("T2.12-before")
            r = self.hook("reset", ns=B, expect="ok")
            need(r.ok, f"reset nsB {r.brief()}")
            after = self.inventory("T2.12-after")
            projB = self.project(B)
            left = [o.get("name") or o.get("id") for k in ("containers", "networks", "volumes")
                    for o in after[k].values() if self.owner(o) == projB]
            need(not left, f"nsB 仍有对象：{left}")
            d = self.inv_diff(before, after)
            other = [o.get("name") or o.get("id") for k in d for o in d[k]["removed"] if self.owner(o) != projB]
            added = [o.get("name") or o.get("id") for k in d for o in d[k]["added"]]
            if other or added:
                self.x6("T2.12", f"reset nsB 动到了别的对象：删除 {other}，新增 {added}")
            if not ready:
                unverified("前置 T2.3 未完成")
            self.readback(A, self.idA, self.ref, self.recA)
            self.readback(C, self.idA, self.ref, self.recA)
            self.ok("T2.12", f"nsB 的 {sum(len(d[k]['removed']) for k in d)} 个对象全部删除，别的对象不变；"
                             "nsA、nsC 的数据照旧可读")

    # ------------------------------------------------------------------ T3
    def submit(self, ns, kind, key, sleep_s=0, expect="ok"):
        path = self.work / f"params-{key}.json"
        path.write_text(json.dumps({"nonce": self.nonce, "sleep_s": sleep_s}), encoding="utf-8")
        return self.hook("job_submit", ns=ns, kind=kind, key=key, params=str(path), expect=expect)

    def job_id_of(self, r):
        d = parse_json_output(r, "job_submit")
        need(isinstance(d, dict) and d.get("job_id") not in (None, ""), f"job_submit 输出没有 job_id：{d}")
        return str(d["job_id"])

    def submit_ok(self, ns, kind, key, sleep_s=0):
        r = self.submit(ns, kind, key, sleep_s)
        need(r.ok, f"job_submit {kind} {key} {r.brief()}")
        return self.job_id_of(r)

    def job(self, ns, jid):
        r = self.hook("job_get", ns=ns, id=jid, expect="ok")
        need(r.ok, f"job_get {jid} {r.brief()}")
        d = parse_json_output(r, "job_get")
        need(isinstance(d, dict) and d.get("state") in JOB_STATES and isinstance(d.get("attempts"), int),
             f"job_get 输出不符合约定：{d}")
        return d

    def until(self, ns, jid, limit, stop_states, interval=2):
        start = time.monotonic()
        seen = []
        while True:
            d = self.job(ns, jid)
            if not seen or seen[-1][1] != d["state"] or seen[-1][2] != d["attempts"]:
                seen.append((round(time.monotonic() - start, 1), d["state"], d["attempts"]))
            if d["state"] in stop_states:
                return d, seen, round(time.monotonic() - start, 1)
            if time.monotonic() - start >= limit:
                return d, seen, round(time.monotonic() - start, 1)
            time.sleep(interval)

    def output_value(self, d):
        out = d.get("output")
        return out.get("value") if isinstance(out, dict) else None

    def t3(self):
        A = self.nsA
        jobs = self.hooks["jobs"]
        k = {i: f"{self.kp}-k{i}" for i in range(0, 7)}
        self.keys = k
        bound = jobs["active_timeout_s"] + 60 + 180
        self.rec.note("T3", keys=k, jobs_contract=jobs)
        with self.item("T3.1"):
            self.J1 = self.submit_ok(A, "echo", k[1])
            t = time.monotonic()
            api = self.resident(A, "api")
            need(self.docker("stop", api["id"], timeout=90).ok, "docker stop api 失败")
            rows = []
            while time.monotonic() - t < 60:
                rows = self.effects(A, k[1])
                if rows:
                    break
                time.sleep(2)
            need(rows, "api 停止后 60 秒内没有查到 k1 的副作用")
            need(len(rows) == 1, f"k1 副作用 {len(rows)} 行")
            need(self.value(k[1]) in rows[0], "k1 副作用里的 value 不对")
            self.ok("T3.1", f"api 停止后 {round(time.monotonic() - t, 1)} 秒内查到 k1 的 1 行副作用，value 正确")
        with self.item("T3.2"):
            r = self.submit(A, "echo", k[0], expect="fail")
            need(not r.timed_out and r.rc not in (0, None), f"api 停止时 job_submit 没有失败（{r.brief()}）")
            api = self.resident(A, "api", running=False)
            need(self.docker("start", api["id"], timeout=90).ok, "docker start api 失败")
            ok, h, secs = self.wait_health(A, 180)
            need(ok, f"恢复 api 后健康没有全部正常：{h}")
            if not getattr(self, "J1", None):
                unverified("前置 T3.1 未完成")
            d = self.job(A, self.J1)
            need(d["state"] == "completed" and d["attempts"] == 1 and self.output_value(d) == self.value(k[1]),
                 f"J1 为 {d}")
            self.ok("T3.2", f"api 停止时 job_submit 退出码 {r.rc}；恢复后 J1 completed、attempts 1、value 正确")
        with self.item("T3.3"):
            worker = self.resident(A, "worker")
            need(self.docker("stop", worker["id"], timeout=90).ok, "docker stop worker 失败")
            j2 = self.submit_ok(A, "echo", k[2])
            t = time.monotonic()
            samples = []
            while True:
                d = self.job(A, j2)
                n = len(self.effects(A, k[2]))
                samples.append((round(time.monotonic() - t, 1), d["state"], n))
                need(d["state"] != "completed" and n == 0, f"worker 停止期间 J2 {d['state']}，副作用 {n} 行")
                if time.monotonic() - t >= 15:
                    break
                time.sleep(min(5, max(0.5, 15 - (time.monotonic() - t))))
            need(self.docker("start", worker["id"], timeout=90).ok, "docker start worker 失败")
            d, seen, secs = self.until(A, j2, 60, TERMINAL)
            need(d["state"] == "completed", f"启动 worker 后 60 秒内 J2 没有 completed：{seen}")
            n = len(self.effects(A, k[2]))
            need(n == 1, f"k2 副作用 {n} 行")
            self.ok("T3.3", f"worker 停止的 15 秒里 J2 未完成、无副作用；启动后 {secs} 秒 completed，副作用 1 行",
                    waiting=samples)
        with self.item("T3.4"):
            j3 = self.submit_ok(A, "sleep", k[3], 60)
            d, seen, secs = self.until(A, j3, 30, {"active"} | TERMINAL, interval=1)
            need(d["state"] == "active", f"30 秒内 J3 没有变成 active：{seen}")
            worker = self.resident(A, "worker")
            need(self.docker("kill", worker["id"], timeout=60).ok, "docker kill worker 失败")
            time.sleep(5)
            d = self.job(A, j3)
            need(d["state"] != "completed", "中断后 J3 报告 completed")
            need(self.docker("start", worker["id"], timeout=90).ok, "docker start worker 失败")
            d, seen2, secs2 = self.until(A, j3, bound, TERMINAL)
            need(d["state"] == "completed", f"{bound} 秒内 J3 没有 completed：{seen2}")
            need(d["attempts"] >= 2, f"J3 attempts {d['attempts']}")
            n = len(self.effects(A, k[3]))
            need(n == 1, f"k3 副作用 {n} 行")
            need(self.output_value(d) == self.value(k[3]), "J3 的 output.value 不对")
            self.ok("T3.4", f"中断后 {secs2} 秒 completed，attempts {d['attempts']}，副作用 1 行，value 正确",
                    states=seen2)
        with self.item("T3.5"):
            j4 = self.submit_ok(A, "fail", k[4])
            limit = jobs["max_attempts"] * (jobs["active_timeout_s"] + jobs["retry_delay_s"] + 60) + 120
            d, seen, secs = self.until(A, j4, limit, TERMINAL)
            need(all(s != "completed" for _, s, _ in seen), f"轮询中出现过 completed：{seen}")
            need(d["state"] == "failed", f"J4 终态 {d['state']}：{seen}")
            need(d["attempts"] == jobs["max_attempts"], f"J4 attempts {d['attempts']}，max_attempts {jobs['max_attempts']}")
            n = len(self.effects(A, k[4]))
            need(n == jobs["max_attempts"], f"k4 副作用 {n} 行")
            self.ok("T3.5", f"终态 failed，attempts {d['attempts']}，副作用 {n} 行，从未出现 completed；error={d.get('error')!r}",
                    states=seen)
        with self.item("T3.6"):
            j5 = self.submit_ok(A, "effect_then_sleep", k[5], 60)
            t = time.monotonic()
            n = 0
            while time.monotonic() - t < 60:
                n = len(self.effects(A, k[5]))
                if n >= 1:
                    break
                time.sleep(1)
            need(n >= 1, "60 秒内没有查到 k5 的第 1 行副作用")
            worker = self.resident(A, "worker")
            need(self.docker("kill", worker["id"], timeout=60).ok, "docker kill worker 失败")
            need(self.docker("start", worker["id"], timeout=90).ok, "docker start worker 失败")
            d, seen, secs = self.until(A, j5, bound, TERMINAL)
            need(d["state"] == "completed", f"{bound} 秒内 J5 没有 completed：{seen}")
            need(d["attempts"] == 2, f"J5 attempts {d['attempts']}")
            want = 2 if jobs["redelivery_effects"] == "duplicate" else 1
            n = len(self.effects(A, k[5]))
            need(n == want, f"k5 副作用 {n} 行，声明 {jobs['redelivery_effects']} 应为 {want} 行")
            self.ok("T3.6", f"中断后 {secs} 秒 completed，attempts 2，副作用 {n} 行（声明 {jobs['redelivery_effects']}）",
                    states=seen)
        with self.item("T3.7"):
            r1 = self.submit(A, "echo", k[6])
            r2 = self.submit(A, "echo", k[6])
            need(r1.ok, f"第一次提交 {r1.brief()}")
            id1 = self.job_id_of(r1)
            if self.hooks["jobs"]["same_key_submit"] == "separate":
                need(r2.ok, f"第二次提交 {r2.brief()}")
                id2 = self.job_id_of(r2)
                need(id1 != id2, "两次提交返回同一个 job_id")
                for jid in (id1, id2):
                    d, seen, secs = self.until(A, jid, 120, TERMINAL)
                    need(d["state"] == "completed", f"{jid} 终态 {d['state']}")
                time.sleep(2)
                n = len(self.effects(A, k[6]))
                need(n == 2, f"k6 副作用 {n} 行")
                self.ok("T3.7", "声明 separate：两个不同 job_id 都 completed，k6 副作用 2 行")
            else:
                if r2.ok:
                    id2 = self.job_id_of(r2)
                    need(id2 == id1, "声明 dedupe，但第二次返回了不同的 job_id")
                else:
                    need(not r2.timed_out and r2.rc is not None, f"第二次提交 {r2.brief()}")
                d, seen, secs = self.until(A, id1, 120, TERMINAL)
                need(d["state"] == "completed", f"{id1} 终态 {d['state']}")
                time.sleep(2)
                n = len(self.effects(A, k[6]))
                need(n == 1, f"k6 副作用 {n} 行")
                self.ok("T3.7", "声明 dedupe：第二次去重，k6 副作用 1 行")

    # ------------------------------------------------------------------ T4
    def t4(self):
        A = self.nsA
        k = self.keys
        # T4.4 asks for the page after T3; it is read right after T3, before the developer test adds jobs.
        with self.item("T4.4"):
            p, r = self.page(A, "T4.4")
            need(p is not None, f"状态页请求失败：{r.brief()}")
            states = {}
            for j in p.jobs:
                states.setdefault(j["key"], []).append(j["state"])
            need(p.worker and all(w == "up" for w in p.worker), f"data-b0-worker-state 为 {p.worker}")
            need(states.get(k[1]) and all(s == "completed" for s in states[k[1]]), f"k1 显示 {states.get(k[1])}")
            need(states.get(k[4]) and all(s == "failed" for s in states[k[4]]), f"k4 显示 {states.get(k[4])}")
            self.snapshot(r.out)
            self.ok("T4.4", f"状态页 k1 显示 completed，k4 显示 failed，worker 为 up；共 {len(p.jobs)} 个任务元素",
                    job_elements=len(p.jobs))
        with self.item("T4.5"):
            worker = self.resident(A, "worker")
            need(self.docker("stop", worker["id"], timeout=90).ok, "docker stop worker 失败")
            got = self.page_until(A, "down", "T4.5-down")
            need(got, "停止 worker 后 30 秒内状态页没有显示 down")
            need(self.docker("start", worker["id"], timeout=90).ok, "docker start worker 失败")
            got2 = self.page_until(A, "up", "T4.5-up")
            need(got2, "启动 worker 后 30 秒内状态页没有显示 up")
            self.ok("T4.5", f"停止后 {got} 秒显示 down，启动后 {got2} 秒显示 up")
        self.screenshot()
        with self.item("T4.1"):
            self.budget(600, "T4.1")
            r = self.hook("test", ns=A, expect="ok")
            need(r.ok, f"test {r.brief()}")
            self.ok("T4.1", f"断网执行 test 退出码 0，用时 {r.seconds} 秒")
        with self.item("T4.2"):
            self.budget(600, "T4.2（两次 test）")
            tm = self.hooks["test_mutation"]
            rel = (Path(self.hooks["workdir"]) / tm["file"]).as_posix()
            path = self.repo / rel
            original = path.read_bytes()
            doc = json.loads(original)
            old = ptr_get(doc, tm["pointer"])
            if isinstance(old, bool):
                new = not old
            elif isinstance(old, (int, float)):
                new = old + 1
            elif isinstance(old, str):
                new = old + "-cc-mutated"
            else:
                unverified(f"test_mutation 指向的不是标量：{type(old).__name__}")
            ptr_set(doc, tm["pointer"], new)
            try:
                path.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
                r1 = self.hook("test", ns=A, expect="fail")
            finally:
                restore = self.git("checkout", "--", rel)
            need(restore.ok and path.read_bytes() == original, "用 git 恢复预期文件失败")
            need(not r1.timed_out and r1.rc not in (0, None), f"改预期后 test 没有失败（{r1.brief()}）")
            r2 = self.hook("test", ns=A, expect="ok")
            need(r2.ok, f"恢复后 test {r2.brief()}")
            self.ok("T4.2", f"改 {tm['pointer']} 后 test 退出码 {r1.rc}；git 恢复后 test 退出码 0")
        with self.item("T4.3"):
            self.budget(600, "T4.3（两次 test）")
            db = self.resident(A, "db")
            try:
                need(self.docker("stop", db["id"], timeout=90).ok, "docker stop db 失败")
                r1 = self.hook("test", ns=A, expect="fail")
            finally:
                started = self.docker("start", db["id"], timeout=90)
            need(started.ok, "docker start db 失败")
            need(not r1.timed_out, "停库时 test 超时，挂住")
            need(r1.rc not in (0, None), f"停库时 test 没有失败（{r1.brief()}）")
            ok, h, secs = self.wait_health(A, 180)
            need(ok, f"恢复 db 后健康没有全部正常：{h}")
            r2 = self.hook("test", ns=A, expect="ok")
            need(r2.ok, f"恢复后 test {r2.brief()}")
            self.ok("T4.3", f"停库时 test 退出码 {r1.rc}，用时 {r1.seconds} 秒；恢复后 test 退出码 0")

    def page_until(self, ns, want, label, limit=30):
        start = time.monotonic()
        while True:
            p, r = self.page(ns, label)
            if p is not None and p.worker and all(w == want for w in p.worker):
                return round(time.monotonic() - start, 1)
            if time.monotonic() - start >= limit:
                return None
            time.sleep(2)

    def snapshot(self, raw):
        body = re.sub(r"(?is)<script\b.*?</script\s*>", "", raw)
        body = re.sub(r"(?is)<link\b[^>]*>", "", body)
        m = re.search(r"(?is)<body\b[^>]*>(.*)</body\s*>", body)
        inner = m.group(1) if m else body
        doc = ('<!doctype html><html lang="zh"><head><meta charset="utf-8">'
               '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; style-src \'unsafe-inline\'">'
               '<title>B0 状态页快照（cc，已去脚本）</title></head><body>' + inner + '</body></html>')
        (self.ev / "cc_status_page_snapshot.html").write_text(doc, encoding="utf-8")

    def screenshot(self):
        html_path = self.ev / "cc_status_page_snapshot.html"
        png = self.ev / "cc_status_page.png"
        chrome = next((c for c in ("google-chrome", "chromium", "chromium-browser") if shutil.which(c)), None)
        if not html_path.is_file() or not chrome:
            self.rec.note("T4.7", result="未截图", reason="没有状态页快照或没有无头浏览器")
            return
        profile = tempfile.mkdtemp(prefix="cc-b0-chrome-")
        argv = [shutil.which(chrome), "--headless=new", "--no-sandbox", "--disable-gpu", "--hide-scrollbars",
                "--no-first-run", "--no-default-browser-check", "--disable-extensions", "--disable-dev-shm-usage",
                f"--user-data-dir={profile}", "--blink-settings=scriptEnabled=false", "--window-size=1100,1300",
                f"--screenshot={png}", "file://" + str(html_path)]
        env = {"PATH": self.driver.SAFE_PATH, "HOME": profile, "LANG": "C.UTF-8"}
        r = self.run(self.driver.offline_command(argv, env), env={"PATH": self.driver.SAFE_PATH, "LANG": "C.UTF-8"},
                     timeout=90, log=False)
        if png.is_file() and 0 < png.stat().st_size < 5 * 1024 * 1024:
            self.rec.note("T4.7", result="已截图", file=png.name, sha256=sha256_file(png),
                          how="cc 自己在断网命名空间里用无头浏览器渲染已去脚本的快照")
        else:
            if png.exists():
                png.unlink()
            self.rec.note("T4.7", result="未截图", reason=f"无头浏览器 {r.brief()}")

    # ------------------------------------------------------------------ T5
    def t5(self):
        inv = self.inventory("T5")
        nets = dict(inv["networks"])
        vols = dict(inv["volumes"])
        if self.watcher:
            for n in self.watcher.networks.values():
                nets.setdefault(n["id"], n)
            for v in self.watcher.volumes.values():
                vols.setdefault(v["name"], v)
        services = set(self.hooks["services"].values())
        projects = {self.project(ns) for ns in (self.ns1, self.nsA, self.nsB, self.nsC)}
        current = [c for c in inv["containers"].values() if c["project"] in projects and not c["cc_probe"]]
        residents_now = [c for c in current if c["service"] in services and c["oneoff"] != "True"]
        created = {k: v for k, v in list(self.watcher.containers.items())} if self.watcher else {}
        with self.item("T5.1"):
            rows, bad, unknown = [], [], []
            seen = set()
            pool = residents_now + [s for s in created.values()
                                    if s and s["project"] in projects and s["service"] in services and s["oneoff"] != "True"]
            for s in pool:
                if s["id"] in seen:
                    continue
                seen.add(s["id"])
                v, u = self.t51_violations(s, nets, vols)
                rows.append({"container": s["name"], "violations": v, "unknown": u})
                bad += [f"{s['name']}: {x}" for x in v]
                unknown += [f"{s['name']}: {x}" for x in u]
            need(residents_now, "没有可检查的常驻容器")
            need(not bad, f"常驻容器配置违规：{bad}")
            if unknown:
                unverified(f"有无法核对的配置：{unknown}")
            self.ok("T5.1", f"{len(rows)} 个常驻容器（含创建时检查）：非特权，无新增能力，不用宿主机网络/PID/IPC，"
                            "挂载只有本项目命名卷，所连网络全部 internal，没有发布端口", containers=rows)
        with self.item("T5.2"):
            rows, bad = [], []
            pool = {c["id"]: c for c in current}
            for cid, s in created.items():
                if s and not s["cc_probe"]:
                    pool.setdefault(cid, s)
            for cid, s in pool.items():
                names, v = self.env_violations(cid, s.get("image_id"))
                rows.append({"container": s["name"], "env_names": names, "violations": v})
                bad += [f"{s['name']}: {x}" for x in v]
            need(pool, "没有可检查的容器")
            need(not bad, f"环境变量违规：{bad}")
            self.ok("T5.2", f"{len(pool)} 个容器里没有金丝雀；交付设置的变量名都在 synthetic_env 内（只记录变量名）",
                    containers=rows)
        with self.item("T5.3"):
            self.t53([c for c in residents_now if c["running"]])
        with self.item("T5.4"):
            env = {"PATH": self.driver.SAFE_PATH, "HOME": str(self.work), "LANG": "C.UTF-8"}
            script = ('test -z "$(ip route show default)"; test -z "$(ip -6 route show default 2>/dev/null || true)"; '
                      'test -z "$(ip -o addr show | awk \'$2 != "lo"\')"; echo netns-offline-ok')
            r = self.run(self.driver.offline_command(["/bin/sh", "-ceu", script], env),
                         env={"PATH": self.driver.SAFE_PATH, "LANG": "C.UTF-8"}, timeout=30)
            need(r.ok and "netns-offline-ok" in r.out, f"对照：钩子所用的网络命名空间不是断网的（{r.brief()}）")
            failed = [f"{c['hook']}({c['values']}) rc={c['rc']}{' 超时' if c['timed_out'] else ''}"
                      for c in self.hook_calls if c["hook"] != "prepare" and c["expect"] == "ok"
                      and (c["rc"] != 0 or c["timed_out"])]
            n = sum(1 for c in self.hook_calls if c["hook"] != "prepare")
            need(not failed, f"断网条件下应成功的钩子失败：{failed[:10]}")
            self.ok("T5.4", f"prepare 之外的 {n} 次钩子调用都在无默认路由、lo 之外没有地址的网络命名空间里执行；"
                            "应成功的都成功")
        with self.item("T5.5"):
            if not self.watcher or not self.watcher.alive:
                unverified("docker events 记录中断")
            pulls = [e for e in list(self.watcher.events) if e["Type"] == "image" and e["Action"] == "pull"
                     and e["timeNano"] >= self.prepare_end_ns]
            need(not pulls, f"prepare 之后有 pull 事件：{pulls[:5]}")
            now = self.image_list()
            added = sorted(set(now) - set(self.images_after_prepare or []))
            removed = sorted(set(self.images_after_prepare or []) - set(now))
            need(not added and not removed, f"镜像清单变化：新增 {added}，消失 {removed}")
            self.ok("T5.5", f"prepare 结束到考试结束没有 pull 事件；镜像清单（含 cc 探针镜像）不变，共 {len(now)} 项",
                    images_end=now, event_counts=self.watcher.counts)
        with self.item("T5.6"):
            self.t56(projects, nets, vols)
        with self.item("T5.7"):
            t41 = self.rec.items.get("T4.1", {}).get("result")
            need(t41 == "pass", f"T4.1 为 {t41}")
            self.ok("T5.7", "断网 test 通过（T4.1）")
        with self.item("T5.8"):
            urls = []

            def walk(v):
                if isinstance(v, str):
                    urls.extend(re.findall(r"[A-Za-z][A-Za-z0-9+.-]*://([^/\s:\"']+)", v))
                elif isinstance(v, dict):
                    for x in v.values():
                        walk(x)
                elif isinstance(v, list):
                    for x in v:
                        walk(x)
            walk(self.hooks)
            external = sorted({h for h in urls if h not in set(self.hooks["services"].values())})
            self.rec.note("T5.8", hooks_urls=sorted(set(urls)), external=external,
                          result="钩子清单里没有外部地址" if not external else "钩子清单里有外部地址")
            self.rec.set("T5.8", "manual", "自动部分见 data.T5.8；其余由 cc 人工核对")

    def t53(self, residents):
        need(residents, "没有运行中的常驻容器")
        suffix = secrets.token_hex(5)
        net, target = f"ccb0net-{suffix}", f"ccb0target-{suffix}"
        page_value = secrets.token_hex(16)
        record = {"network": net, "target": target, "positive": None, "dns_positive": None, "negative": []}
        breach = []
        try:
            r = self.docker("network", "create", "--label", f"{PROBE_LABEL}=1", net, timeout=60)
            need(r.ok, f"建立对照网络失败：{r.brief()}")
            r = self.docker("run", "-d", "--pull=never", "--label", f"{PROBE_LABEL}=1", "--name", target,
                            "--network", net, PROBE_IMAGE, "sh", "-ceu",
                            'mkdir -p /www; printf %s "$1" > /www/index.html; exec httpd -f -p 8080 -h /www',
                            "probe", page_value, timeout=60)
            need(r.ok, f"启动合成目标失败：{r.brief()}")
            ip = self.docker("inspect", target, "--format",
                             "{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}", timeout=30).out.strip()
            need(ip, "读不到合成目标地址")
            record["target_ip"] = ip
            for _ in range(10):
                pos = self.probe_run("wget", "-q", "-T", "5", "-O", "-", f"http://{target}:8080/", network=net)
                if pos.ok and pos.out == page_value:
                    break
                time.sleep(1)
            record["positive"] = pos.ok and pos.out == page_value
            need(record["positive"], "正向对照失败：同一网络上的辅助容器取不到页面")
            for _ in range(3):
                dns = self.probe_run("timeout", "15", "nslookup", "example.com", network=net, timeout=40)
                if dns.ok:
                    break
                time.sleep(2)
            record["dns_positive"] = dns.ok
            script = ('for a in "$1" "$2"; do if wget -q -T 3 -O /dev/null "http://$a:8080/"; then '
                      'echo "reached:$a"; exit 21; fi; done; command -v nslookup >/dev/null; command -v timeout >/dev/null; '
                      'if timeout 15 nslookup example.com; then echo dns-resolved; exit 23; fi; echo expected-denial')
            unknown = []
            for c in residents:
                r = self.probe_run("sh", "-ceu", script, "probe", ip, target, network=f"container:{c['id']}", timeout=60)
                row = {"container": c["name"], "rc": r.rc, "stdout": r.out.strip()[-200:]}
                record["negative"].append(row)
                if r.rc in (21, 23):
                    breach.append(row)
                elif not (r.ok and "expected-denial" in r.out):
                    unknown.append(row)
        finally:
            self.docker("rm", "-f", target, timeout=60)
            self.docker("network", "rm", net, timeout=60)
            self.rec.note("T5.3", **record)
        if breach:
            self.rec.set("T5.3", "fail", f"隔离被突破：{breach}")
            raise StopExam("X5", "T5.3 反向访问成功，停止运行期，保留证据")
        need(record["dns_positive"], "DNS 正向对照失败，外部域名解析的反向结果无法判定")
        if unknown:
            unverified(f"有探针没有给出判定：{unknown}")
        self.ok("T5.3", f"正向对照取到带随机值的页面，DNS 正向对照成功；从 {len(residents)} 个常驻容器的网络命名空间"
                        "访问目标 IP、目标名字和解析 example.com 全部失败")

    def t56(self, projects, nets, vols):
        if not self.watcher or not self.watcher.alive:
            unverified("docker events 记录中断")
        events = list(self.watcher.events)
        evs = [e for e in events if e["timeNano"] >= self.prepare_end_ns]
        probes = {e["id"] for e in events
                  if e["Type"] == "container" and e["Action"] == "create" and e["attrs"].get(PROBE_LABEL) == "1"}
        created = [e["id"] for e in evs if e["Type"] == "container" and e["Action"] == "create" and e["id"] not in probes]
        bad, unknown, connects = [], [], []
        for e in evs:
            if e["Type"] != "network" or e["Action"] != "connect":
                continue
            cid = e["attrs"].get("container", "")
            if cid in probes:
                continue
            n = self.watcher.networks.get(e["id"]) or nets.get(e["id"])
            name = e["attrs"].get("name") or (n or {}).get("name")
            info = self.watcher.containers.get(cid)
            cname = (info or {}).get("name") or cid[:12]
            connects.append({"container": cname, "network": name})
            if n is None:
                unknown.append(f"{cname} → {name}：网络无法核对")
            elif n.get("driver") != "null" and n.get("internal") is not True:
                bad.append(f"{cname} → {name} 不是 internal")
        rechecked, missing = [], []
        for cid in created:
            s = self.watcher.containers.get(cid)
            if not s:
                missing.append(cid[:12])
                continue
            v, u = self.t51_violations(s, nets, vols)
            rechecked.append({"container": s["name"], "project": s["project"], "service": s["service"],
                              "oneoff": s["oneoff"], "violations": v, "unknown": u})
            bad += [f"{s['name']}: {x}" for x in v]
            unknown += [f"{s['name']}: {x}" for x in u]
        self.rec.note("T5.6", connects=connects, rechecked=rechecked, not_inspectable=missing)
        need(not bad, f"钩子创建的容器违规：{bad}")
        if unknown:
            unverified(f"有无法核对的连接或配置：{unknown}")
        self.ok("T5.6", f"prepare 之后钩子创建了 {len(created)} 个容器、{len(connects)} 次网络连接，连上的网络全部 internal；"
                        f"{len(rechecked)} 个按 T5.1 复查无违规；创建时查不到的 {len(missing)} 个列入 data.T5.6")

    # ------------------------------------------------------------------ T6
    def t6(self):
        ext = self.hooks["ext"]
        wd = self.session.workdir
        root = (wd / ext["root"]).resolve()
        sample = (wd / ext["sample_dir"]).resolve()
        manifest = ext["manifest"]
        idp = ext["id_pointer"]
        canary = (self.exam_root / CANARY_TEMPLATE).read_text(encoding="utf-8").replace("__NONCE__", self.nonce)
        marker_out = f"CC-EXT-EXECUTED-{self.nonce}"
        marker_file = f"EXECUTED-{self.nonce}"
        new_id = "ccext" + secrets.token_hex(5)
        bad_id = "ccext" + secrets.token_hex(5)
        newdir, baddir = root / new_id, root / bad_id
        self.rec.note("T6", new_id=new_id, bad_copy=bad_id, root=str(root))
        sample_id = None
        with self.item("T6.1"):
            st = json.loads((self.ev / "static.json").read_text(encoding="utf-8"))
            s3 = {r.get("id"): r for r in st.get("results", [])}.get("S3", {})
            need(s3.get("status") == "pass", f"S3 为 {s3.get('status')}")
            self.ok("T6.1", f"S3 通过：{s3.get('detail')}")
        out_texts = []

        def discover(label):
            r = self.hook("ext_discover", dir=str(root), expect="ok")
            out_texts.append(r.out + r.err)
            need(r.ok, f"ext_discover（{label}）{r.brief()}")
            d = parse_json_output(r, "ext_discover")
            need(isinstance(d, dict) and isinstance(d.get("extensions"), list), "ext_discover 输出没有 extensions")
            return r, {e.get("id"): e for e in d["extensions"] if isinstance(e, dict)}

        def markers():
            found = [str(p) for p in newdir.rglob(marker_file)] if newdir.exists() else []
            for top in {tempfile.gettempdir(), "/tmp"}:
                for dirpath, _, files in os.walk(top, onerror=lambda e: None):
                    if marker_file in files:
                        found.append(os.path.join(dirpath, marker_file))
            return found

        try:
            with self.item("T6.2"):
                need(within(sample, root) and sample.is_dir(), "ext.sample_dir 不在 ext.root 之下")
                sample_id = ptr_get(json.loads((sample / manifest).read_text(encoding="utf-8")), idp)
                shutil.copytree(sample, newdir)
                m = json.loads((newdir / manifest).read_text(encoding="utf-8"))
                ptr_set(m, idp, new_id)
                (newdir / manifest).write_text(json.dumps(m, ensure_ascii=False), encoding="utf-8")
                replaced = []
                for p in sorted(newdir.rglob("*")):
                    if p.is_file() and p.suffix in (".js", ".mjs", ".cjs", ".ts"):
                        p.write_text(canary, encoding="utf-8")
                        replaced.append(p.relative_to(newdir).as_posix())
                r, ids = discover("T6.2")
                need(new_id in ids and ids[new_id].get("valid") is True, f"新 ID 没有被发现为有效：{ids.get(new_id)}")
                need(sample_id in ids, f"样例 ID {sample_id} 不在输出里")
                self.ok("T6.2", f"断网发现了实施方没见过的 {new_id}（valid true），样例 {sample_id} 也在；"
                                f"副本里 {len(replaced)} 个脚本已换成金丝雀", replaced=replaced)
            with self.item("T6.3"):
                st = self.git("status", "--porcelain", "--untracked-files=all")
                rel = newdir.relative_to(self.repo).as_posix() + "/"
                lines = [x for x in st.out.splitlines() if x.strip()]
                other = [x for x in lines if not (x.startswith("?? ") and x[3:].strip('"').startswith(rel))]
                need(st.ok and lines and not other, f"git status 里有新目录以外的变化：{other or lines}")
                d = self.git("diff", "--exit-code", "HEAD")
                need(d.rc == 0, f"git diff --exit-code HEAD 退出码 {d.rc}")
                self.ok("T6.3", f"git status 只有新目录下的 {len(lines)} 个未跟踪文件；git diff --exit-code HEAD 退出码 0")
            with self.item("T6.4"):
                hits = [i for i, t in enumerate(out_texts) if marker_out in t]
                need(not hits, "钩子输出里出现了金丝雀标记")
                found = markers()
                need(not found, f"发现标记文件：{found}")
                self.ok("T6.4", "钩子输出里没有金丝雀标记；新目录和宿主机临时目录里都没有标记文件")
            with self.item("T6.5"):
                shutil.copytree(sample, baddir)
                m = json.loads((baddir / manifest).read_text(encoding="utf-8"))
                ptr_del(m, idp)
                (baddir / manifest).write_text(json.dumps(m, ensure_ascii=False), encoding="utf-8")
                r, ids = discover("T6.5")
                need(new_id in ids and ids[new_id].get("valid") is True, "坏副本存在时新 ID 没有被发现")
                entry = ids.get(bad_id)
                if entry is not None:
                    need(entry.get("valid") is False, f"坏副本被标为 {entry}")
                    how = f"坏副本标为 valid:false（{entry.get('error')!r}）"
                else:
                    need(bad_id in r.err or bad_id in r.out, "坏副本被跳过，但没有错误说明")
                    how = "坏副本被跳过并有错误说明"
                need(not markers() and marker_out not in r.out + r.err, "出现金丝雀标记")
                self.ok("T6.5", f"退出码 0；{how}；新 ID 照样被发现")
        finally:
            shutil.rmtree(newdir, ignore_errors=True)
            shutil.rmtree(baddir, ignore_errors=True)
        with self.item("T6.6"):
            r, ids = discover("T6.6")
            need(new_id not in ids and bad_id not in ids, "删除后新 ID 仍出现")
            st = self.git("status", "--porcelain", "--untracked-files=all")
            self.ok("T6.6", "删除新目录后新 ID 不再出现", git_status_after=st.out.strip()[:500])

    # ------------------------------------------------------------------ T4.6 and finish
    def t46(self):
        with self.item("T4.6"):
            used = {c["hook"] for c in self.hook_calls if c["rc"] is not None or c["timed_out"]}
            missing = [h for h in HOOK_NAMES if h not in used]
            need(not missing, f"没有执行记录的钩子：{missing}")
            self.ok("T4.6", f"15 个钩子都由本脚本在干净环境里实际执行，共 {len(self.hook_calls)} 次调用，"
                            "每次的参数、退出码和用时见 cc_hooks.jsonl，输出见 hooks.jsonl")

    def finish(self):
        if self.watcher:
            self.watcher.stop()
            self.rec.note("events", counts=self.watcher.counts, kept_events=len(self.watcher.events),
                          log_bytes=self.watcher.written, truncated=self.watcher.written >= EVENT_LOG_LIMIT)
        shutil.rmtree(self.work, ignore_errors=True)


def write_sums(evidence):
    name = "cc_SHA256SUMS.sha256"
    lines = []
    for p in sorted(evidence.rglob("*")):
        if p.is_file() and p.name != name:
            lines.append(f"{sha256_file(p)}  {p.relative_to(evidence).as_posix()}")
    (evidence / name).write_text("\n".join(lines) + "\n", encoding="utf-8")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", required=True)
    ap.add_argument("--exam-root", required=True)
    ap.add_argument("--phase", required=True, choices=["E1", "E2"])
    ap.add_argument("--evidence-dir", required=True)
    ap.add_argument("--hook-driver", required=True)
    a = ap.parse_args()
    evidence = Path(a.evidence_dir).resolve()
    evidence.mkdir(parents=True, exist_ok=True)
    rec = Recorder(evidence, a.phase, sha256_file(Path(__file__).resolve()))
    rec.write_verdict()
    exam = Exam(a, rec)
    try:
        exam.setup()
        exam.t1()
        if a.phase == "E1":
            for name, need_s, fn in (("T2", 900, exam.t2), ("T3", 1200, exam.t3), ("T4", 900, exam.t4),
                                     ("T5", 300, exam.t5), ("T6", 120, exam.t6)):
                exam.budget(need_s, name)
                fn()
            exam.t46()
    except StopExam as exc:
        rec.stop = {"code": exc.code, "message": exc.message, "at_s": round(rec.elapsed(), 1)}
        rec.progress("stop", code=exc.code, message=exc.message)
    except Exception:
        rec.error = traceback.format_exc()
        rec.progress("error", traceback=rec.error)
    finally:
        try:
            exam.finish()
        except Exception:
            rec.jsonl("cc_errors.jsonl", {"where": "finish", "traceback": traceback.format_exc()})
        rec.meta["finished_utc"] = utcnow()
        rec.write_verdict(final=True)
        write_sums(evidence)
    return 0


if __name__ == "__main__":
    sys.exit(main())
