"""Add fact_matrix_proposals (Agent matrix writes need human confirmation) and 0014 audit ops.

Revision ID: 0014_matrix_agent_proposals
Revises: 0013_review_link_scope

正式矩阵表保持不变：Agent 的「新增待证事实列 / 写入或更新单元格」先落在本表，
承办人在网页接受后才写 ``fact_matrix_propositions`` / ``fact_matrix_cells``。
"""
from __future__ import annotations

import re

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0014_matrix_agent_proposals"
down_revision = "0013_review_link_scope"
branch_labels = None
depends_on = None

NEW_AUDIT_OPERATIONS = (
    "fact_matrix.propose_proposition",
    "fact_matrix.propose_cell",
    "fact_matrix.accept_proposal",
    "fact_matrix.reject_proposal",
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
        "fact_matrix_proposals",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("case_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False, server_default=sa.text("'pending'")),
        sa.Column("payload", postgresql.JSONB(), nullable=False),
        sa.Column("target_proposition_id", sa.Uuid(), nullable=True),
        sa.Column("target_cell_id", sa.Uuid(), nullable=True),
        sa.Column("expected_revision", sa.Integer(), nullable=True),
        sa.Column("target_snapshot", postgresql.JSONB(), nullable=True),
        sa.Column("actor", sa.Text(), nullable=False, server_default=sa.text("'agent'")),
        sa.Column("entry", sa.Text(), nullable=False, server_default=sa.text("'mcp'")),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("reviewed_by", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False,
                  server_default=sa.func.now()),
        sa.ForeignKeyConstraint(["case_id"], ["cases.id"],
                               name="fk_fact_matrix_proposals_case"),
        sa.ForeignKeyConstraint(
            ["case_id", "target_proposition_id"],
            ["fact_matrix_propositions.case_id", "fact_matrix_propositions.id"],
            name="fk_fact_matrix_proposals_prop",
        ),
        sa.ForeignKeyConstraint(
            ["case_id", "target_cell_id"],
            ["fact_matrix_cells.case_id", "fact_matrix_cells.id"],
            name="fk_fact_matrix_proposals_cell",
        ),
        sa.UniqueConstraint("case_id", "id", name="uq_fact_matrix_proposals_case_id"),
        sa.CheckConstraint("kind IN ('proposition', 'cell')",
                           name="ck_fact_matrix_proposals_kind"),
        sa.CheckConstraint("status IN ('pending', 'accepted', 'rejected')",
                           name="ck_fact_matrix_proposals_status"),
        sa.CheckConstraint("actor IN ('human', 'agent')",
                           name="ck_fact_matrix_proposals_actor"),
        sa.CheckConstraint(
            "(kind = 'proposition' AND target_proposition_id IS NULL) "
            "OR (kind = 'cell' AND target_proposition_id IS NOT NULL)",
            name="ck_fact_matrix_proposals_target",
        ),
        sa.CheckConstraint("expected_revision IS NULL OR expected_revision >= 0",
                           name="ck_fact_matrix_proposals_expected"),
    )
    op.create_index("ix_fact_matrix_proposals_case_status", "fact_matrix_proposals",
                    ["case_id", "status"])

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

    op.drop_index("ix_fact_matrix_proposals_case_status", table_name="fact_matrix_proposals")
    op.drop_table("fact_matrix_proposals")
