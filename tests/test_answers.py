"""Tool answers against the raw workbook (oracle.py). Every expected number comes from oracle.py."""
from __future__ import annotations

import warnings
from decimal import Decimal, InvalidOperation

import pytest

import oracle
from karbon.contracts import Call

try:
    from karbon.tools import run_call
except ImportError:  # the main agent writes run_call later
    run_call = None

needs_tools = pytest.mark.skipif(run_call is None, reason="karbon.tools.run_call does not exist yet")


def parse_cell(text) -> Decimal | None:
    """Finished text such as '₹2,20,759.00', '55', '-₹2,650.00' or '12.32%' back to a number."""
    if text is None:
        return None
    s = str(text).replace("₹", "").replace(",", "").replace("%", "").replace("−", "-").strip()
    try:
        return Decimal(s)
    except InvalidOperation:
        return None


def numbers_in(result) -> list[Decimal]:
    nums = [v.value for v in result.values.values()]
    for row in list(result.rows) + [result.total]:
        nums += [n for n in (parse_cell(c) for c in row) if n is not None]
    return nums


def check_call(result, exp: dict, label: str, bulk: bool = False) -> list[str]:
    """Compare one Result with one oracle expectation. Returns a list of problems (empty when it matches)."""
    bad: list[str] = []
    if result.status != exp["status"]:
        return [f"{label}: status {result.status!r}, expected {exp['status']!r}"]
    if result.status == "no_rows":
        return bad if not result.values else [f"{label}: no_rows but has values"]
    if result.check.status == "failed":
        bad.append(f"{label}: second check failed")
    pending = exp.get("has_pending")
    for name, want in exp["values"].items():
        if pending and name.split(":")[0] not in ("received", "shortfall"):
            continue  # whether pending payouts count in expected and order value is not fixed by the contract
        got = result.values.get(name)
        if got is None:
            if want != 0:
                bad.append(f"{label}: missing value {name} (expected {want})")
        elif not oracle.same(name, want, got.value):
            bad.append(f"{label}: {name} is {got.value}, expected {want}")
    for name, want in exp["soft"].items():
        got = result.values.get(name)
        if got is not None:
            if not oracle.same(name, want, got.value):
                bad.append(f"{label}: {name} is {got.value}, expected {want}")
        elif not bulk and not any(oracle.same(name, want, n) for n in numbers_in(result)) and want != 0:
            warnings.warn(f"{label}: {name} = {want} not found in the result (name not fixed by the contract)")
    if exp.get("table"):
        bad += check_table(result, exp["table"], label)
    return bad


def check_table(result, t: dict, label: str) -> list[str]:
    bad = []
    if result.total_rows != len(result.rows):
        bad.append(f"{label}: total_rows {result.total_rows} but {len(result.rows)} rows shown")
    cells = [[parse_cell(c) for c in row] for row in result.rows]
    if t["kind"] == "issues":
        for n in t["numbers"]:
            if not any(Decimal(n) in row for row in cells):
                bad.append(f"{label}: count {n} is not in the table")
        counts = [i for i, u in enumerate(result.units) if u == "count"]
        if not counts or sum((r[counts[-1]] or 0) for r in cells) != t["total"]:
            bad.append(f"{label}: the counts do not add up to {t['total']}")
        return bad
    if len(result.columns) != len(t["columns"]):
        return bad + [f"{label}: {len(result.columns)} columns, expected {len(t['columns'])}"]
    ref = t["rows"][0]
    is_num = [isinstance(x, Decimal) for x in ref]

    def norm(row):  # numbers compare by value (2650.0 equals 2650.00), text exactly
        return tuple(format(x.normalize(), "f") if isinstance(x, Decimal) else str(x) for x in row)

    got_k = sorted(norm(tuple(n if num else c for c, n, num in zip(row, nums, is_num)))
                   for row, nums in zip(result.rows, cells))
    exp_k = sorted(norm(r) for r in t["rows"])
    if got_k != exp_k:
        diff = [r for r in exp_k if r not in got_k][:3]
        bad.append(f"{label}: table differs; rows missing or wrong, for example {diff}")
    return bad


def run(q, call: dict):
    return run_call(q, Call(**call), "")


# --- oracle against architecture section 11: no tools needed -------------------------------

D = Decimal


def test_oracle_matches_section_11():
    a = oracle.answers()
    v = lambda n, i=0: a[n][i]["values"]
    want = [
        ("1 received", v(1)["received"], D("2300066.65")), ("1 expected", v(1)["expected"], D("2420192.77")),
        ("1 shortfall", v(1)["shortfall"], D("120126.12")), ("1 order value", v(1)["order_value"], D("3227579.00")),
        ("1 pos", a[1][0]["soft"]["pos_net_sales"], D("3227579.00")),
        ("2 vendors", v(2)["vendors"], 41), ("2 bills", v(2)["bills"], 68), ("2 balance", v(2)["balance"], D("4211215.50")),
        ("3 best outlet", v(3)["net_sales:Koramangala"], D("2401319.00")),
        ("4 Whitefield", v(4)["shortfall:Whitefield"], D("64964.27")), ("4 Malleshwaram", v(4)["shortfall:Malleshwaram"], D("55161.85")),
        ("5 vendors", v(5)["vendors"], 31), ("5 bills", v(5)["bills"], 39), ("5 balance", v(5)["balance"], D("1860082.70")),
        ("5 cash now", v(5, 1)["balance_now"], D("19165031.95")), ("5 cash after", v(5, 1)["balance_after"], D("17304949.25")),
        ("5 cash after week", oracle.cash_tool("overdue_and_week")["values"]["balance_after"], D("16354374.05")),
        ("5 due this week", oracle.cash_tool("overdue_and_week")["values"]["to_pay"] - v(5, 1)["to_pay"], D("950575.20")),
        ("6 received", v(6)["received"], D("2157094.89")), ("6 expected", v(6)["expected"], D("2160244.89")), ("6 short", v(6)["shortfall"], D("3150.00")),
        ("7 Koramangala Oct", v(7)["net_sales"], D("2910851.00")),
        ("8 Indiranagar", v(8)["net_sales:Indiranagar"], D("2733391.00")), ("8 difference", v(8)["difference"], D("177460.00")),
        ("9 daily average", oracle.q2(a[9][0]["soft"]["daily_average"]), D("500462.85")),
        ("10 weekend", oracle.q2(a[10][0]["soft"]["daily_average:weekend"]), D("564417.58")),
        ("10 weekday", oracle.q2(a[10][0]["soft"]["daily_average:weekday"]), D("474880.95")),
        ("11 Manju", a[11][0]["table"]["rows"][1][1], D("220759.00")), ("11 not named", a[11][0]["table"]["rows"][0][1], D("1307265.00")),
        ("12 electricity", v(12)["electricity"], D("422231.00")), ("13 rent", v(13)["rent"], D("1845000.00")),
        ("14 petty cash", v(14)["petty_cash"], D("110770.00")), ("14 top item", a[14][1]["table"]["rows"][0][1], D("19980.00")),
        ("15 owed", v(15)["owed"], D("1420172.60")),
        ("15 overdue", a[15][0]["soft"]["catering_overdue"], D("447156.50")), ("15 overdue count", oracle.receivables_tool("catering", True)["values"]["invoices"], 7),
        ("16 Swiggy", a[16][0]["table"]["rows"][0][1], D("685504.60")), ("16 Zomato", a[16][0]["table"]["rows"][1][1], D("541147.00")),
        ("17 not received", a[17][0]["soft"]["not_received"], D("118926.12")), ("17 pending", a[17][0]["soft"]["pending"], D("999246.99")),
        ("17 pending count", a[17][0]["soft"]["pending_count"], 16),
        ("18 card sold", v(18)["card_sales"], D("4319540.39")), ("18 card received", v(18, 1)["card_received"], D("4241788.76")),
        ("18 difference", v(18)["card_sales"] - v(18, 1)["card_received"], D("77751.63")),
        ("19 Koramangala", a[19][0]["table"]["rows"][0][1], D("-2650.00")),
        ("19 all outlets", sum(r[1] for r in a[19][0]["table"]["rows"]), D("-12370.00")),
        ("20 vendors", v(20)["vendors"], 5), ("20 balance", v(20)["balance"], D("418147.60")),
        ("21 Dine-in", v(21)["net_sales:Dine-in"], D("19066155.00")),
        ("22 September", v(22)["net_sales:2026-09"], D("14578649.00")), ("22 October", v(22)["net_sales:2026-10"], D("16375119.00")),
        ("22 growth", oracle.q2(a[22][0]["soft"]["growth"]), D("12.32")),
        ("24 balance", v(24)["balance"], D("153980.00")), ("24 vendors", v(24)["vendors"], 3),
        ("25 received", v(25)["received"], D("6250597.25")), ("25 short", v(25)["shortfall"], D("8910.00")),
        ("26 received", v(26)["received"], D("1976113.43")),
        ("26 bank credits", Decimal(sum(1 for b in oracle.load()["bank"] if b["category"] == "swiggy payout" and b["month"] == "2026-09")), 32),
        ("29 in tills", v(29)["in_tills"], D("165295.00")),
        ("30 days", v(30)["days_with_wrong_method"], 84),
        ("31 total", sum(r[1] for r in a[31][0]["table"]["rows"]), D("51900.00")),
        ("31 Zomato", a[31][0]["table"]["rows"][0][1], D("30350.00")),
        ("32 total", sum(r[1] for r in a[32][0]["table"]["rows"]), D("10793153.30")),
        ("32 kitchen", a[32][0]["table"]["rows"][0][1], D("3685675.70")), ("32 canteen", a[32][0]["table"]["rows"][1][1], D("1595842.00")),
    ]
    wrong = [f"{n}: oracle {got}, section 11 {exp}" for n, got, exp in want if Decimal(got) != Decimal(exp)]
    assert not wrong, "\n".join(wrong)


def test_oracle_urgency_groups():
    """Architecture 4: 39 overdue, 4 due today, 6 later this week, 19 later. 'This week' includes today."""
    got = {g: oracle.payables_tool(due_group=g)["values"] for g in ("overdue", "due_today", "due_this_week", "later")}
    assert [(int(x["bills"]), x["balance"]) for x in got.values()] == [
        (39, D("1860082.70")), (4, D("369544.90")), (10, D("950575.20")), (19, D("1400557.60"))]


# --- tools against the oracle -------------------------------------------------------------

@needs_tools
@pytest.mark.parametrize("n", sorted(oracle.answers()))
def test_sample_plan(q, n):
    plan = oracle.load_plans()[str(n)]
    problems = []
    for i, (call, exp) in enumerate(zip(plan["calls"], oracle.answers()[n]), start=1):
        problems += check_call(run(q, call), exp, f"question {n} call {i} ({call['tool']})")
    assert not problems, "\n".join(problems)


@needs_tools
@pytest.mark.parametrize("n", sorted(oracle.EXTRA))
def test_extra_question(q, n):
    """The ten extra questions: tool numbers (the empty one must say no_rows)."""
    problems = []
    for i, (call, exp) in enumerate(zip(oracle.EXTRA[n]["calls"], oracle.extra_answers().get(n, [])), start=1):
        problems += check_call(run(q, call), exp, f"extra {n} call {i} ({call['tool']})")
    assert not problems, "\n".join(problems)
