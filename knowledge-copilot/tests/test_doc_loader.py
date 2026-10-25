"""第 7 周：文档解析测试（按扩展名把上传内容解析成纯文本/Markdown）。

本周只有「粘贴文本/Markdown」主链路，解析器先做成纯函数并覆盖：
- .md/.txt：原样返回（编码错误不炸，用 replace 容错）；
- .pdf：pymupdf（import 名 fitz）抽文本，用依赖注入避免测试依赖真 PDF；
- .docx：python-docx 同理；
- 不支持的扩展名给明确错误（而不是把二进制当文本灌进索引）。
"""

import pytest

from app.services.doc_loader import UnsupportedFormat, extract_text


def test_markdown_and_txt_passthrough(tmp_path):
    md = tmp_path / "a.md"
    md.write_text("# 标题\n正文", encoding="utf-8")
    assert extract_text(str(md)) == "# 标题\n正文"

    txt = tmp_path / "b.txt"
    txt.write_text("纯文本", encoding="utf-8")
    assert extract_text(str(txt)) == "纯文本"


def test_unknown_extension_raises(tmp_path):
    f = tmp_path / "a.xlsx"
    f.write_bytes(b"fake")
    with pytest.raises(UnsupportedFormat):
        extract_text(str(f))


def test_pdf_reader_is_pluggable(tmp_path, monkeypatch):
    pdf = tmp_path / "a.pdf"
    pdf.write_bytes(b"%PDF-1.4 fake")

    from app.services import doc_loader

    monkeypatch.setattr(doc_loader, "_read_pdf", lambda p: "PDF 解析内容")
    assert extract_text(str(pdf)) == "PDF 解析内容"


def test_docx_reader_is_pluggable(tmp_path, monkeypatch):
    docx = tmp_path / "a.docx"
    docx.write_bytes(b"fake zip")
    from app.services import doc_loader

    monkeypatch.setattr(doc_loader, "_read_docx", lambda p: "DOCX 段落")
    assert extract_text(str(docx)) == "DOCX 段落"
