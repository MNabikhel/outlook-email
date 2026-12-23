"""The net under the bills and tasks: someone outside names a sum and asks for something to be done about it, and nothing
else caught it as money. It gets one line to look at, so it isn't missed; CloseDesk doesn't call it a bill."""

from __future__ import annotations

import re
import uuid

from controller_inbox import mail_words
from controller_inbox.extract import AMOUNT_RE, in_figures
from controller_inbox.models import ActionItem, ActionStatus, DocumentType, Importance
from controller_inbox.patterns import when_used

SOURCE = "money_look"

# A sum said without its unit: "two hundred and five altogether", "call it one eighty five".
_SPOKEN = when_used(
    r"\b(?:\d[\d,]*\s+(?:quid|bucks)|\d[\d,]*(?=\s+to\s+pay\b)|(?<![\d.,/:-])(?:\d{1,3}(?:,\d{3})+|\d{1,5})\.\d\d(?![\d/:%-]|\.\d)|(?:twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety)[\s-](?:one|two|three|four|five|six|seven|eight|nine)(?=\s*[,.;])|(?:a|one|two|three|four|five|six|seven|eight|nine|eleven|twelve)\s+(?:hundred|thousand)(?:\s+(?:and\s+)?(?:twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety)?[\s-]?(?:one|two|three|four|five|six|seven|eight|nine)?)?(?:\s+hundred)?"
    r"|(?:one|two|three|four|five|six|seven|eight|nine)\s+(?:twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety)(?:[\s-](?:one|two|three|four|five|six|seven|eight|nine))?(?=\s*[,.;]))\b"
    # A long run of figures that leads to none of these is stepped over whole, not tried again from each comma in it.
    r"|\b(?P<run>\d[\d,]*+(?!\.\d\d)|\d[\d,]*,(?=\d+\.\d\d))",
    re.IGNORECASE,
)
# Asking the reader to do something with the money. Each is a shape of asking, not a way of wording one bill.
_ASKS = when_used(
    r"\b(?:please|pls|kindly|could\s+you|can\s+you|would\s+you|will\s+you|if\s+you\s+(?:could|would|can)|would\s+you\s+mind|mind)\b[^.?!\n]{0,60}?\b(?:pay|send(?=\s+(?:(?:me|us|over|along)\s+)*(?:it|that|this|them|payment|the\s+(?:money|balance|rest|difference)|(?:a|the|your)\s+(?:check|cheque|payment))\b)|settle|square|sort|transfer|remit|schedule|get\s+(?:it|that|this|them)\b|drop|mail|forward|wire|venmo|zelle|cover|take\s+care)|"
    r"\b(?:send|settle|square|sort|pay|mail|drop|get)\s+(?:it|that|this|them)\b[^.?!\n]{0,40}?\b(?:when|whenever|by|before|this|next|over|to\s+me|to\s+us)\b|"
    r"\bhave\s+(?:it|that|the\s+\w+)\s+ready\b|\b(?:i'd|i\s+would|we'd|we\s+would)\s+(?:like|love|appreciate)\s+(?:it|that|payment)\b|"
    r"\b(?:venmo|zelle|cash|check|cheque)\s+or\s+(?:venmo|zelle|cash|check|cheque)\b|\b(?:you|u)\s+(?:still\s+)?owe\b|\bwhenever\s+you\s+(?:get|have)\b|\bnever\s+(?:did\s+)?(?:send|sent|get|got)\s+you\b|"
    r"\b(?:cash|transfer|cheque|check|card)\s+or\s+(?:bank\s+)?(?:cash|transfer|cheque|check|card)\b|(?<![\w,.])[,.]*\d[\d,.]*\s+to\s+pay\b|(?<=[^\W\d])\d*[,.]+\d[\d,.]*\s+to\s+pay\b|\bsquare\s+(?:it|this|that|up)\b|\bpayment\s+on\s+delivery\b|\bmy\s+(?:usual\s+)?terms\b|\binto\s+(?:my|our)\s+account\b|"
    r"\bsame\s+as\s+(?:usual|ever|always|last\s+year)\b|"
    r"\bit'?s\s+the\s+rest\s+i'?m\s+after\b|\b(?:i'?m|we'?re|i\s+am|we\s+are)\s+(?:still\s+)?(?:after|waiting\s+(?:on|for))\b",
    re.IGNORECASE,
)
_MONEY_TASK = when_used(r"\b(?:pay\w*|paid|money|invoice|bill|refund|reimburs\w*|cheque|check|remit\w*|settle\w*|transfer|amount|balance|send)\b", re.IGNORECASE)
_NOTHING_WANTED = when_used(
    r"\b(?:contract|project|job)\s+(?:total|sum|price|value)\s+(?:of|is|stays|remains)\b|"  # what the work is worth, not a sum asked for
    r"\b(?:do\s+not|don['\u2019]t)\s+(?:need|have)\s+to\s+do\s+anything\b|\b(?:pay|paid)\s+by\s+direct\s+debit\b|\bauto-?pay\b|"
    r"\bno\s+(?:action|payment|reply)\s+(?:is\s+)?(?:needed|required|due)\b|\bnothing\s+(?:to\s+pay|is\s+due|due|for\s+you\s+to\s+do)\b|\bthank(?:s|\s+you)\s+for\s+(?:your|the)\s+(?:payment|order|purchase|donation|gift)\b|"
    r"\b(?:we(?:'ve|\s+have)?\s+received|has\s+been\s+(?:paid|received|charged|processed))\b|\bunsubscribe\b|\bpaid\s+in\s+full\b|\bwill\s+be\s+(?:debited|charged|collected|taken|deposited|credited)\b|\bwe(?:'ll|\s+will)\s+(?:pay|send|refund|credit)\b",
    re.IGNORECASE,
)


def _sum_named(text: str) -> str:
    """The sum, where the email says one; "sums of money" where it says several, so no wrong one is named."""
    marked = list(AMOUNT_RE.finditer(text))
    figures = list(dict.fromkeys(found.group(0).strip(" .,") for found in marked))
    spoken = [found.group(0) for found in _SPOKEN.finditer(text)
              if not found["run"] and not any(found.start() < other.end() and other.start() < found.end() for other in marked)]
    if len(figures) + len(spoken) > 1:
        return "sums of money"
    return (figures or spoken or [""])[0]


def line(actions: list[ActionItem], *, email_id: str, subject: str, own: str, category: DocumentType, flags: list[str],
         colleague: bool, created: str) -> list[ActionItem]:
    """``actions``, with a line to look at added where the email names a sum and asks about it and no task says a sum."""
    if colleague or category in {DocumentType.PAYMENT_INSTRUCTION_CHANGE, DocumentType.AP_INVOICE, DocumentType.CREDIT_MEMO,
                                 DocumentType.VENDOR_STATEMENT, DocumentType.REMITTANCE_ADVICE, DocumentType.BANK_STATEMENT, DocumentType.PAYROLL}:
        return actions
    if any(flag in flags for flag in ("fraud_risk", "carries_held_mail", "follows_held_mail", "bank_change_caution")):
        return actions
    # A task that says what to do already is the line; only "reply" or "read" (or nothing) leaves the money unsaid.
    # A task in the email's own words that says nothing of the money ("move the fig") leaves it unsaid too.
    if any(AMOUNT_RE.search(action.title) or (action.source not in {"reply", "missing_attachment", "not_read_rule"}
           and (action.source != "body" or _MONEY_TASK.search(action.title))) for action in actions):
        return actions
    text = in_figures(own or "")
    if mail_words.asks_when_paid(subject, text):
        return actions  # when they will be paid: a question to answer, and the reply says so
    said = _sum_named(text)
    if not said or _NOTHING_WANTED.search(text) or not _ASKS.search(text):
        return actions
    one = ActionItem(
        id=str(uuid.uuid4()), email_id=email_id, title=f"Look at this: it names {said} ({subject.strip()})"[:180],
        detail="It names a sum and asks you to do something about it. Open the email and check the amount.",
        due_date=None, priority=Importance.MEDIUM, status=ActionStatus.OPEN, source=SOURCE, created_at=created,
    )
    return [*actions, one]
