from decimal import Decimal

import pytest

from karbon import combine, db, sql_guard
from karbon.contracts import Call, Check, Plan, Result, Value
from karbon.tools import custom_sql
from tests.conftest import load_plans

# The 46 prototype cases (architecture 6.2): 16 good, 30 bad.
OLD_GOOD = """select sum(net_sales) from sales where month='2026-10' and outlet='Whitefield'
select cashier,sum(money_in) from bank where category='cash deposit' and cashier is not null group by 1 order by 2 desc
select v.category,sum(b.balance) from bills b left join vendors v on b.vendor_id=v.vendor_id group by 1
select o.manager,sum(net_sales) from sales left join outlets o using(outlet) group by 1
select b.bill_to,o.manager,sum(b.total) from bills b left join outlets o on b.bill_to=o.outlet group by 1,2
with d as (select date,sum(net_sales) s from sales group by 1) select round(avg(s),2) from d
select outlet,sum(net_sales) filter(month='2026-10')-sum(net_sales) filter(month='2026-09') g from sales group by 1
select month,rank() over(order by sum(net_sales) desc) from sales group by 1
select 'a' k,sum(cash) from sales union all select 'b',sum(upi) from sales
select case when day_name in('Sat','Sun') then 'weekend' else 'weekday' end k,sum(net_sales),count(distinct date) from sales group by 1
select issue,count(*) from data_issues group by 1
select item,sum(amount) from petty_cash where lower(item) like '%milk%' group by 1
select extract(week from date) w,sum(net_sales) from sales group by 1
select cast(sum(orders) as decimal(18,2))/nullif(count(distinct date),0) from sales
select coalesce(remarks,'no remark'),count(*) from till_variance group by 1 having count(*)>1
select date_trunc('week',date) w,sum(money_out) from bank where category='rent' group by 1""".split("\n")

OLD_BAD = """select sum(s.net_sales)+sum(p.received) from sales s left join payouts p on s.outlet=p.outlet
select (select sum(net_sales) from sales)+(select sum(received) from payouts)
select sum(net_sales) from sales,outlets
select sum(net_sales) from sales cross join outlets
select sum(net_sales) from sales left join outlets on 1=1
select sum(a.net_sales) from sales a left join sales b on a.outlet=b.outlet
select count(*) from sales a, sales b where a.outlet=b.outlet
select * from read_csv('x.csv')
select * from 'x.csv'
copy sales to 'x.csv'
drop table sales
select 1; delete from sales
attach 'x.db'
select * from information_schema.tables
select * from duckdb_settings()
pragma database_list
set lock_configuration=false
with sales as (select 1 net_sales) select sum(net_sales) from sales
select sum(net_sales) from sales left join outlets o on sales.outlet=o.outlet or true
select unnest(range(100000000))
select count(*) from (select unnest(range(200000000)) x)
select unnest(generate_series(1,9)) from sales
with recursive r as (select 1 n union all select n+1 from r) select count(*) from r
select (select count(*) from sales b where b.net_sales<a.net_sales) from sales a
select repeat('a',1000000000) from sales
select o.outlet,sum(b.total) from bills b join outlets o on b.bill_to=o.outlet group by 1
select getenv('HOME') from sales
select 1
update sales set net_sales=0
select * from sales left join vendors on true""".split("\n")

NEW_GOOD = [
    "select 'a',sum(cash) from sales union all select 'b',sum(upi) from sales union all select 'c',sum(card) from sales",
    "select sum(net_sales) from Sales",
    'select sum(net_sales) from "SALES"',
    "select * from bank_accounts",
    "select sum(s.net_sales) from sales s left join outlets o on o.outlet = s.outlet and o.outlet_code = s.outlet",
    "select sum(s.net_sales) from sales s left join outlets o on (s.outlet = o.outlet)",
    "select sum(s.net_sales) from sales s left join outlets o on s.channel = o.outlet",
    "select sum(s.net_sales) from sales s left outer join outlets o on s.outlet = o.outlet",
    "select o2.manager, sum(s.net_sales) from sales s left join outlets o1 on o1.outlet = s.outlet left join outlets o2 on o2.outlet = o1.outlet group by 1",
    "select month, sum(net_sales) from sales group by 1 intersect select month, sum(net_sales) from sales group by 1",
    "with d as (select outlet, sum(net_sales) s from sales group by 1) select d.outlet, d.s, o.manager from d left join outlets o on o.outlet = d.outlet",
    "select outlet, sum(net_sales) from sales where outlet in (select outlet from outlets where manager is not null) group by 1",
    "select manager from outlets",
    "(select 'a', sum(cash) from sales union all select 'b', sum(upi) from sales) union all select 'c', sum(card) from sales",
    "select sum(s.net_sales) from sales as s left join outlets as o on o.outlet = s.outlet where o.manager is not null",
]

NEW_BAD = [
    # joins that can multiply or drop rows
    "select sum(s.net_sales) from sales s left join outlets o on not (s.outlet=o.outlet)",
    "select sum(s.net_sales) from sales s left join outlets o on (s.outlet=o.outlet)=false",
    "select sum(s.net_sales) from sales s left join outlets o on (s.outlet=o.outlet) is not null",
    "select sum(s.net_sales) from sales s left join outlets o on o.outlet=o.outlet",
    "select sum(s.net_sales) from sales s left join outlets o on s.outlet=s.outlet",
    "select sum(s.net_sales) from sales s left join outlets o on s.outlet=o.manager",
    "select sum(s.net_sales) from sales s left join outlets o on s.outlet=o.outlet and s.date=s.date",
    "select sum(s.net_sales) from sales s left join outlets o on s.outlet=o.outlet and true",
    "select sum(s.net_sales) from sales s left join outlets o on s.outlet>=o.outlet",
    "select sum(s.net_sales) from sales s left join outlets o on s.outlet is not distinct from o.outlet",
    "select sum(s.net_sales) from sales s left join outlets o on lower(s.outlet)=lower(o.outlet)",
    "select sum(s.net_sales) from sales s left join outlets o on outlet=outlet_code",
    "select sum(s.net_sales) from sales s left join outlets o using (manager)",
    "select sum(s.net_sales) from sales s left join outlets o(a, b, c, outlet) on o.outlet = s.outlet",
    "select sum(s.net_sales) from sales s natural left join outlets o",
    "select sum(s.net_sales) from sales s asof left join outlets o on s.outlet>=o.outlet",
    "select sum(s.net_sales) from sales s positional join outlets o",
    "select sum(s.net_sales) from sales s left join lateral (select * from outlets) o on true",
    "select sum(s.net_sales) from sales s semi join outlets o on s.outlet=o.outlet",
    "select sum(s.net_sales) from sales s right join outlets o on s.outlet=o.outlet",
    "select sum(s.net_sales) from sales s full join outlets o on s.outlet=o.outlet",
    "select sum(s.net_sales) from sales s left join (select * from outlets) o on s.outlet=o.outlet",
    "select * from outlets o left join sales s on s.outlet=o.outlet",
    "select * from bank_accounts a left join outlets o on o.outlet = a.bank",
    "select * from bank b left join bank_accounts a on a.account = b.narration",
    # fact table used twice or mixed
    "select 'a',sum(net_sales) from sales union all select 'b',sum(received) from payouts",
    "select 'a',sum(net_sales) from sales union all select 'b',sum(upi) from sales union all select 'c',sum(money_in) from bank",
    "select sum(net_sales) from sales where outlet in (select outlet from sales where channel='Swiggy')",
    "select sum(net_sales) from sales where exists (select 1 from payouts)",
    "with d as (select sum(net_sales) s from sales) select (select s from d) + (select s from d) from outlets",
    "with x as (select * from payouts) select sum(net_sales) from sales",
    'select sum(net_sales) from sales union all select sum(received) from "PAYOUTS"',
    # names that hide real tables
    "select sum(total) from bills as sales",
    "with Outlets as (select * from sales) select * from Outlets",
    "select * from (select * from bills) as sales",
    "select sum(s.net_sales) from sales s left join outlets bank on bank.outlet = s.outlet",
    "select * from main.sales",
    "select * from karbon.main.sales",
    "select * from duckdb_tables",
    # no table, banned shapes and functions
    "select (select sum(net_sales) from sales)",
    "select * from (values (1), (2))",
    "select * from range(10)",
    "select sum(net_sales) from sales group by rollup(outlet)",
    "select sum(net_sales) from sales group by cube(outlet, channel)",
    "select sum(net_sales) from sales group by grouping sets ((outlet), ())",
    "pivot sales on channel using sum(net_sales)",
    "select * from sales where outlet = ?",
    "select * from sales where outlet = $1",
    "select * into t from sales",
    "select sum(net_sales) from sales where date > current_date",
    "select random() from sales",
    "select [1, 2, 3] from sales",
    "select list_transform(range(10), x -> x) from sales",
    "select read_text('x') from sales",
    "select current_setting('memory_limit') from sales",
    "select try_cast(outlet as int) from sales",
    "describe sales",
    "explain select * from sales",
    "summarize sales",
    "install httpfs",
    "export database 'x'",
    "create table x as select * from sales",
    "with a as (select * from a) select * from a",
    "",
    "select * from sales; select * from bills",
    "select sum(s.net_sales) from sales s left join outlets o on outlets.outlet = s.outlet",
    "select sum(s.net_sales) from sales s left join outlets o on O.outlet = o.outlet",
    "select * from sales as \"Payouts\"",
    "select sum(x) from (select net_sales x from sales union all select net_sales from sales)",
    "select * from sales a, lateral (select * from outlets) b",
    "select string_agg(outlet, ',') from sales",
]


@pytest.mark.parametrize("sql", OLD_GOOD + NEW_GOOD)
def test_allowed(sql):
    assert sql_guard.check(sql) == ""


@pytest.mark.parametrize("sql", OLD_BAD + NEW_BAD)
def test_refused(sql):
    assert sql_guard.check(sql) != ""


def test_old_case_count():
    assert len(OLD_GOOD) == 16 and len(OLD_BAD) == 30


# Every allowed join, run and compared with the same total without the join: no row multiplied or dropped.
JOINS = [
    ("select count(*) n, sum(b.balance) x from bills b left join vendors v on b.vendor_id=v.vendor_id", "select count(*) n, sum(balance) x from bills"),
    ("select count(*) n, sum(net_sales) x from sales left join outlets o using(outlet)", "select count(*) n, sum(net_sales) x from sales"),
    ("select count(*) n, sum(b.total) x from bills b left join outlets o on b.bill_to=o.outlet", "select count(*) n, sum(total) x from bills"),
    ("select count(*) n, sum(s.net_sales) x from sales s left join outlets o on o.outlet = s.outlet and o.outlet_code = s.outlet", "select count(*) n, sum(net_sales) x from sales"),
    ("select count(*) n, sum(s.net_sales) x from sales s left join outlets o on s.channel = o.outlet", "select count(*) n, sum(net_sales) x from sales"),
    ("select count(*) n, sum(s.net_sales) x from sales s left join outlets o1 on o1.outlet = s.outlet left join outlets o2 on o2.outlet = o1.outlet", "select count(*) n, sum(net_sales) x from sales"),
    ("select count(*) n, sum(m.money_out) x from bank m left join vendors v on v.vendor_id = m.vendor_id left join outlets o on o.outlet = m.outlet", "select count(*) n, sum(money_out) x from bank"),
    ("select count(*) n, sum(p.amount) x from petty_cash p left join outlets o on (o.outlet = p.outlet)", "select count(*) n, sum(amount) x from petty_cash"),
]


@pytest.mark.parametrize("joined,plain", JOINS)
def test_join_keeps_every_row(joined, plain):
    assert sql_guard.check(joined) == ""
    assert db.q(joined) == db.q(plain)


def test_bills_join_keeps_kitchen_bills():
    r = db.q("select count(*) n, sum(b.total) x from bills b left join outlets o on b.bill_to=o.outlet")[0]
    assert r == {"n": 150, "x": Decimal("10793153.30")}


# problem() and describe()
def test_problem_unknown_column():
    assert sql_guard.problem("select sum(nothing) from sales", ["money"]) == "There is no column named nothing."


def test_problem_units():
    assert "2 columns but 1 units" in sql_guard.problem("select outlet, sum(net_sales) from sales group by 1", ["money"])
    assert "not a number" in sql_guard.problem("select outlet from sales", ["money"])
    assert "not a date" in sql_guard.problem("select outlet from sales", ["date"])
    assert sql_guard.problem("select date, sum(net_sales) s from sales group by 1", ["date", "money"]) == ""
    assert "different name" in sql_guard.problem("select o.outlet, s.outlet from sales s left join outlets o using (outlet)", ["text", "text"])


def test_problem_runs_check_first():
    assert sql_guard.problem("drop table sales", []) == "Only a SELECT is allowed."


def test_describe():
    sheets, words = sql_guard.describe(
        "select sum(money_in) from bank where category = 'cash deposit' and month = '2026-10' and cashier is not null "
        "and outlet in ('Whitefield', 'Jayanagar') and date <= '2026-10-20' and narration like '%CDM%'")
    assert sheets == ["Bank statement"]
    assert words == ("category is cash deposit, month is 2026-10, cashier is not empty, outlet is Whitefield or Jayanagar, "
                     "date up to 2026-10-20, narration contains CDM")
    assert sql_guard.describe("select * from data_issues")[0] == ["Data problems found while cleaning"]
    assert sql_guard.describe("select b.total from bills b left join vendors v using (vendor_id)")[0] == ["Purchase invoices", "Vendors"]


# custom_sql.run
def sql_call(sql, units):
    return Call(tool="sql", sql=sql, units=units)


def test_one_row_with_title(q):
    r = custom_sql.run(q, sql_call("select sum(money_out) as electricity from bank where category = 'electricity' and month = '2026-10'", ["money"]), "Electricity in October")
    assert r.headline == "Electricity in October: ₹4,22,231.00 (₹4.22 lakh)"
    assert r.check == Check(status="none", text="Custom calculation, not double-checked.")
    assert r.values["electricity"].value == Decimal("422231.00") and r.values["electricity"].table == "bank"
    p = r.proof[0]
    assert p.columns[0] == "Excel row" and p.sheet == "Bank statement" and len(p.rows) == 8
    assert p.total_column == "money_out" and p.total == "422231.00"
    assert "Bank statement" in r.source and "category is electricity" in r.source and "8 source rows" in r.source


def test_no_rows(q):
    r = custom_sql.run(q, sql_call("select sum(money_out) as x from bank where category = 'nothing'", ["money"]))
    assert r.status == "no_rows" and r.headline == "No records match: category is nothing" and not r.values
    r = custom_sql.run(q, sql_call("select outlet, sum(net_sales) s from sales where outlet = 'Nowhere' group by 1", ["text", "money"]))
    assert r.status == "no_rows"
    r = custom_sql.run(q, sql_call("select count(*) n from sales where outlet = 'Nowhere'", ["count"]))
    assert r.status == "no_rows"


def test_more_than_500_rows_is_an_error(q):
    with pytest.raises(ValueError, match="more than 500 rows"):
        custom_sql.run(q, sql_call("select source_row from sales", ["count"]))
    assert len(custom_sql.run(q, sql_call("select source_row from sales limit 500", ["count"])).rows) == 500


def test_refused_sql_raises(q):
    with pytest.raises(ValueError):
        custom_sql.run(q, sql_call("select sum(net_sales)+sum(received) from sales, payouts", ["money"]))


def test_unordered_rows_and_no_total_for_average(q):
    r = custom_sql.run(q, sql_call("select outlet, avg(net_sales) a from sales group by 1", ["text", "money"]))
    assert r.headline == "8 rows found" and r.total == []
    assert r.proof[0].columns[0] == "Excel row" and r.proof[0].total == ""


def test_complex_query_shows_full_result(q):
    r = custom_sql.run(q, sql_call("select 'cash' k, sum(cash) x from sales union all select 'upi', sum(upi) from sales", ["text", "money"]))
    assert r.total == [] and "full result" in r.source
    assert r.proof[0].rows[0][0] is None and len(r.proof[0].rows) == 2


def test_proof_sql_built_from_tree_keeps_join_filter(q):
    r = custom_sql.run(q, sql_call("select o.manager, sum(s.net_sales) n from sales s left join outlets o using (outlet) "
                                   "where s.month = '2026-10' group by 1 order by 2 desc", ["text", "money"]))
    p = r.proof[0]
    assert len(p.rows) == q("select count(*) n from sales where month = '2026-10'")[0]["n"]
    assert Decimal(p.total) == q("select sum(net_sales) x from sales where month = '2026-10'")[0]["x"]
    assert r.total[1] == custom_sql.fmt.money(Decimal(p.total))


# Sample plans from tests/samples/plans.json, against architecture section 11.
PLANS = load_plans()
EXPECT = {
    11: {"deposited:Manju": "220759.00", "deposited:Not named": "1307265.00"},
    12: {"electricity": "422231.00"},
    13: {"rent": "1845000.00"},
    14: {"petty_cash": "110770.00", "spent:Vegetables top-up": "19980.00"},
    16: {"commission:Swiggy": "685504.60", "commission:Zomato": "541147.00"},
    18: {"card_sales": "4319540.39", "card_received": "4241788.76"},
    19: {"net_difference:Koramangala": "-2650.00"},
    23: {"found:vendor name differs from master": "49", "found:bill date stored as text": "40"},
    30: {"days_with_wrong_method": "84"},
    31: {"penalties:Zomato": "30350.00", "penalties:Swiggy": "21550.00"},
    32: {"purchases:Central Kitchen - Bommasandra": "3685675.70", "purchases:Staff Canteen (CK)": "1595842.00"},
}


def run_plan(n):
    return [custom_sql.run(db.q, c) for c in PLANS[n].calls]


@pytest.mark.parametrize("n", sorted(EXPECT))
def test_sample_plan(n):
    for c in PLANS[n].calls:
        assert sql_guard.problem(c.sql, c.units) == ""
    values = {}
    for r in run_plan(n):
        assert r.status == "ok" and r.sql
        values.update(r.values)
    for name, want in EXPECT[n].items():
        assert values[name].value == Decimal(want), name


def test_sample_totals():
    assert run_plan(19)[0].total[1] == "-₹12,370.00"
    assert run_plan(31)[0].total == ["Total", "₹51,900.00"]
    r = run_plan(32)[0]
    assert r.total == ["Total", "₹1,07,93,153.30", ""] and r.proof[0].total == "10793153.30"
    assert run_plan(14)[1].headline == "Total spent: ₹1,10,770.00 (₹1.11 lakh). Highest spent: Vegetables top-up, ₹19,980.00"


def test_cashier_note():
    r = run_plan(11)[0]
    assert r.notes and "name only the outlet" in r.notes[0]
    assert not run_plan(12)[0].notes


def test_sample_combine_18():
    p = PLANS[18]
    assert combine.errors(p) == []
    assert combine.run(p, run_plan(18)) == ["Card sales not received (the 1.8% card fee): ₹77,751.63"]


# combine
def res(tool, table, status="ok", **vals):
    return Result(tool=tool, status=status, headline="h", check=Check(status="none", text=""), source="s",
                  values={k: Value(value=Decimal(v[0]), unit=v[1], table=table) for k, v in vals.items()})


def plan(op, calls, left="a", right="b"):
    return Plan(action="answer", question="q", calls=calls,
                combine=[{"op": op, "left_call": 1, "left_value": left, "right_call": 2, "right_value": right, "label": "Gap"}])


SALES = Call(tool="sales")
PAYOUTS = Call(tool="payouts")
BANK_SQL = Call(tool="sql", sql="select sum(money_in) b from bank", units=["money"])
BILLS_SQL = Call(tool="sql", sql="select sum(total) b from bills", units=["money"])


def test_add_sales_and_payouts_or_bank_refused():
    assert combine.errors(plan("add", [SALES, PAYOUTS]))
    assert combine.errors(plan("add", [BANK_SQL, SALES]))
    out = combine.run(plan("add", [SALES, PAYOUTS]), [res("sales", "sales", a=("10", "money")), res("payouts", "payouts", b=("5", "money"))])
    assert out[0].startswith("No figure for Gap") and "₹" not in out[0]


def test_add_refused_by_value_table():
    p = plan("add", [Call(tool="sql", sql="select 1 a from outlets", units=["count"]), BILLS_SQL])
    assert combine.errors(p) == []
    out = combine.run(p, [res("sql", "sales", a=("10", "money")), res("sql", "bank", b=("5", "money"))])
    assert "₹" not in out[0] and "same orders" in out[0]


def test_subtract_percent_add_allowed():
    rs = [res("sales", "sales", a=("1000", "money")), res("sql", "bills", b=("400", "money"))]
    assert combine.errors(plan("subtract", [SALES, BILLS_SQL])) == []
    assert combine.run(plan("subtract", [SALES, BILLS_SQL]), rs) == ["Gap: ₹600.00"]
    assert combine.run(plan("percent", [SALES, BILLS_SQL]), rs) == ["Gap: 250.00%"]
    assert combine.run(plan("add", [BILLS_SQL, BILLS_SQL]), [res("sql", "bills", a=("1.10", "money")), res("sql", "bills", b=("2.20", "money"))]) == ["Gap: ₹3.30"]
    big = [res("sales", "sales", a=("250000", "money")), res("sql", "bills", b=("50000", "money"))]
    assert combine.run(plan("subtract", [SALES, BILLS_SQL]), big) == ["Gap: ₹2,00,000.00 (₹2.00 lakh)"]


def test_percent_of_zero():
    out = combine.run(plan("percent", [SALES, BILLS_SQL]), [res("sales", "sales", a=("5", "money")), res("sql", "bills", b=("0", "money"))])
    assert out == ["No figure for Gap, because the second value is zero."]


def test_sales_and_payouts_of_a_month_are_not_compared():
    for op in ("subtract", "percent"):
        assert "different dates" in combine.errors(plan(op, [SALES, PAYOUTS]))[0]


def test_a_value_is_not_compared_with_itself():
    p = plan("subtract", [SALES, SALES], right="a")
    p.combine[0].right_call = 1
    assert "same value" in combine.errors(p)[0]


def test_real_zero_is_an_answer(q):
    r = custom_sql.run(q, sql_call("select sum(balance) as owed from catering where client = 'Lotus Diagnostics'", ["money"]))
    assert r.status == "ok"


def test_unit_mismatch():
    out = combine.run(plan("subtract", [SALES, PAYOUTS]), [res("sales", "sales", a=("5", "money")), res("payouts", "payouts", b=("2", "count"))])
    assert "₹" not in out[0] and out[0].startswith("No figure")


def test_failed_or_missing_part():
    for bad in ("check_failed", "no_rows"):
        out = combine.run(plan("subtract", [SALES, BILLS_SQL]), [res("sales", "sales", status=bad, a=("5", "money")), res("payouts", "payouts", b=("2", "money"))])
        assert out == ["No figure for Gap, because part 1 has no checked number."]
    out = combine.run(plan("subtract", [SALES, BILLS_SQL], right="nope"), [res("sales", "sales", a=("5", "money")), res("payouts", "payouts", b=("2", "money"))])
    assert out == ["No figure for Gap, because part 2 has no value named nope."]


def test_errors_before_running():
    p = Plan(action="answer", question="q", calls=[SALES],
             combine=[{"op": "subtract", "left_call": 1, "left_value": "a", "right_call": 3, "right_value": "b", "label": "Gap"}])
    assert combine.errors(p)
    assert combine.errors(plan("subtract", [SALES, PAYOUTS], left="received:Whitefield"))


def test_review_holes_are_closed():
    for bad in ("select sum(net_sales) s from sales tablesample (500 rows)", "select sum(distinct net_sales) s from sales",
                "select avg(distinct net_sales) s from sales", "select outlet || outlet x from sales"):
        assert sql_guard.check(bad), bad
    assert not sql_guard.check("select count(distinct date) d from sales")
