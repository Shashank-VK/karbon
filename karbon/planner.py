"""The one AI call: question in, Plan out. The AI never sees query results."""
import json
import logging
import os
import re
import time
from datetime import date

import httpx
from pydantic import ValidationError

from karbon import rules
from karbon.contracts import ACCEPTS, Call, Plan, Recent
from karbon.prompt import BILL_TO, CATEGORIES, SYSTEM_PROMPT

CALL_TIMEOUT = 15.0
TOTAL_TIMEOUT = 30.0
MAX_TEXT = 1000
OPENROUTER_URL = "https://openrouter.ai/api/v1"
GEMINI = ("https://generativelanguage.googleapis.com/v1beta/openai", "gemini-flash-latest")  # second AI service, used when Meta fails
_transport = None  # tests put an httpx.MockTransport here
log = logging.getLogger("karbon")
MODELS = ("muse-ember-1.1", "muse-ember-1.0", "muse-spark-1.2")  # tried in order; Meta does not offer every model everywhere
missing: set[str] = set()  # models Meta said it cannot find, so they are not asked for again until a restart
sees = None  # the models Meta lists for this key, looked up after the first "not found"; shown by /api/health
last_problem = ""  # why the latest AI call failed, such as "http 403"; shown by /api/health


class PlanError(Exception):
    """The message is safe to show to the user."""


class _Failed(Exception):
    """One AI call failed: timeout, HTTP error, refusal or empty reply."""


def _schema() -> dict:
    """Strict JSON schema from the Plan model: no defaults, every property required."""
    def fix(node):
        if isinstance(node, dict):
            node.pop("default", None)
            node.pop("title", None)
            if "properties" in node:
                node["required"] = list(node["properties"])
                node["additionalProperties"] = False
                for prop in node["properties"].values():
                    fix(prop)
            for k, v in node.items():
                if k != "properties":
                    fix(v)
        elif isinstance(node, list):
            for v in node:
                fix(v)
        return node
    return fix(Plan.model_json_schema())


SCHEMA = _schema()


# ---------- checks ----------

def _bad_text(text: str) -> bool:
    """True if text has a rupee sign or a number of 4 or more digits that is not a year."""
    if "₹" in text or re.search(r"\b(crores?|lakhs?|lacs?)\b", text, re.I):
        return True
    for t in re.findall(r"\d+(?:,\d+)*", text):
        n = t.replace(",", "")
        if len(n) >= 4 and not (len(n) == 4 and "," not in t and n[:2] in ("19", "20")):
            return True
    return False


def clean(plan: Plan) -> Plan:
    """Drop AI-written text that looks like an amount from the data."""
    fallback = ("I could not answer that from this data." if plan.action == "refuse"
                else "Please tell me a little more about what you want to know." if plan.action == "clarify" else "")
    return plan.model_copy(update={
        "title": "" if _bad_text(plan.title) else plan.title,
        "assumptions": [a for a in plan.assumptions if not _bad_text(a)],
        "message": fallback if plan.message and _bad_text(plan.message) else plan.message,
        "combine": [c.model_copy(update={"label": "Result"}) if _bad_text(c.label) else c for c in plan.combine],
    })


def _tidy(plan: Plan) -> Plan:
    """Clear fields that repeat or say nothing, so they do not cost a retry. Real filters are never dropped."""
    for c in plan.calls:
        if c.tool != "sql":
            c.units = []
        if c.tool == "payables" and c.due_group == "overdue":
            c.overdue_only = False
    if plan.action != "answer":
        plan.report = ""
    if plan.report not in ("", "custom"):
        plan.calls, plan.combine = [], []
    return plan


def _date(s: str) -> date | None:
    try:
        return date.fromisoformat(s)
    except ValueError:
        return None


def _call_errors(i: int, c: Call) -> list[str]:
    e, p = [], f"Call {i}"
    for name in Call.model_fields:
        if name != "tool" and getattr(c, name) != Call.model_fields[name].default and name not in ACCEPTS[c.tool]:
            e.append(f"{p}: the {c.tool} tool does not accept {name}. Leave it empty.")
    if c.months and (c.date_from or c.date_to):
        e.append(f"{p}: use months or dates, not both.")
    if c.date_from or c.date_to:
        d1, d2 = _date(c.date_from), _date(c.date_to)
        if not (c.date_from and c.date_to):
            e.append(f"{p}: give both date_from and date_to.")
        elif d1 is None or d2 is None:
            e.append(f"{p}: dates must be valid YYYY-MM-DD.")
        elif not (rules.DATA_START <= d1 <= d2 <= rules.DATA_END):
            e.append(f"{p}: dates must be inside {rules.DATA_START} to {rules.DATA_END}, with date_from not after date_to.")
        elif c.tool == "sales_to_bank" and d1 != d2:
            e.append(f"{p}: sales_to_bank needs one day: date_from and date_to the same.")
    if c.tool == "payouts":
        if any(ch not in rules.PLATFORMS for ch in c.channels):
            e.append(f"{p}: payouts channels can only be Swiggy or Zomato.")
        if c.group_by not in ("", "outlet", "channel", "month"):
            e.append(f"{p}: payouts group_by can only be outlet, channel or month.")
    if c.category and c.category not in CATEGORIES:
        e.append(f"{p}: category must be one of: {'; '.join(CATEGORIES)}.")
    if c.bill_to and c.bill_to not in BILL_TO:
        e.append(f"{p}: bill_to must be one of: {'; '.join(BILL_TO)}.")
    if c.budget not in ("", "both", *rules.PLATFORMS) and not (re.fullmatch(r"\d{1,12}(\.\d{1,2})?", c.budget) and float(c.budget) > 0):
        e.append(f"{p}: budget must be a plain number of rupees, or Zomato, Swiggy or both.")
    if c.tool == "priority" and c.months and c.budget not in ("both", *rules.PLATFORMS):
        e.append(f"{p}: priority uses months only when budget is Zomato, Swiggy or both.")
    if c.tool == "sql":
        if not c.sql.strip():
            e.append(f"{p}: sql is empty.")
        else:
            from karbon import sql_guard
            why = sql_guard.problem(c.sql, list(c.units))
            if why:
                e.append(f"{p}: SQL problem: {why}")
    return e


def plan_errors(plan: Plan) -> list[str]:
    """Problems with a plan, in plain words. An empty list means it can run."""
    e = []
    if plan.action != "answer":
        if not plan.message.strip():
            e.append("clarify and refuse need a message.")
        if plan.calls or plan.combine:
            e.append("clarify and refuse must have no calls and no combine.")
        return e
    if plan.report == "outlet" and not plan.report_outlet:
        e.append("The outlet report needs report_outlet.")
    if plan.report not in ("", "custom"):  # code knows the lookups
        return e
    if not 1 <= len(plan.calls) <= 3:
        e.append("An answer needs 1 to 3 calls.")
    if len(plan.combine) > 2:
        e.append("Use at most 2 combine items.")
    for i, c in enumerate(plan.calls, 1):
        e += _call_errors(i, c)
    n = len(plan.calls)
    pos = [(cb.left_call, cb.right_call) for cb in plan.combine]
    if any(not (1 <= a <= n and 1 <= b <= n) for a, b in pos):
        e.append("A combine item points to a call that does not exist.")
    elif plan.combine and not e:
        from karbon import combine
        e += list(combine.errors(plan))
    return e


# ---------- the call ----------

def meta_models() -> list[str]:
    """The models to try, without the ones Meta could not find. Never empty."""
    models = [os.environ["KARBON_MODEL"]] if os.environ.get("KARBON_MODEL") else list(MODELS)
    return [m for m in models if m not in missing] or models[:1]


def _providers() -> list[tuple[str, str, str]]:
    """(base url, key, model) for the main AI and the ones that take over when it fails."""
    out = [(os.environ.get("META_BASE_URL") or "https://api.meta.ai/v1", os.environ.get("META_API_KEY", ""), meta_models()[0])]
    if os.environ.get("GEMINI_API_KEY"):
        out.append((GEMINI[0], os.environ["GEMINI_API_KEY"], GEMINI[1]))
    if os.environ.get("KARBON_FALLBACK_MODEL"):
        out.append((OPENROUTER_URL, os.environ.get("OPENROUTER_API_KEY", ""), os.environ["KARBON_FALLBACK_MODEL"]))
    return out


def _not_found(base: str, key: str, model: str) -> None:
    global sees
    missing.add(model)
    if sees is None:
        try:
            with httpx.Client(transport=_transport, timeout=5) as client:
                r = client.get(f"{base.rstrip('/')}/models", headers={"Authorization": f"Bearer {key}"})
            sees = sorted(x["id"] for x in r.json()["data"])
        except (httpx.HTTPError, ValueError, KeyError, TypeError):
            sees = []
        log.error("Meta lists these models here: %s", sees)


def _post(provider, messages: list[dict], deadline: float) -> str:
    global last_problem
    base, key, model = provider
    left = deadline - time.monotonic()
    if left <= 0 or not key:
        raise _Failed
    body = {"model": model, "messages": messages, "reasoning_effort": os.environ.get("KARBON_EFFORT") or "low",
            "response_format": {"type": "json_schema", "json_schema": {"name": "plan", "strict": True, "schema": SCHEMA}}}
    try:
        with httpx.Client(transport=_transport, timeout=min(CALL_TIMEOUT, left)) as client:
            r = client.post(f"{base.rstrip('/')}/chat/completions", json=body, headers={"Authorization": f"Bearer {key}"})
        r.raise_for_status()
        choice = r.json()["choices"][0]
        msg = choice["message"]
        text = msg.get("content") or ""
    except (httpx.HTTPError, ValueError, KeyError, IndexError, TypeError) as e:
        code = e.response.status_code if isinstance(e, httpx.HTTPStatusError) else ""
        last_problem = f"http {code}" if code else type(e).__name__
        # The body says what the service disliked. The key is only in our request, but is removed all the same.
        log.error("AI call failed: %s model=%s %s", last_problem, model, e.response.text[:300].replace(key, "***") if code else "")
        if code == 404 and "meta" in base:
            _not_found(base, key, model)
            if meta_models()[0] not in missing:
                return _post((base, key, meta_models()[0]), messages, deadline)
        raise _Failed from None
    last_problem = ""
    if msg.get("refusal") or choice.get("finish_reason") == "length" or not text.strip():
        raise _Failed
    return text


def _parse(text: str) -> tuple[Plan | None, list[str]]:
    try:
        return _tidy(Plan.model_validate_json(text)), []
    except ValidationError as e:
        return None, [f"{'.'.join(map(str, x['loc']))}: {x['msg']}" for x in e.errors()[:5]]
    except ValueError:
        return None, ["The reply was not valid JSON."]


def make_plan(text: str, recent: list[Recent]) -> Plan:
    """One AI call, the fallback on a failed call, and one retry with the errors on an invalid plan."""
    deadline = time.monotonic() + TOTAL_TIMEOUT
    history = [{"question": r.question, "calls": [c.model_dump(exclude_defaults=True) for c in r.calls],
                "entities": r.entities} for r in recent[-3:]]
    messages = [{"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": json.dumps({"recent": history, "question": text[:MAX_TEXT]}, ensure_ascii=False)}]
    for provider in _providers():
        try:
            raw = _post(provider, messages, deadline)
        except _Failed:
            continue
        plan, errors = _parse(raw)
        errors = errors or plan_errors(plan)
        if errors:
            messages += [{"role": "assistant", "content": raw},
                         {"role": "user", "content": "That plan has problems. Return the full corrected plan.\n- "
                          + "\n- ".join(errors)}]
            try:
                plan, errors = _parse(_post(provider, messages, deadline))
            except _Failed:
                break
            errors = errors or plan_errors(plan)
            if errors:
                break
        return clean(plan)
    raise PlanError("I could not work out how to answer that. Please try again, or ask it another way.")
