"""The web addresses. Chat ID comes in a header; nothing here calculates a number."""
import asyncio
import logging
import os
import re
import time
import uuid
import weakref
from pathlib import Path
from typing import Callable

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException

from karbon import fmt, language, memory, planner, voice
from karbon.contracts import Answer, ProofTable

log = logging.getLogger("karbon.api")

CHAT_ID = re.compile(r"[A-Za-z0-9-]{16,64}")
MAX_TEXT = 1000
MAX_PROOF_ROWS = 500
FILES = {"xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "pdf": "application/pdf",
         "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document"}
CSP = ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
       "font-src 'self' data:; media-src 'self' blob:; connect-src 'self'; object-src 'none'; base-uri 'none'; "
       "form-action 'self'; frame-ancestors 'none'")


class Ask(BaseModel):
    text: str


def _fail(status: int, message: str) -> JSONResponse:
    return JSONResponse({"detail": message}, status_code=status)


def _chat(request: Request) -> str:
    raw = request.headers.get("x-chat-id", "")
    if not CHAT_ID.fullmatch(raw):
        raise HTTPException(400, "Missing or invalid chat ID.")
    return "web:" + raw


def _cell(raw, unit: str, first: bool) -> str:
    if first:  # the Excel row number
        return str(raw)
    try:
        return fmt.cell(raw, unit)
    except Exception:
        return str(raw)


def proof_json(t: ProofTable) -> dict:
    """A ProofTable as finished text. At most MAX_PROOF_ROWS rows; total_rows says how many there are."""
    rows = [[_cell(v, u, i == 0 and t.columns[0] == "Excel row") for i, (v, u) in enumerate(zip(r, t.units))]
            for r in t.rows[:MAX_PROOF_ROWS]]
    total = t.total
    if total and t.total_column in t.columns:
        total = _cell(total, t.units[t.columns.index(t.total_column)], False)
    return {"sheet": t.sheet, "columns": t.columns, "units": t.units, "rows": rows,
            "total_column": t.total_column, "total": total, "total_rows": len(t.rows)}


def _database_ok() -> bool:
    from karbon import db
    return bool(db.q("select 1"))


def create_app(ask: Callable[[str, str], Answer], health: dict[str, Callable[[], bool]] | None = None,
               static_dir: str | Path = "web/dist") -> FastAPI:
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    health = {"database": _database_ok, **(health or {})}
    locks: "weakref.WeakValueDictionary[str, asyncio.Lock]" = weakref.WeakValueDictionary()

    @app.middleware("http")
    async def headers(request: Request, call_next):
        try:
            most = voice.MAX_BYTES if request.url.path == "/api/voice" else 20_000
            if int(request.headers.get("content-length") or 0) > most:
                return _fail(413, "That message is too long.")
            response = await call_next(request)
        except Exception:
            log.exception("unhandled error")
            response = _fail(500, "Something went wrong. Please try again.")
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Content-Security-Policy"] = CSP
        response.headers["Referrer-Policy"] = "no-referrer"
        if request.url.path.startswith("/api"):
            response.headers["Cache-Control"] = "no-store"
        elif not request.url.path.startswith("/assets/"):
            response.headers["Cache-Control"] = "no-cache"  # a new version of the page shows at once
        return response

    @app.exception_handler(HTTPException)
    async def http_error(request: Request, exc: HTTPException):
        return _fail(exc.status_code, str(exc.detail))

    @app.exception_handler(RequestValidationError)
    async def bad_body(request: Request, exc: RequestValidationError):
        return _fail(422, f"Please send a question of 1 to {MAX_TEXT} characters.")

    def _ip(request: Request) -> str:
        # Only a proxy that sets X-Real-IP itself may be trusted; otherwise anyone could invent addresses.
        proxy_ip = request.headers.get("x-real-ip") if os.environ.get("TRUST_PROXY") == "1" else None
        return proxy_ip or (request.client.host if request.client else "")

    @app.post("/api/voice")
    async def voice_route(request: Request):
        """A WAV recording in, its words out. The page then asks them as a normal question."""
        chat = _chat(request)
        if not request.headers.get("content-length"):
            return _fail(411, "Please try again.")
        limit = await run_in_threadpool(memory.allowed, chat, _ip(request))
        if limit:
            return _fail(429, limit)
        data = await request.body()
        if not data.startswith(b"RIFF"):
            return _fail(422, "That is not a recording I can read.")
        try:
            return {"text": await run_in_threadpool(voice.hear, data, "WAV")}
        except voice.NotHeard as e:
            return _fail(422, str(e))

    @app.post("/api/ask")
    async def ask_route(body: Ask, request: Request):
        chat = _chat(request)
        text = body.text.strip()
        if not 1 <= len(text) <= MAX_TEXT:
            return _fail(422, f"Please send a question of 1 to {MAX_TEXT} characters.")
        limit = await run_in_threadpool(memory.allowed, chat, _ip(request))
        if limit:
            answer = Answer(id=uuid.uuid4().hex[:8], status="error", question=text, message=limit)
            return JSONResponse(answer.model_dump(mode="json"), status_code=429)
        lock = locks.get(chat)
        if lock is None:
            lock = locks[chat] = asyncio.Lock()
        async with lock:  # one question at a time per chat
            start = time.monotonic()
            try:
                answer = await run_in_threadpool(ask, chat, text)
            except Exception:
                log.exception("ask failed")
                answer = Answer(id=uuid.uuid4().hex[:8], status="error", question=text,
                                message="I couldn't process that. Please try again.")
        log.info("web question=%r status=%s ms=%d", text, answer.status, (time.monotonic() - start) * 1000)
        return JSONResponse(answer.model_dump(mode="json"))

    @app.post("/api/new")
    async def new_chat(request: Request):
        await run_in_threadpool(memory.clear, _chat(request))
        return {"ok": True}

    async def _record(request: Request, answer_id: str):
        chat = _chat(request)
        record = await run_in_threadpool(memory.get, chat, answer_id)
        if record is None:
            raise HTTPException(404, "That answer is not available any more. Please ask again.")
        return record

    @app.get("/api/answers/{answer_id}/proof")
    async def proof(answer_id: str, request: Request):
        record = await _record(request, answer_id)
        return {"tables": [proof_json(t) for r in record.results for t in r.proof]}

    @app.get("/api/answers/{answer_id}/file/{kind}")
    async def file(answer_id: str, kind: str, request: Request):
        record = await _record(request, answer_id)
        if kind not in FILES:
            raise HTTPException(404, "This file type is not available yet.")
        from karbon import document, export
        make = {"xlsx": export.proof_file, "pdf": document.pdf, "docx": document.docx}[kind]
        data = await run_in_threadpool(make, record)
        name = re.sub(r"[^A-Za-z0-9-]", "", answer_id)[:40] or "answer"
        return Response(data, media_type=FILES[kind], headers={"Content-Disposition": f'attachment; filename="karbon-{name}.{kind}"'})

    @app.get("/api/answers/{answer_id}/voice")
    async def speak(answer_id: str, request: Request, lang: str = "en"):
        record = await _record(request, answer_id)
        if lang not in language.NAMES:
            raise HTTPException(422, "Unknown language.")
        data = await voice.say(await run_in_threadpool(language.speech, record.answer, lang), lang)
        if not data:
            raise HTTPException(503, "The voice is not available right now. The text answer is above.")
        return Response(data, media_type="audio/mpeg")

    @app.get("/api/health")
    async def health_route():
        def ok(name: str) -> bool:
            try:
                return bool(health[name]()) if name in health else False
            except Exception:
                return False
        return {**{name: await run_in_threadpool(ok, name) for name in ("database", "ai", "telegram")}, "ai_problem": planner.last_problem,
                **({"ai_missing": sorted(planner.missing), "ai_sees": planner.sees} if planner.missing else {})}

    if Path(static_dir).is_dir():
        app.mount("/", StaticFiles(directory=static_dir, html=True), name="web")
    return app
