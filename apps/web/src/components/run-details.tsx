/** 作用：展示执行节点、约束后的建议、知识引用和模型请求用量，明确未知费用。 */
import { names, type Run } from "./ticket-types";
import PolicyEvidence from "./policy-evidence";

/** 功能：渲染本轮结果。输入：API 执行记录 run。输出：React 节点。 */
export default function RunDetails({ run, token }: { run: Run; token?: string }) {
  const result = run.result;
  const calls = run.metrics || [];
  const mock = result?.mode === "mock";
  let input = 0, output = 0, cost = 0;
  let usageKnown = mock || calls.length > 0, costKnown = mock || calls.length > 0;
  for (const call of calls) {
    if (call.input_tokens == null || call.output_tokens == null) usageKnown = false;
    if (call.cost_estimate == null) costKnown = false;
    input += call.input_tokens ?? 0; output += call.output_tokens ?? 0; cost += call.cost_estimate ?? 0;
  }
  return <>
    {result ? <>
      <div className="result-tags"><span>{names[result.intent] || result.intent}</span><span>{mock ? "模拟模式" : "真实模型 · 合成订单"}</span></div>
      {result.steps?.length ? <ol className="flow" aria-label="执行节点">
        {/* 功能：展示节点顺序。输入：节点名称。输出：列表项。 */}
        {result.steps.map(step => <li key={step}>{names[step] || step}</li>)}
      </ol> : null}
      <p className="reply">{result.reply}</p>
      <p className="hint">工单状态：{names[result.ticket_status] || result.ticket_status}</p>
      {result.action ? <p className="hint">建议动作：{names[result.action] || result.action}<br />{result.reason}</p> : null}
      {result.reply_guarded ? <p className="hint">模型草稿未通过事实约束，已使用核实事实生成回复。</p> : null}
      {result.citations?.length ? <details><summary>查看引用的政策 / 合成说明及版本</summary>
        {/* 功能：展示引用及版本。输入：知识条目。输出：引用节点。 */}
        {result.citations.map(note => note.policy_hash && note.chunk_id && token ? <PolicyEvidence key={note.chunk_id} evidence={{ ...note, policy_hash: note.policy_hash, chunk_id: note.chunk_id, title: note.title || note.source }} token={token} /> : <p className="hint" key={`${note.source}-${note.section}`}>{note.text}<br />{note.source} / {note.version} / {note.section}</p>)}
      </details> : null}
    </> : null}
    {run.status === "failed" ? <p className="error" role="alert">后台执行失败：{run.error_code}。请检查本机模型配置或 Worker 日志。</p> : null}
    <dl className="metrics"><dt>模型 HTTP 请求</dt><dd>{calls.length} 次（含重试）</dd>
      <dt>输入 / 输出 Token</dt><dd>{usageKnown ? `${input} / ${output}` : "未知（服务未完整返回用量）"}</dd>
      <dt>本轮估算费用</dt><dd>{costKnown ? `${cost.toFixed(6)} ${calls[0]?.cost_currency || "CNY"}` : "未知（需配置单价且用量完整）"}</dd>
    </dl>
    <p className="hint">费用按本机配置单价估算，以服务商账单为准。图版本：{run.graph_version}</p>
  </>;
}
