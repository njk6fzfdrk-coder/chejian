# INIT-002 Codex 并行预检回执

**执行者**为 Codex。2026-12-08 在 macOS 的独立工作区执行。GitHub 连接器可从指定私有库读取固定版本、向候选分支提交文件、读回内容并向下一会话交接。本机默认 Git 与 gh 没有取得本库内容，Docker 在本环境不可用。

负责人本轮授权和[主笔并行通知](https://github.com/njk6fzfdrk-coder/chejian/pull/2#issuecomment-7520396459)将此次写入限定为 `codex/init-002-preflight` 上的合成探针和本回执。**授权状态为本轮预检已授权，执行状态为候选交付，验证状态为 Codex 实测、待独立复核。** 最终版本发布后，主笔和审查者需按最终标准决定可引用哪些证据。

## 从共同快照恢复的四个答案

从远端固定提交按顺序读取 README、CURRENT_STATE 和它们指向的 INIT-001 原件，先记录答案，再读 PR #2 候选。另外开了一份未继承原聊天内容的 Codex 上下文，以同一提交的三个 Git 对象独立盲读，得到相同答案。[共同快照](https://github.com/njk6fzfdrk-coder/chejian/tree/49514d4d37b9196503a5cf4d4a6cfe13f6e87c41)

| 问题 | 从共同快照恢复的答案 |
|---|---|
| 当前阶段 | 阶段 0 的启动准备。INIT-001 的工程交付待独立验收。 |
| 当时授权的任务 | CURRENT_STATE 记载负责人已直接授权 INIT-001 v1.2 初始化 chejian。任务原件保留起草时的状态，原件及状态文件分别取证。 |
| 下一步 | INIT-002 是下一项候选，由主笔出单、独立审查并获授权后验证跨会话接手。在今天的单独授权下，Codex 先做这两份文件的预检。 |
| 我的角色 | 建设期 Codex 实施、测试并提交原始证据。未来经营期 Codex 也承担执行，但具体生产权限须另行实测。方案裁决、cc 的独立技术验收和负责人放行分别由对应角色承担。 |

入口对象依次为 `README.md`（`65a7bcc92aeb8eba9a68e05ca37130ecf0c2dc4e`）、`CURRENT_STATE.md`（`b66206123b3143e793ee1a86181cd2c0d3d53de2`）、`03_工程任务/INIT-001/任务单_v1.2.md`（`1edfd097288b3c7657ac0ee432bbca3cc203183c`）。本机用 `git show <共同提交>:<路径>`、`git rev-parse <共同提交>:<路径>` 复核，退出 0。角色表另按 blob `a73e54c2cff040e1db774be197ee862c5fd5e7ac` 核对。此项验证 Codex 工作区接手和 Codex 上下文间的读回，ChatGPT、Claude 网页版新对话的实测由各方提供。

## 输入版本和工作区

| 输入 | 读到的版本和证据 |
|---|---|
| 正式起点 | 私有库 `njk6fzfdrk-coder/chejian`，默认分支 `main`。基点 `49514d4d37b9196503a5cf4d4a6cfe13f6e87c41`，树 `76eef9a3e6dba64bf2c4d1d14346690161638518`。分支 API 当时返回 `protected=true` 及必过的 `repository-integrity`。 |
| 现行依据 | 北极星 v1.1、纲领 v1.1.2、路线 v1.0、INIT-001 v1.2 的本地 Git 对象按原始字节重算 SHA-256，与 INIT-002 候选所列的四个固定值逐项匹配。 |
| 历史回执草稿 | [PR #1](https://github.com/njk6fzfdrk-coder/chejian/pull/1) 为打开的草稿，头为 `f2d6c0a99552ad8936145d3b2edd42cd2e878ff3`，未合入共同快照。 |
| INIT-002 候选任务 | [任务原件](https://github.com/njk6fzfdrk-coder/chejian/blob/45a872d78794aaf1790875bb524913afc0f23c71/03_工程任务/INIT-002/任务单_v1.0.md) 提交 `45a872d78794aaf1790875bb524913afc0f23c71`，树 `511111c422ae60518f660d82457e151154225681`，blob `027347575b253af88dc7c3cda2524736f998de98`，10939 字节，SHA-256 `dccc22565e5a0d2fcb7a90839c4eccae43b96e7a637cb5c210eaaf908fc33511`。从远端 blob 取回原始内容，重算 Git 对象号及 SHA-256，退出 0。 |
| 主笔交接 | 读取 [PR #2](https://github.com/njk6fzfdrk-coder/chejian/pull/2) 时头为 `2e77a7bfa8461d15f1b8882319d79d0647cfae5b`。任务 blob 与上项相同，另含主笔自己的连接回执。执行依据为负责人本轮指令和该 PR 指定评论，不将候选任务或主笔回执视作正式放行。 |
| 独立工作区 | `~/.codex/worktrees/chejian-init-002-preflight/chejian`。`git worktree add -b codex/init-002-preflight <工作区> <共同提交>` 退出 0，开工时 `git status --porcelain` 为空。`git remote get-url origin` 返回 `https://github.com/njk6fzfdrk-coder/chejian.git`。 |

## 连接与工具的实际结果

宿主为 macOS 27.2.1 arm64，zsh 5.9，Git 2.54.0，gh 2.100.0，Python 3.9.6。`codex --version` 退出 0，显示 `codex-cli 0.174.0-alpha.17`。CLI 提示沙箱无法创建 PATH 别名，实际终端命令和 Git 对象操作仍可运行。

| 实测 | 命令或接口 | 实际返回 |
|---|---|---|
| 终端写入与读回 | `/bin/zsh -f` 在临时目录写合成标记，再读回逐字比较 | 退出 0，得到 `terminal write/read OK`。 |
| 本机 gh 身份 | `gh api user --jq .login` | 退出 0，GitHub 返回 `jw9263295-droid`。 |
| 本机 gh 对本库读取 | `gh api repos/njk6fzfdrk-coder/chejian`（仅选取元数据） | 退出 1，HTTP 404。该登录未能读取本私有库。 |
| 本机原生 HTTPS Git | `GIT_TERMINAL_PROMPT=0 git -c credential.interactive=false ls-remote --heads origin refs/heads/main` | 退出 128，远端返回 `Repository not found`。原生读取失败，未用该线路推送，也未切换他方凭据。 |
| 本机 Docker | `command -v docker`，随后 `docker version` | 分别退出 1、127。系统和用户的常见 Docker 应用、五个常见 CLI 位置、两个默认套接字均未找到，DOCKER_HOST 和 DOCKER_CONTEXT 均未设置。本机未能运行容器，独立云端环境尚无本次证据。 |
| Codex GitHub 连接器 | 查询认证登录、仓库元数据、协作者权限、固定提交与文件对象，再实际创建候选分支并快进该分支 | 登录 `njk6fzfdrk-coder`。该库元数据显示读、推送及账号级管理员权限，协作者接口返回 `admin`。本次实际证实的是候选分支读写和交付。主笔回执中也是该账号，双方之间的 GitHub 身份隔离未建立。 |
| 评论能力 | 按链接从该仓库读取指定评论号 `7520396459` | 已读到主笔原文。本次通知指定用草稿 PR 交付，写评论未实测。 |

## 探针、提交和交接

[探针提交](https://github.com/njk6fzfdrk-coder/chejian/commit/adc5271ee4626e54aef6060b16ce3a43a083b2ea) 的唯一父提交是共同快照。只有 `03_工程任务/INIT-002/合成探针_预检.md` 被加入该提交。GitHub 记录的作者和提交账号均为 `njk6fzfdrk-coder`，操作方为 Codex。工作区内用 `git add -- <探针路径>` 暂存，再用 `git write-tree` 得到树 `028268655c202b4e62621cf8e258406ef8cabf42`，与连接器建立的远端树一致。远端引用使用期望旧 SHA 和 `force=false` 快进成功。`git commit-tree <树> -p <父提交> -F -` 在本机使用已读回的同一作者、时间与消息重建提交，退出 0，原生 Git 的提交号与 GitHub 的 `adc5271ee4626e54aef6060b16ce3a43a083b2ea` 完全一致。工作区同步后为干净状态。

| 证据 | 实际观测 |
|---|---|
| 上传前完整性检查 | 在起始工作区运行 `python3 .github/workflows/check_integrity.py`，22 个文件、2 份基线、0 个发现，退出 0。暂存探针后再运行，23 个文件、2 份基线、0 个发现，退出 0。两份预检文件均暂存后再次实测，24 个文件、2 份基线、0 个发现，退出 0。 |
| 远端读回 | 按提交差异和 Git blob 各读一次。探针为 89 字节（含末尾 LF），blob `7fd79558e8905825a825a8bfcfbe90a0c4348fda`，SHA-256 `35b8907189f16bf99229d67cdcd8a274737bbd0d821091679af9d15fc5ccea1a`，与本地相同。 |
| 跨上下文交接 | 向另一 Codex 上下文仅提供上述提交链接。该上下文通过自己的 GitHub 连接器从远端差异找到文件，读回正文并独立返回同一对象号、89 字节和上述 SHA-256。接收方所见登录仍是 `njk6fzfdrk-coder`。负责人的本轮消息只提供通知和仓库链接，无须人工转抄探针。 |
| GitHub 检查 | 探针提交的 push 作业 `repository-integrity` 已完成并成功，受保护路径检查步骤也成功。[原始作业日志](https://github.com/njk6fzfdrk-coder/chejian/actions/runs/48085531809/job/147544869442) |
| 最终交付定位 | 对共同快照的最终差异仅新增[合成探针](合成探针_预检.md)和本回执。草稿 PR 给出最终头提交、两份文件的读回结果及该版本的检查入口。提交号由 GitHub 产生，避免回执包含自身哈希。 |

当前可走的交接路径是使用已核实的 GitHub 连接器，传递候选 PR 或固定提交链接。剩余事项为本机 Git/gh 的本库授权、Docker 可运行环境、不同角色的独立账号，以及 cc 与主笔对本轮候选的实际接收和复核。待最终任务确定后按其标准复用相符的证据。本轮交付不关闭 INIT-001 或 INIT-002 的整体验收。
