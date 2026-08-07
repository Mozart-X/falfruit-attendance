# Handoff — session notes for the next agent

Written 2026-08-07. Read this **before** exploring the codebase; it records the
root causes, the decisions the owner made, and the traps, so none of it has to be
re-derived. `README.md` covers normal setup and is still accurate.

---

## Stack / environment facts worth not rediscovering

- Django **6.1**, Python **3.14**. `requirements.txt` says `Django>=6.0` because
  4.2/5.x crash in the admin on 3.14.
- SQLite, `TIME_ZONE = "Asia/Kathmandu"`, all dates shown in **Bikram Sambat**
  (`clock/nepdate.py`; BS is the URL/display format, AD is the DB format).
- Dev server: `.claude/launch.json` has an `attendance` config on port 8000.
- Dev seed logins are documented in `README.md:21` (`admin / admin123`). Seeded
  data: 5 calibrated branches, 11 users, ~346 punches.
- Public access is a **cloudflared quick tunnel** (`run-https.bat`) which hands
  out a **random `*.trycloudflare.com` host every restart**. This matters a lot —
  see the CSRF section.
- `.gitignore` is already correct: `db.sqlite3` and `cloudflared.exe` are **not**
  tracked. Don't "fix" this.

---

## What this session changed, and the actual root cause of each

| Reported symptom | Real cause | Fix |
|---|---|---|
| Dashboard tiles white / invisible | `reports.py` emitted `cls:"purple"`; `dashboard.html` had no `.tile.purple` rule → no background → white on white | Added the rule **plus** a `background:var(--dark)` fallback on base `.tile` so an unknown class fails *visible* |
| Constant CSRF errors on login | Tunnel host is random each restart; Django rejects HTTPS POSTs whose `Origin` isn't in `CSRF_TRUSTED_ORIGINS`, which was empty. `README.md:70` documents the trap | Wildcard trusted origins for trycloudflare/ngrok/loca.lt + friendly `clock/csrf.html` failure page via `CSRF_FAILURE_VIEW` |
| 5-second lag on check in/out | `clock.html` had `const REVEAL=5000` — a deliberate "reward moment"; server had already answered. Cooldown was hardcoded `COOLDOWN-5` | Now `SiteSettings.reveal_ms` (default **400ms**), cooldown derived from it |
| Attendance request with only a check-out got approved then errored | `request_attendance` accepted input `apply_manual_day` could **never** approve → head office dead-ended. Two code paths, two rule sets | `apply_manual_day(..., commit=False)` is now the single rule set, called by the worker's form too. Duplicate pending requests blocked |

### Bugs found that were never reported

- **`Punch.user` was `on_delete=CASCADE`** — deleting a user in admin silently
  erased their whole attendance history. Now `SET_NULL` + `worker_name` /
  `worker_code` snapshot frozen on each row. Migration `0007` backfilled all 346.
- **Reports 500'd on a deleted user.** `reports.py` did `p.user.username`, and
  `{% url 'worker_month' r.worker_id %}` with a `None` id raises
  `NoReverseMatch`. Caught by the new tests, not by inspection.
- **Media 404'd in production.** Uploads were only routed when `DEBUG=1`, so
  every logo would break live. WhiteNoise cannot fix this — it indexes at
  startup, so a logo uploaded later needs a restart. Now served by
  `django.views.static.serve` unconditionally (`urls.py`), deliberately.
- **Manual days were filed against the HOME branch.** Two places hardcoded
  `prof.branch`: `apply_manual_day` (a forgotten day at another branch was
  recorded at home) and `worker_day_save` (which deletes and rewrites a day, so
  merely correcting a *time* silently relocated the day to the home branch —
  destroying real data during an unrelated edit). Both now go through
  `day_branch(worker, d, fallback)`: the day's existing branch → an explicitly
  passed branch → home. Requests carry a branch and multi-branch workers get a
  picker on the request form. Locked by `ManualDayBranchTests`.
- `worker_edit` 500'd for any user without a profile (e.g. `createsuperuser`).
- `staff_activate` had no `is_staff` guard (`staff_dormant` did).
- `AUTH_PASSWORD_VALIDATORS` was `[]`; SQLite had no WAL / busy timeout.

---

## Decisions the owner made — do NOT silently revert these

1. **Staff types (note the semantics, they were flipped mid-session):**
   - `REGULAR = "R"` → **may punch at ANY branch**, branch recorded on every punch. This is the default.
   - `BRANCH_ONLY = "B"` → home branch only, plus any `extra_branches` ticked.
   - I argued restricting regular staff preserves the anti-fraud signal; the owner
     chose the opposite and that call stands. Compensation: `Punch.away` marks any
     punch outside the home branch, so movement stays visible without blocking.
2. **Deletion has two doors in Django admin.** "Delete" keeps attendance history
   (safe, `SET_NULL` + frozen name). "⚠ PURGE" erases the person *and* their
   attendance, blocked for superusers. The app GUI keeps only reversible
   *dormant*. Owner asked for real deletion to live in Django admin only.
3. **Punch reveal delay is admin-adjustable**, default 400ms.
4. **Cross-branch shifts are allowed but flagged.** A worker may check in at one
   branch and out at another; the day gets a purple `moved` marker in the daily
   table, worker month sheet, and a `moved N` count in the monthly rollup.
5. **Home branch wins fence ties.** If two fences overlap the worker, their own
   branch is recorded even when a neighbour is marginally nearer — but walking to
   another branch still resolves there with no extra tap.
6. **Staff type is freely editable after the fact** — dropdown on the user's
   admin page, plus bulk actions on `/admin/clock/workerprofile/`. NOTE a naming
   risk: the owner's first description had "branch staff" as the multi-branch
   type, then flipped it. Current labels are "Regular staff — may punch at any
   branch" and "Branch staff — home branch only". If the owner ever says
   "promoted to branch staff" meaning *more* access, the labels read backwards
   to them — confirm before acting, don't just swap the semantics.
7. **DO NOT change the check-in/check-out interface.** Owner was explicit
   ("staff freak out"). Same buttons, same positions, same flow. The branch name
   in the header was already there; it now follows the branch they're actually at.

---

## Architecture notes / traps

**`SiteSettings` (`clock/models.py`)** — singleton, `pk=1`, read via
`SiteSettings.load()`. Holds company name, app name, support note, three logo
slots, accent colour, and the policy numbers that used to be constants in
`settings.py` (`duty_minutes`, `setup_credit_min`, `punch_gap_sec`, `reveal_ms`).

- `load()` is **deliberately uncached**. An earlier version memoised it on the
  class; that was faster but held a stale object across a rolled-back
  transaction, which broke a test and would have been a real landmine. Instead
  the config is **threaded explicitly** through hot loops: `day_summary(punches,
  cfg)`, `month_totals(days, cfg)`, `fmt_diff(total, cfg)`, `duty_minutes(cfg)`.
  Report views call `SiteSettings.load()` once and pass it down. **If you add a
  loop calling `day_summary`, pass `cfg` or you reintroduce N+1.**
- `save()` downgrades `force_insert` when row 1 exists, so `objects.create()`
  collapses onto the singleton instead of raising `IntegrityError`.
- `delete()` is a no-op by design.

**Admin template override.** `templates/admin/base_site.html` lives in a
**project-level `DIRS`**, not in `clock/templates/`. Reason: `APP_DIRS` searches
`INSTALLED_APPS` in order and `django.contrib.admin` is first. Moving `clock`
above it would make `clock.admin` register `User` before `auth.admin` does →
`AlreadyRegistered` crash. `DIRS` is searched before `APP_DIRS`, so it wins.
**Don't reorder `INSTALLED_APPS` to "simplify" this.**

**Multi-branch resolution** — one rule, implemented twice and they must stay in
sync:
- server: `nearest_branch(options, lat, lon, prefer_id)` in `clock/views/worker.py`
- browser: `locate()` in `clock/templates/clock/clock.html`

Order: home branch if inside it → else nearest fence inside → else nearest
overall (for the "move closer" message). `WorkerProfile.allowed_branches()` is
the single source of truth for which branches apply and **excludes uncalibrated
branches** (no coordinates = can't geofence). If you change one side, change the
other or the screen will promise a branch the punch won't record.

**Punch identity.** Use `punch.display_name` (live profile name while the account
exists, frozen `worker_name` after deletion) and `punch.away`. Never
`punch.user.username` — `user` is nullable now.

---

## Verification (all currently green)

```bash
python manage.py test
```

85 tests pass. New classes worth knowing: `MultiBranchTests` (9),
`DeletionSafetyTests`, `RequestValidationTests`, `SiteSettingsTests`,
`ManualDayBranchTests` (6).

Three pre-existing tests were **intentionally** updated, not papered over: two
asserted on user-facing copy I reworded (403 behaviour unchanged), and
`test_uncalibrated_branch_rejected` was renamed to
`..._for_branch_staff` because the old single-branch premise only holds for
branch-only staff now.

Also verified: `python manage.py check` clean; all 18 pages return 200; query
counts flat at 10–12 per page; live computed styles confirm the purple tile
renders `rgb(142, 68, 173)`.

---

## Outstanding / open items

1. **"AI text" on the worker punch page is NOT stripped.** The owner originally
   asked to remove verbose copy "all over the page", then said strictly don't
   change the check-in interface. The verbose copy is almost entirely *on that
   page*, so I only trimmed admin-only lines workers never see. Still awaiting
   the owner's call on: the 3-sentence unrecognised-device warning
   (`clock.html:53`), "One tap from your home screen, opens full-screen like a
   real app" (`clock.html:83`), and the notes in `profile.html:37` /
   `request.html:26`. Note `profile.html` and `request.html` are *not* the
   check-in screen, so those two are safe to trim; only `clock.html` is off
   limits. **Head-office report templates contain none of this** — don't go
   hunting there.
2. **All 11 existing workers were defaulted to `REGULAR`** by the migration, so
   every one of them can now punch at any branch. The owner is aware and can fix
   batches via the bulk actions on `/admin/clock/workerprofile/`
   ("Staff type → Regular" / "→ Branch staff"), which warn when a branch-only
   worker has no home branch (that combination leaves `allowed_branches()` empty,
   i.e. they cannot punch at all).
3. `AttendanceRequest.user` is still `CASCADE` — a safe delete removes that
   person's requests. Judged acceptable (approved requests already became real
   punches), but it is asymmetric with `Punch`.
4. Deploy check warnings are deliberate and can be ignored:
   `SECURE_HSTS_INCLUDE_SUBDOMAINS` / `SECURE_HSTS_PRELOAD` are intentionally off
   (HSTS scoped to the one host).
5. Nothing was committed this session — see below.

---

## Git state at handoff

- Branch `main`, level with `origin/main` (`1e1c551`), **27 files uncommitted**.
- Remote: `origin → https://github.com/Mozart-X/falfruit-attendance.git`
- New untracked files that must be included in any commit:
  `clock/migrations/0006_*.py`, `clock/migrations/0007_*.py`,
  `clock/templates/clock/csrf.html`, `clock/views/errors.py`,
  `templates/admin/base_site.html`, and this file.
- Migrations `0006` + `0007` are already applied to the local `db.sqlite3`. On
  another machine, run `python manage.py migrate` after pulling.
