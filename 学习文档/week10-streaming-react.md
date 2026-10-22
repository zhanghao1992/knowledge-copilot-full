# 第 10 周 · 流式 SSE + React 全栈联调

> 本周回到你的主场：把前 9 周的后端能力做成**好用的产品界面**。重点不是重学 React，而是前端日常较少处理的几件事：
> 消费 SSE 事件流、打字机渲染、中途停止、把 Agent 的"思考/工具/确认"过程可视化、文档上传与异步处理状态、引用来源、以及不可信 AI 输出的安全渲染。
> 交付物：一个可用的 knowledge-copilot Web 端——登录、上传文档、流式问答（打字机 + 可中断 + 失败重试）、引用来源、工具过程时间线、危险操作确认卡片。

---

## 1. 本周目标

- [ ] 理解 SSE（Server-Sent Events）协议与适用场景；为什么 LLM 流式选 SSE 而非 WebSocket
- [ ] 后端定义统一事件协议：meta/token/sources/tool/interrupt/error/done
- [ ] 前端手写 `fetch + ReadableStream` 解析 SSE（POST + 鉴权头 + 可中断），理解半包问题
- [ ] 消息状态机：idle/streaming/done/error/aborted；`AbortController` 停止；断线/错误/重试
- [ ] 后端感知客户端断连并取消上游 LLM 调用（真正停止烧 token）
- [ ] Markdown/代码块流式安全渲染（防 XSS）
- [ ] 文档拖拽上传 + 进度 + processing/ready/failed 状态
- [ ] 引用角标点击查看来源片段；Agent 工具调用时间线
- [ ] 接周 9 的 interrupt：危险操作确认/取消卡片，在同一对话内 resume

---

## 2. 概念对照（前端视角）

| 你熟悉的 | 本周对应 |
|---|---|
| 普通 fetch 等一个完整 JSON 响应 | SSE：一个请求拿到一个**持续到来的文本流**，边到边渲染 |
| `ReadableStream` / 分块读取 | SSE 本质就是特定文本格式（`event:`/`data:` + 空行分隔）的流 |
| 组件 loading 布尔值 | 流式消息需要**状态机**（流式中/完成/失败/中断）+ 增量内容 |
| AbortController 取消 fetch | 同样用于停止 SSE；后端也要联动取消模型请求 |
| React 受控渲染 | 高频 token 到达时注意函数式 setState、必要时合批渲染 |
| `dangerouslySetInnerHTML` 的危险 | 模型输出不可信，Markdown 渲染默认不能执行原始 HTML |
| 上传组件 + 轮询任务状态 | 文档 embedding 是慢任务：上传立即返回，状态异步变化 |
| 弹窗做二次确认 | 周 9 的人机回路：确认卡片对应后端 graph.interrupt/resume |

---

## 3. 核心知识

### 3.1 为什么是 SSE，不是 WebSocket

- **SSE（Server-Sent Events）**：基于普通 HTTP 的**服务器→客户端单向**流。一个请求发出去，响应体持续不断地追加文本事件，直到结束。浏览器/代理友好，自动重连机制简单。
- **WebSocket**：独立协议、**全双工双向**，适合协同编辑、游戏、实时双向高频通信，代价是接入和运维更复杂。
- LLM 问答的形态是"用户发一次问题，服务器持续吐 token"——单向推送完全够用，因此 **SSE 是主流选择**。

一个注意点：浏览器原生 `EventSource` 只支持 GET、不能自定义 Authorization 头。我们要 POST JSON 并带 Bearer token，因此用 **fetch + ReadableStream 手写消费**（或 `@microsoft/fetch-event-source`）。建议先手写一遍，真正理解分帧。

### 3.2 SSE 文本分帧协议（后端与前端的契约）

一个 SSE 响应的 `Content-Type: text/event-stream`，正文长这样：
```
event: meta
data: {"message_id":123}

event: token
data: {"delta":"根据"}

event: token
data: {"delta":"资料"}

event: sources
data: {"sources":[{"index":1,"doc_title":"员工手册","section":"年假","snippet":"..."}]}

event: tool
data: {"tool":"search_knowledge_base","status":"running"}

event: interrupt
data: {"type":"confirm","title":"确认删除文档 5？","thread_id":"u1-c8"}

event: error
data: {"code":"UPSTREAM_TIMEOUT","message":"模型服务暂时不可用"}

event: done
data: {"finish_reason":"stop","usage":{"prompt_tokens":120,"completion_tokens":300}}

```
规则：
- 每个事件由若干文本行组成：可选 `event: 类型`、必有 `data: JSON`，事件之间用**一个空行**分隔。
- 后端工具函数：
```python
import json
def sse(event: str, data: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"
```
- **HTTP 头一旦开始发送（状态码 200 已出），就不能再改成 500**。所以流式过程中的上游错误必须作为 `event: error` 推给前端——这是周 5 埋的点，本周前端要处理它。

### 3.3 后端：把 LangGraph 事件映射成 SSE

周 9 你已经能用 `astream(stream_mode=["updates","messages"])` 拿到两类事件：
- `updates`：节点切换（retrieve/agent/tools）→ 推 `event: tool`（工具开始/结束）或状态提示；
- `messages`：模型 token 增量 → 推 `event: token`；
- 节点里 `interrupt(...)` 抛出的待确认信息 → 推 `event: interrupt`。

```python
from fastapi.responses import StreamingResponse
from fastapi import Request

@router.post("/chat/stream")
async def chat_stream(body: ChatIn, request: Request, user=Depends(get_current_user)):
    async def event_gen():
        try:
            yield sse("meta", {"message_id": create_message_row(... )})
            async for stream_event in graph.astream(
                build_input(body, user),
                config=build_config(user, body.conversation_id),
                stream_mode=["updates", "messages"],
            ):
                if await request.is_disconnected():      # 客户端跑了：停止生成
                    await cancel_upstream_call()
                    return
                kind, payload = stream_event
                if kind == "messages":
                    delta = extract_text_delta(payload)
                    if delta:
                        yield sse("token", {"delta": delta})
                elif kind == "updates":
                    yield sse("tool", map_node_to_status(payload))
            yield sse("done", {"finish_reason": "stop"})
        except UpstreamTimeout:
            yield sse("error", {"code": "UPSTREAM_TIMEOUT", "message": "请稍后重试"})
    return StreamingResponse(event_gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})
```

### 3.4 前端：手写 SSE 消费（POST + 鉴权 + 中断）

```ts
type ChatEvent =
  | { event: "token"; data: { delta: string } }
  | { event: "sources"; data: { sources: Source[] } }
  | { event: "tool"; data: { tool: string; status: string } }
  | { event: "interrupt"; data: ConfirmPayload }
  | { event: "error"; data: { code: string; message: string } }
  | { event: "done"; data: { finish_reason: string } };

async function streamChat(
  payload: ChatRequest,
  token: string,
  signal: AbortSignal,
  handlers: { onEvent: (e: ChatEvent) => void },
) {
  const res = await fetch("/api/v1/chat/stream", {
    method: "POST",
    headers: { "Content-Type": "application/json", Authorization: `Bearer ${token}` },
    body: JSON.stringify(payload),
    signal,
  });
  if (!res.ok || !res.body) throw new Error(`HTTP ${res.status}`);

  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";

  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });

    const chunks = buffer.split("\n\n");   // 空行分隔事件
    buffer = chunks.pop() ?? "";          // 最后一段可能是半包，留到下次拼
    for (const raw of chunks) handlers.onEvent(parseSSE(raw));
  }
}
```
解析单个事件：
```ts
function parseSSE(raw: string): ChatEvent {
  let event = "message";
  const dataLines: string[] = [];
  for (const line of raw.split("\n")) {
    if (line.startsWith("event:")) event = line.slice(6).trim();
    if (line.startsWith("data:")) dataLines.push(line.slice(5).trim());
  }
  return { event, data: JSON.parse(dataLines.join("\n")) } as ChatEvent;
}
```
**半包/粘包**：TCP 不保证一次 read 正好是一个事件——可能半行，也可能多个事件拼在一起。必须按 `\n\n` 切分、把切剩下的残片留在 buffer 等下一块。这是本周最值得亲手踩一次的协议细节。

### 3.5 消息状态机与"停止生成"

别用一个 `isLoading` 扛所有情况。一条 assistant 消息至少有：
```
idle → streaming → done
                 ├→ error（可重试）
                 └→ aborted（用户主动停）
```
```tsx
const abortRef = useRef<AbortController | null>(null);
const [messages, setMessages] = useState<Msg[]>([]);

async function send(text: string) {
  const controller = new AbortController();
  abortRef.current = controller;
  const assistantId = crypto.randomUUID();
  setMessages((m) => [...m, { role: "user", text },
                          { id: assistantId, role: "assistant", status: "streaming", text: "" }]);

  await streamChat({ conversationId, message: text }, token, controller.signal, {
    onEvent(e) {
      switch (e.event) {
        case "token":
          setMessages((m) => updateById(m, assistantId,
            (x) => ({ ...x, text: x.text + e.data.delta })));   // 函数式更新，避免闭包旧值
          break;
        case "sources": /* 挂到消息上 */ break;
        case "interrupt": /* 弹出确认卡片，保存 thread_id */ break;
        case "error":
          setMessages((m) => updateById(m, assistantId, { status: "error" })); break;
        case "done":
          setMessages((m) => updateById(m, assistantId, { status: "done" }));
      }
    },
  }).catch((err) => {
    if (err.name === "AbortError") markStatus(assistantId, "aborted");
  });
}

const stop = () => abortRef.current?.abort();
```
**前后端都要停**：
- 前端 `abort()` 只是停止读取；
- 后端在循环里检查 `await request.is_disconnected()`，一旦断连就取消对模型的调用（关闭 HTTP 流/取消 asyncio 任务），否则用户走了，服务器还在为他烧 token。

高频 token 渲染优化：token 可能每秒来几十个；函数式更新通常够，若长对话卡顿，用 `requestAnimationFrame` 合批或把流式文本放入 ref + 定时同步 state。

### 3.6 Markdown 流式渲染与 XSS

- 用 `react-markdown` + `remark-gfm`；代码高亮配 `rehype-highlight` 或 shiki。
- 流式中 Markdown 是**不完整**的（代码围栏可能还没闭合）。渲染器通常能容忍，但务必手测"长代码块生成到一半"的样式。
- **模型输出是不可信数据**：不要启用 `rehype-raw`（那会渲染原始 HTML），不要用 `dangerouslySetInnerHTML`。否则模型被注入后输出 `<img src=x onerror=...>` 就是存储型 XSS。
- 链接统一加 `rel="nofollow noopener noreferrer"`，外链最好二次确认。

### 3.7 文档上传与处理状态

- UI：拖拽/选择文件 → `POST /documents`（`multipart/form-data`），显示上传进度。
- 后端本周可以仍然在请求里触发索引（周 12 改后台任务），但**接口应立即返回 `202 Accepted` + `status: processing`**，不能让 HTTP 请求挂到 embedding 完成。
- 前端轮询 `GET /documents/{id}`（processing → ready/failed），或复用一条通知 SSE 通道；ready 后才可被问答检索，failed 展示原因和"重新处理"按钮。
- 列表用 TanStack Query 管理（你的既有技能：queryKey 失效、乐观更新），流式对话状态用 reducer/zustand 单独管理，别塞进同一套缓存。

### 3.8 引用来源与 Agent 过程可视化

- 消息里的 `[1][2]` 渲染成可点角标，点击展示对应 `sources[n]`：文档名、章节、snippet；进阶可按周 7 存的字符位置跳到原文并高亮。
- 工具时间线：`tool.running` 显示"正在检索知识库…"，`done` 打勾；让用户看见 Agent 在做什么，而不是对着转圈发呆。
- **人机确认卡片**：收到 `event: interrupt` 时在对话流内插入卡片（不是 `window.confirm`），展示动作和风险；用户点"确认"→ `POST /agent/resume { thread_id, decision: "approved" }`（周 9 的 `Command(resume=...)`），点"取消"传 rejected。resume 后在**同一会话**继续接收 token/tool/done 事件。

### 3.9 联调与部署前要记住的代理坑（周 12 细讲）

本地 Vite 开发用 `server.proxy` 把 `/api` 转到 8000，并配置 SSE 不缓冲。生产经过 Nginx/网关时默认可能**缓冲整个响应**，导致用户看到"憋半天一次性出全部"——需要 `proxy_buffering off`、长 `proxy_read_timeout`，响应头里 `X-Accel-Buffering: no`。如果你联调时发现不是逐字出现，先怀疑代理缓冲，而不是模型。

---

## 4. 练习清单

- [ ] 不引第三方 SSE 库，手写 fetch+ReadableStream 消费周 5 的 `/chat/stream`，实现打字机
- [ ] 升级到周 9 图后端的完整事件协议（token/sources/tool/interrupt/error/done），前端分别有 UI
- [ ] "停止生成"按钮：AbortController 中断；后端日志确认检测到断连并取消了上游调用（对比不停时的 token 消耗）
- [ ] 制造半包：在本地用代理/Mock 人为切碎响应块，验证你的 buffer 拼接不出错
- [ ] react-markdown 渲染流式回答；注入 `<img src=x onerror=alert(1)>` 与恶意链接，确认脚本不执行
- [ ] 文档拖拽上传 + 上传进度 + processing/ready/failed 状态 + 失败重新处理
- [ ] 引用角标点击展示文档名/章节/snippet；有位置数据时高亮原文片段
- [ ] 工具调用时间线接 LangGraph updates 事件
- [ ] 危险操作完整闭环：发起删除 → interrupt 卡片 → 确认/取消 → 同一对话流内收到后续/取消结果
- [ ] 消息失败可重试（重发同一 prompt）；多会话切换、草稿保留、长对话滚动不跳动（用户上翻时不强制吸底）
- [ ] 写 `WEEK10-NOTES.md`：SSE 半包、断连取消、代理缓冲三条真机记录

---

## 5. 常见坑（规则 + 原因）

1. **用原生 EventSource 想带 JWT**——做不到自定义头且只支持 GET。原因：EventSource API 限制。用 fetch 流式或 fetch-event-source。
2. **不处理半包/粘包**——JSON.parse 随机炸、丢字。原因：网络 chunk 边界与事件边界无关。按 `\n\n` 切分并保留残包。
3. **前端停了，后端还在烧 token**——只 abort 了浏览器读取。原因：上游模型请求未取消。后端检查 `request.is_disconnected()` 并取消模型调用/图任务。
4. **流式已开始后抛 HTTPException(500)**——客户端收到的仍是 200。原因：响应头已提交。所有流式期错误走 `event: error`。
5. **用一个 isLoading 布尔管理消息**——无法区分失败/中断/多消息。原因：每条消息有独立状态。为消息建状态机。
6. **高频 setState 闭包旧值或卡顿**——内容回退/丢字、长对话掉帧。原因：异步回调闭包 + 渲染频率高。函数式更新，必要时 rAF 合批。
7. **开启 rehype-raw / innerHTML 渲染模型输出**——XSS。原因：模型输出可被提示注入污染，等同用户输入。用安全 Markdown 配置。
8. **上传接口阻塞到 embedding 完成**——请求超时、体验差。原因：索引是慢任务。202 + 状态轮询/通知（周 12 换成真正队列）。
9. **resume 用了新会话/新 thread_id**——图找不到暂停点。原因：checkpoint 按 thread 索引。确认卡片保存原 thread_id，resume 原样带回。
10. **经过 Nginx/网关后不逐字**——响应被缓冲到结束才发。原因：代理默认 buffering。关 proxy_buffering/设 X-Accel-Buffering、加长读超时。
11. **把 token 存进前端代码直连模型**——绕过你后端所有鉴权与限流。原因：模型 key 是服务端密钥。前端永远只调你自己的 API。

---

## 6. 自测题（能讲清再进第 11 周）

1. SSE 和 WebSocket 的区别？为什么 LLM 问答通常选 SSE？
2. 为什么不用 EventSource？fetch 流式方案如何带 POST body 和鉴权头？
3. 手写说明 SSE 如何分帧；如果一次 `read()` 拿到 1.5 个事件，你的代码怎么处理？
4. 一条流式消息需要哪些状态？为什么单个 loading 布尔不够？
5. 用户点"停止"后，前端和后端各自要做什么，才能真正停止计费？
6. 流式开始后上游模型超时，为什么客户端收不到 500？正确的错误传递方式是什么？
7. 渲染 AI 的 Markdown 有哪些 XSS 风险？react-markdown 应避免哪个配置？
8. 文档上传为什么应立即返回 processing？ready/failed 状态前端怎么获得？
9. 确认卡片与后端 interrupt/Command(resume) 如何对应？为什么要在同一对话流复用 thread_id？
10. "不是逐字输出、等很久一次性出现"最可能是哪一层的问题？怎么修？

---

## 7. 拓展阅读（不阻塞主线）

- MDN：Server-Sent Events、Streams API（ReadableStream/getReader）、AbortController
- `@microsoft/fetch-event-source`（生产可选，理解手写版后再用）
- react-markdown 安全文档（默认不渲染 raw HTML）
- Vite `server.proxy` 配置（SSE/WebSocket 代理）
- Vercel AI SDK `useChat`（可对照工业级抽象，但建议先手写协议）
- HTTP `202 Accepted` 与异步资源状态模式

> 下一周：[week11-observability-eval.md](./week11-observability-eval.md) —— 让概率系统可观测、可评估、控成本、抗注入。
