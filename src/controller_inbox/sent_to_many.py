"""Mail that went to many at once: a newsletter, a bank's bulletin, a letter to all customers. Its advice ("hand your checks
in at the counter", "read your lease before renewal") is for whoever it fits, and no work for the reader. What it says of the
reader's own account, with a sum, a day or something that went wrong, is."""

from __future__ import annotations

import re

from controller_inbox import mail_words
from controller_inbox.mail_words import _straight, sentences, unwrap
from controller_inbox.patterns import when_used

_WHO = r"(?:customers?|members?|clients?|subscribers?|readers?|tenants?|residents?|vendors?|suppliers?|businesses|cardholders?|account\s?holders?|policy\s?holders?|merchants?|partners?|employers?)"
# At its foot: why it came and how to stop it.
_FOOTER = when_used(
    r"\byou(?:'re|\s+are)?\s+(?:now\s+)?(?:receiv(?:e|ing)|get(?:ting)?)\s+(?:this|these|our|the)\b[^.\n]{0,80}\b(?:because|as\s+an?)\b|\bunsubscribe\b|\bview\s+(?:this\s+\w+\s+)?in\s+(?:your\s+)?browser\b|"
    r"\b(?:update|manage|change)\s+(?:your\s+)?(?:e-?mail\s+)?preferences\b|\bto\s+stop\s+(?:getting|receiving)\b|\byou\s+(?:signed\s+up|subscribed)\s+(?:at|for|to)\b",
    re.IGNORECASE,
)
_ISSUE = when_used(r"\bin\s+this\s+(?:issue|edition|bulletin|month's\s+\w+)\b|\b(?:vol(?:ume)?\.?|edition)\s+(?:no\.?\s*|#\s*)?\d{1,4}\b", re.IGNORECASE)
# "Dear business customer", "I'm writing to our business customers in town", "this notice is going to all account holders".
_TO_ALL = when_used(
    r"\b(?:dear|hello|hi|attention)\s+(?:(?:all|our|valued|business|commercial|fellow)\s+){0,3}" + _WHO + r"\b|"
    r"\b(?:writing|sent|sending|going|goes|notice|letter|message|bulletin|reminder)\b[^.\n]{0,40}?\bto\s+(?:all\s+(?:of\s+)?)?(?:our|all|every)\s+(?:\w+\s+){0,2}?" + _WHO + r"\b",
    re.IGNORECASE,
)
_YOUR = when_used(r"\byou(?:r|'re|'ve)?\b", re.IGNORECASE)
_YOURS = when_used(r"\byour\b", re.IGNORECASE)
_A_FIGURE = when_used(r"[$\u20ac\u00a3]\s?\d|\b\d[\d,]*\.\d\d\b|\b(?:ending(?:\s+in)?|account|acct\.?|policy|no\.?|number|#)\s*:?\s*[#x*]*\d{3,}\b", re.IGNORECASE)
_A_DAY = when_used(r"\b(?:by|before|on|until|after|from|effective|starting|due|expires?|closes?|ends?)\s+(?:\w+day,?\s+)?(?:(?:jan|feb|mar|apr|may|june?|july?|aug|sept?|oct|nov|dec)[a-z]*\.?\s+\d|\d{1,2}/\d|the\s+\d{1,2}(?:st|nd|rd|th)\b|(?:mon|tues|wednes|thurs|fri|satur|sun)day\b|tomorrow\b|today\b)", re.IGNORECASE)
_WENT_WRONG = when_used(
    r"\byour\b[^.?!\n]{0,80}?\b(?:expires?|expired|expiring|lapses?|lapsed|past\s+due|overdue|declined|rejected|suspended|closed|locked|on\s+hold|missing|incomplete|unpaid|failed|cancel+ed|(?:has|have)\s+(?:changed|been\s+\w+ed)|"
    r"will\s+(?:be|change|increase|end|stop|renew)|is\s+(?:changing|ending|due))\b", re.IGNORECASE)
# The sender's own news that the reader has to work with: a new address for checks, a new price, a bill or a paper that is there.
_CHANGES = when_used(
    r"\b(?:we|our)\b[^.?!\n]{0,60}?\b(?:chang(?:e|es|ed|ing)|mov(?:e|es|ed|ing)|increas\w*|rais(?:e|ed|ing)|new\s+(?:\w+\s+)?(?:address|bank|account|p\.?o\.?|prices?|rates?|terms|fees?|system|portal))\b|"
    r"\bsent\s+you\b|\byour\s+(?:[\w-]+\s+){0,3}?(?:is|are)\s+(?:now\s+)?(?:ready|available|attached|enclosed|due)\b|\b(?:attached|enclosed)\s+(?:is|are|please\s+find)\b", re.IGNORECASE)
# "Balance $1,286.00", "Pay by Dec 12", "$318.44   10/01/2026": sums to the cent and days in fields are a bill's, not an article's.
_OWED = when_used(
    r"\b(?:balance|amount|total|payable|payment|due|owe[ds]?|invoice|premium|fee|charge)\b[^\n]{0,60}?(?<![\d.,])(?!0+\.00)\d[\d,]{0,12}\.\d\d\b|^[^\w\n]*(?:(?:pay|submit|sign|file|return|approve)\s+by|due(?:\s+(?:date|by|on))?|deadline|respond\s+by|expires?(?:\s+on)?)\b[\s:]{1,20}\w|"
    r"\d\.\d\d\s{1,20}\d{1,2}/\d{1,2}/\d{2}", re.IGNORECASE | re.MULTILINE)
# "Please pay $450", "Kindly send it by Friday": asked of whoever gets it, with a sum or a day to it.
_ASKED = when_used(r"\b(?:please|kindly|must|(?:we|you)\s+need|por\s+favor)\b", re.IGNORECASE)
# An offer, an event or a tip has a price and a day too.
_AN_OFFER = when_used(r"\b(?:webinars?|seats?|register|registration|early[\s-]bird|sale|save|offers?|discount|subscri\w+|free|sponsor\w*|conference|expo|preferences|if|when|every|once\s+a|because)\b", re.IGNORECASE)


def bulletin(own: str) -> bool:
    """Whether its foot or its head says that it is a regular mailing."""
    text = _straight(own)
    return bool(_FOOTER.search(text[-2500:]) or _FOOTER.search(text[:500]) or _ISSUE.search(text[:1500]))


def to_many(own: str) -> bool:
    """Whether an email says that it went to many, in its greeting, its first lines or at its foot."""
    return bulletin(own) or bool(_TO_ALL.search(_straight(own)[:1200]))


def about_yours(subject: str, own: str) -> bool:
    """Whether mail to many says something of the reader's own: a sum, a number or a day beside "your", something of
    theirs that went wrong or changes, or that they must act."""
    whole = f"{_straight(subject)}\n{_straight(own)}"
    if mail_words.must_be_done(_straight(subject)) or mail_words.is_yours(subject, own) or _CHANGES.search(whole) or _OWED.search(whole):
        return True
    for part in sentences(f"{_straight(subject)}\n{_straight(unwrap(own))}")[:200]:
        if len(part) > 500 or _AN_OFFER.search(part):
            continue
        if _WENT_WRONG.search(part) or (_ASKED.search(part) and (_A_FIGURE.search(part) or _A_DAY.search(part))) or (_YOURS.search(part) and (_A_FIGURE.search(part) or _A_DAY.search(part))) or (_YOUR.search(part) and mail_words.must_be_done(part)):
            return True
    return False


def only_advice(subject: str, own: str) -> bool:
    """Whether it went to many and says nothing of the reader's own."""
    return to_many(own) and not about_yours(subject, own)
