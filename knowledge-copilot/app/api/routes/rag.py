"""RAG 在线问答接口（第 6 周）。

  POST /api/v1/rag/ask   基于「我的文档」回答：问题 embedding → owner 过滤检索 → LLM

属主隔离在向量检索层强制执行（where owner_id），跨用户文档搜不到。
"""

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app import schemas
from app.api.deps import get_current_user, get_db
from app.models import User
from app.services.llm import LLMClient, get_llm_client
from app.services.rag_service import answer_question

router = APIRouter(prefix="/rag", tags=["rag"])


@router.post("/ask", response_model=schemas.RagAnswerOut)
async def ask(
    body: schemas.RagAskIn,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    # 必须走 Depends：测试才能用 dependency_overrides 注入 FakeLLMClient
    llm: LLMClient = Depends(get_llm_client),
) -> dict:
    result = await answer_question(db, current_user, body.question, llm=llm)
    return result
