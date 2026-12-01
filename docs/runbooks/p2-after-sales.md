# P2 本地验收手册

本阶段使用合成政策与合成订单，证明方案可追溯、可审批、可恢复。所有退款/退货均为模拟操作，不接支付接口。

本轮实测结果及待外部验收项目见 [P2 实施与验收记录](p2-acceptance.md)。

## 启动与身份

1. 在根目录执行 `python scripts/bootstrap.py`，旧 `.env` 只补缺失 P2 字段，原配置保留。
2. 确认 `AFTER_SALES_ENABLED=true`；`APPROVER_API_TOKEN` 由初始化生成，必须与 `DEMO_API_TOKEN` 不同。两者都不能填模型密钥。`APPROVER_ID` 是服务端固定审批身份，客户端不能伪造。
3. 默认 `RAG_MODE=hybrid`，首次启动下载本地 CPU 模型。若网络不可达，明确改为 `RAG_MODE=lexical` 可运行词法检索与完整审批闭环，页面会展示模式。不存在自动静默降级。
4. 双击 `start.cmd`，或执行 `docker compose -f compose.yaml -f compose.dev.yaml up --build -d --wait --wait-timeout 240`。首次模型下载较慢时查看 migrate 日志，完成后重试启动。
5. 客户区填 `DEMO_API_TOKEN`，审批工作台填 `APPROVER_API_TOKEN`。均只在浏览器内存中保存，刷新后清除。模型、数据库及云密钥只留在忽略的 `.env`。

`ACR_REGISTRY` / `ACR_NAMESPACE` 本地可留空，后续发布再配置。Docker 使用独立 `rag-cache` 卷，宿主开发使用根 `.venv` 和 `runtime/models`。下载 ZIP 同样可初始化，不依赖 Git。

## 可复现演示

| 输入 | 预期 |
| --- | --- |
| 无订单，问“退货政策的期限和条件是什么？” | 显示出处、版本、条款和可查看的历史原文，不产生执行方案 |
| DEMO-2001，“未发货申请退款” | 代码计算剩余额度，生成待批方案并暂停；批准后模拟退款 |
| DEMO-1002，“申请退货” | 合格时只登记模拟退货单，即时退款 0；预计可退额另列 |
| DEMO-1002，“已签收但没收到，申请退货” | 签收争议转人工；普通提交和结构化修订均不生成可执行方案 |
| DEMO-2002，“申请退货” | 受限类别不生成可执行方案 |
| DEMO-2003，“申请退款” | 已超过 14 天不生成可执行方案 |
| DEMO-2004，“申请退款” | 已全额退款不再生成方案 |
| DEMO-1001，“物流一直没更新” | 保留原 P1 物流演示；不承诺到货或自动赔偿 |

日期首次入库后固定，重启不会刷新支付/签收日或清零模拟余额。因此经过真实天数后，演示订单也可能过期，这是期限规则的正常效果。已退款订单不能反复全额退款；重复演示应使用新合成订单/独立安装目录，不能删除业务卷绕过保护。

验收顺序：

1. 等待方案显示 `waiting_approval`，核对订单、动作、整数分金额、版本、条款、事实摘要、审批截止、稳定操作编号。
2. 授权人员填写理由后拒绝；同一决定重发返回原回执，拒绝不能反转为批准。
3. 新建或修改方案，形成新 run 与摘要；旧待批/已批方案失效，必须审批新快照。
4. 批准后恢复同一运行；刷新页面可凭工单 ID 重新查询最新状态。
5. 暂停时重启 Worker，再批准，仍可恢复；模拟事务提交后检查点失败，重试只返回原操作结果。
6. 查询审计时间线。客户可见业务事件；内部审批理由仅审批身份可读。

自动链路验收（会使用 DEMO-2001 的可退余额，先拒绝再批准）：

```powershell
.venv/Scripts/python.exe scripts/smoke.py
.venv/Scripts/python.exe scripts/smoke_p2.py
```

## 政策导入与语义模型

包内默认政策：`apps/backend/src/support_agent/resources/policies/demo-after-sales/v1/`。格式是 `manifest.json` 加由同一结构渲染的 `policy.md`，数值必须一致。每个短条款是一个检索块；本版没有任意 PDF/DOCX 自动解析，长文档需维护者整理为受支持条款。合成规则模板限定 CNY、未发货退款和签收退货登记。

维护者在本机复制政策目录到 `runtime/policies/v2/`，修改 manifest 的版本/规则，并用 `PolicyBundle.markdown()` 渲染原文；同版本内容变化拒绝导入，内容哈希绑定原文与结构规则。发布新版本保留旧原文，旧方案执行前必须再核对活动版本。导入不是客户 API。

```cmd
import-policy.cmd --path /policy-import/policies/v2 --mode lexical
```

Docker 中 `runtime/` 只读挂载为 `/policy-import/`。政策与条款在事务内发布；hybrid 只有全部向量完成才能激活。按 `.env` 的 `RAG_MODEL` 准备真实模型和完整索引：

```cmd
prepare-rag.cmd --path /policy-import/policies/v2
```

成功后将 `.env` 改为 `RAG_MODE=hybrid`，重新启动服务。模型支持 `BAAI/bge-small-zh-v1.5`（512 维）及 `sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2`（384 维）；用实际模型文件哈希隔离索引，缺索引、身份变化或维度不匹配明确失败。活动政策首次初始化后保留，重启不自动回退默认版本。

## 评测与故障恢复

```powershell
.venv/Scripts/python.exe -m support_agent.knowledge.evaluate --mode lexical
.venv/Scripts/python.exe -m support_agent.knowledge.evaluate --mode hybrid --compare
.venv/Scripts/python.exe -m pytest apps/backend/tests -m "not integration"
```

冻结集 `evals/p2-retrieval.jsonl` 含中英文、同义表达、伪造/旧版本提示及未知问题，报告写入忽略的 `runtime/p2-retrieval-{lexical|hybrid}.json`。门槛：Recall@3 ≥ 0.90，MRR@3 ≥ 0.85，未知查询拒答和引用版本匹配 100%。词法成绩只证明词法回归；真实模型比较必须实际下载并运行。PostgreSQL 集成测试另验证 pgvector、业务锁、跨连接检查点与并发副作用。

失败自动最多三次；已批准但失败的操作，可由审批工作台请求重试，复用原 run / operation。操作已成功而运行收尾失败时，工作台提供恢复入口，沿用成功回执，不再执行第二次。未执行方案过期或政策/事实变化时，重试保存失效及审计，须生成新方案重新批准。模型 HTTP 响应与检查点之间故障仍可能重复计费，业务副作用通过事务账本实现幂等。

Redis 若报 AOF 格式损坏，保留卷并先备份；不要使用 `down -v` 或无备份修复。业务库 outbox 是投递依据，可在修复队列后重新投递未完成事件。

## 接口与数据

客户接口：`GET /api/v1/policies/{hash}`、`GET/POST /api/v1/tickets/{id}/proposals`、`GET /api/v1/tickets/{id}/audit`。

审批接口：`GET /api/v1/approvals`、`POST /api/v1/approvals/{id}/decisions`、`POST /api/v1/approvals/{id}/retry`、`GET /api/v1/approvals/tickets/{id}/audit`。决定必须携带 `proposal_hash/decision/reason/request_key`，服务端固定 actor，额外字段拒绝。

业务表保存政策版本/块/索引、方案、唯一决定、稳定操作账本、唯一模拟效果、审计事件。LangGraph 保存推进位置；数据库保存授权事实，resume 参数不能代替批准。审计只经业务代码追加，本机数据库管理员仍拥有直接修改权限，不声称提供合规防篡改存储。
