"""A later email in a conversation that changes what was asked: "never mind", "take until Friday", "got it, thank
you". The task made from the first email goes to Done, or moves to the new day, and the reply makes no second one.
Only from who asked (or, to drop it, a colleague of theirs), only when it is clear which task is meant, and never a
task about a bill."""

from __future__ import annotations

import re
from datetime import date

from controller_inbox import mail_words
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
    r"\bnever\s*mind\b|\bno\s+(?:longer\s+)?need\s+(?:for\s+you\s+)?to\s+(?:reply|respond|answer|send|do)\b|\bno\s+longer\s+needed\b|"
    r"\bnothing\s+(?:more|else|further)\s+(?:is\s+)?needed\b|\byou\s+can\s+(?:drop|ignore|disregard|skip)\b(?:\s+(?:it|this|that)\b)?|"
    r"\b(?:disregard|ignore)\s+(?:my|the)\s+(?:[\w-]+\s+){0,3}(?:request|question|approval|email|ask)\b",
    re.IGNORECASE,
)
# Had it: what was waited for has come.
_ANSWERED = when_used(
    r"\b(?:got|received)\s+(?:the|your)\s+[^.!?]{0,50}\bthank|\bthanks?\b[^.!?]{0,30}\bfor\s+(?:the|your)\s+(?:\w+\s+)?(?:answers?|reply|explanations?)\b|"
    r"\b(?:signed\s+copy|it)\s+(?:was\s+)?received\b[^.!?]{0,60}\ball\s+set\b",
    re.IGNORECASE,
)
# Another day for the same thing.
_MOVED = when_used(
    r"\binstead\b|\bmoved\s+up\b|\btake\s+until\b|\bcan\s+wait\s+(?:un)?til\b|\bis\s+fine\s+now\b|\bchange\s+of\s+plan\b|"
    r"\bactually,?\s+(?:i|we)\s+(?:need|want)\b|\bmove\s+(?:the|our)\s+[\w -]{1,40}?\bto\b|\blet'?s\s+do\s+it\b|\bpushed\s+(?:back\s+)?to\b",
    re.IGNORECASE,
)
# The day it is no longer: "by Wednesday, not Thursday", "no need for Monday", "Friday is fine to skip".
_OLD_DAY = when_used(
    r",?\s*\bnot\s+(?:on\s+)?" + _WEEKDAY + r"\b|\bno\s+need\s+for\s+" + _WEEKDAY + r"\b|\b" + _WEEKDAY + r"\s+is\s+fine\s+to\s+skip\b",
    re.IGNORECASE,
)
_IS_THAT_OK = when_used(r"\b(?:does|will|would|is)\s+(?:that|this|it)\s+(?:work|ok|okay|suit|alright|all\s+right)\b[^.?!]{0,30}\?", re.IGNORECASE)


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
    parts = mail_words.sentences(own)
    moved = [part for part in parts if _MOVED.search(part)]
    dropped = [part for part in parts if _DROPPED.search(part)]
    answered = [part for part in parts if _ANSWERED.search(part)]
    if not (moved or dropped or answered):
        return
    # Anything else it asks for keeps the reply's own tasks, and leaves the earlier ones as they are.
    rest = " ".join(part for part in parts if part not in moved + dropped + answered and not _OLD_DAY.search(part))
    rest = _IS_THAT_OK.sub("", rest)  # "Does that work?" is about the new day itself
    if mail_words.requests(rest) or mail_words.open_question(rest):
        return
    who = (later.sender_email or "").lower()
    ours = me.rpartition("@")[2]
    asks = []
    for email in earlier:
        sender = (email.sender_email or "").lower()
        colleague = bool(dropped) and ours and who.endswith("@" + ours) and sender.endswith("@" + ours)
        if (sender == who or colleague) and not attachments_locked(email):
            asks += [(email, task) for task in email.actions if task.status == ActionStatus.OPEN and task.source not in ("invoice", "meeting")]
    if len(asks) > 1 and moved and not (dropped or answered):
        asks = _the_one_named(moved, asks)
    if not asks or (len(asks) == 1 and not moved and re.search(r"\bstill\b", own, re.IGNORECASE)):
        return
    if re.search(r"\bstill\s+(?:need|want|waiting)\b", own, re.IGNORECASE):
        return
    name = (later.sender_name or later.sender_email).strip()
    sent = received_day(later.received_at, settings.tz)
    if dropped or (answered and (len(asks) == 1 or (len({email.id for email, _ in asks}) == 1 and re.search(r"\banswers\b", own, re.IGNORECASE)))):
        for _email, task in asks:
            store.settle_task(task.id, status=ActionStatus.DONE.value, detail=f"{task.detail} No longer needed: {name} wrote so on {_said(sent)}.")
    elif moved and len(asks) == 1:
        found = {one.day for part in moved for one in days_said(_OLD_DAY.sub(" ", part), as_of=sent)}
        if not found:  # "No need for Monday, let's do it Wednesday" may stand in two sentences
            found = {one.day for one in days_said(_OLD_DAY.sub(" ", own), as_of=sent)}
        if len(found) != 1:
            return
        day = found.pop()
        task = asks[0][1]
        said = _said(date.fromisoformat(day))  # in the title too, which may name the old day
        store.settle_task(task.id, due=day, title=f"{MOVED_TITLE.sub('', task.title)} (now {said})", detail=f"{task.detail.partition(' Moved to ')[0]} Moved to {said}: {name} wrote so on {_said(sent)}.")
    else:
        return
    for source in {task.source for task in later.actions if task.source not in ("invoice", "meeting")}:
        store.drop_open_tasks(later.id, source=source)


def _the_one_named(moved: list[str], asks: list) -> list:
    """Of several asks, the one the sentence with the new day is about: two of its words or more, and more than any other."""
    words = set(re.findall(r"[a-z]{4,}", " ".join(moved).lower()))
    scored = [(len(words & set(re.findall(r"[a-z]{4,}", task.title.partition(" (")[0].lower()))), n) for n, (_email, task) in enumerate(asks)]
    best = max(scored)[0]
    return [asks[n] for score, n in scored if score == best] if best >= 2 else asks


def _said(day: date) -> str:
    return f"{day:%a %b} {day.day}"
