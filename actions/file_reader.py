"""
Read the content of a file, whatever its format.

PDF, DOCX, PPTX, XLSX, old .doc/.ppt/.xls (through Office), CSV/TSV, plain
text and code are extracted locally. Images and scanned PDFs fall back to
Gemini vision. A filename without a full path is searched in Desktop,
Downloads and Documents.
"""

from __future__ import annotations

import contextlib
import csv
import os
from pathlib import Path

_TEXT_EXTENSIONS = {
    ".txt", ".md", ".markdown", ".py", ".js", ".ts", ".tsx", ".jsx", ".html",
    ".htm", ".css", ".json", ".jsonl", ".yaml", ".yml", ".xml", ".ini", ".cfg", ".log",
    ".java", ".c", ".cpp", ".h", ".hpp", ".cs", ".go", ".rs", ".php", ".rb",
    ".sh", ".bat", ".ps1", ".sql", ".toml", ".env", ".gitignore", ".svg",
    ".rst", ".tex", ".srt", ".vtt", ".rtf",
}
_IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif", ".tiff", ".tif"}
_LEGACY_OFFICE = {".doc", ".ppt", ".xls"}


def _locate(raw: str) -> Path:
    path = Path(os.path.expandvars(os.path.expanduser((raw or "").strip().strip('"'))))
    if path.exists() or path.is_absolute():
        return path
    for folder in ("Desktop", "Downloads", "Documents", "Pictures"):
        candidate = Path.home() / folder / raw
        if candidate.exists():
            return candidate
    for folder in ("Desktop", "Downloads", "Documents"):
        root = Path.home() / folder
        if root.exists():
            for candidate in root.rglob(raw):
                return candidate
    return path


def _pdf(path: Path, max_pages: int, password: str | None) -> str:
    from pypdf import PdfReader

    reader = PdfReader(str(path))
    if password:
        with contextlib.suppress(Exception):
            reader.decrypt(password)
    pages = reader.pages[: max(1, max_pages)]
    chunks = []
    for index, page in enumerate(pages, 1):
        text = page.extract_text() or ""
        if text.strip():
            chunks.append(f"--- page {index} ---\n{text.strip()}")
    return "\n\n".join(chunks)


def _docx(path: Path) -> str:
    import docx

    document = docx.Document(str(path))
    chunks = [p.text for p in document.paragraphs if p.text.strip()]
    for table in document.tables:
        for row in table.rows:
            cells = [cell.text.strip() for cell in row.cells]
            if any(cells):
                chunks.append(" | ".join(cells))
    return "\n".join(chunks)


def _pptx(path: Path) -> str:
    from pptx import Presentation

    deck = Presentation(str(path))
    chunks = []
    for index, slide in enumerate(deck.slides, 1):
        chunks.append(f"--- slide {index} ---")
        for shape in slide.shapes:
            if hasattr(shape, "text") and shape.text.strip():
                chunks.append(shape.text.strip())
    return "\n".join(chunks)


def _xlsx(path: Path, sheet: str = "") -> str:
    import openpyxl

    workbook = openpyxl.load_workbook(str(path), data_only=True, read_only=True)
    chunks = []
    for name in workbook.sheetnames:
        if sheet and sheet.lower() != name.lower():
            continue
        worksheet = workbook[name]
        chunks.append(f"--- sheet: {name} ---")
        for row in worksheet.iter_rows(values_only=True):
            values = ["" if value is None else str(value) for value in row]
            if any(values):
                chunks.append(" | ".join(values))
    return "\n".join(chunks)


def _xls(path: Path, sheet: str = "") -> str:
    import xlrd

    workbook = xlrd.open_workbook(str(path))
    chunks = []
    for name in workbook.sheet_names():
        if sheet and sheet.lower() != name.lower():
            continue
        worksheet = workbook.sheet_by_name(name)
        chunks.append(f"--- sheet: {name} ---")
        for index in range(min(worksheet.nrows, 500)):
            values = [str(value) for value in worksheet.row_values(index)]
            if any(value.strip() for value in values):
                chunks.append(" | ".join(values))
    return "\n".join(chunks)


def _legacy_word(path: Path) -> str:
    """Read an old .doc through Word itself (pywin32)."""
    import pythoncom
    import win32com.client

    pythoncom.CoInitialize()
    word = None
    document = None
    try:
        word = win32com.client.DispatchEx("Word.Application")
        word.Visible = False
        word.DisplayAlerts = 0
        document = word.Documents.Open(
            str(path.resolve()), ReadOnly=True, AddToRecentFiles=False
        )
        return str(document.Content.Text or "")
    finally:
        with contextlib.suppress(Exception):
            if document is not None:
                document.Close(False)
        with contextlib.suppress(Exception):
            if word is not None:
                word.Quit()
        with contextlib.suppress(Exception):
            pythoncom.CoUninitialize()


def _legacy_ppt(path: Path) -> str:
    """Read an old .ppt through PowerPoint itself (pywin32)."""
    import pythoncom
    import win32com.client

    pythoncom.CoInitialize()
    app = None
    deck = None
    try:
        app = win32com.client.DispatchEx("PowerPoint.Application")
        deck = app.Presentations.Open(
            str(path.resolve()), ReadOnly=True, WithWindow=False
        )
        chunks = []
        for index in range(1, int(deck.Slides.Count) + 1):
            slide = deck.Slides(index)
            chunks.append(f"--- slide {index} ---")
            for shape_index in range(1, int(slide.Shapes.Count) + 1):
                shape = slide.Shapes(shape_index)
                with contextlib.suppress(Exception):
                    if shape.HasTextFrame and shape.TextFrame.HasText:
                        chunks.append(str(shape.TextFrame.TextRange.Text).strip())
        return "\n".join(chunks)
    finally:
        with contextlib.suppress(Exception):
            if deck is not None:
                deck.Close()
        with contextlib.suppress(Exception):
            if app is not None:
                app.Quit()
        with contextlib.suppress(Exception):
            pythoncom.CoUninitialize()


def _csv(path: Path) -> str:
    with path.open("r", encoding="utf-8", errors="replace", newline="") as handle:
        sample = handle.read(4096)
        handle.seek(0)
        try:
            dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
        except Exception:
            dialect = csv.excel
        rows = list(csv.reader(handle, dialect))
    return "\n".join(" | ".join(row) for row in rows[:500])


def _zip(path: Path) -> str:
    import zipfile

    with zipfile.ZipFile(str(path)) as archive:
        names = archive.namelist()
        return f"ZIP archive with {len(names)} file(s):\n" + "\n".join(names[:200])


def file_reader(parameters: dict, player=None, session_memory=None) -> str:
    raw = str(parameters.get("path") or "").strip()
    if not raw:
        return "Which file should I read?"
    path = _locate(raw)
    if not path.exists() or not path.is_file():
        return f"I could not find that file: {raw}"

    max_chars = int(parameters.get("max_chars") or 12000)
    max_pages = int(parameters.get("max_pages") or 20)
    sheet = str(parameters.get("sheet") or "")
    password = parameters.get("password") or None
    extension = path.suffix.lower()

    try:
        if extension == ".pdf":
            text = _pdf(path, max_pages, password)
            if not text.strip():
                image, mime = _pdf_first_page(path)
                if image:
                    from actions._vision import describe

                    text = describe(image, mime, "Transcribe the text in this document page.")
            if not text.strip():
                return f"{path.name} has no extractable text — it may be a scanned PDF."
        elif extension == ".docx":
            text = _docx(path)
        elif extension == ".doc":
            text = _legacy_word(path)
        elif extension == ".pptx":
            text = _pptx(path)
        elif extension == ".ppt":
            text = _legacy_ppt(path)
        elif extension in (".xlsx", ".xlsm"):
            text = _xlsx(path, sheet)
        elif extension == ".xls":
            text = _xls(path, sheet)
        elif extension in (".csv", ".tsv"):
            text = _csv(path)
        elif extension == ".zip":
            text = _zip(path)
        elif extension in _IMAGE_EXTENSIONS:
            from actions._vision import describe

            question = str(parameters.get("question") or "Describe this image and transcribe any text in it.")
            mime = {
                ".jpg": "image/jpeg",
                ".jpeg": "image/jpeg",
                ".png": "image/png",
                ".webp": "image/webp",
                ".bmp": "image/bmp",
                ".gif": "image/gif",
                ".tiff": "image/tiff",
                ".tif": "image/tiff",
            }.get(extension, f"image/{extension.lstrip('.')}")
            text = describe(path.read_bytes(), mime, question)
        elif extension in _TEXT_EXTENSIONS or extension == "":
            text = path.read_text(encoding="utf-8", errors="replace")
        else:
            # Last resort: try text only when it looks like text. Reading a binary
            # with errors='replace' never throws but returns garbage.
            raw_bytes = path.read_bytes()
            sample = raw_bytes[:8192]
            if sample and b"\x00" not in sample:
                try:
                    text = sample.decode("utf-8")
                    if len(raw_bytes) > len(sample):
                        text = raw_bytes.decode("utf-8", errors="replace")
                except Exception:
                    text = raw_bytes.decode("utf-8", errors="replace")
            else:
                return (
                    f"{path.name} is a binary/{extension or 'unknown'} file that I can't read as text. "
                    "Upload a text/document/image version, or tell me what to extract from it."
                )
    except ImportError as exc:
        return f"To read {extension} files I need an extra package: {exc}"
    except Exception as exc:
        hint = ""
        if extension in _LEGACY_OFFICE:
            hint = (
                " Open it in Microsoft Office and save it as .docx/.pptx/.xlsx, "
                "then upload that copy."
            )
        return f"I could not read {path.name}: {exc}{hint}"

    text = (text or "").strip()
    if not text:
        return f"{path.name} is empty or has no readable text."
    if len(text) > max_chars:
        text = text[:max_chars] + f"\n… (truncated at {max_chars} characters)"
    header = f"{path.name} ({path.stat().st_size} bytes)\n\n"
    if player is not None:
        with contextlib.suppress(Exception):
            player.write_log(f"SYS: read {path.name}")
    return header + text


def _pdf_first_page(path: Path):
    try:
        try:
            import pymupdf as fitz
        except ImportError:  # Older PyMuPDF releases only expose ``fitz``.
            import fitz

        document = fitz.open(str(path))
        page = document.load_page(0)
        pixmap = page.get_pixmap(dpi=150)
        return pixmap.tobytes("png"), "image/png"
    except Exception:
        return None, ""


TOOL = {
    "name": "file_reader",
    "description": (
        "Reads the CONTENT of a file: PDF, DOCX, PPTX, XLSX, CSV, text/code, "
        "images and ZIP. Use this whenever the user asks what is inside a file "
        "or uploads one. Do not use file_manager.read for documents."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "path": {"type": "STRING", "description": "Full path, or a filename to search for."},
            "max_chars": {"type": "INTEGER", "description": "Max characters to return."},
            "max_pages": {"type": "INTEGER", "description": "Max PDF pages."},
            "sheet": {"type": "STRING", "description": "Worksheet name."},
            "password": {"type": "STRING", "description": "PDF password."},
            "question": {"type": "STRING", "description": "Question for images."},
        },
        "required": ["path"],
    },
    "handler": file_reader,
}
