/**
 * 文档接口 —— 对照后端 app/api/routes/documents.py
 *
 * 全部接口都需要登录（get_current_user），属主只取自 token；
 * 访问/改删别人的文档后端统一返回 404（document_not_found，不泄露存在性）。
 *
 * GET    /documents?skip=&limit=   分页信封 Page[DocumentOut]
 * POST   /documents                201（粘贴正文，同步索引）
 * POST   /documents/upload        202（文件拖拽，后台异步索引）
 * GET    /documents/{id}/status   轮询进度 / 失败原因
 * POST   /documents/{id}/reindex  202（失败重试）
 * GET    /documents/{id}
 * PATCH  /documents/{id}           字段缺省/null 表示不改
 * DELETE /documents/{id}           204
 */

import {
  BASE_URL,
  ApiError,
  buildError,
  getToken,
  http,
  notifyUnauthorized,
} from "./client";

// 与后端 ingest_service.ALLOWED_SUFFIXES / MAX_UPLOAD_BYTES 保持一致。
// 前端先挡一层是为了即时反馈，真正的安全边界仍在服务端。
export const ACCEPTED_SUFFIXES = [".md", ".markdown", ".txt", ".pdf", ".docx"];
export const MAX_UPLOAD_BYTES = 10 * 1024 * 1024;

// 返回分页信封 {items:[DocumentOut], total, skip, limit}；
// DocumentOut 含 id/title/content/owner_id/status(ready|processing|failed)/时间戳
export function listDocuments(params = {}) {
  // 用 URLSearchParams 拼 skip/limit；不传的参数不进 URL，后端用默认值
  const search = new URLSearchParams();
  if (params.skip !== undefined) search.set("skip", String(params.skip));
  if (params.limit !== undefined) search.set("limit", String(params.limit));
  const qs = search.toString();
  return http.get(`/documents${qs ? `?${qs}` : ""}`);
}

// body: {title, content}；201 返回完整 DocumentOut（status 初始为 processing）
export function createDocument(body) {
  return http.post("/documents", body);
}

// 返回单个 DocumentOut；非属主访问后端返 404（不返 403，避免泄露文档存在）
export function getDocument(id) {
  return http.get(`/documents/${id}`);
}

// body 只放要改的字段（{title?} 和/或 {content?}），返回更新后的 DocumentOut
export function patchDocument(id, body) {
  return http.patch(`/documents/${id}`, body);
}

// 成功返回 204 No Content，client 会解成 undefined
export function deleteDocument(id) {
  return http.delete(`/documents/${id}`);
}

// ---- W10 后半轮：文件上传 / 轮询 / 重试 ----------------------------------

/**
 * 上传一个文件，返回后端的 202 Accepted 响应体。
 *
 * 为什么这里用 XMLHttpRequest 而不是项目统一的 fetch：fetch 至今没有
 * 「上传进度」事件（只有响应体的 ReadableStream），而拖拽上传要显示
 * 百分比只能靠 xhr.upload.onprogress。这是唯一一处绕开 http.request 的
 * 接口，所以 token / 401 / 错误信封都显式复用 client.js 的同一套逻辑，
 * 不让认证与错误处理出现两套事实来源。
 *
 * @param {File} file
 * @param {{title?: string, onProgress?: (percent:number)=>void, signal?: AbortSignal}} options
 */
export function uploadDocument(file, options = {}) {
  const { title, onProgress, signal } = options;
  return new Promise((resolve, reject) => {
    // 前端本地校验：格式 / 体积，省掉一次必然 400/413 的请求
    const suffix = `.${file.name.split(".").pop()?.toLowerCase() ?? ""}`;
    if (!ACCEPTED_SUFFIXES.includes(suffix)) {
      reject(
        new ApiError(
          0,
          "unsupported_file_format",
          `仅支持 ${ACCEPTED_SUFFIXES.join(" / ")} 文件`,
        ),
      );
      return;
    }
    if (file.size > MAX_UPLOAD_BYTES) {
      reject(new ApiError(0, "file_too_large", "文件超过 10 MB 上限"));
      return;
    }

    const xhr = new XMLHttpRequest();
    xhr.open("POST", `${BASE_URL}/documents/upload`);
    // 不手动设 Content-Type：浏览器要自己生成 multipart 的 boundary
    const token = getToken();
    if (token) xhr.setRequestHeader("Authorization", `Bearer ${token}`);

    xhr.upload.onprogress = (event) => {
      if (event.lengthComputable && onProgress) {
        onProgress(Math.min(100, Math.round((event.loaded / event.total) * 100)));
      }
    };
    xhr.onload = () => {
      const text = xhr.responseText || "";
      let data;
      try {
        data = text ? JSON.parse(text) : undefined;
      } catch {
        data = undefined;
      }
      if (xhr.status >= 200 && xhr.status < 300) {
        resolve(data);
        return;
      }
      if (xhr.status === 401) notifyUnauthorized();
      reject(buildError(xhr.status, data));
    };
    xhr.onerror = () =>
      reject(new ApiError(0, "network_error", "上传失败，无法连接服务器"));
    xhr.onabort = () =>
      reject(new ApiError(0, "upload_aborted", "上传已取消"));

    if (signal) {
      if (signal.aborted) {
        reject(new ApiError(0, "upload_aborted", "上传已取消"));
        return;
      }
      const abort = () => xhr.abort();
      signal.addEventListener("abort", abort, { once: true });
      xhr.addEventListener("loadend", () => signal.removeEventListener("abort", abort));
    }

    const form = new FormData();
    form.append("file", file, file.name);
    if (title) form.append("title", title);
    xhr.send(form);
  });
}

/** 轻量状态轮询：不返回正文，terminal=true 时前端停表。 */
export function getDocumentStatus(id) {
  return http.get(`/documents/${id}/status`);
}

/** 对已有正文重跑索引（failed 后的「重试」按钮）。 */
export function reindexDocument(id) {
  return http.post(`/documents/${id}/reindex`);
}
