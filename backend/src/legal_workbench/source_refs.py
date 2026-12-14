"""Narrow resolver for the free-text ``source_ref`` fields of facts/disputes/matrix.

Those columns have always been free text: a human may write a citation note such
as 「合同第 3 页第 2 段」.  Only the two machine forms already produced by the
workbench — a bare segment UUID and ``seg:<UUID>`` (see
``facts_timeline.list_events`` date candidates) — are treated as real fragment
references, and those must exist and belong to the same case.  Legacy notes are
returned unchanged so old rows keep reading as before; nothing here rewrites
stored data.
"""
from __future__ import annotations

import re
import uuid

from sqlalchemy.orm import Session

from . import models
from .errors import ErrorCode, WorkbenchError

_SEGMENT_PREFIX = "seg:"
_UUID_RE = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
)


def _looks_like_segment_id(body: str) -> bool:
    return bool(_UUID_RE.match(body))


def resolve_fact_source_ref(
    session: Session,
    case_id: uuid.UUID,
    raw: str | None,
    *,
    material_id: uuid.UUID | None = None,
) -> str | None:
    """Return the stored form of ``raw``, validating UUID references.

    ``material_id`` is the material the caller already bound the row to (facts
    and matrix cells can have one).  When present, a referenced fragment must
    come from that material, otherwise the citation would jump to a different
    document than the one the row points at.
    """
    if raw is None:
        return None
    value = raw.strip()
    if not value:
        return None

    prefix = ""
    body = value
    if value[: len(_SEGMENT_PREFIX)].lower() == _SEGMENT_PREFIX:
        prefix = _SEGMENT_PREFIX
        body = value[len(_SEGMENT_PREFIX):].strip()

    if not _looks_like_segment_id(body):
        if prefix:
            # A ``seg:`` citation that does not carry a UUID is malformed rather
            # than a human note: keeping it would render a dead jump target.
            raise WorkbenchError(
                ErrorCode.INVALID_INPUT,
                "片段引用格式无效，应为 UUID 或 seg:UUID",
                {"source_ref": value},
            )
        return value  # legacy human citation note, preserved verbatim

    segment_id = uuid.UUID(body)
    segment = session.get(models.Segment, segment_id)
    if segment is None:
        raise WorkbenchError(
            ErrorCode.NOT_FOUND, "引用的片段不存在", {"source_ref": value}
        )
    if segment.case_id != case_id:
        raise WorkbenchError(
            ErrorCode.CASE_MISMATCH, "引用的片段不属于当前案件", {"source_ref": value}
        )

    if material_id is not None:
        run = session.get(models.ParseRun, segment.parse_run_id)
        version = (
            session.get(models.FileVersion, run.file_version_id) if run is not None else None
        )
        if version is None or version.material_id != material_id:
            raise WorkbenchError(
                ErrorCode.CASE_MISMATCH,
                "引用的片段不属于所选材料",
                {"source_ref": value},
            )

    return f"{prefix}{segment.id}"
