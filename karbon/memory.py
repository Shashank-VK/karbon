"""Chat memory and limits in SQLite. One short connection per call, safe from many threads."""
import os
import sqlite3
import threading
import time
from contextlib import closing

from karbon.contracts import Record, Recent

DAYS = 30
_ready: set[str] = set()
_lock = threading.Lock()

SCHEMA = """
create table if not exists records(
  seq integer primary key autoincrement, chat text not null, answer_id text not null,
  ts real not null, body text not null, unique(chat, answer_id));
create index if not exists records_chat on records(chat, seq);
create table if not exists context(chat text primary key, since integer not null);
create table if not exists seen(update_id text primary key, ts real not null);
create table if not exists hits(ts real not null, chat text not null, ip text not null);
create index if not exists hits_ts on hits(ts);
create table if not exists language(chat text primary key, lang text not null);
create table if not exists phrases(lang text, source text, out text not null, primary key(lang, source));
create table if not exists daily(chat integer primary key, at text not null, last text not null);
"""


def _path() -> str:
    return os.environ.get("KARBON_MEMORY", "data/memory.sqlite")


def _open() -> sqlite3.Connection:
    path = _path()
    with _lock:
        if path not in _ready:
            if os.path.dirname(path):
                os.makedirs(os.path.dirname(path), exist_ok=True)
            with closing(sqlite3.connect(path, timeout=10)) as c:
                c.execute("pragma journal_mode=wal")
                c.executescript(SCHEMA)
            _ready.add(path)
    c = sqlite3.connect(path, timeout=10, isolation_level=None)  # we run our own transactions
    c.execute("pragma busy_timeout=10000")
    return c


def _old() -> float:
    return time.time() - DAYS * 86400


def save(chat_id: str, record: Record) -> None:
    with closing(_open()) as c:
        c.execute("begin immediate")
        c.execute("delete from records where ts < ?", (_old(),))
        c.execute("delete from seen where ts < ?", (_old(),))
        c.execute("delete from hits where ts < ?", (time.time() - 86400,))
        c.execute("insert or replace into records(chat, answer_id, ts, body) values (?,?,?,?)",
                  (chat_id, record.answer.id, time.time(), record.model_dump_json()))
        c.execute("commit")


def recent(chat_id: str) -> list[Recent]:
    """Last 3 answered questions of this context, oldest first. No amounts."""
    with closing(_open()) as c:
        rows = c.execute(
            "select body from records where chat=? and seq > coalesce((select since from context where chat=?), 0) "
            "order by seq desc limit 3", (chat_id, chat_id)).fetchall()
    out = []
    for (body,) in reversed(rows):
        r = Record.model_validate_json(body)
        out.append(Recent(question=r.question, calls=r.calls, entities=r.entities))
    return out


def get(chat_id: str, answer_id: str) -> Record | None:
    """The saved record, or None if missing or it belongs to another chat."""
    with closing(_open()) as c:
        row = c.execute("select body from records where chat=? and answer_id=?", (chat_id, answer_id)).fetchone()
    return Record.model_validate_json(row[0]) if row else None


def clear(chat_id: str) -> None:
    """Start a new context. Old answers stay, so their buttons still work."""
    with closing(_open()) as c:
        c.execute("begin immediate")
        top = c.execute("select coalesce(max(seq), 0) from records").fetchone()[0]
        c.execute("insert or replace into context(chat, since) values (?,?)", (chat_id, top))
        c.execute("commit")


def seen(update_id) -> bool:
    """False the first time, True every time after."""
    with closing(_open()) as c:
        n = c.execute("insert or ignore into seen(update_id, ts) values (?,?)", (str(update_id), time.time())).rowcount
    return n == 0


def set_language(chat_id: str, lang: str) -> None:
    with closing(_open()) as c:
        c.execute("insert or replace into language(chat, lang) values (?,?)", (chat_id, lang))


def get_language(chat_id: str) -> str:
    with closing(_open()) as c:
        row = c.execute("select lang from language where chat=?", (chat_id,)).fetchone()
    return row[0] if row else ""


def get_phrases(lang: str, sources: list[str]) -> dict[str, str]:
    """Checked translations of sentences with the numbers and names taken out."""
    with closing(_open()) as c:
        found = {s: c.execute("select out from phrases where lang=? and source=?", (lang, s)).fetchone() for s in sources}
    return {s: row[0] for s, row in found.items() if row}


def save_phrases(lang: str, pairs: dict[str, str]) -> None:
    with closing(_open()) as c:
        c.executemany("insert or replace into phrases(lang, source, out) values (?,?,?)", [(lang, s, o) for s, o in pairs.items()])


def set_daily(chat: int, at: str, last: str) -> None:
    """Send the daily report to this Telegram chat at HH:MM. last is the newest day already dealt with."""
    with closing(_open()) as c:
        c.execute("insert or replace into daily(chat, at, last) values (?,?,?)", (chat, at, last))


def stop_daily(chat: int) -> bool:
    with closing(_open()) as c:
        return c.execute("delete from daily where chat=?", (chat,)).rowcount > 0


def get_daily(chat: int) -> str:
    with closing(_open()) as c:
        row = c.execute("select at from daily where chat=?", (chat,)).fetchone()
    return row[0] if row else ""


def take_due(day: str, hhmm: str) -> list[tuple[int, str]]:
    """Chats whose report is due now, marked as done in the same step, so a report is never sent twice."""
    with closing(_open()) as c:
        c.execute("begin immediate")
        rows = c.execute("select chat, last from daily where at <= ? and last < ?", (hhmm, day)).fetchall()
        c.execute("update daily set last=? where at <= ? and last < ?", (day, hhmm, day))
        c.execute("commit")
    return rows


def give_back(chat: int, last: str) -> None:
    """The send failed: let the next round try again."""
    with closing(_open()) as c:
        c.execute("update daily set last=? where chat=?", (last, chat))


LIMITS = [  # (who, seconds, most, message)
    ("chat", 60, 10, "You are sending messages too fast. Please wait a minute and try again."),
    ("chat", 86400, 100, "You have reached today's limit of 100 questions. Please come back tomorrow."),
    ("ip", 86400, 60, "Too many questions from your network today. Please come back tomorrow."),
    ("all", 86400, 300, "The service has reached its daily limit. Please come back tomorrow."),
]


def allowed(chat_id: str, ip: str = "") -> str:
    """Count this message and return "" if it may go on, else a short message for the user."""
    now = time.time()
    with closing(_open()) as c:
        c.execute("begin immediate")
        for who, secs, most, msg in LIMITS:
            if who == "chat":
                n = c.execute("select count(*) from hits where chat=? and ts>?", (chat_id, now - secs)).fetchone()[0]
            elif who == "ip":
                if not ip:
                    continue
                n = c.execute("select count(*) from hits where ip=? and ts>?", (ip, now - secs)).fetchone()[0]
            else:
                n = c.execute("select count(*) from hits where ts>?", (now - secs,)).fetchone()[0]
            if n >= most:
                c.execute("commit")
                return msg
        c.execute("insert into hits(ts, chat, ip) values (?,?,?)", (now, chat_id, ip))
        c.execute("commit")
    return ""
