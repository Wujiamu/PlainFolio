"""Backup and restore with a persistent maintenance flag.

Order is fixed and must not be reordered:
  set maintenance flag -> refuse new writes -> take exclusive lock (waits for
  running writers) -> pg_dump -> copy managed files with hash verification ->
  write manifest -> mark complete -> clear maintenance.

A backup is never "successful" because pg_dump returned 0; the manifest must be
complete and every copied file must re-verify.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath, PureWindowsPath

from sqlalchemy import select, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from . import audit, models
from .config import _is_windows, pg_env, resolve_pg_bin
from .db import MAINTENANCE_KEY, get_engine
from .errors import ErrorCode, WorkbenchError
from .storage import hash_file

# The manifest used to carry a hard-coded "0002" long after the schema had moved
# to 0003, so it could not identify the migration state of the dump it described.
# The revision is read from the database being backed up instead.
APP_VERSION = "0.1.1"
MANIFEST_NAME = "manifest.json"
INCOMPLETE_NAME = "INCOMPLETE"
DB_DUMP_NAME = "database.dump"
FILES_DIR = "files"
RESTORE_LOCK_KEY = 0x4C574252
RESTORE_OWNER_KEY = 0x4C574253
REQUIRED_MANIFEST_KEYS = {"schema_version", "app_version", "created_at", "database",
                          "files", "complete"}


def _schema_revision(session) -> str:
    """Return the alembic revision actually applied to this database."""
    try:
        value = session.execute(text("SELECT version_num FROM alembic_version")).scalar_one_or_none()
    except Exception:  # table missing on a database that was never migrated
        return "unknown"
    return value or "unknown"


@dataclass
class BackupResult:
    destination: Path
    database_sha256: str
    file_count: int
    total_bytes: int
    complete: bool


def _utcnow() -> str:
    return datetime.now(timezone.utc).isoformat()


def _sha256_path(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def _ensure_destination_outside_data(destination: Path, data_root: Path) -> Path:
    destination = destination.expanduser().resolve()
    data_root = data_root.expanduser().resolve()
    try:
        destination.relative_to(data_root)
    except ValueError:
        pass
    else:
        raise WorkbenchError(ErrorCode.INVALID_PATH,
                             "备份目的地不得位于 DATA_ROOT 之内",
                             {"destination": str(destination), "data_root": str(data_root)})
    if destination.exists() and any(destination.iterdir()):
        raise WorkbenchError(ErrorCode.CONFLICT, "备份目的地必须为空目录",
                             {"destination": str(destination)})
    return destination


def _claim_backup_maintenance(session: Session) -> str:
    reason = f"backup in progress ({uuid.uuid4()})"
    claimed = session.execute(
        text("INSERT INTO maintenance_state (id, active, reason) VALUES (1, true, :reason) "
             "ON CONFLICT (id) DO UPDATE SET active = true, reason = :reason, "
             "updated_at = now() WHERE NOT maintenance_state.active RETURNING id"),
        {"reason": reason},
    ).scalar_one_or_none()
    session.commit()
    if claimed is None:
        raise WorkbenchError(ErrorCode.MAINTENANCE, "系统已有维护任务，稍后再备份")
    return reason


def take_exclusive_lock(session: Session, *, timeout_ms: int = 60000) -> None:
    """Wait for in-flight writers to leave the shared lock, then hold it exclusively."""
    # SET does not accept a bind parameter for the value; the integer is validated
    # here so no caller-supplied text reaches the statement.
    session.execute(text(f"SET LOCAL lock_timeout = {int(timeout_ms)}"))
    try:
        session.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": MAINTENANCE_KEY})
    except Exception as exc:  # noqa: BLE001 - surfaced as a maintenance error
        session.rollback()
        raise WorkbenchError(ErrorCode.MAINTENANCE, "无法取得排他锁，仍有写入在进行",
                             {"error": type(exc).__name__})


def _pg_tool(name: str, pg_bin: str | None) -> str:
    resolved = resolve_pg_bin(pg_bin)
    tool = shutil.which(name, path=str(resolved)) if resolved else shutil.which(name)
    if not tool:
        raise WorkbenchError(ErrorCode.DEPENDENCY_MISSING, f"找不到 {name}",
                             {"pg_bin": str(resolved) if resolved else (pg_bin or "")})
    return tool


def _pg_dump(database_url: str, target: Path, pg_bin: str | None = None) -> None:
    pg_dump = _pg_tool("pg_dump", pg_bin)
    kwargs = {"creationflags": subprocess.CREATE_NO_WINDOW} if _is_windows() else {}
    result = subprocess.run(
        [pg_dump, "--format=custom", "--no-owner", "--no-acl", "--file", str(target),
         database_url],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        env=pg_env(), **kwargs,
    )
    if result.returncode != 0:
        target.unlink(missing_ok=True)
        raise WorkbenchError(ErrorCode.INTERNAL_ERROR, "pg_dump 失败",
                             {"stderr": result.stderr[-2000:]})


def create_backup(session: Session, storage, destination: Path, *,
                  database_url: str, pg_bin: str | None = None) -> BackupResult:
    """Full backup: database dump plus every referenced managed file."""
    destination = _ensure_destination_outside_data(destination, storage.root)
    reason = _claim_backup_maintenance(session)
    try:
        destination = _ensure_destination_outside_data(destination, storage.root)
        destination.mkdir(parents=True, exist_ok=True, mode=0o700)
        marker = destination / INCOMPLETE_NAME
        with marker.open("x", encoding="utf-8") as handle:
            handle.write(f"started_at={_utcnow()}\n")
        take_exclusive_lock(session)
        dump_path = destination / DB_DUMP_NAME
        _pg_dump(database_url, dump_path, pg_bin)

        files_root = destination / FILES_DIR
        files_root.mkdir(parents=True, exist_ok=True, mode=0o700)
        entries: list[dict] = []
        total_bytes = 0
        object_rows = session.execute(select(models.StoredObject)).scalars().all()
        analysis_rows = session.execute(select(models.AnalysisVersion)).scalars().all()
        working_rows = session.execute(select(models.WorkingCopy)).scalars().all()
        sources: list[tuple[str, str | None, int | None]] = []
        for stored in object_rows:
            sources.append((stored.relative_path, stored.sha256, stored.size))
        for version in analysis_rows:
            sources.append((version.relative_path, version.sha256, 0))
        # Working copies carry no recorded hash: they are user-editable drafts, so
        # they are copied as-is and only checked for stability during the copy.
        for working in working_rows:
            sources.append((working.relative_path, None, None))
        seen: set[str] = set()
        for relative, expected_sha, expected_size in sources:
            if relative in seen:
                continue
            seen.add(relative)
            source = storage.managed_path(relative)
            if not source.is_file():
                raise WorkbenchError(ErrorCode.INTEGRITY_ERROR, "受管文件缺失，备份中止",
                                     {"relative_path": relative})
            before_sha, before_size = hash_file(source)
            if expected_sha and before_sha != expected_sha:
                raise WorkbenchError(
                    ErrorCode.INTEGRITY_ERROR, "文件与登记哈希不符，备份中止",
                    {"relative_path": relative, "expected": expected_sha, "actual": before_sha})
            target = files_root / relative
            target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            shutil.copy2(source, target)
            after_sha, after_size = hash_file(target)
            # The source may be edited by external software between the two reads.
            reread_sha, _reread_size = hash_file(source)
            if after_sha != before_sha or after_size != before_size or reread_sha != before_sha:
                raise WorkbenchError(
                    ErrorCode.CONFLICT, "源文件在备份期间发生变化，本次备份失败",
                    {"relative_path": relative})
            entries.append({"relative_path": relative, "size": after_size,
                            "sha256": after_sha})
            total_bytes += after_size

        database_sha = _sha256_path(dump_path)
        manifest = {
            "schema_version": _schema_revision(session),
            "app_version": APP_VERSION,
            "created_at": _utcnow(),
            "database": {"file": DB_DUMP_NAME, "sha256": database_sha,
                         "size": dump_path.stat().st_size},
            "files": entries,
            "complete": True,
        }
        (destination / MANIFEST_NAME).write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
        marker.unlink(missing_ok=True)
        # Recorded after the manifest is durable: an audit row for a backup that
        # never completed would be misleading.
        audit.record(session, operation="backup.create", target_type="backup",
                     target_id=database_sha, commit=True)
        return BackupResult(destination=destination, database_sha256=database_sha,
                            file_count=len(entries), total_bytes=total_bytes, complete=True)
    finally:
        session.rollback()
        session.execute(text(
            "UPDATE maintenance_state SET active = false, reason = NULL, updated_at = now() "
            "WHERE id = 1 AND reason = :reason"
        ), {"reason": reason})
        session.commit()


def clear_maintenance(session: Session) -> None:
    """Explicit operator action after a crashed backup; never automatic."""
    take_exclusive_lock(session)
    session.execute(text(
        "UPDATE maintenance_state SET active = false, reason = NULL, updated_at = now() WHERE id = 1"
    ))
    session.commit()


def _load_manifest(destination: Path) -> dict:
    manifest_path = destination / MANIFEST_NAME
    if not manifest_path.is_file():
        raise WorkbenchError(ErrorCode.NOT_FOUND, "备份清单不存在",
                             {"destination": str(destination)})
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except ValueError:
        raise WorkbenchError(ErrorCode.INTEGRITY_ERROR, "备份清单不是合法 JSON")
    if not REQUIRED_MANIFEST_KEYS <= set(manifest):
        raise WorkbenchError(ErrorCode.INTEGRITY_ERROR, "备份清单缺少必需字段",
                             {"missing": sorted(REQUIRED_MANIFEST_KEYS - set(manifest))})
    if not manifest.get("complete"):
        raise WorkbenchError(ErrorCode.INTEGRITY_ERROR, "备份未标记完成，不可恢复")
    return manifest


def verify_backup(destination: Path) -> dict:
    """Check the manifest, every file hash and the dump hash; read-only."""
    destination = destination.expanduser().resolve()
    manifest = _load_manifest(destination)
    # A directory that still carries the INCOMPLETE marker is not a finished
    # backup, even if a hand-edited manifest says complete.  Refuse to restore
    # from it rather than silently accepting a half-written snapshot.
    if (destination / INCOMPLETE_NAME).exists():
        raise WorkbenchError(ErrorCode.INTEGRITY_ERROR, "备份仍带 INCOMPLETE 标记，不可恢复",
                             {"destination": str(destination)})
    dump = destination / manifest["database"]["file"]
    if not dump.is_file():
        raise WorkbenchError(ErrorCode.INTEGRITY_ERROR, "数据库备份文件缺失")
    actual = _sha256_path(dump)
    if actual != manifest["database"]["sha256"]:
        raise WorkbenchError(ErrorCode.INTEGRITY_ERROR, "数据库备份哈希不符",
                             {"expected": manifest["database"]["sha256"], "actual": actual})
    files_root = (destination / FILES_DIR).resolve()
    for entry in manifest["files"]:
        relative = entry["relative_path"]
        pure = PurePosixPath(relative)
        if (not relative or "\\" in relative or pure.is_absolute()
                or PureWindowsPath(relative).is_absolute()
                or any(part in ("", ".", "..") or ":" in part for part in pure.parts)):
            raise WorkbenchError(ErrorCode.INVALID_PATH, "备份清单包含越界路径",
                                 {"relative_path": relative})
        path = files_root / relative
        if not path.resolve(strict=False).is_relative_to(files_root):
            raise WorkbenchError(ErrorCode.INVALID_PATH, "备份清单包含越界路径",
                                 {"relative_path": relative})
        if not path.is_file():
            raise WorkbenchError(ErrorCode.INTEGRITY_ERROR, "备份文件缺失",
                                 {"relative_path": relative})
        digest, size = hash_file(path)
        if digest != entry["sha256"] or size != entry["size"]:
            raise WorkbenchError(ErrorCode.INTEGRITY_ERROR, "备份文件哈希不符",
                                 {"relative_path": relative})
    return manifest


def restore_backup(destination: Path, *, data_root: Path, database_url: str,
                   migration_url: str | None = None,
                   pg_bin: str | None = None) -> dict:
    """Restore into an empty database and an empty DATA_ROOT; never clears targets.

    ``migration_url`` is the role that may create schema objects.  The restored
    database must still be reachable through ``database_url`` (the application
    role) because the grants, the job requeue and the audit row all land there.
    When ``migration_url`` is omitted the caller has already supplied a migrator
    URL as ``database_url`` (older callers).
    """
    destination = destination.expanduser().resolve()
    data_root = data_root.expanduser().resolve()
    execute_url = migration_url or database_url
    if not database_url or not execute_url:
        raise WorkbenchError(ErrorCode.INVALID_INPUT, "数据库 URL 未配置")
    if migration_url is not None:
        _assert_same_database(database_url, migration_url)
    manifest = verify_backup(destination)
    _pg_tool("psql", pg_bin)
    with _lock_restore_target(execute_url):
        return _restore_verified_backup(destination, manifest, data_root, execute_url, pg_bin)


@contextmanager
def _lock_restore_target(database_url: str):
    import psycopg

    with psycopg.connect(database_url, autocommit=True) as connection:
        acquired = connection.execute(
            "SELECT pg_try_advisory_lock(%s)", (RESTORE_OWNER_KEY,)
        ).fetchone()[0]
        if not acquired:
            raise WorkbenchError(ErrorCode.CONFLICT, "目标数据库已有恢复任务")
        yield


def _restore_verified_backup(destination: Path, manifest: dict, data_root: Path,
                             execute_url: str, pg_bin: str | None) -> dict:
    if data_root.exists() and any(data_root.iterdir()):
        raise WorkbenchError(ErrorCode.CONFLICT, "DATA_ROOT 非空，拒绝恢复",
                             {"data_root": str(data_root)})
    if not _database_is_empty(execute_url, pg_bin):
        raise WorkbenchError(ErrorCode.CONFLICT, "目标数据库非空，拒绝恢复")
    # The dump is taken with --no-acl, so the role must exist before the
    # transaction tries to grant to it.  Checking first leaves the empty target
    # untouched instead of failing halfway through.
    _require_app_role(execute_url)

    staging, created_dirs = _prepare_staging(data_root)
    try:
        _copy_manifest_files(destination, staging, manifest)
    except BaseException:
        # Nothing touched the database yet: the staged tree is provably unreferenced.
        _discard_staging(staging, created_dirs)
        raise
    try:
        _pg_restore(destination / manifest["database"]["file"], execute_url, pg_bin)
    except _RestoreInterruptedError as exc:
        raise _staged_restore_error(
            "恢复执行被中断，事务结果待核对", staging, data_root,
            {"error": type(exc.__cause__).__name__ if exc.__cause__ else str(exc)}
        ) from exc
    except _RestoreExecutionError as exc:
        # psql reported failure *after* the transaction had started.  A dropped
        # connection at COMMIT is indistinguishable from a plain SQL error by
        # exit code alone, and the transaction may already be committed.  Files
        # are therefore reclaimed only when a fresh connection proves the target
        # is still empty; otherwise they are kept because the database may now
        # reference them.
        try:
            still_empty = _database_is_empty(execute_url, pg_bin)
        except Exception as probe_exc:  # noqa: BLE001 - cannot determine outcome
            raise _staged_restore_error(
                "恢复命令失败，且无法复查目标数据库以确认事务是否提交",
                staging, data_root,
                {"psql_stderr": exc.details.get("stderr", ""),
                 "probe_error": type(probe_exc).__name__}) from exc
        if still_empty:
            _discard_staging(staging, created_dirs)
            raise WorkbenchError(
                ErrorCode.INTERNAL_ERROR,
                "pg_restore 失败，事务已回滚，目标数据库仍为空，可重试",
                {"stderr": exc.details.get("stderr", "")}) from exc
        raise _staged_restore_error(
            "恢复命令报告失败，但目标数据库已含数据（事务很可能已提交）",
            staging, data_root,
            {"psql_stderr": exc.details.get("stderr", "")}) from exc
    except BaseException:
        # Deterministic failure before any SQL reached the server (missing tool,
        # unreadable dump): the target database is untouched.
        _discard_staging(staging, created_dirs)
        raise
    _promote_staging(staging, data_root)
    return {"restored_files": len(manifest["files"]),
            "schema_version": manifest["schema_version"],
            "database_sha256": manifest["database"]["sha256"]}


class _RestoreExecutionError(WorkbenchError):
    """psql exited non-zero after the restore transaction had already begun."""


class _RestoreInterruptedError(Exception):
    """Execution stopped before psql's exit and the transaction result were known."""


def _staged_restore_error(message: str, staging: Path, data_root: Path,
                          details: dict) -> WorkbenchError:
    """Report a restore whose files stay staged for a human to finish by hand."""
    return WorkbenchError(
        ErrorCode.INTERNAL_ERROR,
        f"{message}；恢复文件保留在暂存目录 {staging}。"
        f"请在恢复进程和事务结束后核对数据库：若确认数据库与本次备份一致，"
        f"把该目录整体移动到 {data_root}；"
        f"若仍为空，删除暂存目录后重试",
        {**details, "staging": str(staging), "data_root": str(data_root)},
    )

APP_ROLE = "lwb_app"


def _connection_target(url: str) -> tuple[str, str | None, int]:
    """Return ``(database, host, port)`` for comparing two connection URLs.

    ``host`` stays ``None`` for a Unix-domain socket.  SQLAlchemy keeps a socket
    directory in the query string, so both URL forms are accepted instead of
    rejecting a valid socket URL for having no TCP host.
    """
    parsed = make_url(url)
    host = parsed.host or parsed.query.get("host") or None
    port = parsed.port
    if port is None and parsed.query.get("port"):
        try:
            port = int(parsed.query["port"])
        except (TypeError, ValueError):
            port = None
    return (parsed.database or "", host, port or 5432)


def _assert_same_database(app_url: str, migration_url: str) -> None:
    """The app role and the migration role must name the same database."""
    app_target = _connection_target(app_url)
    migration_target = _connection_target(migration_url)
    if app_target != migration_target:
        raise WorkbenchError(
            ErrorCode.INVALID_INPUT,
            "应用角色 URL 与迁移 URL 必须指向同一数据库",
            {"app": {"database": app_target[0], "host": app_target[1], "port": app_target[2]},
             "migration": {"database": migration_target[0], "host": migration_target[1],
                           "port": migration_target[2]}},
        )


def _require_app_role(database_url: str) -> None:
    """Fail before any restore work when the application role is missing."""
    import psycopg

    with psycopg.connect(database_url) as connection:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (APP_ROLE,))
            if cursor.fetchone() is None:
                raise WorkbenchError(ErrorCode.DEPENDENCY_MISSING,
                                     "目标集群缺少应用角色，无法恢复权限",
                                     {"role": APP_ROLE})


def _prepare_staging(data_root: Path) -> tuple[Path, list[Path]]:
    """Create a staging tree beside ``data_root`` on the same filesystem.

    Files are never written into the final DATA_ROOT before the database
    transaction commits; the finished tree is promoted with one rename.
    """
    parent = data_root.parent
    created: list[Path] = []
    missing: list[Path] = []
    cursor = parent
    while not cursor.exists():
        missing.append(cursor)
        cursor = cursor.parent
    try:
        for directory in reversed(missing):
            directory.mkdir(mode=0o700)
            created.append(directory)
        staging = Path(tempfile.mkdtemp(prefix=f".{data_root.name}.restore-", dir=str(parent)))
    except BaseException:
        _discard_staging(None, created)
        raise
    return staging, created


def _copy_manifest_files(destination: Path, staging: Path, manifest: dict) -> None:
    files_root = destination / FILES_DIR
    for entry in manifest["files"]:
        source = files_root / entry["relative_path"]
        target = staging / entry["relative_path"]
        target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        shutil.copy2(source, target)
        digest, size = hash_file(target)
        if digest != entry["sha256"] or size != entry["size"]:
            raise WorkbenchError(ErrorCode.INTEGRITY_ERROR, "恢复后回读校验失败",
                                 {"relative_path": entry["relative_path"]})


def _promote_staging(staging: Path, data_root: Path) -> None:
    """Atomically move the verified tree into place once the database committed.

    The database is already restored, so a failure here must keep the staged
    files and name their exact location for a human to finish the move.
    """
    if data_root.exists():
        try:
            data_root.rmdir()
        except OSError as exc:
            raise WorkbenchError(
                ErrorCode.CONFLICT,
                f"数据库已恢复，但 DATA_ROOT 在恢复期间出现内容，文件未落盘；"
                f"恢复文件保留在暂存目录 {staging}，请人工移动到 {data_root}",
                {"data_root": str(data_root), "staging": str(staging),
                 "error": type(exc).__name__}) from exc
    try:
        staging.rename(data_root)
    except OSError as exc:
        raise WorkbenchError(
            ErrorCode.INTERNAL_ERROR,
            f"数据库已恢复，但文件落盘失败；恢复文件保留在暂存目录 {staging}，"
            f"请人工移动到 {data_root}",
            {"staging": str(staging), "data_root": str(data_root),
             "error": type(exc).__name__}) from exc



def _discard_staging(staging: Path | None, created: list[Path]) -> None:
    """Remove only the staging tree and the empty parents this call created."""
    if staging is not None:
        shutil.rmtree(staging, ignore_errors=True)
    for directory in reversed(created):
        try:
            directory.rmdir()
        except OSError:
            break


def _database_is_empty(database_url: str, pg_bin: str | None) -> bool:
    import psycopg

    with psycopg.connect(database_url) as connection:
        with connection.cursor() as cursor:
            cursor.execute("SELECT pg_try_advisory_xact_lock(%s)", (RESTORE_LOCK_KEY,))
            if not cursor.fetchone()[0]:
                raise WorkbenchError(ErrorCode.CONFLICT, "目标数据库仍在执行恢复事务")
            cursor.execute(
                "SELECT count(*) FROM information_schema.tables WHERE table_schema = 'public'"
            )
            # A custom-format dump creates its own schema, so even alembic_version
            # in the target means the restore would collide.
            return cursor.fetchone()[0] == 0


def _pg_restore(dump: Path, database_url: str, pg_bin: str | None) -> None:
    """Restore, grant, requeue and clear maintenance in one PostgreSQL transaction.

    ``pg_restore`` emits the whole dump as SQL; appending the post-restore
    statements and running the file through ``psql --single-transaction`` means
    a failure in *any* statement rolls the database back to empty.  The operator
    can retry instead of finding half a schema, and a failure after the data was
    loaded cannot leave a partially granted database behind.
    """
    started = False
    try:
        with tempfile.TemporaryDirectory(prefix="lwb-restore-") as temp_dir:
            script = Path(temp_dir) / "restore.sql"
            _build_restore_script(dump, script, pg_bin)
            started = True
            _run_restore_script(script, database_url, pg_bin)
    except (_RestoreExecutionError, _RestoreInterruptedError):
        raise
    except WorkbenchError as exc:
        if not started or exc.code == ErrorCode.DEPENDENCY_MISSING:
            raise
        raise _RestoreInterruptedError() from exc
    except BaseException as exc:
        if started:
            raise _RestoreInterruptedError() from exc
        raise


def _build_restore_script(dump: Path, script: Path, pg_bin: str | None) -> None:
    """Emit the dump as SQL and append the grants/state for one transaction."""
    pg_restore = _pg_tool("pg_restore", pg_bin)
    kwargs = {"creationflags": subprocess.CREATE_NO_WINDOW} if _is_windows() else {}
    generated = subprocess.run(
        [pg_restore, "--no-owner", "--no-acl", "--file", str(script), str(dump)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        env=pg_env(), **kwargs,
    )
    if generated.returncode != 0:
        raise WorkbenchError(ErrorCode.INTERNAL_ERROR, "pg_restore 生成 SQL 失败",
                             {"stderr": generated.stderr[-2000:]})
    with script.open("a", encoding="utf-8") as handle:
        # ASCII only: the dump script may use a non-UTF-8 server encoding.
        handle.write("\n-- post-restore grants and state, inside the same transaction\n")
        handle.write(f"GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES "
                     f"IN SCHEMA public TO {APP_ROLE};\n")
        handle.write(f"GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public "
                     f"TO {APP_ROLE};\n")
        handle.write(f"ALTER DEFAULT PRIVILEGES IN SCHEMA public "
                     f"GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO {APP_ROLE};\n")
        handle.write(f"ALTER DEFAULT PRIVILEGES IN SCHEMA public "
                     f"GRANT USAGE, SELECT ON SEQUENCES TO {APP_ROLE};\n")
        handle.write("UPDATE public.jobs SET status='queued' WHERE status='running';\n")
        handle.write("UPDATE public.maintenance_state SET active=false, reason=NULL "
                     "WHERE id=1;\n")


def _run_restore_script(script: Path, database_url: str, pg_bin: str | None) -> None:
    psql = _pg_tool("psql", pg_bin)
    kwargs = {"creationflags": subprocess.CREATE_NO_WINDOW} if _is_windows() else {}
    restored = subprocess.run(
        [psql, "--no-psqlrc", "--single-transaction", "--set", "ON_ERROR_STOP=on",
         "--dbname", database_url,
         "--command", f"SELECT pg_advisory_xact_lock({RESTORE_LOCK_KEY})",
         "--file", str(script)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        env=pg_env(), **kwargs,
    )
    if restored.returncode < 0:
        raise _RestoreInterruptedError(f"psql exit {restored.returncode}")
    if restored.returncode != 0:
        # psql had already begun the transaction, so the outcome is not known
        # here; restore_backup re-checks the target before deciding whether the
        # staged files may be reclaimed.
        raise _RestoreExecutionError(ErrorCode.INTERNAL_ERROR, "pg_restore 失败",
                                     {"stderr": restored.stderr[-2000:]})



def reset_running_jobs(database_url: str) -> int:
    """Restored running jobs are not actually running: requeue them.

    Restore now performs this inside its single transaction; the standalone
    helper is kept for callers that need to repair a database in place.
    """
    import psycopg

    with psycopg.connect(database_url) as connection:
        with connection.cursor() as cursor:
            cursor.execute("UPDATE jobs SET status='queued' WHERE status='running'")
            count = cursor.rowcount
            cursor.execute("UPDATE maintenance_state SET active=false, reason=NULL WHERE id=1")
        connection.commit()
    return count
