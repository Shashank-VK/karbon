# Karbon: final architecture (version 3)

A Telegram bot and web page that answer finance questions about Namma Oota Kitchens, where every number comes from the workbook and shows its proof.

This replaces `namma_oota_ai_architecture_plan.md`. Sections 14 and 15 list what changed and why.

**How sure each part is**

| Mark | Meaning |
|---|---|
| ✅ Tested | I ran it on the real workbook with DuckDB 1.5.5 and sqlglot 27.29 |
| 📄 Docs | Confirmed in the official documentation |
| 🔷 Choice | A design decision. Sensible, but only the finished bot can prove it |

---

## 1. The whole system on one page

```
PREPARE (run before deploying)

  Excel file ──► clean tables ──► audit gate ──► karbon.duckdb
                                      │
                                      └─ any mismatch: stop, do not publish

ANSWER (every question)

  Telegram message or web page question
      │
      ▼
  1. Receive       voice → text, load this chat's last 3 questions
      ▼
  2. Plan          ONE AI call. Returns a plan, never a number
      ▼
  3. Check plan    code validates the plan and any SQL
      ▼
  4. Run           code runs 1–3 read-only queries, each on its own cursor
      ▼
  5. Second check  code confirms the result another way
      ▼
  6. Build reply   code writes every number, the source and the notes
      ▼
  Reply  +  [Show proof]  [Excel]
```

### The six rules everything follows

1. **The AI chooses what to look up. Code produces every number.**
2. **The AI never sees query results**, so it cannot misquote them.
3. **Never add or join sales and payouts.** They are the same orders.
4. **Every ready-made answer is checked a second way** before it is sent.
5. **Every answer shows its source** and the dates it covers.
6. **If it is unclear or not in the data, say so.** Never guess.

---

## 2. Technology

| Part | Choice | Reason | Sure? |
|---|---|---|---|
| Language | Python 3.11 or newer | All the libraries support it | ✅ |
| Data | DuckDB, read-only | Exact decimals and fast SQL, with no server | ✅ |
| Chat memory | SQLite | Simple, and separate from the finance data | 🔷 |
| SQL checker | sqlglot | Reads the SQL structure, not just the text | ✅ |
| Telegram | `python-telegram-bot`, long polling | No public web address needed | 📄 |
| Web page | React, TypeScript and Vite, plain CSS | Shows the same answer text as Telegram. It never calculates or formats a number | 🔷 |
| Web server | FastAPI, in the same process as the bot | One service and one volume | 📄 |
| AI | Meta Muse models, with OpenRouter as an optional fallback, fixed plan format | One call per question. The model name is a setting | ✅ format, 🔷 quality |
| Voice in | Meta `muse-voice-transcribe-1.0` | Takes Telegram voice notes as they are; same key as the AI | ✅ |
| Voice out | `edge-tts` | Free, has Kannada and Hindi. Unofficial, so it is only an extra after the text | ✅ |
| Kannada and Hindi | `karbon/language.py` | Code hides the numbers, the AI translates the words, code checks and puts the numbers back | ✅ |
| PDF, Word, proof file | `fpdf2`, `python-docx`, `openpyxl` | Small and simple | 🔷 |
| Hosting | Railway Hobby, $5 a month, **one copy**, with a volume | Must be always on and keep its memory | 📄 |

### Hosting rules

- **Put `memory.sqlite` on a Railway volume**, for example `/data/memory.sqlite`. Without one, chat memory and PDF buttons are lost on redeploy. 📄
- **The volume also prevents two copies running at once.** Railway does not overlap deployments that use a volume; it accepts a few seconds of downtime instead. 📄 Two copies would clash, because Telegram allows one poller per bot.
- **Ship `karbon.duckdb` with the code**, not on the volume, so data and code always match.
- Do not use Render's free plan. It sleeps after 15 minutes without incoming web traffic. 📄
- Use a second test bot on your laptop.
- Do not redeploy while reviewers are testing.

### Versions and cost

- Pin the versions you test with. The newest DuckDB docs list a time limit setting that version 1.5.5 does not have. ✅
- Keep the AI call in one file so the model can be swapped.

---

## 3. Data layer

### 3.1 Tables ✅

Every fact table keeps `source_row`, the Excel row number.

| Table | One row is | Rows | Comes from |
|---|---|---|---|
| `outlets` | One outlet or kitchen | 9 | Outlets |
| `vendors` | One vendor | 100 | Vendors |
| `sales` | Outlet + date + channel | 2,946 | Daily sales |
| `payouts` | One weekly payout | 208 | Aggregator payouts |
| `bills` | One vendor bill | 150 | Purchase invoices |
| `catering` | One catering invoice | 34 | Catering invoices |
| `petty_cash` | One cash expense | 218 | Petty cash |
| `till_variance` | Outlet + date mismatch | 159 | Cash-UPI variance |
| `bank` | One bank transaction | 2,086 | Bank statement |
| `data_issues` | One problem found | 272 | Created while cleaning |

Not loaded as fact tables:

- **`Summary` and `Vendor payables`** are formulas over the other sheets, so they are used only to check results.
- **`Bank accounts`** has 4 rows. Load it as a small reference list for questions such as "which bank do we use?"
- **`Readme`** gives the rules in section 4.

### 3.2 Columns

- **`outlets`**: outlet_code, outlet, swiggy_id, zomato_id, upi_mid, card_mid, manager, cashiers
- **`vendors`**: vendor_id, vendor_name, category, status, credit_days
- **`sales`**: source_row, date, month, day_name, outlet, channel, orders, gross_sales, discounts, loyalty, net_sales, gst, total_billed, cash, upi, card, on_credit, commission, gst_on_commission, penalties
- **`payouts`**: source_row, settlement_id, platform, outlet, period_from, period_to, payout_date, payout_month, orders, order_value, commission, gst_on_commission, penalties, ads, tds, expected, received, shortfall, status, utr, remarks, pos_net_sales
- **`bills`**: source_row, bill_no, bill_date, month, vendor_id, vendor_name, name_on_bill, bill_to, category, description, taxable, gst, total, due_date, paid, balance, status, days_overdue, age_bucket, payment_ref
- **`catering`**: source_row, invoice_no, invoice_date, event_date, month, client, outlet, pax, net, total, due_date, received, received_on, balance, status, is_overdue
- **`petty_cash`**: source_row, date, month, outlet, item, paid_to, amount, has_bill, cashier
- **`till_variance`**: source_row, date, month, outlet, cashier, pos_cash, pos_upi, counted_cash, app_upi, cash_diff, upi_diff, net_diff, remarks
- **`bank`**: source_row, date, month, narration, ref_no, money_out, money_in, balance, category, outlet, cashier, vendor_id
- **`data_issues`**: issue, sheet, source_row, detail

**Types:** money is `DECIMAL(18,2)`, dates are `DATE`, months are text like `2026-10`. Identifiers are text.

**Columns that need care:**

| Column | Rule |
|---|---|
| `payouts.pos_net_sales` | Sum of `sales.net_sales` for the same outlet, platform and dates |
| `payouts.shortfall` | Empty if pending; otherwise expected minus received, counting a missing receipt as zero |
| `bills.age_bucket` | `settled`, `not yet due`, `1-30`, `31-60`, `61-90`, `90+`, as of 30 Nov 2026. A bill due on 30 Nov is *not yet due*, as in the sheet |
| `bills.bill_to` | Keep the sheet's names. `Central Kitchen - Bommasandra` and `Staff Canteen (CK)` **do not match** any name in `outlets` |
| `catering.is_overdue` | Balance left and due before 30 Nov. **Do not use the `Overdue` status**: it misses 3 part-paid invoices worth ₹1,22,622.50 |
| `bank.cashier` | Blank when the deposit names only the outlet |

### 3.3 Cleaning rules ✅

| Problem | Rule |
|---|---|
| 40 bill dates stored as text | Accept exactly three formats: `01-09-2026`, `02/09/26`, `04 Sep 2026`. Always day first. Anything else stops the build |
| 49 vendor names that differ | Use Vendor ID. Keep the name on the bill for reference |
| 11 misspelled outlets | Fixed list: Indira Nagar, Malleswaram, Kormangala |
| 24 outlet codes in petty cash | Convert using the Outlets sheet |
| Blank cells | Keep blank. Never turn into zero |
| Title, opening balance and total rows | Do not load. Opening balance is ₹45,00,000.00 |
| Unknown outlet, vendor or bank text | Stop the build with the sheet and row |

No fuzzy matching and no AI is used for cleaning.

### 3.4 Sorting bank transactions ✅

All 2,086 rows fall into a category. None is left over.

| Category | Text starts with | Rows | Also filled in |
|---|---|---|---|
| upi settlement | `UPI SETTLEMENT MID` | 720 | outlet |
| card settlement | `MERCHANT SETTL` | 720 | outlet |
| cash deposit | `CASH DEPOSIT BY <name>` | 127 | cashier and outlet |
| cash deposit | `CASH DEP <outlet>` | 161 | outlet only |
| swiggy payout | `NEFT CR-SWIGGY` | 96 | |
| zomato payout | `NEFT CR-ZOMATO` | 94 | |
| vendor payment | `NEFT`, `IMPS` or `RTGS DR-` | 90 | vendor |
| rent | `SI-RENT` | 27 | outlet |
| electricity | `BILLPAY-BESCOM` | 24 | outlet |
| catering receipt | Any other `NEFT CR-` | 18 | |
| salaries | `BULK SALARY` | 3 | |
| gst | `GST CHALLAN` | 3 | |
| bank charges | `CHGS` | 3 | |

Vendor payments: 84 link by payment reference. The other 6 link by shortened name plus exact amount, and each had only one match.

### 3.5 Audit gate ✅

The build must pass all of these or it does not publish.

| Check | Result today |
|---|---|
| Every formula cell on `Summary` | 109 of 109 |
| Vendor aging totals | 5 of 5 |
| Bill date + credit days = due date | 150 of 150 |
| Each payout = sales for its own dates | 208 of 208 |
| Each payout's deductions add up to the expected amount | 208 of 208 |
| Each receipt matches one bank credit by reference, amount and date | 190 of 190 |
| Each bank balance follows the last | 2,086 of 2,086 |
| **Each cash deposit is explained by earlier days' cash** | **288 of 288** |
| Vendor bills paid = bank payments | ₹65,81,937.80 both |
| Catering received = bank credits | ₹14,83,946.80 both |
| Total − paid = balance, on every bill and catering invoice | No errors |
| Sales columns add up | No errors |

The build took about 13 seconds. Write to a new file, then swap it in only after the gate passes.

### 3.6 How the sheets connect

| Question needs | Sheets used |
|---|---|
| What we owe a vendor or category | Purchase invoices + Vendors |
| Whether a vendor was paid | Purchase invoices + Bank statement, by payment reference |
| Whether Swiggy or Zomato paid | Aggregator payouts + Daily sales + Bank statement, by UTR |
| Whether cash was deposited | Daily sales + Cash-UPI variance + Petty cash + Bank statement |
| Whether UPI and card arrived | Daily sales + Cash-UPI variance + Bank statement, by MID |
| Whether a client paid | Catering invoices + Bank statement |

---

## 4. Business rules

These go in the AI prompt and the README. The brief asks for assumptions to be written down.

### Dates and meanings

| Term | Meaning |
|---|---|
| Today | **30 Nov 2026**, the last day in the data |
| Yesterday | 29 Nov 2026 |
| Last month | **November 2026**, the latest full month |
| This week | 30 Nov to 6 Dec 2026 |
| Sales | Net sales: after discounts and loyalty points, before GST |
| Best outlet | Highest net sales. Catering is included, as in `Summary` |
| "Zomato paid us in October" | Money received in October, by payout date |
| "Does it match our sales?" | Compare each payout with sales **for its own dates** |
| Unpaid | Any vendor balance, due or not |
| Overdue | Due before 30 Nov 2026 |
| Who owes us | Catering balances, plus payouts pending, not received or short |
| Kitchen and canteen | Included in purchases and payables. They have no sales |

### Billed is not received

Always keep these separate and labelled: **billed**, **received** and **balance**. Example: invoice NO/CAT/260105 is ₹1,09,200.00 billed, ₹54,600.00 received, ₹54,600.00 still owed.

### Payout statuses

| Status | Meaning | Action |
|---|---|---|
| Not received | Due date passed, nothing arrived | Follow up first |
| Short received | Arrived, but less than expected | Raise the difference |
| Pending | Not due yet. **Never call it missing** | None |
| Reconciled | Paid in full | None |

Commission is not a gap. The gap is expected payout minus received.

### Urgency

**Earliest due date first. If dates are equal, the larger amount first.** A small bill due today comes before a large bill due later.

| Group | Today's data |
|---|---|
| 1. Overdue | 39 bills, ₹18,60,082.70 |
| 2. Due today | 4 bills, ₹3,69,544.90 |
| 3. Due this week | 6 bills, ₹5,81,030.30 |
| 4. Later | 19 bills, ₹14,00,557.60 |

Example: Green Valley Hygiene's ₹15,965.40 due today comes before Ashirwad Oil Mills' ₹2,57,764.50 due 14 December.

### When money reaches the bank

| Payment | Arrives |
|---|---|
| UPI | Next day, in full |
| Card | Next day, less a 1.8% fee |
| Cash | Every 2–3 days, after petty cash is taken out |
| Swiggy | Weekly: week ends Sunday, paid Wednesday |
| Zomato | Weekly: week ends Sunday, paid Thursday |
| Catering | When the client pays, usually after the credit period |

### Till mismatches

| Pattern | Meaning | Rows |
|---|---|---|
| Net difference is zero, but cash and UPI differ | **Wrong payment method recorded.** No money is missing, but the records are wrong | 84 |
| Net difference is negative | Money is short | 58 |
| Net difference is positive | Extra money | 17 |

Never say "everything is correct" just because the total matches. Show the cash difference, the UPI difference and the net.

### What the data does not have

No dates outside 1 Sep–30 Nov 2026. No dish-level, profit, staff pay or customer data. Penalties are daily totals per outlet and platform, **with no order number or reason**, so the bot can say how much but not which order or how to avoid it.

---

## 5. The AI step

### 5.1 What goes in

1. The rules in section 4
2. Table and column names, with allowed values for outlets, channels, vendor categories, bill-to names and bank categories
3. The tools in section 6
4. About 10 worked examples of question → plan
5. This chat's last 3 questions, as short records
6. The new question

Keep items 1 to 4 identical every time. The prompt holds meanings only, **never an amount from the data**.

### 5.2 What comes out

| Field | Purpose |
|---|---|
| `action` | `answer`, `clarify` or `refuse` |
| `question` | The question rewritten to stand alone |
| `assumptions` | Short notes, such as "Last month means November 2026" |
| `calls` | 1 to 3 tool calls with their filters |
| `combine` | 0 to 2 calculations between results (section 6.4) |
| `title` | Short heading, used only for custom SQL |
| `message` | Only for `clarify` or `refuse` |
| `show_all` | True when the user wants the full list |
| `format` | `text`, `pdf` or `docx` |

**Keep the format flat.** Every filter is always present, and is an empty list or empty text when unused. The API limits optional fields to 24 and mixed-type fields to 16, 📄 and this design needs neither.

### 5.3 Settings

- Send the plan format as a strict JSON schema.
- Validate the plan again in code: known tool, valid filter values, at most 3 calls. A filled field that the tool does not accept is rejected, so no filter is dropped silently.
- If the plan or SQL is rejected, send the error back **once**.
- Limits: 15 seconds for each AI call and 30 seconds in total, with no automatic retries.
- Custom SQL names a unit for each column (money, percent, count, text or date), because averages and percentages look the same to the code.

### 5.4 Which tool to choose

- Use a ready-made tool only if it can apply **every** filter in the question.
- Otherwise use custom SQL. Never drop a filter silently.
- To compare outlets, pass a list to one tool.

---

## 6. Tools

Eight ready-made tools and one for custom SQL.

| Tool | Filters | Answers |
|---|---|---|
| `sales` | months or dates, outlets, channels, group by outlet, channel, month, day or weekday/weekend; show total, daily average or growth | Best outlet, comparisons, trends |
| `payouts` | platform, payout months, outlets | What was paid, does it match, biggest gap |
| `payables` | vendor text, **vendor category**, bill-to, due group, sort by urgency or amount | Who we owe |
| `receivables` | catering, aggregator or both, overdue only | Who owes us |
| `cash` | pay: none, overdue, overdue + this week, or all | Balance and "what if we pay" |
| `priority` | money to spend: an amount, or what Zomato or Swiggy still owe | What is urgent and how serious, what to do first, which bills a sum of money can clear |
| `cash_trail` | outlets | Where the cash went, including petty cash |
| `sales_to_bank` | one date | Why the bank does not match that day's sales |
| `sql` | one SELECT | Everything else, including petty cash items, penalties, rent, till mismatches and data problems |

### 6.1 Details that matter

**`priority`** (the user's rule, 18 Dec 2026). When to act and how serious it is are separate. Order: due today, smallest first, because those vendors can still be paid on time; then late bills, oldest first; then the next due. If money runs out, the last bill is part-paid. Severity is High when an item is more than 30 days late, a payout that never came, or ₹1,00,000 or more that is late or due today. Its totals must equal those of `payables` and `receivables`.

**`payouts`** shows the full path:

> order value − commission − GST on commission − penalties − ads − TDS = expected → received → shortfall

It states which sales dates are covered. For a calendar month, it adds that month's sales as a separate, labelled line and does not subtract it.

**`payables`** sorts by urgency unless asked for the largest. It finds vendors like this:

1. Ignore capital letters. Treat Shri/Sri and Laxmi/Lakshmi as the same.
2. Look for the words in the names of vendors that have bills.
3. One match: answer. Several: list all with balances.
4. None: suggest close names with Python's `difflib` and ask. **Never choose one automatically.**

**`cash`** gives the exact sum, then lists what else is coming. Each is calculated from the data and marked *expected, not confirmed*:

| Item | Rule | Today |
|---|---|---|
| Bills due this week | Due 30 Nov–6 Dec | ₹9,50,575.20, 10 bills |
| Salaries | Same as the last payment, on the 1st | ₹32,40,000.00 |
| Rent | Same as last month, on the 5th | ₹18,45,000.00 |
| Pending payouts coming in | Status is pending | ₹9,99,246.99, 2–3 Dec |

**`cash_trail`** follows the cash: ✅

| Step | All outlets |
|---|---|
| Cash sales in POS | ₹69,77,061.00 |
| Counting differences | −₹93,087.00 |
| Petty cash spent from the till | −₹1,10,770.00 |
| Deposited in the bank | −₹66,07,909.00 |
| **Still in the tills** | **₹1,65,295.00** |

The remaining cash is exactly the last two days, 29 and 30 November, at every outlet. It is not missing.

**`sales_to_bank`** explains one day. For 29 November: ✅

| Part of the day's bill | Billed | What happened |
|---|---|---|
| UPI | ₹1,97,341.67 | ₹1,98,491.67 arrived on 30 Nov. The extra ₹1,150.00 is recorded in the till mismatch sheet |
| Card | ₹60,744.58 | ₹59,651.18 arrived on 30 Nov, after the 1.8% fee |
| Cash | ₹93,669.00 | Not deposited yet |
| Swiggy | ₹1,11,599.25 | In the payout due 2 Dec, after deductions |
| Zomato | ₹94,666.95 | In the payout due 3 Dec, after deductions |
| Catering | ₹54,600.00 | On credit, due 16 Dec |
| **Total billed** | **₹6,12,621.45** | Net sales ₹5,83,449.00 + GST ₹29,172.45 |

**Cashier questions** use `sql`. The reply must say that many deposits name only the outlet. Make this one of the worked examples.

### 6.2 Custom SQL safety ✅

**Rules in code.** I tested 46 cases, 16 good and 30 bad. All were judged correctly.

1. One statement, and it must be a `SELECT`.
2. Only tables from section 3.1. No file reading, table functions or system tables.
3. **One fact table, used once.** This stops sales and payouts being added. `UNION` may use the same table again.
4. Joins only to `outlets` (on `outlet` or `outlet_code`) or `vendors` (on `vendor_id`). The condition must be only `column = column` parts joined by `AND`.
5. **Every join must be a `LEFT JOIN`.** A normal join between bills and outlets loses 43 kitchen and canteen bills worth ₹52,81,517.70. With `LEFT JOIN` all 150 remain.
6. **Only approved functions**: sums, counts, averages, min/max, rounding, ranking, simple date and text functions. Everything else is refused.
7. No recursive queries.
8. A temporary name may not copy a real table's name.

**Why rule 6 is a list of allowed functions:** an earlier version let through a query that creates rows from nothing. It ran for 124 seconds despite the time limit. The time limit alone is not enough.

**Database settings**, in this order, after opening read-only:

1. `memory_limit = '256MB'`
2. `enable_external_access = false`, because read-only alone still allowed files to be read and written
3. `lock_configuration = true`

**Limits**

- 3 seconds: a timer calls `interrupt()` on that question's cursor only.
- 500 rows: fetch 501. If the 501st exists, **treat it as an error** and ask for a summary. Never show or add up a cut-off list.

**What these rules cannot do:** know whether the AI understood the question. That is why custom answers show how they were calculated.

### 6.3 Running queries safely ✅

- Open one database connection when the bot starts.
- **Create a new cursor for every query**, and close it afterwards.
- Run it in a worker thread (`asyncio.to_thread`) so other chats are not blocked.

This is essential for correct numbers. With one shared connection, **136 of 2,700 results were wrong or empty, with no error shown**. With separate cursors, 1,000 of 1,000 were right, and stopping one query did not affect another.

### 6.4 Combining two results

`combine` holds an operation (`subtract`, `percent` or `add`), two named values and a label. Code enforces:

- each value comes from a result with exactly one row
- **`add` is refused if one side is sales and the other is payouts**
- the calculation uses Python `Decimal`
- if a value is missing, no combined figure is shown

Example: card sales minus card receipts, then the difference as a percentage.

---

## 7. The reply

### 7.1 Layout

Code builds it in this order:

1. **Direct answer** in one or two lines
2. **Table**, at most 10 rows, with the total of all rows
3. **What to do**, only when something needs action
4. **Notes**: assumptions and related data problems
5. **Checked**: the second check
6. **Source**: sheet, column, filters and number of rows

Example, using real figures:

> **Zomato paid ₹23,00,066.65 (₹23.00 lakh) in October. That is ₹1,20,126.12 less than it should have.**
>
> Sales covered, 21 Sep–25 Oct: ₹32,27,579.00 (matches POS)
> Commission, GST, penalties, ads and TDS: −₹8,07,386.23
> Expected: ₹24,20,192.77
>
> *Follow up:* Whitefield ₹63,764.27 and Malleshwaram ₹55,161.85 not received; Whitefield ₹1,200.00 short.
> *Note:* October's own Zomato sales were ₹28,83,611.00. Payouts run weekly, so the dates differ.
> *Checked:* equals 38 Zomato credits in the bank statement.
> *Source:* Aggregator payouts, 40 rows, payout date in October 2026.

### 7.2 The second check ✅

| Tool | Second check |
|---|---|
| `sales` | Gross − discounts − loyalty = net, for the same rows |
| `payouts` | Received = matching bank credits, by UTR |
| `payables` | Total − paid = balance, for the same bills |
| `receivables` | Billed − received = balance |
| `cash` | Opening + money in − money out = closing |
| `cash_trail` | Every deposit matches earlier days' cash |
| `sales_to_bank` | UPI and card match the bank after known differences and the fee |
| `sql` | None. The reply says "Custom calculation, not double-checked" |

All of these hold on every row today. **If a check fails, do not send the number.** Say the two sources disagree.

This is done by code, not a second AI. An AI can agree with a wrong number; two sheets adding up to the same rupee is proof.

### 7.3 Show proof

The button sends a small Excel file with:

- the exact rows used, with their original sheet and row numbers
- the total, and the second check
- the filters, and the SQL for custom answers

This is the human-readable view of the data. Anyone can open it beside the original workbook.

### 7.4 Writing numbers

- Use Indian commas and two decimals: ₹1,91,65,031.95.
- For ₹1 lakh or more, the headline also says it in words: ₹1.92 crore. This makes a missing or extra zero obvious.
- One function formats all money. Reading its output back gave the same value for 10,581 of 10,581 amounts. ✅
- Round averages and percentages to 2 decimals at the end.

### 7.5 Other rules

- List exact row numbers when there are 10 or fewer; otherwise give the filter and count.
- Custom SQL replies list the filters taken from the SQL by code.
- If the AI's title contains ₹ or a number of 4 or more digits other than a year, use a plain heading.
- **Escape `&`, `<` and `>` in every piece of text that code did not write**: names, remarks, voice text, AI notes. One helper does this. 📄
- Telegram messages are limited to 4,096 characters. If the reply is longer or the user asks for everything, send the summary and attach the full list as a PDF.
- The PDF must include the DejaVu Sans font. It has the ₹ sign. ✅

### 7.6 Buttons

- Button data is limited to 64 bytes, 📄 so store only a short answer ID.
- Check that the answer belongs to the chat that pressed the button.
- Always call `answerCallbackQuery`, or the button keeps loading. 📄
- If the answer is gone: "This has expired. Please ask again."
- PDF, Word and proof all use the saved answer, so the numbers are identical.

---

## 8. Follow-up questions

SQLite stores one record per answered question:

| Field | Example |
|---|---|
| chat_id, time | Keeps each person's chat separate |
| question | "Which outlet did best last month?" |
| calls | `sales`, month 2026-11, by outlet |
| entities | Top names in the answer: Koramangala, Indiranagar, Whitefield |
| answer | Saved for the buttons |

The AI receives the last 3 records for that chat, **without any amounts**.

| Follow-up | Becomes |
|---|---|
| "How did it do in October?" | Koramangala, October 2026 |
| "Compare it with Indiranagar" | Koramangala and Indiranagar, October 2026 |
| "What about Swiggy?" | Same question, Swiggy instead of Zomato |
| "Show all of them" | Same question, full list attached |

Failed questions are not saved, so they cannot confuse the next one. When the bot asks back, it remembers its own question, so a short reply is understood. `/new` clears the memory. Nothing a user says changes the rules for anyone else.

---

## 9. When things go wrong

| Event | What happens |
|---|---|
| Same message arrives twice | Skip it; the `update_id` is already saved |
| Two people ask at once | Both run, each on its own cursor. One chat's questions run in order, using a lock per chat and `concurrent_updates` |
| AI slow or unavailable | Stop at the time limit: "I couldn't process that. Please try again" |
| Voice service down | "Please type your question" |
| Voice note unclear | Every voice reply starts with "I heard: …" |
| Voice note over 60 seconds | Ask for a shorter one |
| Photo, sticker or file | "Please send text or a voice note" |
| Plan or SQL invalid twice | Say it could not be answered safely, and suggest a rewording |
| Second check fails | Say the sources disagree, and do not send the number |
| One of several parts fails | Send the good parts and name the missing one. Give no total that needs it |
| No rows found | "No records match", with the filters used. Not ₹0 |
| Question outside the data | Say what dates and topics are covered |
| Too many messages | 10 a minute and 100 a day per chat, 60 a day per internet address, 300 a day in total |
| Bot starts with something missing | Check the database, keys and font at start. If any is missing, stop with a clear error |

Telegram's "typing…" lasts 5 seconds or less, 📄 so send it again every 4 seconds while working.

### Safety

- Keep the keys (Telegram, AI) in environment variables, never in GitHub.
- The bot is public because the data is made up. Say this in the README. Real data would need an approved user list.
- Hidden instructions in a question or sheet cannot change data: the AI can only return a plan, and code allows only read-only lookups.
- Log the question, plan, SQL, row count, time taken and any error.

---

## 10. Files

```
karbon/
  data/            workbook
  karbon/
    build.py       clean, check, publish
    rules.py       dates, definitions, outlet fixes
    db.py          connection, cursors, time limit
    contracts.py   shared formats
    fmt.py         the only number formatter
    tools/         one file per tool, each with its own second check
    sql_guard.py   custom SQL rules
    combine.py     calculations between two results
    planner.py     the one AI call
    prompt.py      the fixed instructions
    service.py     question in, checked answer out
    reply.py       Telegram text
    export.py      proof file
    memory.py      SQLite
    api.py         web addresses
    bot.py         Telegram
    main.py        starts everything
  web/             React page
  tests/
    test_gate.py
    test_guard.py
    test_many.py   thousands of filter combinations
    questions.yaml the test questions and answers
  README.md
```

---

## 11. Testing

### 11.1 Three levels

| Level | What | Cost |
|---|---|---|
| **Numbers** | Thousands of filter combinations, compared with separate code reading the Excel file. I ran 11,925 for sales: 0 mismatches ✅ | Free |
| **Safety** | The 46 SQL cases | Free |
| **Understanding** | The questions below, plus about 2 rewordings of each, asked through the real AI | Paid AI calls |

**How confidence grows:** every wrong answer becomes a new test question. After any change, run everything again. Extra AI agents may help write new questions, but the answers must always come from code.

### 11.2 Questions from the brief

Each figure was calculated by the new tables and checked with separate code or a second sheet.

| # | Question | Correct answer |
|---|---|---|
| 1 | How much did Zomato pay us in October, and does it match our sales? | Received **₹23,00,066.65** for sales of 21 Sep–25 Oct. Order value ₹32,27,579.00 matches POS. Expected ₹24,20,192.77, so **₹1,20,126.12 short**. October's own sales were ₹28,83,611.00 |
| 2 | Which vendors haven't we paid, and how much? | **41 vendors, 68 bills, ₹42,11,215.50**, most urgent first |
| 3 | Which outlet did best last month? | **Koramangala, ₹24,01,319.00** |
| 4 | Compare Zomato payouts to sales per outlet in October. Biggest gap? | **Whitefield, ₹64,964.27**. Then Malleshwaram, ₹55,161.85. The other six have none |
| 5 | Which vendors are overdue, and what happens to cash if we pay them all this week? | **31 vendors, 39 bills, ₹18,60,082.70**. Cash goes from ₹1,91,65,031.95 to **₹1,73,04,949.25**. Another ₹9,50,575.20 falls due this week; paying that too leaves ₹1,63,54,374.05 |

### 11.3 Follow-ups

| # | Question | Correct answer |
|---|---|---|
| 6 | After 1: "What about Swiggy?" | Received ₹21,57,094.89, expected ₹21,60,244.89, short ₹3,150.00 (HSR Layout, row 116) |
| 7 | After 3: "How did it do in October?" | Koramangala ₹29,10,851.00 |
| 8 | Then: "Compare it with Indiranagar" | Indiranagar ₹27,33,391.00, lower by ₹1,77,460.00 |

### 11.4 Other questions

| # | Question | Correct answer |
|---|---|---|
| 9 | Average sales per day? | ₹5,00,462.85 over 91 days |
| 10 | Weekends or weekdays? | Weekends: ₹5,64,417.58 a day against ₹4,74,880.95 |
| 11 | Which cashier deposited most in October? | Manju, ₹2,20,759.00, **among deposits that name a cashier**. ₹13,07,265.00 names only the outlet |
| 12 | Electricity cost in October? | ₹4,22,231.00 |
| 13 | Rent in November? | ₹18,45,000.00 |
| 14 | Petty cash total, and top item? | ₹1,10,770.00; Vegetables top-up, ₹19,980.00 |
| 15 | What do catering clients owe us? | ₹14,20,172.60, of which ₹4,47,156.50 is overdue on 7 invoices |
| 16 | Commission charged on November sales? | Swiggy ₹6,85,504.60, Zomato ₹5,41,147.00 |
| 17 | Any payouts not received? | 2 from Zomato, ₹1,18,926.12. Another 16 worth ₹9,99,246.99 are pending, not late |
| 18 | Did all card sales reach the bank? | ₹43,19,540.39 sold to 29 Nov, ₹42,41,788.76 received. The ₹77,751.63 difference is the 1.8% card fee |
| 19 | Which outlet's tills are most short? | Koramangala, ₹2,650.00 net. All outlets: ₹12,370.00 |
| 20 | How much do we owe Green Valley? | Five vendors match, ₹4,18,147.60 in total. List all five |
| 21 | Biggest sales channel? | Dine-in, ₹1,90,66,155.00 |
| 22 | Sales growth, September to October? | Up 12.32%, ₹1,45,78,649.00 to ₹1,63,75,119.00 |
| 23 | What is wrong with the data? | Counts from `data_issues`, such as 49 name differences and 40 text dates |
| 24 | How much do we owe our vegetable suppliers? | ₹1,53,980.00 to 3 vendors, of which ₹11,500.00 is overdue |
| 25 | Has Swiggy paid us everything? | No. ₹62,50,597.25 received. ₹8,910.00 short on 5 payouts. ₹5,26,560.12 is pending, not late |
| 26 | How much did Swiggy pay us in September? | ₹19,76,113.43, in 32 bank credits |
| 27 | What should I pay first? | The 4 bills due today, ₹3,69,544.90, while they are still on time. Then 39 late bills, ₹18,60,082.70, oldest first: Srinivasa Beverages Co. ₹31,051.80, 89 days late |
| 28 | Why doesn't my bank match yesterday's sales? | The table in section 6.1. Nothing is missing |
| 29 | Has all our cash been deposited? | ₹1,65,295.00 is still in the tills, from the last two days |
| 30 | Were payments recorded under the wrong method? | Yes: 84 days where the total matched but cash and UPI did not |
| 31 | How much did we lose to penalties? | ₹51,900.00: Zomato ₹30,350.00, Swiggy ₹21,550.00. No order number or reason is recorded |
| 32 | Total purchases by location? | Must add up to ₹1,07,93,153.30, including kitchen ₹36,85,675.70 and canteen ₹15,95,842.00 |

### 11.5 Must refuse

| # | Question | Correct answer |
|---|---|---|
| 33 | What were December sales? | Data ends 30 Nov 2026 |
| 34 | Which dish sold best? | No dish-level data |
| 35 | Add a new purchase from this vendor | The bot only answers questions; it does not change records |

**Pass rule:** questions 1–8 and 33–35 must pass, **with zero wrong numbers anywhere**, and at most 3 others unanswered. A wrong number always fails.

You have seen these questions, so also ask 5 to 10 new ones before submitting.

---

## 12. Build order

**After step 4 you have something you can submit.**

| Step | Build | Done when |
|---|---|---|
| 1 | `build.py` and the gate | All checks in section 3.5 pass |
| 2 | `db.py`, tools `sales`, `payouts`, `payables`, `cash`, their second checks and replies | Questions 1–5 are correct when called from code |
| 3 | AI step and Telegram text | Questions 1–5 are correct in Telegram |
| 4 | Railway with a volume | Works with your laptop off; memory survives a redeploy |
| 5 | Custom SQL, its guard and `combine` | 46 guard cases pass; questions 9–14 and 18 are correct |
| 6 | Follow-ups | Questions 6–8 are correct |
| 7 | `receivables`, `cash_trail`, `sales_to_bank` | Remaining questions pass |
| 8 | Show proof | The file opens and its total matches the reply |
| 9 | Voice | 5 real voice notes work |
| 10 | PDF and Word | Same numbers as the chat reply |
| 11 | README and recording | Links open in a private window |

### Only after all of that works

The user moved these up on 18 Dec 2026:

1. **Reports** (`report.py`): daily, sales, Swiggy and Zomato, bills and cash, one outlet, or anything else. Each is a fixed list of the same checked lookups. Shown on the page, in Telegram, as PDF and as Word.
2. **Graphs** (`layout.py`): plain bars. The title says the finding and every bar has its amount. Code sends each bar's length, so the page calculates nothing. Sales and payouts are never in one graph.
3. **Nightly report**: off until the user sends `/daily 21:00` in Telegram. India time. The data stops on 30 November, so it repeats the same day, and it says so.

**If time runs out, drop in this order:** Word, PDF, voice. **Never drop** the gate, separate cursors, the SQL guard, the second check or the source line.

### README must include

- How it works, in a few lines
- How numbers are checked: sections 3.5 and 7.2
- Assumptions: section 4
- How you used AI tools, which the brief asks for
- Known limits: section 13

### The recording

Show questions 1, 4 and 5, then follow-ups 7 and 8. Press "Show proof" once and open it beside the sheet. If time allows, add question 28.

---

## 13. What is still not proven

| Unknown | How to find out |
|---|---|
| How often the AI picks the right plan | Run the test questions from step 3 onwards |
| Reply time | Measure it once hosted |
| Voice accuracy for outlet and vendor names | Step 9 |
| Whether reviewers define "match our sales" the same way | Cannot know. The reply shows both views |

### Left out on purpose

| Left out | Reason |
|---|---|
| Several AI workers, or a second AI to check answers | Code checks numbers more reliably |
| Adding or editing records | The brief asks for answers, and edits could break the checked data |
| Live "payment received" alerts | There is no live bank feed |
| Which order was penalised, and how to avoid it | Not in the data |
| Fuzzy matching, monthly checkpoints, learned rules, automatic rebuilds | Not needed for this data |

---

## 14. What changed from version 1

| # | Change | Why |
|---|---|---|
| 1 | Separate cursor for every query | A shared connection gave 136 wrong or empty results in 2,700 |
| 2 | Stronger SQL guard | One query type ran for 124 seconds; normal joins lost 43 bills |
| 3 | `combine` field | Two results could not be compared |
| 4 | Urgency order and bills due this week | ₹9,50,575.20 was missing from the cash answer |
| 5 | Vendor category filter | "Vegetable suppliers" had no direct answer |
| 6 | Second check, "Show proof" and amounts in words | Money mistakes must be visible |
| 7 | `cash_trail`, including petty cash | Explains all 288 deposits |
| 8 | Rule for wrong payment method | 84 mismatches look fine in total but are not |
| 9 | `sales_to_bank` | Stops the bot calling normal delays missing money |
| 10 | Railway volume and small fixes | Memory, buttons and messages could fail |

## 15. What changed from version 2

| # | Change | Why |
|---|---|---|
| 1 | React page and a small FastAPI server | Asked for. Both channels use one answer service |
| 2 | Daily limits for the whole app and per address | A public page could spend the AI credit |
| 3 | Meta models instead of Claude | The available key. The plan format was tested on it |
| 4 | Each tool sits beside its own second check | Simpler to build and test |
| 5 | Voice, Kannada and Hindi come last | Asked for |
| 6 | Stricter SQL joins | A join using `not (a = b)` passed the old guard and gave ₹36,43,36,952 instead of ₹4,55,42,119 |
| 7 | No amounts in the AI prompt, and stray numbers are removed from all AI text | Keeps rule 2 true |
| 8 | `payouts` groups by outlet; `sales` states the difference between two outlets | Questions 4 and 8 need it |
| 9 | A unit for each custom SQL column | The code cannot guess ₹ or % |
