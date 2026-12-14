"""Graph assist reads active TEST-ONLY fragments and real exact values."""
from pathlib import Path
from uuid import uuid4

import pytest

from legal_workbench import graph, graph_assist, models
from legal_workbench.errors import ErrorCode, WorkbenchError
from legal_workbench.schemas import AddAliasInput, AddEntityInput
from .graph_factories import build_graph_case


def _entity(db, case_id, name, alias):
    workspace = graph.add_entity(db, AddEntityInput(
        case_id=case_id, kind="org", name=name), actor="human", entry="local-web")
    entry = next(item for item in workspace.entities if item.name == name)
    for value in (alias, "甲方", "甲"):
        graph.add_alias(db, AddAliasInput(case_id=case_id, entity_id=entry.id, alias=value),
                        actor="human", entry="local-web")
    return entry.id


def _add_fragment(db, case_id, run_id, locator, text):
    unit = models.ParseUnit(id=uuid4(), case_id=case_id, parse_run_id=run_id,
                            unit_key=f"TEST-ONLY:{uuid4()}", status="extracted", method="native")
    db.add(unit)
    db.flush()
    fragment = models.Segment(id=uuid4(), case_id=case_id, parse_run_id=run_id,
                              parse_unit_id=unit.id, locator=locator, text=text, normalized_text=text)
    db.add(fragment)
    db.flush()
    return fragment


def test_active_segments_aliases_and_exact_values(db):
    case = build_graph_case(db)
    case_id = case["case_id"]
    first = _entity(db, case_id, "仿真开源有限公司", "仿真开源")
    second = _entity(db, case_id, "仿真石湖有限公司", "仿真石湖")
    inactive = db.get(models.Segment, case["segment_id"])
    inactive.text = inactive.normalized_text = "TEST-ONLY 仿真开源 仿真石湖 过期片段"
    version = db.get(models.FileVersion, case["file_version_id"])
    run = models.ParseRun(id=uuid4(), case_id=case_id, file_version_id=version.id,
                          parser_version="TEST-ONLY", sequence=1, status="complete")
    db.add(run)
    db.flush()
    version.active_parse_run_id = run.id
    exact = _add_fragment(db, case_id, run.id, {"page": 3},
                          "TEST-ONLY 仿真开源 仿真石湖 2026年1月2日 100元 9号")
    page_a = _add_fragment(db, case_id, run.id, {"page": 4}, "仿真开源")
    page_b = _add_fragment(db, case_id, run.id, {"page": 4}, "仿真石湖")
    _add_fragment(db, case_id, run.id, {"sheet": "TEST-ONLY 清单"}, "仿真开源")
    _add_fragment(db, case_id, run.id, {"sheet": "TEST-ONLY 清单"}, "仿真石湖")
    _add_fragment(db, case_id, run.id, {}, "甲方")
    db.add_all([
        models.ExactValue(case_id=case_id, segment_id=exact.id, kind="date",
                          raw_text="2026年1月2日", canonical_value={"iso": "2026-01-02"}),
        models.ExactValue(case_id=case_id, segment_id=exact.id, kind="amount",
                          raw_text="100元", amount_value=100, currency="CNY"),
        models.ExactValue(case_id=case_id, segment_id=exact.id, kind="identifier", raw_text="9号"),
    ])
    db.commit()

    result = graph_assist.find_entity_cooccurrences(db, case_id, first, second)
    assert "仿真开源" in result.entity_a_terms
    assert "仿真石湖" in result.entity_b_terms
    assert "甲" not in result.entity_a_terms and "甲方" not in result.entity_a_terms
    assert result.hits[0].kind == "segment"
    assert {hit.kind for hit in result.hits[1:]} == {"page", "sheet"}
    assert result.hits[0].fragments[0].location.source_ref == exact.id
    assert {source.location.source_ref for source in next(hit for hit in result.hits if hit.kind == "page").fragments} == {page_a.id, page_b.id}
    assert {value.raw_text for value in result.hits[0].fragments[0].exact_values} == {"100元", "2026年1月2日"}
    assert len(graph_assist.find_entity_cooccurrences(db, case_id, first, second, limit=1).hits) == 1
    hints = graph_assist.match_entities_in_segment(db, case_id, exact.id)
    assert {entry.entity_id for entry in hints.entities} == {first, second}
    with pytest.raises(WorkbenchError) as error:
        graph_assist.match_entities_in_segment(db, case_id, inactive.id)
    assert error.value.code == ErrorCode.NOT_FOUND


def test_nested_alias_does_not_count_as_a_second_party():
    first, second = uuid4(), uuid4()
    terms = {first: ["星湖"], second: ["星湖设备有限公司"]}
    only_second = graph_assist._entity_matches("TEST-ONLY 星湖设备有限公司签署", terms)
    assert only_second[first] == []
    assert only_second[second] == ["星湖设备有限公司"]
    both = graph_assist._entity_matches("TEST-ONLY 星湖与星湖设备有限公司签署", terms)
    assert both[first] == ["星湖"]
    assert both[second] == ["星湖设备有限公司"]
    partial = {first: ["星湖"], second: ["湖畔发展有限公司"]}
    overlapping = graph_assist._entity_matches("TEST-ONLY 星湖畔发展有限公司签署", partial)
    assert overlapping[first] == []
    assert overlapping[second] == ["湖畔发展有限公司"]
    separate = graph_assist._entity_matches("TEST-ONLY 星湖与湖畔发展有限公司签署", partial)
    assert separate[first] == ["星湖"]
    assert separate[second] == ["湖畔发展有限公司"]


def test_cross_case_identifiers_are_rejected(db):
    first = build_graph_case(db)
    second = build_graph_case(db)
    own = _entity(db, first["case_id"], "仿真甲岚有限公司", "甲岚")
    foreign = _entity(db, second["case_id"], "仿真乙屿有限公司", "乙屿")
    with pytest.raises(WorkbenchError) as entity_error:
        graph_assist.find_entity_cooccurrences(db, first["case_id"], own, foreign)
    assert entity_error.value.code == ErrorCode.CASE_MISMATCH
    with pytest.raises(WorkbenchError) as segment_error:
        graph_assist.match_entities_in_segment(db, first["case_id"], second["segment_id"])
    assert segment_error.value.code == ErrorCode.CASE_MISMATCH


def test_material_impact_classifies_sole_vs_corroborated_and_rejects_cross_case(db, client):
    from legal_workbench.schemas import AddGraphRelationInput, AddSourceInput, CreateGraphInput
    from .factories import build_material_with_storage
    from .graph_factories import build_segment

    first = build_graph_case(db)
    second = build_graph_case(db)
    case_id = first["case_id"]
    graph_id = graph.create_graph(
        db, CreateGraphInput(case_id=case_id, title="主图"), actor="human", entry="local-web"
    ).graphs[0].id

    # Create two materials in case 1 and attach sources to relations
    a = _entity(db, case_id, "TEST-ONLY 原告甲", "原告")
    b = _entity(db, case_id, "TEST-ONLY 被告乙", "被告")
    c = _entity(db, case_id, "TEST-ONLY 担保丙", "担保")

    from legal_workbench.storage import Storage
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        store = Storage(root=Path(tmp) / "data")
        m1 = build_material_with_storage(db, store, case_id=case_id, name="借款合同.txt", content=b"loan")
        m2 = build_material_with_storage(db, store, case_id=case_id, name="转账回单.txt", content=b"wire")
        seg1 = build_segment(db, case_id=case_id, material_id=m1["material_id"], file_version_id=m1["file_version_id"], text="借款")
        seg2 = build_segment(db, case_id=case_id, material_id=m2["material_id"], file_version_id=m2["file_version_id"], text="回单")
        db.commit()

        from legal_workbench.schemas import AddGraphRelationInput, AddSourceInput

        ws_rel1 = graph.add_relation(
            db,
            AddGraphRelationInput(
                case_id=case_id, from_entity_id=a, to_entity_id=b,
                kind="debt", label="借款本金", credibility="suspected", graph_id=graph_id,
            ),
            actor="human", entry="local-web",
        )
        rel1 = [r for r in ws_rel1.relations if r.label == "借款本金"][0].id

        ws_rel2 = graph.add_relation(
            db,
            AddGraphRelationInput(
                case_id=case_id, from_entity_id=c, to_entity_id=b,
                kind="guarantee", label="连带保证", credibility="suspected", graph_id=graph_id,
            ),
            actor="human", entry="local-web",
        )
        rel2 = [r for r in ws_rel2.relations if r.label == "连带保证"][0].id

        # rel1 is backed by both m1 and m2 -> corroborated
        graph.add_source(db, AddSourceInput(case_id=case_id, relation_id=rel1, ref={"segment_id": seg1}), actor="human", entry="local-web")
        graph.add_source(db, AddSourceInput(case_id=case_id, relation_id=rel1, ref={"segment_id": seg2}), actor="human", entry="local-web")
        # rel2 is backed ONLY by m1 -> sole
        graph.add_source(db, AddSourceInput(case_id=case_id, relation_id=rel2, ref={"material_id": m1["material_id"]}), actor="human", entry="local-web")
        db.rollback()

        res = client.get(
            f"/api/v1/cases/{case_id}/graphs/assist/material-impact",
            params={"material_id": str(m1["material_id"]), "graph_id": str(graph_id)},
        )
        assert res.status_code == 200, res.text
        data = res.json()
        assert data["sole_count"] == 1
        assert data["corroborated_count"] == 1
        deps = {e["label"]: e["dependency"] for e in data["edges"]}
        assert deps == {"连带保证": "sole", "借款本金": "corroborated"}

        # Cross-case material rejected (404 CASE_MISMATCH)
        cross = client.get(
            f"/api/v1/cases/{second['case_id']}/graphs/assist/material-impact",
            params={"material_id": str(m1["material_id"])},
        )
        assert cross.status_code == 404


def _impact_segment(db, case_id, file_version_id, page, sequence):
    """A segment on a chosen page; each run needs its own sequence per version."""
    run = models.ParseRun(id=uuid4(), case_id=case_id, file_version_id=file_version_id,
                          parser_version="TEST-ONLY", sequence=sequence, status="complete")
    db.add(run)
    db.flush()
    unit = models.ParseUnit(id=uuid4(), case_id=case_id, parse_run_id=run.id,
                            unit_key=f"pdf:{page}", status="extracted", method="native")
    db.add(unit)
    db.flush()
    text = f"TEST-ONLY 第{page}页"
    segment = models.Segment(id=uuid4(), case_id=case_id, parse_run_id=run.id,
                             parse_unit_id=unit.id, locator={"type": "pdf", "page": page},
                             text=text, normalized_text=text)
    db.add(segment)
    db.flush()
    return segment.id


def test_material_impact_page_ranges_annotations_and_confirmed_bindings(db):
    """A selected catalog item only covers its confirmed page range.

    Annotation refs resolve to their material page, a different page of the same
    material is an independent basis, duplicate refs at one location count once,
    and pending/removed bindings are not a formal basis.
    """
    from legal_workbench import evidence_catalog
    from legal_workbench.schemas import (
        AddEvidenceBindingInput, AddEvidenceGroupInput, AddEvidenceItemInput,
        AddGraphRelationInput, AddSourceInput, CreateGraphInput, RemoveEvidenceBindingInput,
        SourceRefInput,
    )
    from .graph_factories import build_annotation

    case = build_graph_case(db)
    case_id = case["case_id"]
    m1, m1_version = case["material_id"], case["file_version_id"]
    m2_version = case["second_file_version_id"]
    graph_id = graph.create_graph(
        db, CreateGraphInput(case_id=case_id, title="主图"), actor="human", entry="local-web"
    ).graphs[0].id
    a = _entity(db, case_id, "TEST-ONLY 原告甲", "原告")
    b = _entity(db, case_id, "TEST-ONLY 被告乙", "被告")

    p2 = _impact_segment(db, case_id, m1_version, 2, sequence=1)
    p3 = _impact_segment(db, case_id, m1_version, 3, sequence=2)
    other_page = _impact_segment(db, case_id, m2_version, 1, sequence=0)
    annotation = build_annotation(db, case_id=case_id, file_version_id=m1_version, page=2)
    db.commit()

    # Confirmed item bound to page 2 only.
    catalog = evidence_catalog.add_group(
        db, AddEvidenceGroupInput(case_id=case_id, title="第一组"), actor="human", entry="local-web")
    group_id = catalog.groups[0].id
    catalog = evidence_catalog.add_item(
        db, AddEvidenceItemInput(case_id=case_id, group_id=group_id, title="合同第2页"),
        actor="human", entry="local-web")
    item_id = next(row.id for row in catalog.items if row.title == "合同第2页")
    evidence_catalog.add_binding(
        db, AddEvidenceBindingInput(case_id=case_id, item_id=item_id, material_id=m1,
                                    page_start=2, page_end=2),
        actor="human", entry="local-web")

    # Agent draft item: its binding stays pending and is never a basis.
    catalog = evidence_catalog.add_item(
        db, AddEvidenceItemInput(case_id=case_id, group_id=group_id, title="待确认条目",
                                 request_key="pending-item"),
        actor="agent", entry="mcp")
    pending_item_id = next(row.id for row in catalog.items if row.title == "待确认条目")
    evidence_catalog.add_binding(
        db, AddEvidenceBindingInput(case_id=case_id, item_id=pending_item_id, material_id=m1,
                                    page_start=2, page_end=2, request_key="pending-binding"),
        actor="agent", entry="mcp")

    # A binding that was removed no longer counts either.
    catalog = evidence_catalog.add_item(
        db, AddEvidenceItemInput(case_id=case_id, group_id=group_id, title="已解除绑定条目"),
        actor="human", entry="local-web")
    removed_item_id = next(row.id for row in catalog.items if row.title == "已解除绑定条目")
    catalog = evidence_catalog.add_binding(
        db, AddEvidenceBindingInput(case_id=case_id, item_id=removed_item_id, material_id=m1,
                                    page_start=2, page_end=2),
        actor="human", entry="local-web")
    binding_id = next(row.id for row in catalog.bindings if row.item_id == removed_item_id)
    evidence_catalog.remove_binding(
        db, RemoveEvidenceBindingInput(case_id=case_id, binding_id=binding_id),
        actor="human", entry="local-web")

    def _relation(kind):
        workspace = graph.add_relation(db, AddGraphRelationInput(
            case_id=case_id, from_entity_id=a, to_entity_id=b, kind=kind,
            label=kind, credibility="suspected", graph_id=graph_id),
            actor="human", entry="local-web")
        return next(row.id for row in workspace.relations if row.kind == kind)

    def _source(relation_id, **ref):
        graph.add_source(db, AddSourceInput(
            case_id=case_id, relation_id=relation_id, ref=SourceRefInput(**ref)),
            actor="human", entry="local-web")

    _source(_relation("debt"), annotation_id=annotation)
    guarantee = _relation("guarantee")
    _source(guarantee, annotation_id=annotation)
    _source(guarantee, segment_id=p2)              # same location -> one basis
    # One fund relation carries the page-2 annotation, another page of the same
    # material, and another material, so all bases stay independent without a
    # duplicate (from, to, kind) relation.
    fund_flow = _relation("fund_flow")
    _source(fund_flow, annotation_id=annotation)
    _source(fund_flow, segment_id=p3)              # another page of m1
    _source(fund_flow, segment_id=other_page)      # another material corroborates
    _source(_relation("agency"), segment_id=p3)     # outside the bound page
    _source(_relation("affiliate"), material_id=m1)  # no page -> cannot be pinned

    result = graph_assist.analyze_material_impact(db, case_id, evidence_item_id=item_id)
    assert result.target_material_ids == [m1]
    deps = {edge.kind: (edge.dependency, edge.other_source_count) for edge in result.edges}
    assert deps == {
        "debt": ("sole", 0),               # annotation resolved to m1 page 2
        "guarantee": ("sole", 0),          # duplicate at page 2 counted once
        "fund_flow": ("corroborated", 2),  # page 3 and another material are independent
    }
    assert result.sole_count == 2 and result.corroborated_count == 1

    # A material request keeps the whole-material behaviour.
    by_material = graph_assist.analyze_material_impact(db, case_id, material_id=m1)
    assert by_material.target_material_ids == [m1]
    material_deps = {edge.kind: (edge.dependency, edge.other_source_count)
                     for edge in by_material.edges}
    assert material_deps == {
        "debt": ("sole", 0),
        "guarantee": ("sole", 0),
        "fund_flow": ("corroborated", 1),  # the other material is the only outside basis
        "agency": ("sole", 0),
        "affiliate": ("sole", 0),
    }

    # Pending and removed bindings are not a formal basis.
    for item in (pending_item_id, removed_item_id):
        draft = graph_assist.analyze_material_impact(db, case_id, evidence_item_id=item)
        assert draft.target_material_ids == []
        assert draft.edges == [] and draft.sole_count == 0
