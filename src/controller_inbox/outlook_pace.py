"""When the automatic sync looks at Outlook next, while CloseDesk is open.

A sync that worked is followed by the next after the interval chosen in Settings. One that didn't is tried again sooner,
without pestering: while Outlook is closed only Windows is asked whether it runs (``outlook_found``), and the sync
follows soon after it opens; anything else is tried after a minute, then two, four, eight, up to the interval. After the
computer wakes, Outlook gets a moment to fetch its mail first.

Waits are counted on a clock that only runs forward, so setting the computer's clock back or forward changes nothing.
On some computers that clock stands still while they sleep, and the time of day doesn't: both are looked at."""

from __future__ import annotations

import time
from collections.abc import Callable

from controller_inbox import outlook_found

SOONEST = 60.0  # seconds before a sync that didn't work is tried again, doubled each time
SETTLE = 60.0  # seconds Outlook gets after it opens, or the computer wakes, to sign in and fetch its mail
ASLEEP = 120.0  # seconds between two looks, which are half a minute apart, that say the computer slept
STUCK_LOOKS = 10  # looks (about five minutes) that find Outlook still busy with one and the same request
# What follows Outlook being open again, rather than time.
AWAY = ("closed", "gone")
EVEN_SO = 3600.0  # seconds between tries while Windows says Outlook is closed, should it be wrong


def outlook_is_open() -> bool | None:
    """Whether classic Outlook runs, asked of Windows; None where that can't be told."""
    found = outlook_found.look()
    return found.running if found.windows else None


class Pace:
    def __init__(self, clock: Callable[[], float] | None = None, wall: Callable[[], float] | None = None) -> None:
        self._clock, self._wall = clock or (lambda: time.monotonic()), wall or (lambda: time.time())
        self._looked: tuple[float, float] | None = None
        self._tried: float | None = None  # when this CloseDesk last tried; None: not yet, or not since it woke
        self._tries = 0  # in a row, without one that worked
        self._not_before: float | None = None
        self._was_open: bool | None = None
        self._request: object = None
        self._looks = 0

    def look(self) -> None:
        """Called at every look, first: notices that the computer slept since the last one."""
        now, wall = self._clock(), self._wall()
        if self._looked is not None and max(now - self._looked[0], wall - self._looked[1]) >= ASLEEP:
            self._tried, self._tries, self._not_before = None, 0, now + SETTLE
            self._looks = 0
        self._looked = (now, wall)

    def go(self, *, due: bool, trouble: str, interval: float, is_open: Callable[[], bool | None]) -> bool:
        """Whether to sync now. ``due``: the interval has passed since the last sync that worked. ``trouble``: the kind of
        the last failure (``outlook_sync.last_failure``), "" when the last sync worked. ``is_open``: whether Outlook runs."""
        failing = trouble not in ("", "offline")  # offline, what Outlook has was read: that sync worked
        if not due and not failing:
            self._tries = 0
            return False
        now = self._clock()
        if failing and trouble in AWAY:
            opened = is_open()
            just_opened, self._was_open = bool(opened) and self._was_open is False, opened
            if opened is False and self._tried is not None and now - self._tried < EVEN_SO:
                return False
            if just_opened:
                self._tries, self._tried, self._not_before = 0, None, now + SETTLE
        else:
            self._was_open = None
        if self._not_before is not None and now < self._not_before:
            return False
        return self._tried is None or now - self._tried >= min(interval, SOONEST * 2 ** min(max(self._tries - 1, 0), 10))

    def tried(self) -> None:
        self._tried, self._not_before = self._clock(), None
        self._tries += 1

    def stuck(self, request: object) -> bool:
        """Whether Outlook has been busy with one request for minutes, said once for each. ``request``: what it is being
        asked just now (any object that is another one for each request), None for nothing. Counted in looks, so the
        hours a computer slept in the middle of one don't count."""
        if request is None or request is not self._request:
            self._request, self._looks = request, 0
            return False
        self._looks += 1
        return self._looks == STUCK_LOOKS
