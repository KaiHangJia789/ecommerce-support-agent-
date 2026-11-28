# P1 冻结合成评测集

p1-cases.jsonl 为 synthetic-p1-v2，只含合成订单与人工标签，当前 19 条。覆盖 logistics/refund/return/damage/other、缺订单、未知订单、显式与抽取冲突。input_order_id 是显式输入，order_id 是预期最终编号，ticket_status 是预期业务状态。修改标签须升级数据集版本并记录原因。2026-11-28 的 v2 在 v1 的 17 条基础上新增仅报订单号、签收争议两个回归案例，原有标签保持一致。

默认 eval.cmd 运行确定性 Mock，不能据此推断真实模型质量。--real 会付费，报告单独保存。分类 Macro-F1 按标签集合计算，失败计入全部指标分母；流程成功同时要求意图、订单与状态正确。p50/p95 使用 nearest rank，包含失败耗时；未知用量由 usage_complete=false 标记，未知费用为 null。
