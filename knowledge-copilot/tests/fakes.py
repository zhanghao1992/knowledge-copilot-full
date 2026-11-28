"""测试用的假 LLM 客户端：满足 services.llm.LLMClient 协议，不打真实网络。

替身原理（前端可类比 MSW/接口 mock）：业务代码依赖的是 LLMClient 这个「形状」
（Protocol，鸭子类型——有 chat/stream_chat/structured 即可，不要求真的继承）。
conftest 用 dependency_overrides 把 get_llm_client 换成返回本类，路由拿到的就是
假对象，全程零网络。好处：① 确定性——同输入永远同输出，断言不会因模型抖动而 flaky；
② 零成本、离线可跑；③ 能精确构造「限流/鉴权失败」等真实 API 难以稳定复现的场景。

- 多轮默认按规则回：问到「我叫什么」就从历史里找名字，否则返回固定回答；
- 可注入固定回答、结构化对象或要抛的异常；
- fail_times：前 N 次调用抛 error（之后成功），用于测重试；
- 记录每次收到的 messages，方便断言「历史是否带上」「system 是否注入」。
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

from pydantic import BaseModel

from app.services.llm import ChatResult
from app.services.tool_client import ToolCall, ToolLLMResult
from app.services.tool_stream import ToolStreamEvent


def tool_call(
    id: str = "call_1", name: str = "calculator", arguments: str = '{"expression":"234*567"}'
) -> ToolCall:
    """构造一条模型产出的工具调用意图（W8 测试用）。"""

    return ToolCall(id=id, name=name, arguments=arguments)


def tool_result(
    content: str = "", calls: list[ToolCall] | None = None, **kwargs: Any
) -> ToolLLMResult:
    """构造一次带 tools 的假响应；没给 calls 就是「模型给出最终答案」。"""

    defaults = {
        "content": content,
        "tool_calls": calls or [],
        "prompt_tokens": 10,
        "completion_tokens": 5,
        "model": "fake-tool-model",
    }
    defaults.update(kwargs)
    return ToolLLMResult(**defaults)


class FakeToolCallingLLM:
    """W8 工具循环的假 LLM：按脚本逐次返回 tool_calls 或最终答案。

    和 FakeLLMClient 同样的替身思路（Protocol 鸭子类型 + 确定性 + 零网络），
    额外记录每轮收到的 messages / tools / temperature，用来断言：
    ① assistant(tool_calls) 有没有先加回历史；② role=tool 回执的 id 是否对齐；
    ③ 工具说明书是否每次都带上；④ 滑窗是否切坏了协议配对。
    """

    def __init__(self, responses: list[ToolLLMResult] | None = None) -> None:
        self.responses = list(responses or [])
        self.calls: list[list[dict[str, Any]]] = []
        self.tools_seen: list[list[dict[str, Any]]] = []
        self.temperatures: list[float] = []

    async def chat_with_tools(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        *,
        temperature: float = 0.0,
    ) -> ToolLLMResult:
        """弹出下一条编排好的响应；脚本用尽后默认返回最终答案（防死循环）。"""

        self.calls.append([dict(m) for m in messages])
        self.tools_seen.append(tools)
        self.temperatures.append(temperature)
        if self.responses:
            return self.responses.pop(0)
        return tool_result(content="这是假模型的回答。")


class FakeLLMClient:
    def __init__(
        self,
        *,
        answer: str = "这是假模型的回答。",
        structured: BaseModel | None = None,
        error: Exception | None = None,
        fail_times: int | None = None,
    ) -> None:
        """fail_times=None 且给了 error：一直抛；fail_times=n：前 n 次抛，之后成功。"""

        self.answer = answer
        self._structured = structured
        self.error = error
        self.fail_times = fail_times
        self.calls: list[list[dict[str, str]]] = []
        self.stream_calls: list[list[dict[str, str]]] = []
        self.models_for_structured: list[type[BaseModel]] = []
        # 最近一次非流式调用的温度（第 6 周用来断言 RAG 低温）
        self.last_temperature: float | None = None
        # W10 后半轮：模拟收尾 usage chunk；None 时用确定性假数字填充 sink，
        # 测试也可直接指定 {"prompt_tokens": 123, "completion_tokens": 7}
        self.stream_usage: dict[str, int] | None = None

    def _maybe_raise(self) -> None:
        if self.error is None:
            return
        if self.fail_times is None:  # 总是失败
            raise self.error
        if self.fail_times > 0:
            self.fail_times -= 1
            raise self.error

    def _answer_for(self, messages: list[dict[str, str]]) -> str:
        last_user = next(
            (m["content"] for m in reversed(messages) if m["role"] == "user"), ""
        )
        if "我叫什么" in last_user or "我叫啥" in last_user:
            for m in reversed(messages):
                # 只认「我叫 X」这种自我介绍，排除当前这句「我叫什么？」本身
                if (
                    m["role"] == "user"
                    and "我叫" in m["content"]
                    and "什么" not in m["content"]
                    and "啥" not in m["content"]
                ):
                    name = m["content"].split("我叫", 1)[1].strip()
                    return f"你叫{name}。"
            return "我不知道你叫什么。"
        return self.answer

    async def chat(
        self,
        messages: list[dict[str, str]],
        *,
        temperature: float = 0.3,
        max_tokens: int | None = None,
    ) -> ChatResult:
        self.calls.append(messages)
        self.last_temperature = temperature
        self._maybe_raise()
        content = self._answer_for(messages)
        return ChatResult(
            content=content,
            finish_reason="stop",
            prompt_tokens=10 + len(messages),
            completion_tokens=len(content),
            model="fake-model",
        )

    async def stream_chat(
        self,
        messages: list[dict[str, str]],
        *,
        temperature: float = 0.3,
        max_tokens: int | None = None,
        usage_sink: dict[str, int] | None = None,
    ) -> AsyncIterator[str]:
        self.stream_calls.append(messages)
        self._maybe_raise()
        content = self._answer_for(messages)
        mid = max(1, len(content) // 2)
        for piece in (content[:mid], content[mid:]):
            if piece:
                yield piece
        # 真实客户端在文本流之后还会收到一条 choices=[] 的 usage chunk；
        # 只有调用方传了 sink 才写，保持旧测试的形状不变
        if usage_sink is not None:
            usage_sink.update(
                self.stream_usage
                or {
                    "prompt_tokens": 10 + len(messages),
                    "completion_tokens": len(content),
                }
            )

    async def structured(self, content: str, schema: type[BaseModel]) -> BaseModel:
        self.models_for_structured.append(schema)
        self._maybe_raise()
        if self._structured is not None:
            return self._structured
        return schema(summary="测试摘要", tags=["测试", "Fake"], category="技术")


class FakeStreamingToolLLM:
    """W10 流式工具客户端假件：把 ToolLLMResult 拆成逐字 token 模拟真实到达。

    和 FakeToolCallingLLM 同样的「脚本 + 记录调用」思路，差别是逐字符吐帧：
    这样 SSE 的半包/粘包、打字机拼接、AbortController 中断都能在离线测试里复现。
    最后一帧带完整 result（含 tool_calls），与真实客户端的终止帧同构。

    - `cancelled`：客户端中断导致 async generator 被 aclose 时置 True，
      用来断言「后端确实停止了上游生成」（课程坑 3）。
    - `raise_at`：可注入流中途异常，验证错误只进 `event: error` 而不是 500。
    """

    def __init__(
        self,
        responses: list[ToolLLMResult] | None = None,
        *,
        raise_at: Exception | None = None,
    ) -> None:
        self.responses = list(responses or [])
        self.calls: list[list[dict[str, Any]]] = []
        self.tools_seen: list[list[dict[str, Any]]] = []
        self.cancelled = False
        self.raise_at = raise_at

    async def stream_with_tools(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        *,
        temperature: float = 0.0,
    ) -> AsyncIterator[ToolStreamEvent]:
        """逐字吐 token，最后一帧带完整结果；脚本用尽后给安全终结答案。"""

        self.calls.append([dict(m) for m in messages])
        self.tools_seen.append(tools)
        result = self.responses.pop(0) if self.responses else tool_result(
            content="这是假流式模型的回答。", model="fake-stream"
        )
        try:
            for ch in result.content or "":
                yield ToolStreamEvent(delta=ch)
            if self.raise_at is not None:
                raise self.raise_at
        except GeneratorExit:
            # aclose 时走这里：说明上游任务被取消，模型流被真正掐断。
            self.cancelled = True
            raise
        yield ToolStreamEvent(result=result)


class FakeStreamChunks:
    """构造 OpenAI 流式分片，专测 tool_calls 的 arguments 按 index 累积。

    用 SimpleNamespace 模拟 SDK 的 chunk 对象即可：生产客户端全部用 getattr 读字段，
    不依赖 openai 包的具体类，测试因此不用造 Pydantic 模型。
    """

    def __init__(self, chunks: list[Any]) -> None:
        self.chunks = list(chunks)

    async def __aiter__(self):
        for c in self.chunks:
            yield c
