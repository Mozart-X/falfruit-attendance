"""Trail for the sensitive changes that used to happen invisibly.

Branch coordinates decide who can check in. Editing them on the Branches page
(`branch_edit`) never used to be recorded anywhere, so a wrong change left no
trace of who or when. `record()` fixes that: it writes a line to the clock log
AND an admin LogEntry, so the change shows up in /admin/ history and in
logs/clock.log. (The old GPS "set to my current spot" button that could move a
branch by accident has been removed — coordinates are typed by admin only.)
"""
import logging

from django.contrib.admin.models import CHANGE, LogEntry
from django.contrib.contenttypes.models import ContentType

logger = logging.getLogger("clock.audit")


def record(user, obj, message):
    """Log a change to `obj` made by `user`, in plain words."""
    who = getattr(user, "username", "?")
    logger.info("%s #%s changed by %s: %s", type(obj).__name__, obj.pk, who, message)
    try:
        LogEntry.objects.log_action(
            user_id=user.pk,
            content_type_id=ContentType.objects.get_for_model(type(obj)).pk,
            object_id=obj.pk,
            object_repr=str(obj)[:200],
            action_flag=CHANGE,
            change_message=message,
        )
    except Exception:                       # logging must never break the request
        logger.exception("could not write admin LogEntry for %s #%s", type(obj).__name__, obj.pk)
