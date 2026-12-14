"""Materials: classification, display names, working copies and version registration."""
from __future__ import annotations

import logging
import re
import time
import uuid
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from . import audit, cases, file_format, models, search, text_diff
from .coverage import coverage_for_version, latest_run, run_coverage
from .db import begin_exclusive, begin_write, get_session_factory, update_with_revision
from .errors import ErrorCode, WorkbenchError
from .schemas import (Coverage, DiffBlockOut, DiffInlineSpanOut, DiffSummaryOut,
                      FileVersionDiffOutput, FileVersionDiffSideOut, FileVersionSummary,
                      IntakeStatus, MaterialSummary, UpdateAcquisitionInput)
from .storage import Storage, is_link_or_junction, safe_name

DEFAULT_CATEGORY = "待分类"
# A real extension: short, lowercase alphanumeric, no brackets or spaces.
_REAL_SUFFIX = re.compile(r"^\.[A-Za-z0-9]{1,10}$")


def _material_or_error(session: Session, case_id: uuid.UUID, material_id: uuid.UUID) -> models.Material:
    material = session.get(models.Material, material_id)
    if material is None:
        raise WorkbenchError(ErrorCode.NOT_FOUND, "材料不存在", {"material_id": str(material_id)})
    if material.case_id != case_id:
        raise WorkbenchError(ErrorCode.CASE_MISMATCH, "材料不属于该案件",
                             {"material_id": str(material_id)})
    return material


def _file_version_or_error(session: Session, case_id: uuid.UUID,
                           file_version_id: uuid.UUID) -> models.FileVersion:
    version = session.get(models.FileVersion, file_version_id)
    if version is None:
        raise WorkbenchError(ErrorCode.NOT_FOUND, "文件版本不存在",
                             {"file_version_id": str(file_version_id)})
    if version.case_id != case_id:
        raise WorkbenchError(ErrorCode.CASE_MISMATCH, "文件版本不属于该案件",
                             {"file_version_id": str(file_version_id)})
    return version


def update_classification(session: Session, *, case_id: uuid.UUID, material_id: uuid.UUID,
                          category: str, expected_revision: int) -> int:
    cases.lock_case_writable(session, case_id)
    material = _material_or_error(session, case_id, material_id)
    category = category.strip() or DEFAULT_CATEGORY
    if not update_with_revision(session, models.Material, material.id, expected_revision,
                                category=category):
        session.rollback()
        raise WorkbenchError(ErrorCode.CONFLICT, "材料已被其他操作修改，请刷新后重试",
                             {"material_id": str(material_id)})
    audit.record(session, operation="material.classify", target_type="material",
                 target_id=material_id, case_id=case_id)
    session.commit()
    return session.get(models.Material, material_id).revision


def update_display_name(session: Session, *, case_id: uuid.UUID, material_id: uuid.UUID,
                        display_name: str, expected_revision: int) -> int:
    cases.lock_case_writable(session, case_id)
    material = _material_or_error(session, case_id, material_id)
    clean = safe_name(display_name.strip())
    if not clean:
        raise WorkbenchError(ErrorCode.INVALID_INPUT, "材料名称不能为空")
    if not update_with_revision(session, models.Material, material.id, expected_revision,
                                display_name=clean):
        session.rollback()
        raise WorkbenchError(ErrorCode.CONFLICT, "材料已被其他操作修改，请刷新后重试",
                             {"material_id": str(material_id)})
    audit.record(session, operation="material.rename", target_type="material",
                 target_id=material_id, case_id=case_id)
    session.commit()
    return session.get(models.Material, material_id).revision


def update_acquisition(session: Session, payload: UpdateAcquisitionInput) -> int:
    cases.lock_case_writable(session, payload.case_id)
    material = _material_or_error(session, payload.case_id, payload.material_id)
    acquisition = (payload.acquisition or "").strip() or None
    if not update_with_revision(session, models.Material, material.id, payload.expected_revision,
                                acquisition=acquisition):
        raise WorkbenchError(ErrorCode.CONFLICT, "材料已被其他操作修改，请刷新后重试")
    session.commit()
    return payload.expected_revision + 1


def _safe_suffix(name: str) -> str:
    """The suffix only if it is a real extension, not ``.docx（工作副本）``.

    ``Path("合同.docx（工作副本）").suffix`` is ``".docx（工作副本）"``: non-empty,
    so the old check skipped the fallback and ``safe_extension`` later turned the
    whole thing into ``.bin``.  A usable suffix is short, has no whitespace or
    brackets, and is made of word characters.
    """
    suffix = Path(name).suffix
    return suffix if _REAL_SUFFIX.match(suffix) else ""


def _stored_extension(stored_relative: str) -> str:
    """The extension of the stored object, used when the name carries none."""
    suffix = Path(stored_relative).suffix
    return suffix if _REAL_SUFFIX.match(suffix) else ".bin"


def working_copy_name(display_name: str, stored_relative: str, *, extension: str | None = None) -> str:
    """Build a working-copy filename whose type comes from the stored object.

    Two earlier attempts were both wrong.  ``合同.docx（工作副本）`` left the marker
    after the extension, so ``Path.suffix`` returned ``.docx（工作副本）`` and the
    file became ``.bin``.  Then ``合同.v2.docx`` was fixed by reusing the display
    name's suffix, which broke the other direction: a legal rename to ``合同.v2``
    (a DOCX whose name ends in a version number) produced ``合同.v2（工作副本）.v2``
    and the copy could not be parsed.

    The display name may end in something that looks like an extension but is
    not the real type.  So a trailing suffix is stripped only when it *matches*
    the stored object's extension; anything else is part of the name.  That gives:

    ``合同.docx``      (DOCX) -> ``合同（工作副本）.docx``
    ``合同.v2.docx``   (DOCX) -> ``合同.v2（工作副本）.docx``
    ``合同.v2``        (DOCX) -> ``合同.v2（工作副本）.docx``
    ``改名后``          (DOCX) -> ``改名后（工作副本）.docx``
    """
    stem = safe_name(display_name.strip() or "工作副本")
    extension = extension or _stored_extension(stored_relative)
    suffix = _safe_suffix(stem)
    if suffix and suffix.lower() == extension.lower():
        stem = stem[: -len(suffix)]
    return safe_name(f"{stem}（工作副本）{extension}")


def create_working_copy(session: Session, storage: Storage, *, case_id: uuid.UUID,
                        file_version_id: uuid.UUID,
                        display_name: str | None = None) -> tuple[uuid.UUID, str]:
    cases.lock_case_writable(session, case_id)
    version = _file_version_or_error(session, case_id, file_version_id)
    stored = session.get(models.StoredObject, version.stored_object_id)
    if stored is None or not storage.verify(stored.relative_path, stored.sha256, stored.size):
        if stored is not None:
            stored.integrity_status = "integrity_error"
            session.commit()
        raise WorkbenchError(ErrorCode.INTEGRITY_ERROR, "原件校验失败，禁止创建副本",
                             {"file_version_id": str(file_version_id)})
    if display_name is None:
        material = session.get(models.Material, version.material_id)
        display_name = material.display_name if material is not None else ""
    name = working_copy_name(display_name or "", stored.relative_path,
                             extension=file_format.version_suffix(session, version, stored))
    working_id = uuid.uuid4()
    copied = storage.copy_to_working(case_id, working_id, stored.relative_path, name)
    begin_write(session)
    row = models.WorkingCopy(
        id=working_id, case_id=case_id, material_id=version.material_id,
        base_version_id=version.id, relative_path=copied.relative_path,
        display_name=name, revision=0,
    )
    session.add(row)
    audit.record(session, operation="material.working_copy", target_type="working_copy",
                 target_id=working_id, case_id=case_id)
    session.commit()
    return working_id, copied.relative_path


def _working_copy_or_error(session: Session, case_id: uuid.UUID,
                           working_copy_id: uuid.UUID) -> models.WorkingCopy:
    working = session.get(models.WorkingCopy, working_copy_id)
    if working is None:
        raise WorkbenchError(ErrorCode.NOT_FOUND, "工作副本不存在",
                             {"working_copy_id": str(working_copy_id)})
    if working.case_id != case_id:
        raise WorkbenchError(ErrorCode.CASE_MISMATCH, "工作副本不属于该案件",
                             {"working_copy_id": str(working_copy_id)})
    return working


logger = logging.getLogger(__name__)

_COMMIT_PROBE_ATTEMPTS = 3
_COMMIT_PROBE_DELAY_SECONDS = 0.2


def _safe_rollback(session: Session) -> None:
    """Roll back without masking the failure that brought us here."""
    try:
        session.rollback()
    except Exception:  # noqa: BLE001 - the original exception outranks this one
        logger.warning("回滚失败，保留原始异常", exc_info=True)


def _version_row_exists(case_id: uuid.UUID, version_id: uuid.UUID) -> bool:
    """One probe on a *fresh* connection: is our exact version row visible yet?"""
    session = None
    try:
        session = get_session_factory()()
        return session.execute(
            select(models.FileVersion.id).where(
                models.FileVersion.id == version_id,
                models.FileVersion.case_id == case_id,
            )
        ).scalar_one_or_none() is not None
    finally:
        if session is not None:
            session.close()


def _register_landed(case_id: uuid.UUID, version_id: uuid.UUID) -> bool:
    """Did the failed registration commit actually land?

    Only a positive answer is authoritative.  A fresh connection that cannot
    see the row yet may simply be racing a commit that is still finishing (or be
    unable to read at all), so a negative answer is retried and then reported as
    *unknown* — never as "safe to delete".  Mirrors ``analysis._commit_landed``.
    """
    for attempt in range(_COMMIT_PROBE_ATTEMPTS):
        try:
            if _version_row_exists(case_id, version_id):
                return True
        except Exception:  # noqa: BLE001 - an unreadable probe is not evidence
            logger.warning("无法独立确认文件版本是否已提交 version_id=%s", version_id)
            return False
        if attempt + 1 < _COMMIT_PROBE_ATTEMPTS:
            time.sleep(_COMMIT_PROBE_DELAY_SECONDS)
    return False


def _discard_unreferenced(session: Session, storage: Storage, case_id: uuid.UUID,
                          relative_path: str) -> None:
    """Remove a file this attempt created, but only when nothing references it.

    Reuses the import cleanup's maintenance mutex: the exclusive advisory lock
    serializes with a backup snapshot and with other writers, and the reference
    check plus the delete both happen while that lock is held, so a concurrent
    writer that adopted the same path (or a backup about to snapshot it) cannot
    race the removal into deleting a live object.  If the check cannot be
    completed the bytes are kept rather than risking a referenced file.
    """
    try:
        session.rollback()
        begin_exclusive(session)
        still_used = session.execute(
            select(models.StoredObject.id).where(
                models.StoredObject.case_id == case_id,
                models.StoredObject.relative_path == relative_path,
            )
        ).first()
        if still_used is None:
            storage.delete_unpublished(relative_path)
        session.commit()
    except Exception:  # noqa: BLE001 - cleanup must never mask the real failure
        logger.exception("登记失败后的清理未完成，保留文件 path=%s", relative_path)
        try:
            session.rollback()
        except Exception:  # noqa: BLE001
            pass


def register_file_version(session: Session, storage: Storage, *, case_id: uuid.UUID,
                          working_copy_id: uuid.UUID, expected_revision: int) -> tuple[uuid.UUID, uuid.UUID]:
    cases.lock_case_writable(session, case_id)
    working = _working_copy_or_error(session, case_id, working_copy_id)
    if working.revision != expected_revision:
        raise WorkbenchError(ErrorCode.CONFLICT, "工作副本已变化，请刷新后重试",
                             {"working_copy_id": str(working_copy_id),
                              "expected_revision": expected_revision,
                              "actual_revision": working.revision})
    path = storage.managed_path(working.relative_path)
    if is_link_or_junction(path) or not path.is_file():
        raise WorkbenchError(ErrorCode.INVALID_PATH, "工作副本文件缺失或被替换为链接",
                             {"working_copy_id": str(working_copy_id)})
    # Take the revision first, before anything with side effects.  Doing this after
    # publishing meant two parallel registrations could both publish, and the
    # loser then died on uq_stored_objects_case_sha — leaving an orphan file and
    # bypassing the conflict path entirely.
    begin_write(session)
    if not update_with_revision(session, models.WorkingCopy, working.id, expected_revision):
        session.rollback()
        raise WorkbenchError(ErrorCode.CONFLICT, "工作副本已变化，请刷新后重试",
                             {"working_copy_id": str(working_copy_id),
                              "expected_revision": expected_revision})
    base = session.get(models.FileVersion, working.base_version_id)
    base_object = session.get(models.StoredObject, base.stored_object_id)
    extension = file_format.version_suffix(session, base, base_object)
    staged = storage.stage_path(path, original_name=f"version{extension}")
    version_id = uuid.uuid4()
    created_path: str | None = None
    try:
        stored = session.execute(select(models.StoredObject).where(
            models.StoredObject.case_id == case_id,
            models.StoredObject.sha256 == staged.sha256,
        )).scalar_one_or_none()
        if stored is None:
            relative_path = storage.version_relative(case_id, version_id, staged.extension)
            if not storage.managed_path(relative_path).exists():
                created_path = relative_path
            published = storage.publish_version(case_id, version_id, staged)
            created_path = published.relative_path if published.created else None
            stored = models.StoredObject(
                id=uuid.uuid4(), case_id=case_id, sha256=published.sha256,
                size=published.size, relative_path=published.relative_path,
            )
            try:
                with session.begin_nested():
                    session.add(stored)
                    session.flush()
            except IntegrityError:
                adopted = session.execute(select(models.StoredObject).where(
                    models.StoredObject.case_id == case_id,
                    models.StoredObject.sha256 == staged.sha256,
                )).scalar_one_or_none()
                if adopted is None:
                    raise
                stored = adopted
                if created_path and created_path != stored.relative_path:
                    storage.delete_unpublished(created_path)
                    created_path = None
        if not storage.verify(stored.relative_path, stored.sha256, stored.size):
            stored_id = stored.id
            session.rollback()
            marker = session.get(models.StoredObject, stored_id)
            if marker is not None:
                begin_write(session)
                marker.integrity_status = "integrity_error"
                session.commit()
            raise WorkbenchError(ErrorCode.INTEGRITY_ERROR, "已发布对象校验失败",
                                 {"stored_object_id": str(stored_id)})
        storage.discard(staged)
        version = models.FileVersion(
            id=version_id, case_id=case_id, material_id=working.material_id,
            stored_object_id=stored.id, kind="working", parent_version_id=working.base_version_id,
        )
        session.add(version)
        session.flush()
        working.base_version_id = version.id
        from .parsing.pipeline import create_parse_run
        # commit=False: the run and its job must land in the same transaction as
        # the revision bump and the new version.  create_parse_run committing on
        # its own meant a later failure left a queued job and revision=1 behind a
        # rolled-back version.
        _run_id, job_id = create_parse_run(session, case_id=case_id,
                                           file_version_id=version.id, commit=False)
        audit.record(session, operation="file_version.register",
                     target_type="file_version", target_id=version.id, case_id=case_id)
        # Flush every insert before the commit so a constraint/DB failure here is
        # a definite pre-commit failure we can clean up, not an ambiguous commit.
        session.flush()
    except BaseException:
        # Known pre-commit failure: roll back, then remove only this attempt's own
        # published file (and only when nothing references it).
        _safe_rollback(session)
        try:
            storage.discard(staged)
        except OSError:
            logger.exception("登记失败后的暂存清理未完成")
        if created_path is not None:
            _discard_unreferenced(session, storage, case_id, created_path)
        raise
    try:
        session.commit()
    except BaseException as exc:
        _safe_rollback(session)
        if _register_landed(case_id, version_id):
            # The commit did land; the error was only a lost confirmation.
            logger.warning("登记提交已落库但确认丢失，按成功返回 version_id=%s", version_id)
            return version_id, job_id
        logger.warning("登记结果未决，保留版本文件 version_id=%s path=%s",
                       version_id, created_path)
        raise WorkbenchError(
            ErrorCode.INTERNAL_ERROR,
            "登记结果未决：数据库未确认本次版本是否已提交，文件已保留。"
            "请先查看该材料版本，确认未提交后再重试。",
            {"file_version_id": str(version_id),
             "working_copy_id": str(working_copy_id),
             "committed": "unknown"},
        ) from exc
    return version_id, job_id


def _coverage_for(session: Session, version: models.FileVersion | None) -> Coverage:
    return coverage_for_version(session, version)


def list_materials(session: Session, *, case_id: uuid.UUID, category: str | None = None,
                   status: IntakeStatus | None = None, offset: int = 0,
                   limit: int = 50) -> tuple[list[MaterialSummary], int, int, list[str]]:
    """Return ``(items, total, case_total, categories)``.

    ``total`` is the filtered count for pagination; ``case_total`` and
    ``categories`` describe the whole case so the sidebar does not shrink to
    whatever happens to be on the current page.
    """
    if session.get(models.Case, case_id) is None:
        raise WorkbenchError(ErrorCode.NOT_FOUND, "案件不存在", {"case_id": str(case_id)})
    query = (
        select(models.Material, models.IntakeItem, models.Intake)
        .join(models.IntakeItem, models.Material.intake_item_id == models.IntakeItem.id)
        .join(models.Intake, models.IntakeItem.intake_id == models.Intake.id)
        .where(models.Material.case_id == case_id)
    )
    if category is not None:
        query = query.where(models.Material.category == category)
    if status is not None:
        query = query.where(models.IntakeItem.status == status.value)
    total = session.execute(
        select(func.count()).select_from(query.subquery())
    ).scalar_one()
    # Newest first, then by name length, then name, then id.
    #
    # The tiebreakers are not cosmetic: a batch imported in one transaction shares
    # a created_at (PostgreSQL now() is transaction-scoped), and without a stable
    # secondary key the rows shuffle between pages so an item can be skipped or
    # repeated.  Ordering by id alone is stable but random-looking, leaving the
    # user unable to tell which row is "the 51st".
    #
    # Length before name approximates a natural sort for numbered material names
    # (证据1..证据9, then 证据10..证据99, then 证据100..) with no schema change.
    # It is a heuristic: names with different prefixes and different lengths
    # (e.g. "附件 2" vs "证据10") still sort by length first.  A true natural
    # sort would need a persisted padded sort key.
    rows = session.execute(
        query.order_by(models.Material.created_at.desc(),
                       func.char_length(models.Material.display_name),
                       models.Material.display_name,
                       models.Material.id).offset(offset).limit(limit)
    ).all()
    items: list[MaterialSummary] = []
    for material, item, intake in rows:
        version = session.get(models.FileVersion, material.original_file_version_id) \
            if material.original_file_version_id else None
        items.append(MaterialSummary(
            material_id=material.id, display_name=material.display_name,
            category=material.category, revision=material.revision, intake_id=intake.id,
            acquisition=material.acquisition, source_label=intake.source_label, relative_source=item.relative_source,
            status=IntakeStatus(item.status), coverage=_coverage_for(session, version),
            created_at=material.created_at,
        ))
    case_total, categories = _case_wide_counts(session, case_id)
    return items, total, case_total, categories


def _version_segments_for_diff(
    session: Session, version: models.FileVersion
) -> tuple[str, list[tuple[str, str]]]:
    run_id = version.active_parse_run_id
    parse_status = "pending"
    if run_id is not None:
        run = session.get(models.ParseRun, run_id)
        if run is not None:
            parse_status = run.status
    else:
        run = latest_run(session, version)
        if run is not None:
            run_id = run.id
            parse_status = run.status
    if run_id is None:
        return parse_status, []
    rows = session.execute(
        select(models.Segment, models.ParseUnit.unit_key)
        .join(models.ParseUnit, models.Segment.parse_unit_id == models.ParseUnit.id)
        .where(models.Segment.parse_run_id == run_id)
    ).all()
    ordered = sorted(rows, key=lambda row: search.document_unit_order(row[1], row[0].locator))
    return parse_status, [(unit_key, seg.text) for seg, unit_key in ordered]


def list_file_versions(
    session: Session,
    *,
    case_id: uuid.UUID,
    material_id: uuid.UUID | None = None,
) -> list[FileVersionSummary]:
    if session.get(models.Case, case_id) is None:
        raise WorkbenchError(ErrorCode.NOT_FOUND, "案件不存在", {"case_id": str(case_id)})
    if material_id is not None:
        _material_or_error(session, case_id, material_id)
    query = (
        select(models.FileVersion, models.Material.display_name)
        .join(models.Material, (models.Material.case_id == models.FileVersion.case_id)
              & (models.Material.id == models.FileVersion.material_id))
        .where(models.FileVersion.case_id == case_id)
    )
    if material_id is not None:
        query = query.where(models.FileVersion.material_id == material_id)
    rows = session.execute(
        query.order_by(models.FileVersion.created_at.asc(), models.FileVersion.id)
    ).all()
    items: list[FileVersionSummary] = []
    for fv, name in rows:
        has_text = fv.active_parse_run_id is not None or latest_run(session, fv) is not None
        items.append(FileVersionSummary(
            file_version_id=fv.id,
            material_id=fv.material_id,
            material_name=name,
            kind="original" if fv.kind == "original" else "working",
            parent_version_id=fv.parent_version_id,
            has_text=has_text,
            created_at=fv.created_at,
        ))
    return items


def diff_file_versions(
    session: Session,
    *,
    case_id: uuid.UUID,
    left_version_id: uuid.UUID,
    right_version_id: uuid.UUID,
) -> FileVersionDiffOutput:
    """Compare extracted text of two same-case file versions (P2-H7)."""
    left_fv = _file_version_or_error(session, case_id, left_version_id)
    right_fv = _file_version_or_error(session, case_id, right_version_id)
    left_mat = _material_or_error(session, case_id, left_fv.material_id)
    right_mat = _material_or_error(session, case_id, right_fv.material_id)

    left_status, left_segs = _version_segments_for_diff(session, left_fv)
    right_status, right_segs = _version_segments_for_diff(session, right_fv)
    diff = text_diff.diff_segments(left_segs, right_segs)

    return FileVersionDiffOutput(
        left=FileVersionDiffSideOut(
            file_version_id=left_fv.id,
            material_id=left_mat.id,
            material_name=left_mat.display_name,
            kind="original" if left_fv.kind == "original" else "working",
            parse_status=left_status,
            segment_count=len(left_segs),
            created_at=left_fv.created_at,
        ),
        right=FileVersionDiffSideOut(
            file_version_id=right_fv.id,
            material_id=right_mat.id,
            material_name=right_mat.display_name,
            kind="original" if right_fv.kind == "original" else "working",
            parse_status=right_status,
            segment_count=len(right_segs),
            created_at=right_fv.created_at,
        ),
        summary=DiffSummaryOut(**diff["summary"]),
        blocks=[
            DiffBlockOut(
                op=b["op"],
                left_unit=b["left_unit"],
                right_unit=b["right_unit"],
                left_lines=b["left_lines"],
                right_lines=b["right_lines"],
                inline_spans=[DiffInlineSpanOut(**sp) for sp in b["inline_spans"]],
            )
            for b in diff["blocks"]
        ],
    )


def _case_wide_counts(session: Session, case_id: uuid.UUID) -> tuple[int, list[str]]:
    """Material count and distinct categories for the whole case, unfiltered."""
    case_total = session.execute(
        select(func.count()).select_from(models.Material)
        .where(models.Material.case_id == case_id)
    ).scalar_one()
    categories = session.execute(
        select(models.Material.category).where(models.Material.case_id == case_id)
        .distinct().order_by(models.Material.category)
    ).scalars().all()
    return case_total, list(categories)
