# P1 Text Agents Implementation Plan

> **For agentic workers:** 使用 executing-plans 在当前会话实施，测试先行；阶段结束独立代码审查。

**Goal:** DeepSeek 可配置文本多 Agent、补充消息、可关闭追踪及离线评测。

**Architecture:** 延用 API/outbox/Worker/PostgreSQL/LangGraph；新增模型适配器和 p1 图，兼容 p0。

**Tech Stack:** Python 3.12、httpx、Pydantic、LangGraph、Langfuse 5.2.0、SQLAlchemy、Next.js。

## 全局约束

Spec: docs/superpowers/specs/2026-11-28-p1-text-agents-design.md。
实现直接在用户根目录的 codex/p1-text-agents 分支，保留根 .venv 和启动体验；不创建第二工作目录。
用户已授权实施，不重复请求计划审批。密钥不输出、不提交，真实调用按配置实际验证。

## Task 1：配置与模型适配器

- [x] RED：新增配置必填/地址/密钥隐藏测试和 HTTP 契约、失败重试预算测试，运行确认缺失功能。
- [x] GREEN：core/config.py 扩展配置；providers/text.py 实现 HTTP JSON 校验、受限重试和指标。
- [x] 验证：pytest tests/test_provider.py tests/test_settings.py。

## Task 2：工作流与持久化轮次

- [x] RED：分类、缺失订单、幻觉订单、建议约束、检查点恢复、补充信息和并发冲突测试。
- [x] GREEN：agents/text_workflow.py、contracts.py、prompts.py；新增 0002 迁移、输入快照与消息表。
- [x] 接入 services/tickets.py、tasks/execution.py、jobs.py、api/routes.py；保留旧图兼容。
- [x] 验证：全部后端单元测试；真实 PostgreSQL 迁移及集成测试。

## Task 3：观测与评测

- [x] RED：追踪关闭/失败不影响业务，评测错分与失败必须扣分。
- [x] GREEN：observability.py、evaluation.py、合成 JSONL 测试集、eval.cmd；SDK 锁定与配置透传。
- [x] 验证：离线评测输出指标与模式，真实模型/Langfuse 未配置时明确记录未验收。

## Task 4：页面、启动、文档与交付

- [x] 更新前端模式/节点/用量/建议展示与补充消息入口，所有模块文件头说明。
- [x] 更新 bootstrap/smoke/Compose/.env.example/README、CI 和运行手册。
- [x] 验证 Ruff、后端、TS、前后端构建、Docker 队列 smoke、恢复与源码启动路径、敏感信息扫描。
- [x] 独立代码审查、修复重要问题并完成验证记录；不自动推送或部署云资源。

## Review Focus

检查旧运行兼容、模型幻觉订单绕过、无效输出偷偷降级 Mock、补充消息并发、重启重收费、
追踪原文/密钥泄漏、费用未知伪报零、非 Mock 模式启动脚本误判。
