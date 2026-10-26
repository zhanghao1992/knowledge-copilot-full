"""LLM 服务层单元测试：错误分类与重试边界（不打真实网络）。

用最小假对象模拟 openai SDK 的行为，直接测 OpenAILLMClient.chat。
"""

import types

import httpx2
import pytest
from openai import (
    APIConnectionError,
    APITimeoutError,
    AuthenticationError,
    BadRequestError,
    InternalServerError,
    RateLimitError,
)
from pydantic import BaseModel

from app.core.errors import AppError
from app.services.llm import OpenAILLMClient, estimate_tokens


def _status_error(exc_cls, status_code):
    return exc_cls(
        "err",
        response=httpx2.Response(
            status_code, request=httpx2.Request("POST", "http://x")
        ),
        body=None,
    )


class _FakeCompletions:
    def __init__(self, behavior):
        self._behavior = behavior  # callable(call_index) -> return or raise

    async def create(self, **kwargs):
        _FakeCompletions.call_index += 1
        result = self._behavior(_FakeCompletions.call_index)
        if isinstance(result, Exception):
            raise result
        return result

    call_index = 0


class _FakeChat:
    def __init__(self, behavior):
        self.completions = _FakeCompletions(behavior)


class _FakeSDK:
    # 伪造 openai SDK 的调用链 client.chat.completions.create(...)：
    # 业务代码只认这个属性路径，塞一个同形状的假对象进去就无需任何真实 HTTP。
    def __init__(self, behavior):
        self.chat = _FakeChat(behavior)
        self.beta = types.SimpleNamespace(
            chat=types.SimpleNamespace(completions=None)
        )


def _client_with_behavior(behavior, monkeypatch):
    _FakeCompletions.call_index = 0
    # 用 __new__ 跳过 __init__：避免真实构造 AsyncOpenAI（要 API key、会建连接池），
    # 只造一个空壳再把内部 _client 换成假 SDK，专注测「错误分类/重试」这层逻辑。
    client = OpenAILLMClient.__new__(OpenAILLMClient)
    client._client = _FakeSDK(behavior)
    # 重试退避不真的 sleep
    async def _no_sleep(_):
        return None

    monkeypatch.setattr("app.services.llm.asyncio.sleep", _no_sleep)
    return client


def _ok_response():
    choice = types.SimpleNamespace(
        message=types.SimpleNamespace(content="OK"), finish_reason="stop"
    )
    usage = types.SimpleNamespace(prompt_tokens=5, completion_tokens=2)
    return types.SimpleNamespace(
        choices=[choice], usage=usage, model="fake-model"
    )


@pytest.mark.asyncio
async def test_retry_then_success_on_rate_limit(monkeypatch):
    def behavior(i):
        if i == 1:
            return _status_error(RateLimitError, 429)
        return _ok_response()

    client = _client_with_behavior(behavior, monkeypatch)
    result = await client.chat([{"role": "user", "content": "hi"}])
    assert result.content == "OK"
    assert result.prompt_tokens == 5


@pytest.mark.asyncio
async def test_retryable_exhausted_maps_error(monkeypatch):
    def behavior(i):
        return _status_error(InternalServerError, 500)

    client = _client_with_behavior(behavior, monkeypatch)
    with pytest.raises(AppError) as ei:
        await client.chat([{"role": "user", "content": "hi"}])
    assert ei.value.status_code == 502
    assert ei.value.code == "llm_upstream_error"


@pytest.mark.asyncio
async def test_timeout_and_connection_are_retryable_then_fail(monkeypatch):
    req = httpx2.Request("POST", "http://x")
    calls = {"n": 0}

    def behavior(i):
        calls["n"] += 1
        return APITimeoutError(request=req)

    client = _client_with_behavior(behavior, monkeypatch)
    with pytest.raises(AppError) as ei:
        await client.chat([{"role": "user", "content": "hi"}])
    assert ei.value.status_code == 504
    assert calls["n"] == 3  # 首次 + 2 次重试


@pytest.mark.asyncio
async def test_bad_request_not_retried(monkeypatch):
    calls = {"n": 0}

    def behavior(i):
        calls["n"] += 1
        return _status_error(BadRequestError, 400)

    client = _client_with_behavior(behavior, monkeypatch)
    with pytest.raises(AppError) as ei:
        await client.chat([{"role": "user", "content": "hi"}])
    assert ei.value.status_code == 400
    assert ei.value.code == "llm_bad_request"
    assert calls["n"] == 1  # 绝不重试


@pytest.mark.asyncio
async def test_authentication_error_not_retried(monkeypatch):
    calls = {"n": 0}

    def behavior(i):
        calls["n"] += 1
        return _status_error(AuthenticationError, 401)

    client = _client_with_behavior(behavior, monkeypatch)
    with pytest.raises(AppError) as ei:
        await client.chat([{"role": "user", "content": "hi"}])
    assert ei.value.status_code == 401
    assert calls["n"] == 1


@pytest.mark.asyncio
async def test_connection_error_retried(monkeypatch):
    calls = {"n": 0}

    def behavior(i):
        calls["n"] += 1
        return APIConnectionError(request=httpx2.Request("POST", "http://x"))

    client = _client_with_behavior(behavior, monkeypatch)
    with pytest.raises(AppError) as ei:
        await client.chat([{"role": "user", "content": "hi"}])
    assert ei.value.status_code == 504
    assert calls["n"] == 3


def test_tiktoken_estimate_chinese_is_denser_than_chars():
    text = "幂等是指多次执行与一次执行效果相同"
    n = estimate_tokens(text)
    # 中文约 0.6~1 字/token，token 数通常少于字数，但为正整数
    assert 1 <= n <= len(text)


class _FakeBetaCompletions:
    """模拟 beta.chat.completions.parse：按预置行为返回或抛异常。"""

    def __init__(self, behavior):
        self._behavior = behavior

    async def parse(self, **kwargs):
        result = self._behavior()
        if isinstance(result, Exception):
            raise result
        return result


@pytest.mark.asyncio
async def test_structured_maps_auth_error_not_500(monkeypatch):
    # 回归：structured() 的 beta.parse 路径必须和 chat() 一样映射 401，
    # 否则 AuthenticationError 会逃逸成裸 500。
    client = OpenAILLMClient.__new__(OpenAILLMClient)
    beta = types.SimpleNamespace(
        chat=types.SimpleNamespace(
            completions=_FakeBetaCompletions(
                lambda: _status_error(AuthenticationError, 401)
            )
        )
    )
    client._client = types.SimpleNamespace(chat=None, beta=beta)

    class _S(BaseModel):
        x: str

    with pytest.raises(AppError) as ei:
        await client.structured("文本", _S)
    assert ei.value.status_code == 401
    assert ei.value.code == "llm_unauthorized"


@pytest.mark.asyncio
async def test_structured_returns_parsed_on_success():
    class _Schema(BaseModel):
        x: str

    expected = _Schema(x="ok")
    client = OpenAILLMClient.__new__(OpenAILLMClient)
    beta = types.SimpleNamespace(
        chat=types.SimpleNamespace(
            completions=_FakeBetaCompletions(
                lambda: types.SimpleNamespace(
                    choices=[
                        types.SimpleNamespace(
                            message=types.SimpleNamespace(parsed=expected)
                        )
                    ]
                )
            )
        )
    )
    client._client = types.SimpleNamespace(chat=None, beta=beta)
    assert await client.structured("文本", _Schema) is expected
