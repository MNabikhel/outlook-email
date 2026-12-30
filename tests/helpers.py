"""Small helpers shared by the test modules (fixtures live in conftest.py)."""

from __future__ import annotations

import cProfile
import functools
import json
import sys
import time

# The header CloseDesk's own pages send with every request; the JSON API refuses requests without it.
PAGE = {"X-CloseDesk": "1"}


def ndjson_events(response) -> list[dict]:
    """The events of a streamed answer (one JSON object per line), in order."""
    return [json.loads(line) for line in response.text.splitlines() if line.strip()]


def unwatched(conn) -> None:
    """The database as a version before Bills to pay was kept left it: no triggers that name its columns."""
    for (name,) in conn.execute("SELECT name FROM sqlite_master WHERE type = 'trigger'").fetchall():
        conn.execute(f"DROP TRIGGER {name}")


def in_time(work, size: int, limit: float) -> None:
    """``work(size)`` takes under ``limit`` seconds of the computer's own working time. A slow computer may need more (one of
    GitHub's is four times slower than a good laptop), but not for the reason these tests look for: there, a quarter of
    the work takes about a quarter as long. Where the time runs away with the length, it takes a sixteenth. And where it
    takes nearly as long, CloseDesk reads only the first part of either, which says nothing about it: the limit stands.

    ``work`` builds what it reads from the size it is given, so each reading is of another text: CloseDesk keeps the last
    few it read, and the same one again would look quick."""

    def took(size: int) -> float:
        began = time.process_time()
        work(size)
        return time.process_time() - began

    spent = took(size)
    if spent < limit:
        return
    assert spent < 3 * limit, f"{spent:.1f}s where {limit}s is plenty: no computer is that slow"
    again = took(size - max(1, size // 50))
    quarter = max(took(size // 4), took(size // 4 - max(1, size // 200)))
    assert 2 * quarter < min(spent, again) < 6 * quarter, f"{spent:.1f}s, and again {again:.1f}s, and {quarter:.1f}s for a quarter of it"


# What a very long text would take, from two short ones: a twelfth of its length, and a quarter of that.
LONG = 12


@functools.cache
def _windows_clock():
    """This thread's own working time, from the processor's steps that Windows counts for it."""
    import ctypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.GetCurrentThread.restype = ctypes.c_void_p
    kernel.QueryThreadCycleTime.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_ulonglong)]
    thread, count = kernel.GetCurrentThread(), ctypes.c_ulonglong()

    def steps() -> int:
        if not kernel.QueryThreadCycleTime(thread, count):
            raise ctypes.WinError(ctypes.get_last_error())
        return count.value

    a_second = 0.0  # as many as there are in one: the most seen, as another program may get part of any moment
    for _ in range(10):
        began, before = time.perf_counter(), steps()
        while time.perf_counter() - began < 0.005:
            pass
        a_second = max(a_second, (steps() - before) / (time.perf_counter() - began))
    return lambda: steps() / a_second


def fine_clock():
    """The clock for places that take thousandths of a second: this program's own working time, not what other programs
    got. Python's moves 64 times a second on Windows (and says it is finer), so a short reading took nothing or a whole
    step there: nearly every wording looked as if it ran away, and was read in full for minutes."""
    return _windows_clock() if sys.platform == "win32" else time.process_time


def time_by_place(read, words: str) -> dict:
    """The seconds spent in each function, and in each one that a function calls (a pattern's search, say)."""
    profile = cProfile.Profile(fine_clock())
    profile.runcall(read, words)
    spent: dict = {}
    for entry in profile.getstats():
        spent[entry.code] = spent.get(entry.code, 0) + entry.inlinetime
        for called in entry.calls or ():
            if isinstance(called.code, str):  # not written in Python: the patterns are
                spent[entry.code, called.code] = spent.get((entry.code, called.code), 0) + called.inlinetime
    return spent


def more_than_its_share(short: dict, long: dict) -> float:
    """The seconds one place would add at the full length, going by the two short lengths, or 0 where all is well. Four
    times the words take each place four times as long; what is above that grows with the square."""
    more = {place: (spent - 4 * short.get(place, 0)) * LONG**2 * 4 / 3 for place, spent in long.items() if spent > 4.4 * short.get(place, 0)}
    return max((seconds for seconds in more.values() if seconds > 0.5), default=0)


def slow_all_the_same(long: dict, limit: float) -> bool:
    """Whether the full length would take over ``limit`` seconds though the time grows evenly."""
    return LONG * sum(spent for place, spent in long.items() if not isinstance(place, tuple)) > limit


def least(*readings: dict) -> dict:
    """Each place at its quickest: what else the computer did in the meantime only ever adds."""
    return {place: min(reading.get(place, 0) for reading in readings) for place in readings[0]}


def may_be_slow(name: str, read, words: str, times: int, limit: float = 4) -> bool:
    """Whether ``words``, ``times`` over, has to be read in full to know that it is read quickly: some place in the program
    takes more than its share of the longer text, or all of it over ``limit`` seconds. What would take over a minute
    more fails here, and isn't waited for."""
    quarter = times // LONG // 4
    short = least(*(time_by_place(read, words * quarter) for _ in range(3)))
    long = time_by_place(read, words * quarter * 4)
    if more_than_its_share(short, long):  # or the computer did something else just then
        long = least(long, *(time_by_place(read, words * quarter * 4) for _ in range(2)))
    more = more_than_its_share(short, long)
    assert more < 60, f"{name}: in full it would take {more:.0f}s or more"
    return bool(more) or slow_all_the_same(long, limit)
