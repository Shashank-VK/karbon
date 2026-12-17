"""The build gate. The workbook is loaded once and changed in memory for the failure cases."""
from contextlib import contextmanager

import duckdb
import openpyxl
import pytest

from karbon import build

WORKBOOK = build.DATA / "workbook.xlsx"


@pytest.fixture(scope="module")
def wb():
    return openpyxl.load_workbook(WORKBOOK, data_only=True)


@contextmanager
def changed(wb, sheet, row, column, value):
    """Change one cell, then put it back."""
    ws = wb[sheet]
    col = [c.value for c in ws[1]].index(column) + 1
    old = ws.cell(row, col).value
    ws.cell(row, col).value = value
    try:
        yield old
    finally:
        ws.cell(row, col).value = old


def test_gate_passes_on_the_real_workbook(wb, tmp_path):
    out = tmp_path / "new.duckdb"
    lines = build.build(wb, out)
    text = "\n".join(lines)
    for expect in ("Summary: 109 of 109", "Vendor aging totals: 5 of 5", "due date: 150 of 150", "own dates: 208 of 208",
                   "expected amount: 208 of 208", "date: 190 of 190", "follows the last: 2086 of 2086", "cash: 288 of 288",
                   "6581937.80 and 6581937.80", "1483946.80 and 1483946.80"):
        assert expect in text.replace("Every formula cell on Summary", "Summary"), expect
    c = duckdb.connect(str(out), read_only=True)
    assert c.execute("select count(*) from bank_accounts").fetchone()[0] == 4
    assert c.execute("select count(*) from bank").fetchone()[0] == 2086


def test_one_changed_money_cell_fails_and_leaves_no_file(wb, tmp_path):
    out = tmp_path / "bad.duckdb"
    with changed(wb, "Daily sales", 10, "Net sales", 99999.0):
        with pytest.raises(build.GateError) as e:
            build.build(wb, out)
    assert "audit gate failed" in str(e.value) and "Summary" in str(e.value) and "FAILED" in str(e.value)
    assert not out.exists()


def test_changed_bank_deposit_breaks_the_cash_check(wb, tmp_path):
    row = next(r for r in range(2, 400) if str(wb["Bank statement"].cell(r, 3).value).startswith("CASH DEP"))
    with changed(wb, "Bank statement", row, "Deposit (Cr)", 1.0):
        with pytest.raises(build.GateError) as e:
            build.build(wb, tmp_path / "bad.duckdb")
    assert "cash deposit is explained" in str(e.value) and "balance follows" in str(e.value)


def test_unknown_outlet_names_sheet_and_row(wb, tmp_path):
    out = tmp_path / "bad.duckdb"
    with changed(wb, "Daily sales", 10, "Outlet", "Mysore Road"):
        with pytest.raises(build.GateError) as e:
            build.build(wb, out)
    assert "Daily sales row 10" in str(e.value) and "unknown outlet 'Mysore Road'" in str(e.value)
    assert not out.exists()


def test_bad_date_text_stops_the_build(wb, tmp_path):
    with changed(wb, "Purchase invoices", 5, "Invoice date", "2026.09.04"):
        with pytest.raises(build.GateError) as e:
            build.build(wb, tmp_path / "bad.duckdb")
    assert "Purchase invoices row 5" in str(e.value)
