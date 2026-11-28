"""add async ingest progress / error / source filename to documents

Revision ID: c4f1a7e93d28
Revises: 0165ad5326c1
Create Date: 2026-11-28

第 10 周后半轮：上传从「请求内同步索引」改成 BackgroundTasks 真异步后，
前端需要轮询进度、展示失败原因，因此新增 4 列。全部是可空/带默认值列，
旧行无需回填业务数据，历史行为不变。
"""

from typing import Union

import sqlalchemy as sa
from alembic import op

revision: str = "c4f1a7e93d28"
down_revision: Union[str, None] = "0165ad5326c1"
branch_labels: Union[str, None] = None
depends_on: Union[str, None] = None


def upgrade() -> None:
    # batch_alter_table：SQLite 不支持直接 ALTER，batch 会 copy-and-move；
    # Postgres 上自动退化成普通 ADD COLUMN。
    with op.batch_alter_table("documents") as batch_op:
        batch_op.add_column(
            sa.Column("index_progress", sa.Integer(), nullable=False, server_default="0")
        )
        batch_op.add_column(
            sa.Column("chunk_count", sa.Integer(), nullable=False, server_default="0")
        )
        batch_op.add_column(sa.Column("index_error", sa.Text(), nullable=True))
        batch_op.add_column(sa.Column("source_filename", sa.String(255), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("documents") as batch_op:
        batch_op.drop_column("source_filename")
        batch_op.drop_column("index_error")
        batch_op.drop_column("chunk_count")
        batch_op.drop_column("index_progress")
