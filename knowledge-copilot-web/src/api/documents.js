/**
 * 文档接口 —— 对照后端 app/api/routes/documents.py
 *
 * 全部接口都需要登录（get_current_user），属主只取自 token；
 * 访问/改删别人的文档后端统一返回 404（document_not_found，不泄露存在性）。
 *
 * GET    /documents?skip=&limit=   分页信封 Page[DocumentOut]
 * POST   /documents                201
 * GET    /documents/{id}
 * PATCH  /documents/{id}           字段缺省/null 表示不改
 * DELETE /documents/{id}           204
 */

import { http } from "./client";

// 返回分页信封 {items:[DocumentOut], total, skip, limit}；
// DocumentOut 含 id/title/content/owner_id/status(ready|processing|failed)/时间戳
export function listDocuments(params = {}) {
  // 用 URLSearchParams 拼 skip/limit；不传的参数不进 URL，后端用默认值
  const search = new URLSearchParams();
  if (params.skip !== undefined) search.set("skip", String(params.skip));
  if (params.limit !== undefined) search.set("limit", String(params.limit));
  const qs = search.toString();
  return http.get(`/documents${qs ? `?${qs}` : ""}`);
}

// body: {title, content}；201 返回完整 DocumentOut（status 初始为 processing）
export function createDocument(body) {
  return http.post("/documents", body);
}

// 返回单个 DocumentOut；非属主访问后端返 404（不返 403，避免泄露文档存在）
export function getDocument(id) {
  return http.get(`/documents/${id}`);
}

// body 只放要改的字段（{title?} 和/或 {content?}），返回更新后的 DocumentOut
export function patchDocument(id, body) {
  return http.patch(`/documents/${id}`, body);
}

// 成功返回 204 No Content，client 会解成 undefined
export function deleteDocument(id) {
  return http.delete(`/documents/${id}`);
}
