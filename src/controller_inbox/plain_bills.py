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

from controller_inbox import mail_asks, mail_words, who_owes
from controller_inbox.mail_words import _straight, sentences, unwrap
from controller_inbox.models import ExtractedFields

REASON = "Someone says you owe them this, and wants it paid"
MOST = 12_000  # characters read of an email or a file: a bill says what it is long before that

# --- The sums an email prints, and what it calls them ---------------------------------------------------------------------------

_MARK = r"(?:USD\s?\$?|US\$|\$)\s?"
_NUMBER = r"\d{1,3}(?:,\d{3})+(?:\.\d\d)?|\d{1,7}(?:\.\d\d)?"
# With a dollar sign, cents or a thousands mark; or (after a word that says it is money) any whole number of dollars.
_SUM = r"(?P<sum>" + _MARK + r"(?:" + _NUMBER + r")|\d{1,3}(?:,\d{3})+(?:\.\d\d)?|\d{1,7}\.\d\d)(?![\d%]|[.,]\d|\s?(?:%|percent\b))"
_ANY_SUM = r"(?P<sum>(?:" + _MARK + r")?(?:" + _NUMBER + r"))(?<!(?<![\d$.,])20[1-4]\d)(?<!(?<![\d$.,])\d)(?![\d%/:A-Za-z-]|[.,]\d|\s?(?:%|percent\b|days?\b|hours?\b|hrs?\b|weeks?\b|[ap]m\b|x\b|tons?\b|lots?\b|units?\b|items?\b|pcs\b|feet\b|ft\b|yards?\b|yds?\b|gal\w*\b|miles?\b|cases?\b|sq\b))"
# Between a word and its sum: a colon, dots, a word or two of its own.
_THEN = r"(?:[ \t]*\([^()\n]{1,20}\))?[ \t]*(?:(?:is|was|are|of|now|just|only|still|at|to|for|comes|came|the|you|a|total|today)\b[ \t]*){0,4}[:=|.\u2013\u2014_\t -]*"
_BY_A_DAY = r"[ \t]*(?:(?:by|on|before)\b[ \t:]*)?[^$\n]{3,24}?"

_OWED = re.compile(
    r"(?<![\w-])(?:you(?:r\s+company)?\s+(?:still\s+)?owe(?:\s+(?:us|me))?|(?:amount|total|sum)\s+(?:still\s+)?(?:owed|owing)|owed|owing|"
    r"(?:(?:open|outstanding|remaining|unpaid|past[- ]due|overdue|current|new|final|statement|account|total)\s+)?balance(?:\s+(?:now\s+)?(?:due|owed|owing|open|outstanding|remaining|left|payable))?(?!\s*(?:forward|brought))|"
    r"(?:amount|total|payment|premium|rent|instal+ment|fee|sum|charges|net)\s+(?:amount\s+)?(?:now\s+)?(?:due|payable|outstanding|past\s+due)|due|remaining|remainder|"
    r"(?:please|kindly)\s+(?:pay|remit|send)(?:\s+(?:us|me))?|pay\s+(?:just|only|this\s+amount)|leaves|leaving|short\s+by)\b(?:" + _THEN + _ANY_SUM + r"|" + _BY_A_DAY + _THEN + _SUM.replace("?P<sum>", "?P<sum2>") + ")",
    re.IGNORECASE,
)
_OWED_AFTER = re.compile(
    _SUM + r"(?:\s+(?:for|on)\s+[^.$\n]{1,40}?)?[,\s]+(?:(?:which|that|balance|payment)\s+)?(?:(?:is|was|are|were|falls|comes|remains|still|now|has\s+been|stays)\s+){1,3}(?:due|owed|payable|past\s+due|overdue|outstanding|open|unpaid|short|left)\b|"
    + _SUM.replace("?P<sum>", "?P<sum2>") + r"\s+(?:short|(?:still\s+)?(?:owed|owing|outstanding|unpaid|past\s+due))\b",
    re.IGNORECASE,
)
_TOTAL = re.compile(
    r"(?<![\w-])(?<!sub )(?<!sub-)(?:(?:grand\s+|your\s+)?totals?(?:\s+(?:amount|charges?|cost|bill|this\s+\w+|for\s+(?!\d)[^:$\n]{1,30}?|charged\s+to\s+(?:your\s+)?account))?|(?:comes?|came)\s+(?:out\s+)?(?:to|at)|adds?\s+up\s+to|altogether|"
    r"all\s+together|that's|that\s+(?:is|makes|comes\s+to)|(?:all\s+)?in\s+all|all\s+told|so\s+just)\b" + _THEN + _ANY_SUM,
    re.IGNORECASE,
)
_TOTAL_AFTER = re.compile(
    _SUM + r",?\s+(?:is\s+(?:the|your)\s+)?(?:(?:in\s+)?total\b(?!\s+(?:loss|of))|all\s+in\b|in\s+all\b|all\s+told|altogether|all\s+together|(?:with|incl\w*|after|plus)\s+(?:the\s+)?tax\b|even\b|for\s+(?:the\s+(?:lot|whole|job|works?)|everything|all\s+of\s+it|both|now)\b)",
    re.IGNORECASE,
)
# "202 total", where no sum has a dollar sign or cents.
_BARE_TOTAL_AFTER = re.compile(r"(?<![\w.,$/#-])(?P<sum>\d{3,6})(?:\s+(?:total|altogether|all\s+in|in\s+all|even)\b)", re.IGNORECASE)
# What it is for, called by its name: "My fee is $3,000", "a premium instalment of $1,210.40".
_NAMED = re.compile(
    r"\b(?:fee|charge|rent|premium|instal+ment|assessment|dues|payment|bill|tab|labou?r|cost|invoice|service|rental|amount|sum|draw|retainer|tuition|share)\b(?:\s+(?:for|on)\s+[^.$\n]{1,50}?)?(?:,[^.$\n]{1,40}?,)?" + _THEN + _SUM,
    re.IGNORECASE,
)
_EVERY_SUM = re.compile(r"(?<![\w.,/-])" + _SUM, re.IGNORECASE)
_LAST_ON_LINE = re.compile(r"(?:^|[ \t.:=|])(?:" + _MARK + r")?(?P<sum>" + _NUMBER + r")[ \t|]*$")
# A price for one of something, a rate, a sum off or paid, a fee for being late: none is what is owed.
_RATE_BEFORE = re.compile(
    r"(?:@|\bat|\bx|\bless|\bminus|\bper\s+\w+)\s*$|-\s*$|\b(?:deposit|payments?|paid|received|credits?|discount|sub-?total|retainage\s+held|late\s+(?:fee|charge)|service\s+charge|limit|previous\s+balance|prior\s+balance|opening\s+balance|"
    r"balance\s+forward|deductible|reserve|contract(?:\s+(?:price|sum|amount))?|budget|minimum(?:\s+(?:payment|amount))?(?:\s+due)?|over|under|up\s+to|more\s+than|less\s+than|save|refund\w*|was\s+for)\b[^.$\n]{0,24}$",
    re.IGNORECASE,
)
_RATE_AFTER = re.compile(
    r"^\s*(?:(?:/|per\b|each\b|apiece\b|ea\b|an?\s+(?:hour|day|week|yard|foot|ton|load|unit|piece|sheet|gallon|mile|lot|visit)\b|x\s?\d|late\s+(?:fee|charge)|(?:service|finance)\s+charge|deposit\b|retainer\b|credit\b|discount\b|off\b|deductible\b|limit\b|/hr)|"
    r"(?:was\s+)?(?:paid|received|credited|refunded|collected)\b)",
    re.IGNORECASE,
)


def _value(raw: str) -> float:
    return round(float(re.sub(r"[^\d.]", "", raw)), 2)


def _found(pattern: re.Pattern[str], text: str) -> list[float]:
    out = []
    for match in pattern.finditer(text):
        name = "sum" if match.group("sum") else "sum2"
        at, end = match.span(name)
        before = text[max(0, at - 60) : at].rpartition("\n")[2]
        owed = pattern in (_OWED, _TOTAL)
        lead = text[max(0, match.start() - 30) : match.start()].rpartition("\n")[2] if owed else before
        value = _value(match.group(name))
        # "The first payment of $900 is due": said to be owed, though a payment's sum mostly is one that was made.
        part = pattern is _OWED_AFTER and re.search(r"\bpayments?\s+(?:of|for)\s+$", lead, re.IGNORECASE)
        if value and (part or not _RATE_BEFORE.search(lead)) and not _RATE_AFTER.match(text[end : end + 40]):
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


def amount_owed(text: str) -> float | None:
    """What a text says is owed: the sum it calls so, else its total, else the only sum in it. None when two could be meant."""
    whole = _straight(text)[:MOST]
    texts = [whole, "\n\n".join(" ".join(part.split("\n")) for part in re.split(r"\n\s*\n", whole))] if "\n" in whole else [whole]

    def some(*patterns: re.Pattern[str]) -> list[float]:
        return [value for one in texts for pattern in patterns for value in _found(pattern, one)]

    owed, totals = some(_OWED, _OWED_AFTER), some(_TOTAL, _TOTAL_AFTER)
    if owed:
        if len(set(owed)) == 1:
            return owed[0]
        both = set(owed) & set(totals)
        return both.pop() if len(both) == 1 else None
    if not totals and not _EVERY_SUM.search(whole):
        totals = some(_BARE_TOTAL_AFTER)
    if totals:
        top = max(totals)
        if len(set(totals)) == 1 or _found(_TOTAL, whole)[-1:] == [top]:
            return top
        return None
    if (summed := column_total(whole)) is not None:
        return summed
    named = set(some(_NAMED))
    if len(named) == 1:
        return named.pop()
    every = set(_found(_EVERY_SUM, whole))
    if len(every) != 1 or named:
        return None
    # The only sum there is, but for the price of one of something: not one of a deposit, a payment and a contract.
    others = {_value(match.group("sum")) for match in _EVERY_SUM.finditer(whole)} - every
    return None if max(others, default=0) > min(every) else every.pop()


# --- Words that want it paid ---------------------------------------------------------------------------------------------------------

_DAY = mail_words._DAY_SAID
_PAY_ME = re.compile(
    r"\b(?:please|kindly|pls)\s+(?:(?:just|also)\s+)?(?:pay|remit|settle|mail|send\s+(?:(?:me|us|in|along)\s+)?(?:(?:the|a|your|my|our)\s+)?(?:\w+\s+)?(?:checks?|cheques?|payment|balance|remaining|remainder|rest|\$)|include\s+(?:the\s+)?(?:account|unit|lot|invoice|policy|permit|suite))\b|"
    r"\b(?:mail|send|drop\s+off|leave|bring|cut|write|get)\s+(?:(?:me|us|him|her)\s+)?(?:a|the|your|my)\s+(?:check|cheque|payment)\b|\b(?:mail|send|drop)\s+(?:it|that|payment|checks?)\s+(?:off\s+)?(?:to|at|by|over)\b|"
    r"\b(?:checks?|cheques?|them|it)\s+(?:out\s+)?(?:payable\s+)?to\s+(?!you\b|your\b)(?=[A-Z])|\bpayable\s+to\b|\bremit\s+to\b|\bremittance\s+(?:address|to)\b|"
    r"\bpay(?:able)?\s+(?:me\s+|us\s+)?(?:by|before|on|within|upon|in\s+person|online|at)\b|\bpayments?\s+(?:is\s+|was\s+|are\s+|now\s+)*(?:due|needed|expected|requested|terms)\b|\bpayments?\s+(?:must|should|needs\s+to|has\s+to)\b|"
    r"\b(?:is|are|was|falls|comes|now)\s+due\b|\bdue\s*(?::|date|on|by|upon|in\s+\d|within|\d|" + _DAY + r")|(?:^|[|.]\s*)(?:net|terms:?)\s+\d\d\b|\bnet\s+\d\d\b|\bdue\s+in\s+(?:two|three|four)\s+weeks\b|"
    r"\b(?:past\s+due|overdue|days\s+late|unpaid)\b|\b(?:haven't|have\s+not|hasn't|not|never)\s+(?:yet\s+)?(?:been\s+)?(?:received|seen|gotten|got|paid)\b|\byou\s+(?:still\s+)?owe\b|(?:^|\n)\s*owed\b|"
    r"\b(?:have|had|need|want|like|get|see|expect|appreciate)\s+(?:it|this|that|payment|the\s+(?:check|money|balance|rest)|checks?|a\s+check)\b" + r"[^.?!\n]{0,40}?\b(?:by|before|this|next|when|on)\b|"
    r"\bappreciate\s+(?:prompt\s+|your\s+)?payment\b|\b(?:check|cash|card|venmo|zelle)(?:\s*,\s*\w+)?\s*,?\s+or\s+(?:check|cash|card|venmo|zelle)\b|\bmail\s+(?:a\s+)?check\b|\badd\s+it\s+to\s+your\s+next\s+(?:payment|check)\b|"
    r"\b(?:include|put)\s+(?:it|this|that)\s+(?:with|in|on)\s+(?:the|your)\s+next\s+(?:check|payment|pay)\b|\b(?:billed|charged|put\s+it|put)\s+(?:it\s+)?(?:to|on)\s+(?:the|your|an?)\s+(?:\w+\s+){0,2}account\b|"
    r"\bget\s+(?:that|this|it|me)\s+(?:out|paid|to\s+me|taken\s+care\s+of)\b|\bsquare\s+(?:up|with)\b|\bwe're\s+square\b|\bsettle\s+up\b|\b(?:no\s+rush|no\s+hurry|whenever\s+you)\b[^.\n]{0,40}|\btime\s+to\s+bill\b|"
    r"\b(?:within|in|terms?:?)\s+(?:\d\d|ten|fifteen|twenty|thirty|forty-?five|sixty)\s+days\b|^\W*(?:\d\d|thirty|fifteen|ten)\s+days\W*$|[,;]\s*(?:thirty|fifteen|ten|30|15|10)\s+days\b",
    re.IGNORECASE | re.MULTILINE,
)
# The email over a file that is its bill: "bill's attached", "here is the bill for August", "your October charges".
_BRINGS_BILL = re.compile(
    r"\b(?:bills?|charges|invoice|balance|premium|rent)(?:'s|\s+is|\s+are)?\s+(?:is\s+|are\s+)?(?:attached|enclosed|below|here)\b|\b(?:here(?:'?s|\s+is|\s+are)?|this\s+is|attached(?:\s+(?:is|are))?|enclosed(?:\s+(?:is|are))?|find|sending(?:\s+you)?|see)\s+(?:attached\s+|enclosed\s+)?"
    r"(?:the|your|my|our|a)\s+(?:[\w']+\s+){0,3}?(?:bill|charges|tab|invoice)\b|\bcharges\s+for\s+your\b|\bnew\s+bill\b",
    re.IGNORECASE,
)

# --- What makes it no bill to pay -----------------------------------------------------------------------------------------------------

_REST = r"(?:[^.?!\n]|\.(?=\d))"
_NOT_OWED = re.compile(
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
    r"\b(?:check|ach|wire)\s+(?:no\.?\s*|\#\s*)?\d+\b" + _REST + r"{0,40}\b(?:mailed|sent|went\s+out|on\s+its\s+way)\b|^" + _REST + r"{0,20}\bmailed\b|\byou\s+should\s+(?:see|have|get)\s+it\b|\b(?:tax\s+return|return\s+(?:amount|status|has\s+not|must\s+be\s+filed))\b|\breturns?\s+(?:is|are|must)\s+(?:due|be\s+filed)\b|\bdeducted\s+from\b|\bdispute\s+(?:opened|fee)\b|"
    r"\b(?:we|i)(?:'ll|\s+will|\s+are\s+going\s+to|\s+am\s+going\s+to)\s+(?:pay|drop\s+(?:it|the\s+check)|bring\s+(?:it|the\s+check))\b|\b(?:our|my)\s+rent\b|\bbonus(?:es)?\b|"
    r"\bsign\w*\b" + _REST + r"{0,40}\b(?:release|lien)\b|\b(?:starting|beginning|effective)\s+(?:in\s+|on\s+)?(?:next|jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)" + _REST + r"{0,60}\$|\bcountersign\w*",
    re.IGNORECASE,
)
# What a bill may say beside itself without being any the less one.
_FINE = re.compile(
    # The pay-by-itself that isn't on, and the payment that didn't come.
    r"\b(?:not|isn't|aren't|no)\s+(?:\w+\s+){0,2}?(?:enrolled|set\s+up|signed\s+up|active)\b[^.\n]{0,40}|\b(?:auto-?\s?pay|automatic\s+payment)\s+(?:is\s+not|isn't|not)\b[^.\n]{0,40}|\b(?:switch\w*\s+to|sign\s+up\s+for|enroll\s+in|set\s+up|try)\s+(?:\w+\s+)?auto-?\s?pay\b[^.\n]{0,40}|"
    r"\b(?:not|never|n't)\s+(?:yet\s+)?(?:been\s+|be\s+)?paid\b|\b(?:if|when|once|until|unless|must|should|can|to)\s+(?:\w+\s+){0,2}?(?:be\s+)?paid\b|\bsee\s+(?:that\s+)?it's\s+been\s+paid\b|"
    r"\b(?:need|require|want|ask\s+for)\s+(?:a\s+|your\s+)?(?:credit\s+)?card\s+on\s+file\b|"
    # What it says of another job, or of the next one.
    r"\bif\s+you(?:'d|\s+would)?\s+(?:like|want)\s+(?:(?:the\s+)?same|us\s+back|to\s+(?:come|join|attend|see|talk|discuss)|a\s+copy|copies)\b[^.\n]{0,60}|\bplease\s+(?:quote|include)\b[^.\n]{0,40}|\b(?:quote|estimate|proposal|price)\b[^.\n]{0,40}\b(?:separate\w*|seperate\w*|next\s+week|to\s+follow|will\s+(?:come|follow))\b|"
    r"\bdeposit\s+(?:you\s+)?(?:already\s+)?(?:was\s+|has\s+been\s+)?paid\b|\bafter\s+(?:the\s+|your\s+)?deposit\b|"
    r"\b(?:last|previous|prior|earlier|august|july|june|may|september)\s+(?:month's\s+)?(?:one|bill|invoice|payment|balance|rent)\s+(?:was|is|has\s+been)\s+paid\b[^.\n]{0,40}|"
    r"\b(?:as|per|same\s+as|matches|under|on|to|from|than|within)\s+(?:the\s+|our\s+|my\s+|your\s+)?(?:\w+\s+){0,2}?(?:quote|estimate|proposal|bid)\b[^.\n]{0,20}|\b(?:as|we|i|had|originally)\s+(?:quoted|estimated|bid)\b|\b(?:quoted|estimated)\s+(?:you|price|at|earlier)\b|\b(?:real\s+estate\s+)?tax\s+estimate\b|\bcam\s+estimate\b|"
    r"\b(?:if|in\s+case)\s+(?:you\s+have\s+already|you've\s+already|you\s+already|payment\s+has|it\s+has|already)\b[^.\n]{0,120}|\b(?:a\s+)?receipt\s+will\s+follow\b|\bunless\b[^.\n]{0,80}\bpaid\b",
    re.IGNORECASE,
)
# "What does the $400 cover?", "Did I miss your bill for $90?" - the reader is asked; it isn't said that they owe it. "Would
# October 8 suit you for the balance?", "Can you get it out this week?" ask for the money.
_ASKS_FOR_MONEY = re.compile(r"\b(?:pay|paid|check|cheque|payment|balance|get\s+(?:it|that|this)|suit|work\s+for\s+you|include\s+it|swing|mail|settle|remit|take\s+care)\b", re.IGNORECASE)


@dataclass(frozen=True)
class PlainBill:
    """A bill that is only said: what is owed, and whether it is a statement or a reminder of one."""

    amount: float
    reminds: bool = False


_REMINDS = re.compile(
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


_STATEMENT = re.compile(r"\bstatement\b", re.IGNORECASE)


# "Came through as $262.50. That leaves $87.50": a part of it was paid, and the rest is owed.
_PART_PAID = re.compile(r"\b(?:deposit|leaves|leaving|short|remaining|remainder|balance|still|older)\b", re.IGNORECASE)


def _settled(subject: str, own: str) -> bool:
    return who_owes.settled(subject, own) and not (_PART_PAID.search(own) and _found(_OWED, _straight(own)[:MOST]))


def lists_several(text: str) -> bool:
    """Whether it is a statement of several open items: each of those is a bill of its own."""
    return bool(_STATEMENT.search(text)) and _open_items(_straight(text)[:MOST]) > 1


def _wants_paying(text: str) -> bool:
    return any(_PAY_ME.search(part) and not (part.rstrip().endswith("?") and not _ASKS_FOR_MONEY.search(part)) for part in [*text.split("\n"), *sentences(unwrap(text))])


_NOBODY_OWES = re.compile(
    r"\bwould\s+you\s+(?:please\s+)?consider\b|\b(?:donat(?:e|ion|ions|ing)|pledges?)\b|\bprice\s+(?:list|increase|change)s?\b|\bnew\s+prices\b", re.IGNORECASE
)
_OWED_AT_ALL = re.compile(r"\b(?:invoices?|amount\s+due|balance\s+due|you\s+owe|past\s+due|overdue|total\s+due)\b", re.IGNORECASE)


def nobody_owes(subject: str, own: str) -> bool:
    """Whether an email names a sum and how to pay it, and yet it is a gift asked for or a price told."""
    said = f"{_straight(subject)}\n{_straight(own)[:MOST]}"
    return bool(_NOBODY_OWES.search(said)) and not _OWED_AT_ALL.search(said)


def of_mail(subject: str, own: str) -> PlainBill | None:
    """The bill an outsider's own words are, or None. ``own``: what they wrote, without the thread under it."""
    if not own.strip() or not re.search(r"\d", own):
        return None
    text = _straight(own)[:MOST]
    said = _FINE.sub(" ", f"{_straight(subject)}\n{text}")
    if _NOT_OWED.search(said) or _NOT_OWED.search(" ".join(said.split())) or lists_several(f"{subject}\n{text}"):
        return None
    if mail_words.sells(own) or mail_words.pitches(own) or mail_words.pays_itself(own) or mail_words.pays_you(subject, own) or mail_words.invoice_to_come(own):
        return None
    if who_owes.owed_to_you(subject, own) or _settled(subject, own) or who_owes.ends_at_zero(own) or who_owes.wants_your_invoice(subject, own) or who_owes.sends_you_money(subject, own):
        return None
    if mail_words.paid_already(subject, own) or not _wants_paying(text):
        return None
    amount = amount_owed(text)
    if amount is None and re.search(r"\$\s?\d", subject):
        amount = amount_owed(subject)
    return PlainBill(amount, reminds(subject, own)) if amount else None


_NO_BILL_PAPER = re.compile(
    r"\b(?:quot(?:e|ation)|estimate|proposal|bid|purchase\s+order|change\s+order|engagement|packing\s+(?:slip|list)|delivery\s+ticket|receipt|credit\s+(?:memo|note)|remittance|waiver|agreement|amendment|subcontract|contract\b(?!\s*(?:no|#|price|\d))|certificate|application|report|"
    r"schedule|budget|register|time\s?sheet|form\s+w-?9|order\s+(?:confirmation|acknowledg\w+)|sales\s+order|price\s+list|policy\s+declarations?|bank|payroll|minutes|warranty|questionnaire|worksheet|inspection|settlement|notice\s+of)\b",
    re.IGNORECASE,
)


_OF_ACCOUNT = re.compile(r"\bstatement\s+of\s+account\b|\baccount\s+statement\b|\b(?:over\s+)?(?:30|60|90)\s+days\b[^\n]{0,20}\d[\d,]*\.\d\d", re.IGNORECASE)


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
    if _NO_BILL_PAPER.search(_FINE.sub(" ", head)) or _NOT_OWED.search(paper) or _NOT_OWED.search(letter) or lists_several(f"{name}\n{text}"):
        return None
    if mail_words.pays_itself(f"{own}\n{text}") or mail_words.paid_already(name, text) or mail_words.paid_already(subject, own) or who_owes.ends_at_zero(text) or _settled(subject, own):
        return None
    if not (_wants_paying(text) or _wants_paying(own)) and not _BRINGS_BILL.search(f"{letter}"):
        return None
    if not (_BRINGS_BILL.search(letter) or _wants_paying(own) or re.search(r"\b(?:bill|charges|statement)\b", f"{letter}\n{head}", re.IGNORECASE)):
        return None
    amount = amount_owed(text)
    return PlainBill(amount, reminds(subject, own)) if amount else None


def in_mail(subject: str, body: str, *, colleague: bool) -> PlainBill | None:
    """The bill an email is, in its sender's words, or, when a colleague passes one on to be paid (or with nothing said), in
    those of the email under theirs. What a colleague says they are owed themselves is no vendor's bill."""
    from controller_inbox.classify import normalize_text, own_words

    subject, text = normalize_text(subject), normalize_text(body)
    own = own_words(text)
    if not colleague:
        return of_mail(subject, own)
    under = mail_asks.handed_on(subject, text)
    if not under:
        return None
    if text[: len(text) - len(under)].strip() and not mail_asks.wants_it_paid(subject, text, own):
        return None
    under = re.sub(r"(?im)^\W*(?:from|to|cc|sent|date|subject|begin forwarded.*|-+\s*(?:forwarded|original).*)\b[^\n]*$", "", under)
    return of_mail(re.sub(r"(?i)^(?:\W*(?:fwd?|fw)\s*:)+\s*", "", subject), own_words(under))


def with_bill(fields: ExtractedFields, bill: PlainBill, own: str, *, as_of: date) -> ExtractedFields:
    """An email's fields with the sum it says is owed, unless its papers or you say another, and the day it wants it by."""
    if not fields.taught.get("total") and (fields.payable is None or not fields.invoice_numbers):
        others = [amount for amount in fields.amounts if amount != bill.amount]
        fields = replace(fields, payable=bill.amount, payable_in_file=False, amount_unsure=False, amounts=[bill.amount, *others][:8], not_owed=[amount for amount in fields.not_owed if amount != bill.amount])
    if not fields.due_dates and (day := day_to_pay(own, as_of=as_of)):
        fields = replace(fields, due_dates=[day])
    return fields


# "If I could have it by October 9", "I need it by the 30th", "due the first": the day is for the money. Not "swapped on Friday".
_FOR_PAYING = re.compile(r"\b(?:pay\w*|paid|due|remit\w*|checks?|cheques?|money|balance|total|owed?|settle\w*|(?:have|need|want|like|get|expect|appreciate|see)\s+(?:it|this|that))\b|\$\s?\d", re.IGNORECASE)


_PAY_WORD = re.compile(r"\b(?:due|pay|payment|balance|remit)\b", re.IGNORECASE)


def day_to_pay(own: str, *, as_of: date) -> str | None:
    """The one day a bill in plain words wants its money by, or None when it names none, or several."""
    from controller_inbox.extract import _ANY_DATE, parse_due_date
    from controller_inbox.the_day import days_said

    said = {parse_due_date(match.group(1), as_of=as_of) for match in re.finditer(r"\b(?:payment|balance|total)\s+(?:is\s+)?due\b[^.\n]{0,40}?(?<!\d)(" + _ANY_DATE + ")", _straight(own)[:MOST], re.IGNORECASE)} - {None}
    if len(said) == 1:
        return said.pop()
    days = [(one.weight, one.day) for one in days_said(own, as_of=as_of) if _FOR_PAYING.search(one.sentence) and (one.weight > 1 or _PAY_WORD.search(one.sentence))]
    top = {day for weight, day in days if weight == max(days)[0]}
    return top.pop() if len(top) == 1 else None


def asks_besides(own: str) -> bool:
    """Whether a bill's email also asks something that paying it doesn't answer: "Do you want us Wednesday or Friday?" """
    asked = mail_words.open_question(own)
    return bool(asked) and not (_ASKS_FOR_MONEY.search(asked) or mail_words.only_about_the_bill(asked) or re.search(r"\b(?:questions?|receive\w*|status|when|auto-?\s?pay|paperless|thinking\s+(?:of|about))\b", asked, re.IGNORECASE))
