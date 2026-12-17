"""Telegram bot. The caller starts and stops it with start(app) and stop(app); no run_polling."""
import asyncio
import contextlib
import html
import logging
import re
import time
import weakref
from datetime import datetime, timedelta, timezone
from typing import Callable

from telegram import BotCommand, InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ChatAction, ParseMode
from telegram.error import BadRequest, Forbidden
from telegram.ext import (Application, ApplicationBuilder, ApplicationHandlerStop, CallbackQueryHandler,
                          CommandHandler, ContextTypes, MessageHandler, TypeHandler, filters)

from karbon import language, memory, reply, voice
from karbon.contracts import Answer

log = logging.getLogger("karbon.bot")

START = (
    "Hello! I answer finance questions about Namma Oota Kitchens, using the workbook. "
    "Every number shows where it came from and how it was checked.\n\n"
    "You can ask, for example:\n"
    "- How much did Zomato pay us in October, and does it match our sales?\n"
    "- Which vendors haven't we paid, and how much?\n"
    "- Which outlet did best last month?\n"
    "- Compare Zomato payouts to sales per outlet in October. Biggest gap?\n"
    "- Which vendors are overdue, and what happens to cash if we pay them all this week?\n\n"
    "/report sends today's report as a PDF with graphs.\n"
    "/daily 21:00 sends it every night at that time. /daily off stops it.\n"
    "/language changes the reply language: English, ಕನ್ನಡ or हिन्दी.\n"
    "/new starts a fresh conversation.\n\n"
    "You can also send a voice note in English, Kannada or Hindi."
)
FAIL = "I couldn't process that. Please try again."
EXPIRED = "This has expired. Please ask again."
INDIA = timezone(timedelta(hours=5, minutes=30))
DAILY_HELP = "Send /daily 21:00 to get the report every night at that time (India time). /daily off stops it."
COMMANDS = [("report", "Today's report as a PDF"), ("daily", "Send the report every night, for example /daily 21:00"),
            ("language", "English, ಕನ್ನಡ or हिन्दी"), ("new", "Start a fresh conversation")]
NOT_ALLOWED = "Sorry, this bot is private. Please ask the owner for access."


def _key(chat_id: int) -> str:
    return f"tg:{chat_id}"


def _plain(text: str) -> str:
    return html.unescape(re.sub(r"</?(b|i|pre)>", "", text))


async def _send(bot, chat_id: int, text: str, markup=None) -> None:
    try:
        await bot.send_message(chat_id, text, parse_mode=ParseMode.HTML, reply_markup=markup)
    except BadRequest:  # Telegram refused the HTML: send it as plain text
        await bot.send_message(chat_id, _plain(text), reply_markup=markup)


async def _typing(bot, chat_id: int) -> None:
    while True:
        with contextlib.suppress(Exception):
            await bot.send_chat_action(chat_id, ChatAction.TYPING)
        await asyncio.sleep(4)


def _now() -> datetime:
    return datetime.now(INDIA)


def read_time(text: str) -> str:
    """'21:00', '9 pm', '9.30pm' or 'at 9' as HH:MM. Night is meant when am or pm is missing and the hour is 1 to 11."""
    m = re.search(r"\b(\d{1,2})(?:[:.](\d{2}))?\s*(am|pm|a\.m|p\.m)?(?![\d])", text.lower())
    if not m:
        return ""
    h, mins, half = int(m[1]), int(m[2] or 0), (m[3] or "").replace(".", "")
    if h > 23 or mins > 59 or (half and not 1 <= h <= 12):
        return ""
    if half:
        h = h % 12 + (12 if half == "pm" else 0)
    elif not m[2] and 1 <= h <= 11 and "morning" not in text.lower():
        h += 12
    return f"{h:02d}:{mins:02d}"


def schedule_words(text: str) -> str:
    """Plain words for the nightly report: 'off', a time, or '' when the message is about something else."""
    t = text.lower()
    if "report" not in t or not re.search(r"\b(every ?(day|night|evening|morning)|daily|nightly|each (day|night))\b", t):
        return ""
    if re.search(r"\b(stop|cancel|off|don'?t|do not|no more)\b", t):
        return "off"
    if re.search(r"\b(every ?(day|night|evening|morning)|nightly|each (day|night)|schedule|automatic(ally)?|at \d)\b", t):
        return read_time(t) or "21:00"
    return ""


async def _file(bot, chat_id: int, answer_id: str, kind: str = "pdf") -> bool:
    """Send the answer as PDF or Word. False if the answer is gone."""
    record = await asyncio.to_thread(memory.get, _key(chat_id), answer_id)
    if record is None:
        return False
    from karbon import document
    data = await asyncio.to_thread(document.docx if kind == "docx" else document.pdf, record)
    name = re.sub(r"[^A-Za-z0-9]+", "-", record.answer.title or "karbon-answer").strip("-")[:60]
    await bot.send_document(chat_id, data, filename=f"{name}.{kind}")
    return True


def _buttons(answer: Answer) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[InlineKeyboardButton("Show proof", callback_data=f"p:{answer.id}"),
                                  InlineKeyboardButton("PDF", callback_data=f"d:{answer.id}")]])


async def _send_report(bot, chat_id: int, answer: Answer) -> None:
    msgs = reply.messages(answer)
    for i, m in enumerate(msgs):
        await _send(bot, chat_id, m, _buttons(answer) if i == len(msgs) - 1 and answer.status == "answer" else None)
    if answer.status == "answer":
        await _file(bot, chat_id, answer.id)


async def _speak(bot, chat_id: int, answer: Answer) -> None:
    """A short spoken answer after the text. It may fail quietly: the text is already there."""
    record = await asyncio.to_thread(memory.get, _key(chat_id), answer.id)
    if record is None:
        return
    text = await asyncio.to_thread(language.speech, record.answer, answer.language)
    data = await voice.say(text, answer.language)
    if data:
        await bot.send_voice(chat_id, data, filename="karbon.mp3")


async def send_due(app: Application, now: datetime) -> None:
    """Send the daily report to every chat whose time has come today."""
    day = now.date().isoformat()
    for chat, last in await asyncio.to_thread(memory.take_due, day, f"{now:%H:%M}"):
        try:
            answer = await asyncio.to_thread(app.bot_data["report"], _key(chat))
            await _send_report(app.bot, chat, answer)
            log.info("daily report sent")
        except Forbidden:  # the person blocked the bot
            await asyncio.to_thread(memory.stop_daily, chat)
        except Exception as e:
            tries = app.bot_data["tries"]
            tries[(chat, day)] = tries.get((chat, day), 0) + 1
            log.error("daily report failed: %s", type(e).__name__)
            if tries[(chat, day)] < 5:  # then wait for tomorrow
                await asyncio.to_thread(memory.give_back, chat, last)


async def _clock(app: Application) -> None:
    while True:
        try:
            await send_due(app, _now())
        except Exception as e:
            log.error("daily check failed: %s", type(e).__name__)
        await asyncio.sleep(30)


async def _proof(bot, chat_id: int, answer_id: str) -> bool:
    """Send the proof file. False if the answer is gone."""
    record = await asyncio.to_thread(memory.get, _key(chat_id), answer_id)
    if record is None:
        return False
    from karbon import export  # written by another builder
    data = await asyncio.to_thread(export.proof_file, record)
    await bot.send_document(chat_id, data, filename=f"karbon-proof-{answer_id}.xlsx")
    return True


def build(token: str, ask: Callable[[str, str], Answer], allow_list: set[int],
          make_report: Callable[[str], Answer] | None = None) -> Application:
    for noisy in ("httpx", "httpcore"):  # their URLs contain the bot token
        logging.getLogger(noisy).setLevel(logging.WARNING)
    locks: "weakref.WeakValueDictionary[int, asyncio.Lock]" = weakref.WeakValueDictionary()

    async def gate(update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Runs first: skip repeated updates and people who are not allowed."""
        if await asyncio.to_thread(memory.seen, update.update_id):
            raise ApplicationHandlerStop
        chat = update.effective_chat
        if allow_list and (chat is None or chat.id not in allow_list):
            if update.callback_query:
                await update.callback_query.answer(NOT_ALLOWED, show_alert=True)
            elif chat:
                await _send(context.bot, chat.id, NOT_ALLOWED)
            raise ApplicationHandlerStop

    async def start_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
        await context.bot.send_message(update.effective_chat.id, START)

    async def new_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
        await asyncio.to_thread(memory.clear, _key(update.effective_chat.id))
        await context.bot.send_message(update.effective_chat.id, "Fresh start. What would you like to know?")

    async def report_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
        chat_id = update.effective_chat.id
        limit = await asyncio.to_thread(memory.allowed, _key(chat_id), "")
        if limit:
            return await _send(context.bot, chat_id, limit)
        await _send_report(context.bot, chat_id, await asyncio.to_thread(make_report, _key(chat_id)))

    async def set_daily(bot, chat_id: int, wanted: str) -> None:
        if wanted == "off":
            was = await asyncio.to_thread(memory.stop_daily, chat_id)
            return await _send(bot, chat_id, "Stopped. I won't send the nightly report." if was else "No nightly report was set.")
        now = _now()
        today, passed = now.date(), wanted <= f"{now:%H:%M}"
        # A time already gone today starts tomorrow.
        await asyncio.to_thread(memory.set_daily, chat_id, wanted, (today if passed else today - timedelta(days=1)).isoformat())
        await _send(bot, chat_id, f"Done. I'll send the report every day at {wanted} India time, starting {'tomorrow' if passed else 'today'}. "
                    "Send /daily off to stop.\n\nThe workbook ends on 30 Nov 2026, so the numbers stay the same until a new one is loaded.")

    async def daily_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
        chat_id, words = update.effective_chat.id, " ".join(context.args or []).lower()
        if words in ("off", "stop"):
            return await set_daily(context.bot, chat_id, "off")
        if not words:
            at = await asyncio.to_thread(memory.get_daily, chat_id)
            return await _send(context.bot, chat_id, (f"The report comes every day at {at} India time. /daily off stops it." if at else DAILY_HELP))
        wanted = read_time(words)
        await (set_daily(context.bot, chat_id, wanted) if wanted else _send(context.bot, chat_id, "I couldn't read that time. " + DAILY_HELP))

    async def text_msg(update: Update, context: ContextTypes.DEFAULT_TYPE):
        chat_id, text = update.effective_chat.id, update.effective_message.text
        wanted = schedule_words(text) if make_report else ""
        if wanted:
            return await set_daily(context.bot, chat_id, wanted)
        limit = await asyncio.to_thread(memory.allowed, _key(chat_id), "")
        if limit:
            return await _send(context.bot, chat_id, limit)
        await answer_text(context.bot, chat_id, text)

    async def voice_msg(update: Update, context: ContextTypes.DEFAULT_TYPE):
        chat_id, note, bot = update.effective_chat.id, update.effective_message.voice, context.bot
        if (note.duration or 0) > voice.MAX_SECONDS:
            return await _send(bot, chat_id, "Please keep voice notes under one minute.")
        limit = await asyncio.to_thread(memory.allowed, _key(chat_id), "")
        if limit:
            return await _send(bot, chat_id, limit)
        typing = asyncio.create_task(_typing(bot, chat_id))
        try:
            data = bytes(await (await bot.get_file(note.file_id)).download_as_bytearray())
            text = await asyncio.to_thread(voice.hear, data)
        except voice.NotHeard as e:
            return await _send(bot, chat_id, str(e))
        finally:
            typing.cancel()
        heard = language.WORDS[language.written_in(text) or "en"]["heard"]
        await _send(bot, chat_id, f"<i>{heard}:</i> {html.escape(text, quote=False)}")
        wanted = schedule_words(text) if make_report else ""
        if wanted:
            return await set_daily(bot, chat_id, wanted)
        await answer_text(bot, chat_id, text, spoken=True)

    async def answer_text(bot, chat_id: int, text: str, spoken: bool = False) -> None:
        key = _key(chat_id)
        lock = locks.get(chat_id)
        if lock is None:
            lock = locks[chat_id] = asyncio.Lock()
        async with lock:  # one question at a time per chat
            typing = asyncio.create_task(_typing(bot, chat_id))
            start = time.monotonic()
            try:
                answer = await asyncio.to_thread(ask, key, text)
            except Exception:
                log.exception("ask failed")
                answer = Answer(id="none", status="error", message=FAIL)
            finally:
                typing.cancel()
            log.info("telegram question=%r status=%s language=%s ms=%d", text, answer.status, answer.language, (time.monotonic() - start) * 1000)
            if answer.report and answer.lead:
                await _send_report(bot, chat_id, answer)
            else:
                msgs = reply.messages(answer)
                has_proof = answer.status == "answer" and any(p.status == "ok" for p in answer.parts)
                button = _buttons(answer)
                for i, m in enumerate(msgs):
                    await _send(bot, chat_id, m, button if has_proof and i == len(msgs) - 1 else None)
                with contextlib.suppress(Exception):
                    if has_proof and answer.format != "text":
                        await _file(bot, chat_id, answer.id, answer.format)
                    elif has_proof and (len(msgs) > 1 or answer.show_all):
                        await _proof(bot, chat_id, answer.id)
        if (spoken or answer.speak) and answer.status == "answer":  # outside the lock, so the next question does not wait
            try:
                await _speak(bot, chat_id, answer)
            except Exception as e:
                log.error("voice failed: %s", type(e).__name__)

    async def language_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
        rows = InlineKeyboardMarkup([[InlineKeyboardButton(n, callback_data=f"l:{k}") for k, n in (("en", "English"), ("kn", "ಕನ್ನಡ"), ("hi", "हिन्दी"))]])
        await context.bot.send_message(update.effective_chat.id, "Which language should I reply in?", reply_markup=rows)

    async def language_button(update: Update, context: ContextTypes.DEFAULT_TYPE):
        chat_id, lang = update.effective_chat.id, update.callback_query.data[2:]
        await update.callback_query.answer()
        await asyncio.to_thread(memory.set_language, _key(chat_id), lang)
        await _send(context.bot, chat_id, language.WORDS[lang]["saved"])

    async def proof_button(update: Update, context: ContextTypes.DEFAULT_TYPE):
        query = update.callback_query
        chat_id = update.effective_chat.id
        answer_id = (query.data or "")[2:]
        if await asyncio.to_thread(memory.get, _key(chat_id), answer_id) is None:
            return await query.answer(EXPIRED, show_alert=True)
        await query.answer()  # stops the spinner
        try:
            await (_proof if query.data.startswith("p:") else _file)(context.bot, chat_id, answer_id)
        except Exception:
            log.exception("file failed")
            await _send(context.bot, chat_id, "I couldn't make the file. Please try again.")

    async def other_msg(update: Update, context: ContextTypes.DEFAULT_TYPE):
        await context.bot.send_message(update.effective_chat.id, "Please send text or a voice note.")

    async def on_error(update, context: ContextTypes.DEFAULT_TYPE):
        log.error("telegram error: %s", type(context.error).__name__)  # never the text: it can hold the token
        if isinstance(update, Update) and update.effective_chat:
            with contextlib.suppress(Exception):
                await _send(context.bot, update.effective_chat.id, FAIL)

    app = ApplicationBuilder().token(token).concurrent_updates(True).build()
    msg = filters.UpdateType.MESSAGE
    app.add_handler(TypeHandler(Update, gate), group=-1)
    app.add_handler(CommandHandler("start", start_cmd))
    app.add_handler(CommandHandler("new", new_cmd))
    app.bot_data.update(report=make_report, tries={})
    if make_report:
        app.add_handler(CommandHandler("report", report_cmd))
        app.add_handler(CommandHandler("daily", daily_cmd))
    app.add_handler(MessageHandler(msg & filters.TEXT & ~filters.COMMAND, text_msg))
    app.add_handler(CommandHandler("language", language_cmd))
    app.add_handler(CallbackQueryHandler(proof_button, pattern=r"^[pd]:"))
    app.add_handler(CallbackQueryHandler(language_button, pattern=r"^l:(en|kn|hi)$"))
    app.add_handler(MessageHandler(msg & filters.VOICE, voice_msg))
    app.add_handler(MessageHandler(msg & ~filters.TEXT & ~filters.COMMAND & ~filters.StatusUpdate.ALL, other_msg))
    app.add_error_handler(on_error)
    return app


async def start(app: Application) -> None:
    await app.initialize()
    await app.start()
    await app.updater.start_polling()
    if app.bot_data.get("report"):
        app.bot_data["clock"] = asyncio.create_task(_clock(app))
        with contextlib.suppress(Exception):  # only the menu of commands
            await app.bot.set_my_commands([BotCommand(*c) for c in COMMANDS])


async def stop(app: Application) -> None:
    if app.bot_data.get("clock"):
        app.bot_data["clock"].cancel()
    await app.updater.stop()
    await app.stop()
    await app.shutdown()
