"""documents 资源的 REST 接口（第 4 周建，第 6 周接 RAG 离线索引，第 10 周加异步上传）。

  GET    /api/v1/documents                  我的文档（分页）
  POST   /api/v1/documents                  粘贴正文新建，同步索引      -> 201 ready
  POST   /api/v1/documents/upload           文件拖拽上传，后台索引      -> 202 processing
  GET    /api/v1/documents/{id}/status      轻量状态轮询（进度/失败原因）
  POST   /api/v1/documents/{id}/reindex     对已有正文重跑索引          -> 202
  GET    /api/v1/documents/{id}             详情
  PATCH  /api/v1/documents/{id}             局部更新（改正文会重新索引）
  DELETE /api/v1/documents/{id}             删除（同时清向量块）        -> 204

为什么两条创建路径并存：POST /documents 是 W4 起就被前端、工具 Agent 和
194 个测试钉住的「粘贴正文 → 立即 ready」契约；文件上传是 W10 才有的新场景，
让它走独立的 /upload + 202 语义，既做了真异步，也不用改任何旧调用方。

路由层只懂 HTTP：收查询参数/请求体、声明鉴权依赖、调 crud 与 ingest_service、
用 response_model 序列化；SQL 在 crud，切块/embedding 在 service。
全部接口 Depends(get_current_user)：没带合法 token 一律 401，绕不过。
属主身份只取自 token（user.id），请求体里塞 owner_id 会被 schema 忽略。
访问/改删别人的文档一律 404（不返回 403，避免泄露资源存在性）。

前端类比：这组 router 就像 react-router 里一张 /documents 资源路由表，
{document_id} 是路径参数；Page 信封对应前端列表分页组件的 dataSource+total。
"""

from pathlib import Path

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    File,
    Form,
    Query,
    UploadFile,
    status,
)
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app import crud, schemas
from app.api.deps import get_current_user, get_db
from app.core.errors import AppError
from app.db import get_session_factory
from app.models import DocumentStatus, User
from app.services.doc_loader import UnsupportedFormat
from app.services.ingest_service import (
    MAX_UPLOAD_BYTES,
    delete_document_index,
    ingest_document,
    process_uploaded_document,
    reindex_document_content,
    validate_upload,
)

router = APIRouter(prefix="/documents", tags=["documents"])


@router.get("", response_model=schemas.Page[schemas.DocumentOut])
async def list_documents(
    skip: int = Query(default=0, ge=0, description="跳过多少条"),
    limit: int = Query(default=20, ge=1, le=100, description="每页条数，1~100"),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict:
    """GET /api/v1/documents：分页列出「我的」文档，成功 200。

    查询参数 skip/limit（Query 已限范围，越界 422）；需登录否则 401。
    返回 Page[DocumentOut] 信封：items + total + skip + limit，
    类似前端列表分页的「当前页数据 + 总条数」。
    """
    items, total = await crud.document.list_for_user(db, current_user.id, skip, limit)
    return {"items": items, "total": total, "skip": skip, "limit": limit}


@router.post(
    "",
    response_model=schemas.DocumentOut,
    status_code=status.HTTP_201_CREATED,
)
async def create_document(
    body: schemas.DocumentIn,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> schemas.DocumentOut:
    """POST /api/v1/documents：新建文档并同步建索引，成功 201 返回 DocumentOut。

    需登录（401）；请求体非法 422。属主取 current_user.id，
    因此 A 永远无法把文档挂到 B 名下（不接受 body 自带 owner_id）。
    """
    # owner_id 用 current_user.id，body 里就算传了也被 extra=ignore 丢掉
    doc = await crud.document.create(
        db, current_user.id, title=body.title, content=body.content
    )
    # 第 6 周：同一事务内同步离线索引；失败整体回滚（文档不留 processing 残行）
    await ingest_document(db, doc)
    return schemas.DocumentOut.model_validate(doc)


# ---- 第 10 周后半轮：文件上传 → 202 + BackgroundTasks + 状态轮询 ------------


def _accepted(doc_id: int, title: str, message: str) -> schemas.DocumentAcceptedOut:
    """把刚落库的文档行包成 202 响应体（此刻状态一定是 processing）。

    只接基本类型：ORM 对象绑在已经关闭的短事务上，传进来容易变成游离实例。
    """

    return schemas.DocumentAcceptedOut(
        id=doc_id,
        title=title,
        status=DocumentStatus.PROCESSING,
        index_progress=0,
        poll_url=f"/api/v1/documents/{doc_id}/status",
        message=message,
    )


@router.post(
    "/upload",
    response_model=schemas.DocumentAcceptedOut,
    status_code=status.HTTP_202_ACCEPTED,
)
async def upload_document(
    background_tasks: BackgroundTasks,
    file: UploadFile = File(  # noqa: B008 FastAPI 的 Depends/File 就是要在默认值里调用
        ..., description=".md/.txt/.pdf/.docx，≤10MB"
    ),
    title: str | None = Form(default=None, max_length=200),
    current_user: User = Depends(get_current_user),
    session_factory: async_sessionmaker[AsyncSession] = Depends(get_session_factory),
) -> schemas.DocumentAcceptedOut:
    """POST /documents/upload：收下文件就立刻返 202，索引在后台跑。

    为什么是 202 而不是 201：201 的语义是「资源已创建完成」，可这里只创建了
    一行 status=processing 的占位记录，切块/embedding 还没做。前端拿到 202 后
    轮询 /status，看到 terminal=true 才停。

    事务边界（本轮最关键的坑，实测踩到 database is locked）：FastAPI 0.143 里
    get_db 这个 yield 依赖要等 BackgroundTasks 跑完才退出，请求级写事务会一直
    占着；后台任务用另一条连接 UPDATE 同一行必然撞锁。所以这条路由**完全不用**
    请求级 session，改用 session_factory 开短事务、显式提交后再排后台任务，
    后台看到的就是已提交的行。conftest 把这个工厂覆盖到了测试库。

    上传文件走 multipart（python-multipart 已在依赖里），解析交给 doc_loader：
    md/txt 直接读文本，pdf 走 pymupdf，docx 走 python-docx。
    """

    # 先读有上限的字节数：read(n) 最多取 n 字节，天然避免把超大文件全灌进内存
    payload = await file.read(MAX_UPLOAD_BYTES + 1)
    if len(payload) > MAX_UPLOAD_BYTES:
        raise AppError(
            "file_too_large",
            "文件超过 10 MB 上限",
            status.HTTP_413_CONTENT_TOO_LARGE,
        )
    try:
        filename = validate_upload(file.filename or "", len(payload))
    except UnsupportedFormat as exc:
        raise AppError("unsupported_file_format", str(exc), status.HTTP_400_BAD_REQUEST) from exc
    except ValueError as exc:
        raise AppError("invalid_upload", str(exc), status.HTTP_400_BAD_REQUEST) from exc

    # 标题缺省用文件名主干；两端都限 200 字，与 schemas.DocumentIn 对齐
    doc_title = (title or "").strip() or Path(filename).stem or "未命名文档"
    # 独立短事务：占位行在这里就提交，后台任务随后才能 UPDATE 它
    async with session_factory() as write_db, write_db.begin():
        doc = await crud.document.create(
            write_db, current_user.id, title=doc_title[:200], content=""
        )
        # 占位行显式标 processing + 0%，让「上传完还没索引」这件事在库里可见
        doc.status = DocumentStatus.PROCESSING
        doc.index_progress = 0
        doc.chunk_count = 0
        doc.index_error = None
        doc.source_filename = filename
        await write_db.flush()
        doc_id, saved_title = doc.id, doc.title

    # 只把不可变的基本类型传进后台任务：ORM 对象绑在已关闭的 session 上，
    # 传进去会 DetachedInstanceError；传 doc_id 让任务自己重查最稳。
    background_tasks.add_task(
        process_uploaded_document,
        doc_id,
        current_user.id,
        filename,
        payload,
        session_factory,
    )
    return _accepted(doc_id, saved_title, "文件已接收，正在后台解析与索引")


@router.get("/{document_id}/status", response_model=schemas.DocumentStatusOut)
async def get_document_status(
    document_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> schemas.DocumentStatusOut:
    """GET /documents/{id}/status：轮询专用的轻量响应，不返回正文。

    和 GET /documents/{id} 一样走 owner_id 隔离：问别人的 id 一律 404。
    terminal=true（ready/failed）时前端停轮询；processing 时按 poll_after_ms 续问。
    """

    doc = await crud.document.get_for_user(db, document_id, current_user.id)
    if doc is None:
        raise AppError("document_not_found", "文档不存在", status.HTTP_404_NOT_FOUND)
    terminal = doc.status in (DocumentStatus.READY, DocumentStatus.FAILED)
    return schemas.DocumentStatusOut(
        id=doc.id,
        status=doc.status,
        index_progress=doc.index_progress,
        chunk_count=doc.chunk_count,
        index_error=doc.index_error,
        source_filename=doc.source_filename,
        terminal=terminal,
        poll_after_ms=0 if terminal else 1200,
    )


@router.post(
    "/{document_id}/reindex",
    response_model=schemas.DocumentAcceptedOut,
    status_code=status.HTTP_202_ACCEPTED,
)
async def reindex_document(
    document_id: int,
    background_tasks: BackgroundTasks,
    current_user: User = Depends(get_current_user),
    session_factory: async_sessionmaker[AsyncSession] = Depends(get_session_factory),
) -> schemas.DocumentAcceptedOut:
    """POST /documents/{id}/reindex：对已有正文重跑索引（失败重试用）。

    failed 但正文为空（例如 PDF 解析失败）时返 400：没有内容可索引，
    重试一万次还是失败，应让用户重新上传或编辑补正文。
    与 /upload 一样用独立短事务，避免请求级写事务把后台任务锁住。
    """

    async with session_factory() as write_db, write_db.begin():
        doc = await crud.document.get_for_user(write_db, document_id, current_user.id)
        if doc is None:
            raise AppError("document_not_found", "文档不存在", status.HTTP_404_NOT_FOUND)
        if not doc.content.strip():
            raise AppError(
                "document_empty", "正文为空，请先编辑或重新上传文件", status.HTTP_400_BAD_REQUEST
            )
        doc.status = DocumentStatus.PROCESSING
        doc.index_progress = 0
        doc.chunk_count = 0
        doc.index_error = None
        await write_db.flush()
        doc_id, saved_title = doc.id, doc.title

    background_tasks.add_task(
        reindex_document_content, doc_id, current_user.id, session_factory
    )
    return _accepted(doc_id, saved_title, "已重新排队，正在后台重建索引")


@router.get("/{document_id}", response_model=schemas.DocumentOut)
async def get_document(
    document_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> schemas.DocumentOut:
    """GET /api/v1/documents/{document_id}：查单篇详情，成功 200。

    需登录（401）。文档不存在或不属于当前用户都返 404——
    故意不返 403：403 等于承认「这个 id 存在但不是你的」，会被枚举。
    """
    doc = await crud.document.get_for_user(db, document_id, current_user.id)
    if doc is None:
        # 不存在 与 是别人的 对外都表现为 404
        raise AppError("document_not_found", "文档不存在", status.HTTP_404_NOT_FOUND)
    return schemas.DocumentOut.model_validate(doc)


@router.patch("/{document_id}", response_model=schemas.DocumentOut)
async def patch_document(
    document_id: int,
    body: schemas.DocumentPatch,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> schemas.DocumentOut:
    """PATCH /api/v1/documents/{document_id}：局部更新，成功 200 返回更新后的文档。

    请求体 DocumentPatch 字段均可选（None 表示不改）。
    需登录（401）；不存在/越权统一 404；入参非法 422。
    """
    doc = await crud.document.update_for_user(
        db,
        document_id,
        current_user.id,
        title=body.title,
        content=body.content,
    )
    if doc is None:
        raise AppError("document_not_found", "文档不存在", status.HTTP_404_NOT_FOUND)
    # 正文变了语义就变了，必须用新内容重新切块+embedding（标题改动不影响检索内容，
    # 但重新索引成本低且能保证幂等，本周统一重灌）
    await ingest_document(db, doc)
    return schemas.DocumentOut.model_validate(doc)


@router.delete("/{document_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_document(
    document_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> None:
    """DELETE /api/v1/documents/{document_id}：删除文档，成功 204 无响应体。

    需登录（401）；不存在或不属于当前用户统一 404。
    关系行随事务提交，向量索引由 service 单独清理。
    """
    ok = await crud.document.delete_for_user(db, document_id, current_user.id)
    if not ok:
        raise AppError("document_not_found", "文档不存在", status.HTTP_404_NOT_FOUND)
    # 关系行由事务提交；向量块在 Chroma 里不受该事务管理，先删（幂等），
    # 若事务最终回滚会留下缺向量的文档——本周同步路径下删除几乎不会失败。
    await delete_document_index(document_id)
