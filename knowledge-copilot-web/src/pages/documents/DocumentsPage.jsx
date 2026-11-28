/**
 * 我的文档 —— 对应后端 documents REST 接口（app/api/routes/documents.py）
 *
 *   GET    /documents?skip&limit   分页列表
 *   POST   /documents             粘贴正文新建（201，同步索引，W4 起的老契约）
 *   POST   /documents/upload      文件拖拽上传（202，BackgroundTasks 真异步）
 *   GET    /documents/{id}/status 轮询进度 / 失败原因 / terminal 收敛
 *   POST   /documents/{id}/reindex 失败重试（202）
 *   GET    /documents/{id}        详情
 *   PATCH  /documents/{id}        局部更新（只发送改过的字段）
 *   DELETE /documents/{id}        删除（204）
 *
 * W10 后半轮的联调重点：
 * - 202 只代表「收下了」，不代表能检索；列表里 status=processing 的行会
 *   自动轮询 /status，看到 terminal=true 才停，卸载组件时必须清掉 interval；
 * - 上传进度用 XHR（fetch 没有 upload.onprogress），索引进度用轮询，
 *   两者是不同阶段的百分比，UI 分开显示；
 * - failed 行显示后端给的 index_error 并提供「重新索引」，不把错误吞掉。
 *
 * 安全语义（和后端一致）：越权一律 404 document_not_found；
 * 请求体永远不带 owner_id（后端 schema extra=ignore）。
 */

import { useCallback, useEffect, useRef, useState } from "react";
import * as documentsApi from "@/api/documents";
import { ApiError } from "@/api/client";
import { useToast } from "@/components/Toast";
import { EmptyState, ErrorState, Loading } from "@/components/StateViews";
import { Pagination } from "@/components/Pagination";
import { ConfirmDialog, Modal } from "@/components/Modal";

// 每页条数（前端常量）；作为 limit 传给后端，配合 skip 做偏移量分页
const PAGE_SIZE = 10;
// 与后端 DocumentStatusOut.poll_after_ms 的默认值一致
const POLL_INTERVAL_MS = 1200;

const STATUS_META = {
  ready: { label: "可检索", badge: "badge-success", hint: "已切块并向量化，可用于知识库问答" },
  processing: { label: "索引中", badge: "badge-warning", hint: "后台正在解析 / 切块 / 向量化" },
  failed: { label: "索引失败", badge: "badge-danger", hint: "索引过程出错，可重新索引或重新上传" },
};

function StatusBadge({ status, error }) {
  // 兼容理论上的未知状态（后端新增枚举时前端不崩）
  const meta = STATUS_META[status] ?? { label: status, badge: "badge-user", hint: "" };
  return (
    <span className={`badge ${meta.badge}`} title={error || meta.hint}>
      {meta.label}
    </span>
  );
}

/** 一行进度条：上传阶段用本地百分比，索引阶段用后端轮询回来的百分比。 */
function ProgressBar({ value, danger = false }) {
  const percent = Math.max(0, Math.min(100, Number(value) || 0));
  return (
    <div className={`doc-progress${danger ? " is-danger" : ""}`} title={`${percent}%`}>
      <div className="doc-progress-bar" style={{ width: `${percent}%` }} />
    </div>
  );
}

export default function DocumentsPage() {
  const { notify } = useToast();
  // 当前分页偏移量；翻页只改它，下方 effect 自动带着新 skip 重新请求
  const [skip, setSkip] = useState(0);

  const [items, setItems] = useState([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);
  // 上传队列：{key, name, size, progress, phase, docId, error}
  const [uploads, setUploads] = useState([]);
  // 每个进行中的上传对应一个 AbortController：点「取消」时真的 xhr.abort()，
  // 卸载页面时统一取消，避免请求回来后再往已卸载组件 setState。
  const uploadControllers = useRef(new Map());

  useEffect(() => {
    const controllers = uploadControllers.current;
    return () => {
      controllers.forEach((controller) => controller.abort());
      controllers.clear();
    };
  }, []);

  // editor：{ mode: "closed" } | { mode: "create" } | { mode: "edit", doc }
  // 用一个带 mode 判别字段的对象描述弹窗状态，比多个布尔量更不容易出现「两个弹窗同时开」
  const [editor, setEditor] = useState({ mode: "closed" });
  const [viewing, setViewing] = useState(null);  // 查看弹窗当前文档，null=关
  const [deleting, setDeleting] = useState(null); // 删除确认框当前文档，null=关

  // overrideSkip 供「上传完成后强制跳回第一页」用；常规翻页走 state 里的 skip
  const load = useCallback(
    async (overrideSkip) => {
      const effectiveSkip = overrideSkip ?? skip;
      setLoading(true);
      setError(null);
      try {
        const page = await documentsApi.listDocuments({ skip: effectiveSkip, limit: PAGE_SIZE });
        setItems(page.items);
        setTotal(page.total);
      } catch (err) {
        setError(err instanceof ApiError ? err.message : "加载文档失败");
      } finally {
        setLoading(false);
      }
    },
    [skip],
  );

  useEffect(() => {
    void load();
  }, [load]);

  // 删除最后一页唯一一条后，退回上一页
  useEffect(() => {
    if (!loading && items.length === 0 && total > 0 && skip > 0) {
      setSkip((s) => Math.max(0, s - PAGE_SIZE));
    }
  }, [loading, items.length, total, skip]);

  // ---- 状态轮询：只要有 processing 行就开着，全部终态后自动停 --------------
  // 用 id 拼成的字符串当依赖：状态推进导致 items 换数组时不会反复重建 interval。
  const pendingIds = items.filter((doc) => doc.status === "processing").map((doc) => doc.id);
  const pendingKey = pendingIds.join(",");

  useEffect(() => {
    if (!pendingKey) return undefined;
    const ids = pendingKey.split(",").map(Number);
    let stopped = false;
    let inFlight = false; // 防止上一轮没回来就叠下一轮请求
    let terminalCount = 0;

    const tick = async () => {
      if (inFlight) return;
      inFlight = true;
      const results = await Promise.all(
        ids.map(async (id) => {
          try {
            return await documentsApi.getDocumentStatus(id);
          } catch {
            // 单次轮询失败（网络抖动 / 刚被删除）不该炸掉整张表，下轮再试
            return null;
          }
        }),
      );
      inFlight = false;
      if (stopped) return;
      const found = results.filter(Boolean);
      const byId = new Map(found.map((state) => [state.id, state]));

      setItems((prev) =>
        prev.map((doc) => {
          const state = byId.get(doc.id);
          if (!state) return doc;
          return {
            ...doc,
            status: state.status,
            index_progress: state.index_progress,
            chunk_count: state.chunk_count,
            index_error: state.index_error,
            source_filename: state.source_filename,
          };
        }),
      );
      // 上传队列同步收敛：ready/failed 一到就把卡片标成终态
      setUploads((prev) =>
        prev.map((upload) => {
          const state = upload.docId ? byId.get(upload.docId) : null;
          if (!state || !state.terminal) return upload;
          return {
            ...upload,
            phase: state.status === "ready" ? "ready" : "failed",
            progress: state.index_progress,
            error: state.index_error,
          };
        }),
      );
      terminalCount = found.filter((state) => state.terminal).length;
    };

    const timer = setInterval(() => {
      void tick();
      // 全部收敛后提前停表，不必等下一次 effect 清理
      if (terminalCount === ids.length) clearInterval(timer);
    }, POLL_INTERVAL_MS);
    void tick(); // 上传完立刻拉一次，别让用户干等一个轮询周期

    return () => {
      stopped = true;
      clearInterval(timer);
    };
  }, [pendingKey]);

  // ---- 上传 ---------------------------------------------------------------

  const startUpload = useCallback(
    async (file) => {
      const key = `${Date.now()}-${Math.random().toString(36).slice(2)}`;
      const controller = new AbortController();
      uploadControllers.current.set(key, controller);
      setUploads((prev) => [
        ...prev,
        { key, name: file.name, size: file.size, progress: 0, phase: "uploading", docId: null, error: null },
      ]);
      try {
        const accepted = await documentsApi.uploadDocument(file, {
          signal: controller.signal,
          onProgress: (percent) =>
            setUploads((prev) =>
              prev.map((u) => (u.key === key ? { ...u, progress: percent } : u)),
            ),
        });
        setUploads((prev) =>
          prev.map((u) =>
            u.key === key
              ? { ...u, progress: 100, phase: "processing", docId: accepted.id }
              : u,
          ),
        );
        // 新文档按 id 倒序排在最前，强制回第一页才看得见；load(0) 避免闭包里
        // 还是旧的 skip 而拉错页
        setSkip(0);
        await load(0);
        notify(`「${file.name}」已接收，后台索引中`, "success");
      } catch (err) {
        // 用户主动取消 / 页面卸载：卡片已移除或组件已走，别弹错误也别重建卡片
        if (err instanceof ApiError && err.code === "upload_aborted") return;
        const message = err instanceof ApiError ? err.message : "上传失败，请重试";
        setUploads((prev) =>
          prev.map((u) => (u.key === key ? { ...u, phase: "error", error: message } : u)),
        );
        notify(`「${file.name}」上传失败：${message}`, "error");
      } finally {
        uploadControllers.current.delete(key);
      }
    },
    [load, notify],
  );

  // 串行上传：多个大文件同时传会让进度条互相抢带宽、也难看清每一条的状态
  const handleFiles = useCallback(
    async (fileList) => {
      for (const file of Array.from(fileList || [])) {
        await startUpload(file);
      }
    },
    [startUpload],
  );

  const handleReindex = async (doc) => {
    try {
      await documentsApi.reindexDocument(doc.id);
      setItems((prev) =>
        prev.map((d) =>
          d.id === doc.id
            ? { ...d, status: "processing", index_progress: 0, index_error: null }
            : d,
        ),
      );
      notify(`「${doc.title}」已重新排队`, "success");
    } catch (err) {
      notify(err instanceof ApiError ? err.message : "重新索引失败", "error");
    }
  };

  // 先把目标文档存到局部变量再关弹窗：避免 await 期间 deleting 被改成 null
  const handleDeleted = async () => {
    if (!deleting) return;
    const target = deleting;
    setDeleting(null);
    try {
      // 成功才关框并刷新；失败则 toast 报错、弹窗已关但列表不变
      await documentsApi.deleteDocument(target.id);
      notify("文档已删除", "success");
      await load(); // 删除后立刻重拉；若当前页变空，下面的退页 effect 会自动回退一页
    } catch (err) {
      notify(err instanceof ApiError ? err.message : "删除失败", "error");
    }
  };

  return (
    <div className="page">
      <div className="page-header">
        <div>
          <h1 className="page-title">我的文档</h1>
          <p className="page-subtitle">
            拖拽上传返回 <span className="mono">202</span> 后由后台解析索引，列表自动轮询到
            <span className="mono"> ready / failed</span> 才停。
          </p>
        </div>
        <button type="button" className="btn btn-primary" onClick={() => setEditor({ mode: "create" })}>
          ＋ 新建文档
        </button>
      </div>

      <UploadDropzone uploads={uploads} onFiles={handleFiles} onDismiss={(key) => {
        // phase=uploading 时这里真的中止 XHR；已进后台索引的只移除卡片
        uploadControllers.current.get(key)?.abort();
        setUploads((prev) => prev.filter((u) => u.key !== key));
      }} />

      <div className="card">
        {loading ? (
          <Loading />
        ) : error ? (
          <ErrorState message={error} onRetry={() => void load()} />
        ) : items.length === 0 ? (
          <EmptyState
            icon="📄"
            title="还没有文档"
            description="把 .md / .txt / .pdf / .docx 拖到上方即可上传，也可以直接粘贴正文新建。"
            action={
              <button
                type="button"
                className="btn btn-primary"
                onClick={() => setEditor({ mode: "create" })}
              >
                ＋ 新建第一篇
              </button>
            }
          />
        ) : (
          <>
            <div className="table-wrap">
              <table className="table">
                <thead>
                  <tr>
                    <th style={{ width: 60 }}>ID</th>
                    <th>标题</th>
                    <th>正文摘要</th>
                    <th style={{ width: 140 }}>索引状态</th>
                    <th style={{ width: 250 }}>操作</th>
                  </tr>
                </thead>
                <tbody>
                  {items.map((doc) => (
                    <tr key={doc.id}>
                      <td className="mono muted">{doc.id}</td>
                      <td className="doc-title-cell">
                        {doc.title}
                        {doc.source_filename && (
                          <div className="muted text-sm mono">{doc.source_filename}</div>
                        )}
                      </td>
                      <td className="muted doc-preview-cell">
                        {doc.content.trim() ? doc.content.slice(0, 60) : <em>（解析中 / 空正文）</em>}
                      </td>
                      <td>
                        <StatusBadge status={doc.status} error={doc.index_error} />
                        {doc.status === "processing" && (
                          <ProgressBar value={doc.index_progress} />
                        )}
                        {doc.status === "ready" && doc.chunk_count > 0 && (
                          <div className="muted text-sm">{doc.chunk_count} 个块</div>
                        )}
                      </td>
                      <td className="nowrap">
                        <button
                          type="button"
                          className="btn btn-ghost btn-sm"
                          onClick={() => setViewing(doc)}
                        >
                          查看
                        </button>
                        <button
                          type="button"
                          className="btn btn-ghost btn-sm"
                          onClick={() => setEditor({ mode: "edit", doc })}
                        >
                          编辑
                        </button>
                        {doc.status === "failed" && (
                          <button
                            type="button"
                            className="btn btn-ghost btn-sm"
                            onClick={() => void handleReindex(doc)}
                          >
                            重新索引
                          </button>
                        )}
                        <button
                          type="button"
                          className="btn btn-ghost btn-sm doc-delete-btn"
                          onClick={() => setDeleting(doc)}
                        >
                          删除
                        </button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <div className="card-pagination">
              <Pagination skip={skip} limit={PAGE_SIZE} total={total} onChange={setSkip} />
            </div>
          </>
        )}
      </div>

      {editor.mode !== "closed" && (
        <DocumentEditor
          doc={editor.mode === "edit" ? editor.doc : null}
          onClose={() => setEditor({ mode: "closed" })}
          onSaved={() => {
            setEditor({ mode: "closed" });
            notify(editor.mode === "create" ? "文档已创建" : "文档已保存", "success");
            void load();
          }}
        />
      )}

      <Modal open={viewing !== null} title={viewing?.title ?? ""} onClose={() => setViewing(null)}>
        <div className="doc-view-meta muted text-sm">
          文档 ID：<span className="mono">{viewing?.id}</span> · 属主 ID：
          <span className="mono">{viewing?.owner_id}</span> · 索引状态：
          {viewing && <StatusBadge status={viewing.status} error={viewing.index_error} />}
          {viewing?.source_filename && (
            <> · 来源：<span className="mono">{viewing.source_filename}</span></>
          )}
          {viewing?.chunk_count > 0 && <> · {viewing.chunk_count} 个索引块</>}
        </div>
        {viewing?.index_error && (
          <div className="alert alert-error" style={{ marginBottom: 12 }}>
            索引失败：{viewing.index_error}
          </div>
        )}
        <pre className="doc-view-content">{viewing?.content || "（空正文）"}</pre>
      </Modal>

      <ConfirmDialog
        open={deleting !== null}
        title="删除文档"
        danger
        confirmText="确认删除"
        message={
          <>
            确定删除文档「<strong>{deleting?.title}</strong>」吗？
            <br />
            该操作不可恢复（数据库外键级联规则在删用户时才会用到，这里是直接删除行）。
          </>
        }
        onCancel={() => setDeleting(null)}
        onConfirm={() => void handleDeleted()}
      />
    </div>
  );
}

/** 拖拽 / 点选上传区；隐藏 input 是为了自己控制样式与多选。 */
function UploadDropzone({ uploads, onFiles, onDismiss }) {
  const [dragging, setDragging] = useState(false);
  const inputRef = useRef(null);

  const handleDrop = (event) => {
    event.preventDefault();
    setDragging(false);
    void onFiles(event.dataTransfer.files);
  };

  return (
    <div className="card doc-upload-card">
      <div
        className={`doc-dropzone${dragging ? " is-dragging" : ""}`}
        role="button"
        tabIndex={0}
        onClick={() => inputRef.current?.click()}
        onKeyDown={(e) => {
          if (e.key === "Enter" || e.key === " ") {
            e.preventDefault();
            inputRef.current?.click();
          }
        }}
        onDragOver={(e) => {
          e.preventDefault();
          setDragging(true);
        }}
        onDragLeave={(e) => {
          e.preventDefault();
          setDragging(false);
        }}
        onDrop={handleDrop}
      >
        <span className="doc-dropzone-icon">⬆</span>
        <div>
          <strong>把文件拖到这里，或点击选择</strong>
          <div className="muted text-sm">
            支持 .md / .markdown / .txt / .pdf / .docx，单个 ≤ 10 MB；可多选，可多次上传
          </div>
        </div>
        <input
          ref={inputRef}
          type="file"
          multiple
          accept=".md,.markdown,.txt,.pdf,.docx"
          className="doc-dropzone-input"
          onChange={(e) => {
            void onFiles(e.target.files);
            e.target.value = ""; // 允许连续选同一个文件
          }}
          onClick={(e) => e.stopPropagation()}
        />
      </div>

      {uploads.length > 0 && (
        <div className="doc-upload-list">
          {uploads.map((upload) => (
            <div className="doc-upload-item" key={upload.key}>
              <div className="doc-upload-head">
                <span className="mono doc-upload-name">{upload.name}</span>
                <span className="muted text-sm">{(upload.size / 1024).toFixed(0)} KB</span>
                <span className={`badge ${UPLOAD_PHASE_META[upload.phase].badge}`}>
                  {UPLOAD_PHASE_META[upload.phase].label}
                </span>
                <button
                  type="button"
                  className="btn btn-ghost btn-sm"
                  onClick={() => onDismiss(upload.key)}
                  aria-label={upload.phase === "uploading" ? "取消上传" : "从列表移除"}
                  title={upload.phase === "uploading" ? "取消上传" : "从列表移除"}
                >
                  ×
                </button>
              </div>
              {upload.phase === "uploading" && <ProgressBar value={upload.progress} />}
              {upload.phase === "processing" && (
                <div className="muted text-sm">上传完成，后台解析 / 索引中…</div>
              )}
              {upload.error && (
                <div className="field-error-text">{upload.error}</div>
              )}
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

const UPLOAD_PHASE_META = {
  uploading: { label: "上传中", badge: "badge-warning" },
  processing: { label: "后台索引", badge: "badge-warning" },
  ready: { label: "可检索", badge: "badge-success" },
  failed: { label: "索引失败", badge: "badge-danger" },
  error: { label: "上传失败", badge: "badge-danger" },
};

/** 新建/编辑共用的表单弹窗；编辑走 PATCH 且只提交被改动的字段 */
function DocumentEditor({ doc, onClose, onSaved }) {
  const isEdit = doc !== null;
  // 用编辑目标的当前值初始化表单；组件每次随 key/挂载变化拿到初始值后，输入即受控
  const [title, setTitle] = useState(doc?.title ?? "");
  const [content, setContent] = useState(doc?.content ?? "");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState(null);
  const [fieldErrors, setFieldErrors] = useState({});

  const handleSubmit = async (e) => {
    e.preventDefault();
    setError(null);
    setFieldErrors({});

    // 与后端约束一致的前置校验（schemas.DocumentIn: title 1~200, content <=50000）
    if (!title.trim()) {
      setFieldErrors((prev) => ({ ...prev, title: "标题不能为空" }));
      return;
    }
    if (content.length > 50000) {
      setFieldErrors((prev) => ({ ...prev, content: "正文不能超过 50000 字" }));
      return;
    }

    setSaving(true);
    try {
      if (isEdit) {
        // PATCH 语义：只发改过的字段；没改就不发（undefined 字段不会序列化进 JSON）
        const patch = {};
        if (title !== doc.title) patch.title = title;
        if (content !== doc.content) patch.content = content;
        if (Object.keys(patch).length === 0) {
          onClose();
          return;
        }
        await documentsApi.patchDocument(doc.id, patch);
      } else {
        await documentsApi.createDocument({ title, content });
      }
      onSaved();
    } catch (err) {
      if (err instanceof ApiError) {
        if (err.code === "validation_error" && err.fieldErrors) {
          setFieldErrors(err.fieldErrors);
        } else if (err.code === "document_not_found") {
          // 后端对越权和真不存在都回 404，错误文案也不泄露该 id 是否属于别人
          setError("文档不存在（可能已被删除，或它不属于当前账号）");
        } else {
          setError(err.message);
        }
      } else {
        setError("保存失败，请稍后重试");
      }
    } finally {
      setSaving(false);
    }
  };

  return (
    <Modal
      open
      title={isEdit ? "编辑文档" : "新建文档"}
      onClose={onClose}
      width={680}
      footer={
        <>
          <button type="button" className="btn btn-secondary" onClick={onClose} disabled={saving}>
            取消
          </button>
          <button
            type="submit"
            form="document-form"
            className="btn btn-primary"
            disabled={saving}
          >
            {saving && <span className="spinner" />}
            {isEdit ? "保存修改" : "创建"}
          </button>
        </>
      }
    >
      <form id="document-form" onSubmit={handleSubmit} noValidate>
        {error && <div className="alert alert-error" style={{ marginBottom: 16 }}>{error}</div>}

        <label className="field">
          <span className="field-label">标题</span>
          <input
            className={`input${fieldErrors.title ? " invalid" : ""}`}
            value={title}
            maxLength={200}
            onChange={(e) => setTitle(e.target.value)}
            placeholder="1~200 字"
            autoFocus
          />
          {fieldErrors.title && <span className="field-error-text">{fieldErrors.title}</span>}
        </label>

        <label className="field" style={{ marginBottom: 0 }}>
          <span className="field-label">正文</span>
          <textarea
            className={`textarea${fieldErrors.content ? " invalid" : ""}`}
            value={content}
            maxLength={50000}
            onChange={(e) => setContent(e.target.value)}
            placeholder="支持纯文本；文件上传请用页面上方的拖拽区"
          />
          <div className="field-row-between">
            {fieldErrors.content ? (
              <span className="field-error-text">{fieldErrors.content}</span>
            ) : (
              <span className="field-hint">最多 50000 字</span>
            )}
            <span className="field-hint mono">{content.length} / 50000</span>
          </div>
        </label>
      </form>
    </Modal>
  );
}
