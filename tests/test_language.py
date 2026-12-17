"""Kannada, Hindi and voice, with a fake AI and no network."""
import json
import re

import httpx
import pytest
from fastapi.testclient import TestClient
from telegram import File
from telegram.ext import ExtBot

from karbon import api, language, memory, planner, service, voice
from karbon import bot as tg
from karbon.contracts import Call, Plan
from conftest import load_plans
from test_channels import CHAT_A, fake_ask, message, run_updates, sent, texts  # noqa: F401

LINE = "Zomato paid ₹23,00,066.65 (₹23.00 lakh) in October 2026. That is ₹1,20,126.12 less than it should have, on 3 payouts."


@pytest.fixture(autouse=True)
def setup(tmp_path, monkeypatch):
    monkeypatch.setenv("KARBON_MEMORY", str(tmp_path / "m.sqlite"))
    monkeypatch.setenv("META_API_KEY", "x")
    monkeypatch.setenv("OPENROUTER_API_KEY", "y")


def fake_ai(monkeypatch, change, sent_bodies=None):
    """Answers each numbered line with change(line)."""
    def handler(request):
        body = json.loads(request.content)["messages"][1]["content"]
        if sent_bodies is not None:
            sent_bodies.append(body)
        out = "\n".join(f"{n}| {change(t)}" for n, t in re.findall(r"^(\d+)\| (.+)$", body, re.M))
        return httpx.Response(200, json={"choices": [{"message": {"content": out}}]})
    monkeypatch.setattr(language, "_transport", httpx.MockTransport(handler))


def marks(text):
    return " ".join(language.ANY_MARK.findall(text))


def test_hide_and_fill_give_back_the_same_text():
    masked, found = language.hide(LINE)
    assert masked == "[P1] paid [M2] in [D3]. That is [M4] less than it should have, on [N5] payouts."
    assert language.fill(masked, found, "en") == LINE
    for text in ("Pay bill GV/26-27/104 (Excel row 61) by 1 Oct 2026", "You may pay 31.6% of 41 vendors", "-₹12.50 against ₹1.69 crore"):
        m, f = language.hide(text)
        assert not language.DIGIT.search(language.ANY_MARK.sub("", m)) and language.fill(m, f, "en") == text
    assert "may" in language.hide("You may pay")[0]


@pytest.mark.parametrize("out", ["", "[P1] ಕೊಟ್ಟಿದೆ", "[P1] [M2] [M3] [M3] ಕೊಟ್ಟಿದೆ", "[P1] [M3] [M2] ಕೊಟ್ಟಿದೆ", "[P1] [M2] [M3] 5 ಕೊಟ್ಟಿದೆ",
                                 "[P1] [M2] [M3] ೫ ಕೊಟ್ಟಿದೆ", "[P1] gave [M2] and [M3]"])
def test_bad_translations_are_refused(out):
    source = "[P1] paid [M2] against [M3]"
    assert language.good(source, "[P1] [M2] ಎದುರು [M3] ಕೊಟ್ಟಿದೆ", "kn") and not language.good(source, out, "kn")


def test_ready_made_phrases_all_pass_the_check():
    for lang in ("kn", "hi"):
        assert len(language._seed()[lang]) > 250
        assert all(language.good(t, x, lang) for t, x in language._seed()[lang].items())


@pytest.mark.parametrize("lang,letters", [("kn", "ಕನ್ನಡ"), ("hi", "हिंदी")])
def test_every_amount_survives_translation(monkeypatch, lang, letters):
    fake_ai(monkeypatch, lambda t: f"{letters * 3} {marks(t)}")
    for plan in [p for p in load_plans().values() if p.action == "answer"] + [Plan(action="answer", question="q", report="daily")]:
        a = service.answer_plan("web:x", plan)
        b = language.translate(a, lang)
        assert b.id == a.id and [p.rows for p in b.parts] == [p.rows for p in a.parts]
        for (o, f, i), (o2, f2, i2) in zip(language._walk(a), language._walk(b)):
            x, y = (getattr(o, f), getattr(o2, f2)) if i is None else (getattr(o, f)[i], getattr(o2, f2)[i2])
            assert sorted(re.findall(r"₹[\d,.]*\d", x)) == sorted(re.findall(r"₹[\d,.]*\d", y)), x


def test_the_ai_never_sees_amounts_names_or_dates(monkeypatch):
    bodies = []
    fake_ai(monkeypatch, lambda t: f"ಕನ್ನಡ ಕನ್ನಡ {marks(t)}", bodies)
    monkeypatch.setattr(language, "_seed", dict)
    language.translate(service.answer_plan("web:x", Plan(action="answer", question="q", report="daily")), "kn")
    text = re.sub(r"^\d+\|", "", "\n".join(bodies), flags=re.M)
    assert bodies and "₹" not in text and "Zomato" not in text and "Srinivasa" not in text
    assert not re.search(r"\d", language.ANY_MARK.sub("", text))


def test_if_the_ai_fails_the_answer_stays_english_and_says_so(monkeypatch):
    monkeypatch.setattr(language, "_transport", httpx.MockTransport(lambda r: httpx.Response(500)))
    monkeypatch.setattr(language, "_seed", dict)
    a = service.answer_plan("web:x", load_plans()[1])
    b = language.translate(a, "kn")
    assert b.parts[0].headline.startswith(a.parts[0].headline.split("₹")[0].strip().split()[0]) and "Kannada just now" in b.assumptions[-1]


@pytest.mark.parametrize("text,lang,said", [("₹1,20,126.12", "en", "1 lakh 20 thousand rupees"), ("₹23,00,066.65 (₹23.00 lakh)", "kn", "23 ಲಕ್ಷ ರೂಪಾಯಿ"),
                                            ("₹1,69,43,210.00", "hi", "1 करोड़ 69 लाख रुपये"), ("₹1.69 crore", "en", "1 crore 69 lakh rupees"),
                                            ("₹99,999.60", "en", "1 lakh rupees"), ("₹850.40", "en", "850 rupees"), ("₹0.00", "en", "0 rupees"),
                                            ("-₹3,150.00", "en", "minus 3 thousand rupees")])
def test_spoken_amounts(text, lang, said):
    assert language.spoken_amount(text, lang) == said


def test_which_language_wins(monkeypatch):
    got = {}
    monkeypatch.setattr(service.planner, "make_plan", lambda *a, **k: got["plan"])
    monkeypatch.setattr(language, "translate", lambda a, lang: a.model_copy(update={"language": lang}))

    def ask(text, **kw):
        got["plan"] = Plan(action=kw.pop("action", "answer"), question="q", calls=[Call(tool="payables")], **kw)
        return service.ask("web:z", text)
    assert ask("hello").language == "en"
    assert ask("ಎಷ್ಟು ಬಾಕಿ?").language == "kn"
    assert ask("kitna baki hai", written_in="hi-latin").language == "hi-latin"
    saved = ask("from now on Kannada", action="clarify", reply_in="kn", keep_reply_in=True)
    assert saved.message == language.WORDS["kn"]["saved"] and memory.get_language("web:z") == "kn"
    assert ask("how much?").language == "kn" and ask("in Hindi", reply_in="hi").language == "hi"
    assert memory.get_language("web:z") == "kn"


# voice ----------------------------------------------------------------------------------------------------

def test_hear_sends_the_recording_and_reports_silence(monkeypatch):
    seen = {}

    def handler(request):
        seen["body"], seen["url"] = request.content, str(request.url)
        return httpx.Response(200, json={"transcript": seen.get("say", " Which outlet did best? ")})
    monkeypatch.setattr(voice, "_transport", httpx.MockTransport(handler))
    assert voice.hear(b"OggS") == "Which outlet did best?" and seen["url"].endswith("/asr/transcribe") and b"OggS" in seen["body"]
    seen["say"] = ""
    with pytest.raises(voice.NotHeard, match="any words"):
        voice.hear(b"OggS")
    monkeypatch.setattr(voice, "_transport", httpx.MockTransport(lambda r: httpx.Response(500)))
    with pytest.raises(voice.NotHeard, match="try again"):
        voice.hear(b"OggS")


@pytest.fixture
def phone(sent, monkeypatch):  # noqa: F811
    async def get_file(self, file_id, **kw):
        return File(file_id, "u")

    async def download(self, *a, **k):
        return bytearray(b"OggS")

    async def send_voice(self, chat_id, data, **kw):
        sent.append(("voice", chat_id, data))

    async def say(text, lang):
        return b"MP3"
    monkeypatch.setattr(ExtBot, "get_file", get_file)
    monkeypatch.setattr(ExtBot, "send_voice", send_voice)
    monkeypatch.setattr(File, "download_as_bytearray", download)
    monkeypatch.setattr(voice, "hear", lambda data: "Which outlet did best?")
    monkeypatch.setattr(voice, "say", say)
    return sent


NOTE = {"file_id": "f", "file_unique_id": "u", "duration": 3}


def test_voice_note_is_answered_in_text_then_voice(phone):
    run_updates(tg.build("123:ABC", fake_ask, set()), message(1, voice=NOTE))
    kinds = [s[0] for s in phone if s[0] in ("msg", "voice")]
    assert texts(phone)[0] == "<i>I heard:</i> Which outlet did best?" and kinds[-1] == "voice" and kinds.count("msg") >= 2


def test_voice_failure_and_long_note(phone, monkeypatch):
    async def silent(text, lang):
        return None
    monkeypatch.setattr(voice, "say", silent)
    run_updates(tg.build("123:ABC", fake_ask, set()), message(1, voice=NOTE), message(2, voice={**NOTE, "duration": 90}))
    assert not [s for s in phone if s[0] == "voice"] and len(texts(phone)) >= 3 and "one minute" in texts(phone)[-1]


def test_language_button(phone):
    press = {"update_id": 5, "callback_query": {"id": "cb", "chat_instance": "x", "data": "l:kn", "from": {"id": 111, "is_bot": False, "first_name": "T"},
             "message": {"message_id": 1, "date": 1, "chat": {"id": 111, "type": "private"}, "text": "x"}}}
    run_updates(tg.build("123:ABC", fake_ask, set()), press)
    assert memory.get_language("tg:111") == "kn" and texts(phone) == [language.WORDS["kn"]["saved"]]


def test_web_voice(phone, monkeypatch):
    client = TestClient(api.create_app(fake_ask))
    head = {"X-Chat-Id": CHAT_A}
    monkeypatch.setattr(voice, "hear", lambda data, kind: f"heard {kind}")
    assert client.post("/api/voice", content=b"RIFF1234", headers=head).json() == {"text": "heard WAV"}
    assert client.post("/api/voice", content=b"<html>", headers=head).status_code == 422
    assert client.post("/api/voice", content=b"RIFF" + b"0" * voice.MAX_BYTES, headers=head).status_code == 413
    aid = client.post("/api/ask", json={"text": "hi"}, headers=head).json()["id"]
    r = client.get(f"/api/answers/{aid}/voice?lang=en", headers=head)
    assert r.status_code == 200 and r.content == b"MP3"
    assert client.get(f"/api/answers/{aid}/voice?lang=fr", headers=head).status_code == 422
    assert client.get(f"/api/answers/{aid}/voice", headers={"X-Chat-Id": "b" * 20}).status_code == 404
