"""数据契约（Pydantic 模型）：API 边界上的「形状 + 校验」定义。

- HTTP 入口：FastAPI 用这些模型做运行时校验（非法入参自动 422）。
- 第 5 周起同样的机制还会用来约束 LLM 的结构化输出。

前端类比：相当于用 Zod 写的 z.object({...}) 运行时校验 schema——TypeScript
interface 只在编译期给人看，Pydantic/Zod 会在运行时真的校验请求数据，并顺带生成
/api/docs 的接口文档。命名约定：XxxIn 是请求体，XxxOut 是响应体，二者分开定义，
避免把内部字段（如 hashed_password）意外序列化给前端。

分层：routes 只碰这些 schema 和 HTTP；业务规则在 crud/services；
数据在数据库（第 4 周起）。schema 描述「接口收发什么」，ORM 模型描述「表里存什么」，
两套模型刻意分开（类比前端 DTO 与后端实体不共用一个类型）。
"""

from typing import Any, Generic, Literal, TypeVar

from pydantic import BaseModel, ConfigDict, EmailStr, Field

# ---- 第 1 周的 echo -------------------------------------------------------


class EchoIn(BaseModel):
    """第 1 周 echo 接口的请求体。"""

    # extra="ignore"：多传字段直接忽略
    model_config = ConfigDict(extra="ignore")

    message: str = Field(min_length=1, max_length=1000, description="要重复的文本")
    times: int = Field(default=1, ge=1, le=10, description="重复次数，1~10")


class EchoOut(BaseModel):
    """echo 接口响应：重复后的文本 + 用于链路追踪的请求 id。"""

    reply: str
    request_id: str


class HelloOut(BaseModel):
    """hello 接口响应（最小连通性验证用）。"""

    say: str
    request_id: str


# ---- 第 4 周：认证 ---------------------------------------------------------


class RegisterIn(BaseModel):
    """注册请求体：密码在这里只做长度校验，哈希在服务层完成。"""

    model_config = ConfigDict(extra="ignore")

    # EmailStr 依赖邮箱校验库，格式非法直接 422
    email: EmailStr
    password: str = Field(min_length=8, max_length=128, description="至少 8 位")
    name: str = Field(min_length=1, max_length=100)


class LoginIn(BaseModel):
    """登录请求体。"""

    model_config = ConfigDict(extra="ignore")

    email: EmailStr
    password: str = Field(min_length=1, max_length=128)


class TokenOut(BaseModel):
    """登录/注册成功后下发的 JWT 响应；前端按 OAuth2 惯例放到 Authorization 头。"""

    access_token: str
    token_type: str = "bearer"
    expires_in: int = Field(description="有效期（秒）")


class UserOut(BaseModel):
    """对外暴露的用户信息：刻意不含 hashed_password，防止凭证随响应外泄。"""

    # from_attributes：允许从 ORM 模型实例直接序列化（自动读同名属性，不必手工拼 dict）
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
    """文档响应体：owner_id 由服务端填充后回显，入参里永远不接受它。"""

    model_config = ConfigDict(from_attributes=True)

    id: int
    title: str
    content: str
    owner_id: int
    # 第 6 周：RAG 索引状态（processing/ready/failed）
    # Literal 在响应侧再约束一次取值，非法状态无法被序列化出去
    status: Literal["processing", "ready", "failed"]
    # 第 10 周后半轮：异步索引的进度/结果。给默认值是为了兼容不查这些字段的
    # 旧调用方（以及单测里手工构造的 ORM 对象），响应 shape 只增不减。
    index_progress: int = 0
    chunk_count: int = 0
    index_error: str | None = None
    source_filename: str | None = None


class DocumentAcceptedOut(BaseModel):
    """202 Accepted：文件已收下、行已落库，索引在后台跑，**此刻还不是 ready**。

    返回 poll_url 让前端不必自己拼地址；前端拿到后立刻开始轮询状态。
    """

    id: int
    title: str
    status: Literal["processing", "ready", "failed"]
    index_progress: int
    poll_url: str
    message: str


class DocumentStatusOut(BaseModel):
    """GET /documents/{id}/status 的轻量轮询响应（不返回正文，省带宽）。"""

    model_config = ConfigDict(from_attributes=True)

    id: int
    status: Literal["processing", "ready", "failed"]
    index_progress: int
    chunk_count: int
    index_error: str | None = None
    source_filename: str | None = None
    # 终态标记：前端据此停掉 interval，避免无限轮询。
    terminal: bool
    # 服务端建议的下次轮询间隔（毫秒）；processing 时给 1200，终态给 0。
    poll_after_ms: int


# ---- 第 5 周：LLM 对话 -----------------------------------------------------


class ChatIn(BaseModel):
    """单轮对话入参。"""

    model_config = ConfigDict(extra="ignore")

    message: str = Field(min_length=1, max_length=8000, description="本轮提问")
    # None 表示用服务端默认温度；范围 0~2 与 OpenAI 兼容接口一致
    temperature: float | None = Field(default=None, ge=0, le=2)


class ChatOut(BaseModel):
    """单轮对话响应：回答文本 + 模型自报的结束原因与真实 token 用量。"""

    answer: str
    model: str
    finish_reason: str
    prompt_tokens: int
    completion_tokens: int
    # tiktoken 本地估算的输入 token（用于和真实 usage 对照建立直觉）
    estimated_prompt_tokens: int


class ConversationCreateIn(BaseModel):
    """创建会话入参：标题可省略，服务层会用首条消息自动生成。"""

    model_config = ConfigDict(extra="ignore")

    title: str | None = Field(default=None, min_length=1, max_length=200)


class ConversationOut(BaseModel):
    """会话列表/详情项；user_id 由服务端按 JWT 决定，不从请求体取。"""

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
    """入库后的一条消息（用户或助手），用量字段对用户消息为 None。"""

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
    """发给 RAG 接口的历史消息项（只允许 user/assistant，system 提示词由服务端注入）。"""

    # 正则约束角色取值，非法值在入口直接 422
    role: str = Field(pattern="^(user|assistant)$")
    content: str = Field(min_length=1, max_length=4000)


class RagAskIn(BaseModel):
    """RAG 问答请求体：问题 + 可选的最近历史（供查询改写消歧）。"""

    model_config = ConfigDict(extra="ignore")

    question: str = Field(min_length=1, max_length=2000, description="针对我的文档的提问")
    # 第 7 周：可选的最近对话历史，用于把追问（「那它呢」）改写成完整问题
    history: list[ChatMessage] = Field(default_factory=list, max_length=6)


class RagSource(BaseModel):
    """一条引用来源：答案依据的文档块，供前端展示「答案从哪来」。"""

    index: int
    doc_id: int
    title: str
    chunk_idx: int
    snippet: str
    # 结构化切块时的章节标题与层级路径（可选，普通切块没有）
    section: str | None = None
    section_path: list[str] | None = None
    char_start: int | None = None
    # 检索过程分（观察/评估用）：向量距离越小越好，BM25/RRF 分越大越好
    distance: float | None = None
    keyword_score: float | None = None
    rrf_score: float | None = None


class RagAnswerOut(BaseModel):
    """RAG 问答响应：生成答案、命中的来源列表与命中条数。"""

    answer: str
    sources: list[RagSource]
    hit_count: int


# 泛型类型变量：让 Page[DocumentOut]、Page[ConversationOut] 能复用同一个分页壳
T = TypeVar("T")


class Page(BaseModel, Generic[T]):  # noqa: UP046  Pydantic v2 要求显式 Generic 子类
    """所有列表接口复用的分页信封。"""

    items: list[T]
    total: int = Field(description="符合条件的总条数（用于算总页数）")
    skip: int
    limit: int


# ---- 第 8 周：Function Calling / 工具循环 -------------------------------------


class AgentChatIn(BaseModel):
    """工具 Agent 对话入参：本轮提问 + 近期历史 + 可调的熔断上限。"""

    model_config = ConfigDict(extra="ignore")

    message: str = Field(min_length=1, max_length=4000, description="本轮提问")
    history: list[ChatMessage] = Field(default_factory=list, max_length=20)
    # 暴露给调用方只为课堂做「MAX_ITERATIONS=2 被熔断」实验；生产应收回服务端常量
    max_iterations: int = Field(default=6, ge=1, le=10, description="工具循环最大轮数，1~10")


class ToolStepOut(BaseModel):
    """一步工具执行记录：前端用它画「Agent 做了什么」的过程卡片。"""

    iteration: int
    name: str
    arguments: str  # 保留模型给的原始 JSON 字符串，便于观察坏参数
    result: str
    ok: bool


class AgentChatOut(BaseModel):
    """工具 Agent 响应：最终答案 + 全过程 + 累计 token 用量。"""

    answer: str
    steps: list[ToolStepOut]
    iterations: int
    prompt_tokens: int
    completion_tokens: int
    model: str
    truncated: bool = Field(description="是否因达到最大轮数被熔断")


# ---- 第 9 周：LangGraph 图编排 Agent --------------------------------------


class GraphChatIn(BaseModel):
    """POST /graph/chat 入参：一轮提问 + 会话 thread + 可观察性开关。

    thread_id 由前端给、服务端再加用户前缀；不传就新开一个会话。
    """

    model_config = ConfigDict(extra="ignore")

    message: str = Field(min_length=1, max_length=4000, description="本轮提问")
    thread_id: str | None = Field(default=None, max_length=80, description="续接的会话 id")
    prefetch: bool = Field(default=False, description="是否让 retrieve 节点预取知识库片段")
    max_rounds: int = Field(default=6, ge=1, le=10, description="agent 节点最大轮数")


class GraphResumeIn(BaseModel):
    """POST /graph/resume 入参：给某个暂停中的 thread 一个审批结果。"""

    model_config = ConfigDict(extra="ignore")

    thread_id: str = Field(min_length=1, max_length=80)
    decision: Literal["approved", "denied"]


class GraphStepOut(BaseModel):
    """图执行过程的一步；node 对应状态图节点名。"""

    iteration: int
    node: str
    detail: str


class GraphChatOut(BaseModel):
    """图执行摘要：done 直接给答案，interrupted 时 interrupt 里是待确认内容。"""

    thread_id: str
    status: Literal["done", "interrupted"]
    answer: str
    steps: list[GraphStepOut]
    interrupt: dict[str, Any] | None = None
    iterations: int
    error: str | None = None


class GraphStateOut(BaseModel):
    """checkpoint 快照摘要，供课堂观察「图停在哪一步」。"""

    thread_id: str
    next: list[str]
    iterations: int
    messages: int
    pending_action: dict[str, Any] | None = None
