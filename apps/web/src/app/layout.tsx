/** 作用：配置简体中文根布局与 P1 工作台页面元数据。 */
import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "售后工作台 · P1 文本多 Agent",
  description: "电商售后文本多 Agent，支持可配置模型、合成订单查询与持续追问。",
};

/**
 * 功能：提供简体中文页面的 HTML 根布局。
 * 输入：children，当前路由的 React 子节点。
 * 输出：包含 html/body 与 children 的 React 节点。
 */
export default function RootLayout({ children }: Readonly<{ children: React.ReactNode }>) {
  return <html lang="zh-CN"><body>{children}</body></html>;
}
