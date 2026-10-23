# Repository agent instructions

## Word / DOCX document standard

Whenever an agent creates, edits, regenerates, or reformats a Microsoft Word `.docx` document for this repository, it MUST follow `docs/WORD_DOCUMENT_STANDARD.md`.

The formatting baseline is mandatory unless the user explicitly overrides a specific rule:

- Use **Times New Roman** throughout the document, including headings, tables, headers, footers, captions, and TOC text.
- Normal body text: **12 pt**, **1.5 line spacing**.
- Use real Word heading styles (`Heading 1`, `Heading 2`, `Heading 3`, ...) for hierarchical sections so navigation and TOC work correctly.
- Insert a **real automatic Table of Contents field** based on heading levels; do not build the TOC as manually typed lines.
- Insert **automatic page-number fields** in the footer.
- Tables: align the table to the left page margin; vertically center cell contents; center and bold the header row; left-align normal body-cell text; center index/identifier columns such as `STT`, `No.`, `#`, `ID`, or `Bit` when appropriate.
- Preserve technical content, terminology, state semantics, contracts, values, and source-derived statements while reformatting. Formatting work must not silently rewrite technical meaning.

For repeatable formatting, prefer using `scripts/docx_style_standard.py` and then visually verify the resulting DOCX before delivery.