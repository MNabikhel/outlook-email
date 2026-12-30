"""The tests' own clock for long mail (helpers.in_time): it forgives a slow computer, and nothing else."""

from __future__ import annotations

import time
from types import SimpleNamespace

import pytest

from helpers import LONG, fine_clock, in_time, may_be_slow


@pytest.fixture
def computer(monkeypatch):
    """A computer whose working time is only what a piece of work says it took. The sizes it was asked for are kept."""
    clock = [0.0]
    monkeypatch.setattr(time, "process_time", lambda: clock[0])

    def doing(seconds, *, remembers=False):
        asked = []

        def work(size):
            clock[0] += 0 if remembers and size in asked else seconds(size)
            asked.append(size)

        return work, asked

    return doing


def test_work_inside_its_limit_is_done_once(computer):
    work, asked = computer(lambda size: 1.9)
    in_time(work, 200_000, 2)
    assert asked == [200_000]


def test_a_slow_computer_is_no_fault(computer):
    work, _ = computer(lambda size: size / 200_000 * 5)
    in_time(work, 200_000, 2)


@pytest.mark.parametrize("remembers", [False, True])
@pytest.mark.parametrize("seconds", [
    lambda size: (size / 200_000) ** 2 * 2.1,  # runs away with the length, and is only just over the limit
    lambda size: size / 200_000 * 1 + (size / 200_000) ** 2 * 1.5,  # beside other work that doesn't
    lambda size: (min(size, 20_000) / 20_000) ** 2 * 2.5,  # runs away inside the part that is read of any length
    lambda size: size / 200_000 * 7,  # grows evenly, and is hopeless all the same
])
def test_what_runs_away_with_the_length_or_is_far_too_slow_fails(computer, seconds, remembers):
    work, _ = computer(seconds, remembers=remembers)
    with pytest.raises(AssertionError):
        in_time(work, 200_000, 2)


@pytest.fixture(params=["fine steps", "steps as on Windows"])
def steps(request, monkeypatch):
    """The clock of this program's working time as it is, and as Windows has it: it moves 64 times a second."""
    if request.param == "steps as on Windows":
        exact = time.process_time
        monkeypatch.setattr(time, "process_time", lambda: exact() // (1 / 64) / 64)
        monkeypatch.setattr(time, "get_clock_info", lambda name: SimpleNamespace(resolution=1 / 64))
        assert fine_clock() is time.perf_counter


def _evenly(words):
    for _ in range(len(words) // 10):
        sum(range(20))


def _runs_away(words):
    for _ in range((len(words) // 25) ** 2):
        sum(range(20))


def test_only_what_runs_away_is_read_in_full(steps):
    # Read in full, the one takes under a tenth of a second, and the other seconds.
    assert not may_be_slow("evenly", _evenly, "word ", LONG * 4 * 400)
    assert may_be_slow("runs away", _runs_away, "word ", LONG * 4 * 400)
