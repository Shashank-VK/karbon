"""The "Show proof" Excel file: the answer, then the exact source rows beside their original sheet and row numbers."""
from __future__ import annotations

import io
import re
from datetime import date
from decimal import Decimal, InvalidOperation

from openpyxl import Workbook
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import Alignment, Font

from karbon.contracts import ProofTable, Record

# shortcut: Excel allows only two conditions, so negative amounts get ordinary (not lakh) commas
INR = '[>=10000000]"₹"##\\,##\\,##\\,##0.00;[>=100000]"₹"##\\,##\\,##0.00;"₹"##,##0.00'
FORMATS = {"money": INR, "count": "#,##0", "percent": '0.00"%"', "date": "d mmm yyyy"}
BOLD = Font(bold=True)
BAD_SHEET_CHARS = re.compile(r"[\[\]:*?/\\]")


def put(ws, row: int, col: int, value, unit: str = "text", bold: bool = False):
    """Write one cell. Text is always a string cell, never a formula, even if it starts with = + - or @."""
    cell = ws.cell(row, col)
    if value is None or value == "":
        return cell
    number = None
    try:
        if unit in ("money", "count", "percent"):
            number = Decimal(str(value))
        elif unit == "date":
            number = date.fromisoformat(str(value)[:10])
    except (InvalidOperation, ValueError):
        number = None  # not what the unit says: keep the text, so nothing is lost
    if number is not None:
        cell.value = number
        cell.number_format = FORMATS[unit]
    else:
        text = ILLEGAL_CHARACTERS_RE.sub("", str(value))
        cell.value = text
        cell.data_type = "s"  # openpyxl would turn a leading "=" into a formula
        if text[0] in "=+-@\t\r":
            cell.quotePrefix = True  # Excel also shows it as plain text if someone edits the cell
        cell.alignment = Alignment(wrap_text=True, vertical="top")
    if bold:
        cell.font = BOLD
    return cell


def sheet_name(wb: Workbook, wanted: str) -> str:
    base = BAD_SHEET_CHARS.sub(" ", wanted).strip()[:28] or "Sheet"
    name, n = base, 1
    while name.lower() in {s.lower() for s in wb.sheetnames}:
        n += 1
        name = f"{base} {n}"
    return name


def widths(ws, cap: int = 60):
    for col in ws.columns:
        size = max((len(str(c.value)) for c in col if c.value is not None), default=8)
        ws.column_dimensions[col[0].column_letter].width = min(max(size + 2, 10), cap)


def proof_sheet(wb: Workbook, t: ProofTable, filters: str):
    ws = wb.create_sheet(sheet_name(wb, t.sheet))
    put(ws, 1, 1, f"Rows from the workbook sheet '{t.sheet}'. Excel row = the row number in that sheet.", bold=True)
    if filters:
        put(ws, 2, 1, filters)
    head = 4
    for i, name in enumerate(t.columns, 1):
        put(ws, head, i, name, bold=True)
    for r, row in enumerate(t.rows, head + 1):
        for i, (v, u) in enumerate(zip(row, t.units), 1):
            cell = put(ws, r, i, v, "count" if i == 1 else u)
            if i == 1 and isinstance(cell.value, Decimal):
                cell.value, cell.number_format = int(cell.value), "0"  # a row number, no commas
    if t.total_column in t.columns:
        r = head + len(t.rows) + 1
        i = t.columns.index(t.total_column) + 1
        put(ws, r, 1, "Total", bold=True)
        put(ws, r, i, t.total, t.units[i - 1], bold=True)
    ws.freeze_panes = ws.cell(head + 1, 1)
    widths(ws)


def proof_file(record: Record) -> bytes:
    """The whole proof file as xlsx bytes."""
    a = record.answer
    wb = Workbook()
    ws = wb.active
    ws.title = "Answer"
    r = 1

    def line(label: str, value: str = "", bold: bool = False):
        nonlocal r
        put(ws, r, 1, label, bold=True)
        put(ws, r, 2, value, bold=bold)
        r += 1

    line("Question", a.question or record.question)
    if a.title:
        line("Title", a.title)
    if a.lead:
        line("Main point", a.lead)
    for x in a.actions:
        line("To do", x)
    for x in a.assumptions:
        line("Assumption", x)
    if a.message:
        line("Message", a.message)
    for n, p in enumerate(a.parts, 1):
        r += 1
        line(f"Part {n}", p.headline, bold=True)
        line("Tool", p.tool)
        line("Check", f"{p.check.status}: {p.check.text}")
        line("Source", p.source)
        if p.sql:
            line("SQL", p.sql)
    if a.combined:
        r += 1
        for x in a.combined:
            line("Combined", x)
    ws.column_dimensions["A"].width = 14
    ws.column_dimensions["B"].width = 110

    for res in record.results:
        for t in res.proof:
            proof_sheet(wb, t, res.source)
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()
