/**
 * 工具 Agent 问答页（第 8 周：Function Calling）—— 对应后端 POST /agent/chat。
 *
 * 与前面几周最大的区别：模型不再只「说」，它会先产出「想调哪个工具、参数是什么」，
 * 由**后端代码**真正执行，再把结果回灌给模型继续决策（可能连着调几个工具）。
 * 所以这个页除了答案，还要把每一步工具调用画成过程卡片——这是 Agent 可观测性的最小形态。
 *
 * 教学要点：
 * - 前端只发 message/history/max_iterations，不参与工具执行，也拿不到任何凭证；
 * - history 由前端带上最近几轮，后端按「轮次组」做最小滑窗（不会切断 tool_calls/回执）；
 * - steps[].arguments 是模型给的原始 JSON 字符串，错误参数也能看到，方便做故障注入实验。
 *
 * 本周非流式；SSE 打字机排在第 10 周，危险操作的人机审批已在 W9 图编排页
 * （/graph）用 LangGraph interrupt 落地，那里还能观察 checkpoint 快照。
 */

import { useState } from "react";
import { ApiError } from "@/api/client";
import * as toolsApi from "@/api/tools";
import Markdown from "@/components/Markdown";

const SAMPLE_QUESTIONS = [
  "234×567 等于几？",
  "北京今天天气怎么样？",
  "我有哪些文档？",
  "公司年假有几天？",
];

const HISTORY_LIMIT = 6;

export default function ToolsPage() {
  const [message, setMessage] = useState("");
  const [maxIterations, setMaxIterations] = useState(6);
  const [history, setHistory] = useState([]);
  const [result, setResult] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);

  const submit = async (e) => {
    e.preventDefault();
    if (!message.trim()) {
      setError("问题不能为空");
      return;
    }
    setBusy(true);
    setError(null);
    setResult(null);
    try {
      // 一次 HTTP 请求里，后端可能跑多轮「问模型 → 执行工具 → 回灌」，
      // 前端只是等最终结果；过程全在 steps 里一次性返回
      const data = await toolsApi.agentChat({
        message: message.trim(),
        history,
        max_iterations: maxIterations,
      });
      setResult(data);
      // 本地只保留最近几轮，配合后端滑窗演示「历史不会无限膨胀」
      setHistory((prev) =>
        [...prev, { role: "user", content: message.trim() }, { role: "assistant", content: data.answer }]
          .slice(-HISTORY_LIMIT)
      );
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
          <h1 className="page-title">工具 Agent</h1>
          <p className="page-subtitle">
            POST /agent/chat：模型产出调用意图 → 服务端白名单校验并执行 → 结果回灌 → 模型再答。
            模型<b>不会</b>执行代码；身份只取自 token，工具参数一律 Pydantic 校验。
          </p>
        </div>
      </div>

      <section className="card" style={{ padding: 20 }}>
        <form onSubmit={submit}>
          <label className="field">
            <span className="field-label">问题（1~4000 字）</span>
            <textarea
              className="input"
              rows={3}
              value={message}
              maxLength={4000}
              onChange={(e) => setMessage(e.target.value)}
              placeholder="试试：算数、查天气、列我的文档，或问私有资料"
            />
          </label>

          <div className="field-row-between" style={{ marginBlock: 14 }}>
            <div className="temp-group">
              {SAMPLE_QUESTIONS.map((q) => (
                <button
                  key={q}
                  type="button"
                  className="btn btn-sm btn-secondary"
                  onClick={() => setMessage(q)}
                >
                  {q}
                </button>
              ))}
            </div>
            <label className="muted text-sm">
              最大轮数
              <input
                className="input"
                type="number"
                min="1"
                max="10"
                value={maxIterations}
                onChange={(e) => setMaxIterations(Number(e.target.value))}
                style={{ width: 72, marginInlineStart: 8 }}
                title="设成 1 可观察工具循环熔断"
              />
            </label>
            <button type="submit" className="btn btn-primary" disabled={busy}>
              {busy && <span className="spinner" />}
              {busy ? "模型决策中…" : "提问"}
            </button>
          </div>
        </form>

        {error && <div className="alert alert-error">{error}</div>}

        {result && (
          <div className="chat-answer">
            <div className="chat-meta">
              <span className="badge badge-success">循环 {result.iterations} 轮</span>
              <span className="muted text-sm mono">
                {result.model} · prompt {result.prompt_tokens} / completion {result.completion_tokens} tokens
              </span>
              {result.truncated && (
                <span className="badge badge-warning" title="达到 max_iterations 上限，已熔断">
                  已熔断
                </span>
              )}
            </div>
            {/* 模型输出走安全 Markdown：原生 HTML 只显示为文本，课程坑 7 */}
            <div className="chat-answer-body">
              <Markdown content={result.answer} />
            </div>

            <div style={{ marginTop: 16 }}>
              <div className="field-label" style={{ marginBottom: 8 }}>
                工具执行过程（{result.steps.length} 步，对应后端 role=tool 回灌记录）
              </div>
              {result.steps.length === 0 ? (
                <p className="muted text-sm" style={{ margin: 0 }}>
                  本次没有调用工具——模型判断可以直接回答。这正是「自主决定要不要查」的意义。
                </p>
              ) : (
                <div style={{ display: "grid", gap: 8 }}>
                  {result.steps.map((step, i) => (
                    <div key={`${step.iteration}-${step.name}-${i}`} className="card" style={{ padding: 12 }}>
                      <div className="field-row-between">
                        <strong className="mono">
                          第 {step.iteration} 轮 · {step.name}
                        </strong>
                        <span className={`badge ${step.ok ? "badge-success" : "badge-danger"}`}>
                          {step.ok ? "执行成功" : "错误已回灌"}
                        </span>
                      </div>
                      <p className="muted text-sm mono" style={{ margin: "6px 0 0", whiteSpace: "pre-wrap" }}>
                        参数：{step.arguments}
                      </p>
                      <p className="muted text-sm mono" style={{ margin: "4px 0 0", whiteSpace: "pre-wrap" }}>
                        结果：{step.result}
                      </p>
                    </div>
                  ))}
                </div>
              )}
            </div>
          </div>
        )}
      </section>
    </div>
  );
}
