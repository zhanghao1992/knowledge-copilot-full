/**
 * 极简 toast：操作成功/失败的轻提示，3 秒自动消失。
 * 用 useToast + <ToastHost/> 挂载，不引第三方通知库。
 */

import {
  createContext,
  useCallback,
  useContext,
  useMemo,
  useRef,
  useState,
} from "react";

const ToastContext = createContext(null);

// 和 AuthProvider 同一套 Context 模式：任意深层子组件调 useToast().notify(...)
// 即可弹提示，不必把回调层层透传。Provider 同时负责渲染提示宿主 <div className="toast-host">。
export function ToastProvider({ children }) {
  const [items, setItems] = useState([]);
  // 自增 id 放 useRef：改它不需要触发重渲染，只是给每条 toast 一个稳定 key
  const nextId = useRef(1);

  // kind: "success" | "error" | "info"，对应 app.css 里的 toast-* 三种配色
  const notify = useCallback((message, kind = "info") => {
    const id = nextId.current++;
    // 用函数式更新拼到末尾，避免闭包里捕获旧 items
    setItems((prev) => [...prev, { id, kind, message }]);
    // 3 秒后按 id 精准移除这一条；连续弹多条时互不影响
    window.setTimeout(() => {
      setItems((prev) => prev.filter((t) => t.id !== id));
    }, 3000);
  }, []);

  const value = useMemo(() => ({ notify }), [notify]);

  return (
    <ToastContext.Provider value={value}>
      {children}
      <div className="toast-host">
        {items.map((t) => (
          <div key={t.id} className={`toast toast-${t.kind}`}>
            {t.message}
          </div>
        ))}
      </div>
    </ToastContext.Provider>
  );
}

export function useToast() {
  const ctx = useContext(ToastContext);
  if (!ctx) throw new Error("useToast 必须在 <ToastProvider> 内使用");
  return ctx;
}
