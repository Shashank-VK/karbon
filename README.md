# Karbon

A finance assistant for **Namma Oota Kitchens**, a made-up restaurant chain. Ask a question in plain language, on the web page or in Telegram, and get an answer from the Excel workbook. Every number shows how it was checked and the exact Excel rows behind it.

- **Web page:** https://karbon-production-ac4836c8.up.railway.app
- **Telegram:** [@Karbon_finance_bot](https://t.me/Karbon_finance_bot)
- **Recording:** _link added before submitting_

Try: "How much did Zomato pay us in October, and does it match our sales?", then "What about Swiggy?", then press **Show proof**.

## How it works

```
Excel ─► clean ─► checks that stop the build ─► read-only database
                                                     │
question ─► one AI call ─► plan ─► code checks plan ─► code looks it up ─► second check ─► answer + proof
```

**The AI only chooses what to look up. It never sees a result and never writes a number.** It returns a small plan, such as "payouts, Zomato, October". Code checks the plan, runs it, checks the result a second way and writes the sentence.

Eight ready-made lookups cover sales, payouts, vendor dues, money owed to us, what to do first, cash, cash in the tills, and "why doesn't my bank match". Anything else uses one read-only SQL query, which must pass a strict safety check first. The page and Telegram share the same answer service, so they cannot disagree.

## Reports

- Ask for a daily, sales, Swiggy and Zomato, bills and cash, or single-outlet report, or a report on anything else. It has graphs on the page and downloads as PDF, Word or Excel.
- In Telegram, `/report` sends it now and `/daily 21:00` sends it every night (India time). The workbook ends on 30 Nov 2026, so a nightly report repeats the same numbers until new data is loaded.
- Priority and severity are separate. Bills due today come first, smallest first, because they can still be paid on time. Then late bills, oldest first. Anything that has not happened is marked "This is a what-if".
- A report runs the same checked lookups as a chat question. A test compares the two.

## Kannada, Hindi and voice

Ask in English, Kannada or Hindi, by typing or speaking. The reply comes in the same language. "Send it in Hindi" repeats the last answer, and `/language` in Telegram sets it for good.

Translation cannot change a number. Code replaces every amount, count, date and name with a marker, the AI translates only the words, and code checks that each marker came back once and in order before putting the numbers back. A sentence that fails stays in English.

A voice note is turned into text, shown as "I heard: ...", answered in text, and then answered in a short voice message with rounded amounts. The voice comes from a free, unofficial service, so it is an extra: if it fails, the text answer is already there. That service receives the rounded amounts and names it has to say.

Tables, the proof and the PDF, Word and Excel files stay in English so they match the workbook.

## How the numbers are checked

1. **Before the bot can use the data.** The build stops if any check fails. Today: all 109 formula cells on `Summary` match, all 208 payouts equal the sales for their own dates, all 190 payout receipts match one bank credit by reference, amount and date, all 288 cash deposits are explained by earlier days' cash, and the bank balance follows through all 2,086 rows.
2. **On every ready-made answer.** A second calculation must agree. For example, payouts received must equal the matching bank credits. If it does not, the bot sends no number and says the sources disagree.
3. **By separate code.** `tests/oracle.py` reads the raw Excel file and shares no code with the bot. Tests compare the two on every sample question and on thousands of filter combinations.
4. **By you.** **Show proof** lists the Excel rows, and the download opens beside the original workbook.

Custom SQL answers have no second source, so they say "not double-checked" and show the SQL.

## Assumptions

| Term | Meaning here |
|---|---|
| Today | 30 Nov 2026, the last day in the data |
| Last month | November 2026 |
| This week | 30 Nov to 6 Dec 2026 |
| Sales | Net sales: after discounts and loyalty points, before GST |
| "Zomato paid us in October" | Money received in October, by payout date. Those payouts cover sales of 21 Sep to 25 Oct, so October's own sales are shown separately |
| Gap | Expected payout minus received. Commission is not a gap |
| Pending payout | Not due yet, so never called missing |
| Overdue | Due before 30 Nov 2026 |
| Pay first | Bills due today, smallest first, so more vendors are paid on time. Then late bills, oldest first. Then the next due |

Messy data is cleaned with fixed rules, never guesses: 40 bill dates stored as text, 49 vendor names that differ from the vendor list, and 35 outlet names or codes. Ask "What is wrong with the data?" to see every issue found.

## What it will not do

- Answer about dates outside 1 Sep to 30 Nov 2026, dishes, profit or staff pay. They are not in the workbook.
- Change records.
- Say which order caused a penalty. The sheet has only daily totals.

The bot is public because the data is made up. Real data would need a login.

## Run it

Needs Python 3.11 and Node 22.

```
python -m venv .venv
.venv/Scripts/pip install -r requirements.txt      # Linux or Mac: .venv/bin/pip
cd web && npm ci && npm run build && cd ..
cp .env.example .env                               # add your keys
.venv/Scripts/python -m karbon.main                # opens on port 8000
```

Rebuild the data with `python -m karbon.build`. It writes `data/new.duckdb` only if every check passes.
Run the tests with `pip install pytest pyyaml`, then `python -m pytest`.

## How AI tools were used

- **Claude Code** audited the first design, wrote the prototype and the plan, and built the app with several agents working in parallel. Each agent owned its own files and shared one fixed set of formats.
- **One agent was kept apart.** It worked out the answers from the raw Excel file without seeing the bot's code. When the two disagreed, the raw rows decided.
- **Muse** built the React page. The code was read and tested before use.
- **Fresh reviewing agents** then tried to find wrong numbers and break the safety rules.
- **In the running bot**, a Meta model (or Gemini 3.8 Flash, if Meta cannot be reached) turns the question into a plan, turns voice notes into text, and translates sentences whose numbers and names are hidden.

## Where things are

| Path | What |
|---|---|
| `architecture.md` | The full design, every definition and the test questions |
| `karbon/build.py` | Cleaning and the checks that stop the build |
| `karbon/tools/` | The lookups, each with its second check |
| `karbon/sql_guard.py` | The SQL safety rules |
| `karbon/planner.py`, `prompt.py` | The one AI call |
| `web/` | The React page |
| `tests/` | All tests, including the separate answer checker |
