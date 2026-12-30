"""More short answers of Ask CloseDesk with no model, beside ``quick_asks``: what CloseDesk itself does and where the mail
goes, whether to pay something, whether an email asks for anything, what an invoice prints ("Terms Net 15"), the rows of a
small table and whether they add up, and what follows on the bills just listed ("just the unpaid ones", "add the
Lakeside one"). A question is answered here only when the fact it asks for is at hand; otherwise the rest of the chat has it."""

from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation
from typing import Any

from controller_inbox import asked, bills, bills_asked, clock, table_lookup
from controller_inbox.fraud import attachments_locked, doubted
from controller_inbox.models import DocumentType, EmailRecord
from controller_inbox.money import fmt_money
from controller_inbox.page_asks import Told
from controller_inbox.patterns import when_used
from controller_inbox.quick_asks import (
    _END,
    _START,
    Asked,
    _about,
    _bill_said,
    _cited,
    _due,
    _figure,
    _held_told,
    _I,
    _look_for,
    _name,
    _did_you_mean,
    _only_amount,
    _open_tasks,
    _quote,
    _rows,
    _said_somewhere,
    _sentences,
    _texts,
    _which,
    _whole,
    _words,
    notes_on,
)

# CloseDesk itself -------------------------------------------------------------------------------------------------------

_YOU = r"(?:you|closedesk|this(?:\s+(?:app|program|tool|thing))?|the\s+app|it)"
_MY_MAIL = r"(?:(?:my|our|the|any|all|this)\s+)*(?:data|(?:e-?)?mails?|inbox|information|info|files|stuff|messages|attachments|documents|numbers|financials)"
_ABOUT_IT = [
    ("does", _whole(rf"what\s+(?:all\s+)?(?:can|do|does|could)\s+{_YOU}\s+(?:actually\s+|even\s+)?(?:do|help(?:\s+(?:me|us))?(?:\s+with)?)(?:\s+(?:for\s+(?:me|us)|here|exactly))?",
                    r"what\s+(?:can|could|should)\s+i\s+(?:ask|do\s+(?:here|with\s+(?:you|this)))(?:\s+(?:you|here|about))*", rf"how\s+(?:can|do)\s+{_YOU}\s+help(?:\s+(?:me|us))?",
                    rf"what\s+(?:are|is)\s+{_YOU}\s+(?:good|useful|used|able)\s*(?:for|at|to\s+do)?", r"what\s+is\s+(?:closedesk|this\s+(?:app|program|tool))(?:\s+for)?", r"what\s+do\s+you\s+know\s+how\s+to\s+do")),
    ("send", _whole(rf"(?:can|could|do|does|will|would|are)\s+{_YOU}\s+(?:able\s+to\s+|actually\s+|ever\s+|automatically\s+)*(?:send|answer|reply\s+to)\s+(?:(?:an?|my|our|out|the|any|these|those)\s+)*(?:e-?mails?|mails?|messages?|repl(?:y|ies)|them|people|vendors?)(?:\s+(?:out|for\s+(?:me|us)|by\s+(?:yourself|itself)|to\s+(?:people|vendors?|them|others|someone)|on\s+my\s+behalf|directly|automatically|yourself|from\s+(?:here|this)))*",)),
    ("change", _whole(rf"(?:can|could|do|does|will|would|did)\s+{_YOU}\s+(?:ever\s+|actually\s+)?(?:change|delete|move|modify|touch|edit|alter|mess\s+(?:up|with)|remove|write\s+to|mark)\s+(?:(?:anything|something|things|stuff|e-?mails?|mails?|messages?|any)\s+)*(?:(?:in|from|on|to|with)\s+)?(?:(?:my|our|the|any)\s+)*(?:outlook|inbox|mailbox|e-?mails?|mails?|messages?)(?:\s+(?:mails?|e-?mails?|inbox|messages?|as\s+read|in\s+outlook|account|itself))*",
                      r"(?:is|will)\s+(?:my\s+)?outlook\s+(?:be\s+)?(?:changed|touched|affected|safe|modified)(?:\s+by\s+(?:this|you|closedesk))?", r"is\s+(?:it|this|closedesk)\s+(?:read[- ]only|only\s+reading)(?:\s+(?:my\s+)?outlook)?")),
    ("private", _whole(
        rf"(?:is|are|does|do|did|will|has|have)\s+(?:any\s+of\s+)?{_MY_MAIL}\s+(?:ever\s+|being\s+|going\s+to\s+|all\s+|still\s+)*(?:go(?:ing|es)?|sent|leav(?:e|es|ing)|upload(?:ed)?|shared?|stor(?:ed|e)|kept|safe|secure|private|confidential|stay(?:s|ing)?|sold|used)\b(?:\s+(?:to|in|on|with|the|a|an|my|this|our|here|cloud|internet|web|online|outside|anywhere|somewhere|anyone|anybody|else|laptop|computer|machine|pc|office|network|company|off|out|of|for|train(?:ing)?|ai|models?|microsoft|openai|google|server|servers|you|closedesk|third|parties|local|locally|only|private|safe))*",
        rf"(?:do|does|will|can|are)\s+{_YOU}\s+(?:ever\s+)?(?:send(?:ing)?|upload(?:ing)?|shar(?:e|ing)|leak|sell|stor(?:e|ing)|sav(?:e|ing)|keep(?:ing)?)\s+{_MY_MAIL}\s+(?:to|in|on|with|anywhere|online|outside|somewhere)\b(?:\s+(?:the|a|an|my|cloud|internet|web|online|anyone|anybody|else|somewhere|anywhere|microsoft|openai|google|server|servers|computer|laptop))*",
        rf"where\s+(?:is|are|does|do)\s+{_MY_MAIL}\s+(?:go|stored|kept|saved|live|going|being\s+(?:stored|sent|kept))(?:\s+to)?", r"is\s+(?:this|it|closedesk)\s+(?:private|secure|confidential|safe\s+to\s+use|in\s+the\s+cloud|cloud[- ]based|local|online)",
        rf"(?:can|could|does|will)\s+(?:anyone|anybody|someone|somebody|other\s+people|microsoft|openai|google)\s+(?:else\s+)?(?:see|read|access|get)\s+{_MY_MAIL}", r"(?:do|does)\s+(?:you|this|it|closedesk)\s+(?:need|use|require|work\s+without)\s+(?:the\s+|an?\s+)?(?:internet|wi-?fi|cloud)(?:\s+connection)?")),
    ("private", _whole(r"who\s+(?:can|else\s+can|could)\s+(?:see|read|access)\s+(?:my|our|the)\s+(?:e-?mails?|mails?|inbox|data|files|messages)", r"is\s+(?:(?:this|the)\s+(?:app|program|tool|software|chat)|closedesk)\s+(?:safe|private|secure|confidential|legit|local|offline|online|in\s+the\s+cloud)(?:\s+to\s+use)?")),
    ("who", _whole(r"are\s+you\s+(?:an?\s+)?(?:real(?:\s+(?:person|human))?|human|person)", r"(?:are\s+you|is\s+this)\s+(?:an?\s+)?(?:chat\s*gpt|copilot|gemini|claude|ai|bot|robot|using\s+(?:ai|chat\s*gpt))", r"(?:who|what)\s+are\s+you", r"(?:do|does)\s+(?:you|this|closedesk)\s+use\s+(?:ai|chat\s*gpt|openai)")),
    ("files", _whole(rf"(?:can|do|does|could)\s+{_YOU}\s+(?:also\s+|actually\s+)?(?:read|open|see|look\s+(?:at|in|into|inside)|understand)\s+(?:(?:my|the|any|inside|in)\s+)*(?:attachments?|attached\s+files?|files|pdfs?|excel(?:\s+files)?|spreadsheets?|scans?|scanned\s+(?:pdfs?|files|invoices))(?:\s+too)?",)),
]


def _leaves(it: Asked) -> str:
    """What of the mail goes to another computer: nothing, unless the person set a model there or signed in at Microsoft."""
    from controller_inbox.local_llm import ModelStatus

    out = []
    if ModelStatus(it.settings.llm_mode, False, base_url=it.settings.llm_base_url).elsewhere:
        out.append("Settings point CloseDesk at a model on another computer: when that model is used, the text of your mail is sent there.")
    if it.settings.graph_configured:
        out.append("Microsoft 365 is set up here: CloseDesk signs in and reads mail there, and changes nothing.")
    return " ".join(out)


# The words such a question is made of, in any order. One word more, a name or a day, and it is about the mail.
_PLAIN_WORDS = frozenset("""
    is are does do did will would can could has have any all some of my our the a an this that it you your closedesk app program tool chat e-mail e-mails email emails mail mails inbox data information info files attachments messages
    message stuff get gets getting got go goes going be been being ever actually really just also even still sent send sends sending upload uploads uploaded uploading share shared shares sharing leave leaves leaving stored store
    stores kept saved to into in on off up out over with cloud internet web online anywhere somewhere outside else anyone anybody other people third party parties company companies microsoft google openai chatgpt server servers ai
    computer laptop machine pc or and for me us delete deletes deleting remove move moves forward archive reply answer change changes edit touch them they outlook automatically by itself yourself own from here if when used train trained
    please hey hi so ok wait um not don't dont doesn't doesnt never no yes know want make sure tell
""".split())
_OURS_OUT = when_used(r"\b(?:my|our)\s+(?:\w+\s+)?(?:data|e-?mails?|mails?|inbox|information|info|files|attachments|messages|stuff)\b[^.!]*\b(?:cloud|internet|web|online|openai|chatgpt|google|microsoft|servers?|anyone|anybody|other\s+people|outside|third\s+part(?:y|ies)|(?:off|leaves?|leaving)\s+(?:(?:my|this|the)\s+)?(?:computer|laptop|pc|machine))\b", _I)
_YOU_ACT = when_used(rf"^\W*(?:(?:hey|hi|so|ok|wait|um|please)\W+)*(?:can|could|do|does|will|would)\s+{_YOU}\b", _I)
_ACTS = when_used(r"\b(?:send|delete|remove|move|forward|archive|reply|answer|change|edit|touch)\b", _I)


def _in_other_words(question: str) -> str:
    """ "Does any of my email get sent to the cloud", "can you send emails for me or delete them"."""
    words = [word.lower() for word in re.findall(r"[\w'’-]+", question)]
    if len(words) > 20 or any(word.replace("’", "'") not in _PLAIN_WORDS for word in words):
        return ""
    if _OURS_OUT.search(question) and re.search(r"\b(?:is|are|does|do|did|will|would|can|could|has|have)\b", question, _I) and not re.search(r"\bfrom\b", question, _I):
        return "private"
    if _YOU_ACT.match(question) and _ACTS.search(question) and re.search(r"\b(?:e-?mails|mails?|messages|outlook|inbox)\b", question, _I):
        acts = {word.lower() for word in _ACTS.findall(question)}
        return "acts" if len(acts) > 1 else "send" if acts <= {"send", "reply", "answer"} else "acts"
    return ""


def about_closedesk(it: Asked) -> Told | None:
    """What the chat and CloseDesk do and don't do, as docs/SECURITY.md and the README have it."""
    kind = next((kind for kind, pattern in _ABOUT_IT if pattern.match(it.question)), "") or _in_other_words(it.question)
    if not kind or kind == "private" and it.opened is not None and re.search(r"\b(?:this|it|the)\s+(?:e-?mail|message|safe|file)", it.question, _I):
        return None
    if kind == "does":
        return Told(
            "I answer from the mail CloseDesk has read on this computer:\n"
            "- **Find:** emails and files, by a name, a day, an amount or an invoice number.\n"
            "- **List:** bills to pay, tasks, what is due, who is waiting for you, and what is held as possible payment fraud.\n"
            "- **Look up:** an amount, a date or a row in an email or its file.\n"
            "- **Draft:** a short reply for you to copy and send.\n"
            "I can't send mail, pay, approve or change anything in Outlook. Try *what's due this week*, *bills over $5,000* or *draft a reply to Maya*.")
    if kind == "acts":
        return Told("**No.** CloseDesk only reads Outlook: it never sends, deletes, moves or changes mail there. I can write a draft (*draft a reply to Maya*); you copy it and send it from Outlook.")
    if kind == "send":
        if (it.before or it.opened is not None) and re.search(r"\b(?:them|an?|the|this|these|those)\b", it.question, _I):
            return None  # a draft for the emails at hand
        return Told("**No.** CloseDesk never sends mail. I can write a draft (*draft a reply to Maya*); you copy it and send it from Outlook.")
    if kind == "change":
        return Told("**No.** CloseDesk only reads Outlook: it never changes, moves, deletes or sends anything there. What you mark done or file here changes only CloseDesk's own list.")
    if kind == "who":
        return Told("I'm the chat in CloseDesk, a program on this computer. No local model is running now, so I look things up in your mail with plain rules; with one running, it writes fuller answers.")
    if kind == "files":
        return Told("**Yes:** PDF, Excel, CSV and Word files that come with an email are read when the mail is read in. A scan or a photo is read only if text reading for scans is installed. I don't read the files of mail held as possible payment fraud, and they don't open here. Try *what's in the attachment* with an email open.")
    leaves = _leaves(it)
    online = "" if "a model on another computer" in leaves else ", and no online AI service is used"
    lead = "**Some of it can leave this computer.**" if leaves else "**No, your mail stays on this computer.**"
    if re.match(r"\W*(?:\w+\W+){0,2}where\b", it.question, _I):
        lead = "**On this computer**, in CloseDesk's own data folder."
    elif re.search(r"\b(?:safe|secure|private|confidential|stay\w*|local\w*|without)\b", it.question, _I) and not leaves:
        lead = "**Your mail stays on this computer.**"
    return Told(
        f"{lead} {leaves + ' ' if leaves else ''}It is read and kept here{online}.\n"
        "What does use the internet: the check for a newer version (nothing about your mail is in it), and what you ask to download.\n"
        "CloseDesk has no password of its own: whoever can use your account on this computer can open it.")


# Paying -----------------------------------------------------------------------------------------------------------------

_MAY_I_PAY = when_used(
    _START + r"(?:(?:can|should|may|could|shall|do|must)\s+(?:i|we)\s+(?:(?:just|now|safely|already|go\s+ahead\s+and|still|need\s+to|have\s+to)\s+)*|(?:is|are|would)\s+(?:it|this|we|i)\s+(?:be\s+)?(?:ok|okay|safe|fine|alright|good|clear(?:ed)?|allowed)\s+(?:(?:for\s+(?:me|us)\s+)?to\s+)|(?:ok|okay|safe|good)\s+to\s+)"
    r"(?:pay|wire|release|send\s+(?:the\s+)?(?:money|payment|wire|funds)(?:\s+(?:to|for))?)\b\s*(?P<what>[^?.!]*)", _I)
_NOT_A_BILL = when_used(r"\b(?:first|next|early|late|later|today|tomorrow|this\s+week|by\s+(?:card|check|cheque|ach)|when|until|before|after|which|all|any|every\w*|half|part|discount)\b", _I)


def may_i_pay(it: Asked) -> Told | None:
    """Whether to pay what is named: no for held mail, not before a call for a payment caution, once for a copy, and for
    any other bill what Bills to pay says of it."""
    if not (found := _MAY_I_PAY.match(it.question)) or _NOT_A_BILL.search(found["what"]):
        return None
    what = re.sub(r"\b(?:payments?|money|funds|wire|wires|transfer|ach|request|invoice|bill|for\s+them|now|yet|please|email|one)\b", " ", found["what"], flags=_I)
    words = _words(what)
    if words:
        from controller_inbox.assistant import _is_about

        held = [email for email in it.store.list_emails(held=True, limit=50, brief=True) if _is_about(email, words)]
        if held:
            others = [email for email in it.store.search_ranked([held[0].sender_email], limit=20) if email.sender_email == held[0].sender_email and not attachments_locked(email)]
            return None if others else _held_told(it, held[0], "**No. Don't pay it before you have called.**")
        emails = _look_for(it, re.sub(r"\b(?:for\s+them|now|yet)\b", " ", found["what"], flags=_I)) or _look_for(it, what)
    else:
        emails = _which(it, "it")
    if len(emails) != 1:
        return None
    email = emails[0]
    if attachments_locked(email):
        return _held_told(it, email, "**No. Don't pay it before you have called.**")
    amount = f", {fmt_money(email.extracted.payable or email.extracted.amounts[0])}" if len(email.extracted.amounts) == 1 and fmt_money(email.extracted.amounts[0]) not in email.titled else ""
    if doubted(email):
        return Told(f"**Not before you have called.** It has a payment caution: call the sender on a number you already have, not one from the email.\n{_about(email)}, sent from {email.sender_email}{amount}.", [email])
    if (copy := _copy_of(it, email)) is not None:
        return copy
    rows = [bill for bill in _rows(it) if bill["id"] == email.id]
    if len(rows) != 1 or rows[0]["hold"] or not bills.is_owed(rows[0]) or rows[0]["ok"]:
        return None
    return Told(f"I can't approve it. {_bill_said(rows[0], 1, it.day)}, as in Bills to pay. It isn't held, and nobody's OK for it was found in the mail.{notes_on(it, email)}", [email])


def _copy_of(it: Asked, email: EmailRecord) -> Told | None:
    if "duplicate_invoice" not in email.flags or not email.extracted.primary_invoice:
        return None
    others = [one for one in it.store.get_emails(it.store.find_duplicate_invoices(email.extracted.primary_invoice, email.id)).values() if not attachments_locked(one)]
    if len(others) != 1:
        return None
    amount = f" for {fmt_money(email.extracted.payable)}" if email.extracted.payable else ""
    return Told(
        f"**Pay it only once.** {email.extracted.primary_invoice}{amount} came in more than one email: this one may be a copy.\n"
        f"- This one: {_about(email)}\n- The other: {_about(others[0], 2)}\nIt isn't held as possible fraud. That is no proof: call the sender on a number you already have if it asks for new bank details.", [email, others[0]])


# Does it ask for anything ------------------------------------------------------------------------------------------------

_ANYTHING_TO_DO = when_used(
    r"\b(?:do|does|should|must|will)\s+(?:i|we)\s+(?:(?:really|actually|even|still)\s+)*(?:need|have|got)\s+to\s+(?:do|answer|reply|respond|act|worry)\b|\b(?:is|are)\s+there\s+(?:anything|something)\s+(?:for\s+(?:me|us)\s+)?(?:to\s+do|i\s+(?:need|have)\s+to\s+do)\b|"
    r"\b(?:any|is)\s+action\s+(?:needed|required)\b|\bdoes\s+(?:this|it|that)(?:\s+one)?\s+need\s+(?:anything|something|an?\s+(?:answer|reply)|me)\b|\banything\s+(?:i|we)\s+(?:need|have)\s+to\s+do\b|\b(?:do|does)\s+[\w'’]+(?:\s+\w+)?\s+(?:need|want)\s+anything\s+(?:from|of)\s+(?:me|us)\b", _I)


def _fits_one(it: Asked) -> EmailRecord | None:
    """The one email a question is about: the open one, the one it names, or the last answer's."""
    emails = _which(it, "it") if it.opened is not None or not _words(it.question) else _which(it, re.sub(r"\baction\s+(?:needed|required)\b", " ", it.question, flags=_I))
    return emails[0] if len(emails) == 1 and not attachments_locked(emails[0]) else None


# A day, an end or an instruction: something may be asked, though no task was found.
_MAY_ASK = when_used(
    r"\b(?:closes?|closing|ends?|ending|expires?|deadline|due|until|by)\b[^.!?\n]*(?:\d|\b(?:mon|tues|wednes|thurs|fri|satur|sun)day\b|\btoday\b|\btomorrow\b|\bnoon\b|\bmonth\b|\bweek\b)|"
    r"\b(?:january|february|march|april|may|june|july|august|september|october|november|december|jan|feb|mar|apr|jun|jul|aug|sept?|oct|nov|dec)\.?\s+\d{1,2}\b|\b\d{1,2}/\d{1,2}\b|"
    r"\b(?:please|kindly|must|required?|remember\s+to|make\s+sure|be\s+sure|need\s+to|have\s+to|let\s+(?:us|me)\s+know|you\s+(?:should|can|may))\b|"
    r"(?:^|[,;:-]\s+)(?:pick|choose|select|complete|sign|submit|fill|return|review|check|confirm|update|register|enroll?|reply|respond|send|call|log\s+in|visit|bring|read|see|click|book|join|move|save|restart)\b", _I)
_ASKS_NOTHING = when_used(r"\bno\s+(?:action|response|reply|answer)\s+(?:is\s+)?(?:needed|required|necessary)\b|\bnothing\s+(?:is\s+)?(?:needed|required|to\s+do)\b", _I)


def anything_to_do(it: Asked) -> Told | None:
    if not _ANYTHING_TO_DO.search(it.question) or it.opened is None and not it.before and not _words(it.question):
        return None
    if it.opened is None and not re.search(r"\b(?:it|this|that|with|about|for|on|from|of)\b", it.question, _I):
        return None
    if (email := _fits_one(it)) is None or it.store.is_done(email.id):
        return None
    tasks = _open_tasks(email)
    summary = email.summary.rstrip(".")
    notes = notes_on(it, email)
    if not tasks:
        if email.category not in {DocumentType.NEWSLETTER, DocumentType.INTERNAL_FYI} or notes:
            return None
        asks = next((sentence for sentence in _sentences(email) if _MAY_ASK.search(sentence)), "")
        if asks and not _ASKS_NOTHING.search(email.body_text or ""):
            return Told(f"CloseDesk found no task in it, but it says: {_quote(asks)} Read it to be sure. {_about(email)}.", [email])
        if email.attachments:
            return Told(f"CloseDesk found no task in it. It has a file, so open it to be sure. {_about(email)}: {summary}.", [email])
        return Told(f"**No**, nothing in it asks you for anything. {_about(email)}: {summary}.", [email])
    first, *rest = _in_short(it, email, tasks)
    return Told("\n".join([f"**Yes.** {first}", *rest]) + (notes or ""), [email])


def _in_short(it: Asked, email: EmailRecord, tasks: list[Any]) -> list[str]:
    """What an email is, its amount and its day, and what is still to do about it, a line each."""
    summary = email.summary.rstrip(".")
    day = f", due {clock.day_words(_due(email), it.day)}" if _due(email) else ""
    amount = _only_amount(email)
    figure = f", {amount}" if amount and amount not in f"{summary}{email.titled}" else ""
    lead = f"{_name(email)} needs: "
    return [f"{_about(email)}{figure}{day}.", f"What it is: {summary}.", "Still to do:", *(f"- {task.title.removeprefix(lead).rstrip('.')}" for task in tasks[:8])]


_WHAT_IS_IT = _whole(r"sum\s+(?:this|it)\s+up", r"(?:(?:can|could)\s+you\s+|please\s+)?(?:summari[sz]e|sum\s+up|recap|explain)\s+(?:this|it|the\s+e-?mail)(?:\s+(?:e-?mail|message|one))?(?:\s+(?:for\s+me|up))?",
                     r"what(?:['’]?s|\s+is)\s+(?:this|it|the\s+e-?mail)(?:\s+(?:e-?mail|message|one))?(?:\s+(?:all\s+)?about)?", r"(?:give\s+me\s+)?the\s+(?:gist|short\s+version)(?:\s+of\s+(?:this|it))?")


def what_it_is(it: Asked) -> Told | None:
    """The open email in short, with its amount, its day and what is still to do. One with files keeps the longer answer."""
    email = it.opened
    if email is None or not _WHAT_IS_IT.match(it.question) or email.attachments or attachments_locked(email) or not (tasks := _open_tasks(email)):
        return None
    return Told("\n".join(_in_short(it, email, tasks)) + (notes_on(it, email) or ""), [email])


# What an invoice prints ----------------------------------------------------------------------------------------------------

_FIELDS = [
    ("payment terms", when_used(r"\b(?:payment\s+|pay\s+|credit\s+)?terms\b|\bnet\s+(?:what|how\s+many)\b|\bhow\s+many\s+days\s+(?:do|have)\s+(?:we|i)\s+(?:have\s+|got\s+)?to\s+pay\b", _I),
     when_used(r"^[ \t]*(?:payment[ \t]+)?terms?(?:[ \t]+of[ \t]+(?:payment|sale))?[ \t]*[:|\u2013-]?[ \t]*(?P<value>(?:net|due|\d|cod|cash|prepaid|upon|on[ \t]|eom|immediate)[^\n|\u00b7]{0,60})|\b(?P<bare>net[ \t]+\d{1,3})\b(?![ \t]*(?:%|pay|weight))", re.I | re.M)),
    ("invoice date", when_used(r"\b(?:invoice\s+date|date\s+(?:of|on)\s+the\s+(?:invoice|bill)|(?:invoice|bill)\s+dated)\b|\bwhat(?:['’]?s|\s+is)\s+the\s+(?:invoice|bill)\s+dated\b", _I), when_used(r"^[ \t]*(?:invoice[ \t]+date|date[ \t]+of[ \t]+invoice|bill[ \t]+date)[ \t]*[:|]?[ \t]*(?P<value>[^\n|]{4,30})", re.I | re.M)),
    ("bill to", when_used(r"\b(?:billed|made\s+out|addressed)\s+to\b|\bwho\w*\b[^?.!]*\bbill[- ]to\b|\bbill[- ]to\s+(?:name|address|company|on)\b", _I), when_used(r"^[ \t]*bill[ \t]+to[ \t]*[:|]?[ \t]*(?P<value>[^\n|]{3,80})", re.I | re.M)),
    ("ship to", when_used(r"\bshipped\s+to\b|\bship(?:ping)?[- ]to\s+(?:name|address|company|on)\b", _I), when_used(r"^[ \t]*ship[ \t]+to[ \t]*[:|]?[ \t]*(?P<value>[^\n|]{3,80})", re.I | re.M)),
    ("customer number", when_used(r"\bcustomer\s+(?:number|no\b\.?|id|#)", _I), when_used(r"^[ \t]*customer[ \t]+(?:number|no\.?|id|#)[ \t]*[:|]?[ \t]*(?P<value>[\w-]{3,20})", re.I | re.M)),
]


def printed_field(it: Asked) -> Told | None:
    """A labelled field of one invoice, as printed: its terms, its date, whom it is billed to. Never a bank detail."""
    if re.search(r"\b(?:which|all|every|list|invoices|bills|discount)\b", it.question, _I):
        return None
    for name, asks, prints in _FIELDS:
        if not asks.search(it.question):
            continue
        rest = asks.sub(" ", it.question)
        words = _words(re.sub(r"\b(?:terms?|net|days|to)\b", " ", rest, flags=_I))
        emails = [it.opened] if it.opened is not None and not words else _look_for(it, rest if re.search(r"\b(?:invoice|bill|po)\b", rest, _I) else f"{rest} invoice") if words else _which(it, "it")
        if len(emails) != 1 or attachments_locked(emails[0]) or doubted(emails[0]):
            return None
        email = emails[0]
        said = {" ".join((found["value"] or found.groupdict().get("bare") or "").split()).strip(" .,;") for text in _texts(email) for found in prints.finditer(text)} - {""}
        if len({one.lower() for one in said}) == 1:
            value = said.pop()
            if re.search(r"\d{8,}|\b(?:routing|account|iban|swift)\b", value, _I):
                return None
            due = f" It is due {clock.day_words(email.due_day, it.day)}." if name == "payment terms" and email.due_day else ""
            return Told(f"**{value}**, as printed ({name}).{due} {_about(email)}.", [email])
        if not said and email.category == DocumentType.AP_INVOICE:
            due = f" It is due {clock.day_words(email.due_day, it.day)}." if name == "payment terms" and email.due_day else ""
            file = "" if email.attachments else " No file came with it."
            return Told(f"I find no {name} on it.{due}{file} {_about(email)}.", [email])
        return None
    return None


# The rows of a small table ----------------------------------------------------------------------------------------------------

_SPLIT = when_used(
    _START + r"(?:(?:please|can\s+you|could\s+you|just|now)\s+)*(?:(?:split|break|list|show|give)\b(?:\s+(?:it|that|this|them|me|the\s+(?:total|amount|payment|sum)|those))*(?:\s+(?:up|down|out))?(?:\s+(?:by|per|for\s+each|line\s+by)\s+(?:each\s+)?(?P<by>\w+)(?:\s+\w+)?)?|(?:by|per|for\s+each)\s+(?P<by2>\w+)|(?:the\s+)?(?:breakdown|split|lines|line\s+by\s+line|line\s+items|itemi[sz]e(?:\s+(?:it|that|this))?|details?)(?:\s+(?:by|per)\s+(?P<by3>\w+))?)" + _END, _I)
_BREAKDOWN_OF = when_used(r"\b(?:break\s?down|split|line\s+items|lines|itemi[sz]ed?|per\s+(?:person|employee|invoice|line|merchant|item)|by\s+(?:person|employee|name|invoice|line|merchant|item)|each\s+(?:person|employee|one|line|invoice))\b", _I)
_BY_WHAT = when_used(r"\b(?:by|per|each)\s+(person|employee|name|invoice|line|merchant|item|one)\b", _I)
_ADDS_UP = when_used(r"\b(?:adds?|sums?|foots?|tie|ties|totals?)\s+(?:up|out|correctly|right)\b|\badds?\s+(?:up\s+)?to\b|\b(?:total|sum|math|maths)\s+(?:is\s+)?(?:right|correct|wrong|off|ok|okay)\b|\b(?:right|correct)\s+total\b|\bis\s+the\s+(?:total|math|sum)\b[^?.!]*\b(?:right|correct|ok|wrong|off)\b", _I)
_IN_COLUMN = {
    "person": ("employee", "name", "person", "payee", "staff", "worker"), "employee": ("employee", "name", "person"), "name": ("name", "employee", "customer", "vendor"), "people": ("employee", "name", "person"),
    "invoice": ("invoice",), "merchant": ("merchant", "vendor", "store"), "vendor": ("vendor", "supplier", "payee", "merchant"), "customer": ("customer", "client"), "day": ("date",), "date": ("date",),
}
_ANY_ROW = {"line", "item", "row", "one", "items", "lines", "each", ""}
_SMALL = 15


def _number(value: str) -> Decimal | None:
    text = value.strip()
    if not re.fullmatch(r"[-(]?\s?[$€£]?\s?-?\d[\d,]*(?:\.\d+)?\)?", text):
        return None
    try:
        number = Decimal(re.sub(r"[^\d.]", "", text))
    except InvalidOperation:
        return None
    return -number if re.match(r"[-(]|[$€£]\s?-", text) else number


def _small_tables(email: EmailRecord) -> list[tuple[str, table_lookup.Table]]:
    """The whole tables of an email's files that are short enough to be said row by row."""
    if attachments_locked(email):
        return []
    return [(att.filename, table) for att in email.attachments for table in table_lookup.tables_in(att.extracted_text or "")
            if table.body and len(table.body) <= _SMALL and len(table.labels) <= 6 and not table.missing and not any(row.hidden for row in table.rows)]


def _money_columns(table: table_lookup.Table) -> list[str]:
    """The columns of figures: every row has a number there, and the heading isn't one of a code or a date."""
    keep = []
    for label in table.labels:
        values = [row.value(label) for row in table.body]
        if all(_number(value) is not None for value in values) and not re.search(r"\b(?:invoice|number|no|id|code|account|date|year|po|#|check|qty|quantity|hours|rate)\b", label, _I):
            keep.append(label)
    return keep


def _said_row(table: table_lookup.Table, row: table_lookup.Row) -> str:
    cells = [(label, row.value(label)) for label in table.labels if row.value(label)]
    money = set(_money_columns(table))
    head = [(label, value) for label, value in cells if label not in money]
    figures = [f"{label.lower() if label.isupper() or label[:1].isupper() else label} {_plain(value)}" for label, value in cells if label in money]
    if len(money) == 1:
        figures = [_plain(next(value for label, value in cells if label in money))] if figures else []
    who = ", ".join(f"{label} {value}" if re.fullmatch(r"[\d-]+", value) and not re.fullmatch(r"\d{4}-\d\d-\d\d", value) else value for label, value in head)
    return f"- **{who}**: {', '.join(figures)}" if figures else f"- {who}"


def _plain(value: str) -> str:
    number = _number(value)
    return _figure(value) if number is None else f"{number:,.2f}"


def _total_row(table: table_lookup.Table, column: str) -> Decimal | None:
    """The figure a table's own total row gives for ``column``. A total written one column over counts when the row has just one."""
    totals = [row for row in table.rows if row.total]
    if len(totals) != 1:
        return None
    if (given := _number(totals[0].value(column))) is not None:
        return given
    numbers = [number for label in table.labels if (number := _number(totals[0].value(label))) is not None]
    return numbers[0] if len(numbers) == 1 and len(_money_columns(table)) == 1 else None


def _sums(table: table_lookup.Table) -> list[str]:
    """What each column of figures adds up to, against the total the table gives."""
    lines = []
    for column in _money_columns(table):
        name = column[:1].upper() + column[1:]
        added = sum((_number(row.value(column)) or Decimal(0) for row in table.body), Decimal(0))
        given = _total_row(table, column)
        if given is None:
            lines.append(f"{name} adds up to {added:,.2f}.")
        elif given == added:
            lines.append(f"{name} adds up to {added:,.2f}, as its total says.")
        else:
            lines.append(f"{name} adds up to {added:,.2f}, but its total says {given:,.2f}: {abs(given - added):,.2f} {'more' if given > added else 'less'}.")
    return lines


def _with_tables(it: Asked, text: str) -> list[EmailRecord]:
    """The email whose rows are asked for: the one named or open, else those of the last answer that have a small table."""
    if it.opened is not None:
        return [it.opened]
    if text and (named := _look_for(it, text)):
        return named
    emails = it.store.get_emails(it.before)
    return [emails[one] for one in it.before if one in emails and _small_tables(emails[one])]


def table_rows(it: Asked) -> Told | None:
    """ "Break it down by person", "do the lines on ER-2291 add up?": the rows of the one small table, and its sums."""
    question = it.question
    adds, split = _ADDS_UP.search(question), _SPLIT.match(question)
    if not adds and not split and not _BREAKDOWN_OF.search(question):
        return None
    if re.search(r"\b(?:bills|invoices|e-?mails?|mails?|messages|tasks|meetings|deadlines?|inbox)\b", question, _I) and not split:
        return None
    of = _BREAKDOWN_OF.search(question)
    by = next((found.lower() for found in (split.groupdict().values() if split else ()) if found), "") or (each[1].lower() if (each := _BY_WHAT.search(question)) else "" if of else "")
    by = by.removesuffix("s") if by not in _IN_COLUMN else by
    named = "" if split else re.sub(r"\b(?:lines?|items?|adds?|sums?|up|total|math|correct|right|wrong|break\s?down|split|itemi[sz]ed?|person|employee|merchant|by|per|each|foot|foots|tie|ties|out|off|to)\b", " ", question, flags=_I)
    for email in _with_tables(it, named if _words(named) or _named_paper(named) else ""):
        fits = []
        for name, table in _small_tables(email):
            wanted = _IN_COLUMN.get(by)
            heads = [label for label in table.labels if wanted and any(re.search(rf"\b{word}", label, _I) for word in wanted)]
            if _money_columns(table) and (heads or by in _ANY_ROW or not wanted and any(by and by in label.lower() for label in table.labels)):
                fits.append((name, table))
        if len(fits) != 1:
            continue
        name, table = fits[0]
        sums = _sums(table)
        lines = [_said_row(table, row) for row in table.body]
        if adds:
            off = [line for line in sums if "but its total says" in line]
            unsaid = all("total says" not in line for line in sums)
            lead = "**No, not exactly.** " if off else "" if unsaid else "**Yes.** "
            return Told("\n".join([f"{lead}{' '.join(off or sums)}", *lines, f"From {name}, on {_about(email)}."]), [email])
        return Told("\n".join([f"{name}, on {_about(email)}:", *lines, *sums]), [email])
    return None


def _named_paper(text: str) -> bool:
    """Whether a kind of paper or a number is named, so the search looks for it."""
    return re.search(r"\b(?:payroll|register|expense|report|remittance|payment|calendar|sheet|file|attachment|[a-z]{1,5}-?\d{3,})\b", text, _I) is not None


_COSTS_US = when_used(r"\b(?:total|full|whole|real|all[- ]in)\s+(?:payroll\s+)?cost\b|\bcosts?\s+(?:to\s+)?(?:us|the\s+company)\b|\b(?:incl\w*|with|plus)\s+(?:the\s+)?(?:employer\s+)?tax(?:es)?\b", _I)


def payroll_cost(it: Asked) -> Told | None:
    """What a payroll costs in all: its gross pay and the employer's taxes, from the register's totals."""
    if not _COSTS_US.search(it.question):
        return None
    if re.search(r"\bpay\s?roll\b", it.question, _I):
        emails = _look_for(it, "payroll")
    else:
        kept = it.store.get_emails([it.opened.id] if it.opened is not None else it.before)
        emails = [email for email in kept.values() if email.category == DocumentType.PAYROLL]
    if len(emails) != 1 or emails[0].category != DocumentType.PAYROLL:
        return None
    for _name_, table in _small_tables(emails[0]):
        gross = [label for label in _money_columns(table) if re.search(r"\bgross\b", label, _I)]
        taxes = [label for label in _money_columns(table) if re.search(r"\bemployer\b.*\btax", label, _I)]
        if len(gross) != 1 or len(taxes) != 1:
            continue
        sums = [_total_row(table, column) or sum((_number(row.value(column)) or Decimal(0) for row in table.body), Decimal(0)) for column in (gross[0], taxes[0])]
        return Told(f"**{fmt_money(float(sum(sums)))}**: gross pay {fmt_money(float(sums[0]))} and employer taxes {fmt_money(float(sums[1]))}. Benefits and fees aren't in the register. {_about(emails[0])}.", emails)
    return None


# What follows on the bills just listed --------------------------------------------------------------------------------------------

_ONLY_UNPAID = _whole(r"(?:(?:just|only|show(?:\s+me)?|which(?:\s+(?:of\s+(?:them|those|these)|ones?))?(?:\s+are)?|what\s+about)\s+)+(?:(?:the|those|ones?|that|are|still|bills|invoices)\s+)*(?:unpaid|open|outstanding|not\s+paid|still\s+(?:open|unpaid|to\s+pay)|to\s+pay)(?:\s+(?:ones?|bills|invoices))?",
                      r"(?:the\s+)?(?:unpaid|open|outstanding)\s+ones?(?:\s+only)?")
_ADD_IT = when_used(_START + r"(?:(?:what\s+)?if\s+(?:i|we|you)\s+(?:also\s+)?|please\s+|can\s+you\s+|now\s+|(?:what|how\s+much)\s+(?:is\s+it\s+|about\s+)?)*(?:add(?:ed|ing)?(?:\s+in)?|plus|include|including|with|count(?:ing)?)\s+(?:in\s+)?(?:the\s+)?(?P<who>[\w&'’ -]{2,50}?)(?:\s+(?:one|bill|invoice|wire|payment|too|as\s+well|in|on\s+top|to\s+(?:it|that)))*\W*$", _I)


def _last_bills(it: Asked) -> list[dict[str, Any]]:
    """The bills of the last answer, when every email it cites brings one."""
    rows = [bill for bill in _rows(it) if bill["id"] in set(it.before) and bills.is_owed(bill)]
    return rows if rows and {bill["id"] for bill in rows} == set(it.before) else []


def of_the_last(it: Asked) -> Told | None:
    if it.opened is not None or not it.before:
        return None
    if _ONLY_UNPAID.match(it.question):
        if not (rows := _last_bills(it)):
            return None
        emails, numbers = _cited(it, rows)
        lead = "It is still open in Bills to pay: it isn't marked done." if len(rows) == 1 else f"{'Both' if len(rows) == 2 else f'All {len(rows)}'} are still open in Bills to pay: none is marked done."
        return Told("\n".join([f"{lead} CloseDesk knows only the mail, not your bank.", *(f"- {_bill_said(bill, numbers[bill['id']], it.day)}" for bill in rows), f"They add up to {' and '.join(bills.totals(rows))}." if len(rows) > 1 else ""]).strip(), emails)
    if not (found := _ADD_IT.match(it.question)) or not (rows := _last_bills(it)) or not _words(found["who"]):
        return None
    more = [email for email in _look_for(it, found["who"]) if email.id not in set(it.before)]
    if len(more) != 1:
        return None
    if attachments_locked(more[0]):
        return _held_told(it, more[0], "**I won't add that one.**")
    amount = more[0].extracted.payable or (more[0].extracted.amounts[0] if len(more[0].extracted.amounts) == 1 else None)
    totals = bills.totals(rows)
    if not amount or len(totals) != 1 or any(bill["amount"] is None for bill in rows) or not totals[0].startswith("$") or not fmt_money(amount).startswith("$"):
        return None
    before = sum(bill["amount"] for bill in rows)
    if fmt_money(before) != totals[0]:
        return None
    emails, _numbers = _cited(it, rows)
    n = len(emails) + 1
    note = " It has a payment caution: call the sender on a number you already have before paying." if doubted(more[0]) else ""
    cited = " ".join(f"[{k}]" for k in range(1, n))
    return Told(f"**{fmt_money(before + amount)}**: {totals[0]} for the {'bill' if len(rows) == 1 else f'{len(rows)} bills'} before {cited}, plus {fmt_money(amount)} for {_about(more[0], n)}.{note}", [*emails, more[0]])


_ADD_THEM = _whole(r"(?:(?:please|now|then|can\s+you|could\s+you)\s+)*(?:add|sum|total|tally|tot)\s+(?:(?:them|those|these|that|it|the\s+(?:bills|invoices|amounts|numbers))\s*)?(?:all\s*)?(?:up|together)?(?:\s+(?:all|together|for\s+(?:me|us)))*",
                  r"what(?:\s+(?:do|does|would)\s+(?:they|those|these|it|that)(?:\s+all)?)\s+(?:add\s+up|come|total|sum|amount)(?:\s+(?:up|out))?(?:\s+to)?(?:\s+(?:all\s+)?together)?", r"how\s+much\s+(?:is|are)\s+(?:that|they|those|these|it)\s+(?:all\s+)?(?:together|in\s+(?:all|total)|altogether)")


def add_them_up(it: Asked) -> Told | None:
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


# Somebody by what they do ----------------------------------------------------------------------------------------------------------

_ROLES = {"auditor": ("auditor", "audit"), "auditors": ("auditor", "audit"), "accountant": ("accountant",), "bookkeeper": ("bookkeeper",), "controller": ("controller",), "recruiter": ("recruiter", "recruiting"), "lawyer": ("lawyer", "attorney"),
          "attorney": ("attorney", "lawyer"), "landlord": ("landlord",), "banker": ("banker",), "manager": ("manager",), "assistant": ("assistant",), "treasurer": ("treasurer", "treasury"), "analyst": ("analyst",), "buyer": ("buyer", "purchasing")}
_WHO_IS = _whole(rf"(?:who(?:['’]?s|\s+(?:is|was|are|were))|what(?:['’]?s|\s+is)\s+the\s+name\s+of)\s+(?:the|our|that|this)\s+(?P<role>{'|'.join(_ROLES)})(?:(?:\s+(?:that|who|which))?\s+(?:(?:just|has|have)\s+)*(?:e-?mailed|wrote|written|contacted|messaged|asked|sent|reached\s+out|is\s+(?:e-?mailing|asking|writing))\b[\w\s]{{0,30}})?",)


def by_role(it: Asked) -> Told | None:
    """ "Who's the auditor that emailed us": whoever signs as one, by the sender's own name."""
    if not (found := _WHO_IS.match(it.question)):
        return None
    signs = re.compile(rf"\b(?:{'|'.join(_ROLES[found['role'].lower()])})\b", _I)
    each: dict[str, EmailRecord] = {}
    for email in it.store.list_emails(held=False, limit=500):
        if signs.search(email.sender_name or "") and not attachments_locked(email) and email.category != DocumentType.NEWSLETTER:
            each.setdefault(email.sender_email.lower(), email)
    if not each or len(each) > 4:
        return None
    emails = list(each.values())
    said = [f"**{_name(email)}** ({email.sender_email}) wrote **{email.titled}** [{n}], {clock.format_when(email.received_at or '', it.settings.tz)}." for n, email in enumerate(emails, start=1)]
    return Told(said[0] if len(said) == 1 else "\n".join(f"- {one}" for one in said), emails)


# One thing that isn't in it --------------------------------------------------------------------------------------------------------

# Companies known by a name nobody uses for anything else; another name counts when it is typed with its capital.
_COMPANIES = frozenset("fedex ups usps dhl amazon verizon comcast xfinity staples costco walmart microsoft google adobe zoom dropbox quickbooks intuit paychex gusto uber lyft grainger cintas aramark airgas uline xerox iron-mountain pge coned".split())
_BILL_OF = when_used(
    _START + r"(?:is\s+there|do\s+(?:i|we)\s+have|did\s+(?:i|we)\s+(?:get|receive)|have\s+(?:i|we)\s+(?:got|gotten|received)|has|did|where(?:['’]?s|\s+is)|any|find|show\s+me)\s+(?:(?:an?|the|our|my|any)\s+)?(?P<who>[\w&'’-]+(?:\s+[A-Z][\w&'’-]+)?)\s+(?P<paper>bills?|invoices?|receipts?|e-?mails?|statements?)\b(?:\s+(?:yet|come|came|arrived?|in|here|already|been\s+received))*" + _END, _I)


def no_such_bill(it: Asked) -> Told | None:
    """ "Did we get the FedEx bill yet": no, when no email, sender or file has the name."""
    if it.opened is not None or not (found := _BILL_OF.match(it.question)):
        return None
    who = re.sub(r"['’]s$", "", found["who"])
    words = re.findall(r"[\w&-]+", who.lower())
    if not words or len(words[0]) < 3 or not (words[0] in _COMPANIES or who[:1].isupper() and not who.isupper() and asked.named_day(who, it.day) is None and not re.fullmatch(r"(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\w*|(?:Electric|Gas|Water|Phone|Internet|Rent|Utility|Hotel|Legal|New|Last)\b.*", who)):
        return None
    if any(_said_somewhere(it, word) for word in words):
        return None
    if (near := _did_you_mean(it, words, who)) is not None:
        return near
    paper = found["paper"].lower().removesuffix("s")
    return Told(f"**No {who} {paper} is in the mail**: no email, sender or file here has “{who}”. CloseDesk sees only the mail, not your folders or your accounting system.")


_PHONE_OF = _whole(r"(?:(?:do\s+(?:i|we)\s+have|what(?:['’]?s|\s+is)|find|get\s+me|give\s+me|show\s+me|is\s+there)\s+)?(?:(?:an?|the)\s+)?(?:(?P<who>[\w&'’ -]{2,40}?)(?:['’]?s)?\s+(?:phone|telephone|cell|contact)(?:\s+(?:number|no|#))|(?:phone|telephone|cell|contact)\s+(?:number|no|#)\s+(?:for|of)\s+(?:the\s+)?(?P<who2>[\w&'’ -]{2,40}))")
_MAYBE_PHONE = when_used(r"(?:\+?\d[\s().-]{0,2}){10,}|\b\d{3}[\s.-]\d{4}\b|\b(?:phone|tel|telephone|cell|mobile|call\s+(?:me|us)|ext)\b[^\n]{0,20}\d", _I)


def _all_read(email: EmailRecord) -> bool:
    return "not_read" not in " ".join(email.flags) and all((att.extracted_text or "").strip() for att in email.attachments)


def no_phone(it: Asked) -> Told | None:
    """Somebody's phone number, when no email that has their name has any number like one."""
    if not (found := _PHONE_OF.match(it.question)):
        return None
    who = (found["who"] or found["who2"] or "").strip()
    words = [re.sub(r"['’]s$", "", word) for word in _words(who)]
    if not words or re.search(r"\b(?:his|her|their|its|my|our|your)\b", who, _I):
        return None
    emails = []
    for spelled in ([word] for word in words):
        for one in ({spelled[0], spelled[0].removesuffix("s")} if not any(it.store.search_ranked(spelled, limit=1)) else {spelled[0]}):
            emails += it.store.search_ranked([one], limit=60)
    emails = list({email.id: email for email in emails}.values())
    wrote = [email for email in emails if any(word.removesuffix("s") in f"{email.sender_name} {email.sender_email}".lower() for word in words) and not attachments_locked(email)]
    if not wrote or len(emails) >= 60 or any(attachments_locked(email) or not _all_read(email) or any(_MAYBE_PHONE.search(re.sub(r"\$[\d,.]+", " ", text)) for text in _texts(email)) for email in emails):
        return None
    return Told(f"**No phone number for {_name(wrote[0])} is in the mail**: none of the emails or files that have the name gives one. Look in your vendor list. The address that wrote is {wrote[0].sender_email}: {_about(wrote[0])}.", wrote[:1])


_SALARY = when_used(r"\b(?:salary|wages?|compensation|base\s+pay)\b", _I)
_SAYS_PAY = when_used(r"\b(?:salar(?:y|ies)|wages?|compensation|pay(?!\w)|per\s+(?:year|hour|annum)|annual(?:ly)?|hourly|rate)\b|[$€£]\s?\d|\b\d{2,3}(?:,\d{3}|k)\b", _I)


def no_salary(it: Asked) -> Told | None:
    """The salary in an offer letter that didn't come, or that has none."""
    if not _SALARY.search(it.question) or not re.search(r"\boffer\b", it.question, _I) or not re.search(r"\b(?:what|how\s+much|whats)\b", it.question, _I):
        return None
    emails = _look_for(it, _SALARY.sub(" ", it.question)) or _look_for(it, "offer letter")
    if len(emails) != 1 or attachments_locked(emails[0]) or not _all_read(emails[0]) or any(_SAYS_PAY.search(text) for text in _texts(emails[0])):
        return None
    came = "and its files don't either" if emails[0].attachments else "and no file came with it"
    return Told(f"**It isn't there.** The email doesn't give a salary, {came}: {_about(emails[0])}.", emails)


# Kinds of papers that didn't come ------------------------------------------------------------------------------------------------

_KINDS_ASKED: list[tuple[str, re.Pattern[str], tuple[DocumentType, ...], re.Pattern[str], DocumentType | None]] = [
    ("vendor statement", when_used(r"\b(?:vendor|supplier)(?:['’]s)?\s+statements?\b|\bstatements?\s+(?:of\s+account|from\s+(?:a\s+|our\s+|any\s+)?(?:vendors?|suppliers?))\b", _I), (DocumentType.VENDOR_STATEMENT,), when_used(r"\b(?:vendor|supplier)\s+statement|\bstatement\s+of\s+account", _I), DocumentType.BANK_STATEMENT),
    ("AP aging", when_used(r"\b(?:a/?p|accounts\s+payable|payables?)\s+ag(?:e)?ing\b", _I), (), when_used(r"\b(?:a/?p|accounts\s+payable|payables?)[ _-]+ag(?:e)?ing\b", _I), None),
    ("AR aging", when_used(r"\b(?:a/?r|accounts\s+receivable|receivables?)\s+ag(?:e)?ing\b", _I), (), when_used(r"\b(?:a/?r|accounts\s+receivable|receivables?)[ _-]+ag(?:e)?ing\b", _I), None),
    ("credit memo", when_used(r"\bcredit\s+(?:memos?|notes?)\b", _I), (DocumentType.CREDIT_MEMO,), when_used(r"\bcredit\s+(?:memo|note)", _I), None),
    ("packing slip", when_used(r"\b(?:packing|delivery)\s+(?:slips?|lists?|tickets?)\b", _I), (DocumentType.PACKING_SLIP,), when_used(r"\b(?:packing|delivery)\s+(?:slip|list|ticket)", _I), None),
    ("W-9", when_used(r"\bw-?\s?9s?\b", _I), (), when_used(r"\bw-?\s?9\b", _I), None),
    ("bank statement", when_used(r"\bbank\s+statements?\b", _I), (DocumentType.BANK_STATEMENT,), when_used(r"\bbank\s+statement", _I), None),
    ("purchase order", when_used(r"\bpurchase\s+orders?\b", _I), (DocumentType.PURCHASE_ORDER,), when_used(r"\bpurchase\s+order", _I), None),
    ("inventory count", when_used(r"\binventory\s+(?:counts?|rollforwards?|lists?)\b", _I), (), when_used(r"\binventory\s+(?:count|rollforward|list)", _I), None),
    ("trial balance", when_used(r"\btrial\s+balances?\b", _I), (), when_used(r"\btrial\s+balance|\btb\b", _I), None),
    ("financial statement", when_used(r"\b(?:financial\s+statements?|balance\s+sheets?|income\s+statements?|p\s?&\s?l)\b", _I), (), when_used(r"\bfinancial\s+statement|\bbalance\s+sheet|\bincome\s+statement|\bp\s?&\s?l\b|\bprofit\s+(?:and|&)\s+loss", _I), None),
]
_IS_IT_THERE = when_used(
    _START + r"(?:any\b|(?:is|are|was|were)\s+there\b|do\s+(?:i|we)\s+(?:already\s+)?have\b|have\s+(?:i|we)\s+(?:got|gotten|received)\b|did\s+(?:i|we)\s+(?:get|receive|already\s+get)\b|did\s+(?:an?|the|any|our)\b|has\s+(?:the|an?|any|our)\b|have\s+(?:the|any|our)\b|where(?:['’]?s|\s+is|\s+are)\b|(?:find|show|pull\s+up|open|get)\s+(?:me\s+)?(?:an?|the|our|my|any)\b)", _I)


def not_one_here(it: Asked) -> Told | None:
    """ "Any vendor statements come in?" when none did: said, with the nearest thing there is. Only when neither a
    subject, a file's name, a file's text nor the way an email is filed says otherwise."""
    if it.opened is not None and re.search(r"\b(?:this|it|here)\b", it.question, _I) or not _IS_IT_THERE.match(it.question):
        return None
    for name, asks, filed, says, near in _KINDS_ASKED:
        if not asks.search(it.question):
            continue
        if asked.came(it.question, it.day) is not None and re.search(r"\b(?:yesterday|today|week|month)\b", it.question, _I):
            return None  # of those days alone
        if any(it.store.count_emails(category=kind.value) for kind in filed):
            return None
        words = [word for word in re.findall(r"[a-z]{4,}", asks.search(it.question)[0].lower())][-1:] or ([name.split()[-1].lower()] if name == "W-9" else [])
        told_of = []
        for email in it.store.search_ranked([word.removesuffix("s") for word in words], limit=50):
            if attachments_locked(email):
                if says.search(email.subject):
                    return None
                continue
            if says.search(email.subject.replace("_", " ")) or any(says.search(f"{att.filename.replace('_', ' ')}\n{att.extracted_text or ''}") for att in email.attachments):
                return None
            if says.search(email.body_text or ""):
                told_of.append(email)
        if name == "W-9" and not told_of:
            return None  # no email has the word: said as that
        lead = f"**No {name} is in the mail**: no file or subject is called one."
        found: list[EmailRecord] = []
        lines = []
        for email in told_of[:3]:
            said = next((sentence for sentence in _sentences(email) if says.search(sentence)), "")
            found.append(email)
            lines.append(f"{_about(email, len(found))} only speaks of it{f': {_quote(said)}' if said else '.'}")
        if near is not None and not lines:
            others = it.store.list_emails(category=near.value, held=False, limit=3)
            for email in others:
                found.append(email)
            if others:
                lines.append(f"The nearest {'is a bank statement' if len(others) == 1 else 'are bank statements'}: {'; '.join(_about(email, n) for n, email in enumerate(others, start=1))}.")
        return Told("\n".join([f"{lead} CloseDesk sees only the mail, not your folders.", *lines]), found)
    return None


# Customers' payments ----------------------------------------------------------------------------------------------------------------

_CUSTOMERS_PAID = _whole(
    r"(?:did|have|has|do)\s+(?:(?:i|we)\s+(?:get|got|gotten|receive|received|have)\s+(?:any\s+|some\s+)?(?:(?:customer|client)\s+)?(?:payments?|remittances?|money|cash)(?:\s+(?:in|from\s+(?:any\s+|our\s+|the\s+|a\s+)?(?:customers?|clients?)))?|(?:any\s+|our\s+|the\s+)?(?:customers?|clients?|anyone|anybody)\s+(?:pay|paid)(?:\s+(?:us|me|yet|anything))*)(?:\s+(?:yet|recently))?",
    r"(?:any|what|which)\s+(?:(?:customer|client|incoming)\s+)?(?:payments?|remittances?)(?:\s+(?:from\s+(?:customers?|clients?)|(?:have\s+|did\s+)?(?:come|came)(?:\s+in)?|received|in))+", r"(?:which|what)\s+(?:customers?|clients?)\s+(?:have\s+)?paid(?:\s+(?:us|yet))*", r"who(?:\s+has)?\s+paid\s+us", r"(?:any\s+)?(?:customer|client)\s+payments?")


def customers_paid(it: Asked) -> Told | None:
    if it.opened is not None or not _CUSTOMERS_PAID.match(it.question):
        return None
    found = it.store.list_emails(category=DocumentType.REMITTANCE_ADVICE.value, held=False, limit=9)
    if len(found) > 8:
        return None
    say_so = _say_they_paid(it, {email.id for email in found})
    if not found and not say_so:
        return None
    lines = []
    for n, email in enumerate(found, start=1):
        figure = fmt_money(email.extracted.amounts[0]) if len(email.extracted.amounts) == 1 else ""
        if not email.extracted.amounts and len(tables := _small_tables(email)) == 1 and len(columns := _money_columns(tables[0][1])) == 1:
            added = f"{sum((_number(row.value(columns[0])) or Decimal(0) for row in tables[0][1].body), Decimal(0)):,.2f}"
            figure = f"{added}** (the rows of {tables[0][0]} added up)"
        amount = f"**{figure}{'' if '**' in figure else '**'}, " if figure else ""
        lines.append(f"- {amount}{_about(email, n)}, came {clock.format_when(email.received_at or '', it.settings.tz)}")
    head = "No payment notice came" if not found else "1 payment notice came" if len(found) == 1 else f"{len(found)} payment notices came"
    said = [f"{head}. The mail says a payment was sent, not that it is in your bank:" if found else f"{head}."]
    said += lines
    if say_so:
        said += ["Also written in the mail, not as a notice. Read it to see what it is for:" if found else "But this is written in the mail. Read it to see what it is for:"]
        said += [f"- {_about(email, n)}: {_quote(sentence)}" for n, (email, sentence) in enumerate(say_so, start=len(found) + 1)]
    return Told("\n".join([*said, "The list may not be complete: a payment can be told in other words, or not at all."]), [*found, *(email for email, _sentence in say_so)])


# "We paid invoice 3290 by ACH", from somebody outside. Not "once we have paid", "we paid you too much?" or "has it been paid".
_WE_PAID = when_used(r"\b(?:we|i)(?:\s+have|\s+just|['’]ve)*\s+(?:already\s+|now\s+)?(?:paid|sent\s+(?:the\s+|a\s+|our\s+|your\s+)?payment|wired|made\s+(?:the\s+|a\s+)?payment)\b|\b(?:our\s+|your\s+|the\s+)?payment\s+(?:(?:was|has\s+been|is)\s+)?(?:sent|made|on\s+its\s+way)\b", _I)
_NOT_PAID = when_used(r"\?|\b(?:if|once|when|after|until|unless|before|not|never|haven['’]?t|hasn['’]?t|wasn['’]?t)\b[^.!]*\b(?:paid|payment)\b", _I)


def _say_they_paid(it: Asked, among: set[str]) -> list[tuple[EmailRecord, str]]:
    """The emails from outside that say in their own words that they paid, each with that sentence."""
    from controller_inbox import company

    own = company.ours(it.store, it.settings)
    out = []
    for email in it.store.search_ranked(["paid", "payment", "wired"], limit=80):
        if email.id in among or attachments_locked(email) or doubted(email) or company.colleague(email, own) or company.likely(email, own):
            continue
        if (sentence := next((sentence for sentence in _sentences(email) if _WE_PAID.search(sentence) and not _NOT_PAID.search(sentence)), "")):
            out.append((email, sentence))
    return out[:6]


def the_payment_run(it: Asked) -> Told | None:
    """ "How much is the Friday payment run": the rows of the list that was sent, not the bills due by then."""
    if it.opened is not None or not re.search(r"\b(?:how\s+much|what|total|who|which|list|show)\b", it.question, _I) or [word for word in _words(it.question) if word not in _OF_A_RUN]:
        return None
    if len(emails := bills_asked.runs_sent(it.store, it.question)) != 1 or len(tables := _small_tables(emails[0])) != 1 or doubted(emails[0]):
        return None
    name, table = tables[0]
    if not (sums := _sums(table)):
        return None
    return Told("\n".join([f"The payment run that was sent, {name}, on {_about(emails[0])}:", *(_said_row(table, row) for row in table.body), *sums]), emails)


_OF_A_RUN = frozenset("payment pay check cheque ap run monday tuesday wednesday thursday friday saturday sunday week".split())


# What was missed ---------------------------------------------------------------------------------------------------------------------

_REWORDED = [
    # "A quick rundown of yesterday's mail", "recap today's emails": what came in then.
    (_whole(r"(?:(?:please\s+)?(?:give|show|get|send)\s+(?:me|us)\s+|i\s+(?:need|want)\s+|can\s+(?:i|you)\s+(?:get|have|give\s+me|do)\s+)?(?:an?\s+|the\s+)?(?:(?:quick|short|brief|little|fast)\s+)*(?:run[- ]?down|summary|recap|overview|round[- ]?up|list|digest|summari[sz]e|sum\s+up|recap|go\s+(?:over|through))\s+(?:(?:of|on|for)\s+)?(?:(?:all|my|the|our)\s+)*(?P<day>yesterday|today|this\s+week|last\s+week|this\s+morning|(?:mon|tues|wednes|thurs|fri|satur|sun)day)(?:['’]?s)?\s+(?:e-?mails?|mails?|inbox|messages?)",
            r"(?:(?:please\s+)?(?:give|show|get|send)\s+(?:me|us)\s+)?(?:an?\s+|the\s+)?(?:(?:quick|short|brief)\s+)*(?:run[- ]?down|summary|recap|overview|round[- ]?up|list|summari[sz]e|sum\s+up|recap|go\s+(?:over|through))\s+(?:(?:of|on)\s+)?(?:(?:all|my|the|our)\s+)*(?:e-?mails?|mails?|inbox|messages?)\s+(?:from\s+|of\s+|on\s+|that\s+came\s+(?:in\s+)?)?(?P<day2>yesterday|today|this\s+week|last\s+week|this\s+morning|(?:mon|tues|wednes|thurs|fri|satur|sun)day)"),
     "what emails came in {day}?"),
    (_whole(r"(?:(?:please|can\s+you)\s+)*(?:(?:show|give|list|get|find|pull\s+up)\s+(?:me\s+|us\s+)?)?(?:what|which|all|any|every)?\s*(?:(?:of|the|my|our|all)\s+)*(?:attachments?|attached\s+files|files|documents)\s+(?:(?:i|we)\s+got\s+|sent\s+(?:to\s+(?:me|us)\s+)?|received\s+)?(?:from\s+|for\s+|of\s+|in\s+|on\s+)?(?P<day>yesterday|today|this\s+week|last\s+week|this\s+month|last\s+month|(?:mon|tues|wednes|thurs|fri|satur|sun)day)"),
     "what files came in {day}?"),
]


def reworded(question: str) -> str:
    """The question as the rest of the chat reads it: a recap or the files of some days are what came in on them."""
    for pattern, as_asked in _REWORDED:
        if found := pattern.match(question):
            day = next(value for value in found.groupdict().values() if value)
            return as_asked.format(day=("on " if day.lower().endswith("day") and day.lower() not in {"today", "yesterday"} else "") + " ".join(day.split()))
    return question


# In the order they are tried.
ANSWERS = (about_closedesk, may_i_pay, of_the_last, payroll_cost, table_rows, customers_paid, the_payment_run, not_one_here, printed_field, anything_to_do, what_it_is, add_them_up, by_role, no_such_bill, no_phone, no_salary)
