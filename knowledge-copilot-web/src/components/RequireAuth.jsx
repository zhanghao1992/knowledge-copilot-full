/**
 * 路由守卫 —— 前端版的 get_current_user / require_role。
 *
 * 注意（和后端教学一致）：前端隐藏入口只是 UX，真正绕不过的边界在后端：
 * - 未登录访问受保护页 -> 跳 /login（后端没 token 一律 401）；
 * - 非 admin 访问 /admin -> 展示 403 页（后端 require_role 同样 403）。
 */

import { Navigate, useLocation } from "react-router-dom";
import { useAuth } from "@/auth/AuthContext";
import { Loading } from "@/components/StateViews";

// 用法：把页面元素作为 children 包进来。它不自己渲染布局，只做「放行 / 重定向」判定。
export function RequireAuth({ children }) {
  const { isAuthenticated, initializing } = useAuth();
  const location = useLocation();

  // 三态顺序不能乱：恢复登录态的请求未完成前，既不能放行也不能跳登录
  if (initializing) {
    return (
      <div style={{ padding: 80 }}>
        <Loading text="正在恢复登录态…" />
      </div>
    );
  }

  if (!isAuthenticated) {
    // state.from 记住用户原本想去的地址；登录页成功后跳回那里，而不是固定回首页
    return <Navigate to="/login" replace state={{ from: location.pathname }} />;
  }

  // 已登录：children 即 <AppLayout>页面</AppLayout>，原样放行
  return <>{children}</>;
}

// 第二层守卫：已登录但角色不是 admin 时，在本页直接展示 403（不跳转）。
// 它必须嵌套在 RequireAuth 内使用，因为读 role 的前提是 user 已存在。
export function RequireAdmin({ children }) {
  const { isAdmin } = useAuth();
  if (!isAdmin) {
    return (
      <div style={{ padding: 40 }}>
        <div className="card" style={{ padding: 36, textAlign: "center", maxWidth: 520, margin: "0 auto" }}>
          <div style={{ fontSize: 30, marginBottom: 10 }}>🚫</div>
          <h2>403 · 没有权限</h2>
          <p className="muted" style={{ marginTop: 10 }}>
            管理员页面仅 <span className="mono">role=admin</span> 用户可访问。
            前端隐藏按钮只是体验优化，这道授权在后端 <span className="mono">require_role("admin")</span> 处强制执行。
          </p>
        </div>
      </div>
    );
  }
  return <>{children}</>;
}
