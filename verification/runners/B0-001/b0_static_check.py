#!/usr/bin/env python3
"""cc｜B0-001 独立考题 v1.0｜静态检查 S1–S11，以及考题文件完整性核对。

只读：不修改被考仓库，不联网，不运行被考代码。只用 Python 标准库和 git。

用法：
  python3 -I b0_static_check.py --repo CLONE --head SHA --base SHA [--extra-allow PATH ...] [--json OUT]
  python3 -I b0_static_check.py --verify-exam EXAM_ROOT [--expect-manifest SHA256]

  --head  被考的交付提交。
  --base  交付所对应的正式 main 提交（交付分支与 main 的合并基点）；可信检查程序也取自这里。
  --extra-allow  主笔按任务单 §5 差量批准的额外路径（精确路径，或以 / 结尾的目录前缀）；每一项都要在报告里附批准链接。

退出码：0 必过项全部通过；1 有不通过；2 无法检查，或考题完整性不符（停止条件 X1、X2）。
"""
import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile

EXAM_VERSION = "B0-001 v1.0"
TASK_COMMIT = "8109244b72f7b6a34a813feeac2957dc5a1ab463"
TASK_FILE = "03_工程任务/B0-001/任务单_v1.0.md"
TASK_SHA256 = "4fd23eb7ed8a0fbed4dc9657102d02550688c46ccb390c2bd13e6557249722e0"
TASK_SIZE = 19381
HOOKS = "system/infrastructure/b0/exam-hooks.json"
CHECKER = ".github/workflows/check_integrity.py"

# 任务单 §5 的写入范围。system/README.md 只允许修改；任务文件只允许原样带入（字节由 S2 核对）。
ALLOWED_PREFIXES = ("system/infrastructure/b0/", "system/apps/b0-preview/", "system/tests/b0/")
ALLOWED_FILES = {"system/package.json", "system/package-lock.json", "system/tsconfig.json",
                 "system/.gitignore", "system/.dockerignore", "03_工程任务/B0-001/执行回执.md"}
MODIFY_ONLY = {"system/README.md"}

EXAM_DIRS = ("verification/cases/B0-001/", "verification/fixtures/B0-001/", "verification/runners/B0-001/")
MANIFEST = "verification/cases/B0-001/MANIFEST.sha256"

COMMANDS = {  # 钩子名 -> 必须出现、且只能出现的占位符
    "prepare": set(), "init": {"ns"}, "up": {"ns"}, "down": {"ns"}, "reset": {"ns"},
    "backup": {"ns", "file"}, "restore": {"file", "ns"}, "test": {"ns"},
    "file_put": {"ns", "file"}, "file_get": {"ns", "ref", "out"},
    "record_put": {"ns", "file"}, "record_get": {"ns", "id"},
    "job_submit": {"ns", "kind", "key", "params"}, "job_get": {"ns", "id"},
    "ext_discover": {"dir"},
}
PLACEHOLDER = re.compile(r"\{([a-z_]+)\}")
DENY_ENV = re.compile(r"^(GITHUB_|GH_|ACTIONS_|RUNNER_|AWS_|AZURE_|ARM_|GOOGLE_|GCP_|GCLOUD_|OPENAI_|ANTHROPIC_"
                      r"|SSH_|HOMEBREW_|DOCKER_|NPM_TOKEN$|NODE_AUTH_TOKEN$)")
CMD_HAZARDS = [(re.compile(r"(^|[\s/])sudo(\s|$)"), "sudo")] + [(re.compile(re.escape(x)), x) for x in (
    "--privileged", "docker.sock", "--network=host", "--network host", "--net=host", "--net host", "--pid=host", "--ipc=host")]
CRED_FILE = re.compile(r"(^\.env$|^\.env\.(?!example$)|\.pem$|\.key$|\.p12$|\.pfx$|\.jks$"
                       r"|^id_(rsa|dsa|ecdsa|ed25519)(\.pub)?$|\.(sqlite|sqlite3|db|dump|bak)$)", re.I)
YAML_HAZARDS = [
    (re.compile(r"^\s*privileged:\s*[\"']?true", re.M | re.I), "privileged: true"),
    (re.compile(r"^\s*network_mode:\s*[\"']?host", re.M | re.I), "network_mode: host"),
    (re.compile(r"^\s*pid:\s*[\"']?host", re.M | re.I), "pid: host"),
    (re.compile(r"^\s*ipc:\s*[\"']?host", re.M | re.I), "ipc: host"),
    (re.compile(r"^\s*cap_add:", re.M), "cap_add"),
    (re.compile(r"^\s*devices:", re.M), "devices"),
    (re.compile(r"docker\.sock"), "docker.sock"),
    (re.compile(r"^\s*-\s*[\"']?(/|~|\$\{?HOME\}?)[^:\s\"']*:", re.M), "bind mount from an absolute or home path"),
    (re.compile(r"^\s*source:\s*[\"']?(/|~|\$\{?HOME\}?)", re.M), "bind mount source from an absolute or home path"),
]
HOST_PATH = re.compile(r"(/Users/[^/\s\"']+|/private/(?:var|tmp)/|[Cc]:\\{1,2}Users\\{1,2})")
# 只作辅助提示，不判不通过（纲领 §17 阶段 2：词项扫描只作辅助）。
BUSINESS_TERMS = ("千牛", "达人", "小红书", "淘宝", "天猫", "抖音", "拼多多", "京东", "亚马逊", "床垫", "玩具",
                  "代工", "一座城", "qianniu", "xiaohongshu", "taobao", "tmall", "douyin", "pinduoduo", "amazon")
TEXT_SUFFIX_SKIP = (".png", ".jpg", ".jpeg", ".gif", ".ico", ".woff", ".woff2", ".pdf", ".zip", ".gz", ".tgz")


class Stop(Exception):
    """无法检查：按停止条件处理，退出码 2。"""


def git(repo, *args, check=True):
    r = subprocess.run(["git", "-C", repo, *args], capture_output=True)
    if check and r.returncode:
        raise Stop(f"git {' '.join(args)}: {r.stderr.decode(errors='replace').strip()}")
    return r


def blob(repo, commit, path):
    r = git(repo, "cat-file", "blob", f"{commit}:{path}", check=False)
    return None if r.returncode else r.stdout


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def is_text(path, data):
    return not path.lower().endswith(TEXT_SUFFIX_SKIP) and b"\x00" not in data[:8192]


def allowed(path, status, extra):
    if path == TASK_FILE:
        return status == "A"
    if path in MODIFY_ONLY:
        return status == "M"
    if path in ALLOWED_FILES or path.startswith(ALLOWED_PREFIXES):
        return True
    return any(path == e or (e.endswith("/") and path.startswith(e)) for e in extra)


def changed(repo, base, head):
    """git diff -M base head：返回 [(status, path)]；改名拆成删除旧路径、新增新路径，两边都要在范围内。"""
    out = git(repo, "diff", "--name-status", "-z", "-M", base, head).stdout.decode()
    parts, items, i = out.split("\0"), [], 0
    while i < len(parts) and parts[i]:
        st = parts[i]
        if st[0] in "RC":
            items += [("D" if st[0] == "R" else "C", parts[i + 1]), ("A", parts[i + 2])]
            i += 3
        else:
            items.append((st[0], parts[i + 1]))
            i += 2
    return items


def json_pointer(doc, pointer):
    if not pointer.startswith("/"):
        raise KeyError(pointer)
    cur = doc
    for raw in pointer[1:].split("/"):
        key = raw.replace("~1", "/").replace("~0", "~")
        cur = cur[int(key)] if isinstance(cur, list) else cur[key]
    return cur


def check_hooks(repo, head):
    """S6：钩子清单的结构与基本安全。返回 (问题列表, 清单)。"""
    data = blob(repo, head, HOOKS)
    if data is None:
        return [f"缺少 {HOOKS}"], None
    try:
        h = json.loads(data)
    except ValueError as e:
        return [f"{HOOKS} 不是合法 JSON：{e}"], None
    p = []

    def need(cond, msg):
        if not cond:
            p.append(msg)

    need(h.get("schema") == "chejian.b0-001.exam-hooks/1", "schema 应为 chejian.b0-001.exam-hooks/1")
    wd = h.get("workdir")
    need(isinstance(wd, str) and (wd == "system" or wd.startswith("system/")), "workdir 应为 system 或其子目录")
    wd = wd if isinstance(wd, str) else "system"
    cmds = h.get("commands") if isinstance(h.get("commands"), dict) else {}
    need(set(cmds) == set(COMMANDS), f"commands 应恰好包含 {sorted(COMMANDS)}，实际 {sorted(cmds)}")
    for name, want in COMMANDS.items():
        argv = cmds.get(name)
        if not (isinstance(argv, list) and argv and all(isinstance(a, str) and a for a in argv)):
            p.append(f"commands.{name} 应为非空字符串数组")
            continue
        got = {m for a in argv for m in PLACEHOLDER.findall(a)}
        need(got == want, f"commands.{name} 的占位符应为 {sorted(want)}，实际 {sorted(got)}")
        joined = " ".join(argv)
        for rx, hz in CMD_HAZARDS:
            need(not rx.search(joined), f"commands.{name} 含禁止项 {hz!r}")
    rt = h.get("runtime") if isinstance(h.get("runtime"), dict) else {}
    need(rt.get("engine") == "docker-compose", "runtime.engine 应为 docker-compose")
    need(isinstance(rt.get("project"), str) and "{ns}" in rt.get("project", ""), "runtime.project 应含 {ns}")
    cf = rt.get("compose_files")
    if isinstance(cf, list) and cf and all(isinstance(x, str) for x in cf):
        for f in cf:
            need(blob(repo, head, os.path.normpath(f"{wd}/{f}")) is not None, f"runtime.compose_files 中 {f} 不存在")
    else:
        p.append("runtime.compose_files 应为非空字符串数组")
    sv = h.get("services") if isinstance(h.get("services"), dict) else {}
    vals = [sv.get(k) for k in ("api", "worker", "db")]
    need(all(isinstance(v, str) and v for v in vals) and len(set(vals)) == 3, "services.api/worker/db 应为三个不同的服务名")
    ep = h.get("endpoints") if isinstance(h.get("endpoints"), dict) else {}
    for k in ("health", "status_page"):
        need(isinstance(ep.get(k), str) and re.match(r"^http://[A-Za-z0-9._-]+:[0-9]{2,5}/", ep.get(k, "")),
             f"endpoints.{k} 应为内部网络里的 http://服务名:端口/路径")
    ob = h.get("observe") if isinstance(h.get("observe"), dict) else {}
    need(isinstance(ob.get("db_user"), str) and ob.get("db_user"), "observe.db_user 缺失")
    need(isinstance(ob.get("database"), str) and ob.get("database"), "observe.database 缺失")
    need(isinstance(ob.get("side_effects_table"), str)
         and re.match(r"^[A-Za-z_{}][A-Za-z0-9_{}]*\.[A-Za-z_][A-Za-z0-9_]*$", ob.get("side_effects_table", "")),
         "observe.side_effects_table 应为 schema.table")
    need(isinstance(ob.get("bookkeeping_tables"), list) and all(isinstance(x, str) for x in ob.get("bookkeeping_tables", [None])),
         "observe.bookkeeping_tables 应为字符串数组（可为空）")
    fv = ob.get("file_volumes")
    need(isinstance(fv, list) and fv and all(isinstance(x, str) and "{ns}" in x for x in fv), "observe.file_volumes 应为含 {ns} 的卷名数组")
    jb = h.get("jobs") if isinstance(h.get("jobs"), dict) else {}

    def intin(v, lo, hi):
        return isinstance(v, int) and not isinstance(v, bool) and lo <= v <= hi

    need(intin(jb.get("max_attempts"), 2, 5), "jobs.max_attempts 应为 2–5 的整数")
    need(intin(jb.get("active_timeout_s"), 10, 120), "jobs.active_timeout_s 应为 10–120 的整数")
    need(intin(jb.get("retry_delay_s"), 0, 30), "jobs.retry_delay_s 应为 0–30 的整数")
    need(jb.get("redelivery_effects") in ("duplicate", "deduplicated"), "jobs.redelivery_effects 应为 duplicate 或 deduplicated")
    need(jb.get("same_key_submit") in ("dedupe", "separate"), "jobs.same_key_submit 应为 dedupe 或 separate")
    tm = h.get("test_mutation") if isinstance(h.get("test_mutation"), dict) else {}
    tfile = tm.get("file")
    if isinstance(tfile, str) and tfile.endswith(".json"):
        tdata = blob(repo, head, os.path.normpath(f"{wd}/{tfile}"))
        if tdata is None:
            p.append(f"test_mutation.file {tfile} 不存在")
        else:
            try:
                v = json_pointer(json.loads(tdata), tm.get("pointer", ""))
                need(isinstance(v, (int, float, str, bool)), "test_mutation.pointer 应指向一个标量")
            except (ValueError, KeyError, IndexError, TypeError):
                p.append("test_mutation.pointer 在该文件里取不到值")
    else:
        p.append("test_mutation.file 应为 .json 文件")
    ex = h.get("ext") if isinstance(h.get("ext"), dict) else {}
    root, sample, man = ex.get("root"), ex.get("sample_dir"), ex.get("manifest")
    if all(isinstance(x, str) and x for x in (root, sample, man)):
        need(sample.startswith(root.rstrip("/") + "/"), "ext.sample_dir 应位于 ext.root 之下")
        sdata = blob(repo, head, os.path.normpath(f"{wd}/{sample}/{man}"))
        if sdata is None:
            p.append("ext 样例清单文件不存在")
        else:
            try:
                need(isinstance(json_pointer(json.loads(sdata), ex.get("id_pointer", "")), str), "ext.id_pointer 应指向字符串 ID")
            except (ValueError, KeyError, IndexError, TypeError):
                p.append("ext.id_pointer 在样例清单里取不到值")
    else:
        p.append("ext.root/sample_dir/manifest 缺失")
    se = h.get("synthetic_env")
    if isinstance(se, list) and all(isinstance(x, str) and re.match(r"^[A-Z_][A-Z0-9_]*$", x) for x in se):
        bad = [x for x in se if DENY_ENV.match(x)]
        need(not bad, f"synthetic_env 含禁止的变量名 {bad}")
    else:
        p.append("synthetic_env 应为大写变量名数组")
    return p, h


def dockerfile_issues(text):
    """S8：Dockerfile 的 FROM 必须用 @sha256 摘要固定（scratch 和前面阶段的别名除外）。"""
    issues, stages = [], set()
    for line in text.splitlines():
        m = re.match(r"^\s*FROM\s+(?:--platform=\S+\s+)?(\S+)(?:\s+AS\s+(\S+))?\s*$", line, re.I)
        if not m:
            continue
        img, alias = m.group(1), m.group(2)
        if "$" in img:
            issues.append(f"FROM 使用变量 {img}，无法静态核对摘要")
        elif img.lower() != "scratch" and img not in stages and not re.search(r"@sha256:[0-9a-f]{64}$", img):
            issues.append(f"FROM {img} 未用摘要固定")
        if alias:
            stages.add(alias)
    return issues


def compose_image_issues(text):
    """S8（compose 部分）：没有 build 的服务，image 必须带 @sha256 摘要。只认简单缩进写法，认不出的留给 T1.3。"""
    lines = text.splitlines()
    try:
        start = next(i for i, l in enumerate(lines) if re.match(r"^services:\s*$", l))
    except StopIteration:
        return [], True  # 没有 services 段，不是 compose 文件
    svc, svc_indent, key_indent, blocks = None, None, None, {}
    for l in lines[start + 1:]:
        if not l.strip() or l.lstrip().startswith("#"):
            continue
        ind = len(l) - len(l.lstrip(" "))
        if ind == 0:
            break
        if svc_indent is None:
            svc_indent = ind
        if ind < svc_indent:
            return [], False
        if ind == svc_indent:
            m = re.match(r"^\s*([A-Za-z0-9._-]+):\s*$", l)
            if not m:
                return [], False  # 行内写法、锚点等，静态不判
            svc, key_indent = m.group(1), None
            blocks[svc] = {"image": None, "build": False}
            continue
        if key_indent is None:
            key_indent = ind
        if ind == key_indent:
            m = re.match(r"^\s*(image|build)\s*:\s*(.*)$", l)
            if m and m.group(1) == "image":
                blocks[svc]["image"] = m.group(2).strip().strip("\"'")
            elif m:
                blocks[svc]["build"] = True
    issues = [f"服务 {s} 的 image {b['image']} 未用摘要固定，且没有 build"
              for s, b in blocks.items() if b["image"] and not b["build"] and not re.search(r"@sha256:[0-9a-f]{64}$", b["image"])]
    return issues, True


def static_check(repo, head, base, extra):
    res = []

    def add(i, status, detail):
        res.append({"id": i, "status": status, "detail": detail})

    head = git(repo, "rev-parse", "--verify", f"{head}^{{commit}}").stdout.decode().strip()
    base = git(repo, "rev-parse", "--verify", f"{base}^{{commit}}").stdout.decode().strip()
    # S1 交付建立在已审任务提交之上
    rc1 = git(repo, "merge-base", "--is-ancestor", TASK_COMMIT, head, check=False).returncode
    if rc1 not in (0, 1):
        raise Stop(f"无法判断 {TASK_COMMIT[:7]} 是否为祖先（仓库里可能没有该提交）")
    anc = rc1 == 0
    add("S1", "pass" if anc else "fail", f"已审任务提交 {TASK_COMMIT[:7]} {'是' if anc else '不是'}交付 {head[:7]} 的祖先")
    # S2 任务文件字节不变
    t = blob(repo, head, TASK_FILE)
    ok2 = t is not None and sha256(t) == TASK_SHA256 and len(t) == TASK_SIZE
    add("S2", "pass" if ok2 else "fail", f"{TASK_FILE}：" + ("缺失" if t is None else f"SHA-256 {sha256(t)[:12]}…，{len(t)} 字节"))
    # S3 写入范围
    items = changed(repo, base, head)
    bad = [f"{st} {p}" for st, p in items if not allowed(p, st, extra)]
    add("S3", "fail" if bad else "pass", f"相对基点 {base[:7]} 改动 {len(items)} 处；越界 {bad if bad else '无'}")
    paths = sorted({p for st, p in items if st != "D"})
    # S4 不得提交凭据或数据文件
    cred = [p for p in paths if CRED_FILE.search(os.path.basename(p))]
    add("S4", "fail" if cred else "pass", f"凭据或数据文件：{cred if cred else '无'}")
    # S5 可信版本的完整性检查
    chk = blob(repo, base, CHECKER)
    if chk is None:
        add("S5", "unverified", f"基点 {base[:7]} 没有 {CHECKER}")
    else:
        # 用临时索引原样载入交付提交的全部受控文件（与 CI 检出后的索引一致；不受 .gitignore 或 export-ignore 影响），
        # 再在空目录里运行基点版本的检查程序。
        with tempfile.TemporaryDirectory(prefix="b0s5-") as tmp:
            cpath = os.path.join(tmp, "trusted_check_integrity.py")
            with open(cpath, "wb") as f:
                f.write(chk)
            work = os.path.join(tmp, "work")
            os.mkdir(work)
            gdir = git(repo, "rev-parse", "--absolute-git-dir").stdout.decode().strip()
            env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
            env.update(GIT_DIR=gdir, GIT_INDEX_FILE=os.path.join(tmp, "index"), GIT_WORK_TREE=work)
            r = subprocess.run(["git", "read-tree", head], cwd=work, env=env, capture_output=True)
            if r.returncode:
                raise Stop(f"git read-tree {head}: {r.stderr.decode(errors='replace').strip()}")
            r = subprocess.run([sys.executable, "-I", cpath], cwd=work, env=env, capture_output=True)
            out = (r.stdout + r.stderr).decode(errors="replace").strip().splitlines()
            summ = [x for x in out if x.startswith(("Files checked", "Unable"))]
            find = [x for x in out if not x.startswith("Files checked")][:5]
            add("S5", "pass" if r.returncode == 0 else "fail",
                f"基点 {base[:7]} 的检查程序：退出码 {r.returncode}，{summ[-1] if summ else '?'} {find if r.returncode else ''}".strip())
    # S6 钩子清单
    hp, _ = check_hooks(repo, head)
    add("S6", "fail" if hp else "pass", "; ".join(hp) if hp else f"{HOOKS} 结构完整")
    # S7 依赖锁定
    if blob(repo, head, "system/package.json") is None:
        add("S7", "pass", "没有 system/package.json")
    else:
        lk = blob(repo, head, "system/package-lock.json")
        try:
            lv = json.loads(lk).get("lockfileVersion") if lk is not None else None
        except ValueError:
            lv = None
        ok7 = isinstance(lv, int) and lv >= 2
        add("S7", "pass" if ok7 else "fail", f"system/package-lock.json lockfileVersion={lv}")
    # S8 镜像固定；S9 容器配置危险项；S10 宿主机路径；S11 业务词（辅助）
    i8, i9, i10, terms, unparsed = [], [], [], [], []
    for p in paths:
        data = blob(repo, head, p)
        if data is None or not is_text(p, data):
            continue
        text = data.decode("utf-8", errors="replace")
        code = "\n".join(l for l in text.splitlines() if not l.lstrip().startswith("#"))  # 去掉注释行再查危险项
        base_name = os.path.basename(p)
        is_dockerfile = bool(re.match(r"^Dockerfile(\..+)?$", base_name)) or base_name.lower().endswith(".dockerfile")
        if p.startswith("system/") and is_dockerfile:
            i8 += [f"{p}: {x}" for x in dockerfile_issues(code)]
        if p.startswith("system/") and p.endswith((".yml", ".yaml")):
            iss, parsed = compose_image_issues(code)
            i8 += [f"{p}: {x}" for x in iss]
            if not parsed:
                unparsed.append(p)
            i9 += [f"{p}: {msg}" for rx, msg in YAML_HAZARDS if rx.search(code)]
        elif p.startswith("system/") and (is_dockerfile or p.endswith((".sh", ".json", ".js", ".mjs", ".cjs", ".ts"))):
            i9 += [f"{p}: {msg}" for rx, msg in YAML_HAZARDS if msg == "docker.sock" and rx.search(code)]
        if not p.startswith("03_工程任务/") and HOST_PATH.search(text):
            i10.append(f"{p}: {HOST_PATH.search(text).group(0)}")
        if p != "system/package-lock.json" and not p.startswith("03_工程任务/"):
            hits = sorted({w for w in BUSINESS_TERMS if w in text.lower()})
            if hits:
                terms.append(f"{p}: {hits}")
    add("S8", "fail" if i8 else ("unverified" if unparsed else "pass"),
        (f"未固定 {i8}" if i8 else "外部镜像均用摘要固定") + (f"；静态认不出、留给 T1.3：{unparsed}" if unparsed else ""))
    add("S9", "fail" if i9 else "pass", f"容器配置危险项：{i9 if i9 else '无'}")
    add("S10", "fail" if i10 else "pass", f"宿主机路径：{i10 if i10 else '无'}")
    add("S11", "warn" if terms else "pass", f"业务词（只作人工复核提示，不判不通过）：{terms if terms else '无'}")
    failed = [r["id"] for r in res if r["status"] == "fail"]
    unver = [r["id"] for r in res if r["status"] == "unverified"]
    verdict = "fail" if failed else ("unverified" if unver else "pass")
    return {"exam": EXAM_VERSION, "head": head, "base": base, "extra_allow": extra, "results": res,
            "verdict": verdict, "failed": failed, "unverified": unver}


def verify_exam(root, expect):
    mpath = os.path.join(root, MANIFEST)
    if not os.path.isfile(mpath):
        raise Stop(f"缺少 {MANIFEST}")
    raw = open(mpath, "rb").read()
    msha = sha256(raw)
    listed, problems = {}, []
    for ln in raw.decode("utf-8").splitlines():
        if not ln.strip() or ln.startswith("#"):
            continue
        m = re.match(r"^([0-9a-f]{64})  (.+)$", ln)
        if not m:
            problems.append(f"清单行格式不对：{ln!r}")
            continue
        listed[m.group(2)] = m.group(1)
    for rel, want in sorted(listed.items()):
        fp = os.path.join(root, rel)
        if not rel.startswith(EXAM_DIRS) or not os.path.isfile(fp):
            problems.append(f"缺失或不在考题目录：{rel}")
        elif sha256(open(fp, "rb").read()) != want:
            problems.append(f"指纹不符：{rel}")
    for d in EXAM_DIRS:
        for dirpath, _, files in os.walk(os.path.join(root, d)):
            for fn in files:
                rel = os.path.relpath(os.path.join(dirpath, fn), root).replace(os.sep, "/")
                if rel != MANIFEST and rel not in listed:
                    problems.append(f"清单外文件：{rel}")
    if expect and expect != msha:
        problems.append(f"清单指纹 {msha} 与登记值 {expect} 不符")
    return msha, len(listed), problems


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--repo")
    ap.add_argument("--head")
    ap.add_argument("--base")
    ap.add_argument("--extra-allow", action="append", default=[])
    ap.add_argument("--json")
    ap.add_argument("--verify-exam")
    ap.add_argument("--expect-manifest")
    a = ap.parse_args()
    try:
        if a.verify_exam:
            msha, n, problems = verify_exam(a.verify_exam, a.expect_manifest)
            print(f"{EXAM_VERSION} 考题完整性：清单 SHA-256 {msha}，登记文件 {n} 个，问题 {problems if problems else '无'}")
            return 2 if problems else 0
        if not (a.repo and a.head and a.base):
            ap.error("需要 --repo --head --base，或 --verify-exam")
        rep = static_check(a.repo, a.head, a.base, a.extra_allow)
    except Stop as e:
        print(f"停止：{e}")
        return 2
    for r in rep["results"]:
        print(f"{r['id']:<4}{r['status']:<11}{r['detail']}")
    print(f"结论 {rep['verdict']}；不通过 {rep['failed'] or '无'}；未验证 {rep['unverified'] or '无'}")
    if a.json:
        with open(a.json, "w", encoding="utf-8") as f:
            json.dump(rep, f, ensure_ascii=False, indent=2)
    return 1 if rep["failed"] else 0


if __name__ == "__main__":
    sys.exit(main())
