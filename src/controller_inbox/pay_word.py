"""What people at the user's own company wrote about paying a bill, and the holds and OKs the user set (Bills to pay).

``read`` finds in one email the sentence that says to pay, to hold, or that a hold is over. ``attach`` ties what was
read to the bills of the page and works out what stands for each: who wrote what, and when. CloseDesk itself never says
that a bill is approved.

A wrong "OK to pay" is worse than none, so an OK counts only when all of this is so, and is otherwise shown as "wrote
about this" with the words:
- it is from the user's own company (``home``), not from mail held or doubted as payment fraud, nor in the conversation
  of such mail, and no Reply-To points elsewhere;
- the sender typed it: quoted text says nothing;
- the sentence says nothing besides the OK, the invoice, a job or code, names and thanks, and no word of doubt stands
  anywhere in the email;
- it is clear which bill is meant, it came after that bill, and an amount in it is the bill's.
A hold needs less: missing one costs more than showing one too many, and its words are there to read. One that names no
bill of the page is asked about ("Which bill is this about?"), never guessed.

A hold stands until the person who wrote it says OK, anyone at the company writes that it is lifted, or the user lifts
it or notes an OK.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from functools import lru_cache
from typing import Any
from urllib.parse import quote

from controller_inbox import fraud, links
from controller_inbox.clock import aware_utc
from controller_inbox.classify import DISCLAIMER_RE, QUOTE_START_RE, normalize_text
from controller_inbox.config import Settings
from controller_inbox.extract import extract_fields
from controller_inbox.invoices import WHOLE_EMAIL
from controller_inbox.money import fmt_money, symbol_for
from controller_inbox.store import Store

MOST_DAYS = 120  # older mail says nothing about a bill still to pay
MOST_NOTES = 1500  # emails from the company looked at, the newest
ASK_DAYS = 45  # a hold that names no bill here is asked about this long
MOST_TEXT = 20_000  # what is read of an email's own text
MOST_FOR_OK = 4_000  # a longer one is no plain OK
STATES = ("hold", "ok", "lifted", "not", "undo")
FOOT = "Read from emails sent by your own company. CloseDesk doesn't approve or pay anything."
NOTHING = "No one has written about paying this bill in the mail CloseDesk has read."


# --- Reading one email -------------------------------------------------------------------------------------------

_I = re.I
_NUM = r"(?<![\w-])[\w-]{0,30}\d[\w-]{0,30}"
OK = re.compile(
    r"(?<!\ban )(?<!\bthe )(?<!\ba )(?<!'s )\b(?:ok(?:ay)?|good|fine|cleared|approved|clear)\s+(?:to|for)\s+(?:pay(?!\s+attention)|process|release|payment)\b"
    r"|\bgo\s+ahead\s+(?:and|&)\s+(?:pay|release|process)\b"
    r"|\b(?:please|pls)\s+(?:pay|release\s+(?:payment|the\s+check))\b(?!\s+(?:attention|close))"
    r"|\bsubmit\s+(?:it\s+)?for\s+payment\b|\bpay\s+(?:it|this\s+one|this)\b(?=\s*(?:[.!,]|$))"
    r"|\bi(?:'ve|\s+have)?\s+approved?\s+(?:it|this|invoice|(?=[\w-]{0,30}\d))|\bi\s+approve\b"
    r"|^\W{0,9}(?:(?:yes|yep|ok|okay|sure|\w{1,30})\s{0,9}[,.-]{1,9}\s{0,9})?approved\b(?!\s+(?:vendor|list|the|in|by\s+the\s+(?:bank|owner)))"
    r"|" + _NUM + r"\s+(?:is\s+|are\s+|was\s+)?approved\b(?!\s+(?:in|by\s+the)\b)"
    r"|\b(?:invoices?|bill|this|it)\s+(?:is|are)\s+(?:approved|ok(?:ay)?\s+to\s+pay)\b",
    _I,
)
_TO = r"(?:do\s+not|don'?t|please\s+don'?t|not\s+to|never|hold\s+off\s+(?:on\s+)?)"
HOLD = re.compile(
    r"\b" + _TO + r"\s*(?:pay(?:ing)?|releas(?:e|ing)|process(?:ing)?|approv(?:e|ing)|cut(?:ting)?\s+(?:the|this|a|that|their)\s+check|send(?:ing)?\s+(?:the\s+|a\s+)?(?:check|payment))\b"
    r"|\bhold\s+(?:off\b|payment|this|it\b|that|on\s+(?:payment|paying)|for\s+now|until|up\s+(?:payment|on\s+pay)"
    r"|(?:the\s+|\w{1,30}(?:'s)?\s+){0,4}(?:invoices?|bills?|checks?|payments?|pay\s+app)\b|(?:\w{1,30}\s+){0,2}[\w-]{0,30}\d{3,30})"
    r"|\b(?:is|are|put|keep|stays?|still)\s+(?!(?:us|me)\b)(?:\w{1,30}\s+){0,3}on\s+hold\b|\bnot\s+(?:ok(?:ay)?|approved)\b"
    r"|\bnot\s+(?:good|ready)\s+(?:to|for)\s+(?:pay|payment|release)\b|\bnot\s+to\s+be\s+paid\b"
    r"|\b(?:can'?t|cannot|can\s+not|won'?t|not\s+going\s+to)\s+(?:approve|pay|sign\s+off)\b|\bnot\s+cleared\s+(?:to|for)\s+pay"
    r"|\b(?:not|isn'?t|aren'?t)\s+paying\s+(?:this|it|that|invoice)\b|\boff\s+(?:of\s+)?(?:the|this)\s+(?:week'?s\s+)?check\s+run\b"
    r"|\b(?:pull|take|keep|leave)\s+(?:\w{1,30}\s+){1,4}(?:from|out\s+of|off)\s+(?:the|this|thursday'?s|friday'?s)\s+(?:check\s+)?run\b"
    r"|\breject(?:ed|ing)?\b|\bstop\s+(?:the\s+)?payment\b|\b(?:disputing|dispute|disputed)\b|\bsit\s+on\s+(?:it|this)\b|\bsend\s+it\s+back\b",
    _I,
)
LIFT = re.compile(
    r"\b(?:release|lift|remove|take\s+off)\s+(?:the\s+)?hold\b|\b(?:take|took)\s+(?:it|this|" + _NUM + r")\s+off\s+hold\b|\b(?:off|no\s+longer\s+on)\s+hold\b",
    _I,
)
# With one of these anywhere in the note, an OK is only "wrote about this".
CARE = re.compile(
    r"\bapproved\s+(?:to|for)\b(?!\s+(?:pay|payment|release|process)\b)|\b(?:not|never|no|but|except|excluding|besides|once|after|until|till|unless|only|when|if|though|although|however|"
    r"provided|pending|subject\s+to|as\s+long\s+as|assuming|(?:ca|wo|do|does|did|is|are|was|were|has|have|had|could|would|should)n'?t|cannot|wrong|short|short[- ]?pay|partial(?:ly)?|half|less|"
    r"minus|first|instead|hold\w*|disput\w*|waiv\w+|back\s?charg\w*|retainage|mistake|already|lines?|rest|balance|part|portion|check(?:ing)?\s+(?:with|w/)|on\s+my\s+end|confirm\w*|tomorrow|later|"
    r"next\s+\w+|soon|then|yet|still|get|gets|got|ask(?:ed|ing)?|except(?:ion)?|deduct\w*|credit|revis\w+|correct(?:ed|ion)|whoever|someone|need(?:s|ed)?|leave|hopefully|think|guess|probably|"
    r"maybe|might|should"
    # What else is wrong with a bill, or what part of it is meant.
    r"|duplicate\w*|double|twice|over\s?(?:bill|charg)\w*|cancel\w*|void\w*|return\w*|reject\w*|refus\w*|stop\w*|error\w*|incorrect\w*|missing|questions?|issues?|problems?|concerns?|discrepanc\w*|"
    r"differ\w*|verify|wait\w*|fraud\w*|scam\w*|unless|without|freight|labou?r|materials?|tax|deposit|shipping|retention|withh\w*|net\s+of"
    r")\b|\d\s?%|(?<!\w)(?:w/o|minus)(?!\w)",
    _I,
)
ASKS = re.compile(
    r"^\W{0,9}(?:(?:(?:hi|hey|hello)\s{1,9})?\w{1,30}\s{0,9}[,.:;-]{1,9}\s{0,9}|(?:hi|hey|hello)\s{1,9}(?:\w{1,30}\s{1,9})?)?(?:is|are|was|did|do|does|has|have|can|could|would|should|may|who|which|what|when|please\s+(?:confirm|advise|let|tell)|let\s+me\s+know|"
    r"not\s+sure|need(?:s)?|waiting|i\s+need|we\s+need)\b(?!\s+(?:not|n't))",
    _I,
)
ELSE = re.compile(
    r"\b(?:pto|time\s?sheets?|time\s?cards?|payroll|vacation|time\s+off|meeting|invite|vendor\s+list|change\s+order|purchase\s+(?:order|request)|p\.?o\.?\s+(?:request|for)|requisition|draw|"
    r"co\s{0,9}#?\s{0,9}\d+|expense\s+report|journal|\bje\b|budget)\b",
    _I,
)
ANY = re.compile(r"\bok|pay|approv|hold|good\s+to|fine|clear|reject|disput|sit\s+on|send\s+it\s+back|releas|process|\brun\b|check", _I)
WAITS = re.compile(r"\b(?:hold\w*|disput\w*|reject\w*|wait\w*|short[- ]?pay|cancel\w*|credit\s+(?:memo|note)|refus\w*)\b", _I)
PLAIN = frozenset(
    "this it the that invoice invoices inv bill bills one ones all both these them for from to on of and a please pls thanks thank you yes yep yeah ok okay sure hi hello job jobs code codes "
    "coded coding against po out account is are was per i i've have in full payment pay today now friday monday tuesday wednesday thursday last week approved approve go ahead good process release "
    "number asap by my me fine check run attached above sincerely regards cc phase cost trade shows".split()
)
_LIFT_LATER = re.compile(r"\b(?:not|do\s?n'?t|once|until|after|when|if|unless|but|before)\b", _I)
_NO_HOLD = re.compile(r"\b(?:do\s+not|don'?t)\s+hold\b", _I)
_ASIDE = re.compile(r"\blike\s+last\b|\btwice\b|\b(?:let\s+me\s+know|tell\s+me|advise)\b.{0,60}\b(?:if|whether)\b", _I)
_CAN_YOU = re.compile(r"\W{0,9}(?:\w{1,30}\W{1,9})?(?:can|could|would|will)\s+you\b", _I)
_ANSWERS = re.compile(r"\s*(?:\[[^\]\n]{1,30}\]\s*)?(?:re|fwd?)\s*:", _I)
_AUTOMATIC = re.compile(r"\s*(?:automatic\s+reply|auto[- ]?reply|out\s+of\s+(?:the\s+)?office)\b", _I)
# "Mike: OK to pay": pasted from a chat, or a greeting. Whose words they are can't be told.
_SAID_BY = re.compile(r"\W{0,3}[A-Z][\w'.-]{1,30}(?:\s[A-Z][\w'.-]{1,30})?\s?:\s")
_SPLIT = re.compile(r"(?<=[.!?])(?<!\b[Nn]o\.)(?<!\b[Ii]nv\.)\s+|\n(?=[^\S\n]*(?:\n|[A-Z0-9-]))")


@dataclass(frozen=True)
class Said:
    kind: str  # "ok", "hold", "lift", or "wrote" when neither can be said
    words: str  # the sentence as it stands in the email (or its subject)


def typed(body: str) -> str:
    """What the sender wrote above the first quoted line; "" for a bare forward, whose words are someone else's."""
    text = (body or "").replace("\r\n", "\n")
    quoted = QUOTE_START_RE.search(text)
    return (text[: quoted.start()] if quoted else text).strip()


def _without_footers(text: str) -> str:
    """Without the legal footers: from the sentence that begins one to the end of its paragraph."""
    kept = []
    for paragraph in re.split(r"\n(?=[^\S\n]*\n)", text):
        if footer := DISCLAIMER_RE.search(paragraph):
            start = max((match.end() for match in _SPLIT.finditer(paragraph, 0, footer.start())), default=0)
            paragraph = paragraph[:start]
        kept.append(paragraph)
    return "\n".join(kept).strip()


@lru_cache(maxsize=4000)
def read(subject: str, body: str) -> tuple[Said, ...]:
    """What an email says about paying, a sentence at a time, in its sender's own words."""
    whole = typed(body)
    text = _without_footers(whole[:MOST_TEXT])
    subject = subject or ""
    out: list[Said] = []
    if text and ANY.search(normalize_text(text)):
        plain_text = normalize_text(text)
        quoted = normalize_text((body or "")[len(whole) : len(whole) + 1500])
        for raw in _SPLIT.split(text):
            if (raw := raw.strip()) and (kind := _kind(normalize_text(raw)[:1000], subject, plain_text, quoted)):
                out.append(Said(kind, raw))
        if len(whole) > MOST_FOR_OK:
            out = [Said("wrote", said.words) if said.kind == "ok" else said for said in out]
    if subject and not any(said.kind == "hold" for said in out) and not _ANSWERS.match(subject) and "?" not in subject:
        if HOLD.search(normalize_text(subject)[:500]) and not _NO_HOLD.search(subject):
            out.append(Said("hold", subject))
    return tuple(out)


def _kind(sentence: str, subject: str, text: str, quoted: str) -> str:
    hold = HOLD.search(sentence)
    if "?" in sentence and not (hold and _CAN_YOU.match(sentence)):
        return ""
    if not ANY.search(sentence):
        return ""
    if LIFT.search(sentence):
        return "wrote" if _LIFT_LATER.search(sentence) else "lift"
    if _NO_HOLD.search(sentence):
        return "wrote"
    if hold:
        return "wrote" if _ASIDE.search(sentence) else "hold"
    if not OK.search(sentence) or ASKS.match(sentence):
        return ""
    # A bare "Approved" may answer a quoted question about holding it.
    answered = re.compile(r"\bhold", _I) if re.search(r"\bpay|\brelease|\bprocess", sentence, _I) else WAITS
    if ELSE.search(f"{subject}\n{text}") or CARE.search(text) or not _plain(sentence) or answered.search(quoted):
        return "wrote"
    return "ok"


def _plain(sentence: str) -> bool:
    """Whether nothing is in the sentence but the OK, the invoice, a job or code, names and thanks."""
    if re.search(r"[\"\u201c\u201d]|(?<!\w)'|\.\.\.|\u2026", sentence) or _SAID_BY.match(sentence):
        return False  # someone else's words, or a sentence that trails off
    left = OK.sub(" ", sentence)
    words = re.findall(r"[A-Za-z][A-Za-z'&]*(?:-[A-Za-z]+)*", re.sub(r"\S*\d\S*", " ", left))
    shouted = sentence.upper() == sentence
    return all(word.lower() in PLAIN or (word[0].isupper() and not shouted) for word in words)


# --- Whose mail counts -------------------------------------------------------------------------------------------


def home(store: Store, settings: Settings) -> str:
    """The user's own company, as a mail domain: the mailbox's in the settings, else the one most mail is addressed to
    when it is clearly one. "" when it can't be told, or is a free mail service, where anyone has an address."""
    if domain := fraud.domain_of(settings.mailbox):
        return "" if domain in fraud.FREEMAIL else domain
    counted, total = store.recipient_domains()
    top = [(domain, times) for domain, times in counted if domain not in fraud.FREEMAIL][:2]
    if not top or top[0][1] * 2 < total or (len(top) > 1 and top[0][1] < 2 * top[1][1]):
        return ""
    return top[0][0]


@dataclass
class Note:
    """An email from the user's own company, and what it says about paying."""

    id: str
    who: str
    sender: str
    at: datetime
    stored: datetime
    day: date
    subject: str
    own: str
    said: tuple[Said, ...]
    done: bool = False
    # Not one to take an OK from: it passes on or answers mail held as possible payment fraud.
    doubted: bool = False
    talk: set[str] = field(default_factory=set)  # the emails with a bill in its conversation

    @property
    def text(self) -> str:
        """What its sender wrote: its own words, and its subject."""
        return f"{self.subject}\n{self.own}"


def _counts(row: Any, domain: str) -> bool:
    """Whether an email from the company's domain is to be taken at its word: not one the fraud check doubts, nor one
    whose answers go elsewhere."""
    if {"fraud_risk", "fraud_confirmed", "reported_sender", "payment_caution", "bank_change_caution"} & set(row["flags"]):
        return False
    return not row["reply_to"] or fraud.domain_of(row["reply_to"]) == domain


def notes(store: Store, settings: Settings, today: date, *, near: Any = None) -> list[Note]:
    """The latest emails from the user's own company that wrote something of their own, the oldest first."""
    from controller_inbox.actions import received_day

    domain = home(store, settings)
    if not domain:
        return []
    near = near if near is not None else fraud.held_neighbours(store)
    found = []
    for row in store.mail_from_domain(domain, (today - timedelta(days=MOST_DAYS)).isoformat(), MOST_NOTES):
        if not _counts(row, domain) or _AUTOMATIC.match(row["subject"]):
            continue
        own = _own(row["body_text"])
        said = read(row["subject"], row["body_text"])
        if not own and not said:
            continue
        found.append(Note(
            id=row["id"], who=row["sender_name"] or row["sender_email"], sender=row["sender_email"].lower(), at=_stamp(row["received_at"]),
            stored=_stamp(row["created_at"]), day=received_day(row["received_at"], settings.tz, fallback=today), subject=row["subject"], own=own, said=said,
            done=row["done"], doubted=row["id"] in near.ids or bool({"carries_held_mail", "quotes_held_mail"} & set(row["flags"])),
        ))
    return sorted(found, key=lambda note: note.at)


@lru_cache(maxsize=2000)
def _own(body: str) -> str:
    """What the sender typed, without the footers."""
    return _without_footers(typed(body)[:MOST_TEXT])


def _stamp(text: str) -> datetime:
    from controller_inbox.clock import parse_stamp

    return parse_stamp(text) or aware_utc(datetime(1970, 1, 1))


# --- Which bill --------------------------------------------------------------------------------------------------

_LABELLED = re.compile(
    r"\b(?:job|project|check|cheque|ck|phase|acct|account|p\.?o\.?|cod(?:e|ed|ing)(?:\s+(?:it|this))?(?:\s+(?:to|as|against))?)\s{0,3}(?:#|no\.?|number)?\s{0,3}[\w-]{0,20}\d[\w-]{0,20}(?:\s\d{2,3}-\d{2,6})?"
    r"|(?<![\w-])\d{3,6}\s(?:job|account)\b",
    _I,
)
_WRITTEN_CHECK = re.compile(r"\bvoid\b|\b(?:check|cheque|ck)\s{0,3}(?:#|no\.?|number)?\s{0,3}\d{3,}", _I)
_MONEY = re.compile(r"(?:US\$|CA\$|[$\u20ac\u00a3])\s?\d[\d,]*(?:\.\d+)?|(?<![\w-])\d{1,3}(?:,\d{3})+(?:\.\d+)?|(?<![\w.-])\d+\.\d{2}(?![\w.-])")
_DAY = re.compile(
    r"\b(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]{0,6}\.?\s\d{1,2}(?:st|nd|rd|th)?(?:,?\s\d{4})?\b|(?<![\w/-])\d{1,2}/\d{1,2}(?:/\d{2,4})?(?![\w/-])|\b\d{1,2}(?:st|nd|rd|th)\b", _I
)
_COST_CODE = re.compile(r"(?<![\w-])(?:\d{3,5}\s)?\d{2,3}-\d{2,6}(?![\w-])")
_TOKEN = re.compile(r"(?<![\w-])[\w-]{0,30}\d[\w-]{0,30}")
_LETTERED = re.compile(r"[A-Za-z]{1,8}-?[\w-]*\d{3}[\w-]*")  # "HM-3318": an invoice's number, also with no word for it beside it
_EVERY = re.compile(r"\b(?:both|all|these|those|them|invoices|bills|everything)\b", _I)
_ABOUT_PAYING = re.compile(r"\b(?:invoices?|inv|bills?|checks?|payments?|pay(?:ing)?|pay\s+app|release)\b", _I)
# Words of many vendors' names, which name none.
_ANY_VENDOR = frozenset(
    "the inc llc ltd company corp corporation supply supplies services service group and accounts account receivable billing invoices invoice payable vendor read file dropped from office national general "
    "international american city county state north south east west first products systems solutions materials construction builders contractors".split()
)


def _unlabelled(text: str) -> str:
    """The text without the numbers that are no invoice's: jobs, POs, codes, amounts and days."""
    for pattern in (_MONEY, _LABELLED, _DAY):
        text = pattern.sub(" ", text)
    return text


@lru_cache(maxsize=4000)
def _numbers_of(text: str) -> tuple[str, frozenset[str], frozenset[str]]:
    """The text ``_unlabelled``, the numbers written in it, and those of four digits or more that stand alone."""
    left = _unlabelled(text)
    return left, frozenset(links._numbers_written(left)), frozenset(digits.lstrip("0") for digits in re.findall(r"(?<![\w-])\d{4,}(?![\w-])", left))


def _names(key: str, written: frozenset[str], digits: frozenset[str]) -> str:
    """How a text (``_numbers_of``) names an invoice number: "whole", "part" for its digits alone ("20418" for
    TCC-20418), or ""."""
    if key in written:
        return "whole"
    if not digits or key.isdigit():
        return ""
    tail = re.search(r"\d{4,}$", key)
    return "part" if tail and tail.group(0).lstrip("0") in digits else ""


def _vendor_named(bill: dict[str, Any], text: str) -> bool:
    words = {word for word in re.findall(r"[a-z]{4,}", f"{bill['vendor']} {bill['sender']}".lower()) if word not in _ANY_VENDOR}
    domain = fraud.domain_of(bill["vendor_email"])
    if domain and domain not in fraud.FREEMAIL and len(label := domain.split(".")[0]) > 3:
        words.add(label)
    return bool(words) and bool(words & set(re.findall(r"[a-z0-9]{4,}", text.lower())))


@lru_cache(maxsize=2000)
def _fields(text: str, today: date):
    return extract_fields(text[:MOST_FOR_OK], as_of=today)


def _in_talk(note: Note, bill: dict[str, Any]) -> bool:
    """Whether the note is in the bill's conversation, or brings the bill itself."""
    return bill["id"] == note.id or bill["id"] in note.talk


def _same(bill: dict[str, Any]) -> tuple[str, str]:
    """Which bill it is: another copy of one is that one."""
    return bill["_copy_of"] or (bill["id"], bill["key"])


def _several(found: list[dict[str, Any]]) -> bool:
    return len({_same(bill) for bill in found}) > 1


def _named_in(text: str, note: Note, pool: list[dict[str, Any]], today: date) -> list[dict[str, Any]]:
    """The bills whose number ``text`` names. A number of digits alone could be anyone's: it is this bill's when it is
    written as an invoice's, or the note is in the bill's conversation or names its vendor or amount."""
    left, written, digits_alone = _numbers_of(text)
    if not written and not digits_alone:
        return []
    by_number: dict[str, list[dict[str, Any]]] = {}
    for bill in pool:
        key = bill["_number"]
        if not key or not (how := _names(key, written, digits_alone)):
            continue
        if how == "part" or links.one_senders(bill["invoice"]):
            borne_out = _in_talk(note, bill) or _vendor_named(bill, note.text) or (bill["amount"] is not None and bill["amount"] in _fields(note.text, today).amounts)
            digits = re.sub(r"\D", "", key)
            if not borne_out and not (how == "whole" and re.search(rf"\b(?:invoices?|inv|bill)\b\W{{0,3}}(?:no\.?|number)?\W{{0,3}}0*{digits}(?![\w-])", left, _I)):
                continue
        by_number.setdefault(key, []).append(bill)
    found = []
    for same in by_number.values():
        if _several(same):  # one number of two vendors, or of two amounts: the one it is about, when the note tells
            same = [bill for bill in same if _in_talk(note, bill)] or [bill for bill in same if _vendor_named(bill, note.text)] or same
        found += same
    return found


def _numbers_beside(words: str, known: list[dict[str, Any]]) -> list[str]:
    """The numbers in a sentence that are none of the bills it names, nor a job, a code, an amount or a day."""
    keys = {bill["_number"] for bill in known}
    left = _COST_CODE.sub(lambda code: code.group(0) if links.number_key(code.group(0)) in keys else " ", _unlabelled(words))
    return [token for token in _TOKEN.findall(left) if not any(key.endswith(links.number_key(token)) for key in keys if key)]


def _another_invoice(text: str, known: list[dict[str, Any]], today: date) -> set[str]:
    """The invoice numbers ``text`` names that are none of the bills ``known``."""
    keys = {bill["_number"] for bill in known}
    named = {links.number_key(number) for number in _fields(text, today).invoice_numbers}
    return {number for number in named if not any(key.endswith(number) or number.endswith(key) for key in keys if key)}


def _to_pay(said: Said, note: Note, pool: list[dict[str, Any]], today: date, talked: dict[str, set[str]]) -> list[dict[str, Any]]:
    """The bills an OK is for: those it names, or the only one its email can be about. None when that isn't clear, when
    it came before the bill, or when a figure in the email isn't the bill's."""
    if note.doubted:
        return []
    named = _named_in(said.words, note, pool, today)
    if _numbers_beside(said.words, named):
        return []
    if not named:
        named = [bill for bill in pool if _in_talk(note, bill)]
        seen = {id(bill) for bill in named}
        named += [bill for bill in _named_in(note.text, note, pool, today) if id(bill) not in seen]
        if _several(named) or _EVERY.search(said.words) or _another_invoice(note.text, named, today) or any(_LETTERED.fullmatch(token) for token in _numbers_beside(note.own, named)):
            return []
        if talked.get(note.id, set()) - {bill["_number"] for bill in named if bill["_number"]}:
            return []  # its conversation has another invoice, dealt with already
    figures = {bill["amount"] for bill in named}
    amounts = {*_fields(note.text, today).amounts, *(float(re.sub(r"[^\d.]", "", money).strip(".") or 0) for money in _MONEY.findall(note.text))}
    if amounts - figures:
        return []
    marks = {mark: currency for mark, currency in (("\u20ac", "EUR"), ("\u00a3", "GBP")) if mark in note.text}
    out = []
    for bill in named:
        if _several([other for other in named if other["_number"] == bill["_number"]]):
            continue
        if bill["id"] != note.id and _stamp(bill["received_at"]) > note.at:
            continue
        if any(currency != bill["currency"] for currency in marks.values()):
            continue
        out.append(bill)
    return out


def _on_hold(said: Said, note: Note, pool: list[dict[str, Any]], today: date) -> tuple[list[dict[str, Any]], bool]:
    """The bills a hold (or its end) is for, and whether which one has to be asked."""
    if named := _named_in(said.words, note, pool, today):
        return named, False
    if _unknown_number(said.words, today):
        return [], True
    if named := _named_in(note.text, note, pool, today):
        return named, _several(named)
    around = [bill for bill in pool if bill["id"] == note.id] or [bill for bill in pool if bill["id"] in note.talk]
    if around and not _another_invoice(note.text, around, today):
        return around, _several(around)
    return [], True


def _unknown_number(words: str, today: date) -> set[str]:
    """What reads as an invoice's number in a sentence that names no bill here."""
    long = {links.number_key(token) for token in _numbers_beside(words, []) if len(re.sub(r"\D", "", token)) >= 4 and not re.fullmatch(r"20[2-4]\d", token)}
    return long | _another_invoice(words, [], today)


# --- What stands -------------------------------------------------------------------------------------------------


def attach(store: Store, settings: Settings, bills: list[dict[str, Any]], today: date, *, dealt: list[dict[str, Any]] = (), near: Any = None) -> dict[str, Any]:
    """Give each bill what was written about paying it and what stands: ``said`` (all of it, the oldest first),
    ``hold``, ``ok``, ``wrote`` (the latest that says neither) and ``credit``. ``bills`` are those to pay, ``dealt``
    the others an email can be about. What is left to ask, and whether the office's OKs are seen here at all."""
    pool = [*bills, *dealt]
    for bill in pool:
        bill["_number"] = links.number_key(bill["invoice"])
        bill["label"] = " \u00b7 ".join(part for part in (bill["invoice"] or bill["file"] or bill["subject"], bill["vendor"], bill["amount_label"]) if part)
        bill.update(said=[], hold=None, ok=None, wrote=None, credit=None, undo=None)
    if not pool:
        return {"asks": [], "any_ok": False}
    marks = store.pay_marks()
    found = notes(store, settings, today, near=near)
    talked = _conversations(store, found, pool)
    events: dict[int, list[dict[str, Any]]] = {id(bill): [] for bill in pool}
    asks: list[tuple[Note, Said, list[dict[str, Any]]]] = []
    settled = {mark["note_id"] for mark in marks if mark["note_id"]}
    any_ok = any(mark["state"] == "ok" for mark in marks)
    for note in found:
        any_ok = any_ok or any(said.kind == "ok" for said in note.said)
        kinds: dict[int, tuple[int, Said | None]] = {}  # the strongest thing it says of each bill

        def tell(bills: list[dict[str, Any]], said: Said | None, rank: int) -> None:
            for bill in bills:
                if rank > kinds.get(id(bill), (0, None))[0]:
                    kinds[id(bill)] = (rank, said)

        unplaced = None
        for said in note.said:
            if said.kind == "ok":
                tell(_to_pay(said, note, pool, today, talked), said, 2)
            elif said.kind in ("hold", "lift"):
                about, ask = _on_hold(said, note, pool, today)
                if not ask:
                    tell(about, said, 4 if said.kind == "hold" else 3)
                elif said.kind == "hold" and unplaced is None:
                    unplaced = (note, said, about)
        if unplaced and not any(rank == 4 for rank, _said in kinds.values()) and note.id not in settled:
            asks.append(unplaced)
        if note.own:
            about = [bill for bill in pool if bill["id"] in note.talk] + _named_in(note.text, note, pool, today)
            # Of the bill it brings itself, only what it says about paying: "See attached" is no word on it.
            tell([bill for bill in about if bill["id"] != note.id], None, 1)
            if note.said:
                tell([bill for bill in pool if bill["id"] == note.id], None, 1)
        for bill in pool:
            if id(bill) in kinds:
                rank, said = kinds[id(bill)]
                kind = {4: "hold", 3: "lift", 2: "ok", 1: "wrote"}[rank]
                words = said.words if said else next((one.words for one in note.said), "") or _first_words(note.own)
                events[id(bill)].append(dict(kind=kind, by="mail", who=note.who, person=note.sender, at=note.at, stored=note.stored, day=note.day, words=words, email_id=note.id, how=""))
    held = set(store.held_ids()) if marks else set()
    by_id = {note.id: note for note in found}
    for bill in pool:
        for mark in marks:
            if mark["email_id"] != bill["id"] or mark["state"] == "not" or not _marks(mark["bill"], bill["key"]):
                continue
            if mark["note_id"] in held:
                continue  # the email it was taken from is held as possible payment fraud since
            events[id(bill)].append(_marked(mark, by_id.get(mark["note_id"])))
    copies: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for bill in pool:
        copies.setdefault(_same(bill), []).append(bill)
    credits = _credits(store, settings, pool, today)
    for same in copies.values():
        everything = sorted((event for bill in same for event in events[id(bill)]), key=lambda event: (event["at"], -_RANKS[event["kind"]]))
        # One email about two copies of a bill says it once, by its strongest word.
        once = [event for n, event in enumerate(everything) if event["by"] == "you" or not any(event["email_id"] == before["email_id"] and event["at"] == before["at"] for before in everything[:n])]
        state = _standing(once, today)
        for bill in same:
            bill.update(state)
            bill["credit"] = _credit(bill, credits, state["hold"], today)
    return {"asks": _asked(store, asks, bills, today), "any_ok": any_ok}


def _marks(marked: str, key: str) -> bool:
    """Whether a mark is this bill's: also one made before its email's file was read, or before (or while) the file
    was read as several invoices."""
    return marked in (key, WHOLE_EMAIL) or (marked.split("#")[0] == key.split("#")[0] and not ("#" in marked and "#" in key))


_RANKS = {"hold": 4, "lift": 3, "ok": 2, "wrote": 1}


def _conversations(store: Store, found: list[Note], pool: list[dict[str, Any]]) -> dict[str, set[str]]:
    """Fills each note's ``talk``, and tells which other invoices its conversation has ("?" for one with no number):
    those of mail that isn't in ``pool``."""
    by_id = {note.id: note for note in found}
    if not by_id:
        return {}
    emails = {bill["id"]: bill["_conversation"] for bill in pool}
    talks: list[set[str]] = []
    walked: set[str] = set()
    for head in store.email_heads(list(emails)):
        if head.id not in walked:
            talk = links.conversation_members(store, head.id, head.threading, head.internet_message_id, emails[head.id]) | {head.id}
            walked |= talk
            if talk & by_id.keys():
                talks.append(talk)
    beside: dict[str, set[str]] = {}
    heads = {head.id: head for head in store.email_heads(sorted(set().union(*talks) - emails.keys()))} if talks else {}
    for talk in talks:
        others = {links.number_key(heads[one].invoice_key) or "?" for one in talk if one in heads and heads[one].invoice_file}
        for one in talk & by_id.keys():
            by_id[one].talk |= (talk & emails.keys()) - {one}
            beside.setdefault(one, set()).update(others)
    return beside


def _first_words(text: str) -> str:
    """The first sentence with something in it, past a greeting."""
    parts = [part.strip() for part in _SPLIT.split(text) if part.strip()]
    said = [part for part in parts if not re.fullmatch(r"(?:hi|hey|hello|dear|good\s+\w+)?[\s,]{0,3}[\w.' -]{0,30}[,:!.-]{0,2}", part, _I)]
    return (said or parts or [""])[0]


def _marked(mark: dict[str, Any], note: Note | None) -> dict[str, Any]:
    """What the user set, as an event. A hold set with a colleague's words (``note``, when it is still read) is that
    colleague's, from when it was written."""
    at = stored = _stamp(mark["at"])
    try:
        day = date.fromisoformat(mark["said_on"])
    except ValueError:
        day = at.date()
    kind = {"lifted": "lift"}.get(mark["state"], mark["state"])
    theirs = bool(mark["note_id"])
    if theirs:
        at = note.at if note else _stamp(mark["said_on"])
    return dict(kind=kind, by="mail" if theirs else "you", who=mark["who"], person=mark["address"] if theirs else "you", at=at, stored=stored, day=day, words=mark["reason"], email_id=mark["note_id"],
                how="" if theirs else mark["reason"], mark={"id": mark["email_id"], "bill": mark["bill"]}, n=mark["n"])


def _standing(events: list[dict[str, Any]], today: date) -> dict[str, Any]:
    """What stands after all that was said, the oldest first: a hold until the one who wrote it says OK, anyone writes
    that it is lifted, or the user lifts it or notes an OK. An OK from before a hold is over."""
    holds: dict[str, dict[str, Any]] = {}
    ok = wrote = None
    for event in events:
        if event["kind"] == "hold":
            holds[event["person"]] = event
            ok = None
        elif event["kind"] == "ok":
            holds = _later_known(holds, event) if event["by"] == "you" else {who: hold for who, hold in holds.items() if who != event["person"]}
            ok = event
        elif event["kind"] == "lift":
            holds = _later_known(holds, event)
        else:
            wrote = event
    hold = max(holds.values(), key=lambda event: event["at"]) if holds else None
    said = []
    for event in events:
        one = {
            "kind": event["kind"], "who": event["who"], "day": event["day"].isoformat(), "day_label": _day(event["day"], today), "words": event["words"],
            "email_id": event["email_id"], "by": event["by"], "how": event["how"], "line": _line(event, today),
        }
        if event is ok and hold is not None:
            until = "you lift it" if hold["by"] == "you" else f"{hold['who']} says OK or you lift it"
            whose = "your hold" if hold["by"] == "you" else f"{hold['who']}'s hold"
            one["line"] += f" That is after {whose}: still on hold until {until}." if ok["at"] >= hold["at"] else ""
        said.append(one)
        event["shown"] = one
    latest = events[-1] if events else None
    return {
        "said": said,
        "hold": hold and hold["shown"],
        "ok": ok["shown"] if ok and hold is None else None,
        "wrote": wrote["shown"] if wrote and (wrote is latest or not (hold or ok)) else None,
        # The last thing the user set, which Undo takes back.
        "undo": max((event for event in events if "mark" in event), key=lambda event: event["n"], default={}).get("mark"),
    }


def _later_known(holds: dict[str, dict[str, Any]], event: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """The holds the user can't have known when they set this: written before, but read by CloseDesk after it."""
    return {who: hold for who, hold in holds.items() if event["by"] == "you" and hold["stored"] > event["at"]}


def _day(day: date, today: date) -> str:
    said = f"{day:%b} {day.day}"
    return said if day.year == today.year else f"{said}, {day.year}"


def _quoted(words: str, most: int = 200) -> str:
    words = " ".join((words or "").split())
    return words if len(words) <= most else words[: most - 1].rstrip() + "\u2026"


def _line(event: dict[str, Any], today: date) -> str:
    """One thing that was said, as every page shows it."""
    day, words, who = _day(event["day"], today), _quoted(event["words"]), event["who"]
    if event["by"] == "you":
        note = f": {words}" if words else ""
        return {"hold": f"On hold: you, {day}{note}", "lift": f"You lifted the hold, {day}{note}", "ok": f"You noted an OK from {who}, {day}{note}"}[event["kind"]]
    note = f': "{words}"' if words else ""
    return {
        "hold": f"On hold: {who}, {day}{note}",
        "lift": f"{who} wrote that the hold is over, {day}{note}",
        "ok": f"{who} said OK in an email, {day}{note}",
        "wrote": f"{who} wrote about this, {day}{note}",
    }[event["kind"]]


# --- Credits -----------------------------------------------------------------------------------------------------


def _credits(store: Store, settings: Settings, pool: list[dict[str, Any]], today: date) -> list[dict[str, Any]]:
    """The credit memos of the last months that name an invoice: whose they are, their number and amount."""
    from controller_inbox.actions import received_day
    from controller_inbox.bills import _place

    wanted = {bill["_number"] for bill in pool if bill["_number"]}
    found = []
    ids = store.credit_memo_ids((today - timedelta(days=MOST_DAYS)).isoformat()) if wanted else []
    domain = home(store, settings) if ids else ""
    for email in store.get_emails(ids).values():
        if fraud.attachments_locked(email) or {"payment_caution", "bank_change_caution", "carries_held_mail"} & set(email.flags):
            continue
        fields = email.extracted
        own = links.number_key(fields.credit_number)
        text = "\n".join([email.subject, typed(email.body_text or ""), *(att.extracted_text or "" for att in email.attachments)])[:60_000]
        written = links._numbers_written(_unlabelled(text))
        named = ({links.number_key(number) for number in fields.invoice_numbers} | (wanted & written)) - {own, ""}
        if not named:
            continue
        found.append({
            "email_id": email.id, "number": fields.credit_number or "", "amount": abs(fields.primary_amount) if fields.primary_amount else None, "currency": fields.currency_of(fields.primary_amount), "at": _stamp(email.received_at),
            "day": received_day(email.received_at, settings.tz, fallback=today), "from": _place(email.sender_email), "ours": bool(domain) and fraud.domain_of(email.sender_email) == domain,
            "named": named, "text": text,
        })
    return sorted(found, key=lambda credit: credit["at"])


def _credit(bill: dict[str, Any], credits: list[dict[str, Any]], hold: dict[str, Any] | None, today: date) -> dict[str, Any] | None:
    """The credits that name a bill, and what would be left of it: said, never taken off, as CloseDesk can't tell
    whether they were used already."""
    if not bill["_number"]:
        return None
    mine: dict[str, dict[str, Any]] = {}
    for credit in credits:
        if bill["_number"] in credit["named"] and credit["email_id"] != bill["id"] and (
            credit["from"] == bill["_from"] or (credit["ours"] and (not links.one_senders(bill["invoice"]) or _vendor_named(bill, credit["text"])))
        ):
            mine[credit["number"] or credit["email_id"]] = credit
    if not mine:
        return None
    every = list(mine.values())
    numbers = [credit["number"] for credit in every if credit["number"]]
    name = f"Credit{'' if len(every) == 1 else 's'} {' and '.join(numbers)}".strip()
    plain = all(credit["amount"] and credit["currency"] == bill["currency"] and len(credit["named"]) == 1 for credit in every)
    total = round(sum(credit["amount"] or 0 for credit in every), 2)
    last = every[-1]
    after = hold is not None and last["day"].isoformat() > hold["day"]
    arrived = f", arrived {_day(last['day'], today)}" + (", after this hold" if after else "")
    if plain and bill["amount"] is not None and total <= bill["amount"]:
        mark = symbol_for(bill["currency"])
        left = fmt_money(round(bill["amount"] - total, 2), symbol=mark)
        line = f"{name}, {fmt_money(total, symbol=mark)}{' together' if len(every) > 1 else ''}{arrived}: {left} would be left"
        return {"numbers": numbers, "amount_label": fmt_money(total, symbol=mark), "left_label": left, "after_hold": after, "email_id": last["email_id"], "line": line}
    line = f"{name} name{'s' if len(every) == 1 else ''} this invoice{arrived}"
    return {"numbers": numbers, "amount_label": "", "left_label": "", "after_hold": after, "email_id": last["email_id"], "line": line}


# --- A hold that names no bill here ------------------------------------------------------------------------------


def _asked(store: Store, asks: list[tuple[Note, Said, list[dict[str, Any]]]], bills: list[dict[str, Any]], today: date) -> list[dict[str, Any]]:
    """"Which bill is this about?": the holds that fit no bill, or several, the newest first, each with the bills it may
    mean. Not one from long ago, one marked done, one that only speaks of a dispute, or one about a bill dealt with."""
    out = []
    done: set[str] | None = None
    for note, said, about in reversed(asks):
        if note.done or (today - note.day).days > ASK_DAYS:
            continue
        if _not_a_bills(said):
            continue
        offered = about or [bill for bill in bills if _vendor_named(bill, note.text) or (bill["amount"] is not None and bill["amount"] in _fields(note.text, today).amounts)]
        numbers = set() if about else _unknown_number(said.words, today) or _another_invoice(note.text, [], today)
        if numbers:
            if done is None:
                done = {links.number_key(number) for number in store.done_invoice_numbers()}
            if numbers & done:
                continue
            offered = [bill for bill in offered if not bill["_number"]]  # the others have a number, and it isn't this one
        elif not offered and not _ABOUT_PAYING.search(f"{note.subject}\n{said.words}"):
            continue
        offered = [bill for bill in offered if any(bill is one for one in bills)]
        out.append({
            "id": note.id, "who": note.who, "day": note.day.isoformat(), "day_label": _day(note.day, today), "words": said.words, "line": f'{note.who}, {_day(note.day, today)}: "{_quoted(said.words, 300)}"',
            "bills": [{"id": bill["id"], "key": bill["key"], "label": bill["label"]} for bill in _one_of_each(offered)[:3]],
        })
    return out


def _not_a_bills(said: Said) -> bool:
    """Whether it asks for no bill to be held: its only word of a hold is that something is disputed, or it is about a
    check that is written already ("void check 10502 and stop payment on it")."""
    return bool(_WRITTEN_CHECK.search(said.words)) or {match.group(0).lower() for match in HOLD.finditer(normalize_text(said.words)[:1000])} <= {"dispute", "disputed", "disputing"}


# "I put it on hold and asked them for a credit": done, by the one who writes.
_HELD_ALREADY = re.compile(r"\b(?:i|we)(?:'ve|\s+have|\s+already)?\b[^.?!\n]{0,80}?\b(?:put|placed|got|have)\b[^.?!\n]{0,40}\bon\s+hold\b", _I)


def holds_asked(subject: str, body: str, numbers: list[str] = ()) -> list[tuple[str, str]]:
    """What an email asks to hold: each invoice's number ("" when it gives none) and the sentence. ``numbers`` are the
    invoice numbers read in it."""
    found: dict[str, tuple[str, str]] = {}
    for said in read(subject, body or ""):
        if said.kind != "hold" or _not_a_bills(said):
            continue
        if _HELD_ALREADY.search(said.words) and not re.search(r"\byou\b[^.?!\n]{0,30}\b(?:put|hold|keep)\b|\bplease\b", said.words, _I):
            continue
        written = links._numbers_written(_unlabelled(said.words))
        named = [number for number in numbers if links.number_key(number) in written] or [
            token for token in _numbers_beside(said.words, []) if len(re.sub(r"\D", "", token)) >= 4 and not re.fullmatch(r"20[2-4]\d", token)
        ]
        if not named and not _ABOUT_PAYING.search(f"{subject}\n{said.words}"):
            continue  # "Please hold this Thursday for the close meeting."
        for number in named or ([numbers[0]] if len(numbers) == 1 else [""]):
            found.setdefault(links.number_key(number), (number, said.words))
    if len(found) > 1:
        found.pop("", None)  # "Don't pay RC-2207. Hold it until we hear back." is one
    return list(found.values())


def _one_of_each(bills: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return list({_same(bill): bill for bill in reversed(bills)}.values())[::-1]


# --- Asking for an OK --------------------------------------------------------------------------------------------


def ask_draft(bill: dict[str, Any]) -> str:
    """A mail to ask a colleague for an OK, opened in the mail app: with what is known of the bill, and nothing of
    where to pay it. The user picks whom it goes to."""
    name = bill["invoice"] or "this bill"
    facts = [("Vendor", bill["vendor"]), ("Invoice", bill["invoice"]), ("Amount", bill["amount_label"]), ("Due", bill["due_label"]), ("PO", bill["po"]), ("About", bill["subject"])]
    known = "\n".join(f"{label}: {value}" for label, value in facts if value)
    subject = "OK to pay? " + ", ".join(part for part in (bill["invoice"], bill["vendor"], bill["amount_label"]) if part)
    reply = f'A reply with "OK to pay {name}", or "Hold {name}" and why, is enough.' if bill["invoice"] else 'A reply with "OK to pay", or "Hold this" and why, is enough.'
    body = f"Hi,\n\nIs this one OK to pay?\n\n{known}\n\n{reply}\n\nThanks\n"
    return f"mailto:?subject={quote(subject)}&body={quote(body.replace(chr(10), chr(13) + chr(10)))}"


def said_in(store: Store, settings: Settings, email: Any) -> list[str]:
    """The sentences of one email that were read as an OK or a hold, to be marked in it: none of mail that doesn't
    count."""
    if fraud.attachments_locked(email) or not (domain := home(store, settings)) or fraud.domain_of(email.sender_email) != domain:
        return []
    if not _counts({"flags": email.flags, "reply_to": email.reply_to}, domain):
        return []
    return [said.words for said in read(email.subject, email.body_text or "") if said.words in (email.body_text or "")]


def with_said(body: str | None, said: list[str]) -> list[tuple[str, int]]:
    """A message in pieces, for the page to mark the sentences ``said_in`` gives: 0 for the rest, 1 for the first."""
    body, out, at = body or "", [], 0
    for words in said:
        start = body.find(words, at)
        if start >= 0:
            out += [(body[at:start], 0), (words, 1 if not any(n for _part, n in out) else 2)]
            at = start + len(words)
    return [*out, (body[at:], 0)]
