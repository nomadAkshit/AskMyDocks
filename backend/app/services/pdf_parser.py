"""Multi-format document text extraction (PDF, DOCX, XLSX, CSV, TXT, MD, JSON)."""

import csv
import io
from dataclasses import dataclass
from pathlib import Path

import docx
import openpyxl
import pymupdf


class ScannedPDFError(Exception):
    """Raised when a document contains no extractable text (e.g., scanned images)."""


@dataclass(frozen=True)
class PageText:
    """Extracted text content for a single 1-indexed page or logical section."""

    page_number: int
    text: str


def extract_pages_from_pdf(file_path: str | Path) -> tuple[list[PageText], int]:
    """Extract text per page from a PDF file using PyMuPDF.

    Returns a tuple of (non_empty_pages, total_page_count).
    Raises ScannedPDFError if the PDF has no extractable text across all pages.
    """
    path = Path(file_path)
    if not path.exists():
        raise FileNotFoundError(f"PDF file not found at {path}")

    pages: list[PageText] = []
    total_chars = 0

    with pymupdf.open(path) as doc:
        page_count = len(doc)
        if page_count == 0:
            raise ScannedPDFError("PDF has 0 pages and no extractable text.")

        for idx, page in enumerate(doc, start=1):
            raw_text = page.get_text("text") or ""
            cleaned = raw_text.strip()
            if cleaned:
                total_chars += len("".join(cleaned.split()))
                pages.append(PageText(page_number=idx, text=cleaned))

    if total_chars < 10:
        raise ScannedPDFError(
            "No extractable text found in this PDF. "
            "It appears to be a scanned or image-only document."
        )

    return pages, page_count


def _paginate_lines(lines: list[str], words_per_page: int = 1200) -> list[PageText]:
    """Group lines into logical 1-indexed pages for non-paginated formats."""
    pages: list[PageText] = []
    current_lines: list[str] = []
    current_words = 0
    page_num = 1

    for line in lines:
        stripped = line.strip()
        if not stripped:
            continue
        w_count = len(stripped.split())
        if current_lines and current_words + w_count > words_per_page:
            pages.append(PageText(page_number=page_num, text="\n\n".join(current_lines)))
            page_num += 1
            current_lines = [stripped]
            current_words = w_count
        else:
            current_lines.append(stripped)
            current_words += w_count

    if current_lines:
        pages.append(PageText(page_number=page_num, text="\n\n".join(current_lines)))
    return pages


def extract_pages_from_file(file_path: str | Path) -> tuple[list[PageText], int]:
    """Extract text pages/sheets/sections from PDF, DOCX, XLSX, CSV, or plain-text files."""
    path = Path(file_path)
    if not path.exists():
        raise FileNotFoundError(f"File not found at {path}")

    ext = path.suffix.lower()
    if ext == ".pdf":
        return extract_pages_from_pdf(path)

    if ext == ".docx":
        document = docx.Document(str(path))
        lines = [p.text for p in document.paragraphs if p.text.strip()]
        for table in document.tables:
            for row in table.rows:
                row_text = " | ".join(cell.text.strip() for cell in row.cells if cell.text.strip())
                if row_text:
                    lines.append(row_text)
        pages = _paginate_lines(lines)
        if not pages:
            raise ScannedPDFError("No extractable text found in this Word document.")
        return pages, len(pages)

    if ext in {".xlsx", ".xlsm"}:
        wb = openpyxl.load_workbook(str(path), read_only=True, data_only=True)
        pages: list[PageText] = []
        for idx, sheet_name in enumerate(wb.sheetnames, start=1):
            ws = wb[sheet_name]
            sheet_lines: list[str] = [f"Sheet: {sheet_name}"]
            for row in ws.iter_rows(values_only=True):
                cells = [str(c).strip() for c in row if c is not None and str(c).strip()]
                if cells:
                    sheet_lines.append(" | ".join(cells))
            if len(sheet_lines) > 1:
                pages.append(PageText(page_number=idx, text="\n".join(sheet_lines)))
        wb.close()
        if not pages:
            raise ScannedPDFError("No extractable data found in this spreadsheet.")
        return pages, len(pages)

    if ext == ".csv":
        raw = path.read_bytes().decode("utf-8", errors="replace")
        reader = csv.reader(io.StringIO(raw))
        lines = [" | ".join(cell.strip() for cell in row if cell.strip()) for row in reader]
        pages = _paginate_lines([line for line in lines if line])
        if not pages:
            raise ScannedPDFError("CSV file contains no extractable rows.")
        return pages, len(pages)

    # Plain text, Markdown, JSON, Log
    text = path.read_bytes().decode("utf-8", errors="replace")
    pages = _paginate_lines(text.splitlines())
    if not pages:
        raise ScannedPDFError("File contains no extractable text.")
    return pages, len(pages)
