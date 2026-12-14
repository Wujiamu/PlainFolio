"""DOCX 解析：按文档顺序输出段落与表格（含嵌套表格），并报告未覆盖部分。"""
from __future__ import annotations

from pathlib import Path

from docx import Document
from docx.oxml.ns import qn
from docx.table import Table
from docx.text.hyperlink import Hyperlink
from docx.text.paragraph import Paragraph
from docx.text.run import Run

from ..config import ParseConfig
from ..errors import ParseError
from .base import ParseResult, ParsedUnit, make_result

PARSER = "docx-1.0"


def parse_docx(path: Path, config: ParseConfig | None = None) -> ParseResult:
    try:
        document = Document(str(path))
    except Exception as exc:  # python-docx raises several unrelated types for bad ZIPs
        raise ParseError("unsupported_format", "DOCX 无法打开（可能损坏或加密）",
                         {"error": type(exc).__name__}) from exc
    units: list[ParsedUnit] = []
    warnings: list[str] = []
    paragraph_index = 0
    table_index = 0
    for child in _blocks(document.element.body, warnings):
        if child.tag == qn("w:p"):
            text = _paragraph_text(Paragraph(child, document), warnings)
            if text.strip():
                units.append(ParsedUnit(
                    unit_key=f"docx:p:{paragraph_index}",
                    locator={"type": "docx", "paragraph": paragraph_index},
                    text=text,
                ))
            paragraph_index += 1
        elif child.tag == qn("w:tbl"):
            table = Table(child, document)
            _emit_table(table, [table_index], units, {}, warnings)
            table_index += 1
    if document.inline_shapes:
        warnings.append("嵌入图片未识别（本格式不解析图像）")
    if _has_header_footer_text(document):
        warnings.append("页眉/页脚文本未纳入提取")
    if document.element.body.findall(".//" + qn("w:txbxContent")):
        warnings.append("文本框内容未纳入提取")
    for content in document.element.body.findall(".//" + qn("w:sdtContent")):
        if any(node.tag in (qn("w:tr"), qn("w:tc")) for node in content.iterchildren()):
            warnings.append("部分表格行或单元格由内容控件包裹，未纳入提取")
            break
    if not units:
        units = [ParsedUnit(unit_key="docx:0", locator={"type": "docx"},
                            text="", status="no_text_detected")]
    for position, unit in enumerate(units):
        unit.locator["document_order"] = position
    result = make_result(units, PARSER, {"parts": ["body", "tables"]}, warnings)
    if warnings and result.status == "complete":
        result.status = "partial"
    return result


def _emit_table(table: Table, path: list[int], units: list[ParsedUnit],
                seen: dict[int, object], warnings: list[str]) -> None:
    for row_index, row in enumerate(table.rows):
        for col_index, cell in enumerate(row.cells):
            # 合并单元格会在 ``row.cells`` 里重复出现同一个 ``w:tc``，只应提取一次。
            # 用 ``id()`` 去重时必须同时持有代理对象：lxml 的 Python 代理是按需创建
            # 且可被回收的，只记 id 会让后面**另一个**单元格复用同一个地址而被误判
            # 为"已提取"——那正是"表格最后一个单元格凭空消失"的成因。
            tc = cell._tc
            key = id(tc)
            if key in seen and seen[key] is tc:
                continue
            seen[key] = tc
            key = "docx:t:" + ".".join(str(p) for p in path) + f":{row_index}:{col_index}"
            locator = {"type": "docx", "table_path": path, "row": row_index,
                       "col": col_index, "cell": f"R{row_index}C{col_index}"}
            paragraphs: list[str] = []
            nested_index = 0
            for block in _blocks(tc, warnings):
                if block.tag == qn("w:p"):
                    paragraphs.append(_paragraph_text(Paragraph(block, cell), warnings))
                    continue
                _emit_cell_paragraphs(units, key, locator, paragraphs, nested_index)
                paragraphs.clear()
                _emit_table(Table(block, cell), [*path, row_index, col_index, nested_index],
                            units, seen, warnings)
                nested_index += 1
            _emit_cell_paragraphs(units, key, locator, paragraphs, nested_index)


def _emit_cell_paragraphs(units, key, locator, paragraphs, position):
    text = "\n".join(paragraphs).strip()
    if text:
        unit_key = f"{key}:p:{position}" if position else key
        units.append(ParsedUnit(unit_key=unit_key, locator=dict(locator), text=text))


def _sdt_content(control, warnings):
    content = control.find(qn("w:sdtContent"))
    if content is None:
        warning = "有内容控件未能提取"
        if warning not in warnings:
            warnings.append(warning)
    return content


def _blocks(parent, warnings):
    for child in parent.iterchildren():
        if child.tag in (qn("w:p"), qn("w:tbl")):
            yield child
        elif child.tag == qn("w:sdt"):
            content = _sdt_content(child, warnings)
            if content is not None:
                yield from _blocks(content, warnings)


def _paragraph_text(paragraph: Paragraph, warnings: list[str]) -> str:
    def texts(parent):
        for node in parent.iterchildren():
            if node.tag == qn("w:r"):
                yield Run(node, paragraph).text
            elif node.tag == qn("w:hyperlink"):
                yield Hyperlink(node, paragraph).text
            elif node.tag == qn("w:sdt"):
                content = _sdt_content(node, warnings)
                if content is not None:
                    yield from texts(content)

    return "".join(texts(paragraph._p))


def _has_header_footer_text(document) -> bool:
    for section in document.sections:
        for part in (section.header, section.footer):
            if part is None:
                continue
            if any(p.text.strip() for p in part.paragraphs):
                return True
    return False
