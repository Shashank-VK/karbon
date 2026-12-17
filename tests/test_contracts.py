import json
from decimal import Decimal

from conftest import SAMPLES
from karbon import db, fmt, rules
from karbon.contracts import ACCEPTS, Answer, Call


def test_format_round_trip():
    back = lambda s: Decimal(s.replace("₹", "").replace(",", ""))
    for table, col in (("sales", "net_sales"), ("bank", "balance"), ("bills", "total"), ("till_variance", "net_diff")):
        for r in db.q(f"select {col} v from {table}"):
            assert back(fmt.money(r["v"])) == r["v"]
    assert fmt.money("19165031.95") == "₹1,91,65,031.95"
    assert fmt.big("19165031.95") == "₹1,91,65,031.95 (₹1.92 crore)"
    assert fmt.big("2300066.65") == "₹23,00,066.65 (₹23.00 lakh)"
    assert fmt.count(0) == "0" and fmt.count(1234567) == "12,34,567" and fmt.money(-5) == "-₹5.00"


def test_rule_names_match_the_data():
    assert {r["outlet"] for r in db.q("select distinct outlet from sales")} == set(rules.OUTLETS)
    assert {r["channel"] for r in db.q("select distinct channel from sales")} == set(rules.CHANNELS)


def test_sample_plans_use_only_accepted_fields(sample_plans):
    assert set(sample_plans) == set(range(1, 36))
    for n, p in sample_plans.items():
        assert bool(p.calls) == (p.action == "answer"), n
        for c in p.calls:
            filled = {k for k, v in c if v and k != "tool"}
            assert filled <= ACCEPTS[c.tool], n
            if c.tool == "sql":
                names, _ = db.run(db._connection(), c.sql)
                assert len(names) == len(c.units), n


def test_sample_answers_fit():
    for a in json.loads((SAMPLES / "answers.json").read_text(encoding="utf-8")):
        a = Answer(**a)
        for p in a.parts:
            assert len(p.units) == len(p.columns) and all(len(r) == len(p.columns) for r in p.rows)


def test_database_is_read_only():
    for bad in ("delete from sales", "select * from read_csv('x.csv')", "set memory_limit='1GB'"):
        try:
            db.q(bad)
        except Exception:
            continue
        raise AssertionError(bad)
    assert Call(tool="cash").pay == ""
