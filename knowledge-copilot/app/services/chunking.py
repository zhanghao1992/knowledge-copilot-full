"""文档切块（第 6 周朴素滑窗 → 第 7 周结构化父子分块）。

为什么切：模型上下文有限、整文档塞进去贵且稀释重点；切成小块才能只取和问题相关的几段。

本周升级为「尊重结构」的父子分块（small-to-big）：
- 先按 Markdown 标题（#/##…）切成一节一节；节太大再按段落拆，段落还长才退回字符滑窗，
  尽量不把一个小节腰斩。
- 「子块」小而聚焦 → 入库做精准检索；「父块」是它所属的整节 → 命中后喂给 LLM，
  保证答案上下文完整。等于「用小块定位、用大块阅读」。
- 切分时就把元数据（章节名、父标题链、字符位置）带全：引用溯源事后补很痛苦。

中文按字符切，不照搬英文按空格分词。
"""

import re
from dataclasses import dataclass, field

# W6 默认值保留：固定字符滑窗
DEFAULT_CHUNK_SIZE = 500
DEFAULT_OVERLAP = 50

# W7 结构化切块默认值
DEFAULT_MAX_SECTION_CHARS = 800  # 节不超过它就整节当一个子块
DEFAULT_MAX_PARAGRAPH_CHARS = 400
_HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*$")


def chunk_text(
    text: str,
    chunk_size: int = DEFAULT_CHUNK_SIZE,
    overlap: int = DEFAULT_OVERLAP,
) -> list[str]:
    """按字符数滑窗切块（W6 朴素策略，保留作降级手段与 eval 对照）。

    overlap 让相邻块共享一段文字，避免关键句正好落在切分边界上。
    每个块返回前 strip，空白块丢弃；输入是空白文本时返回空列表（没有可索引内容）。
    """
    # 显式校验参数：overlap >= chunk_size 会让步长 <= 0，滑窗原地踏步死循环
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


# ---------- 第 7 周：结构化切块 ----------------------------------------------


@dataclass(frozen=True)
class Section:
    """解析出的一个文档小节（标题 + 正文 + 在标题树中的路径）。"""

    title: str
    level: int  # 1~6 对应 # 到 ######；0 表示标题前的「开头」节
    body: str
    # 父标题链，含本节标题，如 ["员工手册", "第二章 考勤", "年假制度"]
    section_path: list[str] = field(default_factory=list)

    @property
    def full_text(self) -> str:
        """父块文本：带上标题行，喂给 LLM 时保留结构上下文。"""
        if self.level == 0:
            return self.body.strip()
        return f"{'#' * self.level} {self.title}\n{self.body.strip()}".strip()


@dataclass(frozen=True)
class Chunk:
    """一个用于检索的子块，附它所属的父块（整节）与溯源元数据。"""

    text: str  # 子块：入库做向量/BM25 检索
    parent_text: str  # 父块：整节原文，命中后喂 LLM
    section: str  # 直接所属小节标题
    section_path: list[str]  # 完整标题链（章 > 节 > 小节）
    chunk_idx: int  # 文档内子块全局序号
    char_start: int  # 子块在【本节正文】中的字符偏移
    parent_key: str  # 同一节的子块共享，喂 LLM 时按它去重


def parse_markdown(text: str) -> list[Section]:
    """按 ATX 标题（# … ######）把 Markdown 切成 Section 列表。

    维护一个标题栈来记录父标题链：遇到 level 更小/相等的标题就弹栈。
    第一个标题之前的正文归入 level=0 的「开头」节，保证不丢内容。
    """
    sections: list[Section] = []
    stack: list[tuple[int, str]] = []  # 当前标题祖先链 [(level, title)]
    cur_title = "开头"
    cur_level = 0
    cur_lines: list[str] = []

    def flush() -> None:
        """把累积中的当前小节落进 sections；空的开头段直接跳过。"""
        body = "\n".join(cur_lines).strip()
        if not body and cur_level == 0:
            return  # 开头没有实质内容就不留空节
        path = [t for _, t in stack]
        sections.append(
            Section(title=cur_title, level=cur_level, body=body, section_path=path)
        )

    for line in text.splitlines():
        m = _HEADING_RE.match(line)
        if m:
            flush()
            cur_lines = []
            level = len(m.group(1))
            cur_title = m.group(2).strip()
            cur_level = level
            # 弹出栈中不比当前标题高的层级，再压入当前标题
            while stack and stack[-1][0] >= level:
                stack.pop()
            stack.append((level, cur_title))
        else:
            cur_lines.append(line)
    flush()
    return sections


def _pack_section(
    section: Section,
    *,
    sec_idx: int,
    max_paragraph_chars: int,
    chunk_size: int,
    overlap: int,
) -> list[Chunk]:
    """把一个节切成子块：短节整节一块；长节按段落聚合，超长段落退回字符滑窗。

    返回的每个子块都带 char_start（在本节 body 中的字符偏移）。
    """
    parent = section.full_text

    def make_chunk(sub: str, start: int, idx: int) -> Chunk:
        """构造一个子块；parent_text/小节路径由外层固定，子块只填自身文本与定位信息。"""
        return Chunk(
            text=sub,
            parent_text=parent,
            section=section.title,
            section_path=list(section.section_path),
            chunk_idx=idx,
            char_start=start,
            parent_key=f"sec-{sec_idx}",
        )

    # 长节：先拆段落（空行优先，超长段落退回字符滑窗），再把段落贪心打包进窗口
    units = _split_to_units(section.body, chunk_size, overlap)

    # 贪心装箱：按原文顺序往当前窗口塞段落，塞不下就封口开新窗口
    chunks: list[Chunk] = []
    buf = ""
    buf_start = 0
    for unit_text, unit_start in units:
        if not buf:
            buf, buf_start = unit_text, unit_start
        elif len(buf) + 1 + len(unit_text) <= chunk_size:  # +1 是中间的换行符
            buf = f"{buf}\n{unit_text}"
        else:
            chunks.append(make_chunk(buf, buf_start, len(chunks)))
            buf, buf_start = unit_text, unit_start
    if buf:
        chunks.append(make_chunk(buf, buf_start, len(chunks)))
    return chunks


def _split_to_units(body: str, chunk_size: int, overlap: int) -> list[tuple[str, int]]:
    """把节正文拆成不超过 chunk_size 的最小单元 (文本, 在 body 中的偏移)。

    顺序：空行分段 → 段落还超 chunk_size 就按字符滑窗降级。
    用游标在原 body 上顺序定位，保证 char_start 准确（不用会歧义的 str.find）。
    """
    units: list[tuple[str, int]] = []
    cursor = 0
    paragraphs = re.split(r"\n\s*\n", body)
    for para in paragraphs:
        if not para.strip():
            cursor += len(para) + 2
            continue
        start = body.index(para, cursor)
        cursor = start + len(para)
        if len(para) <= chunk_size:
            units.append((para.strip(), start))
        else:
            # 超长段落：退回 W6 的字符滑窗，窗的位置按步长复算
            step = chunk_size - overlap
            pos = 0
            while pos < len(para):
                piece = para[pos : pos + chunk_size].strip()
                if piece:
                    units.append((piece, start + pos))
                if pos + chunk_size >= len(para):
                    break
                pos += step
        cursor += 2  # 被 split 吃掉的分隔符长度（近似，下一段用 index 重新锚定）
    return units


def split_sections(
    text: str,
    *,
    max_section_chars: int = DEFAULT_MAX_SECTION_CHARS,
    max_paragraph_chars: int = DEFAULT_MAX_PARAGRAPH_CHARS,
    chunk_size: int = DEFAULT_CHUNK_SIZE,
    overlap: int = DEFAULT_OVERLAP,
) -> list[Chunk]:
    """完整结构化切块：Markdown 标题 → 节 → 子块（chunk_idx 在文档内全局连续）。"""
    sections = parse_markdown(text)
    chunks: list[Chunk] = []
    for sec_idx, section in enumerate(sections):
        if len(section.full_text) <= max_section_chars:
            # 短节：整节一个子块，父子重合，零额外开销
            parent = section.full_text
            chunks.append(
                Chunk(
                    text=parent,
                    parent_text=parent,
                    section=section.title,
                    section_path=list(section.section_path),
                    chunk_idx=len(chunks),
                    char_start=0,
                    parent_key=f"sec-{sec_idx}",
                )
            )
        else:
            local = _pack_section(
                section,
                sec_idx=sec_idx,
                max_paragraph_chars=max_paragraph_chars,
                chunk_size=chunk_size,
                overlap=overlap,
            )
            for c in local:
                chunks.append(
                    Chunk(
                        text=c.text,
                        parent_text=c.parent_text,
                        section=c.section,
                        section_path=c.section_path,
                        chunk_idx=len(chunks),
                        char_start=c.char_start,
                        parent_key=c.parent_key,
                    )
                )
    return chunks


# 模块级语义别名：业务层主要用这个入口
def structure_text(
    text: str,
    *,
    max_section_chars: int = DEFAULT_MAX_SECTION_CHARS,
    max_paragraph_chars: int = DEFAULT_MAX_PARAGRAPH_CHARS,
    chunk_size: int = DEFAULT_CHUNK_SIZE,
    overlap: int = DEFAULT_OVERLAP,
) -> list[Chunk]:
    """把一份文档切成带父子关系与元数据的 Chunk 列表；空白文档返回 []。"""
    if not text or not text.strip():
        return []
    return split_sections(
        text,
        max_section_chars=max_section_chars,
        max_paragraph_chars=max_paragraph_chars,
        chunk_size=chunk_size,
        overlap=overlap,
    )
