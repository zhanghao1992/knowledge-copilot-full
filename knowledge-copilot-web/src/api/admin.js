/**
 * 管理员接口 —— 对照后端 app/api/routes/admin.py
 *
 * GET /admin/users  仅 role=admin（require_role），普通用户 403(forbidden)
 * 返回每人文档数（后端用 OUTER JOIN + COUNT 一条 SQL，避免 N+1）。
 */

import { http } from "./client";

// 返回数组（非分页信封）：[{id, name, email, role, document_count}, ...]，按 id 排序
export function listUsers() {
  return http.get("/admin/users");
}
