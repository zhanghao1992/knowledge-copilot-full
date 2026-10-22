/**
 * RAG 问答接口 —— 对照后端 app/api/routes/rag.py（第 6 周）
 *
 * POST /rag/ask   对「当前登录用户自己的文档」做语义检索增强问答。
 *
 * 属主隔离在后端检索层强制（Chroma where owner_id），前端不传 owner_id；
 * 命中 0 条时后端不调用 LLM，直接返回"根据现有资料无法回答"（hit_count=0）。
 */

import { http } from "./client";
import type * as T from "./types";

export function askRag(body: T.RagAskIn) {
  return http.post<T.RagAnswerOut>("/rag/ask", body);
}
