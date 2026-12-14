"""工时导出格式化层（TP-2.11A）：纯函数，不需要数据库与会话。

TEST-ONLY 合成数据，不涉及真实案件材料。
"""
from __future__ import annotations

import csv
import io
from datetime import date, datetime
from decimal import Decimal

import pytest

from legal_workbench.time_export import (
    CSV_MEDIA_TYPE, GenericCsvTimeFormatter, TimeSheetFormatter, UTF8_BOM,
    format_time_entries, sanitize_csv_cell,
)

HEADERS = ["日期", "案件名称", "工作项", "时长(小时)", "来源", "费率类别", "币种",
           "费率标准", "金额小计"]
DANGEROUS = ("=", "+", "-", "@", "\t", "\r")


def _table(content: bytes) -> list[list[str]]:
    """按用户实际拿到的方式解析：UTF-8(BOM) 文本 + csv.reader。"""
    assert content.startswith(UTF8_BOM), "导出必须带 UTF-8 BOM，否则 Excel 中文乱码"
    return list(csv.reader(io.StringIO(content.decode("utf-8-sig"))))


def _row(**overrides: object) -> dict[str, object]:
    row: dict[str, object] = {
        "work_date": date(2026, 12, 2),
        "case_name": "TEST-ONLY 甲诉乙合同纠纷",
        "node_title": "阅卷",
        "hours": Decimal("2.5"),
        "source": "manual",
        "rate_category": "诉讼代理",
        "currency": "CNY",
        "rate_amount": Decimal("800"),
    }
    row.update(overrides)
    return row


def test_empty_rows_export_header_only():
    content, media_type = format_time_entries([])

    assert media_type == CSV_MEDIA_TYPE
    assert _table(content) == [HEADERS]


def test_rows_render_fee_column_from_hours_and_rate():
    content, _ = format_time_entries([
        _row(),
        # 0.25h × 5.30 = 1.325：ROUND_HALF_UP 应为 1.33（银行家舍入会得 1.32）
        _row(node_title="起草函件", hours=Decimal("0.25"), rate_amount=Decimal("5.30")),
        # 行内已算好的金额优先，不再重算
        _row(node_title="庭审", hours=Decimal("3"), rate_amount=Decimal("1000"),
             fee_amount=Decimal("2888.80")),
    ])

    table = _table(content)
    assert table[0] == HEADERS
    assert table[1] == ["2026-12-02", "TEST-ONLY 甲诉乙合同纠纷", "阅卷", "2.50",
                        "manual", "诉讼代理", "CNY", "800.00", "2000.00"]
    assert table[2][6:] == ["CNY", "5.30", "1.33"]
    assert table[3][3] == "3.00" and table[3][8] == "2888.80"


def test_numeric_strings_are_rendered_as_numbers_not_formulas():
    content, _ = format_time_entries([_row(hours="1.25", rate_amount="-500")])

    cells = _table(content)[1]
    assert cells[3] == "1.25"
    assert cells[7] == "-500.00"  # 真实负数按数字渲染，不加单引号
    assert cells[8] == "-625.00"


def test_missing_columns_degrade_to_empty_cells():
    content, _ = format_time_entries([{"node_title": "仅标题"}])

    assert _table(content)[1] == ["", "", "仅标题", "", "", "", "", "", ""]


def test_formatter_does_not_invent_a_currency_for_legacy_callers():
    """格式化层只渲染传入的币种；旧调用不传时留空，不自行补默认币种。

    回落到默认费率是导出服务（time_entries）的职责，那里会带上实际费率的币种。
    """
    content, _ = format_time_entries([
        _row(currency=None),
        {"node_title": "旧行无币种"},
    ])

    table = _table(content)
    assert table[1][6] == ""
    assert table[2][6] == ""


def test_datetime_and_iso_date_both_render_as_text():
    content, _ = format_time_entries([
        _row(work_date="2026-12-03"),
        _row(work_date=datetime(2026, 12, 4, 9, 30)),
    ])

    assert [row[0] for row in _table(content)[1:]] == ["2026-12-03", "2026-12-04 09:30:00"]


@pytest.mark.parametrize("payload", [
    "=SUM(A1:A9)", "+1+1", "-2+3", "@cmd|' /C calc'!A0", "\t=1+1", "\r=1+1",
])
def test_formula_payloads_are_neutralised_in_every_text_column(payload: str):
    content, _ = format_time_entries([_row(case_name=payload, node_title=payload,
                                          source=payload, rate_category=payload,
                                          currency=payload)])

    cells = _table(content)[1]
    for index in (1, 2, 4, 5, 6):  # 案件名称 / 工作项 / 来源 / 费率类别 / 币种
        assert cells[index] == "'" + payload, f"第 {index} 列未拦截公式注入"
    for cell in cells:
        assert not cell.startswith(DANGEROUS), f"仍以危险字符开头：{cell!r}"


def test_leading_whitespace_does_not_smuggle_a_formula():
    content, _ = format_time_entries([_row(case_name="  =1+1", node_title="\n=1+1")])

    cells = _table(content)[1]
    assert cells[1] == "'  =1+1"
    assert cells[2] == "'\n=1+1"


def test_sanitize_strips_edge_control_characters():
    assert sanitize_csv_cell("\x00\x07TEST-ONLY 合同\x1f\x7f") == "TEST-ONLY 合同"
    assert sanitize_csv_cell("TEST-ONLY\t正文\n第二行") == "TEST-ONLY\t正文\n第二行"


def test_stripping_controls_cannot_expose_a_formula():
    assert sanitize_csv_cell("\x00=SUM(A1)") == "'=SUM(A1)"
    # 削掉前导控制符后只剩空格 + 公式，仍须拦截
    assert sanitize_csv_cell("\x01\x02 @cmd") == "' @cmd"


def test_sanitize_number_versus_text_rule():
    assert sanitize_csv_cell(Decimal("-2.50")) == "-2.50"
    assert sanitize_csv_cell(-3) == "-3"
    assert sanitize_csv_cell(Decimal("1E+2")) == "100"
    assert sanitize_csv_cell("-2.50") == "'-2.50"  # 字符串口径：负数文本也当公式前缀处理
    assert sanitize_csv_cell(None) == ""
    assert sanitize_csv_cell(True) == "true"


class _PlainTextFormatter:
    """自定义实现：证明默认 CSV 可整体替换，返回值契约不变。"""

    def format(self, rows):
        lines = [f"{row.get('work_date', '')}\t{row.get('node_title', '')}\t{row.get('hours', '')}"
                 for row in rows]
        return ("\n".join(lines) + "\n").encode("utf-8"), "text/plain; charset=utf-8"


def test_custom_formatter_replaces_default():
    formatter = _PlainTextFormatter()
    assert isinstance(formatter, TimeSheetFormatter)  # 运行时协议可检查

    content, media_type = format_time_entries(
        [_row(work_date="2026-12-02", node_title="阅卷", hours="2.5")], formatter=formatter)

    assert media_type == "text/plain; charset=utf-8"
    assert content == "2026-12-02\t阅卷\t2.5\n".encode("utf-8")


def test_formatter_wins_over_format_name():
    content, media_type = format_time_entries([], fmt="csv", formatter=_PlainTextFormatter())

    assert media_type == "text/plain; charset=utf-8"
    assert content == b"\n"


def test_unknown_format_raises_value_error():
    with pytest.raises(ValueError, match="csv"):
        format_time_entries([], fmt="xlsx")


def test_format_name_is_case_and_space_insensitive():
    content, media_type = format_time_entries([], fmt=" CSV ")

    assert media_type == CSV_MEDIA_TYPE
    assert _table(content) == [HEADERS]


def test_non_formatter_object_is_rejected():
    with pytest.raises(TypeError):
        format_time_entries([], formatter=object())  # type: ignore[arg-type]


def test_default_formatter_is_reusable_and_stateless():
    formatter = GenericCsvTimeFormatter()
    first, _ = formatter.format([_row()])
    second, _ = formatter.format([])

    assert len(_table(first)) == 2
    assert _table(second) == [HEADERS]
