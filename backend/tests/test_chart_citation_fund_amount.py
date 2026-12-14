"""资金引用行必须带结构化币种/金额，与图上标注保持一致。"""
from legal_workbench import chart_export as export, graph
from legal_workbench.schemas import AddEntityInput

from .test_chart_export import _catalog, _edge_with_source
from .test_graph_snapshot import _setup


def _row_for(table, target_id):
    return next(row for row in table.rows if row.target_id == target_id)


def _assertion_for(table, target_id):
    return next(item for item in table.assertions if item.target_id == target_id)


def test_fund_flow_citation_rows_carry_currency_and_amount(db):
    case, graph_id, a, b, _, _ = _setup(db)
    cid = case["case_id"]
    _catalog(db, case)
    added = graph.add_entity(db, AddEntityInput(
        case_id=cid, kind="org", name="TEST-ONLY 丙", graph_id=graph_id),
        actor="human", entry="local-web")
    c = next(row for row in added.entities if row.name == "TEST-ONLY 丙")

    # 均无手写 label：表格行只能靠结构化 attrs 补出币种/金额。
    priced = _edge_with_source(db, case, graph_id, a.id, b.id, "fund_flow", "evidenced",
                               {"amount_cents": 120_05, "currency": "cny"}, label=None)
    missing = _edge_with_source(db, case, graph_id, a.id, c.id, "fund_flow", "evidenced",
                                {"currency": "CNY"}, label=None)
    zero = _edge_with_source(db, case, graph_id, c.id, b.id, "fund_flow", "evidenced",
                             {"amount_cents": 0, "currency": "CNY"}, label=None)
    unknown = _edge_with_source(db, case, graph_id, b.id, a.id, "fund_flow", "evidenced",
                                {"amount_cents": 7_00}, label=None)
    contract = _edge_with_source(db, case, graph_id, a.id, b.id, "contract", "evidenced",
                                 {}, label="TEST-ONLY 合同")

    table = export.chart_citation_table(db, cid, export.CitationRequest(
        chart_type="graph", target_id=graph_id, profile="client"))

    priced_row = _row_for(table, priced.id)
    assert "CNY 120.05" in priced_row.assertion
    # 金额只进引用行，普通图模型（断言 display）与摘要口径保持原样。
    assert "120.05" not in _assertion_for(table, priced.id).display
    assert priced_row.assertion != _assertion_for(table, priced.id).display

    missing_row = _row_for(table, missing.id)
    assert "金额未填" in missing_row.assertion
    assert "0.00" not in missing_row.assertion

    zero_row = _row_for(table, zero.id)
    assert "CNY 0.00" in zero_row.assertion

    # 无币种不得默认为 CNY。
    unknown_row = _row_for(table, unknown.id)
    assert "未标币种 7.00" in unknown_row.assertion
    assert "CNY" not in unknown_row.assertion

    # 普通非资金关系保持原样，不被追加金额。
    contract_row = _row_for(table, contract.id)
    assert contract_row.assertion == _assertion_for(table, contract.id).display
    assert "金额未填" not in contract_row.assertion and "0.00" not in contract_row.assertion

    # Markdown 与 CSV 都复用同一批 citation 行。
    markdown = export.render_citation_table(table, "md")
    csv_text = export.render_citation_table(table, "csv")
    for rendered in (markdown, csv_text):
        assert "CNY 120.05" in rendered
        assert "金额未填" in rendered
        assert "CNY 0.00" in rendered
        assert "未标币种 7.00" in rendered
