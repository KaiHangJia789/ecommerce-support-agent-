# P2 After-sales Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 以合成政策证明售后方案可追溯、可审批、可恢复，模拟操作不会重复生效。

**Architecture:** 沿用模块化单体。政策包不可变、检索索引独立就绪；规则引擎计算方案，业务数据库保存审批与操作事实；LangGraph interrupt 保存暂停位置，事务 outbox 恢复，稳定 operation_id 消除副作用重放。

**Tech Stack:** Python 3.12、FastAPI、SQLAlchemy、PostgreSQL/pgvector、FastEmbed CPU、LangGraph、Celery、Next.js、Docker。

**Spec:** `docs/superpowers/specs/2026-11-30-p2-after-sales-design.md`（用户已确认实施）。

## Global Constraints

- 仅合成政策和模拟操作；仅 CNY，金额整数分；独立审批身份，客户令牌不能审批。
- 使用根 `.venv`，保留中文路径、根 CMD、Docker 和 ZIP 入口；私密配置不公开。
- 新模块开头写作用，函数写功能/输入/输出；不提交、不推送、不发布云资源。
- 用户已授权按设计连续实施；由当前会话执行，末尾一次独立整体审查。
- 当前根工作目录与功能分支继续使用，避免移动用户已配置环境及运行数据。

## Review Focus

- 同一订单两个工单并发退款：锁住订单、总额不越界，旧事实快照失效（Task 2/3）。
- 模拟操作事务已提交而 checkpoint 未提交：同一 operation_id 返回原结果（Task 3）。
- 拒绝、过期、政策替换后重复 resume：没有第二条决定，也无副作用（Task 2/3）。
- lexical 首次启动无模型：能发布政策，hybrid 切换缺向量时明确拒绝（Task 1/4）。
- 老 `.env` 升级和 ZIP：只补新字段，原密钥/端口不变，不依赖 .git（Task 4）。

## Task 1: Versioned policy RAG

**Files:** `knowledge/{schemas,models,ingestion,embeddings,retrieval,cli,evaluate}.py` 位于 `apps/backend/src/support_agent/`；包内 `resources/policies/demo-after-sales/v1/`；迁移 0004；`tests/test_policies.py`、`tests/test_retrieval.py`、`evals/p2-retrieval.jsonl`。

**Interfaces:** `load_bundle(path: Path) -> PolicyBundle`；`import_bundle(factory, bundle, *, mode, embedder, actor, activate=True) -> dict`；`retrieve(session, query, *, mode, embedder, top_k=3) -> list[dict]`；`LocalEmbedder(model, cache_dir).embed(texts) -> list[list[float]]`。

- [x] 写政策内容/版本冲突、导入幂等、坏包不切换、有效期和模式就绪测试，观察失败。
- [x] 实现包格式、规范化摘要、文档规则一致性、条款与索引表、原子发布与审计。
- [x] 写中英文关键词、同义词、版本过滤、空查询、伪造引用、缺索引与混合融合测试；新增融合机制覆盖已有实现，不声称新增测试经历 RED。
- [x] 实现 pgvector 精确检索、中文 BM25、RRF、来源快照与本地模型身份隔离；不静默降级。
- [x] 实现导入/模型准备 CLI、冻结查询集和模型比较评测入口，记录已运行的词法 Recall@3/MRR@3/耗时。
- [ ] 真实向量模型下载与两候选模型质量比较：官方源超时，待外部验收；单元和 PostgreSQL 人工向量机制验证已通过。

## Task 2: Rules, proposals, approval authorization

**Files:** `after_sales/{models,rules,proposals,approvals,audit}.py`；订单模型与迁移 0004；`api/after_sales.py`；`core/config.py`；`tests/test_after_sales.py`、`tests/test_approvals.py`。

**Interfaces:** `evaluate_order(order, rule, action, requested_amount_minor, now) -> dict`；`create_proposal(factory, *, run_id, action, requested_amount_minor=None) -> dict`；`decide(factory, *, proposal_id, proposal_hash, decision, reason, request_key, actor) -> dict`；`audit(session, event, *, ticket_id=None, actor='system', data=None) -> None`。

- [x] 写 14 天/7 天边界、未知事实、退款额度、币种、重复退货测试，观察失败。
- [x] 实现整数金额与 UTC 规则、订单事实版本、不可变方案/摘要/operation_id、24 小时审批有效期。
- [x] 写客户令牌拒绝审批、旧摘要/同键异载荷/并发相反决定、政策切换和事实变化测试，观察失败。
- [x] 实现独立服务端审批身份、固定请求键决定与恢复 outbox 原子事务、拒绝不可反转。
- [x] 实现方案修订创建新 run、旧方案失效；旧政策原文与完整方案可查；客户审计过滤备注。
- [x] 验证单元及 PostgreSQL 并发约束。

## Task 3: Durable interrupt and idempotent simulation

**Files:** `after_sales/{execution,workflow,orchestration}.py`；`tasks/{execution,jobs}.py`；`services/tickets.py`；`tests/test_after_sales_workflow.py`、`tests/integration/test_after_sales_postgres.py`。

**Interfaces:** `execute_operation(factory, proposal_id, *, fault=None) -> dict`；`build_after_sales_graph(checkpointer, *, factory, settings, client=None, observer=None)`；`execute_after_sales_run(run_id, factory, checkpointer, settings, ...) -> None`。

- [x] 写稳定编号、提交前回滚/提交后重放、跨工单不超额/不重复退货测试，观察失败。
- [x] 实现审批二次校验、订单锁、操作唯一约束与模拟结果/订单/审计同事务提交。
- [x] 写 interrupt 暂停、同 thread 批准恢复、拒绝、重复 resume、修改后旧批准失效测试，观察失败。
- [x] 实现新图版本、持久化方案节点、独立 interrupt 节点、数据库决定重读及模拟执行节点。
- [x] 集成 P2 advisory lock、短事务运行状态、暂停完成投递、批准重置同 run 的 outbox；保留 P0/P1 执行分支。
- [x] 验证真实 PostgreSQL 跨连接恢复、并发任务、批准丢响应、执行故障；自动失败/显式重试和已成功收尾恢复回归通过。

## Task 4: Workbench, packaging, acceptance

**Files:** 前端 `components/{after-sales-panel,approval-workbench,policy-evidence}.tsx` 及现有工单组件；`scripts/bootstrap.py`、Compose/Dockerfile、`.env.example`、根 `import-policy.cmd`/`prepare-rag.cmd`；README 与 P2 验证手册。

- [x] 写旧配置追加、幂等初始化、审批凭据分离测试，观察失败。
- [x] 实现包内合成政策与订单初始化、模型缓存卷/可写目录、CLI 与 CMD、CI 明确测试模式。
- [x] 实现政策出处原文、方案绑定详情、审批独立凭据/待办/拒绝/修改再批、模拟结果与审计时间线。
- [x] 实现刷新后按工单 ID 恢复查询，等待审批停止密集轮询；保留 P1 会话/幂等行为。
- [x] 跑后端/脚本/词法检索评测、lint、前端类型/构建、真实 PostgreSQL 与 Docker 启动、浏览器桌面/手机。
- [x] 验证 ZIP 初始化、秘密扫描与镜像边界；记录实际通过和待验收项。
- [x] 一次独立全差异审查，三项重要问题及工作台恢复入口完成 RED→GREEN；交付当前工作区及验收记录。

验收详情：`docs/runbooks/p2-acceptance.md`。总体状态为本地业务闭环通过、真实语义质量比较待验收，不将未运行的外部项目标记完成。

## Verification Commands

宿主：`.venv/Scripts/python.exe -m pytest apps/backend/tests -m 'not integration'`；`python -m unittest discover -s tests`；`ruff check/format --check apps/backend`；`pnpm --dir apps/web check/build`。

集成：使用独立 PostgreSQL 测试数据库，不清理用户业务卷；测试命令读取忽略的本机配置，输出脱敏。
默认文本模式使用 Mock 进行重复与故障注入；真实 DeepSeek 请求单列，禁止把 Mock 检索或文本结果写成真实模型质量证明。

每项先失败后通过的结果与实际偏差记录在 `.superpowers/sdd/2026-11-30-p2-after-sales/progress.md`。
