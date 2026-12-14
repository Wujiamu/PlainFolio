"""T07: single worker lock, crash recovery, maintenance gate, retry."""
from __future__ import annotations

import dataclasses
import threading
import time
import types
import uuid

import pytest
from sqlalchemy import select, text

from legal_workbench import imports, jobs, materials, models, worker
from legal_workbench.config import load_settings
from legal_workbench.db import get_engine, get_session_factory
from legal_workbench.errors import ErrorCode, WorkbenchError
from legal_workbench.storage import Storage

from . import factories


@pytest.fixture
def import_root(tmp_path):
    root = tmp_path / "import-root"
    root.mkdir()
    (root / "a.txt").write_bytes(b"TEST-ONLY a")
    (root / "b.txt").write_bytes(b"TEST-ONLY b")
    return root


@pytest.fixture
def settings_for(import_root, tmp_path):
    return dataclasses.replace(load_settings(), import_roots=(import_root,),
                               data_root=tmp_path / "data")


@pytest.fixture
def store(settings_for):
    return Storage(root=settings_for.data_root)


@pytest.fixture
def queued_job(db, store, settings_for, import_root):
    case_id = factories.create_case(db)
    created = imports.create_intake(
        db, store, case_id=case_id, source_path=str(import_root),
        source_label="TEST-ONLY", request_key="req-1", settings=settings_for,
    )
    return created, case_id


class _StopWorker(Exception):
    """Sentinel used to end a resident worker in tests."""


def _set_maintenance(active: bool, reason: str = "test") -> None:
    session = get_session_factory()()
    try:
        session.execute(
            text("UPDATE maintenance_state SET active=:active, reason=:reason WHERE id=1"),
            {"active": active, "reason": reason if active else None},
        )
        session.commit()
    finally:
        session.close()


def _job_status(job_id) -> str:
    session = get_session_factory()()
    try:
        return session.get(models.Job, job_id).status
    finally:
        session.close()


def _job_attempt(job_id) -> int:
    session = get_session_factory()()
    try:
        return session.get(models.Job, job_id).attempt
    finally:
        session.close()


def _material_count(case_id) -> int:
    session = get_session_factory()()
    try:
        return len(session.execute(
            select(models.Material).where(models.Material.case_id == case_id)
        ).scalars().all())
    finally:
        session.close()


def _item_statuses(intake_id) -> list[str]:
    session = get_session_factory()()
    try:
        return list(session.execute(
            select(models.IntakeItem.status).where(models.IntakeItem.intake_id == intake_id)
            .order_by(models.IntakeItem.relative_source)
        ).scalars().all())
    finally:
        session.close()


def _wait_for(predicate, timeout: float = 10.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return predicate()


def _start_resident_worker(monkeypatch, store, stop_event, *, fault_inject=None) -> threading.Thread:
    """Run ``run_worker(once=False)`` in a thread that stops on ``stop_event``."""
    thread_box: list[threading.Thread | None] = [None]

    def sleep(seconds):
        if stop_event.is_set() and threading.current_thread() is thread_box[0]:
            raise _StopWorker
        time.sleep(seconds)

    monkeypatch.setattr(worker, "time", types.SimpleNamespace(sleep=sleep))

    def run():
        try:
            worker.run_worker(get_engine(), store, once=False, poll_seconds=0.01,
                              fault_inject=fault_inject)
        except _StopWorker:
            pass

    thread = threading.Thread(target=run, daemon=True)
    thread_box[0] = thread
    thread.start()
    return thread


def test_second_worker_exits_without_processing(db, store, queued_job):
    created, _ = queued_job
    engine = get_engine()
    lock = worker.try_acquire_worker_lock(engine)
    assert lock is not None
    try:
        assert worker.run_worker(engine, store, once=True) == 0
        assert db.get(models.Job, created.job_id).status == "queued"
    finally:
        worker.release_worker_lock(lock)
    # The import job queues one parse job per material, so more than one job runs.
    assert worker.run_worker(engine, store, once=True) >= 1
    assert db.get(models.Job, created.job_id).status == "succeeded"


def test_running_job_is_recovered_and_completed(db, store, queued_job):
    created, case_id = queued_job
    db.execute(text("UPDATE jobs SET status='running' WHERE id=:id"), {"id": created.job_id})
    db.execute(text("UPDATE intake_items SET status='copying' WHERE intake_id=:id"),
               {"id": created.intake_id})
    db.commit()
    assert worker.run_worker(get_engine(), store, once=True) >= 1
    job = db.get(models.Job, created.job_id)
    assert job.status == "succeeded" and job.completed_units == 2
    assert db.execute(select(models.Material).where(models.Material.case_id == case_id)).scalars().all().__len__() == 2


def test_crash_mid_job_then_worker_resumes(db, store, queued_job):
    created, case_id = queued_job
    calls = {"n": 0}

    def fail_first(stage):
        if stage == "copying":
            calls["n"] += 1
            if calls["n"] == 1:
                raise RuntimeError("simulated crash")

    with pytest.raises(RuntimeError):
        imports.process_import_job(get_session_factory(), store, created.job_id, fault_inject=fail_first)
    assert db.get(models.Job, created.job_id).status == "running"
    assert worker.run_worker(get_engine(), store, once=True) >= 1
    assert db.get(models.Job, created.job_id).status == "succeeded"
    assert len(db.execute(select(models.Material).where(models.Material.case_id == case_id)).scalars().all()) == 2


def test_maintenance_flag_rejects_new_writes(db, store, settings_for, import_root):
    case_id = factories.create_case(db)
    built = factories.build_material(db, case_id=case_id)
    db.execute(text("UPDATE maintenance_state SET active=true, reason='test' WHERE id=1"))
    db.commit()
    with pytest.raises(WorkbenchError) as exc:
        imports.create_intake(db, store, case_id=case_id, source_path=str(import_root),
                              source_label="TEST-ONLY", request_key="m", settings=settings_for)
    assert exc.value.code == ErrorCode.MAINTENANCE
    db.rollback()
    with pytest.raises(WorkbenchError) as exc:
        materials.update_classification(db, case_id=case_id, material_id=built["material_id"],
                                        category="x", expected_revision=0)
    assert exc.value.code == ErrorCode.MAINTENANCE
    db.rollback()
    db.execute(text("UPDATE maintenance_state SET active=false, reason=NULL WHERE id=1"))
    db.commit()


def test_failed_job_can_be_retried_with_same_id(db, store, settings_for, import_root, monkeypatch):
    case_id = factories.create_case(db)
    created = imports.create_intake(db, store, case_id=case_id, source_path=str(import_root),
                                    source_label="TEST-ONLY", request_key="retry", settings=settings_for)
    original = Storage.stage_path

    def broken(self, source, original_name=None, operation_id=None, max_bytes=None):
        raise WorkbenchError(ErrorCode.CONFLICT, "simulated conflict")

    monkeypatch.setattr(Storage, "stage_path", broken)
    assert worker.run_worker(get_engine(), store, once=True) >= 1
    assert db.get(models.Job, created.job_id).status == "failed"
    status = jobs.get_job_status(db, case_id=case_id, job_id=created.job_id)
    assert status.status.value == "failed" and len(status.errors) == 2
    assert {error.error_code for error in status.errors} == {"conflict"}
    monkeypatch.setattr(Storage, "stage_path", original)
    retried = jobs.retry_job(db, case_id=case_id, job_id=created.job_id)
    assert retried.id == created.job_id and retried.status == "queued"
    assert worker.run_worker(get_engine(), store, once=True) >= 1
    db.expire_all()
    assert db.get(models.Job, created.job_id).status == "succeeded"
    assert db.get(models.Job, created.job_id).attempt >= 2
    assert len(db.execute(select(models.Material).where(models.Material.case_id == case_id)).scalars().all()) == 2


def test_one_failing_job_does_not_block_next(db, store, settings_for, import_root):
    case_id = factories.create_case(db)
    bad = models.Job(id=uuid.uuid4(), case_id=case_id, kind="bogus", target_id=uuid.uuid4(),
                     status="queued", total_units=0)
    db.add(bad)
    db.commit()
    created = imports.create_intake(db, store, case_id=case_id, source_path=str(import_root),
                                    source_label="TEST-ONLY", request_key="after", settings=settings_for)
    assert worker.run_worker(get_engine(), store, once=True) >= 2
    assert db.get(models.Job, bad.id).status == "failed"
    assert db.get(models.Job, created.job_id).status == "succeeded"


def test_claim_next_job_marks_running(db, store, queued_job):
    created, _ = queued_job
    session = db
    claimed = worker.claim_next_job(session)
    assert claimed.id == created.job_id and claimed.status == "running" and claimed.attempt == 1
    assert worker.claim_next_job(session) is None


def test_startup_recovery_waits_out_maintenance_before_requeueing(
    db, store, queued_job, monkeypatch
):
    """Start-up recovery must not requeue a crashed job under the backup lock."""
    created, case_id = queued_job
    db.execute(text("UPDATE jobs SET status='running' WHERE id=:id"), {"id": created.job_id})
    db.commit()
    _set_maintenance(True)
    attempted = threading.Event()
    original = worker.recover_interrupted_jobs

    def recover_spy(session):
        attempted.set()
        return original(session)

    monkeypatch.setattr(worker, "recover_interrupted_jobs", recover_spy)
    stop = threading.Event()
    thread = _start_resident_worker(monkeypatch, store, stop)
    try:
        assert attempted.wait(5), "worker never attempted recovery"
        time.sleep(0.3)
        # Still running: recovery deferred rather than written under the lock.
        assert _job_status(created.job_id) == "running"
        assert _material_count(case_id) == 0
        assert thread.is_alive()
        _set_maintenance(False)
        assert _wait_for(lambda: _job_status(created.job_id) == "succeeded")
    finally:
        stop.set()
        thread.join(5)
        _set_maintenance(False)
    assert not thread.is_alive()
    assert _material_count(case_id) == 2


def test_claim_gate_keeps_resident_worker_and_resumes(
    db, store, settings_for, import_root, monkeypatch
):
    """A backup that opens while the worker is about to claim must not exit it."""
    case_id = factories.create_case(db)
    created = imports.create_intake(
        db, store, case_id=case_id, source_path=str(import_root),
        source_label="TEST-ONLY", request_key="maint-claim", settings=settings_for,
    )
    entered = threading.Event()
    release = threading.Event()
    gate = {"armed": True}
    real_claim = worker.claim_next_job

    def claim_spy(session):
        if gate["armed"]:
            gate["armed"] = False
            entered.set()
            assert release.wait(5)
        return real_claim(session)

    monkeypatch.setattr(worker, "claim_next_job", claim_spy)
    stop = threading.Event()
    thread = _start_resident_worker(monkeypatch, store, stop)
    try:
        assert entered.wait(5), "worker did not reach the claim"
        _set_maintenance(True)  # backup starts exactly at the claim boundary
        release.set()
        time.sleep(0.3)
        # No business write: the job stays queued, items pending, nothing copied.
        assert _job_status(created.job_id) == "queued"
        assert _item_statuses(created.intake_id) == ["pending", "pending"]
        assert _material_count(case_id) == 0
        assert thread.is_alive()
        _set_maintenance(False)
        assert _wait_for(lambda: _job_status(created.job_id) == "succeeded")
    finally:
        stop.set()
        thread.join(5)
        _set_maintenance(False)
    assert not thread.is_alive()
    assert _material_count(case_id) == 2


def test_claimed_job_stays_running_until_maintenance_clears(
    db, store, settings_for, import_root, monkeypatch
):
    """A claimed job interrupted by a backup is requeued only after it clears."""
    case_id = factories.create_case(db)
    created = imports.create_intake(
        db, store, case_id=case_id, source_path=str(import_root),
        source_label="TEST-ONLY", request_key="maint-process", settings=settings_for,
    )
    interrupted = threading.Event()
    fired = {"done": False}

    def fault(stage):
        if stage == "copying" and not fired["done"]:
            fired["done"] = True
            _set_maintenance(True)
            interrupted.set()
            raise WorkbenchError(ErrorCode.MAINTENANCE, "备份开始，暂停导入")

    stop = threading.Event()
    thread = _start_resident_worker(monkeypatch, store, stop, fault_inject=fault)
    try:
        assert interrupted.wait(5)
        time.sleep(0.3)
        # The backup lock forbids the status write, so the job is not yet
        # requeued and no material was published.
        assert _job_status(created.job_id) == "running"
        assert _item_statuses(created.intake_id) == ["copying", "pending"]
        assert _material_count(case_id) == 0
        assert thread.is_alive()
        _set_maintenance(False)
        assert _wait_for(lambda: _job_status(created.job_id) == "succeeded")
    finally:
        stop.set()
        thread.join(5)
        _set_maintenance(False)
    assert not thread.is_alive()
    assert _job_attempt(created.job_id) >= 2
    assert _material_count(case_id) == 2


def test_once_worker_exits_at_maintenance_gate_without_writing(db, store, queued_job):
    created, _ = queued_job
    _set_maintenance(True)
    try:
        assert worker.run_worker(get_engine(), store, once=True) == 0
        assert _job_status(created.job_id) == "queued"
        assert _item_statuses(created.intake_id) == ["pending", "pending"]
    finally:
        _set_maintenance(False)
    assert worker.run_worker(get_engine(), store, once=True) >= 1
    assert _job_status(created.job_id) == "succeeded"


def test_once_claimed_job_is_left_for_next_recovery(db, store, settings_for, import_root):
    case_id = factories.create_case(db)
    created = imports.create_intake(
        db, store, case_id=case_id, source_path=str(import_root),
        source_label="TEST-ONLY", request_key="maint-once", settings=settings_for,
    )

    def fault(stage):
        if stage == "copying":
            _set_maintenance(True)
            raise WorkbenchError(ErrorCode.MAINTENANCE, "备份开始，暂停导入")

    try:
        worker.run_worker(get_engine(), store, once=True, fault_inject=fault)
        # A bounded run cannot requeue under the lock: leave it for recovery.
        assert _job_status(created.job_id) == "running"
        assert _material_count(case_id) == 0
    finally:
        _set_maintenance(False)
    assert worker.run_worker(get_engine(), store, once=True) >= 1
    assert _job_status(created.job_id) == "succeeded"
    assert _material_count(case_id) == 2


def test_non_maintenance_error_still_propagates(db, store, queued_job, monkeypatch):
    def boom(factory, storage, job, fault_inject=None):
        raise WorkbenchError(ErrorCode.INTERNAL_ERROR, "boom")

    monkeypatch.setattr(worker, "process_job", boom)
    with pytest.raises(WorkbenchError) as exc:
        worker.run_worker(get_engine(), store, once=True)
    assert exc.value.code == ErrorCode.INTERNAL_ERROR
