"""Who owes us: catering balances and Swiggy/Zomato payouts not received, short or pending."""
from decimal import Decimal

from karbon import fmt
from karbon.contracts import Call, Check, ProofTable, Result, Value
from karbon.tools.payouts import PROOF_COLS as PAYOUT_COLS, PROOF_UNITS as PAYOUT_UNITS, bank_match, failed, plain

ZERO = Decimal("0")
CAT_COLS = ["source_row", "invoice_no", "invoice_date", "client", "outlet", "total", "received", "balance", "due_date",
            "status", "is_overdue"]
CAT_UNITS = ["count", "text", "date", "text", "text", "money", "money", "money", "date", "text", "text"]


def total(rows, key="owed") -> Decimal:
    return sum((r[key] for r in rows), ZERO)


def run(q, call: Call) -> Result:
    owed_by = call.owed_by or "both"
    items, cat, pay = [], [], []
    words = []
    if owed_by in ("catering", "both"):
        cat = q("select * from catering where balance > 0" + (" and is_overdue" if call.overdue_only else "")
                + " order by due_date, balance desc, source_row")
        items += [{"who": r["client"], "item": r["invoice_no"], "due": r["due_date"],
                   "state": "Overdue" if r["is_overdue"] else "Not due yet", "owed": r["balance"],
                   "late": r["is_overdue"], "kind": "catering"} for r in cat]
        words.append("Catering invoices, Balance, balance left")
    if owed_by in ("aggregator", "both"):
        pay = q("select * from payouts where (shortfall > 0 or shortfall is null)"
                + (" and shortfall is not null" if call.overdue_only else "") + " order by payout_date, source_row")
        for r in pay:
            state = "Not due yet" if r["shortfall"] is None else (
                "Not received" if r["received"] is None else "Short")
            items.append({"who": r["platform"], "item": f"{r['settlement_id']} ({r['outlet']})", "due": r["payout_date"],
                          "state": state, "owed": r["expected"] if r["shortfall"] is None else r["shortfall"],
                          "late": state != "Not due yet", "kind": "payout"})
        words.append("Aggregator payouts, Payout expected and Amount received, not received, short"
                     + ("" if call.overdue_only else " or pending"))
    source = "; ".join(words) + (", overdue only" if call.overdue_only else "") + f", {fmt.plural(len(items), 'row')}."
    if not items:
        return Result(tool="receivables", status="no_rows",
                      headline="No records match: nobody owes us" + (" anything overdue." if call.overdue_only else "."),
                      check=Check(status="none", text="Nothing to check."), source=source)

    # Second check: billed - received = balance; expected - received = shortfall; received payouts are in the bank.
    texts = []
    if cat:
        ids = [r["source_row"] for r in cat]
        c = q(f"select sum(total) as t, sum(received) as r, sum(balance) as b, count(*) filter (where total - received <> balance) "
              f"as bad from catering where source_row in ({','.join('?' * len(ids))})", ids)[0]
        if c["bad"] or c["t"] - c["r"] != total(cat, "balance"):
            return failed("receivables", "The catering billed, received and balance figures disagree, so no amount is shown.",
                          source, "Billed minus received does not equal the balance.")
        paid = q("select (select sum(received) from catering) as sheet, (select sum(money_in) from bank where category = 'catering receipt') as bank")[0]
        if paid["sheet"] != paid["bank"]:
            return failed("receivables", "The catering receipts and the bank statement disagree, so no amount is shown.",
                          source, "Catering money received does not equal the bank credits.")
        texts.append("All catering money marked as received is in the bank statement.")
        texts.append(f"Catering billed {fmt.money(c['t'])} minus received {fmt.money(c['r'])} equals the balance.")
    credits = []
    if pay:
        due = [r for r in pay if r["shortfall"] is not None]
        ok, credits = bank_match(q, pay)
        if not ok or any(r["expected"] - (r["received"] or ZERO) != r["shortfall"] for r in due):
            return failed("receivables", "The payouts sheet and the bank statement disagree, so no amount is shown.",
                          source, "Expected minus received does not equal the shortfall, or a payment is not in the bank.")
        texts.append("Expected minus received equals the shortfall on every payout"
                     + (f", and the {fmt.plural(len(credits), 'part payment')} received {'is' if len(credits) == 1 else 'are'} "
                        "in the bank statement by UTR, amount and date." if credits else "."))

    items.sort(key=lambda i: (not i["late"], i["kind"] != "catering", i["state"] != "Not received", i["due"]))
    late = [i for i in items if i["late"]]
    later = [i for i in items if not i["late"]]
    owed, overdue = total(items), total(late)
    by_who: dict[str, Decimal] = {}
    for i in items:
        by_who[i["who"]] = by_who.get(i["who"], ZERO) + i["owed"]

    pending = [i for i in items if i["kind"] == "payout" and not i["late"]]
    nr = [i for i in items if i["state"] == "Not received"]
    short = [i for i in items if i["state"] == "Short"]
    cat_late = [i for i in late if i["kind"] == "catering"]
    whom = {"catering": "Catering clients owe", "aggregator": "Swiggy and Zomato owe", "both": "We are owed"}[owed_by]
    headline = f"{whom} {'us ' if owed_by != 'both' else ''}{fmt.big(owed)}"
    if call.overdue_only:
        headline += f" that is overdue, on {fmt.plural(len(items), 'item')}."
    else:
        headline += f". Overdue: {fmt.money(overdue)} on {fmt.plural(len(late), 'item')}. " \
                    f"Not due yet: {fmt.money(total(later))} on {fmt.plural(len(later), 'item')}."
        if owed_by == "catering":
            headline = (f"Catering clients owe us {fmt.big(owed)} on {fmt.plural(len(items), 'invoice')}. "
                        f"{fmt.money(overdue)} of it is overdue, on {fmt.plural(len(late), 'invoice')}. "
                        f"{fmt.money(total(later))} is not due yet.")
        elif owed_by == "aggregator":
            headline = (f"Not received: {fmt.plural(len(nr), 'payout')}"
                        + (f" from {' and '.join(sorted({i['who'] for i in nr}))}" if nr else "") + f", {fmt.big(total(nr))}. "
                        f"Short: {fmt.plural(len(short), 'payout')}, {fmt.money(total(short))}. "
                        f"Another {fmt.plural(len(pending), 'payout')} worth {fmt.money(total(pending))} "
                        "are pending, not late.")

    notes = []
    if pending:
        notes.append("Pending payouts are not due yet. They are not missing.")
    if cat:
        notes.append("Catering overdue means a balance left after the due date. It also counts part-paid invoices, "
                     "which the sheet's status column does not mark as overdue.")
    actions = []
    gaps = sorted(nr + short, key=lambda i: -i["owed"])
    for i in gaps[:5]:
        actions.append(f"Ask {i['who']} for {fmt.money(i['owed'])} on {i['item']}, "
                       + ("which was not received." if i["state"] == "Not received" else "which was paid short."))
    if len(gaps) > 5:
        actions.append(f"{fmt.plural(len(gaps) - 5, 'more payout')} not received or short, "
                       f"{fmt.money(total(gaps[5:]))} in total.")
    if cat_late:
        top = sorted(cat_late, key=lambda i: -i["owed"])
        actions.append("Follow up the overdue catering invoices: " + "; ".join(
            f"{i['who']} {fmt.money(i['owed'])} ({i['item']})" for i in top[:5])
            + (f"; and {fmt.plural(len(top) - 5, 'more invoice')}." if len(top) > 5 else "."))

    table = [[i["who"], i["item"], fmt.day(i["due"]), i["state"], fmt.money(i["owed"])] for i in items]
    values = {"owed": Value(value=owed, unit="money", table="catering" if owed_by == "catering" else "payouts"),
              "overdue": Value(value=overdue, unit="money", table="catering" if owed_by == "catering" else "payouts")}
    if cat:
        values["invoices"] = Value(value=Decimal(len(cat)), unit="count", table="catering")
        values["catering_owed"] = Value(value=total(cat, "balance"), unit="money", table="catering")
    if pay:
        values["payouts"] = Value(value=Decimal(len(pay)), unit="count", table="payouts")
        values["not_received"] = Value(value=total(nr), unit="money", table="payouts")
        values["short"] = Value(value=total(short), unit="money", table="payouts")
        values["pending"] = Value(value=total(pending), unit="money", table="payouts")
    for w, v in by_who.items():
        values[f"owed:{w}"] = Value(value=v, unit="money", table="payouts" if w in ("Swiggy", "Zomato") else "catering")

    proof = []
    if cat:
        proof.append(ProofTable(sheet="Catering invoices", columns=["Excel row"] + CAT_COLS[1:], units=CAT_UNITS,
                                rows=[[plain(r[c]) for c in CAT_COLS] for r in cat], total_column="balance",
                                total=str(total(cat, "balance"))))
    if pay:
        proof.append(ProofTable(sheet="Aggregator payouts", columns=["Excel row"] + PAYOUT_COLS[1:], units=PAYOUT_UNITS,
                                rows=[[plain(r[c]) for c in PAYOUT_COLS] for r in pay]))
    if credits:
        proof.append(ProofTable(sheet="Bank statement", columns=["Excel row", "date", "narration", "money_in"],
                                units=["count", "date", "text", "money"],
                                rows=[[plain(b[c]) for c in ("source_row", "date", "narration", "money_in")] for b in credits]))
    return Result(tool="receivables", status="ok", headline=headline,
                  columns=["Who", "Invoice or payout", "Due date", "State", "Owed"],
                  units=["text", "text", "date", "text", "money"], rows=table,
                  total=["Total", "", "", "", fmt.money(owed)], total_rows=len(table), actions=actions, notes=notes,
                  check=Check(status="passed", text=" ".join(texts)), source=source, values=values,
                  entities=sorted(by_who, key=lambda w: -by_who[w])[:5], proof=proof)
