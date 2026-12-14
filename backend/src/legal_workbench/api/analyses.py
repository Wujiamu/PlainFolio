"""Analysis endpoints."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from .. import analysis, coverage_ledger, review_workbench
from ..errors import ErrorCode, WorkbenchError
from ..schemas import (CoverageLedgerOut, CreateReviewLinkInput, GetAnalysisOutput,
                       GetAnalysisVersionOutput, ListAnalysesOutput,
                       ListAnalysisVersionsOutput, RemoveReviewLinkInput,
                       ReviewAnalysisInput, ReviewAnalysisOutput, ReviewWorkbenchOutput,
                       SaveAnalysisInput, SaveAnalysisOutput, ScanReviewDocumentInput,
                       UpdateReviewLinkInput)
from ..storage import Storage
from .deps import Guarded, get_db, get_storage, require_module
from .ids import uuid_of

router = APIRouter(prefix="/api/v1/cases/{case_id}", tags=["analysis"],
                   dependencies=[Guarded, Depends(require_module("notes"))])


def _match(path_value: str, body_value, field: str) -> None:
    if uuid_of(path_value, field) != body_value:
        raise WorkbenchError(ErrorCode.INVALID_INPUT, "路径与请求体中的标识不一致",
                             {"field": field})


@router.post("/analyses", response_model=SaveAnalysisOutput)
def save_analysis(case_id: str, payload: SaveAnalysisInput,
                  session: Session = Depends(get_db),
                  storage: Storage = Depends(get_storage)) -> SaveAnalysisOutput:
    _match(case_id, payload.case_id, "case_id")
    return analysis.save_analysis(
        session, storage, case_id=payload.case_id, title=payload.title,
        content=payload.content, statement_kind=payload.statement_kind,
        source_refs=payload.source_refs, analysis_id=payload.analysis_id,
        expected_revision=payload.expected_revision,
    )


@router.get("/analyses", response_model=ListAnalysesOutput)
def list_analyses(case_id: str, offset: int = Query(0, ge=0),
                  limit: int = Query(50, ge=1, le=200),
                  session: Session = Depends(get_db)) -> ListAnalysesOutput:
    return analysis.list_analyses(session, case_id=uuid_of(case_id, "case_id"),
                                  offset=offset, limit=limit)


@router.get("/analyses/{analysis_id}", response_model=GetAnalysisOutput)
def get_analysis(case_id: str, analysis_id: str,
                 session: Session = Depends(get_db)) -> GetAnalysisOutput:
    summary = analysis.get_analysis(session, case_id=uuid_of(case_id, "case_id"),
                                    analysis_id=uuid_of(analysis_id, "analysis_id"))
    return GetAnalysisOutput(**summary.model_dump())


@router.get("/analyses/{analysis_id}/versions", response_model=ListAnalysisVersionsOutput)
def list_analysis_versions(case_id: str, analysis_id: str, offset: int = Query(0, ge=0),
                           limit: int = Query(50, ge=1, le=200),
                           session: Session = Depends(get_db)) -> ListAnalysisVersionsOutput:
    return analysis.list_analysis_versions(
        session, case_id=uuid_of(case_id, "case_id"),
        analysis_id=uuid_of(analysis_id, "analysis_id"), offset=offset, limit=limit,
    )


@router.get("/analyses/{analysis_id}/versions/{version_id}",
            response_model=GetAnalysisVersionOutput)
def get_analysis_version(case_id: str, analysis_id: str, version_id: str,
                         session: Session = Depends(get_db)) -> GetAnalysisVersionOutput:
    return analysis.get_analysis_version(
        session, case_id=uuid_of(case_id, "case_id"),
        analysis_id=uuid_of(analysis_id, "analysis_id"),
        version_id=uuid_of(version_id, "version_id"),
    )


@router.post("/analyses/{analysis_id}/versions/{version_id}/review",
             response_model=ReviewAnalysisOutput)
def review_analysis(case_id: str, analysis_id: str, version_id: str,
                    payload: ReviewAnalysisInput,
                    session: Session = Depends(get_db)) -> ReviewAnalysisOutput:
    _match(case_id, payload.case_id, "case_id")
    _match(analysis_id, payload.analysis_id, "analysis_id")
    _match(version_id, payload.version_id, "version_id")
    return analysis.review_analysis(
        session, case_id=payload.case_id, analysis_id=payload.analysis_id,
        version_id=payload.version_id, expected_revision=payload.expected_revision,
        review_status=payload.review_status,
    )


@router.get(
    "/analyses/{analysis_id}/versions/{version_id}/coverage",
    response_model=CoverageLedgerOut,
)
def get_analysis_coverage(
    case_id: str,
    analysis_id: str,
    version_id: str,
    session: Session = Depends(get_db),
) -> CoverageLedgerOut:
    """律师端阅卷覆盖度底稿（仅在人工 HTTP 入口展示，Agent/MCP 绝不可见）。"""
    return coverage_ledger.get_ledger_for_version(
        session,
        case_id=uuid_of(case_id, "case_id"),
        analysis_id=uuid_of(analysis_id, "analysis_id"),
        version_id=uuid_of(version_id, "version_id"),
    )


@router.get("/review-links", response_model=ReviewWorkbenchOutput)
def list_review_links(
    case_id: str,
    analysis_id: str | None = Query(None),
    analysis_version_id: str | None = Query(None),
    document_sha256: str | None = Query(None, pattern=r"^[0-9a-f]{64}$"),
    session: Session = Depends(get_db),
) -> ReviewWorkbenchOutput:
    return review_workbench.list_links(
        session,
        uuid_of(case_id, "case_id"),
        analysis_id=uuid_of(analysis_id, "analysis_id") if analysis_id else None,
        analysis_version_id=(
            uuid_of(analysis_version_id, "analysis_version_id") if analysis_version_id else None
        ),
        document_sha256=document_sha256,
    )


@router.post("/review-links/scan", response_model=ReviewWorkbenchOutput)
def scan_review_document(
    case_id: str,
    payload: ScanReviewDocumentInput,
    session: Session = Depends(get_db),
) -> ReviewWorkbenchOutput:
    _match(case_id, payload.case_id, "case_id")
    return review_workbench.scan_document(session, payload)


@router.post("/review-links", response_model=ReviewWorkbenchOutput)
def create_review_link(
    case_id: str,
    payload: CreateReviewLinkInput,
    session: Session = Depends(get_db),
) -> ReviewWorkbenchOutput:
    _match(case_id, payload.case_id, "case_id")
    return review_workbench.create_link(session, payload, origin="human")


@router.patch("/review-links/{link_id}", response_model=ReviewWorkbenchOutput)
def update_review_link(
    case_id: str,
    link_id: str,
    payload: UpdateReviewLinkInput,
    session: Session = Depends(get_db),
) -> ReviewWorkbenchOutput:
    _match(case_id, payload.case_id, "case_id")
    _match(link_id, payload.link_id, "link_id")
    return review_workbench.update_link(session, payload)


@router.post("/review-links/{link_id}/remove", response_model=ReviewWorkbenchOutput)
def remove_review_link(
    case_id: str,
    link_id: str,
    payload: RemoveReviewLinkInput,
    session: Session = Depends(get_db),
) -> ReviewWorkbenchOutput:
    _match(case_id, payload.case_id, "case_id")
    _match(link_id, payload.link_id, "link_id")
    return review_workbench.remove_link(session, payload)
