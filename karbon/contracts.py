"""Shared formats. Frozen after Wave 0: only the main agent edits this file."""
from __future__ import annotations

from decimal import Decimal
from typing import Callable, Literal

from pydantic import BaseModel, ConfigDict, Field

Tool = Literal["sales", "payouts", "payables", "receivables", "cash", "cash_trail", "sales_to_bank", "priority", "sql"]
Unit = Literal["money", "percent", "count", "text", "date"]
Month = Literal["2026-09", "2026-10", "2026-11"]
Outlet = Literal["Indiranagar", "Koramangala", "HSR Layout", "Whitefield", "Jayanagar", "Electronic City", "JP Nagar", "Malleshwaram"]
Channel = Literal["Dine-in", "Takeaway", "Swiggy", "Zomato", "Catering"]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


# 1. PLAN: what the AI returns. Every field is always present; empty means unused.
class Call(Strict):
    tool: Tool
    months: list[Month] = []
    date_from: str = ""  # YYYY-MM-DD
    date_to: str = ""
    outlets: list[Outlet] = []
    channels: list[Channel] = []
    group_by: Literal["", "outlet", "channel", "month", "day", "weekpart"] = ""
    measure: Literal["", "total", "daily_average", "growth"] = ""
    vendor_text: str = ""
    category: str = ""
    bill_to: str = ""
    due_group: Literal["", "overdue", "due_today", "due_this_week", "later"] = ""
    sort: Literal["", "urgency", "amount"] = ""
    owed_by: Literal["", "catering", "aggregator", "both"] = ""
    overdue_only: bool = False
    pay: Literal["", "none", "overdue", "overdue_and_week", "all"] = ""
    budget: str = ""  # money to pay bills with: digits, or Zomato, Swiggy, both = what they still owe us
    sql: str = ""
    units: list[Unit] = []


class Combine(Strict):
    op: Literal["subtract", "percent", "add"]  # percent = left / right * 100
    left_call: int  # position of the call, 1 to 3
    left_value: str  # a name from Result.values
    right_call: int
    right_value: str
    label: str


class Plan(Strict):
    action: Literal["answer", "clarify", "refuse"]
    question: str
    assumptions: list[str] = []
    calls: list[Call] = []  # 1 to 3 when action is answer, else none
    combine: list[Combine] = []  # 0 to 2
    title: str = ""
    message: str = ""
    show_all: bool = False
    format: Literal["text", "pdf", "docx"] = "text"
    report: Literal["", "daily", "sales", "payouts", "dues", "outlet", "custom"] = ""
    written_in: Literal["en", "kn", "hi", "kn-latin", "hi-latin"] = "en"  # language of the message
    reply_in: Literal["", "en", "kn", "hi", "kn-latin", "hi-latin"] = ""  # only when the user asks for a language
    keep_reply_in: bool = False  # from now on, always
    speak: bool = False  # the user asks for a spoken answer
    report_months: list[Month] = []
    report_outlet: Literal["", "Indiranagar", "Koramangala", "HSR Layout", "Whitefield", "Jayanagar", "Electronic City", "JP Nagar", "Malleshwaram"] = ""


# The fields each tool accepts. A plan that fills any other field is rejected.
ACCEPTS: dict[str, set[str]] = {
    "sales": {"months", "date_from", "date_to", "outlets", "channels", "group_by", "measure"},
    "payouts": {"months", "date_from", "date_to", "outlets", "channels", "group_by"},
    "payables": {"vendor_text", "category", "bill_to", "due_group", "sort"},
    "receivables": {"owed_by", "overdue_only"},
    "cash": {"pay"},
    "cash_trail": {"outlets"},
    "sales_to_bank": {"date_from", "date_to"},
    "priority": {"budget", "months"},
    "sql": {"sql", "units"},
}


# 2. RESULT: what every tool returns
class Check(Strict):
    status: Literal["passed", "failed", "none"]
    text: str


class Value(Strict):
    value: Decimal
    unit: Unit
    table: str  # the database table it came from


class ProofTable(Strict):
    """Exact source rows. Cells are plain text such as 1200.00 or 2026-10-07; units say what they are."""
    sheet: str  # name of the sheet in the workbook
    columns: list[str]  # the first column is always "Excel row"
    units: list[Unit]
    rows: list[list[str | None]]
    total_column: str = ""  # the column that adds up to the answer
    total: str = ""  # its exact sum, plain text


class Figure(Strict):
    label: str
    text: str
    hint: str = ""  # Going out, Coming in


class Bar(Strict):
    label: str
    text: str  # the amount, finished text
    share: float  # 0 to 100, the length of the bar. The page never calculates it
    hot: bool = False  # the bar that matters


class Chart(Strict):
    title: str  # says the finding
    subtitle: str  # says what is measured
    kind: Literal["bars", "columns"]
    bars: list[Bar]


class WhatIf(Strict):
    """Three steps: before, change, after. Never something that happened."""
    title: str
    steps: list[Figure]


class Part(Strict):
    """What the user sees. Every cell is finished text."""
    tool: Tool
    status: Literal["ok", "no_rows", "check_failed"]
    headline: str
    columns: list[str] = []
    units: list[Unit] = []  # one per column, so the page can right-align numbers
    rows: list[list[str]] = []
    total: list[str] = []  # same length as columns, or empty
    total_rows: int = 0  # number of table rows before any cut
    actions: list[str] = []
    notes: list[str] = []
    figures: list[Figure] = []
    charts: list[Chart] = []
    what_if: WhatIf | None = None
    check: Check
    source: str  # sheet, column, filters and number of rows, as one finished line
    sql: str = ""


class Result(Part):
    # Exact numbers. Plain names ("received") can be used by combine.
    # Per-group numbers use "name:group", for example "received:Whitefield".
    values: dict[str, Value] = {}
    entities: list[str] = []  # top names, best first, at most 5
    proof: list[ProofTable] = []


# 3. ANSWER: what the page and Telegram receive
class Answer(Strict):
    id: str
    status: Literal["answer", "clarify", "refuse", "error"]
    question: str = ""
    title: str = ""
    assumptions: list[str] = []
    message: str = ""
    parts: list[Part] = []
    combined: list[str] = []
    show_all: bool = False
    format: Literal["text", "pdf", "docx"] = "text"
    language: str = "en"
    words: dict[str, str] = {}  # our labels in that language, such as Source
    speak: bool = False
    # Only for reports: the first page
    report: str = ""
    lead: str = ""
    figures: list[Figure] = []
    actions: list[str] = []


# What memory keeps for one answered question
class Record(Strict):
    time: str
    question: str
    calls: list[Call]
    entities: list[str]
    answer: Answer
    results: list[Result]


class Recent(Strict):
    question: str
    calls: list[Call]
    entities: list[str]


# Every tool module has: def run(q: Query, call: Call) -> Result
# q(sql, params) runs one read-only query on a new cursor and returns rows as dicts.
Query = Callable[..., list[dict]]
