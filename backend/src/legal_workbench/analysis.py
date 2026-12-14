"""Analyses with immutable Markdown versions, source references and review status."""
from __future__ import annotations

import hashlib
import logging
import time
import uuid

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import audit, cases, models
from .db import get_session_factory, update_with_revision
from .errors import ErrorCode, WorkbenchError
from .schemas import (AnalysisSummary, AnalysisVersionSummary, GetAnalysisVersionOutput,
                      ListAnalysesOutput, ListAnalysisVersionsOutput, ReviewAnalysisOutput,
                      ReviewStatus, SaveAnalysisOutput, StatementKind)
from .storage import PublishResult, Storage

logger = logging.getLogger("legal_workbench.analysis")


def _analysis_or_error(session: Session, case_id: uuid.UUID,
                       analysis_id: uuid.UUID) -> models.Analysis:
    analysis = session.get(models.Analysis, analysis_id)
    if analysis is None:
        raise WorkbenchError(ErrorCode.NOT_FOUND, "分析不存在", {"analysis_id": str(analysis_id)})
    if analysis.case_id != case_id:
        raise WorkbenchError(ErrorCode.CASE_MISMATCH, "分析不属于该案件",
                             {"analysis_id": str(analysis_id)})
    return analysis


def _validate_source_refs(session: Session, case_id: uuid.UUID,
                          source_refs: list[uuid.UUID]) -> None:
    for source_ref in source_refs:
        segment = session.get(models.Segment, source_ref)
        if segment is None:
            raise WorkbenchError(ErrorCode.NOT_FOUND, "来源引用不存在",
                                 {"source_ref": str(source_ref)})
        if segment.case_id != case_id:
            raise WorkbenchError(ErrorCode.CASE_MISMATCH, "来源引用不属于该案件",
                                 {"source_ref": str(source_ref)})


def _summary(session: Session, analysis: models.Analysis) -> AnalysisSummary:
    version = (session.get(models.AnalysisVersion, analysis.current_version_id)
               if analysis.current_version_id else None)
    if version is None:
        raise WorkbenchError(ErrorCode.NOT_FOUND, "分析缺少当前版本",
                             {"analysis_id": str(analysis.id)})
    return AnalysisSummary(
        analysis_id=analysis.id, title=analysis.title, revision=analysis.revision,
        current_version_id=version.id, review_status=ReviewStatus(version.review_status),
        created_at=analysis.created_at,
    )


_COMMIT_PROBE_ATTEMPTS = 3
_COMMIT_PROBE_DELAY_SECONDS = 0.2


def _version_row_exists(case_id: uuid.UUID, version_id: uuid.UUID) -> bool:
    """One probe on a *fresh* connection: is our exact version row visible yet?"""
    session = None
    try:
        session = get_session_factory()()
        return session.execute(
            select(models.AnalysisVersion.id)
            .where(models.AnalysisVersion.id == version_id,
                   models.AnalysisVersion.case_id == case_id)
        ).scalar_one_or_none() is not None
    finally:
        if session is not None:
            session.close()


def _commit_landed(case_id: uuid.UUID, version_id: uuid.UUID) -> bool:
    """Did the failed ``commit()`` actually land?

    Only a positive answer is authoritative.  A fresh connection that cannot
    see the row yet may simply be racing a commit that is still finishing (or
    be unable to read at all), so a negative answer is retried a few times and
    then reported as *unknown* — never as "safe to delete".
    """
    for attempt in range(_COMMIT_PROBE_ATTEMPTS):
        try:
            if _version_row_exists(case_id, version_id):
                return True
        except Exception:  # noqa: BLE001 - an unreadable probe is not evidence
            logger.warning("无法独立确认分析版本是否已提交 version_id=%s", version_id)
            return False
        if attempt + 1 < _COMMIT_PROBE_ATTEMPTS:
            time.sleep(_COMMIT_PROBE_DELAY_SECONDS)
    return False


def _safe_rollback(session: Session) -> None:
    """Roll back without ever masking the failure that brought us here."""
    try:
        session.rollback()
    except Exception:  # noqa: BLE001 - the original exception outranks this one
        logger.warning("保存失败后回滚也失败，保留原始异常")


def _remove_own_file(storage: Storage, published: PublishResult) -> None:
    """Delete the file plus its now-empty per-version directory."""
    storage.delete_unpublished(published.relative_path)
    try:
        storage.managed_path(published.relative_path).parent.rmdir()
    except OSError:
        pass


def _save_analysis_version(session: Session, storage: Storage, *, case_id: uuid.UUID,
                           title: str, content: str, statement_kind: StatementKind,
                           source_refs: list[uuid.UUID], analysis_id: uuid.UUID | None,
                           expected_revision: int | None) -> tuple[SaveAnalysisOutput, PublishResult]:
    """Insert the version and publish its file *without* committing.

    The caller owns the transaction so the version, the revision CAS, the
    coverage ledger and both audit rows can share one commit.  If anything
    after the file write fails, only the file this attempt created is removed:
    an existing file (already committed or historical) is never touched.
    """
    if (analysis_id is None) != (expected_revision is None):
        raise WorkbenchError(ErrorCode.INVALID_INPUT,
                             "更新分析必须同时提供 analysis_id 与 expected_revision")
    _validate_source_refs(session, case_id, source_refs)
    cases.lock_case_writable(
        session, case_id, archived_message="案件已归档，分析只读；如需修改请先取消归档"
    )
    version_id = uuid.uuid4()
    relative = storage.analysis_relative(case_id, version_id)
    data = content.encode("utf-8")
    digest = hashlib.sha256(data).hexdigest()
    if analysis_id is None:
        analysis = models.Analysis(id=uuid.uuid4(), case_id=case_id, title=title, revision=0)
        session.add(analysis)
        session.flush()
        revision = 0
    else:
        assert expected_revision is not None  # guaranteed by the pairing check above
        try:
            analysis = _analysis_or_error(session, case_id, analysis_id)
        except WorkbenchError:
            session.rollback()
            raise
        if analysis.revision != expected_revision:
            session.rollback()
            raise WorkbenchError(ErrorCode.CONFLICT, "分析已被修改，请刷新后重试",
                                 {"analysis_id": str(analysis_id),
                                  "expected_revision": expected_revision,
                                  "actual_revision": analysis.revision})
        revision = expected_revision + 1
    published = storage.write_immutable(relative, data)
    try:
        version = models.AnalysisVersion(
            id=version_id, case_id=case_id, analysis_id=analysis.id,
            relative_path=published.relative_path, sha256=digest,
            statement_kind=statement_kind.value, source_refs=[str(ref) for ref in source_refs],
            review_status="pending", content=content,
        )
        session.add(version)
        session.flush()
        if analysis_id is None:
            analysis.current_version_id = version.id
            analysis.title = title
            analysis.revision = 0
        else:
            if not update_with_revision(session, models.Analysis, analysis.id, expected_revision,
                                        title=title, current_version_id=version.id):
                session.rollback()
                raise WorkbenchError(ErrorCode.CONFLICT, "分析已被修改，请刷新后重试",
                                     {"analysis_id": str(analysis_id)})
            revision = expected_revision + 1
        audit.record(session, operation="analysis.save", target_type="analysis_version",
                     target_id=version.id, case_id=case_id)
        session.flush()
    except BaseException:
        _remove_own_file(storage, published)
        raise
    return (SaveAnalysisOutput(analysis_id=analysis.id, version_id=version.id,
                               revision=revision), published)


def _commit_or_settle(session: Session, storage: Storage, published: PublishResult,
                      output: SaveAnalysisOutput, *, case_id: uuid.UUID) -> bool:
    """Commit, and settle the one genuinely ambiguous outcome.

    Returns ``True`` when the version is committed (either the commit returned or
    a fresh connection later sees our exact ``version_id``).  Raises the original
    exception for a definite pre-commit failure, and a "result undecided" error
    when the commit raised and no independent read could confirm it.
    """
    try:
        session.commit()
    except BaseException as exc:
        _safe_rollback(session)
        if _commit_landed(case_id, output.version_id):
            # The commit did land; the error was only a lost confirmation.
            logger.warning("提交已落库但确认丢失，按成功返回 version_id=%s", output.version_id)
            return True
        logger.warning("保存结果未决，保留正文文件 version_id=%s path=%s",
                       output.version_id, published.relative_path)
        raise WorkbenchError(
            ErrorCode.INTERNAL_ERROR,
            "保存结果未决：数据库未确认本次分析是否已提交，正文文件已保留。"
            "请先查看该分析当前版本，确认未提交后再重试。",
            {"analysis_id": str(output.analysis_id), "version_id": str(output.version_id),
             "committed": "unknown"},
        ) from exc
    return True


def save_analysis(session: Session, storage: Storage, *, case_id: uuid.UUID, title: str,
                  content: str, statement_kind: StatementKind,
                  source_refs: list[uuid.UUID], analysis_id: uuid.UUID | None = None,
                  expected_revision: int | None = None) -> SaveAnalysisOutput:
    """Save one immutable version and commit it (HTTP/CLI behaviour unchanged)."""
    published: PublishResult | None = None
    try:
        output, published = _save_analysis_version(
            session, storage, case_id=case_id, title=title, content=content,
            statement_kind=statement_kind, source_refs=source_refs,
            analysis_id=analysis_id, expected_revision=expected_revision)
    except BaseException:
        _safe_rollback(session)
        raise
    _commit_or_settle(session, storage, published, output, case_id=case_id)
    return output


def save_analysis_with_coverage(session: Session, storage: Storage, *, case_id: uuid.UUID,
                                title: str, content: str, statement_kind: StatementKind,
                                source_refs: list[uuid.UUID],
                                analysis_id: uuid.UUID | None = None,
                                expected_revision: int | None = None,
                                actor: str = "agent") -> SaveAnalysisOutput:
    """Save an MCP analysis version together with its reading-coverage ledger.

    MCP used to commit the version first and then write the ledger, so a ledger
    failure left a committed analysis with no draft.  Version, revision, ledger
    and both audit rows now share one commit.

    On a definite pre-commit failure the consumed read trace is restored and this
    attempt's own file is removed.  A commit that raised but could not be
    confirmed is *not* treated as a failure to undo: the reads stay consumed
    (they belong to that attempt, not to the next save) and the file is kept.
    """
    from . import coverage_ledger

    published: PublishResult | None = None
    observed: dict[uuid.UUID, coverage_ledger.ReadTrace] | None = None
    try:
        output, published = _save_analysis_version(
            session, storage, case_id=case_id, title=title, content=content,
            statement_kind=statement_kind, source_refs=source_refs,
            analysis_id=analysis_id, expected_revision=expected_revision)
        observed = coverage_ledger.consume_reads(case_id)
        coverage_ledger.record_ledger_for_version(
            session, case_id=case_id, analysis_version_id=output.version_id,
            actor=actor, observed_reads=observed, commit=False)
    except BaseException:
        # Nothing was committed yet: undo the consumption and this attempt's file.
        _safe_rollback(session)
        if observed is not None:
            coverage_ledger.restore_reads(case_id, observed)
        if published is not None:
            _remove_own_file(storage, published)
        raise

    _commit_or_settle(session, storage, published, output, case_id=case_id)
    return output


def review_analysis(session: Session, *, case_id: uuid.UUID, analysis_id: uuid.UUID,
                    version_id: uuid.UUID, expected_revision: int,
                    review_status: ReviewStatus) -> ReviewAnalysisOutput:
    analysis = _analysis_or_error(session, case_id, analysis_id)
    version = session.get(models.AnalysisVersion, version_id)
    if version is None or version.analysis_id != analysis_id or version.case_id != case_id:
        raise WorkbenchError(ErrorCode.NOT_FOUND, "分析版本不存在或不属于该分析",
                             {"version_id": str(version_id)})
    cases.lock_case_writable(
        session, case_id, archived_message="案件已归档，分析只读；如需修改请先取消归档"
    )
    if not update_with_revision(session, models.Analysis, analysis.id, expected_revision):
        session.rollback()
        raise WorkbenchError(ErrorCode.CONFLICT, "分析已被修改，请刷新后重试",
                             {"analysis_id": str(analysis_id)})
    version.review_status = review_status.value
    audit.record(session, operation="analysis.review", target_type="analysis_version",
                 target_id=version.id, case_id=case_id)
    session.commit()
    updated = session.get(models.Analysis, analysis_id)
    return ReviewAnalysisOutput(revision=updated.revision, review_status=review_status)


def list_analyses(session: Session, *, case_id: uuid.UUID, offset: int = 0,
                  limit: int = 50) -> ListAnalysesOutput:
    if session.get(models.Case, case_id) is None:
        raise WorkbenchError(ErrorCode.NOT_FOUND, "案件不存在", {"case_id": str(case_id)})
    total = session.execute(
        select(func.count()).select_from(models.Analysis)
        .where(models.Analysis.case_id == case_id)
    ).scalar_one()
    rows = session.execute(
        select(models.Analysis).where(models.Analysis.case_id == case_id)
        .order_by(models.Analysis.created_at, models.Analysis.id)
        .offset(offset).limit(limit)
    ).scalars().all()
    return ListAnalysesOutput(items=[_summary(session, row) for row in rows],
                              offset=offset, limit=limit, total=total)


def get_analysis(session: Session, *, case_id: uuid.UUID,
                 analysis_id: uuid.UUID) -> AnalysisSummary:
    return _summary(session, _analysis_or_error(session, case_id, analysis_id))


def list_analysis_versions(session: Session, *, case_id: uuid.UUID, analysis_id: uuid.UUID,
                           offset: int = 0, limit: int = 50) -> ListAnalysisVersionsOutput:
    _analysis_or_error(session, case_id, analysis_id)
    total = session.execute(
        select(func.count()).select_from(models.AnalysisVersion)
        .where(models.AnalysisVersion.analysis_id == analysis_id)
    ).scalar_one()
    rows = session.execute(
        select(models.AnalysisVersion)
        .where(models.AnalysisVersion.analysis_id == analysis_id)
        .order_by(models.AnalysisVersion.created_at, models.AnalysisVersion.id)
        .offset(offset).limit(limit)
    ).scalars().all()
    return ListAnalysisVersionsOutput(
        items=[AnalysisVersionSummary(version_id=row.id,
                                      statement_kind=StatementKind(row.statement_kind),
                                      review_status=ReviewStatus(row.review_status),
                                      created_at=row.created_at)
               for row in rows],
        offset=offset, limit=limit, total=total,
    )


def get_analysis_version(session: Session, *, case_id: uuid.UUID, analysis_id: uuid.UUID,
                         version_id: uuid.UUID) -> GetAnalysisVersionOutput:
    pair = session.execute(
        select(models.Analysis, models.AnalysisVersion).outerjoin(
            models.AnalysisVersion,
            (models.AnalysisVersion.id == version_id)
            & (models.AnalysisVersion.analysis_id == models.Analysis.id)
            & (models.AnalysisVersion.case_id == models.Analysis.case_id),
        ).where(models.Analysis.id == analysis_id).execution_options(populate_existing=True)
    ).one_or_none()
    if pair is None:
        raise WorkbenchError(ErrorCode.NOT_FOUND, "分析不存在", {"analysis_id": str(analysis_id)})
    analysis, version = pair
    if analysis.case_id != case_id:
        raise WorkbenchError(ErrorCode.CASE_MISMATCH, "分析不属于该案件", {"analysis_id": str(analysis_id)})
    if version is None:
        raise WorkbenchError(ErrorCode.NOT_FOUND, "分析版本不存在或不属于该分析",
                             {"version_id": str(version_id)})
    return GetAnalysisVersionOutput(
        analysis_id=analysis.id, version_id=version.id, title=analysis.title,
        revision=analysis.revision,
        content=version.content, statement_kind=StatementKind(version.statement_kind),
        source_refs=[uuid.UUID(ref) for ref in (version.source_refs or [])],
        review_status=ReviewStatus(version.review_status),
    )
