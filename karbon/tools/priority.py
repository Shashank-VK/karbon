"""What needs attention first. Priority says when to act (the deadline); severity says how bad it is."""
from decimal import Decimal

from karbon import fmt, rules
from karbon.contracts import Call, Check, ProofTable, Result, Value
from karbon.report import WHAT_IF
from karbon.tools import payables, payouts, receivables

ZERO = Decimal(0)
WHEN = ["Today", "This week", "Later"]
LEVEL = ["High", "Medium", "Low"]
RULE = ("The deadline decides, not the size. A small bill due today comes before a big bill due later: paying on time "
        "keeps the vendor's trust, and the big one still has time.")
SEVERITY = (f"High: more than {rules.SEVERE_DAYS} days late, a payout that never came, or {fmt.money(rules.SEVERE_AMOUNT)} or more "
            "that is late or due today. Medium: any other late item, or due today. Low: still has time, or a small short payment.")


def _bill(r: dict) -> dict:
    left = (r["due_date"] - rules.TODAY).days
    when = "Today" if left <= 0 else "This week" if r["due_date"] <= rules.WEEK_END else "Later"
    if left > 0:
        level, why = "Low", f"{fmt.plural(left, 'day')} left" + ("" if when == "This week" else ", can wait")
    else:
        level = "High" if -left > rules.SEVERE_DAYS or r["balance"] >= rules.SEVERE_AMOUNT else "Medium"
        why = "Last day to pay on time" if left == 0 else f"{fmt.plural(-left, 'day')} late"
    return {"when": when, "level": level, "do": f"Pay {r['vendor_name']} ({r['bill_no']})", "who": r["vendor_name"], "amount": r["balance"],
            "due": r["due_date"], "why": why, "kind": "pay", "row": r["source_row"], "today": left == 0}


def _chase(q) -> list[dict]:
    out = []
    for r in q("select * from payouts where shortfall > 0"):
        missing = r["received"] is None
        out.append({"when": "Today" if missing else "This week",
                    "level": "High" if missing or r["shortfall"] >= rules.SEVERE_AMOUNT else "Low",
                    "do": f"Ask {r['platform']} about {r['outlet']}", "who": r["platform"], "amount": r["shortfall"], "due": r["payout_date"],
                    "why": "Payout never came" if missing else "Paid short", "kind": "chase"})
    for r in q("select * from catering where is_overdue"):
        late = (rules.TODAY - r["due_date"]).days
        out.append({"when": "Today", "level": "High" if late > rules.SEVERE_DAYS or r["balance"] >= rules.SEVERE_AMOUNT else "Medium",
                    "do": f"Ask {r['client']} to pay ({r['invoice_no']})", "who": r["client"], "amount": r["balance"], "due": r["due_date"],
                    "why": f"{fmt.plural(late, 'day')} late", "kind": "chase"})
    return out


def _add(items) -> Decimal:
    return sum((i["amount"] for i in items), ZERO)


def _failed() -> Result:
    text = "The bills, payouts and bank statement do not agree."
    return Result(tool="priority", status="check_failed", headline="The sources disagree, so no priority list is shown.",
                  check=Check(status="failed", text=text), source="Purchase invoices; Aggregator payouts; Catering invoices; Bank statement")


def run(q, call: Call) -> Result:
    bills = [_bill(r) for r in q("select * from bills where balance > 0 order by due_date, balance desc, source_row")]
    chase = _chase(q)
    # Second check: the two dues tools check themselves against the bank, and must give the same totals.
    pay_r = payables.run(q, Call(tool="payables"))
    owed_r = receivables.run(q, Call(tool="receivables", overdue_only=True))
    for r, mine, name in ((pay_r, _add(bills), "balance"), (owed_r, _add(chase), "owed")):
        if r.status == "check_failed" or (r.values[name].value if r.status == "ok" else ZERO) != mine:
            return _failed()
    bank = q("select balance from bank order by source_row desc limit 1")[0]["balance"]
    check = Check(status="passed", text="Same totals as the vendor dues and money-owed lookups, which are matched with the bank statement.")
    if call.budget:
        return _budget(q, call, bills, pay_r, check)

    items = sorted(bills + chase, key=lambda i: (WHEN.index(i["when"]), not i.get("today"), i["amount"] if i.get("today") else ZERO,
                                               LEVEL.index(i["level"]), i["due"], -i["amount"]))
    if not items:
        return Result(tool="priority", status="no_rows", headline="Nothing needs attention: no unpaid bills and nobody owes us anything late.",
                      check=check, source="Purchase invoices; Aggregator payouts; Catering invoices")
    pick = lambda kind, when: [i for i in items if i["kind"] == kind and i["when"] == when]
    pay, ask = pick("pay", "Today"), pick("chase", "Today")
    tonight, late = [i for i in pay if i["today"]], [i for i in pay if not i["today"]]
    week, later = pick("pay", "This week"), pick("pay", "Later")
    high = [i for i in items if i["level"] == "High"]
    headline = (f"Act today: pay {fmt.plural(len(pay), 'bill')}, {fmt.big(_add(pay))}, and chase {fmt.plural(len(ask), 'payment')}, "
                f"{fmt.big(_add(ask))}. {fmt.plural(len(high), 'item')} {'is' if len(high) == 1 else 'are'} high severity.")
    actions = []
    if tonight:
        actions.append(f"Before tonight: {fmt.plural(len(tonight), 'bill')} due today, {fmt.money(_add(tonight))}. These can still be paid on time: "
                       + "; ".join(f"{i['who']} {fmt.money(i['amount'])}" for i in sorted(tonight, key=lambda i: i["amount"])) + ".")
    if late:
        old = min(late, key=lambda i: (i["due"], -i["amount"]))
        actions.append(f"Also today: {fmt.plural(len(late), 'overdue bill')}, {fmt.money(_add(late))}. Start with the oldest: {old['who']} "
                       f"{fmt.money(old['amount'])}, {old['why']}.")
    for i in [i for i in ask if i["level"] == "High"][:4]:
        actions.append(f"{i['do']}: {fmt.money(i['amount'])}. {i['why']}.")
    if week:
        actions.append(f"This week: {fmt.plural(len(week), 'more bill')}, {fmt.money(_add(week))}, by {fmt.day(max(i['due'] for i in week))}.")
    if later:
        actions.append(f"Can wait: {fmt.plural(len(later), 'bill')}, {fmt.money(_add(later))}, due after {fmt.day(rules.WEEK_END)}.")
    notes = [RULE, SEVERITY]
    if tonight and later:
        small, big = min(tonight, key=lambda i: i["amount"]), max(later, key=lambda i: i["amount"])
        if small["amount"] < big["amount"]:
            notes.insert(1, f"Example from your bills: {small['who']} {fmt.money(small['amount'])}, due today, comes before {big['who']} "
                            f"{fmt.money(big['amount'])}, due {fmt.day(big['due'])}.")
    notes.append(f"The bank has {fmt.money(bank)}, " + ("enough for every bill to pay today." if bank >= _add(pay) else "not enough for every bill to pay today."))
    units = ["text", "text", "text", "money", "date", "text"]
    rows = [[i["when"], i["level"], i["do"], fmt.money(i["amount"]), fmt.day(i["due"]), i["why"]] for i in items]
    val = lambda x, unit="money": Value(value=Decimal(x), unit=unit, table="bills")
    return Result(
        tool="priority", status="ok", headline=headline, columns=["When", "Severity", "What to do", "Amount", "Due date", "Why"], units=units,
        rows=rows, total_rows=len(rows), actions=actions, notes=notes, check=check,
        source=f"Purchase invoices, Balance due, {fmt.plural(len(bills), 'row')}; Aggregator payouts and Catering invoices, late or short, "
               f"{fmt.plural(len(chase), 'row')}.",
        values={"pay_today": val(_add(pay)), "due_today": val(_add(tonight)), "overdue": val(_add(late)), "chase_today": val(_add(ask)),
                "bank": val(bank), "this_week": val(_add(week)), "later": val(_add(later)), "high": val(len(high), "count")},
        entities=list(dict.fromkeys(i["who"] for i in items))[:5], proof=pay_r.proof + owed_r.proof)


def _budget(q, call: Call, bills: list[dict], pay_r: Result, check: Check) -> Result:
    """What to pay with a fixed amount: due today first, smallest first; then late ones, oldest first; then the next due."""
    source, notes = "", []
    if call.budget[0].isdigit():
        start = Decimal(call.budget)
        line = f"With {fmt.big(start)} you can "
    else:
        who = [p for p in rules.PLATFORMS if call.budget in (p, "both")]
        owed = payouts.run(q, Call(tool="payouts", channels=who, months=call.months))
        if owed.status != "ok":
            return owed.model_copy(update={"tool": "priority"})
        start, names = owed.values["shortfall"].value, " and ".join(who)
        if not start:
            return Result(tool="priority", status="no_rows", headline=f"{names} {'owes' if len(who) == 1 else 'owe'} us nothing late {payouts.when(call)}.",
                          check=owed.check, source=owed.source)
        period = f" for payouts due {payouts.when(call)}" if call.months else ""
        line = f"If {names} {'pays' if len(who) == 1 else 'pay'} the {fmt.big(start)} still owed{period}, you can "
        notes.append("This money has not arrived yet. Do not count it as cash in the bank.")
        source = f"; {owed.source}"
    order = sorted(bills, key=lambda b: (not b["today"], b["amount"] if b["today"] else ZERO, b["due"], -b["amount"]))
    left, used = start, []
    for b in order:
        if left <= 0:
            break
        pay = min(left, b["amount"])
        used.append((b, pay))
        left -= pay
    full = [b for b, pay in used if pay == b["amount"]]
    part = [(b, pay) for b, pay in used if pay < b["amount"]]
    paid = start - left
    if not full:
        line += "only pay part of 1 bill."
    else:
        line += f"fully pay {fmt.plural(len(full), 'bill')}" + (" and part of 1 more" if part else "") + "."
    if left:
        line += f" {fmt.money(left)} is left."
    due = [b for b in bills if b["when"] == "Today"]
    before, after = _add(due), _add(due) - sum((pay for b, pay in used if b["when"] == "Today"), ZERO)
    actions = [f"Still late or due today after this: {fmt.money(after)}."] if after else []
    tonight = [b for b in bills if b["today"] and b not in full]
    if tonight:
        actions.append("Due today and not fully covered: " + "; ".join(f"{b['who']} {fmt.money(b['amount'])}" for b in tonight)
                       + ". Ask for more time before tonight.")
    rows_in = {str(b["row"]) for b, _ in used}
    bills_sum = _add([b for b, _ in used])
    proof = [ProofTable(**{**t.model_dump(), "rows": [r for r in t.rows if r[0] in rows_in], "total": str(bills_sum)}) for t in pay_r.proof[:1]]
    money = lambda x: Value(value=x, unit="money", table="bills")
    return Result(
        tool="priority", status="ok", headline=line, columns=["Pay", "When", "Bill", "You pay", "Result"],
        units=["text", "text", "money", "money", "text"],
        rows=[[b["who"], b["why"], fmt.money(b["amount"]), fmt.money(pay), "Cleared" if pay == b["amount"] else "Part-paid"] for b, pay in used],
        total=["Total", "", fmt.money(bills_sum), fmt.money(paid), ""], total_rows=len(used), actions=actions,
        notes=[WHAT_IF] + notes
              + ["Order: due today first, smallest first, so more vendors are paid on time. Then the oldest late bills. Then the next due."],
        check=check, source=f"Purchase invoices, Balance due, unpaid bills, {fmt.plural(len(used), 'row')} used of {fmt.count(len(bills))}{source}",
        values={"money": money(start), "paid": money(paid), "left": money(left), "due_before": money(before), "due_after": money(after),
                "bills": Value(value=Decimal(len(full)), unit="count", table="bills")},
        entities=[b["who"] for b, _ in used][:5], proof=proof)
