"""测试用的假 LLM 客户端：满足 services.llm.LLMClient 协议，不打真实网络。

- 多轮默认按规则回：问到「我叫什么」就从历史里找名字，否则返回固定回答；
- 可注入固定回答、结构化对象或要抛的异常；
- fail_times：前 N 次调用抛 error（之后成功），用于测重试；
- 记录每次收到的 messages，方便断言「历史是否带上」「system 是否注入」。
"""

from __future__ import annotations

from collections.abc import AsyncIterator

from pydantic import BaseModel

from app.services.llm import ChatResult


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
    ) -> AsyncIterator[str]:
        self.stream_calls.append(messages)
        self._maybe_raise()
        content = self._answer_for(messages)
        mid = max(1, len(content) // 2)
        for piece in (content[:mid], content[mid:]):
            if piece:
                yield piece

    async def structured(self, content: str, schema: type[BaseModel]) -> BaseModel:
        self.models_for_structured.append(schema)
        self._maybe_raise()
        if self._structured is not None:
            return self._structured
        return schema(summary="测试摘要", tags=["测试", "Fake"], category="技术")
