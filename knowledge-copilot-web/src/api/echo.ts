/**
 * 教学示例接口 —— 对照后端 app/api/routes/echo.py
 *
 * POST /echo   Pydantic 零信任校验：空 message / times 越界都会 422
 * GET  /hello  验证 X-Request-Id 链路 id（后端没有传则生成 uuid）
 */

import { http } from "./client";
import type * as T from "./types";

export function echo(body: T.EchoIn) {
  return http.post<T.EchoOut>("/echo", body);
}

export function hello() {
  return http.get<T.HelloOut>("/hello");
}
