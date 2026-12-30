"""Ask CloseDesk's answers to what Bills to pay says beside the days and amounts: "what is on hold?", "who approved
SE-2201?", "which bills have no OK?", "how much retainage are we holding?", "which pay apps don't match?", "is any bill
higher than usual?".

Nothing is worked out here: the bills, their holds and OKs, the sums and the retainage are the page's own
(``bills.board``), so the two can't differ. Mail held as possible payment fraud is counted, never told."""

from __future__ import annotations

import dataclasses
import difflib
import re
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from controller_inbox import asked, bills, fraud, money, pay_word, payapp
from controller_inbox.config import Settings
from controller_inbox.clock import day_words, parse_stamp
from controller_inbox.models import DocumentType, EmailRecord
from controller_inbox.patterns import plain_letters, when_used
from controller_inbox.store import Store, invoice_key

_I = re.IGNORECASE
_A_BILL = r"(?:bills?|invoices?|payments?|pay(?:ment)? app(?:lication)?s?)"
_RETAINAGE = when_used(r"\bretainage\b", _I)
# Asked of all pay apps, not of what the open email says: "how much retainage are we holding?".
_OF_ALL = when_used(r"\b(?:we|we['’]re|us|our|all|total|every|each|subs?|subcontractors?|vendors?|held|holding|withheld|withholding)\b", _I)
_HOLD = when_used(
    rf"\bon[- ]hold\b|\b(?:any|which|what|open|all|the|our|payment)\s+holds\b|\b{_A_BILL}\b[^?.!\n]{{0,60}}\bheld\b(?!\s+back)|"
    rf"\bheld\s+{_A_BILL}\b|\bwho\b[^?.!\n]{{0,40}}\b(?:hold|held)\b|\bholding\s+(?:up\s+)?(?:any\s+|the\s+|which\s+)?{_A_BILL}\b|"
    r"\bwhy\b[^?.!\n]{0,60}\bheld\b(?!\s+back)|\b(?:anything|what(?:['’]?s)?|e-?mails?|mail)\s+(?:(?:is|are|being)\s+)?held\b(?!\s+back)|\bheld\s+(?:e-?mails?|mail)\b",
    _I,
)
# "Which bills are not on hold?", "bills without a hold", "all but those on hold". Not "I'm not sure which are on hold".
_NOT_HOLD = when_used(
    r"(?:\bnot|\bno\s+longer|n['’]t|\b(?:is|are|was|were)nt)\s+(?:(?:currently|being|yet|now|still|already|actually|put|placed|all|the|ones|those)\s+){0,3}(?:on[- ]hold\b|held\b(?!\s+back))|"
    r"\b(?:no|without(?:\s+(?:an?|any))?)\s+(?:payment\s+)?holds?\b(?!\s+back)|"
    r"\b(?:except|excluding|besides|other\s+than|apart\s+from|but\s+not|but|minus|leaving\s+out|not\s+counting)\s+(?:(?:for|the|those|these|ones|bills|invoices|that|which|are|is|any|what|what['’]s)\s+){0,5}(?:on[- ]hold\b|held\b(?!\s+back))",
    _I,
)
_NO_OK = when_used(
    rf"\b(?:no|without(?: an?)?|needs? an|need an|missing an?|waiting (?:for|on) an)\s+ok(?:ay)?\b(?!\s+to\s+(?!pay))|\b{_A_BILL}\b[^?.!\n]{{0,40}}(?:\bnot\b|n['’]t\b)[^?.!\n]{{0,20}}\b(?:approved|ok(?:ay)?(?:['’]?e?d)?)\b|"
    rf"\bunapproved\s+{_A_BILL}\b|^\W*(?:and\s+)?(?:what|which|anything|everything|all)\b[^?.!\n]{{0,40}}(?:\bnot\b|n['’]t\b)[^?.!\n]{{0,20}}\b(?:approved|ok(?:ay)?['’]?e?d)\b",
    _I,
)
# "Which bills are not from Summit?", "all bills except Summit and Harbor's": whose are left out.
_BUT_FROM = when_used(
    rf"\b(?:{_A_BILL}|owe|owed|payables?|AP|overdue|past\s+due|due|(?:on\s+)?hold|holds)\b[^?.!\n]{{0,60}}?(?P<out>(?:\bnot|n['’]t)\s+(?:from|sent\s+by)\s+|\b(?:except|exept|excpet|excluding|besides|other\s+than|apart\s+from|but\s+not|leaving\s+out|not\s+counting|not\s+including|without\s+counting|aside\s+from|(?<=everyone )but|(?<=everybody )but)\s+(?:(?:for|from|the|those|ones|bills|invoices|what\s+we\s+owe)\s+){{0,4}})"
    r"(?P<who>[^?!\n]{2,80})",
    _I,
)
_OK = when_used(
    r"\b(?:ok(?:ay)?|good|cleared|approved|fine|safe)\s+to\s+(?:be\s+)?pa(?:y|id)\b|\b(?:ok(?:ay)?['’]?e?d)\b|\b(?:an?|any|whose|the)\s+ok(?:ay)?\b|\bapproved\s+(?:bills|invoices)\b|\b(?:said|gave|says)\s+(?:it['’]?s\s+)?(?:the\s+)?ok(?:ay)?\b|"
    r"\b(?:who|has|have|did|was|were|is|are|which|what)\b[^?.!\n]{0,80}\bapproved?\b|(?<!what\s)(?<!\bbills\s)\bcan\s+(?:i|we)\s+pay\b",
    _I,
)
_APPROVE_NEXT = when_used(r"\b(?:need|needs|waiting|have|has|want|wants|should|must|can|to)\s+(?:(?:i|we|you|to|for|be|my|your|me)\s+)*approved?\b", _I)  # "what do I have to approve?"
_DONT_MATCH = when_used(
    r"\bmismatch\w*|\b(?:match|matches|matched|add(?:s|ed)? up|agree|agrees|tie|ties|tie out|wrong|right|correct|incorrect|errors?|mistakes?|problems?|off)\b", _I
)
_PAY_APP = when_used(r"\b(?:pay(?:ment)?\s+app(?:lication)?s?)\b\.?\s*(?:(?:no\.?|number|#)\s*)?(\d{1,3})?(?![\d-])", _I)
_NOT = when_used(r"\b\w+n['’]t\b", _I)  # "haven't", "don't"
_POINTS = when_used(r"\b(?:this|it|that)\b", _I)
# What is left of such a question once these are out is whose bill it asks about.
_SAID = set(
    """hold holds holding held ok okay okayed ok'd ok’d oked okd okays approve approves approved approval unapproved good cleared clear fine safe pay pays paid paying payment
    retainage withheld withholding subcontractor subcontractors sub subs match matche matches matched mismatch mismatche mismatches add adds agree tie wrong right correct incorrect
    duplicate duplicated copy copie twice double billed error mistake problem off figure number total put say said gave give why reason currently still already yet everyone everybody anybody somebody someone nobody colleague any
    ready subs contract job jobs across newest each every line back owe keep keeping kept waiting without missing except excluding besides other apart longer placed""".split()
)
MOST = 12  # bills an answer lists


def _away(row: dict[str, Any]) -> str:
    return f" (put away until {row['later']})" if row.get("later") else ""


def drawn_on(rows: list[dict[str, Any]]) -> list[str]:
    """The colleagues' emails that ``rows`` quote."""
    return [one["email_id"] for row in rows for one in (row.get("hold"), row.get("ok"), row.get("credit")) if one and one.get("email_id")]


@dataclass
class Stands:
    """What Bills to pay says of the bills a question asks about: ``rows``, the page's own, or for retainage its rows by
    contract. ``named``: it asks about these bills alone, however they stand."""

    kind: str  # "hold", "not_hold", "ok", "no_ok", "check", "copy", "retainage", "unusual", or "but": it only leaves vendors out
    rows: list[dict[str, Any]]
    named: bool
    board: dict[str, Any]
    said: str = ""  # "due this week", when it asks only for those
    but: str = ""  # "not from Summit"
    checks: dict[str, list[str]] = field(default_factory=dict)  # by email, what comparing its pay app says
    written: list[dict[str, Any]] = field(default_factory=list)  # for "ok" with none: bills a colleague wrote about
    what: str = ""  # for "unusual": its own "not what they usually charge", and whom it names
    lines: list[str] = field(default_factory=list)  # for "unusual": the answer, each bill's email as {its id}
    compared: list[str] = field(default_factory=list)  # for "unusual": the emails of the earlier bills
    wrote: dict[str, list[dict[str, Any]]] = field(default_factory=dict)  # what reads as an approval and isn't counted as an OK (pay_word.approvals)

    def wrote_of(self, row: dict[str, Any]) -> list[dict[str, Any]]:
        """The latest approvals written of a bill, and what was written of it since, when that may take them back."""
        found = self.wrote.get(f"{row['id']}|{row['key']}", [])[-2:]
        since = row.get("wrote")
        return found + [since] if found and since and since["email_id"] not in {one["email_id"] for one in found} and row["said"][-1]["email_id"] == since["email_id"] else found

    @property
    def ids(self) -> list[str]:
        """The emails the answer draws on: the bills', then those that say to hold or pay them."""
        shown = self.rows[:MOST]
        words = [one["email_id"] for row in shown for one in (row.get("hold"), row.get("ok")) if one and one["email_id"]]
        words += [one["email_id"] for row in shown for one in self.wrote_of(row)] if self.wrote else []
        words += [one["email_id"] for row in self.written[:MOST] for one in self.wrote_of(row) or [row["wrote"]] if one["email_id"]]
        return list(dict.fromkeys([*(row["id"] for row in shown), *words]))[: MOST + 1]

    @property
    def drew_on(self) -> list[str]:
        """Every email whose words the answer quotes, also those of a long list that have no number."""
        wrote = [one["email_id"] for row in (*self.rows, *self.written) for one in [*self.wrote_of(row), row.get("wrote")] if one and one["email_id"]] if self.kind in ("ok", "no_ok") else []
        return list(dict.fromkeys([*self.ids, *drawn_on(self.rows), *self.compared, *wrote]))


# "Any duplicate invoices?", "did we get any bill twice?"
# Not "did we pay any invoice twice?": what was paid isn't known.
_COPIES = when_used(rf"^(?![^?.!\n]*\b(?:pay|paid|payments?)\b(?!\s+app))[^?.!\n]*?(?:\b(?:duplicates?|duplicated|double[- ]billed|billed\s+twice)\b(?=[^?.!\n]*\b{_A_BILL}\b)|\b{_A_BILL}\b[^?.!\n]{{0,40}}\b(?:duplicates?|duplicated|twice)\b)|^\W*(?:any|are\s+there\s+any|show(?:\s+me)?(?:\s+the)?|find)?\s*duplicates\W*$", _I)


# "Is any bill higher than usual?", "which bills are not what they usually charge?": the notes of Bills to pay (usual.py).
_WORDS = r"(?:[\w'’&.-]+\s+)"
_USUAL = r"(?:usual(?:ly)?|normal(?:ly)?|typical(?:ly)?)\b"
_NEG = r"(?:\bnot|n['’]t|\b(?:is|are|do|does)nt)\s+"
_CHARGE = r"(?:charge[sd]?|bill(?:s|ed)?|invoiced?|ask|costs?)"
_MORE = r"(?:more|higher|bigger|larger|greater|steeper|pricier|costlier|dearer)"
_LESS = r"(?:less|lower|smaller|cheaper)"
_NOT_SIZE = r"(?:bills|invoices|often|frequent\w*|time|days|recent\w*|likely)\b"  # "more bills than usual"
_UNUSUAL = when_used(r"\b(?:unusual|abnormal|atypical)(?:ly)?\b|\bout\s+of\s+the\s+(?:ordinary|usual|norm)\b", _I)
_ABOVE = when_used(
    rf"\b{_MORE}\s+(?!{_NOT_SIZE})(?:(?!{_NOT_SIZE}){_WORDS}){{0,4}}?than\s+{_WORDS}{{0,5}}?{_USUAL}|\b(?:above|over|beyond)\s+(?!all\b){_WORDS}{{0,4}}?{_USUAL}|"
    r"\b(?:unusual|abnormal)ly\s+(?:high|large|big|expensive|steep)\b", _I)
_BELOW = when_used(
    rf"\b{_LESS}\s+(?!{_NOT_SIZE})(?:(?!{_NOT_SIZE}){_WORDS}){{0,4}}?than\s+{_WORDS}{{0,5}}?{_USUAL}|\b(?:below|under)\s+{_WORDS}{{0,4}}?{_USUAL}|"
    r"\b(?:unusual|abnormal)ly\s+(?:low|small|cheap)\b", _I)
_NOT_AS_USUAL = when_used(
    rf"{_NEG}(?:(?:for|at|as|in|like|within|looking|look|quite|really|exactly|all)\s+){{0,2}}(?:(?:the|their|its|a|an|as|his|her|our)\s+)?(?:usual|normal|typical)\b|"
    rf"(?:{_NEG}|\bdiffer(?:s|ent|ing)?\s+(?:from|to|than)\s+|\bunlike\s+){_WORDS}{{0,3}}?what\s+{_WORDS}{{1,5}}?{_USUAL}\s+{_CHARGE}\b|"
    r"\bdiffer(?:s|ent|ing)?\s+(?:from|to|than)\s+(?:the\s+)?(?:usual|normal)\b|\boutside\s+(?:the\s+|their\s+)?(?:usual|normal|typical)\s+(?:range|amounts?)\b", _I)
_NOT_MORE = when_used(rf"(?:{_NEG}|\bno\s+)(?:{_MORE}|{_LESS}|unusual|abnormal|atypical|out\s+of)\b", _I)
_IS_IT_USUAL = when_used(
    rf"^\W*(?:(?:and|so|ok|okay)\W+)*(?:is|are|does|do|was|were)\b[^?.!\n]{{0,100}}?(?:\b(?:what|as\s+much\s+as)\s+{_WORDS}{{1,5}}?{_USUAL}\s+{_CHARGE}\b|\b{_USUAL}\s+{_CHARGE}\s+(?:us\s+)?(?:this|that|so)\s+much\b|"
    rf"\b(?:as\s+)?(?:usual|normal|typical)(?:\s+(?:amounts?|sums?|totals?|price|size|range|for\s+(?:them|{_WORDS}{{0,2}}[\w'’&.-]+)|this\s+(?:week|month)|today|now)){{0,3}}\W*$)", _I)
# What makes it a question about bills: it says so, or it is about "this" and a sum.
_BILL_ASKED = when_used(
    rf"\b(?:bills?|invoices?|billed|billing|invoiced|invoicing)\b|\b(?:did|has|have|is|are|do|does)\b[^?.!\n]{{0,60}}\bcharg(?:e|es|ed|ing)\b|\b{_USUAL}\s+charges?\b|\b[a-z]{{1,6}}-?\d{{3,}}\b", _I)
_THIS_SUM = when_used(rf"^\W*(?:(?:and|so|ok|okay)\W+)*(?:is|are)\s+(?:any\s+of\s+|some\s+of\s+)?(?:this|that|it|they|these|those|them)\b[^?.!\n]{{0,60}}?\b(?:{_MORE}|{_LESS}|above|over|below|under|amounts?|sums?|totals?|price)\b", _I)
# The bill that is open, or those of the last answer.
_OF_THIS = when_used(
    r"\b(?:this|that|these|those)\s+(?:bills?|invoices?|ones?|amounts?|sum|much|charge|total|price|vendor)\b|\b(?:of|about|with|on)\s+(?:this|that|it|them|those|these)\b(?!\s+(?:week|month|quarter|year)\b)|"
    r"^\W*(?:(?:and|so|ok|okay)\W+)*(?:is|are|isn['’]?t|aren['’]?t|do|does|did|has|have)\s+(?:this|that|it|they|these|those)\b(?!\s+(?:week|month|quarter|year)\b)", _I)
# Whether it is real, its bank details, mail, the calendar, a table or a file, what we bill others, a day, a count: asked elsewhere.
_NOT_A_SUM = when_used(
    r"\b(?:fraud\w*|scams?|scammers?|suspicious\w*|suspect\w*|phish\w*|spoof\w*|fake\w*|legit\w*|genuine|real|trust\w*|safe|hacked|fishy|sketchy|shady|spam|verify|"
    r"accounts?|accts?|bank\w*|routing|wires?|ach|iban|address(?:es)?|phone|numbers?|remit\w*|senders?|requests?|wording|activity|"
    r"e-?mails?|mail|messages?|thanks|calendars?|meetings?|appointments?|events?|spreadsheets?|workbooks?|worksheets?|sheets?|tables?|tabs?|rows?|columns?|cells?|items?|files?|attachments?|attached|pdfs?|documents?|reports?|"
    r"statements?|ledgers?|gl|journals?|trial|age?ing|schedules?|budget\w*|variances?|forecasts?|expenses?|payroll|payments?|paid|did\s+(?:we|i)|spen[dt]|spending|receipts?|refunds?|deposits?|tax(?:es)?|sales|revenue|"
    r"customers?|clients?|receivables?|a/?r|owes?\s+us|we\s+(?:sent|bill|billed|invoice|invoiced|charge|charged)|quotes?|estimates?|proposals?|contracts?|orders?|pos?|memos?|remittances?|"
    r"terms|dates?|days?|late|later|earlier|sooner|often|quantit\w+|hours?|hourly|rates?|units?|how\s+often|number\s+of|why|when|draft|reply|respond|write)\b|"
    r"\band\s+(?:also\s+)?(?:what|which|who|how|is|are|do|does|did)\b", _I)  # two questions in one
_THE_ONE = when_used(r"\bthe\s+(?:bill|invoice|amount|sum|total)\b(?!\s+(?:from|for|of|by)\b)", _I)  # with one open
_USUAL_SAYS = set(
    """unusual unusually usual usually normal normally typical typically ordinary norm abnormal abnormally atypical range high higher large larger big bigger great greater steep steeper pricier costlier dearer expensive
    low lower small smaller cheap cheaper more less much above below under over beyond outside unlike charge charges charged charging cost costs price ask bill billed billing invoice invoiced differ different differs differing
    look looks looking seem well way far lot bit little quite really exactly amount sum total size vendor supplier sub anyone anybody someone somebody anything something everything lately recently new come came arrive arrived received
    week month quarter today due overdue late january february march april may june july august september october november december""".split()
)


def _asks_unusual(question: str) -> bool:
    if len(question) > 300 or _NOT_A_SUM.search(question) or _NOT_MORE.search(question) or asked.on_a_document(question):
        return False
    if not (_UNUSUAL.search(question) or _ABOVE.search(question) or _BELOW.search(question) or _NOT_AS_USUAL.search(question) or _IS_IT_USUAL.search(question)):
        return False
    return bool(_BILL_ASKED.search(question) or _THIS_SUM.search(question))


# "Is change order 4 approved?", "has CO #5 been approved?": a change order is not a bill, and Bills to pay has nothing on it.
_CHANGE_ORDER = when_used(r"\bchange\s+orders?\b|\bC\.?O\.?\s*#\s*\d", _I)


def kind_of(question: str) -> str:
    """What a question asks of Bills to pay; "" when it asks nothing of the kind."""
    if _CHANGE_ORDER.search(question) and not re.search(rf"\b(?:{_A_BILL}|pay(?:ing)?|paid|owe[ds]?|owing|unpaid|due|hold)\b", question, _I):
        return ""
    if _RETAINAGE.search(question):
        return "retainage"
    if _NOT_HOLD.search(question):
        rest = _NOT_HOLD.sub(" ", question)  # "approved but not on hold": what is approved
        return "no_ok" if _NO_OK.search(rest) else "ok" if (_OK.search(rest) or re.search(r"\bapproved\b", rest, _I)) and not _APPROVE_NEXT.search(rest) else "not_hold"
    if _HOLD.search(question):
        return "hold"
    if _COPIES.search(question):
        return "copy"
    if _PAY_APP.search(question) and _DONT_MATCH.search(question):
        return "check"
    if _NO_OK.search(question):
        return "no_ok"
    if _OK.search(question) and not _APPROVE_NEXT.search(question):
        return "ok"
    return "unusual" if _asks_unusual(question) else ""


def _own_words(row: dict[str, Any]) -> str:
    from controller_inbox.assistant import _spaced

    people = [one["who"] for one in (row.get("hold"), row.get("ok"), row.get("wrote")) if one]
    return _spaced(" ".join(str(row.get(key) or "") for key in ("vendor", "who", "billed_to", "contract", "invoice", "po_label", "file")) + " " + " ".join(people))


def _named(store: Store, rows: list[dict[str, Any]], question: str) -> tuple[list[dict[str, Any]], bool] | None:
    """The rows a question names by number, pay app, vendor or who wrote about them, and whether it names any; None
    when it names what none of them is."""
    from controller_inbox.assistant import _has_term, _is_about, _names_mail

    app = next((match[1] for match in _PAY_APP.finditer(question) if match[1]), "")
    terms = [term for term in _names_mail(_NOT.sub(" ", _PAY_APP.sub(" ", question))) if term not in _SAID]
    if app:
        rows = [row for row in rows if row["pay_app"] == f"Pay app {int(app)}"]
    numbers = {invoice_key(term) for term in terms if any(ch.isdigit() for ch in term)}
    if by_number := [row for row in rows if row.get("invoice") and invoice_key(row["invoice"]) in numbers]:
        return by_number, True  # "did Mike approve SE-2201?": that one, whoever wrote about it
    if terms:
        about = [row for row in rows if all(_has_term(_own_words(row), term) for term in terms)]
        if not about:
            emails = store.get_emails(list({row["id"] for row in rows}))
            about = [row for row in rows if row["id"] in emails and _is_about(emails[row["id"]], terms)]
        rows = about
    if (terms or app) and not rows:
        return None
    return rows, bool(terms or app)


_PAY_APP_NAMED = when_used(r"\bpay(?:ment)?\s+app(?:lication)?\.?\s*(?:(?:no\.?|number|#)\s*)?\d{1,3}\b", _I)


def _is_left_out(row: dict[str, Any], terms: list[str]) -> bool:
    """Whether ``terms`` name the vendor of ``row``, or that bill by its number: "excluding SE-2201", "except pay app 3"."""
    from controller_inbox.assistant import _has_term, _spaced

    if _PAY_APP_NAMED.fullmatch(terms[0]):
        return bool(row.get("pay_app")) and re.findall(r"\d+", row["pay_app"])[:1] == re.findall(r"\d+", terms[0])
    if any(ch.isdigit() for ch in "".join(terms)) and row.get("invoice") and invoice_key(row["invoice"]) == invoice_key("".join(terms)):
        return True
    return all(_has_term(_spaced(f"{row.get('vendor') or ''} {row.get('who') or ''}"), term) for term in terms)


def _left_out(question: str) -> tuple[str, list[list[str]], str]:
    """The question without the vendors it leaves out, the words of each of them, and how to say it."""
    from controller_inbox import asked
    from controller_inbox.assistant import _names_mail

    if not (match := _BUT_FROM.search(question)) or _NOT_HOLD.search(question[match.start("out") :][:60]):
        return question, [], ""
    who = asked.without_amount(asked.without_due(match["who"]))
    who = re.split(r"\s+(?:that|which|are|is|have|has|on hold|over|under|due|with|without)\b", who, maxsplit=1, flags=_I)[0].strip(" .,?!")
    names = [(name.strip(), terms) for name in re.split(r"\s*,\s*(?:(?:or|and|nor)\s+)?|\s+(?:or|and|nor)\s+", who) if (terms := _PAY_APP_NAMED.findall(name) or [term for term in _names_mail(name) if term not in _SAID])]
    if not names:
        return question, [], ""
    rest = question[: match.start("out")] + " " + question[match.start("who") :].replace(who, " ", 1)
    said = " or ".join(re.sub(r"['’]s?$", "", name) for name, _terms in names)
    bills_alone = all(any(ch.isdigit() for ch in name) for name, _terms in names)  # "excluding pay app 3"
    return rest, [terms for _name, terms in names], f"not {said}" if bills_alone else f"not from {said}"


_DID_THEY_OK = when_used(
    r"\W*(?:did|has|have)\s+(?!(?:i|we|you|they|he|she|it)\b)\w[\w.'-]*(?:\s+\w[\w.'-]*)?\s+(?:approved?|ok(?:'?e?d|ay(?:ed)?)?|sign(?:ed)?(?:\s+off)?(?:\s+on)?)\s+(?:the\s+)?(?P<what>[^?.!]{2,60})", _I)


def look(store: Store, settings: Settings, question: str, today: date, *, about: list[str] | None = None, on_screen: EmailRecord | None = None, window=None, limit=None) -> Stands | None:
    """What Bills to pay says for a question about holds, OKs, retainage or pay apps that don't match; None when it
    asks none of it, or about something the page doesn't have (the mail is searched for that). ``about``: the emails
    of the last answer, when the question goes on about them; ``on_screen``: the email that is open."""
    # "Did Mike approve Summit?": whether Summit's bills have an OK. The answer says whose.
    if (who := _DID_THEY_OK.match(question)) and of_vendor(_every_bill(store, settings, today), _asked_terms(_PAY_APP.sub(" ", who["what"]))):
        question = f"has {who['what']} been approved?"
    question, away, but = _left_out(question)
    kind = kind_of(question) or ("but" if away and not about else "")
    if not kind:
        return None
    if kind == "unusual":
        return _unusual(store, settings, question, today, about=about, on_screen=on_screen, window=window, limit=limit, away=away, but=but)
    from controller_inbox.assistant import _found_in, on_screen_question
    from controller_inbox.fraud import attachments_locked

    if on_screen is not None and attachments_locked(on_screen):
        if on_screen_question(question):
            return None  # answered as every question about a held email is
        on_screen = None
    if kind == "copy" and (on_screen is not None and on_screen_question(question) or any(ch.isdigit() for ch in question)):
        return None  # "is this a duplicate?": the email says so itself
    points = on_screen is not None and (on_screen_question(question) or bool(_POINTS.search(question)))
    if kind == "retainage" and not about and on_screen is not None and (points or (_found_in(on_screen, ["retainage"]) and not _OF_ALL.search(question))):
        return None  # what the open email says of it
    if points and not about:
        about = [on_screen.id]
    board = bills.board(store, settings, today, also=on_screen if points else None)
    rows = board["retainage"]["rows"] if kind == "retainage" else [*(bill for group in board["groups"] for bill in group["bills"]), *board["extra"]]
    if about:
        ids = set(about)
        # The open email may be the colleague's that says to hold it, too.
        rows = [row for row in rows if row["id"] in ids or any(one["email_id"] in ids for one in row.get("said", []))]
        if not rows:
            return None
    if away:
        rows = [row for row in rows if not any(_is_left_out(row, terms) for terms in away)]
    found = _named(store, rows, question) if not (about and points) else (rows, True)
    if found is None:
        return None
    rows, named = found
    named = named or bool(about)
    if kind == "retainage":
        return Stands(kind, rows, named, board) if rows or not named and _OF_ALL.search(question) else None
    asks_which = not named or bool(re.search(r"\b(?:which|what|any|all|list|show|how (?:much|many))\b", question, _I))
    if window is not None:
        rows = [row for row in rows if (window.holds(date.fromisoformat(row["due"])) if row["due"] else window.undated)]
    if limit is not None:
        rows = [row for row in rows if row["amount"] is not None and limit.compares(row["currency"]) and limit.holds(row["amount"])]
    if kind == "check":
        rows = [row for row in rows if row["pay_app"]]
        if named and not rows:
            return None
    flagged = {email.id for email in store.get_emails(list({row["id"] for row in rows})).values() if "duplicate_invoice" in email.flags} if kind == "copy" else set()
    fits = {
        "copy": lambda row: row["note"].startswith("Another copy") or row["id"] in flagged,
        "hold": lambda row: bool(row["hold"]), "ok": lambda row: bool(row["ok"]), "check": lambda row: bool(row["check"]),
        "no_ok": lambda row: bills.is_owed(row) and not row["ok"] and not row["hold"], "not_hold": lambda row: bills.is_owed(row) and not row["hold"],
        "but": lambda row: bills.is_owed(row) or bool(row["hold"]),
    }[kind]
    wanted = [row for row in rows if fits(row) and not (kind == "ok" and row["hold"] and _NOT_HOLD.search(question))]
    approved = pay_word.approvals(store, settings, rows, board, today) if kind in ("ok", "no_ok") else {}
    written = [row for row in rows if row.get("wrote") or f"{row['id']}|{row['key']}" in approved] if kind == "ok" and not wanted else []
    if (asks_which or kind == "copy") and (wanted or not named or kind == "copy"):
        rows, named = wanted, False
    if kind != "copy":  # a bill that came twice is one bill: its copy isn't a second one on hold, or with an OK
        listed = {row["id"] for row in rows if row["counted"]}
        rows = [row for row in rows if row["counted"] or (row.get("copy") or {}).get("id") not in listed]
    out = Stands(kind, sorted(rows, key=lambda row: row["due"] or "9999"), named, board)
    out.said = " and ".join(part.said for part in (limit, window) if part is not None)
    out.but = but
    out.written, out.wrote = written, approved
    if kind == "check" and named:
        for email in store.get_emails(out.ids).values():
            cards = payapp.view(store, settings, email)
            out.checks[email.id] = [f"{card['title']}: {said}" if len(cards) > 1 else said for card in cards for said in [card["trouble"], *(check["text"] for check in card["checks"])] if said]
    return out


def answer(note: str, stands: Stands, numbers: dict[str, int], *, for_model: bool = False) -> str:
    """The answer with no model, and what a model is told the page says."""
    if stands.kind == "retainage":
        return _retainage(note, stands, numbers)
    if stands.kind == "unusual":
        return _unusual_answer(note, stands, numbers, for_model=for_model)
    from controller_inbox.assistant import _bill_line

    rows, one = stands.rows, len(stands.rows) == 1
    those = "This bill" if one else f"These {len(rows)} bills"
    fell = "".join(f" and {said}" for said in (stands.said, stands.but) if said)
    # "has an OK and is due this week", "is on hold and due this week"
    also_is = "".join(f" and {'is' if one or not rows else 'are'} {said}" for said in (stands.said, stands.but) if said)
    lines: list[str] = []

    def quoted(one: dict[str, Any]) -> str:
        return one["line"] + (f" [{numbers[one['email_id']]}]" if one["email_id"] in numbers else "")

    def listed(head: str, some: list[dict[str, Any]]) -> None:
        if some:
            head = head.strip()
            lines.append(head)
            for row in some:
                lines.append(_bill_line(row, numbers))
                lines.extend(f"  - {quoted(one)}" for one in (stands.wrote_of(row) if stands.kind in ("ok", "no_ok") and not row["hold"] and not row["ok"] else []))

    if stands.named:
        shown = rows[:MOST]
        if stands.kind == "check":
            for row in shown:
                listed(f"{note} What Bills to pay says of it:" if not lines else "And:", [row])
                lines += [f"- {said}" for said in stands.checks.get(row["id"], [])]
        else:
            held = [row for row in shown if row["hold"]]
            fine = [row for row in shown if not row["hold"] and row["ok"]]
            rest = [row for row in shown if not row["hold"] and not row["ok"]]
            word = lambda some: f"{'This bill is' if len(some) == 1 else 'These bills are'}"  # noqa: E731
            listed(f"{note} {word(held)} on hold:", held)
            if stands.kind in ("hold", "not_hold"):
                listed(f"{note if not lines else ''} {word(fine + rest)} not on hold:".strip(), fine + rest)
            else:
                listed(f"{note if not lines else ''} {'This bill has' if len(fine) == 1 else 'These bills have'} an OK:".strip(), fine)
                for some in ([row for row in rest if stands.wrote_of(row)], [row for row in rest if not stands.wrote_of(row)]):
                    this = "this bill" if len(some) == 1 else "these bills"
                    # "Grady 1177 is approved, my fault for sitting on it" isn't counted as an OK, but it was written.
                    listed(f"{note if not lines else ''} CloseDesk didn't find an OK " + (f"it can count for {this}, but a colleague wrote:" if some and stands.wrote_of(some[0]) else f"in your mail, or noted by you, for {this}:"), some)
    else:
        some, none = {
            "but": (f"{those} {'is' if one else 'are'} {fell[5:]}:", f"No bill to pay is {fell[5:]}."),
            "copy": (f"{'This may be a copy' if one else f'These {len(rows)} may be copies'} of a bill that came before{fell}:", f"No bill in Bills to pay was found to be a copy of another{fell}."),
            "hold": (f"{those} {'is' if one else 'are'} on hold{fell}:", f"No bill is on hold{fell}."),
            "not_hold": (f"{those} {'is' if one else 'are'} not on hold{fell}:", f"No bill to pay was found that is not on hold{fell}."),
            "ok": (f"{those} {'has' if one else 'have'} an OK{also_is}:", f"CloseDesk didn't find a bill that has an OK{also_is}, in your mail or noted by you."),
            "no_ok": (f"CloseDesk didn't find an OK yet for {'this bill' if one else f'these {len(rows)} bills'}{f', which {also_is[5:]}' if also_is else ''}:", f"No bill is still without an OK{fell}."),
            "check": (f"{'This pay app has' if one else f'These {len(rows)} pay apps have'} figures that don't match{also_is}:", f"No pay app has figures known not to match{fell}."),
        }[stands.kind]
        lines.append(f"{note} {some if rows else none}")
        if stands.kind == "ok" and not rows:
            # "Checked out, OK to pay it" isn't counted as an OK with more said beside it, but it was written.
            lines += [f"- **{row['vendor']}** · {' '.join(part for part in (row['invoice'], row['amount_label']) if part)}: {'; '.join(quoted(one).rstrip('.') for one in stands.wrote_of(row) or [row['wrote']])}{_away(row)}" for row in stands.written[:MOST]]
        for row in rows[:MOST]:
            lines += [_bill_line(row, numbers), *(f"  - {quoted(one)}" for one in (stands.wrote_of(row) if stands.kind == "no_ok" else []))]
        if len(rows) > MOST:
            lines.append(f"The first {MOST} are listed: Bills to pay, in the left menu, has them all.")
        waits = sum(bool(row["hold"]) for row in rows) if stands.kind == "but" else 0
        added = [row for row in rows if not row["hold"]] if waits else rows
        if len(added) > 1 and (sums := bills.totals(added)):
            lines.append(f"{f'Without the {waits} on hold, they' if waits else 'They'} add up to {' and '.join(sums)}.")
    if stands.kind == "hold" and not stands.named:
        if unread := sum(ask["unread"] for ask in stands.board["asks"]):
            lines.append(f"{'An email' if unread == 1 else f'{unread} emails'} from {'a colleague' if unread == 1 else 'colleagues'} couldn't be gone through: open {'it' if unread == 1 else 'them'} from Bills to pay to see whether a payment is to be held.")
        if asks := len(stands.board["asks"]) - unread:
            lines.append(f"{'A colleague' if asks == 1 else f'{asks} emails from colleagues'} also asked to hold a payment, and it isn't clear which bill is meant: choose it on Bills to pay.")
        if held := len(stands.board["held"]):
            lines.append(f"{held} email{' held as possible payment fraud is' if held == 1 else 's held as possible payment fraud are'} not among these: {fraud.left_out_advice(all(bill.get('said_fraud') for bill in stands.board['held']))}.")
    for vendor in dict.fromkeys(row["vendor"] for row in rows if row["warned"] and stands.kind != "retainage"):
        lines.append(f"An email that names {vendor}'s bill is held as possible payment fraud. Call {vendor} on a number you already have before paying.")
    if stands.kind in ("ok", "no_ok") and any(row["ok"] for row in rows):
        lines.append("An OK in an email isn't proof of who sent it: for a large payment, open the email and check.")
    if not for_model:
        lines.append("This is what Bills to pay, in the left menu, says.")
    return "\n".join(lines)


_CAME = when_used(r"\b(?:came|come|arrived?|received|got|get|sent)\b", _I)


def _whole(first: date, last: date, said: str) -> tuple[date, date]:
    """All of "this week" or "this month", which is read as what is left of it, or what is gone: a bill may be due then,
    or have come."""
    if said == "this week":
        monday = first - timedelta(days=first.weekday())
        return monday, monday + timedelta(days=6)
    if said not in ("this month", "this quarter", "this year"):
        return first, last
    begins = first.replace(day=1, month={"month": first.month, "quarter": (first.month - 1) // 3 * 3 + 1, "year": 1}[said[5:]])
    return begins, asked.month_end(begins.replace(month=begins.month + {"month": 0, "quarter": 2, "year": 11}[said[5:]]))


def _then(question: str, today: date, window) -> tuple[str, Any]:
    """The days a question about unusual bills keeps to, as "is due or came this week", and what holds a bill to them. A
    week named alone means both: the bill due in it and the one that came in it."""
    if window is not None:
        return f"is {window.said}", lambda row, _came: window.holds(date.fromisoformat(row["due"])) if row["due"] else window.undated
    if (named := asked.days(question, today)) is None:
        return "", None
    said = asked.said_together([part[2] for part in named.parts], "or")
    spans = [_whole(first, last, words) for first, last, words in named.parts]
    within = lambda day: any(first <= day <= last for first, last in spans)  # noqa: E731
    if _CAME.search(question):
        return f"came {said}", lambda _row, came: within(came)
    return f"is due or came {said}", lambda row, came: within(came) or bool(row["due"]) and within(date.fromisoformat(row["due"]))


def _unusual(store: Store, settings: Settings, question: str, today: date, *, about, on_screen, window, limit, away, but) -> Stands | None:
    """What usual.py says of the bills to pay a question asks about: those it has a note on, or of a vendor named or the
    open bill, how each compares; None when it is about none of them."""
    from controller_inbox import usual
    from controller_inbox.actions import received_day
    from controller_inbox.assistant import _names_mail
    from controller_inbox.fraud import attachments_locked

    this = bool(_OF_THIS.search(question) or on_screen is not None and _THE_ONE.search(question))
    if this and on_screen is not None and not about:
        if attachments_locked(on_screen):
            return None  # answered as every question about a held email is
        about = [on_screen.id]
    if this and not about:
        return None
    board = bills.board(store, settings, today, also=on_screen if this and on_screen is not None and not attachments_locked(on_screen) else None)
    rows = [bill for group in board["groups"] for bill in group["bills"]]
    held, named, who = board["held"], this, ""
    if this:
        rows, held = [row for row in [*rows, *board["extra"]] if row["id"] in set(about)], []
    else:
        rows = [row for row in rows if not any(_is_left_out(row, terms) for terms in away)]
        asked_of = " ".join(word for word in asked.without_amount(asked.without_due(_NOT.sub(" ", question))).split() if word.strip("?!.,").casefold() not in _USUAL_SAYS)
        # "Summit's or Harbor's": both, when each has a bill.
        names = set(_names_mail(asked_of)) - _USUAL_SAYS
        each = [kept for _name, terms in each_named(asked_of) if (kept := [term for term in terms if term in names])]
        if each:
            theirs = [of_vendor(rows, terms) for terms in each]
            found = ([row for row in rows if any(row in one for one in theirs)], True) if all(theirs) else _named(store, rows, asked_of)
            if found is None or not found[0]:
                return None
            rows, named, who = *found, " ".join(term for terms in each for term in terms)
            held = [bill for bill in held if any(of_vendor([bill], terms) for terms in each)]
    if not rows and named:
        return None
    usual.attach(store, settings, rows, today)
    verbs = [f"is {limit.said}"] if limit is not None else []
    if limit is not None:
        rows = [row for row in rows if row["amount"] is not None and limit.compares(row["currency"]) and limit.holds(row["amount"])]
    up, down = bool(_ABOVE.search(question)), bool(_BELOW.search(question))
    above = up if up != down else None  # None: either way
    then, holds = _then(question, today, window) if not this else ("", None)
    others = 0  # noted, but not of those days
    if holds is not None:
        fits = [row for row in rows if holds(row, received_day(row["received_at"], settings.tz, fallback=date.min))]
        if fits or not named:
            others = sum(1 for row in rows if row["unusual"] and above in (None, row["unusual"]["above"]) and row not in fits)
            rows, verbs = fits, [*verbs, then]
        # A vendor's bills, none of them of those days: told all the same, and that they weren't narrowed to it is said (``limits``).
    out = Stands("unusual", [], named, {**board, "held": held})
    out.said, out.but = " and ".join(re.sub(r"^is ", "", verb) for verb in verbs), but
    out.what = " ".join(re.sub(r"\w*n['’]?t\b", "not", match[0]) for match in [_NOT_AS_USUAL.search(question), re.match(r"\W*\w+n['’]t\b.*", question)] if match)
    if but:
        verbs.append(f"is {but}")
    out.what += f" {who}"
    if named and rows:
        _each_compared(store, settings, rows, today, out)
    else:
        _those_noted(store, settings, rows, verbs, above, others, out)
    return out


def _those_noted(store: Store, settings: Settings, rows: list[dict[str, Any]], verbs: list[str], above: bool | None, others: int, out: Stands) -> None:
    """The bills with a note, and in a line what was left out of them."""
    from controller_inbox import usual

    noted = [row for row in rows if row["unusual"]]
    fits = sorted((row for row in noted if above is None or row["unusual"]["above"] is above), key=lambda row: row["due"] or "9999")
    way = {True: "well above", False: "well below", None: "well away from"}
    one = len(fits) == 1
    if fits:
        that = f", which {' and '.join(verb if one else re.sub(r'^is ', 'are ', verb) for verb in verbs)}," if verbs else ""
        out.lines.append(f"{'This bill' if one else f'These {len(fits)} bills'}{that} {'is' if one else 'are'} {way[above]} what {'its vendor' if one else 'their vendors'} billed before:")
        out.lines += [_with_line(row, row["unusual"]["line"]) for row in fits[:MOST]]
        if len(fits) > MOST:
            out.lines.append(f"The first {MOST} are listed: Bills to pay, in the left menu, has them all.")
    else:
        that = "".join(f" {verb} and" for verb in verbs)
        out.lines.append(f"CloseDesk found no bill to pay that{that} is {way[above]} what its vendor billed before.")
    all_of = "ask *anything unusual in the bills?* to see"
    if other_way := len(noted) - len(fits):
        out.lines.append(f"{other_way} more {'is' if other_way == 1 else 'are'} {way[not above]} it instead: {all_of} {'it' if other_way == 1 else 'them'}.")
    if others:
        out.lines.append(f"{others} more {'is' if others == 1 else 'are'}, at another time: {all_of} {'it' if others == 1 else 'them'}.")
    if not fits:
        out.lines.append(f"It says so only where at least {usual._COUNTS[usual.ENOUGH]} earlier bills of the same vendor are in the mail, and not of a bill that says itself why (a deposit, a yearly fee) or that a colleague passed on. This isn't a check for fraud.")
    if fraud.model_waits(store):
        out.lines.append(f"{fraud.STILL_CHECKING}: a bill isn't compared with mail that isn't checked yet, so this may still change.")
    out.rows = fits
    for row in fits:
        every = usual.charged(store, settings, row["vendor_key"], row["id"])
        out.compared += [one.id for mine in every if mine.ref == (row["id"], row["key"]) for one in usual.before(mine, every)]


def _with_line(row: dict[str, Any], line: str) -> str:
    """The bill's line with what is said of its amount after it, the amount itself said once."""
    from controller_inbox.assistant import _bill_line

    return f"{_bill_line(row, {})}. {line.removeprefix(str(row['amount_label']) + '. ')} {{{row['id']}}}"


def _each_compared(store: Store, settings: Settings, rows: list[dict[str, Any]], today: date, out: Stands) -> None:
    """Each bill of a vendor named, or the open one, by how it compares with the vendor's earlier ones."""
    from controller_inbox import usual
    from controller_inbox.money import fmt_money, symbol_for

    enough = usual._COUNTS[usual.ENOUGH]
    heads = {
        "above": ("This bill is well above what its vendor billed before:", "These bills are well above what their vendor billed before:"),
        "below": ("This bill is well below what its vendor billed before:", "These bills are well below what their vendor billed before:"),
        "beyond": ("CloseDesk has no note on the amount of this bill, but it isn't in the range of the earlier ones:", "CloseDesk has no note on the amount of these bills, but they aren't in the range of the earlier ones:"),
        "within": ("This bill is not well away from what its vendor billed before:", "These bills are not well away from what their vendor billed before:"),
        "few": (f"There are too few earlier bills to compare this one with. It takes at least {enough} of the same vendor in the mail:", f"There are too few earlier bills to compare these with. It takes at least {enough} of the same vendor in the mail:"),
        "not": ("CloseDesk can't compare this one with the vendor's earlier bills:", "CloseDesk can't compare these with the vendor's earlier bills:"),
    }
    found: dict[str, list[tuple[dict[str, Any], str]]] = {way: [] for way in heads}
    for row in sorted(rows, key=lambda row: row["due"] or "9999"):
        every = usual.charged(store, settings, row["vendor_key"], row["id"]) if row["vendor_key"] and row["amount"] and not row["locked"] else []
        mine = next((one for one in every if one.ref == (row["id"], row["key"]) and one.amount == row["amount"]), None)
        if row["via"]:
            found["not"].append((row, "A colleague passed it on, and CloseDesk compares only bills that came straight from the vendor."))
            continue
        if mine is None or not mine.usual or not row["counted"] or row["pay_app"]:
            found["not"].append((row, "It compares a vendor's ordinary bills whose sum is sure, each once: not a copy, a credit, a pay application or a reminder."))
            continue
        note = row["unusual"] or usual.said(mine, every, today)  # one marked done or long past due has none on the page
        earlier = usual.before(mine, every)
        out.compared += [one.id for one in earlier]
        if note:
            found["above" if note["above"] else "below"].append((row, note["line"]))
            continue
        low, high = (fmt_money(pick([one.amount for one in earlier], default=0), symbol=symbol_for(mine.currency)) for pick in (min, max))
        count = usual._COUNTS[len(earlier)] if len(earlier) < len(usual._COUNTS) else str(len(earlier))
        if len(earlier) < usual.ENOUGH:
            found["few"].append((row, "The mail has no earlier one like it." if not earlier else f"The mail has only one earlier one like it: {low}." if len(earlier) == 1
                                 else f"The mail has only {count} earlier ones like it, {f'all {low}' if low == high else f'between {low} and {high}'}."))
            continue
        which = usual.the_last(mine, earlier, every)
        were = f"{which} were {f'all {low}' if low == high else f'between {low} and {high}'}."
        # A little over the highest, or under the lowest, is no way off either.
        if min(one.amount for one in earlier) / usual.STEADY < mine.amount < max(one.amount for one in earlier) * usual.STEADY:
            found["within"].append((row, were))
        else:
            more = "more" if mine.amount > max(one.amount for one in earlier) else "less"
            found["beyond"].append((row, f"{were} It is {more} than any of {which.replace('The', 'the', 1)}: a bill can say itself why (a deposit, an extra job, a part of it paid), or a vendor's bills differ too much to tell."))
    shown = [(way, row, line) for way, some in found.items() for row, line in some]
    out.rows = [row for _way, row, _line in shown]
    for way, (one, several) in heads.items():
        if some := [(row, line) for its, row, line in shown[:MOST] if its == way]:
            out.lines.append(one if len(some) == 1 else several)
            out.lines += [_with_line(row, line) for row, line in some]
    if len(shown) > MOST:
        out.lines.append(f"The first {MOST} are listed: Bills to pay, in the left menu, has them all.")
    if fraud.model_waits(store):
        out.lines.append(f"{fraud.STILL_CHECKING}: a bill isn't compared with mail that isn't checked yet, so this may still change.")
    out.lines.append("Only the sum is compared: this isn't a check for fraud.")


def _unusual_answer(note: str, stands: Stands, numbers: dict[str, int], *, for_model: bool) -> str:
    lines = [f"{note} {stands.lines[0]}", *stands.lines[1:]]
    for row in stands.rows:
        lines = [line.replace(f" {{{row['id']}}}", f" [{numbers[row['id']]}]" if row["id"] in numbers else "") for line in lines]
    if held := len(stands.board["held"]):
        lines.append(f"{held} email{' held as possible payment fraud is' if held == 1 else 's held as possible payment fraud are'} not among these: {fraud.left_out_advice(all(bill.get('said_fraud') for bill in stands.board['held']))}.")
    for vendor in dict.fromkeys(row["vendor"] for row in stands.rows if row["warned"]):
        lines.append(f"An email that names {vendor}'s bill is held as possible payment fraud. Call {vendor} on a number you already have before paying.")
    if not for_model:
        lines.append("Bills to pay, in the left menu, lists every bill you haven't marked done.")
    return "\n".join(lines)


def _retainage(note: str, stands: Stands, numbers: dict[str, int]) -> str:
    found = stands.board["retainage"]
    if not stands.rows:
        return f"{note} No pay app in your mail of the last 12 months says retainage is held."
    lines = [f"{note} {'What the pay apps say is held' if stands.named else found['title']}:"]
    for row in stands.rows[:MOST]:
        what = " · ".join(part for part in (row["contract"], row["pay_app"] + (f" to {row['period']}" if row["period"] else "")) if part)
        ref = f" [{numbers[row['id']]}]" if row["id"] in numbers else ""
        lines.append(f"- **{row['vendor']}** · {what}: {row['amount_label']}" + (f" ({row['percent']})" if row["percent"] else "") + (f". {row['note']}" if row["note"] else "") + ref)
    if len(stands.rows) > MOST:
        lines.append(f"The first {MOST} are listed: Bills to pay, in the left menu, has them all.")
    return "\n".join([*lines, found["about"]])


# "Who do we owe the most?", "which vendors do we owe?", "how much do we owe each vendor?", "who is owed the least?". Not "who owes us?".
_VENDORS = r"(?:vendors?|suppliers?|subs?|subcontractors?|creditors?|compan(?:y|ies)|businesses|people)"
_WHO_IS_OWED = when_used(
    rf"\b(?:who(?:m|se|['’]s)?|{_VENDORS})\b[^?.!\n]{{0,60}}?\b(?:(?:we|i)(?:['’]re)?\s+(?:(?:still|currently|now)\s+)?(?:owe|owing|(?:have|need)\s+to\s+pay)|(?:are|am)\s+(?:we|i)\s+(?:still\s+)?owing|(?:(?:is|are|gets?)\s+(?:still\s+)?)?owed)\b|"
    rf"\b(?:we|i)\s+(?:still\s+)?owe\b[^?.!\n]{{0,40}}?\b(?:each|every|per|by|which|what|all\s+(?:of\s+)?(?:the|our))\s+{_VENDORS}\b|"
    r"\b(?:we|i)\s+(?:still\s+)?owe\s+(?:(?:any\s+)?money\s+to\s+)?any(?:one|body)\b", _I)
_MONEY_TO = when_used(r"\b(owe)(?:\s+the\s+(?:most|least))?(?:\s+any(?:one|body)\b)?(?:\s+(?:any\s+)?money)?(?:\s+to\b(?:\s+any(?:one|body)\b)?)?", _I)  # "who do we owe the most money to by Friday?": the day belongs to "owe"
_A_MESSAGE = when_used(r"\b(?:thanks|e-?mails?|mail|messages?|orders?|statements?|reports?)\b", _I)  # "who do I owe an email?"
_LEAST = when_used(r"\bthe\s+least\b", _I)
_OWED_SAYS = set("""owe owed owing pay paid payable payment money cash dollar amount total balance bill invoice vendor supplier sub subcontractor creditor company business people
    each every per least still currently open unpaid outstanding due breakdown break list show rank have
    first most anyone anybody anything everything else together altogether overall figure number sum add added everyone all current currently account subs""".split())
# "Did we pay Lakeside?", "is TC-20418 paid?", not "what is there to be paid?" nor "what do we have to pay?".
_PAID = when_used(r"\bdid\b[^?.!\n]{0,60}\bpay\b|\b(?:ha(?:ve|s|d)|is|was|were|are|got|get|when)\b(?![^?.!\n]{0,60}\b(?:to\s+)?be\s+paid\b)[^?.!\n]{0,60}\bpaid\b"
                   r"|\b(?:did|has|have)\b[^?.!\n]{0,60}\b(?:payment|check|cheque|wire)\b[^?.!\n]{0,40}\b(?:go(?:ne)?\s+(?:out|through)|clear(?:ed)?)\b", _I)


# What goes out: "pay run for Friday", "cash needed next 2 weeks".
_CASH_OUT = r"\b(?:(?:pay(?:ment)?|check|cheque|AP)\s+run|cash\s+(?:is\s+|do\s+(?:we|i)\s+|will\s+(?:we|i)\s+)?(?:need(?:ed)?|required?|out|requirements?)|need\s+cash|(?:how\s+much|money|cash)\s+(?:is\s+)?go(?:es|ing)\s+out)\b"
_PAY_NOW = when_used(rf"\W*(?:what|which\s+(?:bills|invoices)|who|wht)\s+(?:should|do|must|can)\s+(?:i|we)\s+(?:(?:have|need)\s+to\s+)?pay\s+(?P<when>(?:by\s+)?(?:today|tomorrow|this\s+week|{asked.WEEKDAY}))\W*", _I)
_FIRST = when_used(r"\W*(?:what|which\s+(?:bills?|invoices?|vendors?)|who|wht)\s+(?:should|do|must|can)\s+(?:i|we)\s+(?:(?:have|need)\s+to\s+)?pay\s+(?:first|next|now)\W*", _I)


# "How much do we owe?", "what's our total AP?", "the total of all open bills": what is owed in all.
_BILLS = r"(?:bills|invoices)"
_IN_ALL = when_used(
    rf"\bhow\s+much\b[^?.!\n]{{0,30}}?\b(?:we|i)\s+(?:(?:still|currently|now)\s+)?owe\b|\bwhat(?:['’]?s|\s+is|\s+do)?\b[^?.!\n]{{0,20}}?\b(?:we|i)\s+(?:still\s+)?owe\s+(?:in\s+(?:all|total)|altogether|overall|right\s+now)\b|"
    rf"\b(?:totals?|sum|add\s+up|how\s+much)\b[^?.!\n]{{0,40}}\b(?:(?:open|unpaid|outstanding|our|all|the)\s+{_BILLS}|payables?)\b|"
    rf"\bhow\s+much\s+(?:is|do\s+(?:we|i)\s+have)\s+(?:there\s+)?(?:(?:in|on)\s+(?:the\s+)?)?bills\s+to\s+pay\W*$|\b(?:total|open|outstanding)\s+(?:AP|A/P|ap)\b|\b(?:AP|A/P)\s+(?:total|balance)\b|\b(?:total\s+)?(?:accounts\s+)?payables?\s+(?:total|balance)\b",
    _I,
)


# Questions typed short: "summit balance", "pay run for Friday", "top 3 vendors", "how much do we owe over 10000". Beside a vendor of
# Bills to pay, a day or an amount, one of these says it is about what is owed; ``_OWED_ALONE`` says so with nobody named.
_OWED_SHORT = when_used(rf"{_CASH_OUT}|\b(?:owe[ds]?|owing|payables?|AP|balances?|outstanding|unpaid|totals?|amt|amounts?|how\s+much)\b", _I)
_OWED_ALONE = when_used(
    r"\b(?:we|i)\s+owe\b|\bpayables?\b|\b(?:AP|A/P)\b|\bunpaid\b|\bopen\s+(?:bills|invoices)\b|\bleft\s+to\s+pay\b|\boutstanding\s+(?:balance|amount|total)\b|\b(?:balance|amount|total|how\s+much\s+is)\s+(?:outstanding|owed|due)\b", _I)
_ASKS_VENDORS = when_used(rf"\bwho\b|\b{_VENDORS}\b", _I)
_SHORT_SAYS = _OWED_SAYS | set("amt amount left goes going out run check cheque cash need needed top size date day coming upcoming wait can flow require required disbursement".split())
_SAYS_MORE = when_used(r"\b(?:(?:to|amounts?)\s+(?:finish|date|paid)|completed|not|no|except|excluding|besides|but|without|other|another|new|if|average|last|latest|recent|them|they|their|those|these|him|her|first\s+(?:bill|invoice)|was|were|did|had|when\s+(?:did|will|can|do))\b|n['’]t\b", _I)


# "How many bills do we have to pay?", "how many unpaid bills?", "how many Acme bills are open?". It says they are still to
# pay, or it is another count: "how many bills did we get?".
_STILL = r"(?:open|unpaid|outstanding)"
_WE_PAY = r"(?:(?:do\s+|are\s+)?(?:we|i)\s+(?:still\s+)?(?:owe|(?:have|need)\s+to\s+pay)|(?:are\s+(?:there\s+)?)?(?:still\s+)?to\s+(?:be\s+)?p(?:ay|aid))"
_NAME = r"(?!(?:of|the|our|are|do|did|have|we|i)\b)[\w&'’.-]+(?:\s+(?!(?:are|do|did|we|i|is)\b)[\w&'’.-]+){0,3}?"
_HOW_MANY_OPEN = when_used(
    rf"\W*how\s+many\s+(?=[^?]*\b(?:{_STILL}|owe|pay|paid)\b)(?:{_STILL}\s+)?(?:(?P<who>(?!{_STILL}\b){_NAME})\s+)?(?:{_STILL}\s+)?{_BILLS}"
    rf"(?:\s+(?:from|for)\s+(?P<from>{_NAME}))??(?:\s+(?:(?:are\s+(?:there\s+)?)?(?:still\s+)?{_STILL}|are\s+there|{_WE_PAY}(?:\s+(?P<from2>(?!(?:now|today|in)\b){_NAME}))??))?"
    r"(?:\s+(?:from|for)\s+(?P<from3>(?!(?:now|today)\b)" + _NAME + r"))??"
    r"(?:\s+(?:now|right\s+now|in\s+(?:all|total)|altogether))?\W*", _I)


_AND_IS_IT_LATE = when_used(
    r"(?P<owe>[^?.!]*\b(?:owe|owed|outstanding)\b[^?.!]*?)\s*[,?]?\s+(?:and|also)\s+(?:is|are)\s+(?:any(?:thing|\s+of\s+(?:it|them|that))?|it|some\s+of\s+(?:it|them))\s+(?:over\s?due|late|past[- ]due)\W*",
    re.IGNORECASE,
)


# "What bills do I have to pay?", "what do we need to pay?", "list my bills": every bill to pay, as the page has them. Only
# the whole question: a vendor, a day or an amount said with it has its own answer.
_WHAT_TO_PAY = when_used(
    rf"\W*(?:(?:what|which)\s+(?:{_BILLS}\s+)?(?:do|must)\s+(?:i|we)\s+(?:(?:have|need|got)\s+to\s+)?pay|(?:list|show)(?:\s+me)?\s+(?:all\s+)?(?:of\s+)?(?:my|our)\s+{_BILLS}"
    r"|(?:is\s+there\s+)?anything\s+(?:i|we)\s+(?:have|need|got)\s+to\s+pay|what(?:['’]?s|\s+is)\s+waiting\s+(?:for\s+payment|to\s+be\s+paid))"
    r"(?:\s+(?:right\s+)?now)?\W*", _I)


# "The Friday payment run": the list somebody sent for approval, when the mail has one called that.
_A_RUN = when_used(r"\b(?:pay(?:ment)?|check|cheque|AP)[ _-]+run\b", _I)


_RUN_DATE = when_used(r"(?<![\d/.-])(\d{1,2})[-/.](\d{1,2})(?:[-/.](\d{4}|\d{2}))?(?![\d/.-])", _I)
_WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
RUN_DAYS = 14  # a run sent longer ago is over, unless its date is asked for


def _run_dates(text: str, sent: date) -> set[date]:
    """The days "Payment run 09-12" can mean, the month first or the day first, each in the year nearest to ``sent``."""
    out = set()
    for one, two, year in _RUN_DATE.findall(text):
        for month, day in ((int(one), int(two)), (int(two), int(one))):
            found = []
            for its_year in [int(year) + (2000 if len(year) == 2 else 0)] if year else [sent.year - 1, sent.year, sent.year + 1]:
                try:
                    found.append(date(its_year, month, day))
                except ValueError:
                    pass
            if found:
                out.add(min(found, key=lambda each: abs((each - sent).days)))
    named = asked.named_day(text, sent)
    return out or ({named} if named else set())


def _that_run(title: str, sent: date, question: str, today: date) -> bool:
    """Whether a run with this title, sent on that day, is the one a question means: the one of the day it names, or
    without a day, one of these two weeks."""
    if wanted := _run_dates(question, today):
        return bool(wanted & (_run_dates(title, sent) or {sent + timedelta(days=n) for n in range(7)}))
    # A run is sent days before it: of the 12th of September and the 9th of December, the day nearest to that.
    dated, days = set(sorted(_run_dates(title, sent), key=lambda each: abs((each - sent).days))[:1]), [n for n, name in enumerate(_WEEKDAYS) if re.search(rf"\b{name}\b", title, _I)]
    dated |= {sent + timedelta(days=(day - sent.weekday()) % 7) for day in days} if not dated else set()
    asked_days = [n for n, name in enumerate(_WEEKDAYS) if re.search(rf"\b{name}\b", question, _I)]
    if not dated:
        return 0 <= (today - sent).days <= (7 if asked_days else RUN_DAYS)
    # "The run for Friday" is one to come; "Friday's run" may be the last one too.
    first = today if re.search(r"\brun\s+(?:for|on|by|this|next)\b", question, _I) else today - timedelta(days=7)
    return any((day.weekday() in asked_days and first <= day <= today + timedelta(days=RUN_DAYS)) if asked_days else abs((day - today).days) <= RUN_DAYS for day in dated)


def runs_sent(store: Store, settings: Settings, question: str, today: date) -> list[EmailRecord]:
    """The emails whose title or file is called a payment run, when a question asks about one: what is on it is in that
    file, not what Bills to pay has due by then. One of another day, or sent long ago, isn't the run asked about."""
    from controller_inbox.actions import received_day

    if not _A_RUN.search(question):
        return []
    out = []
    for email in store.search_ranked(["run"], limit=60):
        title = " ".join([email.subject, *(att.filename for att in email.attachments)]).replace("_", " ")
        sent = received_day(email.received_at, settings.tz, fallback=today)
        if _A_RUN.search(title) and not fraud.attachments_locked(email) and email.category != DocumentType.MEETING and _that_run(title, sent, question, today):
            out.append(email)
    return out


def in_full(store: Store, settings: Settings, question: str, today: date) -> str:
    """A question typed short, put as the whole one that Bills to pay answers: "summit balance" as "how much do we owe
    summit?", "pay run for Friday" as "how much are the bills due by Friday?". Only when every word of it is a vendor
    there, a day, an amount or about owing; one that says anything more is given back as it is."""
    from controller_inbox.assistant import _as_typed, asks_about_meetings, keywords

    if _PRICE_OF_ONE.search(question):
        return question
    if runs_sent(store, settings, question, today):
        return question  # what is on it is in the file that was sent
    if _WHAT_TO_PAY.fullmatch(question):
        return in_full(store, settings, "show me the unpaid bills", today)  # itself a short way of asking, put in full too
    if two := _AND_IS_IT_LATE.fullmatch(question):
        # "What do we owe them, and is any of it overdue?": the first half lists each bill and marks the late ones.
        return in_full(store, settings, f"{two['owe']}?", today)
    if counted := _HOW_MANY_OPEN.fullmatch(question):
        # "How many bills do we have to pay?": the page's count, not how many emails are labelled an invoice.
        who = counted["who"] or counted["from"] or counted["from2"] or counted["from3"] or ""
        if not who:
            return "how much do we owe?"
        if of_vendor(_every_bill(store, settings, today), _asked_terms(who)):
            return f"how much do we owe {who}?"
    a_bill = bool(re.search(rf"\b{_BILLS}\b|\bbill\b", question, _I))
    if len(question) > 120 or (a_bill and asked.names_due(question) == "due") or asks_who_is_owed(question) or kind_of(question) or _NOT_THEIRS.search(question) or _PAID.search(question) or asked.on_a_document(question) or asks_about_meetings(question) or asked.names_came(question):
        return question
    if _FIRST.fullmatch(question):
        return "which bills are overdue or due this week?"
    if pay_now := _PAY_NOW.fullmatch(question):
        return f"which bills are overdue or due {pay_now['when'] or 'today'}?"
    limit = asked.amount(question)
    when, rest = asked.deadline(asked.without_amount(question))
    order, few = asked.order(rest)
    app = _PAY_APP_NAMED.search(rest)
    from controller_inbox.assistant import _IN_A_CURRENCY

    rest = _IN_ALL_WORDS.sub(" ", _PAY_APP_NAMED.sub(" ", asked.without_order(rest)))
    rest = _IN_A_CURRENCY.sub(" ", rest)  # "what do I owe in euros?": no vendor is called that
    if _SAYS_MORE.search(rest) or _POINTS.search(rest) or not (when or limit or order) and asks_what_is_owed(question):
        return question
    named = [term for term in keywords(rest) if term not in _SHORT_SAYS]
    vendors = bool(_ASKS_VENDORS.search(rest)) and not named
    a_vendor = vendors and bool(re.search(rf"\b{_VENDORS}\b", rest, _I))
    owed = bool(_OWED_SHORT.search(question) or _OWED_ALONE.search(question) or named and re.search(r"\bdue\b", question, _I))
    if not (owed or a_vendor and order or a_vendor and (when or limit) or (a_bill or named and re.match(r"(?:by|before|until)\b", when, _I)) and when):
        return question
    who = ""
    if named:
        names = [(" ".join(_as_typed(term, rest) for term in terms if term in named), [term for term in terms if term in named]) for _name, terms in each_named(rest)]
        names = [one for one in names if one[1]]
        rows = _every_bill(store, settings, today)
        if sorted(term for _name, terms in names for term in terms) != sorted(named) or not all(of_vendor(rows, terms) for _name, terms in names):
            return question
        who = " and ".join(name for name, _terms in names)
    over, size = asked.limits_typed(question), f", the {f'{few} ' if few else ''}{order or 'largest'} first" if order or vendors else ""
    if vendors and not (when or limit):
        return f"which vendors do we owe{size}?"
    if when or limit:
        if app or vendors and not a_vendor:
            return question
        single = re.search(_CASH_OUT, question, _I) and re.fullmatch(rf"(?:{asked.WEEKDAY}|tomorrow|.*\d(?:st|nd|rd|th)?)", when, _I)
        due = "" if not when else when if when.lower().endswith(("overdue", "past due", "past-due", "late")) else f"due {'by ' if single else ''}{when}"
        window = asked.due(f"which bills are {due}?", today) if due else None
        if due and (window is None or not window.spans or window.spans[-1][1] < today and due != when):
            return question
        if vendors:
            return f"which vendors do we owe{f' {over}' if over else ''}{f' on bills {due}' if due else ''}{size}?"
        said = " and ".join(part for part in (due, over) if part)
        bills_of = f"{who} bills" if who else "bills"
        return f"how much are the {bills_of} {said}{size}?" if owed else f"which {bills_of} are {said}{size}?"
    if order or not (who or app or _OWED_ALONE.search(question)):
        return question
    if owes_one(question) and not app:
        return question
    return f"how much do we owe{f' {who}' if who else ''}{f' on {app[0]}' if app else ''}?"


def asks_what_is_owed(question: str) -> bool:
    """Whether a question asks what is owed in all, and names nobody, no day and no amount."""
    from controller_inbox.assistant import _IN_A_CURRENCY

    question = _IN_A_CURRENCY.sub(" ", question)  # the answer gives each currency on its own
    return _owed_and_no_more(question) if _IN_ALL.search(question) and not _WHO_IS_OWED.search(question) and not _PAID.search(question) else False


def asks_who_is_owed(question: str) -> bool:
    """Whether a question asks whom the bills are owed to, and names nobody itself."""
    return bool(_WHO_IS_OWED.search(question)) and _owed_and_no_more(question)


def _owed_and_no_more(question: str) -> bool:
    if _A_MESSAGE.search(question) or asked.on_a_document(question):
        return False
    from controller_inbox.assistant import _RIGHT_NOW, keywords

    question = _MONEY_TO.sub(r"\1", question)
    rest = _RIGHT_NOW.sub(" ", asked.without_order(asked.without_amount(asked.without_due(question))))
    return not _POINTS.search(rest) and not any(term not in _OWED_SAYS for term in keywords(rest))


@dataclass
class Owed:
    """What each vendor is owed: ``vendors``, the bills of each in one currency, in the answer's order, of the ``every``
    there are. ``unread``: the bills whose vendor couldn't be read; ``rest``: what Bills to pay doesn't count."""

    vendors: list[list[dict[str, Any]]]
    every: int
    unread: list[dict[str, Any]]
    rest: list[dict[str, Any]]
    order: str
    said: str = ""  # "due this month or already overdue", when it asks only for those
    limit: asked.Amount | None = None
    whole: bool = False  # it asks what is owed in all: the sum first
    not_compared: int = 0  # vendors owed in a currency the limit isn't in, or with no amount read
    held: int = 0
    known: list[list[dict[str, Any]]] = field(default_factory=list)  # every vendor there is, listed or not
    marked: bool = False  # you have said of every held one that it is fraud
    when: date | None = None  # today, when each vendor's due days are asked too

    @property
    def ids(self) -> list[str]:
        """The emails the answer names: one of each vendor listed, then more of theirs while there is room."""
        listed = self.vendors[:MOST]
        first = [bills_of[n]["id"] for n in range(max(map(len, listed), default=0)) for bills_of in listed if n < len(bills_of)]
        return list(dict.fromkeys([*first[:MOST], *(bill["id"] for bill in [*self.unread, *self.rest][:MOST_APART])]))

    @property
    def drew_on(self) -> list[str]:
        """Every email the answer's sums and words are from."""
        rows = [bill for theirs in self.vendors for bill in theirs] + self.unread + self.rest
        return list(dict.fromkeys([*(bill["id"] for bill in rows), *drawn_on(rows)]))


MOST_APART = 5  # bills not counted, or of no vendor that could be read, an answer names


def _sum(rows: list[dict[str, Any]]) -> Decimal | None:
    read = [Decimal(str(bill["amount"])) for bill in rows if bill["amount"] is not None]
    return sum(read, Decimal(0)) if read else None


# "Who do I owe most and when?": each vendor's days are said too.
_AND_WHEN = when_used(r"\band\s+(?:by\s+)?when\b(?:\s+(?:is|are)\s+(?:it|they|that)\s+due)?\W*$", _I)


def _days_due(rows: list[dict[str, Any]], today: date) -> str:
    days = sorted({bill["due"] for bill in rows if bill["due"]})
    said = [f"{day:%a} {day:%b} {day.day}{' (overdue)' if day < today else ''}" for day in map(date.fromisoformat, days[:4])]
    if len(days) > 4:
        said.append(f"{len(days) - 4} later")
    none = sum(1 for bill in rows if not bill["due"])
    if not days:
        return "no due date"
    return f"due {', '.join(said)}" + (f", {none} with no due date" if none else "")


def who_is_owed(store: Store, settings: Settings, question: str, today: date) -> Owed | None:
    """The vendors by what they are owed, as Bills to pay counts it, for "who do we owe the most?"; None when a question
    asks something else."""
    if when := _AND_WHEN.search(question):
        question = f"{question[:when.start()].rstrip(' ,?')}?"
    whole = asks_what_is_owed(question)
    if not whole and not asks_who_is_owed(question):
        return None
    from controller_inbox.assistant import _bills_listed, due_window

    window, limit = due_window(_MONEY_TO.sub(r"\1", question), today.isoformat()), asked.amount(question)
    if whole and (window is not None or limit is not None):
        return None  # "how much do we owe by Friday?": the bills due then, one by one
    order, few = asked.order(question)
    if not re.search(r"\bthe\s+(?:\d+\s+)?(?:largest|smallest)\s+first\W*$", question, _I):  # "and the most?", after "the least"
        order = "smallest" if _LEAST.search(question) else order or "largest"
    listed = _bills_listed(store, settings, window, None, [], today.isoformat(), order=(order, 0))
    board = bills.board(store, settings, today)
    # A reminder, with no amount, of one you said is not a bill: it adds nothing, and isn't counted as a bill either.
    not_bills = {(bill["vendor_key"], invoice_key(bill["invoice"])) for bill in board["off"] if bill["mark"] == "not_bill" and bill["invoice"]}
    reminders = [bill for bill in listed.bills or [] if bills.is_owed(bill) and bill["amount"] is None and bill["invoice"] and (bill["vendor_key"], invoice_key(bill["invoice"])) in not_bills]
    rows = [bill for bill in listed.bills or [] if bills.is_owed(bill) and bill not in reminders]
    vendors = []
    unread = []
    for theirs in bills.by_vendor(rows):
        if not bills.vendor_named(theirs):
            unread += theirs
            continue
        for currency in sorted({bill["currency"] or "" for bill in theirs}):
            vendors.append([bill for bill in theirs if (bill["currency"] or "") == currency])
    known, not_compared = vendors, 0
    if limit is not None:
        fit = [theirs for theirs in vendors if limit.compares(theirs[0]["currency"]) and (total := _sum(theirs)) is not None and limit.holds(float(total))]
        not_compared = sum(1 for theirs in vendors if not limit.compares(theirs[0]["currency"]) or _sum(theirs) is None)
        vendors = fit

    def place(theirs: list[dict[str, Any]]) -> tuple:
        # One currency after the other, as bills are: €900 is no more nor less than $1,000.
        total = _sum(theirs)
        return total is None, theirs[0]["currency"] or "", (total or 0) * (1 if order == "smallest" else -1), theirs[0]["vendor"].casefold()

    vendors.sort(key=place)
    waiting = board["held"]
    held = len(waiting)
    return Owed(vendors[: few or None], len(vendors), unread, [bill for bill in listed.bills or [] if not bills.is_owed(bill) or bill in reminders], order,
                said=listed.late or listed.said, limit=limit, not_compared=not_compared, held=held, whole=whole and not few, known=known,
                marked=all(bill.get("said_fraud") for bill in waiting),
                when=today if when else None)


def owed_answer(note: str, owed: Owed, numbers: dict[str, int], *, for_model: bool = False) -> str:
    """The vendors and what each is owed, the most first, then what isn't counted."""
    from controller_inbox.assistant import _bill_line

    then = f" on bills {owed.said}" if owed.said else ""
    over = f" {owed.limit.said}" if owed.limit is not None else ""
    every = [bill for theirs in [*owed.vendors, owed.unread] for bill in theirs]
    if owed.whole and (sums := bills.totals(every)):
        lines = [f"{note} You owe {' and '.join(sums)} in all, on {_many(every)}, as Bills to pay has it." + (f" By vendor, the {owed.order} first:" if owed.vendors else "")]
    elif owed.vendors:
        head = f"The vendors you owe{over}{then}" if over else f"What you owe each vendor{then}"
        if len(owed.vendors) < owed.every:
            head += f", the {f'{len(owed.vendors)} ' if len(owed.vendors) > 1 else ''}{owed.order} of {owed.every}"
        elif len(owed.vendors) > 1:
            head += f", the {owed.order} first"
        lines = [f"{note} {head}:"]
    else:
        lines = [f"{note} {'Apart from what is listed below, you' if owed.unread or owed.rest else 'You'} owe no vendor{over or ' anything'}{then}, as Bills to pay has it."]
    for theirs in owed.vendors[:MOST]:
        missing = sum(1 for bill in theirs if bill["amount"] is None)
        what = " and ".join(bills.totals(theirs)) or "no amount could be read"
        some = f", the amount of {missing} couldn't be read" if missing and missing < len(theirs) else ""
        warned = f" ({bills.WARNED})" if any(bill["warned"] for bill in theirs) else ""
        refs = "".join(f" [{number}]" for number in dict.fromkeys(numbers[bill["id"]] for bill in theirs if bill["id"] in numbers))
        due = f" · {_days_due(theirs, owed.when)}" if owed.when else ""
        lines.append(f"- **{bills.vendor_said(theirs, owed.known)}** · {what} · {len(theirs)} bill{'' if len(theirs) == 1 else 's'}{due}{some}{warned}{refs}")
    if len(owed.vendors) > MOST:
        lines.append(f"The first {MOST} of {len(owed.vendors)} are listed: Bills to pay, in the left menu, has every bill.")
    if len({theirs[0]["currency"] for theirs in owed.vendors if _sum(theirs) is not None}) > 1:
        lines.append("Amounts in different currencies aren't compared: each currency has its own order.")
    if owed.whole and (unread := sum(1 for bill in every if bill["amount"] is None)):
        lines.append(f"The amount of {unread} of them couldn't be read, so {'it is' if unread == 1 else 'they are'} not in the sum.")
    if len(owed.vendors) > 1 and not owed.whole and (totals := bills.totals([bill for theirs in owed.vendors for bill in theirs])):
        lines.append(f"They add up to {' and '.join(totals)}.")
    if owed.not_compared:
        lines.append(f"Not compared with that amount: {owed.not_compared} vendor{'' if owed.not_compared == 1 else 's'} owed in another currency, or with no amount that could be read.")
    for said, rows in (("The vendor of these couldn't be read" + (":" if owed.whole else ", so they are in no vendor's sum:"), owed.unread), ("Not counted, as in Bills to pay:", owed.rest)):
        if rows:
            lines += [said, *(_bill_line(bill, numbers, "due long ago, most likely paid already" if bill["group"] == "old" and bill["counted"] else "a reminder of one you said is not a bill" if bill["counted"] and bill["amount"] is None and bills.is_owed(bill) and rows is owed.rest else "") for bill in rows[:MOST_APART])]
            if len(rows) > MOST_APART:
                lines.append(f"- and {len(rows) - MOST_APART} more")
    if owed.held:
        lines.append(f"{owed.held} email{' held as possible payment fraud is' if owed.held == 1 else 's held as possible payment fraud are'} left out: {fraud.left_out_advice(owed.marked)}.")
    if not for_model:
        lines.append("Bills to pay, in the left menu, lists every bill you haven't marked done.")
    return "\n".join(lines)


def _many(rows: list[dict[str, Any]]) -> str:
    return f"{len(rows)} bill{'' if len(rows) == 1 else 's'}"


# "How much do we owe Summit?", "our balance with Harbor", "Summit's open invoices", "add up the Summit bills": what one vendor is owed.
_OWES_THEM = when_used(
    r"\bhow\s+much\s+(?:do|will|must|should)\s+(?:we|i)\s+(?:still\s+)?(?:(?:have|need)\s+to\s+)?pay\b|"
    rf"\b(?:we|i)\s+(?:(?:still|currently|now)\s+)?owe\b|\b(?:owed|owing|payable|outstanding|unpaid|open)\s+(?:to|with|for|from)\b|\bbalances?\s+(?:is\s+)?(?:with|for|at|to|owed\s+to|due\s+to)\b|"
    rf"\b(?:open|unpaid|outstanding)\s+(?:balances?|{_BILLS})\b|\b{_BILLS}\b[^?.!\n]{{0,60}}\b(?:open|unpaid|outstanding)\b|\b(?:sum|totals?|add\s+up|how\s+much)\b[^?.!\n]{{0,60}}\b{_BILLS}\b|\b{_BILLS}\b[^?.!\n]{{0,40}}\b(?:total|sum)\b",
    _I,
)
_WE_OWE = when_used(r"\b(?:we|i)\s+(?:(?:still|currently|now)\s+)?owe\b|\bow(?:ed|ing)\s+to\b|\bbalances?\s+with\b", _I)
_NOT_THEIRS = when_used(rf"{_A_MESSAGE.pattern}|\b(?:owe[sd]?|due)\s+(?:to\s+)?us\b|\bhow\s+many\b|\ba/?r\b|\b(?:receivables?|customers?|aging|expenses?|remittances?|to\s+finish)\b", _I)
_AND_THEM = when_used(r"\W*(?:(?:and|or|so|ok|okay|now)\W+)*(?:(?:what|how)\s+about\s+|and\s+)?(?:(?:for|with|to|from)\s+)?(?P<who>[^?!.,;]{2,60}?)\W*", _I)


def of_vendor(rows: list[dict[str, Any]], terms: list[str]) -> list[dict[str, Any]]:
    """The bills of the vendor ``terms`` name: by the vendor's name, else by who sent it. One that only names them
    somewhere is another's."""
    from controller_inbox.assistant import _has_term, _spaced

    for keys in (("vendor",), ("who", "sender", "vendor_email"), ("billed_to",)):
        if found := [row for row in rows if all(_has_term(_spaced(" ".join(str(row.get(key) or "") for key in keys)), term) for term in terms)]:
            return found
    return []


def _asked_terms(question: str) -> list[str]:
    """The words that say whose bills a question about what is owed means."""
    from controller_inbox.assistant import _names_mail

    terms = [term for term in _names_mail(_IN_ALL_WORDS.sub(" ", _NOT.sub(" ", _PAY_APP_NAMED.sub(" ", question)))) if term not in _OWED_SAYS and term not in _SAID]
    return [term for term in terms if term not in _FIRM] or terms  # "Summit Electrical LLC" is Summit Electrical


def each_named(question: str) -> list[tuple[str, list[str]]]:
    """The names a question lists, each as typed and with its words: "Lakeside and Metro Waste"."""
    from controller_inbox.assistant import _as_typed

    out = []
    for part in re.split(r"\s*(?:,|&|\+|\b(?:and|or|plus|vs\.?|versus|than|compared\s+(?:to|with))(?=\s))\s*", question, flags=_I):
        if terms := _asked_terms(part):
            out.append((" ".join(_as_typed(term, question) for term in terms), terms))
    return out


_FIRM = {"inc", "llc", "ltd", "corp", "llp", "plc", "gmbh", "incorporated", "corporation", "limited"}
_IN_ALL_WORDS = when_used(r"\b(?:altogether|overall|in\s+(?:all|total)|(?:right\s+)?now|as\s+of\s+today|today)\b", _I)


_PRICE_OF_ONE = when_used(r"\bhow\s+much\s+(?:is|was|are|does|did|for)\s+(?:an?|one|each|every)\b(?!\s+(?:total|sum)\b)", _I)


def owes_one(question: str) -> bool:
    """Whether a question asks what one vendor is owed: it says so, and names someone."""
    return bool(_OWES_THEM.search(question)) and not _NOT_THEIRS.search(question) and not _PAID.search(question) and not asked.on_a_document(question) and bool(_asked_terms(question) or _PAY_APP_NAMED.search(question))


def and_them(last: str, question: str, store: Store, settings: Settings, today: date) -> str:
    """"And Harbor?" after "how much do we owe Summit?": the same of Harbor, when it has a bill in Bills to pay. "" otherwise."""
    if (sent := _SENT_ASKED.match(last)) and (other := _AND_WHO.match(question)) and not _A_TIME.search(other["who"]):
        return last[: sent.start("who")] + other["who"] + last[sent.end("who") :]  # "and Harbor?": did theirs come?
    without = re.match(r"\W*(?:and\W+|but\W+)?(?:except|excluding|besides|other\s+than|apart\s+from|not\s+counting|not\s+including|leaving\s+out|without)\b(?!\s+(?:an?|the|due)\b)", question, _I)
    owes = owes_one(last) or asks_what_is_owed(last)
    if len(question) > 80 or not (owes or without and asked.names_due(last) and re.search(rf"\b{_BILLS}\b", last, _I)):
        return ""
    if without:
        return f"{last.rstrip(' ?.!')} except {question[without.end():].strip()}"  # "except Summit", "without Harbor?"
    if not re.match(r"\W*(?:(?:ok|okay|so)\W+)?(?:and|or|what\s+about|how\s+about)\b", question, _I):
        return ""
    who = (_AND_THEM.fullmatch(question) or {"who": ""})["who"]
    terms = _asked_terms(who)
    if not terms or not of_vendor(_every_bill(store, settings, today), terms):
        return ""
    return f"how much do we owe {who}?"


def _every_bill(store: Store, settings: Settings, today: date) -> list[dict[str, Any]]:
    return [bill for group in bills.board(store, settings, today)["groups"] for bill in group["bills"]]


_OF_THE_SENDER = when_used(r"\bowe\s+(?:to\s+)?(?:them|him|her|these\s+(?:guys|people|folks)|th(?:is|ese|at)\s+(?:vendor|supplier|company|sub(?:contractor)?|contractor|sender)s?)\b", _I)


def of_the_sender(store: Store, settings: Settings, question: str, opened: EmailRecord, today: date) -> str:
    """"How much do we owe them?" with an email open, as a question about its sender by name; "" when it asks something
    else, the email is held (its sender may not be who it says) or Bills to pay has no one vendor with that address."""
    from controller_inbox.fraud import attachments_locked

    if not _OF_THE_SENDER.search(question) or _asked_terms(question) or attachments_locked(opened):
        return ""
    address = opened.sender_email.lower()
    names = {row["vendor"] for row in _every_bill(store, settings, today) if row["id"] == opened.id or (address and str(row.get("vendor_email") or "").lower() == address)}
    names = {name for name in names if not name.startswith("Vendor not read")}
    return _OF_THE_SENDER.sub(f"owe {names.pop()}", question) if len(names) == 1 else ""


def in_open_table(opened: EmailRecord | None, question: str) -> bool:
    """Whether a spreadsheet of the open email names who a question asks about: an AP aging, say, answers for its own
    vendors. Not the vendor's own statement, which the answer from Bills to pay has beside it, nor a held email's file."""
    from controller_inbox.assistant import _has_term, _spaced
    from controller_inbox.classify import DATA_FILE_EXTENSIONS
    from controller_inbox.fraud import attachments_locked

    if opened is None or attachments_locked(opened) or not (terms := _asked_terms(question)):
        return False
    if of_vendor([{"vendor": opened.sender_name, "vendor_email": opened.sender_email}], terms):
        return False
    tables = [_spaced(att.extracted_text or "") for att in opened.attachments if att.filename.lower().endswith(DATA_FILE_EXTENSIONS)]
    return any(all(_has_term(table, term) for term in terms) for table in tables)


_DAYS_OLD = when_used(r"\b(?:over|past|beyond|more\s+than|older\s+than)\s+(?:30|60|90|120)\b(?:\s+days?\b)?", _I)


def of_open_aging(opened: EmailRecord, question: str) -> bool:
    """"Over 60 days?" with an aging open: its own column, not the bills due in the next 60 days."""
    from controller_inbox.classify import DATA_FILE_EXTENSIONS
    from controller_inbox.fraud import attachments_locked

    return (bool(_DAYS_OLD.search(question)) and not asked.on_a_document(question) and not re.search(rf"\b(?:{_BILLS}|we\s+owe)\b", question, _I) and not attachments_locked(opened)
            and any(att.filename.lower().endswith(DATA_FILE_EXTENSIONS) and re.search(r"\bage?ing\b", f"{opened.subject} {att.filename}", _I) for att in opened.attachments))


def names_another(store: Store, settings: Settings, question: str, last: list[EmailRecord], today: date) -> bool:
    """Whether "did northwind send their invoice?" names a vendor with a bill, typed in any case, that none of the last
    answer's emails is about. Any other question stays with those emails ("which of those are not from Harbor?")."""
    from controller_inbox.assistant import _is_about

    if not _DID_THEY_SEND.match(question):
        return False
    rows = _every_bill(store, settings, today)
    return any(len(term) > 3 and not any(ch.isdigit() for ch in term) and of_vendor(rows, [term]) and not any(_is_about(email, [term]) for email in last)
               for term in _asked_terms(question))


_DID_THEY_SEND = when_used(r"\W*(?:(?:and|so|ok|okay)\W+)*(?:did|has|have)\b(?!.*\b(?:those|these|them|not)\b)[^?.!\n]{0,60}\b(?:send|sent|bill(?:ed)?|invoiced?)\b", _I)
_DISCOUNT = when_used(r"\bdiscounts?\b", _I)
_ANOTHER_DISCOUNT = when_used(r"\b(?:quotes?|estimates?|proposals?|orders?|pric(?:e|es|ing)|coupons?|codes?|sales?|customers?|we\s+(?:give|gave|offer\w*)|did\s+we|missed|lost|took|taken)\b", _I)


def discounts_open(store: Store, settings: Settings, question: str, today: date) -> list[dict[str, Any]]:
    """The bills with an early-payment discount still to be had, the one ending first first, for a question about
    discounts: a named vendor's alone. Empty when it asks something else, or there are none."""
    if not _DISCOUNT.search(question) or _ANOTHER_DISCOUNT.search(question) or _A_MESSAGE.search(question) or asked.on_a_document(question):
        return []
    every = _every_bill(store, settings, today)
    rows = [row for row in every if row["discount"]]
    numbers = {invoice_key(term) for term in _asked_terms(question) if any(ch.isdigit() for ch in term)}
    if by_number := [row for row in every if row["invoice"] and invoice_key(row["invoice"]) in numbers]:
        return [row for row in by_number if row["discount"]]  # "discount on NL-550?": that one alone
    named = [term for term in _asked_terms(question) if len(term) > 3 and of_vendor(every, [term])]
    if named:
        rows = [row for row in rows if any(of_vendor([row], [term]) for term in named)]
    elif re.search(r"\bdiscounts?\s+(?:from|with)\s+(?!(?:an?|the|any|our|early|paying)\b)\w", question, _I):
        return []  # "from Bayview", who has no bill: not everyone else's
    return sorted(rows, key=lambda row: row["discount"]["day"] or "9999")


_ENDS_THEN = when_used(r"\b(?:ends?|ending|expir\w*|runs?\s+out|close[sd]?|closing|lapses?)\b", _I)


def discounts_answer(rows: list[dict[str, Any]], numbers: dict[str, int], question: str, today: date) -> str:
    lines = [f"Early-payment discount{'' if len(rows) == 1 else 's'} still open in Bills to pay, the one ending first first:"]
    # "Which discounts end this week?": those that do, or that none does, before any that end later.
    when = asked.days(question, today) if _ENDS_THEN.search(question) else None
    if when is not None and when.parts[-1][1] >= today:
        said = asked.said_together([part[2] for part in when.parts], "or").replace("through ", "by ")
        then = [row for row in rows if any(first.isoformat() <= (row["discount"]["day"] or "") <= last.isoformat() for first, last, _said in when.parts)]
        if then:
            later, rows = len(rows) - len(then), then
            lines = [f"Early-payment discount{'' if len(rows) == 1 else 's'} ending {said}:"]
            if later:
                lines[0] = f"{later} more {'ends' if later == 1 else 'end'} at another time: Bills to pay has them.\n{lines[0]}"
        else:
            lines = [f"No discount in Bills to pay ends {said}. The ones still open:"]
    for row in rows:
        name = row["invoice"] or row["pay_app"]
        amount = " and ".join(bills.totals([row]))
        lines.append(f"- **{row['vendor']}** · {' '.join(part for part in (name, amount) if part)}: {row['discount']['line']}{_away(row)} [{numbers[row['id']]}]")
    lines.append("Bills to pay, in the left menu, shows each bill's own words about its discount.")
    return "\n".join(lines)


# "What do I owe in euros?", "which bills are in yen?", "GBP invoices": the bills of one currency. CloseDesk converts
# none, so the others are said in their own.
_CURRENCIES = {"euro": "EUR", "euros": "EUR", "eur": "EUR", "pound": "GBP", "pounds": "GBP", "sterling": "GBP", "pounds sterling": "GBP", "gbp": "GBP",
               "dollar": "", "dollars": "", "us dollars": "", "usd": "", "canadian dollars": "CAD", "cad": "CAD", "australian dollars": "AUD", "aud": "AUD",
               "new zealand dollars": "NZD", "nzd": "NZD", "yen": "JPY", "jpy": "JPY", "swiss francs": "CHF", "chf": "CHF", "pesos": "MXN", "mxn": "MXN",
               "dinar": "dinars", "dinars": "dinars", "kuwaiti dinars": "KWD", "bahraini dinars": "BHD", "jordanian dinars": "JOD", "tunisian dinars": "TND",
               "libyan dinars": "LYD", "iraqi dinars": "IQD", "omani rials": "OMR", **{code.lower(): code for code in money.THREE_DECIMALS}}
_CURRENCY_NAMES = {"": "US dollars", "EUR": "euros", "GBP": "pounds", "CAD": "Canadian dollars", "AUD": "Australian dollars", "NZD": "New Zealand dollars",
                   "JPY": "yen", "CHF": "Swiss francs", "MXN": "pesos", "dinars": "dinars", "KWD": "Kuwaiti dinars", "BHD": "Bahraini dinars", "JOD": "Jordanian dinars",
                   "TND": "Tunisian dinars", "LYD": "Libyan dinars", "IQD": "Iraqi dinars", "OMR": "Omani rials"}
_CURRENCY = "|".join(sorted(_CURRENCIES, key=len, reverse=True))
_IN_ONE = when_used(rf"\s{{0,4}}\bin\s+(?P<currency>{_CURRENCY})\b", _I)
_LISTED_IN = when_used(
    rf"\W*(?:(?:and|so|ok|okay)\W+)?(?:(?:(?:which|what|any)(?:\s+of\s+(?:our|the))?|(?:show|list|give)(?:\s+me)?(?:\s+(?:the|our|all))*|do\s+we\s+have(?:\s+any)?|are\s+there(?:\s+any)?|how\s+many)\s+)?"
    rf"(?:(?:open|unpaid|outstanding)\s+)?(?:(?P<first>{_CURRENCY})[\s-]+(?:bills?|invoices?)|(?:bills?|invoices?)\s+(?:(?:are|do\s+we\s+have|we\s+have)\s+)?in\s+(?P<then>{_CURRENCY}))"
    r"(?:\s+(?:are\s+there|do\s+we\s+have|do\s+we\s+owe|to\s+pay))?\W*", _I)
_OWE_NOW = when_used(
    r"\W*(?:(?:and|so|ok|okay)\W+)?(?:(?:how\s+much|what)\s+(?:(?:money\s+)?do\s+(?:we|i)\s+(?:still\s+)?(?:owe|have\s+to\s+pay)|(?:is|are)\s+(?:still\s+)?(?:owed|outstanding|unpaid))|"
    r"(?:(?:what\s+is|what['\u2019]s)\s+)?(?:(?:the|our)\s+)?(?:total\s+(?:we\s+owe|owed|outstanding|unpaid|payables?)|(?:we|i)\s+owe|owed|outstanding|unpaid|payables?))"
    r"(?:\s+(?:in\s+total|in\s+all|altogether|overall|right\s+now|now|total))?\W*", _I)
_AND_IN = when_used(rf"\W*(?:(?:and|or|so|ok|okay|now)\W+)*(?:(?:what|how)\s+about\s+)?(?:(?:and|the\s+ones?)\s+)?(?:in\s+)?(?P<currency>{_CURRENCY})(?:\s+(?:ones?|bills?|invoices?))?\W*", _I)


def currency_asked(question: str, earlier: list[str] | None = None) -> str | None:
    """The currency ("" for US dollars) a question asks the bills to pay of, and nothing else about them; None when it asks
    anything more. ``earlier``: the questions before it, for "and in pounds?"."""
    if match := _LISTED_IN.fullmatch(question):
        return _CURRENCIES[" ".join(plain_letters(match["first"] or match["then"]).split())]
    if (match := _IN_ONE.search(question)) and _OWE_NOW.fullmatch(_IN_ONE.sub("", question)):
        return _CURRENCIES[" ".join(plain_letters(match["currency"]).split())]
    if (match := _AND_IN.fullmatch(question)) and earlier:
        # "And yen?" goes on from the last question that wasn't itself one of these.
        before = next((one for one in reversed(earlier) if not _AND_IN.fullmatch(one)), "")
        if currency_asked(before) is not None:
            return _CURRENCIES[" ".join(plain_letters(match["currency"]).split())]
    return None


def in_currency(store: Store, settings: Settings, currency: str, today: date) -> tuple[str, list[str]]:
    """What Bills to pay has in one currency, with each email as {its id}, and the emails said."""
    from controller_inbox.assistant import MAX_DUE, _bill_line, _bills_listed

    listed = [bill for bill in _bills_listed(store, settings, None, None, [], today.isoformat()).bills or []]
    wanted = asked.Amount(None, None, True, True, currency, "")
    name = _CURRENCY_NAMES[currency]
    theirs = [bill for bill in listed if bill["amount"] is not None and wanted.compares(bill["currency"])]
    owed = [bill for bill in theirs if bills.is_owed(bill)]
    rest = [bill for bill in theirs if not bills.is_owed(bill)]
    others = [bill for bill in listed if bills.is_owed(bill) and bill["amount"] is not None and not wanted.compares(bill["currency"])]
    unread = [bill for bill in listed if bills.is_owed(bill) and bill["amount"] is None]
    numbers = {bill["id"]: "{" + bill["id"] + "}" for bill in listed}
    owed.sort(key=lambda bill: bill["due"] or "9999")
    if owed:
        lines = [f"You owe {' and '.join(bills.totals(owed))} in {name}, on {_many(owed)}, as Bills to pay has it:"]
        lines += [_bill_line(bill, numbers) for bill in owed[:MAX_DUE]]
        if len(owed) > MAX_DUE:
            lines.append(f"The first {MAX_DUE} are listed: Bills to pay, in the left menu, has them all.")
    else:
        lines = [f"Bills to pay counts nothing as owed in {name}."]
    if rest:
        lines.append("Not counted, as in Bills to pay:")
        lines += [_bill_line(bill, numbers, "due long ago, most likely paid already" if bill["group"] == "old" and bill["counted"] else "") for bill in rest[:MOST_APART]]
        if len(rest) > MOST_APART:
            lines.append(f"- and {len(rest) - MOST_APART} more")
    if others:
        lines.append(f"Not in this: {_many(others)} in other currencies, {' and '.join(bills.totals(others))}. CloseDesk converts none: ask *what do we owe?* for all of them.")
    if unread:
        lines.append(f"The amount of {_many(unread)} couldn't be read, so {'its' if len(unread) == 1 else 'their'} currency isn't known.")
    held = bills.board(store, settings, today)["held"]
    if held:
        marked = all(bill.get("said_fraud") for bill in held)
        lines.append(f"{len(held)} email{' held as possible payment fraud is' if len(held) == 1 else 's held as possible payment fraud are'} left out: {fraud.left_out_advice(marked)}.")
    text = "\n".join(lines)
    return text, [one for one in numbers if "{" + one + "}" in text]


def owed_to(store: Store, settings: Settings, question: str, today: date):
    """What the vendor (or on the invoice) a question names is owed, as Bills to pay has it, as an answer's list
    (``assistant.Listed``); None when it asks something else, or Bills to pay has no bill of theirs."""
    from controller_inbox.assistant import MAX_DUE, Listed, _as_typed, _copies_once
    from controller_inbox.fraud import attachments_locked

    if _PRICE_OF_ONE.search(question):
        return None  # "how much is a Sparkle cleaning?": what one costs, not all that is owed
    if not owes_one(question) or asked.due(question, today) is not None or asked.amount(question) is not None or asked.order(question)[0]:
        return None
    terms, rows = _asked_terms(question), _every_bill(store, settings, today)
    numbers = {invoice_key(term) for term in terms if any(ch.isdigit() for ch in term)}
    by_number = [row for row in rows if row["invoice"] and invoice_key(row["invoice"]) in numbers]
    found, none = by_number or (of_vendor(rows, terms) if terms else rows), []
    names = [] if found else each_named(question)
    if app := _PAY_APP_NAMED.search(question):  # "what do we owe Summit on pay app 3?"
        found = [row for row in found if re.findall(r"\d+", row["pay_app"] or "") == re.findall(r"\d+", app[0])]
        names = []
    if len(names) > 1:  # "Lakeside and Metro Waste": the bills of each
        of_each = [(name, of_vendor(rows, words)) for name, words in names]
        ids = {(row["id"], row["key"]) for _name, theirs in of_each for row in theirs}
        found, none = [row for row in rows if (row["id"], row["key"]) in ids], [name for name, theirs in of_each if not theirs]
    if not found:
        return None
    found = _copies_once(sorted(found, key=lambda row: (not bills.is_owed(row), row["due"] or "9999")))
    out = Listed(None, None, [], bills=found, who=" ".join(_as_typed(term, question) for term in terms), owes=True, together=len(names) > 1 or len(numbers) > 1, none_from=none)
    wanted = list(dict.fromkeys(row["id"] for row in found[:MAX_DUE]))
    if not by_number and not out.together:
        # What they say themselves: the newest statement of theirs, which may have a bill the mail hasn't.
        said = next((email for email in store.list_emails(category=DocumentType.VENDOR_STATEMENT.value, held=False, limit=200, brief=True)
                     if email.extracted.primary_amount is not None and not attachments_locked(email)
                     and of_vendor([{"vendor": email.sender_name, "vendor_email": email.sender_email}], terms)), None)
        if said is not None and len(bills.by_vendor(found)) == 1:
            out.statement = said.id, f"{(came := parse_stamp(said.received_at).astimezone(settings.tz)):%b} {came.day}" if said.received_at else ""
            wanted.append(said.id)
    by_id = store.get_emails(wanted)
    out.emails = [by_id[one] for one in wanted if one in by_id]
    return out


_SPENT = when_used(r"\b(?:spen[dt]|spending)\b|\b(?:last|latest|previous|most\s+recent)\s+payment\s+(?:to|we)\b", _I)


def asks_if_paid(question: str) -> bool:
    return bool(_PAID.search(question) or _SPENT.search(question)) and not asked.on_a_document(question)


_NOT_SENT = when_used(
    rf"\b(?:who|anyone|anybody|everyone|{_VENDORS})\b[^?.!\n]{{0,30}}\b(?:(?:has|have|had|did)(?:n['’]?t|\s+not)\s+(?:yet\s+)?(?:sen[dt]|billed|invoiced|bill|invoice|submit(?:ted)?)|still\s+(?:needs?|has|have)\s+to\s+(?:send|bill|invoice|submit))\b", _I)
# "Which bills are missing?", "which bills haven't come?", "what bills are we still waiting for?", "what hasn't come that
# usually does?". Not a bill that is missing something ("a due date", "receipts"), or one that waits for something.
_AND_NO_MORE = (r"(?=\s*(?:in\b(?=\s*(?:[?.!]|$|yet\b|this\b|so\b))\s*)?(?:[?.!]|$|yet\b|so\s+far\b|this\s+month\b|that\s+usually\b|"
                r"from\s+(?!quickbooks\b|the\s+system\b)|for\s+(?!approval\b|payment\b|review\b|entry\b|coding\b|processing\b|posting\b)))")
_NOT_HERE = when_used(
    r"\b(?:which|what)\s+(?:monthly\s+)?(?:bills?|invoices?|statements?)\s+(?:(?:is|are)\s+(?:still\s+)?(?:missing|not\s+(?:here|in))|"
    r"(?:(?:has|have|did)(?:n['’]?t|\s+not))\s+(?:yet\s+)?(?:come|arrived?|shown?\s+up|been\s+received)|(?:am\s+I|are\s+we)\s+(?:still\s+)?(?:waiting\s+(?:for|on)|missing))\b" + _AND_NO_MORE + "|"
    r"\b(?:hasn['’]?t|has\s+not|haven['’]?t|have\s+not|didn['’]?t)\s+(?:come|arrived?|shown?\s+up)\b[^?.!\n]{0,20}\bthat\s+usually\b|^\s*(?:any\s+)?missing\s+(?:bills|invoices)\s*\??\s*$", _I)
NOT_COME = ("CloseDesk can't tell what hasn't come for sure: it only sees the mail that did. **Month-end**, in the left menu, lists the vendors who bill every month "
            "and whose bill isn't in your mail yet. Pick the month at the top of that page.")


def asks_what_did_not_come(question: str) -> bool:
    """"Who hasn't sent a bill this month?". Not a W-9 or a lien waiver: what mail there is of those is shown (``said_beside``)."""
    if _NOT_HERE.search(question) and not _A_MESSAGE.search(question):
        return True
    return bool(_NOT_SENT.search(question)) and not _A_MESSAGE.search(question) and bool(re.search(rf"\b(?:{_BILLS}|bill|invoice|billed|invoiced|statements?)\b", question, _I))


# What an accounting system knows and mail doesn't, unless a file in it says so.
_IN_THE_BOOKS = when_used(r"\b(?:revenue|net\s+income|profits?|(?:gross\s+)?margins?|budget(?:ed)?|cash\s+flow|payroll\s+cost)\b", _I)
_AP_AGING = when_used(r"\b(?:AP|A/P|payables?)\s+age?ing\b", _I)


def said_beside(store: Store, settings: Settings, question: str, found: list[EmailRecord], today: date) -> str:
    """What to say above the mail found for a question the mail may not answer: one line, with the page that can help; ""
    for any other."""
    from controller_inbox.assistant import _found_in, _names_mail
    from controller_inbox.fraud import attachments_locked

    if none := none_of_theirs(store, settings, question, today):
        return none
    if _NOT_SENT.search(question) and not _A_MESSAGE.search(question):
        return "CloseDesk can't tell what hasn't come: it only sees the mail that did."
    if asks_if_paid(question) and (_names_mail(question) or _SPENT.search(question)):
        return "CloseDesk can't see from the mail what has been paid: **Bills to pay**, in the left menu, has the bills not marked done."
    if _BANK_ASKED.search(question):
        return NO_BANK_DETAILS
    if _AP_AGING.search(question) and (due := [f"{group['label']} {' and '.join(group['totals'])}" for group in bills.board(store, settings, today)["groups"] if group["totals"]]):
        return f"**Bills to pay**, in the left menu, has the bills in your mail by when they are due: {' · '.join(due)}."
    if (word := _IN_THE_BOOKS.search(question)) and not any(_found_in(email, [word[0].lower()]) for email in found if not attachments_locked(email)):
        return f"CloseDesk reads your mail, not your books, and found no file that gives the {word[0].lower()}: your accounting system has it."
    return ""


# "What is Harbor's routing number?", "where do I send the wire?": never answered from mail alone.
_BANK_ASKED = when_used(
    r"\b(?:routing|bank(?:ing)?|ach|wire|wiring|remit(?:tance)?)\s+(?:numbers?|no\.?|details?|info(?:rmation)?|instructions?|accounts?|address)\b|\bnew\s+(?:bank\s+)?(?:account|acct)\b|"
    r"\b(?:account|acct|routing)\s*(?:#|(?:numbers?|no\.?|num)(?!\w))|\biban\b|\bswift\s+(?:code|number|bic)\b|"
    r"\b(?:what|which|whats|where)\b[^?.!\n]{0,40}\b(?:accounts?\b[^?.!\n]{0,40}\b(?:pay|wire|send)|(?:send|wire)\b[^?.!\n]{0,30}\b(?:wire|payments?|money|ach))\b", _I)
_ITS_ACCOUNT = when_used(r"\b(?:accounts?|acct)\b(?!\s+codes?\b)", _I)
_IS_IT_REAL = when_used(
    r"\b(?:trust|real|genuine|legit(?:imate)?|authentic|fake|scam|spam|phish\w*|fraud(?:ulent)?|held|hacked|phone|routing|ach)\b|"
    r"\b(?:number|who)\b[^?.!\n]{0,30}\bcall\b|\bbank\s+(?:change|update)|\bchang\w+\s+(?:(?:their|its|his|her|the)\s+)?banks?\b", _I)
_AROUND_IT = set("new change changed changing account acct number phone details detail information info instruction send sent wire wiring bank banking routing ach remit remittance pay payment trust real "
                 "genuine legit legitimate authentic fake scam fraud fraudulent held hacked call email address contact update updated switch actually really still vendor latest give iban swift code num banks spam phishing true say says said got get use using".split())
NO_BANK_DETAILS = "Take bank details from your own records, not from an email or its files: call the vendor on a number you already have before you use a new or changed account."


def held_from(store: Store, question: str, about: list[EmailRecord]) -> EmailRecord | None:
    """The email held as possible payment fraud from whom a question names, or about the invoice it names, when it asks for
    their bank details or phone number, or whether it is real: the answer is that it is held. ``about``: the emails it
    goes on about or is asked of ("what is their account number?" with a bill of theirs open), when it names nobody."""
    from controller_inbox.assistant import _is_about, asks_about_meetings, keywords

    if not (_BANK_ASKED.search(question) or _ITS_ACCOUNT.search(question) or _IS_IT_REAL.search(question)) or asked.on_a_document(question) or asks_about_meetings(question):
        return None
    terms = [term for term in keywords(question) if term not in _AROUND_IT and term not in _OWED_SAYS]
    if not terms and len({email.sender_name.casefold() for email in about}) != 1:
        return None
    numbers = {invoice_key(term) for term in terms if any(ch.isdigit() for ch in term)} if terms else {invoice_key(email.extracted.primary_invoice) for email in about if email.extracted.primary_invoice}
    theirs = {(about[0].sender_name or about[0].sender_email).casefold()} if not terms else set()
    return next((email for email in store.list_emails(held=True, done=False, limit=200, brief=True)
                 if (terms and _is_about(email, terms)) or (email.sender_name or email.sender_email).casefold() in theirs or (numbers and invoice_key(email.extracted.primary_invoice or "") in numbers)), None)


_A_TIME = when_used(r"day|week|month|quarter|year|20\d\d|january|february|march|april|may|june|july|august|september|october|november|december|yesterday", _I)


def none_of_theirs(store: Store, settings: Settings, question: str, today: date) -> str:
    """"Bills to pay has no bill from “Bayview”", for a question what they are owed; "" when it asks something else."""
    from controller_inbox.assistant import _as_typed, _is_about
    from controller_inbox.waiting_questions import asks_for_writing

    terms = _asked_terms(question)
    if not owes_one(question) or not _WE_OWE.search(question) or any(ch.isdigit() for term in terms for ch in term):
        return ""
    if any(_A_TIME.fullmatch(term) for term in terms) or re.search(r"\b(?:percent\w*|share|average|difference)\b", question, _I):
        return ""  # "last month": Bills to pay has what is owed now
    if asks_for_writing(question):
        return ""  # "a short note to my boss about what we owe": words of the note, no vendor
    rows = _every_bill(store, settings, today)
    if of_vendor(rows, terms) or any(of_vendor(rows, words) for _name, words in each_named(question)) or any(_is_about(email, terms) for email in store.get_emails(list({row["id"] for row in rows})).values()):
        return ""  # "for the Riverside job?": no vendor, but bills name it
    # "Harbour" for Harbor Steel: said, not taken for it.
    first = {word: row["vendor"] for row in rows if not row["vendor"].startswith("Vendor not read") for word in _spaced_words(row["vendor"])}
    near = next((first[close[0]] for term in terms if len(term) > 3 and (close := difflib.get_close_matches(term, first, n=1, cutoff=0.8))), "")
    said = f"Bills to pay has no bill from “{' '.join(_as_typed(term, question) for term in terms)}” that isn't marked done."
    # A held one is not "no bill": it is there, and not to pay.
    if theirs := of_vendor(bills.board(store, settings, today)["held"], terms):
        said += (" You marked what came from them as fraud: don't pay anything because of it." if all(bill.get("said_fraud") for bill in theirs)
                 else " What came from them is held as possible payment fraud: verify by phone before paying anything.")
    return said + (f" It has one from {near}: ask *how much do we owe {near}?* for theirs." if near else "")


def _spaced_words(name: str) -> list[str]:
    return [word for word in re.findall(r"[a-z]+", name.lower()) if len(word) > 3]


def owes_answer(note: str, listed, sources: list[EmailRecord], numbers: dict[str, int], *, for_model: bool = False) -> str:
    """What one vendor is owed: the sum first, then its bills, what isn't counted, and what their statement says."""
    from controller_inbox.assistant import MAX_DUE, _bill_line

    rows, rest = [row for row in listed.bills if bills.is_owed(row)], [row for row in listed.bills if not bills.is_owed(row)]
    owed = []
    every = bills.by_vendor(rows)
    for theirs in every:
        sums, unread = bills.totals(theirs), sum(1 for row in theirs if row["amount"] is None)
        what = " and ".join(sums) or "an amount that couldn't be read"
        owed.append(f"**{bills.vendor_said(theirs, every)}** {what} on {_many(theirs)}" + (f" (the amount of {unread} couldn't be read)" if unread and sums else ""))
    if owed:
        several = f"{len(owed)} vendors fit “{listed.who}”. " if len(owed) > 1 and not listed.together else ""
        in_all = f", {' and '.join(bills.totals(rows))} in all" if len(owed) > 1 and listed.together else ""
        lead = f"{several}You owe {', and '.join(owed)}{in_all}"
        words = set(re.findall(r"\w+", listed.who.casefold()))
        if words and all(words <= set(re.findall(r"\w+", row["billed_to"].casefold())) for row in rows):  # a customer's name, no vendor's
            lead = f"Billed to “{listed.who}”: {' and '.join(bills.totals(rows))} to pay. That is {', and '.join(owed)}"
        lines = [f"{note} {lead}, as Bills to pay has it:", *(_bill_line(row, numbers, "overdue" if row["group"] == "overdue" else "") for row in rows[:MAX_DUE])]
        if len(rows) > MAX_DUE:
            lines.append(f"The first {MAX_DUE} are listed: Bills to pay, in the left menu, has them all.")
        if rest:
            lines.append("Not counted, as in Bills to pay:")
    else:
        every = bills.by_vendor(rest)
        names = " and ".join(f"**{bills.vendor_said(theirs, every)}**" for theirs in every)
        held = all(row["hold"] for row in rest)
        lines = [f"{note} {names}: {' and '.join(bills.totals(rest)) or 'no amount could be read'} on {_many(rest)}, on hold, so Bills to pay doesn't count {'it' if len(rest) == 1 else 'them'} as owed now:" if held
                 else f"{note} Bills to pay counts nothing as owed to {names} now. Not counted:"]
    lines += [_bill_line(row, numbers, "due long ago, most likely paid already" if row["group"] == "old" and row["counted"] else "") for row in rest[:MAX_DUE]]
    if len(rest) > MAX_DUE:
        lines.append(f"- and {len(rest) - MAX_DUE} more")
    if listed.none_from:
        lines.append(f"Bills to pay has no bill from {' or '.join(f'“{name}”' for name in listed.none_from)} that isn't marked done.")
    statement = next((email for email in sources if email.id == listed.statement[0]), None)
    if statement is not None and statement.id in numbers:
        came = f", which came {listed.statement[1]}," if listed.statement[1] else ""
        lines.append(f"Their last statement{came} says {statement.extracted.primary_amount_text} [{numbers[statement.id]}]. It can have bills that didn't come by mail.")
    if not for_model:
        lines.append("Bills to pay, in the left menu, lists every bill you haven't marked done.")
    return "\n".join(lines)


def beside(store: Store, settings: Settings, emails: list[EmailRecord], today: date) -> dict[str, list[dict[str, Any]]]:
    """How the bills of the emails an answer uses stand, by email: those on hold, with an OK, with figures that don't
    match, or named by a held email, payable in parts, with a credit, in a payment run, or not added up (replaced, another copy)."""
    from controller_inbox.fraud import attachments_locked

    ids = store.bringing_invoices([email.id for email in emails if email.source not in ("chat", "calendar") and not attachments_locked(email)])
    if not ids:
        return {}
    out: dict[str, list[dict[str, Any]]] = {}
    rows = [row for group in bills.board(store, settings, today)["groups"] for row in group["bills"] if row["id"] in ids]
    parts: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for row in rows:
        if row["invoice"] and row["counted"] and row["due"] and row["amount"] is not None:
            parts.setdefault((row["id"], invoice_key(row["invoice"])), []).append(row)
    for row in rows:
        # A bill payable in parts has a row for each: the email's own line gives only one of their sums and days.
        theirs = parts.get((row["id"], invoice_key(row["invoice"] or "")), [])
        if len({one["due"] for one in theirs}) < 2:
            theirs = []
        if theirs and row is theirs[0]:
            each = ", ".join(f"{one['amount_label']} due {day_words(one['due'], date.fromisoformat(one['due']))}" for one in sorted(theirs, key=lambda one: one["due"]))
            row = {**row, "in_parts": each}
        if row["hold"] or row["ok"] or row["check"] or row["warned"] or row.get("in_parts") or row["credit"] or row.get("in_run") or not row["counted"] and row["note"]:
            out.setdefault(row["id"], []).append(row)
    return out


def done_said(store: Store, emails: list[EmailRecord]) -> dict[str, str]:
    """What to say beside the line of an invoice email you marked done: it is on Bills to pay no longer, whatever day the
    email gives."""
    from controller_inbox.fraud import attachments_locked

    ids = store.bringing_invoices([email.id for email in emails if email.source not in ("chat", "calendar") and not attachments_locked(email)])
    done = store.done_ids() if ids else set()
    return {one: "marked done: no longer on Bills to pay" for one in ids if one in done}


_MAY_PAY = when_used(r"\b(?:safe|ok|okay|can|could|should|may|clear(?:ed)?|good|ready)\b[^?.!\n]{0,40}\b(?:pay|paid|paying|release)\b", _I)


def against_paying(question: str, answer: str, stands: Stands | None, beside: dict[str, list[dict[str, Any]]]) -> str:
    """What to add below a model's answer to "is it safe to pay Pinnacle?" that doesn't say a bill it is about is on hold,
    or is named by a held email; "" when it says so, or nothing stands against it."""
    if not _MAY_PAY.search(question) or re.search(r"\b(?:holds?|held|fraud|verify)\b", answer, _I):
        return ""
    rows = [row for row in stands.rows if stands.named] if stands is not None else [row for theirs in beside.values() for row in theirs]
    lines = []
    for row in rows:
        name = " ".join(part for part in (row["vendor"], row["invoice"] or row["pay_app"]) if part)
        if row.get("warned"):
            lines.append(f"- {name}: an email that names it is held as possible payment fraud. Call {row['vendor']} on a number you already have before paying.")
        if row.get("hold"):
            lines.append(f"- {name}: {row['hold']['line']}")
    return "\n\nBefore you pay, Bills to pay says:\n" + "\n".join(lines[:5]) if lines else ""


def said_of(rows: list[dict[str, Any]]) -> str:
    """How the bills of one email stand, in the page's words: "SE-2201: On hold: you, Dec 21: short shipped"."""
    out = []
    for row in rows:
        said = [f"payable in parts: {row['in_parts']}" if row.get("in_parts") else "", row["check"], "" if row["counted"] else row["note"], bills.WARNED if row["warned"] else "", bills.run_said(row.get("in_run", 0)),
                *(one["line"].rstrip(".") for one in (row["hold"], row["ok"], row["credit"]) if one)]
        name = row["invoice"] or row["pay_app"]
        out.append((f"{name}: " if name else "") + "; ".join(part for part in said if part))
    return " · ".join(out)


# "Did Cobalt send their invoice?": the vendor, then only their invoice (no W-9, no "did we send", no "to Summit").
_SENT_ASKED = when_used(
    r"^\W*(?:(?:and|so|ok|okay|also)\W+)*(?:did|has|have)\s+(?P<who>[^?.!\n]{2,40}?)\s+(?:(?:already|yet|ever|actually)\s+)?"
    r"(?P<verb>send|sent|bill(?:ed)?|invoiced?)(?:\s+(?:us|me))?(?:\s+(?:in\s+)?(?:their|thier|the|a|an|its|his|her|our))?"
    r"(?:\s+(?:(?P<which>this|last)\s+month(?:['’]?s)?|(?P<named>january|february|march|april|may|june|july|august|september|october|november|december)(?:['’]s)?))?"
    r"(?P<thing>\s+(?:invoices?|bills?))?"
    r"(?:\s+(?:yet|already|(?:in|for)\s+(?P<month>january|february|march|april|may|june|july|august|september|october|november|december)|(?P<when>this|last)\s+month|to\s+us|to\s+me))*\W*$", _I)


_AND_WHO = when_used(r"^\W*(?:and|what\s+about|how\s+about)\s+(?P<who>[\w'’& .]{2,40}?)\W*$", _I)


# "Did we get Cobalt's invoice?", "did Cobalt's invoice come?": the same question, asked from our side.
_MONTHS = r"(?:january|february|march|april|may|june|july|august|september|october|november|december)"
_ITS_WHEN = rf"(?P<rest>(?:\s+(?:yet|already|(?:in|for)\s+{_MONTHS}|(?:this|last)\s+month|to\s+us))*)\W*$"
_DID_WE_GET = when_used(
    r"^\W*(?:(?:and|so|ok|okay|also)\W+)*(?:did\s+we\s+(?:get|receive)|have\s+we\s+(?:got(?:ten)?|received))\s+(?P<what>[^?.!\n]{2,70}?)" + _ITS_WHEN, _I)
_DID_IT_COME = when_used(
    r"^\W*(?:(?:and|so|ok|okay|also)\W+)*(?:did|has)\s+(?P<what>[^?.!\n]{2,70}?)\s+(?:come|came|arrived?|show(?:ed|n)?\s+up)(?:\s+(?:in|through))?" + _ITS_WHEN, _I)
_FROM_THEM = when_used(rf"(?:(?:the|an?|their)\s+)?(?:(?P<month>{_MONTHS})(?:['’]s)?\s+)?(?:invoice|bill)\s+from\s+(?P<who>.+?)(?:\s+for\s+(?P<after>{_MONTHS}))?", _I)
_THEIR_BILL = when_used(rf"(?:(?:the|an?)\s+)?(?:(?P<month>{_MONTHS})(?:['’]s)?\s+)?(?P<who>.+?)(?:['’]s?)?\s+(?:(?P<later>{_MONTHS})(?:['’]s)?\s+)?(?:invoice|bill)(?:\s+for\s+(?P<after>{_MONTHS}))?", _I)


def _as_they_sent(question: str) -> tuple[str, str]:
    """The question as "did Cobalt send their invoice?", and the name as typed; the question itself and "" when it
    isn't one of ours. Not what we sent them, a credit memo, or a payment."""
    asked_it = _DID_WE_GET.match(question) or _DID_IT_COME.match(question)
    if asked_it is None:
        return question, ""
    what = _FROM_THEM.fullmatch(asked_it["what"]) or _THEIR_BILL.fullmatch(asked_it["what"])
    if what is None or re.search(r"\b(?:our|my|we|us|your|to)\b", what["who"], _I):
        return question, ""
    month = what["month"] or what.groupdict().get("later") or what["after"] or ""
    return f"did {what['who']} send their {month} invoice{asked_it['rest']}", what["who"]


def _month_end_says(page: dict, names: set[str], *, one_came: bool = False) -> list[str]:
    """What Month-end lists of this vendor: of each account by name, when it has one for each. ``one_came`` when a bill of
    theirs did come: the page may still wait for another, and that is said as such."""
    out = []
    for where, words_said in (("expected", "Month-end lists {} as missing"), ("waiting", "Month-end says {} isn't due yet"), ("unsure", "Month-end isn't sure {} is missing")):
        for row in page[where]:
            one_account = ", account ending " in row["vendor"]
            if set(row["names"]) & names:
                said = words_said.format(row["vendor"] if one_account else "another from them" if one_came else "it")
                yours = (" You ticked it." if row["ticked"] else "") + (f" Your note: {put(row['note']).rstrip('.')}." if row["note"] else "")
                out.append(f"{put(said)}: {row['usual']}." + (f" {row['why'].rstrip('.')}." if row["why"] else "") + yours)
    return out


def put(said: str) -> str:
    """Words of the mail or your own in an answer: brackets and stars in them make no number of an email, and no bold."""
    return re.sub(r"\[(\d+)\]", r"(\1)", " ".join(said.split())).replace("**", "")


def did_they_send(store: Store, settings: Settings, question: str, today: date) -> tuple[str, list[str]] | None:
    """Whether the invoice of the vendor a question names has come: yes with the day, or no and since when, and what
    Month-end says of it. The words, and the emails they rest on. None for any other question, or no such vendor."""
    from controller_inbox import monthly_bills

    question, typed = _as_they_sent(question)
    asked_it = _SENT_ASKED.match(question)
    if asked_it is None or (asked_it["verb"].lower() in ("send", "sent") and not asked_it["thing"]):
        return None
    words = [word for word in re.findall(r"[a-z0-9&]+", re.sub(r"['’]s\b", "", asked_it["who"].lower())) if word not in ("the", "our", "friends", "at", "folks", "people")]
    if not words:
        return None
    every = bills_read(store, settings, today)

    def fits(name: str) -> bool:
        theirs = re.findall(r"[a-z0-9&]+", name.lower())
        return all(word in theirs for word in words)

    known = monthly_bills.by_vendor(every)
    vendors = [vendor for vendor in known if fits(vendor.shown)]
    if not vendors and typed and words[-1].endswith("s"):  # "cobalts invoice", typed without the apostrophe
        words[-1] = words[-1][:-1]
        vendors = [vendor for vendor in known if fits(vendor.shown)]
    if len(vendors) != 1:
        return None
    named = plain_letters(asked_it["named"] or asked_it["month"] or "")
    month = today.replace(day=1)
    if named:
        number = "jan feb mar apr may jun jul aug sep oct nov dec".split().index(named[:3]) + 1
        month = date(today.year - (number > today.month), number, 1)
    elif (asked_it["which"] or asked_it["when"] or "").lower() == "last":
        month = (month - timedelta(days=1)).replace(day=1)
    return whether_sent(store, settings, vendors[0], today, month, named=bool(named), asked_none=not (named or asked_it["which"] or asked_it["when"]))


def bills_read(store: Store, settings: Settings, today: date, *, since: date | None = None) -> list:
    """The bills of the last thirteen months, or since an earlier day, as Month-end reads them."""
    from controller_inbox import company, month_end

    first = min(today - timedelta(days=400), (since or today) - timedelta(days=1))
    ids = store.invoice_ids_between(first.isoformat(), (today + timedelta(days=2)).isoformat())
    return month_end._read_bills(store, settings, ids, today, bills.held_near(store), company.ours(store, settings))


def mail_begins(store: Store, settings: Settings, today: date, month: date) -> str:
    """That the mail here starts after ``month`` began, so that a bill of it may only not be here; "" when it doesn't."""
    from controller_inbox.actions import received_day

    first = received_day(store.mail_span()[0], settings.tz, fallback=today)
    return f"The mail here starts {first:%b} {first.day}, {first.year}." if first > month + timedelta(days=6) else ""


def _month_said(month: date, today: date) -> str:
    """"November", with its year when that is some time ago or still to come."""
    ago = (today.year - month.year) * 12 + today.month - month.month
    return f"{month:%B}" if 0 <= ago < 9 else f"{month:%B} {month.year}"


def replaced_refs(store: Store, settings: Settings, every: list, today: date) -> set[tuple[str, str]]:
    """The bills that a later one took the place of: as Bills to pay has it, and, for those marked done, which aren't
    on that board any more, as Month-end tells it."""
    from controller_inbox import month_end

    page = bills.board(store, settings, today)
    gone = {(row["id"], row["key"]) for row in (*(row for group in page["groups"] for row in group["bills"]), *page["extra"]) if row["replaced"]}
    return gone | {one.ref for one in every} - {one.ref for one in month_end._not_replaced(store, settings, every, bills.held_near(store))}


def said_of_them(store: Store, settings: Settings, today: date) -> dict[tuple[str, str], str]:
    """What Bills to pay says of a bill that may not be owed after all: one with another number says it replaces it,
    they wrote that it is cancelled, or a credit leaves nothing of it."""
    out = {}
    for row in (row for group in bills.board(store, settings, today)["groups"] for row in group["bills"]):
        said = [part for part in re.split(r"\.\s+", row["note"]) if bills.REPLACES in part]
        said += [row["cancelled"]] if row.get("cancelled") else []
        said += [row["credit"]["line"]] if row["credit"] and not re.search(r"[1-9]", row["credit"]["left_label"] or "?1") else []
        if said:
            out[row["id"], row["key"]] = put(". ".join(said))
    return out


_FOR_A_MONTH = when_used(rf"\b(?:for|in|during)\s+(?:the\s+month\s+of\s+)?(?P<month>{'|'.join(name for name in asked.MONTHS_ALL if name != 'may')}|may(?=\s+20\d\d))(?:,?\s+(?P<year>20\d\d))?\b", re.I)


def months_in(one) -> set[date]:
    """The months a bill names ("hosting for January 2027", "gas used in December") without saying so of its time as
    ``says`` reads it: enough to doubt whose month it is, and no more."""
    out, near = set(), one.dated or one.day
    for found in _FOR_A_MONTH.finditer(one.paper):
        number = asked.MONTHS_ALL.index(plain_letters(found["month"])) + 1
        years = [int(found["year"])] if found["year"] else [near.year - 1, near.year, near.year + 1]
        out.add(min((date(year, number, 1) for year in years), key=lambda month: abs((near - month).days)))
    return out


def whether_sent(store: Store, settings: Settings, vendor, today: date, month: date, *, named: bool, asked_none: bool = False, within: bool = False) -> tuple[str, list[str]] | None:
    """Whether a vendor's invoice of ``month`` came, in words, and the emails they rest on. ``named``: the month was said
    by name, so a bill for it that came later counts. ``asked_none``: no month was said. 
    ``within``: it was "in December", so what came then for another month counts too."""
    from controller_inbox import month_end, monthly_bills

    # A bill a corrected invoice replaced isn't the one that came: the corrected one is, with its amount.
    replaced, or_that = replaced_refs(store, settings, vendor.bills, today), said_of_them(store, settings, today)
    vendor = dataclasses.replace(vendor, bills=[one for one in vendor.bills if one.ref not in replaced])
    theirs = monthly_bills._once(one for one in vendor.bills if not one.not_bill and not one.asks and one.counts)
    if not theirs:
        return None
    came = [one for one in theirs if (one.day.year, one.day.month) == (month.year, month.month)]
    if named and not within:  # "the November invoice", which may have come in December
        came = [one for one in theirs if is_for(one, month)] or [one for one in came if not _for_another(one, month)]
    else:  # "did they bill us in December?": what came then, and what came before or later for it
        came = [one for one in theirs if one in came or is_for(one, month)]
    # "Your December invoice is delayed" has no number and no amount: it may be no bill, unless theirs never have one.
    lacks = {one.ref: said for one in theirs if (said := monthly_bills.unlike(one, theirs))}
    real = [one for one in theirs if one.ref not in lacks]
    bare = [one for one in came if one.ref in lacks]
    came = [one for one in came if one.ref not in lacks]
    # What it names isn't surely the month it is for: "hosting for January 2027", dated December 31.
    others = {one.ref for one in came if not says(one) and (told := months_in(one)) and month not in told} if named and not within else set()
    # Dated January 2, for "gas used in December"; or in the first days of January, saying nothing of its time.
    after = month_end._next(month)
    maybe = [one for one in real if not came and named and not says(one) and (month in months_in(one) or not months_in(one) and after <= one.day < after + timedelta(days=10))]
    # A bill of November 30 that came December 1 and doesn't say what it is for: whose month it is can't be told.
    unsure = named and not within and bool(came) and all(one.ref in others or one.dated is not None and not is_for(one, month) for one in came)

    def said_of(one) -> str:
        what = " ".join(part for part in (one.number, one.amount_label) if part)
        return f"{what + ', ' if what else ''}came {day_words(one.day.isoformat(), today)}" + (f" (it says \u201c{put(says(one))}\u201d)" if _for_another(one, month) else f" (dated {one.dated:%b} {one.dated.day})" if unsure and one.dated else "") + (f" ({or_that[one.ref]})" if one.ref in or_that else "")

    def number_of(email_id: str) -> str:
        """The number of the email a bill came in: two bills of one email have the same."""
        if email_id not in ids:
            ids.append(email_id)
        return f"[{ids.index(email_id) + 1}]"

    def number(one) -> str:
        return number_of(one.id)

    out, ids, name = [], [], put(vendor.shown)
    page = month_end.board(store, settings, today, month) if month <= today else {}  # it has nothing on a month to come
    if came:
        shown = came[-3:]
        more = len(came) - len(shown)
        if unsure:
            out.append(f"One came then, but CloseDesk can't tell whether it is for {_month_said(month, today)}.")
        out.append(f"{'' if unsure else 'Yes. '}**{name}**'s invoice {'; and '.join(f'{said_of(one)} {number(one)}' for one in shown)}{f'; and {more} more before' if more else ''}.")
        seen = {one.id for one in shown}
        again = [one for one in vendor.bills if one.id not in seen and not one.asks and any(monthly_bills.is_copy(one, first) for first in shown)][:3]
        out += [f"Another copy of it came {day_words(one.day.isoformat(), today)} {number(one)}." for one in again]
    elif bare:
        shown = bare[-1]
        out.append(f"An email from **{name}** that may be the invoice came {day_words(shown.day.isoformat(), today)} {number(shown)}, but no {lacks[shown.ref]} was read in it: open it to see whether it is for {_month_said(month, today)}.")
    elif maybe:
        out.append(f"CloseDesk can't tell whether the invoice of **{name}** for {_month_said(month, today)} is here: none says that it is, but it may be {said_of(maybe[0])} {number(maybe[0])}.")
    else:
        last = (real or theirs)[-1]
        begins = mail_begins(store, settings, today, month)
        unsure_too = any(set(row["names"]) & vendor.names for row in page["unsure"]) if page else False  # Month-end says why, below
        out.append(f"{'Not that CloseDesk can see: no' if begins or unsure_too else 'No. No'} invoice from **{name}** for {_month_said(month, today)} is in your mail. The last one, {said_of(last)} {number(last)}.")
        out += [begins] if begins else []
        out += [page["stops"]] if page and page["stops"] else []
    out += _month_end_says(page, vendor.names, one_came=bool(came)) if page else []
    if not came and page and any(set(row["names"]) & vendor.names for row in page["expected"]):
        out += [f"It may be in a file CloseDesk couldn't read: {put(one['label'])}, {one['day']} {number_of(one['email_id'])}." for one in page["unread"][:3]]
    now = today.replace(day=1)
    if named and not came and page and not (set().union(*(row["names"] for key in ("expected", "waiting", "unsure") for row in page[key])) & vendor.names):
        # A bill for December that comes in January is on January's page.
        after = month_end._next(month)
        if after <= now:
            out += [f"For {after:%B}, {line}" for line in _month_end_says(month_end.board(store, settings, today, after), vendor.names)]
    if asked_none and (closing := month_end.opens_on(today)) < month:  # the month people are closing is the one before
        out += [f"For {closing:%B}, {line}" for line in _month_end_says(month_end.board(store, settings, today, closing), vendor.names, one_came=any(_came_for(one, closing) for one in real or theirs))]
    if said := held_of(store, vendor):
        out.append(said)
    return "\n".join(out), ids


def says(one) -> str:
    """What a bill says of the time it is for: its period, or the day of the work or the delivery; "" when nothing."""
    from controller_inbox.billing_period import UNCLEAR

    if one.period is not None:
        return "" if one.period is UNCLEAR else one.period.words
    return one.work[1] if one.work is not None else ""


def says_month(one, month: date) -> bool:
    """Whether what a bill says of its time (``says``) is in ``month``, as Month-end tells it."""
    if not says(one):
        return False
    return bool(one.period.in_month(month)) if one.period is not None else (one.work[0].year, one.work[0].month) == (month.year, month.month)


def is_for(one, month: date) -> bool:
    """Whether a bill is for ``month``: by what it says, or else by its date."""
    return says_month(one, month) if says(one) else one.dated is not None and (one.dated.year, one.dated.month) == (month.year, month.month)


def _for_another(one, month: date) -> bool:
    """Whether a bill says that it is for another time than ``month``."""
    return bool(says(one)) and not says_month(one, month)


def _came_for(one, month: date) -> bool:
    return (one.day.year, one.day.month) == (month.year, month.month) and not _for_another(one, month)


def held_of(store: Store, vendor) -> str:
    """That an email from this vendor is held as possible payment fraud, and nothing of it; "" when none is."""
    from controller_inbox import monthly_bills

    theirs = [row for row in store.held_mail() if vendor.names & monthly_bills._goes_by(row["sender_name"] or "", row["sender_email"] or "")]
    if not theirs:
        return ""
    # An address no other mail of theirs came from (a 1 for an l) may not be theirs at all.
    seen = {monthly_bills.mailbox_of(one.sender_email) for one in store.get_emails([bill.id for bill in vendor.bills]).values()}
    said = "from them" if any(monthly_bills.mailbox_of(row["sender_email"] or "") in seen for row in theirs) else "that goes by their name, from another address,"
    if fraud.all_marked(store, [email for row in theirs if (email := store.get_email(row["id"])) is not None]):
        return f"You marked an email {said} as fraud, so it isn't shown here."
    return f"An email {said} is held as possible payment fraud and isn't shown here: check by phone, on a number you already have."
