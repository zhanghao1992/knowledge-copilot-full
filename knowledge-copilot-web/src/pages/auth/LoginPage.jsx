/**
 * 登录页 —— POST /api/v1/auth/login
 * 后端 401 不区分「邮箱不存在」与「密码错」（防邮箱枚举），文案同样保持模糊。
 */

import { useState } from "react";
import { Link, useLocation, useNavigate } from "react-router-dom";
import { useAuth } from "@/auth/AuthContext";
import { ApiError } from "@/api/client";

export default function LoginPage() {
  const { login } = useAuth();
  const navigate = useNavigate();
  const location = useLocation();
  // 取出 RequireAuth 重定时塞进 state.from 的原目标地址，没有则回首页
  const from = location.state?.from ?? "/";

  // 两个受控输入 + submitting（防重复提交/驱动按钮 spinner）+ error（顶部告警）
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState(null);

  const handleSubmit = async (e) => {
    e.preventDefault();
    setError(null);
    setSubmitting(true);
    try {
      // login 内部已完成「拿 token → 拉 /auth/me → 写 Context/localStorage」
      await login(email.trim(), password);
      // replace：登录后不再希望浏览器后退回到 /login
      navigate(from, { replace: true });
    } catch (err) {
      if (err instanceof ApiError) {
        // 与后端一致的模糊文案：不区分账号不存在/密码错，防止据此枚举已注册邮箱
        setError(
          err.code === "invalid_credentials" ? "邮箱或密码错误" : err.message,
        );
      } else {
        setError("登录失败，请稍后重试");
      }
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="auth-page">
      <form className="auth-card card" onSubmit={handleSubmit}>
        <div className="auth-brand">
          <span className="app-brand-mark">知</span>
          <h1>知识副驾</h1>
        </div>
        <p className="muted" style={{ textAlign: "center", marginTop: 0 }}>
          登录以管理你的文档
        </p>

        {error && (
          <div className="alert alert-error" style={{ marginBottom: 16 }}>
            {error}
          </div>
        )}

        <label className="field">
          <span className="field-label">邮箱</span>
          <input
            className="input"
            type="email"
            autoComplete="username"
            required
            value={email}
            onChange={(e) => setEmail(e.target.value)}
            placeholder="you@example.com"
          />
        </label>

        <label className="field">
          <span className="field-label">密码</span>
          <input
            className="input"
            type="password"
            autoComplete="current-password"
            required
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            placeholder="至少 8 位"
          />
        </label>

        <button
          type="submit"
          className="btn btn-primary btn-block"
          disabled={submitting}
          style={{ marginTop: 16 }}
        >
          {submitting && <span className="spinner" />}
          登录
        </button>

        <div className="auth-switch muted">
          还没有账号？<Link to="/register">注册</Link>
        </div>
      </form>
    </div>
  );
}
