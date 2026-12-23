"""Long runs of one thing in mail (digits, spaces, empty lines, a word with no breaks): reading them stays quick.

Each of these once tried every place inside the run, so ten times the run took a hundred times as long: minutes at the
size used here, and milliseconds now. The limit is far from both, so a slow computer doesn't fail it."""

from __future__ import annotations

import time

import pytest

from controller_inbox import bills, body_pictures, calendar_events, extract, fixes, folder_mail, follow_ups, for_whom, fraud, learn, mail_words
from controller_inbox import invoices, money, money_look, part_payments, pay_word, plain_bills, reading, sheet_preview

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
    "a cell of spaces": (sheet_preview._looks_numeric, " "),
    "a cell of figures": (sheet_preview._looks_numeric, "1"),
    "an amount of spaces": (money.parse_amount, " "),
    "a sender's name with no address": (fraud.EMBEDDED_ADDRESS_RE.search, "1."),
    "a signature line of dashes": (body_pictures._CONTACT.search, "-"),
    "a word with no figure": (lambda text: pay_word._WITH_FIGURE.sub(" ", text), "a."),
    "a reference with no figure": (lambda text: bills._NUMBERED_WORD.findall(text), "-"),
    "spaces after a weekday": (extract._HOUR_AFTER.match, " "),
    "spaces after an invoice number": (invoices._DATE_BESIDE.match, " "),
    "spaces with no 'not Monday'": (follow_ups._OLD_DAY.search, " "),
    "a question of spaces": (plain_bills._FOR_IT_BY.search, " "),
    "empty lines with nothing to pay": (plain_bills._PAY_ME.search, "\n"),
    "empty lines with nothing told": (mail_words._TELLS.search, "\n"),
    "a sender's name of quote marks": (lambda text: reading._COMPANY_END.sub("", text.strip()), "> "),
    "figures and commas with no sum": (money_look._sum_named, "1,"),
    "figures and commas with nothing asked": (money_look._ASKS.search, "1,"),
    "spaces in a bill payable in parts": (part_payments._part_due_now, " "),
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
    assert money.parse_amount("  (1,200.50)  ") == -1200.50
    assert [sheet_preview._looks_numeric(cell) for cell in (" $1,200.50 ", "12%", ".5", "12.", "   ")] == [True, True, True, False, False]


def test_what_money_and_dates_are_found_is_what_it_was():
    assert money_look._sum_named("call it one eighty five, or 1,200 quid") == "sums of money"
    assert [money_look._sum_named(said) for said in ("1,200 quid", "1,1,1,12.50 then", "1,1,1,1")] == ["1,200 quid", "", ""]  # "1,1,1,12.50" is no figure written in thousands
    assert all(money_look._ASKS.search(said) for said in ("480 to pay", "a1,5 to pay", "x .5 to pay"))
    assert not money_look._ASKS.search("a5 to pay")
    assert follow_ups._OLD_DAY.sub("", "Friday ,  not Monday") == "Friday "
    assert reading._COMPANY_END.sub("", "Peak Signs, Inc.") == "Peak Signs"
    assert plain_bills._PAY_ME.search("Hello\n\n  owed: 40\n") and plain_bills._PAY_ME.search("\n\n30 days\n")
    assert mail_words._TELLS.search("Hi\n\n> go ahead with it")
    assert part_payments._clauses("Deposit $5 now ,  and balance later\n and the rest $2") == ["Deposit $5 now ", "balance later", "", "the rest $2"]
