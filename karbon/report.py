"""Ready-made reports: which lookups each one holds, and its first page. Every number comes from the same checked tools."""
from datetime import timedelta

from karbon import fmt, rules
from karbon.contracts import Answer, Call, Plan, Result

NAMES = {"daily": "Daily report", "sales": "Sales report", "payouts": "Swiggy and Zomato report",
         "dues": "Bills and cash report", "outlet": "Outlet report", "custom": "Report"}
WHAT_IF = "This is a what-if. Nothing has been paid."


def lookups(plan: Plan) -> list[Call]:
    m, o = plan.report_months, [plan.report_outlet] if plan.report_outlet else []
    day = rules.TODAY.isoformat()
    several = len(m) != 1
    if plan.report == "daily":
        return [Call(tool="priority"), Call(tool="payables"), Call(tool="payouts", group_by="outlet"),
                Call(tool="sales", date_from=(rules.TODAY - timedelta(days=6)).isoformat(), date_to=day, group_by="day"),
                Call(tool="sales", date_from=day, date_to=day, group_by="outlet")]
    if plan.report == "sales":
        return (([Call(tool="sales", months=m, outlets=o, group_by="month")] if several else [])
                + ([] if o else [Call(tool="sales", months=m, group_by="outlet")])
                + [Call(tool="sales", months=m, outlets=o, group_by="channel"),
                   Call(tool="sales", months=m, outlets=o, group_by="weekpart", measure="daily_average")])
    if plan.report == "payouts":
        return (([Call(tool="payouts", months=m, outlets=o, group_by="month")] if several else [])
                + [Call(tool="payouts", months=m, outlets=o, group_by="outlet"), Call(tool="payouts", months=m, outlets=o, group_by="channel")])
    if plan.report == "dues":
        return [Call(tool="priority"), Call(tool="payables"), Call(tool="cash", pay="all")]
    if plan.report == "outlet":
        return (([Call(tool="sales", months=m, outlets=o, group_by="month")] if several else [])
                + [Call(tool="sales", months=m, outlets=o, group_by="channel"),
                   Call(tool="payouts", months=m, outlets=o, group_by="channel")]
                + ([Call(tool="cash_trail", outlets=o)] if several and not m else []))
    return plan.calls


def title(plan: Plan) -> str:
    name = f"{plan.report_outlet} report" if plan.report == "outlet" else (plan.title or NAMES["custom"]) if plan.report == "custom" else NAMES[plan.report]
    if plan.report == "daily":
        return f"{name}, {fmt.day(rules.TODAY)}"
    if plan.report_outlet and plan.report != "outlet":
        name += f", {plan.report_outlet}"
    if plan.report in ("sales", "payouts", "outlet"):
        name += ", " + (" and ".join(rules.MONTHS[m] for m in plan.report_months) or fmt.period(rules.DATA_START, rules.DATA_END))
    return name


def finish(answer: Answer, plan: Plan, results: list[Result]) -> None:
    """Moves the main point, key figures and actions to the first page, so no section repeats them."""
    answer.report, answer.title = plan.report, title(plan)
    ok = [p for p in answer.parts if p.status == "ok"]
    if not ok:
        return
    answer.lead = ok[0].headline
    first = next((r for r in results if r.tool == "priority" and r.status == "ok" and "bank" in r.values), None)
    if first:
        left = first.values["bank"].value - first.values["pay_today"].value
        answer.lead = (f"You can pay everything late or due today and still have {fmt.short(left)} in the bank." if left >= 0 else
                       f"The bank is {fmt.short(-left)} short of paying everything late or due today.")
    seen, charts = set(), set()
    for p in ok:
        for f in p.figures:
            if f.label not in seen and len(answer.figures) < 4:
                answer.figures.append(f)
            seen.add(f.label)
        p.figures = []
        p.charts = [c for c in p.charts if c.title not in charts and not charts.add(c.title)]
        # One list of steps: the priority order when there is one, so two sections never disagree.
        if p.actions and (p.tool == "priority" or not first):
            answer.actions += [a for a in p.actions if a not in answer.actions]
        p.actions = []
    answer.actions = answer.actions[:7]
