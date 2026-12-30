"""Morning questions that a search answered wrongly with no model: "today's payments?" listed the held email as if it
were one to make, "show paid invoices" listed bills nobody has paid. Each is put as the question that is answered from
the page, or answered with where to look."""

from __future__ import annotations

import re
from datetime import date

from controller_inbox.bills_asked import NOT_COME
from controller_inbox.patterns import when_used

_START = r"^\W*(?:(?:and|so|ok|okay|hey|hi|morning)\W+)?"
_END = r"(?:\s+(?:pls|plz|please))?\W*$"


def _all_of(pattern: str) -> re.Pattern[str]:
    return when_used(_START + pattern + _END, re.IGNORECASE)


_WHEN = r"(?P<when>today|tomorrow|this\s+week|next\s+week|this\s+month)"
_DUE_WHEN = [
    _all_of(rf"(?:(?:heads\s+up\s+on|show(?:\s+me)?|what\s+are)\s+)?(?:(?:the|our)\s+)?{_WHEN}['’]?s?\s+payments?"),
    _all_of(rf"(?:do|have)\s+(?:i|we)\s+(?:have|need)\s+to\s+pay\s+(?:something|anything)\s+{_WHEN}"),
    _all_of(rf"(?:is\s+there\s+)?(?:anything|what)\s+else\s+(?:is\s+)?due\s+{_WHEN}"),
]
_REST_OF = _all_of(r"(?:the\s+)?rest\s+of\s+(?P<month>[a-z]+)['’]?s?\s+(?:payments|bills)")
_YEAR_END = _all_of(r"what\s+do\s+(?:i|we)\s+(?:need|have)\s+to\s+pay\s+before\s+(?:the\s+)?(?:year\s+(?:closes|ends|is\s+out)|end\s+of\s+the\s+year|year[- ]end)")
_AS = [
    (_all_of(r"(?:did|have)\s+(?:i|we)\s+miss(?:ed)?\s+any\s+(?:due\s+dates?|bills?|payments?)"), "which bills are overdue?"),
    (_all_of(r"which\s+(?:payment|bill|invoice)\s+is\s+(?:for\s+)?the\s+most(?:\s+money)?"), "what's the biggest bill?"),
    (_all_of(r"what\s+(?:can|should)\s+(?:go|be)\s+(?:in|into|on)\s+(?:the|this|our)\s+(?:next\s+)?(?:payment|pay|check|cheque)\s+run"), "which bills are not on hold?"),
    (_all_of(r"(?:is\s+there\s+)?anything\s+(?:that\s+)?looks?\s+like\s+(?:a\s+)?(?:scam|fraud|fake|phish\w*)(?:\s+(?:invoice|bill|e-?mail))?"), "any suspicious emails?"),
    (_all_of(r"which\s+(?:bills|invoices)\s+(?:have\s+been|are|were)\s+signed\s+off"), "which bills have been approved?"),
    (_all_of(r"which\s+(?:payments|bills|invoices)\s+(?:got|were|are|have\s+been)\s+flagged\s+(?:as|for)\s+(?:possible\s+)?fraud"), "any suspicious emails?"),
    (_all_of(r"(?:do|does)\s+(?:i|we)\s+owe\s+(?:anyone|anybody|someone|somebody)\s+(?:a\s+)?(?:response|reply|an\s+answer)"), "what needs a reply?"),
    (_all_of(r"what(?:['’]s)?\s+(?:came|has\s+come|come)\s+in"), "what came in today?"),
]


_SHOWED_UP = _all_of(r"did\s+any\s+(?P<what>invoices|bills)\s+(?:show|turn)\s+up\s+(?P<when>today|yesterday|this\s+week)")


def whole(question: str, today: date) -> str:
    """``question`` as the one the pages answer; as it is when it is none of these."""
    for pattern in _DUE_WHEN:
        if found := pattern.match(question):
            return f"which bills are due {' '.join(found['when'].lower().split())}?"
    if found := _SHOWED_UP.match(question):
        return f"what {found['what'].lower()} came in {found['when'].lower()}?"
    if (found := _REST_OF.match(question)) and found["month"].lower() == f"{today:%B}".lower():
        return "which bills are due this month?"
    if today.month == 12 and _YEAR_END.match(question):
        return "which bills are due by December 31?"
    return next((said for pattern, said in _AS if pattern.match(question)), question)


_PAID = [
    _all_of(r"what\s+(?:have|did)\s+(?:i|we)\s+(?:already\s+)?(?:paid|pay)(?:\s+(?:out|so\s+far))?(?:\s+(?:today|yesterday|this|last)(?:\s+(?:week|month))?)?"),
    _all_of(r"(?:show(?:\s+me)?|list)\s+(?:(?:the|our|all)\s+)?paid\s+(?:invoices|bills)"),
    _all_of(r"(?:show(?:\s+me)?\s+|list\s+)?payments\s+(?:we(?:['’]ve|\s+have)?\s+)?(?:made|sent)(?:\s+(?:today|yesterday|this|last)(?:\s+(?:week|month))?)?"),
    _all_of(r"(?:which|what)\s+(?:bills|invoices)\s+(?:did|have)\s+(?:i|we)\s+(?:mark(?:ed)?\s+(?:as\s+)?)?paid"),
]
PAID = ("CloseDesk can't see from the mail what has been paid. **Bills to pay**, in the left menu, has the bills not marked done; "
        "the email of one you marked done is under Done in its folder.")
_IGNORE = _all_of(r"what\s+can\s+(?:i|we)\s+(?:safely\s+)?(?:ignore|skip|leave)(?:\s+(?:today|for\s+now))?")
IGNORE = "**Today**, in the left menu, shows what still needs you, and under it what CloseDesk filed as needing nothing from you."
_FINISHED = _all_of(r"what\s+(?:have|did)\s+(?:i|we)\s+(?:finish(?:ed)?|complete(?:d)?|get\s+done|got\s+done)(?:\s+(?:today|yesterday|this\s+week))?")
FINISHED = "What you marked done is kept: open a folder in the left menu and pick Done to see it."
_MISSING = [
    _all_of(r"(?:are\s+)?(?:there\s+)?(?:any\s+)?(?:monthly|recurring|regular)\s+(?:bills|invoices)\s+(?:are\s+)?(?:missing|late\s+arriving)"),
    _all_of(r"(?:are\s+)?(?:we\s+)?(?:any\s+)?missing\s+(?:any\s+)?(?:monthly|recurring|regular)\s+(?:bills|invoices)"),
    _all_of(r"which\s+(?:monthly|recurring|regular)\s+(?:bills|invoices)\s+(?:haven['’]?t|have\s+not)\s+(?:arrived|come(?:\s+in)?)(?:\s+yet)?"),
    _all_of(r"who\s+(?:haven['’]?t|have\s+not)\s+(?:we|i)\s+heard\s+from\s+that\s+(?:normally|usually)\s+bills?\s+us"),
]


def pointer(question: str) -> str:
    """Where to look, for a question a search of the mail would answer wrongly; "" for any other."""
    if any(pattern.match(question) for pattern in _PAID):
        return PAID
    if any(pattern.match(question) for pattern in _MISSING):
        return NOT_COME
    return IGNORE if _IGNORE.match(question) else FINISHED if _FINISHED.match(question) else ""
