/**
 * 用户管理（仅管理员）—— GET /api/v1/admin/users
 * 后端 require_role("admin") 强制 403；返回 LEFT JOIN + COUNT 聚合的每人文档数。
 */

import { useCallback, useEffect, useState } from "react";
import * as adminApi from "@/api/admin";
import { ApiError } from "@/api/client";
import type { AdminUser } from "@/api/types";
import { EmptyState, ErrorState, Loading } from "@/components/StateViews";
import { useAuth } from "@/auth/AuthContext";

export default function AdminUsersPage() {
  const { user } = useAuth();
  const [rows, setRows] = useState<AdminUser[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      setRows(await adminApi.listUsers());
    } catch (err) {
      if (err instanceof ApiError && err.code === "forbidden") {
        setError("403 · 当前账号不是管理员（后端 require_role 拦截，前端无法绕过）");
      } else {
        setError(err instanceof ApiError ? err.message : "加载用户列表失败");
      }
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const totalDocs = rows.reduce((sum, r) => sum + r.document_count, 0);

  return (
    <div className="page">
      <div className="page-header">
        <div>
          <h1 className="page-title">用户管理</h1>
          <p className="page-subtitle">
            管理员视角：全部用户及文档数。后端用一条 <span className="mono">LEFT JOIN + GROUP BY +
            COUNT</span> 聚合完成，避免 N+1 查询。
          </p>
        </div>
        <button type="button" className="btn btn-secondary" onClick={() => void load()}>
          刷新
        </button>
      </div>

      <div className="stat-grid">
        <div className="card stat-card">
          <div className="stat-value">{rows.length}</div>
          <div className="stat-label">注册用户</div>
        </div>
        <div className="card stat-card">
          <div className="stat-value">{totalDocs}</div>
          <div className="stat-label">文档总数</div>
        </div>
        <div className="card stat-card">
          <div className="stat-value">{rows.filter((r) => r.role === "admin").length}</div>
          <div className="stat-label">管理员</div>
        </div>
      </div>

      <div className="card">
        {loading ? (
          <Loading />
        ) : error ? (
          <ErrorState message={error} onRetry={() => void load()} />
        ) : rows.length === 0 ? (
          <EmptyState icon="👥" title="暂无用户" />
        ) : (
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th style={{ width: 60 }}>ID</th>
                  <th>姓名</th>
                  <th>邮箱</th>
                  <th style={{ width: 100 }}>角色</th>
                  <th style={{ width: 110 }}>文档数</th>
                </tr>
              </thead>
              <tbody>
                {rows.map((row) => (
                  <tr key={row.id}>
                    <td className="mono muted">{row.id}</td>
                    <td>
                      {row.name}
                      {user?.id === row.id && <span className="muted text-sm">（你）</span>}
                    </td>
                    <td className="muted">{row.email}</td>
                    <td>
                      <span className={`badge ${row.role === "admin" ? "badge-admin" : "badge-user"}`}>
                        {row.role}
                      </span>
                    </td>
                    <td className="mono">{row.document_count}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      <p className="muted text-sm" style={{ marginTop: 14 }}>
        提示：想把某个账号提升为管理员，可在数据库里执行
        <code className="inline-code">UPDATE users SET role='admin' WHERE email='...';</code>
        （学习项目暂无管理员接口，角色变更走 DB）。
      </p>
    </div>
  );
}
