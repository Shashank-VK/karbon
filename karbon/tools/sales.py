"""The sales tool, and the small helpers the cash and sales_to_bank tools share."""
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from karbon import fmt, rules
from karbon.contracts import Call, Check, ProofTable, Result, Value

SHEET = "Daily sales"
ZERO = Decimal(0)


# ---- shared helpers (also used by cash.py and sales_to_bank.py) ----
def no_rows(tool: str, what: str, source: str) -> Result:
    return Result(tool=tool, status="no_rows", headline=f"No records match {what}.",
                  check=Check(status="none", text="Nothing to check."), source=source)


def failed(tool: str, text: str, source: str) -> Result:
    """The two sources disagree: no number, table, proof or value is sent. Keep digits out of the text."""
    return Result(tool=tool, status="check_failed", headline="The sources disagree, so no number is shown. " + text,
                  check=Check(status="failed", text=text), source=source)


def val(x, unit: str, table: str) -> Value:
    return Value(value=Decimal(x), unit=unit, table=table)


def r2(x: Decimal) -> Decimal:
    return x.quantize(fmt.CENT, ROUND_HALF_UP)


def plain(x) -> str | None:
    """A source cell as plain proof text: 1200.00, 2026-10-07."""
    return None if x is None else x.isoformat() if isinstance(x, date) else str(x)


def proof_rows(rows: list[dict], keys: list[str]) -> list[list[str | None]]:
    return [[plain(r[k]) for k in keys] for r in rows]


def names(items: list[str]) -> str:
    return " and ".join(items) if len(items) < 3 else ", ".join(items[:-1]) + " and " + items[-1]


# ---- the sales tool ----
CHECKED = "Cash, UPI, card and credit payments add up to net sales plus GST on the same {n} rows."


def _change_by(call: Call, rows: list[dict], group: str, src: str) -> Result:
    """The change between the first and last chosen month for each outlet or channel, biggest fall first."""
    a, b = min(r["month"] for r in rows), max(r["month"] for r in rows)
    by: dict[str, dict[str, Decimal]] = {}
    for r in rows:
        g = by.setdefault(r[group], {a: ZERO, b: ZERO})
        if r["month"] in (a, b):
            g[r["month"]] += r["net_sales"]
    change = {k: g[b] - g[a] for k, g in by.items()}
    pct = {k: r2(change[k] / by[k][a] * 100) if by[k][a] else None for k in by}
    order = sorted(by, key=lambda k: (change[k], k))
    A, B, down, up = rules.MONTHS[a], rules.MONTHS[b], order[0], order[-1]

    def said(k):
        share = f" ({fmt.percent(pct[k])})" if pct[k] is not None else ""
        return f"{k}, {fmt.money(change[k])}{share}"
    if a == b:
        line = f"Only {A} is in the chosen dates, so there is no change to show."
    elif change[down] < 0 < change[up]:
        line = f"From {A} to {B}, the biggest fall was {said(down)}. The biggest rise was {said(up)}."
    elif change[down] < 0:
        line = f"From {A} to {B}, the biggest fall was {said(down)}. None grew."
    else:
        line = f"From {A} to {B}, the biggest rise was {said(up)}. None fell."
    ta, tb = sum((g[a] for g in by.values()), ZERO), sum((g[b] for g in by.values()), ZERO)
    units = ["text", "money", "money", "money", "percent"]
    cells = lambda row: [fmt.cell(x, u) for x, u in zip(row, units)]
    net = sum((r["net_sales"] for r in rows), ZERO)
    values = {"net_sales": val(net, "money", "sales")}
    for k in order:
        values[f"change:{k}"] = val(change[k], "money", "sales")
        if pct[k] is not None:
            values[f"growth_percent:{k}"] = val(pct[k], "percent", "sales")
    return Result(
        tool="sales", status="ok", headline=line, columns=[group.capitalize(), A, B, "Change", "Change %"], units=units,
        rows=[cells([k, by[k][a], by[k][b], change[k], pct[k]]) for k in order],
        total=cells(["Total", ta, tb, tb - ta, r2((tb - ta) / ta * 100) if ta else None]), total_rows=len(order),
        check=Check(status="passed", text=CHECKED.format(n=fmt.count(len(rows)))), source=src, values=values,
        entities=order[:5], proof=[_proof(rows, net)])


def _proof(rows: list[dict], net: Decimal) -> ProofTable:
    return ProofTable(
        sheet=SHEET, columns=["Excel row", "Date", "Outlet", "Channel", "Orders", "Gross sales", "Discounts", "Loyalty", "Net sales"],
        units=["text", "date", "text", "text", "count", "money", "money", "money", "money"],
        rows=proof_rows(rows, ["source_row", "date", "outlet", "channel", "orders", "gross_sales", "discounts", "loyalty", "net_sales"]),
        total_column="Net sales", total=str(net))


def _when(call: Call, lo, hi) -> str:
    """The dates asked for, in words, with the preposition."""
    if call.months:
        return "in " + names([rules.MONTHS.get(m, m) for m in call.months])
    a, b = call.date_from, call.date_to
    if a and a == b:
        return "on " + fmt.day(a)
    if a and b:
        return "from " + fmt.period(a, b)
    if a:
        return "from " + fmt.day(a)
    if b:
        return "up to " + fmt.day(b)
    return "from " + fmt.period(lo, hi)


def _who(call: Call, skip: str = "") -> str:
    out = []
    if call.channels and skip != "channel":
        out.append("on " + names(call.channels))
    if call.outlets and skip != "outlet":
        out.append("for " + names(call.outlets))
    return " ".join(out)


def _group_key(r: dict, group: str) -> str:
    if group == "weekpart":
        return "Weekends" if r["day_name"] in ("Sat", "Sun") else "Weekdays"
    return str(r["date" if group == "day" else group]) if group else "All"


def _label(key: str, group: str) -> str:
    if group == "month":
        return rules.MONTHS.get(key, key)
    if group == "day":
        return fmt.day(key)
    return "All selected rows" if not group else key


def run(q, call: Call) -> Result:
    """Net sales for the chosen months or dates, outlets and channels, as a total, a daily average or growth."""
    measure = call.measure or "total"
    group = call.group_by or ("month" if measure == "growth" else "")
    notes = []
    if measure == "growth" and group in ("outlet", "channel"):
        if not call.months and not call.date_from:
            call = call.model_copy(update={"months": list(rules.MONTHS)[-2:]})
    elif measure == "growth" and group != "month":
        group = "month"
        notes.append("Growth is shown month by month.")
    months = list(call.months)
    keys = list(rules.MONTHS)
    if measure == "growth" and len(months) == 1 and months[0] in keys and keys.index(months[0]) > 0:
        months.insert(0, keys[keys.index(months[0]) - 1])  # the month before, so there is something to compare
        notes.append(f"{rules.MONTHS[months[0]]} is included only for the comparison.")
    if measure == "growth" and (call.date_from or call.date_to):
        notes.append("Months may be only partly covered because dates were chosen.")

    cond, args = [], []
    for col, items in (("month", months), ("outlet", call.outlets), ("channel", call.channels)):
        if items:
            cond.append(f"{col} in ({','.join('?' * len(items))})")
            args += items
    if call.date_from:
        cond.append("date >= ?")
        args.append(call.date_from)
    if call.date_to:
        cond.append("date <= ?")
        args.append(call.date_to)
    rows = q("select source_row, date, month, day_name, outlet, channel, orders, gross_sales, discounts, loyalty, net_sales, "
             "gst, cash + upi + card + on_credit as payments from sales" + (" where " + " and ".join(cond) if cond else "") + " order by source_row", args)

    scope_words = _who(call) or "all outlets and channels"
    if not rows:
        what = f"these filters ({_when(call, rules.DATA_START, rules.DATA_END)}, {scope_words})"
        return no_rows("sales", what, f"{SHEET}, Net sales, {_when(call, rules.DATA_START, rules.DATA_END)}, {scope_words}, 0 rows")
    n = len(rows)
    src = f"{SHEET}, Net sales, {_when(call, rows[0]['date'], rows[-1]['date'])}, {scope_words}, {fmt.plural(n, 'row')}"

    if any(r["gross_sales"] - r["discounts"] - r["loyalty"] != r["net_sales"] for r in rows):
        return failed("sales", "Gross sales less discounts and loyalty points does not equal net sales.", SHEET)
    # Second check: the payment columns, added up separately, must equal net sales plus GST.
    if sum((r["payments"] for r in rows), ZERO) != sum((r["net_sales"] + r["gst"] for r in rows), ZERO):
        return failed("sales", "The payments recorded do not equal net sales plus GST.", SHEET)
    if measure == "growth" and call.group_by in ("outlet", "channel"):
        return _change_by(call, rows, call.group_by, src)

    groups: dict[str, dict] = {}
    for r in rows:
        g = groups.setdefault(_group_key(r, group), {"net": ZERO, "orders": 0, "dates": set()})
        g["net"] += r["net_sales"]
        g["orders"] += r["orders"]
        g["dates"].add(r["date"])
    avg_mode = measure == "daily_average"
    for g in groups.values():
        g["days"] = len(g["dates"])
        g["avg"] = r2(g["net"] / g["days"])
        g["val"] = g["avg"] if avg_mode else g["net"]
    order = sorted(groups) if group in ("", "month", "day") else sorted(groups, key=lambda k: (-groups[k]["val"], k))
    net = sum((g["net"] for g in groups.values()), ZERO)
    orders = sum(g["orders"] for g in groups.values())
    days = len({r["date"] for r in rows})
    avg = r2(net / days)

    # table
    head = {"outlet": "Outlet", "channel": "Channel", "month": "Month", "day": "Date", "weekpart": "Part of the week", "": "Sales"}[group]
    cols, units = [head, "Orders", "Net sales"], ["text", "count", "money"]
    if avg_mode:
        cols += ["Days", "Average per day"]
        units += ["count", "money"]
    if measure == "growth":
        cols += ["Change", "Change %"]
        units += ["money", "percent"]
    table, total = [], ["Total", orders, net]
    prev, pct = None, {}
    for k in order:
        g = groups[k]
        line = [_label(k, group), g["orders"], g["net"]]
        if avg_mode:
            line += [g["days"], g["avg"]]
        if measure == "growth":
            change = None if prev is None else g["net"] - prev
            pct[k] = r2(change / prev * 100) if prev else None
            line += [change, pct[k]]
            prev = g["net"]
        table.append([fmt.cell(x, u) for x, u in zip(line, units)])
    if avg_mode:
        total += [days, avg]
    if measure == "growth":
        total += [None, None]
    total = [fmt.cell(x, u) for x, u in zip(total, units)]

    # headline
    per = " a day" if avg_mode else ""
    top = order[0]
    scope = " ".join(x for x in (_who(call, group), _when(call, rows[0]["date"], rows[-1]["date"])) if x)
    difference = None
    if measure == "growth":
        if len(order) == 1:
            line = f"Net sales were {fmt.big(net)} {scope}. There is no earlier month to compare with."
        else:
            a, b = order[-2], order[-1]
            p = pct[b]
            if p is None:
                line = f"Growth cannot be worked out because {_label(a, group)} has no sales."
            else:
                word = "grew" if groups[b]["net"] > groups[a]["net"] else "fell" if groups[b]["net"] < groups[a]["net"] else "did not change"
                size = f" {fmt.percent(abs(p))}" if word != "did not change" else ""
                line = (f"Sales {word}{size} from {_label(a, group)} to {_label(b, group)}: "
                        f"{fmt.big(groups[a]['net'])} to {fmt.big(groups[b]['net'])}.")
    elif group == "weekpart" and len(order) == 2 and not avg_mode:
        days_of = lambda k: fmt.plural(groups[k]["days"], "day")
        line = (f"Weekends brought {fmt.big(groups['Weekends']['net'])} over {days_of('Weekends')} and weekdays "
                f"{fmt.big(groups['Weekdays']['net'])} over {days_of('Weekdays')} {scope}.")
    elif group == "weekpart" and len(order) == 2:
        line = (f"{top} had higher sales {scope}: {fmt.big(groups[top]['val'])}{per} "
                f"against {fmt.big(groups[order[1]]['val'])}{per} for {order[1].lower()}.")
    elif group in ("outlet", "channel", "month") and len(order) == 2:
        top, low = sorted(order, key=lambda k: -groups[k]["val"])
        difference = groups[top]["val"] - groups[low]["val"]
        if group == "month":
            scope = _who(call) or "in net sales"
        line = (f"{_label(top, group)} was ahead of {_label(low, group)} by {fmt.big(difference)}{per} {scope}: "
                f"{fmt.big(groups[top]['val'])} against {fmt.big(groups[low]['val'])}.")
    elif group in ("day", "month") and len(order) > 2:
        top, low = max(order, key=lambda k: groups[k]["val"]), min(order, key=lambda k: groups[k]["val"])
        line = (f"Highest {group}: {_label(top, group)}, {fmt.big(groups[top]['val'])}{per}. Lowest: {_label(low, group)}, "
                f"{fmt.big(groups[low]['val'])}{per}. Total net sales {scope}: {fmt.big(net)}.")
    elif group in ("outlet", "channel") and len(order) > 2:
        low = order[-1]  # the question may be about the lowest, so the sentence always names both ends
        line = (f"{top} {'did best' if group == 'outlet' else 'was the biggest channel'} {scope}: {fmt.big(groups[top]['val'])}{per} in net sales. "
                f"Lowest: {low}, {fmt.big(groups[low]['val'])}{per}.")
    elif avg_mode:
        line = f"Net sales averaged {fmt.big(avg)} a day over {fmt.plural(days, 'day')} {scope}."
    else:
        line = f"Net sales {scope}: {fmt.big(net)}."

    # values
    values = {"net_sales": val(net, "money", "sales"), "days": val(days, "count", "sales")}
    if avg_mode:
        values["daily_average"] = val(avg, "money", "sales")
    if measure == "growth" and len(order) > 1 and pct[order[-1]] is not None:
        values["growth_percent"] = val(pct[order[-1]], "percent", "sales")
    if difference is not None:
        values["difference"] = val(difference, "money", "sales")
    if group:
        for k in order:
            values[f"net_sales:{k}"] = val(groups[k]["net"], "money", "sales")
            if avg_mode:
                values[f"daily_average:{k}"] = val(groups[k]["avg"], "money", "sales")
            if pct.get(k) is not None:
                values[f"growth_percent:{k}"] = val(pct[k], "percent", "sales")

    return Result(
        tool="sales", status="ok", headline=line, columns=cols, units=units, rows=table, total=total, total_rows=len(table), notes=notes,
        check=Check(status="passed", text=CHECKED.format(n=fmt.count(n))),
        source=src, values=values,
        entities=(order if group in ("outlet", "channel") else call.outlets + call.channels)[:5], proof=[_proof(rows, net)])
