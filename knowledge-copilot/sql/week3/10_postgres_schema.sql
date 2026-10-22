-- =============================================================
-- 第 3 周 · PostgreSQL 建表（与 SQLite 版对照）
-- 用法：docker compose up -d db 后
--       docker compose exec -T db psql -U copilot -d copilot < sql/week3/10_postgres_schema.sql
-- 与 SQLite 的主要差异写在注释里
-- =============================================================

DROP TABLE IF EXISTS audit_log CASCADE;
DROP TABLE IF EXISTS documents CASCADE;
DROP TABLE IF EXISTS users CASCADE;

CREATE TABLE users (
    -- BIGSERIAL：Postgres 的自增大整数主键（SQLite 是 INTEGER PRIMARY KEY AUTOINCREMENT）
    id         BIGSERIAL PRIMARY KEY,
    -- VARCHAR(n) 变长字符串带长度约束（SQLite 的 TEXT 不校验长度）
    email      VARCHAR(255) NOT NULL UNIQUE,
    name       VARCHAR(100) NOT NULL,
    -- TIMESTAMPTZ：带时区的时间戳；now() 是事务开始时刻
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE documents (
    id         BIGSERIAL PRIMARY KEY,
    title      VARCHAR(500) NOT NULL,
    content    TEXT NOT NULL DEFAULT '',
    owner_id   BIGINT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    -- 外键 + 级联删除，语义和 SQLite 相同；PG 默认就强制外键（不用手动开 PRAGMA）
    CONSTRAINT fk_documents_owner
        FOREIGN KEY (owner_id) REFERENCES users(id) ON DELETE CASCADE
);

CREATE TABLE audit_log (
    id         BIGSERIAL PRIMARY KEY,
    action     VARCHAR(100) NOT NULL,
    doc_id     BIGINT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Postgres 不会自动给外键列建索引（和 MySQL 不同），按 owner 查询/连接要手动建
CREATE INDEX idx_documents_owner ON documents(owner_id);
