"""Combine two named values from finished results (architecture 6.4)."""
from decimal import Decimal

from karbon import fmt, sql_guard
from karbon.contracts import Plan, Result

# Tables each tool reads, for the add rule before anything runs.
TOOL_TABLES = {"sales": {"sales"}, "payouts": {"payouts"}, "payables": {"bills"}, "receivables": {"catering", "payouts"},
               "cash": {"bank", "bills"}, "cash_trail": {"sales", "till_variance", "petty_cash", "bank"},
               "sales_to_bank": {"sales", "bank"}, "priority": {"bills", "payouts", "catering"}}
SAME_ORDERS = {"payouts", "bank"}  # money that is the same orders as sales


def _mixes(a: set, b: set) -> bool:
    return ("sales" in a and b & SAME_ORDERS) or ("sales" in b and a & SAME_ORDERS)


def _dates_differ(a: set, b: set) -> bool:
    return a == {"sales"} and b == {"payouts"} or b == {"sales"} and a == {"payouts"}


def _tables(call) -> set:
    if call.tool != "sql":
        return TOOL_TABLES[call.tool]
    try:
        return set(sql_guard.tables(sql_guard.parse(call.sql))) & sql_guard.FACT
    except ValueError:
        return set()


def errors(plan: Plan) -> list[str]:
    """Problems that can be seen before running."""
    out = []
    n = len(plan.calls)
    for c in plan.combine:
        if not (1 <= c.left_call <= n and 1 <= c.right_call <= n):
            out.append(f"{c.label}: it names a call that does not exist.")
            continue
        if ":" in c.left_value or ":" in c.right_value:
            out.append(f"{c.label}: combine only totals, not a value for one group.")
        if (c.left_call, c.left_value) == (c.right_call, c.right_value):
            out.append(f"{c.label}: both sides are the same value. Leave combine empty, the tools already state differences and growth.")
        if c.op != "add" and _dates_differ(_tables(plan.calls[c.left_call - 1]), _tables(plan.calls[c.right_call - 1])):
            out.append(f"{c.label}: sales and payouts in the same month cover different dates. Use one payouts call: received and order_value cover the same orders.")
        if c.op == "add" and _mixes(_tables(plan.calls[c.left_call - 1]), _tables(plan.calls[c.right_call - 1])):
            out.append(f"{c.label}: sales cannot be added to payouts or bank money. They are the same orders.")
    return out


def _show(x: Decimal, unit: str) -> str:
    return fmt.big(x) if unit == "money" else fmt.cell(x, unit)


def run(plan: Plan, results: list[Result]) -> list[str]:
    """One finished sentence for each combine. No figure when anything is missing or unchecked."""
    out = []
    for c in plan.combine:
        bad = errors(Plan(action="answer", question="", calls=plan.calls, combine=[c]))
        if bad:
            out.append(f"No figure for {c.label}. " + bad[0].split(": ", 1)[1])
            continue
        sides = []
        for pos, name in ((c.left_call, c.left_value), (c.right_call, c.right_value)):
            r = results[pos - 1] if pos <= len(results) else None
            if r is None or r.status != "ok":
                sides.append(f"part {pos} has no checked number")
            elif name not in r.values:
                sides.append(f"part {pos} has no value named {name}")
            else:
                sides.append(r.values[name])
        why = [s for s in sides if isinstance(s, str)]
        if why:
            out.append(f"No figure for {c.label}, because {' and '.join(why)}.")
            continue
        left, right = sides
        if c.op == "add" and _mixes({left.table}, {right.table}):
            out.append(f"No figure for {c.label}. Sales cannot be added to payouts or bank money. They are the same orders.")
        elif c.op in ("add", "subtract") and left.unit != right.unit:
            out.append(f"No figure for {c.label}, because the two values are not the same kind of number.")
        elif c.op == "percent" and right.value == 0:
            out.append(f"No figure for {c.label}, because the second value is zero.")
        elif c.op == "percent":
            out.append(f"{c.label}: {fmt.percent(left.value / right.value * 100)}")
        else:
            x = left.value + right.value if c.op == "add" else left.value - right.value
            out.append(f"{c.label}: {_show(x, left.unit)}")
    return out
