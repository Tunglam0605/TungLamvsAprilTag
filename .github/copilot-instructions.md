# Copilot / coding-agent instructions

For any task that creates or edits a `.docx` file in this repository, read and follow `docs/WORD_DOCUMENT_STANDARD.md` before generating the document.

Mandatory defaults unless the user explicitly overrides them:

- Times New Roman throughout.
- Body text 12 pt, 1.5 line spacing.
- Real hierarchical Word heading styles (`Heading 1`, `Heading 2`, `Heading 3`, ...).
- Automatic Word Table of Contents field based on heading levels.
- Automatic footer page-number field.
- Tables aligned to the left page margin; cells vertically centered; header row bold and horizontally centered; normal body-cell text left aligned; short index/ID columns may be centered.
- Reformatting must not change technical semantics, values, source-derived claims, state names, or API contracts.

Use `scripts/docx_style_standard.py` as the repeatable formatter when applicable, then render/inspect the finished document before delivery.