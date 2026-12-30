"""A page somebody waits for goes before the work beside it (new mail being read, Month-end worked out ahead).

Only one thread of a Python program runs at a time. One that waits its turn gets it after five thousandths of a second,
and a page gives its turn up at every row it is given by the database: beside a long PDF being read, a page of
thousands of rows took a minute. While a page is being made the turn comes round fifty times sooner, and work that goes
through one file after another waits between two of them until the page is there."""

from __future__ import annotations

import sys
import threading
from collections.abc import Callable

TURN = 0.0001  # seconds; an ordinary turn is 0.005
# A request that goes on longer than this (an answer being written, a backup sent) is no page somebody looks at a blank
# screen for: from then on it is beside the others again.
LONGEST = 15.0
# How long one step of the work beside waits at most, so it gets on also while pages are asked for all the time.
MOST_WAIT = 2.0

_lock = threading.Lock()
_none_made = threading.Event()  # set while no page is being made
_none_made.set()
_pages = 0
_ordinary = 0.005


def begin() -> Callable[[], None]:
    """A page is being made from now until what this returns is called (once or more often)."""
    global _pages, _ordinary
    with _lock:
        _pages += 1
        if _pages == 1:
            _ordinary = sys.getswitchinterval()
            sys.setswitchinterval(min(TURN, _ordinary))
            _none_made.clear()
    over = False

    def end() -> None:
        nonlocal over
        global _pages
        with _lock:
            if over:
                return
            over = True
            _pages -= 1
            if not _pages:
                sys.setswitchinterval(_ordinary)
                _none_made.set()

    return end


def give_way() -> None:
    """Called by the work beside between two of its steps, with nothing of the database or a lock in hand."""
    _none_made.wait(MOST_WAIT)
