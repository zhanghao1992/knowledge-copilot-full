"""文档解析（第 7 周）：把不同格式的上传文件解析成纯文本/Markdown 再切块。

本周主链路仍是粘贴文本，解析器先落地为可单测的纯函数，为第 10 周「上传文件」铺路：
- .md/.txt：直接读文本；
- .pdf：pymupdf（import 名 fitz）抽文本（扫描件是图片，需要 OCR，本周不碰）；
- .docx：python-docx 拼段落；
- 其他扩展名：明确报错，绝不把二进制当文本灌进索引。

重依赖（fitz/docx）惰性导入：纯 md/txt 路径和单测不需要安装/加载它们。
"""

from pathlib import Path


class UnsupportedFormat(ValueError):
    """上传了本项目暂不支持解析的文件格式。"""


def extract_text(path: str | Path) -> str:
    """按扩展名分发到对应解析器，返回抽出的文本。"""
    suffix = Path(path).suffix.lower()
    if suffix in {".md", ".markdown", ".txt"}:
        return _read_text(path)
    if suffix == ".pdf":
        return _read_pdf(path)
    if suffix == ".docx":
        return _read_docx(path)
    raise UnsupportedFormat(f"暂不支持的文件格式：{suffix or '无扩展名'}")


def _read_text(path: str | Path) -> str:
    # errors="replace"：个别坏字节不该让整篇文档索引失败
    return Path(path).read_text(encoding="utf-8", errors="replace")


def _read_pdf(path: str | Path) -> str:
    import pymupdf  # 旧版 import 名 fitz 已弃用

    parts: list[str] = []
    with pymupdf.open(path) as doc:
        for i, page in enumerate(doc):
            text = page.get_text().strip()
            if text:
                # 用页码小标题保留结构线索，切块时能进 section 溯源
                parts.append(f"## 第 {i + 1} 页\n{text}")
    return "\n\n".join(parts)


def _read_docx(path: str | Path) -> str:
    import docx

    document = docx.Document(str(path))
    parts: list[str] = []
    for para in document.paragraphs:
        text = para.text.strip()
        if not text:
            continue
        # Heading 样式提升为 Markdown 标题，结构化切块才认得章节边界
        style = (para.style.name or "") if para.style else ""
        if style.startswith("Heading"):
            level = "".join(ch for ch in style if ch.isdigit()) or "1"
            parts.append(f"{'#' * min(int(level), 6)} {text}")
        else:
            parts.append(text)
    return "\n\n".join(parts)
