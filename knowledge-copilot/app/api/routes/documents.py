"""documents 资源的 REST 接口（第 4 周建，第 6 周接 RAG 离线索引）。

  GET    /api/v1/documents          我的文档（分页）
  POST   /api/v1/documents          新建并同步切块+embedding  -> 201
  GET    /api/v1/documents/{id}     详情
  PATCH  /api/v1/documents/{id}     局部更新（改正文会重新索引）
  DELETE /api/v1/documents/{id}     删除（同时清向量块）       -> 204

路由层只懂 HTTP：收查询参数/请求体、声明鉴权依赖、调 crud 与 ingest_service、
用 response_model 序列化；SQL 在 crud，切块/embedding 在 service。
全部接口 Depends(get_current_user)：没带合法 token 一律 401，绕不过。
属主身份只取自 token（user.id），请求体里塞 owner_id 会被 schema 忽略。
访问/改删别人的文档一律 404（不返回 403，避免泄露资源存在性）。

前端类比：这组 router 就像 react-router 里一张 /documents 资源路由表，
{document_id} 是路径参数；Page 信封对应前端列表分页组件的 dataSource+total。
"""

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app import crud, schemas
from app.api.deps import get_current_user, get_db
from app.core.errors import AppError
from app.models import User
from app.services.ingest_service import delete_document_index, ingest_document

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
