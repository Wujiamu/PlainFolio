"""``legal_workbench.text_diff`` 单元测试（P2-H7 / TP-2.3A）。

覆盖空文档、完全一致、单行增删改、跨段落与中文标点/金额改字、行内字符级
``inline_spans`` 的精确偏移、大文本性能与入参不可变。TEST-ONLY：只使用内存中
构造的文本，不连数据库、不写磁盘。
"""
from __future__ import annotations

import ast
import copy
import pathlib
import time

import pytest

from legal_workbench.text_diff import diff_segments

BLOCK_KEYS = {
    "op",
    "left_unit",
    "right_unit",
    "left_lines",
    "right_lines",
    "inline_spans",
}
SUMMARY_KEYS = {"added_lines", "deleted_lines", "changed_blocks", "equal_lines"}
OPS = {"equal", "insert", "delete", "replace"}


def _blocks(result, op=None):
    blocks = result["blocks"]
    return [block for block in blocks if op is None or block["op"] == op]


def _assert_lines_covered(result, left_lines, right_lines):
    """块内的行数与摘要一致，且完整覆盖两侧行序列（顺序不变）。"""
    covered_left = [line for block in _blocks(result) for line in block["left_lines"]]
    covered_right = [line for block in _blocks(result) for line in block["right_lines"]]
    assert covered_left == list(left_lines)
    assert covered_right == list(right_lines)
    summary = result["summary"]
    assert summary["added_lines"] == sum(
        len(block["right_lines"]) for block in _blocks(result) if block["op"] != "equal"
    )
    assert summary["deleted_lines"] == sum(
        len(block["left_lines"]) for block in _blocks(result) if block["op"] != "equal"
    )
    assert summary["equal_lines"] == sum(
        len(block["left_lines"]) for block in _blocks(result, "equal")
    )
    assert summary["changed_blocks"] == len(
        [block for block in _blocks(result) if block["op"] != "equal"]
    )


def _assert_spans_partition(block):
    """行内片段按顺序无缝覆盖两侧整行，且能用原行重新拼出。"""
    spans = block["inline_spans"]
    assert spans, "replace 块的成对行必须有行内片段"
    for line_index in range(len(block["left_lines"])):
        row = [span for span in spans if span["line_index"] == line_index]
        left_cursor = right_cursor = 0
        for span in row:
            assert span["op"] in OPS
            assert span["left_start"] == left_cursor
            assert span["right_start"] == right_cursor
            left_cursor = span["left_end"]
            right_cursor = span["right_end"]
        if line_index < min(len(block["left_lines"]), len(block["right_lines"])):
            assert left_cursor == len(block["left_lines"][line_index])
            assert right_cursor == len(block["right_lines"][line_index])


def test_empty_documents_return_zero_summary_and_no_blocks():
    result = diff_segments([], [])
    assert result == {
        "summary": {
            "added_lines": 0,
            "deleted_lines": 0,
            "changed_blocks": 0,
            "equal_lines": 0,
        },
        "blocks": [],
    }

    # 段落存在但文本为空同样不产生行，也不应因为空串被判成变更块。
    assert diff_segments([("封面", "")], [("封面", "")])["blocks"] == []
    assert diff_segments([("封面", "")], [])["summary"]["changed_blocks"] == 0


def test_one_sided_document_is_pure_insert_or_delete():
    right_only = diff_segments([], [("正文", "第一行\n第二行")])
    assert [block["op"] for block in right_only["blocks"]] == ["insert"]
    assert right_only["blocks"][0]["left_unit"] is None
    assert right_only["blocks"][0]["right_unit"] == "正文"
    assert right_only["summary"] == {
        "added_lines": 2,
        "deleted_lines": 0,
        "changed_blocks": 1,
        "equal_lines": 0,
    }

    left_only = diff_segments([("正文", "第一行\n第二行")], [])
    assert [block["op"] for block in left_only["blocks"]] == ["delete"]
    assert left_only["blocks"][0]["right_unit"] is None
    assert left_only["summary"] == {
        "added_lines": 0,
        "deleted_lines": 2,
        "changed_blocks": 1,
        "equal_lines": 0,
    }


def test_identical_documents_produce_single_equal_block():
    left = [("封面", "协议书\n甲方：张三"), ("第一条", "合同价款为人民币 100 元。")]
    right = [("封面", "协议书\n甲方：张三"), ("第一条", "合同价款为人民币 100 元。")]

    result = diff_segments(left, right)
    assert len(result["blocks"]) == 1
    block = result["blocks"][0]
    assert block["op"] == "equal"
    assert block["left_unit"] == block["right_unit"] == "封面"
    assert block["left_lines"] == block["right_lines"] == [
        "协议书",
        "甲方：张三",
        "合同价款为人民币 100 元。",
    ]
    assert block["inline_spans"] == []
    assert result["summary"] == {
        "added_lines": 0,
        "deleted_lines": 0,
        "changed_blocks": 0,
        "equal_lines": 3,
    }


def test_single_line_insert():
    left = [("正文", "第一行\n第三行")]
    right = [("正文", "第一行\n第二行\n第三行")]

    result = diff_segments(left, right)
    assert [block["op"] for block in result["blocks"]] == ["equal", "insert", "equal"]
    inserted = result["blocks"][1]
    assert inserted["left_lines"] == []
    assert inserted["right_lines"] == ["第二行"]
    assert inserted["right_unit"] == "正文"
    assert inserted["inline_spans"] == []
    assert result["summary"] == {
        "added_lines": 1,
        "deleted_lines": 0,
        "changed_blocks": 1,
        "equal_lines": 2,
    }
    _assert_lines_covered(result, left[0][1].splitlines(), right[0][1].splitlines())


def test_single_line_delete():
    left = [("正文", "第一行\n第二行\n第三行")]
    right = [("正文", "第一行\n第三行")]

    result = diff_segments(left, right)
    assert [block["op"] for block in result["blocks"]] == ["equal", "delete", "equal"]
    deleted = result["blocks"][1]
    assert deleted["left_lines"] == ["第二行"]
    assert deleted["right_lines"] == []
    assert deleted["left_unit"] == "正文"
    assert deleted["inline_spans"] == []
    assert result["summary"] == {
        "added_lines": 0,
        "deleted_lines": 1,
        "changed_blocks": 1,
        "equal_lines": 2,
    }


def test_single_line_replace_has_inline_spans():
    left = [("正文", "第一行\n旧内容\n第三行")]
    right = [("正文", "第一行\n新内容\n第三行")]

    result = diff_segments(left, right)
    assert [block["op"] for block in result["blocks"]] == ["equal", "replace", "equal"]
    replaced = result["blocks"][1]
    assert replaced["left_lines"] == ["旧内容"]
    assert replaced["right_lines"] == ["新内容"]
    assert replaced["left_unit"] == replaced["right_unit"] == "正文"
    # difflib 会把行内差异收窄到真正不同的字符，未变的“内容”保持 equal。
    assert replaced["inline_spans"] == [
        {
            "line_index": 0,
            "op": "replace",
            "left_start": 0,
            "left_end": 1,
            "right_start": 0,
            "right_end": 1,
        },
        {
            "line_index": 0,
            "op": "equal",
            "left_start": 1,
            "left_end": 3,
            "right_start": 1,
            "right_end": 3,
        },
    ]
    assert result["summary"]["added_lines"] == 1
    assert result["summary"]["deleted_lines"] == 1
    _assert_spans_partition(replaced)


def test_cross_segment_units_and_chinese_punctuation_and_amount_edits():
    left = [
        ("封面", "协议书\n"),
        ("第一条", "合同价款为人民币 1,000,000 元，含税。"),
        ("第二条", "甲方逾期付款的，应当按日万分之五支付违约金。"),
    ]
    right = [
        ("封面", "协议书\n"),
        ("第一条", "合同价款为人民币 1,200,000 元，含税；"),
        ("第二条", "甲方逾期付款的，应当按日万分之三支付违约金。"),
    ]

    result = diff_segments(left, right)
    # 相邻两处改字之间没有可对齐的行，difflib 会把它们合并成一个 replace 块。
    assert [block["op"] for block in result["blocks"]] == ["equal", "replace"]

    cover = result["blocks"][0]
    assert (cover["left_unit"], cover["right_unit"]) == ("封面", "封面")

    changed_block = result["blocks"][1]
    assert (changed_block["left_unit"], changed_block["right_unit"]) == ("第一条", "第一条")
    assert changed_block["left_lines"] == [
        "合同价款为人民币 1,000,000 元，含税。",
        "甲方逾期付款的，应当按日万分之五支付违约金。",
    ]
    assert changed_block["right_lines"] == [
        "合同价款为人民币 1,200,000 元，含税；",
        "甲方逾期付款的，应当按日万分之三支付违约金。",
    ]
    _assert_spans_partition(changed_block)

    # 金额 0 -> 2 位于第 11 个字符；中文句号改分号位于第 23 个字符。
    amount_line = [
        span for span in changed_block["inline_spans"] if span["line_index"] == 0
    ]
    assert [span for span in amount_line if span["op"] != "equal"] == [
        {
            "line_index": 0,
            "op": "replace",
            "left_start": 11,
            "left_end": 12,
            "right_start": 11,
            "right_end": 12,
        },
        {
            "line_index": 0,
            "op": "replace",
            "left_start": 23,
            "left_end": 24,
            "right_start": 23,
            "right_end": 24,
        },
    ]

    # 万分之“五”改“三”位于第 15 个字符，归属于块内第 1 行。
    penalty_line = [
        span for span in changed_block["inline_spans"] if span["line_index"] == 1
    ]
    assert [span for span in penalty_line if span["op"] != "equal"] == [
        {
            "line_index": 1,
            "op": "replace",
            "left_start": 15,
            "left_end": 16,
            "right_start": 15,
            "right_end": 16,
        }
    ]

    assert result["summary"] == {
        "added_lines": 2,
        "deleted_lines": 2,
        "changed_blocks": 1,
        "equal_lines": 1,
    }


def test_inline_spans_locate_offsets_for_multiple_edits_in_one_line():
    left_line = "甲方应于 2026 年 1 月 1 日向乙方支付首期款人民币 500,000 元整。"
    right_line = "甲方应于 2026 年 3 月 1 日向乙方支付首期款人民币 800,000 元整。"

    result = diff_segments([("付款条款", left_line)], [("付款条款", right_line)])
    block = result["blocks"][0]
    assert block["op"] == "replace"
    _assert_spans_partition(block)

    changed = [span for span in block["inline_spans"] if span["op"] != "equal"]
    # 期望偏移由行内文字独立推出：月数 "1"->"3" 与金额 "5"->"8" 两处单字替换。
    assert len(changed) == 2
    month_at = left_line.index("1 月")
    amount_at = left_line.index("500,000")
    assert changed[0]["left_start"] == changed[0]["right_start"] == month_at
    assert changed[0]["left_end"] == changed[0]["right_end"] == month_at + 1
    assert left_line[changed[0]["left_start"]:changed[0]["left_end"]] == "1"
    assert right_line[changed[0]["right_start"]:changed[0]["right_end"]] == "3"
    assert changed[1]["left_start"] == changed[1]["right_start"] == amount_at
    assert changed[1]["left_end"] == changed[1]["right_end"] == amount_at + 1
    assert left_line[changed[1]["left_start"]:changed[1]["left_end"]] == "5"
    assert right_line[changed[1]["right_start"]:changed[1]["right_end"]] == "8"

    # 用片段切片能无损重建两侧整行，说明偏移是逐字符对齐的。
    rebuilt_left = "".join(
        left_line[span["left_start"]:span["left_end"]] for span in block["inline_spans"]
    )
    rebuilt_right = "".join(
        right_line[span["right_start"]:span["right_end"]]
        for span in block["inline_spans"]
    )
    assert rebuilt_left == left_line
    assert rebuilt_right == right_line


def test_inline_spans_handle_pure_insertion_inside_a_line():
    left_line = "乙方应当在收到通知后十日内答复。"
    right_line = "乙方应当在收到书面通知后十日内书面答复。"

    block = diff_segments([("正文", left_line)], [("正文", right_line)])["blocks"][0]
    assert block["op"] == "replace"
    _assert_spans_partition(block)

    inserts = [span for span in block["inline_spans"] if span["op"] == "insert"]
    assert inserts, "行内新增应产生 insert 片段"
    for span in inserts:
        assert span["left_start"] == span["left_end"]
        assert right_line[span["right_start"]:span["right_end"]] in {"书面"}
        assert left_line[span["left_start"]:span["left_end"]] == ""


def test_replace_block_with_unequal_line_counts_pairs_only_matched_rows():
    left = [("附件", "第一行\n第二行\n第三行")]
    right = [("附件", "第一行（修订）")]

    result = diff_segments(left, right)
    assert [block["op"] for block in result["blocks"]] == ["replace"]
    block = result["blocks"][0]
    assert block["left_lines"] == ["第一行", "第二行", "第三行"]
    assert block["right_lines"] == ["第一行（修订）"]
    # 只有第 0 行成对，其余行由块内行列表长度体现，不产生行内片段。
    assert {span["line_index"] for span in block["inline_spans"]} == {0}
    assert result["summary"] == {
        "added_lines": 1,
        "deleted_lines": 3,
        "changed_blocks": 1,
        "equal_lines": 0,
    }


def test_equal_block_keeps_both_side_units_when_line_moves_between_segments():
    result = diff_segments([("正文A", "共同行")], [("正文B", "共同行")])
    assert [block["op"] for block in result["blocks"]] == ["equal"]
    block = result["blocks"][0]
    assert (block["left_unit"], block["right_unit"]) == ("正文A", "正文B")
    assert block["left_lines"] == block["right_lines"] == ["共同行"]


def test_result_shape_matches_contract():
    result = diff_segments([("正文", "旧")], [("正文", "新")])
    assert set(result) == {"summary", "blocks"}
    assert set(result["summary"]) == SUMMARY_KEYS
    for block in result["blocks"]:
        assert set(block) == BLOCK_KEYS
        assert block["op"] in OPS
        for span in block["inline_spans"]:
            assert set(span) == {
                "line_index",
                "op",
                "left_start",
                "left_end",
                "right_start",
                "right_end",
            }
            assert span["op"] in OPS


def test_two_far_apart_changes_count_as_two_changed_blocks():
    left = [("正文", "标题\n第一段\n第二段\n第三段\n结尾")]
    right = [("正文", "标题\n第一段改\n第二段\n第三段\n结尾改")]

    result = diff_segments(left, right)
    assert result["summary"]["changed_blocks"] == 2
    assert [block["op"] for block in _blocks(result, "replace")] == [
        "replace",
        "replace",
    ]
    _assert_lines_covered(result, left[0][1].splitlines(), right[0][1].splitlines())


def test_repeated_lines_are_not_treated_as_junk():
    # autojunk=True 会把重复行当“热门行”丢掉锚点，导致大段未变文本被并入 replace 块；
    # 这里 600 行相同占位行只夹一处改字，必须仍拆成 equal / replace / equal。
    left = [("正文", "\n".join(["（略）"] * 300 + ["变更前"] + ["（略）"] * 300))]
    right = [("正文", "\n".join(["（略）"] * 300 + ["变更后"] + ["（略）"] * 300))]

    result = diff_segments(left, right)
    assert [block["op"] for block in result["blocks"]] == ["equal", "replace", "equal"]
    assert result["summary"] == {
        "added_lines": 1,
        "deleted_lines": 1,
        "changed_blocks": 1,
        "equal_lines": 600,
    }


def test_inputs_are_not_mutated():
    left = [("封面", "标题\n正文一"), ("附件", "金额 100 元")]
    right = [("封面", "标题\n正文二")]
    left_before = copy.deepcopy(left)
    right_before = copy.deepcopy(right)
    left_item_ids = [id(item) for item in left]

    result = diff_segments(left, right)

    assert left == left_before
    assert right == right_before
    assert [id(item) for item in left] == left_item_ids

    # 结果里的行列表是副本：追加内容不应回写到入参，也不应影响后续调用。
    for block in result["blocks"]:
        block["left_lines"].append("外部追加")
        block["right_lines"].append("外部追加")
    assert left == left_before
    assert right == right_before

    # 不可变序列（tuple）同样可用，且结果一致。
    assert diff_segments(tuple(left), tuple(right))["summary"] == result["summary"]


def test_module_depends_only_on_standard_library():
    source_path = pathlib.Path(__file__).resolve().parents[1] / "src" / "legal_workbench" / "text_diff.py"
    tree = ast.parse(source_path.read_text(encoding="utf-8"))
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module.split(".")[0])
    assert imported <= {"__future__", "difflib", "typing"}, imported


def test_large_document_diff_is_fast_enough():
    total_lines = 3000
    left_lines = [f"第{i:04d}条 甲方应于收到通知后十日内支付第 {i} 期款项人民币 {i * 100} 元。" for i in range(total_lines)]
    right_lines = list(left_lines)
    for index in range(0, total_lines, 40):
        right_lines[index] = left_lines[index].replace("人民币", "人民币（含税）")

    left = [("正文", "\n".join(left_lines))]
    right = [("正文", "\n".join(right_lines))]

    started = time.perf_counter()
    result = diff_segments(left, right)
    elapsed = time.perf_counter() - started

    assert elapsed < 2.0, f"3000 行对比耗时 {elapsed:.3f}s，超过 2s 上限"
    edited = len(range(0, total_lines, 40))
    assert result["summary"]["added_lines"] == edited
    assert result["summary"]["deleted_lines"] == edited
    assert result["summary"]["changed_blocks"] == edited
    assert result["summary"]["equal_lines"] == total_lines - edited
    _assert_lines_covered(result, left_lines, right_lines)
    for block in _blocks(result, "replace"):
        _assert_spans_partition(block)
