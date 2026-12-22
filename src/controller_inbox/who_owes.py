"""Who owes whom, and whether anything is still owed. An email with an invoice's number and an amount is a bill to pay only
when the reader owes that money and it isn't paid: not when the vendor writes that the check came, when a customer writes about
what they were billed, or when a statement ends at 0.00."""

from __future__ import annotations

import re

from controller_inbox.mail_words import _straight, sentences, unwrap

_REST = r"(?:[^.?!\n]|\.(?=\d))"
_PAY = r"(?:payments?|check|cheque|ach|wire|eft|transfer|deposit|remittance)"
_BILL = r"(?:invoices?|inv\b\.?|bill|account|balance|it|they|these|those|both|that|this|everything|all)"
_IF = re.compile(r"\b(?:if|once|until|unless|when|whether|as\s+soon\s+as|should\s+you|please\s+(?:pay|remit))\b|\?", re.IGNORECASE)
_NOT_YET = re.compile(r"\b(?:not|haven't|hasn't|isn't|wasn't|didn't|don't|never\s+(?!mind)|yet|still|unable|can't|cannot|couldn't|partial\w*|prior|previous|last\s+(?:month|invoice)|deposit\s+was)\b", re.IGNORECASE)
_NOTHING_OWED = re.compile(
    r"\bnothing\b" + _REST + r"{0,25}?\b(?:past\s+due|due|owed|owing|outstanding|open)\b|\bno\s+(?:balance|payment|amount|money)\s+(?:is\s+)?(?:now\s+)?(?:due|owed|owing|needed|required|outstanding|necessary)\b|"
    r"\b(?:account|balance|invoice|statement|it)\s+(?:(?:is|shows?|now|stands|sits|comes?|has|a|currently|at|to|up|you|are|all)\s+){1,5}(?:current|zero|\$?0\.00|paid\s+up|clear|square|caught\s+up)\b|"
    r"\b(?:a|your)\s+(?:zero|\$?0\.00)\s+balance\b|\bzero\s+balance\b|\b(?:marked|stamped)\s+(?:as\s+)?paid\b|\bpaid\s+in\s+full\b",
    re.IGNORECASE,
)
_WAS_PAID = re.compile(
    r"\b" + _PAY + r"\b" + _REST + r"{0,70}?\b(?:(?:was|were|has\s+been|have\s+been|is|been|just|finally)\s+(?:\w+\s+)?)?(?:posted|received|cleared|arrived|applied|credited|came\s+(?:in|through)|landed|hit)\b|"
    r"\b(?:received|got|found|have|see|located)\s+(?:your|the|that|both)\s+(?:\w+\s+){0,2}?" + _PAY + r"\b(?!\s+(?:request|link|form|terms))|"
    r"\b" + _BILL + r"\s*(?:[\w-]*\d[\w-]*(?:\s*(?:,|and|&)\s*[\w-]*\d[\w-]*)*\s+)?(?:is|are|was|were|has\s+been|have\s+been|shows?(?:\s+as)?)\s+(?:(?:now|both|all|already|been|fully)\s+){0,3}(?:paid|cleared|closed(?:\s+out)?|settled|zeroed)\b(?!\s+(?:by|on|with)\s+the\s+\d)|"
    r"\bapplied\s+(?:the\s+|that\s+|your\s+)?(?:credit|payment|check|it)\b|\b(?:credit|payment|it)\b" + _REST + r"{0,60}?\bapplied\s+to\s+(?:your\s+)?(?:invoice|account|the)\b|"
    r"\b(?:i|we|he|she|they)(?:'ve|\s+have|\s+had)?\s+(?:already\s+)?(?:put|paid|charged)\s+(?:for\s+)?(?:this|it|that|them|these)\b",
    re.IGNORECASE,
)
_TAKEN_BACK = re.compile(
    r"\b(?:never\s*mind|scratch\s+that|false\s+alarm)\b|\b(?:disregard|ignore)\s+(?:the|my|our|that|this|yesterday's|friday's|last|previous|it)\b|\b(?:sent|went\s+out)\s+(?:in|by)\s+(?:error|mistake)\b",
    re.IGNORECASE,
)
_WHAT_IS_OWED = re.compile(r"\b(?:balance(?:\s+(?:due|owed|owing|outstanding|now))?|(?:amount|total|payment)\s+(?:now\s+)?(?:due|owed|owing|outstanding|payable|past\s+due))\b", re.IGNORECASE)
_NOT_THIS_ONE = re.compile(r"\b(?:previous|prior|opening|beginning|starting|last|remaining\s+credit)\s+(?:\w+\s+)?$|^\s+(?:brought\s+)?forward\b", re.IGNORECASE)
_FIGURE = re.compile(r"(?<![\d/.,-])\d[\d,]{0,14}\.\d\d(?!\d)")


def ends_at_zero(text: str) -> bool:
    """Whether a bill or a statement comes to nothing: "BALANCE DUE $0.00", with no other sum due on it. The figure is the
    last one on the line, also where the page was read as a table ("BALANCE DUE | As of 09/20/2026: 0.00")."""
    zero = False
    for line in (text or "")[:60_000].split("\n"):
        said = _WHAT_IS_OWED.search(line)
        if not said or len(line) > 1000 or _NOT_THIS_ONE.search(line[: said.start()]) or _NOT_THIS_ONE.search(line[said.end() :]):
            continue
        figures = _FIGURE.findall(line, said.end())
        if figures and float(figures[-1].replace(",", "")) != 0:
            return False
        zero = zero or bool(figures)
    return zero


def _parts(subject: str, own: str) -> list[str]:
    return [part for part in sentences(f"{_straight(subject)}\n{_straight(unwrap(own))}")[:80] if len(part) <= 500]


# Another payment than this bill's: "we received your last payment", "payments received after the 25th will appear on your
# next invoice", "no payment is due on the credit portion".
_ANOTHER_PAYMENT = re.compile(
    r"\b(?:last|previous|prior|earlier|august|july|june|may|april|march|february|january|september|october|november|december)\s+(?:month's\s+)?" + _PAY + r"\b|"
    r"\breceived\s+(?:after|before|by|since)\b|\b(?:next|last|previous|prior)\s+(?:invoice|bill|statement|month|cycle)\b|\bportion\b",
    re.IGNORECASE,
)
# What still asks for the money, once "nothing past due" is out of the way.
_DEMANDS = re.compile(
    r"\b(?:please|kindly)\s+(?:pay|remit|send|mail|submit)\b|\b(?:past\s+due|overdue)\b|\b(?:amount|balance|total|payment|fee)\s+(?:now\s+)?(?:is\s+)?due\b|\b(?:is|are)\s+(?:now\s+)?due\b(?!\s+(?:to|for)\b)|\bremaining\s+balance\b|\bbalance\s+of\b|\bdue\s+(?:date|by|on|upon|in)\b|\bpay\s+(?:by|online|now|this)\b|\bremit\s+to\b|\bnet\s+\d\d\b|"
    r"\b(?:still|remains?)\s+(?:open|unpaid|outstanding|owed?|due)\b",
    re.IGNORECASE,
)


def settled(subject: str, own: str) -> bool:
    """Whether the sender writes that it is paid, cleared or taken back ("7601 and 7633 are both cleared", "never mind, I
    found your check"), and nothing in the email still asks for money."""
    parts = _parts("", own)
    said = [part for part in parts if not _IF.search(part) and not _ANOTHER_PAYMENT.search(part)
            and (_NOTHING_OWED.search(part) or _TAKEN_BACK.search(part) or (_WAS_PAID.search(part) and not _NOT_YET.search(part)))]
    if not said:
        return False
    return not any(_DEMANDS.search(_NOTHING_OWED.sub(" ", part)) and part not in said and not _IF.search(part.replace("please pay", "").replace("please remit", "")) for part in parts)


_BILLED_BY_US = re.compile(
    r"\byour\s+(?:pay(?:ment)?\s+app\w*|application\s+for\s+payment|draw(?:\s+request)?|requisition)\b|"
    r"\b(?:we|i|my\s+(?:wife|husband|office|boss))(?:'ve|\s+have)?\s+(?:just\s+|only\s+)?(?:got|received|have|opened)\s+(?:(?:the|your|a|this|an?)\s+)(?:[\w#.-]+\s+){0,2}?(?:bill|invoice)\b" + _REST + r"{0,80}|"
    r"\byou\s+(?:have\s+|had\s+|'ve\s+)?(?:billed|charged|invoiced)\s+(?:us|me|for)\b|\b(?:revised|corrected|amended|updated|new)\s+(?:invoice|bill|one)\b|"
    r"\b(?:on|from|with|against)\s+your\s+(?:[\w#.-]+\s+){0,2}?invoices?\b|\byour\s+(?:[\w#.-]+\s+){0,2}?invoices?\b",
    re.IGNORECASE,
)
_WONT_PAY_YET = re.compile(
    r"\b(?:can't|cannot|can\s+not|unable\s+to|won't|not\s+able\s+to|haven't)\s+(?:be\s+able\s+to\s+)?(?:release|pay|process|approve|issue|get\s+(?:it|this)\s+through|code|match)\b|\bbefore\s+(?:i|we)\s+(?:do|pay|can\s+pay|approve|release|process|send\s+payment)\b|"
    r"\b(?:happy|glad|ready)\s+to\s+pay\b|\bdoes(?:n't|\s+not)\s+(?:match|agree|tie)\b|\b(?:more|higher|less|lower|different)\s+than\b|\bour\s+agreement\b|\bwe\s+(?:have\s+(?:it|this)|show|agreed|only\s+(?:got|received|ordered))\b|"
    r"\b(?:send|get|need|issue|have)\s+(?:(?:me|us)\s+)?(?:a|the)\s+(?:revised|corrected|new|updated|amended)\s+(?:one|invoice|bill|copy)\b|\bdispute\b|\boverc?harged?\b|\bquestions?\s+(?:on|about)\b|\bwhat\s+(?:is|was)\s+(?:the|this)\b",
    re.IGNORECASE,
)
_WE_BILLED = re.compile(r"\binvoice\s+(?:went|was\s+sent|has\s+gone)\s+out\b|\b(?:has|have|did|hasn't|haven't)\s+(?:[A-Z][\w&'-]*\s+){1,4}(?:paid|pay)\b|\bour\s+(?:customer|client)\b" + _REST + r"{0,60}\b(?:owes?|paid|pay)\b")
_THEIR_BILL = re.compile(r"\b(?:our|my|this)\s+(?:[\w#.-]+\s+){0,2}?invoices?\b|\binvoices?\s+(?:\S+\s+)?(?:is\s+|are\s+)?(?:attached|enclosed)\b|\bplease\s+(?:pay|remit)\b|\bremit\s+(?:to|payment)\b|\bwe\s+(?:billed|invoiced)\b|\bterms\b", re.IGNORECASE)


# What a vendor offers at the foot of its own bill: "if you need a corrected invoice, call us", "questions about your invoice?".
_OFFER = re.compile(
    r"\b(?:if|should|when|in\s+case)\s+(?:you\s+(?:have|had|need|want|wish|require|believe|feel|think|see|find|notice|are|do|don't|did|didn't|would\s+like|received?|got)|your|there|this|any(?:thing)?)\b|"
    r"^\W*(?:(?:for|with)\s+)?(?:any\s+|other\s+|billing\s+)*(?:questions?|concerns?|inquir(?:y|ies)|help|disputes?)\b|"
    r"\b(?:feel\s+free|happy|glad|contact|call|email|e-mail|reach|write|reply|here)\b" + _REST + r"{0,60}?\b(?:any|with|answer|for|have)\s+(?:\w+\s+){0,2}?(?:questions?|concerns?)\b",
    re.IGNORECASE,
)
# "Amount due: $945.00" on a line of its own is a bill's.
_STATES_A_SUM = re.compile(r"^[^\S\n]*(?:total\s+)?(?:amount|balance|total)\s+(?:now\s+)?due\b[^\S\n]*[:$|]", re.IGNORECASE | re.MULTILINE)


def owed_to_you(subject: str, own: str, *, colleague: bool = False) -> bool:
    """Whether the money is owed to the reader's company: a customer who holds back a payment, questions what they were billed
    or wants the invoice corrected, or a colleague after a customer's payment."""
    if _STATES_A_SUM.search(_straight(own)):
        return False
    text = "\n".join(part for part in sentences(f"{_straight(subject)}\n{_straight(unwrap(own))}") if not _OFFER.search(part[:500]))
    if _WE_BILLED.search(text) and not _THEIR_BILL.search(text):
        return True
    return not colleague and bool(_BILLED_BY_US.search(text) and _WONT_PAY_YET.search(text)) and not _THEIR_BILL.search(text)


_NAMED = re.compile(r"\binv(?:oice)?s?\b\.?\s*(?:no\.?\s*|number\s*|#\s*)?[a-z]{0,4}-?\d[\w-]*|^\W*[a-z]{0,4}-?\d{3,}\b[^\n]{0,60}\$", re.IGNORECASE | re.MULTILINE)
_SUM = re.compile(r"(?:[$€£]\s?|\bUSD\s?)\d|(?<![\d/.,-])\d[\d,]*\.\d\d(?!\d)")
_LATE = re.compile(r"\b(?:past\s+due|overdue|unpaid|days\s+(?:late|past)|(?:still|remains?)\s+(?:open|outstanding|unpaid|due))\b", re.IGNORECASE)


def demands_a_late_bill(subject: str, own: str) -> bool:
    """Whether a vendor writes that a bill it names, with its sum, is late: "Invoice 7719 is 24 days past due, please remit
    $386.00". When no other email brings that invoice, this one is all there is of it."""
    text = f"{_straight(subject)}\n{_straight(unwrap(own))}"
    late = any(_LATE.search(part) and not re.search(r"\b(?:nothing|no|not|none|if)\b", part[:200], re.IGNORECASE) for part in sentences(text)[:60])
    return late and bool(_NAMED.search(text) and _SUM.search(text)) and not owed_to_you(subject, own) and not settled(subject, own)
