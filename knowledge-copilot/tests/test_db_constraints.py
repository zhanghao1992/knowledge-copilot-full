"""数据库约束测试（W6 补的方言守门）。

背景：SQLite 默认不强制外键，之前 ON DELETE CASCADE 只在 Postgres 上手测过，
单测里从未真正执行级联。conftest 现在对引擎的每个连接开 PRAGMA foreign_keys=ON；
本测试验证 DDL 里确实生成了 ON DELETE CASCADE（直连测试库、显式开 pragma，
绕过 ORM 删用户，确认 documents 被数据库层级联删除，而不是 ORM relationship 代劳）。
"""

import sqlite3

from tests.test_auth import auth_header
from tests.test_documents import make_doc


def test_delete_user_cascades_to_documents(client):
    headers = auth_header(client, email="a@x.com")
    make_doc(client, headers, title="d1")
    make_doc(client, headers, title="d2")

    conn = sqlite3.connect(client.db_path)
    try:
        conn.execute("PRAGMA foreign_keys=ON")
        before = conn.execute(
            "SELECT count(*) FROM documents WHERE owner_id=1"
        ).fetchone()[0]
        assert before == 2
        conn.execute("DELETE FROM users WHERE id=1")
        conn.commit()
        after = conn.execute(
            "SELECT count(*) FROM documents WHERE owner_id=1"
        ).fetchone()[0]
        assert after == 0
    finally:
        conn.close()
