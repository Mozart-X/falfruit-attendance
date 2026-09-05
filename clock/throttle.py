"""Slow down password guessing on /login/ without getting in anyone's way.

Design constraints, in order:

1. Never lock an ACCOUNT. Locking "ram" after N wrong guesses lets anyone lock
   any worker out of their shift by typing rubbish at the login page. Only the
   source address is throttled, so a guesser slows themselves down and nobody
   else notices.
2. Be generous. A worker mistyping a hand-issued password twice, or a manager
   trying three old ones, must never see this. The limit is deliberately far
   above honest fumbling and far below what guessing needs.
3. Fail open. If the cache is unavailable the login page must still work — a
   broken throttle that blocks sign-in is worse than no throttle.

The client address is the fiddly part: nginx proxies from localhost and the
Cloudflare tunnel terminates outside, so REMOTE_ADDR is 127.0.0.1 for EVERY
request. Keying on that would put all staff in one bucket and lock the whole
company out after a few bad guesses — the opposite of the goal.
"""
import logging

from django.core.cache import cache

logger = logging.getLogger("clock.audit")

# 12 failures from one address in 15 minutes, then that address waits 15
# minutes. Honest use never reaches it; guessing drops to ~48 tries an hour.
MAX_FAILURES = 12
WINDOW_SEC = 15 * 60


def client_ip(request):
    """The real caller, unwrapping the proxies in front of us.

    Cloudflare sets CF-Connecting-IP and nginx appends to X-Forwarded-For. Both
    are client-supplied headers and therefore spoofable in principle; here the
    only thing that buys an attacker is evading their own throttle, so trusting
    them is the right trade. Falling back to REMOTE_ADDR would be worse than
    useless — it is 127.0.0.1 for everyone.
    """
    cf = request.headers.get("cf-connecting-ip")
    if cf:
        return cf.strip()[:45]
    fwd = request.headers.get("x-forwarded-for")
    if fwd:
        # leftmost entry is the original client; the rest are proxies
        return fwd.split(",")[0].strip()[:45]
    return (request.META.get("REMOTE_ADDR") or "?")[:45]


def _key(request):
    return f"loginfail:{client_ip(request)}"


def seconds_blocked(request):
    """0 when the caller may try, else roughly how long they must wait."""
    try:
        n = cache.get(_key(request), 0)
    except Exception:                       # cache down: never block sign-in
        logger.exception("login throttle: cache read failed, allowing")
        return 0
    return WINDOW_SEC if n >= MAX_FAILURES else 0


def record_failure(request):
    key = _key(request)
    try:
        # add() only sets when absent, so the window starts at the first failure
        # and does NOT slide forward on every later one. Without this a steady
        # trickle of guesses would keep renewing its own block for ever.
        cache.add(key, 0, WINDOW_SEC)
        n = cache.incr(key)
    except Exception:
        logger.exception("login throttle: cache write failed, not counting")
        return
    if n == MAX_FAILURES:
        logger.warning("login throttle: %s reached %s failures, pausing it for %s min",
                       client_ip(request), n, WINDOW_SEC // 60)


def clear(request):
    """A correct password wipes the slate for that address."""
    try:
        cache.delete(_key(request))
    except Exception:
        pass
