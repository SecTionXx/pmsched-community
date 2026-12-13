"""Day-level working calendars: 7-day week mask + holidays + exception workdays.

All scheduling in pmsched works in whole working days. An activity's finish date is
the LAST working day of the activity (inclusive): a 3-day activity starting Monday
occupies Mon, Tue, Wed and finishes Wednesday (same convention as Primavera P6).
"""
from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Iterable

DEFAULT_WEEK_MASK = "1111100"  # Mon Tue Wed Thu Fri Sat Sun

_DAY_NAMES = {
    "mon": 0, "tue": 1, "wed": 2, "thu": 3, "fri": 4, "sat": 5, "sun": 6,
}
_PRESETS = {
    "5d": DEFAULT_WEEK_MASK, "5day": DEFAULT_WEEK_MASK, "5-day": DEFAULT_WEEK_MASK,
    "6d": "1111110", "6day": "1111110", "6-day": "1111110",
    "7d": "1111111", "7day": "1111111", "7-day": "1111111",
}


def to_date(v) -> date:
    """Parse YYYY-MM-DD (a trailing time part is ignored)."""
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    s = str(v).strip()
    if len(s) > 10:
        s = s[:10]
    try:
        return date.fromisoformat(s)
    except ValueError as e:
        raise ValueError(f"invalid date {v!r} (expected YYYY-MM-DD)") from e


def opt_date(v):
    """Like to_date but returns None for empty values."""
    if v is None:
        return None
    if isinstance(v, str) and v.strip().lower() in ("", "none", "null"):
        return None
    return to_date(v)


def iso(v):
    """ISO string for a date, None for anything falsy."""
    if isinstance(v, datetime):
        return v.date().isoformat()
    if isinstance(v, date):
        return v.isoformat()
    return None


def parse_week_mask(v) -> str:
    """Accept '1111100', '5d'/'6d'/'7d', 'mon-fri', 'mon-sat', 'mon,tue,wed' or a list of ints (0=Mon).

    Returns a 7-character string of 0/1, Monday first.
    """
    if isinstance(v, (list, tuple, set)):
        mask = ["0"] * 7
        for x in v:
            i = int(x)
            if not 0 <= i <= 6:
                raise ValueError(f"week day index must be 0-6 (Mon=0), got {x!r}")
            mask[i] = "1"
        if "1" not in mask:
            raise ValueError("week mask has no working days")
        return "".join(mask)
    s = str(v).strip().lower().replace(" ", "")
    if s in _PRESETS:
        return _PRESETS[s]
    if len(s) == 7 and set(s) <= {"0", "1"}:
        if "1" not in s:
            raise ValueError("week mask has no working days")
        return s
    mask = ["0"] * 7
    for token in s.split(","):
        token = token.strip()
        if not token:
            continue
        if "-" in token:
            a, b = token.split("-", 1)
            i, j = _DAY_NAMES.get(a[:3]), _DAY_NAMES.get(b[:3])
            if i is None or j is None:
                raise ValueError(f"unknown day name in {token!r}")
            k = i
            while True:
                mask[k] = "1"
                if k == j:
                    break
                k = (k + 1) % 7
        else:
            i = _DAY_NAMES.get(token[:3])
            if i is None:
                raise ValueError(f"unknown day name {token!r}")
            mask[i] = "1"
    if "1" not in mask:
        raise ValueError("week mask has no working days")
    return "".join(mask)


def week_mask_label(mask: str) -> str:
    """Human label such as 'Mon-Fri' or 'Mon-Sat'."""
    days = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
    on = [i for i, c in enumerate(mask) if c == "1"]
    if not on:
        return "no working days"
    if on == [0, 1, 2, 3, 4]:
        return "Mon-Fri"
    if on == [0, 1, 2, 3, 4, 5]:
        return "Mon-Sat"
    if len(on) == 7:
        return "Mon-Sun"
    return ",".join(days[i] for i in on)


class WorkCalendar:
    """A day-level calendar. Pure logic, no persistence."""

    __slots__ = ("name", "week_mask", "holidays", "exceptions")

    def __init__(self, name: str = "Standard", week_mask=DEFAULT_WEEK_MASK,
                 holidays: Iterable = (), exception_workdays: Iterable = ()):
        self.name = str(name or "Standard")
        self.week_mask = parse_week_mask(week_mask)
        self.holidays = frozenset(to_date(h) for h in (holidays or ()))
        self.exceptions = frozenset(to_date(e) for e in (exception_workdays or ()))

    # -- basic queries -----------------------------------------------------
    def is_workday(self, d) -> bool:
        d = to_date(d)
        if d in self.exceptions:
            return True
        if d in self.holidays:
            return False
        return self.week_mask[d.weekday()] == "1"

    def roll_forward(self, d) -> date:
        """First working day on or after d."""
        d = to_date(d)
        for _ in range(1100):
            if self.is_workday(d):
                return d
            d += timedelta(days=1)
        raise ValueError(f"calendar {self.name!r} has no working days")

    def roll_back(self, d) -> date:
        """Last working day on or before d."""
        d = to_date(d)
        for _ in range(1100):
            if self.is_workday(d):
                return d
            d -= timedelta(days=1)
        raise ValueError(f"calendar {self.name!r} has no working days")

    def next_workday(self, d) -> date:
        """First working day strictly after d."""
        return self.roll_forward(to_date(d) + timedelta(days=1))

    def prev_workday(self, d) -> date:
        """Last working day strictly before d."""
        return self.roll_back(to_date(d) - timedelta(days=1))

    def add_workdays(self, d, n) -> date:
        """Move n working days from d (n may be negative or zero; float is rounded).

        d is rolled forward (n >= 0) or back (n < 0) to a working day first.
        """
        n = int(round(float(n)))
        d0 = to_date(d)
        cur = self.roll_forward(d0) if n >= 0 else self.roll_back(d0)
        step = 1 if n > 0 else -1
        for _ in range(abs(n)):
            cur += timedelta(days=step)
            cur = self.roll_forward(cur) if step > 0 else self.roll_back(cur)
        return cur

    def workdays_between(self, a, b) -> int:
        """Signed number of working days in [a, b] inclusive (negative when b < a)."""
        a, b = to_date(a), to_date(b)
        if a > b:
            return -self.workdays_between(b, a)
        n = 0
        d = a
        while d <= b:
            if self.is_workday(d):
                n += 1
            d += timedelta(days=1)
        return n

    def workdays(self, a, b):
        """Yield working dates in [a, b]."""
        d, b = to_date(a), to_date(b)
        while d <= b:
            if self.is_workday(d):
                yield d
            d += timedelta(days=1)

    # -- helpers -----------------------------------------------------------
    def describe(self) -> str:
        bits = [week_mask_label(self.week_mask)]
        if self.holidays:
            bits.append(f"{len(self.holidays)} holidays")
        if self.exceptions:
            bits.append(f"{len(self.exceptions)} extra workdays")
        return f"{self.name} ({', '.join(bits)})"

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "week_mask": self.week_mask,
            "holidays": sorted(x.isoformat() for x in self.holidays),
            "exception_workdays": sorted(x.isoformat() for x in self.exceptions),
        }

    @classmethod
    def from_dict(cls, d: dict) -> "WorkCalendar":
        return cls(d.get("name") or "Standard", d.get("week_mask") or DEFAULT_WEEK_MASK,
                   d.get("holidays") or (), d.get("exception_workdays") or ())

    def __repr__(self) -> str:
        return f"WorkCalendar({self.describe()})"
