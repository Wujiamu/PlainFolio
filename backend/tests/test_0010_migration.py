"""Migration drill and constraint verification for 0010_schedule_checklists_rates."""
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
DRILL_DB = "legal_workbench_migration_drill_0010"


def _urls() -> tuple[str, str]:
    settings = load_settings()
    migrator = make_url(settings.migration_url).set(database=DRILL_DB)
    app = make_url(settings.database_url).set(database=DRILL_DB)
    return (
        migrator.render_as_string(hide_password=False),
        app.render_as_string(hide_password=False),
    )


def _alembic(action: str, target: str, migrator_url: str, app_url: str) -> None:
    env = dict(os.environ, LWB_MIGRATION_URL=migrator_url, LWB_DATABASE_URL=app_url)
    result = subprocess.run(
        [sys.executable, "-m", "alembic", action, target],
        cwd=BACKEND_DIR,
        env=env,
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        raise RuntimeError(f"alembic {action} {target} failed: {result.stderr}")


def test_0010_migration_upgrade_downgrade_and_constraints():
    migrator_url, app_url = _urls()
    admin = make_url(migrator_url).set(database="postgres").render_as_string(hide_password=False)
    config = Config()
    config.set_main_option("script_location", str(BACKEND_DIR / "migrations"))
    rev = ScriptDirectory.from_config(config).get_revision("0010_schedule_checklists_rates")
    assert rev is not None and rev.down_revision == "0009_case_metadata"

    with psycopg.connect(admin, autocommit=True) as conn:
        conn.execute(f'DROP DATABASE IF EXISTS "{DRILL_DB}" WITH (FORCE)')
        conn.execute(f'CREATE DATABASE "{DRILL_DB}"')

    try:
        _alembic("upgrade", "0009_case_metadata", migrator_url, app_url)
        c1, c2 = uuid.uuid4(), uuid.uuid4()
        node2 = uuid.uuid4()
        engine = create_engine(sqlalchemy_url(migrator_url), future=True)
        with engine.begin() as conn:
            conn.execute(text("INSERT INTO cases (id, title, revision) VALUES (:id, 'TEST-ONLY 案1', 0)"), {"id": str(c1)})
            conn.execute(text("INSERT INTO cases (id, title, revision) VALUES (:id, 'TEST-ONLY 案2', 0)"), {"id": str(c2)})
            conn.execute(text(
                "INSERT INTO progress_nodes (id, case_id, kind, title, state, position, created_by, updated_by, revision) "
                "VALUES (:id, :cid, 'program', '一审开庭', 'pending', 0, 'human', 'human', 0)"
            ), {"id": str(node2), "cid": str(c2)})
        engine.dispose()

        _alembic("upgrade", "0010_schedule_checklists_rates", migrator_url, app_url)

        with psycopg.connect(app_url) as conn:
            rate_id = uuid.uuid4()
            conn.execute(
                "INSERT INTO rate_categories (id, code, label, currency, hourly_rate_cents, is_default) "
                "VALUES (%s, 'partner', '合伙人', 'CNY', 300000, true)",
                (str(rate_id),),
            )
            cl_id = uuid.uuid4()
            conn.execute(
                "INSERT INTO stage_checklists (id, case_id, stage_key, title) "
                "VALUES (%s, %s, 'hearing', '一审开庭核查')",
                (str(cl_id), str(c1)),
            )
            item_id = uuid.uuid4()
            conn.execute(
                "INSERT INTO stage_checklist_items (id, case_id, checklist_id, title, required, status) "
                "VALUES (%s, %s, %s, '举证通知书', true, 'pending')",
                (str(item_id), str(c1), str(cl_id)),
            )
            conn.execute(
                "INSERT INTO audit_events (id, case_id, actor, operation, target_type, target_id) "
                "VALUES (%s, %s, 'human', 'case.schedule', 'case', %s)",
                (str(uuid.uuid4()), str(c1), str(c1)),
            )
            conn.commit()

            # 跨案组合外键必须被数据库拒绝
            with pytest.raises(psycopg.errors.ForeignKeyViolation):
                conn.execute(
                    "INSERT INTO stage_checklists (id, case_id, progress_node_id, stage_key, title) "
                    "VALUES (%s, %s, %s, 'hearing', '串案拒绝')",
                    (str(uuid.uuid4()), str(c1), str(node2)),
                )
            conn.rollback()

            # 无效状态必须被 CHECK 拒绝
            with pytest.raises(psycopg.errors.CheckViolation):
                conn.execute(
                    "INSERT INTO stage_checklist_items (id, case_id, checklist_id, title, status) "
                    "VALUES (%s, %s, %s, '坏状态', 'invalid')",
                    (str(uuid.uuid4()), str(c1), str(cl_id)),
                )
            conn.rollback()

        _alembic("downgrade", "0009_case_metadata", migrator_url, app_url)
        engine = create_engine(sqlalchemy_url(migrator_url), future=True)
        with engine.begin() as conn:
            tables = {
                r[0] for r in conn.execute(text(
                    "SELECT table_name FROM information_schema.tables WHERE table_schema='public'"
                )).all()
            }
            assert "rate_categories" not in tables
            assert "stage_checklists" not in tables
            assert "stage_checklist_items" not in tables
            assert conn.execute(text("SELECT count(*) FROM cases WHERE id = :id"), {"id": str(c1)}).scalar_one() == 1
        engine.dispose()

        _alembic("upgrade", "0010_schedule_checklists_rates", migrator_url, app_url)
    finally:
        with psycopg.connect(admin, autocommit=True) as conn:
            conn.execute(f'DROP DATABASE IF EXISTS "{DRILL_DB}" WITH (FORCE)')
