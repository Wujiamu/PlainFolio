"""External export and read-only source bundles use TEST-ONLY PostgreSQL fixtures."""
import uuid

import pytest

from legal_workbench import chart_export as export, evidence_catalog, graph
from legal_workbench.errors import ErrorCode, WorkbenchError
from legal_workbench.schemas import (
    AddEvidenceBindingInput, AddEvidenceGroupInput, AddEvidenceItemInput,
    AddEntityInput, AddGraphRelationInput, AddSourceInput, RelationChanges,
    SourceRefInput, UpdateRelationInput,
)
from .factories import create_case
from .test_claims import _group, _item
from .test_graph_snapshot import _freeze, _setup


def _catalog(db, case):
    actor = dict(actor="human", entry="local-web")
    cid = case["case_id"]
    catalog = evidence_catalog.add_group(db, AddEvidenceGroupInput(
        case_id=cid, title="TEST-ONLY 第一组"), **actor)
    catalog = evidence_catalog.add_item(db, AddEvidenceItemInput(
        case_id=cid, group_id=catalog.groups[0].id, title="TEST-ONLY 目录合同"), **actor)
    evidence_catalog.add_binding(db, AddEvidenceBindingInput(
        case_id=cid, item_id=catalog.items[0].id, material_id=case["material_id"]), **actor)


def test_graph_projection_filters_and_uses_live_catalog_on_frozen_sources(db):
    case, graph_id, a, b, relation, _ = _setup(db)
    cid = case["case_id"]
    graph.update_relation(db, UpdateRelationInput(
        case_id=cid, relation_id=relation.id, expected_revision=relation.revision,
        changes=RelationChanges(note="不应泄漏的关系备注")), actor="human", entry="local-web")
    graph.add_relation(db, AddGraphRelationInput(
        case_id=cid, from_entity_id=b.id, to_entity_id=a.id, graph_id=graph_id,
        kind="affiliate", credibility="ruled_out", label="不应泄漏的排除关系"),
        actor="human", entry="local-web")
    snap = _freeze(db, cid, graph_id).snapshots[0]
    req = export.CitationRequest(chart_type="graph", target_id=graph_id,
                                 profile="court", snapshot_id=snap.id)
    with pytest.raises(WorkbenchError) as blocked:
        export.chart_citation_table(db, cid, req)
    assert blocked.value.code == ErrorCode.CONFLICT
    assert "uncataloged_source" in str(blocked.value.details)
    db.rollback()

    _catalog(db, case)
    table = export.chart_citation_table(db, cid, req)
    assert [(row.index, row.evidence_number, row.location) for row in table.rows] == [(1, "证据1-1", "第2页")]
    assert table.rows[0].evidence_name == "TEST-ONLY 目录合同"
    assert table.chart_meta.snapshot_version == 1
    bundle = export.build_chart_audit_bundle(db, cid, req)
    origin = next(a for a in bundle.assertions if a.object_type == "relation").sources[0]
    assert origin.segment_id == case["segment_id"] and origin.context == "TEST-ONLY 股权转让协议第一条"
    assert any("冻结时不同" in issue.message for issue in bundle.preflight.issues)
    assert "不应泄漏" not in bundle.model_dump_json()
    assert "不应泄漏" not in export.render_citation_table(table, "md")
    assert "不应泄漏" not in export.render_citation_table(table, "csv")


def test_pending_and_suspected_gate_and_same_case_checks(db):
    case, graph_id, a, b, _, _ = _setup(db)
    cid = case["case_id"]
    result = graph.add_relation(db, AddGraphRelationInput(
        case_id=cid, from_entity_id=b.id, to_entity_id=a.id, graph_id=graph_id,
        kind="affiliate", credibility="suspected"), actor="human", entry="local-web")
    suspect = next(item for item in result.relations if item.credibility == "suspected")
    snap = _freeze(db, cid, graph_id).snapshots[0]
    _catalog(db, case)
    req = export.CitationRequest(chart_type="graph", target_id=graph_id,
                                 profile="court", snapshot_id=snap.id)
    preflight = export.preflight_chart_export(db, cid, req)
    assert {issue.code for issue in preflight.issues if issue.severity == "blocker"} == {
        "missing_source", "suspected_in_court"}
    waivers = [export.ChartWaiver(code=issue.code, target_id=suspect.id, reason="TEST-ONLY 说明")
               for issue in preflight.issues if issue.severity == "blocker"]
    with pytest.raises(WorkbenchError) as error:
        export.chart_citation_table(db, cid, req.model_copy(update={"waivers": waivers}))
    assert error.value.code == ErrorCode.FORBIDDEN
    table = export.chart_citation_table(db, cid, req.model_copy(update={"waivers": waivers}), human=True)
    assert any(assertion.held_for_proof for assertion in table.assertions)
    assert "TEST-ONLY 说明" in export.render_citation_table(table, "md")
    graph.add_entity(db, AddEntityInput(
        case_id=cid, kind="person", name="绝不导出的待确认主体", graph_id=graph_id,
        request_key="TEST-ONLY pending"), actor="agent", entry="mcp")
    client = req.model_copy(update={"profile": "client", "snapshot_id": None})
    bundle = export.build_chart_audit_bundle(db, cid, client)
    assert "绝不导出" not in bundle.model_dump_json()
    assert any(issue.code == "pending_changes_present" and issue.severity == "warning"
               for issue in bundle.preflight.issues)
    assert any(issue.code == "pending_changes_present" and issue.severity == "blocker"
               for issue in export.preflight_chart_export(db, cid, req).issues)
    foreign = create_case(db)
    db.commit()
    with pytest.raises(WorkbenchError) as error:
        export.build_chart_audit_bundle(db, foreign, client)
    assert error.value.code == ErrorCode.CASE_MISMATCH


def test_claims_digest_covers_frozen_references_and_no_calc_notes(db):
    case, *_ = _setup(db)
    cid = case["case_id"]
    _catalog(db, case)
    group = _group(db, cid).groups[0]
    _item(db, cid, group.id, 500_00, segment_id=case["segment_id"])
    req = export.CitationRequest(chart_type="claims", target_id=group.id, profile="court")
    result = export.build_chart_audit_bundle(db, cid, req)
    table = export.chart_citation_table(db, cid, req)
    assert result.chart_meta.digest == table.chart_meta.digest and len(result.chart_meta.digest) == 64
    assert result.chart_meta.frozen_at is not None
    assert result.assertions[0].amount_cents == 500_00
    assert result.assertions[0].sources[0].context.startswith("TEST-ONLY")
    assert "calc_note" not in result.model_dump_json()
    assert "relative_source" not in result.model_dump_json()


def test_claims_pending_isolation_and_csv_formula_escape(db):
    from legal_workbench import claims
    from legal_workbench.schemas import (
        AddClaimGroupInput, AddClaimItemInput, ClaimItemChanges, UpdateClaimItemInput,
    )

    case, graph_id, *_ = _setup(db)
    cid = case["case_id"]
    _catalog(db, case)
    group = _group(db, cid).groups[0]
    snap = _item(db, cid, group.id, 100_00, title="=CMD|已确认本金", segment_id=case["segment_id"])
    confirmed_item = snap.items[0]

    # Test CSV formula escaping cleanly on confirmed group before staging pending changes
    suspect_snap = _item(db, cid, group.id, 250_00, title="@待核定费用")
    suspect_item = next(i for i in suspect_snap.items if i.title == "@待核定费用")
    waived_claims = export.CitationRequest(
        chart_type="claims", target_id=group.id, profile="court",
        waivers=[export.ChartWaiver(
            code="missing_source", target_id=suspect_item.id, reason="=HYPERLINK(\"http://evil\",\"click\")",
        )],
    )
    table = export.chart_citation_table(db, cid, waived_claims, human=True)
    csv_out = export.render_citation_table(table, "csv")
    assert "'=CMD|已确认本金" in csv_out
    waived_leading = table.model_copy(update={
        "waivers": [export.ChartWaiver(
            code="=EVIL_CODE", target_id=suspect_item.id, reason="=1+1",
        )],
    })
    csv_leading = export.render_citation_table(waived_leading, "csv")
    assert "'=EVIL_CODE" in csv_leading

    # Agent pending proposals (new group, new item, update item) are staged only
    # and must never leak into external exports or audit bundles.
    claims.add_group(db, AddClaimGroupInput(
        case_id=cid, title="绝不外泄的待确认分组", request_key="agent-grp-1",
    ), actor="agent", entry="mcp")
    claims.add_item(db, AddClaimItemInput(
        case_id=cid, group_id=group.id, title="绝不外泄的待确认款项",
        category="interest", amount_cents=999_00, request_key="agent-item-1",
    ), actor="agent", entry="mcp")
    claims.update_item(db, UpdateClaimItemInput(
        case_id=cid, item_id=confirmed_item.id, expected_revision=confirmed_item.revision,
        changes=ClaimItemChanges(title="绝不外泄的待确认修改", amount_cents=888_00),
        request_key="agent-upd-1",
    ), actor="agent", entry="mcp")

    req_client = export.CitationRequest(chart_type="claims", target_id=group.id, profile="client")
    bundle_client = export.build_chart_audit_bundle(db, cid, req_client)
    dumped = bundle_client.model_dump_json()
    assert "绝不外泄" not in dumped
    assert "999.00" not in dumped and "888.00" not in dumped
    assert any(i.code == "pending_changes_present" and i.severity == "warning"
               for i in bundle_client.preflight.issues)

    # Confirm missing_snapshot and pending_changes_present blockers in court mode
    graph_court = export.CitationRequest(chart_type="graph", target_id=graph_id, profile="court")
    pref_missing = export.preflight_chart_export(db, cid, graph_court)
    assert any(i.code == "missing_snapshot" and i.severity == "blocker" for i in pref_missing.issues)
    claims_court = export.preflight_chart_export(db, cid, req_client.model_copy(update={"profile": "court"}))
    assert any(i.code == "pending_changes_present" and i.severity == "blocker" for i in claims_court.issues)


def _edge_with_source(db, case, graph_id, from_id, to_id, kind, credibility, attrs,
                      label=None, source=True, directed=True):
    """新建关系并在需要时补出处；「有证据」必须先有出处，故先建后升。"""
    actor = dict(actor="human", entry="local-web")
    cid = case["case_id"]
    initial = "suspected" if credibility == "evidenced" else credibility
    snap = graph.add_relation(db, AddGraphRelationInput(
        case_id=cid, from_entity_id=from_id, to_entity_id=to_id, kind=kind,
        credibility=initial, attrs=attrs, label=label, directed=directed,
        graph_id=graph_id), **actor)
    relation = next(row for row in snap.relations
                    if row.kind == kind and row.from_entity_id == from_id
                    and row.to_entity_id == to_id and row.removed_at is None)
    if source:
        snap = graph.add_source(db, AddSourceInput(
            case_id=cid, relation_id=relation.id,
            ref=SourceRefInput(segment_id=case["segment_id"]), proves=f"TEST-ONLY {kind}"),
            **actor)
        relation = next(row for row in snap.relations if row.id == relation.id)
    if credibility != initial:
        snap = graph.update_relation(db, UpdateRelationInput(
            case_id=cid, relation_id=relation.id, expected_revision=relation.revision,
            changes=RelationChanges(credibility=credibility)), **actor)
        relation = next(row for row in snap.relations if row.id == relation.id)
    return relation


def test_graph_scope_hides_layer_edges_from_preflight_and_citations(db):
    """hide 模式隐藏的合同边不得进入预检问题或引用索引（同一组边）。"""
    case, graph_id, a, b, _, _ = _setup(db)
    cid = case["case_id"]
    _catalog(db, case)
    contract = _edge_with_source(db, case, graph_id, a.id, b.id, "contract", "evidenced",
                                 {"date_start": "2026-01-01"}, label="TEST-ONLY 采购合同")
    cny = _edge_with_source(db, case, graph_id, a.id, b.id, "fund_flow", "evidenced",
                            {"amount_cents": 100_00, "currency": "CNY"}, label="TEST-ONLY 货款")
    snap = _freeze(db, cid, graph_id).snapshots[0]

    # 只勾股权 + 资金层：合同层被隐藏。
    scoped = export.CitationRequest(
        chart_type="graph", target_id=graph_id, profile="client", snapshot_id=snap.id,
        graph_scope=export.ChartGraphScope(relation_kinds=["equity_control", "fund_flow"]),
    )
    preflight = export.preflight_chart_export(db, cid, scoped)
    assert all(issue.target_id != contract.id for issue in preflight.issues)
    table = export.chart_citation_table(db, cid, scoped)
    targets = {assertion.target_id for assertion in table.assertions}
    assert contract.id not in targets and cny.id in targets
    assert all(row.target_id != contract.id for row in table.rows)
    assert "采购合同" not in export.render_citation_table(table, "md")

    # 显式空列表 = 隐藏全部图层：没有任何关系断言。
    empty = scoped.model_copy(update={"graph_scope": export.ChartGraphScope(relation_kinds=[])})
    empty_table = export.chart_citation_table(db, cid, empty)
    assert not [item for item in empty_table.assertions if item.object_type == "relation"]
    assert empty_table.rows == []

    # 不传 scope（透明叠放）= 不过滤，合同边照旧出现。
    full = export.chart_citation_table(db, cid, scoped.model_copy(update={"graph_scope": None}))
    assert contract.id in {item.target_id for item in full.assertions}

    # 未知关系类型不得静默忽略。
    bad = scoped.model_copy(update={"graph_scope": export.ChartGraphScope(relation_kinds=["bogus"])})
    with pytest.raises(WorkbenchError) as error:
        export.preflight_chart_export(db, cid, bad)
    assert error.value.code == ErrorCode.INVALID_INPUT


def test_graph_scope_disputed_layer_follows_edge_layer_matching(db):
    """disputed 层按可信状态生效，与前端 edgeLayerMatches 口径一致。"""
    case, graph_id, a, b, _, _ = _setup(db)
    cid = case["case_id"]
    suspect = _edge_with_source(db, case, graph_id, a.id, b.id, "contract", "suspected",
                                {}, label="TEST-ONLY 存疑合同")
    snap = _freeze(db, cid, graph_id, acknowledge_pending=True).snapshots[0]
    without = export.CitationRequest(
        chart_type="graph", target_id=graph_id, profile="client", snapshot_id=snap.id,
        graph_scope=export.ChartGraphScope(relation_kinds=["equity_control"]),
    )
    assert suspect.id not in {
        item.target_id for item in export.chart_citation_table(db, cid, without).assertions}
    with_disputed = without.model_copy(update={
        "graph_scope": export.ChartGraphScope(relation_kinds=["equity_control"],
                                              include_disputed=True)})
    assert suspect.id in {
        item.target_id for item in export.chart_citation_table(db, cid, with_disputed).assertions}


def test_fund_currency_scope_exports_only_that_currency_from_frozen_snapshot(db):
    """资金 D1：预检、引用行与资金桶都来自同一批冻结的 CNY 边。"""
    case, graph_id, a, b, _, _ = _setup(db)
    cid = case["case_id"]
    _catalog(db, case)
    cny = _edge_with_source(db, case, graph_id, a.id, b.id, "fund_flow", "evidenced",
                            {"amount_cents": 120_00, "currency": "cny"}, label="TEST-ONLY 货款")
    usd = _edge_with_source(db, case, graph_id, b.id, a.id, "fund_flow", "evidenced",
                            {"amount_cents": 30_00, "currency": "USD"}, label="TEST-ONLY 美元")
    snap = _freeze(db, cid, graph_id).snapshots[0]
    # 冻结后 live 变化：不得影响按快照出具的币种图。
    _edge_with_source(db, case, graph_id, b.id, a.id, "contract", "evidenced", {},
                      label="TEST-ONLY 冻结后新增合同")
    req = export.CitationRequest(
        chart_type="graph", target_id=graph_id, profile="client", snapshot_id=snap.id,
        graph_scope=export.ChartGraphScope(currency="CNY"),
    )
    table = export.chart_citation_table(db, cid, req)
    assert table.chart_meta.currency == "CNY"
    assert table.chart_meta.title.endswith("（CNY）")
    assert table.fund_flow is not None
    assert sorted(table.fund_flow.currencies) == ["CNY"]
    assert table.fund_flow.total_included_edges == 1
    flow = table.fund_flow.currencies["CNY"].flows[0]
    assert (flow.from_id, flow.to_id, flow.total_cents) == (str(a.id), str(b.id), 120_00)
    assert flow.edge_ids == [str(cny.id)]
    assert usd.id not in {row.target_id for row in table.rows}
    assert "冻结后新增" not in table.model_dump_json()

    # 未标注币种的金额落入 unknown_currency，而不是并进 CNY（同一对端点不能重复同类型，另建丙）。
    third = graph.add_entity(db, AddEntityInput(
        case_id=cid, kind="org", name="TEST-ONLY 丙", graph_id=graph_id),
        actor="human", entry="local-web")
    c = next(row for row in third.entities if row.name == "TEST-ONLY 丙")
    unlabelled = _edge_with_source(db, case, graph_id, a.id, c.id, "fund_flow", "evidenced",
                                   {"amount_cents": 7_00}, label="TEST-ONLY 未标币种")
    snap2 = _freeze(db, cid, graph_id, acknowledge_pending=True).snapshots[1]
    unknown_req = req.model_copy(update={"snapshot_id": snap2.id, "graph_scope":
                                         export.ChartGraphScope(currency=" unknown_currency ")})
    unknown = export.chart_citation_table(db, cid, unknown_req)
    assert unknown.fund_flow is not None
    assert sorted(unknown.fund_flow.currencies) == ["unknown_currency"]
    assert unknown.fund_flow.currencies["unknown_currency"].flows[0].edge_ids == [str(unlabelled.id)]
    # 同一快照里 CNY 桶不受无币种边影响。
    cny_only = export.chart_citation_table(db, cid, unknown_req.model_copy(
        update={"graph_scope": export.ChartGraphScope(currency="CNY")}))
    assert cny_only.fund_flow is not None
    assert cny_only.fund_flow.currencies["CNY"].flows[0].edge_ids == [str(cny.id)]


def test_fund_scope_keeps_court_snapshot_gate_and_ruled_out_filter(db):
    """资金 scope 不绕过 D1 门禁：当庭仍须快照，ruled_out 边不进资金桶。"""
    case, graph_id, a, b, _, _ = _setup(db)
    cid = case["case_id"]
    excluded = _edge_with_source(db, case, graph_id, a.id, b.id, "fund_flow", "evidenced",
                                 {"amount_cents": 10_00, "currency": "CNY"},
                                 label="TEST-ONLY 已排除款")
    graph.update_relation(db, UpdateRelationInput(
        case_id=cid, relation_id=excluded.id, expected_revision=excluded.revision,
        changes=RelationChanges(credibility="ruled_out")), actor="human", entry="local-web")
    _edge_with_source(db, case, graph_id, b.id, a.id, "fund_flow", "evidenced",
                      {"amount_cents": 5_00, "currency": "CNY"}, label="TEST-ONLY 有效款")
    _catalog(db, case)

    court_no_snapshot = export.CitationRequest(
        chart_type="graph", target_id=graph_id, profile="court",
        graph_scope=export.ChartGraphScope(currency="CNY"),
    )
    assert any(issue.code == "missing_snapshot" and issue.severity == "blocker"
               for issue in export.preflight_chart_export(db, cid, court_no_snapshot).issues)
    with pytest.raises(WorkbenchError) as gated:
        export.chart_citation_table(db, cid, court_no_snapshot)
    assert gated.value.code == ErrorCode.CONFLICT
    assert "missing_snapshot" in str(gated.value.details)

    snap = _freeze(db, cid, graph_id).snapshots[0]
    with_snapshot = court_no_snapshot.model_copy(update={"snapshot_id": snap.id})
    settled = export.preflight_chart_export(db, cid, with_snapshot)
    assert not [issue for issue in settled.issues if issue.severity == "blocker"]
    table = export.chart_citation_table(db, cid, with_snapshot)
    assert table.fund_flow is not None
    assert table.fund_flow.total_included_edges == 1
    assert table.fund_flow.currencies["CNY"].flows[0].total_cents == 5_00
    assert excluded.id not in {assertion.target_id for assertion in table.assertions}
    assert excluded.id not in {row.target_id for row in table.rows}


def test_fund_scope_does_not_infer_direction_for_undirected_edges(db):
    """无向款项不得被推断方向：只在同一批引用里列出，不进任何净额。"""
    case, graph_id, a, b, _, _ = _setup(db)
    cid = case["case_id"]
    _catalog(db, case)
    directed_edge = _edge_with_source(db, case, graph_id, a.id, b.id, "fund_flow", "evidenced",
                                      {"amount_cents": 100_00, "currency": "CNY"},
                                      label="TEST-ONLY 有向款")
    undirected = _edge_with_source(db, case, graph_id, b.id, a.id, "fund_flow", "evidenced",
                                   {"amount_cents": 40_00, "currency": "CNY"},
                                   label="TEST-ONLY 无向款", directed=False)
    snap = _freeze(db, cid, graph_id).snapshots[0]
    table = export.chart_citation_table(db, cid, export.CitationRequest(
        chart_type="graph", target_id=graph_id, profile="client", snapshot_id=snap.id,
        graph_scope=export.ChartGraphScope(currency="CNY")))
    assert table.fund_flow is not None
    assert table.fund_flow.total_included_edges == 2
    balances = {bal.entity_id: bal for bal in table.fund_flow.currencies["CNY"].entity_balances}
    assert (balances[str(a.id)].net_cents, balances[str(a.id)].outflow_cents) == (-100_00, 100_00)
    assert (balances[str(b.id)].net_cents, balances[str(b.id)].inflow_cents) == (100_00, 100_00)
    # 无向边仍在同一批引用索引里，只是不构成反向流入/流出，也不形成环路。
    assert undirected.id in {row.target_id for row in table.rows}
    assert directed_edge.id in {row.target_id for row in table.rows}
    assert table.fund_flow.currencies["CNY"].cycles == []


def test_audit_bundle_shares_scope_with_preflight_and_citations(db):
    """同一 scope 在 preflight / citation / audit-bundle 三处描述同一组边。"""
    case, graph_id, a, b, _, _ = _setup(db)
    cid = case["case_id"]
    _catalog(db, case)
    contract = _edge_with_source(db, case, graph_id, a.id, b.id, "contract", "evidenced",
                                 {"date_start": "2026-01-01"}, label="TEST-ONLY 采购合同")
    cny = _edge_with_source(db, case, graph_id, a.id, b.id, "fund_flow", "evidenced",
                            {"amount_cents": 90_00, "currency": "CNY"}, label="TEST-ONLY 货款")
    snap = _freeze(db, cid, graph_id).snapshots[0]

    layer_req = export.CitationRequest(
        chart_type="graph", target_id=graph_id, profile="client", snapshot_id=snap.id,
        graph_scope=export.ChartGraphScope(relation_kinds=["equity_control", "fund_flow"]),
    )
    table = export.chart_citation_table(db, cid, layer_req)
    bundle = export.build_chart_audit_bundle(db, cid, layer_req)
    relations = {item.target_id for item in table.assertions if item.object_type == "relation"}
    assert relations == {item.target_id for item in bundle.assertions
                         if item.object_type == "relation"}
    assert contract.id not in relations and cny.id in relations
    assert not [issue for issue in export.preflight_chart_export(db, cid, layer_req).issues
                if issue.target_id == contract.id]

    # 币种 scope：预检、引用行与审计包用的是同一批边、同一个资金桶。
    fund_req = layer_req.model_copy(update={"graph_scope": export.ChartGraphScope(currency="CNY")})
    fund_table = export.chart_citation_table(db, cid, fund_req)
    fund_bundle = export.build_chart_audit_bundle(db, cid, fund_req)
    assert fund_bundle.fund_flow == fund_table.fund_flow
    assert fund_table.fund_flow is not None and fund_bundle.fund_flow is not None
    assert fund_bundle.fund_flow.currencies["CNY"].flows[0].edge_ids == [str(cny.id)]
    assert ({item.target_id for item in fund_bundle.assertions}
            == {item.target_id for item in fund_table.assertions})
    assert contract.id not in {item.target_id for item in fund_bundle.assertions}

    # 旧调用（不带任何范围参数）行为不变。
    plain = export.CitationRequest(chart_type="graph", target_id=graph_id, profile="client",
                                   snapshot_id=snap.id)
    assert contract.id in {item.target_id
                           for item in export.chart_citation_table(db, cid, plain).assertions}
    assert export.build_chart_audit_bundle(db, cid, plain).fund_flow is None


def test_audit_bundle_accepts_excluded_suspected_like_citation(db):
    """审计包接受与预检/引证相同的排除范围，返回同一目标集。"""
    case, graph_id, a, b, _, _ = _setup(db)
    cid = case["case_id"]
    _catalog(db, case)
    suspect = _edge_with_source(db, case, graph_id, a.id, b.id, "contract", "suspected",
                                {}, label="TEST-ONLY 待查合同")
    snap = _freeze(db, cid, graph_id, acknowledge_pending=True).snapshots[0]
    request = export.CitationRequest(
        chart_type="graph", target_id=graph_id, profile="court", snapshot_id=snap.id,
        excluded_suspected=[suspect.id],
    )
    bundle = export.build_chart_audit_bundle(db, cid, request)
    table = export.chart_citation_table(db, cid, request)
    bundle_targets = {item.target_id for item in bundle.assertions}
    assert suspect.id not in bundle_targets
    assert bundle_targets == {item.target_id for item in table.assertions}
    # 与预检同源：该待查边不再产生任何问题。
    assert not [issue for issue in export.preflight_chart_export(db, cid, request).issues
                if issue.target_id == suspect.id]
    # 不在当庭待查集合内的 id 仍按原规则拒绝（未放宽门禁）。
    stranger = export.CitationRequest(
        chart_type="graph", target_id=graph_id, profile="court", snapshot_id=snap.id,
        excluded_suspected=[uuid.uuid4()],
    )
    with pytest.raises(WorkbenchError) as error:
        export.build_chart_audit_bundle(db, cid, stranger)
    assert error.value.code == ErrorCode.INVALID_INPUT


def test_claims_rejects_graph_scope(db):
    """诉请图不接受关系图 scope，避免两套投影口径混用。"""
    case, *_ = _setup(db)
    cid = case["case_id"]
    group = _group(db, cid).groups[0]
    req = export.CitationRequest(
        chart_type="claims", target_id=group.id, profile="client",
        graph_scope=export.ChartGraphScope(currency="CNY"),
    )
    with pytest.raises(WorkbenchError) as error:
        export.chart_citation_table(db, cid, req)
    assert error.value.code == ErrorCode.INVALID_INPUT
