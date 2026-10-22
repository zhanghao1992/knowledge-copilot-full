/**
 * 路由表 —— 与后端路由对照：
 *   /login /register        对应 POST /auth/login /auth/register
 *   /                       总览（health + 接口覆盖）
 *   /documents              documents REST 五接口
 *   /admin/users            GET /admin/users（RequireAdmin，后端 require_role 双保险）
 *   /echo                   /echo /hello /health 教学接口
 *   /chat                   周 5：单轮 LLM 问答（POST /chat，非流式）
 *   /conversations          周 5：多轮会话（/conversations 与消息接口）
 *   /chat/tags              周 5：结构化输出（摘要/标签/分类）
 *   /rag                    周 6：最小 RAG 问答（POST /rag/ask，文档状态 processing/ready/failed）
 *
 * 未来周次在这里加路由：
 *   周 7：混合检索 / eval；周 10 再把问答换成 SSE 流式
 */

import { BrowserRouter, Navigate, Route, Routes } from "react-router-dom";
import { AuthProvider } from "@/auth/AuthContext";
import { ToastProvider } from "@/components/Toast";
import { RequireAdmin, RequireAuth } from "@/components/RequireAuth";
import { AppLayout } from "@/components/AppLayout";
import LoginPage from "@/pages/auth/LoginPage";
import RegisterPage from "@/pages/auth/RegisterPage";
import DashboardPage from "@/pages/DashboardPage";
import DocumentsPage from "@/pages/documents/DocumentsPage";
import AdminUsersPage from "@/pages/admin/AdminUsersPage";
import EchoLabPage from "@/pages/echo/EchoLabPage";
import ChatPage from "@/features/llm-chat/ChatPage";
import ConversationsPage from "@/features/llm-chat/ConversationsPage";
import TagsPage from "@/features/llm-chat/TagsPage";
import RagPage from "@/features/rag/RagPage";

export default function App() {
  return (
    <ToastProvider>
      <AuthProvider>
        <BrowserRouter>
          <Routes>
            <Route path="/login" element={<LoginPage />} />
            <Route path="/register" element={<RegisterPage />} />

            <Route
              path="/"
              element={
                <RequireAuth>
                  <AppLayout>
                    <DashboardPage />
                  </AppLayout>
                </RequireAuth>
              }
            />
            <Route
              path="/documents"
              element={
                <RequireAuth>
                  <AppLayout>
                    <DocumentsPage />
                  </AppLayout>
                </RequireAuth>
              }
            />
            <Route
              path="/admin/users"
              element={
                <RequireAuth>
                  <RequireAdmin>
                    <AppLayout>
                      <AdminUsersPage />
                    </AppLayout>
                  </RequireAdmin>
                </RequireAuth>
              }
            />
            <Route
              path="/chat"
              element={
                <RequireAuth>
                  <AppLayout>
                    <ChatPage />
                  </AppLayout>
                </RequireAuth>
              }
            />
            <Route
              path="/conversations"
              element={
                <RequireAuth>
                  <AppLayout>
                    <ConversationsPage />
                  </AppLayout>
                </RequireAuth>
              }
            />
            <Route
              path="/rag"
              element={
                <RequireAuth>
                  <AppLayout>
                    <RagPage />
                  </AppLayout>
                </RequireAuth>
              }
            />
            <Route
              path="/chat/tags"
              element={
                <RequireAuth>
                  <AppLayout>
                    <TagsPage />
                  </AppLayout>
                </RequireAuth>
              }
            />
            <Route
              path="/echo"
              element={
                <RequireAuth>
                  <AppLayout>
                    <EchoLabPage />
                  </AppLayout>
                </RequireAuth>
              }
            />

            <Route path="*" element={<Navigate to="/" replace />} />
          </Routes>
        </BrowserRouter>
      </AuthProvider>
    </ToastProvider>
  );
}
