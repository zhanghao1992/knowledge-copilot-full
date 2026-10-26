/**
 * 通用模态框（含二次确认 ConfirmDialog）。
 * 纯 React + CSS 实现：Esc 关闭、遮罩点击关闭、打开时锁滚动。
 *
 * 受控组件：自身不持有「开/关」状态，完全由父组件用 open + onClose 驱动
 * （类似表单里 value/onChange 的受控模式），所以同一份列表状态能决定弹窗内容。
 */

import { useEffect } from "react";

export function Modal({
  open,
  title,
  onClose,
  children,
  footer,
  width = 560,
}) {
  // effect 只管「打开期间」的全局副作用：绑 Esc、锁背景滚动；
  // 返回的清理函数负责解绑并恢复滚动——这是 effect 配对资源的标准写法
  useEffect(() => {
    if (!open) return;
    const onKey = (e) => {
      if (e.key === "Escape") onClose();
    };
    document.addEventListener("keydown", onKey);
    document.body.style.overflow = "hidden";
    return () => {
      document.removeEventListener("keydown", onKey);
      document.body.style.overflow = "";
    };
  }, [open, onClose]);

  // 关闭时直接不渲染（不是 CSS 隐藏），DOM 里不存在，焦点与读屏都更干净
  if (!open) return null;

  return (
    <div
      className="modal-overlay"
      // 用 mousedown + target 判定：只有「恰好点在遮罩自身」才关，
      // 点面板内文字后拖到遮罩松手（target 仍是面板）不会误关
      onMouseDown={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div
        className="modal-panel card"
        style={{ width: `min(${width}px, calc(100vw - 32px))` }}
        role="dialog"
        aria-modal="true"
        aria-label={title}
      >
        <div className="modal-header">
          <h3>{title}</h3>
          <button type="button" className="btn btn-ghost btn-sm" onClick={onClose} aria-label="关闭">
            ✕
          </button>
        </div>
        <div className="modal-body">{children}</div>
        {footer && <div className="modal-footer">{footer}</div>}
      </div>
    </div>
  );
}

// 二次确认弹窗：不重复造轮子，只在 Modal 上固定「取消/确认」两个按钮与文案。
// danger 切换红色危险样式；loading 时禁用两个按钮，防止删除请求进行中重复提交。
export function ConfirmDialog({
  open,
  title,
  message,
  confirmText = "确认",
  danger = false,
  loading = false,
  onConfirm,
  onCancel,
}) {
  return (
    <Modal
      open={open}
      title={title}
      onClose={onCancel}
      width={440}
      footer={
        <>
          <button
            type="button"
            className="btn btn-secondary"
            onClick={onCancel}
            disabled={loading}
          >
            取消
          </button>
          <button
            type="button"
            className={danger ? "btn btn-danger" : "btn btn-primary"}
            onClick={onConfirm}
            disabled={loading}
          >
            {loading && <span className="spinner" />}
            {confirmText}
          </button>
        </>
      }
    >
      <div style={{ color: "var(--color-text-secondary)" }}>{message}</div>
    </Modal>
  );
}
