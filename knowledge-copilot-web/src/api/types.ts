/**
 * 后端数据契约的 TypeScript 镜像 —— 严格对照后端 `app/schemas.py`。
 *
 * 【前后端同步约定】后端改 Pydantic 模型时，必须同步改这里：
 *   字段名 / 可空性 / 枚举值 一一对应。
 * 后端所有列表接口复用同一个分页信封 Page[T]（schemas.py 里的 Generic 模型）。
 */

// ---- 第 1 周：echo（schemas.py: EchoIn / EchoOut / HelloOut）----

export interface EchoIn {
  /** 要重复的文本，1~1000 字 */
  message: string;
  /** 重复次数，1~10 */
  times: number;
}

export interface EchoOut {
  reply: string;
  request_id: string;
}

export interface HelloOut {
  say: string;
  request_id: string;
}

// ---- 第 4 周：认证（schemas.py: RegisterIn / LoginIn / TokenOut / UserOut）----

export interface RegisterIn {
  email: string;
  /** 至少 8 位 */
  password: string;
  name: string;
}

export interface LoginIn {
  email: string;
  password: string;
}

export interface TokenOut {
  access_token: string;
  token_type: string;
  /** 有效期（秒） */
  expires_in: number;
}

export interface UserOut {
  id: number;
  email: string;
  name: string;
  /** 简单 RBAC："user" | "admin"（后端默认 "user"） */
  role: string;
}

// ---- 第 4 周：documents（schemas.py: DocumentIn / DocumentPatch / DocumentOut）----

export interface DocumentIn {
  /** 标题，1~200 字 */
  title: string;
  /** 正文，最多 50000 字；注意没有 owner_id —— 属主只取自服务端验签后的 token */
  content?: string;
}

/**
 * 局部更新：字段缺省 / 传 null 表示不改（PATCH 语义）。
 * 后端 extra="ignore"，塞 owner_id 会被直接丢弃。
 */
export interface DocumentPatch {
  title?: string | null;
  content?: string | null;
}

/** RAG 索引状态机（对照后端 app/models/enums.py: DocumentStatus，StrEnum 小写值） */
export type DocumentStatus = "processing" | "ready" | "failed";

export interface DocumentOut {
  id: number;
  title: string;
  content: string;
  owner_id: number;
  /** 第 6 周：RAG 索引状态。ready=已切块向量化可检索；processing=索引中；failed=索引失败 */
  status: DocumentStatus;
}

/** 分页信封，对照 schemas.py 的 Page[T] */
export interface Page<T> {
  items: T[];
  /** 符合条件的总条数（用于算总页数） */
  total: number;
  skip: number;
  limit: number;
}

// ---- 第 4 周：admin（routes/admin.py: UserWithCount）----

export interface AdminUser {
  id: number;
  email: string;
  name: string;
  role: string;
  document_count: number;
}

// ---- 第 5 周：LLM 对话（schemas.py: ChatIn/ChatOut、Conversation*、Message*、DocumentTags）----

export interface ChatIn {
  /** 本轮提问，1~8000 字 */
  message: string;
  /** 0~2，留空走后端默认（0.3） */
  temperature?: number | null;
}

export interface ChatOut {
  answer: string;
  model: string;
  /** stop=正常；length=被 max_tokens 截断；tool_calls=要调工具（周 8） */
  finish_reason: string;
  /** 真实记账依据（来自 API usage，输出通常更贵） */
  prompt_tokens: number;
  completion_tokens: number;
  /** tiktoken 本地估算的输入 token（非计费依据） */
  estimated_prompt_tokens: number;
}

export interface ConversationCreateIn {
  /** 标题可空，后端给默认「新对话」 */
  title?: string | null;
}

export interface ConversationOut {
  id: number;
  title: string;
  user_id: number;
}

export interface ConversationMessageIn {
  message: string;
  temperature?: number | null;
}

/** role：system/user/assistant；会话历史里一般只有 user/assistant */
export interface MessageOut {
  id: number;
  conversation_id: number;
  role: string;
  content: string;
  prompt_tokens: number | null;
  completion_tokens: number | null;
}

export interface ConversationReplyOut {
  user_message: MessageOut;
  assistant_message: MessageOut;
  model: string;
  finish_reason: string;
}

/** POST /chat/tags 的入参（后端 DocumentTagsRequest） */
export interface DocumentTagsRequest {
  /** 要打标签的文本，1~20000 字 */
  content: string;
}

/** LLM 结构化出参（后端 DocumentTags）：Pydantic 同时锁 HTTP 入口与 LLM 出口 */
export interface DocumentTags {
  /** 一句话中文摘要，≤30 字 */
  summary: string;
  /** 主题标签，最多 5 个 */
  tags: string[];
  /** 固定四分类 */
  category: "技术" | "产品" | "商务" | "其他";
}

// ---- 第 6 周：最小 RAG（schemas.py: RagAskIn / RagSource / RagAnswerOut）----

export interface RagAskIn {
  /** 问题，1~2000 字 */
  question: string;
}

/** 命中的参考片段；distance 是余弦距离（1-相似度），越小越像 */
export interface RagSource {
  index: number;
  doc_id: number;
  title: string;
  /** 命中的是该文档第几个切块 */
  chunk_idx: number;
  /** 片段预览（后端截断 120 字） */
  snippet: string;
  distance: number;
}

export interface RagAnswerOut {
  answer: string;
  sources: RagSource[];
  /** 命中片段数；0 时后端不调模型，直接答"根据现有资料无法回答" */
  hit_count: number;
}

// ---- 第 1 周：health（routes/health.py）----

export interface HealthOut {
  status: string;
  environment: string;
  request_id: string;
}

// ---- 错误信封（对照后端 core/errors.py + main.py 统一处理器）----
// AppError -> {"error": {"code": ..., "message": ...}}
export interface ApiErrorEnvelope {
  error?: { code: string; message: string };
}
