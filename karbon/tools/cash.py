"""The cash tool (bank balance and "what if we pay") and cash_trail (where the till cash went)."""
from datetime import timedelta
from decimal import Decimal

from karbon import fmt, rules
from karbon.contracts import Call, Check, ProofTable, Result
from karbon.tools.sales import ZERO, failed, no_rows, proof_rows, val

BANK, BILLS = "Bank statement", "Purchase invoices"
PAY_WORDS = {"overdue": "overdue bills", "overdue_and_week": "overdue bills and bills due this week", "all": "all unpaid bills"}


def _next_month_day(day: int):
    return (rules.TODAY.replace(day=1) + timedelta(days=32)).replace(day=day)


def run(q, call: Call) -> Result:
    """Bank balance now, what is left after paying the chosen bills, and what else is coming."""
    pay = call.pay or "none"
    cols = "source_row, date, narration, money_in, money_out, balance"
    last = q(f"select {cols} from bank order by source_row desc limit 1")
    if not last:
        return no_rows("cash", "the bank statement", f"{BANK}, Balance, last row, 0 rows")
    last, first = last[0], q(f"select {cols} from bank order by source_row limit 1")[0]
    flow = q("select sum(money_in) i, sum(money_out) o from bank")[0]
    opening = first["balance"] - first["money_in"] + first["money_out"]
    if opening + flow["i"] - flow["o"] != last["balance"]:
        return failed("cash", "The bank statement does not add up from the opening balance to the last balance.", BANK)

    bills = q("select source_row, bill_no, vendor_name, due_date, balance from bills where balance > 0 "
              "order by due_date, balance desc, source_row")
    overdue = [b for b in bills if b["due_date"] < rules.TODAY]
    week = [b for b in bills if rules.TODAY <= b["due_date"] <= rules.WEEK_END]
    chosen = {"none": [], "overdue": overdue, "overdue_and_week": overdue + week, "all": bills}[pay]
    now = last["balance"]
    to_pay = sum((b["balance"] for b in chosen), ZERO)
    after = now - to_pay
    due_week = sum((b["balance"] for b in week), ZERO)
    after_week = after - (due_week if pay in ("none", "overdue") else ZERO)

    on = fmt.day(last["date"])
    if pay == "none":
        line = f"The bank balance is {fmt.big(now)} on {on}."
    elif not chosen:
        line = f"There are no {PAY_WORDS[pay]} to pay. The bank balance stays at {fmt.big(now)} on {on}."
    else:
        line = f"If you pay {PAY_WORDS[pay]}, cash goes from {fmt.big(now)} to {fmt.big(after)}."

    notes = []
    period = fmt.period(rules.TODAY, rules.WEEK_END)
    if pay in ("none", "overdue"):
        notes.append(f"Expected, not confirmed: {fmt.money(due_week)} on {fmt.plural(len(week), 'bill')} falls due this week "
                     f"({period}). Paying that too leaves {fmt.money(after_week)}.")
    else:
        notes.append(f"Bills due this week ({period}), {fmt.money(due_week)} on {fmt.plural(len(week), 'bill')}, are already counted above.")
    pay_row = q("select date, money_out from bank where category = 'salaries' order by date desc limit 1")
    if pay_row:
        notes.append(f"Expected, not confirmed: salaries of {fmt.money(pay_row[0]['money_out'])} on "
                     f"{fmt.day(_next_month_day(pay_row[0]['date'].day))}, the same as the last payment.")
    rent = q("select sum(money_out) a, max(date) d from bank where category = 'rent' "
             "and month = (select max(month) from bank where category = 'rent')")
    if rent and rent[0]["a"]:
        notes.append(f"Expected, not confirmed: rent of {fmt.money(rent[0]['a'])} on "
                     f"{fmt.day(_next_month_day(rent[0]['d'].day))}, the same as last month.")
    pend = q("select count(*) n, sum(expected) s, min(payout_date) a, max(payout_date) b from payouts where status like 'Pending%'")[0]
    if pend["n"]:
        notes.append(f"Expected, not confirmed: {fmt.money(pend['s'])} from {fmt.plural(pend['n'], 'pending payout')}, "
                     f"due {fmt.period(pend['a'], pend['b'])}.")

    table = [[f"Bank balance on {on}", fmt.money(now)]]
    if pay != "none":
        table.append([f"{PAY_WORDS[pay].capitalize()} ({fmt.plural(len(chosen), 'bill')})", fmt.money(-to_pay)])
    proof = [ProofTable(sheet=BANK, columns=["Excel row", "Date", "Narration", "Money in", "Money out", "Balance"],
                        units=["text", "date", "text", "money", "money", "money"],
                        rows=proof_rows([last], ["source_row", "date", "narration", "money_in", "money_out", "balance"]))]
    src = f"{BANK}, Balance, last row"
    if chosen:
        proof.append(ProofTable(sheet=BILLS, columns=["Excel row", "Bill no", "Vendor", "Due date", "Balance due"],
                                units=["text", "text", "text", "date", "money"],
                                rows=proof_rows(chosen, ["source_row", "bill_no", "vendor_name", "due_date", "balance"]),
                                total_column="Balance due", total=str(to_pay)))
        src += f"; {BILLS}, Balance due, {PAY_WORDS[pay]}, {fmt.plural(len(chosen), 'row')}"
    values = {"balance_now": val(now, "money", "bank"), "to_pay": val(to_pay, "money", "bills"),
              "balance_after": val(after, "money", "bank"), "due_this_week": val(due_week, "money", "bills"),
              "balance_after_week": val(after_week, "money", "bank")}
    return Result(tool="cash", status="ok", headline=line, columns=["Step", "Amount"], units=["text", "money"], rows=table,
                  total=["Left after paying" if pay != "none" else "Balance now", fmt.money(after)], total_rows=len(table),
                  notes=notes, source=src, values=values, proof=proof,
                  check=Check(status="passed", text=f"Opening balance {fmt.money(opening)} plus money in minus money out equals the closing balance."))


def _in(col: str, outlets: list[str]) -> tuple[str, list[str]]:
    return (f" and {col} in ({','.join('?' * len(outlets))})", list(outlets)) if outlets else ("", [])


def run_trail(q, call: Call) -> Result:
    """Cash sales, minus counting differences and petty cash, minus deposits, leaves the cash still in the tills."""
    c, a = _in("outlet", call.outlets)
    sales = q(f"select source_row, date, outlet, channel, cash from sales where cash <> 0{c} order by source_row", a)
    tills = q(f"select source_row, date, outlet, cashier, cash_diff from till_variance where cash_diff <> 0{c} order by source_row", a)
    petty = q(f"select source_row, date, outlet, item, amount from petty_cash where 1 = 1{c} order by source_row", a)
    deps = q(f"select source_row, date, outlet, narration, money_in from bank where category = 'cash deposit'{c} order by source_row", a)
    who = ", ".join(call.outlets) or "all outlets"
    if not sales:
        return no_rows("cash_trail", f"cash sales for {who}", f"Daily sales, Cash, {who}, 0 rows")

    cash_sales = sum((r["cash"] for r in sales), ZERO)
    diff = sum((r["cash_diff"] for r in tills), ZERO)
    spent = sum((r["amount"] for r in petty), ZERO)
    deposited = sum((r["money_in"] for r in deps), ZERO)
    in_tills = cash_sales + diff - spent - deposited

    # Second check: per outlet, deposits equal the net cash (sales + counting difference - petty cash) of the days before its last deposit.
    net: dict[tuple, Decimal] = {}  # (outlet, date) -> net cash that day
    for rows, col, sign in ((sales, "cash", 1), (tills, "cash_diff", 1), (petty, "amount", -1)):
        for r in rows:
            net[(r["outlet"], r["date"])] = net.get((r["outlet"], r["date"]), ZERO) + sign * r[col]
    for o in {r["outlet"] for r in sales}:
        got = sum((r["money_in"] for r in deps if r["outlet"] == o), ZERO)
        stop = max((r["date"] for r in deps if r["outlet"] == o), default=None)
        if got != sum((v for (oo, d), v in net.items() if oo == o and stop is not None and d < stop), ZERO):
            return failed("cash_trail", "Deposits do not equal the cash taken on the days before the last deposit.", "Daily sales; Bank statement")
    last_two = sum((v for (o, d), v in net.items() if d >= rules.YESTERDAY), ZERO)
    exact = in_tills == last_two and in_tills != 0

    day_words = f"{fmt.day(rules.YESTERDAY)} and {fmt.day(rules.TODAY)}"
    if in_tills == 0:
        line = "Yes. All the cash has been deposited."
    elif exact:
        line = f"Not yet: {fmt.big(in_tills)} is still in the tills. That is exactly the cash of {day_words}, so nothing is missing."
    else:
        line = f"Not yet: {fmt.big(in_tills)} is still in the tills."
    notes = [] if exact or in_tills == 0 else [f"This is not the same as the cash of {day_words} ({fmt.money(last_two)}), so it needs a look."]

    steps = [("Cash sales in POS", cash_sales), ("Counting differences", diff), ("Petty cash spent from the till", -spent), ("Deposited in the bank", -deposited)]
    table = [[s, fmt.money(x)] for s, x in steps]
    sec = lambda sheet, cols, units, rows, keys, total_col, total: ProofTable(
        sheet=sheet, columns=["Excel row"] + cols, units=["text"] + units, rows=proof_rows(rows, keys), total_column=total_col, total=str(total))
    proof = [sec("Daily sales", ["Date", "Outlet", "Channel", "Cash"], ["date", "text", "text", "money"], sales,
                 ["source_row", "date", "outlet", "channel", "cash"], "Cash", cash_sales),
             sec("Cash-UPI variance", ["Date", "Outlet", "Cashier", "Cash difference"], ["date", "text", "text", "money"], tills,
                 ["source_row", "date", "outlet", "cashier", "cash_diff"], "Cash difference", diff),
             sec("Petty cash", ["Date", "Outlet", "Item", "Amount"], ["date", "text", "text", "money"], petty,
                 ["source_row", "date", "outlet", "item", "amount"], "Amount", spent),
             sec(BANK, ["Date", "Outlet", "Narration", "Money in"], ["date", "text", "text", "money"], deps,
                 ["source_row", "date", "outlet", "narration", "money_in"], "Money in", deposited)]
    values = {"cash_sales": val(cash_sales, "money", "sales"), "counting_difference": val(diff, "money", "till_variance"),
              "petty_cash": val(spent, "money", "petty_cash"), "deposited": val(deposited, "money", "bank"),
              "in_tills": val(in_tills, "money", "sales")}
    return Result(
        tool="cash_trail", status="ok", headline=line, columns=["Step", who.capitalize() if not call.outlets else who], units=["text", "money"],
        rows=table, total=["Still in the tills", fmt.money(in_tills)], total_rows=len(table), notes=notes,
        check=Check(status="passed", text="Every outlet's deposits equal its cash from the days before its last deposit, after counting differences and petty cash."),
        source=(f"Daily sales, Cash, {fmt.plural(len(sales), 'row')}; Cash-UPI variance, Cash difference, {fmt.plural(len(tills), 'row')}; "
                f"Petty cash, Amount, {fmt.plural(len(petty), 'row')}; {BANK}, cash deposits, {fmt.plural(len(deps), 'row')}; {who}"),
        values=values, entities=call.outlets[:5], proof=proof)
