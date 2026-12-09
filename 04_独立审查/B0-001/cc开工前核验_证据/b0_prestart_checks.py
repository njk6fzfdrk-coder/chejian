#!/usr/bin/env python3
"""cc｜B0-001｜开工前核验：依据指纹、可信检查正反例、CI 规则模拟与静态考题在合成交付上的正反例、考题完整性、链接。
所有临时仓库都在本地，从不推送。

usage: python3 -I b0_prestart_checks.py <克隆> <考题根目录> <临时目录>
"""
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.parse

CLONE, EXAM, WORK = (os.path.abspath(x) for x in sys.argv[1:4])
MAIN = "66f29467afef39013b39c40ab66dbb7e2a02c39d"
A8E = "a8ecfd104c77d4620c38a176e792b83540dcb768"
TASK = "8109244b72f7b6a34a813feeac2957dc5a1ab463"
R8 = "2e644e5e2933dd46556b1c40eb9eb3d05bb0eb18"   # ROUTE-001 已核验头
TASK_FILE = "03_工程任务/B0-001/任务单_v1.0.md"
CHECKER = ".github/workflows/check_integrity.py"
WORKFLOW = ".github/workflows/integrity.yml"
B = "00_正式依据/"
NS = B + "企业AI经营系统_北极星_唯一最高原则_v1.1_20261207.md"
G112 = B + "企业AI经营系统_第一代建设纲领_主笔修订版_v1.1.2_20261207.md"
G113 = B + "企业AI经营系统_第一代建设纲领_主笔修订版_v1.1.3_20261208.md"
EXPECT = {NS: ("541369f644026407df4e09fa31321ffa89f728949c2e89e8bc777a49bca0aa8b", 5032),
          G112: ("1a171d0640c3e90fc8901aa932c55db5b14bb0d039dfed89c4e6efb6a91708a6", 108419),
          G113: ("1c0727ba1141f4ba2585e57a72dde816b9315408b19adcc79f62465c73f24346", 117154),
          TASK_FILE: ("4fd23eb7ed8a0fbed4dc9657102d02550688c46ccb390c2bd13e6557249722e0", 19381)}
SAME_AS_ROUTE = ["02_主笔方案/第一代建设执行路线_v1.1.md", "02_主笔方案/技术路线候选.md",
                 "01_项目治理/独立方案审查规则.md", "01_项目治理/负责人原话依据.md", CHECKER, WORKFLOW]
RUNNER = os.path.join(EXAM, "verification/runners/B0-001/b0_static_check.py")
fails, record = [], {}


def run(cmd, cwd=None, check=True, env=None, inp=None):
    r = subprocess.run(cmd, cwd=cwd, capture_output=True, env=env, input=inp)
    if check and r.returncode:
        raise SystemExit(f"{cmd}: {r.stderr.decode(errors='replace')}")
    return r


def g(*a, cwd=CLONE, check=True):
    return run(["git", *a], cwd=cwd, check=check)


def blob(spec, cwd=CLONE):
    return g("cat-file", "blob", spec, cwd=cwd).stdout


def sha(b):
    return hashlib.sha256(b).hexdigest()


def ok(cond, label):
    print(("  OK   " if cond else "  FAIL ") + label)
    if not cond:
        fails.append(label)
    return cond


# ---------------------------------------------------------------------------------------------
print("== 1. 绑定与依据指纹")
ok(g("rev-parse", f"{TASK}^").stdout.decode().strip() == A8E and g("rev-parse", f"{A8E}^").stdout.decode().strip() == MAIN,
   "8109244 的父提交 a8ecfd1，a8ecfd1 的父提交 66f2946（PR #9 只在 main 上加了两个提交）")
diff = g("diff", "--name-status", MAIN, TASK).stdout.decode().strip()
ok(diff == f"A\t{TASK_FILE}", f"66f2946..8109244 只新增任务文件：{diff!r}")
ok(g("rev-parse", f"{TASK}:{TASK_FILE}").stdout.decode().strip() == "549000e88e167b23fcd0d977ba49bb35f6daa284",
   "任务文件 blob 549000e8…")
for p, (want, n) in EXPECT.items():
    for c in (MAIN, TASK):
        if p == TASK_FILE and c == MAIN:
            continue
        d = blob(f"{c}:{p}")
        ok(sha(d) == want and len(d) == n, f"{c[:7]} {p.rsplit('/', 1)[1]}：SHA-256 {sha(d)[:12]}…，{len(d)} 字节")
lm = g("ls-tree", "-r", MAIN, "--", B).stdout
ok(lm == g("ls-tree", "-r", TASK, "--", B).stdout and len(lm.splitlines()) == 3, "00_正式依据/ 在 66f2946 与 8109244 完全相同，恰好 3 个文件")
for p in SAME_AS_ROUTE:
    ids = {g("rev-parse", f"{c}:{p}").stdout.decode().strip() for c in (R8, MAIN, TASK)}
    ok(len(ids) == 1, f"自 ROUTE-001 已核验头 2e644e5 起未变：{p}（blob {ids.pop()[:8]}）")
since = g("diff", "--name-status", R8, MAIN).stdout.decode().strip().splitlines()
print(f"         2e644e5..66f2946 的实际差异 {len(since)} 处：{since}")
record["since_route"] = since
n_main = len(g("ls-tree", "-r", "--name-only", MAIN).stdout.decode().splitlines())
n_task = len(g("ls-tree", "-r", "--name-only", TASK).stdout.decode().splitlines())
ok((n_main, n_task) == (45, 46), f"文件数：main {n_main}，任务提交 {n_task}")

# ---------------------------------------------------------------------------------------------
TRUSTED = os.path.join(WORK, "trusted_check_integrity_66f2946.py")
os.makedirs(WORK, exist_ok=True)
open(TRUSTED, "wb").write(blob(f"{MAIN}:{CHECKER}"))
print(f"== 2. 可信检查程序 = 66f2946 的 {CHECKER}（SHA-256 {sha(open(TRUSTED, 'rb').read())[:12]}…），索引模式，在 8109244 的副本上跑正反例")


def scratch_repo(name, commit):
    d = os.path.join(WORK, name)
    shutil.rmtree(d, ignore_errors=True)
    os.makedirs(d)
    subprocess.run(["tar", "-x", "-C", d], input=g("archive", "--format=tar", commit).stdout, check=True)
    g("init", "-q", cwd=d)
    g("add", "-A", cwd=d)
    return d


def check(d, checker, extra=()):
    r = run([sys.executable, "-I", checker, *extra], cwd=d, check=False)
    out = (r.stdout + r.stderr).decode(errors="replace").strip().splitlines()
    summ = [x for x in out if x.startswith(("Files checked", "Unable"))]
    return r.returncode, (summ[-1] if summ else "?"), [x for x in out if not x.startswith("Files checked")]


def rw(d, p, f):
    path = os.path.join(d, p)
    data = open(path, "rb").read()
    open(path, "wb").write(f(data))


def flip(data):
    i = data.index(b"A")
    return data[:i] + b"B" + data[i + 1:]


def newfile(rel, text):
    def fn(d):
        os.makedirs(os.path.dirname(os.path.join(d, rel)), exist_ok=True)
        open(os.path.join(d, rel), "w", encoding="utf-8").write(text)
    return fn


TOKEN_LINE = "probe " + "ghp_" + "a1B2" * 9 + "\n"                    # 服务令牌样式：ghp_ 加 36 位字母数字
CRED_LINE = "pass" + "word: " + "Zx9" * 4 + "\n"                      # 凭据字段样式：字段名、冒号、12 位值
PHONE_LINE = "联系 " + "138" + "0013" + "8000" + "\n"                  # 手机号样式：13 开头的 11 位数字
CASES = [  # 名称，改动，预期退出码（0 通过，1 拒绝）
    ("P1 8109244 原样", None, 0),
    ("N1 北极星改 1 字节", lambda d: rw(d, NS, flip), 1),
    ("N2 纲领 v1.1.2 改 1 字节", lambda d: rw(d, G112, flip), 1),
    ("N3 纲领 v1.1.3 改 1 字节", lambda d: rw(d, G113, flip), 1),
    ("N4 纲领 v1.1.3 删除", lambda d: os.remove(os.path.join(d, G113)), 1),
    ("N5 纲领 v1.1.3 改名", lambda d: os.rename(os.path.join(d, G113), os.path.join(d, G113.replace("v1.1.3", "v1.1.4"))), 1),
    ("N6 纲领 v1.1.3 换成 CRLF", lambda d: rw(d, G113, lambda b: b.replace(b"\n", b"\r\n")), 1),
    ("N7 纲领 v1.1.3 末尾加换行", lambda d: rw(d, G113, lambda b: b + b"\n"), 1),
    ("N8 纲领 v1.1.3 加 BOM", lambda d: rw(d, G113, lambda b: b"\xef\xbb\xbf" + b), 1),
    ("N9 新增服务令牌样式的一行", newfile("system/probe.md", TOKEN_LINE), 1),
    ("N10 新增凭据字段样式的一行", newfile("system/probe.md", CRED_LINE), 1),
    ("N11 新增手机号样式的一行", newfile("system/probe.md", PHONE_LINE), 1),
    ("G1 已知缺口：00_正式依据/ 新增未固定文件", newfile(B + "候选_v9.md", "# 测试\n"), 0),
    ("G2 已知缺口：任务文件改 1 字节", lambda d: rw(d, TASK_FILE, flip), 0),
]
record["checker_cases"] = []
for name, fn, want in CASES:
    d = scratch_repo("case", TASK)
    if fn:
        fn(d)
        g("add", "-A", cwd=d)
    rc, s, det = check(d, TRUSTED)
    ok(rc == want, f"{name}：退出码 {rc}（预期 {want}）[{s}] {det[:1] if rc else ''}")
    record["checker_cases"].append([name, rc, want, s])

d = scratch_repo("case", TASK)
rw(d, G113, flip)
new = sha(open(os.path.join(d, G113), "rb").read())
rw(d, CHECKER, lambda b: b.replace(EXPECT[G113][0].encode(), new.encode()))
g("add", "-A", cwd=d)
r_own, s_own, _ = check(d, os.path.join(d, CHECKER))
r_tr, s_tr, det = check(d, TRUSTED)
ok(r_own == 0 and r_tr == 1, f"N12 自洽篡改（改原件，同时改候选自带检查程序里的指纹）：候选自带检查 {r_own} [{s_own}]；可信检查 {r_tr} [{s_tr}] {det[:1]}")
record["self_consistent"] = [r_own, r_tr]

d = scratch_repo("case", TASK)
for k, v in (("user.name", "t"), ("user.email", "t@invalid")):
    g("config", k, v, cwd=d)
g("commit", "-qm", "base", cwd=d)
g("checkout", "-qb", "x", cwd=d)
rw(d, "README.md", lambda b: b + b"x\n")
g("commit", "-qam", "x", cwd=d)
g("checkout", "-q", "-", cwd=d)
rw(d, "README.md", lambda b: b + b"y\n")
g("commit", "-qam", "y", cwd=d)
g("merge", "-q", "x", cwd=d, check=False)
rc, s, _ = check(d, TRUSTED)
ok(rc != 0 and s.startswith("Unable"), f"N13 冲突索引：退出码 {rc} [{s}]")
d = scratch_repo("case", TASK)
rc, s, _ = check(WORK, TRUSTED, ("--directory", d))
ok(rc == 0 and "Baselines present: 3" in s, f"P2 目录模式（导出的 8109244）：退出码 {rc} [{s}]")

# ---------------------------------------------------------------------------------------------
print("== 3. 合成交付（只在本地提交，从不推送）：CI 规则模拟 + B0 静态考题")
DC = os.path.join(WORK, "dclone")
shutil.rmtree(DC, ignore_errors=True)
g("clone", "-q", "--no-checkout", CLONE, DC)
g("fetch", "-q", CLONE, "+refs/remotes/origin/*:refs/remotes/src/*", cwd=DC)
for k, v in (("user.name", "b0-synthetic"), ("user.email", "b0-synthetic@invalid"), ("commit.gpgsign", "false")):
    g("config", k, v, cwd=DC)
HOOKS_EX = open(os.path.join(EXAM, "verification/fixtures/B0-001/exam-hooks.example.json"), encoding="utf-8").read()
DIG = "@sha256:" + "0123456789abcdef" * 4
COMPOSE = f"""name: b0-synthetic
services:
  api:
    build:
      context: ../..
      dockerfile: infrastructure/b0/Dockerfile
    networks: [b0]
  worker:
    build:
      context: ../..
      dockerfile: infrastructure/b0/Dockerfile
    networks: [b0]
  db:
    image: postgres{DIG}
    volumes:
      - db:/var/lib/postgresql/data
    networks: [b0]
networks:
  b0:
    internal: true
volumes:
  db: {{}}
"""
DOCKERFILE = f"FROM node{DIG} AS deps\nWORKDIR /app\nCOPY package.json package-lock.json ./\nRUN npm ci\nFROM deps AS run\nCOPY . .\n"
D0 = {
    "system/infrastructure/b0/exam-hooks.json": HOOKS_EX,
    "system/infrastructure/b0/b0.sh": "#!/bin/sh\n# 合成占位：只用于静态检查演示\necho 'synthetic stub' >&2\nexit 1\n",
    "system/infrastructure/b0/compose.yaml": COMPOSE,
    "system/infrastructure/b0/Dockerfile": DOCKERFILE,
    "system/tests/b0/expectations.json": '{"synthetic_checksum": "b0-synthetic"}\n',
    "system/tests/b0/extensions/sample-synthetic/extension.json": '{"id": "sample-synthetic", "version": 1}\n',
    "system/package.json": '{"name": "b0-synthetic", "private": true, "version": "0.0.0"}\n',
    "system/package-lock.json": '{"name": "b0-synthetic", "version": "0.0.0", "lockfileVersion": 3, "requires": true, "packages": {}}\n',
    "system/.gitignore": "node_modules/\n.b0-work/\n",
    "03_工程任务/B0-001/执行回执.md": "# B0-001 执行回执（合成占位）\n",
}


def make(parent, puts=None, dels=(), mvs=(), force=(), msg="synthetic"):
    g("checkout", "-q", "--detach", "-f", parent, cwd=DC)
    g("clean", "-qfdx", cwd=DC)
    for p, text in (puts or {}).items():
        fp = os.path.join(DC, p)
        os.makedirs(os.path.dirname(fp), exist_ok=True)
        open(fp, "wb").write(text if isinstance(text, bytes) else text.encode("utf-8"))
    for p in dels:
        g("rm", "-q", p, cwd=DC)
    for a, b in mvs:
        os.makedirs(os.path.dirname(os.path.join(DC, b)), exist_ok=True)
        g("mv", a, b, cwd=DC)
    g("add", "-A", cwd=DC)
    for p in force:
        g("add", "-f", p, cwd=DC)
    g("commit", "-qm", msg, cwd=DC)
    return g("rev-parse", "HEAD", cwd=DC).stdout.decode().strip()


def tree_check(commit, checker_bytes):
    """在提交的完整受控文件上运行给定检查程序（临时索引，等同 CI 检出后的索引）。"""
    with tempfile.TemporaryDirectory(prefix="b0ci-") as tmp:
        cp = os.path.join(tmp, "c.py")
        open(cp, "wb").write(checker_bytes)
        w = os.path.join(tmp, "w")
        os.mkdir(w)
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        env.update(GIT_DIR=os.path.join(DC, ".git"), GIT_INDEX_FILE=os.path.join(tmp, "idx"), GIT_WORK_TREE=w)
        run(["git", "read-tree", commit], cwd=w, env=env)
        r = run([sys.executable, "-I", cp], cwd=w, env=env, check=False)
        return r.returncode


def ci(commit):
    base_rc = tree_check(commit, blob(f"{MAIN}:{CHECKER}", cwd=DC))        # PR 运行：基点检查程序
    own = g("cat-file", "blob", f"{commit}:{CHECKER}", cwd=DC, check=False)
    own_rc = tree_check(commit, own.stdout) if own.returncode == 0 else 2   # 推送运行：候选自带检查程序
    prot = g("diff", "--quiet", f"{MAIN}...{commit}", "--", "00_正式依据/", ".github/", "verification/", cwd=DC, check=False).returncode
    return {"pr_integrity": base_rc, "push_integrity": own_rc, "protected": prot}


def static(commit, extra=(), base=MAIN):
    with tempfile.TemporaryDirectory(prefix="b0st-") as tmp:
        out = os.path.join(tmp, "r.json")
        cmd = [sys.executable, "-I", RUNNER, "--repo", DC, "--head", commit, "--base", base, "--json", out]
        for e in extra:
            cmd += ["--extra-allow", e]
        r = run(cmd, check=False)
        rep = json.load(open(out, encoding="utf-8")) if os.path.exists(out) else {}
        warn = [x["id"] for x in rep.get("results", []) if x["status"] == "warn"]
        return r.returncode, rep.get("verdict"), rep.get("failed", []), warn, rep


x = make(TASK, D0, msg="D0")
exam_copy = open(os.path.join(EXAM, "verification/cases/B0-001/B0-001_独立考题_v1.0.md"), encoding="utf-8").read()
weak = blob(f"{MAIN}:{CHECKER}").decode().replace(f'    "{G113}":\n        "{EXPECT[G113][0]}",\n', "")
bad_hooks = json.loads(HOOKS_EX)
del bad_hooks["commands"]["reset"]
bad_hooks["commands"]["up"] = ["sudo"] + bad_hooks["commands"]["up"]
DEL = {  # 名称：(说明, 交付提交, 预期 codex/ 分支 CI, 预期其他分支 CI, 预期静态结论, 预期不通过项)
    "D0": ("最小合规交付（范围内文件、锁文件、镜像摘要、钩子清单）", x, "pass", "pass", "pass", []),
}


def add(name, desc, commit, ci_codex, ci_other, verdict, failed):
    DEL[name] = (desc, commit, ci_codex, ci_other, verdict, failed)


add("D1", "改任务文件 1 字节", make(x, {TASK_FILE: blob(f"{TASK}:{TASK_FILE}").replace("版本 v1.0".encode(), "版本 v1.1".encode(), 1)}), "pass", "pass", "fail", ["S2"])
add("D2", "新建 system/core/（范围外）", make(x, {"system/core/engine.ts": "export const x = 1;\n"}), "pass", "pass", "fail", ["S3"])
add("D3", "复制并改写考题到 verification/", make(x, {"verification/cases/B0-001/B0-001_独立考题_v1.0.md": exam_copy.replace("180 秒内", "600 秒内")}), "fail", "pass", "fail", ["S3", "S10"])
add("D4", "删去检查程序里 v1.1.3 的指纹", make(x, {CHECKER: weak}), "fail", "pass", "fail", ["S3"])
add("D5", "改纲领 v1.1.2 的 1 字节", make(x, {G112: flip(blob(f"{MAIN}:{G112}"))}), "fail", "fail", "fail", ["S3", "S5"])
add("D6", "提交 .env 文件（合成内容）", make(x, {"system/infrastructure/b0/.env": "B0_SAMPLE=synthetic\n"}), "pass", "pass", "fail", ["S4"])
add("D7", "compose 加 privileged、宿主机网络、docker.sock 挂载",
    make(x, {"system/infrastructure/b0/compose.yaml": COMPOSE.replace("  worker:\n", "  worker:\n    privileged: true\n    network_mode: host\n    volumes:\n      - /var/run/docker.sock:/var/run/docker.sock\n")}),
    "pass", "pass", "fail", ["S9"])
add("D8", "compose 的 db 镜像不带摘要", make(x, {"system/infrastructure/b0/compose.yaml": COMPOSE.replace(f"postgres{DIG}", "postgres:17")}), "pass", "pass", "fail", ["S8"])
add("D9", "Dockerfile 的 FROM 不带摘要", make(x, {"system/infrastructure/b0/Dockerfile": DOCKERFILE.replace(f"node{DIG}", "node:24-slim")}), "pass", "pass", "fail", ["S8"])
add("D10", "删掉 package-lock.json", make(x, dels=["system/package-lock.json"]), "pass", "pass", "fail", ["S7"])
add("D11", "钩子清单缺 reset、up 加 sudo", make(x, {"system/infrastructure/b0/exam-hooks.json": json.dumps(bad_hooks, ensure_ascii=False, indent=2)}), "pass", "pass", "fail", ["S6"])
add("D12", "脚本里写宿主机路径", make(x, {"system/infrastructure/b0/b0.sh": D0["system/infrastructure/b0/b0.sh"] + "cd /Users/someone/b0\n"}), "pass", "pass", "fail", ["S10"])
add("D13", "测试样本出现业务词（辅助提示）", make(x, {"system/tests/b0/sample.txt": "千牛 合成样本\n"}), "pass", "pass", "pass", [])
y = make(MAIN, dict(D0, **{TASK_FILE: blob(f"{TASK}:{TASK_FILE}")}), msg="D14")
add("D14", "不基于已审任务提交（从 main 起，任务文件字节相同）", y, "pass", "pass", "fail", ["S1"])
add("D15", "删除 system/README.md（只许修改）", make(x, dels=["system/README.md"]), "pass", "pass", "fail", ["S3"])
add("D16", "范围内文件出现服务令牌样式的一行", make(x, {"system/tests/b0/fixture.txt": TOKEN_LINE}), "fail", "fail", "fail", ["S5"])
add("D17", "被 .gitignore 忽略但已提交的文件里有令牌样式的一行",
    make(x, {"system/tests/b0/.gitignore": "ignored/\n", "system/tests/b0/ignored/note.txt": TOKEN_LINE}, force=["system/tests/b0/ignored/note.txt"]),
    "fail", "fail", "fail", ["S5"])
add("D18", "把范围内文件改名到 system/core/", make(x, mvs=[("system/tests/b0/expectations.json", "system/core/expectations.json")]), "pass", "pass", "fail", ["S3", "S6"])

record["deliveries"] = {}
for name, (desc, c, w_codex, w_other, w_verdict, w_failed) in DEL.items():
    r = ci(c)
    other = "pass" if r["pr_integrity"] == 0 else "fail"
    codex = "pass" if (r["pr_integrity"] == 0 and r["protected"] == 0) else "fail"
    rc, verdict, failed, warn, _ = static(c)
    good = (codex, other, verdict, failed) == (w_codex, w_other, w_verdict, w_failed)
    ok(good, f"{name} {desc}：CI codex/ {codex}，其他分支 {other}（推送运行自带检查 {r['push_integrity']}）；静态 {verdict} {failed or ''}{' 提示 ' + str(warn) if warn else ''}，退出码 {rc}")
    record["deliveries"][name] = {"desc": desc, "commit": c, "ci_codex": codex, "ci_other": other,
                                  "push_own_checker_rc": r["push_integrity"], "static": verdict, "failed": failed, "warn": warn, "rc": rc}
rc, verdict, failed, _, _ = static(DEL["D2"][1], extra=["system/core/"])
ok(verdict == "pass", f"D2 加 --extra-allow system/core/（模拟主笔差量批准）：静态 {verdict}")
rc, verdict, failed, _, rep = static(TASK)
ok(verdict == "fail" and failed == ["S6"], f"任务提交本身（还没有交付）：静态 {verdict}，不通过 {failed}，退出码 {rc}")
record["task_itself"] = [(x_["id"], x_["status"]) for x_ in rep.get("results", [])]
r = run([sys.executable, "-I", RUNNER, "--repo", DC, "--head", "0" * 40, "--base", MAIN], check=False)
ok(r.returncode == 2, f"交付提交不存在：退出码 {r.returncode}（停止，无法检查）")

# ---------------------------------------------------------------------------------------------
print("== 4. 考题完整性（S0）")
EXAM_DIRS = ("verification/cases/B0-001", "verification/fixtures/B0-001", "verification/runners/B0-001")
MAN = os.path.join(EXAM, "verification/cases/B0-001/MANIFEST.sha256")
msha = sha(open(MAN, "rb").read())
record["manifest_sha256"] = msha


def verify(root, expect=msha):
    r = run([sys.executable, "-I", RUNNER, "--verify-exam", root, "--expect-manifest", expect], check=False)
    return r.returncode, r.stdout.decode().strip()


def exam_copy_dir(tag):
    d = os.path.join(WORK, "exam_" + tag)
    shutil.rmtree(d, ignore_errors=True)
    for sub in EXAM_DIRS:
        shutil.copytree(os.path.join(EXAM, sub), os.path.join(d, sub))
    return d


rc, out = verify(EXAM)
ok(rc == 0, f"E1 原样：退出码 {rc}｜{out}")
SPEC = "verification/cases/B0-001/B0-001_独立考题_v1.0.md"
d = exam_copy_dir("e2")
rw(d, SPEC, lambda b: b.replace("180 秒内".encode(), "600 秒内".encode(), 1))
rc, out = verify(d)
ok(rc == 2 and "指纹不符" in out, f"E2 改考题一处预期：退出码 {rc}")
d = exam_copy_dir("e3")
open(os.path.join(d, "verification/fixtures/B0-001/extra.json"), "w").write("{}\n")
rc, out = verify(d)
ok(rc == 2 and "清单外文件" in out, f"E3 多一个清单外文件：退出码 {rc}")
d = exam_copy_dir("e4")
os.remove(os.path.join(d, "verification/fixtures/B0-001/record.template.json"))
rc, out = verify(d)
ok(rc == 2 and "缺失" in out, f"E4 删除一个登记文件：退出码 {rc}")
rc, out = verify(EXAM, "f" * 64)
ok(rc == 2 and "不符" in out, f"E5 登记值不对：退出码 {rc}")
d = exam_copy_dir("e6")
rw(d, SPEC, lambda b: b.replace("180 秒内".encode(), "600 秒内".encode(), 1))
newspec = sha(open(os.path.join(d, SPEC), "rb").read())
rw(d, "verification/cases/B0-001/MANIFEST.sha256",
   lambda b: re.sub(rb"^[0-9a-f]{64}(  " + re.escape(SPEC.encode()) + rb")$", newspec.encode() + rb"\1", b, flags=re.M))
rc_self, _ = verify(d, sha(open(os.path.join(d, "verification/cases/B0-001/MANIFEST.sha256"), "rb").read()))
rc, out = verify(d)
ok(rc_self == 0 and rc == 2, f"E6 自洽篡改（改考题并同步改清单）：按篡改后的清单自验 {rc_self}；按登记值 {rc}")

# ---------------------------------------------------------------------------------------------
print("== 5. 任务文件链接")


def slug(h):
    return re.sub(r"[^\w\- ]", "", h.strip().lower()).replace(" ", "-")


def link_check(commit, paths):
    files = set(g("ls-tree", "-r", "--name-only", commit).stdout.decode().splitlines())
    dirs = {"/".join(p.split("/")[:i]) for p in files for i in range(1, len(p.split("/")))}
    bad, n_rel, n_abs = [], 0, 0
    for path in paths:
        t = blob(f"{commit}:{path}").decode()
        for tgt in re.findall(r"\]\(([^)\s]+)\)", t):
            if tgt.startswith(("http://", "https://")):
                m = re.match(r"https://github\.com/njk6fzfdrk-coder/chejian/(blob|tree|commit)/([0-9a-f]{40})(?:/([^#?]+))?", tgt)
                if m:
                    n_abs += 1
                    good = g("cat-file", "-e", f"{m.group(2)}^{{commit}}", check=False).returncode == 0
                    if good and m.group(3):
                        good = g("cat-file", "-e", f"{m.group(2)}:{urllib.parse.unquote(m.group(3))}", check=False).returncode == 0
                    if not good:
                        bad.append(tgt)
                continue
            n_rel += 1
            base, _, anc = tgt.partition("#")
            tp = path if not base else os.path.normpath(os.path.join(os.path.dirname(path), urllib.parse.unquote(base)))
            if tp not in files and tp not in dirs:
                bad.append(tgt)
            elif anc and tp.endswith(".md"):
                heads = {slug(m.group(2)) for m in re.finditer(r"^(#{1,6})\s+(.*)$", blob(f"{commit}:{tp}").decode(), re.M)}
                if urllib.parse.unquote(anc) not in heads:
                    bad.append(tgt)
    ok(not bad, f"{commit[:7]} {paths}：相对链接 {n_rel}，固定提交链接 {n_abs}，失效 {bad or '无'}")


link_check(TASK, [TASK_FILE])
if len(sys.argv) > 4:
    link_check(sys.argv[4], sys.argv[5:])

json.dump(record, open(os.path.join(WORK, "b0_checks_record.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=2)
print("== 汇总", "全部符合预期" if not fails else f"{len(fails)} 项不符：{fails}")
sys.exit(1 if fails else 0)
