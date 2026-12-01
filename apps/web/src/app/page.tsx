/** 作用：展示 P2 政策检索、可审批方案与模拟售后操作工作台。 */
import TicketDemo from "../components/ticket-demo";
import ApprovalWorkbench from "../components/approval-workbench";

/**
 * 功能：渲染首页的项目边界说明与工单演示工作台。
 * 输入：无。
 * 输出：React 页面节点，包含 TicketDemo 交互组件。
 */
export default function Home() {
  return (
    <main>
      <header className="topbar"><span className="brand">工单 / SUPPORT</span><span className="badge">P2 · POLICY & APPROVAL</span></header>
      <section className="intro"><p className="eyebrow">电商售后 · 文本多 Agent</p>
        <h1>让每一个售后问题<br />都有迹可循。</h1>
        <p className="description">检索政策出处，由代码核验资格，让具体方案经授权审批后恢复执行，全程保留审计记录。</p>
      </section>
      <aside className="notice">政策与订单均为合成演示数据。模拟退款不转移资金，模拟退货只登记退货单；破损与争议需要人工核实。支持 Mock / DeepSeek，检索模式及政策版本在结果中展示。禁止填写真实客户资料或模型密钥。</aside>
      <TicketDemo />
      <ApprovalWorkbench />
      <footer>FastAPI / PostgreSQL / Redis / Celery / LangGraph · 本地演示专用</footer>
    </main>
  );
}
