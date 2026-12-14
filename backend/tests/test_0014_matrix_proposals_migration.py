"""0014_matrix_agent_proposals 迁移演练：正式矩阵数据保留、新表与审计枚举到位。

父 revision ``0013_review_link_scope`` 由另一个包引入；本仓库尚未包含时跳过，
合并后自动生效（由主 Codex 在隔离库执行）。
"""
from __future__ import annotations

import os
import subprocess
import sys
import uuid
from pathlib import Path

import psycopg
import pytest
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

from legal_workbench.config import load_settings
from legal_workbench.db import sqlalchemy_url

BACKEND_DIR = Path(__file__).resolve().parents[1]
DRILL_DB = "legal_workbench_migration_drill_0014"
PARENT = "0013_review_link_scope"
TARGET = "0014_matrix_agent_proposals"


def _urls() -> tuple[str, str]:
    settings = load_settings()
    migrator = make_url(settings.migration_url).set(database=DRILL_DB)
    app = make_url(settings.database_url).set(database=DRILL_DB)
    return (migrator.render_as_string(hide_password=False),
            app.render_as_string(hide_password=False))


def _alembic(action: str, target: str, migrator_url: str, app_url: str) -> None:
    env = dict(os.environ, LWB_MIGRATION_URL=migrator_url, LWB_DATABASE_URL=app_url)
    result = subprocess.run(
        [sys.executable, "-m", "alembic", action, target],
        cwd=BACKEND_DIR, env=env, capture_output=True, text=True,
    )
    if result.returncode != 0:
        raise RuntimeError(f"alembic {action} {target} failed: {result.stderr}")


def _audit_operations(url: str) -> set[str]:
    import re

    engine = create_engine(sqlalchemy_url(url), future=True)
    try:
        with engine.begin() as conn:
            definition = conn.execute(text(
                "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
                "WHERE conname = 'ck_audit_events_operation' "
                "AND conrelid = 'audit_events'::regclass")).scalar_one()
    finally:
        engine.dispose()
    return set(re.findall(r"'([^']+)'", definition))


def test_0014_migration_preserves_matrix_and_adds_proposals():
    config = Config()
    config.set_main_option("script_location", str(BACKEND_DIR / "migrations"))
    script = ScriptDirectory.from_config(config)
    if script.get_revision(PARENT) is None:
        pytest.skip(f"父 revision {PARENT} 尚未合入本仓库")
    rev = script.get_revision(TARGET)
    assert rev is not None and rev.down_revision == PARENT

    migrator_url, app_url = _urls()
    admin = make_url(migrator_url).set(database="postgres").render_as_string(hide_password=False)
    with psycopg.connect(admin, autocommit=True) as conn:
        conn.execute(f'DROP DATABASE IF EXISTS "{DRILL_DB}" WITH (FORCE)')
        conn.execute(f'CREATE DATABASE "{DRILL_DB}"')

    try:
        _alembic("upgrade", PARENT, migrator_url, app_url)
        case_id = uuid.uuid4()
        group_id = uuid.uuid4()
        item_id = uuid.uuid4()
        prop_id = uuid.uuid4()
        cell_id = uuid.uuid4()
        engine = create_engine(sqlalchemy_url(migrator_url), future=True)
        with engine.begin() as conn:
            conn.execute(text("INSERT INTO cases (id, title, revision) "
                              "VALUES (:id, 'TEST-ONLY 矩阵案', 0)"), {"id": str(case_id)})
            # 合成证据组/条目：正式格必须恰好绑定一个目标（evidence_item_id 或
            # material_id），两个都为空会违反 0011 的 ck_fact_matrix_cells_one_target。
            conn.execute(text(
                "INSERT INTO evidence_groups (id, case_id, position, title, created_by) "
                "VALUES (:id, :c, 0, '合同证据组', 'human')"),
                {"id": str(group_id), "c": str(case_id)})
            conn.execute(text(
                "INSERT INTO evidence_items (id, case_id, group_id, position, title, created_by) "
                "VALUES (:id, :c, :g, 0, '供货合同', 'human')"),
                {"id": str(item_id), "c": str(case_id), "g": str(group_id)})
            conn.execute(text(
                "INSERT INTO fact_matrix_propositions (id, case_id, title, position, revision) "
                "VALUES (:id, :c, '合同成立', 0, 0)"), {"id": str(prop_id), "c": str(case_id)})
            conn.execute(text(
                "INSERT INTO fact_matrix_cells (id, case_id, proposition_id, evidence_item_id, "
                "strength, note, revision) VALUES (:id, :c, :p, :e, 'direct', '原有备注', 0)"),
                {"id": str(cell_id), "c": str(case_id), "p": str(prop_id), "e": str(item_id)})
        engine.dispose()
        before_ops = _audit_operations(migrator_url)

        _alembic("upgrade", TARGET, migrator_url, app_url)

        after_ops = _audit_operations(migrator_url)
        new_ops = {"fact_matrix.propose_proposition", "fact_matrix.propose_cell",
                   "fact_matrix.accept_proposal", "fact_matrix.reject_proposal"}
        assert before_ops <= after_ops and new_ops <= after_ops

        with psycopg.connect(app_url) as conn:
            # 既有正式矩阵数据原样保留。
            row = conn.execute(
                "SELECT strength, note, revision FROM fact_matrix_cells WHERE id = %s",
                (str(cell_id),)).fetchone()
            assert row == ("direct", "原有备注", 0)
            conn.execute(
                "INSERT INTO fact_matrix_proposals (id, case_id, kind, payload, "
                "target_proposition_id) VALUES (%s, %s, 'cell', '{\"strength\":\"direct\"}'::jsonb, %s)",
                (str(uuid.uuid4()), str(case_id), str(prop_id)))
            conn.commit()
            with pytest.raises(psycopg.errors.CheckViolation):
                conn.execute(
                    "INSERT INTO fact_matrix_proposals (id, case_id, kind, payload) "
                    "VALUES (%s, %s, 'bogus', '{}'::jsonb)",
                    (str(uuid.uuid4()), str(case_id)))
            conn.rollback()

        _alembic("downgrade", PARENT, migrator_url, app_url)
        engine = create_engine(sqlalchemy_url(migrator_url), future=True)
        with engine.begin() as conn:
            tables = {r[0] for r in conn.execute(text(
                "SELECT table_name FROM information_schema.tables WHERE table_schema='public'")).all()}
            assert "fact_matrix_proposals" not in tables
            assert conn.execute(text("SELECT count(*) FROM fact_matrix_cells")).scalar_one() == 1
        engine.dispose()
        assert _audit_operations(migrator_url) == before_ops

        _alembic("upgrade", TARGET, migrator_url, app_url)
    finally:
        with psycopg.connect(admin, autocommit=True) as conn:
            conn.execute(f'DROP DATABASE IF EXISTS "{DRILL_DB}" WITH (FORCE)')
