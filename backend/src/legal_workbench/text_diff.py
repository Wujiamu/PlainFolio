"""多版本文书 Diff 纯函数（P2-H7 / TP-2.3A）。

把 ``(unit_label, text)`` 段落序列摊平成带段落归属的行列表，先用
:class:`difflib.SequenceMatcher` 做行级块 diff，再为 ``replace`` 块中按序号成对
的行补字符级 ``inline_spans``。只依赖标准库，不访问数据库与文件，也不修改入参，
供 API、CLI 与前端高亮共用同一份口径。

口径约定（调用方按此渲染）：

* 段落先按 ``text.splitlines()`` 拆行，空文本不产生行；每行记住所属 ``unit_label``。
* 块的 ``left_unit`` / ``right_unit`` 取该侧首行的 ``unit_label``；该侧没有行时为 ``None``
  （例如 ``insert`` 块没有 ``left_lines``，``delete`` 块没有 ``right_lines``）。
* ``inline_spans`` 的 ``line_index`` 是块内成对行的序号（0 起），``left_*`` / ``right_*``
  是该行内的字符偏移；``op == "equal"`` 的片段一并返回，便于按顺序拼接渲染。
  ``replace`` 块两侧行数不等时只配对前 ``min(len(left), len(right))`` 行，多余行不出
  行内片段，由块的 ``left_lines`` / ``right_lines`` 长度体现。
* 摘要里 ``added_lines`` 统计所有非 equal 块右侧行数，``deleted_lines`` 统计左侧行数，
  因此一行换一行计作 1 增 1 删；``equal_lines`` 统计 equal 块行数；
  ``changed_blocks`` 统计 ``op != "equal"`` 的块数。
"""
from __future__ import annotations

import difflib
from typing import Any, Sequence

__all__ = ["diff_segments"]

_INLINE_OPCODES = frozenset({"equal", "delete", "insert", "replace"})


def _flatten(segments: Sequence[tuple[str, str]]) -> tuple[list[str], list[str | None]]:
    """摊平段落为行列表，并记录每行所属的段落标签。"""
    lines: list[str] = []
    units: list[str | None] = []
    for segment in segments:
        unit_label, text = segment
        for line in text.splitlines():
            lines.append(line)
            units.append(unit_label)
    return lines, units


def _unit_at(units: list[str | None], start: int, end: int) -> str | None:
    """该侧首行的段落标签；没有行时返回 ``None``。"""
    if start < end:
        return units[start]
    return None


def _inline_spans(
    left_lines: list[str], right_lines: list[str]
) -> list[dict[str, Any]]:
    """``replace`` 块内按序号成对行的字符级差异。"""
    spans: list[dict[str, Any]] = []
    for line_index in range(min(len(left_lines), len(right_lines))):
        matcher = difflib.SequenceMatcher(
            None, left_lines[line_index], right_lines[line_index], autojunk=False
        )
        for op, left_start, left_end, right_start, right_end in matcher.get_opcodes():
            assert op in _INLINE_OPCODES
            spans.append(
                {
                    "line_index": line_index,
                    "op": op,
                    "left_start": left_start,
                    "left_end": left_end,
                    "right_start": right_start,
                    "right_end": right_end,
                }
            )
    return spans


def diff_segments(
    left_segments: Sequence[tuple[str, str]],
    right_segments: Sequence[tuple[str, str]],
) -> dict[str, Any]:
    """对比两版文书段落，返回块级 Diff 与统计摘要。

    ``left_segments`` / ``right_segments`` 每项为 ``(unit_label, text)``，只读不修改。
    两侧都没有任何行时返回全 0 摘要与空 ``blocks``。
    """
    left_lines, left_units = _flatten(left_segments)
    right_lines, right_units = _flatten(right_segments)

    blocks: list[dict[str, Any]] = []
    added_lines = 0
    deleted_lines = 0
    equal_lines = 0
    changed_blocks = 0

    if left_lines or right_lines:
        matcher = difflib.SequenceMatcher(None, left_lines, right_lines, autojunk=False)
        for op, left_start, left_end, right_start, right_end in matcher.get_opcodes():
            block_left = left_lines[left_start:left_end]
            block_right = right_lines[right_start:right_end]
            blocks.append(
                {
                    "op": op,
                    "left_unit": _unit_at(left_units, left_start, left_end),
                    "right_unit": _unit_at(right_units, right_start, right_end),
                    "left_lines": block_left,
                    "right_lines": block_right,
                    "inline_spans": (
                        _inline_spans(block_left, block_right) if op == "replace" else []
                    ),
                }
            )
            if op == "equal":
                equal_lines += len(block_left)
            else:
                changed_blocks += 1
                added_lines += len(block_right)
                deleted_lines += len(block_left)

    return {
        "summary": {
            "added_lines": added_lines,
            "deleted_lines": deleted_lines,
            "changed_blocks": changed_blocks,
            "equal_lines": equal_lines,
        },
        "blocks": blocks,
    }
