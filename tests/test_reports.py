"""Priority, graphs, reports, files and the nightly send."""
import asyncio
import io
import re
from datetime import date, datetime
from decimal import Decimal as D

import openpyxl
import pytest
from telegram.error import Forbidden

from karbon import bot, db, document, fmt, layout, memory, report, service
from karbon.contracts import Call, Plan
from karbon.tools import run_call
from tests.test_channels import message, run_updates, sent, texts  # noqa: F401

TODAY = date(2026, 11, 30)


@pytest.fixture(autouse=True)
def mem(tmp_path, monkeypatch):
    monkeypatch.setenv("KARBON_MEMORY", str(tmp_path / "m.sqlite"))


def raw_dues():
    """Unpaid bills straight from the workbook, no database."""
    ws = openpyxl.load_workbook("data/workbook.xlsx", data_only=True)["Purchase invoices"]
    it = ws.iter_rows(values_only=True)
    head, out = next(it), {}
    for row in it:
        r = dict(zip(head, row))
        if not r["Vendor ID"] or not isinstance(r["Balance due"], (int, float)) or r["Balance due"] <= 0:
            continue
        due = r["Due date"]
        due = due.date() if isinstance(due, datetime) else datetime.strptime(re.sub(r"[/.]", "-", due), "%d-%m-%Y").date()
        out[(r["Vendor invoice no"], r["Vendor ID"])] = (due, D(str(r["Balance due"])).quantize(D("0.01")))
    return list(out.values())


@pytest.mark.parametrize("money", ["125726.12", "500000", "1000", "99999999"])
def test_limited_money_follows_the_rule_on_raw_excel(money):
    bills = raw_dues()
    assert len(bills) == 68
    order = sorted([b for b in bills if b[0] == TODAY], key=lambda b: b[1]) + sorted([b for b in bills if b[0] < TODAY], key=lambda b: (b[0], -b[1])) \
        + sorted([b for b in bills if b[0] > TODAY], key=lambda b: (b[0], -b[1]))
    left, want = D(money), []
    for _, amount in order:
        if left > 0:
            want.append(min(left, amount))
            left -= want[-1]
    r = run_call(db.q, Call(tool="priority", budget=money))
    assert [row[3] for row in r.rows] == [fmt.money(x) for x in want]
    assert r.values["left"].value == left and r.values["paid"].value == sum(want)


def test_small_bill_due_today_comes_before_a_bigger_one_due_later():
    r = run_call(db.q, Call(tool="priority"))
    assert r.rows[0][3:] == ["₹15,965.40", "30 Nov 2026", "Last day to pay on time"]
    whens = [row[0] for row in r.rows]
    assert whens == sorted(whens, key=["Today", "This week", "Later"].index)


def test_zomato_money_for_bills():
    r = run_call(db.q, Call(tool="priority", budget="Zomato"))
    assert r.headline == "If Zomato pays the ₹1,25,726.12 (₹1.26 lakh) still owed, you can fully pay 2 bills and part of 1 more."
    assert run_call(db.q, Call(tool="priority", budget="Zomato", months=["2026-10"])).values["money"].value == D("120126.12")
    assert any("not arrived yet" in n for n in r.notes)


REPORTS = [Plan(action="answer", question="q", report=n) for n in ("daily", "sales", "payouts", "dues")] + [
    Plan(action="answer", question="q", report="outlet", report_outlet="Koramangala"),
    Plan(action="answer", question="q", report="sales", report_months=["2026-10"]),
    Plan(action="answer", question="q", report="payouts", report_months=["2026-10"]),
    Plan(action="answer", question="q", report="sales", report_months=["2026-10", "2026-11"], report_outlet="Whitefield"),
    Plan(action="answer", question="q", report="custom", title="Dairy bills", calls=[Call(tool="payables", category="Dairy")])]


@pytest.mark.parametrize("plan", REPORTS, ids=lambda p: p.report + "-" + "-".join(p.report_months) + p.report_outlet)
def test_report_numbers_equal_the_same_questions_in_chat(plan):
    a = service.answer_plan("web:r", plan)
    assert a.status == "answer" and a.lead and a.title and a.figures
    for p, c in zip(a.parts, report.lookups(plan)):
        assert p.status == "ok", p.headline
        alone = service.answer_plan("web:alone", Plan(action="answer", question="q", calls=[c])).parts[0]
        assert (p.headline, p.rows, p.total) == (alone.headline, alone.rows, alone.total)


def test_bars_hold_the_exact_totals():
    for c in (Call(tool="sales", group_by="outlet"), Call(tool="payables"), Call(tool="priority"), Call(tool="payouts", group_by="outlet")):
        r = layout.dress(run_call(db.q, c), c)
        assert r.charts
        for ch in r.charts:
            assert max(b.share for b in ch.bars) == 100 and all(0 <= b.share <= 100 for b in ch.bars) and any(b.hot for b in ch.bars)
    v = run_call(db.q, Call(tool="payables")).values
    assert sum(x.value for k, x in v.items() if k.startswith("category:")) == v["balance"].value
    assert v["overdue"].value + v["due_today"].value + v["this_week"].value + v["later"].value == v["balance"].value


def test_simple_question_stays_short():
    p = service.answer_plan("web:s", Plan(action="answer", question="q", calls=[Call(tool="sales", months=["2026-10"])])).parts[0]
    assert not p.charts and not p.figures and p.what_if is None


@pytest.mark.parametrize("name", ["daily", "dues", "payouts", "sales"])
def test_files_hold_the_same_numbers(name):
    import docx as word
    a = service.make_report("web:f", name)
    rec = memory.get("web:f", a.id)
    assert document.pdf(rec).startswith(b"%PDF")
    d = word.Document(io.BytesIO(document.docx(rec)))
    text = "\n".join([p.text for p in d.paragraphs] + [c.text for t in d.tables for row in t.rows for c in row.cells])
    for f in a.figures:
        assert f.text in text
    for p in a.parts:
        assert all(b.text in text for c in p.charts for b in c.bars)


def test_pdf_takes_indian_script_and_every_row():
    a = service.answer_plan("web:k", Plan(action="answer", question="ಅಕ್ಟೋಬರ್", calls=[Call(tool="payables")], show_all=True))
    assert document.pdf(memory.get("web:k", a.id)).startswith(b"%PDF")


@pytest.mark.parametrize("text,want", [("21:00", "21:00"), ("9 pm", "21:00"), ("9.30pm", "21:30"), ("at 9", "21:00"), ("12 am", "00:00"),
                                       ("7 in the morning", "07:00"), ("07:15", "07:15"), ("25:00", ""), ("13 pm", ""), ("soon", "")])
def test_read_time(text, want):
    assert bot.read_time(text) == want


@pytest.mark.parametrize("text,want", [("send me the report every night at 9", "21:00"), ("stop the daily report", "off"),
                                       ("schedule a daily report at 8:30 pm", "20:30"), ("I want a report every night", "21:00"),
                                       ("give me the daily report", ""), ("daily sales report for October", ""), ("How much did we sell daily?", "")])
def test_schedule_words(text, want):
    assert bot.schedule_words(text) == want


def at(day, hhmm):
    return datetime.fromisoformat(f"2026-12-{day:02d}T{hhmm}:00+05:30")


def make(calls):
    def f(chat, name="daily"):
        calls.append(chat)
        return service.make_report(chat, name)
    return f


def run_clock(app, *times):
    async def go():
        for t in times:
            await bot.send_due(app, t)
    asyncio.run(go())


def cmd(uid, text):
    return message(uid, text=text, entities=[{"type": "bot_command", "offset": 0, "length": len(text.split()[0])}])


def test_nightly_report_once_a_day_survives_restart_and_stops(sent, monkeypatch):  # noqa: F811
    calls = []
    monkeypatch.setattr(bot, "_now", lambda: at(18, "20:00"))
    app = bot.build("123:ABC", None, set(), make(calls))
    run_updates(app, cmd(1, "/daily 21:00"))
    assert "every day at 21:00" in texts(sent)[0] and "starting today" in texts(sent)[0]
    run_clock(app, at(18, "20:59"))
    assert not calls
    run_clock(app, at(18, "21:00"), at(18, "21:01"))
    assert calls == ["tg:111"]
    docs = [s for s in sent if s[0] == "doc"]
    assert len(docs) == 1 and docs[0][2].startswith(b"%PDF") and docs[0][3]["filename"] == "Daily-report-30-Nov-2026.pdf"
    again = bot.build("123:ABC", None, set(), make(calls))  # a restart
    run_clock(again, at(18, "23:00"))
    assert len(calls) == 1
    run_clock(again, at(19, "22:30"))  # was off at 21:00: sends when back
    assert len(calls) == 2
    run_updates(again, cmd(2, "/daily off"))
    run_clock(again, at(20, "21:00"))
    assert len(calls) == 2


def test_time_already_passed_starts_tomorrow(sent, monkeypatch):  # noqa: F811
    calls = []
    monkeypatch.setattr(bot, "_now", lambda: at(18, "22:00"))
    app = bot.build("123:ABC", None, set(), make(calls))
    run_updates(app, message(1, text="send me the report every night at 9"))
    assert "starting tomorrow" in texts(sent)[0]
    run_clock(app, at(18, "22:01"))
    assert not calls
    run_clock(app, at(19, "21:00"))
    assert len(calls) == 1


def test_failed_send_is_tried_again_and_a_block_stops_it(sent):  # noqa: F811
    tries = []

    def broken(chat, name="daily"):
        tries.append(chat)
        raise RuntimeError("x")
    app = bot.build("123:ABC", None, set(), broken)
    memory.set_daily(5, "21:00", "2026-12-17")
    run_clock(app, *[at(18, f"21:{m:02d}") for m in range(9)])
    assert len(tries) == 5  # then it waits for the next day

    def blocked(chat, name="daily"):
        raise Forbidden("blocked")
    run_clock(bot.build("123:ABC", None, set(), blocked), at(19, "21:00"))
    assert memory.get_daily(5) == ""


def test_report_command_and_pdf_button(sent):  # noqa: F811
    app = bot.build("123:ABC", None, set(), make([]))
    run_updates(app, cmd(1, "/report"))
    msg = [s for s in sent if s[0] == "msg"][-1]
    buttons = msg[3]["reply_markup"].inline_keyboard[0]
    assert [b.text for b in buttons] == ["Show proof", "PDF"] and "₹1.69 crore" in texts(sent)[0]
    press = {"update_id": 9, "callback_query": {"id": "c", "from": {"id": 111, "is_bot": False, "first_name": "T"}, "chat_instance": "i",
             "data": buttons[1].callback_data, "message": message(9, text="x")["message"]}}
    run_updates(app, press)
    assert len([s for s in sent if s[0] == "doc"]) == 2


def test_custom_report_with_two_number_columns_gets_a_graph():
    c = Call(tool="sql", sql="select outlet, sum(amount) as total_spent, count(*) as times from petty_cash group by 1 order by 2 desc", units=["text", "money", "count"])
    r = layout.dress(run_call(db.q, c), c)
    assert r.headline.startswith("Total spent: ₹1,10,770.00") and r.charts[0].bars[0].label == "HSR Layout" and r.charts[0].bars[0].text == "₹18,290.00"
