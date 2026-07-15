"""Bikram Sambat (BS) dates. Storage stays AD; everything SHOWN is BS.

The database keeps real datetimes (AD) — that's what makes hour math and
ordering safe. This module converts at the display edge, and turns a BS
month into an AD date range for filtering.
"""
import json

import nepali_datetime

MONTHS = ["Baishakh", "Jestha", "Asar", "Shrawan", "Bhadra", "Asoj",
          "Kartik", "Mangsir", "Poush", "Magh", "Falgun", "Chaitra"]

# nepali_datetime supports BS 1976..2100; stay one year inside for next-month math
YEAR_MIN, YEAR_MAX = 1977, 2099
# range offered in the on-screen date picker (past join dates .. near future)
PICK_MIN, PICK_MAX = 2070, 2099


def today_bs():
    """Current BS (year, month)."""
    d = nepali_datetime.date.today()
    return d.year, d.month


def bs_str(ad_date):
    """AD date -> '27 Asar 2083'"""
    b = nepali_datetime.date.from_datetime_date(ad_date)
    return f"{b.day} {MONTHS[b.month - 1]} {b.year}"


def bs_day_month(ad_date):
    """AD date -> '27 Asar' (short, for per-day rows)"""
    b = nepali_datetime.date.from_datetime_date(ad_date)
    return f"{b.day} {MONTHS[b.month - 1]}"


def bs_year_month(ad_date):
    """AD date -> (bs_year, bs_month), for building ?y=&m= links."""
    b = nepali_datetime.date.from_datetime_date(ad_date)
    return b.year, b.month


def month_name(m):
    return MONTHS[m - 1]


def month_range_ad(y, m):
    """BS month -> [start, end) as AD dates, for queryset filtering."""
    start = nepali_datetime.date(y, m, 1).to_datetime_date()
    ny, nm = (y + 1, 1) if m == 12 else (y, m + 1)
    end = nepali_datetime.date(ny, nm, 1).to_datetime_date()
    return start, end


def to_bs_parts(ad_date):
    """AD date -> (bs_year, bs_month, bs_day)."""
    b = nepali_datetime.date.from_datetime_date(ad_date)
    return b.year, b.month, b.day


def parse_bs(y, m, d):
    """BS (y, m, d) parts -> AD date, or None if blank/invalid."""
    try:
        return nepali_datetime.date(int(y), int(m), int(d)).to_datetime_date()
    except (ValueError, TypeError):
        return None


def _days_map():
    """{bs_year: [days in month 1..12]} for the picker range. Built once."""
    m = {}
    for y in range(PICK_MIN, PICK_MAX + 1):
        m[y] = [(month_range_ad(y, mo)[1] - month_range_ad(y, mo)[0]).days for mo in range(1, 13)]
    return m


DAYS_MAP = _days_map()
DAYS_JSON = json.dumps(DAYS_MAP)
MONTHS_JSON = json.dumps(MONTHS)


def today_bs_parts():
    d = nepali_datetime.date.today()
    return [d.year, d.month, d.day]
