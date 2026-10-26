/**
 * 应用入口（整个前端唯一的挂载点）。
 *
 * 做三件事：
 * 1. createRoot 把 React 应用挂到 index.html 里 id="root" 的节点；
 *    类比后端：这里相当于「进程启动入口 main()」，React 从此接管该 DOM 子树。
 * 2. 先引 index.css（设计令牌/基础控件）再引 app.css（业务布局），
 *    后加载的样式优先级更高，让业务样式能覆盖基础样式。
 * 3. StrictMode 仅在开发期生效：会把每个组件「挂载 → 卸载 → 再挂载」跑一遍，
 *    帮你提前暴露 effect 没写清理函数之类的问题，生产构建里不会重复执行。
 */

import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import App from "./App";
import "./styles/index.css";
import "./styles/app.css";

createRoot(document.getElementById("root")).render(
  <StrictMode>
    <App />
  </StrictMode>,
);
