"""sales_to_bank: where one day's billed sales went, and why the bank does not match that day."""
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal

from karbon import fmt, rules
from karbon.contracts import Call, Check, ProofTable, Result
from karbon.tools.sales import ZERO, failed, no_rows, proof_rows, val

SOURCE = "Daily sales; Bank statement; Cash-UPI variance; Aggregator payouts; Catering invoices"
NOTE = ("UPI arrives the next day in full. Card arrives the next day, less the {fee}% fee. Cash is deposited every 2 to 3 days "
        "after petty cash is taken out. Swiggy and Zomato pay weekly. Catering is paid when the client pays.")


def _by_outlet(rows: list[dict], col: str) -> dict[str, Decimal]:
    out: dict[str, Decimal] = {}
    for r in rows:
        out[r["outlet"]] = out.get(r["outlet"], ZERO) + r[col]
    return out


def _payout_text(rows: list[dict], platform: str) -> str:
    """The weekly payout whose period covers the day, or that it is not in the sheet yet."""
    rows = [r for r in rows if r["platform"] == platform]
    if not rows:
        return "Not in the payouts sheet yet."
    text = f"Part of the weekly payout for {fmt.period(min(r['period_from'] for r in rows), max(r['period_to'] for r in rows))}, after deductions."
    paid = [r for r in rows if r["received"] is not None]
    wait = [r for r in rows if r["received"] is None]
    if paid:
        text += f" {fmt.plural(len(paid), 'outlet payout')} paid on {fmt.period(min(r['payout_date'] for r in paid), max(r['payout_date'] for r in paid))}."
    if wait:
        text += f" {fmt.plural(len(wait), 'outlet payout')} due on {fmt.period(min(r['payout_date'] for r in wait), max(r['payout_date'] for r in wait))}, not received yet."
    return text


def _catering_text(inv: list[dict]) -> str:
    if not inv:
        return "On credit. No invoice for this day is in the sheet yet."
    text = f"On credit, due {fmt.period(min(i['due_date'] for i in inv), max(i['due_date'] for i in inv))}."
    got, owed = sum((i["received"] for i in inv), ZERO), sum((i["balance"] for i in inv), ZERO)
    if got == 0:
        return text + " Nothing received yet."
    when = [i["received_on"] for i in inv if i["received_on"]]
    text += f" {fmt.money(got)} received" + (f" on {fmt.period(min(when), max(when))}" if when else "")
    return text + (f", {fmt.money(owed)} still owed." if owed else ", paid in full.")


def run(q, call: Call) -> Result:
    """One date in, a table of what happened to each part of that day's bill out."""
    if not call.date_from or call.date_from != call.date_to:
        return no_rows("sales_to_bank", "this question. Please give one date", "Daily sales, 0 rows")
    d = date.fromisoformat(call.date_from)
    nxt = d + timedelta(days=1)
    sales = q("select source_row, outlet, channel, net_sales, gst, total_billed, cash, upi, card, on_credit "
              "from sales where date = ? order by source_row", [d])
    if not sales:
        return no_rows("sales_to_bank", f"{fmt.day(d)}", f"Daily sales, {fmt.day(d)}, 0 rows")
    arrived = nxt <= rules.DATA_END
    bank = q("select source_row, date, outlet, category, money_in from bank where date = ? "
             "and category in ('upi settlement', 'card settlement') order by source_row", [nxt])
    tills = q("select source_row, date, outlet, cashier, upi_diff, remarks from till_variance where date = ? and upi_diff <> 0 order by source_row", [d])
    pays = q("select source_row, settlement_id, platform, outlet, period_from, period_to, payout_date, expected, received, status "
             "from payouts where platform in (?, ?) and period_from <= ? and period_to >= ? order by source_row", [*rules.PLATFORMS, d, d])
    inv = q("select source_row, invoice_no, client, due_date, total, received, received_on, balance from catering where event_date = ? order by source_row", [d])
    deps = q("select source_row, date, outlet, narration, money_in from bank where category = 'cash deposit' and date > ? order by date, source_row", [d])

    tot = lambda col: sum((s[col] for s in sales), ZERO)
    billed, net, gst = tot("total_billed"), tot("net_sales"), tot("gst")
    upi, card, cash = tot("upi"), tot("card"), tot("cash")
    credit = {c: sum((s["on_credit"] for s in sales if s["channel"] == c), ZERO) for c in ("Swiggy", "Zomato", "Catering")}
    if net + gst != billed or upi + card + cash + sum(credit.values(), ZERO) != billed:
        return failed("sales_to_bank", "The day's parts do not add up to the total billed.", SOURCE)

    # Second check: UPI = bank next day, after the till differences; card = bank next day, less the fee. Outlet by outlet.
    fee = Decimal(rules.CARD_FEE_PERCENT) / 100
    upi_in = _by_outlet([b for b in bank if b["category"] == "upi settlement"], "money_in")
    card_in = _by_outlet([b for b in bank if b["category"] == "card settlement"], "money_in")
    if arrived:
        diff_in = _by_outlet(tills, "upi_diff")
        su, sc = _by_outlet(sales, "upi"), _by_outlet(sales, "card")
        for o in set(su) | set(upi_in) | set(card_in):
            if (su.get(o, ZERO) + diff_in.get(o, ZERO) != upi_in.get(o, ZERO)
                    or (sc.get(o, ZERO) * (1 - fee)).quantize(fmt.CENT, ROUND_HALF_UP) != card_in.get(o, ZERO)):
                return failed("sales_to_bank", "UPI or card money in the bank does not match the day's sales after the known differences and the fee.", SOURCE)
        check = Check(status="passed", text=f"UPI and card match the bank statement of {fmt.day(nxt)} for all {fmt.plural(len(set(su)), 'outlet')}, "
                      f"after the till differences and the {rules.CARD_FEE_PERCENT}% card fee.")
    else:
        check = Check(status="none", text=f"The bank data ends on {fmt.day(rules.DATA_END)}, so UPI and card cannot be compared yet.")
    upi_r, card_r = sum(upi_in.values(), ZERO), sum(card_in.values(), ZERO)
    later = f"Not in the bank data yet. It ends on {fmt.day(rules.DATA_END)}."

    # What happened to each part
    if arrived:
        gap = upi_r - upi
        upi_text = (f"{fmt.money(upi_r)} arrived on {fmt.day(nxt)}, in full." if gap == 0 else
                    f"{fmt.money(upi_r)} arrived on {fmt.day(nxt)}. The {'extra' if gap > 0 else 'missing'} {fmt.money(abs(gap))} "
                    "is recorded in the till mismatch sheet.")
        card_text = f"{fmt.money(card_r)} arrived on {fmt.day(nxt)}, after the {rules.CARD_FEE_PERCENT}% fee of {fmt.money(card - card_r)}."
    else:
        upi_text = card_text = later
    first_dep: dict[str, dict] = {}
    for r in deps:
        first_dep.setdefault(r["outlet"], r)
    waiting = sorted(o for o in {s["outlet"] for s in sales if s["cash"]} if o not in first_dep)
    if first_dep:
        dates = [r["date"] for r in first_dep.values()]
        cash_text = (f"Deposited on {fmt.period(min(dates), max(dates))}, with other days' cash and after petty cash was taken out."
                     + (f" Not deposited yet: {', '.join(waiting)}." if waiting else ""))
    else:
        cash_text = "Not deposited yet."
    parts = [("UPI", upi, upi_text), ("Card", card, card_text), ("Cash", cash, cash_text),
             ("Swiggy", credit["Swiggy"], _payout_text(pays, "Swiggy")), ("Zomato", credit["Zomato"], _payout_text(pays, "Zomato")),
             ("Catering", credit["Catering"], _catering_text(inv))]
    parts = [p for p in parts if p[1] != 0]
    table = [[n, fmt.money(x), t] for n, x, t in parts]

    if arrived:
        line = (f"The bank does not match {fmt.day(d)} sales because only some of the money arrives the next day. Of {fmt.big(billed)} billed, "
                f"UPI and card, {fmt.big(upi_r + card_r)}, reached the bank on {fmt.day(nxt)}. Cash and the Swiggy, Zomato and catering payments come later.")
    else:
        line = (f"Nothing from {fmt.day(d)} has reached the bank yet because the bank data ends on {fmt.day(rules.DATA_END)}. "
                f"{fmt.big(billed)} was billed that day.")
    mk = lambda sheet, cols, units, rows, keys, tc="", t="": ProofTable(
        sheet=sheet, columns=["Excel row"] + cols, units=["text"] + units, rows=proof_rows(rows, keys), total_column=tc, total=str(t) if tc else "")
    proof = [mk("Daily sales", ["Outlet", "Channel", "Net sales", "GST", "Total billed", "Cash", "UPI", "Card", "On credit"],
                ["text", "text", "money", "money", "money", "money", "money", "money", "money"], sales,
                ["source_row", "outlet", "channel", "net_sales", "gst", "total_billed", "cash", "upi", "card", "on_credit"], "Total billed", billed)]
    for sheet, cols, units, rows, keys, tc, t in (
            ("Bank statement", ["Date", "Outlet", "Category", "Money in"], ["date", "text", "text", "money"], bank,
             ["source_row", "date", "outlet", "category", "money_in"], "Money in", upi_r + card_r),
            ("Cash-UPI variance", ["Date", "Outlet", "Cashier", "UPI difference", "Remarks"], ["date", "text", "text", "money", "text"], tills,
             ["source_row", "date", "outlet", "cashier", "upi_diff", "remarks"], "", ""),
            ("Aggregator payouts", ["Settlement", "Platform", "Outlet", "From", "To", "Payout date", "Expected", "Received", "Status"],
             ["text", "text", "text", "date", "date", "date", "money", "money", "text"], pays,
             ["source_row", "settlement_id", "platform", "outlet", "period_from", "period_to", "payout_date", "expected", "received", "status"], "", ""),
            ("Catering invoices", ["Invoice", "Client", "Due date", "Total", "Received", "Received on", "Balance"],
             ["text", "text", "date", "money", "money", "date", "money"], inv,
             ["source_row", "invoice_no", "client", "due_date", "total", "received", "received_on", "balance"], "", ""),
            ("Bank statement", ["Date", "Outlet", "Narration", "Money in"], ["date", "text", "text", "money"], list(first_dep.values()),
             ["source_row", "date", "outlet", "narration", "money_in"], "", "")):
        if rows:
            proof.append(mk(sheet, cols, units, rows, keys, tc, t))
    values = {"billed": val(billed, "money", "sales")}
    if arrived:
        values |= {"upi_received": val(upi_r, "money", "bank"), "card_received": val(card_r, "money", "bank")}
    return Result(
        tool="sales_to_bank", status="ok", headline=line, columns=["Part of the day's bill", "Billed", "What happened"],
        units=["text", "money", "text"], rows=table, total=["Total billed", fmt.money(billed), f"Net sales {fmt.money(net)} + GST {fmt.money(gst)}"],
        total_rows=len(table), notes=[NOTE.format(fee=rules.CARD_FEE_PERCENT)], check=check,
        source=f"{SOURCE}, for {fmt.day(d)}, {fmt.plural(len(sales), 'sales row')}", values=values, proof=proof)
