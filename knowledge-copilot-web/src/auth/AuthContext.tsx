/**
 * 登录态：AuthProvider + useAuth。
 *
 * 对应后端 app/api/routes/auth.py + app/api/deps.py:
 * - 登录成功拿到 access_token（JWT），存 localStorage（刷新页面不丢）；
 * - token 由 api/client.ts 以 Authorization: Bearer 自动附加；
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
  type ReactNode,
} from "react";
import * as authApi from "@/api/auth";
import { onUnauthorized, setToken } from "@/api/client";
import type { UserOut } from "@/api/types";

const TOKEN_STORAGE_KEY = "kc_access_token";

interface AuthContextValue {
  user: UserOut | null;
  /** 首次进入、正在用本地 token 调 /auth/me 校验时为 true */
  initializing: boolean;
  isAuthenticated: boolean;
  isAdmin: boolean;
  login: (email: string, password: string) => Promise<void>;
  /** 注册成功后自动登录（后端注册接口只返回用户信息、不签发 token） */
  register: (email: string, password: string, name: string) => Promise<void>;
  logout: () => void;
}

const AuthContext = createContext<AuthContextValue | null>(null);

function persistToken(token: string | null) {
  if (token) {
    localStorage.setItem(TOKEN_STORAGE_KEY, token);
  } else {
    localStorage.removeItem(TOKEN_STORAGE_KEY);
  }
  setToken(token);
}

export function AuthProvider({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<UserOut | null>(null);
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

  const login = useCallback(async (email: string, password: string) => {
    const token = await authApi.login({ email, password });
    persistToken(token.access_token);
    setUser(await authApi.getMe());
  }, []);

  const register = useCallback(
    async (email: string, password: string, name: string) => {
      await authApi.register({ email, password, name });
      await login(email, password);
    },
    [login],
  );

  const value = useMemo<AuthContextValue>(
    () => ({
      user,
      initializing,
      isAuthenticated: user !== null,
      isAdmin: user?.role === "admin",
      login,
      register,
      logout,
    }),
    [user, initializing, login, register, logout],
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthContextValue {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error("useAuth 必须在 <AuthProvider> 内使用");
  return ctx;
}
