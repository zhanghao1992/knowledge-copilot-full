/**
 * 管理员接口 —— 对照后端 app/api/routes/admin.py
 *
 * GET /admin/users  仅 role=admin（require_role），普通用户 403(forbidden)
 * 返回每人文档数（后端用 OUTER JOIN + COUNT 一条 SQL，避免 N+1）。
 */

import { http } from "./client";
import type * as T from "./types";

export function listUsers() {
  return http.get<T.AdminUser[]>("/admin/users");
}
