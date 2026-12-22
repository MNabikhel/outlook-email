"""A second opinion on mail the rules would file away: does it read like mail that needed someone?

The rules (``classify.py``, ``mail_words.py``) know phrases, and people word things in ways no phrase covers. This adds up
small weights, one for each word and pair of words of the subject, of the new part of the body and of its files, and a few
for what the app knows of it already (who sent it, whether it names a day or an amount). They were learned from made-up
mail by ``scripts/train_worth_a_look.py`` and ship as ``worth_a_look.json``: nothing is learned from the user's mail, and
nothing is looked up anywhere.

It only ever brings mail up, and only mail the rules would file as needing nothing (``pipeline._classify``). Held mail
isn't scored, and what the user taught comes first.
"""

from __future__ import annotations

import json
import math
import re
from collections.abc import Iterable
from functools import lru_cache
from pathlib import Path

from controller_inbox import mail_words, sent_to_many
from controller_inbox.mail_asks import names_of
from controller_inbox.models import DocumentType, ExtractedFields
from controller_inbox.patterns import when_used

FLAG = "worth_a_look"
REASON = "It reads like mail that needs you, though it asks nothing plainly"
WEIGHTS = Path(__file__).with_name("worth_a_look.json")
# Enough to tell what an email is about; a long one costs no more time than this.
BODY_CHARS, FILE_CHARS = 4000, 1500

# "I can approve it myself", "leave it with me", "here is what we covered on the call".
_THEIRS_TO_DO = when_used(
    r"\b(?:i|we)(?:'ll|\s+will|\s+can)\b(?:(?!\b(?:but|if|unless|until|once|you)\b)(?:[^.?!\n]|\.(?=\d))){0,120}\b(?:myself|ourselves)\b|\bleave\s+(?:it|this|that)\s+(?:with|to)\s+(?:me|us)\b|"
    r"\bhere(?:'s|\s+is)\s+what\s+we\s+(?:covered|discussed|went\s+over|talked\s+about)\b", re.IGNORECASE)
# What a copier writes over every scan it sends, whatever the scan says.
_COPIERS_NOTE = when_used(
    r"\byou\s+have\s+received\s+a\s+scan(?:ned\s+(?:document|file|image))?\s+from\b|\bscanned\s+and\s+sent\s+to\s+you\s+(?:using|from|by)\b", re.IGNORECASE)
_WEB = when_used(r"(?:https?://|www\.)\S{1,300}|\S{1,80}@\S{1,80}", re.IGNORECASE)
_TOKEN = when_used(r"\$\s?\d[\d,.]*|\d[\d,.:/-]*|[a-z]+(?:'[a-z]+)?|\?")
_KINDS_OF_WORD = {
    **dict.fromkeys(("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday", "mon", "tue", "tues", "wed", "thu", "thur", "thurs", "fri"), "weekday_"),
    **dict.fromkeys(("january", "february", "march", "april", "june", "july", "august", "september", "october", "november", "december",
                     "jan", "feb", "mar", "apr", "jun", "jul", "aug", "sep", "sept", "oct", "nov", "dec"), "month_"),
}


def _tokens(text: str, readers: set[str]) -> list[str]:
    """Its words, with every amount, number, day and month as one word for all of them, and the reader's own name as "you"."""
    said = _WEB.sub(" ", text.replace("\u2019", "'").replace("\u2018", "'")).lower()
    found = []
    for word in _TOKEN.findall(said):
        if word[0] == "$":
            word = "amount_"
        elif word[0].isdigit():
            word = "number_"
        elif word in readers:
            word = "you_"
        found.append(_KINDS_OF_WORD.get(word, word.replace("'", "")))
    return found


def _words(place: str, tokens: list[str]) -> set[str]:
    return {f"{place}:{word}" for word in tokens} | {f"{place}:{one} {two}" for one, two in zip(tokens, tokens[1:])}


def said_in(own: str, letters: Iterable[str]) -> str:
    """The words to weigh as the email's own: the letter's when the email holds no more than a copier's note over a scan."""
    if len(own) <= 400 and _COPIERS_NOTE.search(own):
        return "\n".join(text[:BODY_CHARS] for text in letters if text.strip()) or own
    return own


def signs(
    *, subject: str, own: str, files: Iterable[str], category: DocumentType, fields: ExtractedFields, sender: str,
    colleague: bool, quoted: bool, readers: Iterable[str] = (),
) -> set[str]:
    """What is weighed in one email. ``own``: the new part of its body. ``files``: each file's name and text."""
    names = names_of(readers)
    own = own[:BODY_CHARS]
    body, files = _tokens(own, names), list(files)
    found = _words("s", _tokens(subject[:300], names)) | _words("b", body)
    for file in files[:4]:
        found |= _words("f", _tokens(file[:FILE_CHARS], names))
    said = {
        f"is {category.value}": True,
        "from a machine": mail_words.from_a_machine(sender),
        "from a colleague": colleague,
        "speaks to the reader": "you_" in body[:4],
        "quotes an email": quoted,
        "has a file": bool(files),
        "names an amount": fields.primary_amount is not None and category != DocumentType.INSURANCE,  # those are limits of cover
        "names a day it is due": bool(fields.primary_due),
        "is paid already": mail_words.paid_already(subject, own),
        "asks something": "?" in body,
        "short": len(body) < 25,
        "long": len(body) > 150,
        "newsletter's address": bool(mail_words.BULK_ADDRESS.search(sender)),
    }
    return found | {f"={name}" for name, true in said.items() if true}


def settled(*, subject: str, own: str, files: Iterable[str], flags: list[str], colleague: bool = True) -> bool:
    """Whether the rules know there is nothing to do, not only that they saw nothing: a thank-you, a receipt, news of what
    is done or on its way, a bill that pays itself, a signed waiver, what
    the sender does alone, advice sent to many, a stranger's sales letter. How it reads counts for nothing then."""
    if sent_to_many.only_advice(subject, own) and (sent_to_many.bulletin(own) or not (mail_words.open_question(own) or mail_words.requests(own))):
        return True  # a newsletter's advice, a letter to all customers
    if not colleague and mail_words.pitches(own[:BODY_CHARS]):
        return True
    own = own[:BODY_CHARS]
    return "for_information" in flags or bool(_THEIRS_TO_DO.search(own.replace("\u2019", "'"))) or any(
        says(subject, own) for says in (mail_words.only_thanks, mail_words.ends_the_thread, mail_words.paid_already, mail_words.tells_only, mail_words.says_it_is_over, mail_words.not_here_yet, mail_words.pays_you)
    ) or mail_words.paid_and_told(own) or mail_words.pays_itself(own) or any(mail_words.is_a_lien_waiver(name, text) for name, _line, text in (file[:FILE_CHARS].partition("\n") for file in files))


@lru_cache(maxsize=1)
def _learned() -> dict:
    return json.loads(WEIGHTS.read_text(encoding="utf-8"))


def score(found: set[str], learned: dict | None = None) -> float:
    """How much it reads like mail that needs someone, from 0 to 1."""
    learned = learned or _learned()
    weights = learned["weights"]
    # Divided by how much there is to weigh, or a long email would be surer of itself than a short one.
    total = learned["start"] + sum(weights.get(sign, 0.0) for sign in found) / math.sqrt(max(len(found), 1))
    return 1 / (1 + math.exp(-max(-30.0, min(30.0, total))))


def brings_up(**email) -> bool:
    """Whether an email the rules would file away is worth a look after all (``signs`` says what it is given)."""
    learned = _learned()
    return score(signs(**email), learned) >= learned["enough"]
