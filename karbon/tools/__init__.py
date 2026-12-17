"""run_call picks the right tool. Imports are inside, so one broken tool cannot stop the others."""
from importlib import import_module

from ..contracts import Call, Query, Result

_WHERE = {"cash_trail": ("cash", "run_trail"), "sql": ("custom_sql", "run")}


def run_call(q: Query, call: Call, title: str = "") -> Result:
    module, name = _WHERE.get(call.tool, (call.tool, "run"))
    run = getattr(import_module(f"{__name__}.{module}"), name)
    return run(q, call, title) if call.tool == "sql" else run(q, call)
