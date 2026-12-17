import pytest

from karbon import db, memory, planner, service
from karbon.contracts import Check, Plan, Call, Result, Value


@pytest.fixture(autouse=True)
def own_memory(tmp_path, monkeypatch):
    monkeypatch.setenv("KARBON_MEMORY", str(tmp_path / "m.sqlite"))


def fake(status="ok", **k):
    return Result(tool="sales", status=status, headline="h", check=Check(status="passed", text="c"), source="s", **k)


def plan(n=1, **k):
    return Plan(action="answer", question="q", calls=[Call(tool="sales")] * n, **k)


def test_cuts_rows_but_keeps_the_count(monkeypatch):
    monkeypatch.setattr(service, "run_call", lambda q, c, t: fake(columns=["a"], units=["text"], rows=[["x"]] * 25, entities=["E"]))
    a = service.answer_plan("web:chat-one-00000000", plan())
    assert len(a.parts[0].rows) == 10 and a.parts[0].total_rows == 25
    assert len(service.answer_plan("web:chat-one-00000000", plan(show_all=True)).parts[0].rows) == 25
    assert len(memory.get("web:chat-one-00000000", a.id).results[0].rows) == 25
    assert memory.get("web:other-chat-0000000", a.id) is None
    assert memory.recent("web:chat-one-00000000")[-1].entities == ["E"]


def test_one_bad_part_keeps_the_good_one(monkeypatch):
    calls = iter([fake(), RuntimeError("secret detail")])

    def run(q, c, t):
        r = next(calls)
        if isinstance(r, Exception):
            raise r
        return r
    monkeypatch.setattr(service, "run_call", run)
    a = service.answer_plan("web:c", plan(2))
    assert a.status == "answer" and [p.status for p in a.parts] == ["ok", "check_failed"]
    assert "secret" not in a.model_dump_json()


def test_all_checks_failed_is_an_error_and_not_saved(monkeypatch):
    monkeypatch.setattr(service, "run_call", lambda *a: fake("check_failed"))
    a = service.answer_plan("web:c", plan())
    assert a.status == "error" and memory.get("web:c", a.id) is None


def test_ai_down_gives_a_plain_message(monkeypatch):
    def down(*a):
        raise planner.PlanError("The AI service is not answering. Please try again.")
    monkeypatch.setattr(planner, "make_plan", down)
    a = service.ask("web:c", "hello")
    assert a.status == "error" and "try again" in a.message and not a.parts


def test_every_sample_plan_runs(sample_plans):
    for n, p in sample_plans.items():
        a = service.answer_plan("web:c", p)
        assert a.status == p.action, (n, [x.headline for x in a.parts])
        assert all(x.status == "ok" for x in a.parts), (n, [x.headline for x in a.parts])


def test_remembers_what_it_asked_back():
    service.answer_plan("web:ask", Plan(action="clarify", question="How is it doing?", message="Sales or cash?"))
    assert "You asked back: Sales or cash?" in memory.recent("web:ask")[-1].question
