-- 第 11 周：pgvector 表结构（**W11 只交付脚本，不执行**）
--
-- 前置：PostgreSQL 18 + pgvector 扩展（W12 换 pgvector/pgvector:pg18 镜像后才有）。
-- 用法：W12 容器起来后，在业务库执行本文件，再跑
--       uv run python -m scripts.week11_pgvector_migrate --apply
-- 维度 512 = bge-small-zh-v1.5 输出；换 embedding 模型必须重建本表并全量 reindex，
-- 新旧向量不能共存于同一向量空间（与 W7 eval 校准同一条原则）。

CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE IF NOT EXISTS document_chunks (
    id           BIGSERIAL PRIMARY KEY,
    doc_id       INTEGER NOT NULL,
    owner_id     INTEGER NOT NULL,          -- 属主隔离：与关系库 documents.owner_id 同源
    chunk_idx    INTEGER NOT NULL,
    text         TEXT    NOT NULL,          -- 子块原文（父块整节仍在 BM25 语料侧）
    section      TEXT,
    section_path TEXT,                      -- list[str] 拍平成 "a > b > c"，读出时拆回
    char_start   INTEGER,
    embedding    vector(512) NOT NULL,
    UNIQUE (doc_id, chunk_idx)              -- 与「先删 doc_id 再插」的幂等重灌配合
);

-- search 恒带 WHERE owner_id，先按属主收窄再走 ANN
CREATE INDEX IF NOT EXISTS ix_document_chunks_owner
    ON document_chunks (owner_id);

-- HNSW 余弦距离索引，对应 <=> 操作符（PgVectorStore.search 里用的就是它）
CREATE INDEX IF NOT EXISTS ix_document_chunks_embedding_hnsw
    ON document_chunks USING hnsw (embedding vector_cosine_ops);

-- W12 真库验证时的注意点（本周转不做，先记在这里）：
-- 1) 全局 HNSW + owner 过滤是「先按索引取候选、再过滤」，小租户 / 大库下可能漏召回。
--    备选：按 owner_id 分区表 + 每分区建索引，或开 pgvector 的迭代扫描
--    (hnsw.iterative_scan = relaxed_order)。**用 W7 eval 集的 Recall@4 数字决定**，
--    不要拍脑袋换索引。
-- 2) 本表不建外键到 documents：向量灌入发生在后台任务里，删文档时由
--    ingest_service.delete_document_index 显式清理（Chroma 版也是同样语义，
--    见 README「删文档必须三处都清，没有跨库事务」）。若 W12 想加 FK，
--    需要同时处理后台任务与关系行删除的顺序。
-- 3) 不进 Alembic 链：测试库是 SQLite，create_all 不认识 vector 类型。
--    本 DDL 只在 PostgreSQL 上单独执行，避免污染 206 个离线测试。
