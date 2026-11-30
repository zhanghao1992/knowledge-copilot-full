/**
 * 第 10 周 SSE 全栈联调页：把 W9 的图编排换成逐帧流式体验。
 *
 * 对应后端 POST /graph/chat/stream 与 /graph/resume/stream，事件协议见 api/stream.js。
 * 本页把课程 §3.5 的消息状态机完整落地：
 *   idle → streaming → done / error（可重试）/ aborted（用户主动停）
 *
 * 五个教学观察点：
 * 1. 打字机：token 事件逐字追加，用函数式 setState 避免异步回调拿到旧闭包值；
 * 2. 停止生成：AbortController.abort() 停前端读取，后端检测断连取消上游模型调用；
 * 3. 工具时间线：tool 事件逐帧展示 running/done，按 (node, iteration, status) 去重
 *    —— LangGraph 从 checkpoint 恢复时会重放已跑过的节点，不去重就会重复显示；
 * 4. interrupt 卡片：暂停时保存 meta.thread_id，审批后**原样带回** resume（课程坑 9）；
 * 5. 安全渲染：模型输出统一走 components/Markdown.jsx（react-markdown），
 *    它走「Markdown → 语法树 → React 元素」，夹在 Markdown 里的原生 HTML 只会
 *    原样显示成文本；绝不用 dangerouslySetInnerHTML / rehype-raw —— 模型可能被
 *    提示注入污染，解析原始 HTML 等于存储型 XSS（课程坑 7）。用户自己发的消息
 *    不做 Markdown 渲染，保持纯文本节点。
 */

import { useRef, useState } from "react";
import { ApiError } from "@/api/client";
import { streamGraphChat, streamGraphResume } from "@/api/stream";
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

const STATUS_LABEL = {
  streaming: "生成中",
  done: "已完成",
  error: "失败",
  aborted: "已停止",
  waiting: "等待审批",
};

let messageSeq = 0;
const nextId = () => `m${++messageSeq}`;

export default function StreamPage() {
  const [input, setInput] = useState("");
  const [messages, setMessages] = useState([]);
  const [threadId, setThreadId] = useState("");
  const [pending, setPending] = useState(null); // interrupt 待确认卡片
  const [error, setError] = useState(null);
  const [events, setEvents] = useState([]); // 教学用：最近收到的原始事件
  const abortRef = useRef(null);

  const busy = messages.some((m) => m.status === "streaming");

  /** 函数式更新某条消息；所有流式回调都走这里，杜绝闭包旧值导致丢字。 */
  const patchMessage = (id, patch) => {
    setMessages((prev) =>
      prev.map((m) => (m.id === id ? { ...m, ...(typeof patch === "function" ? patch(m) : patch) } : m)),
    );
  };

  const logEvent = (event, data) => {
    setEvents((prev) => [...prev.slice(-39), { event, brief: brief(data) }]);
  };

  /** 把一帧事件应用到当前 assistant 消息上；这是整页唯一的事件分派处。 */
  const applyEvent = (assistantId, { event, data }) => {
    logEvent(event, data);
    switch (event) {
      case "meta":
        // 必须先存 thread_id：后面收到 interrupt 时确认卡片要靠它 resume。
        setThreadId(data.thread_id);
        break;
      case "token":
        patchMessage(assistantId, (m) => ({ text: m.text + (data.delta ?? "") }));
        break;
      case "sources":
        patchMessage(assistantId, { sources: data.sources ?? [] });
        break;
      case "tool":
        patchMessage(assistantId, (m) => ({
          tools: dedupeTool([...(m.tools ?? []), data]),
        }));
        break;
      case "interrupt":
        // 暂停不是失败：这一轮流正常结束，状态标 waiting 并弹出卡片。
        setPending({ ...data, thread_id: data.thread_id || threadId });
        patchMessage(assistantId, { status: "waiting" });
        break;
      case "error":
        // 流中错误：HTTP 仍是 200，只有这一帧能告诉用户出事了。
        patchMessage(assistantId, { status: "error", errorText: data.message });
        break;
      case "done":
        patchMessage(assistantId, (m) => ({
          status:
            m.status === "error"
              ? "error"
              : data.finish_reason === "error"
                ? "error"
                : data.finish_reason === "interrupted"
                  ? "waiting"
                  : "done",
          usage: data.usage,
          finishReason: data.finish_reason,
          errorText: data.finish_reason === "error" ? "生成过程中出错，可点重试" : m.errorText,
        }));
        break;
      default:
        break;
    }
  };

  const runStream = async ({
    body,
    resume = false,
    assistantId,
    lastPrompt = "",
  }) => {
    const controller = new AbortController();
    abortRef.current = controller;
    setError(null);
    patchMessage(assistantId, { status: "streaming", prompt: lastPrompt });
    try {
      const fn = resume ? streamGraphResume : streamGraphChat;
      await fn(body, {
        signal: controller.signal,
        onEvent: (frame) => applyEvent(assistantId, frame),
      });
      // 流自然结束但没收到 done（例如被网关截断）：兜底收敛状态
      patchMessage(assistantId, (m) =>
        m.status === "streaming" ? { ...m, status: "done" } : m,
      );
    } catch (err) {
      if (err?.name === "AbortError") {
        patchMessage(assistantId, { status: "aborted" });
      } else {
        patchMessage(assistantId, {
          status: "error",
          errorText: err instanceof ApiError ? err.message : `请求失败：${err?.message ?? err}`,
        });
      }
    } finally {
      abortRef.current = null;
    }
  };

  const send = (text) => {
    const prompt = (text ?? input).trim();
    if (!prompt || busy) return;
    const assistantId = nextId();
    // 一次加两条：user 消息固定，assistant 消息先用空文本占位，后续逐 token 追加
    setMessages((prev) => [
      ...prev,
      { id: nextId(), role: "user", text: prompt, status: "done" },
      {
        id: assistantId,
        role: "assistant",
        text: "",
        status: "streaming",
        tools: [],
        sources: [],
        prompt,
      },
    ]);
    setPending(null);
    setInput("");
    runStream({
      body: { message: prompt, thread_id: threadId || undefined, max_rounds: 6 },
      assistantId,
      lastPrompt: prompt,
    });
  };

  const stop = () => abortRef.current?.abort();

  const decide = (decision) => {
    if (!pending?.thread_id) return;
    const assistantId = nextId();
    setMessages((prev) => [
      ...prev,
      {
        id: assistantId,
        role: "assistant",
        text: "",
        status: "streaming",
        tools: [],
        sources: [],
        prompt: `审批：${decision}`,
      },
    ]);
    setPending(null);
    // 关键：thread_id 用首轮 meta 里的完整 key，换一个就找不到 checkpoint
    runStream({
      body: { thread_id: pending.thread_id, decision },
      resume: true,
      assistantId,
    });
  };

  const retry = (m) => {
    if (!m.prompt || busy) return;
    patchMessage(m.id, {
      status: "streaming",
      text: "",
      tools: [],
      sources: [],
      errorText: null,
    });
    setPending(null);
    runStream({
      body: { message: m.prompt, thread_id: threadId || undefined },
      assistantId: m.id,
      lastPrompt: m.prompt,
    });
  };

  const newThread = () => {
    if (busy) abortRef.current?.abort();
    setMessages([]);
    setThreadId("");
    setPending(null);
    setError(null);
    setEvents([]);
  };

  return (
    <div className="page">
      <div className="page-header">
        <div>
          <h1 className="page-title">流式问答（SSE 联调）</h1>
          <p className="page-subtitle">
            POST /graph/chat/stream：手写 fetch + ReadableStream 按 <code className="inline-code">\n\n</code> 分帧，
            逐字渲染、可随时停止；工具过程与危险操作确认卡片都在同一条事件流里推进。
          </p>
        </div>
      </div>

      <section className="card" style={{ padding: 20 }}>
        <div className="temp-group" style={{ marginBottom: 12, flexWrap: "wrap" }}>
          {SAMPLE_QUESTIONS.map((q) => (
            <button
              key={q}
              type="button"
              className="btn btn-sm btn-secondary"
              onClick={() => setInput(q)}
            >
              {q}
            </button>
          ))}
          <button type="button" className="btn btn-sm btn-secondary" onClick={newThread}>
            新会话
          </button>
          <span className="muted text-sm mono">
            thread_id：{threadId || "(等待 meta)"}
          </span>
        </div>

        {error && <div className="alert alert-error">{error}</div>}

        <div
          className="convo-messages"
          style={{ minHeight: 220, maxHeight: 460, overflowY: "auto", padding: 4 }}
        >
          {messages.length === 0 && (
            <p className="muted text-sm" style={{ margin: 0 }}>
              还没有消息。发一个问题，观察 token 是怎么一帧一帧拼成答案的。
            </p>
          )}
          {messages.map((m) => (
            <div key={m.id} style={{ display: "flex", flexDirection: "column", gap: 6 }}>
              <div className={`bubble ${m.role === "user" ? "bubble-user" : "bubble-assistant"}`}>
                <div className="bubble-role">
                  {m.role === "user" ? "你" : "助手"}
                  {m.role === "assistant" && (
                    <>
                      {" · "}
                      <span className={`badge ${badgeClass(m.status)}`}>
                        {STATUS_LABEL[m.status] ?? m.status}
                      </span>
                      {m.status === "streaming" && <span className="spinner" style={{ marginInlineStart: 6 }} />}
                    </>
                  )}
                </div>
                {/* 安全：assistant 输出走 Markdown 组件（夹生 HTML 只显示为文本，
                    课程坑 7）；用户消息是自己输入的纯文本，直接文本节点渲染即可。 */}
                <div className="bubble-content">
                  {m.role === "assistant" ? (
                    m.text ? (
                      <Markdown content={m.text} />
                    ) : (
                      m.status === "streaming" && "……"
                    )
                  ) : (
                    m.text
                  )}
                </div>
                {m.errorText && (
                  <div className="alert alert-error text-sm" style={{ marginTop: 8 }}>
                    {m.errorText}
                    {m.prompt && (
                      <button
                        type="button"
                        className="btn btn-sm btn-secondary"
                        style={{ marginInlineStart: 10 }}
                        onClick={() => retry(m)}
                        disabled={busy}
                      >
                        重试
                      </button>
                    )}
                  </div>
                )}
                {m.usage && (
                  <div className="muted text-sm mono" style={{ marginTop: 6 }}>
                    tokens {m.usage.prompt_tokens} + {m.usage.completion_tokens} ·{" "}
                    {m.finishReason}
                  </div>
                )}
              </div>

              {m.role === "assistant" && m.tools?.length > 0 && (
                <div style={{ display: "grid", gap: 4, marginInlineStart: 8 }}>
                  {m.tools.map((t, i) => (
                    <div key={`${t.node}-${t.iteration}-${t.status}-${i}`} className="muted text-sm mono">
                      <span className={`badge ${t.status === "failed" ? "badge-danger" : t.status === "running" ? "badge-warning" : "badge-success"}`}>
                        {t.status}
                      </span>{" "}
                      [{NODE_LABEL[t.node] ?? t.node}] {t.tool ? `${t.tool} · ` : ""}
                      {t.detail || ""}
                    </div>
                  ))}
                </div>
              )}

              {m.role === "assistant" && m.sources?.length > 0 && (
                <details style={{ marginInlineStart: 8 }}>
                  <summary className="muted text-sm">引用来源（{m.sources.length}）</summary>
                  {m.sources.map((s) => (
                    <div key={s.index} className="card text-sm" style={{ padding: 8, marginTop: 4 }}>
                      [{s.index}] {s.doc_title || "资料片段"} {s.section && `· ${s.section}`}
                      <div className="muted">{s.snippet}</div>
                    </div>
                  ))}
                </details>
              )}
            </div>
          ))}
        </div>

        {pending && (
          <div className="card" style={{ padding: 16, marginTop: 14, borderColor: "var(--color-warning)" }}>
            <div className="field-label">人工审批（LangGraph interrupt）</div>
            <p style={{ marginBlock: 8 }}>{pending.title}</p>
            <pre className="mono text-sm" style={{ whiteSpace: "pre-wrap", margin: 0 }}>
              {JSON.stringify(pending.action ?? {}, null, 2)}
            </pre>
            <p className="muted text-sm">
              图已把 state 写入 checkpoint 并暂停。审批必须用首轮 meta 的 thread_id（{pending.thread_id}）
              在同一对话里 resume；换 id 就找不到暂停点。
            </p>
            <div className="temp-group">
              <button type="button" className="btn btn-sm btn-primary" onClick={() => decide("approved")}>
                批准删除
              </button>
              <button type="button" className="btn btn-sm btn-secondary" onClick={() => decide("denied")}>
                拒绝
              </button>
            </div>
          </div>
        )}

        <div className="convo-composer" style={{ paddingInline: 0, paddingBottom: 0 }}>
          <textarea
            className="input"
            rows={2}
            value={input}
            maxLength={4000}
            onChange={(e) => setInput(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) {
                e.preventDefault();
                send();
              }
            }}
            placeholder="输入问题，Ctrl/⌘ + Enter 发送"
          />
          {busy ? (
            <button type="button" className="btn btn-danger" onClick={stop}>
              停止生成
            </button>
          ) : (
            <button type="button" className="btn btn-primary" onClick={() => send()} disabled={!input.trim()}>
              发送
            </button>
          )}
        </div>

        <details style={{ marginTop: 16 }}>
          <summary className="muted text-sm">事件流诊断（最近 {events.length} 帧）</summary>
          <p className="muted text-sm">
            这里显示解析后的 SSE 事件，用来观察半包拼接是否正确、事件顺序是否符合
            meta → token/tool → done 的协议。
          </p>
          <pre className="mono text-sm" style={{ whiteSpace: "pre-wrap", maxHeight: 180, overflowY: "auto" }}>
            {events.length
              ? events.map((e, i) => `${i + 1}. ${e.event.padEnd(10)} ${e.brief}`).join("\n")
              : "(暂无)"}
          </pre>
        </details>
      </section>
    </div>
  );
}

function badgeClass(status) {
  if (status === "error") return "badge-danger";
  if (status === "waiting") return "badge-warning";
  if (status === "done") return "badge-success";
  if (status === "aborted") return "badge-user";
  return "badge-admin";
}

/** 事件诊断里只留一行摘要，避免把整段 token 刷屏。 */
function brief(data) {
  if (data?.delta !== undefined) return JSON.stringify(data.delta);
  const copy = { ...data };
  if (copy.sources) copy.sources = `${copy.sources.length} 条`;
  if (copy.steps) copy.steps = `${copy.steps.length} 步`;
  return JSON.stringify(copy).slice(0, 120);
}

/**
 * 工具时间线去重：LangGraph 从 checkpoint 恢复时会重放已执行节点，
 * 同一个 (node, iteration, status, tool) 的事件可能再来一次。
 * 保留首次出现、但允许 running → done 的状态推进。
 */
function dedupeTool(list) {
  const seen = new Map();
  for (const item of list) {
    const key = `${item.node}|${item.iteration}|${item.status}|${item.tool ?? ""}`;
    if (!seen.has(key)) seen.set(key, item);
  }
  return [...seen.values()];
}
