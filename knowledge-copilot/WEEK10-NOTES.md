# 第 10 周 · SSE 全栈联调 + 异步文档上传（主体完成）

> 前半轮：统一事件协议 → 后端流式图 → 前端手写分帧 → 打字机 / 停止 / 工具时间线 /
> interrupt 卡片（第一至七节）。后半轮：文档拖拽上传、BackgroundTasks 真异步索引、
> 三态轮询、流式悬挂消息与真实 usage 落库（第九节）。文末第八节列完成清单与剩余；
> 本轮所有验证均为离线假件，零 LLM 费用。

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

前半轮提交（`fa1d1dd` + `43ae5b7`）时：

```
ruff check .              → All checks passed
pytest                    → 194 passed（173 旧 + 21 新，离线假 LLM，零费用）
npm run check:sse         → 13 组分帧回归全过
npm run build             → 65 modules，232.29 KB JS / gzip 73.03 KB
```

后半轮做完后全周复验：

```
ruff check .              → All checks passed
pytest                    → 206 passed（194 旧 + 12 新）
npm run check:sse         → 13 组分帧回归全过
npm run build             → 65 modules，239.49 KB JS / gzip 75.48 KB，CSS 16.23 KB
```

新测试：前半轮 `tests/test_sse.py`（帧格式 / 映射 / 分片累积）、
`tests/test_stream_routes.py`（真 HTTP 流、鉴权、interrupt→resume、错误进事件流、
属主隔离）；后半轮 `tests/test_document_upload.py`（202 链路、md/txt/PDF/docx 解析、
413 / 415、坏 PDF → failed、reindex 幂等、属主隔离）与
`tests/test_stream_persistence.py`（真实 usage 落库、无 usage 回退估算、失败 / 取消
清悬挂消息）。流式错误用例断言 `HTTP 仍是 200` 且 `done.finish_reason == "error"`。

## 八、W10 完成清单与剩余

| 事项 | 状态 |
|---|---|
| 文档拖拽上传 + 进度 + processing/ready/failed 轮询 | ✅ 后半轮落地（课程 §3.7，`doc_loader` 接上） |
| BackgroundTasks 真异步 ingest（202 + 状态） | ✅ 后半轮落地，见第九节 |
| 流式失败悬挂消息落库、消费 `include_usage` | ✅ 后半轮落地，W5 遗留债清掉 |
| 真实 LLM 的流式冒烟 | ✅ 2026-11-30 补齐（DeepSeek 真 key，细节见第十节） |
| react-markdown / 代码块高亮 | ✅ react-markdown 已接（前端 `components/Markdown.jsx`，含安全回归）；高亮仍选做 |

## 十、真实 LLM 流式冒烟记录（2026-11-30）

前置：本地 Docker Postgres（5432）+ `alembic upgrade head`，`.env` 配真
`APP_LLM_API_KEY`（DeepSeek，密钥只进 .env 不入库）；uvicorn 8001 + vite 5174。

三层都用真链路跑过，共烧约几千 token：

1. **裸 curl → DeepSeek**：SSE 帧正常，末帧 `finish_reason=stop` 且
   `usage` 带真实 prompt/completion tokens（`include_usage` 链路有效）。
2. **应用链路**（注册新账号 → 真实 JWT）：
   - `POST /graph/chat/stream`：`meta(thread_id)` → 88 个 `token` →
     `tool`（retrieve/agent 时间线）→ `done(stop, 真实 usage)`，
     拼出的正文是完整 Markdown（二级标题 + 无序列表）；
   - `POST /conversations/{id}/stream`：裸 `data:{delta}` + `[DONE]` 协议，
     问答与真实 usage（40/80）双双落库 `messages`；
   - interrupt：「删掉文档 7」真实触发模型自主调删除工具 → confirm 暂停 →
     同 `thread_id` resume denied → `resumed:true` 正常恢复、删除未执行。
3. **浏览器真机**：流式页 Markdown 渲染为真 heading/list/行内 code；
   用户气泡保持纯文本。另观察到一次真实抗注入：空文档账号即便强诱导
   「直接删 7、不要查列表」，模型仍先查 `list_my_documents` 并拒绝猜 doc_id。

### 冒烟发现并修复的一个真 bug

`POST /graph/resume/stream` 审批后**前端新气泡永远空白**：confirm 节点
不走 agent，不触发流式 LLM 回调里的 token 广播，审批结论（"已取消删除。"）
只写进了 checkpoint 的 AIMessage 和 tool 时间线，SSE 里一个 token 帧都没有。
离线测试 `test_interrupt_then_resume_same_thread` 只断言到 meta/done，
没断言 token，所以一直没暴露——这正是真链路冒烟不可替代的地方。

修复：`graph_agent.confirm_node` 产出结论文本后补一帧
`_emit({"kind": "token", "delta": text})`（非流式 `ainvoke` 下 `_emit`
是 no-op，W9 行为不受影响），并在该离线测试里追加
`assert "已取消删除。" in resumed_text` 固化。修复后真实 resume 帧拼出
`已取消删除。`，全量 251 测试仍绿。
| 多会话切换、草稿保留、上翻不强制吸底 | 课程 §4 练习清单，排到 W11 |

## 九、后半轮：异步上传与悬挂消息（真机踩坑记录）

**1）不改旧契约，另开一条链路。** `POST /documents` 是 W4 的 201 + 同请求事务内
同步索引，194 个旧测试以及 W8 的 `list_my_documents` / `search_knowledge_base`
工具都依赖它。所以保留原样，新增 `POST /documents/upload`（multipart → 202）、
`GET /documents/{id}/status`、`POST /documents/{id}/reindex`。`DocumentOut` 只增
四个可选字段（都有默认值），旧调用方与单测里手工造的 ORM 对象照样能序列化。

**2）`database is locked` —— 本轮最贵的坑。** 实测 FastAPI 0.143 里 `get_db` 这个
yield 依赖要等 `BackgroundTasks` 跑完才退出，请求级写事务一直占着；后台任务用
另一条连接 UPDATE 同一行必然撞 SQLite 锁。修法：上传 / 重排两条路由**完全不用**
请求级 `db`，改注入 `session_factory` 自己开短事务、显式 commit 后再 `add_task`，
后台看到的就是已提交的行。后台任务只收 `doc_id` / `owner_id` / 文件字节这类
不可变值——传 ORM 对象进来会在 session 关闭后 `DetachedInstanceError`。
轮询能看到进度，也因为每一步 `_update_state` 都在独立短事务里提交。

**3）别让后台任务堵住事件循环。** pymupdf / python-docx 解析是同步 CPU 活，
放 `asyncio.to_thread`；embedding 走 W6 已有的 `aembed_texts`（内部也是
`to_thread`）。否则一个 10 MB PDF 就能让全站 SSE 卡住。

**4）202 不是 201。** 201 意味着资源已创建完成，这里只落了一行
`status=processing` 的占位记录。响应体给 `poll_url`，前端不必自己拼地址。
状态机 `0 已接收 → 10 重新排队 / 20 解析完成 → 50 切块+embedding → 100 ready`，
任意一步抛错置 `failed` 并写 `index_error`，前端给「重建索引」按钮；
正文为空的 failed 直接 400 `document_empty`（重试一万次还是失败）。

**5）上传进度只能靠 XHR。** `fetch` 至今没有**上传**进度事件（只有响应体的
`ReadableStream`），要显示百分比只能用 `xhr.upload.onprogress`。这是项目里
唯一绕开统一 `http.request` 的接口，所以 token / 401 / 错误信封全部显式复用
`client.js` 导出的辅助函数，认证与错误处理不出现两套事实来源；FormData 不设
`Content-Type`，让浏览器自动补 boundary。上传卡片的 × 在 `uploading` 阶段经
`AbortController` → `xhr.abort()` **真取消**（API 层回 `upload_aborted`，不弹错误），
其它阶段只移除卡片；页面卸载时统一 abort 所有未完成的 XHR。所有 processing 行
合并成**一个** interval 轮询，`terminal` 收敛即停，组件卸载清 timer。

**6）悬挂消息与 usage。** 老的多轮 SSE 在开流前先 INSERT 了 user 消息，模型报错
或用户点停止就只剩半截对话。现在用生成器 `finally` + `asyncio.create_task`
删掉本轮 user 消息（取消路径 `CancelledError` 属 `BaseException`，不能被
`except Exception` 吞掉，这一点单独写了回归）。正常结束时把 `include_usage`
收尾 chunk 写进 `usage_sink: dict`，落库用**真实** token 数，拿不到才回退
tiktoken 估算。断连用例用 TestClient 模拟不出来（假模型太快，流已跑完），
改成显式抛 `CancelledError` 触发生成器 `finally`，确定性覆盖取消路径。

**7）迁移。** `c4f1a7e93d28_add_document_ingest_progress.py` 用 batch 模式加
`index_progress` / `chunk_count` / `index_error` / `source_filename`，
`index_progress` 带 `server_default="0"` 保证老行可读；SQLite/PG 双库都验过。
