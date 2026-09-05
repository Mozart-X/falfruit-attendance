"""Bikram Sambat (BS) dates. Storage stays AD; everything SHOWN is BS.

The database keeps real datetimes (AD) — that's what makes hour math and
ordering safe. This module converts at the display edge, and turns a BS
month into an AD date range for filtering.
"""
import json

import nepali_datetime

MONTHS = ["Baishakh", "Jestha", "Asar", "Shrawan", "Bhadra", "Asoj",
          "Kartik", "Mangsir", "Poush", "Magh", "Falgun", "Chaitra"]

def _supported_range():
    """The BS years this build can actually convert, asked of the library.

    These were hardcoded to 1977..2099, which is what nepali_datetime happened
    to support when it was written. Hardcoding means a library upgrade that adds
    years does nothing until somebody remembers to edit this file — and when the
    ceiling is finally reached the app does not fail, it silently clamps every
    date to the last supported month, which is worse.

    Asking the library instead means upgrading it is the whole fix. The ceiling
    is one year below what can be constructed, because month_range_ad() needs
    the FOLLOWING year to work out where a month ends.
    """
    lo = 1976
    while lo < 2000:
        try:
            nepali_datetime.date(lo, 1, 1).to_datetime_date()
            break
        except Exception:
            lo += 1
    hi = lo
    while hi < 2400:
        try:
            nepali_datetime.date(hi + 1, 1, 1).to_datetime_date()
        except Exception:
            break
        hi += 1
    # hi is the highest year that can be CONSTRUCTED; the usable ceiling is one
    # below it, because month_range_ad(y, 12) has to build (y + 1, 1, 1) to find
    # where Chaitra ends.
    return lo + 1, hi - 1


YEAR_MIN, YEAR_MAX = _supported_range()
# Range offered in the on-screen date picker: far enough back for old join
# dates, up to whatever the library can still convert.
PICK_MIN, PICK_MAX = 2070, YEAR_MAX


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
