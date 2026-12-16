"""
Invoice management for the CRM.

Create invoices, list them, mark as paid, and generate a printable PDF.
Nothing is sent automatically: the PDF is written to disk and the path is
returned so the user (or WhatsApp/email tool) can deliver it.
"""

from __future__ import annotations

import contextlib
from pathlib import Path

from core import business_db


def _pdf_path(invoice_number: str) -> Path:
    safe = "".join(ch for ch in invoice_number if ch.isalnum() or ch in ("-", "_"))
    return Path.home() / "Desktop" / f"Invoice_{safe}.pdf"


def _generate_pdf(invoice: dict, out_path: Path) -> None:
    try:
        import fitz  # PyMuPDF — already a project dependency
    except ImportError as exc:
        raise RuntimeError("PDF generation needs pymupdf: pip install pymupdf") from exc

    doc = fitz.open()
    page = doc.new_page()
    width, height = page.rect.width, page.rect.height
    margin = 60

    def text(x: float, y: float, s: str, size: float = 10, bold: bool = False) -> None:
        fontname = "helv" if not bold else "hebo"
        page.insert_text((x, y), s, fontname=fontname, fontsize=size, color=(0, 0, 0))

    # Header
    text(margin, margin, "INVOICE", size=22, bold=True)
    text(width - margin - 120, margin, invoice.get("invoice_number", ""), size=10)
    text(width - margin - 120, margin + 16, f"Status: {invoice.get('status', '')}", size=10)

    y = margin + 40
    text(margin, y, f"Client: {invoice.get('client', '')}", size=11, bold=True)
    y += 16
    if invoice.get("company"):
        text(margin, y, f"Company: {invoice.get('company')}", size=10)
        y += 14
    if invoice.get("email"):
        text(margin, y, f"Email: {invoice.get('email')}", size=10)
        y += 14
    if invoice.get("phone"):
        text(margin, y, f"Phone: {invoice.get('phone')}", size=10)
        y += 20

    text(margin, y, f"Invoice No: {invoice.get('invoice_number', '')}", size=10)
    y += 14
    text(margin, y, f"Issued: {invoice.get('issued_date', '')}", size=10)
    y += 14
    text(margin, y, f"Due: {invoice.get('due_date') or '—'}", size=10)
    y += 14
    text(margin, y, f"Currency: {invoice.get('currency', 'PKR')}", size=10)
    y += 24

    # Line item
    text(margin, y, "Description", size=10, bold=True)
    text(width - margin - 100, y, "Amount", size=10, bold=True)
    y += 16
    page.draw_line((margin, y), (width - margin, y))
    y += 10
    desc = invoice.get("detail") or "Services rendered"
    text(margin, y, desc, size=10)
    text(width - margin - 100, y, f"{invoice.get('amount', '')} {invoice.get('currency', 'PKR')}", size=10)
    y += 30

    # Total
    page.draw_line((width - margin - 140, y), (width - margin, y))
    text(width - margin - 140, y, "Total", size=11, bold=True)
    text(width - margin - 100, y, f"{invoice.get('amount', '')} {invoice.get('currency', 'PKR')}", size=11, bold=True)
    y += 40

    text(margin, y, "Thank you for your business.", size=10)
    text(margin, y + 14, "Please remit payment by the due date.", size=10)

    doc.save(str(out_path))
    doc.close()


def business_invoice(parameters: dict, player=None, session_memory=None) -> str:
    action = str(parameters.get("action") or "create").strip().lower()

    if action == "create":
        client = str(parameters.get("client") or "").strip()
        amount = str(parameters.get("amount") or "").strip()
        currency = str(parameters.get("currency") or "PKR").strip()
        due_date = str(parameters.get("due_date") or "").strip()
        detail = str(parameters.get("detail") or "").strip()
        invoice_number = str(parameters.get("invoice_number") or "").strip()

        if not client:
            return "Which client is this invoice for?"
        if not amount:
            return "What is the invoice amount?"

        result = business_db.add_invoice(
            client, amount, currency, due_date, detail, invoice_number
        )
        if not result.get("ok"):
            return f"Could not create invoice: {result.get('error')}"

        invoice = business_db.get_invoice(result["id"])
        pdf_path = _pdf_path(result["invoice_number"])
        try:
            _generate_pdf(invoice, pdf_path)
        except Exception as exc:
            return (
                f"Invoice #{result['invoice_number']} created for {client} "
                f"({amount} {currency}), but PDF generation failed: {exc}"
            )

        return (
            f"Invoice #{result['invoice_number']} for {client}: "
            f"{amount} {currency}, status unpaid.\nPDF saved to: {pdf_path}"
        )

    if action == "list":
        status = str(parameters.get("status") or "").strip()
        invoices = business_db.list_invoices(status if status else None)
        if not invoices:
            return "No invoices found."
        lines = [f"{inv['invoice_number']} — {inv['client']} — {inv['amount']} {inv['currency']} — {inv['status']}"
                 for inv in invoices[:25]]
        return "\n".join(lines)

    if action == "paid":
        invoice_id = parameters.get("invoice_id")
        if invoice_id is None:
            return "Which invoice ID should I mark as paid?"
        business_db.mark_invoice_paid(int(invoice_id))
        return f"Invoice #{invoice_id} marked as paid."

    if action == "get":
        invoice_id = parameters.get("invoice_id")
        if invoice_id is None:
            return "Which invoice ID should I look up?"
        invoice = business_db.get_invoice(int(invoice_id))
        if not invoice:
            return f"No invoice with id {invoice_id}."
        pdf_path = _pdf_path(invoice["invoice_number"])
        return (
            f"Invoice #{invoice['invoice_number']} for {invoice['client']}\n"
            f"Amount: {invoice['amount']} {invoice['currency']}\n"
            f"Status: {invoice['status']}\n"
            f"Issued: {invoice['issued_date']}\n"
            f"Due: {invoice.get('due_date') or '—'}\n"
            f"Detail: {invoice.get('detail') or '—'}\n"
            f"PDF: {pdf_path}"
        )

    return "Unknown invoice action. Use: create | list | paid | get"


TOOL = {
    "name": "business_invoice",
    "description": (
        "Create, list, view, and mark invoices as paid in the CRM. "
        "Generates a printable PDF on the Desktop for every new invoice. "
        "Actions: create (client, amount, currency, due_date, detail), "
        "list (optional status filter), paid (invoice_id), get (invoice_id)."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "description": "create | list | paid | get"},
            "client": {"type": "STRING", "description": "Client name (for create)."},
            "amount": {"type": "STRING", "description": "Invoice amount (for create)."},
            "currency": {"type": "STRING", "description": "Currency code, default PKR."},
            "due_date": {"type": "STRING", "description": "Due date YYYY-MM-DD (for create)."},
            "detail": {"type": "STRING", "description": "Description of goods/services (for create)."},
            "invoice_number": {"type": "STRING", "description": "Custom invoice number (optional)."},
            "invoice_id": {"type": "NUMBER", "description": "Invoice id (for paid/get)."},
            "status": {"type": "STRING", "description": "Filter status for list (unpaid/paid)."},
        },
        "required": ["action"],
    },
    "handler": business_invoice,
}
