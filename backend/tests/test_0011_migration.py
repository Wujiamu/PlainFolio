"""Migration drill and constraint verification for 0011_facts_matrix_disputes_scenarios."""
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
DRILL_DB = "legal_workbench_migration_drill_0011"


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


def test_0011_migration_upgrade_downgrade_and_constraints():
    migrator_url, app_url = _urls()
    admin = make_url(migrator_url).set(database="postgres").render_as_string(hide_password=False)
    config = Config()
    config.set_main_option("script_location", str(BACKEND_DIR / "migrations"))
    rev = ScriptDirectory.from_config(config).get_revision("0011_facts_matrix_disputes")
    assert rev is not None and rev.down_revision == "0010_schedule_checklists_rates"

    with psycopg.connect(admin, autocommit=True) as conn:
        conn.execute(f'DROP DATABASE IF EXISTS "{DRILL_DB}" WITH (FORCE)')
        conn.execute(f'CREATE DATABASE "{DRILL_DB}"')

    try:
        _alembic("upgrade", "0010_schedule_checklists_rates", migrator_url, app_url)
        c1, c2 = uuid.uuid4(), uuid.uuid4()
        intake1, item1, mat1 = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
        intake2, item2, mat2 = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
        engine = create_engine(sqlalchemy_url(migrator_url), future=True)
        with engine.begin() as conn:
            conn.execute(text("INSERT INTO cases (id, title, revision) VALUES (:id, 'TEST-ONLY 案1', 0)"), {"id": str(c1)})
            conn.execute(text("INSERT INTO cases (id, title, revision) VALUES (:id, 'TEST-ONLY 案2', 0)"), {"id": str(c2)})
            for cid, iid, itid, mid in ((c1, intake1, item1, mat1), (c2, intake2, item2, mat2)):
                conn.execute(text(
                    "INSERT INTO intakes (id, case_id, request_key, source_label, source_root) "
                    "VALUES (:id, :cid, :rk, 'TEST-ONLY', '/tmp')"
                ), {"id": str(iid), "cid": str(cid), "rk": uuid.uuid4().hex})
                conn.execute(text(
                    "INSERT INTO intake_items (id, case_id, intake_id, relative_source, status) "
                    "VALUES (:id, :cid, :iid, 'f.txt', 'ready')"
                ), {"id": str(itid), "cid": str(cid), "iid": str(iid)})
                conn.execute(text(
                    "INSERT INTO materials (id, case_id, intake_item_id, display_name) "
                    "VALUES (:id, :cid, :itid, 'TEST-ONLY 材料')"
                ), {"id": str(mid), "cid": str(cid), "itid": str(itid)})
        engine.dispose()

        _alembic("upgrade", "0011_facts_matrix_disputes", migrator_url, app_url)

        with psycopg.connect(app_url) as conn:
            ev1 = uuid.uuid4()
            conn.execute(
                "INSERT INTO case_fact_events (id, case_id, track, occurred_on, title, material_id) "
                "VALUES (%s, %s, 'contract', '2026-10-01', '签订买卖合同', %s)",
                (str(ev1), str(c1), str(mat1)),
            )
            prop1 = uuid.uuid4()
            conn.execute(
                "INSERT INTO fact_matrix_propositions (id, case_id, title) VALUES (%s, %s, '合同成立生效')",
                (str(prop1), str(c1)),
            )
            cell1 = uuid.uuid4()
            conn.execute(
                "INSERT INTO fact_matrix_cells (id, case_id, proposition_id, material_id, strength) "
                "VALUES (%s, %s, %s, %s, 'direct')",
                (str(cell1), str(c1), str(prop1), str(mat1)),
            )
            dn_root = uuid.uuid4()
            dn_c2 = uuid.uuid4()
            conn.execute(
                "INSERT INTO dispute_nodes (id, case_id, kind, side, title) "
                "VALUES (%s, %s, 'claim', 'ours', '判令支付货款')",
                (str(dn_root), str(c1)),
            )
            conn.execute(
                "INSERT INTO dispute_nodes (id, case_id, kind, side, title) "
                "VALUES (%s, %s, 'claim', 'ours', '案2节点')",
                (str(dn_c2), str(c2)),
            )
            sc1 = uuid.uuid4()
            conn.execute(
                "INSERT INTO claim_scenarios (id, case_id, scenario_kind, currency, recovery_rate_bps, litigation_cost_cents) "
                "VALUES (%s, %s, 'baseline', 'CNY', 7500, 100000)",
                (str(sc1), str(c1)),
            )
            conn.execute(
                "INSERT INTO audit_events (id, case_id, actor, operation, target_type, target_id) "
                "VALUES (%s, %s, 'human', 'fact_event.create', 'case_fact_event', %s)",
                (str(uuid.uuid4()), str(c1), str(ev1)),
            )
            conn.commit()

            # 跨案组合外键拒绝：case_fact_events / fact_matrix_cells / dispute_nodes self-FK
            with pytest.raises(psycopg.errors.ForeignKeyViolation):
                conn.execute(
                    "INSERT INTO fact_matrix_cells (id, case_id, proposition_id, material_id, strength) "
                    "VALUES (%s, %s, %s, %s, 'direct')",
                    (str(uuid.uuid4()), str(c1), str(prop1), str(mat2)),
                )
            conn.rollback()

            with pytest.raises(psycopg.errors.ForeignKeyViolation):
                conn.execute(
                    "INSERT INTO dispute_nodes (id, case_id, parent_id, kind, side, title) "
                    "VALUES (%s, %s, %s, 'element', 'ours', '串案父节点')",
                    (str(uuid.uuid4()), str(c1), str(dn_c2)),
                )
            conn.rollback()

            # num_nonnulls(evidence_item_id, material_id) = 1 拒绝全空
            with pytest.raises(psycopg.errors.CheckViolation):
                conn.execute(
                    "INSERT INTO fact_matrix_cells (id, case_id, proposition_id, strength) "
                    "VALUES (%s, %s, %s, 'isolated')",
                    (str(uuid.uuid4()), str(c1), str(prop1)),
                )
            conn.rollback()

            # 同一 (case_id, scenario_kind, currency) 活跃情景唯一约束
            with pytest.raises(psycopg.errors.UniqueViolation):
                conn.execute(
                    "INSERT INTO claim_scenarios (id, case_id, scenario_kind, currency, recovery_rate_bps) "
                    "VALUES (%s, %s, 'baseline', 'CNY', 8000)",
                    (str(uuid.uuid4()), str(c1)),
                )
            conn.rollback()

        _alembic("downgrade", "0010_schedule_checklists_rates", migrator_url, app_url)
        engine = create_engine(sqlalchemy_url(migrator_url), future=True)
        with engine.begin() as conn:
            tables = {
                r[0] for r in conn.execute(text(
                    "SELECT table_name FROM information_schema.tables WHERE table_schema='public'"
                )).all()
            }
            for tbl in (
                "case_fact_events",
                "fact_matrix_propositions",
                "fact_matrix_cells",
                "dispute_nodes",
                "claim_scenarios",
            ):
                assert tbl not in tables
            assert conn.execute(text("SELECT count(*) FROM cases WHERE id = :id"), {"id": str(c1)}).scalar_one() == 1
        engine.dispose()

        _alembic("upgrade", "0011_facts_matrix_disputes", migrator_url, app_url)
    finally:
        with psycopg.connect(admin, autocommit=True) as conn:
            conn.execute(f'DROP DATABASE IF EXISTS "{DRILL_DB}" WITH (FORCE)')
