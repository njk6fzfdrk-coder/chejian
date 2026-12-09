# 产品代码入口

`system/` 是产品代码的唯一根目录。长期归属与依赖以[路线图 §3–4](../02_主笔方案/第一代建设执行路线_v1.1.md)为准。INIT-001 仅交付这个入口；具体包、构建命令和运行方式待 B0 验证。

| 以后在哪里找 | 负责什么 |
|---|---|
| `contracts/` | 交换协议、版本化接口和数据或能力契约。 |
| `core/` | 身份、权限、运行账本、状态、调度、批准、反馈等固定机制。内核只依赖通用契约和通用组件。 |
| `domains/` | 同一底座上的经营运行与创新探索。 |
| `extensions/` | 外部系统连接器、原子工具、可复用业务能力、模型适配。运行时获准启用的定义进入注册表，实际调用及结果进入运行账本。 |
| `apps/` | OA、API 和后台工作入口。 |
| `infrastructure/` | 数据库、存储、环境和部署适配。 |
| `tests/` | 开发者随实现维护的开发与集成测试。独立验收见[考卷入口](../verification/README.md)。 |

实际任务获准并产生第一份实现时再建立相应目录。当前技术取自[候选原文](../02_主笔方案/技术路线候选.md)，后续依赖边界由 B0 和相应阶段的工程试验核验。

## B0 合成验证环境

在仓库的 `system/` 目录执行以下命令。云端工作流负责固定提交检出、考卷核对、静态检查、净化环境及断网。三个服务分别负责网页及 HTTP 接口、模拟任务、数据库。Compose 项目按命名空间划分内部网络、数据库卷和原件卷。

```sh
python3 infrastructure/b0/b0.py prepare
python3 infrastructure/b0/b0.py init b0demo01
python3 infrastructure/b0/b0.py up b0demo01
python3 infrastructure/b0/b0.py test b0demo01
python3 infrastructure/b0/b0.py preview b0demo01 /tmp/b0-preview.html
python3 infrastructure/b0/b0.py backup b0demo01 /tmp/b0-synthetic.zip
python3 infrastructure/b0/b0.py restore /tmp/b0-synthetic.zip b0copy01
python3 infrastructure/b0/b0.py up b0copy01
python3 infrastructure/b0/b0.py down b0demo01
```

`prepare` 从 Docker 官方镜像仓库和 npm 官方仓库取固定镜像、锁定依赖并构建。随后各命令只使用已准备好的镜像。命名空间以 b0 开头，后跟 4–16 个小写英文字母或数字。还原要选新名字。备份期间会暂停该项目的写入服务，完成后恢复原先运行的服务。备份同时包含数据库逻辑转储、文件原始字节及校验清单。只使用本试验的可信合成备份。停止保留数据。明确要丢弃某个测试命名空间时，运行 `python3 infrastructure/b0/b0.py reset <命名空间>`。

网页在项目内部的 `http://api:3000/` 按请求读取 PostgreSQL 的服务状态、后台心跳和最近任务。预览命令在检出目录之外写出只含本次网页内容的离线 HTML，可在 Mac 浏览器打开。15 个考试接口及其参数在[运行清单](infrastructure/b0/exam-hooks.json)。六组开发试验、实际结果和独立验收交接见[执行回执](../03_工程任务/B0-001/执行回执.md)。
