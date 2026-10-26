/**
 * 教学示例接口 —— 对照后端 app/api/routes/echo.py
 *
 * POST /echo   Pydantic 零信任校验：空 message / times 越界都会 422
 * GET  /hello  验证 X-Request-Id 链路 id（后端没有传则生成 uuid）
 */

import { http } from "./client";

// body: {message(1~1000 字), times(1~10)}；
// 返回 {reply, request_id}，越界/为空被 Pydantic 拒成 422
export function echo(body) {
  return http.post("/echo", body);
}

// 无需参数；返回 {say, request_id}，request_id 来自请求头或后端现生成的 uuid
export function hello() {
  return http.get("/hello");
}
