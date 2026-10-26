/**
 * 结构化输出页 —— 对应后端 POST /chat/tags（第 5 周）。
 *
 * 教学点：普通对话模型返回的是自由文本；这里用 Pydantic 模型 DocumentTags 约束输出：
 *   summary ≤30 字 / tags 最多 5 个 / category 固定四分类。
 * 后端优先用 SDK 的 response_format 解析，DeepSeek 不支持时退 JSON mode + model_validate。
 * 前端拿到的是**已校验的类型安全对象**，可以直接渲染，不用自己 JSON.parse 兜底。
 */

import { useState } from "react";
import { ApiError } from "@/api/client";
import * as chatApi from "@/api/chat";

const SAMPLE = `我们计划在下个版本给知识副驾加上权限分级：免费用户每天只能问 20 次，
企业版不限量并开放文档批量上传。商务侧已和两家试点客户谈妥，预计下月中旬上线。`;

// 分类 → 徽章样式的映射表；分类集合是后端 Pydantic 固定的四选一，
// 前端只决定怎么展示，无法也不需要提交 category（由模型产出、后端校验）
const CATEGORY_STYLE = {
  技术: "badge-user",
  产品: "badge-success",
  商务: "badge-warning",
  其他: "badge",
};

export default function TagsPage() {
  // 默认填示例文本，打开页面就能直接体验结构化输出
  const [content, setContent] = useState(SAMPLE);
  const [result, setResult] = useState(null); // 成功后是 {summary, tags, category}
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);

  const submit = async (e) => {
    e.preventDefault();
    if (!content.trim()) {
      setError("文本不能为空");
      return;
    }
    setBusy(true);
    setError(null);
    setResult(null);
    try {
      setResult(await chatApi.extractTags({ content: content.trim() }));
    } catch (err) {
      // 结构化解析失败后端会重试一次，仍失败给 422 风格错误
      setError(err instanceof ApiError ? err.message : "请求失败");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="page">
      <div className="page-header">
        <div>
          <h1 className="page-title">结构化输出</h1>
          <p className="page-subtitle">
            POST /chat/tags：让 LLM 返回<b>固定 schema</b>（摘要 / 标签 / 四分类）。
            后端用 Pydantic 同时校验 HTTP 入参与 LLM 出参，前端拿到即类型安全。
          </p>
        </div>
      </div>

      <div className="tags-layout">
        <section className="card" style={{ padding: 20 }}>
          <form onSubmit={submit}>
            <label className="field">
              <span className="field-label">待处理文本（1~20000 字）</span>
              <textarea
                className="input"
                rows={12}
                value={content}
                maxLength={20000}
                onChange={(e) => setContent(e.target.value)}
              />
              <span className="field-hint">{content.length} / 20000</span>
            </label>
            <div className="field-row-between" style={{ marginTop: 12 }}>
              <button
                type="button"
                className="btn btn-ghost btn-sm"
                onClick={() => setContent(SAMPLE)}
              >
                填入示例
              </button>
              <button type="submit" className="btn btn-primary" disabled={busy}>
                {busy && <span className="spinner" />}
                {busy ? "解析中…" : "生成摘要与标签"}
              </button>
            </div>
          </form>
          {error && <div className="alert alert-error" style={{ marginTop: 14 }}>{error}</div>}
        </section>

        <section className="card tags-result">
          {!result && !busy && (
            <div className="muted" style={{ padding: 24 }}>
              <div style={{ fontSize: 30, marginBottom: 8 }}>🏷️</div>
              结果会显示在这里：一句话摘要、最多 5 个标签、一个分类。
            </div>
          )}
          {result && (
            <div style={{ padding: 20, display: "flex", flexDirection: "column", gap: 16 }}>
              <div>
                <div className="field-label">摘要（≤30 字）</div>
                <p style={{ margin: "6px 0 0", fontSize: 15, lineHeight: 1.6 }}>
                  {result.summary}
                  <span className="muted text-sm mono" style={{ marginLeft: 8 }}>
                    {result.summary.length}/30
                  </span>
                </p>
              </div>
              <div>
                <div className="field-label">分类</div>
                <span className={`badge ${CATEGORY_STYLE[result.category]}`} style={{ marginTop: 6 }}>
                  {result.category}
                </span>
              </div>
              <div>
                <div className="field-label">标签（最多 5 个）</div>
                <div className="tag-chip-row">
                  {result.tags.length === 0 && <span className="muted text-sm">（无标签）</span>}
                  {result.tags.map((t) => (
                    <span key={t} className="tag-chip">#{t}</span>
                  ))}
                </div>
              </div>
              {/* 折叠展示原始 JSON：帮助对照「LLM 自由输出 → 后端校验/规整成对象」的结果 */}
              <details className="tags-raw">
                <summary className="muted text-sm">查看原始 JSON（Pydantic 校验后）</summary>
                <pre className="doc-view-content mono">{JSON.stringify(result, null, 2)}</pre>
              </details>
            </div>
          )}
        </section>
      </div>
    </div>
  );
}
