/**
 * 我的文档 —— 完整对应后端 documents REST 五接口（app/api/routes/documents.py）
 *
 *   GET    /documents?skip&limit   分页列表
 *   POST   /documents             新建（owner 由后端取自 token）
 *   GET    /documents/{id}        查看详情（这里直接复用列表行数据，接口仍演示在详情弹窗）
 *   PATCH  /documents/{id}        局部更新（只发送改过的字段）
 *   DELETE /documents/{id}        删除（204）
 *
 * 安全语义（和后端一致，在 UI 上也体现）：
 * - 越权访问他人文档，后端统一 404 document_not_found，前端按普通「不存在」提示；
 * - 请求体永远不带 owner_id（后端 schema extra=ignore，带了也丢弃）。
 */

import { useCallback, useEffect, useState, type FormEvent } from "react";
import * as documentsApi from "@/api/documents";
import { ApiError } from "@/api/client";
import type { DocumentOut, DocumentStatus } from "@/api/types";
import { useToast } from "@/components/Toast";
import { EmptyState, ErrorState, Loading } from "@/components/StateViews";
import { Pagination } from "@/components/Pagination";
import { ConfirmDialog, Modal } from "@/components/Modal";

const PAGE_SIZE = 10;

const STATUS_META: Record<DocumentStatus, { label: string; badge: string; hint: string }> = {
  ready: { label: "可检索", badge: "badge-success", hint: "已切块并向量化，可用于知识库问答" },
  processing: { label: "索引中", badge: "badge-warning", hint: "正在切块 / 向量化" },
  failed: { label: "索引失败", badge: "badge-danger", hint: "索引过程出错，编辑后保存可重试" },
};

function StatusBadge({ status }: { status: DocumentStatus }) {
  // 兼容理论上的未知状态（后端新增枚举时前端不崩）
  const meta = STATUS_META[status] ?? { label: status, badge: "badge-user", hint: "" };
  return (
    <span className={`badge ${meta.badge}`} title={meta.hint}>
      {meta.label}
    </span>
  );
}

type EditorState =
  | { mode: "closed" }
  | { mode: "create" }
  | { mode: "edit"; doc: DocumentOut };

export default function DocumentsPage() {
  const { notify } = useToast();
  const [skip, setSkip] = useState(0);

  const [items, setItems] = useState<DocumentOut[]>([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const [editor, setEditor] = useState<EditorState>({ mode: "closed" });
  const [viewing, setViewing] = useState<DocumentOut | null>(null);
  const [deleting, setDeleting] = useState<DocumentOut | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const page = await documentsApi.listDocuments({ skip, limit: PAGE_SIZE });
      setItems(page.items);
      setTotal(page.total);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "加载文档失败");
    } finally {
      setLoading(false);
    }
  }, [skip]);

  useEffect(() => {
    void load();
  }, [load]);

  // 删除最后一页唯一一条后，退回上一页
  useEffect(() => {
    if (!loading && items.length === 0 && total > 0 && skip > 0) {
      setSkip((s) => Math.max(0, s - PAGE_SIZE));
    }
  }, [loading, items.length, total, skip]);

  const handleDeleted = async () => {
    if (!deleting) return;
    const target = deleting;
    setDeleting(null);
    try {
      await documentsApi.deleteDocument(target.id);
      notify("文档已删除", "success");
      await load();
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
            属主隔离：接口只返回登录用户自己的文档，<span className="mono">owner_id</span> 由后端从
            JWT 解析，前端无法伪造。
          </p>
        </div>
        <button type="button" className="btn btn-primary" onClick={() => setEditor({ mode: "create" })}>
          ＋ 新建文档
        </button>
      </div>

      <div className="card">
        {loading ? (
          <Loading />
        ) : error ? (
          <ErrorState message={error} onRetry={() => void load()} />
        ) : items.length === 0 ? (
          <EmptyState
            icon="📄"
            title="还没有文档"
            description="新建一篇文档，保存后自动切块、向量化并进入知识库，可在「知识库问答」里直接提问。"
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
                    <th style={{ width: 90 }}>索引状态</th>
                    <th style={{ width: 200 }}>操作</th>
                  </tr>
                </thead>
                <tbody>
                  {items.map((doc) => (
                    <tr key={doc.id}>
                      <td className="mono muted">{doc.id}</td>
                      <td className="doc-title-cell">{doc.title}</td>
                      <td className="muted doc-preview-cell">
                        {doc.content.trim() ? doc.content.slice(0, 60) : <em>（空正文）</em>}
                      </td>
                      <td><StatusBadge status={doc.status} /></td>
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
          onSaved={(saved) => {
            setEditor({ mode: "closed" });
            notify(editor.mode === "create" ? "文档已创建" : "文档已保存", "success");
            void load();
            // 新建后跳到最后一条所在页不是这里的目标；保留当前页由用户浏览即可
            void saved;
          }}
        />
      )}

      <Modal open={viewing !== null} title={viewing?.title ?? ""} onClose={() => setViewing(null)}>
        <div className="doc-view-meta muted text-sm">
          文档 ID：<span className="mono">{viewing?.id}</span> · 属主 ID：
          <span className="mono">{viewing?.owner_id}</span> · 索引状态：
          {viewing && <StatusBadge status={viewing.status} />}
        </div>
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

/** 新建/编辑共用的表单弹窗；编辑走 PATCH 且只提交被改动的字段 */
function DocumentEditor({
  doc,
  onClose,
  onSaved,
}: {
  doc: DocumentOut | null;
  onClose: () => void;
  onSaved: (doc: DocumentOut) => void;
}) {
  const isEdit = doc !== null;
  const [title, setTitle] = useState(doc?.title ?? "");
  const [content, setContent] = useState(doc?.content ?? "");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [fieldErrors, setFieldErrors] = useState<Record<string, string>>({});

  const handleSubmit = async (e: FormEvent) => {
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
      let saved: DocumentOut;
      if (isEdit) {
        // PATCH 语义：只发改过的字段；没改就不发（undefined 字段不会序列化进 JSON）
        const patch: { title?: string; content?: string } = {};
        if (title !== doc.title) patch.title = title;
        if (content !== doc.content) patch.content = content;
        if (Object.keys(patch).length === 0) {
          onClose();
          return;
        }
        saved = await documentsApi.patchDocument(doc.id, patch);
      } else {
        saved = await documentsApi.createDocument({ title, content });
      }
      onSaved(saved);
    } catch (err) {
      if (err instanceof ApiError) {
        if (err.code === "validation_error" && err.fieldErrors) {
          setFieldErrors(err.fieldErrors);
        } else if (err.code === "document_not_found") {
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
            placeholder="支持纯文本；第 6 周 RAG 会对正文做切片与向量化"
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
