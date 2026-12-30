"""Is there anything to pay on an invoice? One place that answers it, from the words of the invoice or of the email that
is one. How much is read when the mail comes in (extract.py and invoices.py); here it is said whether that is owed.

A bill that disappears is worse than one listed with a note, so only a clear sign takes it off."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date

# invoices.py and extract.py are read where they are used: what reads emails (plain_bills.py, asked_sums.py) asks here
# too, and those two read it.
from controller_inbox import mail_words, money, who_owes
from controller_inbox.patterns import when_used

# The quick look for "amount due 0.00", before the rest is read (who_owes.says_nothing_due).
NOTHING_DUE = when_used(r"\b(?:amount|balance|total)\s+(?:now\s+)?due\s*+[:|\-]?\s*+(?:US\$|CA\$|[$€£]|USD|CAD|EUR|GBP)?\s*+0[.,]00\b(?!\d)", re.I)

# An order confirmation or the like: it asks for no money itself, and the invoice comes later.
NOT_TO_BE_PAID = when_used(r"\bdo\s+not\s+pay\s+from\s+this\s+(?:document|confirmation|acknowledge?ment|order\b|quot(?:e|ation)|notice)", re.I)


def nothing_due(text: str) -> bool:
    """Whether an invoice says nothing is due. Few have a figure of just 0.00 ("1,500.00" isn't one), and searching pages
    of terms for the words in front of it took most of the page's time."""
    for zero in ("0.00", "0,00"):
        at = text.find(zero)
        while at >= 0:
            if not (at and text[at - 1] in "0123456789.,"):
                return bool(NOTHING_DUE.search(text)) and who_owes.says_nothing_due(text)
            at = text.find(zero, at + 1)
    return False


@dataclass(frozen=True)
class Answer:
    settled: bool  # nothing is left to pay
    credit: bool  # it is money taken off, not money to pay
    maybe: str = ""  # why it may be paid already: it is listed with this, and not added up


def is_credit(text: str, amount: float | None, *, in_words: bool = False) -> bool:
    """Whether the sum is money taken off, not money to pay: what the bill's task says too."""
    from controller_inbox import invoices
    from controller_inbox.extract import calls_itself_credit, ends_in_credit, on_show

    # A file that ends in a credit has no sum read from it; an email's own words may still give the one above.
    ends = (in_words or calls_itself_credit(text)) and ends_in_credit(text)
    return ends or invoices.reads_as_credit_total(on_show(text), amount)


def says_it_is_paid(name: str, text: str) -> bool:
    """Whether a file that has an invoice's words is a receipt: it is paid already, or comes to nothing."""
    return mail_words.paid_already(f"{name}\n{text[:200]}", text) or who_owes.ends_at_zero(text)


# What an email, or a paper with no sum read from it yet, says of itself (plain_bills.py, asked_sums.py).


def said_to_be_paid(subject: str, own: str) -> bool:
    """Whether the sender writes that it is paid, cleared or taken back, and no longer asks for money."""
    return who_owes.settled(subject, own)


def nothing_owed_by(head: str, said: str, figures: str) -> bool:
    """Whether the words say it pays itself or is paid already, or the sum due in ``figures`` comes to nothing."""
    return bool(mail_words.pays_itself(said) or mail_words.paid_already(head, said) or who_owes.ends_at_zero(figures))


def nothing_owed_on_paper(name: str, text: str, subject: str, own: str) -> bool:
    """The same of a file and the email that brings it: either may say it."""
    return bool(mail_words.pays_itself(f"{own}\n{text}") or mail_words.paid_already(name, text) or mail_words.paid_already(subject, own) or who_owes.ends_at_zero(text) or NOT_TO_BE_PAID.search(text))


def answer(text: str, amount: float | None, today: date, *, pay_app: bool = False, in_words: bool = False) -> Answer:
    """Whether there is anything to pay on the invoice whose words are ``text`` and whose sum was read as ``amount``.
    ``in_words``: the invoice is the email's own words, with no file."""
    if pay_app:  # its own arithmetic (payapp.py) says what is asked
        return Answer(amount is not None and amount <= 0, False)
    from controller_inbox import invoices
    from controller_inbox.extract import on_show, paid_off

    in_cents = money.to_the_cent(text)
    if in_cents != text:
        text, amount = in_cents, None if amount is None else int(amount * 100 + 1e-6) / 100
    shown = on_show(text)
    overpaid = invoices.overpaid(shown)
    zero = nothing_due(text)
    credit = not (overpaid or zero) and is_credit(text, amount, in_words=in_words)
    settled = zero or bool(NOT_TO_BE_PAID.search(text)) or mail_words.stamped_paid(text) or paid_off(text, today) or overpaid or (not credit and invoices.nothing_left(shown))
    maybe = "" if settled or credit else mail_words.may_be_paid(text)
    return Answer(settled, credit, f'It may be paid already: "{maybe}" is printed under the total. Check before paying. Not added up' if maybe else "")
