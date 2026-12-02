"""Add rate_categories, time_entries.rate_category, stage_checklists, stage_checklist_items and 0010 audit ops.

Revision ID: 0010_schedule_checklists_rates
Revises: 0009_case_metadata
"""
from __future__ import annotations

import re

import sqlalchemy as sa
from alembic import op

revision = "0010_schedule_checklists_rates"
down_revision = "0009_case_metadata"
branch_labels = None
depends_on = None

NEW_AUDIT_OPERATIONS = (
    "case.schedule",
    "checklist.create",
    "checklist.update_item",
    "checklist.remove_item",
    "time.rate_save",
    "time.export",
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
    op.create_table(
        "rate_categories",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("code", sa.Text(), nullable=False),
        sa.Column("label", sa.Text(), nullable=False),
        sa.Column("currency", sa.Text(), nullable=False, server_default=sa.text("'CNY'")),
        sa.Column("hourly_rate_cents", sa.BigInteger(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("is_default", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("code", name="uq_rate_categories_code"),
        sa.CheckConstraint("char_length(code) BETWEEN 1 AND 64", name="ck_rate_categories_code"),
        sa.CheckConstraint("char_length(label) BETWEEN 1 AND 120", name="ck_rate_categories_label"),
        sa.CheckConstraint("hourly_rate_cents >= 0", name="ck_rate_categories_rate"),
        sa.CheckConstraint("position >= 0", name="ck_rate_categories_position"),
    )

    op.add_column("time_entries", sa.Column("rate_category", sa.String(64), nullable=True))

    op.create_table(
        "stage_checklists",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("case_id", sa.Uuid(), nullable=False),
        sa.Column("progress_node_id", sa.Uuid(), nullable=True),
        sa.Column("stage_key", sa.Text(), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("due_date", sa.Date(), nullable=True),
        sa.Column("revision", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("removed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.ForeignKeyConstraint(["case_id"], ["cases.id"], name="fk_stage_checklists_case"),
        sa.ForeignKeyConstraint(
            ["case_id", "progress_node_id"],
            ["progress_nodes.case_id", "progress_nodes.id"],
            name="fk_stage_checklists_node",
        ),
        sa.UniqueConstraint("case_id", "id", name="uq_stage_checklists_case_id"),
        sa.CheckConstraint("char_length(title) BETWEEN 1 AND 200", name="ck_stage_checklists_title"),
        sa.CheckConstraint("revision >= 0", name="ck_stage_checklists_revision"),
    )
    op.create_index("ix_stage_checklists_case", "stage_checklists", ["case_id"])

    op.create_table(
        "stage_checklist_items",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("case_id", sa.Uuid(), nullable=False),
        sa.Column("checklist_id", sa.Uuid(), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("required", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("status", sa.Text(), nullable=False, server_default=sa.text("'pending'")),
        sa.Column("linked_material_id", sa.Uuid(), nullable=True),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("position", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("revision", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("removed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.ForeignKeyConstraint(["case_id"], ["cases.id"], name="fk_stage_checklist_items_case"),
        sa.ForeignKeyConstraint(
            ["case_id", "checklist_id"],
            ["stage_checklists.case_id", "stage_checklists.id"],
            name="fk_stage_checklist_items_checklist",
        ),
        sa.ForeignKeyConstraint(
            ["case_id", "linked_material_id"],
            ["materials.case_id", "materials.id"],
            name="fk_stage_checklist_items_material",
        ),
        sa.UniqueConstraint("case_id", "id", name="uq_stage_checklist_items_case_id"),
        sa.CheckConstraint(
            "status IN ('pending', 'ready', 'not_applicable')",
            name="ck_stage_checklist_items_status",
        ),
        sa.CheckConstraint("char_length(title) BETWEEN 1 AND 200", name="ck_stage_checklist_items_title"),
        sa.CheckConstraint("position >= 0", name="ck_stage_checklist_items_position"),
        sa.CheckConstraint("revision >= 0", name="ck_stage_checklist_items_revision"),
    )
    op.create_index(
        "ix_stage_checklist_items_checklist",
        "stage_checklist_items",
        ["case_id", "checklist_id"],
    )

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

    op.drop_index("ix_stage_checklist_items_checklist", table_name="stage_checklist_items")
    op.drop_table("stage_checklist_items")
    op.drop_index("ix_stage_checklists_case", table_name="stage_checklists")
    op.drop_table("stage_checklists")
    op.drop_column("time_entries", "rate_category")
    op.drop_table("rate_categories")
