"""Ask the real bot the questions in tests/questions.yaml and compare with the oracle numbers.

    python tests/ask_live.py [--ids 1-8,20] [--wordings 1|3]

This makes PAID AI calls. Run it by hand. --wordings 1 asks the original text; 3 also asks the two rewordings.
A follow-up thread (a question and the ones after it) gets a fresh chat for each wording.
"""
from __future__ import annotations

import argparse
import re
import sys
import time
from decimal import Decimal
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]

import oracle  # noqa: E402
from test_answers import parse_cell  # noqa: E402


def parse_ids(text: str | None, everything: list[int]) -> list[int]:
    if not text:
        return everything
    out: list[int] = []
    for part in text.split(","):
        a, _, b = part.partition("-")
        out += range(int(a), int(b or a) + 1)
    return [i for i in out if i in everything]


def numbers(results, answer) -> list[Decimal]:
    """Every number the answer holds: exact values, table cells, and the combined sentences."""
    nums = [v.value for r in results for v in r.values.values()]
    for r in results:
        for row in list(r.rows) + [r.total]:
            nums += [n for n in (parse_cell(c) for c in row) if n is not None]
    for text in answer.combined:
        nums += [Decimal(m.replace(",", "")) for m in re.findall(r"\d[\d,]*\.\d\d", text)]
    return nums


def differences(q: dict, answer, results) -> list[str]:
    bad = []
    if answer.status != q["action"]:
        bad.append(f"action {answer.status}, expected {q['action']}")
    if q.get("part_status") and not any(p.status == q["part_status"] for p in answer.parts):
        bad.append(f"no part with status {q['part_status']}")
    if answer.status != "answer":
        return bad
    nums = numbers(results, answer)
    for name, text in (q.get("expect") or {}).items():
        want = Decimal(text)
        got = next((r.values[name].value for r in results if name in r.values), None)
        if got is not None:
            if not oracle.same(name, want, got):
                bad.append(f"{name} is {got}, expected {want}")
        elif want != 0 and not any(oracle.same(name, want, n) for n in nums):
            bad.append(f"{name} {want} not found")
    for text in q.get("expect_any") or []:
        if not any(oracle.q2(n) == oracle.q2(Decimal(text)) for n in nums):
            bad.append(f"number {text} not found")
    return bad


def threads(qs: dict[int, dict], chosen: list[int]) -> list[list[int]]:
    """Chains of question ids: a question and its follow-ups, parents first. Parents of chosen ones are added."""
    need = set(chosen)
    for i in chosen:
        while qs[i]["after"]:
            i = qs[i]["after"]
            need.add(i)
    chains = []
    for root in sorted(i for i in need if not qs[i]["after"]):
        chain, nxt = [root], root
        while True:
            kids = sorted(i for i in need if qs[i]["after"] == nxt)
            if not kids:
                break
            nxt = kids[0]
            chain.append(nxt)
        chains.append(chain)
    return chains


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--ids", help="for example 1-8,20")
    ap.add_argument("--wordings", type=int, choices=(1, 3), default=1)
    args = ap.parse_args()

    qs = {q["id"]: q for q in yaml.safe_load((HERE / "questions.yaml").read_text(encoding="utf-8"))}
    chosen = parse_ids(args.ids, sorted(qs))

    from karbon import main as app  # keys are read by name from .env; nothing is printed
    app.load_env()
    from karbon import memory, service

    passed = failed = 0
    started = time.time()
    run_id = int(started)
    for chain in threads(qs, chosen):
        for w in range(args.wordings):
            chat_id = f"live-{run_id}-{chain[0]}-{w}"
            for i in chain:
                q = qs[i]
                words = [q["question"]] + list(q.get("wordings") or [])
                text = words[w] if w < len(words) else q["question"]
                t0 = time.time()
                answer = service.ask(chat_id, text)
                secs = time.time() - t0
                record = memory.get(chat_id, answer.id) if answer.status == "answer" else None
                results = record.results if record else []
                tools = ",".join(c.tool for c in record.calls) if record else "-"
                bad = differences(q, answer, results)
                if i not in chosen:
                    continue  # asked only to set up a follow-up
                passed, failed = passed + (not bad), failed + bool(bad)
                print(f"{i:>3} w{w} {'PASS' if not bad else 'FAIL'} {secs:5.1f}s tools={tools} "
                      f"{'; '.join(bad) if bad else ''}", flush=True)
    print(f"\n{passed} passed, {failed} failed, {time.time() - started:.0f}s")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
