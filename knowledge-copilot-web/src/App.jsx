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
 *   /rag                    周 6/7：知识库问答（POST /rag/ask，混合检索 + sources）
 *   /tools                  周 8：工具 Agent（POST /agent/chat，模型自主决定调不调工具）
 *   /graph                  周 9：图编排 Agent（POST /graph/chat + resume + state）
 *   /stream                 周 10：SSE 流式问答（手写 fetch + ReadableStream 逐帧渲染）
 *
 * 未来周次在这里加路由：
 *   周 10 后半：文档拖拽上传 + processing/ready/failed 状态轮询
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
import ToolsPage from "@/features/tools/ToolsPage";
import GraphPage from "@/features/graph/GraphPage";
import StreamPage from "@/features/stream/StreamPage";

export default function App() {
  // Provider 嵌套 = 一层层向下提供能力：ToastProvider（全局轻提示）包在最外，
  // AuthProvider（登录态 Context）在内，BrowserRouter 再提供路由上下文。
  // 跨栈类比：Context.Provider 类似后端的「依赖注入容器」，后代组件 useXxx()
  // 取依赖，而不用一层层透传 props。顺序有意义：被依赖的 Provider 要在里层之外。
  return (
    <ToastProvider>
      <AuthProvider>
        <BrowserRouter>
          {/* Routes 类似后端的路由注册表：URL 命中哪个 path 就渲染哪个 element。
              与 FastAPI 不同，这是纯前端跳转（不刷新页面、不请求后端）。 */}
          <Routes>
            {/* 登录/注册是仅有的两个「裸页」，不套 RequireAuth/AppLayout */}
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
            {/* 受保护页的统一结构：RequireAuth（先登录）> AppLayout（框架）> 页面。
                管理页在中间再叠一层 RequireAdmin，对应后端「认证 + 角色」两道依赖。 */}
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
              path="/tools"
              element={
                <RequireAuth>
                  <AppLayout>
                    <ToolsPage />
                  </AppLayout>
                </RequireAuth>
              }
            />
            <Route
              path="/graph"
              element={
                <RequireAuth>
                  <AppLayout>
                    <GraphPage />
                  </AppLayout>
                </RequireAuth>
              }
            />
            <Route
              path="/stream"
              element={
                <RequireAuth>
                  <AppLayout>
                    <StreamPage />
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

            {/* path="*" 兜底：任何未注册的地址都重定向回首页；
                replace 表示替换历史记录，浏览器后退不会再回到这个无效地址 */}
            <Route path="*" element={<Navigate to="/" replace />} />
          </Routes>
        </BrowserRouter>
      </AuthProvider>
    </ToastProvider>
  );
}
