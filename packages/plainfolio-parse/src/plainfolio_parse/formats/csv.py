"""将 CSV 材料按行提取，保留逻辑行号与单元格值。"""
from pathlib import Path

from ..tables import MAX_IMPORT_BYTES, read_table_rows
from .base import ParseResult, ParsedUnit, make_result


def parse_csv(path: Path) -> ParseResult:
    with path.open("rb") as source:
        _, _, rows = read_table_rows(source.read(MAX_IMPORT_BYTES + 1), ".csv", None)
    units = [
        ParsedUnit(unit_key=f"csv:{index}", locator={"type": "csv", "row": index},
                   text=" | ".join(row))
        for index, row in enumerate(rows, start=1) if row
    ]
    return make_result(units, "csv-1.0", {})
