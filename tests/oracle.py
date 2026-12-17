"""ORACLE: expected numbers worked out from the raw workbook, with no code from karbon/.

Only openpyxl, plain Python and Decimal. The workbook is read once.
Cleaning follows architecture 3.3. Dates and meanings follow architecture 4.
"""
from __future__ import annotations

import re
from datetime import date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from functools import cache
from pathlib import Path

import openpyxl

WORKBOOK = Path(__file__).resolve().parent.parent / "data" / "workbook.xlsx"
TODAY = date(2026, 11, 30)
WEEK_END = date(2026, 12, 6)
DATA_START, DATA_END = date(2026, 9, 1), date(2026, 11, 30)
ZERO = Decimal("0.00")
OUTLET_FIX = {"Indira Nagar": "Indiranagar", "Malleswaram": "Malleshwaram", "Kormangala": "Koramangala"}
OUTLETS = ["Indiranagar", "Koramangala", "HSR Layout", "Whitefield", "Jayanagar", "Electronic City", "JP Nagar", "Malleshwaram"]
CHANNELS = ["Dine-in", "Takeaway", "Swiggy", "Zomato", "Catering"]
MONTHS = ["2026-09", "2026-10", "2026-11"]


def dec(x) -> Decimal | None:
    """Float cell to exact two-place Decimal. Blank stays None."""
    if x is None or x == "":
        return None
    return Decimal(repr(float(x))).quantize(Decimal("0.01"), ROUND_HALF_UP)


def d0(x) -> Decimal:
    v = dec(x)
    return ZERO if v is None else v


def q2(x: Decimal) -> Decimal:
    return x.quantize(Decimal("0.01"), ROUND_HALF_UP)


def to_date(x) -> date | None:
    """Datetime cell or one of the three accepted text formats (day first)."""
    if x is None:
        return None
    if isinstance(x, datetime):
        return x.date()
    for fmt in ("%d-%m-%Y", "%d/%m/%y", "%d %b %Y"):
        try:
            return datetime.strptime(x.strip(), fmt).date()
        except ValueError:
            pass
    raise ValueError(f"unknown date {x!r}")


def outlet_name(x: str) -> str:
    return OUTLET_FIX.get(x, x)


def days_between(a: date, b: date):
    d = a
    while d <= b:
        yield d
        d += timedelta(days=1)


# ---------------------------------------------------------------- loading

def _sheet(wb, name):
    """Rows as tuples with the Excel row number first. Skips fully blank rows."""
    out = []
    for i, r in enumerate(wb[name].iter_rows(values_only=True), start=1):
        if i > 1 and any(c is not None for c in r):
            out.append((i,) + tuple(r))
    return out


@cache
def load() -> dict:
    wb = openpyxl.load_workbook(WORKBOOK, data_only=True)
    t: dict = {}
    # outlet master
    o = {}
    for r in _sheet(wb, "Outlets"):
        if r[2] == "Central Kitchen":
            continue
        o[r[2]] = dict(code=r[1], swiggy=r[6], zomato=r[7], upi_mid=r[8], card_mid=r[9],
                       cashiers=[c.strip() for c in (r[11] or "").split(",")])
    t["outlet"] = o
    code2out = {v["code"]: k for k, v in o.items()}
    cashier2out = {c: k for k, v in o.items() for c in v["cashiers"]}
    rid2out = {}
    for k, v in o.items():
        rid2out[("Swiggy", v["swiggy"])] = k
        rid2out[("Zomato", v["zomato"])] = k
    t["code2out"], t["cashier2out"] = code2out, cashier2out

    t["sales"] = [dict(row=r[0], date=to_date(r[1]), day=r[2], outlet=outlet_name(r[5]), channel=r[6],
                       orders=int(r[7]), gross=d0(r[8]), discounts=d0(r[9]), loyalty=d0(r[10]),
                       net=d0(r[11]), gst=d0(r[12]), billed=d0(r[13]), cash=d0(r[14]), upi=d0(r[15]),
                       card=d0(r[16]), on_credit=d0(r[17]), commission=d0(r[18]), gst_comm=d0(r[19]),
                       penalties=d0(r[20]))
                  for r in _sheet(wb, "Daily sales")]
    for s in t["sales"]:
        s["month"] = s["date"].strftime("%Y-%m")

    pay = []
    for r in _sheet(wb, "Aggregator payouts"):
        p = dict(row=r[0], id=r[1], platform=r[2], outlet=rid2out[(r[2], str(r[3]))], pfrom=to_date(r[4]),
                 pto=to_date(r[5]), orders=int(r[6]), order_value=d0(r[7]), commission=d0(r[8]),
                 gst_comm=d0(r[9]), penalties=d0(r[10]), ads=d0(r[11]), tds=d0(r[12]), expected=d0(r[13]),
                 pdate=to_date(r[14]), received=dec(r[15]), utr=r[16], status=r[18])
        p["month"] = p["pdate"].strftime("%Y-%m")
        p["pending"] = p["status"].startswith("Pending")
        # shortfall: empty if pending, else expected minus received (missing receipt = 0)
        p["shortfall"] = None if p["pending"] else p["expected"] - (p["received"] or ZERO)
        p["pos"] = sum((s["net"] for s in t["sales"] if s["outlet"] == p["outlet"] and s["channel"] == p["platform"]
                        and p["pfrom"] <= s["date"] <= p["pto"]), ZERO)
        pay.append(p)
    t["payouts"] = pay

    vend = {r[1]: dict(name=r[2], category=r[3], status=r[4], credit=int(r[7])) for r in _sheet(wb, "Vendors")}
    t["vendors"] = vend
    bills = []
    for r in _sheet(wb, "Purchase invoices"):
        b = dict(row=r[0], no=r[1], date=to_date(r[2]), vid=r[3], name_on_bill=r[4], bill_to=r[6],
                 category=r[7], total=d0(r[14]), due=to_date(r[15]), paid=d0(r[16]), balance=d0(r[17]),
                 status=r[18])
        b["vendor"] = vend[b["vid"]]["name"]
        b["group"] = ("settled" if b["balance"] == 0 else "overdue" if b["due"] < TODAY else
                      "due_today" if b["due"] == TODAY else "due_this_week" if b["due"] <= WEEK_END else "later")
        bills.append(b)
    t["bills"] = bills

    t["catering"] = [dict(row=r[0], no=r[1], client=r[4], outlet=r[5], total=d0(r[12]), due=to_date(r[14]),
                          received=d0(r[15]), balance=d0(r[17]), status=r[18]) for r in _sheet(wb, "Catering invoices")]
    for c in t["catering"]:
        c["overdue"] = c["balance"] > 0 and c["due"] < TODAY

    t["petty"] = [dict(row=r[0], date=to_date(r[1]), outlet=code2out.get(r[2]) or outlet_name(r[2]), item=r[3],
                       amount=d0(r[5]), cashier=r[7]) for r in _sheet(wb, "Petty cash")]
    t["till"] = [dict(row=r[0], date=to_date(r[1]), outlet=outlet_name(r[2]), cashier=r[3], cash_diff=d0(r[8]),
                      upi_diff=d0(r[9]), net_diff=d0(r[10])) for r in _sheet(wb, "Cash-UPI variance")]

    bank = []
    for r in _sheet(wb, "Bank statement"):
        n = r[3]
        if n == "OPENING BALANCE":
            continue
        b = dict(row=r[0], date=to_date(r[1]), narration=n, out=d0(r[5]), into=d0(r[6]), balance=dec(r[7]),
                 cashier=None, outlet=None, batch=None)
        if n.startswith("MERCHANT SETTL"):
            b["category"] = "card settlement"
            mid = n.split()[2]
            b["outlet"] = next(k for k, v in o.items() if v["card_mid"] == mid)
            b["batch"] = n.split()[-1]  # ddmm of the sales day
        elif n.startswith("UPI SETTLEMENT"):
            b["category"] = "upi settlement"
            b["outlet"] = next(k for k, v in o.items() if v["upi_mid"] == n.split()[3])
            b["batch"] = n.split()[-1]  # ddmmyy of the sales day
        elif n.startswith("NEFT CR-SWIGGY"):
            b["category"] = "swiggy payout"
        elif n.startswith("NEFT CR-ZOMATO"):
            b["category"] = "zomato payout"
        elif n.startswith("CASH DEP "):
            b["category"] = "cash deposit"
            b["outlet"] = code2out[n.rsplit("-", 1)[1].strip()]
        elif n.startswith("CASH DEPOSIT BY"):
            b["category"] = "cash deposit"
            b["cashier"] = n.split()[-1].title()
            b["outlet"] = cashier2out[b["cashier"]]
        elif n.startswith("BILLPAY-BESCOM"):
            b["category"] = "electricity"
        elif n.startswith("SI-RENT"):
            b["category"] = "rent"
        elif n.startswith("BULK SALARY"):
            b["category"] = "salary"
        elif n.startswith("GST CHALLAN"):
            b["category"] = "gst"
        elif n.startswith("CHGS"):
            b["category"] = "bank charges"
        elif n.startswith("NEFT CR"):
            b["category"] = "catering receipt"
        else:
            b["category"] = "vendor payment"
        b["month"] = b["date"].strftime("%Y-%m")
        bank.append(b)
    t["bank"] = bank
    return t


# ---------------------------------------------------------------- helpers

def V(**kw) -> dict:
    return {k: v for k, v in kw.items()}


def total(rows, key) -> Decimal:
    return sum((r[key] for r in rows), ZERO)


def window(months, date_from, date_to) -> tuple[date, date]:
    """First and last day covered by the filters, inside the data."""
    lo, hi = DATA_START, DATA_END
    if months:
        ms = sorted(months)
        lo = max(lo, date(int(ms[0][:4]), int(ms[0][5:]), 1))
        y, m = int(ms[-1][:4]), int(ms[-1][5:])
        hi = min(hi, (date(y + (m == 12), m % 12 + 1, 1) - timedelta(days=1)))
    if date_from:
        lo = max(lo, date.fromisoformat(date_from))
    if date_to:
        hi = min(hi, date.fromisoformat(date_to))
    return lo, hi


def pct(a: Decimal, b: Decimal) -> Decimal:
    return q2(a / b * 100)


# ---------------------------------------------------------------- tools

def sales_tool(months=(), date_from="", date_to="", outlets=(), channels=(), group_by="", measure="total") -> dict:
    """Returns {"status", "values", "soft", "rows": number of matching rows}."""
    lo, hi = window(months, date_from, date_to)
    rows = [s for s in load()["sales"]
            if (not months or s["month"] in months) and lo <= s["date"] <= hi
            and (not outlets or s["outlet"] in outlets) and (not channels or s["channel"] in channels)]
    if not rows:
        return dict(status="no_rows", values={}, soft={}, rows=0)
    key = {"": None, "outlet": lambda s: s["outlet"], "channel": lambda s: s["channel"], "month": lambda s: s["month"],
           "day": lambda s: s["date"].isoformat(), "weekpart": lambda s: "weekend" if s["date"].weekday() >= 5 else "weekday"}[group_by]
    groups: dict[str, list] = {}
    for s in rows:
        groups.setdefault(key(s) if key else "", []).append(s)
    values: dict[str, Decimal] = {}
    soft: dict[str, Decimal] = {}  # names not fixed by the contract: matched by number only
    in_window = sorted({s["date"] for s in rows})  # distinct sales dates inside the filters
    ndays = len(in_window)
    values["net_sales"] = total(rows, "net")
    if group_by:
        for g, rs in groups.items():  # the weekpart labels are not fixed by the contract, so those match by number
            (soft if group_by == "weekpart" else values)[f"net_sales:{g}"] = total(rs, "net")
    if group_by == "outlet" and len(groups) == 2 and len(outlets) == 2:
        a, b = (total(groups[x], "net") for x in outlets)
        values["difference"] = a - b
    if measure == "daily_average":
        soft["daily_average"] = values["net_sales"] / ndays
        if group_by == "weekpart":
            for g in groups:
                want = (lambda d: d.weekday() >= 5) if g == "weekend" else (lambda d: d.weekday() < 5)
                n = sum(1 for d in in_window if want(d))
                soft[f"daily_average:{g}"] = total(groups[g], "net") / n
    if measure == "growth" and group_by == "month" and len(groups) >= 2:
        ms = sorted(groups)
        soft["growth"] = (total(groups[ms[-1]], "net") - total(groups[ms[0]], "net")) / total(groups[ms[0]], "net") * 100
    return dict(status="ok", values=values, soft=soft, rows=len(rows), days=ndays)


def payouts_tool(months=(), date_from="", date_to="", outlets=(), channels=(), group_by="") -> dict:
    """Filters are on the payout date. Pending payouts have no receipt and no shortfall."""
    rows = [p for p in load()["payouts"]
            if (not months or p["month"] in months) and (not date_from or p["pdate"] >= date.fromisoformat(date_from))
            and (not date_to or p["pdate"] <= date.fromisoformat(date_to))
            and (not outlets or p["outlet"] in outlets) and (not channels or p["platform"] in channels)]
    if not rows:
        return dict(status="no_rows", values={}, soft={}, rows=0, has_pending=False)
    key = {"": None, "outlet": lambda p: p["outlet"], "channel": lambda p: p["platform"], "month": lambda p: p["month"]}[group_by]
    groups: dict[str, list] = {}
    for p in rows:
        groups.setdefault(key(p) if key else "", []).append(p)

    def nums(rs):
        done = [p for p in rs if not p["pending"]]  # expected and order value count settled payouts only
        ov, ex = total(done, "order_value"), total(done, "expected")
        return dict(order_value=ov, deductions=ov - ex, expected=ex,
                    received=sum((p["received"] or ZERO for p in rs), ZERO),
                    shortfall=sum((p["shortfall"] for p in done), ZERO))

    values = dict(nums(rows))
    soft = {"pos_net_sales": total([p for p in rows if not p["pending"]], "pos")}
    if group_by:
        for g, rs in groups.items():
            for k, v in nums(rs).items():
                values[f"{k}:{g}"] = v
    return dict(status="ok", values=values, soft=soft, rows=len(rows), has_pending=any(p["pending"] for p in rows))


SAME_WORD = {"shri": "sri", "shree": "sri", "laxmi": "lakshmi"}


def words(text: str) -> str:
    """Lower case, '&' as 'and'; whole words Sri/Shri/Shree and Laxmi/Lakshmi count as one spelling."""
    t = re.sub(r"\s+", " ", text.lower().replace("&", " and ")).strip()
    return " ".join(SAME_WORD.get(w, w) for w in t.split(" "))


def has_words(hay: str, need: str) -> bool:
    return need in hay


def payables_tool(vendor_text="", category="", bill_to="", due_group="") -> dict:
    """Unpaid bills (balance above zero) that match every filter."""
    vt = words(vendor_text)
    rows = [b for b in load()["bills"] if b["balance"] > 0
            and (not vt or has_words(words(b["vendor"]), vt)) and (not category or b["category"].lower() == category.lower())
            and (not bill_to or b["bill_to"].lower() == bill_to.lower()) and (not due_group or b["group"] == due_group
                                                                                      or (due_group == "due_this_week" and b["group"] == "due_today"))]
    if not rows:
        return dict(status="no_rows", values={}, soft={}, rows=0)
    values = dict(vendors=Decimal(len({b["vid"] for b in rows})), bills=Decimal(len(rows)), balance=total(rows, "balance"))
    soft = {}
    for v in {b["vendor"] for b in rows}:
        soft[f"balance:{v}"] = total([b for b in rows if b["vendor"] == v], "balance")
    return dict(status="ok", values=values, soft=soft, rows=len(rows))


def receivables_tool(owed_by="", overdue_only=False) -> dict:
    t = load()
    cat = [c for c in t["catering"] if c["balance"] > 0 and (not overdue_only or c["overdue"])]
    agg = [p for p in t["payouts"] if p["status"] != "Reconciled"]
    values: dict[str, Decimal] = {}
    soft: dict[str, Decimal] = {}
    if owed_by in ("catering", "both", ""):
        values["invoices"] = Decimal(len(cat))
        values["owed"] = total(cat, "balance")
        soft["catering_overdue"] = total([c for c in t["catering"] if c["overdue"]], "balance")
    if owed_by in ("aggregator", "both"):
        nr = [p for p in agg if p["status"] == "Not received"]
        sh = [p for p in agg if p["status"] == "Short received"]
        pe = [p for p in agg if p["pending"]]
        owed_agg = total(nr, "shortfall") + total(sh, "shortfall") + total(pe, "expected")
        values["payouts"] = Decimal(len(agg))
        values["owed"] = owed_agg + (values["owed"] if "owed" in values else ZERO)
        if owed_by == "both":
            values["invoices"] = Decimal(len(cat))
        soft.update(not_received=total(nr, "shortfall"), short=total(sh, "shortfall"), pending=total(pe, "expected"),
                    not_received_count=Decimal(len(nr)), pending_count=Decimal(len(pe)))
    return dict(status="ok", values=values, soft=soft)


def cash_tool(pay="") -> dict:
    t = load()
    now = t["bank"][-1]["balance"]
    unpaid = [b for b in t["bills"] if b["balance"] > 0]
    groups = {"none": (), "overdue": ("overdue",), "overdue_and_week": ("overdue", "due_today", "due_this_week"),
              "all": ("overdue", "due_today", "due_this_week", "later")}[pay or "none"]
    to_pay = total([b for b in unpaid if b["group"] in groups], "balance")
    return dict(status="ok", values=dict(balance_now=now, to_pay=to_pay, balance_after=now - to_pay), soft={})


def cash_trail_tool(outlets=()) -> dict:
    t = load()
    pick = lambda rs: [r for r in rs if not outlets or r["outlet"] in outlets]
    cash_sales = total(pick(t["sales"]), "cash")
    counting = total(pick(t["till"]), "cash_diff")
    petty = total(pick(t["petty"]), "amount")
    dep = total(pick([b for b in t["bank"] if b["category"] == "cash deposit"]), "into")
    return dict(status="ok", soft={}, values=dict(cash_sales=cash_sales, counting_difference=counting, petty_cash=petty,
                deposited=dep, in_tills=cash_sales + counting - petty - dep))


def sales_to_bank_tool(date_from="", date_to="") -> dict:
    """billed, upi_received, card_received for sales days in the range (bank credits are matched by the batch day)."""
    t = load()
    lo = date.fromisoformat(date_from) if date_from else DATA_START
    hi = date.fromisoformat(date_to) if date_to else DATA_END
    rows = [s for s in t["sales"] if lo <= s["date"] <= hi]
    if not rows:
        return dict(status="no_rows", values={}, soft={}, rows=0)

    def batch_day(b):
        x = b["batch"]
        return date(2026, int(x[2:4]), int(x[0:2]))

    upi = total([b for b in t["bank"] if b["category"] == "upi settlement" and lo <= batch_day(b) <= hi], "into")
    card = total([b for b in t["bank"] if b["category"] == "card settlement" and lo <= batch_day(b) <= hi], "into")
    # billed is soft: the contract does not say which sales channels it covers (here: all, with GST)
    soft = dict(billed=total(rows, "billed"), upi_sales=total(rows, "upi"), card_sales=total(rows, "card"))
    return dict(status="ok", soft=soft, rows=len(rows), values=dict(upi_received=upi, card_received=card))


# ---------------------------------------------------------------- SQL questions (rows or one row)

def sql_answer(n: int):
    """Expected result of each sql sample. Returns (rows, columns). One row means values by column name."""
    t = load()
    B, S = t["bank"], t["sales"]
    if n == 11:
        g: dict[str, Decimal] = {}
        c: dict[str, int] = {}
        for b in B:
            if b["category"] == "cash deposit" and b["month"] == "2026-10":
                k = b["cashier"] or "Not named"
                g[k] = g.get(k, ZERO) + b["into"]
                c[k] = c.get(k, 0) + 1
        return sorted(((k, g[k], Decimal(c[k])) for k in g), key=lambda r: -r[1]), ["cashier", "deposited", "deposits"]
    if n == 12:
        return [(total([b for b in B if b["category"] == "electricity" and b["month"] == "2026-10"], "out"),)], ["electricity"]
    if n == 13:
        return [(total([b for b in B if b["category"] == "rent" and b["month"] == "2026-11"], "out"),)], ["rent"]
    if n == "14a":
        return [(total(t["petty"], "amount"),)], ["petty_cash"]
    if n == "14b":
        g = {}
        for p in t["petty"]:
            g[p["item"]] = g.get(p["item"], ZERO) + p["amount"]
        return sorted(g.items(), key=lambda r: -r[1]), ["item", "spent"]
    if n == 16:
        g = {}
        for s in S:
            if s["month"] == "2026-11" and s["channel"] in ("Swiggy", "Zomato"):
                g[s["channel"]] = g.get(s["channel"], ZERO) + s["commission"]
        return sorted(g.items(), key=lambda r: -r[1]), ["channel", "commission"]
    if n == "18a":
        return [(total([s for s in S if s["date"] <= date(2026, 11, 29)], "card"),)], ["card_sales"]
    if n == "18b":
        return [(total([b for b in B if b["category"] == "card settlement"], "into"),)], ["card_received"]
    if n == 19:
        g = {}
        for r in t["till"]:
            a = g.setdefault(r["outlet"], [ZERO, ZERO, ZERO])
            a[0] += r["net_diff"]; a[1] += r["cash_diff"]; a[2] += r["upi_diff"]
        return sorted(((k, *v) for k, v in g.items()), key=lambda r: r[1]), ["outlet", "net_difference", "cash_difference", "upi_difference"]
    if n == 30:
        w = [r for r in t["till"] if r["net_diff"] == 0 and r["cash_diff"] != 0]
        return [(Decimal(len(w)), sum((abs(r["cash_diff"]) for r in w), ZERO))], ["days_with_wrong_method", "amount_moved"]
    if n == 31:
        g = {}
        for s in S:
            if s["penalties"] > 0:
                g[s["channel"]] = g.get(s["channel"], ZERO) + s["penalties"]
        return sorted(g.items(), key=lambda r: -r[1]), ["channel", "penalties"]
    if n == 32:
        g, c = {}, {}
        for b in t["bills"]:
            g[b["bill_to"]] = g.get(b["bill_to"], ZERO) + b["total"]
            c[b["bill_to"]] = c.get(b["bill_to"], 0) + 1
        return sorted(((k, g[k], Decimal(c[k])) for k in g), key=lambda r: -r[1]), ["bill_to", "purchases", "bills"]
    raise KeyError(n)


def issue_counts() -> dict[str, int]:
    """The data problems that can be counted straight from the workbook (architecture 3.3)."""
    wb = openpyxl.load_workbook(WORKBOOK, data_only=True)
    text_dates = sum(1 for r in list(wb["Purchase invoices"].iter_rows(values_only=True))[1:] if isinstance(r[1], str))
    bills = load()["bills"]
    bad_outlets = sum(1 for r in list(wb["Cash-UPI variance"].iter_rows(values_only=True))[1:] if r[1] in OUTLET_FIX)
    codes = sum(1 for r in list(wb["Petty cash"].iter_rows(values_only=True))[1:] if str(r[1]).startswith("BLR"))
    return {"text_dates": text_dates, "name_differences": sum(1 for b in bills if b["name_on_bill"] != b["vendor"]),
            "misspelled_outlets": bad_outlets, "petty_cash_codes": codes}


DATA_ISSUE_ROWS = 272  # architecture 3.1: rows in data_issues


# ---------------------------------------------------------------- one call -> expected numbers

APPROX = ("daily_average", "growth")  # names (before any ":") that are divisions: compare to 2 places
ABS = ("difference",)  # the sign depends on the order, so compare the size
SQL_KEYS = {11: [11], 12: [12], 13: [13], 14: ["14a", "14b"], 16: [16], 18: ["18a", "18b"], 19: [19], 23: ["23"],
            30: [30], 31: [31], 32: [32]}
COUNT_UNITS = ("count",)


def expect(call: dict, sql_key=None) -> dict:
    """Expected result of one call (a dict shaped like contracts.Call).

    Returns {"tool", "status", "values" (names fixed by the contract), "soft" (matched by number only),
             "table" (for sql with several rows) or None, "has_pending"}.
    """
    tool = call["tool"]
    args = {k: v for k, v in call.items() if k not in ("tool", "units", "sql") and v not in ("", [], False, None)}
    if tool == "sales":
        r = sales_tool(**{k: v for k, v in args.items() if k in
                          ("months", "date_from", "date_to", "outlets", "channels", "group_by", "measure")})
    elif tool == "payouts":
        r = payouts_tool(**{k: v for k, v in args.items() if k in
                            ("months", "date_from", "date_to", "outlets", "channels", "group_by")})
    elif tool == "payables":
        r = payables_tool(**{k: v for k, v in args.items() if k in ("vendor_text", "category", "bill_to", "due_group")})
    elif tool == "receivables":
        r = receivables_tool(**{k: v for k, v in args.items() if k in ("owed_by", "overdue_only")})
    elif tool == "cash":
        r = cash_tool(args.get("pay", ""))
    elif tool == "cash_trail":
        r = cash_trail_tool(args.get("outlets", ()))
    elif tool == "sales_to_bank":
        r = sales_to_bank_tool(args.get("date_from", ""), args.get("date_to", ""))
    elif tool == "sql":
        if sql_key == "23":
            return dict(tool="sql", status="ok", values={}, soft={}, has_pending=False,
                        table=dict(kind="issues", numbers=sorted(issue_counts().values()), column="found", total=DATA_ISSUE_ROWS))
        rows, cols = sql_answer(sql_key)
        if len(rows) == 1:
            return dict(tool="sql", status="ok", values=dict(zip(cols, rows[0])), soft={}, table=None, has_pending=False)
        return dict(tool="sql", status="ok", values={}, soft={}, has_pending=False,
                    table=dict(kind="exact", columns=cols, rows=[tuple(r) for r in rows], units=list(call.get("units") or [])))
    else:
        raise KeyError(tool)
    r.setdefault("has_pending", False)
    return dict(tool=tool, table=None, **{k: r[k] for k in ("status", "values", "soft", "has_pending")})


def load_plans() -> dict:
    import json
    return json.loads((Path(__file__).parent / "samples" / "plans.json").read_text(encoding="utf-8"))


# Extra questions (ids 36 to 45). Their plans are written here so the oracle can work out the numbers.
EXTRA = {
    36: dict(calls=[dict(tool="sales", months=["2026-11"], outlets=["JP Nagar"], measure="total")]),
    37: dict(calls=[dict(tool="sales", months=["2026-11"], outlets=["Jayanagar"], measure="total")]),
    38: dict(calls=[dict(tool="payables", vendor_text="Srinivasa Cleaning Supplies")]),
    39: dict(calls=[dict(tool="sales", date_from="2026-11-30", date_to="2026-12-06", measure="total")]),
    40: dict(calls=[dict(tool="sales", months=["2026-10"], outlets=["Electronic City"], channels=["Catering"], measure="total")]),
    41: dict(calls=[dict(tool="sales", months=["2026-11"], measure="total"), dict(tool="payables")]),
    42: dict(calls=[dict(tool="payouts", months=["2026-10"], channels=["Swiggy"], group_by="outlet")]),
    43: dict(action="refuse", calls=[]),
    44: dict(calls=[dict(tool="payables", category="Vegetables & Fruits", due_group="overdue")]),
    45: dict(calls=[dict(tool="sales", months=["2026-09"], channels=["Dine-in"], group_by="outlet", measure="total")]),
}


@cache
def answers() -> dict:
    """{question number: [expected for each call]} for the 32 answerable brief questions."""
    plans = load_plans()
    out = {}
    for k, p in plans.items():
        n = int(k)
        if p.get("action") == "refuse":
            continue
        keys = SQL_KEYS.get(n, [None] * len(p["calls"]))
        out[n] = [expect(c, keys[i] if i < len(keys) else None) for i, c in enumerate(p["calls"])]
    return out


def extra_answers() -> dict:
    return {n: [expect(c) for c in e["calls"]] for n, e in EXTRA.items() if e.get("calls")}


def same(name: str, want: Decimal, got) -> bool:
    """Exact compare. Divisions (APPROX) match to two places, ABS names match in size."""
    got = Decimal(got)
    if name.split(":")[0] in ABS:
        want, got = abs(want), abs(got)
    if name.split(":")[0] in APPROX:
        return q2(want) == q2(got)
    return want == got
