"""payouts, payables and receivables against the exact answers in architecture.md section 11."""
from decimal import Decimal as D

import pytest

from karbon.contracts import Call
from karbon.tools import payables, payouts, receivables

TOOLS = {"payouts": payouts, "payables": payables, "receivables": receivables}


def ask(q, plans, n, i=0):
    call = plans[n].calls[i]
    return TOOLS[call.tool].run(q, call)


def val(r, name):
    return r.values[name].value


def test_q1_zomato_october(q, sample_plans):
    r = ask(q, sample_plans, 1)
    assert r.status == "ok" and r.check.status == "passed"
    assert val(r, "received") == D("2300066.65") and val(r, "expected") == D("2420192.77")
    assert val(r, "order_value") == D("3227579.00") and val(r, "shortfall") == D("120126.12")
    assert r.headline.startswith("Zomato paid ₹23,00,066.65 (₹23.00 lakh) in October 2026.")
    assert ["Order value, sales of 21 Sep 2026 to 25 Oct 2026", "₹32,27,579.00"] in r.rows
    assert r.total == ["Short by", "₹1,20,126.12"]
    assert any("matches POS" in n for n in r.notes)
    assert any("₹28,83,611.00" in n for n in r.notes)
    assert "38 Zomato credits" in r.check.text
    assert len(r.actions) == 3 and "Whitefield ₹63,764.27" in r.actions[0] and "Malleshwaram ₹55,161.85" in r.actions[1]


def test_q4_biggest_gap_by_outlet(q, sample_plans):
    r = ask(q, sample_plans, 4)
    assert r.headline.startswith("Biggest gap: Whitefield, ₹64,964.27 short")
    assert "Then Malleshwaram, ₹55,161.85." in r.headline and "6 outlets have no gap." in r.headline
    assert r.rows[0][0] == "Whitefield" and len(r.rows) == 8
    assert val(r, "shortfall:Whitefield") == D("64964.27") and val(r, "shortfall:Koramangala") == 0


def test_q6_swiggy_october(q, sample_plans):
    r = ask(q, sample_plans, 6)
    assert val(r, "received") == D("2157094.89") and val(r, "expected") == D("2160244.89")
    assert val(r, "shortfall") == D("3150.00")
    assert len(r.actions) == 1 and "HSR Layout" in r.actions[0] and "row 116" in r.actions[0]


def test_q25_swiggy_everything(q, sample_plans):
    r = ask(q, sample_plans, 25)
    assert val(r, "received") == D("6250597.25") and val(r, "shortfall") == D("8910.00")
    assert val(r, "pending") == D("526560.12")
    assert "on 5 payouts" in r.headline and "pending, not due yet" in r.headline
    assert ["Pending, not due yet", "₹5,26,560.12"] in r.rows
    assert "missing" not in " ".join([r.headline, *r.notes, *r.actions]).lower()


def test_q26_swiggy_september(q, sample_plans):
    r = ask(q, sample_plans, 26)
    assert val(r, "received") == D("1976113.43") and "32 Swiggy credits" in r.check.text


def test_payouts_no_rows(q):
    r = payouts.run(q, Call(tool="payouts", channels=["Dine-in"]))
    assert r.status == "no_rows" and "No records match" in r.headline and "₹" not in r.headline


def test_q2_q27_unpaid_by_urgency(q, sample_plans):
    for n in (2, 27):
        r = ask(q, sample_plans, n)
        assert r.headline == "We owe 41 vendors for 68 bills: ₹42,11,215.50 (₹42.11 lakh). Late the longest: Srinivasa Beverages Co., ₹31,051.80."
        assert val(r, "balance") == D("4211215.50") and val(r, "overdue") == D("1860082.70")
        assert r.total_rows == 68 and len(r.rows) == 68
        assert "Pay the 4 bills due today first, ₹3,69,544.90" in r.actions[0]  # the user's rule: due today, then late
        assert r.actions[1] == "Then the late bills, oldest first: Srinivasa Beverages Co. bill 536, ₹31,051.80, 89 days late."
        assert any("₹18,60,082.70" in x and "39 bills" in x for x in r.notes)
        assert r.check.status == "passed"


def test_q5_overdue_vendors(q, sample_plans):
    r = ask(q, sample_plans, 5)
    assert val(r, "vendors") == 31 and val(r, "bills") == 39 and val(r, "balance") == D("1860082.70")


def test_q20_green_valley(q, sample_plans):
    r = ask(q, sample_plans, 20)
    assert val(r, "vendors") == 5 and val(r, "balance") == D("418147.60")
    assert len(r.rows) == 5 and all("Green Valley" in row[0] for row in r.rows)


def test_q24_vegetables(q, sample_plans):
    r = ask(q, sample_plans, 24)
    assert val(r, "balance") == D("153980.00") and val(r, "vendors") == 3 and val(r, "overdue") == D("11500.00")


def test_due_this_week_includes_today(q):
    r = payables.run(q, Call(tool="payables", due_group="due_this_week"))
    assert val(r, "bills") == 10 and val(r, "balance") == D("950575.20")


def test_vendor_spelling_and_close_names(q):
    r = payables.run(q, Call(tool="payables", vendor_text="shri lakshmi poultry"))
    assert r.status == "ok" and r.entities == ["Sri Lakshmi Poultry Farms Traders"]
    r = payables.run(q, Call(tool="payables", vendor_text="grean valy"))
    assert r.status == "no_rows" and "Green Valley Beverages" in r.notes[0] and not r.values
    r = payables.run(q, Call(tool="payables", vendor_text="Zzzqx"))
    assert r.status == "no_rows" and "₹" not in r.headline


def test_q15_catering(q, sample_plans):
    r = ask(q, sample_plans, 15)
    assert val(r, "owed") == D("1420172.60") and val(r, "overdue") == D("447156.50")
    assert "on 7 invoices" in r.headline and r.check.status == "passed"


def test_q17_payouts_not_received(q, sample_plans):
    r = ask(q, sample_plans, 17)
    assert val(r, "not_received") == D("118926.12") and val(r, "pending") == D("999246.99")
    assert "Not received: 2 payouts from Zomato" in r.headline and "16 payouts" in r.headline
    assert "pending, not late" in r.headline
    r = receivables.run(q, Call(tool="receivables", owed_by="aggregator", overdue_only=True))
    assert val(r, "pending") == 0 and all(row[3] != "Not due yet" for row in r.rows)


@pytest.mark.parametrize("call,change", [
    (Call(tool="payouts", months=["2026-09"], channels=["Swiggy"]),
     "update bank set money_in = money_in + 1 where narration like '%UTIB260909000000%'"),
    (Call(tool="payables"), "update bills set paid = paid + 1 where source_row = (select min(source_row) from bills where balance > 0)"),
    (Call(tool="receivables", owed_by="catering"),
     "update catering set received = received + 1 where source_row = (select min(source_row) from catering where balance > 0)"),
])
def test_broken_check_sends_no_number(broken_q, call, change):
    r = TOOLS[call.tool].run(broken_q(change), call)
    assert r.status == "check_failed" and r.check.status == "failed"
    assert not (r.columns or r.rows or r.total or r.actions or r.notes or r.values or r.proof)
    assert "₹" not in r.headline + r.check.text + r.source
