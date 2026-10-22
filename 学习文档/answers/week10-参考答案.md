# 第 10 周 · 流式 SSE + React · 自测题参考答案

> 依据 `week10-streaming-react.md` 撰写。建议先自己作答再对照。

**1. SSE 和 WebSocket 的区别？为什么 LLM 问答通常选 SSE？**

SSE 是基于普通 HTTP 的服务器→客户端**单向**文本流：一个请求发出去，响应体持续追加事件，浏览器和代理都天然友好，重连也简单；WebSocket 是独立协议、**全双工双向**通信，适合协同编辑、游戏这类双方都要高频发消息的场景，接入和运维成本更高。LLM 问答的形态恰好是"用户发一次问题，服务器持续吐 token"，单向推送完全够用，不需要客户端在流中再发数据。所以 SSE 在能力匹配的前提下更简单、更易过网关，是流式问答的主流选择。类比前端：SSE 像一个响应体永远不结束的 `fetch`，WebSocket 则像另开了一条双向电话线路。

**2. 为什么不用 EventSource？fetch 流式方案如何带 POST body 和鉴权头？**

浏览器原生 `EventSource` 只支持 GET 请求，且不能自定义请求头——无法在 `headers` 里放 `Authorization: Bearer <token>`，而我们的接口需要 POST JSON 并带 JWT。因此用 `fetch`（天然支持任意 method 和 headers）拿到 `res.body` 这个 `ReadableStream`，用 `getReader()` 分块读取并自己解析 SSE 文本帧。生产环境也可以用 `@microsoft/fetch-event-source`，但建议先手写一遍理解分帧。核心代码：

```ts
const res = await fetch("/api/v1/chat/stream", {
  method: "POST",
  headers: { "Content-Type": "application/json", Authorization: `Bearer ${token}` },
  body: JSON.stringify(payload),
  signal, // AbortController 的 signal，支持中断
});
const reader = res.body!.getReader();
```

**3. 手写说明 SSE 如何分帧；如果一次 `read()` 拿到 1.5 个事件，你的代码怎么处理？**

SSE 响应的 `Content-Type` 是 `text/event-stream`，每个事件由若干文本行组成：可选的 `event: 类型`、必有 `data: JSON`，事件之间用**一个空行（`\n\n`）分隔**。TCP 的 chunk 边界和事件边界毫无关系：一次 `read()` 可能拿到半个事件、一个半事件或三个事件。正确做法是维护一个 buffer，每次把新解码的文本追加进去，按 `\n\n` 切分，**最后一段必然可能是半包，用 `pop()` 取出来留在 buffer 里等下一块拼接**，只处理前面的完整事件：

```ts
let buffer = "";
const { done, value } = await reader.read();
buffer += decoder.decode(value, { stream: true });
const chunks = buffer.split("\n\n");
buffer = chunks.pop() ?? "";        // 残片（0.5 个事件）留到下次
for (const raw of chunks) parseSSE(raw); // 完整事件才解析
```

不这么做的典型症状是 `JSON.parse` 随机报错、丢字。

**4. 一条流式消息需要哪些状态？为什么单个 loading 布尔不够？**

至少需要一个状态机：`idle → streaming → done`，从 streaming 还可分支到 `error`（服务端出错，可重试）和 `aborted`（用户主动点停止）。单个 `isLoading` 布尔无法区分"出错了"和"用户主动停了"（两者都不是 loading，但 UI 和后续动作完全不同：错误要显示重试，中断要保留已生成的半截内容），也无法表达多条消息各自独立的状态——第二条消息发送时第一条可能已 done。布尔还会丢掉增量内容本身：streaming 期间消息文本在不断追加，需要状态 + 增量文本一起管理。类比 React：这就像不要用一个 `isSubmitting` 同时表达表单的提交中/成功/失败，失败原因和可恢复性是不同的状态。

**5. 用户点"停止"后，前端和后端各自要做什么，才能真正停止计费？**

前端：点击时调用本次请求专属 `AbortController` 的 `abort()`，`fetch` 会以 `AbortError` 结束读取，消息状态置为 `aborted`——但这**只停了浏览器侧的读取**，HTTP 连接断开不等于模型停止生成。后端：在流式循环里持续检查 `await request.is_disconnected()`，一旦发现客户端断连，立刻取消对上游模型的调用（关闭上游 HTTP 流或取消 asyncio 任务）然后退出生成器；只有后端真的关闭了上游 LLM 连接，模型才不再产生 token，才真正停止计费。否则用户已经走了，服务器还在替他向模型付费。练习里建议对比"停止/不停止"两次的 token 消耗来验证后端这步真的生效。

```ts
const controller = new AbortController();
// fetch(..., { signal: controller.signal })
const stop = () => controller.abort();
```

**6. 流式开始后上游模型超时，为什么客户端收不到 500？正确的错误传递方式是什么？**

HTTP 的状态码属于响应头，而后端 `yield` 第一个事件时状态码 `200` 和响应头**已经提交并发送**，HTTP 协议不允许中途把 200 改成 500，此时再抛 `HTTPException(500)` 客户端看到的仍是 200。正确方式是把流式过程中的错误定义成协议内的一个事件类型，在同一个流里推送 `event: error`，payload 带错误码和可读信息（如 `{"code":"UPSTREAM_TIMEOUT","message":"模型服务暂时不可用"}`），前端在 `onEvent` 里收到后把该消息状态置为 `error` 并提供重试。换句话说：建连阶段的失败用 HTTP 状态码（`res.ok` 检查），流建立之后的失败一律走事件内 error 负载。

**7. 渲染 AI 的 Markdown 有哪些 XSS 风险？react-markdown 应避免哪个配置？**

模型输出是**不可信数据**：用户可能通过提示注入诱导模型输出 `<img src=x onerror=...>`、恶意 `<a href="javascript:...">` 等内容，一旦当 HTML 渲染就变成存储型 XSS（内容还会被存库、发给其他用户）。用 `react-markdown` + `remark-gfm` 时，**不要启用 `rehype-raw`**（它会把 Markdown 里的原始 HTML 渲染成真实 DOM），也不要用 `dangerouslySetInnerHTML`；react-markdown 默认不渲染 raw HTML，保持默认即可。代码高亮应配 `rehype-highlight` 或 shiki 这类只处理代码语法、不执行 HTML 的方案。另外链接统一加 `rel="nofollow noopener noreferrer"`，外链跳转最好二次确认。还要手测代码围栏生成到一半（未闭合的 ``` ）时的流式样式。

**8. 文档上传为什么应立即返回 processing？ready/failed 状态前端怎么获得？**

文档上传后要做切片、embedding、入库，是耗时的慢任务；如果让 HTTP 请求挂到索引完成才返回，会遭遇请求超时、进度不可见、用户体验差等问题。正确模式是 `POST /documents`（multipart）收到文件后**立即返回 `202 Accepted` + `status: "processing"`**，把处理异步进行下去。前端获得终态有三种方式：轮询 `GET /documents/{id}` 直到状态从 processing 变为 `ready` 或 `failed`；或复用一条通知用 SSE 通道推送状态变更；或后端处理完回调通知。ready 之后文档才可被问答检索，failed 则展示失败原因和"重新处理"按钮。列表状态适合用 TanStack Query 管理（queryKey 失效/乐观更新），但不要把流式对话状态塞进同一套缓存。

**9. 确认卡片与后端 interrupt/Command(resume) 如何对应？为什么要在同一对话流复用 thread_id？**

后端图执行到危险操作节点时调用周 9 的 `interrupt(...)`，被 SSE 层翻译成 `event: interrupt` 事件推给前端（payload 带动作标题和 `thread_id`）；前端不是弹 `window.confirm`，而是在对话流内插入一张确认卡片展示动作与风险。用户点"确认"就 `POST /agent/resume { thread_id, decision: "approved" }`，点"取消"传 `rejected`，对应后端用 `Command(resume=...)` 让图从暂停点继续；resume 之后在**同一会话**继续接收 token/tool/done 事件。必须原样带回原来的 `thread_id`，因为 LangGraph 的 checkpoint 是按 thread 索引的——换了新 thread_id，图找不到暂停点，就无法从 interrupt 处恢复，等于重开一局。

**10. "不是逐字输出、等很久一次性出现"最可能是哪一层的问题？怎么修？**

最可能是**中间代理层的缓冲**，而不是模型或前端代码：Nginx/网关默认可能 `proxy_buffering on`，把 SSE 响应攒到结束（或攒满缓冲区）才一次性转发给浏览器，用户就看到"憋半天 → 一次性全出"。排查顺序应先怀疑代理：本地 Vite 开发用 `server.proxy` 转 `/api` 到 8000 并确认 SSE 不缓冲；生产 Nginx 对该路由设置 `proxy_buffering off`、拉长 `proxy_read_timeout`，后端响应头加 `X-Accel-Buffering: no`（FastAPI 的 StreamingResponse 已示范）和 `Cache-Control: no-cache`。同时确认后端框架侧有真正逐块 `yield`/flush，而不是自己先拼完整字符串再返回。经验法则：联调时发现不逐字，先查链路里谁在缓冲，再怪模型。
