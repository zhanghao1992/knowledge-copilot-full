/**
 * 知识库问答页（第 6/7 周：RAG）—— 对应后端 POST /rag/ask。
 *
 * 与「单轮问答」的区别：
 * - 问题先被 embedding 向量化，在「当前用户自己的文档」里做混合检索
 *   （向量 + BM25 两路召回 → RRF 融合，属主隔离在检索层强制）；
 * - 检索到的父块整节被塞进 prompt，模型只能依据片段回答，且带来源 [n]；
 * - hit_count=0 时后端根本不调模型，直接返回"根据现有资料无法回答"（省钱 + 抗幻觉）。
 *
 * 本周先做非流式最小闭环；SSE 打字机、异步索引状态刷新按课程在第 10 周接入。
 */

import { useState } from "react";
import { ApiError } from "@/api/client";
import * as ragApi from "@/api/rag";
import Markdown from "@/components/Markdown";

const SAMPLE_QUESTIONS = [
  "公司年假有几天？没休完怎么办？",
  "报销单需要谁签字？",
  "入职发什么设备？",
];

export default function RagPage() {
  // 与单轮问答页同一套四状态；result 多了 hit_count 与 sources（检索证据）
  const [question, setQuestion] = useState("");
  const [result, setResult] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);

  const submit = async (e) => {
    e.preventDefault();
    if (!question.trim()) {
      setError("问题不能为空");
      return;
    }
    setBusy(true);
    setError(null);
    setResult(null);
    try {
      // 一次请求里后端完成「embedding → 混合检索 → 拼 prompt → LLM 生成」整条 RAG 链，
      // 前端只发问题，不参与检索；owner 过滤完全由后端依据 token 完成
      setResult(await ragApi.askRag({ question: question.trim() }));
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "请求失败");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="page">
      <div className="page-header">
        <div>
          <h1 className="page-title">知识库问答</h1>
          <p className="page-subtitle">
            POST /rag/ask：问题向量化 → 只检索<b>你自己的文档</b>（属主隔离在检索层强制）→
            模型依据片段回答并标注来源。先去「我的文档」上传资料再提问。
          </p>
        </div>
      </div>

      <section className="card" style={{ padding: 20 }}>
        <form onSubmit={submit}>
          <label className="field">
            <span className="field-label">问题（1~2000 字）</span>
            <textarea
              className="input"
              rows={3}
              value={question}
              maxLength={2000}
              onChange={(e) => setQuestion(e.target.value)}
              placeholder="基于你的文档提问，例如：年假有几天？"
            />
          </label>

          <div className="field-row-between" style={{ marginBlock: 14 }}>
            <div className="temp-group">
              {SAMPLE_QUESTIONS.map((q) => (
                <button
                  key={q}
                  type="button"
                  className="btn btn-sm btn-secondary"
                  onClick={() => setQuestion(q)}
                >
                  {q}
                </button>
              ))}
            </div>
            <button type="submit" className="btn btn-primary" disabled={busy}>
              {busy && <span className="spinner" />}
              {busy ? "检索 + 生成中…" : "提问"}
            </button>
          </div>
        </form>

        {error && <div className="alert alert-error">{error}</div>}

        {result && (
          <div className="chat-answer">
            <div className="chat-meta">
              <span
                className={`badge ${result.hit_count > 0 ? "badge-success" : "badge-warning"}`}
                title="命中的切块数；0 表示你的文档里没有相关内容"
              >
                命中 {result.hit_count} 个片段
              </span>
            </div>
            {/* 模型输出走安全 Markdown：原生 HTML 只显示为文本，课程坑 7 */}
            <div className="chat-answer-body">
              <Markdown content={result.answer} />
            </div>

            {result.sources.length > 0 && (
              <div style={{ marginTop: 16 }}>
                <div className="field-label" style={{ marginBottom: 8 }}>
                  参考来源（混合检索：向量距离 / BM25 分 / RRF 融合分）
                </div>
                <div style={{ display: "grid", gap: 8 }}>
                  {result.sources.map((s) => (
                    <div key={`${s.doc_id}-${s.chunk_idx}`} className="card" style={{ padding: 12 }}>
                      <div className="field-row-between">
                        <strong>
                          [{s.index}] {s.title}
                          {s.section ? <span className="muted"> · {s.section}</span> : null}
                        </strong>
                        <span className="muted text-sm mono">
                          chunk #{s.chunk_idx}
                          {/* 纯 BM25 命中的来源没有向量距离，纯向量命中的没有 BM25 分，
                              任一字段都可能为 null，必须显式判空否则 toFixed 直接白屏 */}
                          {s.distance != null ? ` · dist ${s.distance.toFixed(4)}` : ""}
                          {s.keyword_score != null ? ` · bm25 ${s.keyword_score.toFixed(2)}` : ""}
                          {` · rrf ${s.rrf_score.toFixed(5)}`}
                        </span>
                      </div>
                      <p className="muted text-sm" style={{ margin: "6px 0 0" }}>
                        {s.snippet}
                      </p>
                    </div>
                  ))}
                </div>
              </div>
            )}
          </div>
        )}
      </section>
    </div>
  );
}
