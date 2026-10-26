"""上下文预算（第 7 周）：检索回来的父块要塞进有限的模型窗口，得有裁剪规则。

为什么不能「从尾部截断」：父块按相关度排序，尾部硬切可能正好把最相关块里
没说完的关键句切掉，或者把本可以整块丢弃的噪声留着。正确顺序：
1. 整块预算超了 → 从**最不相关**的父块开始整块丢（保留排序靠前的）；
2. 丢到只剩一块还超 → 对这一块做句子级压缩，优先保留含问题关键词的句子；
3. 第 1 块永远不被整体丢弃（宁可压缩也不能给模型空上下文）。

token 估算复用 llm.estimate_tokens（tiktoken 本地近似，非计费口径）。
"""

from dataclasses import replace

from app.services.llm import estimate_tokens
from app.services.retrieval import ScoredChunk

# 预留：系统指令 + 用户问题 + 模型回答空间，调用方按模型窗口的安全比例扣减
_RESERVED_TOKENS = 800


def fit_context(
    chunks: list[ScoredChunk],
    *,
    question: str,
    max_tokens: int,
) -> list[ScoredChunk]:
    """把已按相关度降序排列的父块裁进 max_tokens 预算，尽量少丢信息。

    参数：chunks 必须已按相关度从高到低排好（RRF/重排后的顺序）；question
    供句级压缩时判断哪句更关键；max_tokens 为片段总预算（不含系统指令）。
    返回：新的 ScoredChunk 列表（父块被压缩时用 dataclasses.replace 复制，
    不修改原对象）；第 1 块保证保留，绝不返回空上下文。
    """
    if not chunks:
        return []

    def total(cs: list[ScoredChunk]) -> int:
        """估算当前候选块集合按「父块原文」计的总 token 数。"""
        return sum(estimate_tokens(c.parent_text or c.text) for c in cs)

    # 第一阶段：从最不相关的块开始整块丢弃，但始终保留第 1 块
    kept = list(chunks)
    while len(kept) > 1 and total(kept) > max_tokens:
        kept.pop()  # 末尾 = RRF/重排名次最低
    if total(kept) <= max_tokens:
        return kept

    # 第二阶段：只剩（通常一块）仍超预算 → 句子级压缩，关键句优先
    keywords = _keywords(question)
    compressed: list[ScoredChunk] = []
    for c in kept:
        text = c.parent_text or c.text
        sentences = _split_sentences(text)
        # 含问题关键词的句子排前面，贪心加入直到预算用完
        # 排序键是 (不含关键词, 空句)：False(0) 排在 True(1) 前，
        # 即含关键词的句子优先；空句在切句时已过滤，第二个键只作防御。
        scored = sorted(
            sentences,
            key=lambda s: (not any(k in s for k in keywords), len(s) == 0),
        )
        picked: list[str] = []
        used = 0
        for s in scored:
            t = estimate_tokens(s)
            if used + t <= max_tokens:
                picked.append(s)
                used += t
        # 恢复原文顺序阅读（按句子在原文中的位置）
        order = {s: i for i, s in enumerate(sentences)}
        picked.sort(key=lambda s: order.get(s, 0))
        # 兜底：所有句子都超预算或无匹配时，至少保留第一句的前缀，不给模型空上下文
        new_text = "".join(picked) or sentences[0][: max_tokens * 2]
        # replace：frozen dataclass 不能直接改字段，复制一个只换 parent_text 的新对象
        compressed.append(replace(c, parent_text=new_text))
    return compressed


def _keywords(question: str) -> list[str]:
    """提取问题里的实义词（2 字以上的中文串 / ASCII token），用于句子相关性排序。"""
    import re

    ascii_tokens = re.findall(r"[A-Za-z0-9_][A-Za-z0-9_.\-]*", question)
    zh_runs = re.findall(r"[一-鿿]{2,}", question)
    # 中文长串再切 2-gram，避免「错误码表」匹配不到含「错误码」的句子
    grams: list[str] = []
    for run in zh_runs:
        grams.append(run)
        grams.extend(run[i : i + 2] for i in range(len(run) - 1))
    return ascii_tokens + grams


def _split_sentences(text: str) -> list[str]:
    """按中文/英文句读切句，保留标点；过短的并入相邻句。

    正则用了零宽后行断言 (?<=...)：在标点「之后」切开，但标点本身留在
    前一句里，不会被 re.split 吃掉。
    """
    import re

    parts = re.split(r"(?<=[。！？!?；;\n])", text)
    return [p.strip() for p in parts if p.strip()]


def budget_for_window(model_window_tokens: int) -> int:
    """系统指令/问题/回答预留后的「检索片段可用预算」。

    取窗口的 70% 再减预留量，并保留下限 256：防止片段挤爆上下文导致
    请求超窗（context length exceeded）报错，或把回答空间压到 0。
    """
    return max(256, int(model_window_tokens * 0.7) - _RESERVED_TOKENS)
