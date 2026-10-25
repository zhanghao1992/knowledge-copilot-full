"""第 7 周：结构化切块（父子分块）测试。

核心概念：
- 「子块」小而聚焦，用于精准命中；「父块」是它所属的整节，命中后喂给 LLM 保证上下文完整。
- 结构优先：先按 Markdown 标题（#/##）切节，节太大再按段落、再按字符滑窗兜底，
  尽量不把一个小节腰斩。
- 元数据在切分时就必须齐全（引用溯源事后补很痛苦）。
"""

from app.services import chunking
from app.services.chunking import Chunk, parse_markdown, split_sections

# ---------- 标题层级解析 ----------


def test_parse_markdown_splits_h1_sections():
    text = "# 第一章 年假\n年假有十二天。\n# 第二章 报销\n报销要发票。"
    sections = parse_markdown(text)
    assert [s.title for s in sections] == ["第一章 年假", "第二章 报销"]
    assert sections[0].level == 1
    assert "年假有十二天" in sections[0].body


def test_parse_markdown_mixed_h1_h2_parent_titles_chain():
    """### 小节的父标题链要带上所在的章/节名（引用溯源用）。"""
    text = (
        "# 员工手册\n"
        "## 第二章 考勤\n"
        "### 年假制度\n"
        "入职满一年有十二天年假。"
    )
    sections = parse_markdown(text)
    last = sections[-1]
    assert last.title == "年假制度"
    assert last.section_path == ["员工手册", "第二章 考勤", "年假制度"]


def test_parse_markdown_text_before_first_heading_gets_default_section():
    """开头没标题的正文归到「开头」节，不丢内容。"""
    sections = parse_markdown("一段没有标题的开场白。\n# 正式章节\n正文。")
    assert sections[0].title == "开头"
    assert "开场白" in sections[0].body


def test_split_sections_falls_back_to_paragraph_then_window():
    """一个节远超最大字符数时：先按段落拆，再不够就字符滑窗，而不是硬截断。"""
    # 单个节、无标题、多段落、每段都很长
    para = "这是一个非常长的段落内容用于测试降级切分。" * 30  # ~480 字
    text = para + "\n\n" + para
    chunks = split_sections(text, max_section_chars=300, max_paragraph_chars=200,
                            chunk_size=150, overlap=20)
    assert len(chunks) > 2
    # 所有小块拼起来应覆盖原文的绝大部分内容（边界 strip 造成的损失可接受）
    joined = "".join(c.text for c in chunks)
    assert "非常长的段落" in joined
    # 没有任何块超过硬上限（重叠也不能超）
    assert all(len(c.text) <= 150 for c in chunks)


# ---------- 父子分块 ----------


def test_parent_child_chunks_small_for_retrieval_big_for_reading():
    text = (
        "# 年假制度\n"
        + "入职满一年每年享有十二天带薪年假，可拆分使用。" * 20  # 让本节足够大
    )
    chunks = chunking.structure_text(text, max_section_chars=200, chunk_size=120, overlap=20)
    assert len(chunks) >= 2
    # 每个子块都带回父块（整节原文）与章节元数据
    for c in chunks:
        assert isinstance(c, Chunk)
        assert c.text
        assert c.parent_text and len(c.parent_text) >= len(c.text)
        assert c.section == "年假制度"
        assert c.chunk_idx >= 0
    # 同节子块共享同一个父块（喂 LLM 时按 parent 去重，不重复塞）
    assert {c.parent_key for c in chunks} == {chunks[0].parent_key}
    # 子块序号连续
    assert [c.chunk_idx for c in chunks] == list(range(len(chunks)))


def test_short_section_is_one_chunk_parent_equals_text():
    """很短的节：一个子块就是整节，父块 == 子块（父子重合时没有额外开销）。"""
    chunks = chunking.structure_text("# 报销\n报销必须附发票。")
    assert len(chunks) == 1
    c = chunks[0]
    assert c.text == c.parent_text
    assert c.char_start == 0


def test_chunk_metadata_indices_and_offsets():
    text = "# 甲\n" + "甲节内容。" * 40 + "\n# 乙\n乙节内容。"
    chunks = chunking.structure_text(text, max_section_chars=100, chunk_size=80, overlap=10)
    titles = {c.section for c in chunks}
    assert titles == {"甲", "乙"}
    # char_start 指向该块在【父节正文】中的字符位置，且非首块 > 0
    jia = [c for c in chunks if c.section == "甲"]
    assert jia[0].char_start == 0
    assert any(c.char_start > 0 for c in jia)


def test_blank_text_returns_no_chunks():
    assert chunking.structure_text("   \n\n  ") == []


def test_old_chunk_text_api_still_works():
    """W6 的固定滑窗切块函数保留（eval/兼容），行为不变。"""
    out = chunking.chunk_text("abcdefghij", chunk_size=4, overlap=2)
    assert out == ["abcd", "cdef", "efgh", "ghij"]
