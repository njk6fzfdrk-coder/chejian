#!/usr/bin/env python3
"""只读：B0-001 开工前要用的 GitHub 侧事实（refs、PR #9、评论、检查、保护摘要、密钥/变量/环境数量、Actions 用量、Codespaces 机器）。"""
import json, subprocess, sys
R = "repos/njk6fzfdrk-coder/chejian"
def api(path, paginate=False):
    cmd = ["gh", "api", "-H", "Accept: application/vnd.github+json", path] + (["--paginate", "--slurp"] if paginate else [])
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode:
        return {"_error": r.stderr.strip()[:200]}
    return json.loads(r.stdout)
out = {}
out["time"] = subprocess.run(["date", "-u", "+%Y-%m-%dT%H:%M:%SZ"], capture_output=True, text=True).stdout.strip()
pr = api(f"{R}/pulls/9")
out["pr9"] = {k: pr.get(k) for k in ("state", "draft", "merged", "title")} | {"head": pr["head"]["sha"], "head_ref": pr["head"]["ref"], "base": pr["base"]["sha"], "updated_at": pr.get("updated_at")}
out["main"] = api(f"{R}/branches/main")
out["main"] = {"sha": out["main"]["commit"]["sha"], "protected": out["main"].get("protected"),
               "protection": out["main"].get("protection")}
cm = [c for page in api(f"{R}/issues/9/comments", True) for c in page]
out["pr9_comments"] = [{"id": c["id"], "user": c["user"]["login"], "created": c["created_at"], "updated": c["updated_at"],
                        "first_line": c["body"].splitlines()[0][:80] if c["body"] else ""} for c in cm]
rv = [r for page in api(f"{R}/pulls/9/reviews", True) for r in page]
out["pr9_reviews"] = len(rv)
runs = api(R + "/actions/runs?head_sha=8109244b72f7b6a34a813feeac2957dc5a1ab463")
out["task_runs"] = [{"id": x["id"], "event": x["event"], "status": x["status"], "conclusion": x["conclusion"], "name": x["name"]} for x in runs.get("workflow_runs", [])]
mruns = api(f"{R}/actions/runs?head_sha=66f29467afef39013b39c40ab66dbb7e2a02c39d")
out["main_runs"] = [{"id": x["id"], "event": x["event"], "conclusion": x["conclusion"]} for x in mruns.get("workflow_runs", [])]
allr = [r for page in api(f"{R}/actions/runs?per_page=100", True) for r in page["workflow_runs"]]
out["runs_total"] = len(allr)
out["workflows"] = [(w["path"], w["state"]) for w in api(f"{R}/actions/workflows").get("workflows", [])]
for k in ("actions/secrets", "actions/variables", "environments", "codespaces/secrets", "dependabot/secrets"):
    v = api(f"{R}/{k}")
    out[k] = v.get("total_count", v.get("_error"))
out["rulesets"] = api(f"{R}/rulesets")
m = api(f"{R}/codespaces/machines")
out["codespaces_machines"] = [(x["name"], x["cpus"], x["memory_in_bytes"] // 2**30, x["storage_in_bytes"] // 2**30) for x in m.get("machines", [])] if "machines" in m else m
dc = api(f"{R}/codespaces/devcontainers")
out["devcontainers"] = dc.get("total_count", dc.get("_error"))
refs = subprocess.run(["git", "ls-remote", "https://github.com/njk6fzfdrk-coder/chejian.git"], capture_output=True, text=True).stdout.splitlines()
out["refs"] = [l.split("\t")[1] + " " + l.split("\t")[0][:7] for l in refs]
st = subprocess.run(["gh", "auth", "status", "--active"], capture_output=True, text=True)
out["token_scopes"] = [l.strip() for l in (st.stdout + st.stderr).splitlines() if "scopes" in l.lower() or "Logged in" in l]
json.dump(out, open(sys.argv[1], "w"), ensure_ascii=False, indent=1)
print(json.dumps(out, ensure_ascii=False, indent=1)[:6000])
