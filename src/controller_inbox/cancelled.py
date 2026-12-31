"""Whether a vendor's email says that an invoice of theirs is cancelled: "please disregard invoice INV-204, it was
issued in error". Only the sender's own words, naming that number, with no "if", question or "not" beside it: what
isn't sure is no cancellation, so the invoice is still asked for and still to pay."""

from __future__ import annotations

import re
from types import SimpleNamespace

from controller_inbox import mail_words, pay_sentences
from controller_inbox.models import EmailRecord
from controller_inbox.patterns import when_used

# Words an email has to have one of, to be read at all.
WORDS = ("cancel", "void", "disregard", "ignore", "discard", "withdr")
# A mail that is doubted, or has a held one's words in it, takes no bill off the total.
_DOUBTED = {"payment_caution", "bank_change_caution", "carries_held_mail", "quotes_held_mail"}

_NOT_SURE = when_used(
    r"\b(?:if|unless|when|once|until|whether|should|will|would|can|could|may|might|shall|need\w*|not|never|still|reinstat\w*|"
    r"paid|settled|pay(?:ment)?s?|paying|che(?:ck|que)s?|credit\w*)\b|n't|\?")
_NUMBER = r"(?:(?:the|our|this)\s+)?(?:(?:previous|earlier|original|last|prior)\s+)?(?:(?:invoice|bill)\s*)?(?:(?:no\.?|number)\s*)?#?\s*§"
# The invoice's amount said beside its number: "($450.00)", "for USD 450.00".
_SUM = r"(?:(?:us\$|ca\$|[$\u20ac\u00a3]|usd|cad|eur|gbp)\s?\d[\d,]*(?:\.\d{2})?|\d[\d,]*\.\d{2})(?:\s?(?:usd|cad|eur|gbp))?"
_ASIDE = rf"(?:\s*\(\s*{_SUM}\s*\)|\s+for\s+{_SUM}(?![.,]?\d))?"
_START = r"(?:^|[,;:.!\-\u2013\u2014]\s+)"
_END = r"(?=\s*(?:$|[.,;:!)]|[\-\u2013\u2014]\s|(?:it|which|as|that|because|since|and|issued|sent|raised|dated|on\s+our)\b))"
_SAYS = when_used(
    rf"(?:\b(?:disregard|ignore|discard)|\bplease\s+(?:cancel|void))\s+{_NUMBER}{_ASIDE}{_END}"
    rf"|{_START}{_NUMBER}{_ASIDE}\s*(?:(?:has\s+been|have\s+been|has|was|is)\s+)?(?:now\s+)?(?:cancell?ed|voided|void|withdrawn){_END}"
    rf"|{_START}(?:we|i)(?:\s+have|'ve)?\s+(?:now\s+)?(?:cancell?ed|voided|withdrawn)\s+{_NUMBER}{_ASIDE}{_END}"
    rf"|{_START}(?:we\s+are|we're|i\s+am|i'm)\s+(?:now\s+)?(?:cancell?ing|voiding|withdrawing)\s+{_NUMBER}{_ASIDE}{_END}")

# A subject that is only that: "Cancellation of invoice 204", "VOID: Invoice 204".
_HEADLINE = when_used(rf"^(?:cancell?ation\s+of|cancell?ed|voided|void\s*[:\-\u2013])\s*:?\s*{_NUMBER}{_ASIDE}\s*[.!]?$")
# "No payment is due", "please do not pay it": said of a cancelled invoice, and no doubt about it.
_NOTHING_TO_PAY = when_used(
    r"(?:\s*[,;\-\u2013\u2014]+)?\s*\b(?:no\s+payment\s+(?:is\s+)?(?:due|required|needed|necessary)|nothing\s+(?:is\s+)?(?:due|to\s+pay)"
    r"|(?:please\s+)?(?:do\s+not|don't)\s+pay(?:\s+(?:it|this))?)(?=\s*(?:$|[.!;)]))")


# "... and will be reissued": what comes next, and no doubt about the cancelling.
_REISSUED = when_used(
    r"\s*,?\s*\band\s+(?:will\s+be|is\s+being|has\s+been)\s+(?:re-?issued|re-?sent|replaced)(?:\s+(?:shortly|soon|today|tomorrow))?(?=\s*(?:$|[.!;)]))")


# "Already paid? Disregard invoice ...": said of those who have paid, not of everyone.
_FOR_THE_PAID = when_used(r"(?i)\b(?:already|if)\b[^.!?\n]{0,60}\b(?:paid|sent\s+(?:your\s+)?(?:payment|a\s+che(?:ck|que)))\b")


# What is taken back is a second copy, or was taken back by mistake: the bill itself is still owed.
_STILL_OWED = when_used(
    r"(?i)\b(?:(?:sent|emailed)(?:\s+(?:it|this))?(?:\s+to\s+you)?\s+twice|(?:original|first(?:\s+one)?|it|other(?:\s+one)?)\s+(?:still\s+)?stands"
    r"|(?:attached|new|corrected)\s+copy\s+(?:below\s+)?replaces|still\s+(?:due|owed|payable|valid))\b")


# "PO number: 4410", "Booking: 4410": the number of something else, which only has the same digits as the invoice's.
_ANOTHER_PAPERS = when_used(r"(?i)\b(?:order|p\.?o\.?|quote|quotation|estimate|booking|reservation|appointment|job|ticket|membership|subscription|account|policy)(?:\s*(?:number\b|no\b\.?))?[\s:#.,\u2013\u2014-]{0,5}§(?!§)")


def _marked(number: re.Pattern[str], text: str) -> str:
    """The text with "§" for the number where it can be the invoice's: not where it is said to be an order's or a quote's."""
    marked = number.sub(lambda found: "§§" if found[0].lower().startswith("inv") else "§", text)
    return _ANOTHER_PAPERS.sub(" ", marked).replace("§§", "§")


def core(number: str) -> str:
    """The number without "INV" before it, Sage's "-IN" after it, or zeros in front."""
    plain = re.sub(r"(?i)^inv(?:oice)?[\s#.:-]*(?=\d)", "", number.strip())
    return re.sub(r"^0+(?=\d)", "", re.sub(r"(?i)(?<=\d)-(?:in|inv)$", "", plain))


def pattern(number: str) -> re.Pattern[str]:
    """The number standing alone in a text: not part of a longer number, a date or a price."""
    body = r"[\s_-]{0,3}".join(re.escape(part) for part in re.split(r"[\s_-]+", core(number)) if part)
    return re.compile(rf"(?<![\w.,$/-])(?:inv(?:oice)?[\s#.:_-]{{0,3}})?0{{0,8}}{body}(?:-in\b)?(?![\w/-]|[.,]\d)", re.I)


def takes_back(number: str, subject: str, body: str, flags: list[str]) -> bool:
    """Whether an email that brings no file is itself the word that the invoice of this number is cancelled."""
    if len(number) < 3:
        return False
    return bool(says(pattern(number), SimpleNamespace(subject=subject, body_text=body, flags=flags)))


# A number written as another invoice's: "invoices 80 and 81", "INV-80", "replaced by #80", "please use 4023".
_OTHERS = when_used(
    r"(?i)\binvoices\s+#?((?:[a-z]{0,5}[-/]?\d[\w-]{0,20}(?:\s*(?:,|&|\band\b)\s*#?)?){1,8})"
    r"|\b(inv[\s#.:_-]{0,3}\d[\w-]{0,20})"
    r"|\b(?:by|with|pay|use|on)\s+#\s?(\d[\w-]{0,20})"
    r"|\b(?:pay|use)\s+#?(\d[\w-]{0,20})\s+instead\b"
    r"|\bplease\s+(?:pay|use)\s+#?(\d{3,20})(?![.,]?\d)")


def _key(number: str) -> str:
    return re.sub(r"[\s_-]", "", core(number)).casefold()


def names_another(numbers: list[str], subject: str, body: str, found: list[str]) -> bool:
    """Whether the email names an invoice number besides the cancelled ``numbers``, which may be one still to pay.
    ``found``: the invoice numbers already read off it."""
    text = f"{subject}\n{pay_sentences.without_footers(pay_sentences.typed(body)[:4000])}"
    named = list(found) + mail_words.invoice_numbers(text)
    for match in _OTHERS.finditer(text):
        named += re.findall(r"(?i)(?:inv[\s#.:_-]{0,3})?[a-z]{0,5}[-/]?\d[\w-]*", next(filter(None, match.groups())))
    for number in numbers:
        # One numbered the same way as the cancelled one: "TC-101" beside "TC-100".
        if lead := re.match(r"([A-Za-z]{1,8}[-/])\d", number):
            named += re.findall(rf"(?i)\b{re.escape(lead[1])}\d[\w-]{{0,20}}", text)
    return bool({_key(one) for one in named} - {_key(number) for number in numbers})


def says(number: re.Pattern[str], email: EmailRecord) -> bool | None:
    """Whether the email cancels the invoice of this ``number`` (``pattern``); None when it doesn't name it."""
    subject = email.subject or ""
    if re.match(r"(?i)\s*(?:re|fw|fwd):", subject):
        subject = ""  # an earlier email's words
    typed = pay_sentences.without_footers(pay_sentences.typed(email.body_text or "")[:4000])
    named = [marked for one in [subject, *pay_sentences.sentences(typed)] if "§" in (marked := _marked(number, one))]
    if not named:
        return None
    if _DOUBTED & set(email.flags) or _FOR_THE_PAID.search(typed) or _STILL_OWED.search(typed):
        return False
    lows = [_REISSUED.sub("", _NOTHING_TO_PAY.sub("", " ".join(one.lower().replace("\u2019", "'").split()))) for one in named]
    if "inv" in subject.lower() and "§" in _marked(number, subject) and _HEADLINE.search(lows[0]):
        return True
    return any(_SAYS.search(low) and not _NOT_SURE.search(low) for low in lows)
