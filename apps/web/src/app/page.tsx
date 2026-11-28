/** 作用：展示 P1 文本多 Agent 售后工作台与合成数据边界。 */
import TicketDemo from "../components/ticket-demo";

/**
 * 功能：渲染首页的项目边界说明与工单演示工作台。
 * 输入：无。
 * 输出：React 页面节点，包含 TicketDemo 交互组件。
 */
export default function Home() {
  return (
    <main>
      <header className="topbar"><span className="brand">工单 / SUPPORT</span><span className="badge">P1 · TEXT AGENTS</span></header>
      <section className="intro"><p className="eyebrow">电商售后 · 文本多 Agent</p>
        <h1>让每一个售后问题<br />都有迹可循。</h1>
        <p className="description">从意图分类、订单查询到处理建议与回复，查看每轮处理过程，并继续补充信息。</p>
      </section>
      <aside className="notice">支持 Mock 与可配置的 DeepSeek 兼容接口，实际模式显示在处理结果中。仅查询合成订单；退款、退货和破损生成待人工处理建议。图片理解与人工审批将在后续阶段接入。</aside>
      <TicketDemo />
      <footer>FastAPI / PostgreSQL / Redis / Celery / LangGraph · 本地演示专用</footer>
    </main>
  );
}
