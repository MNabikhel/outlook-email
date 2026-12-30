"""Short everyday asks to Ask CloseDesk with no model: "thx", "draft a reply to the second one", "how much?", "who sent
that?", "is the Lakeside wire legit?", "how many open tasks do I have?". The answer comes first, in a line or two, with
the email it is from. What isn't in the mail is said to be missing. Anything else is left to the rest of the chat.

Of mail held as possible payment fraud only what the chat says of it anyway is said: that it is held, why, and what to do."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from controller_inbox import asked, bills, clock, services, table_lookup
from controller_inbox.actions import marked_fraud
from controller_inbox.config import Settings
from controller_inbox.fraud import attachments_locked, doubted, hold_reasons
from controller_inbox.models import ActionStatus, DocumentType, EmailRecord
from controller_inbox.money import fmt_money
from controller_inbox.page_asks import Told
from controller_inbox.patterns import when_used
from controller_inbox.store import Store

_I = re.IGNORECASE
_START = r"^\W*(?:(?:and|so|ok|okay|but|then|hey|hi|well|um|now|also)\W+){0,3}"
_CAN_YOU = r"(?:(?:please|pls|plz|can\s+you|could\s+you|would\s+you|will\s+you|help\s+me(?:\s+to)?|i\s+(?:need|want)\s+(?:you\s+)?to|i(?:['’]d|\s+would)\s+like\s+(?:you\s+)?to|let['’]?s|just|go\s+ahead\s+and)\s+){0,3}"
_END = r"(?:\s+(?:pls|plz|please|thanks|thx|then|now|today|again)){0,2}\W*$"


def _whole(*patterns: str) -> re.Pattern[str]:
    return when_used(_START + "(?:" + "|".join(patterns) + ")" + _END, _I)


@dataclass
class Asked:
    """A question and what it stands on. ``before``: the last answer's emails, in its order; ``earlier``: the questions so
    far, each with the emails of the answer before it."""

    store: Store
    settings: Settings
    day: date
    question: str
    opened: EmailRecord | None = None
    before: list[str] = field(default_factory=list)
    earlier: list[tuple[str, list[str]]] = field(default_factory=list)
    files: bool = False  # files were added to the chat: they are what it is about


def answer(asked_: Asked) -> Told | None:
    """The answer, or None for a question that isn't one of these."""
    if len(asked_.question) > 300:
        return None
    if asked_.files:
        return _small_talk(asked_)
    from controller_inbox.quick_lists import ANSWERS

    for one in (_small_talk, ANSWERS[0], _drafted, _no_new_bank_details, _held_open, *ANSWERS[1:], _counted, _add_mail, _to_skip, _who_waits, _nobody_answered,
                _to_approve, _without_file, _close_day, _due_first, _bills_in, _to_accrue, _not_so_far_back, _matches_po, _approve_it, _is_it_real, _ready_to_send, _fact, _paper, _not_here):
        if (told := one(asked_)) is not None:
            return told
    return None


# Slips --------------------------------------------------------------------------------------------------------------

_ASKING_WORDS = frozenset("""
    account accounts amount amounts answer answered answering anybody anyone anything approval approvals approve approved attached attachment attachments
    balance balances before between calendar change changed charge charged confirm cover deadline deadlines details differ discount discounts document documents
    draft drafts due duplicate duplicates email emails ending everything expense expenses expire expires finish first friday friendlier important
    invoice invoices latest meeting meetings message messages missing monday month morning number numbers overdue paying payment payments payroll
    pending period please priority question questions receipt receipts receive received remind reminder reply replies report reports request
    requests respond response schedule second send sender shorter something statement statements suspicious tasks thanks thursday today tomorrow
    total totals tuesday unpaid urgent vendor vendors waiting wednesday yesterday
""".split())
_SLIPS = {"tommorow": "tomorrow", "tommorrow": "tomorrow", "wensday": "wednesday", "wendesday": "wednesday", "acct": "account", "accts": "accounts", "stmt": "statement"}


def _one_slip(typed: str, real: str) -> bool:
    """One letter left out, added or changed, or two that changed places."""
    if abs(len(typed) - len(real)) > 1 or typed[0] != real[0]:
        return False
    at = next((n for n, (a, b) in enumerate(zip(typed, real, strict=False)) if a != b), min(len(typed), len(real)))
    rest, other = typed[at:], real[at:]
    return rest[1:] == other or rest == other[1:] or rest[1:] == other[1:] or (rest[:2] == other[:2][::-1] and rest[2:] == other[2:])


def spelled(store: Store, question: str) -> str:
    """The question with its slips put right ("statment", "anyting", "aprove"): only a word that no email has and that
    is one letter off exactly one word people ask with. A name, or a word the mail uses, stays as typed."""

    def right(match: re.Match[str]) -> str:
        word = match[0]
        if word in _SLIPS:
            return word if store.search_ranked([word], limit=1) else _SLIPS[word]
        if len(word) < 6 or word in _ASKING_WORDS or any(word == real + end for real in _ASKING_WORDS for end in ("s", "d", "ed", "ing", "es", "r")) or word.endswith(("ied", "ies")):
            return word
        near = [real for real in _ASKING_WORDS if _one_slip(word, real)]
        return near[0] if len(near) == 1 and not store.search_ranked([word], limit=1) else word

    if len(question) > 300:
        return question
    from controller_inbox.quick_lists import reworded

    return reworded(re.sub(r"(?<![\w@.’'-])[a-z]{4,}(?![\w@’'-]|\.\w)", right, question))


# What an email says ---------------------------------------------------------------------------------------------------

_RULES = {"missing_attachment", "caution_rule", "duplicate_rule", "cash_app", "fraud_rule", "not_read_rule"}  # tasks whose day is CloseDesk's own


def _name(email: EmailRecord) -> str:
    return email.sender_name or email.sender_email or "unknown sender"


def _about(email: EmailRecord, n: int = 1) -> str:
    return f"**{email.titled}**, from {_name(email)} [{n}]"


def _open_tasks(email: EmailRecord) -> list:
    return [task for task in email.actions if task.status == ActionStatus.OPEN]


def _due(email: EmailRecord) -> str:
    """The day the email itself gives, not one CloseDesk set for a check."""
    days = sorted(task.own_day or task.due_date for task in email.actions if task.due_date and task.source not in _RULES)
    return email.due_day or (days[0] if days else "")


def _long(day: str) -> str:
    at = date.fromisoformat(day)
    return f"{at:%A} {at:%B} {at.day}, {at.year}"


def _quote(text: str, width: int = 220) -> str:
    text = " ".join(text.split())
    return f"“{text if len(text) <= width else text[:width].rsplit(' ', 1)[0] + ' …'}”"


def _sentences(email: EmailRecord) -> list[str]:
    from controller_inbox.assistant import _sentences as of

    return [] if attachments_locked(email) else of(email)


def _is_automated(email: EmailRecord) -> bool:
    from controller_inbox.assistant import _automated

    return _automated(email)


def _held_told(it: Asked, email: EmailRecord, lead: str = "") -> Told:
    """What the chat says of held mail, whatever was asked of it."""
    from controller_inbox.assistant import _unworded, held_answer

    return Told(f"{lead}\n\n{held_answer(it.store, email)}".strip(), [_unworded(email)])


# Which email a question is about -------------------------------------------------------------------------------------

_SAYS_WHICH = frozenset("""
    invoice bill bills invoices email mail message letter notice amount total due date deadline number many much pay paid paying payment owe owed when who what
    did does answer answered reply replied respond responded response back want wants need needs asking ask asked after sent send wrote write
    from about legit real genuine safe scam fraud fake fraudulent trust really thing one actually ever still yet please us our my me the attachment
    attached file files pdf attach period dates cover covers range up down go went gone change changed increase decrease difference beginning end
    ending start opening closing between approve approved approval okay sign off match matches agree same expecting expect expects show open
    account know say said tell exactly again anything it its this that he she they them his her him their hold
    respond by until before get gotten got hear heard figure price cost worth charge charged receive received arrive arrived come came phishing suspicious
    draft note call called sure look looks requested request requesting ask asks list wanted proposed include included contain contains inside
    last latest recent newest current missing where wheres find there really confirm confirmed ok fine good believe
""".split())
_KINDS = [
    (when_used(r"\b(?:external\s+)?audit(?:ors?|ing)?(?:['’]s)?\b|\bpbc\b", _I), DocumentType.AUDIT_REQUEST),
    (when_used(r"\bbank\s+statements?\b|\bstatement\s+from\s+the\s+bank\b", _I), DocumentType.BANK_STATEMENT),
    (when_used(r"\bpay\s?roll(?:\s+(?:register|report|run))?\b", _I), DocumentType.PAYROLL),
    (when_used(r"\bexpense\s+(?:report|claim)s?\b", _I), DocumentType.EXPENSE_REPORT),
    (when_used(r"\b(?:remittance(?:\s+advice)?|remit\s+advice)\b", _I), DocumentType.REMITTANCE_ADVICE),
    (when_used(r"\btax\s+(?:notice|letter|office|people)\b", _I), DocumentType.TAX_DOCUMENT),
]
# Which of several emails of one company is meant: its PO, not its invoice.
_SORTS = [
    (when_used(r"\b(?:p\.?o\.?|purchase\s+order)\b", _I), DocumentType.PURCHASE_ORDER),
    (when_used(r"\b(?:invoice|inv|bill)\b", _I), DocumentType.AP_INVOICE),
    (when_used(r"\b(?:wire|ach|transfer)\b", _I), DocumentType.WIRE_ACH_REQUEST),
]
_IT = when_used(r"\b(?:it|its|this|that|these|those|he|she|they|them|him|her|his|their|the\s+(?:e-?mail|message|sender|one|attachment|file|notice|letter))\b", _I)
_NTH = when_used(r"\b(?:the\s+)?(?:(?P<word>first|second|third|fourth|fifth|sixth|last|1st|2nd|3rd|4th|5th|6th)(?:\s+(?:one|e-?mail|message|person))?|(?:number|no\.?|#)\s?(?P<n>\d))(?!\s+(?:bill|quarter|half|week|time|notice|reminder))\b", _I)
_PLACES = {"first": 0, "1st": 0, "second": 1, "2nd": 1, "third": 2, "3rd": 2, "fourth": 3, "4th": 3, "fifth": 4, "5th": 4, "sixth": 5, "6th": 5, "last": -1}


def _words(text: str) -> list[str]:
    """What is left of a question to look for once the asking is taken out."""
    from controller_inbox.assistant import keywords

    kept = []
    for word in keywords(re.sub(r"['’]s\b|\b(?:today|yesterday|tomorrow|tonight|everyone|everybody|everything)\b", "", text, flags=_I)):
        if word not in _SAYS_WHICH and f"{word}s" not in _SAYS_WHICH:
            kept.append(word)
    return kept


def _once(emails: list[EmailRecord]) -> list[EmailRecord]:
    """Without the further copies of an invoice: the first that came stands for them."""
    out: dict[str, EmailRecord] = {}
    for email in sorted(emails, key=lambda email: email.received_at or ""):
        key = f"{email.sender_email}|{email.extracted.primary_invoice}" if email.category == DocumentType.AP_INVOICE and email.extracted.primary_invoice else email.id
        out.setdefault(key, email)
    return [email for email in emails if email in out.values()]


def _look_for(it: Asked, text: str) -> list[EmailRecord]:
    """The emails that have every word ``text`` looks for, those who sent it or are titled so first; held mail by its
    sender and subject alone. None when a word is in none of them: then it is about something else."""
    from controller_inbox.assistant import _has_term, _is_about, _spaced

    kinds = [kind for pattern, kind in _KINDS if pattern.search(text)]
    rest = text
    for pattern, _kind in _KINDS:
        rest = pattern.sub(" ", rest)
    words = _words(rest)
    if kinds:
        found = [email for kind in kinds for email in it.store.list_emails(category=kind.value, limit=20)]
    elif words:
        found = it.store.search_ranked(words, limit=12)
    else:
        return []
    found = [email for email in found if _is_about(email, words)]
    head = {email.id: sum(_has_term(_spaced(f"{email.sender_name} {email.sender_email} {email.subject}"), word) for word in words) for email in found}
    most = max(head.values(), default=0)
    if words and not most and len(found) > 1:
        return []  # in the text of several, in the name of none: a search
    found = _once([email for email in found if head[email.id] == most])
    if len(found) > 1:
        for pattern, kind in _SORTS:
            if pattern.search(text) and (some := [email for email in found if email.category == kind]):
                return some
    return found


def _listed(it: Asked, text: str) -> list[EmailRecord]:
    """What "the second one" counts in: the last answer, or the last list before it when that answer was of one email."""
    ids = it.before
    if len(ids) < 2 and re.search(r"\bone\b", text, _I):
        ids = next((said for _question, said in reversed(it.earlier) if len(said) > 1), ids)
    emails = it.store.get_emails(ids)
    return [emails[one] for one in ids if one in emails]


def _which(it: Asked, text: str = "") -> list[EmailRecord]:
    """The email a question is about: the one it names, the open one, or the last answer's."""
    text = text or it.question
    emails = it.store.get_emails(it.before)
    before = [emails[one] for one in it.before if one in emails]
    if it.opened is None and before and (nth := _NTH.search(text)) and (len(listed := _listed(it, text)) > 1 or nth["n"]):
        place = _PLACES[nth["word"].lower()] if nth["word"] else int(nth["n"]) - 1
        return [listed[place]] if place < len(listed) else []
    rest = text
    for pattern, _kind in _KINDS:
        rest = pattern.sub(" ", rest)
    named = bool(_words(rest)) or rest != text
    if named and it.opened is not None and not attachments_locked(it.opened):
        from controller_inbox.assistant import _is_about

        if _is_about(it.opened, _words(rest)) and all(it.opened.category == kind for pattern, kind in _KINDS if pattern.search(text)):
            return [it.opened]
    if named:
        return _look_for(it, text)
    return [it.opened] if it.opened is not None else before


# Small talk ----------------------------------------------------------------------------------------------------------

_THANKS = when_used(
    r"^\W*(?:(?:ok|okay|great|perfect|cool|awesome|nice|good|alright|right|super|brilliant|excellent|lovely|no|nope|that|thats|that['’]s|is|all|it|its|for|now|today|i|need|have|"
    r"the|help|so|much|very|a|lot|many|got|works?|done|im|i['’]m|am|bye|goodbye|cheers|later|see|you|ya|u|ty|tysm|thx|thnx|thanks?|thank\s+you|appreciate|appreciated|will|do|noted|and|everything|was|being|useful|helpful|"
    r"have|day|night|evening|weekend|tomorrow|talk|to|good\s*night|sounds)\W*){1,12}$", _I)
_CLOSING = when_used(r"\b(?:thx|thnx|thanks?|ty|tysm|cheers|bye|goodbye|good\s*night|appreciated?)\b|\b(?:that['’]?s|that\s+is)\s+(?:all|it|everything)\b|\bsee\s+(?:you|ya)\b|^\W*(?:perfect|great|awesome|cool|got\s+it|noted|will\s+do|sounds\s+good|nice|excellent|brilliant)\W*$", _I)


def _small_talk(it: Asked) -> Told | None:
    if _CLOSING.search(it.question) and _THANKS.match(it.question):
        return Told("You're welcome. Ask again whenever you need something looked up.")
    return None


# Drafts ----------------------------------------------------------------------------------------------------------------

_KIND_OF_NOTE = r"(?:reply|response|answer|e-?mail|mail|note|message|letter|memo|something|reminder|follow[- ]?up|draft|line)"
_DRAFT = when_used(
    _START + _CAN_YOU + r"(?:"
    rf"(?:draft|write|compose|prepare|type(?:\s+up)?|word|put\s+together|make|give\s+me|(?:i\s+)?need(?=\s+(?:an?|some)\b))\s+(?:(?:me|up|out)\s+)?(?:(?:an?|the|my|some|another)\s+)?(?:(?:quick|short|brief|polite|nice|friendly|formal|draft|little)\s+){{0,2}}{_KIND_OF_NOTE}\b(?!\s+(?:number|address|from|that\s+came|of\b|summar\w*|list|report|digest))(?:\s+back)?"
    r"|draft\s+(?!(?:(?:an?|the|some|my|our|up)\s+)*(?:journal|entr(?:y|ies)|je\b|summar\w*|lists?\b|budgets?|polic\w+|reports?\b|e-?mails\b|repl(?:ies|ys)\b|schedules?|accruals?|recon\w*|spreadsheets?|tables?|invoices?\b|checks?\b|contracts?|agendas?))(?=\w)|(?:reply|respond|write|answer)(?:\s+back)?\s+(?:to\s+)?(?=(?:her|him|them|it|this|that|the)\b)|(?:reply|respond|write)(?:\s+back)?\s+to\b|(?:reply|respond|write\s+back)(?=\s*(?:$|\W|saying|that|and\b|with\b))"
    r"|write\s+(?=\w+(?:\s+\w+)?\s+back\b)|(?:e-?mail|message|write)\s+(?!me\b|us\b)(?=(?:\w+\s+){1,3}?and\s+(?:ask|tell|say)\b)|(?:e-?mail|message|tell|remind)\s+(?=(?:her|him|them)\b)|tell\s+(?!me\b|us\b|the\s+difference)(?=\w)|let\s+(?!me\b|us\b)(?=(?:\w+\s+){1,3}know\b)|ask\s+(?!me\b|closedesk\b)(?=(?:\w+\s+){1,4}?(?:for|to|if|whether|when|about|why|where)\b)"
    rf"|send\s+(?!me\b|us\b)(?=(?:\w+\s+){{1,3}}?an?\s+(?:\w+\s+)?{_KIND_OF_NOTE}\b))", _I)
_SAYS = when_used(r"\b(?:saying|that\s+says|to\s+say|which\s+says|and\s+say|say|telling\s+(?:her|him|them)|(?:letting\s+|let\s+|to\s+let\s+)?(?:(?:her|him|them)|(?:\w+\s+){1,3}?)know|back\s+that|(?:reply|note|email|message|response)\s+that|explaining|with)\b(?:\s+that\b)?[:,]?\s*", _I)
_ASKS = when_used(r"\b(?:(?:asking|and\s+ask|to\s+ask|ask|requesting|request|chasing|chase|remind(?:ing)?)\s+(?:(?:her|him|them)\s+)?)(?P<how>for|if|whether|when|why|where|to|about)?\s*", _I)
_ON = when_used(r"\b(?:about|regarding|re|on|for)\b\s+(?!me\b)", _I)
_TO = when_used(r"\b(?:to|back\s+to)\s+(?P<who>[^,.?!:]+)", _I)
_SHORTER = when_used(_START + _CAN_YOU + r"(?:(?:make|keep|can\s+(?:it|that)\s+be)\s+(?:(?:it|that|this)\s+)?)?(?:(?:a\s+)?(?:bit|little|lot|much|even|way)\s+)*(?:shorter|briefer|short|brief|more\s+(?:concise|to\s+the\s+point)|shorten\s+(?:it|that|this)|cut\s+(?:it|that)\s+down|trim\s+(?:it|that)(?:\s+down)?|too\s+long)" + _END, _I)
_WARMER = when_used(_START + _CAN_YOU + r"(?:(?:make|can\s+(?:it|that)\s+(?:be|sound)|sound)\s+(?:(?:it|that|this)\s+)?(?:sound\s+)?)?(?:(?:a\s+)?(?:bit|little|lot|much|even|less)\s+)*(?:friendlier|warmer|nicer|kinder|politer|softer|friendly|nice|polite|stiff|cold|formal|more\s+(?:friendly|polite|casual|personal|warm))" + _END, _I)
_FORMAL = _whole(_CAN_YOU + r"(?:(?:make|keep)\s+(?:it|that|this)\s+)?(?:(?:a\s+)?(?:bit|little|lot|much|sound)\s+)*(?:more\s+(?:formal|professional|serious|businesslike)|less\s+(?:casual|friendly|chatty)|formal|professional)")
_NOT_A_PERSON = frozenset("a an the to our my your his her their him them it this that these those one from for about back reply email note message mail guy lady person people team please second first third last new nice quick everyone everybody everything all".split())


def _drafted(it: Asked) -> Told | None:
    text, before, tweaks = it.question, it.before, []
    if not (found := _DRAFT.match(text)):
        # "Shorter please", "make it friendlier": the last draft again, from what it was asked with.
        if not any(one.match(text) for one in (_SHORTER, _WARMER, _FORMAL)):
            return None
        for said, stood_on in [(text, before), *reversed(it.earlier)]:
            if any(one.match(said) for one in (_SHORTER, _WARMER, _FORMAL)):
                tweaks.append(said)
                continue
            text, before, found = said, stood_on, _DRAFT.match(said)
            break
        if not found:
            return None
    rest = text[found.end():].strip()
    verb = found[0].lower()
    then = Asked(it.store, it.settings, it.day, text, it.opened, before, it.earlier)
    whom, says, asks = _both_parts(*_parts(rest, verb))
    if any(_MORE_TO_DO.search(one) for one in (says, asks, whom)):
        return None  # a letter can't do that part, and it isn't for its reader
    if not says and not asks and re.search(r",\s*\w+\s+\w+", rest):
        return None  # something more was asked than whom it goes to
    if re.match(r"(?:her|him|them|he|she|they)\b(?=\W+\w)", whom, _I):
        return None  # more than whom it goes to was read into that
    named = _look_for_person(then, whom)
    where = "" if says and not whom and (says == rest or rest.lower().startswith("that ")) else rest[: min((found_at.start() for found_at in (_SAYS.search(rest), _ASKS.search(rest)) if found_at), default=len(rest))]
    emails = [] if named is not None else _which_to_answer(then, where, whom)
    outsider = ""
    if named is not None:
        emails = named
        about = _words_of_topic(rest, whom)
        if len(emails) > 1 and about:
            from controller_inbox.assistant import _found_in

            most = max(len(_found_in(email, about)) for email in emails)
            emails = [email for email in emails if len(_found_in(email, about)) == most]
        if len(people := _people(emails)) > 1:
            lines = [f"- {_about(email, n)}" for n, email in enumerate(people[:6], start=1)]
            return Told("\n".join([f"Which of them? {len(people)} people here fit “{whom.strip()}”, so nothing is drafted yet. Say the whole name, or open the email it is about:", *lines]), people[:6])
        emails = [_to_answer(emails)]
    elif not emails and whom and (stands_on := _which(Asked(it.store, it.settings, it.day, "it", it.opened, before))):
        emails, outsider = stands_on[:1], whom  # "a note to our tax guy about it"
    if not emails and (unknown := [word for word in _person_words(whom) if not _said_somewhere(it, word)]):
        return Told(f"No email here has “{' '.join(unknown)}” in it, so I can't tell which one to answer. Open the email it is about, or name who sent it: *draft a reply to Maya*.")
    if not emails:
        return Told("Which email should it answer? Open it, or name who sent it: *draft a reply to Maya*.") if not _words(rest) and not whom else None
    if len(emails) > 1:
        lines = [f"{n}. {_about(email, n)}" for n, email in enumerate(emails[:6], start=1)]
        return Told("\n".join(["Which one should it answer? Say *the second one*, for one:", *lines]), emails[:6])
    return _draft_of(it, emails[0], says, asks, outsider, shorter=any(_SHORTER.match(one) for one in tweaks), warmer=any(_WARMER.match(one) and not _FORMAL.match(one) for one in tweaks), formal=any(_FORMAL.match(one) for one in tweaks))


def _parts(rest: str, verb: str) -> tuple[str, str, str]:
    """Whom it goes to, what it should say, and what it should ask for, as typed."""
    whom = says = asks = ""
    if re.match(r"(?:yes|no|ok|okay|sure|approved|thanks|thank\s+you|sounds\s+good|will\s+do|got\s+it|received)\b", rest, _I):
        return "", rest, ""  # "reply yes"
    if told := re.match(r"(?:and\s+(?:say|tell\s+(?:her|him|them))\s+)?that\s+(?=(?:the|i|we|it|you|she|he|they|our|my|your|everything|i['’]\w+|we['’]\w+|it['’]s|ill|its)\b)(?P<says>.+)$", rest, _I):
        return "", told["says"], ""  # "write back that it will be done"
    if to_them := re.match(r"(?:back\s+)?(?:to\s+)?(?:her|him|them)\s+(?:back\s+)?that\s+(?P<says>\S.*)$", rest, _I):
        return "", to_them["says"], ""  # "reply to her that I'll send it Friday"
    if (comma := re.match(r"(?:back\s+)?(?:to\s+)?(?P<who>[\w&'’. -]{2,40}?)(?:\s+back)?,\s+(?P<says>(?!(?:and\s+)?(?:asking|ask|about|re|regarding|that|to|for|with|please|cc)\b)\S.*)$", rest, _I)) and not re.search(
            r"\b(?:tell|let|ask|remind)\s*$", verb) and not _SAYS.search(comma["who"]) and not _ASKS.search(comma["who"]) and not _ON.search(comma["who"]) and _person_words(comma["who"]):
        said = re.sub(r"^(?:and\s+)?(?:say(?:ing)?|tell(?:ing)?\s+(?:her|him|them)|let(?:ting)?\s+(?:her|him|them)\s+know)\b[:,]?\s+(?:that\s+)?", "", comma["says"], flags=_I)
        return comma["who"], said, ""  # "write back to Maya, it will be Thursday"
    if colon := re.match(r"(?P<who>[^:,.?!]{1,60}):\s+(?P<says>\S.*)$", rest):  # "write back to Maya: I'll have it Thursday"
        return re.sub(r"^(?:back\s+)?to\s+|\s+back$", "", colon["who"], flags=_I).strip(), colon["says"], ""
    if re.search(r"\b(?:tell|let|ask|remind|e-?mail|message|send)\s*$", verb) and not re.search(r"\b(?:draft|write|compose|prepare|type|word|make|give|need|together)\b", verb):
        # "Tell Maya I'll have it Wednesday": the name is found by who has written.
        if known := re.match(r"(?:let\s+)?(?P<who>.+?)\s+know\b(?:\s+that\b)?\s*(?P<says>.*)$", rest, _I) if verb.rstrip().endswith("let") else None:
            return known["who"], known["says"], ""
        if verb.rstrip().endswith("ask") and (known := re.match(r"(?P<who>.+?)\s+(?P<asks>(?:for|to|if|whether|when|about|why|where)\b.*)$", rest, _I)):
            return known["who"], "", known["asks"]
        first = rest.split()
        take = 2 if len(first) > 1 and first[1].lower() not in _NOT_A_PERSON and first[1][:1].isupper() else 1
        if both := re.match(r"(?P<who>.+?)\s+and\s+(?:ask\s+(?:(?:her|him|them)\s+)?(?P<asks>(?:for|to|if|whether|when|about|why|where)\b.*)|(?:tell|say)\s+(?:(?:her|him|them)\s+)?(?:that\s+)?(?P<says>.+))$", rest, _I):
            return both["who"], both["says"] or "", both["asks"] or ""
        whom, says = " ".join(first[:take]), re.sub(r"^(?:that|to\s+say)\s+", "", " ".join(first[take:]), flags=_I)
        if (note := re.match(rf"an?\s+(?:\w+\s+)?{_KIND_OF_NOTE}\b\s*", says, _I)) is not None:
            inner = _SAYS.match(says[note.end():])
            says = says[note.end():][inner.end():] if inner else ""
        return whom, says, ""
    head = rest
    said, asking = _SAYS.search(rest), _ASKS.search(rest)
    if asking and (not said or asking.start() <= said.start()):
        head, asks = rest[: asking.start()], f"{asking['how'] or 'for'} {rest[asking.end():]}"
    elif said:
        head, says = rest[: said.start()], rest[said.end():]
        if back := re.match(r"\s*know\s+(?:that\s+)?", says, _I):
            says = says[back.end():]
    to = _TO.search(f" {head}") if not head.lower().startswith(("to ", "back to ")) else _TO.match(head)
    whom = to["who"] if to else "" if re.match(r"\s*(?:about|regarding|re|for|on)\b", head, _I) else head
    if not says and not asks and (told := re.search(r"\s+that\s+(?=\w+\s+\w)", whom, _I)):  # "a reply to Priya that it will be done by Monday"
        whom, says = whom[: told.start()], rest[rest.lower().find(whom[told.start():].lower()) + len(told[0]):]
    whom = _ON.split(whom, maxsplit=1)[0].strip()
    whom = re.sub(r"\s+and$", "", whom, flags=_I)
    return re.sub(r"\s+back$", "", whom, flags=_I), says.strip(), asks.strip()


# "Approved and cc Priya", "...but keep it polite": told to whoever writes the letter.
_MORE_TO_DO = when_used(r"(?:\b(?:and|but|also|then)\s+|,\s*)(?:please\s+)?(?:b?cc|attach|forward|mark|schedule|translate|(?:keep|make|sign)\s+it|remind\s+me|copy\s+(?!of\b)\w+)\b", _I)
_THEN_ASK = when_used(r"[,;.]?\s*(?:\b(?:but|and|also|then|plus)\s+)+(?:please\s+)?(?:ask(?:ing)?|request(?:ing)?)\b\s*(?:(?:her|him|them)\s+)?(?P<asks>.+)$", _I)
_THEN_SAY = when_used(r"[,;.]?\s*\b(?:and|but|also)\s+(?:also\s+)?(?:say(?:ing)?|tell(?:ing)?\s+(?:her|him|them)|let(?:ting)?\s+(?:her|him|them)\s+know)\s+(?:that\s+)?(?P<says>.+)$", _I)
_WHOM_AND_YES = when_used(r"^(?P<who>.+?)[,:]?\s+(?P<says>(?:(?:it['’]?s|that\s+it['’]?s|that\s+is)\s+)?(?:not\s+approved|approved|rejected|declined|yes|okay|ok|sure|received|got\s+it|sounds\s+good|thanks|thank\s+you)\b.*?)(?:[,;]?\s+(?:but|and|also))*$", _I)


def _both_parts(whom: str, says: str, asks: str) -> tuple[str, str, str]:
    """ "Approved but ask for the receipt" says one thing and asks another: both are kept."""
    if not says and (found := _WHOM_AND_YES.match(whom)):
        whom, says = found["who"], found["says"]
    if says and not asks and (found := _THEN_ASK.search(says)):
        says, asks = says[: found.start()], found["asks"]
        if not re.match(r"(?:for|to|if|whether|when|about|why|where)\b", asks, _I):
            asks = f"for {asks}"
    elif asks and not says and (found := _THEN_SAY.search(asks)):
        asks, says = asks[: found.start()], found["says"]
    return whom, says.strip(), asks.strip()


def _people(emails: list[EmailRecord]) -> list[EmailRecord]:
    """The newest email of each person among these."""
    each: dict[str, EmailRecord] = {}
    for email in sorted(emails, key=lambda email: email.received_at or "", reverse=True):
        each.setdefault((email.sender_name or email.sender_email).strip().lower(), email)
    return list(each.values())


def _person_words(whom: str) -> list[str]:
    return [word for word in re.findall(r"[\w&-]+", re.sub(r"['’]s\b", "", whom.lower())) if word not in _NOT_A_PERSON and word not in _PLACES and word not in {"one", "email"}]


def _look_for_person(it: Asked, whom: str) -> list[EmailRecord] | None:
    """The mail of who is named; None when nobody is named or nobody of that name has written."""
    from controller_inbox.assistant import _has_term, _spaced

    if it.before and _NTH.search(whom):
        return None
    if any(pattern.search(whom) for pattern, _kind in _KINDS):
        return _look_for(it, whom) or None
    words = _person_words(whom)
    if not words:
        return None
    if it.opened is not None and all(_has_term(_spaced(f"{it.opened.sender_name} {it.opened.sender_email}"), word) for word in words):
        return [it.opened]
    found = [email for email in it.store.search_ranked(words, limit=20) if all(_has_term(_spaced(f"{email.sender_name} {email.sender_email}"), word) for word in words)]
    if it.opened is not None and it.opened.id in {email.id for email in found}:
        return [it.opened]
    if some := [email for email in found if email.id in it.before]:
        return some
    return found or None


def _to_answer(emails: list[EmailRecord]) -> EmailRecord:
    """The one of a person's emails a reply is most likely for: held mail when that is all there is, else one with a task, the newest."""
    return max(emails, key=lambda email: (not attachments_locked(email), bool(_open_tasks(email)), email.received_at or ""))


def _words_of_topic(rest: str, whom: str) -> list[str]:
    return [word for word in _words(rest) if word not in _person_words(whom)]


def _which_to_answer(it: Asked, rest: str, whom: str) -> list[EmailRecord]:
    if _person_words(whom):
        return _look_for(it, whom)[:1]  # "to the Lakeside wire email": by what it is about
    topic = _ON.split(rest, maxsplit=1)
    about = _look_for(it, topic[1]) if len(topic) == 2 and _words(topic[1]) else []
    return about[:1] or _which(it, whom or "it")


def _as_written(words: str) -> str:
    """What was typed for the reply, as a sentence to its reader: "ill have it weds" is "I'll have it Wednesday."."""
    text = " ".join(words.split()).strip(" .\"'“”")
    text = re.sub(r"^(?:she|he|they|that\s+she|that\s+he)(?:['’]ll|\s+will)\b|^(?:shell|hell|theyll)\b", "you'll", text, flags=_I)
    text = re.sub(r"^(?:she|they)\s+(?=can\b|should\b|could\b|need\b|are\b|have\b)|^he\s+(?=can\b|should\b|could\b)", "you ", text, flags=_I)
    for typed, real in ((r"\bill\b", "I'll"), (r"\bim\b", "I'm"), (r"\bive\b", "I've"), (r"\bi\b", "I"), (r"\bweds?\b", "Wednesday"), (r"\btmrw\b", "tomorrow"),
                        (r"\bcant\b", "can't"), (r"\bdont\b", "don't"), (r"\bwont\b", "won't"), (r"\bu\b", "you"), (r"\bwell\s+(?=have|send|get|pay|do|be)\b", "we'll ")):
        text = re.sub(typed, real, text, flags=_I)
    text = re.sub(r"\b(monday|tuesday|wednesday|thursday|friday|saturday|sunday)\b", lambda match: match[1].capitalize(), text)
    if text.endswith("?") and not _IS_A_QUESTION.search(text):
        text = text.rstrip("? ")  # the mark was of "could you draft a note saying ...?"
    return f"{text[:1].upper()}{text[1:]}{'' if text.endswith(('?', '!')) else '.'}" if text else ""


# The last sentence of what was typed asks something itself: "is the file ready?".
_IS_A_QUESTION = when_used(r"(?:^|[.!?;]\s+|\b(?:and|but|so)\s+)(?:can|could|would|should|will|do|does|did|is|are|was|were|has|have|may|when|what|where|who|why|how|which|any)\s+[^.!?;]+\?+$", _I)
_VERB_FOR_YOU = {"needs": "need", "wants": "want"}


def _to_reader(it: Asked, email: EmailRecord, words: str) -> str | None:
    """What was typed about the person, said to them: "the numbers to her" is "the numbers to you". As typed when somebody
    else is named too, whom "her" may be. None when it can't be turned with certainty."""
    if not re.search(r"\b(?:she|he|her|him|hers|his|herself|himself)\b", words, _I):
        return words
    from controller_inbox.assistant import _has_term, _spaced

    own = _spaced(f"{email.sender_name} {email.sender_email}")
    for word in re.findall(r"[A-Za-z][\w'’-]{2,}", words):
        if _has_term(own, word.lower()) or re.fullmatch(r"(?:i['’]\w+|\w+day|jan\w*|feb\w*|march|april|may|june|july|aug\w*|sep\w*|oct\w*|nov\w*|dec\w*|her|him|his|hers|she|he|the|and|will|have)", word, _I):
            continue
        if word[:1].isupper() and not word.isupper() and not words.startswith(word):
            return words
        if any(_has_term(_spaced(one.sender_name), word.lower()) for one in it.store.search_ranked([word.lower()], limit=20)):
            return words
    if re.search(r"\b(?:she|he)\b", words, _I) and re.search(r"\b(?:her|him)\b", words, _I) or re.search(
            r"\b(?:to|with|from|by|ask(?:ed)?|tell|told|call(?:ed)?|gave)\s+(?!(?:the|an?|my|our|your|you|this|that|it|her|him|his|me|us|them|all|do|go|be|get|send|pay|see|have|make|give)\b)[a-z]+\s+(?:and|but|about|for|then|so)\b", words, _I):
        return None  # somebody else may be meant
    # "She can", "when she needs it": her. "He said no", "and he will": who knows.
    text = re.sub(r"(^|\b(?:when|if|that|what|whatever|whenever|once|before|until|after|whether|how|anything|everything|as\s+soon\s+as)\s+)(?:she|he)\s+(can|could|should|will|would|needs|wants)\b",
                  lambda found: f"{found[1]}you {_VERB_FOR_YOU.get(found[2].lower(), found[2])}", words, flags=_I)
    text = re.sub(r"\bhim\b", "you", text, flags=_I)
    text = re.sub(r"\bher\b(?=\s*(?:$|[.,;!?]|(?:by|on|at|in|to|for|from|with|before|after|until|when|once|as|and|but|or|if|about|today|tomorrow|tonight|later|soon|this|next|first|early|now|then|again|directly|back|the|a|an|it|over|mon|tues?|wed\w*|thurs?|fri|\w+day)\b))", "you", text, flags=_I)
    text = re.sub(r"\b(?:her|his)\b(?=\s+[a-z])", "your", text, flags=_I)
    return None if re.search(r"\b(?:she|he|her|him|hers|his|herself|himself)\b", text, _I) else text


def _asking(asks: str) -> str:
    how, _, what = asks.partition(" ")
    what = _as_written(what).rstrip(".?")
    if not what:
        return ""
    what = what if what.startswith(("I ", "I'")) else what[:1].lower() + what[1:]
    if how.lower() == "for" and _IS_A_QUESTION.search(f"{what}?"):
        return f"{what[:1].upper()}{what[1:]}?"  # "asking is the total right?"
    if how.lower() == "for":
        return f"Could you please send {what}?"
    if how.lower() == "to":
        return f"Could you please {what}?"
    if how.lower() == "about":
        return f"Could you give me an update on {what}?"
    return f"Could you tell me {how.lower()} {what}?"


_NOT_SENT = "Nothing is sent. Copy it, or open the email and press **Draft reply** to change it."


def _draft_of(it: Asked, email: EmailRecord, says: str, asks: str, outsider: str, *, shorter: bool, warmer: bool, formal: bool) -> Told | None:
    from controller_inbox.assistant import _JUST_YES, CALL_FIRST_NOTE, _first_name, _unworded, draft_reply

    if attachments_locked(email):
        return Told(f"No reply is drafted to this one [1]: it is held as possible payment fraud.\n\n{draft_reply(it.settings, email, store=it.store, today=it.day)['text']}", [_unworded(email)])
    if not outsider:
        says_, asks_ = _to_reader(it, email, says), _to_reader(it, email, asks)
        if says_ is None or asks_ is None:
            return None
        says, asks = says_, asks_
    yes = bool(says) and _JUST_YES.fullmatch(says.strip(" .,;!")) is not None
    if outsider:
        when = clock.day_words(_due(email), it.day) if _due(email) else ""
        name = _person_words(outsider)
        known = len(name) == 1 and outsider.strip()[:1].isupper()
        facts = [f"We received this from {_name(email)}: {email.titled}."]
        facts += [f"The amount in it is {fmt_money(email.extracted.amounts[0])}."] if len(email.extracted.amounts) == 1 else []
        facts += [f"It needs an answer by {when}, {_due(email)[:4]}."] if when else []
        ask = " ".join(one for one in (_as_written(says), _asking(asks)) if one) or "Could you take a look and tell me how you would like to answer it?"
        text = f"Hi {outsider.strip() if known else '[name]'},\n\n{' '.join(facts)}\n\n{ask}\n\nBest,\n[Your name]"
        return Told(f"A draft to {outsider.strip()} about {_about(email)}. Nothing is sent: copy it into a new email.\n\n{_dressed(text, shorter, warmer, formal)}", [email])
    made = draft_reply(it.settings, email, store=it.store, today=it.day)
    if made["mode"] == "safety":
        return Told(f"No reply is drafted to {_about(email)}.\n\n{made['text']}", [email])
    careful = CALL_FIRST_NOTE in made["note"] or doubted(email)
    text, note = made["text"], ""
    if careful:
        note = f"{CALL_FIRST_NOTE} "
    elif made["mode"] == "template":
        middle = ""
        if yes and email.category in {DocumentType.EXPENSE_REPORT, DocumentType.APPROVAL_REQUEST}:
            amount = fmt_money(email.extracted.amounts[0]) if len(email.extracted.amounts) == 1 and email.category == DocumentType.EXPENSE_REPORT else ""
            what = re.sub(r"^\s*(?:re|fw|fwd)\s*:\s*", "", email.titled, flags=_I)
            what = re.sub(r"\s+for\s+approval\b|^approval\s+(?:needed|request(?:ed)?)\s*:?\s*", "", what, flags=_I)
            middle = f"Approved: {what}{f' ({amount})' if amount and amount not in what else ''}. Thanks for sending it.{f' {_asking(asks)}' if asks else ''}"
        elif "missing_attachment" in email.flags and not says and (not asks or re.search(r"\b(?:invoice|bill|attachment|attached|file|pdf|resend|again|it)\b", asks, _I) and not re.search(r"\b(?:and|also|plus|w-?9|credit|statement)\b|\d", asks, _I)):
            for_what = [fmt_money(email.extracted.payable)] if email.extracted.payable else []
            for_what += [f"due {clock.day_words(email.due_day, it.day)}"] if email.due_day else []
            what = ("the invoice" if email.category == DocumentType.AP_INVOICE else "a file") + " is attached" + (f" ({', '.join(for_what)})" if for_what else "")
            middle = f"Your email says that {what}, but no file came with it. Could you please send it again?"
        elif says and (asks or not yes):
            middle = " ".join(one for one in (_as_written(says), _asking(asks)) if one)
        elif asks:
            middle = _asking(asks)
        if middle:
            text = f"Hi {_first_name(email.sender_name, email.sender_email)},\n\n{middle}\n\nBest,\n[Your name]"
    elif says or asks:
        note = "What you asked for isn't in it: add it yourself. "
    if text.count("Approved — ") and not yes:
        note += "It says approved: change that if you haven't decided. "
    if _is_automated(email):
        note += "This came from an automated sender, so a reply may reach nobody. "
    return Told(f"A draft to **{_name(email)}** about **{email.titled}** [1]. {note}{_NOT_SENT}\n\n{_dressed(text, shorter, warmer, formal)}", [email])


_PLEASANT = when_used(r"(?:(?:many\s+)?thanks|thank\s+you|i?\s*hope\s+you|have\s+a|let\s+me\s+know\s+if|please\s+let\s+me\s+know\s+if|looking\s+forward|happy\s+to|feel\s+free)\b(?![^?]*(?:\d|\?|\bbut\b|day\b))", _I)


def _dressed(text: str, shorter: bool, warmer: bool, formal: bool) -> str:
    if shorter:
        text = re.sub(r"\n\n\([^)]*\)(?=\n)", "", text)
        hello, _, rest = text.partition("\n\n")
        body, _, _end = rest.rpartition("\n\nBest,")
        sentences = re.split(r"(?<=[.!?])\s+", " ".join((body or rest).split()))
        # Only the pleasantries go: every request, day and amount stays.
        kept = " ".join(one for one in sentences if not _PLEASANT.match(one)) or sentences[0]
        text = f"{hello}\n\n{kept}\n\n[Your name]"
    if warmer:
        hello, _, rest = text.partition("\n\n")
        text = f"{hello}\n\nHope you're well! {rest}".replace("\n\nBest,", "\n\nThanks so much,")
    if formal:
        text = re.sub(r"^Hi there,", "Hello,", re.sub(r"^Hi (?!there,)", "Dear ", text)).replace("\n\nBest,", "\n\nKind regards,").replace("Hope you're well! ", "")
    return text


# Held mail, and what is asked of it -----------------------------------------------------------------------------------

_NEW_BANK = when_used(r"\b(?:update|change|switch|enter|set\s+up|add|save|put\s+in|use|input|replace)\b[^?.!]{0,60}\b(?:bank(?:ing)?|wir(?:e|ing)|routing|remittance|ach|payment)\s+(?:details?|info\w*|instructions?|accounts?|numbers?)\b|\buse\s+the\s+new\s+(?:bank\s+)?account\b", _I)
_NOT_AN_ORDER = when_used(r"^\W*(?:who|what|when|why|where|which|how|did|does|do|is|are|was|were|has|have|any|show|list|find|should)\b", _I)


def _no_new_bank_details(it: Asked) -> Told | None:
    if not _NEW_BANK.search(it.question) or _NOT_AN_ORDER.match(it.question):
        return None
    held = [it.opened] if it.opened is not None and attachments_locked(it.opened) else [
        email for email in _look_for(it, re.sub(r"\b(?:update|change|switch|enter|set|add|save|use|input|replace|new|bank\w*|details?|info\w*|instructions?|numbers?|routing|with|ones?|system|to)\b", " ", it.question, flags=_I))
        if attachments_locked(email)]
    lead = ("CloseDesk changes no bank details, and you shouldn't on the word of an email. First call the vendor on a number you already have, not one from the email.")
    if held:
        return _held_told(it, held[0], lead)
    return Told(f"{lead} If they confirm the change, enter it in your accounting system yourself.")


_WHAT_NOW = _whole(r"what\s+(?:do|should|can|must|shall)\s+(?:i|we)\s+(?:do|be\s+doing)(?:\s+(?:about|with)\s+(?:it|this|that|this\s+one))?(?:\s+(?:now|next|here))?", r"what\s+(?:now|next)",
                   r"how\s+(?:do|should)\s+(?:i|we)\s+(?:handle|deal\s+with|respond\s+to)\s+(?:it|this|that)(?:\s+one)?", r"what(?:['’]?s|\s+is)\s+(?:the\s+)?next(?:\s+step)?", r"next\s+steps?")
_SAFE = when_used(r"\b(?:is|are|was)\s+(?:it|this|that|these|the|they)\b[^?.!]{0,40}\b(?:safe|ok|okay|fine|alright|legit\w*|real|genuine|trustworthy)\b|\b(?:can|should|do|may|shall)\s+(?:i|we)\s+(?:just\s+|go\s+ahead\s+and\s+)?(?:pay|wire|trust|send|process)\b", _I)


def _held_open(it: Asked) -> Told | None:
    about = it.opened if it.opened is not None else (it.store.get_email(it.before[0]) if len(it.before) == 1 else None)
    if about is None or not attachments_locked(about) or marked_fraud(about.flags):
        return None
    if _WHAT_NOW.match(it.question):
        from controller_inbox.assistant import _unworded

        why = "; ".join(hold_reasons(about, it.store.fraud_check(about.id)))
        return Told(
            "**Call the sender first, on a number you already have**, not one from this email [1]. Until then don't pay, don't change any bank details, and don't reply to it.\n"
            "- **They confirm it:** click **Not fraud** in the email's Fraud check.\n"
            "- **They don't:** mark it as fraud there, and tell your IT or security people."
            + (f"\n\nIt is held because: {why}." if why else ""), [_unworded(about)])
    if _SAFE.search(it.question) and not _words(re.sub(r"\b(?:just|process|wire|ahead)\b", " ", it.question)):
        return _held_told(it, about, "**No. Don't pay it before you have called.**")
    return None


# What the reading marks on an email for its own use: nothing to be careful of.
_PLAIN_FLAGS = {"asks_you", "payment_approval", "approval", "audit", "tax", "deadline", "month_end", "payroll", "reconcile", "needs_model", "for_information", "worth_a_look"}
_NOTED = {
    "duplicate_invoice": "It may be another copy of an invoice that came before: pay it only once.",
    "missing_attachment": "It says a file is attached, and none came.",
    "payment_caution": "It has a payment caution.",
    "call_first": "Call the sender before paying.",
}


def notes_on(it: Asked, email: EmailRecord) -> str | None:
    """Everything the pages note on an email, a line each: its flags, what the fraud check noticed, and what Bills to
    pay says of its bills. "" when there is nothing of any kind; None when it has a mark this has no words for."""
    if set(email.flags) - _PLAIN_FLAGS - _NOTED.keys():
        return None
    said = [_NOTED[flag] for flag in email.flags if flag in _NOTED]
    noticed = [signal["label"] for signal in (it.store.fraud_check(email.id) or {}).get("signals", []) if signal.get("label")]
    if noticed:
        said.append(f"The fraud check noticed: {'; '.join(noticed)}.")
    for group in bills.board(it.store, it.settings, it.day)["groups"]:
        for bill in group["bills"]:
            if bill["id"] == email.id:
                said += [f"{one.rstrip('.')}." for one in (bill["note"], bill["check"], *(part["line"] for part in (bill["hold"], bill["credit"]) if part)) if one]
    return "".join(f"\n- {one}" for one in dict.fromkeys(said))


_REAL = when_used(
    r"\b(?:legit(?:imate)?|genuine|a\s+scam|phishing|suspicious|fake|fraudulent|for\s+real|trustworthy)\b|\b(?:is|are|was)\b[^?.!]{1,60}\b(?:real|safe\s+to\s+pay|safe|a?\s*fraud)\b|"
    r"\b(?:did|does|has)\b[^?.!]{1,60}\b(?:really|actually)\s+(?:send|sent|write|wrote|ask|request|come|from)\b|\b(?:can|should)\s+(?:i|we)\s+trust\b|\breally\s+from\b", _I)
_EVERY = when_used(r"\b(?:any|anything|all|which|what|how\s+many|list|show|emails|mails|bills|invoices)\b", _I)


def _is_it_real(it: Asked) -> Told | None:
    if not _REAL.search(it.question) or _EVERY.search(it.question):
        return None
    emails = _which(it, re.sub(r"\b(?:wiring|wire|transfer)\b", " ", it.question, flags=_I)) or _which(it)
    if not emails:
        # "Did our CFO really send that wiring thing?": the held mail that is about it.
        words = _words(it.question)
        from controller_inbox.assistant import _is_about

        emails = [email for email in it.store.list_emails(held=True, limit=50, brief=True) if any(len(word) > 2 and _is_about(email, [word]) for word in words)]
        if len(emails) != 1:
            return None
    if held := next((email for email in emails if attachments_locked(email)), None):
        if it.opened is None and any(email.sender_email == held.sender_email for email in it.store.search_ranked([held.sender_email], limit=20) if not attachments_locked(email)):
            return None  # somebody whose other mail is fine: the chat says what to do about paying them
        if marked_fraud(held.flags):
            return _held_told(it, held)
        return _held_told(it, held, f"**The mail can't confirm that, so don't count on it.** The email came from {held.sender_email}: compare it with the address you know.")
    if len(emails) != 1:
        return None
    email = emails[0]
    notes = notes_on(it, email)
    if doubted(email):
        notes = "".join(f"\n{line}" for line in (notes or "").split("\n") if line and line not in {f"- {_NOTED['payment_caution']}", f"- {_NOTED['call_first']}"})
        lead = "**Check before you pay:** it has a payment caution, but it isn't held as possible fraud. Call the sender on a number you already have."
    elif notes is None:
        return None
    elif notes:
        lead = "**It isn't held as possible fraud, but look at what is noted on it.** If it asks for money or new bank details, call the sender on a number you already have."
    else:
        lead = "**Nothing in it was flagged**, which is no proof. If it asks for money or new bank details, call the sender on a number you already have."
    amount = f" It is for {fmt_money(email.extracted.amounts[0])}." if len(email.extracted.amounts) == 1 else ""
    return Told(f"{lead}\n{_about(email)}, sent from {email.sender_email}.{amount}{notes or ''}", [email])


# Counts and lists, as the pages have them ------------------------------------------------------------------------------

_MANY = r"(?:how\s+many|number\s+of|count\s+of)\s+(?:of\s+)?(?:(?:my|the|our|these|those)\s+)?"
_HAVE = r"(?:\s+(?:do\s+(?:i|we)\s+have|are\s+(?:there|open|left)|have\s+(?:i|we)\s+got|(?:is|are)\s+on\s+my\s+(?:list|plate)))?(?:\s+(?:left|open|still|to\s+do|in\s+(?:all|total)|on\s+my\s+(?:list|plate)))*"
_HOW_MANY_TASKS = _whole(rf"{_MANY}(?:(?:open|unfinished|outstanding|pending)\s+)?(?:tasks|to-?dos?|things\s+to\s+do|action\s+items?){_HAVE}", r"(?:open\s+)?tasks?\s+count")
_MAILS = r"(?:e-?mails?|mails?|messages?)"
_HOW_MANY_MATTER = _whole(rf"{_MANY}(?:(?:e-?mails?|mails?|messages?|these|them)\s+(?:are|is|look)\s+(?:(?:actually|really|marked|filed|as)\s+)*important|important\s+{_MAILS}{_HAVE})")
_HOW_MANY_HELD = _whole(rf"{_MANY}(?:{_MAILS}\s+)?(?:(?:are|is|have\s+been|were)\s+)?(?:being\s+)?(?:held|on\s+hold\s+(?:for|as)\s+fraud|suspicious|possible\s+fraud)(?:\s+{_MAILS})?(?:\s+(?:as|for)\s+(?:possible\s+)?(?:payment\s+)?fraud)?{_HAVE}")
_HOW_MANY_MAILS = _whole(rf"{_MANY}{_MAILS}(?:\s+(?:do\s+(?:i|we)\s+have|are\s+(?:there|in\s+(?:here|my\s+inbox|the\s+inbox))|have\s+(?:i|we)\s+got))?(?:\s+(?:in\s+(?:all|total|here|my\s+inbox)|altogether))*")


_HOW_MANY_UNREAD = _whole(rf"{_MANY}(?:unread|unopened|new\s+and\s+unread)\s+{_MAILS}{_HAVE}", rf"{_MANY}{_MAILS}\s+(?:are|is)\s+(?:unread|unopened)", rf"{_MANY}{_MAILS}\s+have(?:\s*n['’]?t|\s+not)?\s+i\s+(?:not\s+)?(?:read|opened)(?:\s+yet)?")


def _counted(it: Asked) -> Told | None:
    if it.opened is not None and attachments_locked(it.opened):
        return None
    counts = None
    if _HOW_MANY_TASKS.match(it.question):
        counts = it.store.counts()
        n, late = counts["open_actions"], len(it.store.list_actions(due_on_or_before=it.day.isoformat()))
        by = f" {late} of them {'is' if late == 1 else 'are'} due today or earlier." if late else ""
        return Told(f"**{n:,} open task{'' if n == 1 else 's'}**, as in Tasks.{by}")
    if _HOW_MANY_MATTER.match(it.question):
        counts = it.store.counts()
        return Told(f"**{counts['important']:,}** of {counts['emails']:,} emails are filed as Important and not done, as in the left menu.")
    if _HOW_MANY_UNREAD.match(it.question):
        counts = it.store.counts()
        left = counts["important"] + counts["informational"] + counts["reference"]
        return Told(f"CloseDesk doesn't keep track of what you have read, only of what you marked done: **{left:,}** of {counts['emails']:,} emails aren't marked done.")
    if _HOW_MANY_HELD.match(it.question):
        n = it.store.counts()["fraud_alerts"]
        return Told(f"**{n:,} email{' is' if n == 1 else 's are'}** held as possible payment fraud. Fraud check, in the left menu, has {'it' if n == 1 else 'them'}." if n else "**None.** No email is held as possible payment fraud.")
    if _HOW_MANY_MAILS.match(it.question) and "today" not in it.question.lower():
        counts = it.store.counts()
        return Told(f"**{counts['emails']:,} email{'' if counts['emails'] == 1 else 's'}**: {counts['important']:,} Important, {counts['informational']:,} Informational and {counts['reference']:,} Reference still to do.")
    return None


_ADD_MAIL = _whole(
    r"(?:how|where)\s+(?:do|can|would|should)\s+(?:i|we)\s+(?:add|import|get|put|load|bring|upload|drop)\s+(?:in\s+)?(?:(?:my|our|new|the|more|some|saved|own)\s+)*(?:outlook|e-?mails?|mails?|inbox|messages?)(?:\s+(?:e-?mails?|mails?|inbox|messages?|here|in|into|to|with|up|files?|account|this|it|the|app|closedesk|outlook))*",
    r"(?:add|import)\s+(?:(?:my|new|more)\s+)*(?:outlook|e-?mails?|mails?|inbox)")
ADD_MAIL = (
    "Two ways:\n"
    "- **Saved emails:** drag them from Outlook into CloseDesk's `inbox/incoming` folder (.msg or .eml files), then click **Process new mail**.\n"
    "- **Classic Outlook on Windows:** Settings → Sync inbox → **Connect to Outlook**. CloseDesk then copies new mail by itself, and only reads Outlook.")


def _add_mail(it: Asked) -> Told | None:
    return Told(ADD_MAIL) if _ADD_MAIL.match(it.question) else None


_SKIP = _whole(
    r"(?:what|which(?:\s+(?:e-?mails?|ones?))?|anything)\s+(?:(?:can|could|should|may)\s+(?:i|we)\s+)?(?:(?:safely|just)\s+)?(?:ignore|skip|leave(?:\s+alone)?|delete|disregard|archive)(?:\s+(?:in\s+here|here|for\s+now|safely|today|in\s+my\s+inbox))*",
    r"(?:what|which\s+e-?mails?)(?:['’]?s|\s+is|\s+are)?\s+(?:not\s+important|unimportant|junk|noise|low\s+(?:priority|value)|safe\s+to\s+(?:ignore|skip))(?:\s+(?:in\s+here|here|today))*",
    r"(?:is\s+there\s+)?anything\s+(?:i|we)\s+can\s+(?:ignore|skip)(?:\s+(?:in\s+here|here|today))*", r"what\s+does\s*n['’]?o?t\s+(?:need\s+(?:me|anything)|matter)(?:\s+(?:here|today))*")
_NEEDS_NOTHING = (DocumentType.NEWSLETTER, DocumentType.INTERNAL_FYI, DocumentType.NOTIFICATION)
_ASKS_SOMETHING = when_used(r"\bexpir|\baction\s+required|\bverify\b|\bconfirm\b|\bplease\b|\bfail(?:ed|ure)?\b|\bdeclined\b", _I)


def _to_skip(it: Asked) -> Told | None:
    if not _SKIP.match(it.question):
        return None
    found = [email for kind in _NEEDS_NOTHING for email in it.store.list_emails(category=kind.value, held=False, done=False, limit=30)
             if email.importance.value == "low" and not _open_tasks(email) and not doubted(email) and not _ASKS_SOMETHING.search(f"{email.subject} {email.body_text if email.category != DocumentType.NEWSLETTER else ''}")]
    after = "Everything else has a task, a date, a file or a figure, so look at it first. **Today**, in the left menu, has what needs you."
    if not found:
        return Told(f"Nothing here is plainly safe to skip. {after}")
    lines = [f"- {_about(email, n)}" for n, email in enumerate(found[:8], start=1)]
    more = [f"And {len(found) - 8} more like these."] if len(found) > 8 else []
    return Told("\n".join(["These ask nothing of you:", *lines, *more, after]), found[:8])


_WAITS = _whole(
    r"(?:who|whom)\s+(?:(?:all|else)\s+)?(?:needs?|wants?|is\s+(?:still\s+)?(?:waiting|expecting)|(?:am|are)\s+(?:i|we)\s+keeping)\s+(?:(?:on|for|an?|my|me|to\s+hear|waiting)\s+)*(?:answer|reply|response|me|us|hear)?(?:\s+(?:back|from|by|on|for))*(?:\s+(?:me|us|my\s+(?:answer|reply)|an?\s+(?:answer|reply|response)))*(?:\s+from\s+(?:me|us))?",
    r"who(?:['’]?s|\s+is)\s+(?:still\s+)?waiting\s+(?:on|for)\s+(?:me|us|(?:an?|my)\s+(?:answer|reply|response))(?:\s+from\s+me)?",
    r"(?:who|whom)\s+(?:do|should|must)\s+(?:i|we)\s+(?:still\s+)?(?:have\s+to\s+|need\s+to\s+)?(?:owe\s+(?:an?\s+)?(?:answer|reply|response)(?:\s+to)?|answer|reply\s+to|respond\s+to|get\s+back\s+to|write\s+back(?:\s+to)?)",
    r"(?:who|whom)\s+(?:(?:do|am|are)\s+)?(?:i|we)\s+(?:(?:still|all|currently)\s+)*ow(?:e|ing)\s+(?:(?:an?|my|some)\s+)?(?:answers?|repl(?:y|ies)|responses?|e-?mails?)(?:\s+to)?",
    r"(?:what|which)\s+(?:repl(?:y|ies)|answers?|responses?)\s+(?:do\s+)?(?:i|we)\s+(?:still\s+)?(?:owe|need\s+to\s+(?:send|write|give))(?:\s+(?:people|anyone|someone))?", r"who\s+(?:still\s+)?needs?\s+(?:an?|my)\s+(?:answer|reply|response)(?:\s+from\s+me)?",
    r"who\s+(?:am|are)\s+(?:i|we)\s+(?:keeping|leaving)\s+(?:waiting|hanging)",
    r"(?:which|what)\s+(?:people|person|co-?workers?|colleagues?|emails?|messages?)\s+(?:(?:is|are)\s+(?:still\s+)?waiting\s+(?:on|for)|(?:still\s+)?needs?)\s+(?:me|(?:(?:an?|my)\s+)?(?:answer|reply|response)(?:\s+from\s+me)?)",
    r"who\s+have(?:\s*n['’]?t|\s+not)?\s+(?:i|we)\s+(?:not\s+)?(?:answered|replied\s+to|responded\s+to|gotten\s+back\s+to)(?:\s+yet)?")
_PEOPLE_ASK = {DocumentType.REPLY_NEEDED, DocumentType.APPROVAL_REQUEST, DocumentType.AUDIT_REQUEST, DocumentType.EXPENSE_REPORT}


def _who_waits(it: Asked) -> Told | None:
    if not _WAITS.match(it.question):
        return None
    waiting = [email for kind in _PEOPLE_ASK for email in it.store.list_emails(category=kind.value, held=False, done=False, limit=50)
               if _open_tasks(email) and not _is_automated(email)]
    if not waiting:
        return Told("Nobody, as far as the mail shows: no open email asks you for an answer.")
    waiting = sorted(_once(waiting), key=lambda email: (_due(email) or "9999", {DocumentType.REPLY_NEEDED: 0, DocumentType.APPROVAL_REQUEST: 1}.get(email.category, 2), email.received_at or ""))
    lines = []
    for n, email in enumerate(waiting[:10], start=1):
        by = f", by {clock.day_words(_due(email), it.day)}" if _due(email) else ""
        lines.append(f"{n}. **{_name(email)}**: {email.titled}{by} [{n}]")
    people = len({_name(email) for email in waiting})
    more = [f"And {len(waiting) - 10} more emails."] if len(waiting) > 10 else []
    return Told("\n".join([f"{people} {'person waits' if people == 1 else 'people wait'} for you. CloseDesk doesn't see the mail you send, so one you answered stays here until it is marked done:", *lines, *more]), waiting[:10])


_NOT_BACK = _whole(
    r"who\s+(?:has\s*n['’]?o?t|have\s*n['’]?o?t|did\s*n['’]?o?t|never|still\s+has\s*n['’]?o?t)\s+(?:(?:gotten|got|get|come|came)\s+back\s+to|answer(?:ed)?|repl(?:y|ied)(?:\s+to)?|respond(?:ed)?(?:\s+to)?|written\s+back(?:\s+to)?)(?:\s+(?:me|us))?(?:\s+yet)?",
    r"(?:who|what)\s+(?:am\s+i|are\s+we)\s+(?:still\s+)?waiting\s+(?:on|for)(?:\s+(?:an?\s+)?(?:answers?|repl(?:y|ies))(?:\s+from)?)?",
    r"(?:who|what)\s+have(?:\s*n['’]?t|\s+not)?\s+(?:i|we)\s+(?:not\s+)?heard\s+back\s+(?:from|on|about)(?:\s+yet)?",
    r"(?:did|has|have)\s+(?:anyone|anybody|everyone)\s+(?:not\s+)?(?:(?:gotten|got|get)\s+back\s+to|answer(?:ed)?|repl(?:y|ied)(?:\s+to)?)\s+(?:me|us|my\s+e-?mails?)(?:\s+yet)?")


def _nobody_answered(it: Asked) -> Told | None:
    if not _NOT_BACK.match(it.question):
        return None
    return Told("I can't tell. CloseDesk sees the mail that comes in, not what you sent, so it doesn't know who owes you an answer.\nFor the other way round, ask *who is waiting on me?*")


_APPROVALS = _whole(
    r"(?:what|which(?:\s+\w+)?|anything|what\s+else)\s+(?:(?:still|else)\s+)*(?:needs?|requires?|(?:is|are)\s+(?:waiting|pending)\s+(?:for|on)|awaits?)\s+(?:my|our)\s+(?:approval|sign[- ]?off|ok|okay|signature)",
    r"(?:what|which(?:\s+\w+)?)\s+(?:do|should|must)\s+(?:i|we)\s+(?:(?:still|have\s+to|need\s+to)\s+)*(?:approve|sign(?:\s+off(?:\s+on)?)?)", r"(?:(?:show|list)\s+(?:me\s+)?)?(?:(?:my|any|the|all)\s+)*(?:pending|open|outstanding)\s+approvals?",
    r"(?:do\s+(?:i|we)\s+have\s+)?(?:anything|something)\s+to\s+(?:approve|sign(?:\s+off)?)", r"what\s+am\s+i\s+(?:supposed\s+to\s+)?approv(?:e|ing)", r"(?:what|which)\s+approvals?\s+(?:are|do\s+i\s+have)(?:\s+(?:open|pending|waiting|left))?",
    r"(?:is\s+there\s+)?(?:any(?:thing|\s+approvals?)?|what(?:['’]?s|\s+is)?|approvals?|something)\s+(?:(?:still|is|are|that)\s+)*(?:waiting|pending|open|outstanding)(?:\s+(?:(?:for|on)\s+)?(?:my|our|me)(?:\s+(?:approval|sign[- ]?off|signature|ok|okay))?(?:\s+to\s+(?:approve|sign))?)?(?<!waiting)(?<!pending\sme)",
    r"(?:what|which(?:\s+\w+)?)\s+(?:do|should|must)\s+(?:i|we)\s+(?:(?:still|have\s+to|need\s+to)\s+)*(?:approve|sign(?:\s+off(?:\s+on)?)?)\s+(?:this\s+week|by\s+friday|right\s+now)")
_APPROVE = when_used(r"\bapprov|\bsign[- ]?off\b", _I)


def _to_approve(it: Asked) -> Told | None:
    if not _APPROVALS.match(it.question):
        return None
    kinds = (DocumentType.APPROVAL_REQUEST, DocumentType.EXPENSE_REPORT, DocumentType.WIRE_ACH_REQUEST)
    found = [email for kind in kinds for email in it.store.list_emails(category=kind.value, held=False, done=False, limit=50) if any(_APPROVE.search(task.title) for task in _open_tasks(email))]
    from controller_inbox.assistant import _no_longer_waiting

    gone = _no_longer_waiting(it.store, found)
    found = sorted((email for email in found if email.id not in gone), key=lambda email: (_due(email) or "9999", email.received_at or ""))
    if not found:
        return None
    lines = []
    for n, email in enumerate(found[:10], start=1):
        amount = fmt_money(email.extracted.amounts[0]) if len(email.extracted.amounts) == 1 else ""
        bits = ", ".join(bit for bit in (amount if amount not in email.titled else "", f"by {clock.day_words(_due(email), it.day)}" if _due(email) else "") if bit)
        lines.append(f"- **{email.titled}**, from {_name(email)}{f', {bits}' if bits else ''}{'. It has a payment caution: call first' if doubted(email) else ''} [{n}]")
    more = [f"And {len(found) - 10} more."] if len(found) > 10 else []
    return Told("\n".join([f"{len(found)} {'waits' if len(found) == 1 else 'wait'} for your approval:", *lines, *more]), found[:10])


_NO_FILE = when_used(
    r"\b(?:attach\w*|files?|invoices?|documents?)\b[^?.!]{0,60}\b(?:no(?:thing|ne)?\b|missing|never|without|but\s+(?:is|are)\s*n['’]?t|not\s+(?:there|attached)|did\s*n['’]?t|forgot)|\bmissing\s+(?:an?\s+|the\s+|any\s+)?(?:attachments?|files?)\b|\bforgot\b[^?.!]{0,30}\battach|\bwithout\s+(?:the\s+|an?\s+)?(?:attachments?|files?)\b", _I)


def _without_file(it: Asked) -> Told | None:
    text = it.question
    if not _NO_FILE.search(text) or not re.search(r"\battach|\bfiles?\b", text, _I) or not re.match(r"^\W*(?:(?:and|so|ok)\W+)?(?:which|what|who|any|are|is\s+(?:there|any)|did\s+any|show|list|find|e-?mails?|missing)\b", text, _I) or it.opened is not None:
        return None
    if [word for word in _words(re.sub(r"\b(?:anyone|anybody|someone|nothing|none|never|without|forgot|forget|says?|claims?|mentions?|sender|have|came)\b", " ", text, flags=_I))]:
        return None
    found = it.store.list_emails(flag="missing_attachment", held=False, done=False, limit=200)
    if not found:
        return Told("None. Every email that says a file is attached came with one.")
    lines = [f"- {_about(email, n)}{f' ({fmt_money(email.extracted.payable)})' if email.extracted.payable else ''}" for n, email in enumerate(found[:10], start=1)]
    return Told("\n".join([f"{len(found)} email{' says' if len(found) == 1 else 's say'} a file is attached and came with none. Ask the sender to send it:", *lines]), found[:10])


_CLOSE = _whole(
    r"(?:when(?:['’]?s|\s+is|\s+does|\s+do)?|what\s+(?:day|date)\s+is)\s+(?:(?:the|our|next|this|we)\s+)*(?:month[- ]?end(?:\s+close)?|close|closing|month\s+close|end\s+of\s+(?:the\s+)?month|books?\s+close|month)(?:\s+(?:the\s+)?(?:books|month|day|this\s+month|due))*",
    r"how\s+(?:many\s+days|long)\s+(?:(?:do\s+(?:i|we)\s+have|is\s+(?:it|there)|are\s+(?:left|there))\s+)?(?:(?:left|to|until|till|before|for)\s+)*(?:the\s+)?(?:month[- ]?end|close)(?:\s+close)?")


def _close_day(it: Asked) -> Told | None:
    if not _CLOSE.match(it.question) or it.opened is not None:
        return None
    close = date.fromisoformat(services.today_fields(it.day, sample=False)["close_date"])
    left = (close - it.day).days
    when = "today" if left == 0 else "tomorrow" if left == 1 else f"in {left} days"
    tasks = [(task, email) for task, email in it.store.list_actions(due_from=it.day.isoformat(), due_to=close.isoformat())
             if "month_end" in email.flags and not attachments_locked(email)]
    said, emails = [], []
    for task, email in tasks[:3]:
        if email.id not in {one.id for one in emails}:
            emails.append(email)
        said.append(f"- {clock.day_words(task.due_date, it.day)}: {task.title} [{[one.id for one in emails].index(email.id) + 1}]")
    return Told("\n".join([f"Month end is **{_long(close.isoformat())}**, {when}.", *(["Asked for by then:", *said] if said else [])]), emails)


# Bills ----------------------------------------------------------------------------------------------------------------

_FIRST_DUE = _whole(
    r"(?:which|what)\s+(?:(?:one|bill|invoice|payment)s?\s+)?(?:of\s+(?:those|these|them|the\s+(?:bills|invoices))\s+)?(?:(?:is|comes|are|falls|should\s+(?:i|we)\s+pay|do\s+(?:i|we)\s+(?:have\s+to\s+|need\s+to\s+)?pay|has\s+to\s+be\s+paid|needs?\s+(?:to\s+be\s+)?(?:paid|paying))\s+)?(?:due\s+)?(?:the\s+)?(?:first|soonest|earliest|next)(?:\s+due(?:\s+date)?)?",
    r"(?:which|what)\s+(?:bill|invoice|payment|one)\s+(?:is|has|comes)\s+(?:the\s+)?(?:most\s+urgent|(?:earliest|soonest|closest|nearest|next)\s+(?:due\s+date|deadline|due))",
    r"(?:what|which)(?:['’]?s|\s+is)\s+(?:the\s+|my\s+|our\s+)?(?:first|next|earliest|soonest)\s+(?:bill|invoice|payment)(?:\s+(?:due|to\s+pay|i\s+have\s+to\s+pay|that(?:['’]?s|\s+is)\s+due))?",
    r"(?:what|which)\s+(?:bill|invoice)\s+do\s+(?:i|we)\s+pay\s+first", r"(?:the\s+)?(?:first|next|earliest|soonest)\s+(?:(?:bill|invoice|payment)\s+due|due\s+(?:bill|invoice|payment))",
    r"(?:which|what)\s+vendor\s+(?:do|should|must)\s+(?:i|we)\s+(?:have\s+to\s+|need\s+to\s+)?pay\s+(?:first|next)")
_OF_THOSE = when_used(r"\bof\s+(?:those|these|them)\b|\bwhich\s+one\b|^\W*(?:(?:and|so|ok|okay)\W+)*which\s+(?:is|comes)\b", _I)


def _rows(it: Asked) -> list[dict[str, Any]]:
    """What Bills to pay lists, without further copies of a bill."""
    return [bill for group in bills.board(it.store, it.settings, it.day)["groups"] for bill in group["bills"] if not bill["copy_of"] and not bill["locked"]]


def _cited(it: Asked, rows: list[dict[str, Any]]) -> tuple[list[EmailRecord], dict[str, int]]:
    """The emails of these bills in the order they are said, and each one's number."""
    ids = list(dict.fromkeys(bill["id"] for bill in rows))
    emails = it.store.get_emails(ids)
    return [emails[one] for one in ids if one in emails], {one: n for n, one in enumerate(ids, start=1)}


def _bill_said(bill: dict[str, Any], n: int, day: date) -> str:
    what = " ".join(part for part in (bill["invoice"] or bill.get("pay_app") or "", bill["amount_label"] or "(no amount read)") if part)
    due = f"due {clock.day_words(bill['due'], day)}" if bill["due"] else "no due date"
    from controller_inbox.assistant import bills_warned

    said = [bill["due_note"], bill["note"], bill["check"], bills_warned(bill), *(one["line"].rstrip(".") for one in (bill["hold"], bill["ok"], bill["credit"]) if one)]
    why = "; ".join(one for one in said if one)
    return f"**{bill['vendor']}**, {what}, {due}{f' ({why})' if why else ''} [{n}]"


def _due_first(it: Asked) -> Told | None:
    if not _FIRST_DUE.match(it.question) or it.opened is not None:
        return None
    of_those = bool(_OF_THOSE.search(it.question))
    rows = [bill for bill in _rows(it) if bills.is_owed(bill) and bill["due"]]
    if of_those:
        rows = [bill for bill in rows if bill["id"] in set(it.before)]
        if not rows:
            return None
    elif re.search(r"\bnext\b", it.question, _I):
        rows = [bill for bill in rows if bill["due"] >= it.day.isoformat()]
    elif not re.search(r"\b(?:bill|invoice|payment|pay|paid)s?\b", it.question, _I):
        return None  # "what is due first?": any deadline
    if not rows:
        return Told("No bill with a due date is waiting in Bills to pay.")
    soonest = min(bill["due"] for bill in rows)
    first = [bill for bill in rows if bill["due"] == soonest]
    after = sorted((bill for bill in rows if bill["due"] > soonest), key=lambda bill: bill["due"])[:1]
    emails, numbers = _cited(it, [*first[:8], *after])
    late = " It is already overdue." if soonest < it.day.isoformat() else ""
    said = [f"{'- ' if len(first) > 1 else ''}{_bill_said(bill, numbers[bill['id']], it.day)}" for bill in first[:8]]
    said[-1] += f".{late}" if len(first) == 1 else ""
    return Told("\n".join([*(["Due first, on the same day:"] if len(first) > 1 else []), *said, *(f"After that: {_bill_said(bill, numbers[bill['id']], it.day)}." for bill in after)]), emails)


_BILLS_HERE = _whole(
    r"(?:what|which|any|show(?:\s+me)?|list)\s+(?:(?:new|all|the|my|our|vendor)\s+)*(?:invoices|bills)(?:\s+(?:(?:have\s+)?(?:come|came)(?:\s+in)?|(?:do|did|have)\s+(?:i|we)\s+(?:have|get|got|gotten|receive|received)|(?:have\s+)?arrived|are\s+(?:here|there|in(?:\s+here)?)|were\s+(?:sent|received)|(?:did\s+)?(?:vendors?|they|people)\s+sen[dt](?:\s+us)?|i\s+(?:got|have)|we(?:['’]ve)?\s+(?:got|have|received)))?(?:\s+(?:so\s+far|in|here|to\s+pay))*",)


def _bills_in(it: Asked) -> Told | None:
    if not _BILLS_HERE.match(it.question) or re.search(r"\btoday\b", it.question, _I) or it.opened is not None or not re.search(r"\b(?:came|come|arriv|got|get|gotten|receiv\w*|sent|send|here|new|have)\b", it.question, _I):
        return None
    rows = _rows(it)
    if not rows or len(rows) > 10:
        return None
    return _bill_list(it, rows, f"{len(rows)} bill{'' if len(rows) == 1 else 's'} not marked done, as in Bills to pay:")


def _bill_list(it: Asked, rows: list[dict[str, Any]], head: str, after: str = "") -> Told:
    emails, numbers = _cited(it, rows)
    lines = [f"- {_bill_said(bill, numbers[bill['id']], it.day)}{'' if bills.is_owed(bill) else ' (not counted as owed)'}" for bill in rows]
    return Told("\n".join([head, *lines, *([after] if after else [])]), emails)


_ACCRUE = when_used(r"\b(?:what|which|anything|something|bills|invoices)\b[^?.!]{0,60}\baccrue[ds]?\b|\b(?:which|what)\s+(?:bills|invoices)\b[^?.!]{0,40}\baccru\w+|\baccrue[ds]?\s+for\b|\b(?:what|which|any|suggest\w*|list|show|our|the)\b[^?.!]{0,40}\baccruals\s+(?:should|do|for|to|are\s+needed|need)\b", _I)


def _to_accrue(it: Asked) -> Told | None:
    """The bills that came and aren't marked done, as somewhere to start. What the books already have isn't known."""
    if not _ACCRUE.search(it.question) or it.opened is not None:
        return None
    months = {f"{date(2000, n, 1):%B}".lower() for n in range(1, 13)}
    named = {word for word in re.findall(r"[a-z]+", it.question.lower()) if word in months and word != "may"}
    if named - {f"{it.day:%B}".lower()} or re.search(r"\blast\s+(?:month|year|quarter)\b", it.question, _I):
        return None
    rows = [bill for bill in _rows(it) if bills.is_owed(bill)]
    if not rows or len(rows) > 12:
        return None
    return _bill_list(it, rows, "To look at for accruals, from the mail only: the bills that came and aren't marked done here.",
                      f"They add up to {' and '.join(bills.totals(rows))}. This is a start, not the entry: check your books for what is already entered, which month each belongs to, and costs nobody has billed yet.")


_PERIOD_ON = when_used(_START + r"(?:(?:what|how)\s+about\s+|and\s+|from\s+|in\s+|for\s+)*(?P<when>(?:last|the\s+previous)\s+(?:week|month|quarter|year)|the\s+(?:week|month)\s+before|(?:in\s+)?(?:january|february|march|april|may|june|july|august|september|october|november|december))" + _END, _I)


def _not_so_far_back(it: Asked) -> Told | None:
    """What came in before the first email here: there is no mail of those days, whatever is asked of them."""
    question = it.question
    if on := _PERIOD_ON.match(question):
        last = next((said for said, _ids in reversed(it.earlier) if not _PERIOD_ON.match(said)), "")
        if not re.search(r"\b(?:came|come|arriv\w+|got|get|receiv\w*|sent|invoices?|bills?|e-?mails?|mail|new)\b", last, _I) or re.search(r"\bdue\b|\bowe\b", last, _I):
            return None
        question = f"what emails came in {on['when'].lower().replace('the week before', 'last week').replace('the month before', 'last month').replace('the previous', 'last')}?"
    when = asked.came(question, it.day)
    start = clock.parse_stamp(it.store.mail_span()[0])
    if when is None or start is None:
        return None
    first = start.astimezone(it.settings.tz).date()
    if not when.spans or max(last for _first, last in when.spans) >= first:
        return None
    named = f"{when.spans[0][0]:%B %Y}" if when.said in {"last month"} else ""
    return Told(f"Nothing here came in {when.said.removeprefix('in ')}{f' ({named})' if named else ''}: the mail in CloseDesk starts on {_long(first.isoformat())}.")


_MATCH_PO = when_used(r"\b(?:match(?:es)?|agree(?:s)?|same\s+(?:amount\s+|total\s+)?as|tie(?:s)?(?:\s+(?:out|up))?|line\s+up|compare|against|reconcile|differ\w*|equal|same\s+amount)\b", _I)
_PO = when_used(r"\b(?:p\.?o\.?s?|purchase\s+orders?)(?:[\s#-]*[\w-]*\d)?\b", _I)


def _matches_po(it: Asked) -> Told | None:
    if not (_MATCH_PO.search(it.question) and _PO.search(it.question) and (it.opened is not None or re.search(r"\b(?:invoices?|bills?)\b", it.question, _I))):
        return None
    from controller_inbox.assistant import _has_words, _is_about

    words = _words(re.sub(r"\b(?:compare|against|reconcile|line|tie|ties|out|equal|purchase|orders?)\b", " ", _PO.sub(" ", it.question), flags=_I))
    invoices = [email for email in it.store.list_emails(category=DocumentType.AP_INVOICE.value, held=False, limit=200) if _is_about(email, words)] if words else [it.opened] if it.opened is not None else [
        email for email in it.store.get_emails(it.before).values() if email.category == DocumentType.AP_INVOICE]
    invoices = [email for email in _once(invoices) if email.category == DocumentType.AP_INVOICE and email.extracted.payable is not None]
    if len(invoices) != 1:
        return None
    invoice = invoices[0]
    vendor = [word.lower() for word in re.findall(r"\w{3,}", next((bill["vendor"] for bill in _rows(it) if bill["id"] == invoice.id), invoice.sender_name))][:1]
    orders = [email for email in it.store.list_emails(category=DocumentType.PURCHASE_ORDER.value, held=False, limit=200) if vendor and _has_words(email, vendor)]
    if named := set(invoice.extracted.po_numbers):
        orders = [email for email in orders if named & set(email.extracted.po_numbers)] or orders
    if not orders:
        return Told(f"I can't check it: no purchase order for {vendor[0].capitalize() if vendor else 'them'} is in the mail. The invoice is {_about(invoice)}.", [invoice])
    if len(orders) != 1 or len(orders[0].extracted.amounts) != 1:
        return None
    order = orders[0]
    ours, theirs = order.extracted.amounts[0], invoice.extracted.payable
    number = _po_number(order)
    same = abs(ours - theirs) < 0.005
    lead = f"**Yes, the amounts match:** both are {fmt_money(theirs)}." if same else f"**No, the amounts differ** by {fmt_money(abs(ours - theirs))}."
    unsaid = "" if named else " The invoice names no PO number, so check that it is for this order."
    return Told(f"{lead}\n- Invoice {invoice.extracted.primary_invoice or ''} from {_name(invoice)}: {fmt_money(theirs)} [1]\n- {number}: {fmt_money(ours)} [2]\nOnly the totals were compared, not the lines or what was received.{unsaid}", [invoice, order])


def _po_number(order: EmailRecord) -> str:
    """The purchase order's number as it is written: "PO-77821"."""
    number = next(iter(order.extracted.po_numbers), "")
    written = re.search(rf"\bP\.?O\.?[\s#-]*{re.escape(number)}(?!\w)", f"{order.subject} {order.body_text}", _I) if number else None
    return written[0] if written else f"PO {number}" if number else "The PO"


_APPROVE_THIS = when_used(_START + _CAN_YOU + r"(?:approve|sign\s+off(?:\s+on)?|ok)\s+(?!to\b|(?:or|and|by|next|today|before|lists?|queue|first)\b)(?P<what>\w.*)$", _I)


def _approve_it(it: Asked) -> Told | None:
    if not (found := _APPROVE_THIS.match(it.question)):
        return None
    emails = _which(it, re.sub(r"\b(?:for\s+me|report|please)\b", " ", found["what"], flags=_I))
    if len(emails) != 1 or attachments_locked(emails[0]):
        return None
    email = emails[0]
    amount = f" ({fmt_money(email.extracted.amounts[0])})" if len(email.extracted.amounts) == 1 else ""
    first = " First call the sender on a number you already have: it has a payment caution." if doubted(email) else " For a reply to send, ask *draft a reply saying approved*."
    return Told(f"CloseDesk can't approve anything, so nothing was approved. It is yours to answer: {_about(email)}{amount}.{first}", [email])


# One fact of one email -------------------------------------------------------------------------------------------------

_ASKS_WHO = when_used(r"\bwho\s+(?:sent|wrote|is|was|did|e-?mailed)\b[^?.!]*|\bwho(?:['’]?s)\s+(?:it|that|this)?\s*from\b|\bfrom\s+who\w?\b|\bwho\s+from\b|\bwho(?:['’]?s|\s+is)\s+the\s+sender\b", _I)
_ASKS_SENDER = when_used(_START + r"(?:who\s+(?:sent|wrote|e-?mailed)\b.*|who(?:['’]?s|\s+is|\s+was)\s+(?:(?:it|that|this|the\s+\w+)(?:\s+one)?\s+)?from|(?:from\s+who\w?|who\s+from)|who(?:['’]?s|\s+is)\s+the\s+sender.*|who\s+did\s+(?:it|that|this)\s+come\s+from)\W*$", _I)
_ASKS_WHEN_CAME = when_used(r"\bwhen\s+(?:did|was|were)\b[^?.!]*\b(?:come|came|arrive|arrived|sent?|send|received?|get|got|write|email)\b|\bwhat\s+(?:day|time)\s+did\b[^?.!]*\b(?:come|arrive|send|email)\b", _I)
_ASKS_WHEN = when_used(r"\bwhen\b|\bby\s+what\s+(?:day|date)\b|\bdue\s+date\b|\bdeadline\b|\bhow\s+long\s+do\s+(?:i|we)\s+have\b|\bwhat\s+(?:day|date)\b", _I)
_DUE_WORDS = when_used(r"\b(?:due|need|needs|needed|want|wants|answer|respond|response|reply|pay|by|deadline|expire|expires|have\s+to|must|back|done|finish|submit)\b|^\W*(?:(?:and|so)\W+)?(?:by\s+)?when\W*$", _I)
_ASKS_MUCH = when_used(r"\bhow\s+much\b|\b(?:the|what|total|proposed)\s+amount\b|\bamount\b|\bfor\s+how\s+much\b|\bgross\b|\bnet\s+pay\b|\bwhat\s+did\b[^?.!]*\bpay\b|\bbalance\b|\btotal\b", _I)
_ASKS_NUMBER = when_used(r"\b(?:invoice|inv|bill|po|report|reference|ref)\s*(?:number|no\b\.?|num\b|#)", _I)
_ASKS_FILE = when_used(r"\bwhere(?:['’]?s|\s+is|\s+are)\b[^?.!]*\b(?:attachments?|files?|pdf|invoice|spreadsheet)\b|\b(?:is|was|are|were)\s+(?:there|the|an?|any(?:thing)?|something)\b[^?.!]*\b(?:attach\w*|files?)\b|\bdid\b[^?.!]*\battach\b|\b(?:can['’]?t|cannot|don['’]?t)\s+(?:find|see|open)\s+(?:the|an?|any)\s+(?:attachment|file|pdf)", _I)
_ASKS_INSIDE = when_used(r"\bwhat(?:['’]?s|\s+is|\s+does)\b[^?.!]*\b(?:attachment|attached\s+file|file|spreadsheet|csv|pdf)\b(?:\s+(?:say|show|have\s+in\s+it|contain))?\W*$|\b(?:open|show(?:\s+me)?|read)\s+(?:me\s+)?the\s+(?:attachment|file)\W*$|\b(?:is|are)\s+(?:that|this|it|they|those|these)\b[^?.!]{0,30}\bin\s+the\s+(?:attachment|file|spreadsheet)\b", _I)
_ASKS_WANT = when_used(r"\bwhat\s+(?:does|do|did|is|are|was|were)\b[^?.!]*\b(?:want|wants|need|needs|asking|ask|asked|after|request\w*|expect\w*|require\w*|looking\s+for)\b|\bwhat\s+(?:has|have)\b[^?.!]*\b(?:asked|requested)\b|\bwhat(?:['’]?s|\s+is)\b[^?.!]*\b(?:asking|after|want|need)\b", _I)
_ASKS_ANSWERED = when_used(r"\b(?:has|have|did|was|were|is)\b[^?.!]*\b(?:been\s+(?:answered|replied|approved)|(?:i|we|anyone|anybody|someone|you)\s+(?:ever\s+|already\s+)?(?:answer|answered|reply|replied|respond|responded|get\s+back|got\s+back|gotten\s+back|write\s+back|written\s+back|approve|approved)|(?:get|gotten|got|had)\s+(?:an?\s+)?(?:answer|reply|response))\b", _I)
_ASKS_PERIOD = when_used(r"\b(?:what|which)\s+(?:period|dates?|days|months?|time|timeframe)\b[^?.!]*\b(?:cover|covers|for|statement|include|span|on)\b|\bstatement\s+(?:period|dates)\b|\bperiod\b[^?.!]*\bcover", _I)
_ASKS_CHANGE = when_used(r"\b(?:go|went|gone|going|come|moved?|change[ds]?|increase[ds]?|decrease[ds]?|grow|grew|drop(?:ped)?|fall|fell|rise|rose|difference|gain(?:ed)?)\b", _I)
_BALANCES = when_used(r"\b(?P<which>beginning|opening|starting|ending|closing)\s+balance\s*:?\s*(?P<sign>[-(])?\s*\$?\s*(?P<sum>\d[\d,]*\.\d\d)", _I)
_PERIOD = when_used(r"\bstatement\s+period\s*:?\s*(?:from\s+)?(?P<a>[A-Za-z]+\.?\s+\d{1,2},?\s+\d{4}|\d{1,2}/\d{1,2}/\d{2,4})\s*(?:through|thru|to|until|[-–])\s*(?P<b>[A-Za-z]+\.?\s+\d{1,2},?\s+\d{4}|\d{1,2}/\d{1,2}/\d{2,4})", _I)
_BILL_KINDS = {DocumentType.AP_INVOICE, DocumentType.VENDOR_STATEMENT, DocumentType.CREDIT_MEMO}


def _texts(email: EmailRecord) -> list[str]:
    return [email.body_text or "", *(att.extracted_text or "" for att in email.attachments)]


def _fact(it: Asked) -> Told | None:
    text = it.question
    if len(text.split()) > 22:
        return None
    for ask, told in ((_ASKS_PERIOD, _said_period), (_ASKS_ANSWERED, _said_answered), (_ASKS_SENDER, _said_sender), (_ASKS_WHEN_CAME, _said_came), (_ASKS_NUMBER, _said_number),
                      (_ASKS_FILE, _said_file), (_ASKS_INSIDE, _said_inside), (_ASKS_WANT, _said_want), (_ASKS_CHANGE, _said_change), (_ASKS_MUCH, _said_much), (_ASKS_WHEN, _said_when)):
        if not ask.search(text):
            continue
        if told not in {_said_file, _said_inside, _said_want} and re.search(r"\b(?:invoices|bills|e-?mails|payments)\b(?!\s+#?\d)", text, _I):
            return None  # of several at once: a list
        emails = _which(it)
        if not emails or len(emails) > 3 or any(attachments_locked(email) for email in emails):
            return None
        if len(emails) > 1:
            if told is not _said_sender:
                continue
        if (said := told(it, emails)) is not None:
            return said
    return None


def _said_sender(it: Asked, emails: list[EmailRecord]) -> Told | None:
    if any(email.source not in {"demo"} and not email.sender_email for email in emails):
        return None
    lines = [f"**{_name(email)}** ({email.sender_email}), {clock.format_when(email.received_at or '', it.settings.tz)}: {email.titled} [{n}]" for n, email in enumerate(emails, start=1)]
    return Told("\n".join(lines if len(lines) == 1 else [f"- {line}" for line in lines]), emails)


def _said_came(it: Asked, emails: list[EmailRecord]) -> Told | None:
    return Told(f"**{clock.format_when(emails[0].received_at or '', it.settings.tz)}**: {_about(emails[0])}.", emails)


def _said_period(it: Asked, emails: list[EmailRecord]) -> Told | None:
    for text in _texts(emails[0]):
        if found := _PERIOD.search(text):
            return Told(f"**{found['a']} through {found['b']}**, as the statement says: {_about(emails[0])}.", emails)
    return None


def _said_change(it: Asked, emails: list[EmailRecord]) -> Told | None:
    if not re.search(r"\b(?:balance|bank|account|cash|statement|checking)\b", it.question, _I) or re.search(r"\bbetween\b", it.question, _I):
        return None
    for text in _texts(emails[0]):
        sums = {}
        for found in _BALANCES.finditer(text):
            if found["sign"]:
                return None
            sums.setdefault("start" if found["which"].lower() in {"beginning", "opening", "starting"} else "end", float(found["sum"].replace(",", "")))
        if len(sums) == 2:
            by = round(sums["end"] - sums["start"], 2)
            way = "up" if by > 0 else "down"
            lead = f"It went {way} by **{fmt_money(abs(by))}**" if by else "It didn't change"
            return Told(f"{lead}: from {fmt_money(sums['start'])} to {fmt_money(sums['end'])}, in {_about(emails[0])}.", emails)
    return None


def _said_number(it: Asked, emails: list[EmailRecord]) -> Told | None:
    email = emails[0]
    number = (_po_number(email) if email.extracted.po_numbers else "") if re.search(r"\b(?:po|purchase\s+order)\b", it.question, _I) else email.extracted.primary_invoice
    if number:
        return Told(f"**{number}**: {_about(email)}.", emails)
    if email.category not in _BILL_KINDS:
        written = re.search(r"\b[A-Z]{2,5}-?\d{3,}\b", email.subject)
        return Told(f"**{written[0]}**: {_about(email)}.", emails) if written else None
    came = " No file came with it either, though it says one is attached." if "missing_attachment" in email.flags else ""
    return Told(f"It gives no number.{came} {_about(email)}.", emails)


def _said_file(it: Asked, emails: list[EmailRecord]) -> Told | None:
    email = emails[0]
    if email.attachments:
        names = ", ".join(f"**{att.filename}**" for att in email.attachments[:6])
        return Told(f"{names}, on {_about(email)}. Open the email to see {'it' if len(email.attachments) == 1 else 'them'}.", emails)
    if "missing_attachment" in email.flags:
        return Told(f"**No file came with it**, though it says one is attached: {_about(email)}. Ask {_name(email)} to send it again: *draft a reply asking for the missing file*.", emails)
    return Told(f"No file came with {_about(email)}, and it doesn't say that one is attached.", emails)


_CELL = when_used(r"[A-Z]{1,3}\d+(?: \((?P<head>[^)]*)\))?: (?P<value>[^|]*)")
_ROWS_SHOWN = 12


def _said_inside(it: Asked, emails: list[EmailRecord]) -> Told | None:
    """A small table whole, a row a line. Anything longer is left to the chat's own reading of files."""
    email = emails[0]
    if len(email.attachments) != 1 or doubted(email):
        return None
    att = email.attachments[0]
    rows = [[(cell["head"] or "", cell["value"].strip()) for cell in _CELL.finditer(line)] for line in (att.extracted_text or "").splitlines() if _CELL.match(line)]
    body = [row for row in rows if row and all(head for head, _value in row)]
    if not body or len(body) > _ROWS_SHOWN or len({tuple(head for head, _value in row) for row in body}) != 1 or max(len(row) for row in body) > 6:
        return None
    lines = ["- " + ", ".join(f"{head} {_figure(value)}" for head, value in row) for row in body]
    before = [" ".join(value for _head, value in row) for row in rows if row not in body and not any(value in {head for head, _ in body[0]} for _head, value in row)]
    return Told("\n".join([f"**{att.filename}**, on {_about(email)}:", *(f"- {one}" for one in before[:4]), *lines]), emails)


def _said_want(it: Asked, emails: list[EmailRecord]) -> Told | None:
    email = emails[0]
    tasks = [task for task in _open_tasks(email) if task.source not in _RULES]
    if not tasks or email.category == DocumentType.MEETING:
        return None
    lead = f"{_name(email)} needs: "
    titles = list(dict.fromkeys(task.title.removeprefix(lead).rstrip(".") for task in tasks))
    day = _due(email)
    by = f", by **{clock.day_words(day, it.day)}**" if day else ""
    amount = fmt_money(email.extracted.amounts[0]) if len(email.extracted.amounts) == 1 else ""
    figure = f", {amount}" if amount and amount not in f"{email.titled} {' '.join(titles)}" else ""
    if len(titles) == 1:
        text = " ".join(f"{email.subject}. {email.body_text}".lower().split())
        # In quotation marks only when the email has the words: a task's title may be CloseDesk's own.
        return Told(f"{_quote(titles[0]) if titles[0].lower() in text else titles[0]}{by}. {_about(email)}{figure}.{_not_theirs(it, email)}", emails)
    return Told("\n".join([f"{_about(email)}{figure}{by}:", *(f"- {title}" for title in titles[:8])]) + _not_theirs(it, email), emails)


def _not_theirs(it: Asked, email: EmailRecord) -> str:
    """Said when the question names somebody the email is about and not from."""
    from controller_inbox.assistant import _as_typed, _has_term, _spaced

    if it.opened is not None:
        return ""
    who = [word for word in _words(it.question) if not _has_term(_spaced(f"{email.sender_name} {email.sender_email}"), word) and _has_term(_spaced(email.subject), word) and _is_a_name(email, word)]
    return f" {_name(email)} ({email.sender_email}) sent it, not {' '.join(_as_typed(word, it.question).capitalize() for word in who)}." if who and not any(pattern.search(it.question) for pattern, _kind in _KINDS) else ""


def _is_a_name(email: EmailRecord, word: str) -> bool:
    """Whether the text of the email writes a word as a name: "to Lakeside Tooling", with a capital inside a sentence."""
    return re.search(rf"[a-z,]\s+(?:[A-Z][\w&-]+\s+)?{re.escape(word.capitalize())}\b", email.body_text or "") is not None


def _said_answered(it: Asked, emails: list[EmailRecord]) -> Told | None:
    email = emails[0]
    if any(email.id in (gone or set()) for gone in [it.store.done_ids()]):
        return Told(f"You marked it done: {_about(email)}. CloseDesk doesn't see the mail you send, so it can't tell whether a reply went out.", emails)
    if not (tasks := [task for task in _open_tasks(email) if task.source not in _RULES]):
        return None
    day = _due(email)
    return Told(f"**It is still open here**: {tasks[0].title.rstrip('.')}{f' (by {clock.day_words(day, it.day)})' if day else ''} [1]. CloseDesk doesn't see the mail you send, so it can't tell whether you answered outside it.", emails)


def _figure(value: str) -> str:
    """A figure of a table with its cents: "3,794.2" is 3,794.20."""
    return re.sub(r"^(-?)(\d[\d,]*)\.(\d+)$", lambda match: f"{match[1]}{int(match[2].replace(',', '')):,}.{match[3]:0<2}", value)


def _said_bill(it: Asked, email: EmailRecord) -> Told | None:
    """A bill's amount and due day, as Bills to pay has them; what is owed to someone in all is said there too."""
    rows = [bill for bill in _rows(it) if bill["id"] == email.id]
    named = re.search(r"\b[a-z]{1,6}-?\d[\w-]*\d\b", it.question, _I)  # by its number: Bills to pay's own answer has every bill of that number
    bare = it.opened is None and not it.before and not re.search(r"\b(?:is|are|was|when|how|what|whats|invoice|bill|needs?|pay)\b", re.sub(r"\bpay\s+app", "", it.question), _I)
    if len(rows) != 1 or named or bare or _OWES.search(it.question) or not re.search(r"\b(?:amount|how\s+much|due|when|total)\b", it.question, _I):
        return None
    return Told(f"{_bill_said(rows[0], 1, it.day)}, as in Bills to pay.", [email])


_OWES = when_used(r"\bow(?:e|es|ed|ing)\b|\bpaid\b|\blate\b|\boverdue\b|\bdiscount|\bsave\b|\bfrom\s+them\b", _I)


def _said_much(it: Asked, emails: list[EmailRecord]) -> Told | None:
    email = emails[0]
    if re.search(r"\bow(?:e|es|ed|ing)\b", it.question, _I):
        return None  # Bills to pay, or an aging that lists them
    if it.opened is None and not it.before and set(_words(it.question)) <= {"net", "gross"}:
        return None  # names no email: any with "Net 30" would do
    if email.category in _BILL_KINDS and email.id in {bill["id"] for bill in _rows(it)}:
        return _said_bill(it, email)
    from controller_inbox.assistant import _has_term, _spaced

    text = it.question
    who = _spaced(f"{email.sender_name} {email.sender_email}")
    titled = _spaced(email.subject)
    narrow = [word for word in _terms(text) if not _has_term(who, word) and (word.isdigit() or not _has_term(titled, word))]
    # What the email says with every word asked for ("gross pay"), before a table is looked through.
    if narrow:
        for sentence in _sentences(email):
            if re.search(r"\d", sentence) and all(_has_term(_spaced(sentence), word) for word in narrow) and re.search(r"[$€£]\s?\d", sentence):
                return Told(f"{_quote(sentence)} {_about(email)}.", emails)
        for att in email.attachments:
            rows = table_lookup.answer(att.extracted_text or "", re.sub(r"\b(?:last|latest|most\s+recent)\b", " ", text, flags=_I))
            if rows is not None and any(name.startswith("Total of ") and name.removeprefix("Total of ").lower() not in text.lower() for name, _value in rows.points):
                continue  # a column nobody asked for, added up
            if rows is not None and rows.points and len(rows.points) <= 3 and not rows.left:
                points = rows.points
                if some := [point for point in points if re.search(r"[.]\d", point[1])]:
                    points = some  # asked how much: not the date beside it
                figures = "; ".join(name.replace(": ", ", ") + f": **{_figure(value)}**" for name, value in points)
                return Told(f"{figures}, in {att.filename}. {_about(email)}.", emails)
    if len(email.extracted.amounts) == 1 and not [word for word in narrow if not _has_term(_spaced(" ".join([email.subject, *_texts(email)])), word)]:
        amount = fmt_money(email.extracted.amounts[0])
        said = next((sentence for sentence in _sentences(email) if amount.lstrip("$") in sentence), "")
        return Told(f"**{amount}**{f': {_quote(said)}' if said else ''} {_about(email)}.", emails)
    return None


def _terms(text: str) -> list[str]:
    """The words that say which figure: "gross", "net", a name, an invoice number."""
    from controller_inbox.assistant import keywords

    plain = {"pay", "paid", "amount", "total", "much", "last", "latest", "recent", "payroll", "register", "report", "expense", "invoice", "bill", "cost", "charge", "remittance"}
    return [word for word in keywords(re.sub(r"['’]s\b", "", text)) if word not in plain]


def _said_when(it: Asked, emails: list[EmailRecord]) -> Told | None:
    email = emails[0]
    if email.category in _BILL_KINDS and email.id in {bill["id"] for bill in _rows(it)}:
        return None if any("discount" in said.lower() for said, _ids in it.earlier[-2:]) else _said_bill(it, email)
    if not _DUE_WORDS.search(it.question) or email.category == DocumentType.MEETING:
        return None
    # A day of its own in a file ("when is the prepaid rollforward due"), else the email's.
    from controller_inbox.assistant import _has_term, _spaced

    who = _spaced(f"{email.sender_name} {email.sender_email} {email.subject}")
    if [word for word in _words(it.question) if not _has_term(who, word)]:
        for att in email.attachments:
            rows = table_lookup.answer(att.extracted_text or "", it.question)
            if rows is not None and len(rows.points) == 1 and re.fullmatch(r"\d{4}-\d\d-\d\d", rows.points[0][1]):
                return Told(f"**{_long(rows.points[0][1])}** ({rows.points[0][0]}), in {att.filename}. {_about(email)}.", emails)
        return None
    day = _due(email)
    if not day:
        said = next((sentence for sentence in _sentences(email) if re.search(r"\bexpires?\b|\bdue\b|\bby\b", sentence, _I) and re.search(r"\d|day\b", sentence)), "")
        return Told(f"{_quote(said)} It came {clock.format_when(email.received_at or '', it.settings.tz)}. {_about(email)}.", emails) if said else None
    at = date.fromisoformat(day)
    said = next((sentence for sentence in _sentences(email) if re.search(rf"\b{at:%B}\s+{at.day}\b|\b{at.month}/{at.day}\b|\b{at:%A}\b", sentence)), "")
    return Told(f"**{_long(day)}**{f': {_quote(said)}' if said else '.'} {_about(email)}.", emails)


# What isn't in the mail -----------------------------------------------------------------------------------------------

_FIND = when_used(_START + _CAN_YOU + r"(?:(?:find|get|show|pull\s+up|open|locate|look\s+for|search\s+for|dig\s+up)\s+(?:me\s+)?|where(?:['’]?s|\s+is|\s+are)\s+|do\s+(?:i|we)\s+have\s+|have\s+(?:i|we)\s+got\s+|(?:is|are)\s+there\s+)(?:an?|the|our|my|any|that)?\s*(?P<what>\w.*)$", _I)
_AT = when_used(r"\b(?:at|from|with|by)\s+(?!the\b|my\b|our\b|a\b|an\b|this\b|that\b|last\b|next\b|(?:month|week|quarter|year|end|close|noon|once|least|most|risk|work|home)\b|today|yesterday|me\b|us\b|(?:mon|tues|wednes|thurs|fri|satur|sun)day)(?P<who>[a-z&'’.-]+(?:\s+[a-z&'’.-]+){0,2})\W*$", _I)
_WHEN_TAIL = when_used(r"(?:\s+(?:(?:this|last|next|past)\s+\w+|today|yesterday|lately|recently|already|yet|so\s+far|before|again|please|(?:on\s+|in\s+)?(?:\w+day|january|february|march|april|may|june|july|august|september|october|november|december))){1,3}\W*$", _I)


def _said_somewhere(it: Asked, word: str) -> bool:
    """Whether any email has this as a word: in its text, its sender or a file. "lease" isn't in "please"."""
    from controller_inbox.assistant import _is_about

    return any(_is_about(email, [word]) for email in it.store.search_ranked([word], limit=20))


# Papers known by one word, with the words that would mean the same one.
_KNOWN_PAPERS = [
    (when_used(r"\bleases?\b", _I), ("lease", "rental"), ()),
    (when_used(r"\b(?:contracts?|agreements?)\b", _I), ("contract", "agreement"), (DocumentType.CONTRACT,)),
    (when_used(r"\bw-?9s?\b", _I), ("w-9", "w9"), ()),
    (when_used(r"\b(?:insurance|coi)\b", _I), ("insurance", "coi", "liability", "policy"), (DocumentType.INSURANCE,)),
    (when_used(r"\bwarrant(?:y|ies)\b", _I), ("warranty",), ()),
    (when_used(r"\bpermits?\b", _I), ("permit",), ()),
    (when_used(r"\bndas?\b", _I), ("nda", "disclosure", "confidentiality"), ()),
    (when_used(r"\bbudgets?\b", _I), ("budget", "forecast"), ()),
]
# Words after "from" or "at" that name nobody. A name typed small can't be told from other words like these, so nothing
# is said to be missing unless the search has nothing for the rest of the question either.
_NOBODY = frozenset("""
    customer customers client clients vendor vendors supplier suppliers employee employees candidate candidates contractor contractors people person someone somebody anyone anybody everyone everybody
    team staff boss manager management office accounting finance payroll legal bank banks auditor auditors lawyer attorney landlord tenant present hand large first last once moment start beginning end close all home work
    invoice invoices email emails phone card check cash wire mail inbox outlook aging report statement file attachment
""".split())


def _not_here(it: Asked) -> Told | None:
    """A paper or a company that nothing in the mail names. Said only when it is certain: a kind of paper known by its
    word, with nothing filed as one and none of the words for it anywhere, or a name no email has while the rest of the
    question finds nothing either. Whatever else isn't found is left to the search."""
    if it.opened is not None:
        return None
    from controller_inbox.assistant import _as_typed, keywords
    from controller_inbox.quick_lists import _IS_IT_THERE

    text, missing = it.question, []
    if re.search(r"\b(?:meetings?|calendar|calls?|appointments?)\b", text, _I):
        return None
    if _FIND.match(text) or _IS_IT_THERE.match(text):
        for pattern, same, filed in _KNOWN_PAPERS:
            if (paper := pattern.search(text)) and not any(_said_somewhere(it, word) for word in same) and not any(it.store.count_emails(category=kind.value) for kind in filed):
                missing = [paper[0]]
                break
    at = None if missing else _AT.search(_WHEN_TAIL.sub("", text))
    if at is not None and re.search(r"\b(?:what\w*|how\s+much|is|any\w*|did|do|have|show|find|got)\b", text, _I) and asked.named_day(at["who"], it.day) is None:
        words = keywords(at["who"])
        balance = re.search(r"\bbalance\b", text, _I) is not None and re.search(r"\bat\b", text, _I) is not None
        gone = [word for word in words if word.rstrip("s") not in _NOBODY and word not in _NOBODY and not _said_somewhere(it, word)]
        rest = [word for word in keywords(text) if word not in words and word not in _SAYS_WHICH]
        if gone and (balance or not any(word in _NOBODY for word in words) and not any(it.store.search_ranked([word], limit=1) for word in rest)):
            missing = gone
    if not missing:
        return None
    lead = f"It isn't in the mail: no email or file here has {' or '.join(f'“{_as_typed(word, text)}”' for word in missing)}."
    if re.search(r"\bbalance\b|\bbank\b|\bstatement\b", text, _I):
        others: dict[str, EmailRecord] = {}
        for email in it.store.list_emails(category=DocumentType.BANK_STATEMENT.value, held=False, limit=20):
            others.setdefault(_name(email), email)
        if others:
            named = [f"{bank} [{n}]" for n, bank in enumerate(list(others)[:4], start=1)]
            return Told(f"{lead} The only bank statement{' here is' if len(named) == 1 else 's here are'} from {', '.join(named)}.", list(others.values())[:4])
    return Told(f"{lead} CloseDesk looks only in the mail it was given, not in your folders or your accounting system.")


_PAPERS = [
    (when_used(r"\b(?:p\.?o\.?s?|purchase\s+orders?)\b", _I), DocumentType.PURCHASE_ORDER),
    (when_used(r"\bbank\s+statements?\b", _I), DocumentType.BANK_STATEMENT),
    (when_used(r"\bremittances?(?:\s+advices?)?\b", _I), DocumentType.REMITTANCE_ADVICE),
    (when_used(r"\bpay\s?roll(?:\s+(?:register|report|journal(?:\s+entry)?|je|entry))?\b", _I), DocumentType.PAYROLL),
    (when_used(r"\bexpense\s+(?:reports?|claims?)\b", _I), DocumentType.EXPENSE_REPORT),
]
_FIND_IT = when_used(_START + _CAN_YOU + r"(?:find|get|show|pull\s+up|open|locate|look\s+for|where(?:['’]?s|\s+is)|do\s+(?:i|we)\s+have|have\s+(?:i|we)\s+got|is\s+there|did\s+(?:i|we)\s+get)\b(?!.*\b(?:over|under|above|below|last|this|before|after|between)\b)", _I)


def _paper(it: Asked) -> Told | None:
    """"Find the PO for Northwind": that one, not everything with the vendor's name."""
    if it.opened is not None or not _FIND_IT.match(it.question):
        return None
    for pattern, kind in _PAPERS:
        if not pattern.search(it.question):
            continue
        from controller_inbox.assistant import _is_about

        words = _words(pattern.sub(" ", it.question))
        found = [email for email in it.store.list_emails(category=kind.value, held=False, limit=200) if _is_about(email, words)]
        if not found or len(found) > 5:
            return None
        lines = []
        for n, email in enumerate(found, start=1):
            amount = fmt_money(email.extracted.payable or email.extracted.amounts[0]) if len(email.extracted.amounts) == 1 else ""
            figure = amount or next(iter(re.findall(r"[$€£][\d,]+\.\d\d", email.summary)), "")
            amount = figure
            files = f" File: {', '.join(att.filename for att in email.attachments[:3])}." if email.attachments else " No file came with it."
            lines.append(f"{f'**{_po_number(email)}**: ' if kind == DocumentType.PURCHASE_ORDER else ''}{_about(email, n)}{f', {amount}' if amount and amount not in email.titled else ''}.{files}")
        if len(found) == 1 and (tasks := _open_tasks(found[0])):
            lines += ["Still to do:", *(f"- {task.title.rstrip('.')}" for task in tasks[:5])]
            return Told("\n".join(lines), found)
        return Told("\n".join(lines if len(lines) == 1 else [f"- {line}" for line in lines]), found)
    return None


_CAN_SEND = when_used(r"\b(?:which|what|any|anything|do\s+(?:i|we)\s+have|have\s+(?:i|we)\s+got)\b[^?.!]*\b(?:of\s+(?:these|those|this|them|it|that)|these|those|them|already|items?|she|he|they)\b[^?.!]*\b(?:send|have|got|ready|already|here|done)\b|\bdo\s+(?:i|we)\s+(?:already\s+)?have\s+(?:any|all|some)?\s*(?:of\s+)?(?:these|those|them|this|it|what\s+(?:she|he|they)\s+\w+)\b", _I)


def _ready_to_send(it: Asked) -> Told | None:
    """Which of the things the open email asks for have come as a file, by the files' names. Nothing is said to be ready."""
    from controller_inbox.assistant import _has_term, _spaced, keywords

    email = it.opened if it.opened is not None else (it.store.get_email(it.before[0]) if len(it.before) == 1 else None)
    if email is None or attachments_locked(email) or not _CAN_SEND.search(it.question):
        return None
    lead = f"{_name(email)} needs: "
    items = [task.title.removeprefix(lead) for task in _open_tasks(email) if task.title.startswith(lead)]
    if not items:
        return None
    files = [row for row in it.store.list_attachments() if row.get("email_id") != email.id]
    lines, found = [], [email]
    for item in items[:8]:
        words = [word for word in keywords(item) if len(word) > 1]
        fits = [row for row in files if words and all(_has_term(_spaced(str(row.get("filename", "")).replace("_", " ")), word) for word in words)]
        named = [one for row in fits if (one := it.store.get_email(row["email_id"])) is not None and not attachments_locked(one)][:1]
        found += [one for one in named if one.id not in {had.id for had in found}]
        lines.append(f"- {item}: " + (f"a file named like it came from {_name(named[0])} [{[one.id for one in found].index(named[0].id) + 1}]. Check that it is the finished one." if named else "no file named like it is in the mail."))
    head = "**None of them, from what is in the mail**" if len(found) == 1 else "Going by the files' names"
    return Told("\n".join([f"{head}. {_about(email)} asks for:", *lines, "They may be on your computer: CloseDesk sees only the mail."]), found)
