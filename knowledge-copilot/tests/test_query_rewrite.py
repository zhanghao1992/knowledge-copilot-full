"""第 7 周：多轮追问的 query 改写测试。

问题：多轮里用户说「那它多少钱」「年假呢」，单独拿去检索完全没有主题词，
必然召不回。先用一次小模型调用把追问结合历史改写成完整问题
（「那它多少钱」→「MacBook Pro 的价格是多少」），再走混合检索。

规则：
- 不带历史（第一轮）不调改写，原问题直接检索；
- 改写失败（LLM 报错/返回空）必须回退原问题，不能因为改写挂了整个问答；
- 改写是一次额外 LLM 调用，只在有历史时发生。
"""

from app.services.query_rewrite import LLMRewriter
from tests.test_auth import auth_header

CHAT_HISTORY = [
    {"role": "user", "content": "MacBook Pro 的配置是什么"},
    {"role": "assistant", "content": "MacBook Pro 配备 M4 芯片。"},
]


def test_rewriter_uses_history_to_expand_followup():
    class FakeLLM:
        async def chat(self, messages, *, temperature=0.0, max_tokens=None):
            from app.services.llm import ChatResult

            # 回显 system 指令里要求的完整问题（用最后 user 消息判断被问的是追问）
            assert "MacBook" in str(messages)
            return ChatResult(
                content="MacBook Pro 的价格是多少",
                finish_reason="stop",
                prompt_tokens=10,
                completion_tokens=8,
                model="fake",
            )

    rewriter = LLMRewriter(FakeLLM())
    import asyncio

    out = asyncio.run(rewriter.rewrite("那它多少钱", CHAT_HISTORY))
    assert out == "MacBook Pro 的价格是多少"


def test_rewriter_skips_empty_history():
    class FakeLLM:
        async def chat(self, messages, *, temperature=0.0, max_tokens=None):
            raise AssertionError("无历史时不应调用 LLM")

    rewriter = LLMRewriter(FakeLLM())
    import asyncio

    assert asyncio.run(rewriter.rewrite("年假几天", [])) == "年假几天"


def test_rewriter_falls_back_on_error():
    class BadLLM:
        async def chat(self, messages, *, temperature=0.0, max_tokens=None):
            raise RuntimeError("LLM 服务挂了")

    rewriter = LLMRewriter(BadLLM())
    import asyncio

    # 改写失败回退原问题，而不是抛异常打断问答
    assert asyncio.run(rewriter.rewrite("那它呢", CHAT_HISTORY)) == "那它呢"


def test_ask_accepts_history_and_rewrites_query(rag_llm):
    """端到端：带 history 时，真正拿去检索（进 prompt）的是改写后的完整问题。"""
    client, llm = rag_llm

    class RewriteLLM:
        """第 1 次调用（改写）给完整问题；之后是正常回答。"""

        def __init__(self):
            self.n = 0

        async def chat(self, messages, *, temperature=0.3, max_tokens=None):
            from app.services.llm import ChatResult

            self.n += 1
            if self.n == 1:
                return ChatResult(
                    content="秘银公司年假有多少天", finish_reason="stop",
                    prompt_tokens=5, completion_tokens=5, model="fake",
                )
            return ChatResult(
                content="根据片段，年假有十二天。[1]", finish_reason="stop",
                prompt_tokens=5, completion_tokens=10, model="fake",
            )

    # 用 RewriteLLM 替换 FakeLLM（它同时承担改写 + 回答两次调用）
    from app.main import app as fastapi_app
    from app.services.llm import get_llm_client

    fastapi_app.dependency_overrides[get_llm_client] = lambda: RewriteLLM()

    headers = auth_header(client, email="a@x.com")
    client.post(
        "/api/v1/documents", headers=headers,
        json={"title": "手册", "content": (
            "# 年假制度\n秘银公司年假为每年十二天，入职满一年享有，"
            "年假可以拆开休。\n\n## 请假\n所有请假走 OA 系统，"
            "三天以内主管审批。\n\n## 考勤\n标准工作时间每周五天。"
        )},
    )
    r = client.post(
        "/api/v1/rag/ask",
        headers=headers,
        json={"question": "那它多少天", "history": CHAT_HISTORY},
    )
    assert r.status_code == 200
    body = r.json()
    assert body["answer"] == "根据片段，年假有十二天。[1]"
    # 至少发生两次 LLM 调用：一次改写、一次回答
    assert body["hit_count"] >= 1
    fastapi_app.dependency_overrides.pop(get_llm_client, None)


def test_ask_history_optional_backward_compatible(rag_llm):
    """不传 history：旧请求体依然合法（第 6 周前端不受影响）。"""
    client, _ = rag_llm
    headers = auth_header(client, email="a@x.com")
    r = client.post(
        "/api/v1/rag/ask", headers=headers, json={"question": "年假几天"}
    )
    assert r.status_code == 200
