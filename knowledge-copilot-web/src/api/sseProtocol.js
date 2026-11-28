/**
 * SSE 协议解析的纯函数层（第 10 周）。
 *
 * 为什么从 sse.js 里拆出来：sse.js 顶层要读 import.meta.env（Vite 注入），
 * Node 直接 import 会因为没有 Vite 环境而报错，导致「半包/粘包」这种最需要
 * 批量验证的协议逻辑没法脱离浏览器测试。把不依赖任何环境的解析部分单独放这里，
 * 就能用 node 直接跑任意切块方式的回归：换 1 字节 / 7 字节 / 一次性全给，
 * 产出必须完全一致。
 *
 * 分层类比后端：本文件 ≈ app/services/sse.py（只管事件长什么样），
 * sse.js ≈ app/api/routes/stream.py（负责 IO 与传输）。
 */

/**
 * 解析单个 SSE 事件文本（不含结尾空行）。
 * 支持 event: / data: / 多行 data / 注释行（: 开头的心跳）。
 * @returns {{event: string, data: object} | null} 无有效 data 时返回 null
 */
export function parseSseFrame(raw) {
  let event = "message"; // SSE 规范：没写 event: 时默认 message
  const dataLines = [];
  for (const line of raw.split("\n")) {
    if (line.startsWith(":")) continue; // 心跳/注释，直接忽略
    if (line.startsWith("event:")) {
      event = line.slice(6).trim();
    } else if (line.startsWith("data:")) {
      dataLines.push(line.slice(5).trimStart());
    }
  }
  if (dataLines.length === 0) return null;
  try {
    // 多行 data 按规范用 \n 拼起来；本周后端恒为单行 JSON，这里仍按规范兼容
    return { event, data: JSON.parse(dataLines.join("\n")) };
  } catch {
    // 半包被误当完整事件时会走到这里。正常调用不会发生（残包留在 buffer），
    // 返回 null 而不是抛错，避免一条坏帧把整条流打断。
    return null;
  }
}

/**
 * 把一串原始文本按 SSE 事件边界切成「完整事件」和「残留半包」。
 *
 * 半包 / 粘包（课程坑 2）：TCP 的 chunk 边界和事件边界毫无关系。一次 read()
 * 可能只拿到半个事件（"event: tok"），也可能一次拿到 3 个事件。必须按 "\n\n"
 * 切分，把最后一段留在 buffer 里等下一块拼上；直接对每个 chunk 做 JSON.parse
 * 会随机丢字，而且只在网络慢时复现，最难查。
 *
 * @param {string} buffer 上次残包 + 本次新到文本
 * @returns {{frames: Array<{event:string,data:object}>, rest: string}}
 */
export function splitSseBuffer(buffer) {
  // 兼容 \r\n：某些代理会把 LF 换成 CRLF；先归一化再切，避免分帧失效
  const normalized = buffer.replace(/\r\n/g, "\n");
  const chunks = normalized.split("\n\n");
  const rest = chunks.pop() ?? ""; // 最后一段没有空行结尾，必然是待拼的残包
  const frames = [];
  for (const raw of chunks) {
    const parsed = parseSseFrame(raw);
    if (parsed) frames.push(parsed);
  }
  return { frames, rest };
}
