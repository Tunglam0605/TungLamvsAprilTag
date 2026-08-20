"""Apply the repository's standard Word formatting to an existing DOCX.

This script changes presentation/navigation only. It must not be used to rewrite
technical content, state semantics, API contracts, or source-derived values.

Usage:
    python scripts/docx_style_standard.py input.docx output.docx
    python scripts/docx_style_standard.py input.docx output.docx --replace-static-toc

Requires:
    python-docx
"""

from __future__ import annotations

import argparse
from pathlib import Path

from docx import Document
from docx.enum.style import WD_STYLE_TYPE
from docx.enum.table import WD_CELL_VERTICAL_ALIGNMENT, WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Pt
from docx.text.paragraph import Paragraph

FONT_NAME = "Times New Roman"
BODY_SIZE_PT = 12
LINE_SPACING = 1.5
CENTER_BODY_HEADERS = {"STT", "NO.", "NO", "#", "ID", "BIT"}


def _set_run_font(run, *, size: int | None = None, bold: bool | None = None) -> None:
    run.font.name = FONT_NAME
    if size is not None:
        run.font.size = Pt(size)
    if bold is not None:
        run.bold = bold
    r_pr = run._element.get_or_add_rPr()
    r_fonts = r_pr.rFonts
    if r_fonts is None:
        r_fonts = OxmlElement("w:rFonts")
        r_pr.insert(0, r_fonts)
    for attribute in ("ascii", "hAnsi", "eastAsia", "cs"):
        r_fonts.set(qn(f"w:{attribute}"), FONT_NAME)


def _set_style_font(style, *, size: int | None = None, bold: bool | None = None) -> None:
    style.font.name = FONT_NAME
    if size is not None:
        style.font.size = Pt(size)
    if bold is not None:
        style.font.bold = bold
    r_pr = style.element.get_or_add_rPr()
    r_fonts = r_pr.rFonts
    if r_fonts is None:
        r_fonts = OxmlElement("w:rFonts")
        r_pr.insert(0, r_fonts)
    for attribute in ("ascii", "hAnsi", "eastAsia", "cs"):
        r_fonts.set(qn(f"w:{attribute}"), FONT_NAME)


def _delete_paragraph(paragraph: Paragraph) -> None:
    element = paragraph._element
    element.getparent().remove(element)
    paragraph._p = paragraph._element = None


def _toc_heading_style(document: Document):
    try:
        style = document.styles["TOC Heading"]
    except KeyError:
        style = document.styles.add_style("TOC Heading", WD_STYLE_TYPE.PARAGRAPH)
    _set_style_font(style, size=14, bold=True)
    style.paragraph_format.line_spacing = LINE_SPACING
    return style


def _insert_toc_after(paragraph: Paragraph) -> None:
    element = OxmlElement("w:p")
    paragraph._p.addnext(element)
    toc_paragraph = Paragraph(element, paragraph._parent)
    toc_paragraph.paragraph_format.line_spacing = LINE_SPACING

    begin_run = OxmlElement("w:r")
    begin = OxmlElement("w:fldChar")
    begin.set(qn("w:fldCharType"), "begin")
    begin_run.append(begin)
    toc_paragraph._p.append(begin_run)

    instruction_run = OxmlElement("w:r")
    instruction = OxmlElement("w:instrText")
    instruction.set(qn("xml:space"), "preserve")
    instruction.text = ' TOC \\o "1-3" \\h \\z \\u '
    instruction_run.append(instruction)
    toc_paragraph._p.append(instruction_run)

    separator_run = OxmlElement("w:r")
    separator = OxmlElement("w:fldChar")
    separator.set(qn("w:fldCharType"), "separate")
    separator_run.append(separator)
    toc_paragraph._p.append(separator_run)

    result_run = OxmlElement("w:r")
    result_props = OxmlElement("w:rPr")
    result_fonts = OxmlElement("w:rFonts")
    for attribute in ("ascii", "hAnsi", "eastAsia", "cs"):
        result_fonts.set(qn(f"w:{attribute}"), FONT_NAME)
    result_props.append(result_fonts)
    result_run.append(result_props)
    result_text = OxmlElement("w:t")
    result_text.text = "Mục lục tự động - cập nhật trường trong Word nếu chưa được refresh."
    result_run.append(result_text)
    toc_paragraph._p.append(result_run)

    end_run = OxmlElement("w:r")
    end = OxmlElement("w:fldChar")
    end.set(qn("w:fldCharType"), "end")
    end_run.append(end)
    toc_paragraph._p.append(end_run)


def _enable_field_update(document: Document) -> None:
    settings = document.settings._element
    update_fields = settings.find(qn("w:updateFields"))
    if update_fields is None:
        update_fields = OxmlElement("w:updateFields")
        settings.append(update_fields)
    update_fields.set(qn("w:val"), "true")


def _add_page_number(footer) -> None:
    paragraph = footer.paragraphs[0] if footer.paragraphs else footer.add_paragraph()
    paragraph.clear()
    paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
    paragraph.paragraph_format.line_spacing = 1.0

    prefix = paragraph.add_run("Trang ")
    _set_run_font(prefix, size=10)

    run = OxmlElement("w:r")
    run_props = OxmlElement("w:rPr")
    run_fonts = OxmlElement("w:rFonts")
    for attribute in ("ascii", "hAnsi", "eastAsia", "cs"):
        run_fonts.set(qn(f"w:{attribute}"), FONT_NAME)
    run_props.append(run_fonts)
    size = OxmlElement("w:sz")
    size.set(qn("w:val"), "20")
    run_props.append(size)
    run.append(run_props)

    begin = OxmlElement("w:fldChar")
    begin.set(qn("w:fldCharType"), "begin")
    instruction = OxmlElement("w:instrText")
    instruction.set(qn("xml:space"), "preserve")
    instruction.text = " PAGE "
    separator = OxmlElement("w:fldChar")
    separator.set(qn("w:fldCharType"), "separate")
    result = OxmlElement("w:t")
    result.text = "1"
    end = OxmlElement("w:fldChar")
    end.set(qn("w:fldCharType"), "end")
    for element in (begin, instruction, separator, result, end):
        run.append(element)
    paragraph._p.append(run)


def _format_table(table) -> None:
    table.alignment = WD_TABLE_ALIGNMENT.LEFT
    header_labels = (
        [cell.text.strip().upper() for cell in table.rows[0].cells]
        if table.rows
        else []
    )

    for row_index, row in enumerate(table.rows):
        for column_index, cell in enumerate(row.cells):
            cell.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.CENTER
            for paragraph in cell.paragraphs:
                paragraph.paragraph_format.line_spacing = LINE_SPACING
                paragraph.paragraph_format.space_before = Pt(0)
                paragraph.paragraph_format.space_after = Pt(0)
                if row_index == 0:
                    paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
                elif (
                    column_index < len(header_labels)
                    and header_labels[column_index] in CENTER_BODY_HEADERS
                ):
                    paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
                else:
                    paragraph.alignment = WD_ALIGN_PARAGRAPH.LEFT
                for run in paragraph.runs:
                    _set_run_font(run, size=BODY_SIZE_PT, bold=True if row_index == 0 else None)


def apply_standard(document: Document, *, replace_static_toc: bool = False) -> None:
    normal = document.styles["Normal"]
    _set_style_font(normal, size=BODY_SIZE_PT)
    normal.paragraph_format.line_spacing = LINE_SPACING
    normal.paragraph_format.space_after = Pt(0)

    for style_name, size in (
        ("Heading 1", 14),
        ("Heading 2", 13),
        ("Heading 3", 12),
        ("Heading 4", 12),
    ):
        try:
            style = document.styles[style_name]
        except KeyError:
            continue
        _set_style_font(style, size=size, bold=True)
        style.paragraph_format.line_spacing = LINE_SPACING

    for style_name in ("List Bullet", "List Number"):
        try:
            style = document.styles[style_name]
        except KeyError:
            continue
        _set_style_font(style, size=BODY_SIZE_PT)
        style.paragraph_format.line_spacing = LINE_SPACING

    toc_style = _toc_heading_style(document)
    toc_paragraph = None
    paragraphs = list(document.paragraphs)
    for index, paragraph in enumerate(paragraphs):
        if paragraph.text.strip().upper() != "MỤC LỤC":
            continue
        toc_paragraph = paragraph
        paragraph.style = toc_style
        if replace_static_toc:
            for following in paragraphs[index + 1 :]:
                if following.style.name.startswith("Heading") and following.text.strip():
                    break
                _delete_paragraph(following)
        break

    if toc_paragraph is not None:
        _insert_toc_after(toc_paragraph)

    for paragraph in document.paragraphs:
        paragraph.paragraph_format.line_spacing = LINE_SPACING
        if paragraph.style.name in {"Normal", "List Bullet", "List Number"}:
            for run in paragraph.runs:
                _set_run_font(run, size=BODY_SIZE_PT)
        else:
            for run in paragraph.runs:
                _set_run_font(run)

    for table in document.tables:
        _format_table(table)

    for section in document.sections:
        _add_page_number(section.footer)

    _enable_field_update(document)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Apply the repository DOCX style baseline.")
    parser.add_argument("input", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument(
        "--replace-static-toc",
        action="store_true",
        help=(
            "Remove manually typed TOC lines after the MỤC LỤC heading "
            "before inserting the Word TOC field."
        ),
    )
    return parser


def main() -> int:
    args = build_parser().parse_args()
    document = Document(args.input)
    apply_standard(document, replace_static_toc=args.replace_static_toc)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    document.save(args.output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
