"""Add annotations.bbox, analysis_coverage_*, doc_review_links and 0012 audit ops.

Revision ID: 0012_bbox_review_workbench
Revises: 0011_facts_matrix_disputes
"""
from __future__ import annotations

import re

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0012_bbox_review_workbench"
down_revision = "0011_facts_matrix_disputes"
branch_labels = None
depends_on = None

NEW_AUDIT_OPERATIONS = (
    "coverage_ledger.record",
    "review_link.create",
    "review_link.update",
    "review_link.remove",
    "review_link.scan",
)


def _audit_operations() -> list[str]:
    definition = op.get_bind().execute(sa.text(
        "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
        "WHERE conname = 'ck_audit_events_operation' "
        "AND conrelid = 'audit_events'::regclass"
    )).scalar_one()
    return re.findall(r"'([^']+)'", definition)


def _write_audit_operations(operations: list[str]) -> None:
    values = ", ".join(f"'{name}'" for name in operations)
    op.drop_constraint("ck_audit_events_operation", "audit_events", type_="check")
    op.create_check_constraint(
        "ck_audit_events_operation",
        "audit_events",
        f"operation IN ({values})",
    )


def upgrade() -> None:
    # 1. annotations 新增可空 bbox JSONB（绝不改动 materials 或 file_versions）
    op.add_column(
        "annotations",
        sa.Column("bbox", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )
    op.create_check_constraint(
        "ck_annotations_bbox",
        "annotations",
        "bbox IS NULL OR (jsonb_typeof(bbox) = 'object' AND bbox ?& array['x','y','w','h'])",
    )

    # 2. 单向隔离阅卷覆盖度底稿表（只绑定到 analysis_version_id）
    op.create_table(
        "analysis_coverage_ledgers",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("case_id", sa.Uuid(), nullable=False),
        sa.Column("analysis_version_id", sa.Uuid(), nullable=False),
        sa.Column("actor", sa.Text(), nullable=False, server_default=sa.text("'agent'")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.ForeignKeyConstraint(["case_id"], ["cases.id"], name="fk_coverage_ledgers_case"),
        sa.ForeignKeyConstraint(
            ["case_id", "analysis_version_id"],
            ["analysis_versions.case_id", "analysis_versions.id"],
            name="fk_coverage_ledgers_version",
        ),
        sa.UniqueConstraint("case_id", "id", name="uq_coverage_ledgers_case_id"),
        sa.UniqueConstraint("case_id", "analysis_version_id", name="uq_coverage_ledgers_version"),
        sa.CheckConstraint("actor IN ('human', 'agent')", name="ck_coverage_ledgers_actor"),
    )

    op.create_table(
        "analysis_coverage_items",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("case_id", sa.Uuid(), nullable=False),
        sa.Column("ledger_id", sa.Uuid(), nullable=False),
        sa.Column("material_id", sa.Uuid(), nullable=False),
        sa.Column("file_version_id", sa.Uuid(), nullable=True),
        sa.Column("read_scope", sa.Text(), nullable=False),
        sa.Column(
            "pages_read",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column("total_pages", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.ForeignKeyConstraint(["case_id"], ["cases.id"], name="fk_coverage_items_case"),
        sa.ForeignKeyConstraint(
            ["case_id", "ledger_id"],
            ["analysis_coverage_ledgers.case_id", "analysis_coverage_ledgers.id"],
            name="fk_coverage_items_ledger",
        ),
        sa.ForeignKeyConstraint(
            ["case_id", "material_id"],
            ["materials.case_id", "materials.id"],
            name="fk_coverage_items_material",
        ),
        sa.ForeignKeyConstraint(
            ["case_id", "file_version_id"],
            ["file_versions.case_id", "file_versions.id"],
            name="fk_coverage_items_file_version",
        ),
        sa.CheckConstraint(
            "read_scope IN ('full', 'partial', 'unread', 'parse_error')",
            name="ck_coverage_items_scope",
        ),
        sa.CheckConstraint(
            "total_pages IS NULL OR total_pages >= 0",
            name="ck_coverage_items_total_pages",
        ),
    )
    op.create_index("ix_coverage_items_ledger", "analysis_coverage_items", ["case_id", "ledger_id"])

    # 3. 左右分屏文件核对台锚点表
    op.create_table(
        "doc_review_links",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("case_id", sa.Uuid(), nullable=False),
        sa.Column("analysis_id", sa.Uuid(), nullable=True),
        sa.Column("anchor_text", sa.Text(), nullable=False),
        sa.Column("anchor_kind", sa.Text(), nullable=False),
        sa.Column("char_start", sa.Integer(), nullable=False),
        sa.Column("char_end", sa.Integer(), nullable=False),
        sa.Column("source_ref", sa.Text(), nullable=True),
        sa.Column("target_material_id", sa.Uuid(), nullable=True),
        sa.Column("page_no", sa.Integer(), nullable=True),
        sa.Column("bbox", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("origin", sa.Text(), nullable=False, server_default=sa.text("'program'")),
        sa.Column("status", sa.Text(), nullable=False, server_default=sa.text("'pending'")),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("revision", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("removed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.ForeignKeyConstraint(["case_id"], ["cases.id"], name="fk_doc_review_links_case"),
        sa.ForeignKeyConstraint(
            ["case_id", "analysis_id"],
            ["analyses.case_id", "analyses.id"],
            name="fk_doc_review_links_analysis",
        ),
        sa.ForeignKeyConstraint(
            ["case_id", "target_material_id"],
            ["materials.case_id", "materials.id"],
            name="fk_doc_review_links_material",
        ),
        sa.UniqueConstraint("case_id", "id", name="uq_doc_review_links_case_id"),
        sa.CheckConstraint("char_length(anchor_text) BETWEEN 1 AND 500", name="ck_doc_review_links_text"),
        sa.CheckConstraint(
            "anchor_kind IN ('number', 'date', 'entity', 'identifier', 'legal_relation')",
            name="ck_doc_review_links_kind",
        ),
        sa.CheckConstraint("char_start >= 0", name="ck_doc_review_links_start"),
        sa.CheckConstraint("char_end > char_start", name="ck_doc_review_links_end"),
        sa.CheckConstraint("page_no IS NULL OR page_no >= 1", name="ck_doc_review_links_page"),
        sa.CheckConstraint(
            "bbox IS NULL OR (jsonb_typeof(bbox) = 'object' AND bbox ?& array['x','y','w','h'])",
            name="ck_doc_review_links_bbox",
        ),
        sa.CheckConstraint("origin IN ('program', 'agent', 'human')", name="ck_doc_review_links_origin"),
        sa.CheckConstraint("status IN ('pending', 'confirmed', 'rejected')", name="ck_doc_review_links_status"),
        sa.CheckConstraint("revision >= 0", name="ck_doc_review_links_revision"),
    )
    op.create_index("ix_doc_review_links_case_analysis", "doc_review_links", ["case_id", "analysis_id"])

    operations = _audit_operations()
    for op_name in NEW_AUDIT_OPERATIONS:
        if op_name not in operations:
            operations.append(op_name)
    _write_audit_operations(operations)

    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'lwb_app') THEN
                EXECUTE 'GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO lwb_app';
                EXECUTE 'GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO lwb_app';
            END IF;
        END
        $$
        """
    )


def downgrade() -> None:
    joined_new = ", ".join(f"'{name}'" for name in NEW_AUDIT_OPERATIONS)
    op.execute(f"DELETE FROM audit_events WHERE operation IN ({joined_new})")
    operations = [name for name in _audit_operations() if name not in NEW_AUDIT_OPERATIONS]
    _write_audit_operations(operations)

    op.drop_index("ix_doc_review_links_case_analysis", table_name="doc_review_links")
    op.drop_table("doc_review_links")
    op.drop_index("ix_coverage_items_ledger", table_name="analysis_coverage_items")
    op.drop_table("analysis_coverage_items")
    op.drop_table("analysis_coverage_ledgers")
    op.drop_constraint("ck_annotations_bbox", "annotations", type_="check")
    op.drop_column("annotations", "bbox")
