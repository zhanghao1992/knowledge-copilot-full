/**
 * 工具 Agent 接口 —— 对照后端 app/api/routes/agent.py（第 8 周 Function Calling）。
 *
 * POST /agent/chat：模型自己决定要不要调工具，后端手写工具循环执行并回灌，
 * 返回最终答案 + 每一步工具执行记录（steps），供前端画「Agent 过程」卡片。
 *
 * 安全边界：owner 身份只在服务端从 JWT 注入，前端**不传也不该传** user_id；
 * 模型生成的参数由后端 Pydantic 校验，失败会作为 error 结果回灌而不是报错。
 */

import { http } from "./client";

// body: {message, history?:[{role,content}], max_iterations?:1..10}
// 返回 {answer, steps:[{iteration,name,arguments,result,ok}], iterations,
//       prompt_tokens, completion_tokens, model, truncated}
export function agentChat(body) {
  return http.post("/agent/chat", body);
}
