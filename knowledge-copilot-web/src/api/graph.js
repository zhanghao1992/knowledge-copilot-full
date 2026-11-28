/**
 * 图编排 Agent 接口 —— 对照后端 app/api/routes/graph.py（第 9 周 LangGraph）。
 *
 * POST /graph/chat    跑一次状态图，返回 done 或 interrupted（等待人工审批）
 * POST /graph/resume  给暂停中的 thread 一个审批结果，从 checkpoint 断点继续
 * GET  /graph/state/{thread_id}  读 checkpoint 快照（next / iterations / messages）
 *
 * thread_id 是 checkpoint 的状态主键：后端会自动加 `u{用户id}:` 前缀做属主隔离，
 * 前端原样保存并在续接/审批时原样带回即可；换用户读不到别人的会话。
 * 身份仍只从 JWT 取，前端不传、模型也不能指定 user_id。
 */

import { http } from "./client";

// body: {message, thread_id?:string, prefetch?:boolean, max_rounds?:1..10}
// 返回 {thread_id, status:"done"|"interrupted", answer, steps:[{iteration,node,detail}],
//       interrupt:{type,title,action}|null, iterations, error}
export function graphChat(body) {
  return http.post("/graph/chat", body);
}

// body: {thread_id, decision:"approved"|"denied"}
// 没有待确认的操作时后端返回 400 no_pending_interrupt。
export function graphResume(body) {
  return http.post("/graph/resume", body);
}

// thread_id 含冒号（如 u1:abc123），encodeURIComponent 保证路径安全，后端会自动解码。
export function graphState(threadId) {
  return http.get(`/graph/state/${encodeURIComponent(threadId)}`);
}
