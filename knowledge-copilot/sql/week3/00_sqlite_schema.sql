-- =============================================================
-- 第 3 周 · SQLite 建表脚本
-- 用法：sqlite3 week3.db < 00_sqlite_schema.sql   （或在 sqlite3 里 .read）
-- 设计：users 1 —— N documents（一个用户多篇文档），外加 audit_log 演示事务
-- =============================================================

-- SQLite 默认【不开启】外键约束！每个连接都要手动打开，否则 ON DELETE CASCADE 不生效。
PRAGMA foreign_keys = ON;

-- 重新初始化时先按依赖反序删表（documents/audit_log 依赖 users）
DROP TABLE IF EXISTS audit_log;
DROP TABLE IF EXISTS documents;
DROP TABLE IF EXISTS users;

CREATE TABLE users (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    email      TEXT NOT NULL UNIQUE,           -- 邮箱唯一
    name       TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE documents (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    title      TEXT NOT NULL,
    content    TEXT NOT NULL DEFAULT '',
    owner_id   INTEGER NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    -- 外键：owner_id 必须是 users.id 里真实存在的 id；删用户时级联删其文档
    FOREIGN KEY (owner_id) REFERENCES users(id) ON DELETE CASCADE
);

CREATE TABLE audit_log (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    action     TEXT NOT NULL,
    doc_id     INTEGER,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

-- 给高频过滤/连接列建索引（第 5 步会用 EXPLAIN 对比有无索引的差别）
CREATE INDEX idx_documents_owner ON documents(owner_id);
