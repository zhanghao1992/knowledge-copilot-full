/**
 * 第 10 周 SSE 客户端：手写 fetch + ReadableStream 分帧（不引任何第三方库）。
 *
 * 为什么不用浏览器原生 EventSource：
 * - 它只支持 GET，不能带 POST body（问题、thread_id、审批决定都装不进去）；
 * - 它不能自定义 Authorization 头，而我们的接口要 Bearer JWT。
 * fetch 流式则两者都能做，代价是要自己处理分帧 —— 这正是本周要亲手踩的协议细节。
 *
 * 与 api/client.js 的分工：那个模块用 response.text() 一次性读完整 JSON，适合普通
 * 请求；这里必须直接拿 response.body 逐块解码，边收边交给 onEvent 回调渲染。
 * 两者共用 BASE_URL、token、401 登出回调，避免两份鉴权状态不同步。
 *
 * 半包 / 粘包（课程坑 2）：TCP 的 chunk 边界和 SSE 的事件边界毫无关系。一次 read()
 * 可能只拿到半个事件（"event: tok"），也可能一次拿到 3 个事件。所以必须按 "\n\n"
 * 切分，把最后一段（可能残缺）留在 buffer 里等下一块拼上再解析；直接对每个 chunk
 * 做 JSON.parse 会随机抛错、丢字，且只在网络慢时复现，最难查。
 */

import { ApiError, BASE_URL, getToken, notifyUnauthorized } from "./client";
import { splitSseBuffer } from "./sseProtocol";

// 协议解析函数放在 sseProtocol.js（不依赖 Vite 环境），这样 node 能直接 import
// 批量验证半包/粘包；这里 re-export 保持页面/业务模块的导入路径不变。
export { parseSseFrame, splitSseBuffer } from "./sseProtocol";

/**
 * 发起一次 POST SSE 请求，逐事件回调 onEvent。
 *
 * @param {string} path 相对 /api/v1 的路径，如 "/graph/chat/stream"
 * @param {object} body JSON 请求体
 * @param {object} options
 * @param {AbortSignal} options.signal 由页面持有 AbortController，点「停止生成」时 abort
 * @param {(e: {event:string,data:object}) => void} options.onEvent 每个事件的回调
 * @returns {Promise<void>} 流正常结束 resolve；失败 reject(ApiError / AbortError)
 *
 * 中断语义：abort() 会让 fetch 的 reader.read() 抛 AbortError，本函数不吞掉它，
 * 由页面据此把消息标成 aborted；同时浏览器关闭连接，后端检测到断连会取消
 * 上游模型调用（课程坑 3），真正做到「前后端一起停」。
 */
export async function streamSse(path, body, { signal, onEvent }) {
  const token = getToken();
  const headers = { "Content-Type": "application/json" };
  if (token) headers.Authorization = `Bearer ${token}`;

  let response;
  try {
    response = await fetch(`${BASE_URL}${path}`, {
      method: "POST",
      headers,
      body: JSON.stringify(body),
      signal,
    });
  } catch (err) {
    // fetch 只在网络层失败或 abort 时 reject；后者要原样抛给页面区分「用户主动停」
    if (err?.name === "AbortError") throw err;
    throw new ApiError(0, "network_error", "无法连接服务器，请确认后端已启动");
  }

  // 错误发生在响应头发出之前（401 / 422 / 400），仍走标准 HTTP 错误体。
  // 流式一旦开始，后续错误就都是 event: error，再也拿不到 HTTP 错误码了。
  if (!response.ok) {
    const text = await response.text();
    let data;
    try {
      data = text ? JSON.parse(text) : undefined;
    } catch {
      data = undefined;
    }
    if (response.status === 401) notifyUnauthorized();
    const message = data?.error?.message ?? data?.detail ?? `请求失败（HTTP ${response.status}）`;
    throw new ApiError(response.status, data?.error?.code ?? `http_${response.status}`, message);
  }
  if (!response.body) {
    throw new ApiError(0, "stream_unavailable", "浏览器不支持流式响应（response.body 为空）");
  }

  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";

  try {
    for (;;) {
      const { done, value } = await reader.read();
      if (done) break;
      // stream:true 很重要：多字节 UTF-8 汉字可能被拆在两个 chunk 里，
      // 不用流式解码就会把半个汉字解成替换符（乱码）。
      buffer += decoder.decode(value, { stream: true });
      const { frames, rest } = splitSseBuffer(buffer);
      buffer = rest;
      for (const frame of frames) onEvent(frame);
    }
    // 收尾：补齐 decoder 里可能残留的多字节序列，再处理最后一段
    buffer += decoder.decode();
    if (buffer.trim()) {
      const { frames } = splitSseBuffer(`${buffer}\n\n`);
      for (const frame of frames) onEvent(frame);
    }
  } catch (err) {
    if (err?.name === "AbortError") throw err;
    throw new ApiError(0, "stream_interrupted", `读取事件流失败：${err?.message ?? err}`);
  } finally {
    // 释放读锁：不释放的话后续再对同一 response.body 操作会报 locked
    try {
      reader.releaseLock();
    } catch {
      /* abort 时 reader 已释放，忽略 */
    }
  }
}
