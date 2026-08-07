"""Every pay-hour rule lives in THIS file and nowhere else.

If you ever change how hours are paid (break rules, overtime), edit here.
Duty length and setup credit are no longer code — head office edits them in
Django admin under Site settings. Views only call these functions and format
the results.

The rules, in plain words:
- A day is a list of punches. IN→OUT pairs are "sessions"; sessions are
  summed, the gaps between them (breaks) are NOT paid.
- A session still open right now counts up to the current minute — but
  only if it was opened today. An IN from a past day with no OUT pays
  nothing and is reported as "missed checkout" for head office to fix.
- +setup credit once per worked day (shop opening/closing time).
- Duty is the configured minutes per worked day; more is overtime, less
  undertime.
"""
from collections import defaultdict

from django.utils import timezone

from .models import SiteSettings


def duty_minutes(cfg=None):
    """Configured duty length in minutes."""
    return (cfg or SiteSettings.load()).duty_minutes


def fmt_min(m):
    """735.2 -> '12h 15m'"""
    m = int(round(m))
    return f"{m//60}h {m%60}m"


def fmt_diff(total_min, cfg=None):
    """One number instead of two columns: how a day compares to duty.
    Returns ('+0h 40m', 'ot') over, ('−1h 5m', 'sh') short, ('✓', 'ot') exact.

    Pass `cfg` (a SiteSettings) when calling this in a loop — otherwise each
    call re-reads the settings row.
    """
    d = int(round(total_min - duty_minutes(cfg)))
    if d > 0:
        return "+" + fmt_min(d), "ot"
    if d < 0:
        return "−" + fmt_min(-d), "sh"
    return "✓", "ot"


def worked_minutes(punches, now=None):
    """Sum of IN->OUT sessions in minutes. See module docstring for rules."""
    total = 0.0; open_at = None
    for p in sorted(punches, key=lambda x: x.at):
        if p.kind == "IN":
            open_at = p.at
        elif p.kind == "OUT" and open_at is not None:
            total += (p.at - open_at).total_seconds() / 60.0
            open_at = None
    if open_at is not None:                      # still checked in
        now = now or timezone.now()
        if timezone.localtime(open_at).date() == timezone.localdate() and now > open_at:
            total += (now - open_at).total_seconds() / 60.0
    return total


def day_summary(punches, cfg=None):
    """Roll one worker's one day up into paid numbers.

    `cfg` is an optional SiteSettings. Callers looping over many days should
    load it once and pass it in; the settings row is otherwise re-read per call.
    """
    cfg = cfg or SiteSettings.load()
    plist = sorted(punches, key=lambda x: x.at)
    worked = worked_minutes(plist)
    is_open = bool(plist) and plist[-1].kind == "IN"
    missed_out = is_open and timezone.localtime(plist[-1].at).date() != timezone.localdate()
    setup = cfg.setup_credit_min if worked > 0 else 0
    total = worked + setup
    duty = cfg.duty_minutes
    return {
        "worked_min": worked,           # raw on-the-clock minutes
        "setup_min": setup,             # daily credit (0 if absent)
        "total_min": total,             # what the day pays
        "overtime_min": max(0.0, total - duty),
        "shortfall_min": max(0.0, duty - total),
        "open": is_open,                # currently checked in / no OUT yet
        "missed_out": missed_out,       # open AND from a past day = data error
    }


def day_blocks(punches):
    """A day's punches as display pairs: ['9:00 AM→1:00 PM', '3:00 PM→…']."""
    blocks = []; open_at = None
    for p in sorted(punches, key=lambda x: x.at):
        t = timezone.localtime(p.at).strftime("%I:%M %p").lstrip("0")
        if p.kind == "IN":
            if open_at is not None:
                blocks.append(open_at + "→…")
            open_at = t
        else:
            if open_at is not None:
                blocks.append(open_at + "→" + t); open_at = None
            else:
                blocks.append("?→" + t)
    if open_at is not None:
        blocks.append(open_at + "→…")
    return blocks


def group_by_day(punches):
    """[Punch, ...] -> {local_date: [Punch, ...]}"""
    days = defaultdict(list)
    for p in punches:
        days[timezone.localtime(p.at).date()].append(p)
    return days


def month_totals(days, cfg=None):
    """Sum day_summary over {date: [Punch,...]} (one worker, one month).

    under_days excludes a day that is merely still in progress right now.
    """
    cfg = cfg or SiteSettings.load()
    today = timezone.localdate()
    tot = {"days": 0, "worked": 0.0, "total": 0.0, "ot": 0.0, "under": 0.0,
           "flagged_days": 0, "missed": 0, "under_days": 0, "moved_days": 0,
           "branches": set()}
    for d, plist in days.items():
        s = day_summary(plist, cfg)
        tot["days"] += 1
        tot["worked"] += s["worked_min"]; tot["total"] += s["total_min"]
        tot["ot"] += s["overtime_min"];   tot["under"] += s["shortfall_min"]
        if any(p.flagged for p in plist): tot["flagged_days"] += 1
        if s["missed_out"]: tot["missed"] += 1
        if s["shortfall_min"] > 0 and not (s["open"] and d == today):
            tot["under_days"] += 1
        if day_moved(plist):
            tot["moved_days"] += 1
        tot["branches"] |= {p.branch.name for p in plist if p.branch}
    return tot


def day_moved(punches):
    """True when one day's punches span more than one branch — i.e. the worker
    opened a shift at one branch and closed it at another. Allowed for regular
    staff, but head office should be able to see it without reading the branch
    column on every row."""
    return len({p.branch_id for p in punches if p.branch_id}) > 1
