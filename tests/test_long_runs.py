"""Long runs of one thing in mail (digits, spaces, empty lines, a word with no breaks): reading them stays quick.

Each of these once tried every place inside the run, so ten times the run took a hundred times as long: minutes at the
size used here, and milliseconds now. The limit is far from both, so a slow computer doesn't fail it."""

from __future__ import annotations

import time

import pytest

from controller_inbox import calendar_events, extract, fixes, folder_mail, for_whom, learn, mail_words

SIZE = 200_000


def run(piece: str) -> str:
    return (piece * (SIZE // len(piece) + 1))[:SIZE]


CASES = {
    "a figure before 'each accident'": (lambda text: list(extract._COVER_AFTER_RE.finditer(text)), "1"),
    "a sentence of spaces": (mail_words.asks_apart, " "),
    "a sentence of empty lines": (mail_words.asks_apart, "\n"),
    "empty lines before 'Owner:'": (lambda text: for_whom.is_anothers(text, ["me@example.com"]), "\n"),
    "a heading with no spaces": (fixes._words, "a."),
    "a subject with no spaces": (learn._like, "a@"),
    "a From line with no address": (folder_mail._reply_address, "-"),
    "a name with no spaces": (calendar_events._name_words, "1."),
}


@pytest.mark.parametrize("case", CASES)
def test_a_long_run_is_read_quickly(case):
    read, piece = CASES[case]
    text = run(piece)
    started = time.process_time()
    read(text)
    assert time.process_time() - started < 3


def test_what_is_found_beside_a_long_run_is_what_it_was():
    figures = [m["figure"] for m in extract._COVER_AFTER_RE.finditer("1234567 each accident; 12345,000.00 per occurrence")]
    assert figures == ["345,000.00"]
    assert mail_words.asks_apart("Please void the check   and send me the August WIP") == [
        "Please void the check", "send me the August WIP"]
    assert [m["who"] for m in for_whom._OWNER.finditer("\n\n  ---\n\n Owner: Lena Ray\n")] == ["Lena Ray"]
    assert folder_mail._reply_address("a@evil.example, b@taz.example") == "a@evil.example"
