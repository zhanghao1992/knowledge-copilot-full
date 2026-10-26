/**
 * 注册页 —— POST /api/v1/auth/register，成功后自动登录。
 * - 邮箱重复后端返回 409 email_registered；
 * - 字段不满足 Pydantic 约束（密码 <8 位等）后端返回 422，这里也做前置校验。
 */

import { useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { useAuth } from "@/auth/AuthContext";
import { ApiError } from "@/api/client";

export default function RegisterPage() {
  const { register } = useAuth();
  const navigate = useNavigate();

  const [name, setName] = useState("");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState(null); // 表单级错误（如邮箱已注册），显示在顶部
  // 字段级错误：键为字段名（name/email/password），由 ApiError.fieldErrors 从 422 转换而来，
  // 在对应输入框下方单独红字提示
  const [fieldErrors, setFieldErrors] = useState({});

  const handleSubmit = async (e) => {
    e.preventDefault();
    setError(null);
    setFieldErrors({});
    setSubmitting(true);
    try {
      await register(email.trim(), password, name.trim());
      navigate("/", { replace: true });
    } catch (err) {
      if (err instanceof ApiError) {
        if (err.code === "email_registered") {
          // 409：邮箱唯一约束冲突，属于整表单级错误，放顶部
          setError("该邮箱已注册，直接登录即可");
        } else if (err.code === "validation_error" && err.fieldErrors) {
          // 422：client.js 已把 FastAPI 的 detail[].loc 解析成 {字段: 信息}，直接按字段回显
          setFieldErrors(err.fieldErrors);
        } else {
          setError(err.message);
        }
      } else {
        setError("注册失败，请稍后重试");
      }
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="auth-page">
      {/* noValidate 关闭浏览器内置校验气泡：错误提示统一走后端 422 + 我们自己的红字样式，
          避免同一字段出现两套提示 */}
      <form className="auth-card card" onSubmit={handleSubmit} noValidate>
        <div className="auth-brand">
          <span className="app-brand-mark">知</span>
          <h1>创建账号</h1>
        </div>
        <p className="muted" style={{ textAlign: "center", marginTop: 0 }}>
          密码使用 argon2 哈希存储，服务端绝不保存明文
        </p>

        {error && <div className="alert alert-error" style={{ marginBottom: 16 }}>{error}</div>}

        <label className="field">
          <span className="field-label">姓名</span>
          <input
            className={`input${fieldErrors.name ? " invalid" : ""}`}
            required
            minLength={1}
            maxLength={100}
            value={name}
            onChange={(e) => setName(e.target.value)}
            placeholder="你的名字"
          />
          {fieldErrors.name && <span className="field-error-text">{fieldErrors.name}</span>}
        </label>

        <label className="field">
          <span className="field-label">邮箱</span>
          <input
            className={`input${fieldErrors.email ? " invalid" : ""}`}
            type="email"
            autoComplete="username"
            required
            value={email}
            onChange={(e) => setEmail(e.target.value)}
            placeholder="you@example.com"
          />
          {fieldErrors.email && <span className="field-error-text">{fieldErrors.email}</span>}
        </label>

        <label className="field">
          <span className="field-label">密码</span>
          <input
            className={`input${fieldErrors.password ? " invalid" : ""}`}
            type="password"
            autoComplete="new-password"
            required
            minLength={8}
            maxLength={128}
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            placeholder="至少 8 位"
          />
          {fieldErrors.password ? (
            <span className="field-error-text">{fieldErrors.password}</span>
          ) : (
            <span className="field-hint">至少 8 位</span>
          )}
        </label>

        <button type="submit" className="btn btn-primary btn-block" disabled={submitting}>
          {submitting && <span className="spinner" />}
          注册并登录
        </button>

        <div className="auth-switch muted">
          已有账号？<Link to="/login">去登录</Link>
        </div>
      </form>
    </div>
  );
}
