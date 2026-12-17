"""The only place that turns numbers and dates into text."""
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

CENT = Decimal("0.01")


def _group(whole: str) -> str:
    head, tail = whole[:-3], whole[-3:]
    while head:
        tail = head[-2:] + "," + tail
        head = head[:-2]
    return tail


def money(x) -> str:
    x = Decimal(str(x)).quantize(CENT, ROUND_HALF_UP)
    whole, cents = f"{abs(x):.2f}".split(".")
    return ("-" if x < 0 else "") + "₹" + _group(whole) + "." + cents


def big(x) -> str:
    """Money for a headline: from 1 lakh up it is also said in words."""
    x = Decimal(str(x))
    a = abs(x)
    if a >= 10_000_000:
        return f"{money(x)} (₹{(a / 10_000_000).quantize(CENT, ROUND_HALF_UP)} crore)"
    if a >= 100_000:
        lakh = (a / 100_000).quantize(CENT, ROUND_HALF_UP)
        return f"{money(x)} (₹{lakh} lakh)" if lakh < 100 else f"{money(x)} (₹1.00 crore)"
    return money(x)


def short(x) -> str:
    """For graphs and boxes: ₹18.60 lakh. Below 1 lakh, the exact amount."""
    text = big(x)
    return ("-" if Decimal(str(x)) < 0 else "") + text[text.index("(") + 1:-1] if "(" in text else text


def count(x) -> str:
    x = Decimal(str(x))
    if x != x.to_integral_value():
        x = x.quantize(CENT, ROUND_HALF_UP)
        whole, part = f"{abs(x)}".split(".")
        return ("-" if x < 0 else "") + _group(whole) + "." + part
    return ("-" if x < 0 else "") + _group(str(abs(int(x))))


def percent(x) -> str:
    return f"{Decimal(str(x)).quantize(CENT, ROUND_HALF_UP)}%"


def day(x) -> str:
    """2 Oct 2026"""
    d = date.fromisoformat(str(x)[:10])
    return f"{d.day} {d:%b %Y}"


def period(a, b) -> str:
    return day(a) if str(a)[:10] == str(b)[:10] else f"{day(a)} to {day(b)}"


def cell(x, unit: str) -> str:
    if x is None or x == "":
        return "–"
    if unit == "text":
        return str(x)
    return {"money": money, "percent": percent, "count": count, "date": day}[unit](x)


def plural(n, word: str) -> str:
    """3 bills, 1 bill"""
    return f"{count(n)} {word}" + ("" if int(n) == 1 else "s")
