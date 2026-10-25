/**
 * 认证接口 —— 对照后端 app/api/routes/auth.py
 *
 * POST /auth/register   201 / 409(email_registered) / 422
 * POST /auth/login      200 / 401(invalid_credentials，不区分邮箱不存在与密码错)
 * GET  /auth/me         200 / 401
 */

import { http } from "./client";

export function register(body) {
  return http.post("/auth/register", body);
}

/** 登录的 401 是「邮箱或密码错误」，只在表单提示，不触发全局登出 */
export function login(body) {
  return http.post("/auth/login", body, { skipAuthRedirect: true });
}

export function getMe() {
  return http.get("/auth/me");
}
