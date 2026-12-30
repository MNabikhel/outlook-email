"""The model's download when the disk has no room for the rest of it: that is said, with how much room it takes, and not
that the internet is away. On the stand-in LM Studio; how a real one reports a full disk isn't known."""

from __future__ import annotations

import pytest

from stand_in_lm_studio import finish
from test_model_ready import _until, empty, here, keeper, pc  # noqa: F401  (fixtures)


def _breaks_off(keeper, pc, free, status="failed"):  # noqa: F811
    """Something else fills the disk after 30%, and from then on LM Studio's download fails, or stays where it is."""
    full = []

    def wait():
        if full or (keeper.view()["percent"] or 0) >= 30:
            full.append(True)
            pc.free, pc.a_look = free, 0
            for job in pc.jobs.values():
                job["status"] = status

    pc.at_wait = wait


def _says_the_disk(said, free):
    assert "internet" not in said and "1.2 of 4.0 GB" in said and "takes about 3.3 GB more" in said and f"{free / 1e9:.1f} GB is free" in said and "Make room" in said, said


@pytest.mark.parametrize("free", [2.7e9, 1.5e9, 1.0e9, 0.4e9])
def test_no_room_for_the_rest_is_said_at_once(keeper, pc, empty, free):  # noqa: F811
    _breaks_off(keeper, pc, int(free))
    began = pc.now
    keeper.do("download")
    ended = finish(keeper)
    _says_the_disk(ended["said"], free)
    assert ended["state"] == "failed" and ended["action"]["id"] == "again" and pc.now - began < 300 and len(pc.asked_for) == 1


def test_try_again_with_no_room_yet_says_so_and_with_room_goes_on(keeper, pc, empty):  # noqa: F811
    _breaks_off(keeper, pc, int(1e9))
    keeper.do("download")
    finish(keeper)
    keeper.do("again")
    _says_the_disk(finish(keeper)["said"], 1e9)
    assert len(pc.asked_for) == 1, "LM Studio isn't asked for what has no room"
    pc.at_wait, pc.free, pc.a_look = lambda: None, int(50e9), 1e9
    keeper.do("again")
    assert finish(keeper)["state"] == "ready" and len(pc.asked_for) == 2


def test_a_download_that_stands_still_for_want_of_room_says_so(keeper, pc, empty):  # noqa: F811
    """LM Studio may not say that it failed: it only gets no further."""
    _breaks_off(keeper, pc, int(1e9), status="downloading")
    keeper.do("download")
    _says_the_disk(finish(keeper)["said"], 1e9)


@pytest.mark.parametrize("free", [int(50e9), None])
def test_with_room_or_a_disk_that_cant_be_asked_it_is_the_internet(keeper, pc, empty, free):  # noqa: F811
    _breaks_off(keeper, pc, free)
    keeper.do("download")
    said = finish(keeper)["said"]
    assert "Check the internet connection" in said and "disk" not in said, said


def test_a_failed_download_that_no_longer_says_how_far_it_was_keeps_the_last_figure(keeper, pc, empty):  # noqa: F811
    """What it had isn't said to be 0.0 GB, nor the room it takes worked out from that."""
    _breaks_off(keeper, pc, int(1e9))
    breaks = pc.at_wait

    def wait():
        breaks()
        if pc.a_look == 0:
            for job in pc.jobs.values():
                job.pop("downloaded_bytes", None)

    pc.at_wait = wait
    keeper.do("download")
    _says_the_disk(finish(keeper)["said"], 1e9)


@pytest.mark.parametrize("again", ["again", "started anew"])
def test_one_that_no_longer_says_how_far_it_was_goes_on_with_room_for_the_rest(keeper, pc, empty, again):  # noqa: F811
    """1.2 of 4.0 GB were there and 3.5 GB are free: taken as nothing there, it was refused however often it was tried."""
    _breaks_off(keeper, pc, int(1e9))
    keeper.do("download")
    finish(keeper)
    pc.at_wait, pc.free, pc.a_look = lambda: None, int(3.5e9), 1e9
    kept = {}
    for name, job in pc.jobs.items():
        kept[name] = job.pop("downloaded_bytes")
    asked = pc.download

    def goes_on(model):
        for name, job in pc.jobs.items():
            job.setdefault("downloaded_bytes", kept[name])
        return asked(model)

    pc.download = goes_on
    if again == "started anew":
        keeper = type(keeper)(keeper.settings, keeper.store, sleep=pc.wait, clock=pc.clock)
    keeper.do("again")
    assert finish(keeper)["state"] == "ready" and len(pc.asked_for) == 2


def test_one_that_no_longer_says_it_still_has_the_last_figure_when_there_is_no_room(keeper, pc, empty):  # noqa: F811
    _breaks_off(keeper, pc, int(1e9))
    keeper.do("download")
    finish(keeper)
    for job in pc.jobs.values():
        del job["downloaded_bytes"]
    keeper.do("again")
    _says_the_disk(finish(keeper)["said"], 1e9)
