"""Document text extraction (PDF / DOCX / XLSX / plain text / RTF / HTML + images passthrough)."""

from __future__ import annotations

from pathlib import Path

TEXT_EXTS = {".txt", ".md", ".markdown", ".text", ".log", ".csv", ".tsv", ".json", ".jsonl",
             ".yaml", ".yml", ".xml", ".html", ".htm", ".ini", ".toml", ".py", ".js", ".ts",
             ".sql", ".rtf", ".env.example"}
PDF_EXTS = {".pdf"}
DOCX_EXTS = {".docx", ".doc"}
XLSX_EXTS = {".xlsx", ".xlsm", ".xls"}
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".svg", ".tif", ".tiff", ".ico"}

SUPPORTED_EXTS = TEXT_EXTS | PDF_EXTS | DOCX_EXTS | XLSX_EXTS | IMAGE_EXTS


def extract_text(path: Path, raw: bytes) -> tuple[str, list[str]]:
    """Return (extracted_text, warnings). Never raises."""
    ext = path.suffix.lower()
    warnings: list[str] = []
    try:
        if ext in PDF_EXTS:
            return _pdf(raw)
        if ext in DOCX_EXTS:
            return _docx(raw, warnings)
        if ext in XLSX_EXTS:
            return _xlsx(raw, warnings)
        if ext in IMAGE_EXTS:
            warnings.append("image stored; no OCR text extraction performed")
            return "", warnings
        if ext in TEXT_EXTS or _looks_text(raw):
            text = raw.decode("utf-8", errors="replace")
            if ext in (".html", ".htm"):
                text = _strip_html(text)
            elif ext == ".rtf":
                text = _strip_rtf(text)
            return text.strip(), warnings
        warnings.append(f"unsupported extension '{ext}'; stored without extraction")
        return "", warnings
    except Exception as e:  # noqa: BLE001 — extraction must never block the upload
        warnings.append(f"extraction failed: {e}")
        return "", warnings


def _looks_text(raw: bytes) -> bool:
    if not raw:
        return True
    sample = raw[:4096]
    if b"\x00" in sample:
        return False
    try:
        sample.decode("utf-8")
        return True
    except UnicodeDecodeError:
        return False


def _pdf(raw: bytes) -> tuple[str, list[str]]:
    import io

    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(raw))
    pages = [(page.extract_text() or "") for page in reader.pages]
    text = "\n\n".join(p.strip() for p in pages).strip()
    warnings = [] if text else ["no extractable text in PDF (scanned image?)"]
    return text, warnings


def _docx(raw: bytes, warnings: list[str]) -> tuple[str, list[str]]:
    import io

    try:
        from docx import Document  # python-docx
    except ImportError:
        warnings.append("python-docx not installed; DOCX not extracted")
        return "", warnings
    doc = Document(io.BytesIO(raw))
    parts = [p.text for p in doc.paragraphs if p.text.strip()]
    for table in doc.tables:
        for row in table.rows:
            cells = [c.text.strip() for c in row.cells]
            if any(cells):
                parts.append(" | ".join(cells))
    return "\n".join(parts).strip(), warnings


def _xlsx(raw: bytes, warnings: list[str]) -> tuple[str, list[str]]:
    import io

    try:
        from openpyxl import load_workbook
    except ImportError:
        warnings.append("openpyxl not installed; XLSX not extracted")
        return "", warnings
    wb = load_workbook(io.BytesIO(raw), read_only=True, data_only=True)
    parts: list[str] = []
    for ws in wb.worksheets:
        parts.append(f"## Sheet: {ws.title}")
        for row in ws.iter_rows(values_only=True):
            cells = ["" if v is None else str(v) for v in row]
            if any(c.strip() for c in cells):
                parts.append(" | ".join(cells))
    wb.close()
    return "\n".join(parts).strip(), warnings


def _strip_html(text: str) -> str:
    import re
    text = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", text, flags=re.DOTALL | re.IGNORECASE)
    text = re.sub(r"<[^>]+>", " ", text)
    text = re.sub(r"\s+", " ", text)
    return text.strip()


def _strip_rtf(text: str) -> str:
    import re
    text = re.sub(r"\\'[0-9a-fA-F]{2}", " ", text)
    text = re.sub(r"[{}\\]", " ", text)
    text = re.sub(r"\s+", " ", text)
    return text.strip()
