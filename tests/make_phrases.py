"""Translates the sentences of the sample questions and reports ahead of time, into karbon/phrases.json. Costs a little money.
Run: .venv/Scripts/python.exe -X utf8 -m tests.make_phrases. The file holds no amounts, dates or names: they are hidden first."""
import json
import os
import tempfile

os.environ["KARBON_MEMORY"] = tempfile.mktemp(".sqlite")
from karbon import language, service  # noqa: E402
from karbon.contracts import Call, Plan  # noqa: E402
from karbon.main import load_env  # noqa: E402
from tests.conftest import load_plans  # noqa: E402

load_env()
plans = [p for p in load_plans().values() if p.action == "answer"]
plans += [Plan(action="answer", question="q", report=n) for n in ("daily", "sales", "payouts", "dues")]
plans += [Plan(action="answer", question="q", report="outlet", report_outlet=o) for o in ("Koramangala", "Jayanagar")]
plans += [Plan(action="answer", question="q", report=n, report_months=[m]) for n in ("sales", "payouts") for m in ("2026-10", "2026-11")]
plans += [Plan(action="answer", question="q", calls=[Call(tool="priority", budget=b)]) for b in ("500000", "Zomato", "Swiggy", "both")]
lines: dict[str, None] = {}
for p in plans:
    a = service.answer_plan("web:seed", p)
    for o, f, i in language._walk(a):
        lines[language.hide(getattr(o, f) if i is None else getattr(o, f)[i])[0]] = None
words = [t for t in lines if sum(c.isalpha() for c in language.ANY_MARK.sub("", t)) > 1]
out = {}
for lang in ("kn", "hi"):
    got = {t: x for t, x in language._seed().get(lang, {}).items() if t in lines}
    for _ in range(3):
        todo = [t for t in words if t not in got]
        for k in range(0, len(todo), 48):
            got |= language.phrases(todo[k:k + 48], lang)
    out[lang] = {t: got[t] for t in sorted(got)}
    print(lang, len(out[lang]), "of", len(words), flush=True)
    language.SEED.write_text(json.dumps({**language._seed(), **out}, ensure_ascii=False, indent=0), encoding="utf-8")
