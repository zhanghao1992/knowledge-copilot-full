/**
 * 总览：登录态信息 + 后端连通性 + 接口清单 + 12 周路线。
 * 让每一周后端新增能力时，这里成为「前端还差什么」的可视化对照表。
 */

import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { useAuth } from "@/auth/AuthContext";
import * as healthApi from "@/api/health";
import * as documentsApi from "@/api/documents";
import type { HealthOut } from "@/api/types";

interface ApiItem {
  method: string;
  path: string;
  desc: string;
  week: number;
  ready: boolean;
}

const API_INVENTORY: ApiItem[] = [
  { method: "GET", path: "/health", desc: "健康检查", week: 1, ready: true },
  { method: "POST", path: "/echo", desc: "入参校验演示", week: 1, ready: true },
  { method: "POST", path: "/auth/register", desc: "注册（argon2 哈希）", week: 4, ready: true },
  { method: "POST", path: "/auth/login", desc: "登录签发 JWT", week: 4, ready: true },
  { method: "GET", path: "/auth/me", desc: "当前用户", week: 4, ready: true },
  { method: "GET/POST", path: "/documents", desc: "文档列表 / 新建", week: 4, ready: true },
  { method: "GET/PATCH/DELETE", path: "/documents/{id}", desc: "文档 CRUD（属主隔离）", week: 4, ready: true },
  { method: "GET", path: "/admin/users", desc: "用户与文档数（仅 admin）", week: 4, ready: true },
  { method: "POST", path: "/chat", desc: "单轮 LLM 问答（DeepSeek，非流式）", week: 5, ready: true },
  { method: "POST", path: "/chat/tags", desc: "结构化输出：摘要/标签/分类", week: 5, ready: true },
  { method: "GET/POST", path: "/conversations", desc: "多轮会话列表 / 新建", week: 5, ready: true },
  { method: "GET/POST", path: "/conversations/{id}/messages", desc: "会话消息（全量历史拼接）", week: 5, ready: true },
  { method: "POST", path: "/chat/stream", desc: "SSE 流式问答（打字机）", week: 10, ready: false },
  { method: "POST", path: "/rag/ask", desc: "RAG 检索增强问答", week: 7, ready: false },
];

const ROADMAP = [
  { week: "1-3", title: "FastAPI / 分层 / SQL", state: "done" as const },
  { week: "4", title: "ORM + 认证授权", state: "done" as const },
  { week: "5", title: "第一个 LLM API（当前）", state: "current" as const },
  { week: "6", title: "Embedding 与向量库", state: "todo" as const },
  { week: "7", title: "RAG 工程化", state: "todo" as const },
  { week: "8", title: "Function Calling / 工具", state: "todo" as const },
  { week: "9", title: "LangGraph Agent", state: "todo" as const },
  { week: "10", title: "SSE + React 全栈联调", state: "todo" as const },
  { week: "11", title: "可观测性与评测", state: "todo" as const },
  { week: "12", title: "生产部署", state: "todo" as const },
];

export default function DashboardPage() {
  const { user } = useAuth();
  const [health, setHealth] = useState<HealthOut | null>(null);
  const [docTotal, setDocTotal] = useState<number | null>(null);

  useEffect(() => {
    healthApi.health().then(setHealth).catch(() => setHealth(null));
    documentsApi
      .listDocuments({ limit: 1 })
      .then((p) => setDocTotal(p.total))
      .catch(() => setDocTotal(null));
  }, []);

  return (
    <div className="page">
      <div className="page-header">
        <div>
          <h1 className="page-title">总览</h1>
          <p className="page-subtitle">
            欢迎回来，{user?.name}。这里展示后端能力与前端覆盖情况，方便每周对照升级。
          </p>
        </div>
      </div>

      <div className="stat-grid">
        <div className="card stat-card">
          <div className="stat-value">{health ? <span className="badge badge-success">在线</span> : "—"}</div>
          <div className="stat-label">
            后端服务{health ? ` · env=${health.environment}` : "（无法连接）"}
          </div>
        </div>
        <div className="card stat-card">
          <div className="stat-value">{docTotal ?? "—"}</div>
          <div className="stat-label">我的文档数</div>
        </div>
        <div className="card stat-card">
          <div className="stat-value">
            <span className={`badge ${user?.role === "admin" ? "badge-admin" : "badge-user"}`}>
              {user?.role}
            </span>
          </div>
          <div className="stat-label">{user?.email}</div>
        </div>
      </div>

      <section className="card home-section">
        <h2 className="section-title">后端接口 × 前端覆盖</h2>
        <div className="table-wrap">
          <table className="table">
            <thead>
              <tr>
                <th style={{ width: 90 }}>周次</th>
                <th style={{ width: 150 }}>方法</th>
                <th>路径</th>
                <th>说明</th>
                <th style={{ width: 90 }}>前端状态</th>
              </tr>
            </thead>
            <tbody>
              {API_INVENTORY.map((api) => (
                <tr key={`${api.method}${api.path}`} className={api.ready ? "" : "row-future"}>
                  <td className="mono muted">W{api.week}</td>
                  <td className="mono text-sm">{api.method}</td>
                  <td className="mono text-sm">{api.path}</td>
                  <td className="muted">{api.desc}</td>
                  <td>
                    {api.ready ? (
                      <span className="badge badge-success">已接入</span>
                    ) : (
                      <span className="badge badge-warning">待接入</span>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <p className="muted text-sm" style={{ padding: "0 16px 14px" }}>
          完整契约以后端自动生成的 Swagger 为准：后端启动后访问
          <a href="http://127.0.0.1:8000/docs" target="_blank" rel="noreferrer">
            {" "}http://127.0.0.1:8000/docs
          </a>
          。快捷入口：<Link to="/documents">我的文档</Link> · <Link to="/chat">单轮问答</Link> ·{" "}
          <Link to="/conversations">多轮会话</Link> · <Link to="/chat/tags">结构化输出</Link>
          {user?.role === "admin" && <> · <Link to="/admin/users">用户管理</Link></>}
        </p>
      </section>

      <section className="card home-section">
        <h2 className="section-title">12 周路线</h2>
        <div className="roadmap">
          {ROADMAP.map((item) => (
            <div key={item.week} className={`roadmap-item roadmap-${item.state}`}>
              <span className="roadmap-week">W{item.week}</span>
              <span className="roadmap-title">{item.title}</span>
              <span className="roadmap-state">
                {item.state === "done" && "✓ 已完成"}
                {item.state === "current" && "● 当前"}
                {item.state === "todo" && "待学习"}
              </span>
            </div>
          ))}
        </div>
      </section>
    </div>
  );
}
