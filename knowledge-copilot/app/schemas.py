"""数据契约（Pydantic 模型）。

- HTTP 入口：FastAPI 用这些模型做运行时校验（非法入参自动 422）。
- 第 5 周起同样的机制还会用来约束 LLM 的结构化输出。

分层：routes 只碰这些 schema 和 HTTP；业务规则在 crud/services；
数据在数据库（第 4 周起）。
"""

from typing import Generic, Literal, TypeVar

from pydantic import BaseModel, ConfigDict, EmailStr, Field

# ---- 第 1 周的 echo -------------------------------------------------------


class EchoIn(BaseModel):
    # extra="ignore"：多传字段直接忽略
    model_config = ConfigDict(extra="ignore")

    message: str = Field(min_length=1, max_length=1000, description="要重复的文本")
    times: int = Field(default=1, ge=1, le=10, description="重复次数，1~10")


class EchoOut(BaseModel):
    reply: str
    request_id: str


class HelloOut(BaseModel):
    say: str
    request_id: str


# ---- 第 4 周：认证 ---------------------------------------------------------


class RegisterIn(BaseModel):
    model_config = ConfigDict(extra="ignore")

    email: EmailStr
    password: str = Field(min_length=8, max_length=128, description="至少 8 位")
    name: str = Field(min_length=1, max_length=100)


class LoginIn(BaseModel):
    model_config = ConfigDict(extra="ignore")

    email: EmailStr
    password: str = Field(min_length=1, max_length=128)


class TokenOut(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int = Field(description="有效期（秒）")


class UserOut(BaseModel):
    # from_attributes：允许从 ORM 模型实例直接序列化
    model_config = ConfigDict(from_attributes=True)

    id: int
    email: EmailStr
    name: str
    role: str


# ---- 第 4 周：documents（带属主，替代旧的内存 notes） ----------------------


class DocumentIn(BaseModel):
    """创建文档：注意没有 owner_id——属主只取自服务端验签后的 token。"""

    model_config = ConfigDict(extra="ignore")

    title: str = Field(min_length=1, max_length=200, description="标题，1~200 字")
    content: str = Field(default="", max_length=50000, description="正文")


class DocumentPatch(BaseModel):
    """局部更新：字段缺省/传 null 表示不改；同样不接受 owner_id。"""

    model_config = ConfigDict(extra="ignore")

    title: str | None = Field(default=None, min_length=1, max_length=200)
    content: str | None = Field(default=None, max_length=50000)


class DocumentOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    title: str
    content: str
    owner_id: int
    # 第 6 周：RAG 索引状态（processing/ready/failed）
    status: Literal["processing", "ready", "failed"]


# ---- 第 5 周：LLM 对话 -----------------------------------------------------


class ChatIn(BaseModel):
    """单轮对话入参。"""

    model_config = ConfigDict(extra="ignore")

    message: str = Field(min_length=1, max_length=8000, description="本轮提问")
    temperature: float | None = Field(default=None, ge=0, le=2)


class ChatOut(BaseModel):
    answer: str
    model: str
    finish_reason: str
    prompt_tokens: int
    completion_tokens: int
    # tiktoken 本地估算的输入 token（用于和真实 usage 对照建立直觉）
    estimated_prompt_tokens: int


class ConversationCreateIn(BaseModel):
    model_config = ConfigDict(extra="ignore")

    title: str | None = Field(default=None, min_length=1, max_length=200)


class ConversationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    title: str
    user_id: int


class ConversationMessageIn(BaseModel):
    """在某个会话里发一句话（多轮）。"""

    model_config = ConfigDict(extra="ignore")

    message: str = Field(min_length=1, max_length=8000)
    temperature: float | None = Field(default=None, ge=0, le=2)


class MessageOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    conversation_id: int
    role: str
    content: str
    prompt_tokens: int | None
    completion_tokens: int | None


class ConversationReplyOut(BaseModel):
    """多轮：返回存库后的用户消息与助手消息（含用量）。"""

    user_message: MessageOut
    assistant_message: MessageOut
    model: str
    finish_reason: str


class DocumentTagsRequest(BaseModel):
    """给一段文本生成结构化标签的入参。"""

    model_config = ConfigDict(extra="ignore")

    content: str = Field(min_length=1, max_length=20000, description="要打标签的文本")


class DocumentTags(BaseModel):
    """LLM 出参契约：同一份 Pydantic 模型既约束模型输出，也作为响应体返回。"""

    summary: str = Field(description="一句话中文摘要，不超过 30 字", max_length=30)
    tags: list[str] = Field(max_length=5, description="主题标签，最多 5 个")
    category: Literal["技术", "产品", "商务", "其他"]


# ---- 第 6 周：最小 RAG ----------------------------------------------------


class ChatMessage(BaseModel):
    role: str = Field(pattern="^(user|assistant)$")
    content: str = Field(min_length=1, max_length=4000)


class RagAskIn(BaseModel):
    model_config = ConfigDict(extra="ignore")

    question: str = Field(min_length=1, max_length=2000, description="针对我的文档的提问")
    # 第 7 周：可选的最近对话历史，用于把追问（「那它呢」）改写成完整问题
    history: list[ChatMessage] = Field(default_factory=list, max_length=6)


class RagSource(BaseModel):
    index: int
    doc_id: int
    title: str
    chunk_idx: int
    snippet: str
    section: str | None = None
    section_path: list[str] | None = None
    char_start: int | None = None
    # 检索过程分（观察/评估用）：向量距离越小越好，BM25/RRF 分越大越好
    distance: float | None = None
    keyword_score: float | None = None
    rrf_score: float | None = None


class RagAnswerOut(BaseModel):
    answer: str
    sources: list[RagSource]
    hit_count: int


T = TypeVar("T")


class Page(BaseModel, Generic[T]):  # noqa: UP046  Pydantic v2 要求显式 Generic 子类
    """所有列表接口复用的分页信封。"""

    items: list[T]
    total: int = Field(description="符合条件的总条数（用于算总页数）")
    skip: int
    limit: int
