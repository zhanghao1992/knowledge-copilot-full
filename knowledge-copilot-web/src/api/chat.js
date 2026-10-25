/**
 * LLM 对话接口 —— 对照后端 app/api/routes/chat.py（第 5 周）
 *
 * 全部需要登录。本周先消费「非流式」接口；SSE（/chat/stream、/conversations/{id}/stream）
 * 按课程规划在第 10 周用手写 fetch + ReadableStream 接入（见 features/README.md）。
 *
 * POST /chat                              单轮对话（不落库）
 * POST /chat/tags                         结构化输出：摘要 + 标签 + 分类
 * POST /conversations                     新建会话 201
 * GET  /conversations?skip=&limit=        我的会话分页（属主隔离）
 * GET  /conversations/{id}/messages       某会话全部消息；他人会话后端返 404
 * POST /conversations/{id}/messages       在某会话里发消息（多轮，历史全量拼接，落库）
 */

import { http } from "./client";

export function chatOnce(body) {
  return http.post("/chat", body);
}

export function extractTags(body) {
  return http.post("/chat/tags", body);
}

export function listConversations(params = {}) {
  const search = new URLSearchParams();
  if (params.skip !== undefined) search.set("skip", String(params.skip));
  if (params.limit !== undefined) search.set("limit", String(params.limit));
  const qs = search.toString();
  return http.get(`/conversations${qs ? `?${qs}` : ""}`);
}

export function createConversation(body = {}) {
  return http.post("/conversations", body);
}

export function listMessages(conversationId) {
  return http.get(`/conversations/${conversationId}/messages`);
}

export function postMessage(conversationId, body) {
  return http.post(
    `/conversations/${conversationId}/messages`,
    body,
  );
}
