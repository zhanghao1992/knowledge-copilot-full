/**
 * 登录后的应用框架：左侧导航 + 顶栏 + 内容区。
 * 导航项按后端当前能力列出；管理员入口仅对 role=admin 显示（后端另有强制校验）。
 */

import type { ReactNode } from "react";
import { NavLink, useNavigate } from "react-router-dom";
import { useAuth } from "@/auth/AuthContext";

interface NavItem {
  to: string;
  label: string;
  icon: string;
  adminOnly?: boolean;
  end?: boolean;
}

const NAV_ITEMS: NavItem[] = [
  { to: "/", label: "总览", icon: "🏠", end: true },
  { to: "/documents", label: "我的文档", icon: "📄" },
  { to: "/rag", label: "知识库问答", icon: "🔎", end: true },
  { to: "/chat", label: "单轮问答", icon: "💬", end: true },
  { to: "/conversations", label: "多轮会话", icon: "🗂️" },
  { to: "/chat/tags", label: "结构化输出", icon: "🏷️" },
  { to: "/admin/users", label: "用户管理", icon: "👥", adminOnly: true },
  { to: "/echo", label: "接口演练", icon: "🧪" },
];

export function AppLayout({ children }: { children: ReactNode }) {
  const { user, isAdmin, logout } = useAuth();
  const navigate = useNavigate();

  const handleLogout = () => {
    logout();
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
          {NAV_ITEMS.filter((item) => !item.adminOnly || isAdmin).map((item) => (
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
          <div>当前：第 6 周 · Embedding 与最小 RAG</div>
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
