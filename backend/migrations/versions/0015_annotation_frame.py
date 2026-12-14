"""Add nullable annotations.frame for multi-frame image bbox ownership.

Revision ID: 0015_annotation_frame
Revises: 0014_matrix_agent_proposals

旧记录 frame 为 NULL，等价于图片首帧；PDF 页标注继续只写 page。
page 与 frame 互斥由 ck_annotations_page_frame 保证。
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0015_annotation_frame"
down_revision = "0014_matrix_agent_proposals"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("annotations", sa.Column("frame", sa.Integer(), nullable=True))
    op.create_check_constraint(
        "ck_annotations_frame",
        "annotations",
        "frame IS NULL OR frame >= 0",
    )
    op.create_check_constraint(
        "ck_annotations_page_frame",
        "annotations",
        "page IS NULL OR frame IS NULL",
    )


def downgrade() -> None:
    op.drop_constraint("ck_annotations_page_frame", "annotations", type_="check")
    op.drop_constraint("ck_annotations_frame", "annotations", type_="check")
    op.drop_column("annotations", "frame")
