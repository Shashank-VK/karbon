"""Swiggy and Zomato payouts: the full path from order value to money received."""
import calendar
from datetime import date
from decimal import Decimal

from karbon import fmt, rules
from karbon.contracts import Call, Check, ProofTable, Result, Value

SHEET = "Aggregator payouts"
BANK = "Bank statement"
STEPS = [("commission", "Commission"), ("gst_on_commission", "GST on commission"), ("penalties", "Penalties"),
         ("ads", "Ads"), ("tds", "TDS")]
PROOF_COLS = ["source_row", "settlement_id", "platform", "outlet", "period_from", "period_to", "payout_date", "order_value",
              "commission", "gst_on_commission", "penalties", "ads", "tds", "expected", "received", "shortfall", "status",
              "utr", "pos_net_sales"]
PROOF_UNITS = ["count", "text", "text", "text", "date", "date", "date"] + ["money"] * 9 + ["text", "text", "money"]
ZERO = Decimal("0")


def plain(x) -> str | None:
    """Proof cell: plain text, ISO dates, money like 1200.00."""
    if x is None:
        return None
    return x.isoformat() if isinstance(x, date) else str(x)


def platforms(call: Call) -> list[str]:
    return [c for c in rules.PLATFORMS if not call.channels or c in call.channels]


def who(plats: list[str]) -> str:
    return " and ".join(plats)


def when(call: Call) -> str:
    """Filter words for the payout date."""
    parts = ["in " + " and ".join(rules.MONTHS[m] for m in call.months)] if call.months else []
    if call.date_from and call.date_to:
        parts.append("from " + fmt.period(call.date_from, call.date_to))
    elif call.date_from:
        parts.append("since " + fmt.day(call.date_from))
    elif call.date_to:
        parts.append("up to " + fmt.day(call.date_to))
    return ", ".join(parts) or "so far"


def one_month(call: Call) -> str:
    """The month, when the filter is exactly one calendar month."""
    if len(call.months) == 1 and not call.date_from and not call.date_to:
        return call.months[0]
    if not call.months and call.date_from and call.date_to:
        a, b = date.fromisoformat(call.date_from), date.fromisoformat(call.date_to)
        if a.day == 1 and (a.year, a.month) == (b.year, b.month) and b.day == calendar.monthrange(b.year, b.month)[1]:
            m = f"{a:%Y-%m}"
            return m if m in rules.MONTHS else ""
    return ""


def select(q, call: Call, plats: list[str]) -> list[dict]:
    sql = f"select * from payouts where platform in ({','.join('?' * len(plats))})"
    params: list = list(plats)
    if call.months:
        sql += f" and payout_month in ({','.join('?' * len(call.months))})"
        params += call.months
    if call.date_from:
        sql += " and payout_date >= ?::date"
        params.append(call.date_from)
    if call.date_to:
        sql += " and payout_date <= ?::date"
        params.append(call.date_to)
    if call.outlets:
        sql += f" and outlet in ({','.join('?' * len(call.outlets))})"
        params += call.outlets
    return q(sql + " order by source_row", params)


def bank_match(q, rows: list[dict]) -> tuple[bool, list[dict]]:
    """Each received payout must match exactly one bank credit by UTR, amount and date, one to one."""
    bank = q("select source_row, date, narration, money_in from bank where money_in > 0 order by source_row")
    used, matched = set(), []
    for p in rows:
        if p["received"] is None:
            continue
        hits = [b for b in bank if p["utr"] and p["utr"] in b["narration"]
                and b["money_in"] == p["received"] and b["date"] == p["payout_date"]]
        if len(hits) != 1 or hits[0]["source_row"] in used:
            return False, []
        used.add(hits[0]["source_row"])
        matched.append(hits[0])
    return sum((b["money_in"] for b in matched), ZERO) == sum((p["received"] or ZERO for p in rows), ZERO), matched


def failed(tool: str, headline: str, source: str, text: str) -> Result:
    return Result(tool=tool, status="check_failed", headline=headline, check=Check(status="failed", text=text),
                  source=source)


def sums(rows: list[dict]) -> dict[str, Decimal]:
    s = {k: sum((r[k] or ZERO for r in rows), ZERO) for k in
         ["order_value", "expected", "received", "shortfall", "pos_net_sales"] + [k for k, _ in STEPS]}
    s["deductions"] = s["order_value"] - s["expected"]
    s["pending"] = sum((r["expected"] for r in rows if r["shortfall"] is None), ZERO)
    return s


def run(q, call: Call) -> Result:
    plats = platforms(call)
    words = f"{who(plats) or ', '.join(call.channels)} payouts by payout date, {when(call)}" + (
        f", outlets {', '.join(call.outlets)}" if call.outlets else "")
    rows = select(q, call, plats) if plats else []
    if not rows:
        return Result(tool="payouts", status="no_rows", headline=f"No records match: {words}.",
                      check=Check(status="none", text="Nothing to check."), source=f"{SHEET}, {words}, 0 rows.")
    source = f"{SHEET}, Amount received, {words}, {fmt.plural(len(rows), 'row')}."
    name = who(sorted({r['platform'] for r in rows}, key=rules.PLATFORMS.index))
    ok, credits = bank_match(q, rows)
    if not ok:
        return failed("payouts", f"The payouts sheet and the bank statement disagree for {name} payouts {when(call)}, "
                      "so no amount is shown.", source, "Received does not match the bank credits by UTR, amount and date.")
    s = sums(rows)
    covered = fmt.period(min(r["period_from"] for r in rows), max(r["period_to"] for r in rows))
    pos_ok = all(r["order_value"] == r["pos_net_sales"] for r in rows)
    pending = [r for r in rows if r["shortfall"] is None]
    gaps = sorted([r for r in rows if r["shortfall"]], key=lambda r: -r["shortfall"])

    notes = []
    if pos_ok:
        notes.append(f"Order value matches POS net sales for the same outlets, platform and dates ({covered}).")
    else:
        off = [r for r in rows if r["order_value"] != r["pos_net_sales"]]
        notes.append(f"Order value differs from POS net sales on {fmt.plural(len(off), 'payout')}: "
                     f"order value {fmt.money(s['order_value'])}, POS {fmt.money(s['pos_net_sales'])}.")
    month = one_month(call)
    values = {k: Value(value=s[k], unit="money", table="payouts")
              for k in ["order_value", "deductions", "expected", "received", "shortfall", "pending"]}
    if month:
        sales = q(f"select sum(net_sales) as s from sales where month = ? and channel in ({','.join('?' * len(plats))})"
                  + (f" and outlet in ({','.join('?' * len(call.outlets))})" if call.outlets else ""),
                  [month, *plats, *call.outlets])[0]["s"] or ZERO
        notes.append(f"{rules.MONTHS[month]}'s own {name} sales were {fmt.money(sales)}, by sale date. "
                     "Payouts run weekly and are counted by payout date, so the dates differ.")

    actions = []
    for r in gaps[:5]:
        if r["status"] == "Not received":
            actions.append(f"Ask {r['platform']} for {r['outlet']} {fmt.money(r['shortfall'])}, due "
                           f"{fmt.day(r['payout_date'])}, which was not received (Excel row {r['source_row']}).")
        else:
            actions.append(f"Raise the {fmt.money(r['shortfall'])} short payment from {r['platform']} for {r['outlet']}, "
                           f"paid {fmt.day(r['payout_date'])} (Excel row {r['source_row']}).")
    if len(gaps) > 5:
        actions.append(f"{fmt.plural(len(gaps) - 5, 'more payout')} not received or short, "
                       f"{fmt.money(sum((r['shortfall'] for r in gaps[5:]), ZERO))} in total.")

    where = f" for {' and '.join(call.outlets)}" if call.outlets and len(call.outlets) < 3 else ""
    headline = f"{name} paid {fmt.big(s['received'])}{where} {when(call)}. " + (
        f"That is {fmt.money(s['shortfall'])} less than it should have, on {fmt.plural(len(gaps), 'payout')}."
        if s["shortfall"] else "Nothing is short.")
    if pending:
        headline += f" Another {fmt.money(s['pending'])} on {fmt.plural(len(pending), 'payout')} is pending, not due yet."

    if call.group_by in ("outlet", "channel", "month"):
        key = {"outlet": "outlet", "channel": "platform", "month": "payout_month"}[call.group_by]
        groups: dict[str, list] = {}
        for r in rows:
            groups.setdefault(r[key], []).append(r)
        gs = {g: sums(v) for g, v in groups.items()}
        order = sorted(gs, key=lambda g: (-gs[g]["shortfall"], g))
        label = {"outlet": "Outlet", "channel": "Platform", "month": "Month"}[call.group_by]
        shown = (lambda g: f"{date.fromisoformat(g + '-01'):%B %Y}") if call.group_by == "month" else (lambda g: g)
        keys = ["order_value", "deductions", "expected", "received", "shortfall"] + (["pending"] if pending else [])
        columns = [label, "Sales covered", "Deductions", "Expected", "Received", "Short"] + (["Pending"] if pending else [])
        table = [[shown(g)] + [fmt.money(-gs[g][k] if k == "deductions" else gs[g][k]) for k in keys] for g in order]
        total = ["Total"] + [fmt.money(-s[k] if k == "deductions" else s[k]) for k in keys]
        for g in order:
            for k in keys:
                values[f"{k}:{g}"] = Value(value=gs[g][k], unit="money", table="payouts")
        short = [g for g in order if gs[g]["shortfall"]]
        none = len(order) - len(short)
        word = {"outlet": "outlet", "channel": "platform", "month": "month"}[call.group_by]
        if call.group_by != "outlet" and len(gs) > 1:
            by_money = sorted(gs) if call.group_by == "month" else sorted(gs, key=lambda g: -gs[g]["received"])
            headline = (f"Received{where}: " + ", ".join(f"{shown(g)} {fmt.big(gs[g]['received'])}" for g in by_money if gs[g]['received']) + ". "
                        + (f"Short: {fmt.money(s['shortfall'])} in total." if s["shortfall"] else "Nothing is short."))
            if pending:
                headline += f" {fmt.money(s['pending'])} is not due yet."
        elif short:
            headline = (f"Biggest gap: {shown(short[0])}, {fmt.big(gs[short[0]]['shortfall'])} short "
                        f"({name}, payout date {when(call)}).")
            if len(short) > 1:
                headline += f" Then {shown(short[1])}, {fmt.money(gs[short[1]]['shortfall'])}."
            headline += f" {fmt.plural(none, word)} {'has' if none == 1 else 'have'} no gap."
        else:
            headline = f"No {word} has a gap. {name} paid {fmt.big(s['received'])} {when(call)}."
        entities = [shown(g) for g in short[:5]] or [shown(g) for g in order[:5]]
    else:
        columns = ["Step", "Amount"]
        table = [[f"Order value, sales of {covered}", fmt.money(s["order_value"])]]
        table += [[lbl, fmt.money(-s[k])] for k, lbl in STEPS if s[k]]
        table += [["Expected", fmt.money(s["expected"])], ["Received", fmt.money(s["received"])]]
        if pending:
            table.append(["Pending, not due yet", fmt.money(s["pending"])])
        total = ["Short by", fmt.money(s["shortfall"])]
        entities = list(dict.fromkeys(r["outlet"] for r in gaps))[:5]

    units = ["text"] + ["money"] * (len(columns) - 1)
    check_text = (f"Received equals {fmt.plural(len(credits), f'{name} credit')} in the bank statement, "
                  "matched one to one by UTR, amount and date.")
    proof = [ProofTable(sheet=SHEET, columns=["Excel row"] + PROOF_COLS[1:], units=PROOF_UNITS,
                        rows=[[plain(r[c]) for c in PROOF_COLS] for r in rows], total_column="received",
                        total=str(s["received"]))]
    if credits:
        proof.append(ProofTable(sheet=BANK, columns=["Excel row", "date", "narration", "money_in"],
                                units=["count", "date", "text", "money"],
                                rows=[[plain(b[c]) for c in ("source_row", "date", "narration", "money_in")] for b in credits],
                                total_column="money_in", total=str(sum((b["money_in"] for b in credits), ZERO))))
    return Result(tool="payouts", status="ok", headline=headline, columns=columns, units=units, rows=table,
                  total=total, total_rows=len(table), actions=actions, notes=notes,
                  check=Check(status="passed" if credits else "none",
                              text=check_text if credits else "Nothing received yet, so there is no bank credit to check."),
                  source=source, values=values, entities=entities, proof=proof)
