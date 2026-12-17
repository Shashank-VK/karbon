"""Build the database from the workbook, then run the audit gate (architecture 3.5).

build(workbook, out_path) writes a NEW DuckDB file. If any check fails it deletes that file
and raises GateError. It never touches data/karbon.duckdb: the main agent swaps files.
Run: python -m karbon.build  (data/workbook.xlsx -> data/new.duckdb)
"""
from __future__ import annotations

import csv
import datetime as dt
import re
import sys
import tempfile
from decimal import Decimal
from pathlib import Path

import duckdb
import openpyxl

from karbon import rules

DATA = Path(__file__).parent.parent / "data"
MONEY = "decimal(18,2)"
DATE_FORMATS = ("%d-%m-%Y", "%d/%m/%y", "%d %b %Y")  # always day first; anything else stops the build
OPENING = Decimal("4500000.00")


class GateError(Exception):
    """The workbook could not be cleaned, or an audit check failed. The text lists every problem."""


def stop(row: dict, why: str):
    raise GateError(f"{row['_s']} row {row['_r']}: {why}")


# ---- reading the workbook ----------------------------------------------------------------------

def rows(wb, sheet: str) -> list[dict]:
    """Every non-empty row under the header, with its Excel row number (_r) and sheet name (_s)."""
    it = list(wb[sheet].iter_rows(values_only=True))
    return [dict(zip(it[0], r), _r=i, _s=sheet) for i, r in enumerate(it[1:], 2) if any(x is not None for x in r)]


def money(x):
    return None if x is None else Decimal(str(round(x, 2))).quantize(Decimal("0.01"))


def date(row: dict, col: str):
    x = row[col]
    if x is None:
        return None
    if isinstance(x, dt.datetime):
        return x.date()
    for f in DATE_FORMATS:
        try:
            return dt.datetime.strptime(x, f).date()
        except (ValueError, TypeError):
            pass
    stop(row, f"{col} '{x}' is not a date in a known format")


def month(d) -> str:
    return d.strftime("%Y-%m")


# ---- the audit gate ----------------------------------------------------------------------------

class Gate:
    def __init__(self):
        self.lines: list[tuple[bool, str]] = []

    def add(self, name: str, good: int, total: int, bad: list = ()):
        ok = good == total
        text = f"{name}: {good} of {total}"
        if not ok:
            text += "  FAILED" + (" (e.g. " + "; ".join(map(str, list(bad)[:3])) + ")" if bad else "")
        self.lines.append((ok, text))

    def same(self, name: str, a, b):
        """Two totals that must be equal."""
        self.lines.append((a == b, f"{name}: {a} and {b}" + ("" if a == b else "  FAILED")))

    @property
    def failed(self) -> list[str]:
        return [t for ok, t in self.lines if not ok]


def run_gate(c, wb, bank_rows: list[tuple], summary_ok_month: dict) -> Gate:
    g = Gate()
    one = lambda sql, *a: c.execute(sql, list(a)).fetchone()[0]
    amount = lambda sql, *a: one(sql, *a) or Decimal(0)

    # Every formula cell on Summary, and the vendor aging buckets
    Z, bad, good = wb["Summary"], [], 0

    def cell(where, got, want):
        nonlocal good
        if got == money(want):
            good += 1
        else:
            bad.append(f"{where}: database {got}, workbook {want}")

    for r in range(5, 14):  # outlets x (Sep, Oct, Nov, Total)
        for col, mon in summary_ok_month.items():
            name = Z.cell(r, 1).value
            cell(f"Summary {Z.cell(r, col).coordinate}", amount(
                "select sum(net_sales) from sales where (outlet=? or ?='Total') and month like ?", name, name, mon), Z.cell(r, col).value)
    for r in range(17, 23):  # channels
        for col, mon in summary_ok_month.items():
            name = Z.cell(r, 1).value
            cell(f"Summary {Z.cell(r, col).coordinate}", amount(
                "select sum(net_sales) from sales where (channel=? or ?='Total') and month like ?", name, name, mon), Z.cell(r, col).value)
    for r in range(26, 37):  # bills by who they were billed to
        name = Z.cell(r, 1).value
        for col, expr in ((2, "count(*)"), (3, "sum(total)"), (4, "sum(paid)"), (5, "sum(balance)")):
            cell(f"Summary {Z.cell(r, col).coordinate}", amount(f"select {expr} from bills where bill_to=? or ?='Total'", name, name), Z.cell(r, col).value)
    for ref, sql in (("B40", "select sum(balance) from bills"), ("B41", "select sum(balance) from catering"),
                     ("B42", "select sum(expected) from payouts where received is null"),
                     ("B43", "select sum(shortfall) from payouts where status='Short received'"),
                     ("B44", "select balance from bank order by source_row desc limit 1")):
        cell(f"Summary {ref}", amount(sql), Z[ref].value)
    g.add("Every formula cell on Summary", good, good + len(bad), bad)

    Y = wb["Vendor payables"]
    ages = [(col, b) for col, b in zip("IJKLM", ("not yet due", "1-30", "31-60", "61-90", "90+"))]
    wrong = [f"Vendor payables {col}54: database {amount('select sum(balance) from bills where age_bucket=?', b)}, workbook {Y[col + '54'].value}"
             for col, b in ages if amount("select sum(balance) from bills where age_bucket=?", b) != money(Y[col + "54"].value)]
    g.add("Vendor aging totals", 5 - len(wrong), 5, wrong)

    # Row-level rules
    def rule(name, sql, total_sql):
        bad_rows = c.execute(sql).fetchall()
        total = one(total_sql)
        g.add(name, total - len(bad_rows), total, [f"row {r[0]}" for r in bad_rows])

    rule("Bill date + credit days = due date",
         "select b.source_row from bills b join vendors v using (vendor_id) where b.bill_date + v.credit_days <> b.due_date", "select count(*) from bills")
    rule("Each payout = sales for its own dates", "select source_row from payouts where order_value <> pos_net_sales", "select count(*) from payouts")
    rule("Each payout's deductions add up to the expected amount",
         "select source_row from payouts where order_value-commission-gst_on_commission-penalties-ads-tds <> expected", "select count(*) from payouts")
    rule("Each receipt matches one bank credit by reference, amount and date",
         """select p.source_row from payouts p where p.utr is not null and
            (select count(*) from bank b where b.category like '%payout' and contains(b.narration, p.utr)
             and b.money_in = p.received and b.date = p.payout_date) <> 1""",
         "select count(*) from payouts where utr is not null")
    rule("Each receipt has a reference", "select source_row from payouts where received is not null and utr is null", "select count(*) from payouts where received is not null")
    rule("Total - paid = balance, on every bill", "select source_row from bills where total-paid <> balance", "select count(*) from bills")
    rule("Total - received = balance, on every catering invoice", "select source_row from catering where total-received <> balance", "select count(*) from catering")
    rule("Sales columns add up (gross - discounts - loyalty = net; net + GST = billed; cash + UPI + card + credit = billed)",
         """select source_row from sales where gross_sales-discounts-loyalty <> net_sales or net_sales+gst <> total_billed
            or cash+upi+card+on_credit <> total_billed""", "select count(*) from sales")

    # Each bank balance follows the last
    run, good, bad = OPENING, 0, []
    for r in bank_rows:  # (source_row, money_out, money_in, balance)
        run += r[2] - r[1]
        if run == r[3]:
            good += 1
        else:
            bad.append(f"bank row {r[0]}: balance {r[3]}, expected {run}")
            run = r[3]
    g.add("Each bank balance follows the last", good, len(bank_rows), bad)

    # Each cash deposit is explained by cash of the days since the previous deposit
    sums = lambda sql: {(o, d): v for o, d, v in c.execute(sql).fetchall()}
    day_cash = sums("select outlet, date, sum(cash) from sales group by all")
    till = sums("select outlet, date, sum(cash_diff) from till_variance group by all")
    petty = sums("select outlet, date, sum(amount) from petty_cash group by all")
    last, good, bad = {}, 0, []
    deposits = c.execute("select outlet, date, sum(money_in) from bank where category='cash deposit' group by all order by 1, 2").fetchall()
    for outlet, d, paid in deposits:
        start = last.get(outlet, rules.DATA_START)  # the previous deposit day itself counts; the deposit day does not
        last[outlet] = d
        due = sum((day_cash.get((outlet, x), 0) + till.get((outlet, x), 0) - petty.get((outlet, x), 0)
                   for x in (start + dt.timedelta(i) for i in range((d - start).days))), Decimal(0))
        if due == paid:
            good += 1
        else:
            bad.append(f"{outlet} {d}: deposited {paid}, cash less petty cash {due}")
    g.add("Each cash deposit is explained by earlier days' cash", good, len(deposits), bad)

    g.same("Vendor bills paid = bank payments", amount("select sum(paid) from bills"), amount("select sum(money_out) from bank where category='vendor payment'"))
    g.same("Catering received = bank credits", amount("select sum(received) from catering"), amount("select sum(money_in) from bank where category='catering receipt'"))
    return g


# ---- the build ---------------------------------------------------------------------------------

def build(workbook, out_path) -> list[str]:
    """workbook is a path or an already loaded openpyxl workbook (data_only). Returns the gate lines."""
    out = Path(out_path)
    out.unlink(missing_ok=True)
    try:
        wb = workbook if isinstance(workbook, openpyxl.Workbook) else openpyxl.load_workbook(workbook, data_only=True)
        c = duckdb.connect(str(out))
        try:
            lines = _build(c, wb)
        finally:
            c.close()
    except Exception as e:
        out.unlink(missing_ok=True)
        if isinstance(e, GateError):
            raise
        raise GateError(f"Could not read the workbook: {type(e).__name__}: {e}") from e
    return lines


def _build(c, wb) -> list[str]:
    issues = []
    issue = lambda kind, row, detail: issues.append((kind, row["_s"], row["_r"], str(detail)))

    def table(name, cols, data):
        c.execute(f"create table {name} ({cols})")
        if data:  # through a CSV file: duckdb is very slow at binding Python values one by one
            with tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / "t.csv"
                with open(path, "w", newline="", encoding="utf-8") as f:
                    csv.writer(f).writerows([["\\N" if x is None else str(x).lower() if isinstance(x, bool) else x for x in r] for r in data])
                c.execute(f"copy {name} from '{path.as_posix()}' (header false, nullstr '\\N')")

    # Outlets, vendors
    O, V = rows(wb, "Outlets"), rows(wb, "Vendors")
    vendor_name = {v["Vendor ID"]: v["Vendor name"] for v in V}
    credit = {v["Vendor ID"]: int(v["Credit days"]) for v in V}
    code = {o["Outlet code"]: o["Outlet"] for o in O}
    names = {o["Outlet"] for o in O}
    table("outlets", "outlet_code varchar primary key,outlet varchar unique,swiggy_id varchar,zomato_id varchar,upi_mid varchar,card_mid varchar,manager varchar,cashiers varchar",
          [(o["Outlet code"], o["Outlet"], o["Swiggy restaurant ID"], o["Zomato restaurant ID"], o["UPI MID"], o["Card MID"], o["Outlet manager"], o["Cashiers"]) for o in O])
    table("vendors", "vendor_id varchar primary key,vendor_name varchar,category varchar,status varchar,credit_days int",
          [(v["Vendor ID"], v["Vendor name"], v["Category"], v["Status"], int(v["Credit days"])) for v in V])

    def outlet(r, col="Outlet"):
        x = r[col]
        if x in names:
            return x
        if x in code:
            issue("outlet code instead of name", r, x)
            return code[x]
        if x in rules.OUTLET_TYPOS:
            issue("outlet name misspelled", r, x)
            return rules.OUTLET_TYPOS[x]
        stop(r, f"unknown outlet '{x}'")

    # Sales
    S = rows(wb, "Daily sales")
    sales_outlet = {s["_r"]: outlet(s) for s in S}
    table("sales", f"source_row int primary key,date date,month varchar,day_name varchar,outlet varchar,channel varchar,orders int,gross_sales {MONEY},discounts {MONEY},loyalty {MONEY},net_sales {MONEY},gst {MONEY},total_billed {MONEY},cash {MONEY},upi {MONEY},card {MONEY},on_credit {MONEY},commission {MONEY},gst_on_commission {MONEY},penalties {MONEY}",
          [(s["_r"], date(s, "Date"), month(date(s, "Date")), s["Day"], sales_outlet[s["_r"]], s["Channel"], int(s["Orders"]),
            *[money(s[k]) for k in ("Gross sales", "Discounts", "Loyalty redeemed", "Net sales", "GST @5%", "Total billed", "Cash", "UPI", "Card",
                                    "Collected by aggregator / on credit", "Aggregator commission", "GST on commission", "Penalties")]) for s in S])

    # Payouts: each one is tied to its own outlet and to the sales of its own dates
    by_platform_id = {}
    for o in O:
        by_platform_id[("Swiggy", o["Swiggy restaurant ID"])] = o["Outlet"]
        by_platform_id[("Zomato", o["Zomato restaurant ID"])] = o["Outlet"]
    pos = {(sales_outlet[s["_r"]], s["Channel"], date(s, "Date")): money(s["Net sales"]) for s in S}
    payouts = []
    for a in rows(wb, "Aggregator payouts"):
        o = by_platform_id.get((a["Aggregator"], str(a["Restaurant ID"])))
        if o is None:
            stop(a, f"unknown {a['Aggregator']} restaurant ID '{a['Restaurant ID']}'")
        f, t = date(a, "Period from"), date(a, "Period to")
        try:
            sales_for_dates = sum((pos[(o, a["Aggregator"], f + dt.timedelta(i))] for i in range((t - f).days + 1)), Decimal(0))
        except KeyError as e:
            stop(a, f"no sales row for {e.args[0]}")
        expected, received = money(a["Payout expected"]), money(a["Amount received"])
        shortfall = None if a["Status"].startswith("Pending") else expected - (received or Decimal(0))
        if a["Status"] in ("Not received", "Short received"):
            issue("payout " + a["Status"].lower(), a, shortfall)
        pd_ = date(a, "Payout date")
        payouts.append((a["_r"], a["Settlement ID"], a["Aggregator"], o, f, t, pd_, month(pd_), int(a["Orders"]),
                        *[money(a[k]) for k in ("Net order value", "Commission", "GST on commission (18%)", "Penalties", "Ads / promotions", "TDS 194-O")],
                        expected, received, shortfall, a["Status"], a["UTR"], a["Remarks"], sales_for_dates))
    table("payouts", f"source_row int primary key,settlement_id varchar,platform varchar,outlet varchar,period_from date,period_to date,payout_date date,payout_month varchar,orders int,order_value {MONEY},commission {MONEY},gst_on_commission {MONEY},penalties {MONEY},ads {MONEY},tds {MONEY},expected {MONEY},received {MONEY},shortfall {MONEY},status varchar,utr varchar,remarks varchar,pos_net_sales {MONEY}", payouts)

    # Bills
    P, bills = rows(wb, "Purchase invoices"), []
    for p in P:
        if p["Vendor ID"] not in vendor_name:
            stop(p, f"unknown vendor ID '{p['Vendor ID']}'")
        bd, du = date(p, "Invoice date"), date(p, "Due date")
        if isinstance(p["Invoice date"], str):
            issue("bill date stored as text", p, p["Invoice date"])
        if p["Vendor name (as on bill)"] != vendor_name[p["Vendor ID"]]:
            issue("vendor name differs from master", p, p["Vendor name (as on bill)"])
        if p["Vendor GSTIN"] is None:
            issue("vendor GSTIN missing", p, p["Vendor ID"])
        if p["Amount paid"] and p["Payment ref"] is None:
            issue("paid bill has no payment reference", p, p["Vendor invoice no"])
        balance, late = money(p["Balance due"]), (rules.TODAY - du).days
        bucket = ("settled" if balance == 0 else "not yet due" if late <= 0 else "1-30" if late <= 30 else
                  "31-60" if late <= 60 else "61-90" if late <= 90 else "90+")
        bills.append((p["_r"], str(p["Vendor invoice no"]), bd, month(bd), p["Vendor ID"], vendor_name[p["Vendor ID"]], p["Vendor name (as on bill)"], p["Bill to"],
                      p["Category"], p["Description"], money(p["Taxable value"]), money(p["Invoice total"]) - money(p["Taxable value"]), money(p["Invoice total"]), du,
                      money(p["Amount paid"]), balance, p["Payment status"], max(late, 0) if balance else 0, bucket, p["Payment ref"]))
    table("bills", f"source_row int primary key,bill_no varchar,bill_date date,month varchar,vendor_id varchar,vendor_name varchar,name_on_bill varchar,bill_to varchar,category varchar,description varchar,taxable {MONEY},gst {MONEY},total {MONEY},due_date date,paid {MONEY},balance {MONEY},status varchar,days_overdue int,age_bucket varchar,payment_ref varchar", bills)

    # Catering
    C = rows(wb, "Catering invoices")
    table("catering", f"source_row int primary key,invoice_no varchar,invoice_date date,event_date date,month varchar,client varchar,outlet varchar,pax int,net {MONEY},total {MONEY},due_date date,received {MONEY},received_on date,balance {MONEY},status varchar,is_overdue boolean",
          [(x["_r"], x["Invoice no"], date(x, "Invoice date"), date(x, "Event date"), month(date(x, "Event date")), x["Client"], x["Billed by outlet"], int(x["Pax"]),
            money(x["Net"]), money(x["Invoice total"]), date(x, "Due date"), money(x["Amount received"]), date(x, "Received on"), money(x["Balance"]), x["Status"],
            bool(x["Balance"]) and date(x, "Due date") < rules.TODAY) for x in C])
    for x in C:
        if date(x, "Invoice date") > rules.TODAY:
            issue("invoice dated after period end", x, x["Invoice no"])

    # Petty cash, till variance
    K = rows(wb, "Petty cash")
    for k in K:
        if k["Paid to"] is None:
            issue("petty cash payee missing", k, k["Item"])
        if k["Bill available"] != "Yes":
            issue("petty cash without bill", k, k["Item"])
    table("petty_cash", f"source_row int primary key,date date,month varchar,outlet varchar,item varchar,paid_to varchar,amount {MONEY},has_bill boolean,cashier varchar",
          [(k["_r"], date(k, "Date"), month(date(k, "Date")), outlet(k), k["Item"], k["Paid to"], money(k["Amount"]), k["Bill available"] == "Yes", k["Paid by (cashier)"]) for k in K])
    U = rows(wb, "Cash-UPI variance")
    for u in U:
        if u["Cashier remarks"] is None:
            issue("variance without remark", u, u["Net difference"])
    table("till_variance", f"source_row int primary key,date date,month varchar,outlet varchar,cashier varchar,pos_cash {MONEY},pos_upi {MONEY},counted_cash {MONEY},app_upi {MONEY},cash_diff {MONEY},upi_diff {MONEY},net_diff {MONEY},remarks varchar",
          [(u["_r"], date(u, "Date"), month(date(u, "Date")), outlet(u), u["Cashier"],
            *[money(u[k]) for k in ("Cash as per POS", "UPI as per POS", "Cash counted at closing", "UPI as per payment app report", "Cash difference", "UPI difference", "Net difference")],
            u["Cashier remarks"]) for u in U])

    # Bank statement: sort every line into a category (architecture 3.4). Anything unknown stops the build.
    B = rows(wb, "Bank statement")[1:]  # the first row is the opening balance
    cashier_outlet = {n.strip().upper(): o["Outlet"] for o in O if o["Cashiers"] for n in o["Cashiers"].split(",")}
    mid_outlet = {o["UPI MID"]: o["Outlet"] for o in O if o["UPI MID"]} | {o["Card MID"]: o["Outlet"] for o in O if o["Card MID"]}
    bill_by_ref = {p["Payment ref"]: p["Vendor ID"] for p in P if p["Payment ref"]}
    paid_without_ref = [p for p in P if p["Amount paid"] and p["Payment ref"] is None]
    bank = []
    for b in B:
        n = b["Narration"]
        cat = outlet_ = cashier = vendor = None
        try:
            if x := re.match(r"MERCHANT SETTL (\d+)", n):
                cat, outlet_ = "card settlement", mid_outlet[x[1]]
            elif x := re.match(r"UPI SETTLEMENT MID (\w+)", n):
                cat, outlet_ = "upi settlement", mid_outlet[x[1]]
            elif n.startswith("NEFT CR-SWIGGY"):
                cat = "swiggy payout"
            elif n.startswith("NEFT CR-ZOMATO"):
                cat = "zomato payout"
            elif x := re.match(r"CASH DEPOSIT BY (\w+)", n):
                cat, cashier, outlet_ = "cash deposit", x[1].title(), cashier_outlet[x[1]]
            elif x := re.match(r"CASH DEP .* - (BLR\d\d)", n):
                cat, outlet_ = "cash deposit", code[x[1]]
            elif n.startswith("NEFT CR-"):
                cat = "catering receipt"
            elif n.startswith("BULK SALARY"):
                cat = "salaries"
            elif n.startswith("SI-RENT"):
                cat = "rent"
                outlet_ = next((y for y in names if y.upper() in n), "Central Kitchen" if "CK" in n else None)
            elif x := re.match(r"BILLPAY-BESCOM-(\w+)-", n):
                cat, outlet_ = "electricity", code[x[1]]
            elif n.startswith("GST CHALLAN"):
                cat = "gst"
            elif n.startswith("CHGS"):
                cat = "bank charges"
            elif re.match(r"(NEFT|IMPS|RTGS) DR-", n):
                cat, vendor = "vendor payment", bill_by_ref.get(b["Ref no"])
                if not vendor:  # no reference: shortened vendor name plus exact amount, and only one bill may fit
                    name = re.sub(r"^\w+ DR-", "", n)
                    found = [p for p in paid_without_ref if abs(p["Amount paid"] - b["Withdrawal (Dr)"]) < 0.01
                             and name.startswith(vendor_name[p["Vendor ID"]].upper()[:22])]
                    if len(found) != 1:
                        stop(b, f"vendor payment '{n}' fits {len(found)} bills, needs exactly 1")
                    vendor = found[0]["Vendor ID"]
        except KeyError as e:
            stop(b, f"unknown outlet, MID, cashier or code {e} in '{n}'")
        if not cat:
            stop(b, f"bank text '{n}' fits no category")
        bank.append((b["_r"], date(b, "Txn date"), month(date(b, "Txn date")), n, b["Ref no"], money(b["Withdrawal (Dr)"]) or Decimal(0),
                     money(b["Deposit (Cr)"]) or Decimal(0), money(b["Balance"]), cat, outlet_, cashier, vendor))
    table("bank", f"source_row int primary key,date date,month varchar,narration varchar,ref_no varchar,money_out {MONEY},money_in {MONEY},balance {MONEY},category varchar,outlet varchar,cashier varchar,vendor_id varchar", bank)
    table("data_issues", "issue varchar,sheet varchar,source_row int,detail varchar", issues)
    table("bank_accounts", f"account varchar,bank varchar,branch varchar,account_no varchar,ifsc varchar,type varchar,used_for varchar,opening_balance {MONEY}",
          [(a["Account"], a["Bank"], a["Branch"], a["Account no"], a["IFSC"], a["Type"], a["Used for"], money(a["Opening balance 1 Sep 2026"])) for a in rows(wb, "Bank accounts")])

    gate = run_gate(c, wb, [(r[0], r[5], r[6], r[7]) for r in bank], {2: "2026-09", 3: "2026-10", 4: "2026-11", 5: "%"})
    if gate.failed:
        raise GateError("The audit gate failed. Nothing was published.\n" + "\n".join(gate.failed))
    return [t for _, t in gate.lines]


def main():
    out = DATA / "new.duckdb"
    try:
        for line in build(DATA / "workbook.xlsx", out):
            print("ok  ", line)
    except GateError as e:
        print(e)
        sys.exit(1)
    print("Wrote", out)


if __name__ == "__main__":
    main()
