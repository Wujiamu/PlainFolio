"""MCP stdio server: agent tools over the shared service layer.

stdout carries protocol data only; all logging goes to stderr.  Destructive
operations (deleting originals, arbitrary SQL, restoring backups) are
deliberately absent.

**Default-deny fence.**  An MCP client is a model, not the 承办人, so every tool
that names a case runs :func:`legal_workbench.agent_access.require_case_allowed`
*before* it opens a session or calls a service (``_case_guard``).  With no
policy file the workbench is closed: the only thing an unauthorised caller can
do is ``list_cases(limit=0)`` as a liveness probe and read the rule sets.  The
import-time check at the bottom of this module fails the process if any tool
with a ``case_id`` parameter is registered without that guard, so a new tool
cannot quietly ship without the fence.  Nothing here can change the policy:
there is no grant/unlock/allow tool, by design.
"""
from __future__ import annotations

import argparse
import functools
import inspect
import json
import logging
import sys
import uuid
from collections.abc import Iterable
from typing import Any, Callable, Literal

from mcp.server.fastmcp import FastMCP
from mcp.server.fastmcp.exceptions import ToolError
from mcp.types import CallToolResult, TextContent
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from . import (agent_access, analysis, audit, cases, checklists, coverage_ledger, imports,
               inbox, jobs, materials, parsing, progress, search, source_notes)
from .config import load_settings
from .db import get_session_factory
from .errors import ErrorCode, WorkbenchError
from .modules import ALL_MODULES, parse_enabled_modules
from .schemas import (AnnotationBBox, CreateAnnotationInput, InitChecklistInput, ListAnnotationsInput,
                      SearchMode, SearchScope, StatementKind, StrictBps, StrictCents,
                      StrictRevision,
                      AddNodeInput, AddRelationInput, InsertFragmentInput, LinkNodeInput,
                      LinkTarget, MoveNodeInput, NodeChanges, NodeRevisionInput,
                      RemoveRelationInput, SetActiveStageInput, UnlinkInput,
                      UpdateChecklistItemInput, UpdateNodeInput)
from .storage import Storage

if hasattr(sys.stderr, "reconfigure") and (
    sys.platform == "win32" or (getattr(sys.stderr, "encoding", None) or "").lower().replace("-", "") != "utf8"
):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

logging.basicConfig(stream=sys.stderr, level=logging.WARNING,
                    format="%(levelname)s %(name)s %(message)s")
logger = logging.getLogger("legal_workbench.mcp")

class WorkbenchMCP(FastMCP):
    async def call_tool(self, name: str, arguments: dict[str, Any]) -> Any:
        try:
            return await super().call_tool(name, arguments)
        except ToolError as exc:
            error = exc.__cause__
            if not isinstance(error, WorkbenchError):
                raise
            payload = {"code": error.code.value, "message": error.message, "details": error.details}
            return CallToolResult(
                isError=True, structuredContent=payload,
                content=[TextContent(type="text", text=json.dumps(payload, ensure_ascii=False, default=str))],
            )


server = WorkbenchMCP("legal-workbench")

# --- 工具归属（模块裁剪的唯一真相源）----------------------------------------
# 键是工具函数的 Python 名（注册名除 export-chart-audit-bundle 外与之相同）；
# 值是"启用其中任一模块即注册"的模块集合。 ``build_server`` 与
# ``tests/test_modular_phase1.py`` 都以这张表为准，新增工具必须在此登记，否则
# 裁剪后的服务会静默少一个工具。
TOOL_MODULES: dict[str, tuple[str, ...]] = {
    # core：材料、检索、出处与访问策略——任何裁剪都必须保留。
    "get_access_policy": ("core",),
    "create_case": ("core",),
    "list_cases": ("core",),
    "import_materials": ("core",),
    "list_materials": ("core",),
    "update_classification": ("core",),
    "create_working_copy": ("core",),
    "register_file_version": ("core",),
    "search_case": ("core",),
    "read_source": ("core",),
    "get_job_status": ("core",),
    "get_index_status": ("core",),
    "list_pending_reviews": ("core",),
    "list_fact_events": ("core",),
    "add_fact_event": ("core",),
    # notes：标注、分析版本与核对台关系锚点。
    "annotate_file": ("notes",),
    "list_annotations": ("notes",),
    "save_analysis": ("notes",),
    "review_analysis": ("notes",),
    "get_analysis_version": ("notes",),
    "list_review_links": ("notes",),
    "add_review_link": ("notes",),
    # progress：办案进度读写（确认/撤回仅人工入口）。
    "get_progress": ("progress",),
    "get_progress_rules": ("progress",),
    "progress_add_node": ("progress",),
    "progress_update_node": ("progress",),
    "progress_set_active_stage": ("progress",),
    "progress_move_node": ("progress",),
    "progress_insert_fragment": ("progress",),
    "progress_remove_node": ("progress",),
    "progress_add_relation": ("progress",),
    "progress_link_material": ("progress",),
    "progress_link_analysis": ("progress",),
    "progress_link_annotation": ("progress",),
    "progress_remove_relation": ("progress",),
    "progress_unlink": ("progress",),
    "list_case_checklists": ("progress",),
    "init_case_checklist": ("progress",),
    "update_checklist_item": ("progress",),
    # graph：主体关系图（快照冻结/恢复与客户同意不在此暴露）。
    "get_graph": ("graph",),
    "get_graph_rules": ("graph",),
    "get_graph_snapshot": ("graph",),
    "graph_removal_impact": ("graph",),
    "graph_add_entity": ("graph",),
    "graph_update_entity": ("graph",),
    "graph_add_alias": ("graph",),
    "graph_add_relation": ("graph",),
    "graph_update_relation": ("graph",),
    "graph_add_source": ("graph",),
    "graph_create_graph": ("graph",),
    "graph_update_graph": ("graph",),
    "graph_add_to_graph": ("graph",),
    # evidence：证据目录与覆盖矩阵。
    "get_evidence_catalog": ("evidence",),
    "evidence_add_group": ("evidence",),
    "evidence_add_item": ("evidence",),
    "evidence_update_item": ("evidence",),
    "evidence_add_binding": ("evidence",),
    "evidence_import_catalog": ("evidence",),
    "get_evidence_matrix": ("evidence",),
    "add_matrix_proposition": ("evidence",),
    "upsert_matrix_cell": ("evidence",),
    # claims：诉请金额、争点攻防与敞口情景（确认/撤回仅人工入口）。
    "get_claims": ("claims",),
    "claim_amount_candidates": ("claims",),
    "claim_add_group": ("claims",),
    "claim_update_group": ("claims",),
    "claim_add_item": ("claims",),
    "claim_update_item": ("claims",),
    "get_dispute_tree": ("claims",),
    "add_dispute_node": ("claims",),
    "get_claim_exposure": ("claims",),
    "save_claim_scenario": ("claims",),
    # 一源两图：关系图与诉请金额任一启用即可导出审计包。
    "export_chart_audit_bundle": ("graph", "claims"),
}


def _storage() -> Storage:
    return Storage(load_settings().data_root)


def _uuid(value: str, field: str) -> uuid.UUID:
    try:
        return uuid.UUID(str(value))
    except (ValueError, TypeError):
        raise WorkbenchError(ErrorCode.INVALID_INPUT, f"{field} 不是合法 UUID",
                             {"field": field, "value": str(value)})


def _run(fn):
    """Execute one service call; failures surface as structured errors, never text."""
    session = get_session_factory()()
    try:
        return fn(session)
    finally:
        session.close()


def _case_guard(fn: Callable[..., Any]) -> Callable[..., Any]:
    """Refuse an unauthorised ``case_id`` before the tool does anything else.

    The fence has to be *outside* the body: every tool below opens a session and
    calls a service, so checking inside would already have read from the
    database.  ``require_case_allowed`` validates the UUID first (``invalid_input``
    for a malformed one) and then raises ``forbidden``; either way the message
    names the exact ``agent-grant`` command and never a case title.

    ``functools.wraps`` keeps the signature, which is what FastMCP reads to build
    the tool's JSON schema; ``__case_guard__`` is the marker the startup audit
    checks, so a future tool cannot be registered without the fence.
    """
    signature = inspect.signature(fn)

    @functools.wraps(fn)
    def guarded(*args: Any, **kwargs: Any) -> Any:
        bound = signature.bind_partial(*args, **kwargs)
        raw = bound.arguments.get("case_id")
        if raw is None:
            raise WorkbenchError(ErrorCode.INVALID_INPUT, "缺少 case_id",
                                 {"field": "case_id"})
        agent_access.require_case_allowed(raw)
        return fn(*args, **kwargs)

    guarded.__case_guard__ = True  # type: ignore[attr-defined]
    return guarded


def _fence_audit(target_server: FastMCP = server) -> list[str]:
    """Names of registered tools that take ``case_id`` but carry no fence."""
    unguarded: list[str] = []
    for tool in target_server._tool_manager.list_tools():  # noqa: SLF001 - the only listing API
        properties = (tool.parameters or {}).get("properties") or {}
        if "case_id" not in properties:
            continue
        if not getattr(tool.fn, "__case_guard__", False):
            unguarded.append(tool.name)
    return unguarded


def _enforce_case_fence(target_server: FastMCP = server) -> None:
    """Fail the process at import time if any case tool skipped the fence.

    A missing guard is a silent data leak, not a style problem, so this is a
    startup failure rather than a warning in a log nobody reads.
    """
    unguarded = _fence_audit(target_server)
    if unguarded:
        raise RuntimeError(
            "MCP 访问围栏缺失：以下工具带 case_id 却未加 @_case_guard："
            + "、".join(unguarded))


@server.tool()
def create_case(title: str, description: str | None = None) -> dict[str, Any]:
    """创建一个新案件（默认禁止；须承办人在本机显式开启建案权限）。"""
    agent_access.require_create_case_allowed()
    result = _run(lambda s: cases.create_case(s, title=title, description=description,
                                              actor="agent", entry="mcp"))
    return result.model_dump(mode="json")


@server.tool()
def list_cases(offset: int = 0, limit: int = 50) -> dict[str, Any]:
    """列出案件。

    默认锁死（deny_all）下只允许 `limit=0` 作连通探活，返回空列表且不带任何
    案件信息；`limit>0` 直接拒绝。单案白名单（allowlist）下只返回已授权且确实
    存在的案件，`total` 也只统计授权范围，绝不暴露库中其余案件的存在或数量。
    """
    # A malformed environment is a lock for a data call (see agent_access);
    # ``get_access_policy`` is where the operator reads the real explanation.
    try:
        policy = agent_access.load_access_policy()
    except WorkbenchError:
        policy = agent_access.AccessPolicy(mode=agent_access.DENY_ALL,
                                          source=agent_access.SOURCE_INVALID_CONFIG)
    if policy.mode == agent_access.DENY_ALL:
        if limit != 0:
            raise WorkbenchError(
                ErrorCode.FORBIDDEN,
                "禁止列举案件（forbidden）：当前为默认锁死（deny_all），Agent 未获任何案件授权。"
                "仅 list_cases(limit=0) 可作连通探活。请由承办人在本机执行 "
                f"{agent_access.grant_command()} 临时放行具体案件。",
                {"mode": policy.mode, "action": "list_cases",
                 "remedy": agent_access.grant_command()},
            )
        try:
            _run(lambda s: s.execute(text("SELECT 1")).scalar_one())
        except SQLAlchemyError as exc:
            raise WorkbenchError(ErrorCode.INTERNAL_ERROR, "数据库探活失败") from exc
        return {"items": [], "offset": 0, "limit": 0, "total": 0, "mode": policy.mode}
    if policy.mode == agent_access.ALLOWLIST:
        result = _run(lambda s: cases.list_cases_by_ids(
            s, policy.allowed_case_ids, offset=offset, limit=limit))
        payload = result.model_dump(mode="json")
        payload["mode"] = policy.mode
        return payload
    result = _run(lambda s: cases.list_cases(s, offset=offset, limit=limit))
    return result.model_dump(mode="json")


@server.tool()
@_case_guard
def import_materials(case_id: str, source_path: str, source_label: str,
                     request_key: str) -> dict[str, Any]:
    """从 IMPORT_ROOTS 允许的服务器路径导入材料目录或文件。"""
    created = _run(lambda s: imports.create_intake(
        s, _storage(), case_id=_uuid(case_id, "case_id"), source_path=source_path,
        source_label=source_label, request_key=request_key))
    return {"intake_id": str(created.intake_id), "job_id": str(created.job_id),
            "created": created.created, "item_count": created.item_count}


@server.tool()
@_case_guard
def list_materials(case_id: str, category: str | None = None, offset: int = 0,
                   limit: int = 50) -> dict[str, Any]:
    """列出案件材料及解析覆盖。"""
    items, total, case_total, categories = _run(lambda s: materials.list_materials(
        s, case_id=_uuid(case_id, "case_id"), category=category,
        offset=offset, limit=limit))
    return {"items": [item.model_dump(mode="json") for item in items],
            "offset": offset, "limit": limit, "total": total,
            "case_total": case_total, "categories": categories}


@server.tool()
@_case_guard
def update_classification(case_id: str, material_id: str, category: str,
                          expected_revision: int) -> dict[str, Any]:
    """修改材料分类（自由文本，空值归为待分类）。"""
    revision = _run(lambda s: materials.update_classification(
        s, case_id=_uuid(case_id, "case_id"), material_id=_uuid(material_id, "material_id"),
        category=category, expected_revision=expected_revision))
    return {"revision": revision}


@server.tool()
@_case_guard
def create_working_copy(case_id: str, file_version_id: str, display_name: str) -> dict[str, Any]:
    """基于某个文件版本创建可编辑工作副本。"""
    working_id, relative = _run(lambda s: materials.create_working_copy(
        s, _storage(), case_id=_uuid(case_id, "case_id"),
        file_version_id=_uuid(file_version_id, "file_version_id"),
        display_name=display_name))
    return {"working_copy_id": str(working_id), "relative_path": relative}


@server.tool()
@_case_guard
def register_file_version(case_id: str, working_copy_id: str,
                          expected_revision: int) -> dict[str, Any]:
    """把工作副本登记为新的不可变文件版本并排队解析。"""
    version_id, job_id = _run(lambda s: materials.register_file_version(
        s, _storage(), case_id=_uuid(case_id, "case_id"),
        working_copy_id=_uuid(working_copy_id, "working_copy_id"),
        expected_revision=expected_revision))
    return {"file_version_id": str(version_id), "job_id": str(job_id)}


@server.tool()
@_case_guard
def search_case(case_id: str, query: str, mode: str = "literal", scope: str = "originals",
                currency: str | None = None, offset: int = 0,
                limit: int = 20) -> dict[str, Any]:
    """在案件内检索：literal、identifier、amount（需 currency）、date。"""
    case_uuid = _uuid(case_id, "case_id")
    result = _run(lambda s: search.search_case(
        s, case_id=case_uuid, query=query, mode=SearchMode(mode),
        scope=SearchScope(scope), currency=currency, offset=offset, limit=limit))
    # A hit carries the full immutable fragment in ``source.text``; that is what
    # the agent actually read.  Analysis-scope hits have no file version.
    for hit in result.hits:
        if hit.source is not None:
            coverage_ledger.record_read(case_uuid, hit.source.file_version_id,
                                        segment_id=hit.source.source_ref)
    return result.model_dump(mode="json")


@server.tool()
@_case_guard
def read_source(case_id: str, source_ref: str, context_chars: int = 200) -> dict[str, Any]:
    """按 source_ref 读取不可变片段及前后上下文。"""
    case_uuid = _uuid(case_id, "case_id")
    result = _run(lambda s: search.read_source(
        s, case_id=case_uuid, source_ref=_uuid(source_ref, "source_ref"),
        context_chars=context_chars))
    if result.file_version_id is not None:
        # The returned segment is complete; the context excerpts are not, so
        # only the fragment itself is recorded.  No page is assumed here: the
        # ledger derives pages from the fragment's own locator.
        coverage_ledger.record_read(case_uuid, result.file_version_id,
                                    segment_id=result.source_ref)
    return result.model_dump(mode="json")


@server.tool()
@_case_guard
def annotate_file(case_id: uuid.UUID, file_version_id: uuid.UUID,
                  kind: Literal["transcription", "interpretation"], body: str,
                  page: int | None = None,
                  bbox: dict[str, float] | None = None) -> dict[str, Any]:
    """保存本地 Agent 标注，供承办人对照固定文件版本复核（支持可选 bbox 归一化框选）。"""
    parsed_bbox = AnnotationBBox(**bbox) if bbox is not None else None
    payload = CreateAnnotationInput(case_id=case_id, file_version_id=file_version_id,
                                    page=page, kind=kind, body=body, bbox=parsed_bbox)
    return _run(lambda session: source_notes.create_annotation(
        session, payload, author="agent", storage=_storage())).model_dump(mode="json")


@server.tool()
@_case_guard
def list_annotations(case_id: uuid.UUID, query: str | None = None,
                     file_version_id: uuid.UUID | None = None,
                     offset: int = 0, limit: int = 50) -> dict[str, Any]:
    """检索同案标注，返回作者和人工复核后的内容。"""
    payload = ListAnnotationsInput(case_id=case_id, query=query,
                                   file_version_id=file_version_id, offset=offset, limit=limit)
    return _run(lambda session: source_notes.list_annotations(
        session, payload)).model_dump(mode="json")


@server.tool()
@_case_guard
def get_job_status(case_id: str, job_id: str) -> dict[str, Any]:
    """查询任务状态、进度与逐项错误。"""
    result = _run(lambda s: jobs.get_job_status(
        s, case_id=_uuid(case_id, "case_id"), job_id=_uuid(job_id, "job_id")))
    return result.model_dump(mode="json")


@server.tool()
@_case_guard
def get_index_status(case_id: str) -> dict[str, Any]:
    """查询案件索引覆盖数量。"""
    result = _run(lambda s: search.get_index_status(s, case_id=_uuid(case_id, "case_id")))
    return result.model_dump(mode="json")


@server.tool()
@_case_guard
def list_pending_reviews(case_id: str, domain: str | None = None,
                         offset: int = 0, limit: int = 50) -> dict[str, Any]:
    """只读聚合本案待人工复核的标注、分析版本及进度/关系图/证据/诉请待确认变更。"""
    from .config import load_settings
    if domain is not None and domain not in (
        "annotations", "analyses", "progress", "graph", "evidence", "claims"
    ):
        raise WorkbenchError(ErrorCode.INVALID_INPUT, f"未知复核域：{domain}")
    result = _run(lambda s: inbox.list_pending_reviews(
        s, _uuid(case_id, "case_id"), domain=domain,  # type: ignore[arg-type]
        enabled_modules=load_settings().mcp_modules, offset=offset, limit=limit))
    return result.model_dump(mode="json")


@server.tool()
@_case_guard
def save_analysis(case_id: str, title: str, content: str, statement_kind: str,
                  source_refs: list[str], analysis_id: str | None = None,
                  expected_revision: int | None = None) -> dict[str, Any]:
    """保存分析成果（Markdown 正文 + 来源引用），每次保存生成新版本，并自动记录客观阅卷覆盖度底稿。"""
    case_uuid = _uuid(case_id, "case_id")

    def _op(s):
        return analysis.save_analysis_with_coverage(
            s, _storage(), case_id=case_uuid, title=title, content=content,
            statement_kind=StatementKind(statement_kind),
            source_refs=[_uuid(ref, "source_ref") for ref in source_refs],
            analysis_id=_uuid(analysis_id, "analysis_id") if analysis_id else None,
            expected_revision=expected_revision)

    result = _run(_op)
    return result.model_dump(mode="json")


@server.tool()
@_case_guard
def review_analysis(case_id: str, analysis_id: str, version_id: str,
                    expected_revision: int, review_status: str) -> dict[str, Any]:
    """标记分析版本审核状态（pending/approved/rejected），不修改正文。"""
    raise WorkbenchError(ErrorCode.FORBIDDEN, "请由承办人在网页复核分析")


@server.tool()
@_case_guard
def get_analysis_version(case_id: str, analysis_id: str, version_id: str) -> dict[str, Any]:
    """读取某个分析版本的正文与来源引用。"""
    result = _run(lambda s: analysis.get_analysis_version(
        s, case_id=_uuid(case_id, "case_id"), analysis_id=_uuid(analysis_id, "analysis_id"),
        version_id=_uuid(version_id, "version_id")))
    return result.model_dump(mode="json")


@server.tool(name="export-chart-audit-bundle")
@_case_guard
def export_chart_audit_bundle(case_id: str, chart_type: Literal["graph", "claims"],
                              target_id: str, profile: Literal["client", "court"],
                              snapshot_id: str | None = None,
                              relation_kinds: list[str] | None = None,
                              include_disputed: bool = False,
                              currency: str | None = None,
                              excluded_suspected: list[str] | None = None) -> dict[str, Any]:
    """只读复核审计包。每条出处绑定同案原文，附完整程序预检。

    范围参数与 preflight/citation 同一口径（缺省即旧行为）；本工具仍是只读，
    不新增豁免或权限能力。
    """
    from . import chart_export

    scope = None
    if relation_kinds is not None or currency is not None or include_disputed:
        scope = chart_export.ChartGraphScope(
            relation_kinds=relation_kinds, include_disputed=include_disputed, currency=currency)
    request = chart_export.ChartRequest(
        chart_type=chart_type, target_id=_uuid(target_id, "target_id"), profile=profile,
        snapshot_id=_uuid(snapshot_id, "snapshot_id") if snapshot_id is not None else None,
        excluded_suspected=[_uuid(item, "excluded_suspected")
                            for item in excluded_suspected or []],
        graph_scope=scope,
    )
    result = _run(lambda session: chart_export.build_chart_audit_bundle(
        session, _uuid(case_id, "case_id"), request))
    return result.model_dump(mode="json")


@server.tool()
def get_access_policy() -> dict[str, Any]:
    """读取当前 Agent 访问策略（只读自检）。

    只返回模式、已授权案件数、是否允许建案与来源，不返回任何案件标题或
    case_id。MCP 侧没有、也不会有任何授权、解锁或修改策略的工具：授权只能由
    承办人在本机终端执行 `scripts/lwb agent-grant <case_id>`。
    """
    return agent_access.policy_summary()


def build_server(enabled_modules: Iterable[str] | None = None) -> FastMCP:
    """A stdio server exposing only the tools of the enabled modules.

    The default (all modules) returns the module-level ``server`` unchanged, so
    an existing client sees byte-identical tool definitions.  A trimmed build
    registers the *same* decorated functions — the ``@_case_guard`` wrapper is
    what gets registered, so the fence travels with the tool — under their
    original names, and re-runs the startup audit on the new server before it is
    handed back.

    ``TOOL_MODULES`` is the only source of membership; a tool missing from it
    raises ``KeyError`` here rather than silently disappearing from a trimmed
    build.
    """
    enabled = ALL_MODULES if enabled_modules is None else tuple(enabled_modules)
    if set(ALL_MODULES) <= set(enabled):
        return server
    narrowed = WorkbenchMCP("legal-workbench")
    for tool in server._tool_manager.list_tools():  # noqa: SLF001 - the only listing API
        allowed = TOOL_MODULES[tool.fn.__name__]
        if not any(module in enabled for module in allowed):
            continue
        narrowed.add_tool(tool.fn, name=tool.name, description=tool.description)
    _enforce_case_fence(narrowed)
    return narrowed


def main(argv: list[str] | None = None) -> None:
    """Run the stdio MCP server.

    The MCP server is a single local process serving one caller: attribute the
    whole stdio session to it rather than threading an actor through 14 tools.
    stdout belongs to the protocol; every diagnostic already goes to stderr.

    ``--modules`` trims the exposed tool set for this process only; without it
    the configured ``LWB_MCP_MODULES`` (defaulting to ``LWB_ENABLED_MODULES``)
    decides, and an all-module build behaves exactly as before.
    """
    parser = argparse.ArgumentParser(prog="legal_workbench.mcp_server",
                                     description="素章 MCP 服务（stdio）")
    parser.add_argument("--modules", default=None, metavar="LIST",
                        help="逗号分隔的模块名；缺省读 LWB_MCP_MODULES，再缺省为全部")
    args, _unknown = parser.parse_known_args(argv)
    if args.modules:
        modules = parse_enabled_modules(args.modules)
    else:
        modules = load_settings().mcp_modules
    audit.set_context(actor="mcp", request_id=uuid.uuid4())
    build_server(modules).run(transport="stdio")


# --- 办案进度（actor=agent, entry=mcp）--------------------------------------
# 只暴露读取与 agent_commands 白名单内的写命令；确认/撤回不在此提供（K5/6.3）。

@server.tool()
@_case_guard
def get_progress(case_id: str) -> dict[str, Any]:
    """读取案件进度快照：节点树、关系、关联、待确认变更与变化序号。"""
    return _run(lambda s: progress.get_progress(s, _uuid(case_id, "case_id"))).model_dump(mode="json")


@server.tool()
def get_progress_rules() -> dict[str, Any]:
    """读取进度规则配置：种类、状态、包含关系、关系类型、模板片段、标题预设。"""
    from . import progress_rules
    return {"rules": progress_rules.get_rules()}


@server.tool()
@_case_guard
def progress_add_node(case_id: str, kind: str, title: str, request_key: str,
                      parent_id: str | None = None, state: str | None = None,
                      note: str | None = None) -> dict[str, Any]:
    """新建进度节点（Agent 修改进入待确认）。必须带 request_key 以幂等。"""
    payload = AddNodeInput(case_id=_uuid(case_id, "case_id"), kind=kind, title=title,
                           request_key=request_key,
                           parent_id=_uuid(parent_id, "parent_id") if parent_id else None,
                           state=state, note=note)
    return _run(lambda s: progress.add_node(s, payload, actor="agent", entry="mcp")).model_dump(mode="json")


@server.tool()
@_case_guard
def progress_update_node(case_id: str, node_id: str, expected_revision: int,
                         title: str | None = None, state: str | None = None,
                         note: str | None = None, clear_note: bool = False) -> dict[str, Any]:
    """修改进度节点（带 expected_revision 做 CAS）。

    只纳入实际提供的字段（审查 N1）：未提供的 title/state/note 不动；
    显式清空备注用 clear_note=True（None 过滤后无法表达显式 null）。
    """
    fields: dict[str, Any] = {}
    if title is not None:
        fields["title"] = title
    if state is not None:
        fields["state"] = state
    if clear_note:
        fields["note"] = None
    elif note is not None:
        fields["note"] = note
    payload = UpdateNodeInput(case_id=_uuid(case_id, "case_id"), node_id=_uuid(node_id, "node_id"),
                              expected_revision=expected_revision,
                              changes=NodeChanges(**fields))
    return _run(lambda s: progress.update_node(s, payload, actor="agent", entry="mcp")).model_dump(mode="json")


@server.tool()
@_case_guard
def progress_set_active_stage(case_id: str, stage_id: str, expected_revision: int) -> dict[str, Any]:
    """把某阶段设为进行中（同程序原进行中阶段记为已完成，一条变更）。"""
    payload = SetActiveStageInput(case_id=_uuid(case_id, "case_id"),
                                  stage_id=_uuid(stage_id, "stage_id"),
                                  expected_revision=expected_revision)
    return _run(lambda s: progress.set_active_stage(s, payload, actor="agent", entry="mcp")).model_dump(mode="json")


@server.tool()
@_case_guard
def progress_move_node(case_id: str, node_id: str, expected_revision: int,
                       new_parent_id: str | None = None,
                       before_node_id: str | None = None) -> dict[str, Any]:
    """移动节点到新父级/位置（拒绝成环与违反包含规则）。"""
    payload = MoveNodeInput(case_id=_uuid(case_id, "case_id"), node_id=_uuid(node_id, "node_id"),
                            expected_revision=expected_revision,
                            new_parent_id=_uuid(new_parent_id, "new_parent_id") if new_parent_id else None,
                            before_node_id=_uuid(before_node_id, "before_node_id") if before_node_id else None)
    return _run(lambda s: progress.move_node(s, payload, actor="agent", entry="mcp")).model_dump(mode="json")


@server.tool()
@_case_guard
def progress_insert_fragment(case_id: str, fragment_key: str,
                             parent_id: str | None = None,
                             before_node_id: str | None = None,
                             request_key: str | None = None) -> dict[str, Any]:
    """在规则允许的位置插入模板片段（如二审、执行）。before_node_id 指定插到某节点之前（审查 N2）。"""
    payload = InsertFragmentInput(case_id=_uuid(case_id, "case_id"), fragment_key=fragment_key,
                                  parent_id=_uuid(parent_id, "parent_id") if parent_id else None,
                            before_node_id=_uuid(before_node_id, "before_node_id") if before_node_id else None,
                            request_key=request_key)
    return _run(lambda s: progress.insert_fragment(s, payload, actor="agent", entry="mcp")).model_dump(mode="json")


@server.tool()
@_case_guard
def progress_remove_node(case_id: str, node_id: str, expected_revision: int) -> dict[str, Any]:
    """软删除进度节点（须先移除或移动子节点）。"""
    payload = NodeRevisionInput(case_id=_uuid(case_id, "case_id"), node_id=_uuid(node_id, "node_id"),
                                expected_revision=expected_revision)
    return _run(lambda s: progress.remove_node(s, payload, actor="agent", entry="mcp")).model_dump(mode="json")


@server.tool()
@_case_guard
def progress_add_relation(case_id: str, from_node_id: str, to_node_id: str,
                          relation_type: str, note: str | None = None) -> dict[str, Any]:
    """建立非包含关系（首版 causes/relates）。"""
    payload = AddRelationInput(case_id=_uuid(case_id, "case_id"),
                               from_node_id=_uuid(from_node_id, "from_node_id"),
                               to_node_id=_uuid(to_node_id, "to_node_id"),
                               relation_type=relation_type, note=note)
    return _run(lambda s: progress.add_relation(s, payload, actor="agent", entry="mcp")).model_dump(mode="json")


@server.tool()
@_case_guard
def progress_link_material(case_id: str, node_id: str, material_id: str) -> dict[str, Any]:
    """把进度节点关联到同案材料。"""
    payload = LinkNodeInput(case_id=_uuid(case_id, "case_id"), node_id=_uuid(node_id, "node_id"),
                            target=LinkTarget(material_id=_uuid(material_id, "material_id")))
    return _run(lambda s: progress.link_node(s, payload, actor="agent", entry="mcp")).model_dump(mode="json")


@server.tool()
@_case_guard
def progress_link_analysis(case_id: str, node_id: str, analysis_id: str) -> dict[str, Any]:
    """把进度节点关联到同案分析（审查：P3 入口覆盖）。"""
    payload = LinkNodeInput(case_id=_uuid(case_id, "case_id"), node_id=_uuid(node_id, "node_id"),
                            target=LinkTarget(analysis_id=_uuid(analysis_id, "analysis_id")))
    return _run(lambda s: progress.link_node(s, payload, actor="agent", entry="mcp")).model_dump(mode="json")


@server.tool()
@_case_guard
def progress_link_annotation(case_id: str, node_id: str, annotation_id: str) -> dict[str, Any]:
    """把进度节点关联到同案标注（审查：P3 入口覆盖）。"""
    payload = LinkNodeInput(case_id=_uuid(case_id, "case_id"), node_id=_uuid(node_id, "node_id"),
                            target=LinkTarget(annotation_id=_uuid(annotation_id, "annotation_id")))
    return _run(lambda s: progress.link_node(s, payload, actor="agent", entry="mcp")).model_dump(mode="json")


@server.tool()
@_case_guard
def progress_remove_relation(case_id: str, relation_id: str) -> dict[str, Any]:
    """移除非包含关系（软删除，审查：P3 入口覆盖）。"""
    payload = RemoveRelationInput(case_id=_uuid(case_id, "case_id"),
                                  relation_id=_uuid(relation_id, "relation_id"))
    return _run(lambda s: progress.remove_relation(s, payload, actor="agent", entry="mcp")).model_dump(mode="json")


@server.tool()
@_case_guard
def progress_unlink(case_id: str, link_id: str) -> dict[str, Any]:
    """解除进度节点的业务关联（审查：P3 入口覆盖）。"""
    payload = UnlinkInput(case_id=_uuid(case_id, "case_id"), link_id=_uuid(link_id, "link_id"))
    return _run(lambda s: progress.unlink_node(s, payload, actor="agent", entry="mcp")).model_dump(mode="json")


@server.tool()
@_case_guard
def list_case_checklists(case_id: str) -> dict[str, Any]:
    """读取案件阶段兜底文件核查清单与默认模板。"""
    return _run(lambda s: checklists.list_case_checklists(
        s, _uuid(case_id, "case_id"))).model_dump(mode="json")


@server.tool()
@_case_guard
def init_case_checklist(
    case_id: str,
    stage_key: str,
    progress_node_id: str | None = None,
    title: str | None = None,
    due_date: str | None = None,
) -> dict[str, Any]:
    """为指定阶段初始化兜底文件核查清单。"""
    from datetime import date as date_cls

    parsed_due = date_cls.fromisoformat(due_date) if due_date else None
    payload = InitChecklistInput(
        case_id=_uuid(case_id, "case_id"),
        progress_node_id=_uuid(progress_node_id, "progress_node_id") if progress_node_id else None,
        stage_key=stage_key,
        title=title,
        due_date=parsed_due,
    )
    return _run(lambda s: checklists.init_checklist(s, payload)).model_dump(mode="json")


@server.tool()
@_case_guard
def update_checklist_item(
    case_id: str,
    checklist_id: str,
    item_id: str,
    expected_revision: int,
    status: Literal["pending", "ready", "not_applicable"] | None = None,
    linked_material_id: str | None = None,
    clear_material: bool = False,
    note: str | None = None,
) -> dict[str, Any]:
    """更新阶段核查项状态、关联材料或备注（需带 expected_revision CAS）。"""
    kwargs: dict[str, Any] = {
        "case_id": _uuid(case_id, "case_id"),
        "checklist_id": _uuid(checklist_id, "checklist_id"),
        "item_id": _uuid(item_id, "item_id"),
        "expected_revision": expected_revision,
        "status": status,
        "linked_material_id": _uuid(linked_material_id, "linked_material_id") if linked_material_id else None,
        "clear_material": clear_material,
    }
    if note is not None:
        kwargs["note"] = note
    payload = UpdateChecklistItemInput(**kwargs)
    return _run(lambda s: checklists.update_item(s, payload)).model_dump(mode="json")


# --- 主体关系图与证据目录（actor=agent, entry=mcp）--------------------------
# 只暴露 graph_rules.AGENT_COMMANDS / EVIDENCE_AGENT_COMMANDS 内的写命令与只读查询。
# 快照冻结/恢复、客户同意、证据复核与确认/撤回一律不在此提供（D3 / 检查清单 2）。

@server.tool()
@_case_guard
def get_graph(case_id: str, graph_id: str | None = None) -> dict[str, Any]:
    """读取关系图工作区：主体、别名、关系、出处、分图、布局、快照、目录与待确认变更。"""
    from . import graph
    return _run(lambda s: graph.get_workspace(
        s, _uuid(case_id, "case_id"),
        _uuid(graph_id, "graph_id") if graph_id else None)).model_dump(mode="json")


@server.tool()
def get_graph_rules() -> dict[str, Any]:
    """读取关系图规则：主体类型、诉讼角色、关系类型、四档可信状态、阶段预设与 Agent 白名单。"""
    from . import graph_rules
    return {"rules": graph_rules.get_rules()}


@server.tool()
@_case_guard
def get_graph_snapshot(case_id: str, snapshot_id: str) -> dict[str, Any]:
    """读取一份已冻结快照（只读；冻结内容不可修改）。"""
    from . import graph
    return _run(lambda s: graph.get_snapshot(
        s, _uuid(case_id, "case_id"),
        _uuid(snapshot_id, "snapshot_id"))).model_dump(mode="json")


@server.tool()
@_case_guard
def graph_removal_impact(case_id: str, entity_id: str | None = None,
                         relation_id: str | None = None) -> dict[str, Any]:
    """删除主体/关系前查询受影响的图清单与数量。"""
    from . import graph
    return _run(lambda s: graph.get_removal_impact(
        s, _uuid(case_id, "case_id"),
        entity_id=_uuid(entity_id, "entity_id") if entity_id else None,
        relation_id=_uuid(relation_id, "relation_id") if relation_id else None,
    )).model_dump(mode="json")


@server.tool()
@_case_guard
def graph_add_entity(case_id: str, kind: str, name: str, request_key: str,
                     roles: list[str] | None = None, note: str | None = None,
                     graph_id: str | None = None) -> dict[str, Any]:
    """新建主体（Agent 修改进入待确认）。必须带 request_key 以幂等。"""
    from . import graph
    from .schemas import AddEntityInput
    payload = AddEntityInput(
        case_id=_uuid(case_id, "case_id"), kind=kind, name=name, roles=roles or [],
        note=note, graph_id=_uuid(graph_id, "graph_id") if graph_id else None,
        request_key=request_key)
    return _run(lambda s: graph.add_entity(s, payload, actor="agent", entry="mcp")).model_dump(mode="json")


@server.tool()
@_case_guard
def graph_update_entity(case_id: str, entity_id: str, expected_revision: int,
                        kind: str | None = None, name: str | None = None,
                        roles: list[str] | None = None, note: str | None = None,
                        clear_note: bool = False) -> dict[str, Any]:
    """修改主体（CAS）。只提交实际提供的字段；清空备注用 clear_note=True。"""
    from . import graph
    from .schemas import EntityChanges, UpdateEntityInput
    fields: dict[str, Any] = {}
    if kind is not None:
        fields["kind"] = kind
    if name is not None:
        fields["name"] = name
    if roles is not None:
        fields["roles"] = roles
    if clear_note:
        fields["note"] = None
    elif note is not None:
        fields["note"] = note
    payload = UpdateEntityInput(case_id=_uuid(case_id, "case_id"),
                                entity_id=_uuid(entity_id, "entity_id"),
                                expected_revision=expected_revision,
                                changes=EntityChanges(**fields))
    return _run(lambda s: graph.update_entity(s, payload, actor="agent", entry="mcp")).model_dump(mode="json")


# --- 诉请金额（actor=agent, entry=mcp）--------------------------------------
# 与进度一致：只暴露查询、候选检索与白名单写命令；确认/撤回不在此提供。

CLAIM_CATEGORIES = ("principal", "interest", "liquidated_damages", "expense", "deduction", "other")


def _claim_category(value: str) -> str:
    if value not in CLAIM_CATEGORIES:
        raise WorkbenchError(ErrorCode.INVALID_INPUT,
                             f"金额类别须为：{'、'.join(CLAIM_CATEGORIES)}", {"category": value})
    return value


@server.tool()
@_case_guard
def get_claims(case_id: str) -> dict[str, Any]:
    """读取案件诉请金额快照：分组、金额项、组小计、分币种总计、待确认候选与序号。"""
    from . import claims
    return _run(lambda s: claims.get_claims(s, _uuid(case_id, "case_id"))).model_dump(mode="json")


@server.tool()
@_case_guard
def claim_amount_candidates(case_id: str, query: str | None = None) -> dict[str, Any]:
    """检索本案已抽取的金额精确值候选（带出处片段/材料），用于带入金额。"""
    from . import claims
    return _run(lambda s: claims.list_amount_candidates(
        s, _uuid(case_id, "case_id"), query=query)).model_dump(mode="json")


@server.tool()
@_case_guard
def claim_add_group(case_id: str, title: str, request_key: str, currency: str = "CNY",
                    include_in_total: bool = True, note: str | None = None) -> dict[str, Any]:
    """提交诉请分组候选（进入待确认，人工确认后才写入明细）。必须带 request_key。"""
    from . import claims
    from .schemas import AddClaimGroupInput
    payload = AddClaimGroupInput(case_id=_uuid(case_id, "case_id"), title=title,
                                 request_key=request_key, currency=currency,
                                 include_in_total=include_in_total, note=note)
    return _run(lambda s: claims.add_group(s, payload, actor="agent", entry="mcp")).model_dump(mode="json")


@server.tool()
@_case_guard
def graph_add_alias(case_id: str, entity_id: str, alias: str) -> dict[str, Any]:
    """给主体加别名（同名不自动合并，重复别名被拒）。"""
    from . import graph
    from .schemas import AddAliasInput
    payload = AddAliasInput(case_id=_uuid(case_id, "case_id"),
                            entity_id=_uuid(entity_id, "entity_id"), alias=alias)
    return _run(lambda s: graph.add_alias(s, payload, actor="agent", entry="mcp")).model_dump(mode="json")


@server.tool()
@_case_guard
def graph_add_relation(case_id: str, from_entity_id: str, to_entity_id: str, kind: str,
                       credibility: str, request_key: str, label: str | None = None,
                       directed: bool = True, note: str | None = None,
                       graph_id: str | None = None,
                       share_pct: float | None = None, amount_cents: int | None = None,
                       currency: str | None = None, date_start: str | None = None,
                       date_end: str | None = None) -> dict[str, Any]:
    """新建关系（Agent 修改进入待确认）。「有证据」须先以其他状态建立并补出处。"""
    from datetime import date

    from . import graph
    from .schemas import AddGraphRelationInput, RelationAttrs
    attrs = RelationAttrs(
        share_pct=share_pct, amount_cents=amount_cents, currency=currency,
        date_start=date.fromisoformat(date_start) if date_start else None,
        date_end=date.fromisoformat(date_end) if date_end else None)
    payload = AddGraphRelationInput(
        case_id=_uuid(case_id, "case_id"),
        from_entity_id=_uuid(from_entity_id, "from_entity_id"),
        to_entity_id=_uuid(to_entity_id, "to_entity_id"), kind=kind, label=label,
        credibility=credibility, directed=directed, attrs=attrs, note=note,
        graph_id=_uuid(graph_id, "graph_id") if graph_id else None,
        request_key=request_key)
    return _run(lambda s: graph.add_relation(s, payload, actor="agent", entry="mcp")).model_dump(mode="json")


@server.tool()
@_case_guard
def graph_update_relation(case_id: str, relation_id: str, expected_revision: int,
                          kind: str | None = None, label: str | None = None,
                          credibility: str | None = None, directed: bool | None = None,
                          note: str | None = None, clear_note: bool = False) -> dict[str, Any]:
    """修改关系（CAS）。只提交实际提供的字段；「有证据」仍须已有已确认出处。"""
    from . import graph
    from .schemas import RelationChanges, UpdateRelationInput
    fields: dict[str, Any] = {}
    for key, value in (("kind", kind), ("label", label), ("credibility", credibility),
                       ("directed", directed)):
        if value is not None:
            fields[key] = value
    if clear_note:
        fields["note"] = None
    elif note is not None:
        fields["note"] = note
    payload = UpdateRelationInput(case_id=_uuid(case_id, "case_id"),
                                  relation_id=_uuid(relation_id, "relation_id"),
                                  expected_revision=expected_revision,
                                  changes=RelationChanges(**fields))
    return _run(lambda s: graph.update_relation(s, payload, actor="agent", entry="mcp")).model_dump(mode="json")


@server.tool()
@_case_guard
def graph_add_source(case_id: str, request_key: str, proves: str | None = None,
                     entity_id: str | None = None, relation_id: str | None = None,
                     segment_id: str | None = None, material_id: str | None = None,
                     annotation_id: str | None = None) -> dict[str, Any]:
    """给主体或关系加出处：片段 / 材料 / 标注三选一，挂在主体或关系之一。"""
    from . import graph
    from .schemas import AddSourceInput, SourceRefInput
    payload = AddSourceInput(
        case_id=_uuid(case_id, "case_id"),
        entity_id=_uuid(entity_id, "entity_id") if entity_id else None,
        relation_id=_uuid(relation_id, "relation_id") if relation_id else None,
        ref=SourceRefInput(
            segment_id=_uuid(segment_id, "segment_id") if segment_id else None,
            material_id=_uuid(material_id, "material_id") if material_id else None,
            annotation_id=_uuid(annotation_id, "annotation_id") if annotation_id else None),
        proves=proves, request_key=request_key)
    return _run(lambda s: graph.add_source(s, payload, actor="agent", entry="mcp")).model_dump(mode="json")


@server.tool()
@_case_guard
def graph_create_graph(case_id: str, title: str, request_key: str,
                       description: str | None = None) -> dict[str, Any]:
    """新建一张命名关系图（一案多图；主体与关系仍为案件级共享）。"""
    from . import graph
    from .schemas import CreateGraphInput
    payload = CreateGraphInput(case_id=_uuid(case_id, "case_id"), title=title,
                               description=description, request_key=request_key)
    return _run(lambda s: graph.create_graph(s, payload, actor="agent", entry="mcp")).model_dump(mode="json")


@server.tool()
@_case_guard
def graph_update_graph(case_id: str, graph_id: str, expected_revision: int,
                       title: str | None = None, description: str | None = None) -> dict[str, Any]:
    """重命名关系图或修改说明（CAS）。"""
    from . import graph
    from .schemas import GraphChanges, UpdateGraphInput
    fields = {key: value for key, value in
              (("title", title), ("description", description)) if value is not None}
    payload = UpdateGraphInput(case_id=_uuid(case_id, "case_id"),
                               graph_id=_uuid(graph_id, "graph_id"),
                               expected_revision=expected_revision,
                               changes=GraphChanges(**fields))
    return _run(lambda s: graph.update_graph(s, payload, actor="agent", entry="mcp")).model_dump(mode="json")


@server.tool()
@_case_guard
def graph_add_to_graph(case_id: str, graph_id: str, entity_ids: list[str] | None = None,
                       relation_ids: list[str] | None = None) -> dict[str, Any]:
    """把案件主体/关系加入某张图；关系的两端主体会自动纳入本图。"""
    from . import graph
    from .schemas import AddToGraphInput
    payload = AddToGraphInput(
        case_id=_uuid(case_id, "case_id"), graph_id=_uuid(graph_id, "graph_id"),
        entity_ids=[_uuid(item, "entity_id") for item in (entity_ids or [])],
        relation_ids=[_uuid(item, "relation_id") for item in (relation_ids or [])])
    return _run(lambda s: graph.add_to_graph(s, payload, actor="agent", entry="mcp")).model_dump(mode="json")


@server.tool()
@_case_guard
def get_evidence_catalog(case_id: str) -> dict[str, Any]:
    """读取证据目录：分组、条目、绑定、材料清单与当前编号。"""
    from . import evidence_catalog
    return _run(lambda s: evidence_catalog.get_catalog(
        s, _uuid(case_id, "case_id"))).model_dump(mode="json")


@server.tool()
@_case_guard
def evidence_add_group(case_id: str, title: str, request_key: str,
                       purpose: str | None = None) -> dict[str, Any]:
    """新建证据分组（Agent 修改进入待确认）。"""
    from . import evidence_catalog
    from .schemas import AddEvidenceGroupInput
    payload = AddEvidenceGroupInput(case_id=_uuid(case_id, "case_id"), title=title,
                                    purpose=purpose, request_key=request_key)
    return _run(lambda s: evidence_catalog.add_group(
        s, payload, actor="agent", entry="mcp")).model_dump(mode="json")


@server.tool()
@_case_guard
def evidence_add_item(case_id: str, group_id: str, title: str, request_key: str,
                      purpose: str | None = None) -> dict[str, Any]:
    """新建证据条目（Agent 修改进入待确认）。"""
    from . import evidence_catalog
    from .schemas import AddEvidenceItemInput
    payload = AddEvidenceItemInput(case_id=_uuid(case_id, "case_id"),
                                   group_id=_uuid(group_id, "group_id"), title=title,
                                   purpose=purpose, request_key=request_key)
    return _run(lambda s: evidence_catalog.add_item(
        s, payload, actor="agent", entry="mcp")).model_dump(mode="json")


@server.tool()
@_case_guard
def evidence_update_item(case_id: str, item_id: str, expected_revision: int,
                         title: str | None = None, purpose: str | None = None) -> dict[str, Any]:
    """修改证据条目的名称或证明目的（CAS）。"""
    from . import evidence_catalog
    from .schemas import EvidenceItemChanges, UpdateEvidenceItemInput
    fields = {key: value for key, value in
              (("title", title), ("purpose", purpose)) if value is not None}
    payload = UpdateEvidenceItemInput(case_id=_uuid(case_id, "case_id"),
                                      item_id=_uuid(item_id, "item_id"),
                                      expected_revision=expected_revision,
                                      changes=EvidenceItemChanges(**fields))
    return _run(lambda s: evidence_catalog.update_item(
        s, payload, actor="agent", entry="mcp")).model_dump(mode="json")


@server.tool()
@_case_guard
def evidence_add_binding(case_id: str, item_id: str, material_id: str, request_key: str,
                         page_start: int | None = None,
                         page_end: int | None = None) -> dict[str, Any]:
    """给证据条目绑定材料与页码范围（Agent 提交为待确认，确认前不参与编号）。"""
    from . import evidence_catalog
    from .schemas import AddEvidenceBindingInput
    payload = AddEvidenceBindingInput(
        case_id=_uuid(case_id, "case_id"), item_id=_uuid(item_id, "item_id"),
        material_id=_uuid(material_id, "material_id"), page_start=page_start,
        page_end=page_end, request_key=request_key)
    return _run(lambda s: evidence_catalog.add_binding(
        s, payload, actor="agent", entry="mcp")).model_dump(mode="json")


@server.tool()
@_case_guard
def evidence_import_catalog(case_id: str, import_material_id: str, rows: list[dict[str, Any]],
                            request_key: str) -> dict[str, Any]:
    """提交外部 Word/Excel 目录解析出的草稿（待确认，确认前不参与编号）。"""
    from . import evidence_catalog
    from .schemas import ImportEvidenceCatalogInput
    payload = ImportEvidenceCatalogInput(
        case_id=_uuid(case_id, "case_id"),
        import_material_id=_uuid(import_material_id, "import_material_id"),
        rows=[dict(row) for row in rows], request_key=request_key)
    return _run(lambda s: evidence_catalog.import_catalog(
        s, payload, actor="agent", entry="mcp")).model_dump(mode="json")


@server.tool()
@_case_guard
def claim_update_group(case_id: str, group_id: str, expected_revision: int, request_key: str,
                       title: str | None = None, currency: str | None = None,
                       include_in_total: bool | None = None, note: str | None = None,
                       clear_note: bool = False) -> dict[str, Any]:
    """提交分组修改候选（带 expected_revision 做 CAS）。

    只纳入实际提供的字段；显式清空备注用 clear_note=True。Agent 必须带
    request_key：同一键重放返回原变更，命令/内容不同则冲突。
    """
    from . import claims
    from .schemas import ClaimGroupChanges, UpdateClaimGroupInput
    fields: dict[str, Any] = {}
    if title is not None:
        fields["title"] = title
    if currency is not None:
        fields["currency"] = currency
    if include_in_total is not None:
        fields["include_in_total"] = include_in_total
    if clear_note:
        fields["note"] = None
    elif note is not None:
        fields["note"] = note
    payload = UpdateClaimGroupInput(case_id=_uuid(case_id, "case_id"),
                                    group_id=_uuid(group_id, "group_id"),
                                    expected_revision=expected_revision,
                                    changes=ClaimGroupChanges(**fields),
                                    request_key=request_key)
    return _run(lambda s: claims.update_group(s, payload, actor="agent", entry="mcp")).model_dump(mode="json")


@server.tool()
@_case_guard
def claim_add_item(case_id: str, group_id: str, title: str, category: str,
                   amount_cents: StrictCents, request_key: str, calc_note: str | None = None,
                   segment_id: str | None = None, material_id: str | None = None,
                   annotation_id: str | None = None) -> dict[str, Any]:
    """提交金额项候选（整数分，进入待确认）。出处三选一：segment/material/annotation。"""
    from . import claims
    from .schemas import AddClaimItemInput
    payload = AddClaimItemInput(
        case_id=_uuid(case_id, "case_id"), group_id=_uuid(group_id, "group_id"),
        title=title, category=_claim_category(category), amount_cents=amount_cents,
        calc_note=calc_note, request_key=request_key,
        segment_id=_uuid(segment_id, "segment_id") if segment_id else None,
        material_id=_uuid(material_id, "material_id") if material_id else None,
        annotation_id=_uuid(annotation_id, "annotation_id") if annotation_id else None)
    return _run(lambda s: claims.add_item(s, payload, actor="agent", entry="mcp")).model_dump(mode="json")


@server.tool()
@_case_guard
def claim_update_item(case_id: str, item_id: str, expected_revision: int, request_key: str,
                      title: str | None = None, category: str | None = None,
                      amount_cents: StrictCents | None = None, calc_note: str | None = None,
                      clear_calc_note: bool = False, segment_id: str | None = None,
                      material_id: str | None = None, annotation_id: str | None = None,
                      clear_source: bool = False) -> dict[str, Any]:
    """提交金额项修改候选（带 expected_revision 做 CAS）。

    只纳入实际提供的字段；出处提供任一 id 即整体替换，clear_source=True 清空出处。
    Agent 必须带 request_key：同一键重放返回原变更，命令/内容不同则冲突。
    """
    from . import claims
    from .schemas import ClaimItemChanges, UpdateClaimItemInput
    fields: dict[str, Any] = {}
    if title is not None:
        fields["title"] = title
    if category is not None:
        fields["category"] = _claim_category(category)
    if amount_cents is not None:
        fields["amount_cents"] = amount_cents
    if clear_calc_note:
        fields["calc_note"] = None
    elif calc_note is not None:
        fields["calc_note"] = calc_note
    sources = {"segment_id": segment_id, "material_id": material_id,
               "annotation_id": annotation_id}
    if clear_source:
        fields.update({name: None for name in sources})
    elif any(value is not None for value in sources.values()):
        fields.update({name: _uuid(value, name) if value else None
                       for name, value in sources.items()})
    payload = UpdateClaimItemInput(case_id=_uuid(case_id, "case_id"),
                                   item_id=_uuid(item_id, "item_id"),
                                   expected_revision=expected_revision,
                                   changes=ClaimItemChanges(**fields),
                                   request_key=request_key)
    return _run(lambda s: claims.update_item(s, payload, actor="agent", entry="mcp")).model_dump(mode="json")


@server.tool()
@_case_guard
def list_fact_events(
    case_id: str,
    track: Literal["contract", "fund", "communication", "procedure"] | None = None,
) -> dict[str, Any]:
    """读取案件多轨事实时间线与可用日期候选。"""
    from . import facts_timeline

    return _run(
        lambda s: facts_timeline.list_events(s, _uuid(case_id, "case_id"), track=track)
    ).model_dump(mode="json")


@server.tool()
@_case_guard
def add_fact_event(
    case_id: str,
    track: Literal["contract", "fund", "communication", "procedure"],
    occurred_on: str,
    title: str,
    summary: str | None = None,
    amount_cents: StrictCents | None = None,
    currency: str | None = None,
    material_id: str | None = None,
    source_ref: str | None = None,
) -> dict[str, Any]:
    """提交多轨事实事件候选（agent 写入默认待人工确认）。"""
    from datetime import date as date_cls
    from . import facts_timeline
    from .schemas import CreateFactEventInput

    payload = CreateFactEventInput(
        case_id=_uuid(case_id, "case_id"),
        track=track,
        occurred_on=date_cls.fromisoformat(occurred_on),
        title=title,
        summary=summary,
        amount_cents=amount_cents,
        currency=currency,
        material_id=_uuid(material_id, "material_id") if material_id else None,
        source_ref=source_ref,
    )
    return _run(lambda s: facts_timeline.create_event(s, payload, actor="agent")).model_dump(mode="json")


@server.tool()
@_case_guard
def get_evidence_matrix(case_id: str) -> dict[str, Any]:
    """读取证据—待证事实二维覆盖矩阵与缺口分析。"""
    from . import evidence_matrix

    return _run(lambda s: evidence_matrix.get_matrix(s, _uuid(case_id, "case_id"))).model_dump(mode="json")


@server.tool()
@_case_guard
def add_matrix_proposition(
    case_id: str,
    title: str,
    category: str | None = None,
) -> dict[str, Any]:
    """提交新增待证事实矩阵列候选（Agent 写入默认待确认，不直接改正式矩阵）。"""
    from . import evidence_matrix
    from .schemas import ProposeMatrixPropositionInput

    payload = ProposeMatrixPropositionInput(
        case_id=_uuid(case_id, "case_id"),
        title=title,
        category=category,
    )
    return _run(lambda s: evidence_matrix.propose_proposition(s, payload)).model_dump(mode="json")


@server.tool()
@_case_guard
def upsert_matrix_cell(
    case_id: str,
    proposition_id: str,
    strength: Literal["direct", "indirect", "isolated", "rebutted"],
    evidence_item_id: str | None = None,
    material_id: str | None = None,
    note: str | None = None,
    source_ref: str | None = None,
    expected_revision: int | None = None,
    clear_note: bool = False,
    clear_source: bool = False,
) -> dict[str, Any]:
    """提交矩阵单元格写入候选（evidence_item_id 与 material_id 二选一，待确认）。

    省略的 note/source_ref 保留正式单元格原值；显式清空请用 clear_note/clear_source。
    source_ref 必须是本案真实片段（UUID 或 seg:UUID）；既有格必须带 expected_revision
    做 CAS，缺失或过期返回 conflict/invalid_input。
    """
    from . import evidence_matrix
    from .schemas import ProposeMatrixCellInput

    fields: dict[str, Any] = {}
    if note is not None:
        fields["note"] = note
    if source_ref is not None:
        fields["source_ref"] = source_ref
    payload = ProposeMatrixCellInput(
        case_id=_uuid(case_id, "case_id"),
        proposition_id=_uuid(proposition_id, "proposition_id"),
        evidence_item_id=_uuid(evidence_item_id, "evidence_item_id") if evidence_item_id else None,
        material_id=_uuid(material_id, "material_id") if material_id else None,
        strength=strength,
        expected_revision=expected_revision,
        clear_note=clear_note,
        clear_source=clear_source,
        **fields,
    )
    return _run(lambda s: evidence_matrix.propose_cell(s, payload)).model_dump(mode="json")


@server.tool()
@_case_guard
def get_dispute_tree(case_id: str) -> dict[str, Any]:
    """读取争点—要件攻防树（含薄弱要件标记与待确认数）。"""
    from . import dispute_tree

    return _run(lambda s: dispute_tree.get_tree(s, _uuid(case_id, "case_id"))).model_dump(mode="json")


@server.tool()
@_case_guard
def add_dispute_node(
    case_id: str,
    kind: Literal["claim", "element", "issue", "offense", "defense"],
    title: str,
    side: Literal["ours", "theirs", "neutral"] = "neutral",
    parent_id: str | None = None,
    summary: str | None = None,
    strength: Literal["strong", "medium", "weak"] | None = None,
    claim_item_id: str | None = None,
    source_ref: str | None = None,
) -> dict[str, Any]:
    """提交争点攻防节点候选（agent 写入默认 pending 待确认）。"""
    from . import dispute_tree
    from .schemas import AddDisputeNodeInput

    payload = AddDisputeNodeInput(
        case_id=_uuid(case_id, "case_id"),
        parent_id=_uuid(parent_id, "parent_id") if parent_id else None,
        kind=kind,
        side=side,
        title=title,
        summary=summary,
        strength=strength,
        claim_item_id=_uuid(claim_item_id, "claim_item_id") if claim_item_id else None,
        source_ref=source_ref,
    )
    return _run(lambda s: dispute_tree.add_node(s, payload, actor="agent")).model_dump(mode="json")


@server.tool()
@_case_guard
def get_claim_exposure(case_id: str) -> dict[str, Any]:
    """按币种独立计算保守/基准/乐观三档风险敞口区间（纯整数分）。"""
    from . import claims

    return _run(lambda s: claims.get_exposure(s, _uuid(case_id, "case_id"))).model_dump(mode="json")


@server.tool()
@_case_guard
def save_claim_scenario(
    case_id: str,
    scenario_kind: Literal["conservative", "baseline", "optimistic"],
    recovery_rate_bps: StrictBps,
    currency: str = "CNY",
    litigation_cost_cents: StrictCents = 0,
    note: str | None = None,
    scenario_id: str | None = None,
    expected_revision: StrictRevision | None = None,
) -> dict[str, Any]:
    """配置或更新案件风险敞口情景参数（整数万分比与整数分）。

    创建/更新合同与 HTTP 一致：省略 ``scenario_id`` 与 ``expected_revision`` 即首建
    （同案同币种同档位已存在会冲突）；两者同时给出才按 id + revision 更新。
    金额与基点用严格整数类型，JSON 布尔或浮点在此处即被拒绝，而不是被静默取整。
    """
    from . import claims
    from .schemas import SaveClaimScenarioInput

    payload = SaveClaimScenarioInput(
        case_id=_uuid(case_id, "case_id"),
        scenario_kind=scenario_kind,
        currency=currency,
        recovery_rate_bps=recovery_rate_bps,
        litigation_cost_cents=litigation_cost_cents,
        note=note,
        scenario_id=_uuid(scenario_id, "scenario_id") if scenario_id else None,
        expected_revision=expected_revision,
    )
    return _run(lambda s: claims.save_scenario(s, payload)).model_dump(mode="json")


@server.tool()
@_case_guard
def list_review_links(
    case_id: str,
    analysis_id: str | None = None,
    analysis_version_id: str | None = None,
    document_sha256: str | None = None,
) -> dict[str, Any]:
    """读取左右分屏文件核对台的已登记锚点（可按分析版本或粘贴正文摘要过滤）。"""
    from . import review_workbench

    return _run(
        lambda s: review_workbench.list_links(
            s,
            _uuid(case_id, "case_id"),
            analysis_id=_uuid(analysis_id, "analysis_id") if analysis_id else None,
            analysis_version_id=(
                _uuid(analysis_version_id, "analysis_version_id") if analysis_version_id else None
            ),
            document_sha256=document_sha256,
        )
    ).model_dump(mode="json")


@server.tool()
@_case_guard
def add_review_link(
    case_id: str,
    anchor_text: str,
    anchor_kind: Literal["number", "date", "entity", "identifier", "legal_relation"],
    char_start: int,
    char_end: int,
    analysis_id: str | None = None,
    analysis_version_id: str | None = None,
    document_text: str | None = None,
    source_ref: str | None = None,
    target_material_id: str | None = None,
    page_no: int | None = None,
    note: str | None = None,
) -> dict[str, Any]:
    """写入分屏核对台锚点候选（含 legal_relation 法律关系归纳锚点，agent 写入默认 pending 待确认）。

    省略 ``analysis_version_id`` 时绑定该分析的真实当前版本；绑定正文 offset 必须与
    对应原文一致。``document_text`` 仅用于核对 offset 与生成摘要，绝不落正文副本。
    """
    from . import review_workbench
    from .schemas import CreateReviewLinkInput

    payload = CreateReviewLinkInput(
        case_id=_uuid(case_id, "case_id"),
        analysis_id=_uuid(analysis_id, "analysis_id") if analysis_id else None,
        analysis_version_id=(
            _uuid(analysis_version_id, "analysis_version_id") if analysis_version_id else None
        ),
        document_text=document_text,
        anchor_text=anchor_text,
        anchor_kind=anchor_kind,
        char_start=char_start,
        char_end=char_end,
        source_ref=source_ref,
        target_material_id=_uuid(target_material_id, "target_material_id") if target_material_id else None,
        page_no=page_no,
        note=note,
    )
    return _run(lambda s: review_workbench.create_link(s, payload, origin="agent")).model_dump(mode="json")


# Registration is complete at this point, so the fence audit can run once at
# import: a tool that takes ``case_id`` without ``@_case_guard`` aborts the
# process instead of quietly serving an unauthorised read.
_enforce_case_fence()


if __name__ == "__main__":
    main()
