"""第 10 周 SSE 事件协议：帧格式化 + 事件名常量 + LangGraph 事件映射。

分层位置：services 层，被 routes/stream.py（HTTP 层）和 graph_agent 的节点共同依赖。
它**只负责「事件长什么样」**，不负责发 HTTP、不负责跑图——和前端 src/api/sse.js
的「只负责分帧解析」正好对称。两边都拿这份契约当唯一事实来源。

为什么单独一个模块（而不是在路由里随手写 f-string）：
1. 帧格式是协议，不是实现细节。`event:` + `data:` + 空行是 SSE 规范，任何一处
   少一个换行，前端的 `split("\\n\\n")` 就会把两个事件粘成一个、JSON.parse 直接炸。
2. 流式开始后 HTTP 状态码已经发出（200 + text/event-stream），此时不能再抛 500，
   所有错误都必须走 `event: error`。把 error 帧也收敛到这里，避免路由里漏掉。
3. 便于离线单测：不需要起 uvicorn、不需要网络，直接断言字符串即可。

关键设计（为什么这么定）：
- `ensure_ascii=False`：中文 token 原样输出，否则每个字变成 \\uXXXX，前端打字机会
  看到乱码转义，也白白多花 6 倍字节。
- data 永远是**单行 JSON**：SSE 规范允许多个 data: 行，但那要求消费端把行拼起来，
   平白增加前端半包处理难度。json.dumps 不会产出裸换行（换行被转义成 \\n），
   所以单行足够，前端 `data:` 后整行 JSON.parse 即可。
- 不写 `id:` / `retry:` 行：浏览器原生 EventSource 的断线重连我们不用（改用
  fetch + AbortController，见前端 sse.js），写了反而让新手以为会自动重连。
"""

from __future__ import annotations

import json
from typing import Any

# 课程 §3.2 规定的 7 类事件。写成常量而不是散落的字面量，前端 switch 与后端
# 生成器共用同一组词；W10 之后若要加事件（如 usage），先在这里登记。
EVENT_META = "meta"
EVENT_TOKEN = "token"
EVENT_SOURCES = "sources"
EVENT_TOOL = "tool"
EVENT_INTERRUPT = "interrupt"
EVENT_ERROR = "error"
EVENT_DONE = "done"


def sse_frame(event: str, data: dict[str, Any]) -> str:
    """把一条事件序列化成 SSE 文本帧：`event: X\\ndata: {json}\\n\\n`。

    参数：
        event：事件名，取上面 7 个常量之一。
        data：任意可 JSON 序列化的 dict；中文不转义。

    返回：可直接 yield 给 StreamingResponse 的字符串。末尾**两个换行**是事件分隔符，
    少了它前端会一直把后续内容攒在 buffer 里，表现为「不逐字出现」。

    边界：data 里不要放 datetime / ORM 对象等不可序列化值；调用方必须先收敛成
    普通 dict（routes 层负责），这里刻意不做兜底转换，免得悄悄丢字段。
    """

    payload = json.dumps(data, ensure_ascii=False)
    return f"event: {event}\ndata: {payload}\n\n"


def meta_frame(thread_id: str, *, model: str, resumed: bool = False) -> str:
    """流的第一个事件：告诉前端这次是哪个 thread、用了哪个模型。

    为什么要有 meta：前端在收到任何 token 之前就得先建好那条 assistant 消息，
    并且要记住 thread_id —— 万一后面收到 `interrupt`，确认卡片必须拿**同一个**
    thread_id 去 resume（课程坑 9）。等 done 再给就晚了。
    """

    return sse_frame(
        EVENT_META, {"thread_id": thread_id, "model": model, "resumed": resumed}
    )


def token_frame(delta: str) -> str:
    """一个模型 token（或一小段文本增量）。空字符串不产生帧，避免无意义渲染。"""

    return sse_frame(EVENT_TOKEN, {"delta": delta})


def sources_frame(sources: list[dict[str, Any]]) -> str:
    """检索到的引用来源；字段与 W7 `/rag/ask` 的 sources[] 对齐，前端可复用角标 UI。"""

    return sse_frame(EVENT_SOURCES, {"sources": sources})


def tool_frame(
    *, node: str, status: str, iteration: int, tool: str | None = None, detail: str = ""
) -> str:
    """工具/节点过程事件：让前端画「正在检索… / 已完成」的时间线。

    status 用 running / done / failed 三态，比布尔更贴近真实执行：
    一个工具调用至少有两帧（开始与结束），用户才不会对着转圈发呆。
    """

    data: dict[str, Any] = {
        "node": node,
        "status": status,
        "iteration": iteration,
        "detail": detail,
    }
    if tool is not None:
        data["tool"] = tool
    return sse_frame(EVENT_TOOL, data)


def interrupt_frame(payload: dict[str, Any], thread_id: str) -> str:
    """图在 confirm 节点暂停：推确认卡片所需的信息 + 原 thread_id。

    payload 来自 LangGraph `interrupt(...)` 的 value（type/title/action）。
    这里**不把审批做成第二次 SSE 流**：暂停就是这一轮流的正常结束，前端拿
    thread_id 另起一次 `/graph/resume/stream`，在同一条对话里继续收 token。
    """

    return sse_frame(EVENT_INTERRUPT, {**payload, "thread_id": thread_id})


def error_frame(code: str, message: str) -> str:
    """流式过程中的错误帧。

    ⚠️ 为什么不是 HTTPException：响应头 200 已经提交，再 raise 也改不了状态码，
    客户端只会看到一个突然断开的流和一条含糊的网络错误。统一成 error 事件，
    前端就能把消息标成 error 状态并给「重试」按钮（课程坑 4）。
    """

    return sse_frame(EVENT_ERROR, {"code": code, "message": message})


def done_frame(
    *,
    finish_reason: str,
    prompt_tokens: int = 0,
    completion_tokens: int = 0,
    iterations: int = 0,
    steps: list[dict[str, Any]] | None = None,
) -> str:
    """流的最后一个事件；finish_reason ∈ stop / interrupted / error。

    带上 usage 与 steps 是为了让 W11 的观测/eval 有数据可采；本周前端只用
    finish_reason 决定把消息标成 done 还是停在「等待确认」。
    """

    return sse_frame(
        EVENT_DONE,
        {
            "finish_reason": finish_reason,
            "usage": {"prompt_tokens": prompt_tokens, "completion_tokens": completion_tokens},
            "iterations": iterations,
            "steps": steps or [],
        },
    )


def map_node_update(node: str, update: dict[str, Any], iteration: int) -> list[str]:
    """把 LangGraph `stream_mode="updates"` 的一个节点更新映射成若干 tool 帧。

    updates 的形状是 `{节点名: {本次写入的 state 字段}}`。我们关心两类信息：
    - `steps`：W9 每个节点都用 `_step()` 追加的执行记录 → 过程时间线；
    - `error`：agent 节点把模型异常写进 state（而非抛出）→ error 事件。

    返回的是**帧字符串列表**，因为一次节点更新可能同时产生过程帧和错误帧。
    """

    frames: list[str] = []
    for step in update.get("steps") or []:
        frames.append(
            tool_frame(
                node=node,
                status="done",
                iteration=int(step.get("iteration", iteration)),
                detail=str(step.get("detail", "")),
            )
        )
    err = update.get("error")
    if err:
        frames.append(error_frame("graph_node_error", str(err)))
    return frames


def interrupt_payload(interrupts: Any) -> dict[str, Any] | None:
    """从 updates 里的 `__interrupt__` 元组取出第一个 Interrupt 的 value。

    LangGraph 1.x 在 astream 下把待确认信息放在
    `{"__interrupt__": (Interrupt(value=..., id=..., ...),)}`（注意是 tuple 不是 list，
    且值挂在 `.value` 上）。与 ainvoke 返回 state 里的 `__interrupt__` 是同一份数据，
    但容器形状不同 —— 这是升级到 1.2 后实测出来的差异，别照抄旧教程写 `[0]["value"]`。
    """

    if not interrupts:
        return None
    first = interrupts[0]
    value = getattr(first, "value", None)
    if isinstance(value, dict):
        return value
    return {"value": value} if value is not None else None
