"""Print the plain text of a PDF or DOCX billing document to stdout.

Usage: uv run python extract_text.py <path-to-document>

The text stays on this computer. It may contain the client name, so the
caller must not repeat it; only allow-listed values go into the invoice.
"""

import argparse
import pathlib
import sys

SUPPORTED = {".pdf", ".docx"}


def pdf_text(path: pathlib.Path) -> str:
    import pymupdf

    with pymupdf.open(str(path)) as document:
        return "\n".join(page.get_text() for page in document)


def docx_text(path: pathlib.Path) -> str:
    import docx

    document = docx.Document(str(path))
    parts = [paragraph.text for paragraph in document.paragraphs]
    for table in document.tables:
        for row in table.rows:
            parts.append(" | ".join(cell.text.strip() for cell in row.cells))
    return "\n".join(parts)


def main() -> int:
    parser = argparse.ArgumentParser(description="Print the text of a PDF or DOCX file.")
    parser.add_argument("document", type=pathlib.Path)
    args = parser.parse_args()

    path: pathlib.Path = args.document
    suffix = path.suffix.lower()
    if not path.is_file():
        print(f"error: file not found: {path}", file=sys.stderr)
        return 2
    if suffix not in SUPPORTED:
        print(f"error: unsupported file type '{suffix}'. Use .pdf or .docx.", file=sys.stderr)
        return 2

    try:
        text = pdf_text(path) if suffix == ".pdf" else docx_text(path)
    except ImportError as exc:
        print(f"error: missing Python package ({exc.name}). From the repository root, run: uv sync --locked", file=sys.stderr)
        return 3

    if not text.strip():
        print("error: no text found. The PDF may be a scanned image and needs OCR first.", file=sys.stderr)
        return 4

    sys.stdout.reconfigure(encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
