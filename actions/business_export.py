"""Export the CRM to an Excel workbook."""

from __future__ import annotations

import contextlib
from pathlib import Path

from core import business_db


def business_export(parameters: dict, player=None, session_memory=None) -> str:
    raw = str(parameters.get("path") or "").strip()
    # Path("") is "." (truthy), so the old default check never fired and an
    # export without a path crashed on with_suffix(). Build the default first.
    path = Path(raw).expanduser() if raw else Path.home() / "Desktop" / "Stonica_CRM.xlsx"
    if path.suffix.lower() != ".xlsx":
        path = path.with_suffix(".xlsx")
    path.parent.mkdir(parents=True, exist_ok=True)

    try:
        import openpyxl
    except ImportError:
        return "Excel export needs openpyxl: pip install openpyxl"

    rows = business_db.export_rows()
    workbook = openpyxl.Workbook()
    workbook.remove(workbook.active)
    for table in ("clients", "notes", "quotes", "projects", "followups", "drafts", "invoices"):
        sheet = workbook.create_sheet(table.title())
        items = rows.get(table, [])
        if not items:
            sheet.append(["empty"])
            continue
        headers = list(items[0].keys())
        sheet.append(headers)
        for item in items:
            sheet.append([item.get(header, "") for header in headers])
        for column, header in enumerate(headers, 1):
            width = max(12, min(48, len(str(header)) + 6))
            sheet.column_dimensions[openpyxl.utils.get_column_letter(column)].width = width
    workbook.save(str(path))
    if player is not None:
        with contextlib.suppress(Exception):
            player.write_log(f"BUSINESS: exported CRM to {path}")
    return f"Exported the CRM to {path}."


TOOL = {
    "name": "business_export",
    "description": (
        "Exports the local business CRM into an Excel workbook (clients, notes, "
        "quotes, projects, follow-ups, drafts). Defaults to Desktop/Stonica_CRM.xlsx "
        "and overwrites that file; pass path for a separate copy."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "path": {"type": "STRING", "description": "Output path; defaults to Desktop/Stonica_CRM.xlsx."},
        },
        "required": [],
    },
    "handler": business_export,
}
