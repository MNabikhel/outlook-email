"""The tests' own clock for long mail (helpers.in_time): it forgives a slow computer, and nothing else."""

from __future__ import annotations

import time
from types import SimpleNamespace

import pytest

from helpers import in_time, may_be_slow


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


@pytest.mark.parametrize("step", [1e-7, 1 / 64], ids=["fine steps", "steps as on Windows"])
def test_only_what_runs_away_is_read_in_full(monkeypatch, step):
    """Windows counts a program's working time in steps of 16 thousandths of a second, longer than a short reading. Each
    reading here takes exactly as long as it says."""
    now = [0.0]
    monkeypatch.setattr(time, "process_time", lambda: now[0] // step * step)
    monkeypatch.setattr(time, "perf_counter", lambda: now[0])
    monkeypatch.setattr(time, "get_clock_info", lambda name: SimpleNamespace(resolution=step))

    def evenly(words):
        now[0] += len(words) * 1e-6

    def runs_away(words):
        now[0] += len(words) * 1e-6 + (len(words) / 200_000) ** 2 * 5

    for size in (120_000, 200_000, 400_000):
        assert not may_be_slow("evenly", evenly, "x", size)
        assert may_be_slow("runs away", runs_away, "x", size)
