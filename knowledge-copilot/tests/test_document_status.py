"""Document.status 双层约束测试：Python 枚举 + 数据库 CHECK（native_enum=False）。"""

import sqlite3

import pytest

from app.models import DocumentStatus
from tests.test_auth import auth_header


def test_status_enum_values_are_lowercase():
    assert DocumentStatus.PROCESSING.value == "processing"
    assert DocumentStatus.READY.value == "ready"
    assert DocumentStatus.FAILED.value == "failed"
    # StrEnum：成员可直接当小写字符串用
    assert f"{DocumentStatus.READY}" == "ready"


def test_new_document_is_ready_after_ingest(client):
    headers = auth_header(client, email="a@x.com")
    r = client.post(
        "/api/v1/documents", headers=headers, json={"title": "t", "content": "正文内容"}
    )
    assert r.status_code == 201
    assert r.json()["status"] == "ready"


def test_database_check_rejects_illegal_status(client):
    """绕过 ORM 直接 SQL 写非法状态：CHECK 约束必须在数据库层拦住。

    SQLAlchemy 的 Enum(native_enum=False) 会建 CHECK(status IN (...))；
    这证明约束不只是 Python 层的君子协定。
    """
    headers = auth_header(client, email="a@x.com")
    doc = client.post(
        "/api/v1/documents", headers=headers, json={"title": "t", "content": "x"}
    ).json()

    conn = sqlite3.connect(client.db_path)
    try:
        conn.execute("PRAGMA foreign_keys=ON")
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "UPDATE documents SET status='published' WHERE id=?", (doc["id"],)
            )
    finally:
        conn.close()
