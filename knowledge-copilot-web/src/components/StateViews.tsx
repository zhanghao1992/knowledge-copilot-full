/** 通用状态视图：加载中 / 空状态 / 接口错误的重试 */

import type { ReactNode } from "react";

export function Loading({ text = "加载中…" }: { text?: string }) {
  return (
    <div className="loading-block" role="status" aria-live="polite">
      <span className="spinner" style={{ color: "var(--color-primary)" }} />
      <span>{text}</span>
    </div>
  );
}

export function ErrorState({
  message,
  onRetry,
}: {
  message: string;
  onRetry?: () => void;
}) {
  return (
    <div className="loading-block" style={{ flexDirection: "column", gap: 14 }}>
      <div className="alert alert-error" style={{ maxWidth: 420, textAlign: "center" }}>
        {message}
      </div>
      {onRetry && (
        <button type="button" className="btn btn-secondary btn-sm" onClick={onRetry}>
          重试
        </button>
      )}
    </div>
  );
}

export function EmptyState({
  icon,
  title,
  description,
  action,
}: {
  icon?: ReactNode;
  title: string;
  description?: string;
  action?: ReactNode;
}) {
  return (
    <div
      style={{
        textAlign: "center",
        padding: "56px 24px",
        color: "var(--color-text-muted)",
      }}
    >
      {icon && <div style={{ fontSize: 34, marginBottom: 10 }}>{icon}</div>}
      <div style={{ fontSize: 15.5, fontWeight: 600, color: "var(--color-text)" }}>
        {title}
      </div>
      {description && (
        <div style={{ marginTop: 6, fontSize: 13.5, maxWidth: 380, marginInline: "auto" }}>
          {description}
        </div>
      )}
      {action && <div style={{ marginTop: 18 }}>{action}</div>}
    </div>
  );
}
