/**
 * 图编排 Agent 问答页（第 9 周：LangGraph）—— 对应后端 /graph/* 三个接口。
 *
 * 与 W8 工具页的区别：W8 的过程是后端一个 while 循环里跑完的，前端只拿到最终 steps；
 * W9 把循环换成**显式状态图**（retrieve → agent ⇄ tools → confirm），每个节点边界都会
 * 写一次 checkpoint，所以对话可以「暂停 → 隔很久 → 换个请求/进程继续」。
 *
 * 本页三组教学观察点：
 * 1. steps 时间线按节点名展示，能看出条件边把流程带回 agent 的 ReAct 回环；
 * 2. 危险操作触发 interrupt 后展示审批卡片，批准/拒绝走 /graph/resume；
 * 3. 「查看 checkpoint 快照」直接读 /graph/state，看到图停在哪（next）、消息数、待审动作。
 *
 * 安全：前端只发 message / thread_id / 开关，不传 user_id；删除只在服务端批准之后执行。
 * 本页保持非流式（一次拿全 steps），用于和 W10 的 /stream 流式页做对照；
 * 那边的 token / tool / interrupt 都是逐帧 SSE 推来的。
 */

import { useState } from "react";
import { ApiError } from "@/api/client";
import * as graphApi from "@/api/graph";
import Markdown from "@/components/Markdown";

const SAMPLE_QUESTIONS = [
  "234×567 等于几？",
  "我有哪些文档？",
  "你好呀",
  "帮我删掉文档 7",
];

const NODE_LABEL = {
  retrieve: "检索",
  agent: "模型决策",
  tools: "工具执行",
  confirm: "人工审批",
};

export default function GraphPage() {
  const [message, setMessage] = useState("");
  const [threadId, setThreadId] = useState("");
  const [prefetch, setPrefetch] = useState(false);
  const [maxRounds, setMaxRounds] = useState(6);
  const [result, setResult] = useState(null);
  const [snapshot, setSnapshot] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);

  const showError = (err) =>
    setError(err instanceof ApiError ? err.message : "请求失败");

  const submit = async (e) => {
    e.preventDefault();
    if (!message.trim()) {
      setError("问题不能为空");
      return;
    }
    setBusy(true);
    setError(null);
    setSnapshot(null);
    try {
      // thread_id 为空 = 新开会话；非空 = 续接同一个 checkpoint 线程。
      const data = await graphApi.graphChat({
        message: message.trim(),
        thread_id: threadId || undefined,
        prefetch,
        max_rounds: maxRounds,
      });
      setResult(data);
      setThreadId(data.thread_id);
    } catch (err) {
      showError(err);
    } finally {
      setBusy(false);
    }
  };

  const decide = async (decision) => {
    if (!threadId) return;
    setBusy(true);
    setError(null);
    try {
      // 这里可以是几小时之后、甚至另一个进程发的请求：checkpoint 里存着断点。
      const data = await graphApi.graphResume({ thread_id: threadId, decision });
      setResult(data);
      setSnapshot(null);
    } catch (err) {
      showError(err);
    } finally {
      setBusy(false);
    }
  };

  const loadSnapshot = async () => {
    if (!threadId) return;
    setError(null);
    try {
      setSnapshot(await graphApi.graphState(threadId));
    } catch (err) {
      showError(err);
    }
  };

  const newThread = () => {
    setThreadId("");
    setResult(null);
    setSnapshot(null);
    setError(null);
  };

  return (
    <div className="page">
      <div className="page-header">
        <div>
          <h1 className="page-title">图编排 Agent</h1>
          <p className="page-subtitle">
            POST /graph/chat：显式状态图替代 W8 的 while 循环，节点边界写 checkpoint。
            危险操作先 <b>interrupt</b> 暂停等人确认，批准后才由服务端执行删除。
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
              placeholder="试试：算数、查文档、寒暄，或说「帮我删掉文档 7」触发审批"
            />
          </label>

          <div className="field-row-between" style={{ marginBlock: 14, gap: 10, flexWrap: "wrap" }}>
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
            <div className="temp-group">
              <label className="muted text-sm">
                <input
                  type="checkbox"
                  checked={prefetch}
                  onChange={(e) => setPrefetch(e.target.checked)}
                  style={{ marginInlineEnd: 6 }}
                />
                预检索
              </label>
              <label className="muted text-sm">
                最大轮数
                <input
                  className="input"
                  type="number"
                  min="1"
                  max="10"
                  value={maxRounds}
                  onChange={(e) => setMaxRounds(Number(e.target.value))}
                  style={{ width: 68, marginInlineStart: 8 }}
                  title="设小一点可观察熔断"
                />
              </label>
              <button type="button" className="btn btn-sm btn-secondary" onClick={newThread}>
                新会话
              </button>
              <button type="submit" className="btn btn-primary" disabled={busy}>
                {busy && <span className="spinner" />}
                {busy ? "图执行中…" : "提问"}
              </button>
            </div>
          </div>
        </form>

        {threadId && (
          <p className="muted text-sm mono" style={{ marginTop: 0 }}>
            thread_id：{threadId}
            <span className="muted">（checkpoint 主键，后端已按用户隔离）</span>
          </p>
        )}
        {error && <div className="alert alert-error">{error}</div>}

        {result && (
          <div className="chat-answer">
            <div className="chat-meta">
              <span className={`badge ${result.status === "done" ? "badge-success" : "badge-warning"}`}>
                {result.status === "done" ? "已完成" : "已暂停 · 等待审批"}
              </span>
              <span className="muted text-sm">agent 节点 {result.iterations} 轮</span>
              {result.error && <span className="badge badge-danger">{result.error}</span>}
            </div>
            {/* 模型输出走安全 Markdown：原生 HTML 只显示为文本，课程坑 7 */}
            <div className="chat-answer-body">
              <Markdown content={result.answer} />
            </div>

            {result.interrupt && (
              <div className="card" style={{ padding: 16, marginTop: 14 }}>
                <div className="field-label">⏸ 人工审批（LangGraph interrupt）</div>
                <p style={{ marginBlock: 8 }}>{result.interrupt.title}</p>
                <pre className="mono text-sm" style={{ whiteSpace: "pre-wrap", margin: 0 }}>
                  {JSON.stringify(result.interrupt.action, null, 2)}
                </pre>
                <p className="muted text-sm">
                  图已把当前 state 写入 checkpoint 并暂停。审批可以隔很久、换一个请求甚至
                  另一个进程提交；删除只会在「批准」之后由服务端执行，身份取自 token。
                </p>
                <div className="temp-group">
                  <button
                    type="button"
                    className="btn btn-sm btn-primary"
                    disabled={busy}
                    onClick={() => decide("approved")}
                  >
                    {busy ? "处理中…" : "批准删除"}
                  </button>
                  <button
                    type="button"
                    className="btn btn-sm btn-secondary"
                    disabled={busy}
                    onClick={() => decide("denied")}
                  >
                    拒绝
                  </button>
                </div>
              </div>
            )}

            <div style={{ marginTop: 16 }}>
              <div className="field-row-between" style={{ marginBottom: 8 }}>
                <div className="field-label" style={{ margin: 0 }}>
                  节点执行时间线（{result.steps.length} 步）
                </div>
                <button
                  type="button"
                  className="btn btn-sm btn-secondary"
                  onClick={loadSnapshot}
                  disabled={!threadId}
                >
                  查看 checkpoint 快照
                </button>
              </div>
              {result.steps.length === 0 ? (
                <p className="muted text-sm" style={{ margin: 0 }}>本次没有产生节点记录。</p>
              ) : (
                <div style={{ display: "grid", gap: 8 }}>
                  {result.steps.map((step, i) => (
                    <div key={`${i}-${step.node}-${step.iteration}`} className="card" style={{ padding: 12 }}>
                      <div className="field-row-between">
                        <strong className="mono">
                          {i + 1}. [{step.node}] {NODE_LABEL[step.node] ?? step.node}
                        </strong>
                        <span className="muted text-sm mono">第 {step.iteration} 轮</span>
                      </div>
                      <p className="muted text-sm" style={{ margin: "6px 0 0" }}>
                        {step.detail}
                      </p>
                    </div>
                  ))}
                </div>
              )}
            </div>

            {snapshot && (
              <div className="card" style={{ padding: 12, marginTop: 12 }}>
                <div className="field-label">checkpoint 快照 · GET /graph/state</div>
                <p className="mono text-sm" style={{ margin: "6px 0 0" }}>
                  next: {snapshot.next.length ? snapshot.next.join(", ") : "(空，图已结束)"}
                </p>
                <p className="mono text-sm" style={{ margin: "4px 0 0" }}>
                  iterations: {snapshot.iterations} · messages: {snapshot.messages}
                </p>
                {snapshot.pending_action && (
                  <p className="mono text-sm" style={{ margin: "4px 0 0", whiteSpace: "pre-wrap" }}>
                    pending_action: {JSON.stringify(snapshot.pending_action)}
                  </p>
                )}
              </div>
            )}
          </div>
        )}
      </section>
    </div>
  );
}
