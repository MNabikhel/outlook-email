"""Bills that never say "invoice" with a number: "Two trees down and hauled, $900, you can mail it to the shop", the rent
that is due on the first, a premium's instalment, a freight bill, a statement with one open item.

One question decides: does someone outside the company say that the reader's company owes them a sum for work, goods, rent,
cover or a service, and that isn't paid? It takes both a sum that is called what is owed (or the total, or the only sum
there is) and words that want it paid. When either is missing, or anything says it is a price still to be agreed, paid, paid by
itself, or the reader's own money, it is no bill here: one made up could be paid.

``of_mail`` reads an email's own words, ``of_paper`` a file that came with it. The amount is always one that is printed there.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from datetime import date

from controller_inbox import mail_asks, mail_words, money, to_pay, who_owes
from controller_inbox.mail_words import _straight, sentences, unwrap
from controller_inbox.models import ExtractedFields
from controller_inbox.patterns import when_used

REASON = "Someone says you owe them this, and wants it paid"
MOST = 12_000  # characters read of an email or a file: a bill says what it is long before that

# --- The sums an email prints, and what it calls them ---------------------------------------------------------------------------

_MARK = r"(?:USD\s?\$?|US\$|\$)\s?"
_NUMBER = r"\d{1,3}(?:,\d{3})+(?:\.\d\d)?|\d{1,7}(?:\.\d\d)?"
# Rupees, lakhs and all ("Rs. 1,20,000"), and rand and ringgit with their cents ("R 4,500.00"): the mark is read with the
# figure, so that no part of one is taken for the sum.
# Sums in thousandths ("KWD 10.125") as ``money.with_thousandths`` writes them.
_MARKED = (
    r"(?:(?:(?-i:" + "|".join(money.THREE_DECIMALS) + r")\s?)?\d{1,15}" + money.POINT + r"\d{3}|(?-i:(?<![A-Za-z])Rs\.?|₹)\s?(?:\d{1,2}(?:,\d{2}){1,6},\d{3}(?:\.\d\d)?|" + _NUMBER + r")|"
    r"(?<![A-Za-z])INR\s?(?:\d{1,2}(?:,\d{2}){1,6},\d{3}(?:\.\d\d)?|\d{1,3}(?:,\d{3})+(?:\.\d\d)?|\d{1,7}\.\d\d)|"
    r"(?-i:(?<![A-Za-z0-9.])(?:RM|R))[ \u00a0]?(?:\d{1,3}(?:,\d{3})+|\d{2,7})\.\d\d)"
)
# A sum never starts inside a longer figure: not after "1," of "1,20,000".
_NOT_INSIDE = r"(?<!\d)(?<!\d[.,])"
# With a dollar sign, cents or a thousands mark; or (after a word that says it is money) any whole number of dollars.
_SUM = _NOT_INSIDE + r"(?P<sum>" + _MARKED + r"|" + _MARK + r"(?:" + _NUMBER + r")|\d{1,3}(?:,\d{3})+(?:\.\d\d)?|\d{1,7}\.\d\d)(?![\d%]|[.,]\d|\s?(?:%|percent\b))"
_ANY_SUM = _NOT_INSIDE + r"(?P<sum>" + _MARKED + r"|(?:" + _MARK + r")?(?:" + _NUMBER + r"))(?<!(?<![\d$.,])20[1-4]\d)(?<!(?<![\d$.,])\d)(?![\d%/:A-Za-z-]|[.,]\d|\s(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\b|\s?(?:%|percent\b|days?\b|hours?\b|hrs?\b|weeks?\b|[ap]m\b|x\b|tons?\b|lots?\b|units?\b|items?\b|pcs\b|feet\b|ft\b|yards?\b|yds?\b|gal\w*\b|miles?\b|cases?\b|sq\b))"
# Between a word and its sum: a colon, dots, a word or two of its own.
_THEN = r"(?:[ \t]*\([^()\n]{1,20}\))?[ \t]*(?:(?:is|was|are|of|now|just|only|still|at|to|for|comes|came|the|you|a|total|today)\b[ \t]*){0,4}[:=|.\u2013\u2014_\t -]*"
_BY_A_DAY = r"[ \t]*(?:(?:by|on|before)\b[ \t:]*)?[^$\n]{3,24}?"

_OWED = when_used(
    r"(?<![\w-])(?:you(?:r\s+company)?\s+(?:still\s+)?owe(?:\s+(?:us|me))?|(?:amount|total|sum)\s+(?:still\s+)?(?:owed|owing)|owed|owing|"
    r"(?:(?:open|outstanding|remaining|unpaid|past[- ]due|overdue|current|new|final|statement|account|total)\s+)?balance(?:\s+(?:now\s+)?(?:due|owed|owing|open|outstanding|remaining|left|payable))?(?!\s*(?:forward|brought))|"
    r"(?:amount|total|payment|premium|rent|instal+ment|fee|sum|charges|net)\s+(?:amount\s+)?(?:now\s+)?(?:due|payable|outstanding|past\s+due)|due|remaining|remainder|payment\s+amount|net\s+(?:invoice|amount)|"
    r"(?:please|kindly)\s+(?:pay|remit|send)(?:\s+(?:us|me))?|(?:pay|send|remit)\s+(?:(?:us|me)\s+)?the\s+(?:other|missing|rest)|pay\s+(?:just|only|this\s+amount)|leaves|leaving|short\s+by)\b(?:" + _THEN + _ANY_SUM + r"|" + _BY_A_DAY + _THEN + _SUM.replace("?P<sum>", "?P<sum2>") + ")",
    re.IGNORECASE,
)
_OWED_AFTER = when_used(
    _SUM + r"(?:\s+(?:for|on)\s+[^.$\n]{1,40}?)?[,\s]+(?:(?:which|that|balance|payment)\s+)?(?:(?:is|was|are|were|falls|comes|remains|still|now|has\s+been|stays)\s+){1,3}(?:due|owed|payable|past\s+due|overdue|outstanding|open|unpaid|short|left)\b|"
    + _SUM.replace("?P<sum>", "?P<sum2>") + r"(?:\.?\s+payable\s+(?:by|on|upon|within)\b|\s+left\s+(?:to\s+pay\b|on\s+(?:the\s+)?(?:\$|bill\b|invoice\b|job\b))|\s+(?:short|(?:still\s+)?(?:owed|owing|outstanding|unpaid|past\s+due)|(?:now\s+)?(?:payable|due)\s+now|now\s+(?:payable|due))\b)",
    re.IGNORECASE,
)
_TOTAL = when_used(
    r"(?<![\w-])(?<!sub )(?<!sub-)(?:(?:current|new)\s+charges|(?:grand\s+|your\s+)?totals?(?:\s+(?:amount|charges?|cost|bill|this\s+\w+|for\s+(?!\d)[^:$\n]{1,30}?|charged\s+to\s+(?:your\s+)?account))?|(?:comes?|came)\s+(?:out\s+)?(?:to|at)|adds?\s+up\s+to|altogether|"
    r"all\s+together|that's|that\s+(?:is|makes|comes\s+to)|this\s+version|net\s+this\s+(?:application|period|draw)|(?:all\s+)?in\s+all|all\s+told|so\s+just|you(?:'re|\s+are)\s+at)\b" + _THEN + _ANY_SUM,
    re.IGNORECASE,
)
_TOTAL_AFTER = when_used(
    _SUM + r",?\s+(?:is\s+(?:the|your)\s+)?(?:(?:in\s+)?total\b(?!\s+(?:loss|of))|all\s+in\b|in\s+all\b|all\s+told|altogether|all\s+together|(?:with|incl\w*|after|plus)\s+(?:the\s+)?tax\b|even\b|for\s+(?:the\s+(?:lot|whole|job|works?)|everything|all\s+of\s+it|both|now)\b)",
    re.IGNORECASE,
)
# "202 total", where no sum has a dollar sign or cents.
_BARE_TOTAL_AFTER = when_used(r"(?<![\w.,$/#-])(?P<sum>\d{3,6})(?:\s+(?:total|altogether|all\s+in|in\s+all|even)\b)", re.IGNORECASE)
# "4 visits x 110 = 440": the only line there is, worked out.
_WORKED_OUT = when_used(r"(?<![\d,])\d[\d,]{0,14}(?:\.\d+)?[^\S\n]*(?:[a-z]{1,12}\.?[^\S\n]+)?(?:x|@|at|times)[^\S\n]*\$?\d[\d,]{0,14}(?:\.\d+)?[^\S\n]*(?:=|equals)[^\S\n]*(?:" + _MARK + r")?(?P<sum>" + _NUMBER + r")(?![\d%]|[.,]\d)", re.IGNORECASE)
# What it is for, called by its name: "My fee is $3,000", "a premium instalment of $1,210.40".
_NAMED = when_used(
    r"\b(?:fee|charge|rent|premium|instal+ment|assessment|dues|payment|bill|tab|labou?r|cost|invoice|service|rental|amount|sum|draw|retainer|tuition|share)\b(?:\s+(?:for|on)\s+[^.$\n]{1,50}?)?(?:,[^.$\n]{1,40}?,)?" + _THEN + _SUM,
    re.IGNORECASE,
)
_EVERY_SUM = when_used(r"(?<![\w.,/-])" + _SUM, re.IGNORECASE)
# "480 (Joe approved by phone)": a word about it may follow the sum.
_LAST_ON_LINE = when_used(r"(?:^|[ \t.:=|])(?:" + _MARK + r")?(?P<sum>" + _NUMBER + r")(?:[ \t]*\([^()\n]{1,60}\))?[ \t|]*$")
# A price for one of something, a rate, a sum off or paid, a fee for being late: none is what is owed.
_RATE_BEFORE = when_used(
    r"(?:@|\bat|\bx|\bless|\bminus|\bper\s+\w+|\b(?:instead\s+of|rather\s+than)(?:\s+the)?)\s*$|\bcontract(?:\s+(?:price|sum|amount))?\b[^.,$\n]{0,24}$|"
    # A dash on the sum, or after figures, takes it off. Between words see _SET_APART.
    r"-$|(?<![A-Za-z)!]\s)-\s+$|"
    # Or a deduction named right on it: "Adjustment - $50".
    r"\b(?:adjustment|allowance|rebate|write[- ]?off|less)\s+-\s+$|\b(?:deposit|payments?|paid|received|credits?|discount|sub-?total|retainage\s+held|late\s+(?:fee|charge)|service\s+charge|limit|previous\s+balance|prior\s+balance|opening\s+balance|"
    r"balance\s+forward|deductible|reserve|budget|minimum(?:\s+(?:payment|amount))?(?:\s+due)?|over|under|up\s+to|more\s+than|less\s+than|save|refund\w*|was\s+for)\b"
    # "You paid the deposit, the balance of X": X is what is left, not what was paid.
    r"(?:(?![,;]\s{0,3}(?:(?:and|so)\s+)?the\s+(?:balance|rest|remainder|remaining)\b)[^.$\n]){0,24}$",
    re.IGNORECASE,
)
# A dash between words only sets the sum apart when no other sum came before it: "Gutters cleaned - $225". After one it takes
# it off: "Lawn mowed $500. Coupon - $50".
_SET_APART = when_used(r"[A-Za-z)!]\s-\s+$")
# "Latte - $4. Pay at the counter", "your coupon - $10. Send it to a friend": a price or an offer.
_AN_OFFER = when_used(r"\bcoupons?\b|\bis\s+on\s+us\b|\bto\s+a\s+friend\b|\bat\s+the\s+(?:counter|register|till|door)\b", re.IGNORECASE)
_RATE_AFTER = when_used(
    r"^\s*(?:(?:/|per\b|each\b|apiece\b|ea\b|an?\s+(?:head|person|hour|day|week|month|year|yard|foot|ton|load|unit|piece|sheet|gallon|mile|lot|visit)\b|an?\s+(?:push|cut|mow|trip|drop|pull|plate|guest|night|bag|box|case|door|window|room|page|copy|seat|class|session|pallet|roll|bundle|square)\b|x\s?\d|late\s+(?:fee|charge)|(?:service|finance)\s+charge|deposit\b|retainer\b|credit\b|discount\b|off\b|deductible\b|limit\b|/hr)|"
    r"(?:was\s+)?(?:paid|received|credited|refunded|collected)\b)",
    re.IGNORECASE,
)


# "We have not received your dues of $650.00", "please arrange payment of my fee of $390": that sum didn't come.
_NOT_IN = when_used(r"\bpayment\s+of\s+(?:my|our)\s+(?=fee|bill|invoice|balance|premium)|\bunless\s+(?:we\s+are\s+paid|(?:we\s+(?:receive|get)\s+)?(?:(?:your|the|a|full)\s+)?payment\s+of)\b|\b(?:not|never|(?:has|have)n't)\s+(?:yet\s+)?(?:been\s+)?(?:received|paid)\b", re.IGNORECASE)

_BEFORE_THIS = when_used(r"\b(?:previous|prior|opening|beginning)\s+$", re.IGNORECASE)  # the "balance" of last month
_AFTER_THIS = when_used(r"\bafter\s+(?:(?:this\s+)?payment|this\s+instal+ment)\b", re.IGNORECASE)  # "Remaining policy balance after payment": what comes later
# The least that keeps a policy going is what a premium's notice asks for. On a card's statement it is only a part of what is owed.
_MINIMUM_DUE = when_used(r"\bminimum\s+(?:amount\s+|payment\s+)?due\b(?:" + _THEN + _ANY_SUM + r"|" + _BY_A_DAY + _THEN + _SUM.replace("?P<sum>", "?P<sum2>") + ")", re.IGNORECASE)
_A_PREMIUM = when_used(r"\bpremium\b", re.IGNORECASE)
# "To hold the November delivery we need the 40% deposit: $4,800.00", "we need 50% to start: $1,450.00 of the $2,900.00".
_DEPOSIT_ASKED = when_used(
    r"\b(?:we|i)(?:'d|\s+(?:do|will|would|still|now))?\s+(?:need|require)\s+(?:(?:the|a|your|our)\s+)?(?:\d\d\s?%\s+)?(?:deposit|down\s+payment|down|up\s+front|to\s+start)\b", re.IGNORECASE
)
_DEPOSIT_SUM = when_used(r"(?:\b(?:deposit|down\s+payment)|\d\d\s?%\s+(?:down|up\s+front|to\s+start))\b(?:\s*\(\d\d\s?%\))?(?:\s+(?:of|is|for)\b)?[ \t:=,-]*" + _SUM, re.IGNORECASE)
# The job is agreed: it has an order or an invoice, or a place on the calendar. Else a deposit is part of an offer.
_AGREED = when_used(r"\b(?:your\s+order|order\s+total|(?:sales\s+)?order\s+(?:no\.?\s*|\#\s*)?[a-z]{0,3}-?\d|invoice\s+(?:no\.?\s*|\#\s*)?[a-z]{0,4}-?\d)", re.IGNORECASE)
_BY_THEN = when_used(r"\b(?:have|need|get|receive|want|due|pay)\b(?:\s+(?:it|this|that|payment|the\s+deposit))?\s+(?:in\s+hand\s+)?by\s+(?:the\s+\d|(?:(?:mon|tue|wed|thu|fri|sat|sun)[a-z]*\.?,?\s+)?(?:\d{1,2}/\d|(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+\d)|(?:mon|tues|wednes|thurs|fri)day)|\bdue\s+(?:on\s+)?(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+\d", re.IGNORECASE)
_OF_AN_ORDER = when_used(r"\border\s+total\b|\bpro[\s-]?forma\s+(?:is\s+)?(?:attached|enclosed)\b", re.IGNORECASE)


def _value(raw: str) -> float:
    if money.POINT in raw:
        return round(float(money.parse_amount(raw) or 0), 3)
    return round(float(re.sub(r"[^\d.]", "", re.sub(r"^\D+", "", raw))), 2)  # the point of "Rs." is no decimal point


# "R" and "RM" are also a letter before a reference: with no thousands mark, only a total or amount label makes it money.
_LONE_RAND = when_used(r"RM?[ \u00a0]?\d+\.\d\d")


def _found(pattern: re.Pattern[str], text: str) -> list[float]:
    out = []
    labelled: set[int] | None = None
    for match in pattern.finditer(text):
        name = "sum" if match.group("sum") else "sum2"
        at, end = match.span(name)
        if _LONE_RAND.fullmatch(match.group(name)):
            if labelled is None:
                from controller_inbox.extract import labelled_figures

                labelled = labelled_figures(text)
            if at not in labelled:
                continue
        before = text[max(0, at - 60) : at].rpartition("\n")[2]
        owed = pattern in (_OWED, _TOTAL)
        lead = text[max(0, match.start() - 30) : match.start()].rpartition("\n")[2] if owed else before
        if pattern is _OWED and (_BEFORE_THIS.search(lead) or _AFTER_THIS.search(match.group(0))):
            continue
        lead = _NOT_IN.sub(" ", lead)
        value = _value(match.group(name))
        # "You paid a deposit, so the balance due is X": what paid says nothing about the balance after "the".
        if pattern is _OWED and match.group(0).lower().startswith(("balance", "remaining")) and re.search(r"[,;]\s{0,3}(?:(?:and|so)\s+)?the\s+$", lead, re.IGNORECASE):
            lead = ""
        # "Half was paid as deposit, so $2,655 is left": the sum after "so" is what remains.
        if pattern is _OWED_AFTER and re.search(r"(?:left|due|owed|owing)$", match.group(0), re.IGNORECASE) and re.search(r"[,;]\s{0,3}(?:and\s+)?so\s+$", lead, re.IGNORECASE):
            lead = ""
        # "The first payment of $900 is due": said to be owed, though a payment's sum mostly is one that was made.
        part = pattern is _OWED_AFTER and re.search(r"\bpayments?\s+(?:of|for)\s+$", lead, re.IGNORECASE)
        taken_off = _RATE_BEFORE.search(lead) or (_SET_APART.search(lead) and (_EVERY_SUM.search(text, 0, at) or _AN_OFFER.search(text)))
        if value and (part or not taken_off) and not _RATE_AFTER.match(text[end : end + 40]):
            out.append(value)
    return out


def column_total(text: str) -> float | None:
    """The sum under a column that has no name for it: what the lines above it come to."""
    column = [_value(found.group("sum")) for line in text.split("\n") if (found := _LAST_ON_LINE.search(line)) and re.search(r"\.\d\d|\$|[ \t]{3}|\.{3}", line)]
    for n in range(len(column) - 1, 1, -1):
        for start in range(max(0, n - 30), n - 1):
            if column[n] and round(sum(column[start:n]), 2) == column[n]:
                return column[n]
    return None


def _joined(text: str) -> str:
    """A text with each paragraph on one line: a mail program breaks lines anywhere."""
    return "\n\n".join(" ".join(part.split("\n")) for part in re.split(r"\n\s*\n", text))


def _not_the_readers(text: str) -> bool:
    return bool(_NOT_YOURS.search(text) or _NOT_YOURS.search(_joined(text)))


_A_NUMBER = r"\$?(?:\d{1,3}(?:,\d{3})+|\d{1,6})(?:\.\d\d)?(?![\w%/:-]|[.,]\d)"
_WORKED_IN_WORDS = when_used(
    r"(?P<so>\b(?:so|makes|leaves|comes\s+to|equals)\s+(?:that's\s+|it's\s+|just\s+)?|=\s*)?(?:(?P<n>(?<![\w.,/#:$-])\d{1,3})\s+(?:[a-z]+\s+){0,3}?(?:at|x|@)\s+)?(?P<sum>(?<![\w.,/#:$-])" + _A_NUMBER + ")", re.IGNORECASE
)


def worked_out(text: str) -> float | None:
    """The sum a letter works out itself: "1450 plus 86.40 for paint so 1536.40", "so 2091 and you gave me 500 so 1591 left". Only
    when it is right: what follows "so" is what the sums before it add up to, or one of them less the next."""
    if not re.search(r"\b(?:so|makes|leaves|comes\s+to|equals)\b|=", text, re.IGNORECASE):
        return None
    sums: list[float] = []
    last = None
    for match in list(_WORKED_IN_WORDS.finditer(text))[:40]:
        value = round(_value(match.group("sum")) * int(match.group("n") or 1), 2)
        if match.group("so") and value >= 10:
            tails = [round(sum(sums[start:]), 2) for start in range(max(0, len(sums) - 12), len(sums) - 1)]
            less = round(sums[-2] - sums[-1], 2) if len(sums) > 1 else None
            last = value if value in tails or value == less else None
        sums.append(value)
    return last


_PLEASE_SEND = when_used(r"\bplease\s+(?:remit|send\s+(?:us\s+)?(?:payment\s+of\s+)?|pay\s+(?:us\s+)?)\s*" + _SUM + r"(?!\s*(?:each|per|a\s+month|monthly|now\s+and)\b)", re.IGNORECASE)
_ANY_ASK = when_used(r"\b(?:please|kindly)\s+(?:remit|send\s+(?:us\s+)?(?:payment\s+of\s+)?|pay\s+(?:us\s+)?)\s*" + _SUM, re.IGNORECASE)
# What is asked on a condition, or as only a part of the money or something beside it.
_ON_A_CONDITION = when_used(
    r"\b(?:if|unless|late\s+(?:fees?|charges?|payment)|pa(?:id|ying)\s+late|penalty|returned|separately|otherwise|discount|(?:for|to)\s+(?:a\s+)?rush)\b|"
    r"\b(?:paid|paying|received)\s+after\b|\bafter\s+(?:the\s+(?:due\s+date|\d)|that\s+date|\d|(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+\d)|"
    r"\b(?:and|then|with)\s+(?:the\s+)?(?:rest|remainder|balance)\b",
    re.IGNORECASE,
)
# Words that sound like a condition and set none: "if you have any questions", "to avoid a late fee", "includes the late fee".
_NO_CONDITION = when_used(
    r"\bif\s+(?:you\s+(?:have\s+(?:any\s+)?questions|(?:have\s+not|haven't)\s+(?:already|done\s+so|yet)(?:\s+(?:done\s+so|paid))?)|(?:there\s+are\s+)?any\s+questions)\b|"
    r"\bunless\s+you(?:'ve|\s+have)?\s+already\s+(?:paid|sent)\b|\bto\s+avoid\s+(?:(?:a|any|the|further)\s+)?(?:late\s+(?:fees?|charges?)|penalt\w+)|"
    r"\binclud(?:es|ing|e)\s+[^.;]{0,40}?(?:fees?|penalty|charges?)\b",
    re.IGNORECASE,
)
# Words that leave it open whether a fee named beside the sum is in it yet.
_NOT_YET_DUE = when_used(r"\b(?:after|if|unless|will)\b", re.IGNORECASE)
_SENTENCE_END = when_used(r"[.!?;]\s|\n[ \t]*\n")
# What is left of money held, not money owed: "your retainer balance has fallen to $420".
_FALLEN = when_used(r"\bbalance\s+(?:has\s+)?(?:fallen|dropped)\s+to\s+" + _SUM, re.IGNORECASE)


def _conditional(text: str, ask: re.Match[str]) -> bool:
    before = _SENTENCE_END.split(text[max(0, ask.start() - 200) : ask.start()])[-1]
    after = _SENTENCE_END.split(text[ask.end() : ask.end() + 200] + " ")[0]
    return bool(_ON_A_CONDITION.search(_NO_CONDITION.sub(" ", f"{before} {ask.group(0)} {after}")))


def _with_its_fee(text: str, called: set[float], ask: float) -> bool:
    """Whether the sum asked is the one called owed and a sum named beside it: "Balance due $200 plus a $10 late fee. Please remit $210"."""
    if len(called) != 1 or ask <= (owed := max(called)) or _NOT_YET_DUE.search(text):
        return False
    return round(ask - owed, 2) in {_value(found.group("sum")) for found in _EVERY_SUM.finditer(text)}


# "The remaining balance on your $1,000.00 invoice is $600.00": the first sum only says which invoice it is.
THAT_INVOICE = when_used(
    r"\b(balance)\s+(?:on|of|for|from|against)\s+(?:your|the|our|this)\s+(?:original\s+)?"
    r"(?:(?P<a>[$\u20ac\u00a3]\s?\d[\d,.]{0,14})\s+(?:invoice|bill)|(?:invoice|bill)\s+(?:of|for)\s+(?P<b>[$\u20ac\u00a3]\s?\d[\d,.]{0,14}))(?=\s+(?:is|comes\s+to|stands\s+at)\s+(?:now\s+|still\s+)?[$\u20ac\u00a3]\s?\d)",
    re.IGNORECASE,
)


def amount_owed(text: str) -> float | None:
    """What a text says is owed: the sum it calls so, else its total, else the only sum in it. None when two could be meant."""
    return amount_said(text)[0]


def amount_said(text: str) -> tuple[float | None, str]:
    """The amount owed, and how it is known: "owed" (it is called so), "total", or "only" (the only sum there is). None for
    what may be only a part of a sum ("Total: 24 960.00")."""
    from controller_inbox.bills_in_blocks import rows_written_out, without_their_headings

    amount, how = _amount_said(without_their_headings(text))
    if amount is None and (rows := rows_written_out(text)) != text:
        amount, how = _amount_said(rows)
    cut = money.cut_sums(money.with_commas(_straight(text)[:MOST]))
    return (None, "") if amount in cut or (len(cut) > 1 and how != "owed") else (amount, how)


def _amount_said(text: str) -> tuple[float | None, str]:
    whole = THAT_INVOICE.sub(r"\1", money.with_commas(_straight(text)[:MOST]))
    texts = [whole, _joined(whole)] if "\n" in whole else [whole]

    def some(*patterns: re.Pattern[str]) -> list[float]:
        return [value for one in texts for pattern in patterns for value in _found(pattern, one)]

    # "Restored to $2,500, so please remit $2,080": what they ask to be sent, when nothing else is called owed, or it agrees.
    asks = [(one, ask) for one in texts for ask in _ANY_ASK.finditer(one)]
    if asks:
        rest = [_FALLEN.sub(" ", _ANY_ASK.sub(" ", one)) for one in texts]
        called = {value for one in rest for pattern in (_OWED, _OWED_AFTER) for value in _found(pattern, one)}
        # (_found passes over a deposit or a late fee that only says what the sum is.)
        plain = {_value(ask.group("sum")) for one in texts for ask in _PLEASE_SEND.finditer(one) if not _conditional(one, ask)} & set(some(_PLEASE_SEND))
        if len(plain) == 1 and (called <= plain or _with_its_fee(rest[0], called, max(plain))):
            return plain.pop(), "owed"
        # A late fee or a first part asked beside what is owed is not it. With nothing else named, it stays.
        if called or any(_found(pattern, one) for one in rest for pattern in (_TOTAL, _TOTAL_AFTER)):
            named = called | {value for one in rest for pattern in (_TOTAL, _TOTAL_AFTER) for value in _found(pattern, one)}
            aside = [ask.group(0) for one, ask in asks if _conditional(one, ask) and _value(ask.group("sum")) not in named]
            for words in aside:
                texts = [one.replace(words, " ") for one in texts]
            whole = texts[0]
    owed, totals = some(_OWED, _OWED_AFTER), some(_TOTAL, _TOTAL_AFTER)
    if not owed and _A_PREMIUM.search(whole):
        owed = [_value(match.group("sum") or match.group("sum2")) for match in _MINIMUM_DUE.finditer(whole)]
    if owed:
        if len(set(owed)) == 1:
            return owed[0], "owed"
        both = set(owed) & set(totals)
        return (both.pop() if len(both) == 1 else None), "owed"
    if (worked_in_words := worked_out(whole)) is not None:
        return worked_in_words, "total"
    if len(set(totals)) > 1:
        top, others = max(totals), sorted({*totals, *_found(_EVERY_SUM, whole)} - {max(totals)})[:30]
        if any(round(top - one, 2) in others and round(top - one, 2) != one for one in others):
            return top, "total"  # "the regular 5,850 plus your part, 412 even, so 6,262 all together"
    if not totals and not _EVERY_SUM.search(whole):
        totals = some(_BARE_TOTAL_AFTER)
    if totals:
        top = max(totals)
        if len(set(totals)) == 1 or _found(_TOTAL, whole)[-1:] == [top]:
            return top, "total"
        return None, ""
    if (summed := column_total(whole)) is not None:
        return summed, "total"
    named = set(some(_NAMED))
    every = set(_found(_EVERY_SUM, whole))
    worked = [_value(match.group("sum")) for match in _WORKED_OUT.finditer(whole)]
    if len(worked) == 1 and worked[0] and not (every | named) - {worked[0]}:
        return worked[0], "total"
    if len(named) == 1 and max(every | named) in named:  # not the haul's fee of a bill for the haul and the overage
        return named.pop(), "only"
    if len(every) != 1 or named:
        return None, ""
    # The only sum there is, but for the price of one of something: not one of a deposit, a payment and a contract.
    others = {_value(match.group("sum")) for match in _EVERY_SUM.finditer(whole)} - every
    return (None if max(others, default=0) > min(every) else every.pop()), "only"


def _deposit(text: str) -> float | None:
    """The deposit that somebody needs by a day for a job that is agreed: the one sum it calls so."""
    if not (_DEPOSIT_ASKED.search(text) and _AGREED.search(text) and _BY_THEN.search(text)):
        return None
    sums = {_value(match.group("sum")) for match in _DEPOSIT_SUM.finditer(text)} - {0.0}
    return sums.pop() if len(sums) == 1 else None


# --- Words that want it paid ---------------------------------------------------------------------------------------------------------

# Nothing but "as usual" or "please" may follow the day: "By Friday please send the report" is about the report.
_JUST_THAT = r"[ ,]{0,3}(?:(?:the\s+)?(?:same\s+)?(?:as|like)\s+(?:always|usual)(?:[ ,]{1,3}please)?|please(?:[ ,]{1,3}(?:same\s+)?as\s+(?:always|usual))?)[ \t]{0,3}(?=[.!\n]|$)"
_DAY = mail_words._DAY_SAID
# "Unless we receive $300", "unless payment of $40 is received": what stops it is the money not coming. Payment, a sum or
# the reader's own check; not a cancellation, a grant, an insurer's check or payment instructions.
_UNLESS_PAID = (
    r"\bunless\s+(?:we\s+(?:are\s+paid\b|(?:receive|get)\s+(?:"
    r"(?:(?:your|the|a|full)\s+)?payment\b(?!\s+(?:instructions?|information|info|details)\b|\s+from\s+(?!you\b))|"
    r"your\s+(?:\w+\s+)?(?:check|cheque)\b|"
    r"the\s+(?=\$[\d,.]{1,14}\s+(?:owed|due|balance|payment)\b)|"
    r"(?=\$\s?\d)(?!\$[\d,. ]{1,14}(?:(?:in|worth\s+of)\s+(?:(?:signed|new|approved|written)\s+)?(?:change\s+orders|orders|pledges|sales|bookings|donations|commitments|grants)\b|(?:grants?|from\s+(?!you\b))\b))"
    r"))|(?:(?:your|the|a|full)\s+)?payment\b(?!\s+(?:instructions?|information|info|details)\b)(?=(?:[^.\n]|\.(?=\d)){0,60}?\b(?:received|made)\b))"
)
_PAY_ME = when_used(
    r"\b(?:please|kindly|pls)\s+(?:(?:just|also)\s+)?(?:pay|remit|settle|mail|send\s+(?:(?:me|us|in|along)\s+)?(?:(?:the|a|your|my|our)\s+)?(?:\w+\s+)?(?:checks?|cheques?|payment|balance|remaining|remainder|rest|\$)|include\s+(?:the\s+)?(?:account|unit|lot|invoice|policy|permit|suite))\b|"
    r"\b(?:mail|send|drop\s+off|leave|bring|cut|write|get)\s+(?:(?:me|us|him|her)\s+)?(?:a|the|your|my)\s+(?:check|cheque|payment)\b|\b(?:mail|send|drop)\s+(?:it|that|payment|checks?)\s+(?:off\s+)?(?:to|at|by|over)\b|"
    r"\b(?:checks?|cheques?|them|it)\s+(?:out\s+)?(?:payable\s+)?to\s+(?!you\b|your\b)(?=[A-Z])|\bpayable\s+to\b|\bremit\s+to\b|\bremittance\s+(?:address|to)\b|"
    r"\bpay(?:able)?\s+(?:me\s+|us\s+)?(?:by|before|on|within|upon|in\s+person|online|at)\b|\bpayments?\s+(?:is\s+|was\s+|are\s+|now\s+)*(?:due|needed|expected|requested|terms)\b|\bpayments?\s+(?:must|should|needs\s+to|has\s+to)\b|"
    r"\b(?:is|are|was|falls|comes|now)\s+due\b|\bdue\s*(?::|date|on|by|upon|in\s+\d|within|\d|" + _DAY + r")|(?:^|[|.]\s*)(?:net|terms:?)\s+\d\d\b|\bnet\s+\d\d\b|\bdue\s+in\s+(?:two|three|four)\s+weeks\b|"
    r"\b(?:past\s+due|overdue|days\s+late|unpaid)\b|\bnever\s+did\s+get\s+(?:the\s+)?(?:money|payment)\b|\b(?:haven't|have\s+not|hasn't|not|never)\s+(?:yet\s+)?(?:been\s+)?(?:received|seen|gotten|got|paid)\b|\byou\s+(?:still\s+)?owe\b|(?:^|\n)[^\S\n]*owed\b|"
    r"\b(?:have|had|need|want|like|get|see|expect|appreciate)\s+(?:it|this|that|payment|the\s+(?:check|money|balance|rest)|checks?|a\s+check)\b" + r"[^.?!\n]{0,40}?\b(?:by|before|this|next|when|on(?!\s+(?:my|our|your|it|this|file)\b))\b|"
    r"\b(?:half|\d\d\s?%)\s+now\b(?=[^.?!\n]{0,20}\b(?:half|rest|balance|remainder|remaining|other|\d\d\s?%))|\bappreciate\s+(?:prompt\s+|your\s+)?payment\b|\b(?:check|cash|card|venmo|zelle)(?:\s*,\s*\w+)?\s*,?\s+or\s+(?:check|cash|card|venmo|zelle)\b|\bmail\s+(?:a\s+)?check\b|\badd\s+it\s+to\s+your\s+next\s+(?:payment|check)\b|"
    r"\b(?:include|put)\s+(?:it|this|that)\s+(?:with|in|on)\s+(?:the|your)\s+next\s+(?:check|payment|pay)\b|\b(?:billed|charged|put\s+it|put)\s+(?:it\s+)?(?:to|on)\s+(?:the|your|an?)\s+(?:\w+\s+){0,2}account\b|"
    r"\b(?:here(?:'s|\s+is)|this\s+is)\s+what(?:'s|\s+is)\s+(?:owed|due)\b|\bget\s+(?:that|this|it|me)\s+(?:out|paid|to\s+me|taken\s+care\s+of)\b|\bsquare\s+(?:up|with)\b|\bwe're\s+square\b|\bsettle\s+up\b|\b(?:no\s+rush|no\s+hurry|whenever\s+you)\b[^.\n]{0,40}|\btime\s+to\s+bill\b|"
    r"\b(?:put|drop|get|pick\s+up|(?:swing|come|stop)\s+by\s+for)\s+(?:(?:me|us)\s+)?(?:a|the|your|my|our)\s+(?:check|cheque|payment)\b|\bdrop\s+(?:it|that)\s+off\b|\bmake\s+(?:it|that|them)\s+out\s+to\b|\bmake\s+(?:(?:a|the|your|all)\s+)?(?:checks?|cheques?)\s+(?:out|payable|to)\b|\d\s+(?:total,?\s+)?please\b|(?:^|[.!]\s+)by\s+(?:the\s+)?" + _DAY + _JUST_THAT + r"|\blast\s+day\s+to\s+pay\b|"
    r"\b(?:mail|send|drop)\s+(?:that|it)\s+(?:to\s+(?:me|us)|over|along)\b|\b(?:get(?:ting)?|be)\s+paid\s+(?:by|before|this|next|on)\b|\b(?:bring|get)\s+(?:your|the|this)\s+(?:\w+\s+)?(?:account|membership|balance)\s+(?:current|up\s+to\s+date)\b|"
    r"(?:^|[.!]\s+)due\s+(?:on\s+)?the\s+(?:\d{1,2}(?:st|nd|rd|th)|first)(?=[ \t]*(?:[.!\n]|$))|\b(?:rent|payment|balance|fee|dues|premium)\s+(?:is\s+)?due\s+(?:on\s+)?the\s+(?:\d{1,2}(?:st|nd|rd|th)|first)\b|\bpayable\s+with\s+(?:the|your)?\s*(?:[\w']+\s+){0,2}?(?:rent|payment|check)\b|\bplease\s+(?:include|add|put)\s+(?:it|this|that)\s+(?:with|in|on|to)\s+(?:the|your)\s+(?:[\w']+\s+){0,3}?(?:rent|payment|check)\b(?!\s+(?:records?|reminders?|calendar|files?|receipts?|paperwork|roll)\b)|"
    r"\bplease\s+have\s+(?:a|the|your)\s+(?:check|cheque|payment)\s+(?:(?:for|of)\s+\$(?:[^.?!\n]|\.(?=\d)){0,40}?\bready\b|ready\s+(?:for\s+\$|(?:at|on|upon)\s+(?:delivery|pickup|arrival)\b))|"
    + _UNLESS_PAID + r"|\b(?:the\s+)?(?:usual|same|normal|regular)\s+terms\b|\bpayment\s+(?:to|via|through)\s+(?:my|our)\b|\boutstanding\s+since\b|\bdue\s+(?:me|us)\b|\b(?:not|n't)\s+(?:yet\s+)?(?:reached\s+us|arrived|come\s+in|been\s+received)\b|\bcheck\s+run\b|\bnow\s+payable\b|"
    r"\b(?:please|pls|kindly|if|can|could)\b[^.?!\n]{0,60}?\b(?:payment|pay)\s+run\b|\b(?:can|could|need)\b[^.?!\n]{0,30}?\bw(?:ith|/)?\s+(?:the|your|this\s+week's)\s+(?:[\w']+\s+){0,2}checks\b|\b(?:please|kindly|(?:would|could|can)\s+you)\s+(?:please\s+|kindly\s+)?(?:arrange\s+(?:for\s+)?(?:the\s+)?payment|(?:cut|write)\s+(?:(?:me|us)\s+)?(?:that|this)\s+check)\b|"
    r"\b(?:within|in|terms?:?)\s+(?:\d\d|ten|fifteen|twenty|thirty|forty-?five|sixty)\s+days\b|^[^\w\n]*(?:\d\d|thirty|fifteen|ten)\s+days\W*$|[,;]\s*(?:thirty|fifteen|ten|30|15|10)\s+days\b",
    re.IGNORECASE | re.MULTILINE,
)
_OWED_NOW = when_used(r"\b(?:owed|owing|you\s+(?:still\s+)?owe|payable|(?:now|still)\s+(?:due|open|unpaid|outstanding)|(?:open|outstanding|remaining|unpaid|past[- ]due|overdue)\s+balance|balance\s+(?:due|remaining|outstanding))\b", re.IGNORECASE)
_HOW_TO_PAY = when_used(r"(?:check|cash|card|venmo|zelle)\b.*\bor\b|(?:venmo|zelle)\b|payments?\s+terms|(?:checks?\s+)?payable\s+to|(?:checks?|cheques?|them|it)\s+(?:out\s+)?(?:payable\s+)?to", re.IGNORECASE)
_OTHER_THINGS_DUE = when_used(r"\b(?:notices?|returns?|forms?|bonds?|bids?|reports?|submittals?|responses?|applications?|certificates?|waivers?|documents?|drawings?|plans|comments|answers?|renewals?)\s+(?:is|are|was|were)\s+(?:now\s+|still\s+)?(?:past\s+)?(?:due|overdue)\b[^.\n]{0,40}", re.IGNORECASE)
_MEANS = when_used(r"\b(?:checks?|cheques?|cash|zelle|venmo|paypal|by\s+card|a\s+card|pay|paying)\b", re.IGNORECASE)
_WORK_DONE = when_used(r"(?:^|[.!]\s|\n)\W{0,4}(?:\w+\W{1,3})?(?!need|attach|enclos)[a-z]{2,}ed\b|\b(?:i|we)(?:'ve|\s+have)?\s+(?:just\s+)?(?:did|put|ran|cut|[a-z]{2,}ed)\b|\b(?:is|are|was|were|all)\s+(?:\w+\s+)?(?:done|finished|complete|installed|fixed|in\b|up\b|look\w*)", re.IGNORECASE)
# The email over a file that is its bill: "bill's attached", "here is the bill for August", "your October charges".
_BRINGS_BILL = when_used(
    r"\b(?:bills?|charges|invoice|balance|premium|rent)(?:'s|\s+is|\s+are)?\s+(?:is\s+|are\s+)?(?:attached|enclosed|below|here)\b|\b(?:here(?:'?s|\s+is|\s+are)?|this\s+is|attached(?:\s+(?:is|are))?|enclosed(?:\s+(?:is|are))?|find|sending(?:\s+you)?|see)\s+(?:attached\s+|enclosed\s+)?"
    r"(?:the|your|my|our|a)\s+(?:[\w']+\s+){0,3}?(?:bill|charges|tab|invoice)\b|\bcharges\s+for\s+your\b|\bnew\s+bill\b",
    re.IGNORECASE,
)

# --- What makes it no bill to pay -----------------------------------------------------------------------------------------------------

_REST = r"(?:[^.?!\n]|\.(?=\d))"
_NOT_OWED = when_used(
    # A price still to be agreed.
    r"\b(?:quot(?:e|es|ed|ation)|estimat(?:e|es|ed)|proposals?|bids?|bidding|pro[\s-]?forma|price\s+(?:list|increase|change|sheet)|(?:new|our|the)\s+pricing|pricing\s+(?:is|for|attached|below)|ballpark|budget(?:ed|ing|s)?|rough\s+(?:number|figure))\b|"
    r"\b(?:would|could|might)\s+(?:be|run|cost|come\s+to|charge)\b" + _REST + r"{0,20}\d|\bif\s+you(?:'d|\s+would)?\s+(?:want|like|decide|approve|agree|accept|choose|go\s+ahead|sign|order|book|say\s+(?:yes|go))\b" + _REST + r"{0,60}|"
    r"\b(?:good|valid|holds?|firm)\s+(?:for\s+\d+\s+days|until|through)\b|\b(?:let\s+me\s+know|tell\s+me)\s+(?:if\s+you\s+(?:want|'d\s+like)|whether\s+to\s+(?:go\s+ahead|proceed|order))\b|\b(?:can|could|will)\s+do\s+(?:it|the\s+\w+|this|that)\s+for\b|"
    r"\b(?:ok(?:ay)?|okay|approval|go-?ahead|green\s+light)\s+to\s+(?:order|proceed|start|go\s+ahead|schedule)\b|\bbefore\s+(?:i|we)\s+(?:order|start|proceed|schedule|book)\b|"
    # Paid, or it pays itself.
    r"\b(?:has|have|was|were|is|been|already|all)\s+(?:already\s+|now\s+|been\s+)*paid\b(?!\s+(?:late|short|by\s+(?!check|card|ach)|\$?\d))|\bpaid\s+(?:in\s+full|with|via|from|on|today|yesterday|by\s+(?:check|card|visa|ach|phone))\b|\bpaid\s*[:!]|\bamount\s+paid\b|\b(?:we|i)\s+(?:have\s+)?received\s+(?:your\s+)?(?:payment|check)\b(?!" + _REST + r"{0,60}\b(?:short|but|leaves|partial))|"
    r"\b(?:will|to|be|was|were|been|automatically|we)\s+(?:be\s+|automatically\s+|have\s+)?(?:charged?|debit(?:ed)?|draft(?:ed)?|withdrawn?|deduct(?:ed)?|billed)\b" + _REST + r"{0,50}\b(?:card|bank|checking|visa|mastercard|amex|account\s+ending|on\s+file|automatically)\b|\b(?:charged|billed)\s+to\s+(?:your\s+|the\s+)?(?:\w+\s+){0,2}?(?:card|visa|mastercard|amex)\b|"
    r"\b(?:card|visa|mastercard|amex)\s+(?:on\s+file|ending)\b|\bauto-?\s?(?:pay|draft|debit)\b|\bno\s+(?:payment|action|money)\s+(?:is\s+)?(?:due|needed|required|necessary)\b|\b(?:nothing|not|no\s+longer)\s+(?:is\s+)?(?:due|owed|owing)\b|\bnot\s+a\s+(?:bill|invoice)\b|\bfor\s+your\s+(?:records|files|information)\b|\breceipt\s+(?:for|from|attached|number|no\b|#)|"
    r"\b(?:is|are)\s+(?:no|not)\s+charge\b|\bdon't\s+pay\b|\bdo\s+not\s+pay\b|\bhold\s+(?:off|payment|the\s+(?:check|payment))\b|\b(?:disregard|ignore)\s+(?:the|my|our|this|that|yesterday's)\s+(?:bill|invoice|email|notice|last|earlier|previous)\b|"
    # The reader's own money: a credit, a refund, what somebody pays or owes them.
    r"\b(?:refund(?:s|ed|ing)?|rebate|credit\s+(?:memo|note|of|balance|on)|reimburs\w+|overpa(?:id|yment)|payout|dividend|settlement\s+offer)\b|\b(?:we|i|they)(?:'ll|\s+(?:still\s+)?|\s+will\s+|\s+can\s+)\s*owe\s+you\b|\byou(?:'re|\s+are|\s+were)\s+(?:owed|due\s+(?:a|back)|getting)\b|"
    r"\b(?:we|i)(?:'ll|'re|'ve|\s+will|\s+are|\s+have|\s+can|\s+could)?\s+(?:be\s+)?(?:cut(?:ting)?|mail(?:ing|ed)?|send(?:ing)?|sent|issu(?:e|ing|ed)|releas(?:e|ing|ed)|pay(?:ing)?|process(?:ing|ed)?|wir(?:e|ing|ed))\s+(?:you\s+|out\s+)?(?:a|the|your|you)?\s*(?:check|payment|invoice|ach|wire|draw|retainage)\b|"
    r"\b(?:received|got|seen|find|have|locate|process\w*|approv\w*|need)\s+(?:\w+\s+)?your\s+(?:invoice|bill)\b|\byour\s+invoice\s+(?=\S*\d)|\byour\s+(?:invoice|pay\s+app\w*|draw|application|estimate|bill)\s+(?:#|no|number|for|of|dated|is\s+(?:approved|short|wrong|missing)|was|has|came|doesn't)|\b(?:our|my)\s+(?:payment|check|deposit)\s+(?:of|for|to\s+you|went|is\s+(?:in|on)|was)\b|\bhow\s+much\s+(?:do|did|does|would|will)\b|\bdo\s+(?:i|we)\s+(?:still\s+)?owe\b|"
    # An order, a gift, wages, a sum that is only told.
    r"\border\s+(?:confirm\w*|summary|has\s+shipped|received|total)\b|\bthank(?:s|\s+you)\s+for\s+your\s+order\b|\byour\s+order\s+(?:is|has|was|will|\#)|\b(?:donat(?:e|ion|ions|ing)|pledge|would\s+you\s+consider|consider\s+(?:a|making|sponsoring|supporting)|suggested\s+gift)\b|"
    r"\bpayroll\s+(?:register|tax(?:es)?|run|is|date|for|reports?)\b|\b(?:paycheck|pay\s+stub|garnish\w*|per\s+diem|time\s?sheet|a\s+raise|salary|401\(?k\)?|gift\s+cards?|bitcoin|crypto\w*)\b|\bexpense\s+report\b|\bmy\s+(?:own\s+)?(?:card|expenses|mileage)\b|\bout\s+of\s+(?:my\s+own\s+)?pocket\b|"
    r"\b(?:i'll|we'll|we\s+will|i\s+will|will|going\s+to)\s+(?:send|bill|invoice|mail|get|email|forward)\s+(?:you\s+)?(?:the|a|an|our|my|your|for|it)\s*(?:\w+\s+)?(?:bill|invoice|one|statement|final|separately|later|at\s+the\s+end)\b|\b(?:bill|invoice)\s+(?:to\s+follow|will\s+follow|is\s+coming|will\s+come|coming)\b|"
    r"\bdraft\s+(?:invoice|bill|copy|version|for)\b|\bfor\s+(?:your\s+)?(?:review|approval)\s+(?:before|only)\b|\bchange\s+order\s+(?:request|for\s+(?:your\s+)?(?:approval|signature))\b|\b(?:sign\w*|return|need|send)\b" + _REST + r"{0,40}\bwaivers?\b|\b(?:purchase\s+order|po)\s+(?:#\s?\S+\s+)?(?:attached|to|is)\b|\b(?:policy|coverage)\s+limits?\b|"
    # Somebody takes the money himself, or sends it; a tax return to file; a dispute.
    r"\bdirect\s+debit\b|\b(?:don't|do\s+not)\s+(?:need|have)\s+to\s+(?:do|pay)\b|\bnothing\s+(?:for\s+you|you\s+need)\s+to\b|\bpayment\s+(?:has\s+been\s+|was\s+)issued\b|\bremittance\s+advice\b|\b(?:mailed|sent|issued|cut)\b" + _REST + r"{0,30}\b(?:check|ach|wire)\s+(?:no\.?\s*|\#\s*)?\d|"
    r"\b(?:check|ach|wire)\s+(?:no\.?\s*|\#\s*)?\d+\b" + _REST + r"{0,40}\b(?:mailed|sent|went\s+out|on\s+its\s+way)\b|^" + _REST + r"{0,20}\bmailed\b|\byou\s+should\s+(?:see|have|get)\s+it\b|\b(?:tax\s+return|return\s+(?:amount|status|has\s+not|must\s+be\s+filed))\b|\breturns?\s+(?:is|are|must)\s+(?:due|be\s+filed)\b|\bdeducted\s+from\b|\bdispute\s+(?:opened|fee)\b|\bunclaimed\s+property\b|\bescheat\w*|\buncashed\b|\bproposed\s+(?:\w+\s+)?(?:tax|assessment|penalty)\b|"
    r"\b(?:we|i)(?:'ll|\s+will|\s+are\s+going\s+to|\s+am\s+going\s+to)\s+(?:pay|drop\s+(?:it|the\s+check)|bring\s+(?:it|the\s+check))\b|\b(?:our|my)\s+rent\b|\bbonus(?:es)?\b|"
    r"\bsign\w*\b" + _REST + r"{0,40}\b(?:release|lien)\b|\b(?:starting|beginning|effective)\s+(?:in\s+|on\s+)?(?:next|jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)" + _REST + r"{0,60}\$|\bcountersign\w*",
    re.IGNORECASE,
)
# Somebody else owes it, or owes it to the reader; it is offered, and paid only by who takes it; it falls due once something has
# happened; the bank writes about a check the reader took in.
_NAME = r"(?-i:(?!(?:We|I|You|It|This|That|They|Our|Your|The|Invoice|Balance|Payment|Bill|Account)\b)[A-Z][\w&'-]{1,60})"
_NOT_YOURS = when_used(
    r"\b(?:" + _NAME + r"|he|she|they|(?:the|a|your|our)\s+(?:tenants?|buyers?|customers?|clients?|owners?|homeowners?|renters?)(?:\s+(?:in|at|of|from)\s+\w+(?:\s+\w+)?)?)\s+(?:(?:still|just|also)\s+)?(?:has|have|had)(?:n't|\s+not|\s+still\s+not|\s+never)\s+(?:yet\s+)?paid\b|"
    r"\b(?:due|owed|owing|payable)\s+(?:to\s+you\b|from\s+(?!you\b|your\b))|\b(?:do|would)\s+you\s+(?:want|like)\s+(?:me|us)\s+to\s+(?:file|collect|sue|chase|call|send\s+(?:a|the|them|him|her|another)\s+(?:\w+\s+)?(?:letter|notice|demand|reminder))\b|"
    r"\b(?:court|judge)\b" + _REST + r"{0,40}\bfor\s+you\b|\byour\s+(?:retainage|retention|draw|proceeds)\b|\bchecks?\s+(?:that\s+)?you\s+deposited\b|\b(?:you\s+(?:may|might|could)\s+be\s+(?:owed|entitled)|you\s+can\s+claim|debtors?|(?:just\s+)?reply\s+yes|say\s+the\s+word|if\s+(?:we|you)\s+(?:go|went)\s+with)\b|\b(?:is|are)\s+not\s+(?:yours|your\s+charge)\b|\bdon't\s+include\s+it\b|"
    r"\b(?:i|we|he|she|they|my\s+\w+|our\s+\w+)(?:'ll|\s+will|'re\s+going\s+to|\s+is\s+going\s+to)\s+(?:drop|bring|mail|send|put|leave|run|hand)\b" + _REST + r"{0,25}\b(?:check|cheque|payment)\b|\b(?:i|we)\s+(?:will|can|could|would)(?:\s+not|n't)?\s+(?:be\s+)?(?:send(?:ing)?|pay(?:ing)?)\s+(?:you|a\s+check|half|it)\b|\b(?:could|can|may)\s+(?:we|i)\s+(?:pay|send)\b|"
    r"\b(?:for\s+sale|first\s+come|come\s+(?:and\s+)?see|happy\s+to\s+show|asking\s+(?:price\b|\$)|if\s+you're\s+interested|rsvp|register\s+(?:by|now|today|online|at|early)|registration\s+(?:is\s+(?:now\s+)?open|open|opens)|early\s+registration|pre-?approved|tickets\s+(?:are|cost)|"
    r"join\s+(?:us\b|the\b|our\b|now|today)|when\s+you\s+(?:join|sign\s+up|register|enroll|book|order|apply|check\s+out)|(?:to|we(?:'ll|\s+will))\s+(?:reserve|hold|save|book)\s+(?:your|a|the|you)\b" + _REST + r"{0,20}\b(?:seats?|spots?|places?|dates?|tables?|slots?))\b|"
    r"\b(?<!came )(?<!now )(?:due(?!\s+date\b)|payable|payments?(?!\s+(?:received|made|postmarked|arriving)\s+after\b))\b" + _REST + r"{0,50}\b(?:once|when|(?<!-)only|(?:if|unless)\s+(?:approved|awarded|accepted|it\s+passes)|after\s+(?!which\b|payment\b(?!\s+(?:of|from|by)\b)|(?:the\s+)?\d|the\s+(?:due|grace))|(?:at|upon|on)\s+(?:closing|signing|binding|renewal|award|acceptance|booking))\b(?!\s+(?:possible|convenient|you\s+(?:can|get|have|run|do)|ready))|"
    r"\bloan\b" + _REST + r"{0,30}\b(?:approved|offer|closing)\b|\b(?:sign|reply|click)\s+to\s+accept\b",
    re.IGNORECASE,
)
# The reader is asked whether to do it at all: then a sum that nobody calls owed is its price.
_YOUR_CHOICE = when_used(
    r"\b(?:shall|should)\s+(?:i|we)\b|\bdo\s+you\s+want\s+(?:me|us|it|to)\b|\bwould\s+you\s+like\s+(?:me|us|it|to)\b|\bok(?:ay)?\s+to\s+go\b|\bare\s+you\s+(?:still\s+)?(?:in|interested|good\s+with|wanting|looking)\b|\blet\s+me\s+know\s+(?:which|if\s+that\s+works)\b|\b(?:adds?|would\s+add)\s+\$|\bcan\s+have\s+it\s+done\b", re.IGNORECASE
)
# What a bill may say beside itself without being any the less one.
_FINE = when_used(
    # The pay-by-itself that isn't on, and the payment that didn't come.
    r"\b(?:not|isn't|aren't|no)\s+(?:\w+\s+){0,2}?(?:enrolled|set\s+up|signed\s+up|active)\b[^.\n]{0,40}|\b(?:auto-?\s?pay|automatic\s+payment)\s+(?:is\s+not|isn't|not)\b[^.\n]{0,40}|\b(?:switch\w*\s+to|sign\s+up\s+for|enroll\s+in|set\s+up|try)\s+(?:\w+\s+)?auto-?\s?pay\b[^.\n]{0,40}|"
    r"\b(?:not|never|n't)\s+(?:yet\s+)?(?:been\s+|be\s+)?paid\b|\b(?:if|when|once|until|unless|must|should|can|to)\s+(?:\w+\s+){0,2}?(?:be\s+)?paid\b|\bsee\s+(?:that\s+)?it's\s+been\s+paid\b|"
    r"\b(?:need|require|want|ask\s+for)\s+(?:a\s+|your\s+)?(?:credit\s+)?card\s+on\s+file\b|\b(?:don't|do\s+not|no\s+longer)\s+have\s+(?:a\s+|your\s+)?(?:valid\s+)?(?:credit\s+)?card\s+on\s+file\b|\bno\s+card\s+on\s+file\b|"
    r"\b(?:auto-?\s?pay|automatic\s+payments?)\s*(?:is\s+|:\s*)?(?:currently\s+)?(?:turned\s+|switched\s+)?off\b(?!\s+(?:for|on)\b)[^.\n]{0,40}|\bpaid\s*:\s*\$?\s?0(?:\.00)?(?![\d.,])|"
    r"\bnothing\s+(?:will|is|was|has)\s+(?:be(?:en)?\s+)?(?:charged|billed)\b[^.\n]{0,40}|"
    # The receipt for a cost it passes on, hours told by their job, how the hours come to the sum, and its own waiver.
    r"\(\s*(?:\w+\s+)?receipt\s+(?:is\s+)?attached\s*\)|(?<![\d.,$])\d{1,2}(?:\.\d\d?)?\s*(?:hrs?\s*|hours?\s*)?\((?!\s*(?:estimate|quote|bid|proposal|our|my))(?![^()\n]{0,80}\b(?:paid|receipt|card|credit\w*|refund\w*))[^()\n]{1,80}\)|\bfor\s+your\s+records,?\s+(?=that's\s+(?:\w+\s+){0,2}hours?\b)|"
    r"\b(?:attaching|attached|enclosed|enclosing|sending)\s+(?:is\s+)?(?:our|my)\s+(?:\w+\s+){0,3}?waiver\b[^.\n]{0,60}|"
    # What it says of another job, or of the next one.
    r"\bif\s+you(?:'d|\s+would)?\s+(?:like|want)\s+(?:(?:the\s+)?same|us\s+back|to\s+(?:come|join|attend|see|talk|discuss)|a\s+copy|copies)\b[^.\n]{0,60}|\bplease\s+(?:quote|include)\b[^.\n]{0,40}|\b(?:quote|estimate|proposal|price)\b[^.\n]{0,40}\b(?:separate\w*|seperate\w*|next\s+week|to\s+follow|will\s+(?:come|follow))\b|"
    r"\b(?:half|part|a\s+third|\d\d\s?%)\s+(?:of\s+it\s+)?(?:was|has\s+been|is)\s+paid\s+(?:as|for)\s+(?:a\s+|the\s+|your\s+)?deposit\b|"
    r"\bdeposit\s+(?:you\s+)?(?:already\s+)?(?:was\s+|has\s+been\s+)?paid\b|\bafter\s+(?:the\s+|your\s+)?deposit\b|"
    r"\b(?:last|previous|prior|earlier|august|july|june|may|september)\s+(?:month's\s+)?(?:one|bill|invoice|payment|balance|rent)\s+(?:was|is|has\s+been)\s+paid\b[^.\n]{0,40}|"
    r"\b(?:as|per|same\s+as|matches|under|on|to|from|than|within)\s+(?:the\s+|our\s+|my\s+|your\s+)?(?:\w+\s+){0,2}?(?:quote|estimate|proposal|bid)\b[^.\n]{0,20}|\bof\s+(?:the|our)\s+\$[\d,.]{1,14}\s+(?:quote|estimate|proposal|bid)\b|\b(?:as|we|i|had|originally)\s+(?:quoted|estimated|bid)\b|\bthan\s+(?:(?:we|i|was|were|had|first|originally|been)\s+){0,3}(?:estimated|quoted|budgeted)\b|\b(?:quoted|estimated)\s+(?:you|price|at|earlier)\b|\b(?:real\s+estate\s+)?tax\s+estimate\b|\bcam\s+estimate\b|\bestimated\s+(?:annual\s+)?premium\b|"
    r"\bif\s+(?:you|u)\s+want\s+to\s+(?:just\s+)?(?:do\s+it\s+(?:on|in|by|with)|leave|mail|drop|pay|put|send)\b[^.\n]{0,60}|"
    r"\b(?:if|in\s+case)\s+(?:you\s+have\s+already|you've\s+already|you\s+already|payment\s+has|it\s+has|already)\b[^.\n]{0,120}|\b(?:a\s+)?receipt\s+will\s+follow\b|\bunless\b[^.\n]{0,80}\bpaid\b",
    re.IGNORECASE,
)
# "What does the $400 cover?", "Did I miss your bill for $90?" - the reader is asked; it isn't said that they owe it. "Would
# October 8 suit you for the balance?", "Can you get it out this week?" ask for the money.
_ASKS_FOR_MONEY = when_used(r"\b(?:pay|paid|(?<!you )checks?|cheques?|payment|balance|get\s+(?:it|that|this)|suit|work\s+for\s+you|include\s+it|swing|mail|settle|remit|take\s+care)\b", re.IGNORECASE)


@dataclass(frozen=True)
class PlainBill:
    """A bill that is only said: what is owed, and whether it is a statement or a reminder of one."""

    amount: float | None  # None for a total of which only a part may be read ("Total: $24 960.00")
    reminds: bool = False
    due: str = ""  # the day it is wanted by, when asked_sums.py read it, with the number it goes by
    number: str = ""
    # It lays out what is asked, so whatever else the mail sounds like ("unsubscribe", "audit"), it is a bill.
    laid_out: bool = False
    several: int = 0  # how many accounts it lists, each with its own sum and day


_REMINDS = when_used(
    r"\b(?:reminder|(?:second|2nd|third|3rd|final|last|past[- ]due)\s+notice|past\s+due|overdue|days\s+late|still\s+(?:open|unpaid|outstanding|owed?|due|showing|haven't|waiting)|unpaid|statement|following\s+up|checking\s+(?:in|on)|"
    r"(?:haven't|have\s+not|hasn't|not)\s+(?:yet\s+)?(?:been\s+)?(?:received|seen|gotten|got|paid))\b",
    re.IGNORECASE,
)


def reminds(subject: str, own: str) -> bool:
    """Whether a bill's email asks again for what an earlier one asked for."""
    return bool(_REMINDS.search(f"{_straight(subject)}\n{_straight(own)[:MOST]}"))


def _open_items(text: str) -> int:
    """How many charges a statement lists that no payment took off: lines with a day on them."""
    charges: list[float] = []
    taken: list[float] = []
    for line in text.split("\n"):
        if not re.search(r"\b\d{1,2}[/-]\d{1,2}[/-]\d{2,4}\b|^\W*\d{1,2}/\d{1,2}\b|\b\d{1,2}[- ](?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)|\b(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+\d", line, re.IGNORECASE):
            continue
        figures = [_value(match.group("sum")) for match in _EVERY_SUM.finditer(line.replace("-", " "))]
        if not any(figures):
            continue
        if re.search(r"\b(?:payments?|pmt|credit|cm|received|check|ck)\b", line, re.IGNORECASE):
            taken += figures
        elif not re.search(r"\b(?:forward|due|as\s+of|statement|pay\s+by|late)\b(?!\s*$)", line, re.IGNORECASE):
            charges.append(next(figure for figure in figures if figure))
    return sum(1 for charge in charges if charge not in taken)


# "Statement of deliveries, August": what one bill is for, not an account's open items.
_STATEMENT = when_used(r"\bstatement\b(?!\s+(?:of|for)\s+(?:(?:professional\s+)?services?|deliver(?:y|ies)|hours|work|charges|fees)\b)", re.IGNORECASE)


# "Came through as $262.50. That leaves $87.50": a part of it was paid, and the rest is owed.
_PART_PAID = when_used(r"\b(?:deposit|leaves|leaving|short|remaining|remainder|balance|still|older)\b", re.IGNORECASE)


def _settled(subject: str, own: str) -> bool:
    return to_pay.said_to_be_paid(subject, own) and not (_PART_PAID.search(own) and _found(_OWED, _straight(own)[:MOST]))


def lists_several(text: str) -> bool:
    """Whether it is a statement of several open items: each of those is a bill of its own."""
    return bool(_STATEMENT.search(text)) and _open_items(_straight(text)[:MOST]) > 1


# "We raised $500! Venmo @pta to join": money collected, not a bill. A handle under it is then no way of asking.
_COLLECTED = when_used(r"\bwe(?:'ve|\s+have)?\s+raised\s+\$|\b(?:everyone|we\s+all)\s+chipped\s+in\b", re.IGNORECASE)
_HANDLE = when_used(r"\b(?:venmo|zelle)\b(?:\s+(?:to|me\s+at))?[ :]{0,3}(?=@\w|\(?\d{3}\)?[-. ]\d{3}[-. ]?\d|\d{3}-\d{4}\b)", re.IGNORECASE)


_ASKING_WORD = when_used(r"\b(?:please|pls|kindly|send|pay)\b|\b(?:venmo|zelle)\s+(?:me|us|to)\b", re.IGNORECASE)
# "Leaves $500. Please send it when you can.": "it" is the sum just named, and nothing after names something else.
_SEND_THE_SUM = when_used(
    r"\$\s?\d[\d,]{0,12}(?:\.\d\d)?(?:[ \t]+(?:left|due|total|in\s+all|even))?[ \t]{0,2}[.,;!-]{0,2}\s{1,4}please\s+send\s+(?:it|that)\s+"
    r"(?:when|whenever)\s+(?:you\s+(?:can|get\s+a\s+chance)|convenient)\b(?=[ \t]*(?:[.!]|,?\s*thank|\n|$))",
    re.IGNORECASE,
)


def _handle_asks(part: str) -> bool:
    """A Venmo or Zelle handle asks for money beside the sum or an asking word, not as a line under a name."""
    return bool(_HANDLE.search(part) and (_EVERY_SUM.search(part) or _ASKING_WORD.search(part)))


def _wants_paying(text: str, how: str = "") -> bool:
    """Whether a text asks for the money. A sum it calls owed asks by itself ("Total owed $753.60"), but not
    on a statement, which only tells. Of a sum with no name at all ("$1,900, cash or check") a way to pay it says only what it costs."""
    if how == "owed" and not _STATEMENT.search(text) and any(_OWED_NOW.search(part) and not part.rstrip().endswith("?") for part in _pieces(text)):
        return True
    text = _OTHER_THINGS_DUE.sub(" ", text)
    if _COLLECTED.search(text):
        text = _HANDLE.sub(" ", text)
    done = bool(_WORK_DONE.search(text) or _WORKED_OUT.search(text) or worked_out(text) is not None)
    if done and how == "total" and _MEANS.search(text) and "?" not in text:
        return True  # "Rail is up and painted, total 690. Zelle or a check by mail."
    only_how = how == "only" and not done
    if _SEND_THE_SUM.search(unwrap(text)) or (not only_how and any(_handle_asks(part) for part in _pieces(text))):
        return True
    return any(
        any(not (only_how and _HOW_TO_PAY.match(found.group(0))) for found in _PAY_ME.finditer(part)) and not (part.rstrip().endswith("?") and not _ASKS_FOR_MONEY.search(part))
        for part in _pieces(text)
    )


def _pieces(text: str) -> list[str]:
    return [*(part for line in text.split("\n") for part in sentences(line)), *sentences(unwrap(text))]


_NOBODY_OWES = when_used(
    r"\bwould\s+you\s+(?:please\s+)?consider\b|\b(?:donat(?:e|ion|ions|ing)|pledges?)\b|\bprice\s+(?:list|increase|change)s?\b|\bnew\s+prices\b", re.IGNORECASE
)
_NOT_YET_ONE = when_used(r"\b(?:this|it)\s+is\s+not\s+(?:yet\s+)?(?:an?|the)\s+(?:final\s+)?(?:assessment|bill|invoice|demand\s+for\s+payment)\b"
    r"|\b(?:nothing|no\s+(?:payment|action))\s+(?:is\s+)?(?:to\s+pay|due|needed|required)\s+(?:with|on|for)\s+this\s+(?:notice|letter|e-?mail|message)\b", re.IGNORECASE)
# A balance confirmation for the auditors. Not "If you have already paid, this is not a request for payment".
_NO_REQUEST = when_used(
    r"(?:^|(?<=[.!?\n]))(?:(?!\b(?:if|unless|where)\b)[^.!?\n]){0,80}?\b(?:(?:this|it|confirmation|letter)\s+is\s+not\s+(?:an?\s+)?(?:request|demand)\s+for\s+payment|"
    r"(?:this|it)\s+is\s+(?:sent\s+)?for\s+audit(?:ing)?\s+(?:confirmation\s+)?purposes\s+only|"
    r"do\s+not\s+send\s+(?:any\s+)?(?:payments?|remittances?)\s+to\s+(?:the|our)\s+auditors)\b(?![^.!?\n]{0,40}\b(?:if|unless|where)\b)",
    re.IGNORECASE,
)
# What a real bill says as well: it asks to be paid, or names its day. The words above are then about something else.
_ASKS_TO_BE_PAID = when_used(
    r"\b(?:please|kindly)\s+(?:pay|remit|settle)\b|\bnet\s+\d|\bdue\s+date\b|"
    r"\b(?:due|payable)\s+(?:(?:is|on|by|before|in|within|upon)\s+)*(?:receipt|\d|(?:jan|feb|mar|apr|may|june?|july?|aug|sep|oct|nov|dec)[a-z]*\.?\s+\d)",
    re.IGNORECASE,
)
# A balance to be confirmed: without it, the words above are said of some paper sent with a bill.
_TO_CONFIRM = when_used(r"\b(?:this|balance|audit)\s+confirmation\b|\b(?:confirm|verify)\b[^.!?;]{0,100}?\b(?:balances?|owed|owing|owe)\b", re.IGNORECASE)
# A bill with its number is let go only by a letter that names the auditors.
_NAMES_A_BILL = when_used(r"\binvoice\s*(?:no\.?|number|#)?\s*:?\s*[\w-]{0,12}\d", re.IGNORECASE)
_AUDITORS = when_used(r"\bauditors?\b", re.IGNORECASE)
_OWED_AT_ALL = when_used(r"\b(?:invoices?|amount\s+due|balance\s+due|you\s+owe|past\s+due|overdue|total\s+due)\b", re.IGNORECASE)


def nobody_owes(subject: str, own: str) -> bool:
    """Whether an email names a sum and how to pay it, and yet it is a gift asked for, a price told, or one the reader is asked
    about first, or somebody else's debt."""
    said = f"{_straight(subject)}\n{_straight(own)[:MOST]}"
    if _NOBODY_OWES.search(said) and not _OWED_AT_ALL.search(said):
        return True
    if who_owes._NUMBERS_ONE.search(said):
        return False  # it names an invoice: that is read as one
    return _not_the_readers(said) or (bool(_YOUR_CHOICE.search(said)) and amount_said(said)[1] == "only" and not _WORK_DONE.search(said))


def no_bill_yet(own: str) -> bool:
    """Whether a notice says itself that it is no bill: "This is not an assessment yet", "Nothing to pay with this notice"."""
    text = _straight(own)[:MOST]
    if _NOT_YET_ONE.search(text):
        return True
    if not (_NO_REQUEST.search(text) and _TO_CONFIRM.search(text)) or _ASKS_TO_BE_PAID.search(text):
        return False
    return bool(_AUDITORS.search(text)) or not _NAMES_A_BILL.search(text)


# "Balance: $145.00" on a line of its own, "Please pay this amount: $813.13": a bill's, also over "leave us a review".
_SUM_LINE = when_used(r"^[^\S\n]*(?:please\s+pay\s+this\s+amount|(?:total\s+)?balance|(?:total\s+)?(?:amount|balance|total)\s+due)\b[^:\n$]{0,20}:[^\S\n]*\$\s?\d", re.IGNORECASE | re.MULTILINE)


# "The deposit is paid, the balance of X is due": what is paid is the deposit, and the balance is still a bill.
_DEPOSIT_IN = when_used(r"\bdeposit\s+(?:is|was|has\s+been)\s+paid(?=[,;]\s{0,3}(?:(?:and|so)\s+)?the\s+(?:balance|rest|remainder)\b)", re.IGNORECASE)


_PARTS_ASKED = when_used(r"\b(?:please|kindly)\s+pay\b|\bpayments?\s+(?:is|will\s+be)\s+(?:due\s+|payable\s+)?in\b|\bpayable\s+in\b", re.IGNORECASE)


def of_mail(subject: str, own: str, *, asked: bool = False, as_of: date | None = None) -> PlainBill | None:
    """The bill an outsider's own words are, or None. ``own``: what they wrote, without the thread under it.
    ``asked``: a colleague who passes it on asks to have it paid."""
    if not own.strip() or not re.search(r"\d", own):
        return None
    own = own[: 4 * MOST]  # what says that it is paid, or pays itself, is looked for further on than the sum
    text = _straight(own)[:MOST]
    said = _DEPOSIT_IN.sub(" ", _FINE.sub(" ", f"{_straight(subject)}\n{text}"))
    deposit = _deposit(f"{_straight(subject)}\n{text}")
    # Payable in parts: the bill is the whole sum, not the one part that is called owed (part_payments.py).
    from controller_inbox import part_payments

    parts = part_payments.whole(text, as_of or date.today())
    in_parts = bool(parts and parts[0]) and (deposit is not None or asked or bool(_PARTS_ASKED.search(text)) or _wants_paying(text))
    if deposit is not None or in_parts:
        said = _OF_AN_ORDER.sub(" ", said)
    if _NOT_OWED.search(said) or no_bill_yet(own) or _NOT_OWED.search(" ".join(said.split())) or lists_several(f"{subject}\n{text}"):
        return None
    if (mail_words.sells(own) and not (_SUM_LINE.search(text) and _PAY_ME.search(text))) or mail_words.pitches(own) or mail_words.pays_you(subject, own) or mail_words.invoice_to_come(own):
        return None
    if who_owes.owed_to_you(subject, own) or _settled(subject, own) or who_owes.wants_your_invoice(subject, own) or who_owes.sends_you_money(subject, own):
        return None
    if to_pay.nothing_owed_by(subject, own, own) or mail_words.money_moved(own) or _not_the_readers(f"{_straight(subject)}\n{text}"):
        return None
    if in_parts:
        return PlainBill(parts[0], reminds(subject, own), parts[1] or None)
    if deposit is not None:
        return PlainBill(deposit, reminds(subject, own))
    amount, how = amount_said(text)
    if amount is None and re.search(r"\$\s?\d", subject):
        amount, how = amount_said(subject)
    if amount is None and _A_PREMIUM.search(subject):
        amount, how = amount_said(f"{subject}\n{text}")  # "Your premium is due", over "Minimum due: $612.00"
    if amount is None and as_of and (asked or _wants_paying(text)):
        from controller_inbox.bills_in_blocks import told_apart

        if rows := told_apart(own, as_of):  # "Please pay these:" over a table of invoices that writes no "$"
            return PlainBill(round(sum(row.amount for row in rows), 3), reminds(subject, own), min((row.due for row in rows if row.due), default=None), several=len(rows))
    if amount is None and (asked or _wants_paying(text)) and money.cut_sums(money.with_commas(text)):
        return PlainBill(None, reminds(subject, own))
    if amount is None or (how == "only" and _YOUR_CHOICE.search(said) and not _WORK_DONE.search(text)) or not (asked or _wants_paying(text, how)):
        return None
    return PlainBill(amount, reminds(subject, own))


_NO_BILL_PAPER = when_used(
    r"\b(?:quot(?:e|ation)|estimate|proposal|bid|purchase\s+order|change\s+order|engagement|packing\s+(?:slip|list)|delivery\s+ticket|receipt|credit\s+(?:memo|note)|remittance|waiver|agreement|amendment|subcontract|contract\b(?!\s*(?:no|#|price|\d))|certificate|application|report|"
    r"schedule|budget|register|time\s?sheet|form\s+w-?9|order\s+(?:confirmation|acknowledg\w+)|sales\s+order|price\s+list|policy\s+declarations?|bank|payroll|minutes|warranty|questionnaire|worksheet|inspection|settlement|notice\s+of)\b",
    re.IGNORECASE,
)


_OF_ACCOUNT = when_used(r"\bstatement\s+of\s+account\b|\baccount\s+statement\b|\b(?:over\s+)?(?:30|60|90)\s+days\b[^\n]{0,20}\d[\d,]*\.\d\d", re.IGNORECASE)


def of_paper(subject: str, own: str, name: str, text: str) -> PlainBill | None:
    """The bill a file is, though it gives no invoice number: it comes to a sum, and the file or the email over it wants that
    paid ("Make check to ...", "bill's attached"). ``own``: the email's own words."""
    text = _straight(text)[:MOST]
    if not re.search(r"\d", text):
        return None
    head = f"{re.sub(r'[_.-]+', ' ', name)}\n{text[:300]}"
    if _OF_ACCOUNT.search(text) and _open_items(text) != 1:
        return None  # what is open on it can't be told to be one bill
    paper, letter = _FINE.sub(" ", text), _FINE.sub(" ", f"{_straight(subject)}\n{_straight(own)}")
    if _NO_BILL_PAPER.search(_FINE.sub(" ", head)) or _NOT_OWED.search(paper) or _NOT_OWED.search(letter) or _not_the_readers(text) or _not_the_readers(f"{_straight(subject)}\n{_straight(own)[:MOST]}") or lists_several(f"{name}\n{text}"):
        return None
    if to_pay.nothing_owed_on_paper(name, text, subject, own) or _settled(subject, own):
        return None
    if not (_wants_paying(text) or _wants_paying(own)) and not _BRINGS_BILL.search(f"{letter}"):
        return None
    if not (_BRINGS_BILL.search(letter) or _wants_paying(own) or re.search(r"\b(?:bill|charges|statement)\b", f"{letter}\n{head}", re.IGNORECASE)):
        return None
    amount = amount_owed(text)
    return PlainBill(amount, reminds(subject, own)) if amount else None


def _asked(subject: str, own: str, as_of: date | None) -> PlainBill | None:
    """The bill in an outsider's words that the rules here don't know, when it is laid out as one (asked_sums.py)."""
    from controller_inbox import asked_sums

    as_of = as_of or date.today()
    if rows := asked_sums.accounts(subject, own, as_of=as_of):
        return PlainBill(round(sum(row.amount for row in rows), 2), reminds(subject, own), min(row.due for row in rows), laid_out=True, several=len(rows))
    found = asked_sums.asked(subject, own, as_of=as_of, letter=True)
    return PlainBill(found.amount, reminds(subject, own), found.due, found.number, laid_out=True) if found else None


def in_mail(subject: str, body: str, *, colleague: bool, as_of: date | None = None) -> PlainBill | None:
    """The bill an email is, in its sender's words, or, when a colleague passes one on to be paid (or with nothing said), in
    those of the email under theirs. What a colleague says they are owed themselves is no vendor's bill. ``as_of``: the day
    it was sent."""
    from controller_inbox import asked_sums
    from controller_inbox.classify import normalize_text, own_words

    subject, text = money.with_commas(normalize_text(subject)), money.with_commas(normalize_text(body))
    own = own_words(text)
    if not colleague:
        fields = asked_sums.laid_out(subject, _straight(own)[:MOST], as_of=as_of) if as_of else None
        if fields:
            return PlainBill(fields.amount, reminds(subject, own), fields.due, fields.number, laid_out=True)
        return of_mail(subject, own, as_of=as_of) or _asked(subject, own, as_of)
    under = mail_asks.handed_on(subject, text)
    if not under:
        return None
    said = bool(text[: len(text) - len(under)].strip())
    wanted = said and mail_asks.wants_it_paid(subject, text, own)
    if said and not wanted and not asked_sums.leaves_it_to_you(own):
        return None
    under = re.sub(r"(?im)^\W{0,200}(?:from|to|cc|sent|date|subject|begin forwarded.*|-+\s*(?:forwarded|original).*)\b[^\n]*$", "", under)
    subject, under = re.sub(r"(?i)^(?:\W*(?:fwd?|fw)\s*:)+\s*", "", subject), own_words(under)
    return (of_mail(subject, under, asked=wanted, as_of=as_of) if wanted or not said else None) or _asked(subject, under, as_of)


def with_bill(fields: ExtractedFields, bill: PlainBill, own: str, *, as_of: date) -> ExtractedFields:
    """An email's fields with the sum it says is owed, unless its papers or you say another, and the day it wants it by."""
    if not fields.taught.get("total") and (bill.laid_out or fields.payable is None or not fields.invoice_numbers):
        if bill.amount is None:
            return replace(fields, payable=None, amount_unsure=True)
        others = [amount for amount in fields.amounts if amount != bill.amount]
        amounts = others if others and bill.several and not bill.laid_out else [bill.amount, *others]  # what several come to is printed nowhere
        from controller_inbox import part_payments

        fields = replace(part_payments.marked(fields, bill.amount), payable=bill.amount, payable_in_file=False, amount_unsure=False, amounts=amounts[:8], not_owed=[amount for amount in fields.not_owed if amount != bill.amount], several=bill.several)
    if bill.number and not fields.invoice_numbers:
        fields = replace(fields, invoice_numbers=[bill.number])
    if bill.due and not fields.taught.get("due_date"):
        return replace(fields, due_dates=[bill.due])
    if not fields.taught.get("due_date") and (day := _said_by_itself(own, as_of) or (None if fields.due_dates else day_to_pay(own, as_of=as_of))):
        fields = replace(fields, due_dates=[day])
    return fields


# "If I could have it by October 9", "I need it by the 30th", "due the first": the day is for the money. Not "swapped on Friday".
_FOR_PAYING = when_used(r"\b(?:pay\w*|paid|due|remit\w*|checks?|cheques?|money|balance|total|owed?|settle\w*|(?:have|need|want|like|get|expect|appreciate|see)\s+(?:it|this|that))\b|\$\s?\d", re.IGNORECASE)


_PAY_WORD = when_used(r"\b(?:due|pay|payment|balance|remit)\b", re.IGNORECASE)


_BY_ITSELF = when_used(r"(?:^|[.!]\s+)by\s+(?P<day>(?:the\s+)?(?:\d{1,2}(?:st|nd|rd|th)|(?:mon|tues|wednes|thurs|fri)day|" + r"(?:jan|feb|mar|apr|may|june?|july?|aug|sept?|oct|nov|dec)[a-z]*\.?\s+\d{1,2}))\b" + _JUST_THAT, re.IGNORECASE)


def _said_by_itself(own: str, as_of: date) -> str | None:
    """"By the 5th same as always please.": the day in a sentence of its own, after the sum."""
    from controller_inbox.extract import parse_due_date

    days = {parse_due_date(match.group("day"), as_of=as_of) for match in _BY_ITSELF.finditer(_straight(own)[:MOST])} - {None}
    return days.pop() if len(days) == 1 else None


_MONTH_DAY = r"(?:jan|feb|mar|apr|may|june?|july?|aug|sept?|oct|nov|dec)[a-z]*\.?\s+\d{1,2}(?:st|nd|rd|th)?\b"
def _stops_on(text: str, as_of: date) -> set[str]:
    """The days on which something stops unless it is paid by then."""
    from controller_inbox.extract import _ANY_DATE, parse_due_date

    day = "(?:" + _ANY_DATE + "|" + _MONTH_DAY + ")"
    before = r"\b(?:on|by|before|effective)\s+(?P<day>" + day + r")\s+" + _UNLESS_PAID
    after = _UNLESS_PAID + r"(?:(?!\bnot\b|n't\b)(?:[^.]|\.(?=\d))){0,60}?\b(?:by|before)\s+(?P<day>" + day + ")"
    return {parse_due_date(match.group("day"), as_of=as_of) for pattern in (before, after) for match in re.finditer(pattern, text, re.IGNORECASE)} - {None}


def day_to_pay(own: str, *, as_of: date) -> str | None:
    """The one day a bill in plain words wants its money by, or None when it names none, or several."""
    from controller_inbox.extract import _ANY_DATE, parse_due_date, within_days
    from controller_inbox.the_day import days_said

    if day := _said_by_itself(own, as_of):
        return day
    # "Within ten days of today": counted from the day it came, not due today.
    counted = {within_days(part, as_of=as_of) for part in mail_words.sentences(_straight(own)[:MOST]) if re.search(r"(?i)\bdays?\s+of\s+today\b", part)} - {None}
    if len(counted) == 1:
        return counted.pop()
    said = {parse_due_date(match.group(1), as_of=as_of) for match in re.finditer(r"\b(?:payment|balance|total)\s+(?:is\s+)?due\b[^.\n]{0,40}?(?<!\d)(" + _ANY_DATE + ")", _straight(own)[:MOST], re.IGNORECASE)} - {None}
    # "It can go with the Oct 2 check run"
    said = said or {parse_due_date(match.group(1), as_of=as_of) for match in re.finditer(r"\b(" + _DAY + r")\s+(?:check|payment|pay)\s+run\b", _straight(own)[:MOST], re.IGNORECASE)} - {None}
    if len(said) == 1:
        return said.pop()
    days = [(one.weight, one.day) for one in days_said(own, as_of=as_of) if _FOR_PAYING.search(one.sentence) and (one.weight > 1 or _PAY_WORD.search(one.sentence))
            and not re.search(r"(?i)\bdue\s+(?:for|to\s+be)\s+(?:collect|deliver|install|inspect|servic)", one.sentence)]
    top = {day for weight, day in days if weight == max(days)[0]}
    if not top:  # "Cancelled on October 24 unless we receive it": the day it stops is the last day to pay
        top = _stops_on(" ".join(_straight(own)[:MOST].split()), as_of)
    return top.pop() if len(top) == 1 else None


# "Would you be able to send it by Wednesday?", "Can it go out by Friday?", "Could it have gone to the wrong inbox?": about the money. "Need a
# different size?", "Have you thought about climate control?": an advert's.
_FOR_IT_BY = when_used(
    r"^\W*(?=\w)(?:(?:can|could|would|will|may)\s+(?:(?:it|this|that)\b[^?]{0,20}\b(?:go\s+out|sent)|(?:i|we|you)\b[^?]{0,40}\b(?:send|get|have|receive)\s+(?:it|this|that|payment|paid|(?:the|a|your)\s+(?:payment|check)))\b[^?]{0,20}\b(?:by|before|on|this|next)\s+(?:next\s+|this\s+)?" + _DAY + r"|"
    r"(?![^?]*\b(?:us|me|we|our)\b)(?:need|running|looking|ready|tired|have\s+you\s+(?:thought|considered)|want\s+(?!(?:me|us)\b))\b)|\b(?:wrong\s+(?:inbox|address|person)|(?:being|been)\s+held)\b", re.IGNORECASE)


def asks_besides(own: str) -> bool:
    """Whether a bill's email also asks something that paying it doesn't answer: "Do you want us Wednesday or Friday?" """
    asked = mail_words.open_question(own)
    return bool(asked) and not (_ASKS_FOR_MONEY.search(asked) or _FOR_IT_BY.search(asked) or mail_words.only_about_the_bill(asked) or re.search(r"\b(?:questions?|copy|copies|receive\w*|status|when|auto-?\s?pay|paperless|thinking\s+(?:of|about))\b", asked, re.IGNORECASE))
