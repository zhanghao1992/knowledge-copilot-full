/**
 * 极简 HTTP 客户端：手写 fetch 封装，不引入 axios。
 *
 * 设计与后端对齐：
 * - 基址 VITE_API_BASE_URL（默认 /api/v1，开发期走 Vite 代理到 8000）；
 * - 自动带 Authorization: Bearer &lt;token&gt; 请求头（对应后端 app/api/deps.py 的 HTTPBearer 鉴权依赖）；
 * - 统一处理两类错误体：
 *     AppError       -> {"error": {"code", "message"}}（core/errors.py）
 *     请求参数校验     -> {"detail": [{loc, msg, ...}]}（FastAPI/Pydantic 422）
 * - 任意已登录请求收到 401 -> 触发全局登出（token 过期/被删用户）；
 *   登录接口自身的 401（invalid_credentials）不触发，只在表单里提示。
 *
 * 为什么 SSE 流式不能复用这个 request：本封装在响应返回后一次性读完整 body
 * （response.text() 再 JSON.parse），而流式接口要边收边渲染——必须直接拿
 * response.body 这个 ReadableStream 逐块解码。第 10 周会在这个文件旁新增
 * sse.js：同样手写 fetch + ReadableStream 消费 SSE（届时不走 http.get/post）。
 */

// import.meta.env 是 Vite 注入的环境变量；?? 保证没配置时退回到相对路径 /api/v1，
// 开发期由 vite.config 的 proxy 把 /api 转发到本地 8000，避免跨域。
export const BASE_URL = import.meta.env.VITE_API_BASE_URL ?? "/api/v1";

/**
 * 当前内存里的 token；由 AuthProvider 通过 setToken 注入。
 * 刻意放在独立模块变量而不是 import React state：本文件是纯 JS（不在组件树里），
 * 这种「模块级单例 + setter 注入」就是前端版的轻量依赖注入。
 */
let authToken = null;

export function setToken(token) {
  authToken = token;
}

/**
 * W10：给手写 SSE 客户端读取 token。
 * 刻意不导出 authToken 变量本身、也不让 sse.js 直接读 localStorage：
 * token 的「唯一事实来源」仍是本模块，登录/登出换值时流式请求立刻跟着变，
 * 避免两处状态不同步导致「页面已退出但流还带着旧 JWT」。
 */
export function getToken() {
  return authToken;
}

let unauthorizedHandler = null;

/**
 * 通用请求选项：
 * - method：HTTP 方法，默认 GET
 * - body：请求体（会自动 JSON.stringify 并带上 Content-Type）
 * - skipAuthRedirect：true 表示不触发全局 401 登出（登录接口用）
 */

/** 注册「收到全局 401」回调，返回取消注册函数 */
export function onUnauthorized(handler) {
  unauthorizedHandler = handler;
  return () => {
    if (unauthorizedHandler === handler) unauthorizedHandler = null;
  };
}

/** W10：让手写 SSE 客户端在收到 401 时也能触发同一套全局登出。 */
export function notifyUnauthorized() {
  unauthorizedHandler?.();
}

// 自定义错误类型：页面里用 err instanceof ApiError 区分「后端有明确响应的错误」
// 和「代码自身异常」。跨栈类比：它对应后端统一错误处理中间件产出的 {"error": {...}}。
export class ApiError extends Error {
  // fieldErrors：422 时按字段名归集的校验信息，key 用 loc 最后一段
  constructor(status, code, message, fieldErrors) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
    this.fieldErrors = fieldErrors;
  }
}

function safeJsonParse(text) {
  try {
    return JSON.parse(text);
  } catch {
    return undefined;
  }
}

/**
 * 把 FastAPI 422 的 detail 数组拍平成 { 字段名: 错误信息 }。
 * 典型 loc：["body", "email"]，取最后一段作为字段名。
 */
function extractFieldErrors(detail) {
  if (!Array.isArray(detail)) return undefined;
  const result = {};
  for (const item of detail) {
    if (!item || typeof item !== "object") continue;
    const loc = item.loc;
    const msg = item.msg;
    if (Array.isArray(loc) && typeof msg === "string") {
      const field = [...loc].reverse().find((p) => typeof p === "string" && p !== "body");
      if (typeof field === "string") result[field] = msg;
    }
  }
  return Object.keys(result).length > 0 ? result : undefined;
}

/** 导出的原因：W10 手写 XHR 上传也要复用同一套错误信封解析，别复制一份。 */
export function buildError(status, data) {
  const envelope = data;

  // 1) 后端统一业务错误：{"error": {"code", "message"}}
  if (envelope?.error) {
    return new ApiError(status, envelope.error.code, envelope.error.message);
  }

  // 2) FastAPI 校验错误：{"detail": [...]}
  if (status === 422) {
    const detail = data?.detail;
    const fieldErrors = extractFieldErrors(detail);
    return new ApiError(
      status,
      "validation_error",
      "请求参数校验未通过，请检查表单",
      fieldErrors,
    );
  }

  // 3) 其他可能带 detail 字符串的错误（如 FastAPI 默认 404/405）
  const detail = data?.detail;
  if (typeof detail === "string") {
    return new ApiError(status, `http_${status}`, detail);
  }

  return new ApiError(status, `http_${status}`, `请求失败（HTTP ${status}）`);
}

/**
 * 所有接口的唯一出口：拼地址、带 token、序列化请求体、解析 JSON、归一化错误。
 * 各业务 api 模块都只调它，不直接碰 fetch——等价于后端「统一错误处理中间件」
 * 在前端的那一层。
 * @returns 成功时 resolve 后端 JSON（204 时为 undefined）；失败时 reject(ApiError)
 */
export async function request(path, options = {}) {
  const { method = "GET", body, skipAuthRedirect = false } = options;

  // 每次请求现取 authToken，保证登录/登出后下一个请求立刻用最新 token
  const headers = {};
  if (body !== undefined) headers["Content-Type"] = "application/json";
  // 对应后端 deps.py 的 HTTPBearer：后端从这个头解出 JWT、验签、查用户
  if (authToken) headers["Authorization"] = `Bearer ${authToken}`;

  let response;
  try {
    // BASE_URL + path 拼成完整地址；GET/DELETE 不带 body（undefined 时 fetch 自动省略）
    response = await fetch(`${BASE_URL}${path}`, {
      method,
      headers,
      body: body !== undefined ? JSON.stringify(body) : undefined,
    });
  } catch {
    // fetch 只在网络层失败（后端没起 / 断网 / CORS）时 reject
    throw new ApiError(0, "network_error", "无法连接服务器，请确认后端已在 8000 端口启动");
  }

  // 204 No Content（DELETE 成功）：没有响应体
  if (response.status === 204) return undefined;

  // 先取文本再尝试 JSON：后端正常返回 JSON，但错误页/网关可能返回 HTML/空串，
  // 直接 response.json() 会抛一个含义不清的 SyntaxError
  const text = await response.text();
  const data = text ? safeJsonParse(text) : undefined;

  if (!response.ok) {
    // 401 = token 缺失/过期/用户已删。通知 AuthProvider 清登录态并由其引导跳登录；
    // 登录接口自身传 skipAuthRedirect，避免「密码错的 401」反而把当前态清掉
    if (response.status === 401 && !skipAuthRedirect) {
      unauthorizedHandler?.();
    }
    // 统一转成 ApiError 抛出：调用方只需 try/catch，按 err.code/err.fieldErrors 分支
    throw buildError(response.status, data);
  }

  // 成功时直接返回解包后的 JSON 对象（后端响应体本身就是业务数据，无外层包裹）
  return data;
}

/**
 * 语义化快捷方法，路径都相对 /api/v1 书写（如 http.get("/documents")）。
 * post 的 options 目前只用于透传 skipAuthRedirect（见 api/auth.js 的 login）。
 */
export const http = {
  get: (path) => request(path),
  post: (path, body, options) =>
    request(path, { ...options, method: "POST", body }),
  patch: (path, body) =>
    request(path, { method: "PATCH", body }),
  delete: (path) => request(path, { method: "DELETE" }),
};
