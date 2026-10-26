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

// body: {message, temperature?}；返回 {answer, model, finish_reason,
// prompt_tokens, completion_tokens, estimated_prompt_tokens}
export function chatOnce(body) {
  return http.post("/chat", body);
}

// body: {content}；返回经 Pydantic 校验的 {summary, tags:[...], category}
export function extractTags(body) {
  return http.post("/chat/tags", body);
}

// params: {skip?, limit?}；返回分页信封 {items:[ConversationOut], total, skip, limit}
export function listConversations(params = {}) {
  // URLSearchParams 负责把 skip/limit 安全拼进 query string（自动编码特殊字符）
  const search = new URLSearchParams();
  if (params.skip !== undefined) search.set("skip", String(params.skip));
  if (params.limit !== undefined) search.set("limit", String(params.limit));
  const qs = search.toString();
  return http.get(`/conversations${qs ? `?${qs}` : ""}`);
}

// body 可空 {}，title 由后端用首条消息生成；201 返回 ConversationOut
export function createConversation(body = {}) {
  return http.post("/conversations", body);
}

// 返回该会话全部消息的数组 [{id, role:"user"|"assistant", content}, ...]，按时间正序
export function listMessages(conversationId) {
  return http.get(`/conversations/${conversationId}/messages`);
}

// body: {message, temperature?}；后端落库「用户问 + 助手答」两条，
// 并在一个响应里一起返回 {user_message, assistant_message}，省掉一次重新拉取
export function postMessage(conversationId, body) {
  return http.post(
    `/conversations/${conversationId}/messages`,
    body,
  );
}
