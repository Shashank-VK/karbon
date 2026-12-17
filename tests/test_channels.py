"""Memory, reply text, web addresses and Telegram bot, with a fake ask and no network."""
import asyncio
import json
import re

import pytest
from fastapi.testclient import TestClient
from telegram import Update, User
from telegram.ext import ExtBot

from karbon import api, bot, memory, reply, rules
from karbon.contracts import Answer, Part, ProofTable, Record, Result, Check

from conftest import SAMPLES

SAMPLE = [Answer(**a) for a in json.loads((SAMPLES / "answers.json").read_text(encoding="utf-8"))]
CHAT_A, CHAT_B = "a" * 20, "b-" * 10


@pytest.fixture(autouse=True)
def mem(tmp_path, monkeypatch):
    monkeypatch.setenv("KARBON_MEMORY", str(tmp_path / "m.sqlite"))


def make_record(answer: Answer, question="q", rows=3) -> Record:
    proof = ProofTable(sheet="Sales", columns=["Excel row", "Amount", "Day"], units=["count", "money", "date"],
                       rows=[[str(1000 + i), "1200.00", "2026-10-07"] for i in range(rows)],
                       total_column="Amount", total="1234567.50")
    res = [Result(**p.model_dump(), proof=[proof]) for p in answer.parts]
    return Record(time="2026-11-30", question=question, calls=[], entities=["Koramangala"], answer=answer, results=res)


def fake_ask(chat_id, text):
    """Like service.ask: saves the record of an answered question."""
    a = SAMPLE[0].model_copy(update={"id": f"id{abs(hash((chat_id, text))) % 10**6}", "question": text})
    memory.save(chat_id, make_record(a, text))
    return a


# memory ---------------------------------------------------------------------------------------------------

def test_memory_isolation_recent_clear():
    a = SAMPLE[0]
    memory.save("c1", make_record(a, "first"))
    assert memory.get("c1", a.id).question == "first"
    assert memory.get("c2", a.id) is None
    for i in range(4):
        memory.save("c1", make_record(a.model_copy(update={"id": f"x{i}"}), f"q{i}"))
    got = memory.recent("c1")
    assert [r.question for r in got] == ["q1", "q2", "q3"]
    assert got[0].entities == ["Koramangala"] and not hasattr(got[0], "answer")
    memory.clear("c1")
    assert memory.recent("c1") == []
    assert memory.get("c1", "x3") is not None  # old buttons still work
    memory.save("c1", make_record(a.model_copy(update={"id": "new"}), "after"))
    assert [r.question for r in memory.recent("c1")] == ["after"]


def test_seen_and_old_records_deleted(monkeypatch):
    assert memory.seen(7) is False and memory.seen(7) is True and memory.seen(8) is False
    memory.save("c1", make_record(SAMPLE[0]))
    real = memory.time.time
    monkeypatch.setattr(memory.time, "time", lambda: real() + 31 * 86400)
    memory.save("c1", make_record(SAMPLE[0].model_copy(update={"id": "later"})))
    assert memory.get("c1", SAMPLE[0].id) is None and memory.get("c1", "later") is not None


def test_limits():
    assert all(memory.allowed("c1") == "" for _ in range(10))
    assert "too fast" in memory.allowed("c1")
    assert memory.allowed("c2") == ""  # another chat is not affected
    for i in range(60):
        assert memory.allowed(f"ip{i}", "1.2.3.4") == ""
    assert "network" in memory.allowed("fresh", "1.2.3.4")
    assert memory.allowed("fresh2", "") == ""  # no ip (Telegram): no ip limit
    n = 0
    while memory.allowed(f"t{n}", f"9.9.{n // 50}.{n % 50}") == "":
        n += 1
    assert 0 < n < 300 and "daily limit" in memory.allowed("zzz")


# reply ----------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("a", SAMPLE, ids=lambda a: a.id)
def test_samples_fit(a):
    msgs = reply.messages(a)
    assert msgs and all(0 < len(m) <= 4096 for m in msgs)


def test_layout_order_and_wide_table():
    text = "\n\n".join(reply.messages(SAMPLE[1]))
    order = [text.index(k) for k in ("31 vendors", "What to do", "Note:", "Checked:", "Source:")]
    assert order == sorted(order)
    assert "• Srinivasa Beverages Co.: ₹31,051.80 (bill SAMPLE-1, due date 2 Sep 2026, days late 89)" in text
    assert "and 38 more rows" in text and "Total: ₹18,60,082.70 (bill 39 bills)" in text


def test_narrow_table_uses_pre():
    assert "<pre>" in "".join(reply.messages(SAMPLE[2]))


def test_escaping():
    p = Part(tool="payables", status="ok", headline="<b>&", columns=["Vendor", "Amount"], units=["text", "money"],
             rows=[["<i>&Co", "₹1.00"]], total=["Total", "<x>"], total_rows=1, actions=["a<b"], notes=["n&m"],
             check=Check(status="passed", text="c<d"), source="s&t<")
    a = Answer(id="e", status="answer", parts=[p], assumptions=["<script>"], title="t")
    text = "\n".join(reply.messages(a))
    assert "&lt;b&gt;&amp;" in text and "&lt;i&gt;&amp;Co" in text and "&lt;script&gt;" in text and "s&amp;t&lt;" in text
    assert not re.search(r"<(?!/?(b|i|pre)>)", text)
    msg = reply.messages(Answer(id="m", status="refuse", message="<b>&"))
    assert msg == ["&lt;b&gt;&amp;"]


def test_more_rows_cut_and_total():
    p = SAMPLE[1].parts[0].model_copy(update={"rows": [["V%d" % i, "B", "1 Sep 2026", "5", "₹1.00"] for i in range(30)], "total_rows": 30})
    text = "\n".join(reply.messages(Answer(id="m", status="answer", parts=[p])))
    assert text.count("• V") == rules.MAX_ROWS and "and 20 more rows" in text and "(bill 39 bills)" in text


@pytest.mark.parametrize("cell", ["x" * 30, "&" * 30, "<" * 5000])
def test_huge_answers_split_cleanly(cell):
    rows = [[cell + str(i), "B" * 50, "1 Sep 2026", "5", "₹1.00"] for i in range(300)]
    p = SAMPLE[1].parts[0].model_copy(update={"rows": rows, "total_rows": 300})
    for narrow in (False, True):
        part = p if not narrow else p.model_copy(update={"columns": ["A"], "units": ["text"], "rows": [[cell]] * 200, "total": []})
        msgs = reply.messages(Answer(id="m", status="answer", show_all=True, parts=[part]))
        assert len(msgs) > 1 and all(len(m) <= 4096 for m in msgs)
        for m in msgs:
            assert m.count("<pre>") == m.count("</pre>") and m.count("<b>") == m.count("</b>")
            assert not re.search(r"<(?!/?(b|i|pre)>)", m)
            assert not re.search(r"&(?!(amp|lt|gt);)", m)


# web ------------------------------------------------------------------------------------------------------

@pytest.fixture
def client(tmp_path):
    return TestClient(api.create_app(fake_ask, {"database": lambda: True, "ai": lambda: False}, static_dir=tmp_path / "none"))


def h(chat):
    return {"X-Chat-Id": chat}


def test_ask_and_chats_cannot_read_each_other(client):
    r = client.post("/api/ask", json={"text": "hello"}, headers=h(CHAT_A))
    assert r.status_code == 200 and r.json()["status"] == "answer"
    aid = r.json()["id"]
    assert client.get(f"/api/answers/{aid}/proof", headers=h(CHAT_A)).status_code == 200
    for url in (f"/api/answers/{aid}/proof", f"/api/answers/{aid}/file/xlsx"):
        r = client.get(url, headers=h(CHAT_B))
        assert r.status_code == 404 and "detail" in r.json()
    # a Telegram chat can never be reached from the web, whatever the header says
    memory.save("tg:" + CHAT_A, make_record(SAMPLE[1]))
    assert client.get(f"/api/answers/{SAMPLE[1].id}/proof", headers=h(CHAT_A)).status_code == 404


@pytest.mark.parametrize("value", [None, "short", "a" * 15, "a" * 65, "a" * 19 + "!", "a" * 19 + " ", "web:" + "a" * 20])
def test_bad_chat_header(client, value):
    headers = {} if value is None else {"X-Chat-Id": value}
    assert client.post("/api/ask", json={"text": "hi"}, headers=headers).status_code == 400
    assert client.get("/api/answers/x/proof", headers=headers).status_code == 400
    assert client.post("/api/new", headers=headers).status_code == 400


@pytest.mark.parametrize("body", [{"text": ""}, {"text": "   "}, {"text": "x" * 1001}, {}, {"text": 5}])
def test_bad_text(client, body):
    r = client.post("/api/ask", json=body, headers=h(CHAT_A))
    assert r.status_code == 422 and "1 to 1000" in r.json()["detail"]
    assert client.post("/api/ask", json={"text": "x" * 1000}, headers=h(CHAT_A)).status_code == 200


def test_rate_limit_returns_error_answer(client):
    codes = [client.post("/api/ask", json={"text": "q"}, headers=h(CHAT_A)).status_code for _ in range(11)]
    assert codes[:10] == [200] * 10 and codes[10] == 429
    r = client.post("/api/ask", json={"text": "q"}, headers=h(CHAT_A))
    body = r.json()
    assert body["status"] == "error" and "too fast" in body["message"]


def test_ip_limit_uses_real_ip_header(client, monkeypatch):
    monkeypatch.setenv("TRUST_PROXY", "1")
    for i in range(60):
        client.post("/api/ask", json={"text": "q"}, headers={"X-Chat-Id": f"{i:02d}" + "c" * 18, "X-Real-IP": "5.5.5.5"})
    r = client.post("/api/ask", json={"text": "q"}, headers={"X-Chat-Id": "z" * 20, "X-Real-IP": "5.5.5.5"})
    assert r.status_code == 429
    assert client.post("/api/ask", json={"text": "q"}, headers={"X-Chat-Id": "y" * 20, "X-Real-IP": "6.6.6.6"}).status_code == 200


def test_ask_crash_shows_no_trace():
    def boom(chat, text):
        raise RuntimeError("secret stack detail")
    c = TestClient(api.create_app(boom, static_dir="nowhere"))
    r = c.post("/api/ask", json={"text": "hi"}, headers=h(CHAT_A))
    assert r.json()["status"] == "error" and "secret" not in r.text and "Traceback" not in r.text


def test_proof_is_finished_text_and_cut(client):
    a = SAMPLE[0].model_copy(update={"id": "big"})
    memory.save("web:" + CHAT_A, make_record(a, rows=600))
    t = client.get("/api/answers/big/proof", headers=h(CHAT_A)).json()["tables"][0]
    assert len(t["rows"]) == 500 and t["total_rows"] == 600
    assert t["rows"][0] == ["1000", "₹1,200.00", "7 Oct 2026"]
    assert t["total"] == "₹12,34,567.50" and t["columns"][0] == "Excel row"
    memory.save("web:" + CHAT_A, make_record(a.model_copy(update={"id": "row"}), rows=1))
    assert client.get("/api/answers/row/proof", headers=h(CHAT_A)).json()["tables"][0]["rows"][0][0] == "1000"


def test_files(client, monkeypatch):
    monkeypatch.setattr("karbon.export.proof_file", lambda record: b"XLSX:" + record.answer.id.encode())
    aid = client.post("/api/ask", json={"text": "hi"}, headers=h(CHAT_A)).json()["id"]
    r = client.get(f"/api/answers/{aid}/file/xlsx", headers=h(CHAT_A))
    assert r.status_code == 200 and r.content == b"XLSX:" + aid.encode() and "attachment" in r.headers["content-disposition"]
    for kind, start in (("pdf", b"%PDF"), ("docx", b"PK")):
        r = client.get(f"/api/answers/{aid}/file/{kind}", headers=h(CHAT_A))
        assert r.status_code == 200 and r.content.startswith(start)
    assert client.get(f"/api/answers/{aid}/file/exe", headers=h(CHAT_A)).status_code == 404


def test_new_health_headers(client):
    aid = client.post("/api/ask", json={"text": "hi"}, headers=h(CHAT_A)).json()["id"]
    assert client.post("/api/new", headers=h(CHAT_A)).json() == {"ok": True}
    assert memory.recent("web:" + CHAT_A) == []
    assert client.get(f"/api/answers/{aid}/proof", headers=h(CHAT_A)).status_code == 200
    r = client.get("/api/health")
    assert r.json() == {"database": True, "ai": False, "telegram": False, "ai_problem": ""}
    assert r.headers["cache-control"] == "no-store" and r.headers["x-content-type-options"] == "nosniff"
    assert "frame-ancestors 'none'" in r.headers["content-security-policy"] and "access-control-allow-origin" not in r.headers
    assert client.get("/nothing").status_code == 404


# Telegram -------------------------------------------------------------------------------------------------

class Sent(list):
    pass


@pytest.fixture
def sent(monkeypatch):
    out = Sent()

    async def send_message(self, chat_id, text, **kw):
        out.append(("msg", chat_id, text, kw))

    async def send_document(self, chat_id, document, **kw):
        out.append(("doc", chat_id, document, kw))

    async def send_chat_action(self, chat_id, action, **kw):
        out.append(("typing", chat_id))

    async def no_op(self):
        pass

    async def answer_callback_query(self, callback_query_id, text=None, show_alert=None, **kw):
        out.append(("cb", callback_query_id, text))

    for f in (send_message, send_document, send_chat_action, answer_callback_query):
        monkeypatch.setattr(ExtBot, f.__name__, f)
    monkeypatch.setattr(ExtBot, "initialize", no_op)
    monkeypatch.setattr(ExtBot, "shutdown", no_op)
    monkeypatch.setattr("karbon.export.proof_file", lambda record: b"XLSX")
    return out


def run_updates(app, *updates):
    async def go():
        await app.initialize()
        app.bot._bot_user = User(id=1, first_name="b", is_bot=True, username="karbonbot")
        for raw in updates:
            await app.process_update(Update.de_json(raw, app.bot))
        await app.shutdown()
    asyncio.run(go())


def message(uid, chat=111, **extra):
    return {"update_id": uid, "message": {"message_id": uid, "date": 1, "chat": {"id": chat, "type": "private"},
                                          "from": {"id": chat, "is_bot": False, "first_name": "T"}, **extra}}


def texts(sent):
    return [s[2] for s in sent if s[0] == "msg"]


def test_bot_start_text_other_and_duplicate(sent):
    app = bot.build("123:ABC", fake_ask, set())
    run_updates(app, message(1, text="/start", entities=[{"type": "bot_command", "offset": 0, "length": 6}]),
                message(2, photo=[{"file_id": "f", "file_unique_id": "u", "width": 1, "height": 1}]),
                message(4, text="How much?"), message(4, text="How much?"))
    got = texts(sent)
    assert "Which outlet did best last month?" in got[0]
    assert got[1] == "Please send text or a voice note."
    assert len(got) == 3  # the repeated update 4 was skipped
    msg = next(s for s in sent if s[0] == "msg" and s[2] == got[2])
    assert msg[3]["parse_mode"] == "HTML"
    button = msg[3]["reply_markup"].inline_keyboard[0][0]
    assert button.text == "Show proof" and len(button.callback_data.encode()) < 64


def test_bot_button_same_chat_other_chat_and_expired(sent):
    app = bot.build("123:ABC", fake_ask, set())
    run_updates(app, message(1, text="hello"))
    data = next(s for s in sent if s[0] == "msg")[3]["reply_markup"].inline_keyboard[0][0].callback_data

    def press(uid, chat, d):
        return {"update_id": uid, "callback_query": {"id": f"cb{uid}", "chat_instance": "x", "data": d,
                "from": {"id": chat, "is_bot": False, "first_name": "T"},
                "message": {"message_id": 1, "date": 1, "chat": {"id": chat, "type": "private"}, "text": "x"}}}
    run_updates(app, press(2, 111, data), press(3, 222, data), press(4, 111, "p:nothing"))
    cbs = [s for s in sent if s[0] == "cb"]
    assert [c[1] for c in cbs] == ["cb2", "cb3", "cb4"]  # always answered
    assert cbs[0][2] is None and cbs[1][2] == "This has expired. Please ask again." and cbs[2][2] == cbs[1][2]
    docs = [s for s in sent if s[0] == "doc"]
    assert len(docs) == 1 and docs[0][1] == 111 and docs[0][2] == b"XLSX"


def test_bot_allow_list_and_new(sent):
    app = bot.build("123:ABC", fake_ask, {111})
    run_updates(app, message(1, chat=222, text="hello"), message(2, chat=111, text="hello"))
    got = texts(sent)
    assert "private" in got[0] and len(got) == 2 and not any(s[0] == "doc" for s in sent)
    run_updates(app, message(3, chat=111, text="/new", entities=[{"type": "bot_command", "offset": 0, "length": 4}]))
    assert memory.recent("tg:111") == []


def test_bot_rate_limit_and_long_answer_attaches_file(sent, monkeypatch):
    app = bot.build("123:ABC", fake_ask, set())
    run_updates(app, *[message(i, text=f"q{i}") for i in range(1, 13)])
    assert sum("too fast" in t for t in texts(sent)) == 2
    sent.clear()
    long = SAMPLE[0].model_copy(update={"id": "longone", "show_all": True})
    app2 = bot.build("123:ABC", lambda chat, text: (memory.save(chat, make_record(long)), long)[1], set())
    run_updates(app2, message(100, chat=333, text="all"))
    assert any(s[0] == "doc" for s in sent)
