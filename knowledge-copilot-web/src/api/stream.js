/**
 * 第 10 周流式图问答接口 —— 对照后端 app/api/routes/stream.py。
 *
 * POST /graph/chat/stream     流式发起一轮（逐 token / tool / interrupt / done）
 * POST /graph/resume/stream   流式恢复审批，事件协议与首轮完全一致
 *
 * 事件协议（与后端 app/services/sse.py 一一对应）：
 *   meta       {thread_id, model, resumed}        流的第一个事件，先记住 thread_id
 *   token      {delta}                            逐字增量，打字机拼到当前消息
 *   sources    {sources:[...]}                    引用来源角标
 *   tool       {node, status, iteration, ...}     工具/节点过程时间线
 *   interrupt  {type, title, action, thread_id}   暂停等待人工确认
 *   error      {code, message}                   流中错误（HTTP 仍是 200）
 *   done       {finish_reason, usage, steps}      流结束
 *
 * 安全：前端只发 message / thread_id / 开关；身份由 JWT 在服务端注入，
 * 模型参数里没有 user_id，前端也永远拿不到模型 key（课程坑 11）。
 */

import { streamSse } from "./sse";

// body: {message, thread_id?, prefetch?, max_rounds?}
// handlers: {onEvent, signal}，onEvent 收到 {event, data}
export function streamGraphChat(body, { signal, onEvent }) {
  return streamSse("/graph/chat/stream", body, { signal, onEvent });
}

// body: {thread_id, decision:"approved"|"denied"}
// thread_id 必须是首轮 meta 里那个完整 key（含 u{id}: 前缀），否则找不到 checkpoint
export function streamGraphResume(body, { signal, onEvent }) {
  return streamSse("/graph/resume/stream", body, { signal, onEvent });
}
