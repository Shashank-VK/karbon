"""Dates, names and definitions. Nothing else in the code may define these."""
from datetime import date

TODAY = date(2026, 11, 30)
YESTERDAY = date(2026, 11, 29)
WEEK_END = date(2026, 12, 6)  # "this week" is TODAY to WEEK_END, both included
DATA_START = date(2026, 9, 1)
DATA_END = date(2026, 11, 30)

MONTHS = {"2026-09": "September 2026", "2026-10": "October 2026", "2026-11": "November 2026"}
OUTLETS = ["Indiranagar", "Koramangala", "HSR Layout", "Whitefield", "Jayanagar", "Electronic City", "JP Nagar", "Malleshwaram"]
KITCHEN = "Central Kitchen"
CHANNELS = ["Dine-in", "Takeaway", "Swiggy", "Zomato", "Catering"]
PLATFORMS = ["Swiggy", "Zomato"]
OUTLET_TYPOS = {"Indira Nagar": "Indiranagar", "Malleswaram": "Malleshwaram", "Kormangala": "Koramangala"}

# Severity: a late item is serious after this many days, or from this amount
SEVERE_DAYS = 30
SEVERE_AMOUNT = 100000
CARD_FEE_PERCENT = "1.8"
MAX_ROWS = 10  # table rows shown in a reply unless show_all
