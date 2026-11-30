/**
 * 多轮会话页 —— 对应后端 /conversations（第 5 周）。
 *
 * 关键认知：模型本身无状态，「记忆」= 我们把会话历史存库，每次发消息时后端
 * 全量拼 system + 历史再调用模型。可亲自验证：在一个会话里说「我叫张三」，
 * 再问「我叫什么」能答对；换一个新会话就答不出。
 *
 * 左侧会话列表（属主隔离，别人的会话后端 404），右侧消息流 + 发送框。
 * 本周消费非流式 POST；SSE 打字机在第 10 周。
 */

import { useCallback, useEffect, useState } from "react";
import { ApiError } from "@/api/client";
import * as chatApi from "@/api/chat";
import { EmptyState, ErrorState, Loading } from "@/components/StateViews";
import Markdown from "@/components/Markdown";

export default function ConversationsPage() {
  // 左栏：会话列表。初值用 null（不是 []）区分「尚未加载」与「加载完但为空」，
  // 这样首屏能显示 Loading 而不是误显示 EmptyState
  const [conversations, setConversations] = useState(null);
  const [listError, setListError] = useState(null);
  const [activeId, setActiveId] = useState(null);

  // 右栏：当前会话消息、输入草稿、发送中、发送错误
  const [messages, setMessages] = useState([]);
  const [draft, setDraft] = useState("");
  const [busy, setBusy] = useState(false);
  const [sendError, setSendError] = useState(null);

  // useCallback 固定函数引用，才能安全地放进下面 useEffect 的依赖数组
  const loadConversations = useCallback(async () => {
    setListError(null);
    try {
      const page = await chatApi.listConversations({ limit: 50 });
      setConversations(page.items);
      // 仅在还没选中会话时默认选第一条；函数式更新避免覆盖用户刚点选的 activeId
      setActiveId((prev) => prev ?? page.items[0]?.id ?? null);
    } catch (err) {
      setConversations([]);
      setListError(err instanceof ApiError ? err.message : "加载会话失败");
    }
  }, []);

  const loadMessages = useCallback(async (conversationId) => {
    setSendError(null);
    try {
      setMessages(await chatApi.listMessages(conversationId));
    } catch (err) {
      setMessages([]);
      setSendError(err instanceof ApiError ? err.message : "加载消息失败");
    }
  }, []);

  // 挂载时拉一次会话列表；void 只是显式忽略返回的 Promise（错误已在函数内处理）
  useEffect(() => {
    void loadConversations();
  }, [loadConversations]);

  // 「跟随选中项加载」：activeId 一变就拉对应消息，等价后端按外键查询该会话的消息行。
  // 这是 React 派生数据的典型写法——不把消息缓存进点击事件，而是让 effect 响应状态变化。
  useEffect(() => {
    if (activeId !== null) void loadMessages(activeId);
    else setMessages([]);
  }, [activeId, loadMessages]);

  // 新建会话：后端先落一条 conversation 行，前端把它插到列表头并选中；
  // setActiveId 会触发上面的 effect，但空会话的消息接口返回 []，这里顺手清空右栏
  const createConversation = async () => {
    setSendError(null);
    try {
      const convo = await chatApi.createConversation({});
      setConversations((prev) => [convo, ...(prev ?? [])]);
      setActiveId(convo.id);
      setMessages([]);
    } catch (err) {
      setSendError(err instanceof ApiError ? err.message : "新建会话失败");
    }
  };

  const send = async (e) => {
    e.preventDefault();
    // 三重守卫：没选会话 / 空内容 / 上一条还没回来，都不发（防重复扣费与乱序）
    if (activeId === null || !draft.trim() || busy) return;
    setBusy(true);
    setSendError(null);
    const text = draft.trim();
    setDraft(""); // 先清空输入框，体验上立即响应
    // 乐观地先留出 loading 位置；成功后用后端返回的两条落库消息刷新
    // 补充：这里没有本地插「用户气泡」——等待期间由下方 busy 的「思考中」气泡占位；
    // 成功后用后端返回的两条已落库消息（带真实 id/role）一次性刷新
    try {
      const reply = await chatApi.postMessage(activeId, { message: text });
      setMessages((prev) => [...prev, reply.user_message, reply.assistant_message]);
    } catch (err) {
      setDraft(text); // 失败把内容还回输入框
      setSendError(err instanceof ApiError ? err.message : "发送失败");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="page">
      <div className="page-header">
        <div>
          <h1 className="page-title">多轮会话</h1>
          <p className="page-subtitle">
            记忆来自我们存的历史（后端每次全量拼接再调用模型），不是模型自己记住。
            试试「我叫张三」→「我叫什么」，再开新会话对比。
          </p>
        </div>
        <button type="button" className="btn btn-primary" onClick={() => void createConversation()}>
          + 新会话
        </button>
      </div>

      <div className="convo-layout">
        <aside className="card convo-list">
          {listError ? (
            <ErrorState message={listError} onRetry={() => void loadConversations()} />
          ) : conversations === null ? (
            <Loading />
          ) : conversations.length === 0 ? (
            <EmptyState icon="💬" title="还没有会话" description="点右上角「新会话」开始第一轮对话" />
          ) : (
            conversations.map((c) => (
              <button
                key={c.id}
                type="button"
                className={`convo-item${c.id === activeId ? " active" : ""}`}
                onClick={() => setActiveId(c.id)}
              >
                <span className="convo-item-title">{c.title}</span>
                <span className="muted text-sm mono">#{c.id}</span>
              </button>
            ))
          )}
        </aside>

        <section className="card convo-main">
          {activeId === null ? (
            <EmptyState
              icon="👈"
              title="选择或新建一个会话"
              description="会话按属主隔离，你看不到别人的会话。"
            />
          ) : (
            <>
              <div className="convo-messages">
                {messages.length === 0 && !busy && (
                  <EmptyState icon="🤖" title="开始第一轮对话" description="在下方输入问题。" />
                )}
                {/* key 用后端消息 id：消息顺序/内容变化时 React 据此复用 DOM，
                    role 同时决定气泡靠右（user）还是靠左（assistant） */}
                {messages.map((m) => (
                  <div key={m.id} className={`bubble bubble-${m.role}`}>
                    <div className="bubble-role">{m.role === "user" ? "我" : "助手"}</div>
                    {/* assistant 历史消息走安全 Markdown；用户自己发的保持纯文本 */}
                    <div className="bubble-content">
                      {m.role === "assistant" ? <Markdown content={m.content} /> : m.content}
                    </div>
                  </div>
                ))}
                {busy && (
                  <div className="bubble bubble-assistant">
                    <div className="bubble-role">助手</div>
                    <div className="bubble-content">
                      <span className="spinner" /> 思考中…
                    </div>
                  </div>
                )}
              </div>

              {sendError && <div className="alert alert-error convo-send-error">{sendError}</div>}

              <form className="convo-composer" onSubmit={send}>
                <textarea
                  className="input"
                  rows={2}
                  value={draft}
                  maxLength={8000}
                  placeholder={busy ? "等待回复…" : "输入消息，Enter 发送 / Shift+Enter 换行"}
                  disabled={busy}
                  onChange={(e) => setDraft(e.target.value)}
                  onKeyDown={(e) => {
                    // Enter 发送、Shift+Enter 保留默认换行；preventDefault 阻止 Enter 换行
                    if (e.key === "Enter" && !e.shiftKey) {
                      e.preventDefault();
                      void send(e);
                    }
                  }}
                />
                <button type="submit" className="btn btn-primary" disabled={busy || !draft.trim()}>
                  发送
                </button>
              </form>
            </>
          )}
        </section>
      </div>
    </div>
  );
}
