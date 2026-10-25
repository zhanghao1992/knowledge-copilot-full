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

export function listDocuments(params = {}) {
  const search = new URLSearchParams();
  if (params.skip !== undefined) search.set("skip", String(params.skip));
  if (params.limit !== undefined) search.set("limit", String(params.limit));
  const qs = search.toString();
  return http.get(`/documents${qs ? `?${qs}` : ""}`);
}

export function createDocument(body) {
  return http.post("/documents", body);
}

export function getDocument(id) {
  return http.get(`/documents/${id}`);
}

export function patchDocument(id, body) {
  return http.patch(`/documents/${id}`, body);
}

export function deleteDocument(id) {
  return http.delete(`/documents/${id}`);
}
