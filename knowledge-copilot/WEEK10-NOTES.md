# 第 10 周 · SSE 全栈联调（进行中）

> 本周先做 **SSE 全栈联调** 这一半：统一事件协议 → 后端流式图 → 前端手写分帧 →
> 打字机 / 停止 / 工具时间线 / interrupt 卡片。文档拖拽上传、BackgroundTasks 真异步、
> Markdown 富文本渲染留到后半轮，见文末「还没做」。

## 一、事件契约（前后端唯一事实来源）

后端 `app/services/sse.py` ↔ 前端 `src/api/sseProtocol.js` / `src/api/stream.js`。
一帧长这样，**末尾两个换行**是分隔符：

```
event: token
data: {"delta":"根据"}

```

| 事件 | payload | 谁产出 | 前端怎么用 |
|---|---|---|---|
| `meta` | `{thread_id, model, resumed}` | 路由第一帧 | 先建消息、记住 thread_id（坑 9） |
| `token` | `{delta}` | agent 节点流式模型 | 函数式 setState 逐字追加 |
| `sources` | `{sources:[{index,doc_title,section,snippet}]}` | retrieve 节点 | 引用角标 |
| `tool` | `{node,status,iteration,tool?,detail?}` | 各节点 `_emit` + updates | 过程时间线 |
| `interrupt` | `{type,title,action,thread_id}` | updates 的 `__interrupt__` | 确认卡片 |
| `error` | `{code,message}` | 节点异常 / 路由兜底 | 消息标 error + 重试 |
| `done` | `{finish_reason,usage,iterations,steps}` | 流结束 | 收敛状态 |

约定：
- `data` 恒为**单行 JSON**（`json.dumps` 把换行转义成 `\n`），前端不必处理多行 data；
  但解析器仍按 SSE 规范支持多行，见 `parseSseFrame`。
- `ensure_ascii=False`：中文不转 `\uXXXX`，省 6 倍字节，打字机也不会看到乱码转义。
- 不写 `id:` / `retry:` —— 我们不用 EventSource 的自动重连，断了就让用户点重试。
- `finish_reason ∈ stop / interrupted / error`。`error` 时前端才给「重试」按钮。

## 二、真机记录一：半包 / 粘包

TCP 的 chunk 边界和事件边界毫无关系。一次 `reader.read()` 可能只拿到 `event: tok`，
也可能一次拿到 3 个事件。直接对每个 chunk `JSON.parse` 会随机炸、丢字，而且只在
网络慢时复现，最难查。

做法（`src/api/sseProtocol.js` 的 `splitSseBuffer`）：按 `\n\n` 切分，
`chunks.pop()` 的残片**留在 buffer** 等下一块拼上。另外两个细节：

1. `decoder.decode(value, { stream: true })`：多字节 UTF-8 汉字可能被拆在两个 chunk
   里，不用流式解码会把半个汉字解成替换符，表现为偶发乱码。
2. 先把 `\r\n` 归一化成 `\n`：某些代理会改行尾，不归一化分帧会整体失效。

固化成 `npm run check:sse`（`scripts/check-sse-protocol.mjs`），零依赖直接 import
生产代码，把同一条流按 1/2/3/5/7/11/13/29/64/127/999 字节切块重放，断言事件序列
与文本完全一致，另测半包补齐、CRLF、心跳行、多行 data、坏帧不抛错。**13 组全过**。

> 把纯函数拆到 `sseProtocol.js` 的原因：`sse.js` 顶层要读 `import.meta.env`，
> Node 直接 import 会炸。协议层不依赖 Vite 环境，才能脱离浏览器批量回归。

## 三、真机记录二：断连取消（停止生成）

只 `abort()` 浏览器读取是不够的——后端可能仍在把整段答案生成完，钱照花。

链路：`AbortController.abort()` → 关闭 HTTP 连接 → Starlette 写下一帧失败并取消
StreamingResponse 生成器 → `CancelledError` 沿 `graph.astream` → `stream_with_tools`
→ `AsyncOpenAI` 的 `async for` 冒泡 → SDK 关闭底层模型流。
路由里额外在每帧前 `await request.is_disconnected()` 提前退出并留一条日志。

**关键：agent 节点里绝不捕获 `CancelledError`**。我们只 `except Exception` 兜底业务
异常，`CancelledError` 在 Python 3.12 继承自 `BaseException`，会正常冒泡触发取消。
如果图省事写成 `except BaseException`，用户点了停止，服务器还在烧 token。

前端状态机 `idle → streaming → done / error / aborted`：`AbortError` 单独标 `aborted`，
不混进 `error`（后者才显示重试）。

## 四、真机记录三：代理缓冲

响应头三件套，缺一个就可能出现「憋半天一次性出全部」，看起来像打字机坏了：

```
Cache-Control: no-cache
Connection: keep-alive
X-Accel-Buffering: no     # 给 Nginx 看，关 proxy_buffering
```

Vite 开发代理默认不缓冲；生产经过网关时默认可能攒到结束才吐（课程 §3.9）。
联调时若不是逐字出现，**先怀疑代理，而不是模型**。

## 五、LangGraph 1.2 实测差异（写下来免得以后照抄旧教程）

1. 课程示例的 `stream_mode=["updates","messages"]` 中，`messages` 只有在节点内用
   LangChain 的 `ChatModel` 流式调用时才吐 token。W9 用的是**裸 AsyncOpenAI**，
   所以走了另一条路：`get_stream_writer()` + `stream_mode=["updates","custom"]`，
   节点里 `_emit({"kind":"token","delta":...})` 自己广播。好处是不用把工具改写成
   `@tool`、不用引入 LangChain 模型抽象，W8/W9 的安全边界原样保留。
2. `ainvoke`（W9 非流式接口）下 `get_stream_writer()` 返回 no-op writer，调用不报错。
   所以「只增不改」成立：173 个旧测试一行没动。`_emit` 仍包了 `except RuntimeError`
   兜底不同小版本行为。
3. astream 遇 `interrupt` 时格式是
   `updates: {"__interrupt__": (Interrupt(value=...),)}` —— **tuple、值在 `.value`**，
   不是旧教程写的 list / `[0]["value"]`。`sse.interrupt_payload` 按这个形状解析。
4. **resume 会重放已跑过的节点**：实测 `confirm` 的 `running` 事件在恢复时又来了一次。
   这是 checkpoint 重放语义（写操作必须在 interrupt 之后、且幂等，W9 已按此设计）。
   前端时间线按 `(node, iteration, status, tool)` 去重，否则会重复显示。
5. 流式 `tool_calls` 的 `arguments` 是**逐片到达**的 JSON 字符串，必须按 `index` 累积。
   多工具并行时同一 index 的片段会交错，按到达顺序 append 会把两个函数的参数拼成
   一团。`tool_stream.py` 用 `dict[index, Fragment]` 归并，两处单测专门钉住。
   收尾加 `stream_options={"include_usage": True}`，usage chunk 的 `choices` 是空列表。

## 六、安全与分层

- **流式开始后不能改状态码**：200 + `text/event-stream` 已发出，再抛 HTTPException
  客户端只会看到一个突然断开的流。所有流中异常转 `event: error`（课程坑 4）。
  发生在响应头之前的 401 / 422 / 400（`no_pending_interrupt`）仍走正常 HTTP 错误体。
- **模型输出不可信**：前端一律用 `{text}` 文本节点渲染，React 默认转义 HTML；
  不用 `dangerouslySetInnerHTML`，也不开 `rehype-raw`。模型被提示注入后吐
  `<img src=x onerror=...>` 就是存储型 XSS（课程坑 7）。
- **身份仍只来自 JWT**：`thread_id` 统一经 `_thread_key` 加 `u{user_id}:` 前缀，
  模型参数里没有 `user_id`；测试覆盖「用户 B 拿 A 的 thread 去 resume」→ 400。
- 分层：`sse.py` 只管帧格式、`graph_agent.py` 管图与事件产出、
  `tool_stream.py` 管模型流、`routes/stream.py` 只做 HTTP；前端 `sseProtocol.js`
  （纯解析）/ `sse.js`（IO）/ `stream.js`（业务接口）/ `StreamPage.jsx`（UI）对称。

## 七、验证

```
ruff check .              → All checks passed
pytest                    → 194 passed（173 旧 + 21 新，离线假 LLM，零费用）
npm run check:sse         → 13 组分帧回归全过
npm run build             → 65 modules，232.29 KB JS / gzip 73.03 KB
```

新测试：`tests/test_sse.py`（帧格式 / 映射 / 分片累积）、
`tests/test_stream_routes.py`（真 HTTP 流、鉴权、interrupt→resume、错误进事件流、
属主隔离）。流式错误用例断言 `HTTP 仍是 200` 且 `done.finish_reason == "error"`。

## 八、还没做（W10 后半轮 / 已登记）

| 事项 | 说明 |
|---|---|
| 文档拖拽上传 + 进度 + processing/ready/failed 轮询 | 课程 §3.7、`doc_loader` 已就绪 |
| BackgroundTasks 真异步 ingest（202 + 状态） | 现在仍是同步索引，大文档会一直 processing |
| react-markdown / 代码块高亮 | 项目「零 UI 库」约定下先做安全文本渲染，富文本渲染作为选做 |
| 真实 LLM 的流式冒烟 | 需要真实 key + 用户在场；本次全部离线假件，零费用 |
| 多会话切换、草稿保留、上翻不强制吸底 | 课程 §4 练习清单 |
| 流式失败悬挂消息落库、消费 `include_usage` | W5 遗留债，与前端联调同批改 |
