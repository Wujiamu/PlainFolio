"""Add case_fact_events, fact_matrix_*, dispute_nodes, claim_scenarios and 0011 audit ops.

Revision ID: 0011_facts_matrix_disputes_scenarios
Revises: 0010_schedule_checklists_rates
"""
from __future__ import annotations

import re

import sqlalchemy as sa
from alembic import op

revision = "0011_facts_matrix_disputes"
down_revision = "0010_schedule_checklists_rates"
branch_labels = None
depends_on = None

NEW_AUDIT_OPERATIONS = (
    "fact_event.create",
    "fact_event.update",
    "fact_event.remove",
    "fact_matrix.add_proposition",
    "fact_matrix.upsert_cell",
    "fact_matrix.remove_cell",
    "dispute.add_node",
    "dispute.update_node",
    "dispute.remove_node",
    "dispute.review_node",
    "claim_scenario.save",
    "claim_scenario.remove",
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
        "case_fact_events",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("case_id", sa.Uuid(), nullable=False),
        sa.Column("track", sa.Text(), nullable=False),
        sa.Column("occurred_on", sa.Date(), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("summary", sa.Text(), nullable=True),
        sa.Column("amount_cents", sa.BigInteger(), nullable=True),
        sa.Column("currency", sa.Text(), nullable=True),
        sa.Column("material_id", sa.Uuid(), nullable=True),
        sa.Column("source_ref", sa.Text(), nullable=True),
        sa.Column("actor", sa.Text(), nullable=False, server_default=sa.text("'human'")),
        sa.Column("review_state", sa.Text(), nullable=False, server_default=sa.text("'confirmed'")),
        sa.Column("revision", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("removed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.ForeignKeyConstraint(["case_id"], ["cases.id"], name="fk_case_fact_events_case"),
        sa.ForeignKeyConstraint(
            ["case_id", "material_id"],
            ["materials.case_id", "materials.id"],
            name="fk_case_fact_events_material",
        ),
        sa.UniqueConstraint("case_id", "id", name="uq_case_fact_events_case_id"),
        sa.CheckConstraint(
            "track IN ('contract', 'fund', 'communication', 'procedure')",
            name="ck_case_fact_events_track",
        ),
        sa.CheckConstraint("char_length(title) BETWEEN 1 AND 200", name="ck_case_fact_events_title"),
        sa.CheckConstraint("actor IN ('human', 'agent')", name="ck_case_fact_events_actor"),
        sa.CheckConstraint(
            "review_state IN ('confirmed', 'pending', 'rejected')",
            name="ck_case_fact_events_review",
        ),
        sa.CheckConstraint("revision >= 0", name="ck_case_fact_events_revision"),
    )
    op.create_index("ix_case_fact_events_case_date", "case_fact_events", ["case_id", "occurred_on"])

    op.create_table(
        "fact_matrix_propositions",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("case_id", sa.Uuid(), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("category", sa.Text(), nullable=True),
        sa.Column("position", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("revision", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("removed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.ForeignKeyConstraint(["case_id"], ["cases.id"], name="fk_fact_matrix_propositions_case"),
        sa.UniqueConstraint("case_id", "id", name="uq_fact_matrix_propositions_case_id"),
        sa.CheckConstraint("char_length(title) BETWEEN 1 AND 200", name="ck_fact_matrix_propositions_title"),
        sa.CheckConstraint("position >= 0", name="ck_fact_matrix_propositions_position"),
        sa.CheckConstraint("revision >= 0", name="ck_fact_matrix_propositions_revision"),
    )

    op.create_table(
        "fact_matrix_cells",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("case_id", sa.Uuid(), nullable=False),
        sa.Column("proposition_id", sa.Uuid(), nullable=False),
        sa.Column("evidence_item_id", sa.Uuid(), nullable=True),
        sa.Column("material_id", sa.Uuid(), nullable=True),
        sa.Column("strength", sa.Text(), nullable=False),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("source_ref", sa.Text(), nullable=True),
        sa.Column("revision", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("removed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.ForeignKeyConstraint(["case_id"], ["cases.id"], name="fk_fact_matrix_cells_case"),
        sa.ForeignKeyConstraint(
            ["case_id", "proposition_id"],
            ["fact_matrix_propositions.case_id", "fact_matrix_propositions.id"],
            name="fk_fact_matrix_cells_prop",
        ),
        sa.ForeignKeyConstraint(
            ["case_id", "evidence_item_id"],
            ["evidence_items.case_id", "evidence_items.id"],
            name="fk_fact_matrix_cells_ev_item",
        ),
        sa.ForeignKeyConstraint(
            ["case_id", "material_id"],
            ["materials.case_id", "materials.id"],
            name="fk_fact_matrix_cells_material",
        ),
        sa.UniqueConstraint("case_id", "id", name="uq_fact_matrix_cells_case_id"),
        sa.CheckConstraint(
            "num_nonnulls(evidence_item_id, material_id) = 1",
            name="ck_fact_matrix_cells_one_target",
        ),
        sa.CheckConstraint(
            "strength IN ('direct', 'indirect', 'isolated', 'rebutted')",
            name="ck_fact_matrix_cells_strength",
        ),
        sa.CheckConstraint("revision >= 0", name="ck_fact_matrix_cells_revision"),
    )
    op.create_index("ix_fact_matrix_cells_case_prop", "fact_matrix_cells", ["case_id", "proposition_id"])

    op.create_table(
        "dispute_nodes",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("case_id", sa.Uuid(), nullable=False),
        sa.Column("parent_id", sa.Uuid(), nullable=True),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("side", sa.Text(), nullable=False, server_default=sa.text("'neutral'")),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("summary", sa.Text(), nullable=True),
        sa.Column("strength", sa.Text(), nullable=True),
        sa.Column("claim_item_id", sa.Uuid(), nullable=True),
        sa.Column("source_ref", sa.Text(), nullable=True),
        sa.Column("actor", sa.Text(), nullable=False, server_default=sa.text("'human'")),
        sa.Column("review_state", sa.Text(), nullable=False, server_default=sa.text("'confirmed'")),
        sa.Column("position", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("revision", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("removed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.ForeignKeyConstraint(["case_id"], ["cases.id"], name="fk_dispute_nodes_case"),
        sa.ForeignKeyConstraint(
            ["case_id", "parent_id"],
            ["dispute_nodes.case_id", "dispute_nodes.id"],
            name="fk_dispute_nodes_parent",
        ),
        sa.ForeignKeyConstraint(
            ["case_id", "claim_item_id"],
            ["claim_items.case_id", "claim_items.id"],
            name="fk_dispute_nodes_claim_item",
        ),
        sa.UniqueConstraint("case_id", "id", name="uq_dispute_nodes_case_id"),
        sa.CheckConstraint(
            "kind IN ('claim', 'element', 'issue', 'offense', 'defense')",
            name="ck_dispute_nodes_kind",
        ),
        sa.CheckConstraint("side IN ('ours', 'theirs', 'neutral')", name="ck_dispute_nodes_side"),
        sa.CheckConstraint("char_length(title) BETWEEN 1 AND 200", name="ck_dispute_nodes_title"),
        sa.CheckConstraint(
            "strength IS NULL OR strength IN ('strong', 'medium', 'weak')",
            name="ck_dispute_nodes_strength",
        ),
        sa.CheckConstraint("actor IN ('human', 'agent')", name="ck_dispute_nodes_actor"),
        sa.CheckConstraint(
            "review_state IN ('confirmed', 'pending', 'rejected')",
            name="ck_dispute_nodes_review",
        ),
        sa.CheckConstraint("position >= 0", name="ck_dispute_nodes_position"),
        sa.CheckConstraint("revision >= 0", name="ck_dispute_nodes_revision"),
    )
    op.create_index("ix_dispute_nodes_case_parent", "dispute_nodes", ["case_id", "parent_id"])

    op.create_table(
        "claim_scenarios",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("case_id", sa.Uuid(), nullable=False),
        sa.Column("scenario_kind", sa.Text(), nullable=False),
        sa.Column("currency", sa.Text(), nullable=False, server_default=sa.text("'CNY'")),
        sa.Column("recovery_rate_bps", sa.Integer(), nullable=False),
        sa.Column("litigation_cost_cents", sa.BigInteger(), nullable=False, server_default=sa.text("0")),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("revision", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("removed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.ForeignKeyConstraint(["case_id"], ["cases.id"], name="fk_claim_scenarios_case"),
        sa.UniqueConstraint("case_id", "id", name="uq_claim_scenarios_case_id"),
        sa.CheckConstraint(
            "scenario_kind IN ('conservative', 'baseline', 'optimistic')",
            name="ck_claim_scenarios_kind",
        ),
        sa.CheckConstraint("char_length(currency) BETWEEN 1 AND 12", name="ck_claim_scenarios_currency"),
        sa.CheckConstraint(
            "recovery_rate_bps BETWEEN 0 AND 10000",
            name="ck_claim_scenarios_bps",
        ),
        sa.CheckConstraint("litigation_cost_cents >= 0", name="ck_claim_scenarios_cost"),
        sa.CheckConstraint("revision >= 0", name="ck_claim_scenarios_revision"),
    )
    op.create_index(
        "uq_claim_scenarios_active",
        "claim_scenarios",
        ["case_id", "scenario_kind", "currency"],
        unique=True,
        postgresql_where=sa.text("removed_at IS NULL"),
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

    op.drop_index("uq_claim_scenarios_active", table_name="claim_scenarios")
    op.drop_table("claim_scenarios")
    op.drop_index("ix_dispute_nodes_case_parent", table_name="dispute_nodes")
    op.drop_table("dispute_nodes")
    op.drop_index("ix_fact_matrix_cells_case_prop", table_name="fact_matrix_cells")
    op.drop_table("fact_matrix_cells")
    op.drop_table("fact_matrix_propositions")
    op.drop_index("ix_case_fact_events_case_date", table_name="case_fact_events")
    op.drop_table("case_fact_events")
