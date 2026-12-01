/** 作用：展示不可变方案、稳定操作编号、出处与业务审计，并提交修改后的新方案。 */
"use client";

import { useEffect, useRef, useState } from "react";
import { names, type Proposal, type Submission } from "./ticket-types";
import PolicyEvidence from "./policy-evidence";

type Audit = { id: number; created_at: string; event: string; actor: string; data: Record<string, unknown> };

/** 功能：展示当前工单方案与修订入口。输入：工单/令牌/刷新信号。输出：售后面板。 */
export default function AfterSalesPanel({ ticketId, token, signal, onRevision }: {
  ticketId: string; token: string; signal: string; onRevision: (ids: Submission) => void;
}) {
  const [proposals, setProposals] = useState<Proposal[]>([]);
  const [events, setEvents] = useState<Audit[]>([]);
  const [action, setAction] = useState("simulate_refund");
  const [order, setOrder] = useState("");
  const [amount, setAmount] = useState("");
  const [message, setMessage] = useState("申请调整售后方案");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const pending = useRef<{ fingerprint: string; id: string } | null>(null);
  // 功能：读取方案及审计。输入：工单/运行状态。输出：取消失效请求的清理函数。
  useEffect(() => {
    const controller = new AbortController();
    /** 功能：同时查询方案历史与审计。输入：闭包身份。输出：异步更新。 */
    async function load() {
      try {
        const headers = { Authorization: `Bearer ${token}` };
        const [plans, history] = await Promise.all([
          fetch(`/api/v1/tickets/${ticketId}/proposals`, { headers, signal: controller.signal, cache: "no-store" }),
          fetch(`/api/v1/tickets/${ticketId}/audit`, { headers, signal: controller.signal, cache: "no-store" }),
        ]);
        if (!plans.ok || !history.ok) throw new Error("售后详情读取失败");
        const data = await plans.json(); const audit = await history.json();
        if (!controller.signal.aborted) {
          setProposals(data.proposals); setEvents(audit.events);
          const latest = data.proposals.at(-1); if (latest) setOrder(latest.snapshot.order_id);
        }
      } catch { if (!controller.signal.aborted) setError("方案与审计读取失败，请重新查询。"); }
    }
    void load(); return () => controller.abort();
  }, [ticketId, token, signal]);

  /** 功能：修订生成新运行，保留失败请求编号。输入：表单。输出：切换新运行。 */
  async function revise(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault(); setBusy(true); setError("");
    const minor = amount === "" ? null : Number(amount);
    if (minor !== null && (!Number.isSafeInteger(minor) || minor < 0 || minor > 50000)) {
      setError("金额须为 0–50000 的整数分。"); setBusy(false); return;
    }
    const body = { action, order_id: order, amount_minor: action === "simulate_return" ? 0 : minor, message };
    const fingerprint = JSON.stringify(body);
    if (pending.current?.fingerprint !== fingerprint) pending.current = { fingerprint, id: crypto.randomUUID() };
    try {
      const response = await fetch(`/api/v1/tickets/${ticketId}/proposals`, {
        method: "POST", headers: { Authorization: `Bearer ${token}`, "Content-Type": "application/json" },
        body: JSON.stringify({ ...body, request_key: pending.current.id }),
      });
      if (!response.ok) throw new Error(response.status === 409 ? "运行正忙或请求冲突，请刷新后重试。" : "方案修改失败");
      const ids = await response.json(); pending.current = null; onRevision(ids);
    } catch (err) { setError(err instanceof Error ? err.message : "网络异常，请用相同内容重试。"); }
    finally { setBusy(false); }
  }
  return <section className="after-sales"><h3>方案与审批记录</h3>
    {proposals.length ? proposals.map(plan => <article className="proposal" key={plan.proposal_id}>
      <p><strong>方案 v{plan.snapshot.revision} · {names[plan.status] || plan.status}</strong></p>
      <dl><dt>订单 / 动作</dt><dd>{plan.snapshot.order_id} / {names[plan.snapshot.action]}</dd>
        <dt>即时金额 / 预计可退额</dt><dd>{(plan.snapshot.amount_minor / 100).toFixed(2)} / {(plan.snapshot.expected_refund_minor / 100).toFixed(2)} {plan.snapshot.currency}</dd>
        <dt>审批截止（UTC）</dt><dd>{plan.expires_at}</dd><dt>方案编号</dt><dd>{plan.proposal_id}</dd>
        <dt>批准对象摘要</dt><dd>{plan.proposal_hash}</dd><dt>稳定操作编号</dt><dd>{plan.operation_id}</dd></dl>
      <PolicyEvidence evidence={plan.snapshot.evidence} token={token} />
    </article>) : <p className="hint">本轮尚无可执行方案；须先满足代码规则及政策依据。</p>}
    <details><summary>调整订单、动作或金额后重新审批</summary><form onSubmit={revise}>
      <label>合成订单号<input value={order} onChange={event => setOrder(event.target.value)} required maxLength={64} /></label>
      <label>模拟动作<select value={action} onChange={event => setAction(event.target.value)}><option value="simulate_refund">模拟退款</option><option value="simulate_return">模拟退货登记</option></select></label>
      <label>退款金额（整数分，留空按剩余额度）<input type="number" min="0" max="50000" step="1" value={amount} onChange={event => setAmount(event.target.value)} disabled={action === "simulate_return"} /></label>
      <label>调整说明<textarea value={message} onChange={event => setMessage(event.target.value)} required maxLength={4000} /></label>
      <button type="submit" disabled={busy}>生成新方案并重新审批</button>
    </form></details>
    <details><summary>查看业务审计时间线（{events.length}）</summary><ol className="audit-list">
      {events.map(item => <li key={item.id}><strong>{item.event}</strong> · {item.actor}<br /><time>{item.created_at}</time><pre>{JSON.stringify(item.data, null, 2)}</pre></li>)}
    </ol></details>{error ? <p role="alert" className="error">{error}</p> : null}
  </section>;
}
