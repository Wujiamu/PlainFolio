"""Add doc_review_links scope: analysis_version_id + pasted-text sha256.

Revision ID: 0013_review_link_scope
Revises: 0012_bbox_review_workbench

核对台锚点从此绑定到「不可变分析版本」或「自由粘贴正文明文摘要」：
- ``analysis_version_id``：同案组合外键到 ``analysis_versions(case_id, id)``，
  使 v1 的确认不会挂到同案分析的 v2 新正文上。
- ``document_sha256``：无 ``analysis_id`` 时记录正文明文 SHA-256，仅存摘要，
  **绝不保存正文副本**。

既有旧行全部保留（两列留空，视为来源不明的历史范围，不混入现行文书），
迁移纯增列，不改动任何既有数据、分析版本或审计结构。
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0013_review_link_scope"
down_revision = "0012_bbox_review_workbench"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("doc_review_links", sa.Column("analysis_version_id", sa.Uuid(), nullable=True))
    op.add_column("doc_review_links", sa.Column("document_sha256", sa.Text(), nullable=True))

    op.create_foreign_key(
        "fk_doc_review_links_version",
        "doc_review_links",
        "analysis_versions",
        ["case_id", "analysis_version_id"],
        ["case_id", "id"],
    )
    op.create_check_constraint(
        "ck_doc_review_links_digest",
        "doc_review_links",
        "document_sha256 IS NULL OR document_sha256 ~ '^[0-9a-f]{64}$'",
    )
    # 一个锚点要么绑定分析版本，要么按粘贴摘要隔离，绝不两者兼有
    op.create_check_constraint(
        "ck_doc_review_links_scope",
        "doc_review_links",
        "analysis_version_id IS NULL OR document_sha256 IS NULL",
    )

    op.create_index(
        "ix_doc_review_links_case_version",
        "doc_review_links",
        ["case_id", "analysis_version_id"],
    )
    op.create_index(
        "ix_doc_review_links_case_digest",
        "doc_review_links",
        ["case_id", "document_sha256"],
    )


def downgrade() -> None:
    op.drop_index("ix_doc_review_links_case_digest", table_name="doc_review_links")
    op.drop_index("ix_doc_review_links_case_version", table_name="doc_review_links")
    op.drop_constraint("ck_doc_review_links_scope", "doc_review_links", type_="check")
    op.drop_constraint("ck_doc_review_links_digest", "doc_review_links", type_="check")
    op.drop_constraint("fk_doc_review_links_version", "doc_review_links", type_="foreignkey")
    op.drop_column("doc_review_links", "document_sha256")
    op.drop_column("doc_review_links", "analysis_version_id")
