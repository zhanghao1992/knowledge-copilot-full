/**
 * 极简 HTTP 客户端：手写 fetch 封装，不引入 axios。
 *
 * 设计与后端对齐：
 * - 基址 VITE_API_BASE_URL（默认 /api/v1，开发期走 Vite 代理到 8000）；
 * - 自动带 Authorization: Bearer *** deps.py 的 HTTPBearer）；
 * - 统一处理两类错误体：
 *     AppError       -> {"error": {"code", "message"}}（core/errors.py）
 *     请求参数校验     -> {"detail": [{loc, msg, ...}]}（FastAPI/Pydantic 422）
 * - 任意已登录请求收到 401 -> 触发全局登出（token 过期/被删用户）；
 *   登录接口自身的 401（invalid_credentials）不触发，只在表单里提示。
 *
 * 第 10 周会在这个文件旁新增 sse.js：同样手写 fetch + ReadableStream 消费 SSE。
 */

const BASE_URL = import.meta.env.VITE_API_BASE_URL ?? "/api/v1";

/** 当前内存里的 token；由 AuthProvider 通过 setToken 注入 */
let authToken = null;

export function setToken(token) {
  authToken = token;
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

function buildError(status, data) {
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

export async function request(path, options = {}) {
  const { method = "GET", body, skipAuthRedirect = false } = options;

  const headers = {};
  if (body !== undefined) headers["Content-Type"] = "application/json";
  if (authToken) headers["Authorization"] = `Bearer ${authToken}`;

  let response;
  try {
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

  const text = await response.text();
  const data = text ? safeJsonParse(text) : undefined;

  if (!response.ok) {
    if (response.status === 401 && !skipAuthRedirect) {
      unauthorizedHandler?.();
    }
    throw buildError(response.status, data);
  }

  return data;
}

/** 语义化快捷方法，路径都相对 /api/v1 书写 */
export const http = {
  get: (path) => request(path),
  post: (path, body, options) =>
    request(path, { ...options, method: "POST", body }),
  patch: (path, body) =>
    request(path, { method: "PATCH", body }),
  delete: (path) => request(path, { method: "DELETE" }),
};
