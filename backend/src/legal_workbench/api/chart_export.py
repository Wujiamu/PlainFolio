"""Local chart previews, guarded export and read-only review bundles."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from fastapi.responses import PlainTextResponse
from sqlalchemy.orm import Session

from .. import chart_export
from .deps import Guarded, get_db, require_module
from .ids import uuid_of

router = APIRouter(prefix="/api/v1/cases/{case_id}/charts", tags=["chart-export"],
                   dependencies=[Guarded, Depends(require_module("graph", "claims"))])


@router.post("/preflight", response_model=chart_export.ChartPreflight)
def preflight(case_id: str, request: chart_export.ChartRequest,
              session: Session = Depends(get_db)) -> chart_export.ChartPreflight:
    return chart_export.preflight_chart_export(session, uuid_of(case_id, "case_id"), request)


@router.post("/citation-table", response_model=chart_export.ChartCitationTable,
             responses={200: {"content": {"text/markdown": {}, "text/csv": {}}}})
def citation_table(case_id: str, request: chart_export.CitationRequest,
                   session: Session = Depends(get_db)):
    result = chart_export.chart_citation_table(session, uuid_of(case_id, "case_id"), request, human=True)
    if request.format == "json":
        return result
    return PlainTextResponse(
        chart_export.render_citation_table(result, request.format),
        media_type="text/markdown" if request.format == "md" else "text/csv",
        headers={"Content-Disposition": f'attachment; filename="chart-citations.{request.format}"'},
    )


@router.get("/audit-bundle", response_model=chart_export.ChartAuditBundle)
def audit_bundle(case_id: str, chart_type: chart_export.ChartType, target_id: str,
                 profile: chart_export.ExternalProfile, snapshot_id: str | None = None,
                 relation_kinds: list[str] | None = Query(None, max_length=20),
                 include_disputed: bool = Query(False),
                 currency: str | None = Query(None, max_length=32),
                 excluded_suspected: list[str] | None = Query(None, max_length=500),
                 session: Session = Depends(get_db)) -> chart_export.ChartAuditBundle:
    # 与 preflight/citation 同一套范围参数（缺省即旧行为），只读、无新增豁免能力。
    relation_kinds = chart_export.normalize_relation_kinds(relation_kinds)
    scope = None
    if relation_kinds is not None or currency is not None or include_disputed:
        scope = chart_export.ChartGraphScope(
            relation_kinds=relation_kinds, include_disputed=include_disputed, currency=currency)
    request = chart_export.ChartRequest(
        chart_type=chart_type, target_id=uuid_of(target_id, "target_id"), profile=profile,
        snapshot_id=uuid_of(snapshot_id, "snapshot_id") if snapshot_id is not None else None,
        excluded_suspected=[uuid_of(item, "excluded_suspected")
                            for item in excluded_suspected or []],
        graph_scope=scope,
    )
    return chart_export.build_chart_audit_bundle(session, uuid_of(case_id, "case_id"), request)
