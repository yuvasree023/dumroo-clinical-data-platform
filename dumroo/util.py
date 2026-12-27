"""Date, age and identifier helpers shared by every stage."""

from __future__ import annotations

import hashlib
import hmac
import re
from datetime import date, datetime, timezone

# "2012-05-06" (conditions use calendar dates) and "2012-05-06T08:57:56Z"
# (medications and observations use UTC timestamps) are the only shapes the
# data uses. Both are read, one ISO date is written.
_DATE_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")
_TIMESTAMP_RE = re.compile(
    r"^(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2})(?::(\d{2})(?:\.\d+)?)?"
    r"(?:Z|[+-]\d{2}:?\d{2})?$"
)


def parse_date(raw: str) -> tuple[date | None, bool]:
    """Parse a file date or timestamp into a calendar date.

    Returns ``(value, had_time)``. ``value`` is ``None`` when the field is
    blank or is not a real date, so the caller can reject the row with a
    reason instead of silently guessing. The time of day is deliberately
    discarded: the brief asks for calendar dates as written in the files.
    """

    if raw is None:
        return None, False
    text = raw.strip()
    if not text:
        return None, False
    match = _TIMESTAMP_RE.match(text)
    had_time = match is not None
    if match is None:
        match = _DATE_RE.match(text)
    if match is None:
        return None, False
    try:
        return date(int(match.group(1)), int(match.group(2)), int(match.group(3))), had_time
    except ValueError:
        # e.g. 2024-02-31 or 2024-13-01: a shape we recognise, a date that
        # does not exist.
        return None, had_time


def age_on(birth: date, on: date) -> int:
    """Completed years between ``birth`` and ``on``, the way age is spoken."""

    return on.year - birth.year - ((on.month, on.day) < (birth.month, birth.day))


def iso(value: date) -> str:
    """One date format, everywhere: ISO 8601 calendar date."""

    return value.isoformat()


def utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def pseudonym(salt: bytes, raw_id: str) -> str:
    """Stable, non-reversible patient identifier.

    The original identifier is never written to the store: only this value is.
    A keyed hash means the mapping cannot be reversed from the published data
    without the salt, and the salt never leaves the build directory.
    """

    digest = hmac.new(salt, b"patient:" + raw_id.encode("utf-8"), hashlib.sha256)
    return "P-" + digest.hexdigest()[:10]


def shift_offset(salt: bytes, raw_id: str, max_days: int) -> int:
    """Per-patient day offset, stable for a given salt and patient.

    Used by the optional date-shift mode. Every date belonging to one patient
    moves by the same number of days in all four files, so intervals, ages and
    the research answer are unchanged while the calendar dates stop matching
    any real record.
    """

    digest = hmac.new(salt, b"shift:" + raw_id.encode("utf-8"), hashlib.sha256).digest()
    span = 2 * max_days + 1
    return int.from_bytes(digest[:4], "big") % span - max_days
