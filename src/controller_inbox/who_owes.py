"""Who owes whom, and whether anything is still owed. An email with an invoice's number and an amount is a bill to pay only
when the reader owes that money and it isn't paid: not when the vendor writes that the check came, when a customer writes about
what they were billed, or when a statement ends at 0.00."""

from __future__ import annotations

import re
from datetime import date, timedelta

from controller_inbox.mail_words import _A_DAY, _DAY_SAID, _straight, asks_approval, leans_on_you, open_question, requests, sentences, states_a_bill, unwrap
from controller_inbox.patterns import plain_letters, when_used

_REST = r"(?:[^.?!\n]|\.(?=\d))"
_PAY = r"(?:payments?|check|cheque|ach|wire|eft|transfer|deposit|remittance)"
_BILL = r"(?:invoices?|inv\b\.?|bill|account|balance|it|they|these|those|both|that|this|everything|all)"
_IF = when_used(r"\b(?:if|once|until|unless|when|whether|as\s+soon\s+as|should\s+you|please\s+(?:pay|remit))\b|\?", re.IGNORECASE)
_NOT_YET = when_used(r"\b(?:not|haven't|hasn't|isn't|wasn't|didn't|don't|never\s+(?!mind)|yet|still|unable|can't|cannot|couldn't|must|(?:has|have|needs?)\s+to|partial\w*|prior|previous|last\s+(?:month|invoice)|deposit\s+was)\b", re.IGNORECASE)
_NOTHING_OWED = when_used(
    r"\bnothing\b" + _REST + r"{0,25}?\b(?:past\s+due|due|owed|owing|outstanding|open)\b|\bno\s+(?:balance|payment|amount|money)\s+(?:is\s+)?(?:now\s+)?(?:due|owed|owing|needed|required|outstanding|necessary)\b|"
    r"\b(?:account|balance|invoice|statement|it)\s+(?:(?:is|shows?|now|stands|sits|comes?|has|a|currently|at|to|up|you|are|all)\s+){1,5}(?:current|zero|\$?0\.00|paid\s+up|clear|square|caught\s+up)\b|"
    r"\b(?:a|your)\s+(?:zero|\$?0\.00)\s+balance\b|\bzero\s+balance\b|\b(?:marked|stamped)\s+(?:as\s+)?paid\b|\bpaid\s+in\s+full\b",
    re.IGNORECASE,
)
_WAS_PAID = when_used(
    r"\b" + _PAY + r"\b" + _REST + r"{0,70}?\b(?:(?:was|were|has\s+been|have\s+been|is|been|just|finally)\s+(?:\w+\s+)?)?(?:posted|received|cleared|arrived|applied|credited|came\s+(?:in|through)|landed|hit)\b|"
    r"\b(?:received|got|found|have|see|located)\s+(?:your|the|that|both)\s+(?:\w+\s+){0,2}?" + _PAY + r"\b(?!\s+(?:request|link|form|terms))|"
    r"\b" + _BILL + r"\s*(?:[\w-]*\d[\w-]*(?:\s*(?:,|and|&)\s*[\w-]*\d[\w-]*)*\s+)?(?:is|are|was|were|has\s+been|have\s+been|shows?(?:\s+as)?)\s+(?:(?:now|both|all|already|been|fully)\s+){0,3}(?:paid|cleared|closed(?:\s+out)?|settled|zeroed)\b(?!\s+(?:by|on|with)\s+the\s+\d)|"
    r"\bapplied\s+(?:the\s+|that\s+|your\s+)?(?:credit|payment|check|it)\b|\b(?:credit|payment|it)\b" + _REST + r"{0,60}?\bapplied\s+to\s+(?:your\s+)?(?:invoice|account|the)\b|"
    r"\b(?:i|we|he|she|they)(?:'ve|\s+have|\s+had)?\s+(?:already\s+)?(?:put|paid|charged)\s+(?:for\s+)?(?:this|it|that|them|these)\b",
    re.IGNORECASE,
)
_TAKEN_BACK = when_used(
    r"\b(?:never\s*mind|scratch\s+that|false\s+alarm)\b|\b(?:disregard|ignore)\s+(?:the|my|our|that|this|yesterday's|friday's|last|previous|it)\b|\b(?:sent|went\s+out)\s+(?:in|by)\s+(?:error|mistake)\b",
    re.IGNORECASE,
)
_WHAT_IS_OWED = when_used(r"\b(?:balance(?:\s+(?:due|owed|owing|outstanding|now))?|(?:amount|total|payment)\s+(?:now\s+)?(?:due|owed|owing|outstanding|payable|past\s+due))\b", re.IGNORECASE)
_NOT_THIS_ONE = when_used(r"\b(?:previous|prior|opening|beginning|starting|last|remaining\s+credit|trust|escrow|retainer|iolta)\s+(?:\w+\s+)?$|^\s+(?:brought\s+)?forward\b", re.IGNORECASE)
_FIGURE = when_used(r"(?<![\d/.,-])\d[\d,]{0,14}\.\d\d(?!\d)")


# What may stand before "balance due" or "amount due" where the sum is what the whole bill comes to ("Your current total
# balance due"). Any other word says it is only a part of it ("Tax amount due", "Retainage balance due", "Credit balance").
_OF_THE_WHOLE = frozenset("total current net new remaining outstanding unpaid open closing ending final account invoice now statement customer".split())
_SAID_TO_YOU = frozenset("your the a an this and is shows show of now has have with".split())
_WORDS_END = when_used(r"[|:;.!?()\[\]]|\d|\s[-\u2013\u2014]\s")


def about_the_whole(before: str, after: str = "") -> bool:
    """Whether a sum said to be due is the whole bill's: ``before`` is what stands on its line in front of "amount due" or
    "balance", ``after`` what follows those words."""
    if re.match(r"(?i)\s*(?:on|for|from)\s+(?!\d)", after):
        return False
    words = re.findall(r"[a-z'\u2019]+", _WORDS_END.split(before[-200:])[-1].lower())
    while words and words[-1] in _OF_THE_WHOLE:
        words.pop()
    return not words or words[-1] in _SAID_TO_YOU


# A sum said to be due, with its figure straight after it.
_DUE_SUM = when_used(
    r"\b(?:amount|balance|total)\s+(?:now\s+)?due\s*[:|\-]?\s*(?P<minus>[-\u2212(])?\s*(?:US\$|CA\$|[$\u20ac\u00a3]|USD|CAD|EUR|GBP)?\s*(?P<figure>\d[\d,]{0,15}[.,]\d\d)(?!\d)", re.IGNORECASE)


def says_nothing_due(text: str) -> bool:
    """Whether a bill says that nothing is due: the last sum it gives as due for the whole bill is 0.00. A zero for a part
    of it (tax, a late fee, an earlier balance) says nothing about the bill."""
    nothing = False
    for found in _DUE_SUM.finditer(text or ""):
        before = text[text.rfind("\n", 0, found.start()) + 1 : found.start()]
        if about_the_whole(before):
            nothing = not found["minus"] and not found["figure"].strip("0.,")
    return nothing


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
        zero = zero or (bool(figures) and about_the_whole(line[: said.start()], line[said.end() :]))
    return zero


_BUCKET = when_used(r"\bcurrent\b|\b\d{1,3}\s?-\s?\d{2,3}\b|\b(?:over|past)\s?\d{2,3}\b|\b\d{2,3}\s?\+", re.IGNORECASE)
_AGED_SUM = when_used(r"(?P<minus>[-(\u2212]\s?)?\$?\s?(?P<sum>\d[\d,]{0,14}(?:\.\d{1,2})?)(?P<after>\s?(?:-|CR\b))?", re.IGNORECASE)


def nothing_open_by_age(text: str) -> bool:
    """Whether the ages at the foot of a statement ("Current | 1-30 | 31-60 | Over 60 | Total") are all zero or a credit:
    there is nothing to pay on it. Only when a figure stands under every one of them."""
    lines = [line for line in (text or "")[:60_000].split("\n") if line.strip()]
    nothing = False
    for head, under in zip(lines, lines[1:]):
        if len(head) > 600 or len(under) > 600 or not re.search(r"\bcurrent\b", head, re.IGNORECASE):
            continue
        ages = len(_BUCKET.findall(re.sub(r"\d{1,2}/\d{1,2}/\d{2,4}", " ", head)))
        if ages < 3:
            continue
        figures = " ".join(cell.rpartition(":")[2] for cell in under.split("|"))
        found = list(_AGED_SUM.finditer(figures))
        if len(found) < ages or re.search(r"[a-z]", _AGED_SUM.sub(" ", figures).replace("not listed", " "), re.IGNORECASE):
            continue
        if any(float(one.group("sum").replace(",", "")) and not (one.group("minus") or one.group("after")) for one in found):
            return False
        nothing = True
    return nothing


# "I already ticked it to AP", "checked against the ledger, all three are in".
_CHECKED = when_used(
    r"\b(?:already|i(?:'ve|\s+have)?|we(?:'ve|\s+have)?|been|is|are|it's|and)\s+(?:(?:already|just|all)\s+)?(?:ticked|checked|reconciled|matched|tied|agreed|compared|went\s+through|gone\s+through)\b" + _REST
    + r"{0,60}?\b(?:a/?p|ledger|books|system|quickbooks|invoices|statement|ours?|off)\b|\balready\s+(?:ticked|checked|reconciled|matched|tied)\b|\b(?:ties|agrees|matches)\s+(?:out\b|to\s+(?:a/?p|the\s+ledger|our)|with\s+(?:a/?p|the\s+ledger|our))", re.IGNORECASE)
_NOT_CHECKED = when_used(r"\b(?:owed?|owing|pay|due|not|never|but|except|until|if|once|when|before|only|missing|short|off\s+by|some|half|most|can\s+you|please|still|need\w*)\b|n't\b|\?", re.IGNORECASE)


def checked_by_a_colleague(own: str) -> bool:
    """Whether a colleague who passes on a statement has checked it already, and found nothing."""
    parts = _parts("", own)
    return any(_CHECKED.search(part) for part in parts) and not any(_NOT_CHECKED.search(part) for part in parts)


def _parts(subject: str, own: str) -> list[str]:
    return [part for part in sentences(f"{_straight(subject)}\n{_straight(unwrap(own))}")[:80] if len(part) <= 500]


# Another payment than this bill's: "we received your last payment", "payments received after the 25th will appear on your
# next invoice", "no payment is due on the credit portion".
_ANOTHER_PAYMENT = when_used(
    r"\b(?:last|previous|prior|earlier|august|july|june|may|april|march|february|january|september|october|november|december)\s+(?:month's\s+)?" + _PAY + r"\b|"
    r"\breceived\s+(?:after|before|by|since)\b|\b(?:next|last|previous|prior)\s+(?:invoice|bill|statement|month|cycle)\b|\bportion\b",
    re.IGNORECASE,
)
# What still asks for the money, once "nothing past due" is out of the way.
_DEMANDS = when_used(
    r"\b(?:please|kindly)\s+(?:pay|remit|send|mail|submit)\b|\b(?:past\s+due|overdue)\b|\b(?:amount|balance|total|payment|fee)\s+(?:now\s+)?(?:is\s+)?due\b|\b(?:is|are)\s+(?:now\s+)?due\b(?!\s+(?:to|for)\b)|\bremaining\s+balance\b|\bbalance\s+of\b|\bdue\s+(?:date|by|on|upon|in)\b|\bpay\s+(?:by|online|now|this)\b|\bremit\s+to\b|\bnet\s+\d\d\b|"
    r"\b(?:still|remains?)\s+(?:open|unpaid|outstanding|owed?|due)\b",
    re.IGNORECASE,
)


# "HP-100 should be paid", "I will confirm it is paid on Friday", "it is paid Friday": not paid yet, or not known to be.
_WILL_SEE = when_used(r"(?:\bwill|'ll|\bgoing\s+to)\s+(?:\w+\s+){0,2}?(?:confirm|check|verify|see|make\s+sure|ensure|let\s+(?:you|me|us)\s+know)\b|\b(?:make\s+sure|ensure|so\s+that|to\s+see\s+that)\b", re.IGNORECASE)
_AHEAD = when_used(r"(?:\b(?:will|shall|should|would|may|might|must|expect\w*|plan\w*|hop(?:e|es|ing)|needs?\s+to|ha(?:s|ve)\s+to|going\s+to|before|after)\b|'ll\b)", re.IGNORECASE)
_PAST_PAID = when_used(r"\b(?:was|were|has\s+been|have\s+been)\b", re.IGNORECASE)
_DAY_AHEAD = when_used(
    r"^\W*(?:(?:on|this|next|by|come)\s+){0,2}(?:(?:mon|tues|wednes|thurs|fri|satur|sun)day\b|tomorrow\b|(?:next\s+)?week\b|(?:jan|feb|mar|apr|may|june?|july?|aug|sep|oct|nov|dec)[a-z]*\.?\s+\d|the\s+\d{1,2}(?:st|nd|rd|th)\b|\d{1,2}/\d{1,2})",
    re.IGNORECASE,
)
_NOW_PAID = when_used(r"\b(?:is|are|gets?|be)\b" + _REST + r"{0,30}?\b(?:paid|cleared|closed|settled)\b", re.IGNORECASE)


def still_to_come(part: str, said: re.Match[str]) -> bool:
    """Whether the words that would say it is paid only say that it will be, should be or is to be checked."""
    before = re.split(r"[;:]|,\s+(?:and|but)\s+", part[: said.start()])[-1]
    if _WILL_SEE.search(before):
        return True
    words = said.group(0)
    if _PAST_PAID.search(words):
        return bool(re.search(r"\b(?:will|should|would|may|might|must)\s*$|\b(?:will|should|would|may|might|must)\s+have\b", part[: said.end()], re.IGNORECASE))
    if _AHEAD.search(before) or _AHEAD.search(words):
        return True
    return bool(_NOW_PAID.search(words) and _DAY_AHEAD.search(part[said.end() :]))


def _says_it_was_paid(part: str) -> bool:
    return any(not still_to_come(part, said) for said in _WAS_PAID.finditer(part))


def settled(subject: str, own: str) -> bool:
    """Whether the sender writes that it is paid, cleared or taken back ("7601 and 7633 are both cleared", "never mind, I
    found your check"), and nothing in the email still asks for money."""
    parts = _parts("", own)
    said = [part for part in parts if not _IF.search(part) and not _ANOTHER_PAYMENT.search(part)
            and (_NOTHING_OWED.search(part) or _TAKEN_BACK.search(part) or (_says_it_was_paid(part) and not _NOT_YET.search(part)))]
    if not said:
        return False
    return not any(_DEMANDS.search(_NOTHING_OWED.sub(" ", part)) and part not in said and not _IF.search(part.replace("please pay", "").replace("please remit", "")) for part in parts)


def asks_for_money(own: str) -> bool:
    """Whether the words still ask for payment or name a sum as due."""
    return bool(_DEMANDS.search(_NOTHING_OWED.sub(" ", own)))


_BILLED_BY_US = when_used(
    r"\byour\s+(?:pay(?:ment)?\s+app\w*|application\s+for\s+payment|draw(?:\s+request)?|requisition)\b|"
    r"\b(?:we|i|my\s+(?:wife|husband|office|boss))(?:'ve|\s+have)?\s+(?:just\s+|only\s+)?(?:got|received|have|opened)\s+(?:(?:the|your|a|this|an?)\s+)(?:[\w#.-]+\s+){0,2}?(?:bill|invoice)\b" + _REST + r"{0,80}|"
    r"\byou\s+(?:have\s+|had\s+|'ve\s+)?(?:billed|charged|invoiced)\s+(?:us|me|for)\b|"
    r"\b(?:we|i)(?:'ve|\s+have)?\s+(?:were|was|been|got)\s+(?:\w+\s+)?(?:billed|charged|invoiced)\b|\b(?:revised|corrected|amended|updated|new)\s+(?:invoice|bill|one)\b|"
    r"\b(?:on|from|with|against)\s+your\s+(?:[\w#.-]+\s+){0,2}?invoices?\b|\byour\s+(?:[\w#.-]+\s+){0,2}?invoices?\b",
    re.IGNORECASE,
)
_WONT_PAY_YET = when_used(
    r"\b(?:can't|cannot|can\s+not|unable\s+to|won't|not\s+able\s+to|haven't)\s+(?:be\s+able\s+to\s+)?(?:release|pay|process|approve|issue|get\s+(?:it|this)\s+through|code|match)\b|\bbefore\s+(?:i|we)\s+(?:do|pay|can\s+pay|approve|release|process|send\s+payment)\b|"
    r"\b(?:happy|glad|(?<!invoice\sis\s)(?<!bill\sis\s)ready)\s+to\s+pay\b|\bdoes(?:n't|\s+not)\s+(?:match|agree|tie)\b|\b(?:more|higher|less|lower|different)\s+than\b|\bour\s+agreement\b|\bwe\s+(?:have\s+(?:it|this)|show|agreed|only\s+(?:got|received|ordered))\b|"
    r"\b(?:send|get|need|issue|have)\s+(?:(?:me|us)\s+)?(?:a|the)\s+(?:revised|corrected|new|updated|amended)\s+(?:one|invoice|bill|copy)\b|\bdispute\b|\boverc?harged?\b|\bquestions?\s+(?:on|about)\b|\bwhat\s+(?:is|was)\s+(?:the|this)\b|"
    # "Could you reissue it with PO 7781 so we can pay it": their number goes on your invoice.
    r"\bso\s+(?:that\s+)?we\s+can\s+pay\s+(?:it|this|them)\b|(?:\b(?:can|could|would|will)\s+you|\bplease|\bkindly)\s+(?:please\s+)?re-?(?:issue|send)\b" + _REST + r"{0,60}?\bwith\s+(?:our|the|a|this)?\s*(?:po\b|p\.o\.|purchase\s+order)",
    re.IGNORECASE,
)
_WE_BILLED = when_used(r"\binvoice\s+(?:went|was\s+sent|has\s+gone)\s+out\b|\b(?:has|have|did|hasn't|haven't)\s+(?:[A-Z][\w&'-]*\s+){1,4}(?:paid|pay)\b|\bour\s+(?:customer|client)\b" + _REST + r"{0,60}\b(?:owes?|paid|pay)\b")
# "Payment is due to us by October 7", said by a colleague; "we're paying 2026-081 on Friday", by a customer.
_DUE_TO_US = when_used(r"\b(?:due|owed|payable)\s+to\s+us\b", re.IGNORECASE)
_PAYS_OURS = when_used(r"\bwe(?:'re|\s+are)\s+paying\s+(?:your\s+)?(?:(?:invoice|inv|bill)\b\.?\s*)?(?:no\.?\s*|\#\s*)?[a-z]{0,4}-?\d[\d-]{2,}\b", re.IGNORECASE)
_THEIR_BILL = when_used(r"\b(?:our|my|this)\s+(?:[\w#.-]+\s+){0,2}?invoices?\b|\binvoices?\s+(?:\S+\s+)?(?:is\s+|are\s+)?(?:attached|enclosed)\b|\bplease\s+(?:pay|remit)\b|\bremit\s+(?:to|payment)\b|\bwe\s+(?:billed|invoiced)\b|\bterms\b", re.IGNORECASE)


# What a vendor offers at the foot of its own bill: "if you need a corrected invoice, call us", "questions about your invoice?".
_OFFER = when_used(
    r"\b(?:if|should|when|in\s+case)\s+(?:you\s+(?:have|had|need|want|wish|require|believe|feel|think|see|find|notice|are|do|don't|did|didn't|would\s+like|received?|got)|your|there|this|any(?:thing)?)\b|"
    r"^\W*(?:(?:for|with)\s+)?(?:any\s+|other\s+|billing\s+)*(?:questions?|concerns?|inquir(?:y|ies)|help|disputes?)\b|"
    r"\b(?:feel\s+free|happy|glad|contact|call|email|e-mail|reach|write|reply|here)\b" + _REST + r"{0,60}?\b(?:any|with|answer|for|have)\s+(?:\w+\s+){0,2}?(?:questions?|concerns?)\b",
    re.IGNORECASE,
)
# "Amount due: $945.00" on a line of its own is a bill's.
_STATES_A_SUM = when_used(r"^[^\S\n]*(?:total\s+)?(?:amount|balance|total)\s+(?:now\s+)?due\b[^\S\n]*[:$|]", re.IGNORECASE | re.MULTILINE)


def due_to_us(own: str) -> bool:
    """Whether the writer's company is owed the money, in its own words."""
    return bool(_DUE_TO_US.search(_straight(own)))


# A customer: "we've sent payment of $5,000 for your invoice 2001". Money wired "to your account" may be a loan, so it says nothing;
# nor does one "scheduled" or "processed", as a vendor says of a sum it will draw itself.
_PAID_YOURS = when_used(
    r"\b(?:we|i)(?:'ve|\s+have)?\s+(?:(?:just|now|already)\s+)?(?:sent|wired|released|issued|mailed|made|remitted)\s+"
    r"(?:(?:a|the|your)\s+)?(?:payment|check|cheque|ach|wire|transfer|remittance)(?:\s+(?:of|for)\s+\$[\d,.]+)?\s+(?:for|on|of|against|toward)\s+your\s+(?:invoice|inv)\b|"
    r"\b(?:payment|check|cheque|ach|wire|transfer)\s+(?:for|on|of)\s+your\s+(?:invoice|inv)\b(?:[^.!?\n]|\.(?=\d)){0,60}?\b(?:has\s+been|was)\s+(?:sent|issued|released|made|mailed)\b",
    re.IGNORECASE,
)


# They paid it for you, or want it repaid: "we paid your invoice from the county, please reimburse us". That is a bill.
_PAID_FOR_YOU = when_used(
    r"\breimburs\w*|\brepay\w*|\brefund\s+(?:us|me)\b|\byou\s+(?:still\s+)?owe\s+(?:us|me)\b|\bwill\s+be\s+(?:drafted|drawn|debited|charged|withdrawn)\b|\bsettle\s+(?:up\s+)?with\s+(?:us|me)\b|\bon\s+your\s+behalf\b|\b(?:pay|send|paid)\s+(?:us|me)\s+back\b|"
    # "... to the county for you": not "the remittance is attached for you".
    r"\b(?:paid|payment)\b[^!?\n]{0,80}?(?<!attached)(?<!enclosed)\s+for\s+you\b(?!\s+to\b)|"
    r"\byour\s+(?:invoice|inv)\s+from\s+(?:the\s+)?(?!(?:\d|last\b|jan|feb|mar|apr|may|june?\b|july?\b|aug|sep|oct|nov|dec))[a-z]",
    re.IGNORECASE,
)


_A_SUM = when_used(r"\$\s?\d|(?<![\d.,/-])\d[\d,]{0,12}\.\d\d(?!\d)")


def pays_your_invoice(subject: str, own: str) -> bool:
    """Whether the writer says they have paid, or are paying, an invoice of the reader's company."""
    parts = _parts(subject, own)
    if any(_DEMANDS.search(part) or _LATE.search(part) or _PAID_FOR_YOU.search(part) for part in parts):
        return False
    # A sum in any other sentence may be a bill of the writer's own: "We paid your invoice 12. Here's ours: $5,400, due 10/15".
    said = [bool(_PAID_YOURS.search(part) and not _NOT_SENT.search(part)) for part in parts]
    return any(said) and not any(_A_SUM.search(part) for part, paid in zip(parts, said, strict=True) if not paid)


# A note over a forwarded bill that says only that it is paid: "Already paid this yesterday, just FYI."
_NOTE_PAID = when_used(
    r"^\W*(?:fyi\b[\s,:-]*)?(?:(?:i|we)(?:'ve|\s+have)?\s+)?(?:(?:already\s+)?paid(?:\s+(?:this|it|that)(?:\s+one)?)?"
    r"(?:\s+(?:already|yesterday|today|this\s+morning|last\s+week|(?:on\s+)?(?:mon|tues|wednes|thurs|fri)day|(?:by|with)\s+(?:(?:the|my|our)\s+)?(?:company\s+)?(?:card|check|cheque|ach)))*"
    r"|(?:sent|mailed)\s+(?:the|a|their)\s+(?:check|payment)\s+for\s+(?:this|it|that)(?:\s+one)?(?:\s+(?:yesterday|today|this\s+morning))?"
    r"|took\s+care\s+of\s+(?:this|it|that)(?:\s+one)?\s+already,?\s+paid\s+(?:by|with)\s+(?:card|check|cheque|ach))"
    r"(?:[\s,-]+(?:(?:just\s+)?fyi|for\s+your\s+records|(?:please\s+)?file(?:\s+it)?))?[\s.!]*$",
    re.IGNORECASE,
)
# What may stand beside it: a thank-you, or the writer's own name under it. Any other word may say the payment failed
# ("Declined.", "Bounced."), and then the bill stays.
_NOTE_BESIDE = when_used(
    r"^\W*(?:just\s+)?(?:fyi|for\s+your\s+records|please\s+file(?:\s+(?:it|this))?|thanks?|thank\s+you|no\s+action\s+needed|(?:best|kind)\s+regards|best|regards|cheers)[\s.!,]*$",
    re.IGNORECASE,
)
_SIGNS_OFF = when_used(r"^\W*(?:(?:thanks?|thank\s+you|best\s+regards|kind\s+regards|best|regards|cheers)\b[\s,!.-]*)?", re.IGNORECASE)


def note_says_paid(subject: str, own: str, writer: str = "") -> bool:
    """Whether what is written over a forwarded email says that it is paid, and nothing else. ``writer``: the sender's name."""
    if not re.match(r"\s*(?:fw|fwd)\s*:", subject or "", re.IGNORECASE):
        return False
    names = set(re.findall(r"[^\W\d_]{2,}", (writer or "").lower()))

    def signed(part: str) -> bool:
        words = re.findall(r"[^\W\d_]+", _SIGNS_OFF.sub("", part).lower())
        return bool(words) and set(words) <= names

    parts = [part.strip() for part in sentences(_straight(own))]
    if len(parts) > 6 or not any(_NOTE_PAID.search(part) for part in parts):
        return False
    return all(_NOTE_PAID.search(part) or _NOTE_BESIDE.search(part) or signed(part) for part in parts)


def owed_to_you(subject: str, own: str, *, colleague: bool = False) -> bool:
    """Whether the money is owed to the reader's company: a customer who holds back a payment, questions what they were billed
    or wants the invoice corrected, or a colleague after a customer's payment."""
    if _STATES_A_SUM.search(_straight(own)):
        return False
    text = "\n".join(part for part in sentences(f"{_straight(subject)}\n{_straight(unwrap(own))}") if not _OFFER.search(part[:500]))
    if _WE_BILLED.search(text) and not _THEIR_BILL.search(text):
        return True
    if (_DUE_TO_US if colleague else _PAYS_OURS).search(text) or not colleague and pays_your_invoice(subject, own):
        return True
    return not colleague and bool(_BILLED_BY_US.search(text) and _WONT_PAY_YET.search(text)) and not _THEIR_BILL.search(text)


_NAMED = when_used(r"\binv(?:oice)?s?\b\.?\s*(?:no\.?\s*|number\s*|#\s*)?[a-z]{0,4}-?\d[\w-]*|^\W{0,200}[a-z]{0,4}-?\d{3,}\b[^\n]{0,60}\$", re.IGNORECASE | re.MULTILINE)
_SUM = when_used(r"(?:[$€£]\s?|\bUSD\s?)\d|(?<![\d/.,-])\d[\d,]*\.\d\d(?!\d)")
_LATE = when_used(r"\b(?:past\s+due|overdue|unpaid|days\s+(?:late|past)|(?:still|remains?)\s+(?:open|outstanding|unpaid|due))\b", re.IGNORECASE)


def demands_a_late_bill(subject: str, own: str) -> bool:
    """Whether a vendor writes that a bill it names, with its sum, is late: "Invoice 7719 is 24 days past due, please remit
    $386.00". When no other email brings that invoice, this one is all there is of it."""
    # A reply's subject is that of the thread: "RE: Past due invoice" over "the check went out" is our own reminder.
    subject = "" if re.match(r"\s*re\s*:", subject or "", re.IGNORECASE) and sends_you_money("", own) else subject
    text = f"{_straight(subject)}\n{_straight(unwrap(own))}"
    late = any(_LATE.search(part) and not re.search(r"\b(?:nothing|no|not|none|if)\b", part[:200], re.IGNORECASE) for part in sentences(text)[:60])
    return late and bool(_NAMED.search(text) and _SUM.search(text)) and not owed_to_you(subject, own) and not settled(subject, own)


# Money that comes to the reader -----------------------------------------------------------------------------------------------

_PAYMENT = r"(?:payment|check|cheque|ach|wire|eft|transfer|remittance|payout)"
_WENT_OUT = r"(?:mailed|sent|issued|released|initiated|transmitted|remitted|disbursed|wired|overnighted|in\s+the\s+mail|on\s+(?:its|the)\s+way|out\b(?!\s+of))"
_IT_WENT_OUT = when_used(
    r"\b" + _PAYMENT + r"\b(?:\s+(?:no\.?\s*|number\s+|#\s*)?[a-z]{0,3}\d[\w-]{0,15})?" + _REST + r"{0,40}?\b(?:went|was|were|is|has\s+been|have\s+been|got)\s+(?:(?:just|now|already|finally)\s+)?" + _WENT_OUT + r"|"
    # "We released payment of $42,500 for pay application 4", not "we released payment to Acme".
    r"\b(?:i|we)(?:'ve|\s+have)?\s+(?:(?:just|now|already)\s+)?(?:released|issued)\s+(?:(?:the|your|a)\s+)?" + _PAYMENT + r"\b(?!\s+(?:to|on\s+hold)\b)|"
    r"\bpayout\s+(?:sent|issued|on\s+(?:its|the)\s+way)\b",
    re.IGNORECASE,
)
# "Paid this morning, should be with you tomorrow."
_I_PAID = when_used(r"(?:^\W*(?:[a-z]+,\s*)?(?:all\s+|just\s+)?|\b(?:i|we)(?:'ve|\s+have)?\s+(?:just\s+)?)paid\b", re.IGNORECASE)
_WILL_ARRIVE = when_used(r"\b(?:should|will|'ll)\s+(?:be\s+with|reach|arrive|land|hit|see\s+(?:it|the)|have\s+(?:it|the)|get\s+(?:it|the))\b", re.IGNORECASE)
_ITS_ADVICE = when_used(r"\b(?:payment|remittance|eft|ach)\s+(?:remittance\s+)?advice\b", re.IGNORECASE)
_NOT_SENT = when_used(r"\b(?:no|not|never|if|unless|once|until|when|whether|wrong|returned|bounced|came\s+back|haven't|hasn't|wasn't|you\s+(?:said|told|wrote|mentioned)|partial|your\s+(?:(?:outgoing|recent|last|online|bill)\s+)?(?:check|cheque|payment|ach|wire|eft|transfer)|from\s+your|(?:to|with)\s+our)\b|n't\b|\?", re.IGNORECASE)


def sends_you_money(subject: str, own: str) -> bool:
    """Whether the sender's payment to the reader is on its way or made: "a payment has been issued to ...", "check 7731 was
    mailed on Monday", "paid this morning, should be with you tomorrow". Not a vendor's who still waits for one."""
    parts = _parts(subject if not re.match(r"\s*re\s*:", subject or "", re.IGNORECASE) else "", own)
    if any(_DEMANDS.search(part) or _LATE.search(part) for part in parts):
        return False
    said = [part for part in parts if not _NOT_SENT.search(part)]
    if any(_IT_WENT_OUT.search(part) for part in said) or any(_I_PAID.search(part) and _WILL_ARRIVE.search(part) for part in said):
        return True
    return bool(parts and _ITS_ADVICE.search(subject or "") and _SUM.search(own) and not re.search(r"\bplease\b|\?", own, re.IGNORECASE))


# Not "payment date", which is the day they paid.
_ARRIVES = when_used(r"\b(?:settlement|value|deposit|effective|expected|arrival)\s+date\b[\s:|]*(?P<day>[^\n]{6,20})", re.IGNORECASE)


def arrives_later(own: str, *, as_of: date) -> bool:
    """Whether an announced payment is still to come, by the day it settles on or in words ("should be with you by Friday"):
    there is no cash to apply before it."""
    if sends_you_money("", own) and any(_WILL_ARRIVE.search(part) and not _NOT_SENT.search(part) for part in _parts("", own)):
        return True
    return any(day > as_of.isoformat() for match in _ARRIVES.finditer((own or "")[:60_000]) if (day := _day_in(match.group("day"), as_of)))


def _day_in(words: str, as_of: date) -> str:
    from controller_inbox.extract import parse_due_date

    match = _A_DAY.search(words)
    return (parse_due_date(match.group(0), as_of=as_of) or "") if match else ""


# An invoice they want from the reader ------------------------------------------------------------------------------------------

_AN_INVOICE = r"(?:an|one|your)\s+(?:[\w-]+\s+){0,2}?invoice\b(?!\s+(?:number|copy|no\b|date))"
_WANTS_INVOICE = when_used(
    r"\b(?:needs?|requires?|wants?|must\s+have|has\s+to\s+have|have\s+to\s+have|asks?\s+for|is\s+asking\s+for)\s+(?:to\s+(?:have|see|get)\s+)?" + _AN_INVOICE + r"|"
    r"\b(?:(?:can|could|would|will)\s+you|please|kindly)\s+(?:(?:please|also|just)\s+)?(?:send|e-?mail|issue|write|make|get|give|prepare|raise|create|provide)\b" + _REST + r"{0,30}?\b" + _AN_INVOICE + r"|"
    r"\b(?:(?:can|could|would|will)\s+you|please|kindly)\s+(?:(?:please|also|just)\s+)?(?:invoice|bill)\s+(?:us|me|our)\b|"
    r"\b(?:once|when|as\s+soon\s+as)\s+(?:we|i)\s+(?:have|get|receive)\s+" + _AN_INVOICE,
    re.IGNORECASE,
)
# A lender's list: "September's request should include the G702, invoices over $5,000 and lien waivers".
_WANTS_PAPERS = when_used(r"\b(?:requests?|packages?|packets?|submissions?|applications?)\s+(?:should|must|needs?\s+to|has\s+to|have\s+to)\s+(?:include|have|contain|come\s+with)\b" + _REST + r"{0,80}?\binvoices\b", re.IGNORECASE)
_YOU_WANT_IT = when_used(r"\byou(?:'ll|'d|\s+will|\s+would|\s+may|\s+do)?\s+(?:also\s+)?(?:need|want|require|like|wish|have)\b|\bif\s+(?!you\s+(?:can|could|would)\b)", re.IGNORECASE)


# "Please send them by Monday": the papers, where "please send a check" is a bill.
_SEND_PAPERS = when_used(r"\b(?:please|kindly)\s+(?:send|mail|submit)\s+(?:(?:me|us)\s+)?(?:them|both|it|those|these|(?:an?|your|the)\s+(?:[\w-]+\s+){0,2}?(?:invoice|w-?9))\b", re.IGNORECASE)


# "¿Me la puede mandar otra vez?" under "nunca recibió la factura": they want it from the reader, in their own language.
_SEND_IT_ELSEWHERE = when_used(
    r"\b(?:me|nos)\b" + _REST + r"{0,30}?\b(?:puede[ns]?|podr[ií]an?|podr[ií]as)\b" + _REST + r"{0,30}?\b(?:re)?(?:mandar|enviar)|\b(?:puede[ns]?|podr[ií]an?|podr[ií]as)\b" + _REST + r"{0,20}?\b(?:re)?(?:mandar|enviar)(?:me|nos)|\b(?:m[aá]nd|env[ií])e?(?:me|nos)(?:la|lo)?\b|"
    r"\b(?:pouvez|pourriez)-vous\b" + _REST + r"{0,20}?\b(?:r?envoyer|transmettre)\b|\b(?:k[oö]nnen|k[oö]nnten)\s+sie\b" + _REST + r"{0,60}?\b(?:zu)?(?:schicken|senden)\b",
    re.IGNORECASE,
)
_INVOICE_ELSEWHERE = when_used(r"\b(?:factura|facture|rechnung)\b", re.IGNORECASE)
# "Adjunto la factura. ¿Me puede enviar el comprobante?": theirs is here, or what they want back is something else.
_HERE_OR_ELSE = when_used(
    r"\b(?:adjunt\w*|anex\w*|ci-joint\w*|veuillez\s+trouver|anbei|anhang|comprobante|pago|confirmaci[oó]n|r[eè]glement|paiement|virement|best[aä]tigung|zahlung\w*)\b", re.IGNORECASE
)


def wants_a_copy_elsewhere(own: str) -> bool:
    """Whether someone writing Spanish, French or German asks the reader to send an invoice: it is the reader's, not theirs."""
    parts = _parts("", (own or "")[:20_000])
    return bool(_INVOICE_ELSEWHERE.search((own or "")[:20_000])) and not _HERE_OR_ELSE.search((own or "")[:20_000]) and any(_SEND_IT_ELSEWHERE.search(part) for part in parts)


_LAID_BY_YOU = when_used(r"\binvoice\b(?:" + _REST + r"){0,60}?\b(?:is|are)\s+(?:attached|enclosed|below)\b|\b(?:attached|enclosed|here)\s+(?:is|are|you\s+will\s+find)\s+(?:the\s+|our\s+|an?\s+)?(?:\w+\s+)?invoice\b|\bour\s+invoice\b", re.IGNORECASE)
_TO_LINE = when_used(r"^[ \t>*]{0,6}to:\*?[ \t]*([^\n]{2,300})$", re.IGNORECASE | re.MULTILINE)


_A_DESK = {"account", "accounts", "accounting", "billing", "payable", "payables", "invoice", "invoices", "info", "office", "admin", "sales", "team", "service", "support"}


def answers_your_invoice(sender: str, body: str, own: str) -> bool:
    """Whether an email answers one that sent its writer an invoice: the email right under it went to them, and says "invoice
    2093 is attached". Then the number and the sum in the thread are the reader's own bill."""
    text = (body or "")[len(own) :][:6_000] if (body or "").startswith(own) else (body or "")[:12_000]
    to = _TO_LINE.search(text)
    if to is None:
        return False
    address = (sender or "").lower().strip(" <>")
    name = re.sub(r"[^a-z]", "", address.rpartition("@")[0])
    sent_to = to.group(1).lower()
    # "To: Pat Lee" gives only a name. A desk's name ("accounts", "billing") is anybody's.
    first = sent_to.split(";")[0]
    by_name = "@" not in first and any(word in name for word in re.findall(r"[a-z]{4,}", first) if word not in _A_DESK)
    if not address or not (address in sent_to or by_name):
        return False
    if any(address in line for line in re.findall(r"from:([^\n]{0,300})", text[: to.start()].lower())[-1:]):
        return False  # the email under it is their own, sent to the reader
    under = re.split(r"\n[ \t>*]{0,6}from:", text[to.end() :], maxsplit=1, flags=re.IGNORECASE)[0]
    return any(_LAID_BY_YOU.search(part) and not re.search(r"\byour\b" + _REST + r"{0,30}\binvoice\b", part, re.IGNORECASE) for part in sentences(_straight(unwrap(under))))


def lists_papers(subject: str, own: str) -> bool:
    """Whether invoices are among the papers a request to them has to come with."""
    text = f"{_straight(subject)}\n{_straight(unwrap(own))}"
    return bool(_WANTS_PAPERS.search(text)) and not states_a_bill(text) and not _THEIR_BILL.search(text)


def wants_your_invoice(subject: str, own: str) -> bool:
    """Whether the other side can only pay once the reader bills them: "our treasurer needs an invoice before he can cut the
    deposit", "could you invoice us for the training?". Not a vendor who brings a bill of their own."""
    text = f"{_straight(subject)}\n{_straight(unwrap(own))}"
    if states_a_bill(text) or _THEIR_BILL.search(text) or any(_DEMANDS.search(_SEND_PAPERS.sub(" ", part)) for part in _parts(subject, own)):
        return False
    return any(_WANTS_INVOICE.search(part) and not _YOU_WANT_IT.search(part) for part in _parts(subject, own))


# What is owed, and the last day for it -------------------------------------------------------------------------------------------

_PAY_BY = when_used(
    r"\b(?:payments?|contributions?|premiums?|balance|amount|funds|remittance|dues|it|this|they|these)\b" + _REST + r"{0,40}?\b(?:must|should|has\s+to|have\s+to|needs?\s+to)\s+(?:be\s+)?"
    r"(?:received|paid|made|postmarked|reach|arrive|clear)\b" + _REST + r"{0,40}?\b(?:by|before|no\s+later\s+than|not\s+later\s+than|on\s+or\s+before)\s+(?P<day>(?:the\s+)?(?:on\s+)?" + _DAY_SAID + r"[^.\n]{0,12})",
    re.IGNORECASE,
)
_OWED_THINGS = when_used(r"\b(?:contributions?|premiums?|assessments?|dues|fees?|balance|tax(?:es)?|instal+ments?|rent|payments?|charges)\b", re.IGNORECASE)


def owed_by_the_last_day(subject: str, own: str) -> bool:
    """Whether someone names a sum that is owed and the last day to pay it: "has not received the contributions of $27,416.88
    ... payment must be received no later than December 30"."""
    parts = _parts(subject, own)
    last = any(_PAY_BY.search(part) and not re.search(r"\b(?:if|unless)\b", part[: _PAY_BY.search(part).start()], re.IGNORECASE) for part in parts)
    return last and any(_SUM.search(part) and _OWED_THINGS.search(part) for part in parts) and not sends_you_money(subject, own)


def last_day_to_pay(own: str, *, as_of: date) -> str:
    """The day after which a late bill costs more, when it names one that is still to come; else ""."""
    from controller_inbox.mail_words import duty_day

    days = {day for part in _parts("", own) if (match := _PAY_BY.search(part)) and (day := duty_day(f"by {match.group('day')}", as_of=as_of))}
    return days.pop() if len(days) == 1 else ""


# The day a late or undated bill is wanted by: "if we do not receive $27,866.92 by October 6, we will record a lien", "service
# will be disconnected on 09/24 unless it is paid", "send your payment within the next 8 days".
_THE_MONEY = when_used(
    r"\b(?:pay(?:ing|ment|ments|able)?|paid|unpaid|remit\w*|settl\w+|money|funds|check|cheque|balance|past[\s-]due|overdue|due\s+amount)\b|(?<!\w)[$€£]\s?\d|"
    r"\bget\s+(?:it|this|that|them)\s+(?:out|in\s+the\s+mail)\b|\b(?:bring|brought)\s+(?:the|your|this)\s+(?:\w+\s+)?(?:lease|loan|account|note)\s+current\b|\b(?:the\s+total|the\s+invoice|it)\s+(?:is|has)\s+not\s+(?:been\s+)?received\b",
    re.IGNORECASE,
)
_ELSE = when_used(
    r"\b(?:interrupt\w*|disconnect\w*|shut[\s-]?off|suspen\w+|terminat\w+|cancel\w*|stop\w*|lien|collections?|refer(?:red)?|on\s+hold|penalty|late\s+(?:fee|charge))\b", re.IGNORECASE)
_UNLESS_PAID = when_used(r"\b(?:unless|if)\b" + _REST + r"{0,80}?\b(?:paid|unpaid|payment|received|outstanding|open|settled|don't\s+have\s+(?:it|the))\b", re.IGNORECASE)
# Only days counted from this email: "within 30 days" alone is the bill's own terms, which are over.
_SOME_DAYS = when_used(
    r"\bwithin\s+(?P<next>the\s+next\s+)?(?:(?P<word>[a-z]+)\s*\(?\s*)?(?P<days>\d{1,2})?\)?\s*(?:calendar\s+)?days?\b"
    r"(?(next)(?!\s+(?:past|late|after)\b)|\s+(?:of|from|after|following)\s+(?:(?:the\s+)?(?:date|receipt)\s+of\s+)?(?:this|the)\s+(?:date\s+of\s+this\s+)?(?:letter|notice|e-?mail|message|reminder)\b)", re.IGNORECASE)
_SMALL_NUMBERS = {"three": 3, "five": 5, "seven": 7, "eight": 8, "ten": 10, "fourteen": 14, "fifteen": 15, "twenty": 20, "thirty": 30}
# A discount's last day, how long there is to object, when a payment shows, what the sender does by then, another month's bill.
_NOT_TO_PAY_BY = when_used(
    r"\bdiscount|\bto\s+save\b|\bdisput\w*|\bin\s+error\b|\b(?:next|last|previous|prior|future)\s+(?:invoice|bill|statement|payment)s?\b|\bif\s+you(?:'ve|\s+have)\b|\b(?:invoices|accounts|balances|payments)\s+(?:not|that|over|more|received|made)\b|"
    r"\b(?:we|i)(?:'ll|\s+will|\s+can)\s+(?:send|ship|deliver|be|have|pay|credit|start|call|phone|e-?mail|write|visit|check|follow|come|get|reach|stop\s+by)\b|\bterms\b|\b(?:new|future)\s+orders?\b|\borders?\s+(?:over|placed)\b|\breturn(?:ed)?\b|\btax(?:es)?\s+returns?\b|\bnet\s+\d|\bof\s+(?:the\s+)?(?:invoice|delivery|receipt)\b",
    re.IGNORECASE,
)


_OR_TELL_US = when_used(r",?\s*\bor\s+(?:else\s+)?(?:please\s+)?(?:let\s+(?:us|me)\s+know|tell\s+(?:us|me)|contact\s+us)\b[^.?!\n]*\bdisput\w*[^.?!\n]*", re.IGNORECASE)


def wanted_by(own: str, *, as_of: date) -> str | None:
    """The one day still to come that a bill's email wants its money by, said beside what it is for or what happens else;
    None when it names none, or several."""
    from controller_inbox import mail_asks
    from controller_inbox.the_day import days_said

    found: set[str] = set()
    for part in _parts("", own):
        # "Please pay by Wednesday, or let us know today if there is a dispute": the day to pay by is Wednesday.
        part = _OR_TELL_US.sub("", part)
        if not (_THE_MONEY.search(part) or _UNLESS_PAID.search(part)) or _NOT_TO_PAY_BY.search(part):
            continue
        said = {one.day for one in days_said(part, as_of=as_of) if one.weight == 3}
        if not said and _ELSE.search(part) and _UNLESS_PAID.search(part):
            said = {_day_in(part, as_of)} if len(_A_DAY.findall(part)) == 1 else {one.day for one in days_said(part, as_of=as_of)}
        if not said and (some := _SOME_DAYS.search(part)):
            days = int(some.group("days") or _SMALL_NUMBERS.get(plain_letters(some.group("word") or ""), 0))
            said = {(as_of + timedelta(days=days)).isoformat()} if days else set()
        if not said and re.search(r"\bpaid\s+before\s+(?:then|that)\b", part, re.IGNORECASE):
            said = {mail_asks.day_for_it(part, as_of=as_of) or ""}
        found |= {day for day in said if day >= as_of.isoformat()}
    return found.pop() if len(found) == 1 else None


_FALLS_DUE = when_used(
    r"\b(?:rent|cam|dues|premium|instal+ment|assessment|tuition|(?:lease|loan)\s+payment|contributions?)\b" + _REST + r"{0,40}?\b(?:(?:is|are)\s+(?:now\s+)?due|(?:falls?|comes?)\s+due)\s+(?:on\s+|by\s+)?(?:the\s+)?" + _DAY_SAID,
    re.IGNORECASE,
)
_PAYER_WRITES = when_used(r"\b(?:my|our)\s+(?:\w+\s+)?(?:rent|dues|premium)\b|\b(?:we|i)(?:'ll|\s+will|'re|\s+are|\s+can|\s+plan)\b" + _REST + r"{0,30}?\bpay\b", re.IGNORECASE)


def falls_due(own: str) -> bool:
    """Whether someone says that a rent or the like falls due, on which day and how much: "October rent is due on the 1st as
    usual, $11,850.00". Not the one who has to pay it."""
    parts = _parts("", own)
    if any(_PAYER_WRITES.search(part) for part in parts):
        return False
    return any(_FALLS_DUE.search(part) and not part.rstrip().endswith("?") and not re.search(r"\bif\b", part, re.IGNORECASE) and any(_SUM.search(one) for one in parts[n : n + 2]) for n, part in enumerate(parts))


# News about invoices -------------------------------------------------------------------------------------------------------------

_HOW_THEY_COME = when_used(
    r"\binvoices?\b" + _REST + r"{0,60}?\b(?:electronic(?:ally)?|online|by\s+e-?mail|via\s+e-?mail|paperless|digital(?:ly)?|portal)\b|\b(?:electronic|online|paperless|digital|e-?)\s*(?:invoices|invoicing|billing)\b", re.IGNORECASE
)
_FROM_THEN = when_used(r"\b(?:will|'ll|going|starting|beginning|from|moving|moved|switch\w*|instead|rather\s+than|no\s+longer|now)\b", re.IGNORECASE)
_NUMBERS_ONE = when_used(r"\binv(?:oice)?\b\.?\s*(?:no\.?\s*|number\s*|#\s*)?[a-z]{0,4}-?\d", re.IGNORECASE)


def tells_how_invoices_come(own: str) -> bool:
    """Whether a letter only says how invoices will come from now on ("electronically instead of by post") and brings none:
    no number, no sum, nothing attached."""
    from controller_inbox.extract import ATTACHMENT_MENTION_RE

    text = _straight(unwrap(own))
    if _SUM.search(text) or _NUMBERS_ONE.search(text) or ATTACHMENT_MENTION_RE.search(text):
        return False
    return any(_HOW_THEY_COME.search(part) and _FROM_THEN.search(part) for part in _parts("", own))


# Taken back, or finished -----------------------------------------------------------------------------------------------------------

_FINISHED = when_used(
    r"\b(?:we|i)(?:'re|'m|\s+are|\s+am)\s+(?:all\s+|now\s+)?(?:finished|done|through|complete)\s+(?:with|on|for)\b|\b(?:the|our|my)\s+last\s+(?:open\s+|outstanding\s+|remaining\s+)?(?:item|question|thing|one|piece)\b|"
    r"\b(?:we|i)(?:'ve|\s+now)?\s+have\s+everything\b(?:\s+(?:we|i)\s+need(?:ed)?\b)?|\bnothing\s+(?:else|further|more)\s+(?:is\s+)?(?:open|needed|outstanding)\b|\bno\s+(?:change|changes|adjustment|entry|correction)s?\s+(?:is\s+|are\s+)?(?:needed|required|necessary)\b",
    re.IGNORECASE,
)
_NOT_FINISHED = when_used(r"\b(?:not|once|when|until|unless|if|before|after(?!\s+all\b)|almost|nearly|except|but|still|needs?|missing)\b|n't\b", re.IGNORECASE)
_TELLS_TO = when_used(r"^\W*(?:(?:just|instead|then|and|please|so|now)\s+)*(?:book|post|pay|void|reverse|send|accrue|correct|fix|record|enter|reclass\w*|update|check|use|move|change|cancel|hold|call|ask|file|adjust|finish|review|approve)\b", re.IGNORECASE)


# "The report should go to Marcus next week": what comes of it, and nothing for the reader to do.
_COMES_OF_IT = when_used(r"\bshould\s+(?:go|be|come|arrive|land|reach|follow)\b", re.IGNORECASE)


def is_over(subject: str, own: str) -> bool:
    """Whether what the email is about is taken back ("never mind, I found it") or finished ("that was the last open item"),
    and nothing in it is left for the reader."""
    parts = _parts("", own)
    if not any((_TAKEN_BACK.search(part) or _FINISHED.search(part)) and not _NOT_FINISHED.search(_FINISHED.sub(" ", _TAKEN_BACK.sub(" ", part))) for part in parts):
        return False
    if any(_TELLS_TO.search(piece) for part in parts for piece in re.split(r"[,;:]\s+", part)):
        return False
    return not (requests(own) or open_question(own) or asks_approval(own)) and not ((lean := leans_on_you(subject, own)) and (not _COMES_OF_IT.search(lean) or re.search(r"\byou\b", lean, re.IGNORECASE)))
