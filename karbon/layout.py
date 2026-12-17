"""Turns a checked Result into key figures, graphs and a before-and-after. Uses only its exact values; looks nothing up."""
from datetime import date
from decimal import Decimal

from karbon import fmt, rules
from karbon.contracts import Bar, Call, Chart, Figure, Result, WhatIf

ZERO = Decimal(0)
MOST = 8  # bars in one graph
OUT, IN = "Going out", "Coming in"


def _groups(r: Result, name: str) -> list[tuple[str, Decimal]]:
    return [(k.split(":", 1)[1], v.value) for k, v in r.values.items() if k.startswith(name + ":")]


def _name(key: str) -> str:
    """2026-10 is October 2026, 2026-11-29 is Sun 29 Nov. Anything else stays."""
    try:
        if len(key) == 7:
            return f"{date.fromisoformat(key + '-01'):%B %Y}"
        d = date.fromisoformat(key)
        return f"{d:%a} {d.day} {d:%b}"
    except ValueError:
        return key


def _when(c: Call) -> str:
    if c.date_from and c.date_to:
        return fmt.period(c.date_from, c.date_to)
    return " and ".join(rules.MONTHS[m] for m in c.months) or fmt.period(rules.DATA_START, rules.DATA_END)


def _chart(title: str, subtitle: str, rows: list, unit: str = "money", hot: int = 1, kind: str = "bars") -> list[Chart]:
    """rows are (name, exact amount). The first `hot` rows, or the largest column, are coloured."""
    if len(rows) < 2 or any(v < 0 for _, v in rows) or not any(v for _, v in rows):
        return []
    top = max(v for _, v in rows)
    show = {"money": fmt.short, "percent": fmt.percent, "count": fmt.count}[unit]
    return [Chart(title=title, subtitle=subtitle, kind=kind, bars=[
        Bar(label=_name(n), text=show(v), share=round(float(v / top * 100), 1), hot=(v == top if kind == "columns" else i < hot))
        for i, (n, v) in enumerate(rows)])]


def _ranked(rows: list, unit: str = "money") -> list:
    """Largest first. Small ones past the limit are added into one last bar, when adding makes sense."""
    rows = sorted([r for r in rows if r[1]], key=lambda x: -x[1])
    if len(rows) > MOST and unit != "percent":
        rest = rows[MOST - 1:]
        rows = rows[:MOST - 1] + [(f"{len(rest)} smaller ones", sum((v for _, v in rest), ZERO))]
    return rows


def _sales(r: Result, c: Call):
    rows = _groups(r, "net_sales")
    if c.measure in ("growth", "daily_average") or c.group_by not in ("outlet", "channel", "month", "day") or len(rows) < 3:
        return
    what = "Net sales" + (f" for {', '.join(c.outlets)}" if c.outlets else "") + (f" on {', '.join(c.channels)}" if c.channels else "")
    top = max(rows, key=lambda x: x[1])
    if c.group_by in ("month", "day"):
        if len(rows) <= 12:
            r.charts = _chart(f"{_name(top[0])} was the best {c.group_by}, {fmt.short(top[1])}", f"{what}, by {c.group_by}, {_when(c)}", sorted(rows), kind="columns")
    else:
        r.charts = _chart(f"{top[0]} sold the most, {fmt.short(top[1])}", f"{what}, by {c.group_by}, {_when(c)}", _ranked(rows))
    r.figures = [Figure(label=what, text=fmt.short(r.values["net_sales"].value), hint="After discounts, before GST")]


def _payouts(r: Result, c: Call):
    v = {k: r.values[k].value for k in ("expected", "received", "shortfall", "pending")}
    who = " and ".join(c.channels) or "Swiggy and Zomato"
    r.figures = [Figure(label=f"{who} paid you", text=fmt.short(v["received"]), hint="Already received"),
                 Figure(label=f"{who} still owe{'s' if len(c.channels) == 1 else ''} you", text=fmt.short(v["shortfall"]), hint=f"{IN}, late")]
    if v["pending"]:
        r.figures.append(Figure(label="Not due yet", text=fmt.short(v["pending"]), hint=f"{IN}, on time so far"))
    if c.group_by == "outlet":
        rows = _ranked(_groups(r, "shortfall"))
        if rows:
            r.charts = _chart(f"{rows[0][0]} is owed the most, {fmt.short(rows[0][1])}", f"Late money from {who}, by outlet, payouts due {_when(c)}", rows)
    elif c.group_by == "month":
        rows = sorted(x for x in _groups(r, "received") if x[1])
        if rows:
            top = max(rows, key=lambda x: x[1])
            r.charts = _chart(f"{_name(top[0])} brought in the most, {fmt.short(top[1])}", f"Money received from {who}, by payout month", rows, kind="columns")


def _deadlines(r: Result, names: list[tuple[str, str]], total: Decimal) -> list[Chart]:
    rows = [(label, r.values[k].value) for k, label in names if r.values[k].value]
    late = r.values["overdue"].value
    title = f"{fmt.percent(late / total * 100)} of what you owe is already late" if late else "Nothing you owe is late"
    return _chart(title, f"Unpaid vendor bills, by when they are due, on {fmt.day(rules.TODAY)}", rows, hot=sum(1 for n, _ in rows if n in ("Late", "Due today")))


DUE = [("overdue", "Late"), ("due_today", "Due today"), ("this_week", "Due later this week"), ("later", "Due after that")]


def _payables(r: Result, c: Call):
    if "bills" not in r.values or r.values["bills"].value < 2:
        return
    owe = r.values["balance"].value
    r.figures = [Figure(label="You owe vendors", text=fmt.short(owe), hint=f"{OUT}, {fmt.plural(r.values['bills'].value, 'bill')}"),
                 Figure(label="Already late", text=fmt.short(r.values["overdue"].value), hint=OUT)]
    if not c.due_group:
        r.charts = _deadlines(r, DUE, owe)
    cats = _ranked(_groups(r, "category"))
    if len(cats) > 2:
        r.charts += _chart(f"{cats[0][0]} is the biggest part, {fmt.percent(cats[0][1] / owe * 100)}", f"Unpaid vendor bills, by what you bought, on {fmt.day(rules.TODAY)}", cats)


def _receivables(r: Result, c: Call):
    owed, late = r.values["owed"].value, r.values["overdue"].value
    r.figures = [Figure(label="Owed to you", text=fmt.short(owed), hint=IN), Figure(label="Already late", text=fmt.short(late), hint=IN)]
    rows = _ranked(_groups(r, "owed"))
    if len(rows) > 2:
        r.charts = _chart(f"{rows[0][0]} owes you the most, {fmt.short(rows[0][1])}", "Money owed to you, late and not due yet", rows)


def _cash(r: Result, c: Call):
    if c.pay in ("", "none") or not r.values["to_pay"].value:
        return
    r.what_if = _before_after({"overdue": "If you pay all the late bills", "overdue_and_week": "If you pay late bills and this week's bills",
                               "all": "If you pay every unpaid bill"}[c.pay], "In the bank now", r.values["balance_now"].value,
                              "Bills to pay", r.values["to_pay"].value, "Left in the bank", r.values["balance_after"].value)


def _before_after(title, a, x, b, y, c, z) -> WhatIf:
    return WhatIf(title=title, steps=[Figure(label=a, text=fmt.money(x)), Figure(label=b, text=fmt.money(y)), Figure(label=c, text=fmt.money(z))])


def _priority(r: Result, c: Call):
    v = {k: x.value for k, x in r.values.items()}
    if c.budget:
        if v["paid"]:
            r.what_if = _before_after("If you use this money for bills", "Late or due today now", v["due_before"], "Paid towards those",
                                      v["due_before"] - v["due_after"], "Still late or due today", v["due_after"])
        return
    r.figures = [Figure(label="In your bank", text=fmt.short(v["bank"]), hint="Money you have now"),
                 Figure(label="Pay today", text=fmt.short(v["pay_today"]), hint=f"{OUT}, late or due today"),
                 Figure(label="Ask for today", text=fmt.short(v["chase_today"]), hint=f"{IN}, late")]
    if v["pay_today"]:
        r.what_if = _before_after("If you pay everything late or due today", "In the bank now", v["bank"], "Late or due today", v["pay_today"],
                                  "Left in the bank", v["bank"] - v["pay_today"])
    total = v["pay_today"] + v["this_week"] + v["later"]
    if total:
        r.charts = _deadlines(r, DUE, total)


def _sql(r: Result, c: Call):
    """One label column, then numbers: the first money column, or else the first number, makes the graph."""
    if len(r.units) < 2 or r.units[0] not in ("text", "date") or any(u in ("text", "date") for u in r.units[1:]):
        return
    units = {k.split(":", 1)[0]: v.unit for k, v in reversed(r.values.items()) if ":" in k}
    names = list(reversed(units))
    name = next((n for n in names if units[n] == "money"), names[0] if names else "")
    rows = _groups(r, name)
    unit = units.get(name)
    if len(rows) != len(r.rows) or len(rows) < 3 or (unit == "percent" and len(rows) > MOST):
        return
    label = name.replace("_", " ")
    sub = f"{label[0].upper()}{label[1:]}, from {r.source.split('. Filters')[0]}"
    top = max(rows, key=lambda x: x[1])
    show = {"money": fmt.short, "percent": fmt.percent, "count": fmt.count}[unit](top[1])
    if all(_name(k) != k for k, _ in rows):
        if len(rows) <= 12:
            r.charts = _chart(f"{_name(top[0])} is the highest, {show}", sub, sorted(rows), unit, kind="columns")
    else:
        r.charts = _chart(f"{top[0]} is the highest, {show}", sub, _ranked(rows, unit), unit)


_BY_TOOL = {"sales": _sales, "payouts": _payouts, "payables": _payables, "receivables": _receivables, "cash": _cash,
            "priority": _priority, "sql": _sql}


def dress(r: Result, call: Call) -> Result:
    if r.status == "ok" and r.tool in _BY_TOOL:
        _BY_TOOL[r.tool](r, call)
    return r
