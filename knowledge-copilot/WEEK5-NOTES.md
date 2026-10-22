# 第 5 周笔记：第一次调用大模型（OpenAI 兼容协议 × DeepSeek）

> 主线：先裸调理解原理，不上 LangGraph（那是第 9 周）。所有模型调用集中在
> `app/services/llm.py`，路由只依赖一个 `LLMClient` Protocol，测试用 `FakeLLMClient` 替换。

## 本周交付

- `POST /api/v1/chat`：单轮对话（登录保护）。
- `POST /conversations`、`GET /conversations`、`GET /conversations/{id}/messages`、
  `POST /conversations/{id}/messages`：带属主隔离的多轮，历史全量拼接。
- `POST /api/v1/chat/stream` 与 `POST /conversations/{id}/stream`：SSE 流式。
- `POST /api/v1/chat/tags`：结构化输出（`DocumentTags`：summary/tags/category）。
- 新表 `conversations`、`messages`，Alembic 迁移 `fa35dda979c0`（已在 Postgres 验过
  downgrade -1 → upgrade head 闭环）。
- `scripts/llm_experiments.py`：真实 key 实验（首调/usage/算钱、错误分类、temperature、token 对照）。

## 核心概念（自测题口径）

1. **messages 三角色**：`system`（定人设/边界，全程不变）、`user`（用户输入）、
   `assistant`（模型历史回答）。多轮 = 把历史按角色顺序全量塞回去，模型本身**无状态**。
   验证：同一对话先说「我叫张三」再问「我叫什么」能答对；新开一对话就答不出——
   记忆来自我们存的历史，不是模型。
2. **无状态 + 我们存历史**：每次调用都是独立请求，服务端不记会话。上下文窗口 =
   输入 + 输出的总 token 上限。本周全量拼历史；窗口/成本吃紧时，周 11 再做
   「最近 N 轮 + 更早历史摘要」。
3. **必看 `choices[0].finish_reason`**：`stop` 正常；`length` 被 `max_tokens` 截断
   （不是模型抽风）；`tool_calls` 要调工具（第 8 周）。
4. **usage 是记账依据**：`prompt_tokens` / `completion_tokens` 分开计，**输出更贵**。
   我们把两者存进 `messages` 表，为周 11 成本看板铺路。
5. **token 估算**：tiktoken `cl100k_base` 与 DeepSeek 分词器有偏差，仅用于本地预估，
   **计费永远以 API 返回的 usage 为准**；中文按 token 计费比按字数直觉更密。
6. **temperature**：0~0.2 稳定（抽取/分类/RAG），0.7+ 发散（创作）。
   **temperature=0 也不保证逐字相同**（采样/批处理仍有随机源）；要强一致用结构化输出 + 校验。

## 本周踩到的坑

### 坑 1：AsyncOpenAI 构造期就校验 key，空 key 直接变裸 500
`AsyncOpenAI(api_key="")` 在**对象构造时**就抛 `OpenAIError: Missing credentials`，
而构造发生在 FastAPI 依赖注入阶段（`get_llm_client()` 首次调用），请求还没发出去，
所以走不到任何错误映射，最终是 500。
**解法**：`api_key=settings.llm_api_key or "missing-api-key"`，让客户端能构造；
真请求时 DeepSeek 返回 401，再由 `_map_openai_error` 翻成 `llm_unauthorized(401)`。
已实测：无 key 调 `/chat` 返回统一信封 401。

### 坑 2：流式接口在「头已 200」之后不能再改状态码
`StreamingResponse` 的响应行/头是在第一个 chunk 时一次性发出的。模型若在生成中途报错，
此时已经无法 `return 500`。**唯一通道是事件流**：下发
`event: error\ndata: {"code":...}\n\n`。非流式的错误才走正常 HTTP 状态码。
另外，流式生成器内要 `try/except` 兜住所有异常（含非 AppError），否则连接异常中断、
客户端只看到断掉的流。

### 坑 3：流式 + 每请求事务 = SQLite 写锁死锁（database is locked）
最初在请求级共享会话里先 `INSERT` 用户消息（`get_db` 的 `session.begin()` 会把事务
一直开到请求结束），然后开 SSE 流，流结束后再用另一个短事务 `INSERT` 助手消息。
SQLite 同一时刻只允许一个写事务，前一个写事务还挂着，第二个提交就报
`database is locked`（开 WAL 也没用，因为不是读写并发而是两个写事务）。
**解法**：流式路由不用共享 `db`，改为「独立短事务」做属主校验 + 存用户消息并**立即提交**，
提交后再开流；流正常结束后再开第二个独立短事务落库助手回答。这样写事务都很短、互不重叠。
生产用 Postgres（MVCC）本就宽松，但短事务模式两边都更干净。

### 坑 4：结构化输出有两条调用路径，错误映射要两边都加
`structured()` 先走 `beta.chat.completions.parse(response_format=Pydantic模型)`，
端点不支持 json_schema 时（`BadRequestError`）退化到 JSON mode + 本地
`model_validate_json`，校验失败把错误回灌重试一次，再失败抛 422。
第一版只在兜底路径之外漏了异常翻译：`beta.parse` 直接抛 `AuthenticationError`，
在 `/chat/tags` 上逃逸成 500。
**解法**：两条上游调用都包 `try/except → _map_openai_error`，
唯独「端点不支持结构化」的 `BadRequestError` 故意吞掉用于降级。已补回归测试
（`test_structured_maps_auth_error_not_500`、`test_structured_returns_parsed_on_success`）。

### 坑 5：重试边界——只重试「重试可能变好」的错误
- 可重试：429 限流、5xx、超时、连接错误。指数退避 + 随机抖动（防重试风暴），
  最多 3 次（首 + 2 重试）。
- **绝不重试**：400 参数/超窗错误、401 key 错误——重试不会变好，只会放大故障/烧钱。
- 流式**不做自动重试**：已经吐给用户部分 token，重试会产生重复/错乱内容，
  错误直接进事件流交给前端。

### 坑 6：测试里假 LLM 的「记忆」不能匹配到当前问句本身
FakeLLM 用「消息里含『我叫』」回推名字，结果当前这句「我叫什么？」也含「我叫」，
会把自己解析成名字。判断时要排除含「什么/啥」的问句本身，只认真正的自我介绍句。
这也是「多轮记忆来自历史」的一个微型镜像：取名字必须往**更早**的 user 消息找。

### 坑 7：测流式要把多个 delta 帧拼回，不能断言整句在某一帧
流式回答被切成多个 `data: {"delta": ...}` 帧，任何单帧都不是完整句子。
测试应解析所有 data 帧、拼回 delta 再断言原文，并校验帧数 ≥ 2、末尾 `[DONE]`。

### 坑 8：JSON mode 只保证「合法 JSON」，不保证符合你的 schema（真实联调踩出）
前端联调时 `.env` 已配真实 DeepSeek key（`deepseek-chat` 实际路由到 `deepseek-flash`），
发现 `/chat/tags` 对英文术语密集的文本稳定 422。逐层定位：
1. `beta.parse` 的 json_schema 端点直接 400（`This response_format type is unavailable now`），
   按设计吞掉降级 JSON mode——降级路径本身正常。
2. 但降级 prompt 只口头说「按指定 schema」，**没把 schema 内容给模型**；JSON mode 端点
   只强制输出是合法 JSON，不懂字段约束。
3. 模型稳定产出 33 字摘要（schema 上限 30），而兜底重试固定 `temperature=0`，
   三次返回**逐字相同**——确定性温度下「把校验错误回灌重试」永远产生同一个错误答案。

**解法**：①把 `schema.model_json_schema()` 序列化进 prompt，并显式提醒
「maxLength 是硬字符数，英文字母/标点也占字符，必要时舍弃英文专名用中文概括」；
②重试第二次把 temperature 提到 0.6，让模型有机会换一个更短的说法。
修复后两类真实文本均一次通过。**教训：schema 约束必须显式传达给模型；
确定性温度下的重试不是重试，是复读。**

## 错误码映射表（`_map_openai_error`）

| OpenAI SDK 异常 | 状态码 | error code | 可重试 |
|---|---|---|---|
| AuthenticationError | 401 | llm_unauthorized | 否 |
| RateLimitError | 429 | llm_rate_limited | 是 |
| BadRequestError（含超窗） | 400 | llm_bad_request | 否 |
| APITimeoutError / APIConnectionError | 504 | llm_unavailable | 是 |
| InternalServerError | 502 | llm_upstream_error | 是 |
| 其他 | 500 | llm_error | — |
| 模型多次输出不符 schema | 422 | llm_invalid_output | — |

## 安全

- **API key 只在服务端**（`.env` → settings，不进响应、不进前端、不进日志）。
- 多轮会话复用第 4 周属主隔离：所有查询都带 `user_id`，命中别人的会话统一返
  `404 conversation_not_found`（不返 403，避免泄露资源是否存在）。已实测 A 建会话、
  B 读历史 → 404 统一信封；匿名 → 401。

## 真实 API 联调（已完成）+ 实验脚本

`.env` 已配真实 key（base `https://api.deepseek.com/v1`，配置模型 `deepseek-chat`，
实际响应 `model=deepseek-flash`）。curl + 浏览器端到端冒烟全部通过：
单轮 /chat 真实返回并带 usage；多轮「我叫张三」→「我叫什么」答「你叫张三」；
/chat/tags 修复后稳定返回合法 DocumentTags；匿名 401。

`scripts/llm_experiments.py` 可随时跑定量实验（现在 key 已就绪）：

```bash
export UV_CACHE_DIR="$PWD/.uv-cache"   # 缓存权限坑，沿用第 4 周
PYTHONPATH=. uv run python scripts/llm_experiments.py all
```

- `first`：打印完整返回/usage，对照 DeepSeek 价目表算单次成本
  （脚本顶部 `PRICE_INPUT_PER_1K / PRICE_OUTPUT_PER_1K` 是占位价，按官方最新价改）。
- `errors`：错 key 401、短超时（无 key 已验证）、超长输入超窗 400（需 key）。
- `temperature`：temperature=0 vs 1 各 5 次，数去重后不同回答数。
- `tokens`：tiktoken 估算 vs 真实 usage（中英文各一段）。

## 前端同步（knowledge-copilot-web 已跟进到 W5）

- `src/api/types.ts` 加 ChatIn/ChatOut、Conversation、Message、DocumentTags 等镜像；
  新建 `src/api/chat.ts`（非流式四组接口）。
- `src/features/llm-chat/`：`ChatPage`（单轮 + token 对照）、`ConversationsPage`
  （会话列表 + 气泡消息流）、`TagsPage`（结构化结果展示）。
- 路由、侧栏导航、Dashboard 接口清单与 12 周路线全部更新到 W5；SSE 仍按约定留到 W10。
- 质量门：`tsc --noEmit` + `vite build` 通过；Playwright 端到端冒烟
  （注册→单轮→多轮记忆→结构化→导航）通过，控制台无 JS 错误。

## 测试

49 passed（第 4 周 25 + 本周 chat 15 + llm 服务 9），ruff 全过。
测试全部用 FakeLLMClient / 最小假 SDK，不打真实网络。
