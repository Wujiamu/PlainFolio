"""Migration drill and constraint verification for 0012_bbox_review_workbench."""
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
DRILL_DB = "legal_workbench_migration_drill_0012"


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


def test_0012_migration_upgrade_downgrade_isolation_and_constraints():
    migrator_url, app_url = _urls()
    admin = make_url(migrator_url).set(database="postgres").render_as_string(hide_password=False)
    config = Config()
    config.set_main_option("script_location", str(BACKEND_DIR / "migrations"))
    rev = ScriptDirectory.from_config(config).get_revision("0012_bbox_review_workbench")
    assert rev is not None and rev.down_revision == "0011_facts_matrix_disputes"

    with psycopg.connect(admin, autocommit=True) as conn:
        conn.execute(f'DROP DATABASE IF EXISTS "{DRILL_DB}" WITH (FORCE)')
        conn.execute(f'CREATE DATABASE "{DRILL_DB}"')

    try:
        _alembic("upgrade", "0011_facts_matrix_disputes", migrator_url, app_url)
        c1, c2 = uuid.uuid4(), uuid.uuid4()
        i1, ii1, so1, m1, fv1 = (uuid.uuid4() for _ in range(5))
        i2, ii2, so2, m2, fv2 = (uuid.uuid4() for _ in range(5))
        a1, av1 = uuid.uuid4(), uuid.uuid4()
        engine = create_engine(sqlalchemy_url(migrator_url), future=True)
        with engine.begin() as conn:
            conn.execute(text("INSERT INTO cases (id, title, revision) VALUES (:id, 'TEST-ONLY 案1', 0)"), {"id": str(c1)})
            conn.execute(text("INSERT INTO cases (id, title, revision) VALUES (:id, 'TEST-ONLY 案2', 0)"), {"id": str(c2)})
            for cid, iid, itid, sid, mid, fvid, h in (
                (c1, i1, ii1, so1, m1, fv1, "a" * 64),
                (c2, i2, ii2, so2, m2, fv2, "b" * 64),
            ):
                conn.execute(text(
                    "INSERT INTO intakes (id, case_id, request_key, source_label, source_root) "
                    "VALUES (:id, :cid, :rk, 'TEST-ONLY', '/tmp')"
                ), {"id": str(iid), "cid": str(cid), "rk": uuid.uuid4().hex})
                conn.execute(text(
                    "INSERT INTO intake_items (id, case_id, intake_id, relative_source, status) "
                    "VALUES (:id, :cid, :iid, 'f.txt', 'ready')"
                ), {"id": str(itid), "cid": str(cid), "iid": str(iid)})
                conn.execute(text(
                    "INSERT INTO stored_objects (id, case_id, sha256, size, relative_path) "
                    "VALUES (:id, :cid, :sha, 10, :rp)"
                ), {"id": str(sid), "cid": str(cid), "sha": h, "rp": f"cases/{cid}/f.txt"})
                conn.execute(text(
                    "INSERT INTO materials (id, case_id, intake_item_id, display_name) "
                    "VALUES (:id, :cid, :itid, 'TEST-ONLY 材料')"
                ), {"id": str(mid), "cid": str(cid), "itid": str(itid)})
                conn.execute(text(
                    "INSERT INTO file_versions (id, case_id, material_id, stored_object_id, kind) "
                    "VALUES (:id, :cid, :mid, :sid, 'original')"
                ), {"id": str(fvid), "cid": str(cid), "mid": str(mid), "sid": str(sid)})
            conn.execute(text(
                "INSERT INTO analyses (id, case_id, title, revision) VALUES (:id, :cid, '分析1', 0)"
            ), {"id": str(a1), "cid": str(c1)})
            conn.execute(text(
                "INSERT INTO analysis_versions (id, case_id, analysis_id, relative_path, sha256, statement_kind, content) "
                "VALUES (:id, :cid, :aid, 'a.md', :sha, 'agent_analysis', '正文')"
            ), {"id": str(av1), "cid": str(c1), "aid": str(a1), "sha": "c" * 64})
            mat_cols_before = {
                r[0] for r in conn.execute(text(
                    "SELECT column_name FROM information_schema.columns WHERE table_name = 'materials'"
                )).all()
            }
            fv_cols_before = {
                r[0] for r in conn.execute(text(
                    "SELECT column_name FROM information_schema.columns WHERE table_name = 'file_versions'"
                )).all()
            }
        engine.dispose()

        _alembic("upgrade", "0012_bbox_review_workbench", migrator_url, app_url)

        with psycopg.connect(app_url) as conn:
            # P3 单向隔离：materials 与 file_versions 列集合严禁改变
            with conn.cursor() as cur:
                mat_cols_after = {
                    r[0] for r in cur.execute(
                        "SELECT column_name FROM information_schema.columns WHERE table_name = 'materials'"
                    ).fetchall()
                }
                fv_cols_after = {
                    r[0] for r in cur.execute(
                        "SELECT column_name FROM information_schema.columns WHERE table_name = 'file_versions'"
                    ).fetchall()
                }
            assert mat_cols_after == mat_cols_before
            assert fv_cols_after == fv_cols_before

            # lwb_app 正常写入 annotations.bbox 与 3 张新表
            conn.execute(
                "INSERT INTO annotations (id, case_id, file_version_id, page, author, kind, body, bbox) "
                "VALUES (%s, %s, %s, 1, 'human', 'transcription', '框选摘录', '{\"x\":0.1,\"y\":0.2,\"w\":0.3,\"h\":0.4}'::jsonb)",
                (str(uuid.uuid4()), str(c1), str(fv1)),
            )
            ledger_id = uuid.uuid4()
            conn.execute(
                "INSERT INTO analysis_coverage_ledgers (id, case_id, analysis_version_id, actor) "
                "VALUES (%s, %s, %s, 'agent')",
                (str(ledger_id), str(c1), str(av1)),
            )
            conn.execute(
                "INSERT INTO analysis_coverage_items (id, case_id, ledger_id, material_id, file_version_id, read_scope, pages_read, total_pages) "
                "VALUES (%s, %s, %s, %s, %s, 'partial', '[1,2]'::jsonb, 5)",
                (str(uuid.uuid4()), str(c1), str(ledger_id), str(m1), str(fv1)),
            )
            link_id = uuid.uuid4()
            conn.execute(
                "INSERT INTO doc_review_links (id, case_id, analysis_id, anchor_text, anchor_kind, char_start, char_end, target_material_id, page_no, origin, status) "
                "VALUES (%s, %s, %s, '100万元', 'number', 0, 5, %s, 1, 'program', 'pending')",
                (str(link_id), str(c1), str(a1), str(m1)),
            )
            conn.execute(
                "INSERT INTO audit_events (id, case_id, actor, operation, target_type, target_id) "
                "VALUES (%s, %s, 'human', 'review_link.create', 'doc_review_link', %s)",
                (str(uuid.uuid4()), str(c1), str(link_id)),
            )
            conn.commit()

            # 跨案外键与坏 CHECK 必须被拒绝
            with pytest.raises(psycopg.errors.ForeignKeyViolation):
                conn.execute(
                    "INSERT INTO doc_review_links (id, case_id, anchor_text, anchor_kind, char_start, char_end, target_material_id) "
                    "VALUES (%s, %s, '串案', 'entity', 0, 2, %s)",
                    (str(uuid.uuid4()), str(c1), str(m2)),
                )
            conn.rollback()

            with pytest.raises(psycopg.errors.CheckViolation):
                conn.execute(
                    "INSERT INTO annotations (id, case_id, file_version_id, page, author, kind, body, bbox) "
                    "VALUES (%s, %s, %s, 1, 'human', 'transcription', '坏bbox', '{\"x\":0.1}'::jsonb)",
                    (str(uuid.uuid4()), str(c1), str(fv1)),
                )
            conn.rollback()

            with pytest.raises(psycopg.errors.CheckViolation):
                conn.execute(
                    "INSERT INTO doc_review_links (id, case_id, anchor_text, anchor_kind, char_start, char_end) "
                    "VALUES (%s, %s, '零宽', 'number', 5, 5)",
                    (str(uuid.uuid4()), str(c1)),
                )
            conn.rollback()

            with pytest.raises(psycopg.errors.CheckViolation):
                conn.execute(
                    "INSERT INTO analysis_coverage_items (id, case_id, ledger_id, material_id, read_scope) "
                    "VALUES (%s, %s, %s, %s, 'bogus')",
                    (str(uuid.uuid4()), str(c1), str(ledger_id), str(m1)),
                )
            conn.rollback()

        _alembic("downgrade", "0011_facts_matrix_disputes", migrator_url, app_url)
        engine = create_engine(sqlalchemy_url(migrator_url), future=True)
        with engine.begin() as conn:
            tables = {
                r[0] for r in conn.execute(text(
                    "SELECT table_name FROM information_schema.tables WHERE table_schema='public'"
                )).all()
            }
            for tbl in ("analysis_coverage_ledgers", "analysis_coverage_items", "doc_review_links"):
                assert tbl not in tables
            ann_cols = {
                r[0] for r in conn.execute(text(
                    "SELECT column_name FROM information_schema.columns WHERE table_name = 'annotations'"
                )).all()
            }
            assert "bbox" not in ann_cols
        engine.dispose()

        _alembic("upgrade", "0012_bbox_review_workbench", migrator_url, app_url)
    finally:
        with psycopg.connect(admin, autocommit=True) as conn:
            conn.execute(f'DROP DATABASE IF EXISTS "{DRILL_DB}" WITH (FORCE)')
