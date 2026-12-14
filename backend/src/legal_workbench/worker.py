"""Single-worker execution: advisory worker lock, recovery and dispatch.

Lock order is fixed: maintenance shared lock (per write transaction) ->
worker session lock -> short job/object transactions.  Nothing acquires the
maintenance lock while holding the worker lock in reverse order.
"""
from __future__ import annotations

import time
import uuid
from collections.abc import Callable

from sqlalchemy import select, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from . import imports, jobs, models
from .db import begin_write
from .errors import ErrorCode, WorkbenchError
from .storage import Storage

WORKER_LOCK_KEY = 0x4C57425F  # "LWB_"


def _session_factory(engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(bind=engine, expire_on_commit=False, future=True)


def try_acquire_worker_lock(engine: Engine):
    """Return a connection holding the worker lock, or None when another worker owns it."""
    connection = engine.connect().execution_options(isolation_level="AUTOCOMMIT")
    acquired = connection.execute(text("SELECT pg_try_advisory_lock(:key)"),
                                  {"key": WORKER_LOCK_KEY}).scalar()
    if not acquired:
        connection.close()
        return None
    return connection


def release_worker_lock(connection) -> None:
    connection.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": WORKER_LOCK_KEY})
    connection.close()


def recover_interrupted_jobs(session: Session) -> int:
    """Running jobs are requeued after a crash; completed units remain committed.

    Requeueing is a business write, so it goes through ``begin_write``: while a
    backup holds the maintenance flag this refuses (``MAINTENANCE``) instead of
    mutating ``jobs`` under the exclusive backup lock.
    """
    begin_write(session)
    rows = session.execute(
        select(models.Job).where(models.Job.status == "running")
    ).scalars().all()
    for job in rows:
        job.status = "queued"
    session.commit()
    return len(rows)


def claim_next_job(session: Session) -> models.Job | None:
    job = session.execute(
        select(models.Job).where(models.Job.status == "queued")
        .order_by(models.Job.created_at, models.Job.id)
        .with_for_update(skip_locked=True)
        .limit(1)
    ).scalars().first()
    if job is None:
        return None
    begin_write(session)
    job.status = "running"
    job.attempt += 1
    job.error = None
    session.commit()
    return job


def process_job(session_factory: sessionmaker[Session], storage: Storage, job: models.Job,
                fault_inject: Callable[[str], None] | None = None) -> str:
    if job.kind == "import":
        return imports.process_import_job(session_factory, storage, job.id,
                                          fault_inject=fault_inject).status
    if job.kind == "parse":
        from . import parsing
        return parsing.process_parse_job(session_factory, storage, job.id,
                                         fault_inject=fault_inject)
    session = session_factory()
    try:
        begin_write(session)
        job = session.get(models.Job, job.id)
        job.status = "failed"
        job.error = f"未知任务类型: {job.kind}"
        session.commit()
    finally:
        session.close()
    return "failed"


class _MaintenanceGate:
    """Sentinel: the claim was blocked by an active maintenance (backup) gate."""


_MAINTENANCE = _MaintenanceGate()


def _claim_or_maintenance(
    session_factory: sessionmaker[Session],
) -> models.Job | None | _MaintenanceGate:
    """Claim the next queued job, or report that the maintenance gate blocked us.

    A backup can flip the flag between polls, so a claim attempt legitimately
    fails with ``MAINTENANCE``.  That is a wait, not a fatal worker error.
    """
    session = session_factory()
    try:
        try:
            return claim_next_job(session)
        except WorkbenchError as exc:
            if exc.code != ErrorCode.MAINTENANCE:
                raise
            return _MAINTENANCE
    finally:
        session.close()


def _try_requeue_job(session_factory: sessionmaker[Session], job_id: uuid.UUID) -> bool:
    """Return a claimed job to the queue once the write gate is open.

    Requeueing mutates ``jobs``, so it must pass ``begin_write``.  While a
    backup holds the maintenance flag the gate refuses (``MAINTENANCE``); in
    that case nothing is written and the caller keeps waiting.  Returns True
    when the job is no longer ``running`` (requeued here, already advanced, or
    gone), False when maintenance blocked the write.
    """
    session = session_factory()
    try:
        try:
            begin_write(session)
        except WorkbenchError as exc:
            if exc.code != ErrorCode.MAINTENANCE:
                raise
            session.rollback()
            return False
        current = session.get(models.Job, job_id)
        if current is None or current.status != "running":
            session.rollback()
            return True
        current.status = "queued"
        session.commit()
        return True
    finally:
        session.close()


def _startup_recovery(session_factory: sessionmaker[Session]) -> bool:
    """Requeue crashed jobs and repair unpublished runs, behind the write gate.

    Both steps write, so an active backup must block them rather than let the
    worker mutate ``jobs`` under the exclusive backup lock.  Returns False when
    maintenance is active; the caller waits and retries.
    """
    session = session_factory()
    try:
        try:
            recover_interrupted_jobs(session)
            # Terminal runs that never became the active version cannot be
            # reached by claiming a job: their job is already succeeded.
            from . import parsing
            parsing.repair_unpublished_runs(session)
        except WorkbenchError as exc:
            if exc.code != ErrorCode.MAINTENANCE:
                raise
            session.rollback()
            return False
        return True
    finally:
        session.close()


def run_worker(engine: Engine, storage: Storage, *, once: bool = True,
               poll_seconds: float = 0.5,
               fault_inject: Callable[[str], None] | None = None) -> int:
    """Process queued jobs while holding the exclusive worker lock.

    Returns the number of jobs processed.  A second worker returns 0 at once.
    """
    lock = try_acquire_worker_lock(engine)
    if lock is None:
        return 0
    factory = _session_factory(engine)
    processed = 0
    # A job claimed before a backup started stays ``running`` while the gate is
    # closed; it is requeued as soon as the gate opens so it can resume from its
    # checkpoints.  Track it across poll cycles so it is never left stranded.
    pending_requeue: uuid.UUID | None = None
    try:
        # Startup recovery writes (requeue crashed jobs, republish runs), so it
        # must wait for an active backup instead of mutating under its lock.
        while not _startup_recovery(factory):
            if once:
                return 0
            time.sleep(poll_seconds)
        while True:
            if pending_requeue is not None:
                if _try_requeue_job(factory, pending_requeue):
                    pending_requeue = None
                else:
                    # Gate still closed: wait and retry without claiming anew.
                    time.sleep(poll_seconds)
                    continue
            claimed = _claim_or_maintenance(factory)
            if isinstance(claimed, _MaintenanceGate):
                # A backup owns the gate.  A long-lived worker waits it out in
                # place; a one-shot run keeps its bounded semantics and exits.
                if once:
                    break
                time.sleep(poll_seconds)
                continue
            job = claimed
            if job is None:
                if once:
                    break
                time.sleep(poll_seconds)
                continue
            try:
                process_job(factory, storage, job, fault_inject=fault_inject)
            except WorkbenchError as exc:
                if exc.code != ErrorCode.MAINTENANCE:
                    raise
                # The job was claimed before the backup started.  A bounded run
                # exits and leaves it for the next run's start-up recovery; a
                # resident worker remembers it and requeues behind the write
                # gate on a later poll — never writing jobs under the active
                # maintenance lock, never leaving it stuck in running.
                if once:
                    break
                pending_requeue = job.id
                continue
            processed += 1
            if once:
                # Keep draining queued work in a single invocation.
                continue
    finally:
        release_worker_lock(lock)
    return processed


def main() -> int:
    import argparse
    from .config import load_settings
    from .db import get_engine

    parser = argparse.ArgumentParser(description="Legal Workbench single worker")
    parser.add_argument("--once", action="store_true", help="exit when the queue is empty")
    args = parser.parse_args()
    settings = load_settings()
    engine = get_engine()
    count = run_worker(engine, Storage(settings.data_root), once=args.once)
    print(f"processed_jobs={count}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
