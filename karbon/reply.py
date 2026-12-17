"""Turns an Answer into Telegram HTML messages (architecture 7.1). Escapes everything that is not our own text."""
from html import escape

from karbon import rules
from karbon.contracts import Answer, Part

LIMIT = 4096
SLICE = 800  # raw characters per piece, so even all "&" (5x longer) fits in one message
PRE_WIDTH = 40

# A block is (kind, lines). kind is "b", "pre" or "plain". A line is (our_html_prefix, raw_text).
Block = tuple[str, list[tuple[str, str]]]


def _render(kind: str, lines: list[tuple[str, str]]) -> str:
    body = "\n".join(p + escape(t, quote=False) for p, t in lines)
    return {"b": f"<b>{body}</b>", "pre": f"<pre>{body}</pre>"}.get(kind, body)


def _pieces(kind: str, lines: list[tuple[str, str]]) -> list[str]:
    """Render a block as strings of at most LIMIT characters, each with its tags closed."""
    cut = []
    for p, t in lines:
        cut += [(p if i == 0 else "", t[i:i + SLICE]) for i in range(0, max(len(t), 1), SLICE)]
    out, cur = [], []
    for ln in cut:
        if cur and len(_render(kind, cur + [ln])) > LIMIT:
            out.append(_render(kind, cur))
            cur = []
        cur.append(ln)
    return out + [_render(kind, cur)]


def _row_line(columns: list[str], cells: list[str], units: list[str]) -> str:
    """One row: 'first: last' so the key figure is read first, then the other columns in brackets."""
    if len(cells) < 2:
        return "• " + (cells[0] if cells else "")
    mid = [f"{h.lower()} {c}" for h, c in zip(columns[1:-1], cells[1:-1]) if c not in ("", "–")]
    if units and units[-1] == "text":  # the last column is a sentence, so it goes last
        return "• " + ", ".join([cells[0]] + mid) + ": " + cells[-1]
    return f"• {cells[0]}: {cells[-1]}" + (f" ({', '.join(mid)})" if mid else "")


def _table(part: Part, show_all: bool) -> list[Block]:
    if not part.columns or not part.rows:
        return []
    shown = part.rows if show_all else part.rows[:rules.MAX_ROWS]
    more = max(part.total_rows, len(part.rows)) - len(shown)
    table = [part.columns] + shown + ([part.total] if part.total else [])
    widths = [max(len(r[i]) for r in table if i < len(r)) for i in range(len(part.columns))]
    if sum(widths) + 2 * (len(widths) - 1) <= PRE_WIDTH:
        def fmt(r):
            return "  ".join(c.ljust(w) if u == "text" else c.rjust(w)
                             for c, w, u in zip(r, widths, part.units or ["text"] * len(widths))).rstrip()
        lines = [("", fmt(part.columns))] + [("", fmt(r)) for r in shown]
        if more > 0:
            lines.append(("", f"and {more:,} more"))
        if part.total:
            lines.append(("", fmt(part.total)))
        return [("pre", lines)]
    lines = [("", _row_line(part.columns, r, part.units)) for r in shown]
    if more > 0:
        lines.append(("", f"and {more:,} more rows"))
    if part.total:
        lines.append(("", _row_line(part.columns, part.total, part.units)))
    return [("plain", lines)]


def _part(part: Part, show_all: bool, notes: list[str], words: dict[str, str]) -> list[Block]:
    w = lambda key: words.get(key, key)
    blocks: list[Block] = [("b", [("", part.headline)])]
    blocks += _table(part, show_all)
    if part.actions:
        blocks.append(("plain", [(f"<i>{w('What to do')}:</i>", "")] + [("• ", a) for a in part.actions]))
    notes = notes + part.notes
    if notes:
        blocks.append(("plain", [(f"<i>{w('Note')}:</i> ", n) for n in notes]))
    word = "Checked" if part.check.status == "passed" else "Check"
    blocks.append(("plain", [(f"<i>{w(word)}:</i> ", part.check.text or "none")]))
    blocks.append(("plain", [(f"<i>{w('Source')}:</i> ", part.source or "not available")]))
    return blocks


def _report(answer: Answer) -> list[Block]:
    """A report in chat is only its first page. The rest is in the attached PDF."""
    blocks: list[Block] = [("b", [("", answer.title)]), ("plain", [("", answer.lead)])]
    if answer.figures:
        blocks.append(("plain", [("• ", f"{f.label}: {f.text}" + (f" ({f.hint.lower()})" if f.hint else "")) for f in answer.figures]))
    if answer.actions:
        blocks.append(("plain", [(f"<i>{answer.words.get('What to do, in this order', 'What to do, in this order')}:</i>", "")] + [("", f"{i}. {a}") for i, a in enumerate(answer.actions, 1)]))
    blocks.append(("plain", [(f"<i>{answer.words.get('Data', 'Data')}:</i> ", f"{'up to ' if not answer.words else '→ '}{rules.DATA_END.day} {rules.DATA_END:%b %Y}. "
                              + answer.words.get("attached", "The attached PDF has the graphs, tables and sources."))]))
    return blocks


def messages(answer: Answer) -> list[str]:
    """Telegram HTML, each message at most 4096 characters."""
    blocks: list[Block] = []
    if answer.report and answer.lead:
        blocks = _report(answer)
    elif answer.status == "answer" or answer.parts:
        if len(answer.parts) > 1 and answer.title:
            blocks.append(("b", [("", answer.title)]))
        if answer.message and answer.parts:
            blocks.append(("b", [("", answer.message)]))
        for i, p in enumerate(answer.parts):
            blocks += _part(p, answer.show_all, answer.assumptions if i == 0 else [], answer.words)
        if answer.combined:
            blocks.append(("plain", [("", s) for s in answer.combined]))
        if not answer.parts:
            blocks.append(("plain", [("", answer.message or "I couldn't process that. Please try again.")]))
    else:
        default = "I couldn't process that. Please try again." if answer.status == "error" else ""
        blocks.append(("plain", [("", answer.message or default)]))
    out, cur = [], ""
    for kind, lines in blocks:
        for piece in _pieces(kind, lines):
            if cur and len(cur) + 2 + len(piece) > LIMIT:
                out.append(cur)
                cur = ""
            cur = cur + "\n\n" + piece if cur else piece
    return out + [cur] if cur else out or ["I couldn't process that. Please try again."]
