"""Unpaid vendor bills: who we owe and what to pay first."""
import difflib
import re
from decimal import Decimal

from karbon import fmt, rules
from karbon.contracts import Call, Check, ProofTable, Result, Value
from karbon.tools.payouts import failed, plain

SHEET = "Purchase invoices"
ZERO = Decimal("0")
PROOF_COLS = ["source_row", "bill_no", "bill_date", "vendor_id", "vendor_name", "name_on_bill", "bill_to", "category",
              "total", "paid", "balance", "due_date", "days_overdue", "status"]
PROOF_UNITS = ["count", "text", "date", "text", "text", "text", "text", "text", "money", "money", "money", "date", "count",
               "text"]
GROUPS = {"overdue": "that are overdue", "due_today": "due today",
          "due_this_week": f"due this week ({fmt.period(rules.TODAY, rules.WEEK_END)}, today included)",
          "later": f"due after {fmt.day(rules.WEEK_END)}"}


def norm(text: str) -> str:
    """Lower case, punctuation gone, Shri/Shree/Sri and Laxmi/Lakshmi made the same."""
    t = re.sub(r"[^a-z0-9 ]+", " ", (text or "").lower())
    t = re.sub(r"\b(shri|shree)\b", "sri", t)
    t = re.sub(r"\blakshmi\b", "laxmi", t)
    return " ".join(t.split())


def find_vendors(q, text: str) -> tuple[list[str], list[str]]:
    """Vendor ids whose vendor_name or name_on_bill holds every word; else close names, never chosen."""
    names = q("select distinct vendor_id, vendor_name, name_on_bill from bills order by vendor_id")
    words = norm(text).split()
    ids = sorted({r["vendor_id"] for r in names
                  if all(w in norm(r["vendor_name"]) or w in norm(r["name_on_bill"]) for w in words)})
    if ids:
        return ids, []
    master = {norm(r["vendor_name"]): r["vendor_name"] for r in names}
    close = difflib.get_close_matches(norm(text), list(master), n=5, cutoff=0.5)
    for w in words:
        close += [n for n in master if difflib.get_close_matches(w, n.split(), n=1, cutoff=0.8) and n not in close]
    return [], [master[n] for n in close][:5]


def bucket(r) -> str:
    if r["due_date"] < rules.TODAY:
        return "overdue"
    if r["due_date"] == rules.TODAY:
        return "due_today"
    return "due_this_week" if r["due_date"] <= rules.WEEK_END else "later"


def run(q, call: Call) -> Result:
    words = ["unpaid bills"]
    sql = "select * from bills where balance > 0"
    params: list = []
    ids: list[str] = []
    if call.vendor_text:
        ids, close = find_vendors(q, call.vendor_text)
        words.append(f'vendor name has "{call.vendor_text}"')
        if not ids:
            note = ("Close names: " + "; ".join(close) + ". Which one did you mean?") if close else \
                "No vendor name is close to this."
            return Result(tool="payables", status="no_rows", headline=f"No records match: no vendor named \"{call.vendor_text}\".",
                          notes=[note], check=Check(status="none", text="Nothing to check."),
                          source=f"{SHEET}, Vendor name, {', '.join(words)}, 0 rows.", entities=close[:5])
        sql += f" and vendor_id in ({','.join('?' * len(ids))})"
        params += ids
    if call.category:
        sql += " and category ilike ?"
        params.append(f"%{call.category}%")
        words.append(f"in category {call.category}")
    if call.bill_to:
        sql += " and bill_to ilike ?"
        params.append(f"%{call.bill_to}%")
        words.append(f"billed to {call.bill_to}")
    rows = [r for r in q(sql + " order by due_date, balance desc, source_row", params)
            if not call.due_group or bucket(r) == call.due_group
            or (call.due_group == "due_this_week" and bucket(r) == "due_today")]
    if call.due_group:
        words.append(GROUPS[call.due_group])
    source = f"{SHEET}, Balance due, {', '.join(words)}, {fmt.plural(len(rows), 'row')}."
    if not rows:
        if ids and not call.category and not call.bill_to and not call.due_group:
            names = q(f"select vendor_name, count(*) as n from bills where vendor_id in ({','.join('?' * len(ids))}) "
                      "group by vendor_name order by vendor_name", ids)
            who = " and ".join(r["vendor_name"] for r in names)
            return Result(tool="payables", status="ok",
                          headline=f"We owe {who} nothing. All {fmt.plural(sum(r['n'] for r in names), 'bill')} are fully paid.",
                          check=Check(status="none", text="No unpaid bill to check."), source=source,
                          values={"balance": Value(value=ZERO, unit="money", table="bills")},
                          entities=[r["vendor_name"] for r in names][:5])
        return Result(tool="payables", status="no_rows", headline=f"No records match: {', '.join(words)}.",
                      check=Check(status="none", text="Nothing to check."), source=source)

    # Second check: a separate query on the same bills.
    rows_ids = [r["source_row"] for r in rows]
    chk = q(f"select sum(total) as t, sum(paid) as p, sum(balance) as b, count(*) filter (where total - paid <> balance) as bad "
            f"from bills where source_row in ({','.join('?' * len(rows_ids))})", rows_ids)[0]
    balance = sum((r["balance"] for r in rows), ZERO)
    if chk["bad"] or chk["t"] - chk["p"] != balance or chk["b"] != balance:
        return failed("payables", "The bill totals, payments and balances disagree, so no amount is shown.", source,
                      "Total minus paid does not equal the balance on the same bills.")

    ids = sorted({r["vendor_id"] for r in rows})
    marks = ",".join("?" * len(ids))
    on_bills = q(f"select coalesce(sum(paid), 0) as p from bills where vendor_id in ({marks})", ids)[0]["p"]
    in_bank = q(f"select coalesce(sum(money_out), 0) as p from bank where category = 'vendor payment' and vendor_id in ({marks})", ids)[0]["p"]
    if on_bills != in_bank:
        return failed("payables", "The payments on the bills and in the bank statement disagree, so no amount is shown.", source,
                      "Payments marked on the bills do not equal the bank payments to the same vendors.")

    vendors: dict[str, dict] = {}
    for r in rows:
        v = vendors.setdefault(r["vendor_name"], {"bills": 0, "balance": ZERO, "overdue": ZERO})
        v["bills"] += 1
        v["balance"] += r["balance"]
        v["overdue"] += r["balance"] if bucket(r) == "overdue" else ZERO
    over = [r for r in rows if bucket(r) == "overdue"]
    today = [r for r in rows if bucket(r) == "due_today"]
    overdue = sum((r["balance"] for r in over), ZERO)

    scope = words[2 if call.vendor_text else 1:]
    if len(vendors) == 1:
        headline = f"We owe {next(iter(vendors))} {fmt.big(balance)} for {fmt.plural(len(rows), 'bill')}"
    else:
        headline = f"We owe {fmt.plural(len(vendors), 'vendor')} for {fmt.plural(len(rows), 'bill')}"
    headline += (" " + ", ".join(scope) if scope else "") + ("." if len(vendors) == 1 else f": {fmt.big(balance)}.")
    if call.vendor_text and len(vendors) > 1:
        headline = f"{fmt.plural(len(vendors), 'vendor')} match \"{call.vendor_text}\". " + headline

    if call.sort == "amount" and len(vendors) > 1:
        most = max(vendors, key=lambda v: vendors[v]["balance"])
        headline += f" The most is owed to {most}: {fmt.money(vendors[most]['balance'])}."

    notes = []
    if over and call.due_group != "overdue":
        notes.append(f"{fmt.money(overdue)} of it is overdue, on {fmt.plural(len(over), 'bill')}.")
    if today and call.due_group != "due_today":
        notes.append(f"{fmt.money(sum((r['balance'] for r in today), ZERO))} is due today, on {fmt.plural(len(today), 'bill')}.")
    differ = sum(r["name_on_bill"] != r["vendor_name"] for r in rows)
    if differ:
        notes.append(f"{fmt.plural(differ, 'bill')} {'shows' if differ == 1 else 'show'} a vendor name that differs from the vendor list. "
                     "They are counted under the vendor list name.")

    actions = []
    if over:
        o = over[0]
        if call.sort != "amount" and len(rows) > 1:
            headline += f" Late the longest: {o['vendor_name']}, {fmt.money(o['balance'])}."
    if today:
        actions.append(("Pay the bill due today first, " if len(today) == 1 else f"Pay the {len(today)} bills due today first, ")
                       + f"{fmt.money(sum((r['balance'] for r in today), ZERO))}, while they are still on time: "
                       + "; ".join(f"{r['vendor_name']} {fmt.money(r['balance'])}" for r in sorted(today, key=lambda r: r["balance"])) + ".")
    if over:
        actions.append(f"{'Then the' if today else 'Pay the'} late bills, oldest first: {o['vendor_name']} bill {o['bill_no']}, "
                       f"{fmt.money(o['balance'])}, {fmt.plural(o['days_overdue'], 'day')} late.")

    by_vendor = call.sort == "amount" or (bool(call.vendor_text) and len(vendors) > 1)
    if by_vendor:
        order = sorted(vendors, key=lambda n: (-vendors[n]["balance"], n))
        columns, units = ["Vendor", "Bills", "Overdue", "Balance"], ["text", "count", "money", "money"]
        table = [[n, fmt.count(vendors[n]["bills"]), fmt.money(vendors[n]["overdue"]), fmt.money(vendors[n]["balance"])]
                 for n in order]
        total = ["Total", fmt.count(len(rows)), fmt.money(overdue), fmt.money(balance)]
    else:
        order = list(dict.fromkeys(r["vendor_name"] for r in rows))
        columns, units = ["Vendor", "Bill number", "Due date", "Days late", "Balance"], ["text", "text", "date", "count", "money"]
        table = [[r["vendor_name"], r["bill_no"], fmt.day(r["due_date"]), fmt.count(r["days_overdue"]), fmt.money(r["balance"])]
                 for r in rows]
        total = ["Total", "", "", "", fmt.money(balance)]

    values = {"vendors": Value(value=Decimal(len(vendors)), unit="count", table="bills"),
              "bills": Value(value=Decimal(len(rows)), unit="count", table="bills"),
              "balance": Value(value=balance, unit="money", table="bills"),
              "overdue": Value(value=overdue, unit="money", table="bills")}
    groups = {"due_today": today, "this_week": [r for r in rows if bucket(r) == "due_this_week"], "later": [r for r in rows if bucket(r) == "later"]}
    for n, rs in groups.items():
        values[n] = Value(value=sum((r["balance"] for r in rs), ZERO), unit="money", table="bills")
    for c in dict.fromkeys(r["category"] for r in rows):
        values[f"category:{c}"] = Value(value=sum((r["balance"] for r in rows if r["category"] == c), ZERO), unit="money", table="bills")
    for n, v in vendors.items():
        values[f"balance:{n}"] = Value(value=v["balance"], unit="money", table="bills")
    proof = [ProofTable(sheet=SHEET, columns=["Excel row"] + PROOF_COLS[1:], units=PROOF_UNITS,
                        rows=[[plain(r[c]) for c in PROOF_COLS] for r in rows], total_column="balance", total=str(balance))]
    return Result(tool="payables", status="ok", headline=headline, columns=columns, units=units, rows=table, total=total,
                  total_rows=len(table), actions=actions, notes=notes,
                  check=Check(status="passed", text=f"Total billed {fmt.money(chk['t'])} minus paid {fmt.money(chk['p'])} "
                              f"equals the balance, on the same {fmt.plural(len(rows), 'bill')}."),
                  source=source, values=values, entities=order[:5], proof=proof)
