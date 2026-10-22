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

import { useCallback, useEffect, useState, type FormEvent } from "react";
import { ApiError } from "@/api/client";
import * as chatApi from "@/api/chat";
import type { ConversationOut, MessageOut } from "@/api/types";
import { EmptyState, ErrorState, Loading } from "@/components/StateViews";

export default function ConversationsPage() {
  const [conversations, setConversations] = useState<ConversationOut[] | null>(null);
  const [listError, setListError] = useState<string | null>(null);
  const [activeId, setActiveId] = useState<number | null>(null);

  const [messages, setMessages] = useState<MessageOut[]>([]);
  const [draft, setDraft] = useState("");
  const [busy, setBusy] = useState(false);
  const [sendError, setSendError] = useState<string | null>(null);

  const loadConversations = useCallback(async () => {
    setListError(null);
    try {
      const page = await chatApi.listConversations({ limit: 50 });
      setConversations(page.items);
      setActiveId((prev) => prev ?? page.items[0]?.id ?? null);
    } catch (err) {
      setConversations([]);
      setListError(err instanceof ApiError ? err.message : "加载会话失败");
    }
  }, []);

  const loadMessages = useCallback(async (conversationId: number) => {
    setSendError(null);
    try {
      setMessages(await chatApi.listMessages(conversationId));
    } catch (err) {
      setMessages([]);
      setSendError(err instanceof ApiError ? err.message : "加载消息失败");
    }
  }, []);

  useEffect(() => {
    void loadConversations();
  }, [loadConversations]);

  useEffect(() => {
    if (activeId !== null) void loadMessages(activeId);
    else setMessages([]);
  }, [activeId, loadMessages]);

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

  const send = async (e: FormEvent) => {
    e.preventDefault();
    if (activeId === null || !draft.trim() || busy) return;
    setBusy(true);
    setSendError(null);
    const text = draft.trim();
    setDraft("");
    // 乐观地先留出 loading 位置；成功后用后端返回的两条落库消息刷新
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
                {messages.map((m) => (
                  <div key={m.id} className={`bubble bubble-${m.role}`}>
                    <div className="bubble-role">{m.role === "user" ? "我" : "助手"}</div>
                    <div className="bubble-content">{m.content}</div>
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
                    if (e.key === "Enter" && !e.shiftKey) {
                      e.preventDefault();
                      void send(e as unknown as FormEvent);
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
