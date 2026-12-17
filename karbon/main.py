"""Starts the web page, the API and the Telegram bot in one process."""
import contextlib
import logging
import os
from pathlib import Path

ROOT = Path(__file__).parent.parent
DIST = ROOT / "web" / "dist"


def load_env(path: Path = ROOT / ".env") -> None:
    """Reads KEY=value lines. Values already set in the environment win."""
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            name, sep, value = line.partition("=")
            if sep and not line.startswith("#"):
                os.environ.setdefault(name.strip(), value.strip())


def create():
    load_env()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    from . import api, bot, db, service

    live = os.environ.get("KARBON_ENV") == "live"
    token = os.environ.get("TELEGRAM_BOT_TOKEN_LIVE" if live else "TELEGRAM_BOT_TOKEN_DEV", "")
    missing = [n for n, ok in (("META_API_KEY", os.environ.get("META_API_KEY")), ("the database file", db.PATH.exists()),
                               ("the built page in web/dist", (DIST / "index.html").exists())) if not ok]
    if missing:
        raise SystemExit("Cannot start. Missing: " + ", ".join(missing))
    db.q("select 1")
    # The allow list is for the test bot only, so reviewers are never locked out of the live one.
    allowed = set() if live else {int(x) for x in os.environ.get("ALLOW_LIST", "").replace(",", " ").split()}

    state = {"telegram": False}
    app = api.create_app(service.ask, {"ai": lambda: bool(os.environ.get("META_API_KEY")), "telegram": lambda: state["telegram"]}, DIST)
    if token and os.environ.get("KARBON_BOT", "on") == "on":
        telegram = bot.build(token, service.ask, allowed, service.make_report)

        @contextlib.asynccontextmanager
        async def lifespan(_):
            try:
                await bot.start(telegram)
                state["telegram"] = True
            except Exception:
                logging.getLogger("karbon").exception("Telegram did not start; the page still works")
            yield
            with contextlib.suppress(Exception):
                await bot.stop(telegram)

        app.router.lifespan_context = lifespan
    return app


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(create(), host="0.0.0.0", port=int(os.environ.get("PORT", "8000")), access_log=False)
