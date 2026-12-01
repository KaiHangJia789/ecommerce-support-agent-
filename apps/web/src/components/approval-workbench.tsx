/** 作用：以独立审批令牌展示具体方案并作出绑定摘要的决定，重试复用请求键。 */
"use client";

import { useRef, useState } from "react";
import { names, type Proposal } from "./ticket-types";

/** 功能：提供具名本机审批入口。输入：无。输出：待办和批准/拒绝/重试操作。 */
export default function ApprovalWorkbench() {
  const [token, setToken] = useState("");
  const [plans, setPlans] = useState<Proposal[]>([]);
  const [reason, setReason] = useState("");
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);
  const pending = useRef(new Map<string, string>());
  /** 功能：读取审批待办。输入：内存审批令牌。输出：方案列表。 */
  async function load() {
    setBusy(true); setNotice("");
    try {
      const response = await fetch("/api/v1/approvals", { headers: { Authorization: `Bearer ${token}` }, cache: "no-store" });
      if (!response.ok) throw new Error("审批身份无效，请填写 APPROVER_API_TOKEN。");
      setPlans((await response.json()).proposals);
    } catch (err) { setNotice(err instanceof Error ? err.message : "读取失败"); }
    finally { setBusy(false); }
  }
  /** 功能：发送绑定快照的审批决定或重试。输入：方案与动作。输出：稳定回执提示。 */
  async function act(plan: Proposal, decision: "approve" | "reject" | "retry") {
    if (decision !== "retry" && !reason.trim()) { setNotice("请填写审批理由。"); return; }
    setBusy(true); setNotice("");
    const fingerprint = JSON.stringify([plan.proposal_id, plan.proposal_hash, decision, reason]);
    if (!pending.current.has(fingerprint)) pending.current.set(fingerprint, crypto.randomUUID());
    try {
      const response = await fetch(`/api/v1/approvals/${plan.proposal_id}/${decision === "retry" ? "retry" : "decisions"}`, {
        method: "POST", headers: { Authorization: `Bearer ${token}`, "Content-Type": "application/json" },
        body: decision === "retry" ? undefined : JSON.stringify({ proposal_hash: plan.proposal_hash, decision, reason, request_key: pending.current.get(fingerprint) }),
      });
      const data = await response.json();
      if (!response.ok) throw new Error(`操作未受理：${data.error?.code || response.status}。请刷新核对方案。`);
      pending.current.delete(fingerprint);
      await load(); setNotice("决定已保存；请在工单结果中重新查询。操作只影响合成数据。");
    } catch (err) { setNotice(err instanceof Error ? err.message : "网络异常，相同决定重试将复用请求编号。"); }
    finally { setBusy(false); }
  }
  return <section className="card approval-workbench"><h2>授权人员审批工作台</h2>
    <p className="hint">本机演示使用独立身份，客户令牌无法审批。批准对象为下方具体订单、动作、金额和政策依据。</p>
    <label htmlFor="approver-token">本机审批令牌</label><input id="approver-token" type="password" value={token} onChange={event => setToken(event.target.value)} autoComplete="off" placeholder="复制 .env 中的 APPROVER_API_TOKEN" />
    <button type="button" disabled={busy || token.length < 32} onClick={load}>读取 / 刷新审批方案</button>
    <label htmlFor="approval-reason">审批理由（必填）</label><textarea id="approval-reason" value={reason} onChange={event => setReason(event.target.value)} maxLength={1000} />
    {plans.map(plan => <article className="proposal" key={plan.proposal_id}>
      <h3>{names[plan.status] || plan.status} · {plan.snapshot.order_id}</h3>
      <p>{names[plan.snapshot.action]} · 即时金额 {(plan.snapshot.amount_minor / 100).toFixed(2)} {plan.snapshot.currency}<br />预计可退额 {(plan.snapshot.expected_refund_minor / 100).toFixed(2)} {plan.snapshot.currency}</p>
      <p className="hint">依据：{plan.snapshot.evidence.source} / {plan.snapshot.evidence.section}<br />{plan.snapshot.evidence.text}</p>
      <dl><dt>方案摘要</dt><dd>{plan.proposal_hash}</dd><dt>稳定操作号</dt><dd>{plan.operation_id}</dd><dt>审批有效截止（UTC）</dt><dd>{plan.expires_at}</dd><dt>工单编号</dt><dd>{plan.snapshot.ticket_id}</dd></dl>
      <details><summary>核对完整批准快照</summary><pre className="policy-document">{JSON.stringify(plan.snapshot, null, 2)}</pre></details>
      {plan.status === "pending" ? <div className="action-buttons"><button type="button" disabled={busy || !reason.trim()} onClick={() => act(plan, "approve")}>批准此方案</button><button type="button" className="secondary" disabled={busy || !reason.trim()} onClick={() => act(plan, "reject")}>拒绝此方案</button></div> : null}
      {plan.run_status === "failed" && (plan.status === "approved" || plan.status === "executed") ? <button type="button" className="secondary" disabled={busy} onClick={() => act(plan, "retry")}>{plan.status === "executed" ? "恢复已成功操作的收尾" : "重试已批准的失败操作"}</button> : null}
    </article>)}
    {notice ? <p role="status" className="hint">{notice}</p> : null}
  </section>;
}
