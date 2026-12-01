/** 作用：展示服务端引用及其历史政策原文，避免把模型输出当作出处。 */
"use client";

import { useState } from "react";
import type { Evidence } from "./ticket-types";

/** 功能：读取固定摘要的政策版本。输入：证据和本机令牌。输出：引用及原文视图。 */
export default function PolicyEvidence({ evidence, token }: { evidence: Evidence; token: string }) {
  const [document, setDocument] = useState("");
  const [error, setError] = useState("");
  /** 功能：查询历史原文。输入：闭包摘要及令牌。输出：异步更新文本。 */
  async function load() {
    try {
      const response = await fetch(`/api/v1/policies/${evidence.policy_hash}`, {
        headers: { Authorization: `Bearer ${token}` }, cache: "no-store",
      });
      if (!response.ok) throw new Error("政策原文读取失败");
      setDocument((await response.json()).markdown); setError("");
    } catch { setError("政策原文读取失败，请检查令牌与服务。"); }
  }
  return <section className="evidence">
    <strong>{evidence.title} · {evidence.version} · {evidence.section}</strong>
    <p>{evidence.text}</p><p className="hint">出处：{evidence.source}<br />内容摘要：{evidence.policy_hash}<br />检索模式：{evidence.retrieval_mode || "固定政策依据"}</p>
    <button type="button" className="secondary" onClick={load}>查看此版本完整原文</button>
    {document ? <details open><summary>历史政策原文</summary><pre className="policy-document">{document}</pre></details> : null}
    {error ? <p role="alert" className="error">{error}</p> : null}
  </section>;
}
