/** 作用：提交合成工单、轮询多 Agent 执行结果，并在同一工单中补充消息。 */
"use client";

import { useEffect, useRef, useState } from "react";
import { names, type Message, type Run, type Submission } from "./ticket-types";
import RunDetails from "./run-details";
import AfterSalesPanel from "./after-sales-panel";

/** 功能：显示售后工作台。输入：无，读取用户表单。输出：React 节点及同源 API 请求。 */
export default function TicketDemo() {
  const [token, setToken] = useState("");
  const [order, setOrder] = useState("DEMO-1001");
  const [message, setMessage] = useState("我的订单物流一直没有更新，能帮我查询吗？");
  const [submission, setSubmission] = useState<(Submission & { token: string }) | null>(null);
  const [run, setRun] = useState<Run | null>(null);
  const [messages, setMessages] = useState<Message[]>([]);
  const [followup, setFollowup] = useState("");
  const [followOrder, setFollowOrder] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [pollKey, setPollKey] = useState(0);
  const [reopenId, setReopenId] = useState("");
  const pending = useRef<{ fingerprint: string; id: string } | null>(null);
  const pendingInitial = useRef<{ fingerprint: string; id: string } | null>(null);
  const settled = ["succeeded", "failed", "waiting_approval", "superseded"];
  const active = Boolean(submission && (!run || !settled.includes(run.status)));

  // 功能：轮询当前执行并读取消息。输入：submission/pollKey。输出：取消旧请求的清理函数。
  useEffect(() => {
    if (!submission) return;
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    let attempts = 0;
    /** 功能：查询执行与消息，终态停止。输入：闭包中的执行和令牌。输出：Promise<void>。 */
    async function poll() {
      if (!submission) return;
      try {
        const response = await fetch(`/api/v1/runs/${submission.run_id}`, {
          headers: { Authorization: `Bearer ${submission.token}` }, signal: controller.signal, cache: "no-store",
        });
        if (!response.ok) throw new Error("查询失败，请检查令牌与服务状态后重试。");
        const result: Run = await response.json();
        if (controller.signal.aborted) return;
        setRun(result);
        if (["succeeded", "failed", "waiting_approval", "superseded"].includes(result.status)) {
          const history = await fetch(`/api/v1/tickets/${submission.ticket_id}/messages`, {
            headers: { Authorization: `Bearer ${submission.token}` }, signal: controller.signal, cache: "no-store",
          });
          if (!history.ok) throw new Error("执行已结束，读取消息失败，请重新查询。");
          const data: { messages: Message[] } = await history.json();
          if (!controller.signal.aborted) setMessages(data.messages);
        } else {
          if (++attempts >= 330) throw new Error("任务仍在等待，已暂停轮询。可重新查询当前任务。");
          timer = setTimeout(poll, 2000);
        }
      } catch (err) {
        if (!controller.signal.aborted) setError(err instanceof Error ? err.message : "查询失败");
      }
    }
    void poll();
    // 功能：终止旧轮询。输入：闭包控制器/定时器。输出：void。
    return () => { controller.abort(); clearTimeout(timer); };
  }, [submission, pollKey]);

  /** 功能：创建新的工单。输入：表单事件及当前输入。输出：Promise<void>，设置新执行。 */
  async function submit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setError(""); setBusy(true);
    const fingerprint = JSON.stringify([token, message, order]);
    if (pendingInitial.current?.fingerprint !== fingerprint) pendingInitial.current = { fingerprint, id: crypto.randomUUID() };
    try {
      const response = await fetch("/api/v1/tickets", {
        method: "POST", headers: { "Content-Type": "application/json", Authorization: `Bearer ${token}` },
        body: JSON.stringify({ message, order_id: order || null, client_request_id: pendingInitial.current.id }),
      });
      if (!response.ok) throw new Error(response.status === 401 ? "演示令牌无效，请从本机 .env 填入。" : "提交失败，请检查输入与服务状态。");
      const ids: Submission = await response.json();
      setRun(null); setMessages([]); setFollowup(""); setFollowOrder(""); pending.current = null;
      pendingInitial.current = null;
      setSubmission({ ...ids, token });
    } catch (err) { setError(err instanceof TypeError ? "网络连接中断，请检查连接后重试。" : err instanceof Error ? err.message : "提交失败"); }
    finally { setBusy(false); }
  }

  /** 功能：为当前工单补充消息并保留失败请求的幂等键。输入：表单事件。输出：Promise<void>。 */
  async function sendFollowup(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!submission) return;
    setBusy(true); setError("");
    const fingerprint = JSON.stringify([submission.ticket_id, followup, followOrder]);
    if (pending.current?.fingerprint !== fingerprint) pending.current = { fingerprint, id: crypto.randomUUID() };
    try {
      const response = await fetch(`/api/v1/tickets/${submission.ticket_id}/messages`, {
        method: "POST", headers: { "Content-Type": "application/json", Authorization: `Bearer ${submission.token}` },
        body: JSON.stringify({ message: followup, order_id: followOrder || null, client_message_id: pending.current.id }),
      });
      if (!response.ok) throw new Error(response.status === 409 ? "工单正在执行、已关闭或达到轮次上限。请重新查询后重试。" : "补充消息失败，请检查输入；重试相同内容将复用消息编号。");
      const ids: Submission = await response.json();
      setRun(null); setSubmission({ ...ids, token: submission.token });
      setFollowup(""); setFollowOrder(""); pending.current = null;
    } catch (err) { setError(err instanceof TypeError ? "网络连接中断。请重试相同补充消息，系统会复用消息编号。" : err instanceof Error ? err.message : "补充消息失败"); }
    finally { setBusy(false); }
  }

  /** 功能：重新查询当前执行。输入：无。输出：void，更新轮询版本。 */
  function refresh() {
    setError("");
    // 功能：递增轮询版本。输入：旧版本。输出：新版本。
    setPollKey(value => value + 1);
  }

  /** 功能：刷新后按工单编号恢复服务端状态。输入：表单与内存令牌。输出：加载最新运行。 */
  async function reopen(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault(); setBusy(true); setError("");
    try {
      const response = await fetch(`/api/v1/tickets/${reopenId}`, { headers: { Authorization: `Bearer ${token}` }, cache: "no-store" });
      if (!response.ok) throw new Error("工单读取失败，请检查编号和演示令牌。");
      const data = await response.json();
      setRun(null); setSubmission({ ticket_id: data.ticket_id, run_id: data.latest_run_id, token });
    } catch (err) { setError(err instanceof Error ? err.message : "读取失败"); }
    finally { setBusy(false); }
  }

  /** 功能：修订后切换新运行。输入：服务端运行编号。输出：继续轮询。 */
  function revised(ids: Submission) { if (submission) { setRun(null); setSubmission({ ...ids, token: submission.token }); } }

  return (
    <div className="workspace">
      <section className="card"><div className="section-title"><span className="step">01</span><h2>提交售后问题</h2></div>
        <form onSubmit={submit}>
          <label htmlFor="token">本机演示令牌</label>
          {/* 功能：更新令牌。输入：变更事件。输出：void，仅存内存。 */}
          <input id="token" type="password" value={token} onChange={e => setToken(e.target.value)} minLength={32} required autoComplete="off" placeholder="复制 .env 中的 DEMO_API_TOKEN" />
          <p className="hint">仅保存在当前页面内存，刷新后清除。请勿填入模型服务密钥。</p>
          <label htmlFor="order">合成订单号</label>
          {/* 功能：更新订单。输入：变更事件。输出：void。 */}
          <input id="order" value={order} onChange={e => setOrder(e.target.value)} maxLength={64} pattern="[A-Za-z0-9_\-]*" />
          <p className="hint">DEMO-1001：运输延迟 / DEMO-1002：可模拟退货 / DEMO-2001：未发货可模拟退款 / DEMO-2002：限制退货。也可留空验证补充信息流程。</p>
          <label htmlFor="message">问题描述</label>
          {/* 功能：更新问题。输入：变更事件。输出：void。 */}
          <textarea id="message" value={message} onChange={e => setMessage(e.target.value)} required maxLength={4000} rows={4} />
          <button disabled={busy || active || !message.trim() || token.length < 32} type="submit">{busy ? "正在提交…" : "新建工单 →"}</button>
        </form>
        <details className="followup"><summary>刷新后重新打开已有工单</summary><form onSubmit={reopen}>
          <label htmlFor="reopen-ticket">工单编号</label><input id="reopen-ticket" value={reopenId} onChange={event => setReopenId(event.target.value)} required pattern="[0-9a-fA-F-]{36}" />
          <button type="submit" className="secondary" disabled={busy || token.length < 32}>读取工单最新状态</button>
        </form></details>
        {submission ? <form className="followup" onSubmit={sendFollowup}>
          <h3>继续当前工单</h3><p className="hint">补充信息会生成新一轮执行，保留历史消息。最多 10 轮。</p>
          <label htmlFor="follow-order">补充 / 更正订单号（可选）</label>
          {/* 功能：更新补充订单。输入：变更事件。输出：void。 */}
          <input id="follow-order" value={followOrder} onChange={e => setFollowOrder(e.target.value)} maxLength={64} pattern="[A-Za-z0-9_\-]*" />
          <label htmlFor="followup">补充说明</label>
          {/* 功能：更新补充消息。输入：变更事件。输出：void。 */}
          <textarea id="followup" value={followup} onChange={e => setFollowup(e.target.value)} required maxLength={4000} rows={3} />
          <button className="secondary" disabled={busy || active || !followup.trim()} type="submit">发送补充消息</button>
        </form> : null}
      </section>
      <section className="card result" aria-live="polite"><div className="section-title"><span className="step">02</span><h2>查看处理结果</h2></div>
        {submission ? <>
          <p className="status"><span className="dot" />{run ? names[run.status] || run.status : "正在读取任务状态"}</p>
          <dl><dt>工单编号</dt><dd>{submission.ticket_id}</dd><dt>本轮执行编号</dt><dd>{submission.run_id}</dd></dl>
          {run ? <RunDetails run={run} token={submission.token} /> : <p className="hint">任务已保存，等待 Worker 处理。</p>}
          {run?.graph_version === "p2-after-sales-v1" ? <AfterSalesPanel ticketId={submission.ticket_id} token={submission.token} signal={`${run.status}-${pollKey}-${run.run_id}`} onRevision={revised} /> : null}
          <button className="secondary" type="button" onClick={refresh}>重新查询当前任务</button>
          {messages.length ? <section className="conversation"><h3>消息记录</h3>
            {/* 功能：展示历史消息。输入：单条消息。输出：消息节点。 */}
            {messages.map(item => <article key={item.message_id} className={`message ${item.role}`}><strong>{item.role === "customer" ? "客户" : "客服"}</strong><p>{item.content}</p></article>)}
          </section> : null}
        </> : <div className="empty"><span>↗</span><h3>从一条工单开始</h3><p>查看分类、订单查询、处理建议与回复，以及本轮模型用量。</p></div>}
        {error ? <p className="error" role="alert">{error}</p> : null}
      </section>
    </div>
  );
}
