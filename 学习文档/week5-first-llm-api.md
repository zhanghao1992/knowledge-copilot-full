# 第 5 周 · 第一个 LLM 接口（裸 OpenAI SDK + DeepSeek）

> 从本周起进入真正的新领域。原则：**先裸调 API 理解原理，第 9 周才上 LangGraph**。直接上框架会让你变成"调包侠"，一出问题看不懂 HTTP 层。
> 你在第 1 周已经建立了异步直觉，本周立刻用上——LLM 响应是慢 IO，必须用异步客户端。
> 交付物：受登录保护的 `/chat`（单轮）、带历史的多轮对话（历史存 Postgres）、流式接口（先打通，前端周 10 接）、一个返回结构化 JSON 的接口。

---

## 1. 本周目标

- [ ] 搞懂"大语言模型（LLM）"在接口层面是什么：一个输入文本、输出文本的 HTTP 服务
- [ ] 注册/配置 DeepSeek，用 OpenAI SDK 发出第一条请求并读懂返回
- [ ] 吃透 messages 结构（system/user/assistant）、关键参数（temperature/max_tokens）
- [ ] 理解 **token**：怎么计数、如何影响费用和延迟、上下文窗口是什么
- [ ] 理解"模型无状态"：多轮记忆要你自己存库再拼回去
- [ ] 对话与消息落库（Conversation 1—N Message），实现多轮
- [ ] 流式 `stream=True`：SSE 逐 token 返回（周 10 前端消费）
- [ ] **结构化输出**：用 Pydantic 约束模型返回可被程序消费的类型化数据
- [ ] 超时、重试、错误分类、成本记录（为周 11 的可观测埋点）

---

## 2. 概念对照（前端视角）

| 你熟悉的 | LLM 接口对应 |
|---|---|
| 调一个第三方 REST API（慢、要 key、有限流） | 调模型 API 完全一样，只是返回的是"生成的文本" |
| 一个纯函数 `f(输入) → 输出` | 模型调用近似纯函数：同样输入倾向产出相近（非确定）输出，它**不记得**你 |
| Redux/服务端存的会话状态 | 模型本身不存历史；"记忆"是你每次把历史重新发过去 |
| 输入有最大长度（表单/请求体限制） | **上下文窗口**：输入+输出的 token 总数有上限 |
| 按调用次数计费的云 API | token 越多越贵、越慢；输出 token 比输入更贵 |
| 打字机效果 / ReadableStream | 模型流式就是一块一块吐 token，用 SSE 推给前端 |
| Zod 校验外部数据形状 | 用 Pydantic 约束/校验模型输出，才能当数据用 |
| 不确定的网络请求（会超时/429/5xx） | 一样要超时、重试、降级，且模型还会"答非所问"（质量问题，周 11） |

---

## 3. 核心知识（从零讲）

### 3.1 LLM 在接口层面到底是什么

先去掉神秘感：你调用的是一个 HTTP 接口。你发过去一段"对话消息列表"，模型逐词预测接下来最可能出现的文本，返回给你。
- 它**没有记忆**：两次 HTTP 调用之间它什么都不记得。所谓多轮对话，是你把之前的对话每次都重新发一遍。
- 它输出**不确定**：同样输入，温度不为 0 时结果会变。
- 它会**幻觉**：可能一本正经地编造。所以检索（RAG，周 6）和约束（只依据资料回答）很重要。
- 它本质处理的是 **token**（语言片段，中文约 0.6~1 个汉字/token，英文约 0.75 个词/token），不是"字"也不是"词"。

DeepSeek 提供**兼容 OpenAI 协议**的接口，所以用官方 `openai` SDK，只改一个 base_url 即可（火山方舟、智谱、Moonshot、本地 vLLM/Ollama 大多同理）。

### 3.2 配置与异步客户端

```bash
uv add openai tiktoken
```
`.env`（第 1 周的配置系统，沿用 `APP_` 前缀）：
```
APP_LLM_API_KEY=sk-你的deepseek-key
APP_LLM_BASE_URL=https://api.deepseek.com/v1
APP_LLM_MODEL=deepseek-chat
```
把这三项加进 `app/core/config.py` 的 Settings（骨架已预留）。

```python
# app/services/llm.py
from openai import AsyncOpenAI
from app.core.config import settings

llm = AsyncOpenAI(
    api_key=settings.llm_api_key,
    base_url=settings.llm_base_url,
    timeout=30.0,
)
```
> 用 **AsyncOpenAI**，呼应第 1 周：模型一次响应要几秒，`await` 期间事件循环能去服务别的请求；用同步客户端会在这几秒冻结整个服务。key 只在服务端，**绝不能下发前端**（否则任何人都能花你的钱）。

### 3.3 messages：system / user / assistant

一次对话请求的核心是一个消息数组，三种角色：
```python
messages = [
    {"role": "system",    "content": "你是一个简洁的技术助手，用中文回答，不知道就说不知道。"},
    {"role": "user",      "content": "什么是幂等？"},
    {"role": "assistant", "content": "幂等是指多次执行与一次执行效果相同……"},
    {"role": "user",      "content": "能举个 HTTP 的例子吗？"},
]
```
- **system**：设定人设、规则、输出风格、安全边界。每个请求都可带。
- **user**：用户说的话。
- **assistant**：模型之前的回答（多轮时你存的历史）。
- 顺序就是对话发生的顺序。模型每次根据这整段列表预测下一句 assistant 内容。

最小调用：
```python
async def simple_chat(user_msg: str) -> str:
    resp = await llm.chat.completions.create(
        model=settings.llm_model,
        messages=[
            {"role": "system", "content": "你是一个简洁的技术助手，用中文回答。"},
            {"role": "user", "content": user_msg},
        ],
        temperature=0.3,
        max_tokens=1024,
    )
    return resp.choices[0].message.content
```

### 3.4 读懂返回：finish_reason、usage、choices

```jsonc
{
  "choices": [{
    "index": 0,
    "message": {"role": "assistant", "content": "……回答文本……"},
    "finish_reason": "stop"        // stop=正常结束；length=被 max_tokens 截断；tool_calls=要调用工具(周8)
  }],
  "usage": {
    "prompt_tokens": 80,           // 输入花的 token（含 system + 历史 + 本次问题）
    "completion_tokens": 120,      // 模型生成的 token
    "total_tokens": 200
  }
}
```
- **一定检查 `finish_reason`**：若是 `length`，回答被你设的 max_tokens 砍断了，不是模型抽风。
- **`usage` 是记账依据**：输入、输出分别计数，输出单价通常更高。周 11 成本看板全靠把它存下来。

关键参数：
- `temperature`：随机性。0~0.2 稳定、可复现（适合抽取、分类、RAG 问答）；0.7+ 更发散（适合创作）。**注意 temperature=0 也不保证逐字相同**（底层有批处理/采样等其他变量）。
- `max_tokens`（部分模型叫 max_completion_tokens）：限制生成长度，既是成本上限也是防跑飞。
- `top_p`：另一种采样控制，一般和 temperature 调一个即可，初学先不动。

### 3.5 token 与上下文窗口（成本与延迟的物理单位）

- **上下文窗口（context window）**：模型一次能处理的"输入 + 输出"总 token 上限（如不同模型 32k/128k…）。超了接口直接报错。
- token 同时决定三件事：**费用、首字延迟、总时长**。拼进去的历史/资料越多，三项都上升。
- 建立直觉：用 tiktoken（OpenAI 系分词器，近似估算）：
```python
import tiktoken
enc = tiktoken.get_encoding("cl100k_base")
len(enc.encode("幂等是指多次执行效果相同"))   # 数 token
```
DeepSeek 等非 OpenAI 模型的分词器不完全相同，tiktoken 只用于本地**估算**；精确数字以返回的 `usage` 为准（尤其按它计费）。
- 这就是为什么周 6 给 RAG 只塞"检索到的少量片段"而不是整个文档库，也是以后做历史截断/摘要的原因。

### 3.6 多轮对话：无状态模型 + 你自己存记忆

新增两张表（走第 4 周的 Alembic 迁移）：
- `conversations(id, user_id, title, created_at)`
- `messages(id, conversation_id, role, content, prompt_tokens, completion_tokens, created_at)`

流程：
```python
async def reply(db, conversation_id: int, user_text: str) -> str:
    # 1) 先校验这个 conversation 属于当前用户（第 4 周的属主隔离！）
    # 2) 存用户消息
    await crud.add_message(db, conversation_id, "user", user_text)
    # 3) 取历史，拼成 messages（本周对话短先全量；周 7/11 做截断/摘要）
    history = await crud.list_messages(db, conversation_id)
    messages = [{"role": "system", "content": SYSTEM_PROMPT}]
    messages += [{"role": m.role, "content": m.content} for m in history]
    # 4) 调模型
    resp = await llm.chat.completions.create(
        model=settings.llm_model, messages=messages, temperature=0.3,
    )
    answer = resp.choices[0].message.content
    # 5) 存 assistant 回答 + token 用量
    await crud.add_message(
        db, conversation_id, "assistant", answer,
        prompt_tokens=resp.usage.prompt_tokens,
        completion_tokens=resp.usage.completion_tokens,
    )
    return answer
```
验证多轮：先发"我叫张三"，再问"我叫什么？"——能答对，因为你把上一句也发给了模型；新开一个空对话再问"我叫什么"，它应该答不上来（证明模型本身无记忆）。

> 上下文会随对话增长：本周先全量拼，跑通即可。当历史逼近窗口/成本过高时，要做"滑动窗口只带最近 N 轮 + 更早的历史做摘要"，周 11 实现。

### 3.7 流式输出（SSE，先在后端打通）

非流式要等整段生成完（几秒~十几秒）才返回；流式让模型一边生成一边把 token 推出来，前端立刻看到"打字机"。

```python
import json
from fastapi.responses import StreamingResponse

@router.post("/chat/stream")
async def chat_stream(body: ChatIn, user: User = Depends(get_current_user)):
    async def gen():
        try:
            stream = await llm.chat.completions.create(
                model=settings.llm_model,
                messages=[{"role": "user", "content": body.message}],
                stream=True,
            )
            async for chunk in stream:
                delta = chunk.choices[0].delta.content
                if delta:
                    yield f"data: {json.dumps({'delta': delta}, ensure_ascii=False)}\n\n"
            yield "data: [DONE]\n\n"
        except Exception as e:
            # 关键：此时 HTTP 头已发出（200），不能再改状态码，错误只能放进事件流
            yield f"event: error\ndata: {json.dumps({'message': str(e)})}\n\n"
    return StreamingResponse(gen(), media_type="text/event-stream")
```
- SSE 是一种"服务器持续推送文本事件"的 HTTP 响应，格式 `data: ...\n\n`（周 10 会系统讲协议和前端消费）。
- 先用 `curl -N -X POST localhost:8000/api/v1/chat/stream ...` 看到字一个个蹦出来。
- **流式时通常拿不到总 usage**（除非该模型支持 `stream_options={"include_usage": True}`）；要记账可用 tiktoken 本地估算，或非流式场景直接用 usage。

### 3.8 结构化输出：把模型当"类型安全的数据生成器"（本周最有价值的工程点）

默认模型返回的是自由文本，程序没法直接消费。你要的常常是结构化数据：给文档自动生成摘要+标签、从一段话抽取字段、判断意图。三种手段，可靠性递进：

**(a) JSON mode**：保证返回合法 JSON，但不保证字段齐全。
```python
resp = await llm.chat.completions.create(
    ..., response_format={"type": "json_object"},
    messages=[..., {"role": "user", "content": "以 JSON 返回，含 summary 和 tags：\n" + content}],
)
import json; data = json.loads(resp.choices[0].message.content)
```

**(b) Pydantic 强约束（推荐）**：用 schema 约束 + 运行时校验。OpenAI 新接口有 `.parse`；DeepSeek 等兼容端点若支持 json schema 可同样用，否则退化为 JSON mode + 手动校验：
```python
from pydantic import BaseModel, Field

class DocumentTags(BaseModel):
    summary: str = Field(description="一句话中文摘要，不超过 30 字")
    tags: list[str] = Field(max_length=5)
    category: str = Field(enum=["技术", "产品", "商务", "其他"])

# 方式一（支持时）：beta.parse 直接拿到校验过的对象
resp = await llm.beta.chat.completions.parse(
    model=settings.llm_model,
    messages=[{"role": "user", "content": f"给文档打标签：\n{content}"}],
    response_format=DocumentTags,
)
tags: DocumentTags = resp.choices[0].message.parsed

# 方式二（兼容端点）：JSON mode + 手动校验，失败重试一次
try:
    tags = DocumentTags.model_validate_json(resp.choices[0].message.content)
except Exception:
    ...  # 重试或返回 422 风格错误
```
> 这正是 Pydantic 在 AI 栈的特殊地位：**同一个库，第 1 周用它校验 HTTP 入参，本周用它约束 LLM 出参**。入口和出口都被类型锁住，AI 应用才接得进工程系统。

### 3.9 封装服务层、错误分类、重试与成本

- 路由只处理 HTTP，LLM 调用集中在 `app/services/llm.py`（换模型/加日志/加重试只改一处）。
- 错误分类映射到你第 2 周的 `AppError`：401 key 错、429 限流（可重试）、5xx/超时（上游问题，可重试）、400 参数错（**别重试**）。
- 重试：指数退避 + 抖动 + 最多 2~3 次，只针对 429/5xx/超时（可用 tenacity 或手写）。
- 每次调用把 model、prompt/completion tokens、耗时、conversation/user id 落库或记日志——周 11 接 Langfuse 和成本看板的数据就来自这里。

---

## 4. 练习清单

- [ ] 申请 DeepSeek key 配进 `.env`，发出第一条请求，打印完整返回和 `usage`，对照价目表算这次花了多少钱
- [ ] 实现受登录保护的 `POST /api/v1/chat`（单轮）
- [ ] 建 conversations/messages 表并迁移；实现多轮，用"我叫 X / 我叫什么"和"新对话不知道"验证记忆来自你存的历史
- [ ] 实现 `POST /chat/stream`，用 `curl -N` 看到逐 token 输出
- [ ] 实现"给文档生成摘要+标签+分类"结构化接口，用 Pydantic 接收；故意喂奇怪内容观察校验/重试
- [ ] 错误实验：错 key（401）、设很短 timeout（超时）、超长输入（超窗报错），验证你的错误映射和重试只重试该重试的
- [ ] 用 tiktoken 估算几段中文 token，与 `usage` 对照，建立中文 token 直觉
- [ ] 参数实验：同一 prompt 用 temperature=0 和 1 各跑 5 次，记录稳定性差异
- [ ] 把每次调用的 token 用量和耗时存进 messages 表（为周 11 铺路）
- [ ] 写 `WEEK5-NOTES.md`：messages 结构、无状态、token/成本、流式错误为何不能 500

---

## 5. 常见坑（规则 + 原因）

1. **在 async 路由里用同步 OpenAI 客户端 / `time.sleep`**——一次模型调用的几秒内全服务卡住。原因：阻塞了单线程事件循环。一律 `AsyncOpenAI` + `await`。
2. **以为模型记得历史**——新对话就"失忆"。原因：模型无状态，记忆来自每次重发的 messages。历史要自己持久化。
3. **历史全量拼接、越聊越慢越贵甚至超窗**——总 token 线性增长。原因：每轮都重发全部历史。本周能跑即可，周 11 做滑窗+摘要。
4. **被 max_tokens 截断却以为模型坏了**——回答戛然而止。原因：触发生成上限。检查 `finish_reason == "length"` 并调大或分段。
5. **用正则硬抠模型返回的 JSON**——模型可能在 JSON 外加话、格式飘。原因：自由文本不可靠。用 JSON mode / structured output + Pydantic 校验。
6. **流式中途上游报错却想返回 500**——做不到。原因：响应头（200）已发送。错误用 `event: error` 放进流里（周 10 前端据此显示失败状态）。
7. **按"字数"估中文成本**——低估。原因：中文按 token 计费更密。以 `usage` 为准。
8. **对 400/401 也重试**——无意义且放大故障。原因：参数/密钥错误重试不会变好。只对 429/5xx/超时做有限退避重试。
9. **把系统 prompt 当安全边界、把 key 放进前端**——prompt 可被注入（周 7/11 讲），key 下发等于送钱。原因：输入不可信、前端可被反编译。key 只在服务端。
10. **temperature=0 当"确定函数"**——仍可能有轻微差异。原因：采样和批处理还有其他随机源。需要强一致用结构化输出+校验，而不是赌温度。

---

## 6. 自测题（能讲清再进第 6 周）

1. 用"一个 HTTP 接口"的语言描述：你发什么、模型返回什么？为什么说模型是无状态的？
2. system/user/assistant 各是什么角色？多轮对话的 messages 在物理上是怎么组成的？
3. `choices[0].finish_reason` 有哪些值、分别意味着什么？`usage` 里哪两个 token 数、哪个更贵？
4. 什么是上下文窗口？拼进去的 token 会影响哪三件事？
5. 多轮记忆实际存在哪里？请描述"用户提问→存库→拼 messages→调模型→存回答"的完整链路。
6. 为什么 FastAPI 里必须用 AsyncOpenAI？一个用户等待模型的几秒内，事件循环在干嘛？
7. 让模型返回结构化数据有哪几种手段、可靠性如何排序？Pydantic 在"入口"和"出口"分别扮演什么角色？
8. 流式接口开始输出后上游报错，为什么不能返回 500？该怎么把错误交给前端？
9. 哪些错误该重试、哪些不该？为什么？
10. 为什么 API key 只能在服务端？如果打进前端包会怎样？

---

## 7. 拓展阅读（不阻塞主线）

- OpenAI Chat Completions 指南（兼容协议的事实标准，通读 messages/参数/流式/结构化输出）
- DeepSeek API 文档：模型名、上下文长度、定价、是否支持 function calling / JSON mode：https://api-docs.deepseek.com/
- OpenAI Structured Outputs 指南
- tiktoken / OpenAI tokenizer（建立 token 直觉）
- 直观理解模型：3Blue1Brown 的 GPT/注意力可视化、bbycroft.net/llm
- Prompt 工程入门：system 指令、用分隔符隔离数据、few-shot 给示例（周 7 RAG 会大量用）

> 下一周：[week6-embeddings-rag.md](./week6-embeddings-rag.md) —— 让模型回答它没见过、但你喂给它的私有文档：Embedding 与最小 RAG。
