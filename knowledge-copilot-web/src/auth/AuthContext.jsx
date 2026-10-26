/**
 * 登录态：AuthProvider + useAuth。
 *
 * 对应后端 app/api/routes/auth.py + app/api/deps.py:
 * - 登录成功拿到 access_token（JWT），存 localStorage（刷新页面不丢）；
 * - token 由 api/client.js 以 Authorization: Bearer 头携带
 * - 刷新页面后用 GET /auth/me 重新 hydrate 用户信息（验证 token 仍有效）；
 * - 任何接口返回全局 401（token 过期/用户被删）时自动登出。
 *
 * 注意：localStorage 存 token 是学习项目的简化方案；第 12 周生产化时
 * 可在「部署与安全」周升级为 httpOnly Cookie + CSRF 防护。
 */

import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
} from "react";
import * as authApi from "@/api/auth";
import { onUnauthorized, setToken } from "@/api/client";

const TOKEN_STORAGE_KEY = "kc_access_token";

// 默认值 null：在 Provider 外调用 useAuth 时拿到它，据此抛出「必须在 Provider 内使用」
const AuthContext = createContext(null);

// 单一出口同步两处存储：localStorage（刷新不丢）+ client 模块变量（请求头要用）。
// 不要只写一处，否则会出现「刷新后掉线」或「UI 已退出但请求还带旧 token」。
function persistToken(token) {
  if (token) {
    localStorage.setItem(TOKEN_STORAGE_KEY, token);
  } else {
    localStorage.removeItem(TOKEN_STORAGE_KEY);
  }
  setToken(token);
}

export function AuthProvider({ children }) {
  // user=null 表示未登录；initializing=true 表示「正在用本地 token 问 /auth/me」，
  // 期间守卫页先显示 loading，避免已登录用户刷新时被误闪到登录页
  const [user, setUser] = useState(null);
  const [initializing, setInitializing] = useState(true);

  const logout = useCallback(() => {
    setUser(null);
    persistToken(null);
  }, []);

  // 启动时：若本地有 token，先灌进 client，再用 /auth/me 验证并取回用户
  useEffect(() => {
    const saved = localStorage.getItem(TOKEN_STORAGE_KEY);
    if (!saved) {
      setInitializing(false);
      return;
    }
    // cancelled 标志：StrictMode 下 effect 会执行两次 / 组件可能提前卸载，
    // 卸载后再 setUser 会有内存泄漏告警，用它丢弃过期请求的结果
    let cancelled = false;
    setToken(saved);
    authApi
      .getMe()
      .then((me) => {
        if (!cancelled) setUser(me);
      })
      .catch(() => {
        // token 过期/无效：清理本地态，回到登录页
        if (!cancelled) persistToken(null);
      })
      .finally(() => {
        if (!cancelled) setInitializing(false);
      });
    return () => {
      cancelled = true;
    };
  }, []);

  // 全局 401（非登录接口）：强制登出
  useEffect(() => onUnauthorized(() => setUser(null)), []);

  // 登录两步走：先拿 token 并持久化/注入 client，再用该 token 拉用户信息。
  // 第一步成功、第二步失败的极端情况下，下次启动的 /auth/me 校验仍会兜底清理。
  const login = useCallback(async (email, password) => {
    const token = await authApi.login({ email, password });
    persistToken(token.access_token);
    setUser(await authApi.getMe());
  }, []);

  const register = useCallback(
    async (email, password, name) => {
      await authApi.register({ email, password, name });
      await login(email, password);
    },
    [login],
  );

  // useMemo 缓存 context value：user 等依赖不变时给后代的是同一个对象引用，
  // 避免所有消费组件因无关渲染而无谓重渲染。这就是后代 useAuth() 读到的「全局登录态」。
  const value = useMemo(
    () => ({
      user,
      initializing,
      isAuthenticated: user !== null,
      // 派生状态直接在这算：role 是后端下发的字段，前端只负责展示/路由，真授权仍在后端
      isAdmin: user?.role === "admin",
      login,
      register,
      logout,
    }),
    [user, initializing, login, register, logout],
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth() {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error("useAuth 必须在 <AuthProvider> 内使用");
  return ctx;
}
