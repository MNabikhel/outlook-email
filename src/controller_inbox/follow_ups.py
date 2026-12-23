"""A later email in a conversation that changes what was asked: "never mind", "take until Friday", "got it, thank
you". The task made from the first email goes to Done, or moves to the new day, and the reply makes no second one.
Only from who asked (or, to drop it, a colleague of theirs), only when it is clear which task is meant, and never a
task about a bill. A reply that can be read two ways leaves the task open: the reply itself is there to read. Each
reply acts once, so a task the user opens again, or gives another day, stays as they left it."""

from __future__ import annotations

import re
import sqlite3
from datetime import date

from controller_inbox import company, mail_words
from controller_inbox.actions import MOVED_TITLE, received_day
from controller_inbox.classify import own_words
from controller_inbox.config import Settings
from controller_inbox.fraud import attachments_locked, doubted
from controller_inbox.models import ActionStatus, EmailRecord
from controller_inbox.patterns import when_used
from controller_inbox.store import Store
from controller_inbox.the_day import days_said

_WEEKDAY = r"(?:(?:mon|tues?|wed(?:nes)?|thu(?:rs?)?|fri|satur|sun)(?:day)?)"

# Taken back: there is nothing left to do.
_DROPPED = when_used(
    r"\bnever\s*mind\b|\bno\s+(?:longer\s+)?need\s+(?:for\s+you\s+)?to\s+(?:(?:reply|respond|answer)\b(?=\s*(?:[.!]|$))|(?:send|do)\b)|\bno\s+longer\s+needed\b|"
    r"\bnothing\s+(?:more|else|further)\s+(?:is\s+)?needed\b(?:\s+from\s+you\b)?|\byou\s+can\s+(?:drop|ignore|disregard|skip)\b|"
    r"\b(?:disregard|ignore)\s+(?:my\s+(?:[\w-]+\s+){0,3}(?:request|question|approval|email|ask)|the\s+(?:[\w-]+\s+){0,3}(?:request|question|approval|ask))\b",
    re.IGNORECASE,
)
# Had it: what was waited for has come.
_ANSWERED = when_used(
    r"\b(?:got|received)\s+(?:the|your)\s+[^.!?]{0,50}\bthank|\bthanks?\b[^.!?]{0,30}\bfor\s+(?:the|your)\s+(?:\w+\s+)?(?:answers?|reply|explanations?)\b|"
    r"\b(?:signed\s+copy|it)\s+(?:was\s+)?received\b[^.!?]{0,60}\ball\s+set\b",
    re.IGNORECASE,
)
# The thing that came, as the reply names it: "got the balance sheet, thanks".
_THING = when_used(r"\b(?:got|received)\s+(?:the|your)\s+(.*?)(?=\s*(?:[,;:(.!?\u2013\u2014]|\s-\s|\bthank|$))", re.IGNORECASE)
_A_REPLY = {"answer", "reply", "response", "explanation"}
_WHEN_IT_CAME = {"and", "both", "just", "now", "this", "morn", "morning", "afternoon"}
_ANY_OF_IT = {"figure", "number", "file", "document"}  # with "all set" beside it: whatever was sent for
# The same sentence asks for something: "got it, thanks - please send the rest too".
_ASKS_TOO = when_used(r"\b(?:please|pls|send|too|also|as\s+well|(?:can|could|would|will)\s+you|(?:i|we)\s+(?:still\s+)?need)\b", re.IGNORECASE)
# Another day for the same thing.
_MOVED = when_used(
    r"\binstead\b(?!\s+of\s+(?!(?:on\s+)?" + _WEEKDAY + r"\b|today\b|tomorrow\b|(?:the\s+)?\d))|\bmoved\s+up\b|\btake\s+until\b|\bcan\s+wait\s+(?:un)?til\b|\bis\s+fine\s+now\b|\bchange\s+of\s+plan\b|"
    r"\bactually,?\s+(?:i|we)\s+(?:need|want)\b|\bmove\s+(?:the|our)\s+[\w -]{1,40}?\bto\b|\blet'?s\s+do\s+it\b|\bpushed\s+(?:back\s+)?to\b",
    re.IGNORECASE,
)
# The day it is no longer: "by Wednesday, not Thursday", "no need for Monday", "Friday is fine to skip".
_OLD_DAY = when_used(
    r"(?:,\s*|(?<!\s)\s+)?\b(?:not|instead\s+of)\s+(?:on\s+)?" + _WEEKDAY + r"\b|\bno\s+need\s+for\s+" + _WEEKDAY + r"\b|\b" + _WEEKDAY + r"\s+is\s+fine\s+to\s+skip\b",
    re.IGNORECASE,
)
_IS_THAT_OK = when_used(r"\b(?:does|will|would|is)\s+(?:that|this|it)\s+(?:work|ok|okay|suit|alright|all\s+right)\b[^.?!]{0,30}\?", re.IGNORECASE)


# Where the words that take it back must end: "you can skip it." drops the task, "you can skip the appendix" doesn't.
_ENDS = when_used(r"\s*(?:(?:it|this|that|anything)(?:\s+one)?\b)?\s*(?:[.!,;:)\u2013\u2014-]|$)", re.IGNORECASE)
_NOT_SO = when_used(r"\b(?:maybe|perhaps|might|possibly)\b|\bnot\b|\bnever\b(?!\s*mind)|\bcannot\b|n't\b|\bif\b|\bunless\b|\bdid\b|\bwhether\b|\bonce\b|\?\s*$", re.IGNORECASE)
# Something is left to do, or only a part is meant.
_LEFT = when_used(
    r"\b(?:still|but|except|instead|just|only|however|though|missing|outstanding|waiting|wrong|blank|empty|one\s+down|resend|again|today|tonight|for\s+now)\b"
    r"|\bnext\b(?!\s+(?:week|month|year|quarter|time))"
    r"|\bwhen(?:ever)?\s+(?:you\s+(?:can|get)|it'?s|ready)\b"
    r"|\b(?:minus|without|excluding|apart\s+from|aside\s+from|other\s+than)\b",
    re.IGNORECASE,
)
# Beside the words that take it back, something that is still to be done with it: "never mind, give it to Sam".
_GOES_ON = when_used(
    r"\b(?:send|give|upload|drop|e-?mail|forward|share|use|put|collect|needs|attached|attaching|replaces|stands|fine|ring|call|phone|check|review|chase|finish)\b", re.IGNORECASE
)
_PART = when_used(r"\b(?:first|half|part|some|one\s+of|draft|prelim\w*|old|message|note|e-?mail|request)\b", re.IGNORECASE)
_WHOLE = when_used(r"\ball\s+set\b(?!\s+(?:on|with|for)\s+(?:that|the|this)\b)|\beverything\b|\bboth\b|\ball\s+of\b", re.IGNORECASE)
# Asked again, with nothing new in it: "any update on the dishwasher?", "did you get my question about the 10th?"
# The whole reply has to be this and a name: whatever else it says keeps its own task.
_SUBJECT = r"(?:\s+(?:on|about)\s+(?P<{}>[\w$'-]+(?:\s+[\w$'-]+){{0,7}}))?"
_CHASE = when_used(
    r"(?:(?:any\s+(?:updates?|news)" + _SUBJECT.format("a") + r"|did\s+you\s+(?:get|see)\s+my\s+(?:question|e-?mail|message|request|note)" + _SUBJECT.format("b")
    + r"|just\s+(?:following\s+up|checking(?:\s+(?:in|back))?)" + _SUBJECT.format("c") + r")(?:\s*[?.!,]+|$)\s*)",
    re.IGNORECASE,
)
_SIGNED = {"thanks", "thank", "you", "again", "many", "best", "regards", "cheers"}
_PLEASED = {"all", "set", "so", "much", "very", "great", "perfect", "awesome", "appreciated"}  # nothing more is said by these
_NO_MATTER = {"a", "an", "the", "my", "our", "your", "on", "about", "of", "for", "to", "in", "at", "this", "that", "it"}
_BY_ITSELF = when_used(r"\bout\s+of\s+(?:the\s+)?office\b|\bauto(?:matic)?[- ]?repl", re.IGNORECASE)
# A day for something else: a meeting, a call, somebody being away.
_AN_EVENT = when_used(
    r"\b(?:meet(?:ing)?|call|stand-?up|off-?site|lunch|sync|talk|chat|catch\s+up|see\s+you|together|walk-?through|visit|training|demo|workshop|webinar|kick-?off|i'?m\s+(?:out|off|away)|i\s+am\s+(?:out|off|away))\b", re.IGNORECASE
)
_WORD = when_used(r"[a-z&]{3,}")
_LONG_WORD = when_used(r"[a-z]{4,}")
_BEFORE_NOT_NEEDED = when_used(r"(?:^|[,:;])\s*(?:(?:it|this|that)(?:\s+is|'s)?\s+)?$", re.IGNORECASE)  # "it is no longer needed"
_NO_REPLY = when_used(r"\bneed\s+(?:for\s+you\s+)?to\s+(?:reply|respond|answer)\b", re.IGNORECASE)
# Work on a file, which "got the file, thanks" doesn't say is done.
_WORK_ON_IT = when_used(r"\b(?:please|to|and|you)\s+(?:review|reconcile|check|approve|go\s+over|look\s+(?:at|over|through))\b", re.IGNORECASE)
_THEM = when_used(r"\b(?:it|them|these|those|both)\b", re.IGNORECASE)
_OTHER_DAY = when_used(r"\b(?:instead\s+of|not)\s+(?:on\s+)?" + _WEEKDAY + r"\b", re.IGNORECASE)
_CAN_YOU = when_used(r"\b(?:can|could)\s+you\b", re.IGNORECASE)
_MY = when_used(r"\bmy\b", re.IGNORECASE)
# "it" is what moves: "it has moved up", "move it to", "take until Friday on this". Not "so plan for it", nor the IT department.
_IT_MOVED = when_used(
    r"\b(?:move|push|take|do|need|want|send)\s+(?:it|this|that)\b|\bget\s+(?:it|this|that)\s+to\s+(?:me|us)\b|\bon\s+(?:this|that)\b(?=\s*(?:[,.;!?]|$))|"
    r"\b(?!(?-i:IT)\b)(?:it|this|that)(?:'s|\s+one)?\s+(?:(?:is|has|can|was)\s+)?(?:(?:now|been)\s+)?(?:moved|pushed|can\s+wait|fine\s+now)\b",
    re.IGNORECASE,
)
_TWO_THINGS = when_used(r"\band\b|,")
# "Payroll is done, you can ignore that one": what is done with is named, and may be something else.
_THIS_IS_DONE = when_used(r"([\w&$'-]+)\s+(?:is|are|was|were|has\s+been)\s+(?:all\s+)?(?:done|sorted|handled|covered|paid|fixed)\b"
                          r"|\b(?:done|sorted)\s+on\s+(?:the|that)\s+([\w&$'-]+)", re.IGNORECASE)
_NO_THING = {"me", "us", "we", "by", "until", "noon"}
_STILL = when_used(r"\bstill\b", re.IGNORECASE)
_STILL_WANTED = when_used(r"\bstill\s+(?:need|want|waiting)\b", re.IGNORECASE)
_ANSWERS = when_used(r"\banswers\b", re.IGNORECASE)
_PLAIN = {"the", "and", "for", "you", "can", "please", "send", "need", "have", "with", "get", "our", "your", "from", "monday", "tuesday", "wednesday", "thursday", "friday"}


def _words(text: str) -> set[str]:
    return set(_WORD.findall(text.lower())) - _PLAIN


# Words that add nothing to "never mind", those that say it is settled, and those that say something of it after all.
_SAYS_LITTLE = {
    "it", "this", "that", "them", "these", "those", "one", "anything", "i", "i'm", "i've", "we", "we've", "he", "she", "they", "me", "us", "you", "your", "the", "a", "an", "and", "so", "oh", "ok", "okay",
    "hi", "hello", "hey", "dear", "sorry", "now", "already", "just", "here", "there", "about", "for", "from", "to", "of", "on", "in", "with", "my", "our", "is", "was", "are", "has", "have", "had", "been",
    "found", "got", "sorted", "sorting", "handled", "covered", "done", "sent", "answered", "resolved", "solved", "fixed", "located", "took", "taken", "care", "figured", "out", "myself", "ourselves",
    "you're", "earlier", "please", "all", "good", "needed", "anymore", "any", "more", "longer", "no", "need", "email", "message", "request", "last", "previous", "then", "after", "team", "see", "other", "folder",
}
_SETTLED = when_used(r"\b(?:found|got|have|has|sorted|handled|covered|done|sent|answered|resolved|solved|fixed|located|took\s+care|taken\s+care|figured)\b", re.IGNORECASE)
_ALL_SET = when_used(r"\byou(?:'re|\s+are)\s+all\s+set\b(?!\s+(?:on|with|for)\b)", re.IGNORECASE)
_CALLED_OFF = when_used(r"\s*(?:we|i)(?:'re|'m|\s+are|\s+am|'ve|\s+have)?\s+cancel\w*\b", re.IGNORECASE)
# Said after a "never mind": it is wanted after all, or the "never mind" itself is taken back.
_AFTER_ALL = when_used(
    r"\bafter\s+all\b|\btoo\s+soon\b|\b(?:i|we)\s+(?:(?:do|did|still|actually|really|will)\s+)*(?:need|want)\b|\b(?:please\s+)?send\s+(?:it|them|that)\b|"
    r"\b(?:scratch|ignore|disregard)\s+(?:that|(?:my|the)\s+(?:last|previous)\s+(?:e-?mail|message|note))\b|\bmy\s+(?:mistake|bad)\b", re.IGNORECASE)
_NOT_AFTER_ALL = when_used(r"n't\b|\b(?:not|no\s+longer|no\s+need|never\s*mind|don\s?t)\b", re.IGNORECASE)
_TELLS = {"was", "is", "are"}


def _takes_back(part: str) -> bool:
    if _NOT_SO.search(part):
        return False
    for said in _DROPPED.finditer(part):
        if said[0].lower() == "no longer needed" and not _BEFORE_NOT_NEEDED.search(part[: said.start()]):
            continue  # "the Q3 tab is no longer needed"
        if _ENDS.match(part, said.end()):
            return True
    return False


def _only_that(own: str, task, names: set[str]) -> bool:
    """Whether a reply that takes something back says nothing beyond it: thanks, that it is found or sorted, or this task's
    own words. "Never mind, I figured out the login" and "never mind, it's all yours" are about something else, or go on."""
    known = _words(f"{task.title} {task.detail}") | _named(f"{task.title} {task.detail}") | names | _SIGNED | _PLEASED | _SAYS_LITTLE
    if re.search(r"(?i)\b(?:i|we)\s+(?:(?:do|really|will)\s+)?(?:need|have\s+to\s+have)\s+(?:it|them|this|that)\b", own):
        return False
    if _ALL_SET.search(own) and not re.search(r"(?i)\bnever\s*mind\b", own):
        return True  # "Signed copy received by the bank - you're all set, nothing more needed."
    for clause in re.split(r"[.,;:!()\u2013\u2014\n]+|\s-+\s", _DROPPED.sub(" ", own)):
        if _CALLED_OFF.match(clause):
            continue
        said = re.findall(r"[\w&$][\w&$'-]*", clause)
        left = [word for word in said if word.lower() not in known and not _named(word) <= known]
        if _SETTLED.search(clause):
            at = _SETTLED.search(clause)
            who = set(re.findall(r"[\w&$'-]+", clause[: at.start()])) | set(re.findall(r"\b(?:from|by)\s+([A-Z][a-z'-]+)", clause))
            left = [word for word in left if not (word in who and word[0].isupper() and word.isalpha() and not word.isupper())]  # "Lena sent it"
        elif any(word.lower() in _TELLS for word in said):
            return False
        if left:
            return False
    return True


def _had_it(part: str) -> bool:
    return bool(_ANSWERED.search(part)) and not (_NOT_SO.search(part) or _PART.search(part) or _ASKS_TOO.search(part))


def _only_pleased(text: str, names: set[str]) -> bool:
    return set(re.findall(r"[\w$']+", text.lower())) <= _SIGNED | _PLEASED | names


def _came(part: str, own: str, email: EmailRecord, task, names: set[str]) -> bool:
    """Whether what the reply says came is what this task asked for. "Thanks for your reply" is only about a question."""
    asked = _asked_in(email)
    question = task.source == "reply" and bool(asked) and not mail_words.requests(own_words(email.body_text or ""))
    thing = _THING.search(part)
    if not thing:
        if re.search(r"\bsigned\s+copy\b", part, re.IGNORECASE):
            return "sign" in _named(f"{task.title} {task.detail} {asked}")
        return question or not re.search(r"\b(?:answers?|reply|explanations?)\b", part, re.IGNORECASE)
    if not _only_pleased(part[thing.end() :], names):
        return False  # "got the P&L, thanks - the balance sheet would be great"
    words = _named(thing[1]) - _WHEN_IT_CAME
    if words & _A_REPLY:
        return question and words <= _A_REPLY
    if _WHOLE.search(own):
        words -= _ANY_OF_IT
    elif not words:
        return False
    return "question" not in words and words <= _named(f"{task.title} {task.detail} {asked}")


def _new_day(part: str) -> bool:
    if not _MOVED.search(part) or _AN_EVENT.search(part) or _NOT_SO.search(_OLD_DAY.sub(" ", part).rstrip(" ?")):
        return False
    return not part.endswith("?") or bool(_CAN_YOU.search(part))


def settle(store: Store, settings: Settings, email_ids: set[str]) -> None:
    """Do what the later emails among ``email_ids`` (one conversation) say of the tasks of the earlier ones."""
    if len(email_ids) < 2:
        return
    emails = sorted(store.get_emails(list(email_ids)).values(), key=lambda email: email.received_at or "")
    for n, later in enumerate(emails):
        if n and later.subject.lstrip().lower().startswith("re:") and not attachments_locked(later) and not doubted(later):
            _apply(store, settings, later, emails[:n])


def _apply(store: Store, settings: Settings, later: EmailRecord, earlier: list[EmailRecord]) -> None:
    me = settings.mailbox.lower()
    to = [address.lower() for address in (later.threading or {}).get("to") or []]
    if me and to and me not in to:
        return  # said to somebody else
    own = mail_words.unwrap(own_words(later.body_text or "")).replace("\u2019", "'")
    if _BY_ITSELF.search(f"{later.subject}\n{own}"):
        return
    parts = mail_words.sentences(own)
    if _wanted_again(store, later, earlier, own):
        return
    if _chased(store, settings, later, earlier, own):
        return
    moved = [part for part in parts if _new_day(part)]
    dropped = [part for part in parts if _takes_back(part)]
    answered = [part for part in parts if _had_it(part)]
    if not (moved or dropped or answered):
        return
    if store.get_state(f"followed:{later.id}"):
        _drop_its_own(store, later)  # it has had its say; its email was read again
        return
    if (dropped or answered) and _LEFT.search(own):
        return
    if answered and any(_WHOLE.search(part) and _NOT_SO.search(part) for part in parts):
        return  # "All set if it arrives by Thursday": not yet
    if dropped and _GOES_ON.search(_DROPPED.sub(" ", " ".join(parts))):
        return
    names = set(re.findall(r"[a-z']+", f"{later.sender_name} {me.partition('@')[0]}".lower()))  # signing off, or greeting you
    if answered and not dropped and not all(_WHOLE.search(part) or _only_pleased(part, names) for part in parts if part not in answered):
        return  # "Got the W-9, thanks. It isn't signed."
    # Anything else it asks for keeps the reply's own tasks, and leaves the earlier ones as they are.
    rest = " ".join(part for part in parts if part not in moved + dropped + answered and not _OLD_DAY.search(part))
    rest = _IS_THAT_OK.sub("", rest)  # "Does that work?" is about the new day itself
    if mail_words.requests(rest) or mail_words.open_question(rest):
        return
    who = (later.sender_email or "").lower()
    ours = company.ours(store, settings)  # never a free mail service, where anyone has an address
    answers = (later.threading or {}).get("in_reply_to") or ""
    asks = []
    for email in earlier:
        sender = (email.sender_email or "").lower()
        # A colleague's word counts only as an answer to the ask itself, and not about something of their own.
        colleague = (bool(dropped) and who.rpartition("@")[2] in ours and sender.rpartition("@")[2] in ours
                     and answers == email.internet_message_id and not any(_MY.search(part) for part in dropped))
        if (sender == who or colleague) and not attachments_locked(email):
            asks += [(email, task) for task in email.actions if task.status == ActionStatus.OPEN and task.source not in ("invoice", "meeting")]
    if moved and not (dropped or answered):
        said_words = _words(" ".join(moved))
        # "Change of plan: Wednesday instead of Thursday" of the only thing asked needs no name for it.
        only = len(asks) == 1 and any(_OTHER_DAY.search(part) for part in moved)
        asks = [one for one in asks if only or said_words & _words(f"{one[1].title} {one[1].detail}") or any(_IT_MOVED.search(part) for part in moved)]
        if len(asks) > 1:
            asks = _the_one_named(moved, asks)
    elif dropped and len(asks) > 1 and not _WHOLE.search(own):
        asks = _the_one_named(dropped, asks)
        if len(asks) > 1:
            return
    if dropped and re.search(r"(?i)\bmy\s+(?:last|previous)\s+(?:e-?mail|message)\b", own):
        theirs = [email for email in earlier if (email.sender_email or "").lower() == who]
        asks = [one for one in asks if theirs and one[0].id == theirs[-1].id]
    if dropped:
        # "Never mind, I found the P&L" of "the P&L and the balance sheet" takes back half of it.
        asks = [one for one in asks if _only_that(own, one[1], names) and not _half_of(one[1], own, names)]
        done = _named(" ".join(said[1] or said[2] for part in dropped for said in _THIS_IS_DONE.finditer(part))) - {"all", "everything"}
        asks = [one for one in asks if done <= _named(f"{one[1].title} {one[1].detail}")]
    if moved and not (dropped or answered):
        asks = [one for one in asks if not _half_of(one[1], " ".join(moved), names)]
    if answered and not dropped:
        asks = [one for one in asks if all(_came(part, own, *one, names) for part in answered)]
        if not _WHOLE.search(own):
            asks = [one for one in asks if not _WORK_ON_IT.search(one[1].detail.partition(" Moved to ")[0] or one[1].title)]
    if answered and not dropped and not _WHOLE.search(own):
        # "Got the P&L, thank you" of "the P&L and balance sheet" is half of it.
        asks = [one for one in asks if not _TWO_THINGS.search(one[1].detail.partition(" Moved to ")[0].partition(", please ")[2] or one[1].detail)]
    if dropped and all(_NO_REPLY.search(part) and not re.search(r"(?i)\bnever\s*mind\b", part) for part in dropped):
        # "No need to reply" lets an answer go, not a thing asked to be sent.
        asks = [one for one in asks if one[1].title.startswith(("Reply", "Answer"))]
    if moved and not (dropped or answered) and not _WHOLE.search(own):
        # "The P&L can wait until Friday" of "the P&L and the balance sheet" moves half of it: the task keeps its day.
        said = " ".join(moved)
        asks = [one for one in asks if not _TWO_THINGS.search(one[1].detail.partition(" Moved to ")[0].partition(", please ")[2] or one[1].detail)
                or _TWO_THINGS.search(said) or _THEM.search(said)]
    if not asks or (len(asks) == 1 and not moved and _STILL.search(own)):
        return
    if _STILL_WANTED.search(own):
        return
    name = (later.sender_name or later.sender_email).strip()
    sent = received_day(later.received_at, settings.tz)
    changes: list[tuple[str, dict]] = []
    if dropped or (answered and (len(asks) == 1 or (len({email.id for email, _ in asks}) == 1 and _ANSWERS.search(own)))):
        for _email, task in asks:
            changes.append((task.id, {"status": ActionStatus.DONE.value, "detail": f"{task.detail} No longer needed: {name} wrote so on {_said(sent)}."}))
    elif moved and len(asks) == 1:
        found = {one.day for part in moved for one in days_said(_OLD_DAY.sub(" ", part), as_of=sent)}
        if not found and any(_OLD_DAY.search(part) for part in parts):  # "No need for Monday, let's do it Wednesday" may stand in two sentences
            found = {one.day for part in parts if not _AN_EVENT.search(part) for one in days_said(_OLD_DAY.sub(" ", part), as_of=sent)}
        if len(found) != 1:
            return
        day = found.pop()
        task = asks[0][1]
        said = _said(date.fromisoformat(day))  # in the title too, which may name the old day
        changes.append((task.id, {"due": day, "title": f"{MOVED_TITLE.sub('', task.title)} (now {said})", "detail": f"{task.detail.partition(' Moved to ')[0]} Moved to {said}: {name} wrote so on {_said(sent)}."}))
    else:
        return
    # All in one: closed part way, the next look would take the ask still open for the only one, and close it too.
    with store.transaction() as conn:
        for task_id, change in changes:
            store.settle_task(task_id, conn=conn, **change)
        store.set_state(f"followed:{later.id}", sent.isoformat(), conn=conn)
        _drop_its_own(store, later, conn=conn)


def _wanted_again(store: Store, later: EmailRecord, earlier: list[EmailRecord], own: str) -> bool:
    """"Sorry, we do need it after all" from whoever wrote "never mind": the task that closed is open again."""
    who = (later.sender_email or "").lower()
    if not _AFTER_ALL.search(own) or _NOT_AFTER_ALL.search(own) or store.get_state(f"followed:{later.id}"):
        return False
    before = [email for email in earlier if (email.sender_email or "").lower() == who]
    note = f" No longer needed: {(later.sender_name or later.sender_email).strip()} wrote so on "
    closed = [task for email in earlier for task in email.actions if task.status == ActionStatus.DONE and note in task.detail]
    if not closed or not before or not store.get_state(f"followed:{before[-1].id}"):
        return False  # only straight after the reply that took it back
    if any(task.status == ActionStatus.OPEN for task in later.actions):
        return False  # "Sorry, I still need the balance sheet" makes a task of its own
    with store.transaction() as conn:
        for task in closed:
            store.settle_task(task.id, status=ActionStatus.OPEN.value, detail=task.detail.partition(note)[0], conn=conn)
        store.set_state(f"followed:{later.id}", "again", conn=conn)
    return True


def _half_of(task, said: str, names: set[str]) -> bool:
    """Whether ``said`` names one of the two things the task asks for and not the other: "take until Friday on the balance sheet"."""
    asked = task.detail.partition(" Moved to ")[0]
    halves = [_named(half) - _PLAIN - _NO_THING - names for half in _TWO_THINGS.split(asked.partition(", please ")[2] or asked)]
    hit = [bool(half & _named(said)) for half in halves if half]
    return any(hit) and not all(hit)


def _named(text: str) -> set[str]:
    """The words that say what is meant, "paying" and "pay" alike."""
    return {re.sub(r"(?<=\w{3})(?:'s|ing|ed|s)$", "", word) for word in re.findall(r"[\w$'-]+", text.lower()) if word not in _NO_MATTER}


def _only_chases(settings: Settings, later: EmailRecord, own: str) -> set[str] | None:
    """What a reply that only asks again is about (empty: it doesn't say), or None for a reply that says more."""
    text = " ".join(own.split())
    greeted = r"(?:(?:(?:hi|hey|hello|dear)(?:\s+\w+)?|" + re.escape(settings.mailbox.partition("@")[0].partition(".")[0] or "hi") + r")\s*[,!:-]*\s*)?"
    text = text[re.match(greeted, text, re.IGNORECASE).end() :]
    about: set[str] = set()
    chases = 0
    while said := _CHASE.match(text):
        about |= _named(said["a"] or said["b"] or said["c"] or "")
        text, chases = text[said.end() :], chases + 1
    signed = _SIGNED | set(re.findall(r"[a-z']+", (later.sender_name or "").lower()))
    if not chases or set(re.findall(r"[\w$']+", text.lower())) - signed or "?" in text:
        return None
    return about


def _asked_in(email: EmailRecord) -> str:
    """What an email with one task asked, in its own words: the task may only say "waiting on an answer"."""
    if len([task for task in email.actions if task.source not in ("invoice", "meeting")]) != 1:
        return ""
    own = own_words(email.body_text or "")
    return " ".join([mail_words.open_question(own), *mail_words.requests(own)])


def _chased(store: Store, settings: Settings, later: EmailRecord, earlier: list[EmailRecord], own: str) -> bool:
    """The same person asking again about what is still open: said on that task, not as a second one. Anything more
    in the reply, a file, high importance, or no telling which task is meant keeps the reply's own task."""
    about = _only_chases(settings, later, own)
    if about is None or later.has_attachments or (later.outlook_importance or "").lower() == "high":
        return False
    if not store.get_state(f"followed:{later.id}"):
        who = (later.sender_email or "").lower()
        theirs = [(email, task) for email in earlier if (email.sender_email or "").lower() == who and not attachments_locked(email)
                  for task in email.actions if task.source not in ("invoice", "meeting")]
        asks = [task for email, task in theirs if task.status == ActionStatus.OPEN and about <= _named(f"{task.title} {task.detail} {_asked_in(email)}")]
        if not asks or (not about and len(asks) != len(theirs)):
            return False
        task = asks[-1]
        sent = received_day(later.received_at, settings.tz)
        name = (later.sender_name or later.sender_email).strip()
        with store.transaction() as conn:  # all in one, as above
            store.settle_task(task.id, detail=f"{task.detail} {name} asked again on {_said(sent)}.", conn=conn)
            store.set_state(f"followed:{later.id}", sent.isoformat(), conn=conn)
            _drop_its_own(store, later, conn=conn)
        return True
    _drop_its_own(store, later)
    return True


def _drop_its_own(store: Store, later: EmailRecord, *, conn: sqlite3.Connection | None = None) -> None:
    for source in {task.source for task in later.actions if task.source not in ("invoice", "meeting")}:
        store.drop_open_tasks(later.id, source=source, conn=conn)


def _the_one_named(moved: list[str], asks: list) -> list:
    """Of several asks, the one the sentence with the new day is about: two of its words or more, and more than any other."""
    words = set(_LONG_WORD.findall(" ".join(moved).lower()))
    scored = [(len(words & set(_LONG_WORD.findall(task.title.partition(" (")[0].lower()))), n) for n, (_email, task) in enumerate(asks)]
    best = max(scored)[0]
    return [asks[n] for score, n in scored if score == best] if best >= 2 else asks


def _said(day: date) -> str:
    return f"{day:%a %b} {day.day}"
