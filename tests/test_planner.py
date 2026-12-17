import json
import re
import sys
import types

import httpx
import pytest

import karbon
from karbon import db, planner, prompt
from karbon.contracts import Call, Combine, Plan, Recent
from tests.conftest import load_plans


@pytest.fixture(autouse=True)
def fakes(monkeypatch):
    """Fake sql_guard and combine (other builders write the real ones) and a fake environment."""
    guard = types.SimpleNamespace(problem=lambda sql, units: "bad sql" if "drop" in sql else "")
    comb = types.SimpleNamespace(errors=lambda plan: ["bad combine"] if plan.combine and plan.combine[0].label == "oops" else [])
    for name, mod in (("sql_guard", guard), ("combine", comb)):
        monkeypatch.setitem(sys.modules, f"karbon.{name}", mod)
        monkeypatch.setattr(karbon, name, mod, raising=False)
    for k in ("KARBON_MODEL", "KARBON_FALLBACK_MODEL", "KARBON_EFFORT", "META_BASE_URL", "OPENROUTER_API_KEY", "GEMINI_API_KEY"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("META_API_KEY", "secret-meta-key")


GOOD = Plan(action="answer", question="q", calls=[Call(tool="sales", months=["2026-11"], group_by="outlet", measure="total")])


def reply(plan_or_text, **extra):
    text = plan_or_text if isinstance(plan_or_text, str) else plan_or_text.model_dump_json()
    return httpx.Response(200, json={"choices": [{"message": {"content": text, **extra}, "finish_reason": "stop"}]})


def serve(monkeypatch, *steps):
    """Each step is a Response, or an exception to raise. Returns the list of requests seen."""
    seen, it = [], iter(steps)

    def handler(request):
        seen.append(request)
        step = next(it)
        if isinstance(step, Exception):
            raise step
        return step
    monkeypatch.setattr(planner, "_transport", httpx.MockTransport(handler))
    return seen


# ---------- prompt ----------

def test_prompt_has_no_amounts():
    text = re.sub(r"\d{4}-\d{2}-\d{2}", "", prompt.SYSTEM_PROMPT)
    text = re.sub(r"\b(19|20)\d\d\b", "", text)
    assert "₹" not in text
    assert re.findall(r"\d[\d,]{3,}", text) == []


def test_prompt_names_match_database():
    assert prompt.CATEGORIES == sorted(r["category"] for r in db.q("select distinct category from vendors"))
    assert prompt.CATEGORIES == sorted(r["category"] for r in db.q("select distinct category from bills"))
    assert sorted(prompt.BILL_TO) == sorted(r["bill_to"] for r in db.q("select distinct bill_to from bills"))
    assert prompt.BANK_CATEGORIES == sorted(r["category"] for r in db.q("select distinct category from bank"))


def test_prompt_examples_are_valid_plans():
    for question, plan in prompt.EXAMPLES:
        p = Plan(**plan)
        assert planner.plan_errors(p) == [], question
        assert planner.clean(p) == p, question


def test_schema_is_strict():
    def walk(n):
        if isinstance(n, dict):
            assert "default" not in n
            if "properties" in n:
                assert n["required"] == list(n["properties"]) and n["additionalProperties"] is False
            for v in n.values():
                walk(v)
        elif isinstance(n, list):
            for v in n:
                walk(v)
    walk(planner.SCHEMA)


# ---------- plan_errors ----------

def test_sample_plans_have_no_errors():
    for k, p in load_plans().items():
        assert planner.plan_errors(p) == [], k


def err(**kw):
    return planner.plan_errors(Plan(**{"action": "answer", "question": "q", **kw}))


def call(**kw):
    return err(calls=[Call(**kw)])


def test_call_count_and_actions():
    assert err() and err(calls=[Call(tool="cash")] * 4)
    assert err(action="refuse") and err(action="clarify", message="m", calls=[Call(tool="cash")])
    assert err(action="refuse", message="no") == []


def test_fields_dates_and_names():
    assert call(tool="cash", pay="none") == []
    assert call(tool="cash", outlets=["JP Nagar"])
    assert call(tool="sales", units=["money"])
    assert call(tool="sales", months=["2026-10"], date_from="2026-10-01", date_to="2026-10-02")
    assert call(tool="sales", date_from="2026-10-01")
    assert call(tool="sales", date_from="2026-10-05", date_to="2026-10-01")
    assert call(tool="sales", date_from="2026-12-01", date_to="2026-12-02")
    assert call(tool="sales", date_from="2026-13-01", date_to="2026-13-02")
    assert call(tool="sales", date_from="2026-10-01", date_to="2026-10-02") == []
    assert call(tool="sales_to_bank", date_from="2026-10-01", date_to="2026-10-02")
    assert call(tool="sales_to_bank", date_from="2026-10-01", date_to="2026-10-01") == []
    assert call(tool="payouts", channels=["Dine-in"])
    assert call(tool="payouts", group_by="day")
    assert call(tool="payouts", group_by="month", channels=["Zomato"]) == []
    assert call(tool="payables", category="Dairy") == []
    assert call(tool="payables", category="Fish")
    assert call(tool="payables", bill_to="Staff Canteen (CK)") == []
    assert call(tool="payables", bill_to="Mars")


def test_sql_and_combine_checks():
    assert call(tool="sql", sql="select 1 as a", units=["count"]) == []
    assert call(tool="sql", sql="drop table x", units=["count"]) == ["Call 1: SQL problem: bad sql"]
    assert call(tool="sql")
    two = [Call(tool="cash"), Call(tool="cash")]
    c = Combine(op="subtract", left_call=1, left_value="a", right_call=2, right_value="b", label="ok")
    assert err(calls=two, combine=[c]) == []
    assert err(calls=two, combine=[c.model_copy(update={"right_call": 3})])
    assert err(calls=two, combine=[c.model_copy(update={"label": "oops"})]) == ["bad combine"]


def test_clean_drops_amounts():
    c = Combine(op="add", left_call=1, left_value="a", right_call=1, right_value="b", label="Total ₹5")
    p = planner.clean(Plan(action="answer", question="q", title="Sales 1,20,126", combine=[c],
                           assumptions=["Last month means November 2026", "About 54600 owed"]))
    assert p.title == "" and p.assumptions == ["Last month means November 2026"] and p.combine[0].label == "Result"
    assert "₹" not in planner.clean(Plan(action="refuse", question="q", message="You have ₹5 left")).message
    assert planner.clean(Plan(action="refuse", question="q", message="Data ends 30 Nov 2026")).message == "Data ends 30 Nov 2026"


# ---------- make_plan ----------

def test_good_plan_and_request(monkeypatch):
    seen = serve(monkeypatch, reply(GOOD))
    recent = [Recent(question="earlier", calls=[Call(tool="cash")], entities=["Koramangala"])]
    assert planner.make_plan("x" * 2000, recent) == GOOD
    req = seen[0]
    assert str(req.url) == "https://api.meta.ai/v1/chat/completions"
    body = json.loads(req.content)
    assert body["model"] == "muse-ember-1.1" and body["reasoning_effort"] == "low"
    assert body["response_format"]["json_schema"]["strict"] is True
    user = json.loads(body["messages"][1]["content"])
    assert len(user["question"]) == 1000 and user["recent"][0]["calls"] == [{"tool": "cash"}]
    assert body["messages"][0]["content"] == prompt.SYSTEM_PROMPT


def test_bad_then_good(monkeypatch):
    bad = GOOD.model_copy(update={"calls": []})
    seen = serve(monkeypatch, reply(bad), reply(GOOD))
    assert planner.make_plan("q", []) == GOOD
    assert len(seen) == 2 and "1 to 3 calls" in json.loads(seen[1].content)["messages"][-1]["content"]


def test_bad_twice(monkeypatch):
    bad = GOOD.model_copy(update={"calls": []})
    seen = serve(monkeypatch, reply(bad), reply(bad), reply(GOOD))
    with pytest.raises(planner.PlanError) as e:
        planner.make_plan("q", [])
    assert len(seen) == 2 and "secret" not in str(e.value)


def test_not_json_then_good(monkeypatch):
    serve(monkeypatch, reply("not json"), reply(GOOD))
    assert planner.make_plan("q", []) == GOOD


def test_timeout_without_fallback(monkeypatch):
    seen = serve(monkeypatch, httpx.ReadTimeout("slow"))
    with pytest.raises(planner.PlanError) as e:
        planner.make_plan("q", [])
    assert len(seen) == 1 and "secret" not in str(e.value)


@pytest.mark.parametrize("first", [httpx.ReadTimeout("slow"), httpx.Response(500), reply("", refusal="no"), reply("")])
def test_fallback(monkeypatch, first):
    monkeypatch.setenv("KARBON_FALLBACK_MODEL", "other/model")
    monkeypatch.setenv("OPENROUTER_API_KEY", "secret-or-key")
    seen = serve(monkeypatch, first, reply(GOOD))
    assert planner.make_plan("q", []) == GOOD
    assert str(seen[1].url) == "https://openrouter.ai/api/v1/chat/completions"
    assert json.loads(seen[1].content)["model"] == "other/model"
    assert seen[1].headers["authorization"] == "Bearer secret-or-key"


def test_fallback_also_fails(monkeypatch):
    monkeypatch.setenv("KARBON_FALLBACK_MODEL", "other/model")
    monkeypatch.setenv("OPENROUTER_API_KEY", "k")
    serve(monkeypatch, httpx.Response(500), httpx.ReadTimeout("slow"))
    with pytest.raises(planner.PlanError):
        planner.make_plan("q", [])


def test_client_names_match_the_data(q):
    from karbon.prompt import CLIENTS
    assert {r["client"] for r in q("select distinct client from catering")} == set(CLIENTS)


def test_a_failed_call_says_why_without_the_key(monkeypatch, caplog):
    monkeypatch.setattr(planner, "_transport", httpx.MockTransport(lambda r: httpx.Response(403, text="blocked secret-meta-key")))
    with pytest.raises(planner.PlanError):
        planner.make_plan("hello", [])
    assert planner.last_problem == "http 403" and "blocked" in caplog.text and "secret-meta-key" not in caplog.text
    monkeypatch.setattr(planner, "last_problem", "")


def test_a_model_meta_does_not_offer_is_skipped_for_the_next_one(monkeypatch):
    asked = []

    def handler(request):
        if request.url.path.endswith("/models"):
            return httpx.Response(200, json={"data": [{"id": "muse-ember-1.0"}]})
        asked.append(json.loads(request.content)["model"])
        if asked[-1] == "muse-ember-1.1":
            return httpx.Response(404, json={"error": {"code": "model_not_found"}})
        return httpx.Response(200, json={"choices": [{"message": {"content": GOOD.model_dump_json()}}]})
    monkeypatch.setattr(planner, "_transport", httpx.MockTransport(handler))
    monkeypatch.setattr(planner, "missing", set())
    monkeypatch.setattr(planner, "sees", None)
    assert planner.make_plan("sales?", []).action == "answer" and planner.make_plan("again?", []).action == "answer"
    assert asked == ["muse-ember-1.1", "muse-ember-1.0", "muse-ember-1.0"]
    assert planner.missing == {"muse-ember-1.1"} and planner.sees == ["muse-ember-1.0"] and planner.last_problem == ""


def test_gemini_takes_over_when_meta_fails(monkeypatch):
    asked = []

    def handler(request):
        asked.append((request.url.host, json.loads(request.content)["model"]))
        if "meta" in request.url.host:
            return httpx.Response(500)
        return httpx.Response(200, json={"choices": [{"message": {"content": GOOD.model_dump_json()}}]})
    monkeypatch.setattr(planner, "_transport", httpx.MockTransport(handler))
    monkeypatch.setattr(planner, "missing", set())
    monkeypatch.setenv("GEMINI_API_KEY", "g")
    assert planner.make_plan("sales?", []).action == "answer"
    assert asked == [("api.meta.ai", "muse-ember-1.1"), ("generativelanguage.googleapis.com", "gemini-flash-latest")]
