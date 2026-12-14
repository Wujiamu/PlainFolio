"""XLSX 解析：值 + 公式缓存、工作表名、A1 地址与隐藏状态，逐行成单元。"""
from __future__ import annotations

from contextlib import ExitStack
from pathlib import Path
from typing import Any

from openpyxl import load_workbook

from ..config import ParseConfig
from ..errors import ParseError
from ..exact_values import amount_column_header, currency_column_header, header_currencies, parse_amount_text
from .base import ParseResult, ParsedUnit, make_result

PARSER = "xlsx-1.0"


def _cell_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    return str(value)


def parse_xlsx(path: Path, config: ParseConfig | None = None) -> ParseResult:
    units: list[ParsedUnit] = []
    warnings: list[str] = []
    with ExitStack() as resources:
        try:
            with path.open("rb") as source:
                formulas = load_workbook(source, data_only=False, read_only=False)
            resources.callback(formulas.close)
            source = resources.enter_context(path.open("rb"))
            values = load_workbook(source, data_only=True, read_only=True)
            resources.callback(values.close)
        except Exception as exc:
            raise ParseError("unsupported_format", "XLSX 无法打开（可能损坏或加密）",
                             {"error": type(exc).__name__}) from exc
        for sheet_index, sheet in enumerate(formulas.worksheets):
            value_sheet = values.worksheets[sheet_index]
            value_rows = value_sheet.iter_rows()
            headers: dict[str, str] = {}
            hidden = sheet.sheet_state in ("hidden", "veryHidden")
            if getattr(sheet, "_images", None):
                warnings.append(f"工作表 {sheet.title} 含图片未识别")
            if getattr(sheet, "_charts", None):
                warnings.append(f"工作表 {sheet.title} 含图表未识别")
            merged = [str(rng) for rng in sheet.merged_cells.ranges]
            for row_index, row in enumerate(sheet.iter_rows(), start=1):
                value_row = next(value_rows, ())
                cells: list[dict[str, Any]] = []
                lines: list[str] = []
                unit_warnings: list[str] = []
                offset = 0
                row_values: dict[str, str] = {}
                for col_index, cell in enumerate(row):
                    formula = cell.value
                    cached_cell = value_row[col_index] if col_index < len(value_row) else None
                    cached = cached_cell.value if cached_cell is not None else None
                    is_formula = isinstance(formula, str) and formula.startswith("=")
                    if is_formula:
                        has_cache = cached is not None
                        if not has_cache:
                            unit_warnings.append(f"{cell.coordinate} 公式缺少缓存值")
                        value = _cell_text(cached) if has_cache else None
                        line = f"{cell.coordinate}: {formula}"
                        line += f" => {value}" if has_cache else " (缓存缺失)"
                        entry = {"cell": cell.coordinate, "formula": formula, "value": value,
                                 "cached": has_cache}
                    elif formula is not None:
                        value = _cell_text(formula)
                        line = f"{cell.coordinate}: {value}"
                        entry = {"cell": cell.coordinate, "value": value}
                    else:
                        continue
                    entry["value_span"] = ([offset + len(line) - len(value), offset + len(line)]
                                           if value else None)
                    if value:
                        row_values[cell.column_letter] = value
                    cells.append(entry)
                    lines.append(line)
                    offset += len(line) + 1
                if not lines:
                    continue
                if any(currency_column_header(value) for value in row_values.values()) or (
                    not headers and any(amount_column_header(value) for value in row_values.values())
                ):
                    headers = row_values
                currencies = header_currencies(headers, row_values.items())
                if len(currencies) > 1:
                    unit_warnings.append("同一行有多个币种，未按表头推断金额")
                for column, value in row_values.items():
                    if not currencies or not amount_column_header(headers.get(column, "")):
                        continue
                    try:
                        _, declared = parse_amount_text(value)
                    except ValueError:
                        continue
                    if declared and {declared} != currencies:
                        unit_warnings.append(f"{column}{row_index} 金额文本与币种列不一致，未纳入金额索引")
                units.append(ParsedUnit(
                    unit_key=f"xlsx:{sheet_index}:{row_index}",
                    locator={"type": "xlsx", "sheet": sheet.title, "sheet_index": sheet_index,
                             "row": row_index, "hidden": hidden, "cells": cells,
                             "merged": merged, "headers": headers},
                    text="\n".join(lines), warnings=unit_warnings,
                ))
    if not units:
        units = [ParsedUnit(unit_key="xlsx:0", locator={"type": "xlsx"},
                            text="", status="no_text_detected")]
    result = make_result(units, PARSER, {"read": "values+formula_cache"}, warnings)
    if warnings and result.status == "complete":
        result.status = "partial"
    return result
