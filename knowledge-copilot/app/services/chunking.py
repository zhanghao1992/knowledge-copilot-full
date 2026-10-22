"""文档切块（第 6 周，朴素策略）。

为什么切：模型上下文有限、整文档塞进去贵且稀释重点；切成小块才能只取和问题相关的几段。
本周用固定字符长度 + overlap 的滑窗；智能切块（按标题/句子/语义）在第 7 周。
中文按字符切，不照搬英文按空格分词。
"""

DEFAULT_CHUNK_SIZE = 500
DEFAULT_OVERLAP = 50


def chunk_text(
    text: str,
    chunk_size: int = DEFAULT_CHUNK_SIZE,
    overlap: int = DEFAULT_OVERLAP,
) -> list[str]:
    """按字符数滑窗切块。

    overlap 让相邻块共享一段文字，避免关键句正好落在切分边界上。
    每个块返回前 strip，空白块丢弃；输入是空白文本时返回空列表（没有可索引内容）。
    """
    if chunk_size <= 0:
        raise ValueError("chunk_size 必须为正整数")
    if not 0 <= overlap < chunk_size:
        raise ValueError("overlap 必须满足 0 <= overlap < chunk_size")

    text = text.strip()
    if not text:
        return []

    step = chunk_size - overlap
    chunks: list[str] = []
    start = 0
    while start < len(text):
        end = start + chunk_size
        chunk = text[start:end].strip()
        if chunk:
            chunks.append(chunk)
        if end >= len(text):
            break
        start += step
    return chunks
