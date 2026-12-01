/** 作用：定义工单工作台使用的 API 数据结构与中文展示名称。 */
export type Submission = { ticket_id: string; run_id: string };
export type Metric = {
  stage: string; model: string; status: string; attempt: number;
  input_tokens: number | null; output_tokens: number | null;
  cost_estimate: number | null; cost_currency: string; elapsed_ms: number;
};
export type Run = {
  run_id: string; status: string; attempts: number; error_code: string | null;
  graph_version: string; metrics: Metric[];
  result: {
    intent: string; mode: string; reply: string; ticket_status: string;
    action?: string; reason?: string; steps?: string[]; reply_guarded?: boolean;
    citations?: { source: string; version: string; section: string; text: string; policy_hash?: string; chunk_id?: string; title?: string; retrieval_mode?: string }[];
  } | null;
};
export type Message = { message_id: string; run_id: string; role: string; content: string; created_at: string };
export type Evidence = { chunk_id: string; policy_hash: string; source: string; version: string; title: string; section: string; text: string; retrieval_mode?: string };
export type Proposal = {
  proposal_id: string; proposal_hash: string; operation_id: string; status: string; expires_at: string;
  run_status?: string;
  snapshot: { ticket_id: string; run_id: string; order_id: string; action: string; amount_minor: number;
    expected_refund_minor: number; currency: string; revision: number; deadline_at: string;
    evidence: Evidence; order_facts: Record<string, unknown> };
};
export const names: Record<string, string> = {
  queued: "已入库，等待执行", running: "正在处理", succeeded: "处理完成", failed: "处理失败",
  logistics: "物流查询", damage: "商品破损", refund: "退款", return: "退货", other: "其他问题",
  resolved: "已回复，尚未关闭", waiting_customer: "等待补充信息", awaiting_agent: "待人工处理",
  waiting_approval: "等待授权人员审批", classify: "意图分类", lookup_order: "订单查询",
  recommend: "处理建议", reply: "回复生成", ask_customer: "补充信息",
  explain_logistics: "解释物流", handoff: "转交人工建议",
  simulate_refund: "模拟退款", simulate_return: "模拟退货登记", simulated_completed: "模拟操作完成",
  pending: "待审批", approved: "已批准，等待执行", rejected: "已拒绝", superseded: "已被新方案替代",
  expired: "已过期，需要新方案", executed: "已模拟执行", policy_rules: "代码资格判断",
  proposal: "方案快照", approval: "人工审批", simulate_execute: "模拟执行",
};
