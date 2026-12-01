# 电商售后多 Agent 工单系统

面向电商售后的多模态、多 Agent 系统。当前阶段 **P2 政策知识库与审批执行闭环**：支持 DeepSeek 兼容接口、版本化政策检索、代码资格判断、不可变方案、独立人工审批、持久化暂停恢复与模拟售后操作。

**现在能体验：**默认 Mock 免费验证文本及审批流程，或在本机配置密钥后调用真实文本模型。政策答案显示出处、版本与条款；授权人员批准具体方案后，Worker 恢复同一运行并登记模拟结果。稳定操作编号防止重放产生第二次效果。

**当前边界：**政策和订单均为合成数据，仅支持 CNY。退款只改模拟账本，退货只登记退货单，即时退款为零；破损、争议或事实不足转人工。尚未接入支付、图片理解或客户登录。本版本仅适合本机演示，拒绝 `APP_ENV=production`。完整步骤见 `docs/runbooks/p2-after-sales.md`。

本轮实现、实测证据和待验收项见 [P2 实施与验收记录](docs/runbooks/p2-acceptance.md)。真实语义模型比较因下载超时尚未完成；已通过的词法及 Mock 闭环不代表真实模型质量。

## 快速启动

支持 `git clone` 或 GitHub **Code → Download ZIP**；ZIP 解压后进入含 `compose.yaml` 的目录即可，不依赖 `.git`。

前提：Docker Engine / Docker Desktop **Linux containers**（Docker Engine 24+、Compose v2.24+）、宿主机 Python 3.10+（只负责标准库初始化与 smoke）。首次启动需要访问 Docker Hub、PyPI、npm；默认 `RAG_MODE=hybrid` 还需下载本地 CPU 语义模型。无法连接模型源时，先运行初始化，将本机 `.env` 的 `RAG_MODE` 明确设为 `lexical` 再启动，可验收审批闭环；词法结果不能作为真实语义检索质量证明。日常 Python/Node 在容器中运行。

Windows 也可以直接双击根目录 **`start.cmd`**，自动初始化私密配置、构建/启动 Docker 服务并验证工单处理链路。首次运行先启动 Docker Desktop；下载 ZIP 后同样可用。窗口会保留运行结果；命令行自动调用使用 `start.cmd --no-pause`，失败返回非零退出码。关闭窗口不会停止容器。

Windows PowerShell：

```powershell
./scripts/setup.ps1
./scripts/dev.ps1
python scripts/smoke.py
```

如果 PowerShell 策略限制脚本，可用不修改系统策略的等价命令：

```powershell
python scripts/bootstrap.py
docker compose -f compose.yaml -f compose.dev.yaml up --build -d --wait --wait-timeout 240
python scripts/smoke.py
```

Linux / macOS：

```sh
sh scripts/setup.sh
sh scripts/dev.sh
python3 scripts/smoke.py
```

打开 **http://127.0.0.1:18080**。默认只绑定回环地址，数据库与 Redis 不发布宿主端口。端口占用时，修改本机 `.env` 中的 `HTTP_PORT` 后重新启动。

本机编辑器打开初始化生成的 `.env`，把 `DEMO_API_TOKEN` 的值填到页面“本机演示令牌”。该令牌不是模型密钥，只保存在当前页面内存。示例订单：`DEMO-1001`（运输延迟）、`DEMO-1002`（已签收）。工单回复完成后不会自动关闭。

初始化为缺失的 `.env` 生成独立随机凭据和 `COMPOSE_PROJECT_NAME`，旧配置只追加缺少的 P2 字段；现有密钥、端口及显式设置均保留。不同项目名隔离容器、数据卷和本地镜像，多份安装同时运行还需分别设置 `HTTP_PORT`。配置不合法会明确报错，`.env.example` 只含公开模板。不要把真实客户、图片、密钥填入演示消息。

## 常用操作

```sh
# 状态与日志
docker compose -f compose.yaml -f compose.dev.yaml ps
docker compose -f compose.yaml -f compose.dev.yaml logs --tail 60 api worker

# 停止容器并保留数据库与队列卷；重新启动沿用快速启动命令
docker compose -f compose.yaml -f compose.dev.yaml down

# 修改 Worker 代码后重启；API 与 Web 在开发模式下支持热更新
docker compose -f compose.yaml -f compose.dev.yaml restart worker
```

首次构建时间由网络决定。失败后可重新运行启动命令，查看具体构建步骤。不要在普通排错时使用 `down -v`，它会删除本项目的数据卷。

## 结构与执行流程

```text
浏览器 → Nginx → Next.js / FastAPI
                      ↓
             PostgreSQL 工单 + outbox（同一事务）
                      ↓
             Worker 内置 Beat 定期投递 → Redis
                      ↓
             Celery → LangGraph → PostgreSQL 检查点与结果
```

任务采用至少一次投递；30 秒后未完成的 outbox 事件可重发。PostgreSQL 行锁和终态检查防止同次执行重复写结果。当前单 Worker 容器包含一个 Beat，暂不支持直接横向复制 Worker。模型节点使用版本化检查点恢复；供应商响应和检查点提交之间崩溃仍可能重复收费，不保证模型请求恰好一次。

```text
apps/backend/      FastAPI、业务模型、迁移、LangGraph、任务与测试
apps/web/          Next.js 演示页面
scripts/           初始化、检查、smoke、敏感信息扫描
evals/             冻结合成文本评测案例
infra/nginx/       同源路由
docs/              设计、实施计划、依赖基线与运行手册
.github/workflows/ CI 与手动 ACR 镜像发布
```

业务路由需要 `Authorization: Bearer <本机演示令牌>`：

| 接口 | 用途 |
| --- | --- |
| `POST /api/v1/tickets` | `{message, order_id, client_request_id}`，可选 UUID 幂等键，返回工单与执行 ID |
| `GET /api/v1/tickets/{ticket_id}` | 查看工单状态 |
| `GET /api/v1/runs/{run_id}` | 查看执行状态与结果 |
| `POST /api/v1/tickets/{ticket_id}/messages` | 补充 `{message, order_id, client_message_id}`，返回同工单新轮次 |
| `GET /api/v1/tickets/{ticket_id}/messages` | 查看客户与客服消息历史 |
| `GET /health/live` | 进程存活与配置模式标识 |
| `GET /health/ready` | API 的数据库/Redis 依赖是否可用；不代表 Worker 就绪 |

本机单演示令牌没有客户间权限隔离，禁止据此作为公网客服。每次失败返回可追踪的 request_id，响应和应用日志不回显请求体、令牌或数据库连接串。

## P1 流程与 DeepSeek 配置

新运行依次执行 `classify → lookup_order → recommend → reply`，状态结构版本为 2。保留旧 `p0-mock-v1` 队列兼容。模型输出通过 JSON schema 校验，订单须来自输入的完整编号；显式订单冲突时索取确认，动作和工单状态由代码决定。可展示的理由与回复采用核实模板或合成说明；扩写未通过约束时使用核实模板，并标记 `reply_guarded`。

补充消息创建新的 `run_id/thread_id`，固定输入、模型身份与提示词版本，最多 10 轮、累计 16000 字符。最新消息优先表达当前诉求，仅补充详情时沿用历史问题。处理期间补充返回 409；`client_message_id` 为客户端生成的 UUID，相同编号及载荷重试返回同一运行。P2 等待审批期间可以修改方案，新轮次使旧方案失效；批准恢复使用原 `run_id/thread_id/operation_id`。

首条提交可携带 `client_request_id`，页面自动生成并在网络失败重试时复用；数据库唯一约束保证并发同键只创建一条工单。同键不同载荷返回 409，不传键保留旧客户端兼容，但无法保证首条请求重试幂等。P0 问答在读取历史或首次追问时持锁补齐，后续轮次持续保留。

订单冲突由代码独立检查当前正文中的完整编号，区分当前表单确认和历史继承；不依赖模型是否成功抽取。仅提供订单而无问题时索取描述，已签收但客户否认收到时转人工核实。运行连续失败三次后工单转为 `awaiting_agent`，可继续补充消息。

先以 Mock 启动成功，再在**本机根目录 `.env`** 补充以下字段。初始化脚本保留已有文件，旧 P0 配置缺少新字段时可手动追加，其他模板见 `.env.example`：

```dotenv
MODEL_PROVIDER=openai_compatible
MODEL_BASE_URL=https://api.deepseek.com
MODEL_API_KEY=填写自己的密钥
TEXT_MODEL=填写账号当前可用的模型标识
MODEL_TIMEOUT_SECONDS=30
MODEL_MAX_RETRIES=1
MODEL_MAX_TOKENS=1024
```

模型名按账号实际可用列表填写，代码不绑定历史别名。页面只填写 `DEMO_API_TOKEN`。修改后运行 `start.cmd`，Compose 会重建配置变化的服务。**真实模式的启动 smoke 会提交一条工单，通常包含 3 次模型请求，可能计费。**认证、超时、限流、非法 JSON、拒答或截断返回安全错误码，不会悄悄改成 Mock。

`.env.example` 是公开模板，模型密钥和模型名称默认留空；真实密钥只填本机 `.env`。`TEXT_MODEL` 填模型 ID，不能填密钥。

单个节点对 429、500/502/503/504、网络超时重试 `MODEL_MAX_RETRIES` 次（0–2）；单个运行失败最多尝试 3 次，已保存节点从检查点复用，整体受 Worker 600/660 秒时间限制。认证错误和非法输出不在节点内部重试。仍需执行节点的运行绑定 provider/base URL/model/prompt version，变更会报 `model_config_changed`，应先处理完队列或恢复原配置；图已完成但业务事务回滚时，可直接复用完成检查点提交结果。

需要费用估算时配置 `MODEL_INPUT_PRICE_PER_MILLION`、`MODEL_OUTPUT_PRICE_PER_MILLION` 与 `MODEL_COST_CURRENCY`。单价按服务商账单填写；缺少单价或用量时费用为 `null`。估算未区分缓存及复杂计费规则，以账单为准。

可选 Langfuse：设置 `LANGFUSE_ENABLED=true`、`LANGFUSE_BASE_URL`、`LANGFUSE_PUBLIC_KEY`、`LANGFUSE_SECRET_KEY` 后重新启动。默认关闭，只上传链路、节点、模型、用量与安全状态元数据；不上传客户正文或模型密钥，追踪故障不影响业务。

## 评测

先用 `setup-env.cmd` 创建根 `.venv`，再运行：

```powershell
.\eval.cmd
# 明确启用付费模型请求，先用一条案例验证
.\eval.cmd --real --limit 1
```

跨平台等价命令：使用已安装项目的解释器，在根目录运行 `python -m support_agent.evaluation`。默认不调用付费服务，真实调用必须显式传 `--real`。

冻结案例在 `evals/p1-cases.jsonl`，涵盖 5 类诉求、信息缺失、未知和冲突订单。被忽略的报告 `runtime/evaluation-{mock|real}.json` 包含分类准确率、Macro-F1、订单匹配、流程正确率、p50/p95、Token、费用完整性和失败案例。整体流程正确要求意图、订单和状态同时匹配，失败也计入分母。Mock 满分只用于流程回归，真实模型效果需真实评测确认。

## 开发与检查

宿主开发工具：uv 0.12.23、Python 3.12、Node.js 24、pnpm 11.25.0。容器路径不依赖开发者机器。

**Python 环境分工：**根目录 `.venv` 是宿主开发/检查环境（Python 3.12），依赖仍由 `apps/backend/pyproject.toml` 和 `uv.lock` 统一锁定；Docker 内 `/app/.venv` 是实际 API/Worker 的独立运行环境。原有 `apps/backend/.venv` 可以保留，但本地检查脚本已统一使用根环境。Node 依赖由 pnpm 管理，不安装进 Python 虚拟环境。

Windows 双击 **`setup-env.cmd`** 创建/同步根环境（需先安装 uv）；也可执行：

```powershell
.\setup-env.cmd --no-pause
.\.venv\Scripts\Activate.ps1
python -c "import sys; print(sys.executable)"
.\scripts\check.ps1
```

CMD 激活方式为 `call .venv\Scripts\activate.bat`。若 PowerShell 不允许激活，直接调用 `.venv\Scripts\python.exe` 即可。编辑器请选择此解释器。`.venv` 不上传、不随 ZIP 分发，其他用户下载后自行重建。运行 Docker 演示可直接用 `start.cmd`，无需先安装全部宿主开发工具。

```sh
uv python install 3.12
UV_PROJECT_ENVIRONMENT="$PWD/.venv" uv sync --project apps/backend --frozen --python-preference only-managed
pnpm --dir apps/web install --frozen-lockfile
# Windows: ./scripts/check.ps1
sh scripts/check.sh
pnpm --dir apps/web build
```

数据库迁移和检查点初始化由 `migrate` 一次性服务负责，成功后 API/Worker 才启动。运行 PostgreSQL 集成测试及重启验证的方法见 [本地验证手册](docs/runbooks/local-development.md)。

所有自有模块开头说明作用；Python 函数在函数体开头用中文 docstring 说明“功能、输入、输出”，前端函数使用对应的 JSDoc；匿名回调在相邻位置标注。生成代码与第三方依赖不修改。后续新增函数沿用此约定。

版本记录见 [依赖基线](docs/dependency-baseline.md)，本阶段实测范围见 [P1 验证记录](docs/runbooks/verification-p1-2026-11-28.md)。P0 历史记录保留在运行手册目录。

## GitHub、ACR 与 ECS

- CI 在无云账号、无模型密钥的情况下检查测试和 Linux 镜像。
- `publish-images.yml` 为 `main` 分支手动发布入口，使用 `acr-publish` GitHub Environment；分别发布 backend/web 镜像并保存同一提交的 digest 清单。
- ACR 可保持私有。下载源码的用户通过本地 Docker 构建运行，无需获得作者的 ACR 凭据。
- `compose.prod.yaml` 提供无源码挂载的镜像布局与资源限制。当前只能以明确的本地 Mock 配置验证，仍绑定回环地址；不是已完成的公网生产部署。
- ECS 的 HTTPS、完整鉴权、备份恢复与实际发布/回滚属于后续 P4。当前尚未创建云资源或连接 ECS。

详情见 [云交付约定](docs/runbooks/acr-ecs.md)。

## 公开仓库与配置

真实 `.env`、云凭据、SSH/TLS 私钥、运行数据、日志和备份均被排除。镜像按明确的源码路径复制文件，并另有 `.dockerignore`。只公开合成演示数据。

提交前检查忽略规则和暂存文件，并运行：

```sh
python scripts/scan_secrets.py --staged
# GitHub release 下载不可达时，用固定 digest 的官方容器（需先拉取镜像）
docker pull ghcr.io/gitleaks/gitleaks@sha256:c00b6bd0aeb3071cbcb79009cb16a60dd9e0a7c60e2be9ab65d25e6bc8abbb7f
python scripts/scan_secrets.py --docker --staged
# 已有提交后，检查历史
python scripts/scan_secrets.py
```

扫描器从官方 GitHub release 下载固定版本 Gitleaks 并核对校验和，输出强制脱敏。扫描不能代替人工核对；凭据若曾泄漏，需先吊销或轮换。

按项目所有者要求保留无 LICENSE 状态。本仓库现有演示订单为代码生成，无外部业务数据。
