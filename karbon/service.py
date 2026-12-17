"""One question in, one checked answer out. The page and Telegram both call only ask()."""
import logging
import secrets
import time
from datetime import datetime, timezone

from . import combine, db, language, layout, memory, planner, report, rules
from .contracts import Answer, Call, Check, Part, Plan, Record, Result
from .tools import run_call

log = logging.getLogger("karbon")
_HIDDEN = {"values", "entities", "proof"}
SORRY = "I couldn't process that. Please try again."


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _run_one(call: Call, title: str) -> Result:
    """A tool that fails gives a part with no number; the other parts are still sent."""
    try:
        return layout.dress(run_call(db.q, call, title), call)
    except (ValueError, db.QueryTimeout) as e:
        reason = str(e)
    except Exception:
        log.exception("tool %s failed", call.tool)
        reason = "something went wrong while looking it up"
    return Result(tool=call.tool, status="check_failed", headline=f"I couldn't work out this part: {reason}.".replace("..", "."),
                  check=Check(status="failed", text="Not calculated, so no number is shown."), source="None")


def _shown(r: Result, show_all: bool) -> Part:
    p = Part(**r.model_dump(exclude=_HIDDEN))
    p.total_rows = len(p.rows)
    if not show_all:
        p.rows = p.rows[: rules.MAX_ROWS]
    return p


def answer_plan(chat_id: str, plan: Plan) -> Answer:
    """Everything after the AI step. Tests call this with a ready plan."""
    answer = Answer(id=secrets.token_hex(6), status=plan.action, question=plan.question, title=plan.title,
                    assumptions=plan.assumptions, message=plan.message, show_all=plan.show_all, format=plan.format)
    if plan.action == "clarify":  # remember what was asked back, so the user's short reply makes sense
        memory.save(chat_id, Record(time=_now(), question=f"{plan.question} (You asked back: {plan.message})", calls=[],
                                    entities=[], answer=answer, results=[]))
    if plan.action != "answer":
        return answer
    calls = report.lookups(plan) if plan.report else plan.calls
    results = [_run_one(c, plan.title) for c in calls]
    answer.parts = [_shown(r, plan.show_all) for r in results]
    if all(r.status == "check_failed" for r in results):
        answer.status = "error"
        return answer
    answer.combined = combine.run(plan, results) if plan.combine else []
    question = plan.question
    if plan.report:
        report.finish(answer, plan, results)
        question += f" (Answered with report: {plan.report})"
    if any(r.status == "ok" for r in results):
        memory.save(chat_id, Record(time=_now(), question=question,
                                    calls=plan.calls, entities=[e for r in results for e in r.entities][:5],
                                    answer=answer, results=results))
    return answer


def make_report(chat_id: str, name: str = "daily") -> Answer:
    """A ready-made report without the AI, for the nightly send and /report."""
    answer = answer_plan(chat_id, Plan(action="answer", question=report.NAMES[name], report=name, format="pdf"))
    return _in_language(answer, memory.get_language(chat_id) or "en")


def _in_language(answer: Answer, lang: str) -> Answer:
    try:
        return language.translate(answer, lang)
    except Exception:
        log.exception("translation failed")
        return answer


def ask(chat_id: str, text: str) -> Answer:
    start, plan = time.monotonic(), None
    try:
        plan = planner.make_plan(text, memory.recent(chat_id))
        if plan.keep_reply_in and plan.reply_in:
            memory.set_language(chat_id, plan.reply_in)
        if plan.keep_reply_in and plan.reply_in and plan.action != "answer":
            answer = Answer(id=secrets.token_hex(6), status="clarify", question=text, message=language.WORDS[plan.reply_in[:2]]["saved"],
                            language=plan.reply_in)
        else:
            # A request in the message wins, then the saved choice, then the language it was written in.
            lang = plan.reply_in or memory.get_language(chat_id) or language.written_in(text) or plan.written_in
            answer = _in_language(answer_plan(chat_id, plan), lang)
        answer.speak = plan.speak
    except planner.PlanError as e:
        answer = Answer(id=secrets.token_hex(6), status="error", question=text, message=str(e) or SORRY)
    except Exception:
        log.exception("ask failed")
        answer = Answer(id=secrets.token_hex(6), status="error", question=text, message=SORRY)
    log.info("question=%r plan=%s status=%s rows=%s seconds=%.1f", text[:200],
             [c.model_dump(exclude_defaults=True) for c in plan.calls] if plan else None, answer.status,
             [p.total_rows for p in answer.parts], time.monotonic() - start)
    return answer
