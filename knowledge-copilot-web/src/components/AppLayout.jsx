/**
 * 登录后的应用框架：左侧导航 + 顶栏 + 内容区。
 * 导航项按后端当前能力列出；管理员入口仅对 role=admin 显示（后端另有强制校验）。
 */

import { NavLink, useNavigate } from "react-router-dom";
import { useAuth } from "@/auth/AuthContext";

// 导航配置即数据：end:true 表示「路径完全相等才高亮」，给 "/" 这类前缀会匹配一切的
// 首页路由使用（react-router 的 NavLink 规则，等价后端路由的精确匹配 vs 前缀匹配）
const NAV_ITEMS = [
  { to: "/", label: "总览", icon: "🏠", end: true },
  { to: "/documents", label: "我的文档", icon: "📄" },
  { to: "/rag", label: "知识库问答", icon: "🔎", end: true },
  { to: "/tools", label: "工具 Agent", icon: "工", end: true },
  { to: "/graph", label: "图编排 Agent", icon: "图", end: true },
  { to: "/stream", label: "流式问答 SSE", icon: "流", end: true },
  { to: "/chat", label: "单轮问答", icon: "💬", end: true },
  { to: "/conversations", label: "多轮会话", icon: "🗂️" },
  { to: "/chat/tags", label: "结构化输出", icon: "🏷️" },
  { to: "/admin/users", label: "用户管理", icon: "👥", adminOnly: true },
  { to: "/echo", label: "接口演练", icon: "🧪" },
];

export function AppLayout({ children }) {
  const { user, isAdmin, logout } = useAuth();
  const navigate = useNavigate();

  const handleLogout = () => {
    logout(); // 清 Context 里的 user + localStorage 与 client 里的 token
    // replace 用登录页替换当前历史，避免退出后按「后退」又回到受保护页（仍会被守卫拦）
    navigate("/login", { replace: true });
  };

  return (
    <div className="app-shell">
      <aside className="app-sidebar">
        <div className="app-brand">
          <span className="app-brand-mark">知</span>
          <div>
            <div className="app-brand-name">知识副驾</div>
            <div className="app-brand-sub">Copilot</div>
          </div>
        </div>

        <nav className="app-nav">
          {/* 先按角色过滤再渲染；隐藏入口只是 UX，真正的授权边界在后端 require_role */}
          {NAV_ITEMS.filter((item) => !item.adminOnly || isAdmin).map((item) => (
            // NavLink 自动给当前匹配项加 active；这里用 render-prop 形式的 className
            // 拿到 isActive，拼出 BEM 风格的 "app-nav-item active"
            <NavLink
              key={item.to}
              to={item.to}
              end={item.end}
              className={({ isActive }) => `app-nav-item${isActive ? " active" : ""}`}
            >
              <span className="app-nav-icon">{item.icon}</span>
              {item.label}
            </NavLink>
          ))}
        </nav>

        <div className="app-sidebar-footer muted text-sm">
          <div>AI 全栈 12 周</div>
          <div>当前：第 7 周 · RAG 工程化（混合检索）</div>
        </div>
      </aside>

      <div className="app-main">
        <header className="app-topbar">
          <div className="muted text-sm">FastAPI · React · TypeScript 全栈练习</div>
          <div className="app-user">
            <div className="app-user-meta">
              <span className="app-user-name">{user?.name}</span>
              <span className={`badge ${user?.role === "admin" ? "badge-admin" : "badge-user"}`}>
                {user?.role}
              </span>
            </div>
            <span className="app-user-email muted">{user?.email}</span>
            <button type="button" className="btn btn-secondary btn-sm" onClick={handleLogout}>
              退出登录
            </button>
          </div>
        </header>

        <main className="app-content">{children}</main>
      </div>
    </div>
  );
}
