"""Thousands of filter combinations: tool numbers against oracle.py. Fixed random seed. Run: pytest -m slow tests/test_many.py"""
from __future__ import annotations

import random
from datetime import date, timedelta

import pytest

import oracle
from karbon.contracts import Call
from karbon.tools import run_call
from test_answers import check_call

try:
    from karbon.tools import run_call
except ImportError:
    run_call = None

pytestmark = [pytest.mark.slow, pytest.mark.skipif(run_call is None, reason="karbon.tools.run_call does not exist yet")]

N_SALES, N_PAYOUTS, N_PAYABLES = 2400, 1200, 900
MONTH_SETS = [[], ["2026-09"], ["2026-10"], ["2026-11"], ["2026-09", "2026-10"], ["2026-10", "2026-11"],
              ["2026-09", "2026-11"], ["2026-09", "2026-10", "2026-11"]]


def pick(rng, items, maxn):
    return rng.sample(items, rng.randint(0, maxn))


def rand_range(rng, last=date(2026, 11, 30)):
    """Empty, only a start, only an end, or both. Always inside the data."""
    a = date(2026, 9, 1) + timedelta(days=rng.randint(0, 90))
    b = a + timedelta(days=rng.randint(0, min(60, (last - a).days)))
    kind = rng.randint(0, 3)
    return ("", "") if kind == 0 else (a.isoformat(), "") if kind == 1 else ("", b.isoformat()) if kind == 2 else (a.isoformat(), b.isoformat())


def sales_combo(rng):
    c = dict(tool="sales", group_by=rng.choice(["", "outlet", "channel", "month", "day", "weekpart"]))
    if rng.random() < 0.6:
        c["months"] = rng.choice(MONTH_SETS)
    else:
        c["date_from"], c["date_to"] = rand_range(rng)
    c["outlets"] = pick(rng, oracle.OUTLETS, 3)
    c["channels"] = pick(rng, oracle.CHANNELS, 2)
    only_catering = set(c["channels"]) == {"Catering"}
    c["measure"] = "total"
    if not only_catering:  # catering sells on event days only, so "per day" is not fixed for it
        if c["group_by"] in ("", "weekpart") and rng.random() < 0.3:
            c["measure"] = "daily_average"
        if c["group_by"] == "month" and len(c.get("months", [])) >= 2 and rng.random() < 0.7:
            c["measure"] = "growth"
    return c


def payouts_combo(rng):
    c = dict(tool="payouts", group_by=rng.choice(["", "outlet", "channel", "month"]))
    r = rng.random()
    if r < 0.6:
        c["months"] = rng.choice(MONTH_SETS)
    elif r < 0.9:
        c["date_from"], c["date_to"] = rand_range(rng)
    else:  # reaches the pending payouts of December
        c["date_from"], c["date_to"] = "2026-11-15", rng.choice(["", "2026-12-31"])
    c["outlets"] = pick(rng, oracle.OUTLETS, 3)
    c["channels"] = pick(rng, oracle.CHANNELS[2:4], 1)
    return c


def payables_combo(rng):
    bills = oracle.load()["bills"]
    c = dict(tool="payables")
    if rng.random() < 0.4:
        c["category"] = rng.choice(sorted({b["category"] for b in bills}))
    if rng.random() < 0.4:
        c["bill_to"] = rng.choice(sorted({b["bill_to"] for b in bills}))
    if rng.random() < 0.4:
        c["due_group"] = rng.choice(["overdue", "due_today", "due_this_week", "later"])
    if rng.random() < 0.4:
        words = rng.choice(sorted({b["vendor"] for b in bills if b["balance"] > 0})).split()
        c["vendor_text"] = " ".join(words[:rng.randint(1, min(2, len(words)))])
        if rng.random() < 0.2:
            c["vendor_text"] = c["vendor_text"].upper()
        for a, b in (("Sri", "Shree"), ("Sri", "Shri"), ("Lakshmi", "Laxmi")):
            if rng.random() < 0.3:
                c["vendor_text"] = c["vendor_text"].replace(a, b)
        if rng.random() < 0.05:
            c["vendor_text"] = "Zzyzx"
    if rng.random() < 0.3:
        c["sort"] = rng.choice(["urgency", "amount"])
    return c


def combos(make, n, seed):
    rng = random.Random(seed)
    return [make(rng) for _ in range(n)]


def expect_for(c):
    c = dict(c)
    for k in ("sort",):
        c.pop(k, None)
    return oracle.expect(c)


def run_all(q, cs):
    problems, empty, seen = [], 0, set()
    for c in cs:
        key = repr(sorted(c.items()))
        if key in seen:
            continue
        seen.add(key)
        exp = expect_for(c)
        empty += exp["status"] == "no_rows"
        try:
            res = run_call(q, Call(**c), "")
        except Exception as e:  # a crash is a failure of that combination
            problems.append(f"{c}: raised {type(e).__name__}: {e}")
            continue
        problems += check_call(res, exp, str(c), bulk=True)
        if len(problems) > 15:
            break
    print(f"\n{len(seen)} combinations, {empty} empty")
    assert not problems, f"{len(problems)} problems, first ones:\n" + "\n".join(problems[:15])
    return len(seen), empty


def test_sales_combinations(q):
    n, empty = run_all(q, combos(sales_combo, N_SALES, 1130))
    assert empty > 0  # the generator must reach empty answers too


def test_payouts_combinations(q):
    n, empty = run_all(q, combos(payouts_combo, N_PAYOUTS, 2026))
    assert empty > 0


def test_payables_combinations(q):
    n, empty = run_all(q, combos(payables_combo, N_PAYABLES, 4521))
    assert empty > 0



def test_fully_paid_vendor_is_owed_nothing(q):
    """"We owe them nothing" is a better answer than "no records"."""
    r = run_call(q, Call(tool="payables", vendor_text="Vinayaka Provision"))
    assert r.status == "ok" and "nothing" in r.headline
