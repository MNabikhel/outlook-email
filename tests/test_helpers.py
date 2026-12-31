"""The tests' own clock for long mail (helpers.in_time): it forgives a slow computer, and nothing else."""

from __future__ import annotations

import time
import types

import pytest

import helpers
from helpers import fine_clock, in_time, may_be_slow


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


@pytest.mark.parametrize("held_up", [50_000, 49_000])
def test_one_short_reading_held_up_is_no_fault(computer, held_up):
    # GitHub's computer: 1.7 s, again 1.8 s, and 0.9 s for one of the two quarters, which takes 0.6.
    work, asked = computer(lambda size: 0.3 + size / 200_000 * 2 + (0.4 if size == held_up else 0))
    in_time(work, 200_000, 2)
    assert held_up in asked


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


@pytest.mark.parametrize("system", ["win32", "darwin", "linux"])
def test_the_clock_for_short_readings_is_one_of_pythons_own(monkeypatch, system):
    # One written in Python gives other threads their turn in the middle of the profiler's work, and Python crashed.
    monkeypatch.setattr(helpers.sys, "platform", system)
    assert isinstance(fine_clock(), types.BuiltinFunctionType)


def test_the_clock_for_short_readings_moves_in_steps_far_shorter_than_one():
    # Windows' usual one stands still for 16 thousandths of a second, and says it doesn't.
    clock, steps = fine_clock(), []
    for _ in range(5):
        began = clock()
        while (now := clock()) == began:
            pass
        steps.append(now - began)
    assert 0 < min(steps) < 0.001


@pytest.mark.parametrize("size", [120_000, 200_000, 400_000])
def test_only_what_runs_away_is_read_in_full(monkeypatch, size):
    now = [0.0]  # each reading takes exactly as long as it says
    monkeypatch.setattr(helpers, "fine_clock", lambda: lambda: now[0])

    def evenly(words):
        now[0] += len(words) * 1e-6

    def runs_away(words):
        now[0] += len(words) * 1e-6 + (len(words) / 200_000) ** 2 * 5

    assert not may_be_slow("evenly", evenly, "x", size)
    assert may_be_slow("runs away", runs_away, "x", size)


def test_what_grows_with_the_cube_is_read_in_full_too(monkeypatch):
    """Five seconds of it are three thousandths at a twelfth of the length: a higher bar there would let it pass."""
    now = [0.0]
    monkeypatch.setattr(helpers, "fine_clock", lambda: lambda: now[0])

    def runs_away(words):
        now[0] += len(words) * 1e-6 + 5 * (len(words) / 200_000) ** 3

    assert may_be_slow("runs away", runs_away, "x", 200_000)


def test_a_busy_computer_that_adds_a_little_to_many_places_fails_nothing(monkeypatch):
    """Time that others took lands in several places at once. One place that would take over a minute fails the wording at
    once, but ten that got five hundredths each say nothing about it: it is read in full."""
    quiet = {f"place {n}": 0.001 for n in range(10)}
    busy = {place: 0.05 for place in quiet}
    readings = iter([quiet] * 3 + [busy] * 3)
    monkeypatch.setattr(helpers, "time_by_place", lambda read, words: next(readings))
    assert may_be_slow("a busy computer", None, "x", 200_000)


def test_one_place_held_up_in_all_three_long_readings_is_no_fault_but_one_that_is_always_slow_is(monkeypatch):
    quiet, long, busy = {"a place": 0.03}, {"a place": 0.12}, {"a place": 0.71}
    readings = iter([quiet] * 3 + [busy] * 3 + [quiet] * 3 + [long])
    monkeypatch.setattr(helpers, "time_by_place", lambda read, words: next(readings))
    assert not may_be_slow("held up once", None, "x", 200_000)

    readings = iter(([quiet] * 3 + [busy] * 3) * 2)
    with pytest.raises(AssertionError, match="in full it would take"):
        may_be_slow("always slow", None, "x", 200_000)
