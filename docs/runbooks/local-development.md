# 本地开发与验证

所有命令从仓库根目录执行。公开页面只访问回环地址；P1 仅测试合成订单，真实模型为可选配置。

## 工具与平台

- Windows：Docker Desktop Linux containers；PowerShell、Python 3.10+。
- Linux：Docker Engine、Compose 插件、Python 3.10+。
- macOS：Docker Desktop、Python 3.10+。macOS 启动入口按标准 shell 编写，是否实测见验证记录。
- 宿主调试需要 Python 3.12/uv、Node.js 24/pnpm；纯 Docker 运行不需要这些宿主依赖。

优先执行 README 快速启动。若 uv 检测到本机注册表中已删除的 Python 路径，使用 `uv python install 3.12` 后以 `--python-preference only-managed` 执行项目命令，避免修改系统 Python。

Windows 一键运行：根目录 `start.cmd`；无交互运行：`start.cmd --no-pause`。该入口通过脚本自身路径定位仓库，支持中文/空格路径及从其他目录调用，依次执行 setup、dev 和 smoke。脚本仅临时绕过当前 PowerShell 进程策略，不修改系统执行策略。需要 Docker Desktop 已启动并选择 Linux containers，服务与容器开发环境的部署方式不变。

宿主 Python 开发环境：双击 `setup-env.cmd`，用后端锁文件在根目录生成 `.venv`（Python 3.12）。同步时临时设置 `UV_PROJECT_ENVIRONMENT`，退出后恢复之前的值。Windows 检查使用 `scripts/check.ps1`；Linux/macOS 首次同步使用 `UV_PROJECT_ENVIRONMENT="$PWD/.venv" uv sync --project apps/backend --frozen`，检查使用 `sh scripts/check.sh`。直接手动执行 `uv run --project apps/backend` 时也需要设置这一变量，否则 uv 默认仍选择 `apps/backend/.venv`。

根 `.venv` 供宿主工具使用，不能通过它直接访问 Compose 内的 `postgres`/`redis` 主机名；完整服务请用 `start.cmd`。已有后端 `.venv` 不删除。若复制或移动目录，重新运行 `setup-env.cmd` 重建，勿把虚拟环境复制给其他用户。

## 容器测试

```sh
docker compose -f compose.yaml -f compose.dev.yaml exec -T api python -m pytest -m "not integration"
```

PostgreSQL 集成测试使用单独的 `support_test` 数据库；测试不删除已有数据库或表。以下方式在已启动容器内创建缺失测试库、设置临时环境并初始化，不把密码输出到终端：

```sh
docker compose -f compose.yaml -f compose.dev.yaml exec -T api python -m support_agent.verify_postgres
```

该命令仅接受 `APP_ENV=development/test`，以当前已初始化角色创建固定名称 `support_test`，不会连接外部客户数据库。验证并发重复投递、持久化检查点及过期事件重新投递。真实队列端到端测试使用 `python scripts/smoke.py`。

## 重启恢复验证

```sh
python scripts/verify_recovery.py
```

验证脚本仅停止、重启当前目录 Compose 项目的 Worker/PostgreSQL/Redis 服务，并通过 `finally` 恢复服务；无需删除容器或数据卷。先在 Worker 暂停时提交工单，确认 queued，再启动 Worker 等待成功；随后重启数据服务与 Worker，确认原结果仍存在。

该脚本会短暂中断本演示，不能在共用的生产系统使用。恢复后 API 的短暂依赖故障通过健康检查观察；业务状态不靠 Redis 保存。

## 常见问题

| 现象 | 排查 |
| --- | --- |
| Docker API 管道不可达 | 启动 Docker Desktop，确认 Linux containers，运行 `docker info` |
| 首次构建超时 | 检查 Docker Hub、PyPI、npm 网络；重试构建，不删除数据卷 |
| 端口占用 | 修改 `.env` 的 HTTP_PORT，重新启动 |
| 401 | 从本机 `.env` 检查 DEMO_API_TOKEN；不是填写模型密钥 |
| 启动提示 APP_ENV / MODEL_PROVIDER 不支持 | 本地分别使用 development / mock 或 openai_compatible；注释放独立一行，脚本也支持无引号值后以空白加 # 开始的行内注释 |
| 长时间 queued | 查看 Worker 健康、日志与 Redis；恢复 Worker 后事件会周期重投 |
| 503 ready | 检查 PostgreSQL/Redis 健康和迁移服务退出状态 |
| 修改数据库密码后连接失败 | 数据卷保留原有密码；不能仅更改 `.env` 来更新数据库角色密码 |
| 修改 Worker 代码未生效 | 开发 Worker 需要手动 restart，只有 API/Web 热更新 |
| Docker Desktop 未检测到文件改动 | 源码已经挂载；若宿主文件事件未透传，restart 对应 api/web 服务 |

## 生产布局的本地验证

先构建 `production` 目标并使用不同镜像标签：

```sh
docker build --target production -t ecommerce-support-backend:p1 apps/backend
docker build --target production -t ecommerce-support-web:p1 apps/web
```

从开发布局切换前先 `down`，保留卷；在本机 `.env` 追加 `BACKEND_IMAGE=ecommerce-support-backend:p1`、`WEB_IMAGE=ecommerce-support-web:p1` 后：

```sh
docker compose -f compose.yaml -f compose.prod.yaml up -d --wait --wait-timeout 180
python scripts/smoke.py
```

保持 `APP_ENV=development`，只验证镜像形态。当前不能用 `APP_ENV=production` 启动。结束后 `down`，移除本机额外镜像变量，再恢复开发布局。

## P1 操作与故障

DeepSeek、Langfuse、费用配置及显式付费评测见 README。`eval.cmd` 默认 Mock，报告只写 runtime。真实 PostgreSQL 集成测试另包含并发补充互斥和跨连接恢复模型节点的用例，模型 HTTP 使用合成响应，不调用付费接口。

- `model_auth_failed`：本机核对密钥及账号，不要把密钥贴到页面或日志。
- `model_timeout` / `model_unavailable` / `model_http_failed`：检查网络、额度和接口地址；默认每节点内部重试一次。
- `model_invalid_output`：供应商输出不是合法契约、被截断或拒答，运行明确失败，不降级 Mock。
- `model_config_changed`：未完成队列的模型身份变化，请恢复原 provider/address/model/prompt，处理完后再切换。
- `checkpoint_version_mismatch`：当前图不支持已有状态结构，请用匹配代码版本恢复，勿直接删检查点。
- 409：当前工单执行中、关闭、达到轮次/字符上限或幂等载荷冲突；先查询当前运行。首条请求重试保留原 client_request_id，相同追问重试保留原 client_message_id。

`start.cmd` 在真实模式会产生付费 smoke 请求。恢复验证脚本只支持 Mock。数据库升级为 Alembic 0003：0002 新增消息表及运行输入/模型快照/指标字段，0003 添加首条请求唯一键；迁移保留旧执行。P0 问答在读取历史或追问时幂等补齐。

## Redis AOF 损坏

若日志出现 `Bad file format reading the append only file`，Redis 没有完成数据加载，依赖其健康状态的服务会停止启动。不要运行 `down -v`，也不要直接删除持久化文件。

先停止 Redis 和队列写入方，对 Redis 卷做完整备份并校验归档。把备份恢复到独立卷，在副本上执行与服务相同版本的 `redis-check-aof /data/appendonlydir/appendonly.aof.manifest`。检查器需要以可写方式打开文件，即使没有传入 `--fix`，因此检查也应在副本进行。

`--fix` 会丢弃损坏位置之后的内容；先核对报告的 `size`、`ok_up_to` 和 `diff`，保留修复前归档。修复副本后再次检查 manifest，启动隔离 Redis，确认 `PING` 和重启加载均成功。

将本机 `.env` 的 `REDIS_DATA_VOLUME` 设置为修复后的卷名，再运行 `start.cmd`。该设置只切换 Redis；PostgreSQL 卷不变。留空时仍使用原来的 `<COMPOSE_PROJECT_NAME>_redis-data`。原损坏卷及备份应保留至业务核对完成，不要直接切回尚未修复的原卷。不得在 Redis 运行时替换持久化文件。

备份、检查日志和本机恢复记录放在被 Git 忽略的 `runtime/` 下。PostgreSQL outbox 会重新投递未完成事件，但这不能证明损坏尾部的所有 Redis 记录都已恢复，需要结合业务记录核对。正常停止请使用 `docker compose -f compose.yaml -f compose.dev.yaml stop`，等待停止完成后再关闭 Docker Desktop。
