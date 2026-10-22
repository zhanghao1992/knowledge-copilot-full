/**
 * 健康检查 —— 对照后端 app/api/routes/health.py
 * GET /health -> {status, environment, request_id}
 * 第 12 周部署时后端会扩展成探 DB/Redis/LLM 上游，这里同步加字段即可。
 */

import { http } from "./client";
import type * as T from "./types";

export function health() {
  return http.get<T.HealthOut>("/health");
}
