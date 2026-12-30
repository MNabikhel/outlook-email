"""What Ask CloseDesk says by itself, with no model, to a question about a page's own list or number: how many open tasks,
which bill is due first, what the bills just listed add up to, when month end is. Nothing here picks one email, one
person or one figure out of the mail from what was typed: that is left to the rest of the chat, which lists the emails."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from controller_inbox import asked, bills, clock, services
from controller_inbox.config import Settings
from controller_inbox.fraud import FREEMAIL, attachments_locked, domain_of, doubted, not_all_checked
from controller_inbox.models import EmailRecord
from controller_inbox.page_asks import Told
from controller_inbox.patterns import plain_letters, when_used
from controller_inbox.store import Store

_I = re.IGNORECASE
_START = r"^\W*(?:(?:and|so|ok|okay|but|then|hey|hi|well|um|now|also)\W+){0,3}"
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
    if len(asked_.question) > 300 or asked_.files:
        return None
    if _nth_gone(asked_, asked_.question):
        return Told(GONE)
    for one in (_still_open, _add_them_up, _counted, _nobody_answered, _close_day, _due_first, _bills_in, _to_accrue, _not_so_far_back):
        if (told := one(asked_)) is not None:
            return _with_caution(told)
    return None


CAUTION = "Call first, on a number you already have, not one from the email: it has a payment caution."


def _with_caution(told: Told) -> Told:
    """However short the answer, one about an email with a payment caution says to call first."""
    warned = [(n, email) for n, email in enumerate(told.emails, start=1) if doubted(email)]
    if not warned or re.search(r"\bcall\w*\b[^.\n]{0,60}\bnumber\s+you\s+already\s+have\b|\bbefore\s+you\s+have\s+called\b", told.text, _I):
        return told
    which = "" if len(told.emails) == 1 else f" ({', '.join(f'[{n}]' for n, _email in warned)})"
    return Told(f"{told.text}\n\n**{CAUTION}**{which}", told.emails, told.drew_on)


# Slips ---------------------------------------------------------------------------------------------------------------

# Known misspellings of the words people ask with. Nothing is guessed from how near a word is to another: "resort" is one
# letter off "report", and is a word of its own.
_SLIPS = {wrong: right for right, slips in {
    "account": "acct acount accout accoutn", "accounts": "accts acounts accouts", "amount": "ammount amout amoutn", "amounts": "ammounts amouts", "anything": "anyting anythng anthing anythin anyhting",
    "answer": "anwser awnser anser", "answered": "anwsered awnsered ansered", "approval": "aproval approvel approvl", "approvals": "aprovals approvels", "approve": "aprove appove approove", "approved": "aproved appoved approoved",
    "attached": "atached attatched attachd", "attachment": "attachement attatchment atachment attachmnet", "attachments": "attachements attatchments atachments", "balance": "balence ballance balanace", "balances": "balences ballances",
    "before": "befor beofre", "between": "betwen beetween", "calendar": "calender calander calandar", "confirm": "confrim comfirm", "deadline": "deadine dedline", "deadlines": "deadines dedlines", "discount": "discout discont",
    "document": "documnet docuemnt", "documents": "documnets docuemnts", "duplicate": "duplicat dublicate", "email": "emial eamil", "emails": "emials eamils", "everything": "everyting evrything everthing", "expense": "expence", "expenses": "expences",
    "friday": "firday fridya", "important": "importent importnat imporant", "invoice": "invocie invioce invoce invoise inovice", "invoices": "invocies invioces invoces invoises inovices", "latest": "lastest", "meeting": "meetting meeing meeitng",
    "meetings": "meettings meeings meeitngs", "message": "mesage messsage messge", "messages": "mesages messsages messges", "monday": "mondya", "month": "mounth", "overdue": "overude ovedue", "payment": "paymnet pyament paymet payemnt",
    "payments": "paymnets pyaments paymets payemnts", "payroll": "payrol", "please": "plese pleae", "question": "quesiton", "questions": "quesitons", "receipt": "reciept recipt receit", "receipts": "reciepts recipts receits", "receive": "recieve recive",
    "received": "recieved recived", "remind": "remnid", "reminder": "remider remindr", "reply": "repy", "report": "reprot repotr", "reports": "reprots", "request": "reqeust requst", "requests": "reqeusts requsts", "respond": "respnd", "response": "responce reponse",
    "schedule": "schedual shedule scedule", "second": "secnd", "statement": "stmt statment statemnt satement statemet", "statements": "stmts statments statemnts satements statemets", "suspicious": "suspicous suspisious", "thanks": "thnaks", "thursday": "thrusday thursady",
    "today": "todya", "tomorrow": "tommorow tommorrow tomorow tomorrrow", "tuesday": "teusday tuseday", "unpaid": "unapid", "urgent": "urgnet urgant", "vendor": "vendro", "vendors": "vendros", "wednesday": "wensday wendesday wednsday",
    "yesterday": "yesturday yesterdy",
}.items() for wrong in slips.split()}


def spelled(store: Store, question: str) -> str:
    """The question with its slips put right ("statment", "anyting", "aprove"): only a known misspelling, that no email
    has. A name, any other word, or one the mail uses, stays as typed."""

    def right(match: re.Match[str]) -> str:
        word = match[0]
        return _SLIPS[word] if word in _SLIPS and not store.search_ranked([word], limit=1) else word

    if len(question) > 300:
        return question
    return _reworded(re.sub(r"(?<![\w@.’'-])[a-z]{4,}(?![\w@’'-]|\.\w)", right, question))


_REWORDED = [
    # "A quick rundown of yesterday's mail", "recap today's emails": what came in then.
    (_whole(r"(?:(?:please\s+)?(?:give|show|get|send)\s+(?:me|us)\s+|i\s+(?:need|want)\s+|can\s+(?:i|you)\s+(?:get|have|give\s+me|do)\s+)?(?:an?\s+|the\s+)?(?:(?:quick|short|brief|little|fast)\s+)*(?:run[- ]?down|summary|recap|overview|round[- ]?up|list|digest|summari[sz]e|sum\s+up|recap|go\s+(?:over|through))\s+(?:(?:of|on|for)\s+)?(?:(?:all|my|the|our)\s+)*(?P<day>yesterday|today|this\s+week|last\s+week|this\s+morning|(?:mon|tues|wednes|thurs|fri|satur|sun)day)(?:['’]?s)?\s+(?:e-?mails?|mails?|inbox|messages?)",
            r"(?:(?:please\s+)?(?:give|show|get|send)\s+(?:me|us)\s+)?(?:an?\s+|the\s+)?(?:(?:quick|short|brief)\s+)*(?:run[- ]?down|summary|recap|overview|round[- ]?up|list|summari[sz]e|sum\s+up|recap|go\s+(?:over|through))\s+(?:(?:of|on)\s+)?(?:(?:all|my|the|our)\s+)*(?:e-?mails?|mails?|inbox|messages?)\s+(?:from\s+|of\s+|on\s+|that\s+came\s+(?:in\s+)?)?(?P<day2>yesterday|today|this\s+week|last\s+week|this\s+morning|(?:mon|tues|wednes|thurs|fri|satur|sun)day)"),
     "what emails came in {day}?"),
    (_whole(r"(?:(?:please|can\s+you)\s+)*(?:(?:show|give|list|get|find|pull\s+up)\s+(?:me\s+|us\s+)?)?(?:what|which|all|any|every)?\s*(?:(?:of|the|my|our|all)\s+)*(?:attachments?|attached\s+files|files|documents)\s+(?:(?:i|we)\s+got\s+|sent\s+(?:to\s+(?:me|us)\s+)?|received\s+)?(?:from\s+|for\s+|of\s+|in\s+|on\s+)?(?P<day>yesterday|today|this\s+week|last\s+week|this\s+month|last\s+month|(?:mon|tues|wednes|thurs|fri|satur|sun)day)"),
     "what files came in {day}?"),
]


def _reworded(question: str) -> str:
    """The question as the rest of the chat reads it: a recap or the files of some days are what came in on them."""
    for pattern, as_asked in _REWORDED:
        if found := pattern.match(question):
            day = next(value for value in found.groupdict().values() if value)
            return as_asked.format(day=("on " if day.lower().endswith("day") and day.lower() not in {"today", "yesterday"} else "") + " ".join(day.split()))
    return question


# An email that is gone -----------------------------------------------------------------------------------------------

_NTH = when_used(r"\b(?:the\s+)?(?:(?P<word>first|second|third|fourth|fifth|sixth|last|1st|2nd|3rd|4th|5th|6th)(?:\s+(?:one|e-?mail|message|person))?|(?:number|no\.?|#)\s?(?P<n>\d))(?!\s+(?:bill|quarter|half|week|time|notice|reminder))\b", _I)
_PLACES = {"first": 0, "1st": 0, "second": 1, "2nd": 1, "third": 2, "3rd": 2, "fourth": 3, "4th": 3, "fifth": 4, "5th": 4, "sixth": 5, "6th": 5, "last": -1}
GONE = "The email in that place isn't in CloseDesk any more, so there is nothing to look up. The others keep their places."


_NUMBER_OF = when_used(r"\b(?:invoice|bill|statement|contract|order|po|check|cheque|draw|app|application|account|unit|job|lot|phase|project|page|line|item|building|suite|store)\s{0,3}$", _I)  # "invoice number 3": its own


def _listed(it: Asked, text: str) -> list[str]:
    """What "the second one" counts in: the last answer, or the last list before it when that answer was of one email.
    An email that was removed since keeps its place, so the count is the one on screen."""
    if len(it.before) < 2 and re.search(r"\bone\b", text, _I):
        return next((said for _question, said in reversed(it.earlier) if len(said) > 1), it.before)
    return it.before


def _in_place(it: Asked, text: str) -> str | None:
    """The id of the email "the second one" counts to; "" when there are fewer, None when no place is named."""
    if it.opened is not None or not it.before or not (nth := _NTH.search(text)):
        return None
    ids = _listed(it, text)
    if len(ids) < 2 and not nth["n"]:
        return None
    place = _PLACES[plain_letters(nth["word"])] if nth["word"] else int(nth["n"]) - 1
    return ids[place] if -1 <= place < len(ids) else ""


def counted_in(it: Asked) -> list[str]:
    """The emails to go on with: the last answer's, or those of the list before it when "the third one" counts there."""
    return _listed(it, it.question) if _in_place(it, it.question) else it.before


def _nth_gone(it: Asked, text: str) -> bool:
    """Whether the email asked about by its place was removed: the next one isn't it. Only where the question goes on
    from the last answer: "the last email from Maya" is looked for, whatever the last answer was about."""
    nth = _NTH.search(text)
    if nth is None or not (nth["n"] or re.search(r"\b(?:one|e-?mail|message|person)$", nth[0], _I)) or nth["n"] and _NUMBER_OF.search(text[:nth.start()]):
        return False
    one = _in_place(it, text)
    if not one or it.store.get_email(one) is not None:
        return False
    from controller_inbox.assistant import describes_another

    return not describes_another(text, nth, list(it.store.get_emails(_listed(it, text)).values()))


# Who wrote -----------------------------------------------------------------------------------------------------------

def _whose(email: EmailRecord) -> str:
    """Where somebody writes from: their company's domain, or the whole address at a free mail service."""
    address = (email.sender_email or "").strip().lower()
    domain = domain_of(address)
    return address if domain in FREEMAIL else domain


# Counts, as the pages have them --------------------------------------------------------------------------------------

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
    counts = it.store.counts()
    if _HOW_MANY_TASKS.match(it.question):
        n, late = counts["open_actions"], len(it.store.list_actions(due_on_or_before=it.day.isoformat()))
        by = f" {late} of them {'is' if late == 1 else 'are'} due today or earlier." if late else ""
        return Told(f"**{n:,} open task{'' if n == 1 else 's'}**, as in Tasks.{by}")
    if _HOW_MANY_MATTER.match(it.question):
        return Told(f"**{counts['important']:,}** of {counts['emails']:,} emails are filed as Important and not done, as in the left menu.")
    if _HOW_MANY_UNREAD.match(it.question):
        left = counts["important"] + counts["informational"] + counts["reference"]
        return Told(f"CloseDesk doesn't keep track of what you have read, only of what you marked done: **{left:,}** of {counts['emails']:,} emails aren't marked done.")
    if _HOW_MANY_HELD.match(it.question):
        n = counts["fraud_alerts"]
        yet = f" {said}" if (said := not_all_checked(it.store)) else ""
        if not n and yet:
            return Told(f"**None so far.**{yet}")
        return Told(f"**{n:,} email{' is' if n == 1 else 's are'}** held as possible payment fraud. Fraud check, in the left menu, has {'it' if n == 1 else 'them'}.{yet}" if n else "**None.** No email is held as possible payment fraud.")
    if _HOW_MANY_MAILS.match(it.question) and "today" not in it.question.lower():
        return Told(f"**{counts['emails']:,} email{'' if counts['emails'] == 1 else 's'}**: {counts['important']:,} Important, {counts['informational']:,} Informational and {counts['reference']:,} Reference still to do.")
    return None


_NOT_BACK = _whole(
    r"who\s+(?:has\s*n['’]?o?t|have\s*n['’]?o?t|did\s*n['’]?o?t|never|still\s+has\s*n['’]?o?t)\s+(?:(?:gotten|got|get|come|came)\s+back\s+to|answer(?:ed)?|repl(?:y|ied)(?:\s+to)?|respond(?:ed)?(?:\s+to)?|written\s+back(?:\s+to)?)(?:\s+(?:me|us))?(?:\s+yet)?",
    r"(?:who|what)\s+(?:am\s+i|are\s+we)\s+(?:still\s+)?waiting\s+(?:on|for)(?:\s+(?:an?\s+)?(?:answers?|repl(?:y|ies))(?:\s+from)?)?",
    r"(?:who|what)\s+have(?:\s*n['’]?t|\s+not)?\s+(?:i|we)\s+(?:not\s+)?heard\s+back\s+(?:from|on|about)(?:\s+yet)?",
    r"(?:did|has|have)\s+(?:anyone|anybody|everyone)\s+(?:not\s+)?(?:(?:gotten|got|get)\s+back\s+to|answer(?:ed)?|repl(?:y|ied)(?:\s+to)?)\s+(?:me|us|my\s+e-?mails?)(?:\s+yet)?")


def _nobody_answered(it: Asked) -> Told | None:
    if not _NOT_BACK.match(it.question):
        return None
    return Told("I can't tell. CloseDesk sees the mail that comes in, not what you sent, so it doesn't know who owes you an answer.")


_CLOSE = _whole(
    r"(?:when(?:['’]?s|\s+is|\s+does|\s+do)?|what\s+(?:day|date)\s+is)\s+(?:(?:the|our|next|this|we)\s+)*(?:month[- ]?end(?:\s+close)?|close|closing|month\s+close|end\s+of\s+(?:the\s+)?month|books?\s+close|month)(?:\s+(?:the\s+)?(?:books|month|day|this\s+month|due))*",
    r"how\s+(?:many\s+days|long)\s+(?:(?:do\s+(?:i|we)\s+have|is\s+(?:it|there)|are\s+(?:left|there))\s+)?(?:(?:left|to|until|till|before|for)\s+)*(?:the\s+)?(?:month[- ]?end|close)(?:\s+close)?")


def _long(day: str) -> str:
    at = date.fromisoformat(day)
    return f"{at:%A} {at:%B} {at.day}, {at.year}"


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


# Bills to pay --------------------------------------------------------------------------------------------------------

_FIRST_DUE = _whole(
    r"(?:which|what)(?:['’]?s)?\s+(?:(?:one|bill|invoice|payment)s?\s+)?(?:of\s+(?:those|these|them|the\s+(?:bills|invoices))\s+)?(?:(?:is|comes|are|falls|should\s+(?:i|we)\s+pay|do\s+(?:i|we)\s+(?:have\s+to\s+|need\s+to\s+)?pay|has\s+to\s+be\s+paid|needs?\s+(?:to\s+be\s+)?(?:paid|paying))\s+)?(?:due\s+)?(?:the\s+)?(?:first|soonest|earliest|next)(?:\s+due(?:\s+date)?)?",
    r"(?:which|what)\s+(?:bill|invoice|payment|one)\s+(?:is|has|comes)\s+(?:the\s+)?(?:most\s+urgent|(?:earliest|soonest|closest|nearest|next)\s+(?:due\s+date|deadline|due))",
    r"(?:what|which)(?:['’]?s|\s+is)\s+(?:the\s+|my\s+|our\s+)?(?:first|next|earliest|soonest)\s+(?:bill|invoice|payment)(?:\s+(?:due|to\s+pay|i\s+have\s+to\s+pay|that(?:['’]?s|\s+is)\s+due))?",
    r"(?:what|which)\s+(?:bill|invoice)\s+do\s+(?:i|we)\s+pay\s+first", r"(?:the\s+)?(?:first|next|earliest|soonest)\s+(?:(?:bill|invoice|payment)\s+due|due\s+(?:bill|invoice|payment))",
    r"(?:which|what)\s+vendor\s+(?:do|should|must)\s+(?:i|we)\s+(?:have\s+to\s+|need\s+to\s+)?pay\s+(?:first|next)")
_OF_THOSE = when_used(r"\bof\s+(?:those|these|them)\b|\bwhich\s+one\b|^\W*(?:(?:and|so|ok|okay)\W+)*which\s+(?:is|comes)\b", _I)

_A_BILL = when_used(r"\b(?:bill|invoice|payment|pay|paid|vendor)s?\b", _I)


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

    said = [bill["due_note"], bill["note"], bill["check"], bills_warned(bill), bills.run_said(bill.get("in_run", 0)), *(one["line"].rstrip(".") for one in (bill["hold"], bill["ok"], bill["credit"]) if one)]
    why = "; ".join(one for one in said if one)
    return f"**{bill['vendor']}**, {what}, {due}{f' ({why})' if why else ''} [{n}]"


def due_sooner(store: Store, before: list[str], of_bills: set[str], day: str) -> bool:
    """Whether the last answer had more than bills, and something else in it is due by ``day``: "which of those is due
    first?" isn't a bill then."""
    others = set(before) - of_bills
    return bool(others) and any(email.id in others for _task, email in store.list_actions(due_on_or_before=day))


_MOST = 12  # bills an answer lists, as the other lists of bills do


def _of_all(it: Asked) -> bool:
    """Whether the "which is due first?" that "what's next?" goes on from was asked of every bill, not of some just listed."""
    began = ""
    for question, _ids in reversed(it.earlier):
        if not _FIRST_DUE.match(question):
            break
        began = question
    return bool(_A_BILL.search(began)) and not _OF_THOSE.search(began)


def _due_first(it: Asked) -> Told | None:
    if not _FIRST_DUE.match(it.question) or it.opened is not None:
        return None
    of_those = bool(_OF_THOSE.search(it.question))
    if not of_those and not _A_BILL.search(it.question):
        if not _last_bills(it):
            return None  # "what is due next?": any deadline, unless it goes on from bills just listed
        of_those = True
    rows = owed = [bill for bill in _rows(it) if bills.is_owed(bill) and bill["due"]]
    if of_those:
        rows = [bill for bill in rows if bill["id"] in set(it.before)]
        if not rows:
            return None
        if due_sooner(it.store, it.before, {bill["id"] for bill in _rows(it)}, min(bill["due"] for bill in rows)):
            return None
        if re.search(r"\bnext\b", it.question, _I) and it.earlier and _FIRST_DUE.match(it.earlier[-1][0]):
            # "What's next?" after "which bill is due first?": the one after it.
            said = min(bill["due"] for bill in rows)
            if _of_all(it):  # that answer names one of those due next, and counts the others
                rows = owed
            rows = [bill for bill in rows if bill["due"] > said]
            if not rows:
                return None
    elif re.search(r"\bnext\b", it.question, _I):
        rows = [bill for bill in rows if bill["due"] >= it.day.isoformat()]
    if not rows:
        held = " that isn't on hold" if any(bill["hold"] and bill["due"] for bill in _rows(it)) else ""
        return Told(f"No bill with a due date is waiting in Bills to pay{held}.")
    soonest = min(bill["due"] for bill in rows)
    first = [bill for bill in rows if bill["due"] == soonest]
    after = sorted((bill for bill in rows if bill["due"] > soonest), key=lambda bill: bill["due"])
    others = sum(1 for bill in after if bill["due"] == after[0]["due"]) - 1  # and due that next day too
    after = after[:1]
    # One on hold isn't the one to pay first, but it isn't left out without a word.
    kept = [bill for bill in _rows(it) if bill["hold"] and bill["due"] and bill["due"] <= soonest and (not of_those or bill["id"] in set(it.before))]
    waiting, kept = len(kept) - 3, kept[:3]
    left, first = len(first) - _MOST, first[:_MOST]
    emails, numbers = _cited(it, [*first, *after, *kept])
    late = " It is already overdue." if soonest < it.day.isoformat() else ""
    said = [f"{'- ' if len(first) > 1 else ''}{_bill_said(bill, numbers[bill['id']], it.day)}" for bill in first]
    said[-1] += f".{late}" if len(first) == 1 else ""
    if left > 0:
        said.append(f"{left} more {'is' if left == 1 else 'are'} due that day: Bills to pay, in the left menu, has them all.")
    too = f" {others} more {'is' if others == 1 else 'are'} due that day too." if others > 0 else ""
    return Told("\n".join([*(["Due first, on the same day:"] if len(first) > 1 else []), *said, *(f"After that: {_bill_said(bill, numbers[bill['id']], it.day)}.{too}" for bill in after),
                           *(f"On hold, and due by then too: {_bill_said(bill, numbers[bill['id']], it.day)}." for bill in kept), *([f"{waiting} more on hold {'is' if waiting == 1 else 'are'} due by then."] if waiting > 0 else [])]), emails)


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


# "What should I accrue?", "which bills need to be accrued?", "accruals for September": asked of us, not "the accrued interest".
_ACCRUE = when_used(r"\b(?:should|must|can|do|need|needs|have|want|got|anything|something|what|bills|invoices)\s+(?:(?:i|we|you)\s+)?(?:(?:should|must|can|need|have|want|got)\s+)?(?:to\s+)?accrue\b"
                    r"|\b(?:should|must|to)\s+be\s+accrued\b|\bneeds?\s+accruing\b"
                    r"|\b(?:what|which|any|suggest\w*|list|show|our|the)\b[^?.!]{0,40}\baccruals\s+(?:should|do|for|to|are\s+needed|need)\b", _I)
# Every word of it is one of these, or it asks of something else: interest on a loan, vacation, what the books have.
_ACCRUE_WORDS = frozenset("""
    a about accrual accruals accrue accrued accruing all also am an and any anything are at be been before bill bills book books came can close closing come do does end ending
    entered entries entry for from get give got had hasn't have haven't help here hey hi i ideas in invoice invoices is it just list look may me month month's monthend must my need needed
    needs new not now of ok okay on open or our please pls prepare quarter record should show so some something still suggest suggested suggestions t thank thanks that the them then
    there these think this those thoughts to today unpaid us vendor vendors want we what which will with year yet you your
""".split())


def _to_accrue(it: Asked) -> Told | None:
    """The bills that came and aren't marked done, as somewhere to start. What the books already have isn't known."""
    if not _ACCRUE.search(it.question) or it.opened is not None:
        return None
    months = {f"{date(2000, n, 1):%B}".lower() for n in range(1, 13)}
    named = {word for word in re.findall(r"[a-z]+", it.question.lower()) if word in months and word != "may"}
    words = set(re.findall(r"[a-z]+(?:'[a-z]+)?", it.question.lower().replace("\u2019", "'")))
    if words - _ACCRUE_WORDS - months:
        return None
    if named - {f"{it.day:%B}".lower()} or re.search(r"\blast\s+(?:month|year|quarter)\b", it.question, _I):
        return None
    rows = [bill for bill in _rows(it) if bills.is_owed(bill)]
    if not rows or len(rows) > 12:
        return None
    return _bill_list(it, rows, "To look at for accruals, from the mail only: the bills that came and aren't marked done here.",
                      f"They add up to {' and '.join(bills.totals(rows))}. This is a start, not the entry: check your books for what is already entered, which month each belongs to, and costs nobody has billed yet.")


_ONLY_UNPAID = _whole(r"(?:(?:just|only|show(?:\s+me)?|which(?:\s+(?:of\s+(?:them|those|these)|ones?))?(?:\s+are)?|what\s+about)\s+)+(?:(?:the|those|ones?|that|are|still|bills|invoices)\s+)*(?:unpaid|open|outstanding|not\s+paid|still\s+(?:open|unpaid|to\s+pay)|to\s+pay)(?:\s+(?:ones?|bills|invoices))?",
                      r"(?:the\s+)?(?:unpaid|open|outstanding)\s+ones?(?:\s+only)?")


def _last_bills(it: Asked) -> list[dict[str, Any]]:
    """The bills of the last answer, when every email it cites brings one to pay: one on hold is open too."""
    rows = [bill for bill in _rows(it) if bill["id"] in set(it.before) and (bills.is_owed(bill) or bill["hold"])]
    return rows if rows and {bill["id"] for bill in rows} == set(it.before) else []


def _still_open(it: Asked) -> Told | None:
    """ "Just the unpaid ones", of the bills listed last."""
    if it.opened is not None or not it.before or not _ONLY_UNPAID.match(it.question) or not (rows := _last_bills(it)):
        return None
    emails, numbers = _cited(it, rows)
    lead = "It is still open in Bills to pay: it isn't marked done." if len(rows) == 1 else f"{'Both' if len(rows) == 2 else f'All {len(rows)}'} are still open in Bills to pay: none is marked done."
    owed = [bill for bill in rows if bills.is_owed(bill)]
    held = "one" if len(rows) - len(owed) == 1 else len(rows) - len(owed)
    sums = " and ".join(bills.totals(owed)) if len(rows) > 1 else ""
    added = [f"Without the {held} on hold, that is {sums}." if held else f"They add up to {sums}."] if sums else []
    return Told("\n".join([f"{lead} CloseDesk knows only the mail, not your bank.", *(f"- {_bill_said(bill, numbers[bill['id']], it.day)}" for bill in rows), *added]), emails)


_ADD_THEM = _whole(r"(?:(?:please|now|then|can\s+you|could\s+you)\s+)*(?:add|sum|total|tally|tot)\s+(?:(?:them|those|these|that|it|the\s+(?:bills|invoices|amounts|numbers))\s*)?(?:all\s*)?(?:up|together)?(?:\s+(?:all|together|for\s+(?:me|us)))*",
                  r"what(?:\s+(?:do|does|would)\s+(?:they|those|these|it|that)(?:\s+all)?)\s+(?:add\s+up|come|total|sum|amount)(?:\s+(?:up|out))?(?:\s+to)?(?:\s+(?:all\s+)?together)?", r"how\s+much\s+(?:is|are)\s+(?:that|they|those|these|it)\s+(?:all\s+)?(?:together|in\s+(?:all|total)|altogether)")


def _add_them_up(it: Asked) -> Told | None:
    """The bills listed last, added up: those of the last answer, or of the list before one bill was picked from it."""
    if it.opened is not None or not _ADD_THEM.match(it.question):
        return None
    owed = {bill["id"]: bill for bill in _rows(it) if bills.is_owed(bill)}
    for ids in [it.before, *(ids for _question, ids in reversed(it.earlier))]:
        rows = [bill for bill in _rows(it) if bill["id"] in set(ids) and bills.is_owed(bill)]
        others = [email for one, email in it.store.get_emails([one for one in ids if one not in owed]).items() if one not in owed]
        # A copy of a bill in the list is counted with it. Anything else in it was no list of bills.
        if any("duplicate_invoice" not in email.flags or attachments_locked(email) for email in others) or not rows:
            return None
        if len(rows) == 1:
            continue
        if any(bill["amount"] is None for bill in rows) or len(totals := bills.totals(rows)) != 1:
            return None
        emails, numbers = _cited(it, rows)
        copies = " A copy is counted once." if others else ""
        return Told("\n".join([f"They add up to {totals[0]}, {len(rows)} bills in all.{copies}", *(f"- {_bill_said(bill, numbers[bill['id']], it.day)}" for bill in rows)]), emails)
    return None


# What came in before the first email here ----------------------------------------------------------------------------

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
