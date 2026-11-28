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
    citations?: { source: string; version: string; section: string; text: string }[];
  } | null;
};
export type Message = { message_id: string; run_id: string; role: string; content: string; created_at: string };
export const names: Record<string, string> = {
  queued: "已入库，等待执行", running: "正在处理", succeeded: "处理完成", failed: "处理失败",
  logistics: "物流查询", damage: "商品破损", refund: "退款", return: "退货", other: "其他问题",
  resolved: "已回复，尚未关闭", waiting_customer: "等待补充信息", awaiting_agent: "待人工处理",
  waiting_approval: "待人工处理", classify: "意图分类", lookup_order: "订单查询",
  recommend: "处理建议", reply: "回复生成", ask_customer: "补充信息",
  explain_logistics: "解释物流", handoff: "转交人工建议",
};
