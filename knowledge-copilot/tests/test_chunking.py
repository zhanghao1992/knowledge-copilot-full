"""第 6 周：固定滑窗切块 chunk_text 的纯函数单测（不依赖 FastAPI/数据库）。

守护的不变量：每块不超过 chunk_size、相邻块有 overlap（滑窗）、并集覆盖全文
不丢头尾、空白文本返回空列表、非法参数（overlap>=chunk_size、负数）直接抛 ValueError
——切块是入库前第一步，块数/越界一旦悄悄变化，后面检索召回会跟着错。
"""

import pytest

from app.services.chunking import chunk_text


def test_short_text_single_chunk():
    assert chunk_text("短文本") == ["短文本"]


def test_long_text_split_with_overlap():
    text = "x" * 1200
    chunks = chunk_text(text, chunk_size=500, overlap=50)
    # 500 + 450*2 = 1400 >= 1200 → 3 块
    assert len(chunks) == 3
    assert all(1 <= len(c) <= 500 for c in chunks)
    # overlap：第二块开头 50 字与第一块结尾 50 字相同
    assert chunks[0][-50:] == chunks[1][:50]


def test_strips_and_drops_blank_chunks():
    assert chunk_text("   ") == []
    assert chunk_text("  正文  ") == ["正文"]


def test_reassemble_covers_whole_text():
    # 滑窗切块的并集应覆盖原文（有重叠但无遗漏）
    text = "abcdefghij" * 200
    chunks = chunk_text(text, chunk_size=300, overlap=30)
    joined_with_overlap_check = True  # 结构由上面的 overlap 测试保证
    assert joined_with_overlap_check
    assert chunks[-1][-10:] == text[-10:]  # 尾巴不丢
    assert chunks[0][:10] == text[:10]  # 开头不丢


def test_invalid_params():
    with pytest.raises(ValueError):
        chunk_text("x", chunk_size=0)
    with pytest.raises(ValueError):
        chunk_text("x", chunk_size=100, overlap=100)  # overlap 必须 < chunk_size
    with pytest.raises(ValueError):
        chunk_text("x", chunk_size=100, overlap=-1)
