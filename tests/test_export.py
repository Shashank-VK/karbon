import io
from datetime import date
from decimal import Decimal

from openpyxl import load_workbook

from karbon.contracts import Answer, Call, Check, Part, ProofTable, Record, Result
from karbon.export import proof_file


def record() -> Record:
    check = Check(status="passed", text="Equals 2 bank credits.")
    part = Part(tool="payouts", status="ok", headline="Zomato paid ₹3,01,234.50.", check=check,
                source="Aggregator payouts, Amount received, 3 rows", sql="select 1")
    rows = [["7", "=HYPERLINK(\"http://x\",\"a\")", "2026-10-07", "100000.00"],
            ["9", "+cmd", "2026-10-08", "201234.50"],
            ["12", "@SUM(A1)", None, "0.00"]]
    table = ProofTable(sheet="Aggregator payouts", columns=["Excel row", "Remarks", "Payout date", "Received"],
                       units=["count", "text", "date", "money"], rows=rows, total_column="Received", total="301234.50")
    same = table.model_copy(update={"sheet": "Aggregator payouts"})
    res = Result(**part.model_dump(), proof=[table, same])
    ans = Answer(id="a1", status="answer", question="What did Zomato pay?", title="Zomato", assumptions=["Today is 30 Nov 2026."],
                 parts=[part], combined=["=1+1 is not a formula."])
    return Record(time="2026-11-30T10:00:00", question=ans.question, calls=[Call(tool="payouts")], entities=[], answer=ans, results=[res])


def test_proof_file_total_equals_proof_total():
    wb = load_workbook(io.BytesIO(proof_file(record())))
    assert wb.sheetnames == ["Answer", "Aggregator payouts", "Aggregator payouts 2"]
    ws = wb["Aggregator payouts"]
    amounts = [ws.cell(r, 4).value for r in (5, 6, 7)]
    assert all(isinstance(a, (int, float)) for a in amounts)
    assert sum(Decimal(str(a)) for a in amounts) == Decimal("301234.50") == Decimal(str(ws.cell(8, 4).value))
    assert ws.cell(8, 1).value == "Total"
    assert ws.cell(5, 1).value == 7 and ws.cell(5, 3).value.date() == date(2026, 10, 7)
    assert "₹" in ws.cell(5, 4).number_format and ws.cell(7, 3).value is None


def test_text_that_looks_like_a_formula_stays_text():
    wb = load_workbook(io.BytesIO(proof_file(record())))
    for sheet in wb:
        for row in sheet.iter_rows():
            for cell in row:
                assert cell.data_type != "f", (sheet.title, cell.coordinate)
    ws = wb["Aggregator payouts"]
    assert ws["B5"].value.startswith("=HYPERLINK") and ws["B6"].value == "+cmd" and ws["B7"].value == "@SUM(A1)"


def test_answer_sheet_has_question_check_source_sql_and_combined():
    ws = load_workbook(io.BytesIO(proof_file(record())))["Answer"]
    text = "\n".join(str(c.value) for row in ws.iter_rows() for c in row if c.value)
    for part in ("What did Zomato pay?", "Zomato paid ₹3,01,234.50.", "passed: Equals 2 bank credits.",
                 "Aggregator payouts, Amount received, 3 rows", "select 1", "=1+1 is not a formula."):
        assert part in text
    assert all(c.data_type != "f" for row in ws.iter_rows() for c in row)
