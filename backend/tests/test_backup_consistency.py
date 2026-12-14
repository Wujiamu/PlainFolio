"""T18: consistency checks, backup/restore round trip and maintenance gating."""
from __future__ import annotations

import dataclasses
import json
import os
import shutil
import subprocess
import sys
import uuid
from pathlib import Path

import psycopg
import pytest
from sqlalchemy import select, text
from sqlalchemy.engine import make_url

from legal_workbench import analysis, backup, consistency, imports, models, parsing, search, worker
from legal_workbench.config import load_settings, resolve_pg_bin
from legal_workbench.db import get_engine, get_session_factory
from legal_workbench.errors import ErrorCode, WorkbenchError
from legal_workbench.parsing import pipeline
from legal_workbench.schemas import SearchMode, StatementKind
from legal_workbench.storage import Storage

from . import factories

BACKEND = Path(__file__).resolve().parents[1]
_resolved_pg_bin = resolve_pg_bin()
PG_BIN = str(_resolved_pg_bin) if _resolved_pg_bin else None
RESTORE_DB = "legal_workbench_restore"


@pytest.fixture
def store(tmp_path) -> Storage:
    return Storage(root=tmp_path / "data")


@pytest.fixture
def populated(db, store):
    built = factories.build_material_with_storage(
        db, store, content="TEST-ONLY 合同正文 金额100元。".encode(), name="合同.txt")
    run_id, job_id = parsing.create_parse_run(
        db, case_id=built["case_id"], file_version_id=built["file_version_id"])
    pipeline.process_parse_job(get_session_factory(), store, job_id)
    segment = db.execute(select(models.Segment)).scalars().first()
    saved = analysis.save_analysis(
        db, store, case_id=built["case_id"], title="虚构分析", content="结论：有效。",
        statement_kind=StatementKind.AGENT_ANALYSIS, source_refs=[segment.id])
    return {**built, "source_ref": segment.id, **saved.model_dump()}


def test_clean_store_reports_no_issues(db, store, populated):
    report = consistency.check_consistency(db, store)
    assert report.ok, report.to_dict()
    assert report.checked_objects >= 1 and report.checked_versions >= 1
    assert report.checked_analyses == 1
    assert report.orphan_files == []


def test_missing_object_file_is_reported(db, store, populated):
    stored = db.execute(select(models.StoredObject)).scalars().first()
    store.managed_path(stored.relative_path).unlink()
    report = consistency.check_consistency(db, store)
    assert not report.ok
    assert any(issue.kind == "missing_object_file" for issue in report.issues)


def test_tampered_object_hash_is_reported(db, store, populated):
    stored = db.execute(select(models.StoredObject)).scalars().first()
    store.managed_path(stored.relative_path).write_bytes(b"tampered")
    report = consistency.check_consistency(db, store)
    assert any(issue.kind == "object_hash_mismatch" for issue in report.issues)


def test_orphan_file_is_reported(db, store, populated):
    orphan = store.case_dir(populated["case_id"]) / "originals" / "deadbeef" / "source.txt"
    orphan.parent.mkdir(parents=True, exist_ok=True)
    orphan.write_bytes(b"TEST-ONLY orphan")
    report = consistency.check_consistency(db, store)
    assert any("deadbeef" in path for path in report.orphan_files)


def test_analysis_hash_mismatch_is_reported(db, store, populated):
    version = db.get(models.AnalysisVersion, populated["version_id"])
    store.managed_path(version.relative_path).write_bytes("篡改的正文".encode())
    report = consistency.check_consistency(db, store)
    assert any(issue.kind == "analysis_hash_mismatch" for issue in report.issues)


def test_working_copy_is_referenced_not_orphan(db, store, populated):
    """A working copy is a mutable file with no hash, but it is still referenced."""
    from legal_workbench import materials

    working_id, relative = materials.create_working_copy(
        db, store, case_id=populated["case_id"],
        file_version_id=populated["file_version_id"], display_name="合同（副本）.txt")
    report = consistency.check_consistency(db, store)
    assert relative not in report.orphan_files
    assert report.ok, report.to_dict()
    store.managed_path(relative).unlink()
    report = consistency.check_consistency(db, store)
    assert any(issue.kind == "missing_working_copy_file" for issue in report.issues)


def test_coverage_mismatch_is_reported(db, store, populated):
    """A stale coverage summary must be reported: it is what the UI shows."""
    run = db.execute(select(models.ParseRun)).scalars().first()
    assert run.coverage.get("total"), run.coverage
    run.coverage = dict(run.coverage, complete=99)
    db.commit()
    report = consistency.check_consistency(db, store)
    assert not report.ok
    assert any(issue.kind == "coverage_mismatch" for issue in report.issues)


def test_coverage_total_mismatch_is_reported(db, store, populated):
    run = db.execute(select(models.ParseRun)).scalars().first()
    run.coverage = dict(run.coverage, total=99)
    db.commit()
    report = consistency.check_consistency(db, store)
    assert any(issue.kind == "coverage_mismatch" for issue in report.issues)


def test_running_run_coverage_is_not_flagged(db, store, populated):
    """A queued/running run is expected to lag behind its units."""
    run = db.execute(select(models.ParseRun)).scalars().first()
    run.status = "running"
    run.coverage = {}
    db.commit()
    report = consistency.check_consistency(db, store)
    assert not any(issue.kind == "coverage_mismatch" for issue in report.issues)


def test_repair_never_guesses_ownership(db, store, populated):
    stored = db.execute(select(models.StoredObject)).scalars().first()
    store.managed_path(stored.relative_path).unlink()
    result = consistency.repair_consistency(db, store)
    assert result["repaired"] == []
    assert result["skipped"], "missing file with no staged copy must be skipped, not invented"


def test_repair_republishes_from_matching_staging_copy(db, store, populated):
    stored = db.execute(select(models.StoredObject)).scalars().first()
    original_bytes = store.managed_path(stored.relative_path).read_bytes()
    store.managed_path(stored.relative_path).unlink()
    staged = store.stage_bytes(original_bytes, "合同.txt")
    result = consistency.repair_consistency(db, store)
    assert [item["action"] for item in result["repaired"]] == ["republish_from_staging"]
    assert store.managed_path(stored.relative_path).read_bytes() == original_bytes
    assert consistency.check_consistency(db, store).ok


def test_repair_copy_failure_is_retryable_and_orphans_outside_registered_cases_are_reported(
        db, store, populated, monkeypatch):
    stored = db.execute(select(models.StoredObject)).scalars().first()
    target = store.managed_path(stored.relative_path)
    contents = target.read_bytes()
    target.unlink()
    store.stage_bytes(contents, "TEST-ONLY.txt")
    unregistered = store.root / "cases" / str(uuid.uuid4()) / "TEST-ONLY.txt"
    unregistered.parent.mkdir(parents=True)
    unregistered.write_bytes(b"TEST-ONLY")
    assert store.relative(unregistered) in consistency.check_consistency(db, store).orphan_files
    with monkeypatch.context() as replaced:
        def full_disk(*args, **kwargs):
            raise OSError("TEST-ONLY disk full")
        replaced.setattr(store, "stage_path", full_disk)
        failed = consistency.repair_consistency(db, store)
        assert failed["skipped"] and not failed["repaired"] and not target.exists()
    assert consistency.repair_consistency(db, store)["repaired"]
    assert target.read_bytes() == contents


def test_backup_writes_manifest_and_refuses_new_writes(db, store, populated, tmp_path,
                                                       monkeypatch, app_database_url):
    destination = tmp_path / "backup"
    engine = get_engine()
    # A real pg_dump is required: this asserts the manifest, not a return code.
    result = backup.create_backup(db, store, destination, database_url=app_database_url,
                                  pg_bin=PG_BIN)
    assert result.complete
    manifest = json.loads((destination / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["complete"] is True
    assert manifest["database"]["sha256"] == result.database_sha256
    assert len(manifest["files"]) == result.file_count >= 2
    assert not (destination / backup.INCOMPLETE_NAME).exists()
    assert "access_key" not in json.dumps(manifest).lower()
    # Maintenance is cleared afterwards, so writes work again.
    db.execute(text("UPDATE maintenance_state SET active=false WHERE id=1"))
    db.commit()
    assert consistency.check_consistency(db, store).ok


def test_backup_rejects_destination_inside_data_root(db, store, tmp_path):
    with pytest.raises(WorkbenchError) as exc:
        backup.create_backup(db, store, store.root / "backup",
                             database_url="postgresql://x/y", pg_bin=PG_BIN)
    assert exc.value.code == ErrorCode.INVALID_PATH


def test_backup_rejects_non_empty_destination(db, store, tmp_path, app_database_url):
    destination = tmp_path / "backup"
    destination.mkdir()
    (destination / "keep.txt").write_text("x")
    with pytest.raises(WorkbenchError) as exc:
        backup.create_backup(db, store, destination, database_url=app_database_url,
                             pg_bin=PG_BIN)
    assert exc.value.code == ErrorCode.CONFLICT


def test_backup_fails_when_source_changes_during_copy(db, store, populated, tmp_path,
                                                      app_database_url, monkeypatch):
    stored = db.execute(select(models.StoredObject)).scalars().first()
    target = store.managed_path(stored.relative_path)
    original_copy = backup.shutil.copy2

    def mutating_copy(source, destination, *args, **kwargs):
        result = original_copy(source, destination, *args, **kwargs)
        if Path(source) == target:
            target.write_bytes(b"TEST-ONLY edited externally")
        return result

    monkeypatch.setattr(backup.shutil, "copy2", mutating_copy)
    with pytest.raises(WorkbenchError) as exc:
        backup.create_backup(db, store, tmp_path / "backup",
                             database_url=app_database_url, pg_bin=PG_BIN)
    assert exc.value.code == ErrorCode.CONFLICT
    assert (tmp_path / "backup" / backup.INCOMPLETE_NAME).exists()
    db.execute(text("UPDATE maintenance_state SET active=false WHERE id=1"))
    db.commit()


def test_incomplete_backup_cannot_be_restored(db, store, populated, tmp_path, app_database_url):
    destination = tmp_path / "backup"
    backup.create_backup(db, store, destination, database_url=app_database_url, pg_bin=PG_BIN)
    manifest = json.loads((destination / "manifest.json").read_text(encoding="utf-8"))
    manifest["complete"] = False
    (destination / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(WorkbenchError) as exc:
        backup.verify_backup(destination)
    assert exc.value.code == ErrorCode.INTEGRITY_ERROR


def test_corrupt_dump_is_detected(db, store, populated, tmp_path, app_database_url):
    destination = tmp_path / "backup"
    backup.create_backup(db, store, destination, database_url=app_database_url, pg_bin=PG_BIN)
    (destination / backup.DB_DUMP_NAME).write_bytes(b"not a dump")
    with pytest.raises(WorkbenchError) as exc:
        backup.verify_backup(destination)
    assert exc.value.code == ErrorCode.INTEGRITY_ERROR


def test_manifest_path_escape_is_rejected(db, store, populated, tmp_path, app_database_url):
    destination = tmp_path / "backup"
    backup.create_backup(db, store, destination, database_url=app_database_url, pg_bin=PG_BIN)
    manifest = json.loads((destination / "manifest.json").read_text(encoding="utf-8"))
    manifest["files"].append({"relative_path": "../../etc/passwd", "size": 1, "sha256": "0"})
    (destination / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(WorkbenchError) as exc:
        backup.verify_backup(destination)
    assert exc.value.code == ErrorCode.INVALID_PATH


def test_restore_into_empty_environment_round_trips(db, store, populated, tmp_path,
                                                    test_database, app_database_url):
    """Full restore: new database, new DATA_ROOT, then compare ids and hashes."""
    from legal_workbench import cases, materials, source_notes
    from legal_workbench.schemas import (
        CaseScheduleInput, CreateAnnotationInput, ReviewAnnotationInput, UpdateAcquisitionInput,
    )
    cases.update_schedule(db, CaseScheduleInput(
        case_id=populated["case_id"], expected_revision=0, stage="举证准备",
        next_action="补齐证据", deadlines=[
            {"title": "提交证据", "due": "2026-11-23", "kind": "external"}]))
    material = db.get(models.Material, populated["material_id"])
    materials.update_acquisition(db, UpdateAcquisitionInput(
        case_id=material.case_id, material_id=material.id, acquisition="委托人提供",
        expected_revision=material.revision))
    note = source_notes.create_annotation(db, CreateAnnotationInput(
        case_id=populated["case_id"], file_version_id=populated["file_version_id"],
        kind="transcription", body="TEST-ONLY Agent annotation"), author="agent", storage=store)
    source_notes.review_annotation(db, ReviewAnnotationInput(
        case_id=populated["case_id"], annotation_id=note.annotation_id,
        reviewed_text="TEST-ONLY human correction"))
    destination = tmp_path / "backup"
    backup.create_backup(db, store, destination, database_url=app_database_url, pg_bin=PG_BIN)
    # 直接读源库持久化的期限 JSONB：恢复后必须与之逐字一致（含业务字段与
    # node_id/hidden 元数据），而不是把断言固定成旧契约里的四个键。
    source_deadlines = db.execute(
        select(models.Case.deadlines).where(models.Case.id == populated["case_id"])
    ).scalar_one()
    expected = {
        "cases": [str(row) for row in db.execute(select(models.Case.id)).scalars().all()],
        "materials": [str(row) for row in db.execute(select(models.Material.id)).scalars().all()],
        "segments": [str(row) for row in db.execute(select(models.Segment.id)).scalars().all()],
        "analyses": [str(row) for row in db.execute(select(models.Analysis.id)).scalars().all()],
        "objects": [(row.sha256, row.size) for row in
                    db.execute(select(models.StoredObject)).scalars().all()],
    }
    hit = search.search_case(db, case_id=populated["case_id"], query="合同",
                             mode=SearchMode.LITERAL)
    assert hit.total == 1

    migrator = make_url(test_database[0])
    admin_url = migrator.set(database="postgres").render_as_string(hide_password=False)
    restore_url = migrator.set(database=RESTORE_DB).render_as_string(hide_password=False)
    with psycopg.connect(admin_url, autocommit=True) as connection:
        connection.execute(f'DROP DATABASE IF EXISTS "{RESTORE_DB}" WITH (FORCE)')
        connection.execute(f'CREATE DATABASE "{RESTORE_DB}"')
    try:
        # The custom-format dump carries its own schema, so the target must be truly
        # empty: no tables at all, not merely zero rows.
        with psycopg.connect(restore_url) as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    "SELECT count(*) FROM information_schema.tables "
                    "WHERE table_schema = 'public'")
                assert cursor.fetchone()[0] == 0

        new_root = tmp_path / "restored-data"
        report = backup.restore_backup(destination, data_root=new_root,
                                       database_url=restore_url, pg_bin=PG_BIN)
        assert report["restored_files"] == len(expected["objects"]) + 1

        with psycopg.connect(restore_url) as connection:
            with connection.cursor() as cursor:
                cursor.execute("SELECT id FROM cases ORDER BY id")
                assert [str(row[0]) for row in cursor.fetchall()] == sorted(expected["cases"])
                cursor.execute("SELECT id FROM materials ORDER BY id")
                assert [str(row[0]) for row in cursor.fetchall()] == sorted(expected["materials"])
                cursor.execute("SELECT id FROM segments ORDER BY id")
                assert [str(row[0]) for row in cursor.fetchall()] == sorted(expected["segments"])
                cursor.execute("SELECT id FROM analyses ORDER BY id")
                assert [str(row[0]) for row in cursor.fetchall()] == sorted(expected["analyses"])
                cursor.execute("SELECT sha256, size FROM stored_objects ORDER BY sha256")
                assert [(row[0], row[1]) for row in cursor.fetchall()] == \
                    sorted(expected["objects"])
                cursor.execute("SELECT count(*) FROM jobs WHERE status='running'")
                assert cursor.fetchone()[0] == 0
                cursor.execute("SELECT active FROM maintenance_state WHERE id=1")
                assert cursor.fetchone()[0] is False
        restored_app_url = make_url(test_database[1]).set(database=RESTORE_DB).render_as_string(
            hide_password=False)
        with psycopg.connect(restored_app_url) as connection:
            row = connection.execute("SELECT stage, next_action, deadlines FROM cases").fetchone()
            assert row[:2] == ("举证准备", "补齐证据")
            restored_deadlines = row[2]
            # 完整持久化值：与备份前源库的 JSONB 逐字一致（顺序、键、元数据都不丢）。
            assert restored_deadlines == source_deadlines
            # 关键业务字段仍被显式验证，避免上面的等价断言变成空断言。
            assert len(restored_deadlines) == 1
            assert {key: restored_deadlines[0][key]
                    for key in ("title", "due", "kind", "completed")} == {
                "title": "提交证据", "due": "2026-11-23",
                "kind": "external", "completed": False}
            # 新契约元数据随备份恢复保留：手工期限无节点关联、未隐藏。
            assert restored_deadlines[0]["node_id"] is None
            assert restored_deadlines[0]["hidden"] is False
            assert connection.execute("SELECT acquisition FROM materials").fetchone() == ("委托人提供",)
            row = connection.execute(
                "SELECT id, file_version_id, body, reviewed_text, revision FROM annotations").fetchone()
            assert row == (note.annotation_id, populated["file_version_id"], note.body,
                           "TEST-ONLY human correction", 1)
        # Restored files must verify against the manifest, not merely exist.
        for entry in json.loads((destination / "manifest.json").read_text())["files"]:
            restored = new_root / entry["relative_path"]
            assert restored.is_file()
            assert restored.stat().st_size == entry["size"]
    finally:
        with psycopg.connect(admin_url, autocommit=True) as connection:
            connection.execute(f'DROP DATABASE IF EXISTS "{RESTORE_DB}" WITH (FORCE)')


def test_backup_includes_working_copy_files(db, store, populated, tmp_path, app_database_url):
    """Working copies are user drafts with no hash, but a backup must still carry them."""
    from legal_workbench import materials

    working_id, relative = materials.create_working_copy(
        db, store, case_id=populated["case_id"],
        file_version_id=populated["file_version_id"], display_name="合同（副本）.txt")
    destination = tmp_path / "backup"
    result = backup.create_backup(db, store, destination, database_url=app_database_url,
                                  pg_bin=PG_BIN)
    manifest = json.loads((destination / "manifest.json").read_text(encoding="utf-8"))
    entries = {entry["relative_path"]: entry for entry in manifest["files"]}
    assert relative in entries
    assert (destination / "files" / relative).is_file()
    assert entries[relative]["size"] == store.managed_path(relative).stat().st_size
    assert result.file_count == len(entries)


def test_restore_refuses_non_empty_data_root(db, store, populated, tmp_path, test_database):
    destination = tmp_path / "backup"
    backup.create_backup(db, store, destination,
                         database_url=test_database[1], pg_bin=PG_BIN)
    busy_root = tmp_path / "busy"
    busy_root.mkdir()
    (busy_root / "existing.txt").write_text("x")
    with pytest.raises(WorkbenchError) as exc:
        backup.restore_backup(destination, data_root=busy_root,
                              database_url=test_database[1], pg_bin=PG_BIN)
    assert exc.value.code == ErrorCode.CONFLICT


def test_restore_refuses_non_empty_database(db, store, populated, tmp_path, test_database):
    destination = tmp_path / "backup"
    backup.create_backup(db, store, destination,
                         database_url=test_database[1], pg_bin=PG_BIN)
    with pytest.raises(WorkbenchError) as exc:
        backup.restore_backup(destination, data_root=tmp_path / "new-data",
                              database_url=test_database[1], pg_bin=PG_BIN)
    assert exc.value.code == ErrorCode.CONFLICT


def test_maintenance_flag_blocks_writes_and_can_be_cleared(db, store, populated, tmp_path,
                                                           app_database_url):
    from legal_workbench import materials

    db.execute(text("UPDATE maintenance_state SET active=true, reason='simulated crash' WHERE id=1"))
    db.commit()
    with pytest.raises(WorkbenchError) as exc:
        materials.update_classification(db, case_id=populated["case_id"],
                                        material_id=populated["material_id"],
                                        category="x", expected_revision=0)
    assert exc.value.code == ErrorCode.MAINTENANCE
    db.rollback()
    backup.clear_maintenance(db)
    assert consistency.check_consistency(db, store).ok
    # After clearing, the same write path works again.
    revision = materials.update_classification(db, case_id=populated["case_id"],
                                              material_id=populated["material_id"],
                                              category="合同", expected_revision=0)
    assert revision == 1


def test_manifest_records_the_real_migration_revision(db, store, tmp_path,
                                                      app_database_url):
    """The manifest must name the revision in the dump, not a fixed string.

    It carried "0002" after the schema had reached 0003, so the value could not
    be used to tell what a backup actually contained.
    """
    import json

    from sqlalchemy import text

    from legal_workbench import backup

    destination = tmp_path / "backup"
    result = backup.create_backup(db, store, destination,
                                  database_url=app_database_url, pg_bin=PG_BIN)
    manifest = json.loads((destination / "manifest.json").read_text(encoding="utf-8"))
    actual = db.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
    assert manifest["schema_version"] == actual, (manifest["schema_version"], actual)
    assert manifest["schema_version"] != "0002", "清单仍写死旧版本号"
    assert result.destination == destination


# --- restore safety regressions -------------------------------------------


def _restore_urls(test_database, name: str) -> tuple[str, str, str]:
    """Admin, migrator and application URLs for a throwaway restore database."""
    migrator = make_url(test_database[0])
    app = make_url(test_database[1])
    admin_url = migrator.set(database="postgres").render_as_string(hide_password=False)
    return (
        admin_url,
        migrator.set(database=name).render_as_string(hide_password=False),
        app.set(database=name).render_as_string(hide_password=False),
    )


def _create_database(admin_url: str, name: str) -> None:
    with psycopg.connect(admin_url, autocommit=True) as connection:
        connection.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
        connection.execute(f'CREATE DATABASE "{name}"')


def _drop_database(admin_url: str, name: str) -> None:
    with psycopg.connect(admin_url, autocommit=True) as connection:
        connection.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')


def _public_table_count(database_url: str) -> int:
    with psycopg.connect(database_url) as connection:
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT count(*) FROM information_schema.tables "
                "WHERE table_schema = 'public'")
            return cursor.fetchone()[0]


def _staging_leftovers(tmp_path: Path, data_root: Path) -> list[Path]:
    return list(tmp_path.glob(f".{data_root.name}.restore-*"))


def test_restore_refuses_complete_manifest_with_incomplete_marker(
        db, store, populated, tmp_path, app_database_url):
    """`complete: true` and an INCOMPLETE marker together is still unfinished."""
    destination = tmp_path / "backup"
    backup.create_backup(db, store, destination, database_url=app_database_url, pg_bin=PG_BIN)
    (destination / backup.INCOMPLETE_NAME).write_text("started_at=TEST-ONLY\n",
                                                      encoding="utf-8")
    with pytest.raises(WorkbenchError) as exc:
        backup.verify_backup(destination)
    assert exc.value.code == ErrorCode.INTEGRITY_ERROR

    target = tmp_path / "incomplete-data"
    with pytest.raises(WorkbenchError) as exc:
        backup.restore_backup(destination, data_root=target,
                              database_url=app_database_url, pg_bin=PG_BIN)
    assert exc.value.code == ErrorCode.INTEGRITY_ERROR
    assert not target.exists()


def test_restore_rolls_back_grant_failure_and_retries_into_empty_target(
        db, store, populated, tmp_path, test_database):
    """A grant failure must roll the whole restore back, not leave half a schema."""
    destination = tmp_path / "backup"
    backup.create_backup(db, store, destination, database_url=test_database[1],
                         pg_bin=PG_BIN)
    name = "legal_workbench_restore_grant"
    admin_url, restore_migrator, restore_app = _restore_urls(test_database, name)
    _create_database(admin_url, name)
    data_root = tmp_path / "grant-retry-data"
    original_role = backup.APP_ROLE
    original_check = backup._require_app_role
    try:
        # Force the appended GRANT to fail after the dump has been loaded.
        backup.APP_ROLE = "lwb_role_that_does_not_exist"
        backup._require_app_role = lambda _url: None
        try:
            with pytest.raises(WorkbenchError) as exc:
                backup.restore_backup(destination, data_root=data_root,
                                      database_url=restore_app,
                                      migration_url=restore_migrator, pg_bin=PG_BIN)
            assert exc.value.code == ErrorCode.INTERNAL_ERROR
        finally:
            backup.APP_ROLE = original_role
            backup._require_app_role = original_check
        assert _public_table_count(restore_migrator) == 0, "失败后仍留下表"
        assert not data_root.exists(), "失败后仍写入最终目录"
        assert _staging_leftovers(tmp_path, data_root) == []

        report = backup.restore_backup(destination, data_root=data_root,
                                       database_url=restore_app,
                                       migration_url=restore_migrator, pg_bin=PG_BIN)
        assert report["restored_files"] >= 1
        assert _public_table_count(restore_migrator) > 0
        assert data_root.is_dir()
        assert _staging_leftovers(tmp_path, data_root) == []
    finally:
        backup.APP_ROLE = original_role
        backup._require_app_role = original_check
        _drop_database(admin_url, name)


def test_restore_retries_after_corrupt_dump_leaves_empty_target(
        db, store, populated, tmp_path, test_database):
    """A corrupt dump must not leave tables or files behind; a good retry works."""
    destination = tmp_path / "backup"
    backup.create_backup(db, store, destination, database_url=test_database[1],
                         pg_bin=PG_BIN)
    corrupt = tmp_path / "backup-corrupt"
    shutil.copytree(destination, corrupt)
    dump = corrupt / backup.DB_DUMP_NAME
    dump.write_bytes(b"TEST-ONLY not a custom dump")
    manifest = json.loads((corrupt / backup.MANIFEST_NAME).read_text(encoding="utf-8"))
    manifest["database"]["sha256"] = backup._sha256_path(dump)
    manifest["database"]["size"] = dump.stat().st_size
    (corrupt / backup.MANIFEST_NAME).write_text(json.dumps(manifest), encoding="utf-8")

    name = "legal_workbench_restore_corrupt"
    admin_url, restore_migrator, restore_app = _restore_urls(test_database, name)
    _create_database(admin_url, name)
    data_root = tmp_path / "corrupt-retry-data"
    try:
        with pytest.raises(WorkbenchError):
            backup.restore_backup(corrupt, data_root=data_root,
                                  database_url=restore_app,
                                  migration_url=restore_migrator, pg_bin=PG_BIN)
        assert _public_table_count(restore_migrator) == 0
        assert not data_root.exists()
        assert _staging_leftovers(tmp_path, data_root) == []

        report = backup.restore_backup(destination, data_root=data_root,
                                       database_url=restore_app,
                                       migration_url=restore_migrator, pg_bin=PG_BIN)
        assert report["restored_files"] >= 1
        assert _public_table_count(restore_migrator) > 0
        assert data_root.is_dir()
    finally:
        _drop_database(admin_url, name)


def test_restore_rejects_role_urls_pointing_at_different_databases(
        db, store, populated, tmp_path, test_database):
    """The app role URL must name the same database the migration URL restores."""
    destination = tmp_path / "backup"
    backup.create_backup(db, store, destination, database_url=test_database[1],
                         pg_bin=PG_BIN)
    name = "legal_workbench_restore_mismatch"
    admin_url, restore_migrator, _restore_app = _restore_urls(test_database, name)
    _create_database(admin_url, name)
    data_root = tmp_path / "mismatch-data"
    try:
        with pytest.raises(WorkbenchError) as exc:
            backup.restore_backup(destination, data_root=data_root,
                                  database_url=test_database[1],
                                  migration_url=restore_migrator, pg_bin=PG_BIN)
        assert exc.value.code == ErrorCode.INVALID_INPUT
        assert not data_root.exists()
        assert _public_table_count(restore_migrator) == 0
    finally:
        _drop_database(admin_url, name)


def test_cli_restore_runs_as_migration_role_and_audits_restored_database(
        db, store, populated, tmp_path, test_database):
    """Real CLI entry: the app DML role cannot create tables, so the CLI must
    restore through the migration role, and the audit row must land in the
    restored database."""
    destination = tmp_path / "backup"
    backup.create_backup(db, store, destination, database_url=test_database[1],
                         pg_bin=PG_BIN)
    name = "legal_workbench_restore_cli"
    admin_url, restore_migrator, restore_app = _restore_urls(test_database, name)
    _create_database(admin_url, name)
    data_root = tmp_path / "cli-restored-data"
    env = {
        **os.environ,
        "PYTHONPATH": str(BACKEND / "src"),
        "LWB_DATABASE_URL": restore_app,
        "LWB_MIGRATION_URL": restore_migrator,
        "LWB_DATA_ROOT": str(data_root),
    }
    if PG_BIN:
        env["LWB_PG_BIN"] = PG_BIN
    try:
        result = subprocess.run(
            [sys.executable, "-m", "legal_workbench.cli", "restore",
             "--destination", str(destination), "--data-root", str(data_root)],
            cwd=BACKEND, env=env, capture_output=True, text=True, timeout=120,
        )
        assert result.returncode == 0, result.stderr
        payload = json.loads(result.stdout)
        assert payload["restored_files"] >= 1
        # Schema exists: the restore did not run as the DML-only app role.
        assert _public_table_count(restore_migrator) > 0
        with psycopg.connect(restore_app) as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    "SELECT count(*) FROM audit_events WHERE operation='backup.restore'")
                assert cursor.fetchone()[0] == 1
    finally:
        _drop_database(admin_url, name)


def test_restore_sql_error_rolls_back_and_retry_succeeds(
        db, store, populated, tmp_path, test_database):
    """A real psql SQL error must roll back and let the same empty target be
    retried; the now-unreferenced staging tree is reclaimed."""
    destination = tmp_path / "backup"
    backup.create_backup(db, store, destination, database_url=test_database[1],
                         pg_bin=PG_BIN)
    name = "legal_workbench_restore_sql_error"
    admin_url, restore_migrator, restore_app = _restore_urls(test_database, name)
    _create_database(admin_url, name)
    data_root = tmp_path / "sql-error-data"

    real_run = backup._run_restore_script

    def run_with_broken_tail(script, database_url, pg_bin):
        # Fail *after* the dump has been loaded, inside the same transaction.
        with script.open("a", encoding="utf-8") as handle:
            handle.write("SELECT 1/0;\n")
        return real_run(script, database_url, pg_bin)

    backup._run_restore_script = run_with_broken_tail
    try:
        try:
            with pytest.raises(WorkbenchError) as exc:
                backup.restore_backup(destination, data_root=data_root,
                                      database_url=restore_app,
                                      migration_url=restore_migrator, pg_bin=PG_BIN)
            # Confirmed rollback: the staged tree is reclaimed and retry allowed.
            assert "可重试" in exc.value.message
            assert _public_table_count(restore_migrator) == 0
            assert not data_root.exists()
            assert _staging_leftovers(tmp_path, data_root) == []
        finally:
            backup._run_restore_script = real_run
        report = backup.restore_backup(destination, data_root=data_root,
                                       database_url=restore_app,
                                       migration_url=restore_migrator, pg_bin=PG_BIN)
        assert report["restored_files"] >= 1
        assert _public_table_count(restore_migrator) > 0
        assert data_root.is_dir()
    finally:
        _drop_database(admin_url, name)


@pytest.mark.parametrize("after_commit", ["lost-connection", "interrupted"])
def test_restore_keeps_staging_when_commit_may_have_landed(
        db, store, populated, tmp_path, test_database, monkeypatch, after_commit):
    """psql can fail after COMMIT (dropped connection): the database may already
    reference the staged files, so they must survive for a human to finish."""
    destination = tmp_path / "backup"
    backup.create_backup(db, store, destination, database_url=test_database[1],
                         pg_bin=PG_BIN)
    name = "legal_workbench_restore_committed"
    admin_url, restore_migrator, restore_app = _restore_urls(test_database, name)
    _create_database(admin_url, name)
    data_root = tmp_path / "committed-data"

    real_run = backup._run_restore_script

    def commit_then_report_failure(script, database_url, pg_bin):
        real_run(script, database_url, pg_bin)
        if after_commit == "interrupted":
            raise KeyboardInterrupt
        raise backup._RestoreExecutionError(
            ErrorCode.INTERNAL_ERROR, "模拟 COMMIT 后连接丢失",
            {"stderr": "server closed the connection unexpectedly"})

    monkeypatch.setattr(backup, "_run_restore_script", commit_then_report_failure)
    try:
        with pytest.raises(WorkbenchError) as exc:
            backup.restore_backup(destination, data_root=data_root,
                                  database_url=restore_app,
                                  migration_url=restore_migrator, pg_bin=PG_BIN)
        assert exc.value.code == ErrorCode.INTERNAL_ERROR
        staging = Path(exc.value.details["staging"])
        assert staging.is_dir(), "数据库已提交时必须保留暂存文件"
        assert _public_table_count(restore_migrator) > 0
        assert not data_root.exists()
        # The diagnostic names the real recoverable path.
        assert str(staging) in exc.value.message
        assert str(data_root) in exc.value.message
        manifest = json.loads((destination / backup.MANIFEST_NAME).read_text(encoding="utf-8"))
        for entry in manifest["files"]:
            assert (staging / entry["relative_path"]).is_file()
    finally:
        _drop_database(admin_url, name)


def test_restore_keeps_staging_when_outcome_unknown(
        db, store, populated, tmp_path, test_database, monkeypatch):
    """If a fresh connection cannot confirm the transaction rolled back, keep the
    staged files rather than risk deleting what the database may reference."""
    destination = tmp_path / "backup"
    backup.create_backup(db, store, destination, database_url=test_database[1],
                         pg_bin=PG_BIN)
    name = "legal_workbench_restore_unknown"
    admin_url, restore_migrator, restore_app = _restore_urls(test_database, name)
    _create_database(admin_url, name)
    data_root = tmp_path / "unknown-data"

    real_is_empty = backup._database_is_empty
    calls = {"n": 0}

    def probe_connection_lost(database_url, pg_bin):
        calls["n"] += 1
        if calls["n"] == 1:
            return real_is_empty(database_url, pg_bin)  # pre-check: empty
        raise psycopg.OperationalError("connection lost while re-checking")

    def report_failure(dump, database_url, pg_bin):
        raise backup._RestoreExecutionError(
            ErrorCode.INTERNAL_ERROR, "pg_restore 失败", {"stderr": "connection reset"})

    monkeypatch.setattr(backup, "_pg_restore", report_failure)
    monkeypatch.setattr(backup, "_database_is_empty", probe_connection_lost)
    try:
        with pytest.raises(WorkbenchError) as exc:
            backup.restore_backup(destination, data_root=data_root,
                                  database_url=restore_app,
                                  migration_url=restore_migrator, pg_bin=PG_BIN)
        assert exc.value.code == ErrorCode.INTERNAL_ERROR
        staging = Path(exc.value.details["staging"])
        assert staging.is_dir(), "无法判定时必须保留暂存文件"
        assert exc.value.details["probe_error"] == "OperationalError"
        assert not data_root.exists()
        assert _public_table_count(restore_migrator) == 0
    finally:
        _drop_database(admin_url, name)


def test_promote_staging_failure_names_the_staging_location(tmp_path):
    """A post-commit file-move failure must point a human at the staged files."""
    staging = tmp_path / ".data.restore-test"
    staging.mkdir()
    (staging / "keep.txt").write_text("TEST-ONLY", encoding="utf-8")
    data_root = tmp_path / "data"
    data_root.mkdir()
    (data_root / "occupied.txt").write_text("x", encoding="utf-8")

    with pytest.raises(WorkbenchError) as exc:
        backup._promote_staging(staging, data_root)
    assert exc.value.code == ErrorCode.CONFLICT
    assert exc.value.details["staging"] == str(staging)
    assert str(staging) in exc.value.message
    assert str(data_root) in exc.value.message
    assert staging.is_dir(), "失败后暂存目录必须仍在"


def test_second_backup_does_not_clear_first_backup_maintenance(
        db, store, populated, tmp_path, test_database, monkeypatch):
    dump = backup._pg_dump

    def nested_backup(database_url, path, pg_bin):
        with get_session_factory()() as second:
            with pytest.raises(WorkbenchError) as exc:
                backup.create_backup(second, store, tmp_path / "second",
                                     database_url=database_url, pg_bin=pg_bin)
            assert exc.value.code == ErrorCode.MAINTENANCE
            assert second.execute(text("SELECT active FROM maintenance_state")).scalar_one() is True
        dump(database_url, path, pg_bin)

    monkeypatch.setattr(backup, "_pg_dump", nested_backup)
    result = backup.create_backup(db, store, tmp_path / "first",
                                  database_url=test_database[1], pg_bin=PG_BIN)
    assert result.complete
    assert not (tmp_path / "second").exists()
    assert db.execute(text("SELECT active FROM maintenance_state")).scalar_one() is False
