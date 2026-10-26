"""查询改写（第 7 周）：把多轮追问结合历史改写成独立完整的问题。

动机：「那它多少钱」「年假呢」这类追问单独拿去检索完全没有主题词，
必然召不回。先花一次小模型调用，结合最近几轮对话改写成自包含问题
（「那它多少钱」→「MacBook Pro 的价格是多少」），再走混合检索。

成本意识：改写是一次额外 LLM 调用（延迟+钱），所以
- 没有历史（第一轮提问）直接跳过，不调模型；
- 改写失败必须静默回退原问题——检索质量优化不能把主链路搞挂；
- 是否值得常开，用第 7 周的 eval 数字说话（追问类问题的召回是否提升）。

延伸概念 HyDE（本项目未实现）：另一条改写思路是让模型先「假装回答」问题，
再用这段假设答案去做向量检索——答案与真实文档的表述往往比短问题更接近，
能提高语义召回；代价同样是多一次 LLM 调用，且幻觉答案可能带偏检索。
"""

from typing import Protocol

from app.services.llm import ChatResult


class ChatLLM(Protocol):
    """rewriter 依赖的最小形状：只要能 chat（完整 LLMClient 自然满足）。"""

    async def chat(
        self,
        messages: list[dict[str, str]],
        *,
        temperature: float = 0.3,
        max_tokens: int | None = None,
    ) -> ChatResult:
        """发送一次普通聊天补全；改写器只要求这一个能力。"""
        ...


REWRITE_SYSTEM = (
    "你是检索查询改写器。根据对话历史，把用户最新的追问改写成一个"
    "**独立、完整、自包含**的检索问题：\n"
    "- 补全指代（它/这个/上面）省略的主语；\n"
    "- 只输出改写后的问题本身，不要任何解释、前缀或引号；\n"
    "- 如果最新问题本身已经完整自包含，原样返回。"
)

# 只带最近 3 轮（6 条消息）进改写提示：太久远的历史既是噪声也费 token
MAX_HISTORY_MESSAGES = 6


class LLMRewriter:
    """基于 LLM 的查询改写器；依赖通过构造函数注入（便于测试传 Fake）。"""

    def __init__(self, llm: ChatLLM) -> None:
        self._llm = llm

    async def rewrite(
        self, question: str, history: list[dict[str, str]] | None
    ) -> str:
        """有历史时改写追问；无历史/失败时原样返回 question。

        参数：question 是用户本轮原话；history 是 OpenAI 消息格式的近期对话。
        返回：自包含的检索问题；三种不改动原问题的情况——没有历史、
        模型调用抛异常（静默降级）、模型返回空串。
        """
        if not history:
            return question
        messages = [
            {"role": "system", "content": REWRITE_SYSTEM},
            *history[-MAX_HISTORY_MESSAGES:],
            {"role": "user", "content": question},
        ]
        try:
            # 改写要确定性：temperature=0，避免同义改写随机漂移影响检索稳定性
            resp = await self._llm.chat(messages, temperature=0.0, max_tokens=100)
        except Exception:
            # 改写是增强不是依赖：模型挂了也要能继续用原问题检索
            return question
        rewritten = resp.content.strip().strip("「」\"'")
        return rewritten or question
