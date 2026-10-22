/**
 * 单轮问答页 —— 对应后端 POST /chat（第 5 周，非流式，不落库）。
 *
 * 教学点：
 * - 模型无状态：这里每次都是独立请求，不带历史；要上下文去「多轮会话」页。
 * - 读懂返回：finish_reason（stop/length）、真实 usage（prompt/completion tokens，输出更贵）
 *   与 tiktoken 本地估算的对照。
 * - LLM 错误走统一信封（llm_unauthorized / llm_rate_limited / llm_bad_request …），
 *   这里原样展示，为第 10 周 SSE 的 event:error 体验打底。
 */

import { type FormEvent, useState } from "react";
import { ApiError } from "@/api/client";
import * as chatApi from "@/api/chat";
import type { ChatOut } from "@/api/types";

const PRESETS: { label: string; value: number; hint: string }[] = [
  { label: "0 稳定", value: 0, hint: "抽取/分类" },
  { label: "0.3 默认", value: 0.3, hint: "问答" },
  { label: "1 发散", value: 1, hint: "创作" },
];

export default function ChatPage() {
  const [message, setMessage] = useState("用一句话解释什么是 RAG");
  const [temperature, setTemperature] = useState(0.3);
  const [result, setResult] = useState<ChatOut | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (!message.trim()) {
      setError("问题不能为空");
      return;
    }
    setBusy(true);
    setError(null);
    setResult(null);
    try {
      setResult(await chatApi.chatOnce({ message: message.trim(), temperature }));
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
          <h1 className="page-title">单轮问答</h1>
          <p className="page-subtitle">
            POST /chat：一次请求一次回答，<b>不带历史、不落库</b>，用来理解模型本身无状态。
            打字机流式按课程安排在第 10 周接入。
          </p>
        </div>
      </div>

      <section className="card" style={{ padding: 20 }}>
        <form onSubmit={submit}>
          <label className="field">
            <span className="field-label">问题（1~8000 字）</span>
            <textarea
              className="input"
              rows={4}
              value={message}
              maxLength={8000}
              onChange={(e) => setMessage(e.target.value)}
              placeholder="问点什么…"
            />
          </label>

          <div className="field-row-between" style={{ marginBlock: 14 }}>
            <div className="temp-group">
              {PRESETS.map((p) => (
                <button
                  key={p.label}
                  type="button"
                  className={`btn btn-sm ${temperature === p.value ? "btn-primary" : "btn-secondary"}`}
                  onClick={() => setTemperature(p.value)}
                  title={p.hint}
                >
                  {p.label}
                </button>
              ))}
              <span className="muted text-sm">temperature = {temperature}</span>
            </div>
            <button type="submit" className="btn btn-primary" disabled={busy}>
              {busy && <span className="spinner" />}
              {busy ? "思考中…" : "发送"}
            </button>
          </div>
        </form>

        {error && <div className="alert alert-error">{error}</div>}

        {result && (
          <div className="chat-answer">
            <div className="chat-answer-body">{result.answer}</div>
            <div className="chat-meta">
              <span className="badge badge-user">model: {result.model}</span>
              <span
                className={`badge ${result.finish_reason === "stop" ? "badge-success" : "badge-warning"}`}
                title={result.finish_reason === "stop" ? "正常结束" : "可能被 max_tokens 截断"}
              >
                finish_reason: {result.finish_reason}
              </span>
              <span className="muted text-sm mono">
                tokens 真实 {result.prompt_tokens}+{result.completion_tokens}
                （估算输入 {result.estimated_prompt_tokens}）
              </span>
            </div>
          </div>
        )}
      </section>
    </div>
  );
}
