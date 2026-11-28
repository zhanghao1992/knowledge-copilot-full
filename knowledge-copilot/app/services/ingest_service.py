"""离线索引（RAG 两段式的第一段）：文档 → 结构化切块 → embedding → 向量库 + BM25。

第 7 周升级：
- 切块从 W6 朴素字符滑窗换成 structure_text：按 Markdown 标题切节，产出
  「子块（精准检索）+ 父块整节（喂 LLM）」和齐全的溯源元数据；
- 双写：子块文本同时进向量库与 BM25 关键词索引（混合检索的两路召回），
  父块只进 BM25 语料（向量库 metadata 不收长文本）。
- 两个存储都不参与关系库事务，失败语义仍沿用 W6：ingest 抛异常则调用方
  回滚关系行，向量/索引侧的幂等重灌保证重试不会残留翻倍。

第 10 周后半轮：新增「文件上传 → BackgroundTasks 真异步」链路，
但**粘贴正文的 POST/PATCH 仍走原来的同步 ingest_document**：那条链路已被
W1–W9 的接口契约和 194 个测试钉住，不为一个新场景破坏旧行为（见 routes/documents.py）。

异步链路的关键是事务边界：BackgroundTasks 在响应发出之后才执行，此时
get_db 的请求级 session 已经关闭（FastAPI >=0.106 先退出 yield 依赖），
所以后台任务必须自己用 session_factory 开**独立短事务**。每完成一个阶段就
提交一次，轮询连接才看得到进度；否则用户永远只看到 0% → 100% 两帧。
第 12 周换 ARQ/Celery 时，这里拆成独立 worker 即可，函数签名不用变。
"""

from __future__ import annotations

import asyncio
import logging
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app import crud
from app.models import Document, DocumentStatus
from app.services.chunking import structure_text
from app.services.doc_loader import UnsupportedFormat, extract_text
from app.services.embedding import get_embedding_client
from app.services.keyword_index import get_keyword_index
from app.services.vector_store import get_vector_store

logger = logging.getLogger(__name__)

# 上传限制：与 schemas.DocumentIn.content 的 50000 字上限对齐；
# 二进制 PDF/docx 允许到 10 MB（解析出的文本仍受 50000 字上限约束）。
MAX_UPLOAD_BYTES = 10 * 1024 * 1024
MAX_CONTENT_CHARS = 50_000
ALLOWED_SUFFIXES = {".md", ".markdown", ".txt", ".pdf", ".docx"}

# 独立短事务工厂类型；做成参数是为了测试能把 SQLite 工厂注入进来。
SessionFactory = async_sessionmaker[AsyncSession]


async def ingest_document(db: AsyncSession, doc: Document) -> int:
    """对一个已 flush（有 id）的文档执行结构化切块 + 双写索引。返回子块数。

    参数：db 为请求级异步会话；doc 必须已 flush（拿到主键 id），因为
    向量库与 BM25 都用 doc_id 关联关系库行。异常会向上抛，由调用方
    回滚关系库状态；两侧存储的 upsert 都是「先删后插」幂等的，可安全重试。
    """
    # 先置 PROCESSING 并 flush：前端列表能看到「处理中」，也为先落状态再干活
    doc.status = DocumentStatus.PROCESSING
    await db.flush()

    # RAG 离线段流水线（可类比前端 compose：每阶段的输出喂给下一阶段）：
    # 原文 -> structure_text(父子切块) -> aembed_texts(向量化) -> 双写两个索引
    chunks = structure_text(doc.content)
    texts = [c.text for c in chunks]
    embedder = get_embedding_client()
    store = get_vector_store()
    keyword = get_keyword_index()

    # 空文档不调模型（LocalBGE 对空列表也短路，这里省一次事件循环调度）
    embeddings = await embedder.aembed_texts(texts) if texts else []

    # 溯源元数据：向量库存标量（section_path 序列化为分隔字符串）
    vector_metas = [
        {
            "chunk_idx": c.chunk_idx,
            "section": c.section,
            "section_path": c.section_path,
            "char_start": c.char_start,
        }
        for c in chunks
    ]
    # BM25 语料额外持有父块整节原文，供命中后查表喂 LLM
    keyword_metas = [
        {
            "chunk_idx": c.chunk_idx,
            "section": c.section,
            "parent_text": c.parent_text,
        }
        for c in chunks
    ]

    store.upsert_document(
        doc_id=doc.id,
        owner_id=doc.owner_id,
        chunks=texts,
        embeddings=embeddings,
        metadatas=vector_metas,
    )
    keyword.upsert_document(
        doc_id=doc.id,
        owner_id=doc.owner_id,
        chunks=texts,
        metadatas=keyword_metas,
    )

    doc.status = DocumentStatus.READY
    await db.flush()
    return len(chunks)


async def delete_document_index(doc_id: int) -> None:
    """删文档时同步清掉两边的子块，避免孤儿数据被检索到。"""
    get_vector_store().delete_document(doc_id)
    get_keyword_index().delete_document(doc_id)


# ---- 第 10 周后半轮：BackgroundTasks 真异步 ingest -------------------------


def validate_upload(filename: str, size: int) -> str:
    """上传前置校验（纯函数，路由在落库前调用，避免给非法文件建脏行）。

    返回清洗后的文件名（只取 basename，挡掉 ../../ 之类的路径穿越）。
    扩展名不支持 / 文件过大时抛 ValueError，由路由翻译成 400 / 413。
    """

    name = Path(filename or "").name
    suffix = Path(name).suffix.lower()
    if suffix not in ALLOWED_SUFFIXES:
        raise UnsupportedFormat(
            f"仅支持 {', '.join(sorted(ALLOWED_SUFFIXES))}，收到：{suffix or '无扩展名'}"
        )
    if size <= 0:
        raise ValueError("文件是空的")
    if size > MAX_UPLOAD_BYTES:
        raise ValueError(f"文件超过 {MAX_UPLOAD_BYTES // 1024 // 1024} MB 上限")
    return name


def parse_upload(filename: str, payload: bytes) -> str:
    """把上传字节解析成正文（同步、CPU 密集，调用方丢进线程池）。

    解析器按扩展名分发，必须落临时文件：pymupdf / python-docx 都只吃路径，
    不接受裸字节流。TemporaryDirectory 退出即删，不把用户文件留在服务器磁盘。
    """

    name = Path(filename).name
    with tempfile.TemporaryDirectory(prefix="kc-upload-") as tmp_dir:
        path = Path(tmp_dir) / name
        path.write_bytes(payload)
        text = extract_text(path)
    if not text.strip():
        raise ValueError("没能从文件里抽出文本（扫描版 PDF 需要 OCR）")
    if len(text) > MAX_CONTENT_CHARS:
        raise ValueError(f"解析出的正文 {len(text)} 字，超过 {MAX_CONTENT_CHARS} 字上限")
    return text


async def _update_state(
    session_factory: SessionFactory,
    doc_id: int,
    owner_id: int,
    **fields: Any,
) -> bool:
    """用独立短事务更新索引状态；每调用一次就提交一次，轮询立即可见。

    WHERE 仍带 owner_id：后台任务虽然由本进程发起，也不能绕开属主隔离。
    返回 False 表示文档在处理期间被删掉了，调用方应直接收工。
    """

    async with session_factory() as db, db.begin():
        doc = await crud.document.get_for_user(db, doc_id, owner_id)
        if doc is None:
            return False
        for key, value in fields.items():
            setattr(doc, key, value)
        await db.flush()
    return True


async def _mark_failed(
    session_factory: SessionFactory,
    doc_id: int,
    owner_id: int,
    reason: str,
) -> None:
    """把后台失败写进库，而不是只打日志——前端轮询才能显示 failed。

    失败原因截断到 500 字：模型/驱动异常里可能带很长的堆栈或上游内容，
    既没必要展示，也不该把内部细节原样吐给浏览器。
    """

    await _update_state(
        session_factory,
        doc_id,
        owner_id,
        status=DocumentStatus.FAILED,
        index_error=reason[:500],
    )
    try:
        # 索引可能写了一半；两个存储的 delete 都是幂等的，留孤儿块比多删更糟
        await delete_document_index(doc_id)
    except Exception:  # noqa: BLE001 清理失败不能盖掉真正的失败原因
        logger.exception("cleanup partial index failed: doc=%s", doc_id)


async def _run_index(
    session_factory: SessionFactory,
    doc_id: int,
    owner_id: int,
) -> None:
    """切块 + embedding + 双写索引，并把结果写回状态列。

    分三次提交：50%（开始索引）→ ingest_document → 100%（ready + 块数）。
    进度必须由**已提交**的事务承载，否则轮询连接看不到中间态。
    """

    try:
        alive = await _update_state(
            session_factory,
            doc_id,
            owner_id,
            status=DocumentStatus.PROCESSING,
            index_progress=50,
            index_error=None,
            chunk_count=0,
        )
        if not alive:
            return
        async with session_factory() as db, db.begin():
            doc = await crud.document.get_for_user(db, doc_id, owner_id)
            if doc is None:  # 竞态：两次事务之间用户把文档删了
                return
            count = await ingest_document(db, doc)  # 内部把 status 置 ready
            doc.index_progress = 100
            doc.chunk_count = count
            doc.index_error = None
            await db.flush()
        logger.info("background ingest done: doc=%s chunks=%s", doc_id, count)
    except Exception as exc:  # noqa: BLE001 后台任务没有上层可抛，必须自己落 failed
        logger.exception("background ingest failed: doc=%s", doc_id)
        await _mark_failed(session_factory, doc_id, owner_id, f"{type(exc).__name__}: {exc}")


async def process_uploaded_document(
    doc_id: int,
    owner_id: int,
    filename: str,
    payload: bytes,
    session_factory: SessionFactory,
    *,
    parse_fn: Callable[[str, bytes], str] | None = None,
) -> None:
    """BackgroundTasks 入口：解析文件 → 写正文 → 走 _run_index。

    parse_fn 可注入，方便单测模拟解析失败；生产默认 parse_upload。
    解析放 to_thread：pymupdf / docx 是同步 CPU 密集代码，直接在事件循环里
    跑会把同一进程内的 SSE 连接全卡住（这正是"真异步"容易漏掉的一层）。
    """

    parser = parse_fn or parse_upload
    try:
        text = await asyncio.to_thread(parser, filename, payload)
    except Exception as exc:  # noqa: BLE001 解析失败也要落成 failed 行
        logger.exception("parse upload failed: doc=%s file=%s", doc_id, filename)
        reason = f"解析失败：{type(exc).__name__}: {exc}"
        await _mark_failed(session_factory, doc_id, owner_id, reason)
        return
    alive = await _update_state(
        session_factory,
        doc_id,
        owner_id,
        content=text,
        index_progress=20,
        index_error=None,
    )
    if alive:
        await _run_index(session_factory, doc_id, owner_id)


async def reindex_document_content(
    doc_id: int,
    owner_id: int,
    session_factory: SessionFactory,
) -> None:
    """重试入口：对已有正文重跑索引（failed / ready 都可用，无需重传文件）。"""

    alive = await _update_state(
        session_factory,
        doc_id,
        owner_id,
        status=DocumentStatus.PROCESSING,
        index_progress=10,
        index_error=None,
        chunk_count=0,
    )
    if alive:
        await _run_index(session_factory, doc_id, owner_id)
