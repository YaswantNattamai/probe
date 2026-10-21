"""PDF validation and column-aware text extraction (PyMuPDF).

Why not just page.get_text()? Two-column resumes (skills sidebar + main column) come out
interleaved line by line in plain reading order. Instead we read text *blocks* and:
  1. treat blocks that are wide or straddle the page centre as full-width "separators"
     (name header, section headings across the page),
  2. between separators, emit the left column top-to-bottom, then the right column.

Limitations (documented in DECISIONS.md D5): scanned/image-only PDFs have no text layer
(no OCR); three or more columns and text inside tables or graphics may come out in the
wrong order.
"""

from dataclasses import dataclass

import pymupdf


class PdfError(ValueError):
    """A user-facing validation error."""


@dataclass(frozen=True)
class ExtractedPdf:
    text: str
    pages: int


def extract_resume_text(data: bytes, max_pages: int) -> ExtractedPdf:
    if not data.startswith(b"%PDF-"):
        raise PdfError("File is not a PDF")
    try:
        doc = pymupdf.open(stream=data, filetype="pdf")
    except Exception as exc:  # noqa: BLE001 - any parser failure means an unusable file
        raise PdfError("PDF could not be read; it may be corrupted") from exc
    with doc:
        if doc.needs_pass:
            raise PdfError("PDF is password-protected")
        if doc.page_count > max_pages:
            raise PdfError(f"Resume must be at most {max_pages} pages (got {doc.page_count})")
        text = "\n\n".join(_page_text(doc.load_page(i)) for i in range(doc.page_count))
        pages = doc.page_count
    if len(text.strip()) < 50:
        raise PdfError(
            "No text found in the PDF. It looks scanned or image-only; please upload a "
            "text-based PDF (e.g. exported from Word or Google Docs)."
        )
    return ExtractedPdf(text=text.strip(), pages=pages)


def _page_text(page: pymupdf.Page) -> str:
    width = page.rect.width
    mid = width / 2
    blocks = [
        (x0, y0, x1, text.strip())
        for x0, y0, x1, _y1, text, _no, kind in page.get_text("blocks")
        if kind == 0 and text.strip()  # kind 0 = text, 1 = image
    ]
    blocks.sort(key=lambda b: b[1])

    def is_full_width(x0: float, x1: float) -> bool:
        return bool((x1 - x0) > 0.6 * width or (x0 < mid - 15 and x1 > mid + 15))

    out: list[str] = []
    left: list[tuple[float, str]] = []
    right: list[tuple[float, str]] = []

    def flush() -> None:
        out.extend(t for _, t in sorted(left))
        out.extend(t for _, t in sorted(right))
        left.clear()
        right.clear()

    for x0, y0, x1, text in blocks:
        if is_full_width(x0, x1):
            flush()
            out.append(text)
        elif x1 <= mid + 15:
            left.append((y0, text))
        else:
            right.append((y0, text))
    flush()
    return "\n".join(out)
