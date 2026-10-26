/**
 * 通用状态视图：加载中 / 空状态 / 接口错误的重试。
 * 列表页统一按「loading → error → empty → 数据」的顺序条件渲染这三个组件，
 * 避免每个页面各写一套提示，也保证后端失败时界面不会停在空白或旧数据上。
 */

// aria-live="polite"：内容变化时读屏器会在空闲时播报，是加载提示的无障碍惯例
export function Loading({ text = "加载中…" }) {
  return (
    <div className="loading-block" role="status" aria-live="polite">
      <span className="spinner" style={{ color: "var(--color-primary)" }} />
      <span>{text}</span>
    </div>
  );
}

// 接口失败态：message 通常直接取 ApiError.message；onRetry 可选，传了才显示重试按钮
export function ErrorState({
  message,
  onRetry,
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

// 空数据态（请求成功但列表为空）：icon/title/description 说明现状，
// action 放引导按钮（如「新建第一篇」），把空列表转成下一步操作入口
export function EmptyState({
  icon,
  title,
  description,
  action,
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
