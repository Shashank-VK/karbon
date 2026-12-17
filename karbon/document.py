"""PDF and Word files from a saved answer. They only draw finished text, so the numbers equal the chat reply."""
import io
import logging
import re
from pathlib import Path

from docx import Document
from docx.shared import Cm, Pt, RGBColor
from PIL import Image
from fpdf import FPDF

from karbon import fmt, rules
from karbon.contracts import Chart, Figure, Part, Record, WhatIf
from karbon.report import WHAT_IF

logging.getLogger("fontTools").setLevel(logging.WARNING)
FONTS = Path(__file__).parent.parent / "assets"
INK, MUTE, LINE, SOFT, ACCENT, GREY = (31, 30, 29), (101, 95, 87), (229, 226, 217), (246, 243, 236), (193, 95, 60), (188, 181, 168)
NUMBER = ("money", "count", "percent")
X, WIDTH, BOTTOM = 16, 178, 278
COMPANY = "Namma Oota Kitchens"


def _upto() -> str:
    return f"Data up to {fmt.day(rules.DATA_END)}"


def _printable(text: str) -> str:
    """The font has no Indian scripts, so a question typed in one is left out, never shown as empty boxes."""
    return "" if re.search(r"[ऀ-෿]", text) else text


def _sections(record: Record) -> list[tuple[Part, list, bool]]:
    """Each part with the rows to print. A report prints the short table; a single answer prints every row."""
    a = record.answer
    out = []
    for p, r in zip(a.parts, record.results):
        rows = p.rows if a.report and len(r.rows) > rules.MAX_ROWS else r.rows
        charted = bool(a.report and p.charts and p.tool in ("sales", "payables"))  # the graph already shows these numbers
        out.append((p, [] if charted else rows, len(rows) < len(r.rows) and not charted))
    return out


class _Pdf(FPDF):
    def header(self):
        self.set_y(11)
        self.say(f"Karbon  ·  {COMPANY}", 8, True, ACCENT)
        self.set_y(20)

    def footer(self):
        self.set_y(285)
        self.say(f"{_upto()}  ·  Page {self.page_no()}", 7.5, color=MUTE)

    def say(self, text, size=9.5, bold=False, color=INK, x=X, w=WIDTH):
        self.set_font("D", "B" if bold else "", size)
        self.set_text_color(*color)
        self.set_x(x)
        self.multi_cell(w, size * 0.5, text, align="L", new_x="LMARGIN", new_y="NEXT")

    def room(self, height):
        if self.get_y() + height > BOTTOM:
            self.add_page()

    def head(self, title, sub="", need=30):
        self.room(need)
        self.ln(6)
        self.say(title, 12.5, True)
        if sub:
            self.ln(1)
            self.say(sub, 8.5, color=MUTE)
        self.ln(3)

    def fit(self, text, w, size, bold=True):
        """A size at which the text fits on one line."""
        self.set_font("D", "B" if bold else "", size)
        while self.get_string_width(text) > w - 2 and size > 6:
            size -= 0.5
            self.set_font("D", "B" if bold else "", size)
        return size

    def boxes(self, items: list[Figure], signs=()):
        gap = 8 if signs else 4
        y, w = self.get_y(), (WIDTH - gap * (len(items) - 1)) / len(items)
        high = 25 if any(f.hint for f in items) else 20
        sizes = [min(self.fit(t, w - 6, s, b) for t in ts) for ts, s, b in (([f.label for f in items], 8, False),
                 ([f.text for f in items], 12.5, True), ([f.hint for f in items], 7.5, False))]  # one size across the row
        for i, f in enumerate(items):
            x = X + i * (w + gap)
            self.set_fill_color(*SOFT)
            self.rect(x, y, w, high, "F", round_corners=True, corner_radius=2)
            for top, text, size, bold, color in ((3, f.label, sizes[0], False, MUTE), (9.5, f.text, sizes[1], True, INK), (18, f.hint, sizes[2], False, MUTE)):
                self.set_y(y + top)
                self.say(text, size, bold, color, x + 3, w - 4)
            if i < len(signs):
                self.set_font("D", "B", 14)
                self.set_text_color(*INK)
                self.set_xy(x + w, y)
                self.cell(gap, high, signs[i], align="C")
        self.set_y(y + high + 3)

    def what_if(self, w: WhatIf):
        self.head(w.title, WHAT_IF, 45)
        self.boxes(w.steps, ("−", "="))

    def graph(self, c: Chart):
        self.head(c.title, c.subtitle, 75 if c.kind == "columns" else 24 + 9 * len(c.bars))
        if c.kind == "columns":
            high, slot = 40, WIDTH / len(c.bars)
            base = self.get_y() + high + 6
            size = 8 if len(c.bars) <= 8 else 6
            for i, b in enumerate(c.bars):
                x, h = X + slot * i, max(b.share / 100 * high, 0.3)
                self.set_fill_color(*(ACCENT if b.hot else GREY))
                self.rect(x + slot / 2 - 4, base - h, 8, h, "F", round_corners=("TOP_LEFT", "TOP_RIGHT") if h > 3 else False, corner_radius=1.1)
                self.set_text_color(*INK)
                self.set_font("D", "B" if b.hot else "", size)
                self.set_xy(x, base - h - 5.5)
                self.cell(slot, 5, b.text, align="C")
                self.set_xy(x, base + 1)
                self.cell(slot, 5, b.label, align="C")
            self.set_draw_color(*LINE)
            self.line(X, base, X + WIDTH, base)
            self.set_y(base + 8)
            return
        for b in c.bars:
            y, w = self.get_y(), max(b.share / 100 * 82, 0.6)
            size = self.fit(b.label, 57, 9, b.hot)
            self.set_font("D", "B" if b.hot else "", size)
            self.set_text_color(*INK)
            self.set_xy(X, y)
            self.cell(58, 6, b.label)
            self.set_fill_color(*(ACCENT if b.hot else GREY))
            # fpdf2 2.9 draws the two right-hand corners when asked for the left ones
            self.rect(X + 58, y + 0.4, w, 5.2, "F", round_corners=("TOP_LEFT", "BOTTOM_LEFT") if w > 3 else False, corner_radius=1.1)
            self.set_font("D", "B" if b.hot else "", 9)
            self.set_xy(X + 59.5 + w, y)
            self.cell(36, 6, b.text)
            self.set_y(y + 9)

    def grid(self, p: Part, rows, cut: bool):
        if not rows:
            return
        body = [p.columns] + rows + ([p.total] if p.total else [])
        size = 8 if len(p.columns) <= 5 else 7
        self.set_font("D", "B", size)
        want = [min(max(self.get_string_width(str(r[i])) for r in body) + 4, 75) for i in range(len(p.columns))]
        scale = WIDTH / sum(want)
        self.ln(1)
        self.set_x(X)
        self.set_draw_color(*LINE)
        self.set_fill_color(255, 255, 255)  # the table paints its cells with the last colour used
        self.set_text_color(*INK)
        self.set_font("D", "", size)
        with self.table(col_widths=[w * scale for w in want], width=WIDTH, line_height=size * 0.6, padding=(1, 1.2), borders_layout="HORIZONTAL_LINES",
                        text_align=["RIGHT" if u in NUMBER else "LEFT" for u in p.units], align="LEFT") as t:
            for i, r in enumerate(body):
                row = t.row()
                self.set_font("D", "B" if i == 0 or (p.total and i == len(body) - 1) else "", size)
                for c in r:
                    row.cell(str(c))
        if cut:
            self.ln(1)
            self.say(f"Showing {len(rows)} of {p.total_rows}. The Excel file has them all.", 8, color=MUTE)


def pdf(record: Record) -> bytes:
    a = record.answer
    f = _Pdf(format="A4")
    f.set_margins(X, 16)
    f.set_auto_page_break(True, 297 - BOTTOM)
    f.add_font("D", "", FONTS / "DejaVuSans.ttf")
    f.add_font("D", "B", FONTS / "DejaVuSans-Bold.ttf")
    f.add_page()
    f.say(_printable(a.title or a.question) or "Answer", 17, True)
    f.ln(3)
    if a.lead:
        f.say(a.lead, 12)
        f.ln(4)
    if a.figures:
        f.boxes(a.figures)
    if a.actions:
        f.head("What to do, in this order")
        for i, text in enumerate(a.actions, 1):
            f.set_font("D", "", 9.5)
            f.room(5 * (f.get_string_width(text) // (WIDTH - 11) + 1) + 4)
            y = f.get_y()
            f.set_fill_color(*ACCENT)
            f.ellipse(X, y, 6.4, 6.4, "F")
            f.set_font("D", "B", 8.5)
            f.set_text_color(255, 255, 255)
            f.set_xy(X, y)
            f.cell(6.4, 6.4, str(i), align="C")
            f.set_y(y + 0.8)
            f.say(text, 9.5, x=X + 11, w=WIDTH - 11)
            f.ln(3.5)
    for i, (p, rows, cut) in enumerate(_sections(record)):
        drawn = a.report and (p.charts or p.what_if)  # the graph's title is the heading; the sentence goes under it
        told = a.report and i == 0 and a.lead == p.headline
        if not drawn and not told:
            f.head(p.headline)
        if p.figures:
            f.boxes(p.figures)
        if p.what_if:
            f.what_if(p.what_if)
        for c in p.charts:
            f.graph(c)
        if drawn and not told:
            f.ln(1)
            f.say(p.headline, 9)
            f.ln(1)
        f.grid(p, rows, cut)
        if p.actions:
            f.head("What to do")
            for text in p.actions:
                f.say("•  " + text, 9)
                f.ln(1)
        f.ln(2)
        for n in p.notes if not a.report else []:
            if n == WHAT_IF and p.what_if:
                continue
            f.say("Note: " + n, 8, color=MUTE)
            f.ln(0.8)
    for s in a.combined:
        f.say(s, 10, True)
    f.head("Where these numbers come from", need=40)
    for text in _sources(record):
        f.say("•  " + text, 8, color=MUTE)
        f.ln(1)
    return bytes(f.output())


def _sources(record: Record) -> list[str]:
    out = []
    for p in record.answer.parts:
        out += [p.source, f"{'Checked' if p.check.status == 'passed' else 'Check'}: {p.check.text}"]
    out += [f"Assumed: {x}" for x in record.answer.assumptions]
    if record.answer.report:
        out += list(dict.fromkeys(n for p in record.answer.parts for n in p.notes))
    return list(dict.fromkeys(x for x in out if x))


def docx(record: Record) -> bytes:
    a, d = record.answer, Document()
    for side in ("left_margin", "right_margin"):
        setattr(d.sections[0], side, Cm(1.8))
    wide = 17.4  # cm between the margins
    d.styles["Normal"].font.name = "Calibri"
    d.styles["Normal"].font.size = Pt(10.5)

    def small(text):
        run = d.add_paragraph().add_run(text)
        run.font.size, run.font.color.rgb = Pt(8.5), RGBColor(*MUTE)

    def grid(rows, bold=(), right=()):
        t = d.add_table(rows=0, cols=len(rows[0]))
        t.style, t.autofit = "Table Grid", False
        size = [min(max(len(str(r[j])) for r in rows) + 2, 34) for j in range(len(rows[0]))]
        for i, r in enumerate(rows):
            for j, (cell, text) in enumerate(zip(t.add_row().cells, r)):
                run = cell.paragraphs[0].add_run(str(text))
                run.bold, run.font.size = i in bold, Pt(8 if len(r) > 5 else 9.5)
                cell.width = Cm(wide * size[j] / sum(size))
                if j in right:
                    cell.paragraphs[0].alignment = 2
        d.add_paragraph()

    def boxes(items):
        grid([[f"{x.label}: {x.text}" + (f" ({x.hint})" if x.hint else "")] for x in items])

    small(f"Karbon · {COMPANY} · {_upto()}")
    d.add_heading(a.title or a.question or "Answer", 1)
    if a.lead:
        d.add_paragraph().add_run(a.lead).bold = True
    if a.figures:
        boxes(a.figures)
    if a.actions:
        d.add_heading("What to do, in this order", 2)
        for x in a.actions:
            d.add_paragraph(x, style="List Number")
    for i, (p, rows, cut) in enumerate(_sections(record)):
        drawn, told = a.report and (p.charts or p.what_if), a.report and i == 0 and a.lead == p.headline
        if not drawn and not told:
            d.add_heading(p.headline, 2)
        if p.figures:
            boxes(p.figures)
        if p.what_if:
            d.add_heading(p.what_if.title, 3)
            small(WHAT_IF)
            boxes(p.what_if.steps)
        for c in p.charts:
            d.add_heading(c.title, 3)
            small(c.subtitle)
            t = d.add_table(rows=0, cols=3)
            for b in c.bars:
                cells = t.add_row().cells
                cells[0].paragraphs[0].add_run(b.label).bold = b.hot
                dot = io.BytesIO()
                Image.new("RGB", (4, 4), ACCENT if b.hot else GREY).save(dot, "PNG")  # one dot, stretched to the bar's length
                cells[1].paragraphs[0].add_run().add_picture(dot, Cm(max(b.share / 100 * 7.4, 0.08)), Cm(0.42))
                for cell, w in zip(cells, (5.4, 8.2, 3.8)):
                    cell.width = Cm(w)
                cells[2].paragraphs[0].add_run(b.text).bold = b.hot
            d.add_paragraph()
        if drawn and not told:
            d.add_paragraph(p.headline)
        if rows:
            grid([p.columns] + rows + ([p.total] if p.total else []), (0, len(rows) + 1), [j for j, u in enumerate(p.units) if u in NUMBER])
            if cut:
                small(f"Showing {len(rows)} of {p.total_rows}. The Excel file has them all.")
        for x in p.actions:
            d.add_paragraph(x, style="List Bullet")
        for x in p.notes if not a.report else []:
            small("Note: " + x)
    for s in a.combined:
        d.add_paragraph().add_run(s).bold = True
    d.add_heading("Where these numbers come from", 2)
    for x in _sources(record):
        small("• " + x)
    out = io.BytesIO()
    d.save(out)
    return out.getvalue()
