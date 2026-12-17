"""Tests for sales, cash, cash_trail and sales_to_bank: exact values from architecture section 11."""
import re
from datetime import date, timedelta
from decimal import Decimal as D

import pytest

from karbon import fmt
from karbon.contracts import Call
from karbon.tools import cash, sales, sales_to_bank


def v(res, name):
    return res.values[name].value


def no_numbers(res):
    """A failed check sends no number, table, value or proof anywhere."""
    assert res.status == "check_failed" and res.check.status == "failed"
    assert not (res.columns or res.rows or res.total or res.actions or res.notes or res.values or res.proof)
    assert res.total_rows == 0
    assert not re.search(r"\d|₹", res.headline + res.check.text + res.source)


# ---- sales ----
def test_q3_best_outlet_last_month(q):
    r = sales.run(q, Call(tool="sales", months=["2026-11"], group_by="outlet", measure="total"))
    assert r.status == "ok" and r.check.status == "passed"
    assert r.headline == ("Koramangala did best in November 2026: ₹24,01,319.00 (₹24.01 lakh) in net sales. "
                          "Lowest: Electronic City, ₹8,74,074.00 (₹8.74 lakh).")
    assert v(r, "net_sales:Koramangala") == D("2401319.00") and r.entities[0] == "Koramangala"


def test_lowest_outlet_is_named_and_matches_the_workbook(q):
    import oracle
    for month in ("2026-09", "2026-10", "2026-11"):
        want = oracle.sales_tool(months=[month], group_by="outlet")["values"]
        amount, name = min((x, k.split(":")[1]) for k, x in want.items() if ":" in k)
        r = sales.run(q, Call(tool="sales", months=[month], group_by="outlet", measure="total"))
        assert f"Lowest: {name}, {fmt.big(amount)}." in r.headline
    assert r.total_rows == 8 and r.proof[0].rows[0][0].isdigit()
    assert D(r.proof[0].total) == v(r, "net_sales") and len(r.proof[0].rows) == q("select count(*) n from sales where month = '2026-11'")[0]["n"]


def test_q7_koramangala_october(q):
    r = sales.run(q, Call(tool="sales", months=["2026-10"], outlets=["Koramangala"], measure="total"))
    assert v(r, "net_sales") == D("2910851.00")
    assert "₹29,10,851.00" in r.headline and "Koramangala" in r.headline


def test_q8_compare_two_outlets(q):
    r = sales.run(q, Call(tool="sales", months=["2026-10"], outlets=["Koramangala", "Indiranagar"], group_by="outlet", measure="total"))
    assert v(r, "net_sales:Koramangala") == D("2910851.00") and v(r, "net_sales:Indiranagar") == D("2733391.00")
    assert v(r, "difference") == D("177460.00") and "₹1,77,460.00" in r.headline


def test_q9_average_per_day(q):
    r = sales.run(q, Call(tool="sales", measure="daily_average"))
    assert v(r, "daily_average") == D("500462.85") and v(r, "days") == 91
    assert "₹5,00,462.85" in r.headline and "91 days" in r.headline
    assert len(r.proof[0].rows) == 2946


def test_q10_weekends_and_weekdays(q):
    r = sales.run(q, Call(tool="sales", group_by="weekpart", measure="daily_average"))
    assert v(r, "daily_average:Weekends") == D("564417.58") and v(r, "daily_average:Weekdays") == D("474880.95")
    assert r.rows[0][0] == "Weekends" and r.headline.startswith("Weekends had higher sales")


def test_q21_biggest_channel(q):
    r = sales.run(q, Call(tool="sales", group_by="channel", measure="total"))
    assert r.entities[0] == "Dine-in" and v(r, "net_sales:Dine-in") == D("19066155.00")


def test_q22_growth_september_to_october(q):
    r = sales.run(q, Call(tool="sales", months=["2026-09", "2026-10"], group_by="month", measure="growth"))
    assert v(r, "growth_percent") == D("12.32")
    assert v(r, "net_sales:2026-09") == D("14578649.00") and v(r, "net_sales:2026-10") == D("16375119.00")
    assert r.headline.startswith("Sales grew 12.32% from September 2026 to October 2026: ₹1,45,78,649.00")
    assert [x[0] for x in r.rows] == ["September 2026", "October 2026"] and r.rows[0][3] == "–"


def test_growth_default_group_and_one_month(q):
    r = sales.run(q, Call(tool="sales", months=["2026-10"], measure="growth"))
    assert [x[0] for x in r.rows] == ["September 2026", "October 2026"] and v(r, "growth_percent") == D("12.32")


def test_sales_by_day_totals_cover_everything(q):
    r = sales.run(q, Call(tool="sales", months=["2026-11"], group_by="day"))
    assert r.total_rows == 30 and r.rows[0][0] == "1 Nov 2026" and D(r.proof[0].total) == v(r, "net_sales")


def test_sales_no_rows(q):
    r = sales.run(q, Call(tool="sales", date_from="2027-01-01", date_to="2027-01-31"))
    assert r.status == "no_rows" and r.headline.startswith("No records match") and not r.values and "₹" not in r.headline


def test_sales_check_failed(broken_q):
    r = sales.run(broken_q("update sales set net_sales = net_sales + 1 where source_row = 2883"), Call(tool="sales", months=["2026-11"], group_by="outlet"))
    no_numbers(r)


# ---- cash ----
def test_q5_cash_after_paying_overdue(q):
    r = cash.run(q, Call(tool="cash", pay="overdue"))
    assert r.status == "ok" and r.check.status == "passed" and "₹45,00,000.00" in r.check.text
    assert v(r, "balance_now") == D("19165031.95") and v(r, "to_pay") == D("1860082.70") and v(r, "balance_after") == D("17304949.25")
    assert v(r, "due_this_week") == D("950575.20") and v(r, "balance_after_week") == D("16354374.05")
    assert r.headline == "If you pay overdue bills, cash goes from ₹1,91,65,031.95 (₹1.92 crore) to ₹1,73,04,949.25 (₹1.73 crore)."
    text = " ".join(r.notes)
    assert "₹9,50,575.20" in text and "₹1,63,54,374.05" in text and "₹32,40,000.00" in text and "₹18,45,000.00" in text and "₹9,99,246.99" in text
    assert text.count("Expected, not confirmed") == 4 and "1 Dec 2026" in text and "5 Dec 2026" in text
    assert r.proof[1].total == "1860082.70" and len(r.proof[1].rows) == 39


def test_cash_other_pay_choices(q):
    assert v(cash.run(q, Call(tool="cash", pay="overdue_and_week")), "balance_after") == D("16354374.05")
    r = cash.run(q, Call(tool="cash", pay="all"))
    assert v(r, "to_pay") == D("4211215.50") and v(r, "balance_after") == D("14953816.45")
    r = cash.run(q, Call(tool="cash"))
    assert v(r, "to_pay") == 0 and r.headline.startswith("The bank balance is ₹1,91,65,031.95")


def test_cash_check_failed(broken_q):
    no_numbers(cash.run(broken_q("update bank set money_in = money_in + 5 where source_row = 10"), Call(tool="cash", pay="overdue")))


def test_cash_no_rows(broken_q):
    assert cash.run(broken_q("delete from bank"), Call(tool="cash")).status == "no_rows"


# ---- cash_trail ----
def test_q29_cash_deposited(q):
    r = cash.run_trail(q, Call(tool="cash_trail"))
    assert r.status == "ok" and r.check.status == "passed"
    assert v(r, "cash_sales") == D("6977061.00") and v(r, "counting_difference") == D("-93087.00") and v(r, "petty_cash") == D("110770.00")
    assert v(r, "deposited") == D("6607909.00") and v(r, "in_tills") == D("165295.00")
    assert "exactly the cash of 29 Nov 2026 and 30 Nov 2026" in r.headline and r.total == ["Still in the tills", "₹1,65,295.00"]
    assert D(r.proof[3].total) == v(r, "deposited")


def test_cash_trail_one_outlet(q):
    r = cash.run_trail(q, Call(tool="cash_trail", outlets=["Koramangala"]))
    assert r.status == "ok" and r.entities == ["Koramangala"] and v(r, "deposited") == D("1115994.00")
    assert "exactly the cash of" in r.headline


def test_cash_trail_check_failed(broken_q):
    no_numbers(cash.run_trail(broken_q("update bank set money_in = money_in + 1 where ref_no = 'CSH112901'"), Call(tool="cash_trail")))


def test_cash_trail_no_rows(broken_q):
    assert cash.run_trail(broken_q("delete from sales"), Call(tool="cash_trail")).status == "no_rows"


# ---- sales_to_bank ----
def day_call(d):
    return Call(tool="sales_to_bank", date_from=d, date_to=d)


def test_q28_yesterdays_sales(q):
    r = sales_to_bank.run(q, day_call("2026-11-29"))
    assert r.status == "ok" and r.check.status == "passed"
    assert v(r, "billed") == D("612621.45") and v(r, "upi_received") == D("198491.67") and v(r, "card_received") == D("59651.18")
    t = {row[0]: row for row in r.rows}
    assert [row[0] for row in r.rows] == ["UPI", "Card", "Cash", "Swiggy", "Zomato", "Catering"]
    assert t["UPI"][1] == "₹1,97,341.67" and "₹1,98,491.67 arrived on 30 Nov 2026" in t["UPI"][2] and "extra ₹1,150.00" in t["UPI"][2]
    assert t["Card"][1] == "₹60,744.58" and "₹59,651.18 arrived on 30 Nov 2026" in t["Card"][2]
    assert t["Cash"][1] == "₹93,669.00" and t["Cash"][2] == "Not deposited yet."
    assert t["Swiggy"][1] == "₹1,11,599.25" and "2 Dec 2026" in t["Swiggy"][2]
    assert t["Zomato"][1] == "₹94,666.95" and "3 Dec 2026" in t["Zomato"][2]
    assert t["Catering"][1] == "₹54,600.00" and "due 16 Dec 2026" in t["Catering"][2]
    assert r.total == ["Total billed", "₹6,12,621.45", "Net sales ₹5,83,449.00 + GST ₹29,172.45"]


def test_sales_to_bank_works_for_every_day():
    from karbon import db
    start = date(2026, 9, 1)
    for i in range(90):
        r = sales_to_bank.run(db.q, day_call((start + timedelta(days=i)).isoformat()))
        assert r.status == "ok" and r.check.status == "passed", start + timedelta(days=i)
    r = sales_to_bank.run(db.q, day_call("2026-09-02"))  # an old day: the cash is in the bank and the payout is paid
    assert r.rows[2][2].startswith("Deposited on") and "paid on" in r.rows[3][2] + r.rows[4][2]


def test_sales_to_bank_last_day_not_arrived_yet(q):
    r = sales_to_bank.run(q, day_call("2026-11-30"))
    assert r.status == "ok" and r.check.status == "none" and "data ends" in r.headline
    assert "upi_received" not in r.values and r.rows[0][2].startswith("Not in the bank data yet")
    assert r.rows[3][2] == "Not in the payouts sheet yet."


def test_sales_to_bank_no_rows(q):
    assert sales_to_bank.run(q, day_call("2026-12-05")).status == "no_rows"


def test_sales_to_bank_check_failed(broken_q):
    no_numbers(sales_to_bank.run(broken_q("update bank set money_in = money_in + 1 where category = 'upi settlement' and date = '2026-11-30' and outlet = 'Koramangala'"), day_call("2026-11-29")))


def test_biggest_drop_by_outlet(q):
    r = sales.run(q, Call(tool="sales", months=["2026-10", "2026-11"], group_by="outlet", measure="growth"))
    assert "biggest fall was Koramangala, -₹5,09,532.00 (-17.50%)" in r.headline
    assert "24 Oct 2026, ₹7,52,522.00" in sales.run(q, Call(tool="sales", group_by="day")).headline
