"""What one email says about paying, read a clause at a time in its sender's own words (pay_word.py ties it to bills).

``read`` gives an OK, a stop, or the end of one, for each part of a sentence: "Hold 90233, pay 90234" says two things of
two bills. Three rules decide what is said when it isn't plain:
- An OK is one only when nothing else is in its sentence, no word of doubt stands anywhere in the email, and the words
  are the sender's own: not quoted, not after a line that brings someone else's ("Harbor says:"), not "approved by Tony".
- A stop is one only when it is plain that this payment is to wait. "Don't pay the freight", "might hold this" or "do we
  hold it?" is no more than a doubt (``Said.doubt``): it takes no bill out of the total, but no earlier OK outlives it.
- What only sounds like a stop is none: "our account is on hold until we pay", "we can't hold this any longer".
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache

from controller_inbox.classify import DISCLAIMER_RE, QUOTE_START_RE, normalize_text
from controller_inbox.patterns import when_used

MOST_TEXT = 20_000  # what is read of an email's own text
MOST_FOR_OK = 4_000  # a longer one is no plain OK
_I = re.I

_NUM = r"(?<![\w-])[\w-]{0,30}\d[\w-]{0,30}"
_LETTERS = when_used(r"(?<![\w-])[A-Za-z]{1,10}(?=-\d{3})")
OK = when_used(
    r"(?<!\ban )(?<!\bthe )(?<!\ba )(?<!'s )\b(?:ok(?:ay)?|good|fine|cleared|approved|clear)\s+(?:to|for)\s+(?:pay(?!\s+attention)|process|release|payment)\b"
    r"|\bgo\s+ahead\s+(?:and|&)\s+(?:pay|release|process)\b"
    r"|\b(?:please|pls)\s+(?:pay|release\s+(?:payment|the\s+check))\b(?!\s+(?:attention|close))"
    r"|\bsubmit\s+(?:it\s+)?for\s+payment\b|\bpay\s+(?:it|this\s+one|this)\b(?=\s*(?:[.!,]|$))"
    r"|\bi(?:'ve|\s+have)?\s+approved?\s+(?:it|this|invoice|(?=[\w-]{0,30}\d))|\bi\s+approve\b"
    r"|^\W{0,9}(?:(?:yes|yep|ok|okay|sure|\w{1,30})\s{0,9}[,.-]{1,9}\s{0,9})?approved\b(?!\s+(?:vendor|list|the|in|by\s+the\s+(?:bank|owner)))"
    r"|" + _NUM + r"\s+(?:is\s+|are\s+|was\s+)?approved\b(?!\s+(?:in|by\s+the)\b)"
    r"|\b(?:invoices?|bill|this|it)\s+(?:is|are)\s+(?:approved|ok(?:ay)?\s+to\s+pay)\b",
    _I,
)

# --- What sounds like a stop and is none -------------------------------------------------------------------------

_NOT = (
    r"(?:(?:do|does|did|can|could|will|would|should|must|need|is|are|was|were|has|have|had)(?:\s+not|n'?t)|can'?t|cannot|won'?t|not|never|no\s+(?:need|reason)\s+to|(?:stop|quit|without)(?=\s+holding))"
)
_DAYS = r"(?:mon|tues?|wed(?:nes)?|thu(?:rs)?|fri|satur|sun)(?:day)?|today|tonight|tomorrow"
_PEOPLE_PAYING_US = r"(?:owner|client|customer|gc|contractor|bank|lender|county|city|state|tenant|insurance|insurer|they|he|she)"
_IDLE = when_used(
    r"\b" + _NOT + r"\s+(?:(?:need|have|want|going|like|be|to|please|we|keep|really|afford)\s+){0,3}(?:hold(?:ing)?(?:\s+(?:off|up|back))?|(?:\w{1,30}\s+)?on\s+hold)\b"
    r"|\bcredit\s+holds?\b|\bon\s+hold\s+with\b|\bi(?:'m|\s+am|\s+was)\s+(?:\w{1,30}\s+)?on\s+hold\b|\b(?:put|puts|had)\s+me\s+on\s+hold\b"
    r"|\b(?:accounts?|acct|orders?|shipments?|deliver(?:y|ies)|shipping|service|trucks?)\s+(?:\w{1,30}\s+){0,4}on\s+(?:credit\s+)?hold\b"
    r"|\bhold(?:ing|s)?\s+(?:up\s+|back\s+)?(?:our|your|the|my|all|any|further|future|up)\s+(?:\w{1,30}\s+)?(?:deliver(?:y|ies)|shipments?|orders?|trucks?|crews?|work|price|pricing|quote|rate|keys?)\b"
    r"|\b(?:if|when|in\s+case)\s+(?:we|you|i|they)\s+(?:do\s+not|don'?t|can'?t|cannot|won'?t|did\s+not|didn'?t|have\s+not|haven'?t|never)\s+(?:pay|release|process|approve)\b"
    r"|\b" + _NOT + r"\s+(?:be\s+|to\s+|keep\s+|get\s+)?(?:pay(?:ing)?|late)\s+(?:\w{1,30}\s+){0,3}(?:late(?:r)?\b(?!\s+(?:fees?|charges?|penalt))|paying\b)"
    r"|\bpay(?:ing)?\s+(?:\w{1,30}\s+)?attention\b|\bwhy\s+(?:not|don'?t\s+we)\s+(?:just\s+)?pay\b|\bcan'?t\s+wait\b|\bno\s+(?:problems?|issues?|worries)\b"
    r"|\bhold(?:ing)?\s+(?:please\s+)?(?:(?:this|that|the|a|an|these|your|my|our)\s+)?(?:" + _DAYS + r"|jan\w*|feb\w*|mar(?:ch)?|apr\w*|may|june?|july?|aug\w*|sep\w*|oct\w*|nov\w*|dec\w*|\d{1,2}(?::\d\d)?\s?[ap]m|"
    r"dates?|times?|slots?|spots?|space|seats?|rooms?|meetings?|day|week|month|mornings?|afternoons?|calls?|calendars?|place|door|thought|phone|line|fort|tight|steady|harmless|breath|accountable|responsible|"
    r"water|hands?|class|event)\b(?!'s|\s+(?:check|run|payment|invoice|bill|items?|\d{3}))"
    r"|\bhold(?:ing)?\s+(?:for\s+)?(?:a\s+|one\s+)(?:sec\w*|moment|minute|bit)\b|\bhold(?:ing)?\s+(?:him|her|them|you|us)\s+to\b|\b(?:get|got|getting|take|took)\s+(?:a\s+)?hold\s+of\b|\bhold(?:ing)?\s+on\s*to\b"
    r"|\b(?:the|a|any|what'?s|this)\s+hold[- ]?ups?\b(?!\s+(?:pay|on))|\bholding\s+(?:compan(?:y|ies)|co|tank|pond|pattern|my)\b|\bwithholding\s+tax(?:es)?\b|\bhold\s+my\b"
    r"|\b(?:has|have|had|is|are|was|were)(?:\s+not|n'?t)\s+(?:(?:been|yet|even|gotten|got|ever)\s+){0,2}paid\b|\bnot\s+(?:yet\s+)?paid\s+yet\b",
    _I,
)
# A check that is written and waits to be fetched.
_FOR_PICKUP = when_used(r"\bhold(?:ing)?\s+(?:\w{1,30}(?:'s)?\s+){0,4}(?:(?:at|in)\s+(?:the\s+|our\s+|my\s+)?(?:front|desk|office|reception|counter|safe|drawer|lobby)|for\s+(?:pick[- ]?up|collection|him|her|them|you)|at\s+will[- ]call)\b", _I)
_WAITS_FOR = when_used(r"\b(?:until|till|waiver|unless|before|pending|once)\b", _I)
# No stop of this payment, but nothing to leave an OK standing beside.
_SOFT = when_used(
    r"\b" + _PEOPLE_PAYING_US + r"\s+(?:\w{1,30}\s+){0,2}(?:won'?t|will\s+not|can'?t|cannot|do(?:es)?\s+not|do(?:es)?n'?t|did\s+not|didn'?t)\s+(?:\w{1,30}\s+)?pay\b"
    r"|\b(?:has|have|had)(?:\s+not|n'?t)\s+(?:(?:been|yet|even|actually)\s+){0,2}(?:releas|process|issu|sent|cut|wir|print|clear)\w*"
    r"|\b(?:was|were|had\s+been|used\s+to\s+be|why\s+(?:is|are|was)|we(?:'re|\s+are)|(?:put|puts|putting|have|has|had)\s+us)\s+(?:\w{1,30}\s+){0,3}on\s+hold\b"
    r"|\bbank\s+(?:\w{1,30}\s+)?(?:reject|refus|declin)\w*|\bhold\s+on\b(?=\s*(?:$|[,.!]|let\b|a\b|one\b|while\b|i\b|we\b))"
    # What is always so, not what to do now: "we don't pay sales tax".
    r"|\b(?:we|they|you|i|he|she)\s+(?:do\s+not|do(?:es)?n'?t|does\s+not|never|usually\s+(?:do\s+not|don'?t))\s+(?:pay|process|release|approve|issue)\s+(?!(?:this|it|that|them|these|those|the|until|till|yet|any|anything|for|inv|invoices?|bill|"
    r"to|without|before|unless|in|on|because|either|both|their|his|her|\w{1,30}'s|all|now|\w{0,30}-?\d)\b|(?-i:[A-Z])|[#\W]|$)\w+",
    _I,
)

# --- A stop ------------------------------------------------------------------------------------------------------

_BILL_WORD = r"(?:invoices?|inv\b\.?|bills?|checks?|cheques?|payments?|pay\s?app(?:lication)?s?|app(?:lication)?\s+#?\d|wires?|ach)"
_PAY = r"(?:pay(?:ing)?|releas(?:e|ing)|process(?:ing)?|approv(?:e|ed|ing)|issu(?:e|ing)|authori[sz](?:e|ed|ing)|clear(?:ed)?|ok(?:ay)?(?:ed|'?d)?|remit(?:ting)?|disburse|wir(?:e|ing)|ach|cut(?:ting)?)"
_GIVE = r"(?:send(?:ing)?|mail(?:ing)?|print(?:ing)?|run(?:ning)?|writ(?:e|ing)|mak(?:e|ing)|transfer(?:ring)?|submit|give|giving|schedul(?:e|ing)|sign(?:ing)?)"
_NO = r"(?:(?:do|does|did|can|could|will|would|should|must|is|are|was|were|has|have|had|am)(?:\s+not|n'?t)|can'?t|cannot|won'?t|not|never|hold\s+off(?:\s+on)?|avoid|refrain\s+from|stop|quit|(?:nobody|no\s+one)(?:\s+should)?)"
_BETWEEN = r"(?:(?:to|be|been|yet|please|going|ready|able|even|actually|just|ever|let|them|anyone|have|get|gotten|go|ahead|and|want|currently|planning|you|we|i|he|she)\s+){0,4}"
_PAUSE = r"(?:paus(?:e|ing)|suspend(?:ing)?|freez(?:e|ing)|postpon(?:e|ing)|defer(?:ring)?|delay(?:ing)?|stop(?:ping)?|block(?:ing)?|halt(?:ing)?|cancel(?:l?ing)?|void(?:ing)?|kill|withhold(?:ing)?)"
_STARTS = r"(?<!\bthe )(?<!\bmy )(?<!\ba )(?<!\bno )(?:hold(?:ing)?(?:\s+(?:off|up|back|on))?(?:\s+on)?)"
HOLD = when_used(
    r"\b" + _NO + r"\s+" + _BETWEEN + _PAY + r"\b(?!\s+(?:attention|app\b))"
    r"|\b" + _NO + r"\s+" + _BETWEEN + r"pay\s+app\b"
    r"|\b" + _NO + r"\s+" + _BETWEEN + _GIVE + r"\s+(?:\w{1,30}(?:'s)?\s+){0,4}?(?:checks?|payments?|funds|money|wire|ach)\b"
    r"|\b(?:not|n'?t|never|can'?t|cannot|won'?t)\s+(?:to\s+)?be\s+paid\b|\bnot\s+(?:ok(?:ay)?|good\s+(?:to|for)\s+(?:pay|payment|release)|sign(?:ing|ed)?\s+off)\b|\b(?:can'?t|cannot|won'?t)\s+(?:sign\s+off|ok(?:ay)?)\b"
    r"|\bno\s+(?:checks?|payments?)\s+(?:until|till|before|yet|for\s+now|on\s+this|to\s+them)\b|\bdisapproved\b"
    r"|\b" + _STARTS + r"(?=\s*(?:$|[.!,;:()/]|-)"
    r"|\s+(?:pay(?:ment|ing)?|this|it|that|both|all|these|those|them|everything|any|for|until|till|pending|please|pls|now|yet|because|since|as|waiting|while|per|before|due|inv|others|the\s+(?:others?|rest|remaining))\b"
    r"|\s+(?:\w{1,30}(?:'s)?\s+){0,4}?" + _BILL_WORD + r"(?!\w)|\s+(?:\w{1,30}(?:'s)?\s+){0,3}?#?[\w-]{0,30}\d{3,30}|\s+(?-i:[A-Z])[\w&'.-]{0,30}(?:\s+(?-i:[A-Z])[\w&'.-]{0,30}){0,3}(?:\s+(?:please|pls|for\s+now|until|till))?\W*(?:$|\s))"
    r"|\bon\s+hold\b|\b(?:to|should|must|being|is|are|stays?|keep|kept|remains?)\s+(?:be\s+|being\s+)?held\b"
    r"|\b" + _PAUSE + r"\s+(?:(?:the|any|all|their|this|that|on|his|her|our|\w{1,30}'s)\s+){0,2}(?:payments?|paying|checks?|cheques?|wires?|ach|invoices?|bills?)\b"
    r"|\b(?:paus(?:e|ing)|suspend|freeze|halt|withhold(?:ing)?|postpone)\s+(?:it|this|that|these|both|[\w-]{0,30}\d{3,30})\b"
    r"|\bwait\s+(?:on|to|with|before)\s+(?:pay\w*|releas\w+|issu\w+|this|it|that|[\w-]{0,30}\d{3,30})\b"
    r"|\boff\s+(?:of\s+)?(?:the|this)\s+(?:week'?s\s+)?check\s+run\b"
    r"|\b(?:pull|take|keep|leave)\s+(?:\w{1,30}\s+){1,4}(?:from|out\s+of|off)\s+(?:the|this|thursday'?s|friday'?s)\s+(?:check\s+)?run\b"
    r"|\breject(?:ed|ing)?\b|\b(?:disputing|dispute|disputed)\b|\bsit\s+on\s+(?:it|this)\b|\bsend\s+it\s+back\b",
    _I,
)
# A part of the bill, or something beside it.
_PART = (
    r"(?:\d+(?:\.\d+)?\s?(?:%|percent\b)|\$\s?\d[\d,]*(?:\.\d+)?(?!\S)(?!\s+(?:invoice|bill|check|payment))|(?:sales\s+)?tax(?:es)?\b|freight\b|retainage\b|retention\b|balance\b|remainder\b|difference\b|half\b|part\b|portion\b|"
    r"deposit\b|labou?r\b|materials?\b|shipping\b|fuel\b|(?:late\s+|finance\s+|service\s+)?(?:fees?|charges?)\b|interest\b|surcharges?\b|lines?\b|markup\b|overage\b|extras?\b|overtime\b|mileage\b|twice\b|double\b|"
    r"early\b|by\s+(?:card|check|ach|wire)\b|with\s+(?:a\s+|the\s+)?card\b)"
)
_PARTLY = when_used(
    r"\b(?:" + _PAY + r"|" + _STARTS + r"|" + _PAUSE + r"|disput\w*|reject\w*)\s+(?:(?:the|their|out|back|off|on|any|of|paying|his|a|an|only|just|our|more\s+than|over)\s+){0,3}(?:(?!until|till|for|because|this|it\b)[a-z-]{1,30}\s+){0,2}?" + _PART,
    _I,
)
# The same words in a vendor's name: "Cobalt Freight", "Harbor Materials". Not "Hold Freight", nor the freight on a bill ("Acme Freight on 3301").
_IN_A_NAME = r"(?:freight|fuel|shipping|materials?|labou?r|tax|lines?|balance|deposit)"
_NUMBERED = r"(?:invoices?|inv|bills?)\b\.?\s*(?:(?:no|number)\b\.?\s*|\#\s*)?(?=[\w/-]*\d)"
_NOT_A_NAME = (
    r"(?!(?:please|pls|do|don'?t|not|never|no|the|their|this|that|these|those|our|your|his|her|any|all|only|just|and|or|but|hi|hello|hey|with|for|from|of|on|to|if|re|invoices?|inv|bills?|"
    r"hold(?:ing)?|pay(?:ing)?|release|approved?|ok(?:ay)?|stop|pause|reject|dispute|delay|wait|skip|cancel|void)\b)"
)
# A number of an invoice, and not "10k" or "the 15th".
_ITS_NUMBER = r"(?=" + _NUMBERED + r"|(?!\d+(?:k|m|st|nd|rd|th)\b)(?=[\w/-]*[a-z])(?=[\w/-]*\d)[\w/-]{3,30}(?![\w%]))"
_MORE_OF_IT = r"\s+(?:" + _NOT_A_NAME + r"(?-i:[A-Z])[\w&'.-]{0,30}\s+){0,2}"
# Right before the invoice's number it is whose invoice it is, or what it is for, however it is written: "the freight invoice CF-9".
_NAMES_ITS_INVOICE = when_used(r"\b(?:" + _NOT_A_NAME + r"[a-z][\w&'.-]{0,30}\s+){0,3}" + _IN_A_NAME + _MORE_OF_IT + _ITS_NUMBER, _I)
_IS_A_NAME = when_used(r"\b" + _NOT_A_NAME + r"(?-i:[A-Z])[\w&'.-]{0,30}\s+(?=(?-i:[A-Z]))" + _IN_A_NAME + r"\b(?!\s+(?:on|for|from|of)\b)", _I)
# For an OK it has to be a name for certain, written as one: "Cobalt Freight invoice CF-9001".
_SURELY_A_NAME = when_used(r"\b(?:" + _NOT_A_NAME + r"(?!" + _IN_A_NAME + r"\b)(?-i:[A-Z])[\w&'.-]{0,30}\s+){1,3}" + _IN_A_NAME + _MORE_OF_IT + _ITS_NUMBER, _I)
_IN_A_NAME_WORD = when_used(r"\b" + _IN_A_NAME + r"\b", _I)


def _without_names(text: str) -> str:
    """The text without the words of a vendor's name that would mean a part of a bill."""
    text = _NAMES_ITS_INVOICE.sub(" vendor ", text)
    return text if text.upper() == text else _IS_A_NAME.sub(" vendor ", text)


def _care_beside(clause: str, text: str) -> bool:
    """Whether a word of caution stands beside an OK. The vendor's name in the OK's own words is none ("OK to pay Cobalt
    Freight invoice CF-9001"); what else is said of an invoice is: "OK to pay. Missing freight invoice CF-9.\""""
    for name in {match.group(0) for match in _SURELY_A_NAME.finditer(clause)}:
        if not CARE.search(_IN_A_NAME_WORD.sub(" ", name)):
            text = text.replace(name, " vendor ")
    return bool(CARE.search(text))


# Before the stop: it may come to that, or it is asked.
_MAYBE = when_used(r"\b(?:if|might|maybe|perhaps|(?-i:may)|could|would|probably|possibly|considering|thinking|unless|in\s+case|should\s+(?:we|i)|do\s+we|did\s+we|whether|(?:please\s+)?(?:confirm|advise))\b", _I)
_IF_NOT_SENT = when_used(r"\bif\s+(?:you|we|it)\s*(?:have|has|'ve)?\s*(?:not|n'?t)\b", _I)
_ASIDE = when_used(r"\blike\s+last\b|\btwice\b|\b(?:let\s+me\s+know|tell\s+me|advise)\b.{0,60}\b(?:if|whether)\b", _I)
_CAN_YOU = when_used(r"\W{0,9}(?:\w{1,30}\W{1,9})?(?:(?:can|could|would|will)\s+you\b|(?:please|pls)\b(?!\s+(?:confirm|advise|let|tell)))", _I)
# "The hold is over.": not "over two weeks old", "over the damaged beams" or "over $500".
_OVER = r"over\b(?=\s*(?:$|[^\w\s$€£]|(?:now|today|already|and|so|since|as|thanks?|please|go|we|you|it)\b))"
# "The hold on Harbor Rental is lifted": whose it is, as it is named.
_OR_NAMED = r"|(?:the\s+)?(?-i:[A-Z])[\w&'.-]{0,30}(?:\s+(?-i:[A-Z])[\w&'.-]{0,30}){0,3}(?:\s+(?:payments?|invoices?|bills?|checks?))?"
# The vendor's name before the number: "the hold on Granite Rentals invoice GR-4007". No word that puts the lift off or denies it.
_THEIRS = r"(?:(?!(?:not|never|once|until|till|after|when|if|unless|but|before|yet|will|should|may|might|can|cannot|is|are|was|and|or)\b|\w{1,30}n['’]t\b)(?:&|[A-Za-z][\w&'’.-]{0,30})\s+){1,6}?(?:invoice|bill)\s+" + _NUM
LIFT = when_used(
    r"\b(?:released?|lift(?:ed)?|removed?|take\s+off|took\s+off|drop(?:ped)?|clear(?:ed)?|end(?:ed)?)\s+(?:the\s+|this\s+|that\s+|my\s+|our\s+|\w{1,30}'s\s+)?hold\b|\b(?:take|took|taken|comes?|came)\s+(?:(?:it|this|that|these|both|" + _NUM + r")\s+)?off\s+(?:of\s+)?hold\b|\b(?:off|no\s+longer\s+on)\s+hold\b"
    r"|\bholds?\s+(?:on\s+(?:this|it|that|(?:invoice\s+|bill\s+)?" + _NUM + r"|" + _THEIRS + _OR_NAMED + r")\s+)?(?:(?:is|was|has\s+been|can\s+be|are|have\s+been|now|is\s+now)\s+)?(?:released|lifted|removed|ended|dropped|cleared)\b|\bholds?\s+(?:on\s+(?:this|it|that|(?:invoice\s+|bill\s+)?" + _NUM + r"|" + _THEIRS + _OR_NAMED + r")\s+)?(?:is|was|are|has\s+been)\s+(?:now\s+)?(?:(?:off|gone)\b(?!\s+(?:on|pay))|" + _OVER + r")|\bhold's\s+(?:(?:released|lifted|removed|off|gone)\b|" + _OVER + r")"
    r"|\bun-?hold\b|\byou\s+(?:can|may)\s+(?:now\s+)?release\s+(?:invoice\s+|bill\s+)?" + _NUM + r"(?=\W*(?:$|now\b|thanks\b|thank\s+you\b))",
    _I,
)
_LIFT_LATER = when_used(r"\b(?:not|never|\w{1,30}n't|dont|once|until|till|after|when|if|unless|but|before|yet|can'?t|cannot|will|should|may|might)\b", _I)
# What may be a stop, or takes an OK back.
DOUBT = when_used(
    r"\b(?:hold\w*|held|withh\w*|wait\w*|stop\w*|paus\w*|suspend\w*|freez\w*|frozen|postpon\w*|defer\w*|delay\w*|disput\w*|reject\w*|refus\w*|declin\w*|cancel\w*|void\w*|duplicat\w*|twice|double|wrong|incorrect\w*|mistak\w*|errors?|"
    r"over[- ]?(?:bill|charg|stat)\w*|short[- ]?(?:pa|ship)\w*|unapproved|disapprov\w*|scratch\s+that|never\s?mind|disregard|ignore|retract\w*|revok\w*|rescind\w*|take\s+(?:that|it|this)\s+back|second\s+thoughts?|"
    r"chang\w*\s+my\s+mind|already\s+paid|paid\s+(?:it\s+|this\s+|that\s+)?already|not\s+(?:yet|until|till|so\s+fast|now)|before\s+(?:we|you|i)\s+pay|(?:needs?|get|want)\s+(?:\w{1,30}\s+){0,5}first|"
    r"(?:need\w*|want\w*|missing|without|no|await\w*|get)\s+(?:\w{1,30}\s+){0,4}(?:waivers?|coi|w-?9|backup|approval|signature|credit)|missing|fraud\w*|scam\w*|suspicious|pending|half|partial\w*|only\s+pay|pay\s+only|pay\s+all\s+but|"
    r"reduc\w*|skip\w*|problems?|issues?\s+with|don'?t\s+(?:touch|do|enter|post|submit|send)|do\s+not\s+(?:touch|do|enter|post|submit|send)|instead|should\s+(?:we|i|you)\s+(?:\w{1,30}\s+){0,2}pay\w*|leave\s+(?:it|this|that)(?:\s+one)?\s+(?:out|off))\b",
    _I,
)
# That it is done: "has been paid", "I paid this", "paid with my card yesterday". Said on the bill as it was written:
# the bill stays, and an OK from an earlier email doesn't. How it is paid ("is paid by ACH"), terms ("paid by Friday gets
# 2% off") and "no need to pay it early" say nothing of the kind.
_AFTER_PAID = r"(?=\s*(?:$|[.!,;()-]|(?:with|by|via|in\s+(?:full|cash)|on|yesterday|today|this|last|already|online|at\s+the)\b))"
_END = r"(?:$|[.!,;()-])"
_THE_DAY = r"(?:\d{1,2}/\d{1,2}(?:/\d{2,4})?|(?:mon|tues|wednes|thurs|fri|satur|sun)day|(?:jan|feb|mar|apr|may|june?|july?|aug|sep|oct|nov|dec)[a-z]{0,6}\.?\s+\d{1,2}(?:st|nd|rd|th)?)"
_WHEN = r"(?:(?:yesterday|today|already|online)\b|(?:last|this)\s+(?:week|month|morning|afternoon|evening|night|mon|tues|wednes|thurs|fri)|on\s+" + _THE_DAY + r"(?=\s*" + _END + r"))"
_HOW = r"(?:(?:with|by|via|on)\s+(?:(?:my|our|the|a)\s+)?(?:(?:company|corporate|business|credit)\s+)?(?:card|amex|visa|mastercard)\b|(?:by|via|with)\s+(?:check|cheque|ach|wire|cash)\b)(?:\s*#?\s?\d{1,12}\b)?"
# What follows a sentence's opening "Paid" when it tells of a payment that was made.
_DONE = (
    r"(?=\s*(?:" + _END + r"|" + _WHEN + r"|(?:this|it|that)\b(?!\s+way)|at\s+the\b"
    r"|(?:in\s+(?:full|cash)|" + _HOW + r")(?=\s*(?:" + _END + r"|" + _WHEN + r"|" + _HOW + r"))))"
)
# This bill, and not "our September invoice", "the deposit invoice" or "the last one".
_THIS_ONE = (
    r"(?:(?:^|[,;:-])\s*(?:(?:fyi|also|and|so)\b[\s,:-]*)?(?:(?:(?:this|that|the)\s+)?(?:invoice|bill)|(?:this|that)(?:\s+one)?|it)"
    r"|\b(?:this|that)(?:\s+(?:one|invoice|bill))?|\bit|(?<![\w/.-])(?:(?:invoice|bill)\s+#?\s?)?[a-z]{0,8}-?\d{3,20}[\w-]{0,20})"
)
_SAYS_PAID = when_used(
    r"(?:^\W*(?:(?:hi|hey|hello)\s+)?(?:(?-i:[A-Z])[a-z]{1,20}\s*[,:-]\s*)?|\btaken\s+care\s+of(?:\s+(?:this|it))?(?:\s+already)?\s*[,;-]\s*)(?:fyi\b[\s,:-]*)?(?:(?:already|just)\s+)?paid\b(?!\s+this\s+(?:week|month|quarter|year)['\u2019]s)" + _DONE
    + r"|\b(?:i|we)(?:'ve|\s+have)?\s+(?:(?:already|just)\s+)?paid\s+(?:this|it|that)(?:\s+(?:one|invoice|bill))?" + _AFTER_PAID
    + r"|\b(?:i|we)(?:'ve|\s+have)?\s+(?:(?:already|just)\s+)?paid\s+(?:the\s+)?(?:deposit|half|part|some|balance)\s+(?:of|on)\s+(?:this|it|that)\b"
    # "was paid", "has been paid"
    r"|" + _THIS_ONE + r"(?:\s+(?:was|has(?:\s+(?:already|now))?\s+been)|['\u2019]s(?:\s+(?:already|now))?\s+been)(?:\s+(?:already|now))?\s+paid\b"
    r"(?=\s*(?:" + _END + r"|\d|(?:with|via|by|in\s+(?:full|cash)|on|yesterday|today|this|last|already|online|at\s+the)\b))"
    # "is paid": only with nothing after it of how or when it is usually done
    r"|" + _THIS_ONE + r"(?:['\u2019]s|\s+is)(?:\s+(?:already|now))?\s+paid\b(?=\s*(?:" + _END + r"|(?:in\s+full\s*)(?=" + _END + r")|(?:yesterday|today|already|online)\b))"
    r"|\b(?:this|it|that|one)\s+(?:went|was\s+put)\s+on\s+(?:my|our|the)\s+(?:(?:company|corporate)\s+)?(?:card|amex|visa|mastercard)\b",
    _I,
)
# Before it: not yet so, only asked, or only supposed.
_NOT_YET_PAID = when_used(
    r"\b(?:once|until|till|after|when(?:ever)?|if|unless|before|whether|make\s+sure|ensure|confirm|let\s+me\s+know|check|see|verify|not|never|\w{1,30}n't|doubt\w*|think|hope|assum\w*|maybe|might|(?-i:may)|perhaps|probably|should)\b", _I
)

# A whole sentence that says this bill is paid, and how or when, and nothing more. Only such a one takes back an OK from an
# earlier email: "Paid it last month too, so this is the usual one" and "it was paid by check last time" do not.
_PLAINLY_PAID = when_used(
    r"\W*(?:(?:hi|hey|hello)\s+)?(?:(?-i:[A-Z])[a-z]{1,20}\s*[,:-]\s*)?(?:fyi\b[\s,:-]*)?"
    r"(?:(?:(?:already|just)\s+)?paid(?:\s+(?:this|it|that)(?:\s+(?:one|invoice|bill))?)?"
    r"|(?:i|we)(?:['\u2019]ve|\s+have)?\s+(?:(?:already|just)\s+)?paid\s+(?:this|it|that)(?:\s+(?:one|invoice|bill))?"
    r"|(?:(?:this|that|the)\s+(?:one|invoice|bill)|this|that|it|(?:(?:invoice|bill)\s+)?#?\s?[a-z]{0,8}-?\d{3,20}[\w-]{0,20})"
    r"(?:\s+(?:is|was|has(?:\s+(?:already|now))?\s+been)|['\u2019]s(?:\s+(?:already|now))?(?:\s+been)?)(?:\s+(?:already|now))?\s+paid"
    r"|(?:this|it|that)(?:\s+one)?\s+(?:went|was\s+put)\s+on\s+(?:my|our|the)\s+(?:(?:company|corporate)\s+)?(?:card|amex|visa|mastercard))"
    r"(?:,?\s+(?:in\s+(?:full|cash)|" + _HOW + r"|yesterday|today|already|online|(?:last|this)\s+(?:week|month|morning|afternoon)|on\s+" + _THE_DAY + r")){0,4}[\s.!]*",
    _I,
)


# "TCC-20418 and TCC-20419 have been paid", "both were paid yesterday".
_ONE_NUMBER = r"(?:(?:invoices?|bills?)\s+)?#?\s?[a-z]{0,8}-?\d{3,20}[\w-]{0,20}"
_ALL = r"(?:both|(?:both\s+)?" + _ONE_NUMBER + r"(?:(?:\s*,\s*(?:and\s+)?|\s+(?:and|&)\s+)" + _ONE_NUMBER + r"){1,8}|these(?:\s+(?:two|three|invoices|bills)){0,2})"
_ALL_PAID = when_used(
    r"(?<![\w/.-])" + _ALL + r"(?:\s+(?:were|have(?:\s+(?:already|now|both|all))?\s+been|are))(?:\s+(?:already|now|both|all))?\s+paid"
    r"(?:,?\s+(?:in\s+full|yesterday|today|online|(?:last|this)\s+(?:week|month|morning|afternoon)|on\s+" + _THE_DAY + r"|(?<!are\spaid\s)" + _HOW + r")){0,3}[\s.!]*",
    _I,
)
_THANKED = when_used(r"[\s,.!-]{1,4}(?:many\s+)?(?:thanks|thank\s+you|thx)[\s.!]{0,4}$", _I)


def plainly_paid(sentence: str) -> bool:
    """Whether a sentence says that this bill, or each bill it names, is paid, and nothing more."""
    sentence = _THANKED.sub("", sentence)
    return bool(_PLAINLY_PAID.fullmatch(sentence) or all_paid(sentence))


def all_paid(sentence: str) -> bool:
    """Whether a sentence says that each of several bills is paid."""
    return bool(_ALL_PAID.fullmatch(_THANKED.sub("", sentence).strip()))


# "Paid this morning, this one is still open.": the sentence says itself that this bill isn't paid.
_STILL_TO_PAY = when_used(r"\b(?:still\s+(?:open|owed|owing|unpaid|outstanding)|not\s+yet)\b", _I)

# With one of these anywhere in the note, an OK is only "wrote about this".
CARE = when_used(
    r"\bapproved\s+(?:to|for)\b(?!\s+(?:pay|payment|release|process)\b)|\b(?:not|never|no|but|except|excluding|besides|once|after|until|till|unless|only|when|if|though|although|however|"
    r"provided|pending|subject\s+to|as\s+long\s+as|assuming|(?:ca|wo|do|does|did|is|are|was|were|has|have|had|could|would|should)n'?t|cannot|wrong|short|short[- ]?pay|partial(?:ly)?|half|less|"
    r"minus|first|instead|hold\w*|disput\w*|waiv\w+|back\s?charg\w*|retainage|mistake|already|lines?|rest|balance|part|portion|check(?:ing)?\s+(?:with|w/)|on\s+my\s+end|confirm\w*|tomorrow|later|"
    r"next\s+\w+|soon|then|yet|still|get|gets|got|ask(?:ed|ing)?|except(?:ion)?|deduct\w*|credit|revis\w+|correct(?:ed|ion)|whoever|someone|need(?:s|ed)?|leave|hopefully|think|guess|probably|"
    r"maybe|might|should"
    # What else is wrong with a bill, or what part of it is meant.
    r"|duplicate\w*|double|twice|over\s?(?:bill|charg)\w*|cancel\w*|void\w*|return\w*|reject\w*|refus\w*|stop\w*|error\w*|incorrect\w*|missing|questions?|issues?|problems?|concerns?|discrepanc\w*|"
    r"differ\w*|verify|wait\w*|fraud\w*|scam\w*|unless|without|freight|fuel|labou?r|materials?|tax|deposit|shipping|retention|withh\w*|net\s+of|paus\w*|suspend\w*|disregard|never\s?mind|scratch\s+that"
    r")\b|\d\s?%|(?<!\w)(?:w/o|minus)(?!\w)",
    _I,
)
# "Ferro sent the rest.": what was waited for has come, and nothing of the bill is left out. Not "We sent the rest".
_SENT_THE_REST = when_used(
    r"(?<![^.!\n])[^\S\n]*(?!(?:We|I|You)\b)(?:[Tt]hey|[A-Z][\w&'-]*(?:[^\S\n][A-Z][\w&'-]*)?)\s+(?:(?:has|have)\s+)?(?:sent|delivered|emailed|uploaded)\s+(?:(?:us|me|over|in)\s+)?the\s+rest[.!]"
)
ASKS = when_used(
    r"^\W{0,9}(?:(?:(?:hi|hey|hello)\s{1,9})?\w{1,30}\s{0,9}[,.:;-]{1,9}\s{0,9}|(?:hi|hey|hello)\s{1,9}(?:\w{1,30}\s{1,9})?)?(?:is|are|was|did|do|does|has|have|can|could|would|should|may|who|which|what|when|please\s+(?:confirm|advise|let|tell)|let\s+me\s+know|"
    r"not\s+sure|need(?:s)?|waiting|i\s+need|we\s+need)\b(?!\s+(?:not|n't))",
    _I,
)
ELSE = when_used(
    r"\b(?:pto|time\s?sheets?|time\s?cards?|payroll|vacation|time\s+off|meeting|invite|vendor\s+list|change\s+order|purchase\s+(?:order|request)|p\.?o\.?\s+(?:request|for)|requisition|draw|"
    r"co\s{0,9}#?\s{0,9}\d+|expense\s+report|journal|\bje\b|budget)\b",
    _I,
)
# Without one of these an email says nothing of the kind, which is quick to tell.
ANY = when_used(
    r"\bok|pay|approv|h[oe]ld|good\s+to|fine|clear|reject|disput|sit\s+on|send|releas|process|\brun\b|check|wait|stop|paus|suspend|fr[eo]ez|postpon|defer|delay|refus|declin|cancel|void|duplicat|twice|double|wrong|incorrect|mistak|"
    r"error|over[- ]?(?:bill|charg|stat)|short|scratch|never|disregard|ignore|retract|revok|rescind|back\b|second\s+th|chang|paid|not\b|first|waiver|missing|without|need|fraud|scam|suspicious|pending|half|partial|reduc|skip|problem|issu|"
    r"wire|instead|leave|don'?t|sign|card|amex|visa",
    _I,
)
WAITS = when_used(r"\b(?:hold\w*|disput\w*|reject\w*|wait\w*|short[- ]?pay|cancel\w*|credit\s+(?:memo|note)|refus\w*)\b", _I)
PLAIN = frozenset(
    "this it the that invoice invoices inv bill bills one ones all both these them for from to on of and a please pls thanks thank you yes yep yeah ok okay sure hi hello job jobs code codes "
    "coded coding against po out account is are was per i i've have in full payment pay today now friday monday tuesday wednesday thursday saturday sunday last week approved approve go ahead good process release "
    "number no asap by my me fine check run attached above sincerely regards cc phase cost trade shows app apps application".split()
)

# --- Whose words -------------------------------------------------------------------------------------------------

_ANSWERS = when_used(r"\s*(?:\[[^\]\n]{1,30}\]\s*)?(?:re|fwd?)\s*:", _I)
# "Mike: OK to pay": pasted from a chat, or a greeting. Whose words they are can't be told.
_SAID_BY = when_used(r"\W{0,3}[A-Z][\w'.-]{1,30}(?:\s[A-Z][\w'.-]{1,30})?\s?:\s")
_BY = when_used(r"\b(?:approved|ok(?:ay)?(?:ed|'?d)?|cleared)\s+by\s+(?!me\b|phone\b|e-?mail\b|\d)|\b(?i:per|via|according\s+to|from)\s+(?!(?:PO|P\.O|Contract|Invoice|Inv|Job|Quote|Our|The)\b)(?-i:[A-Z][a-z]+)\s*(?:$|[,:-])", _I)
# A line that brings what someone else wrote: "Harbor says:", "Below is from the vendor", "Vendor's message below.".
_BRINGS = when_used(
    r":\s*$|^\W{0,3}[-=*_]{3,}\W*$|\b(?:below|beneath|following)\b|\b(?:from|by)\s+(?:the\s+|our\s+|their\s+)?(?:vendor|supplier|sub|subcontractor|customer)\b|\w's\s+(?:message|e-?mail|note|reply|response|request|text|words|comments?)\b"
    r"|\b(?:forward(?:ing|ed)|pass(?:ing|ed))\s+(?:(?:this|it|that)\s+)?(?:on|along|from|you)\b|\b(?:copied|pasted|pasting|copying)\b|\bsee\s+what\b|\b(?:got|received)\s+(?:this|the\s+following)\b"
    r"|\b(?:says?|said|writes?|wrote|repl(?:ies|ied)|emailed|texted|messaged)\s*[.\u2026]*$",
    _I,
)
_OWN_PAPER = when_used(r"\b(?:invoices?|bills?|statement|pay\s?app|copy|copies|cop(?:y|ies))\b", _I)
_GREETS = when_used(r"\W*(?:hi|hello|hey|dear|good\s+\w+|all|team|everyone|morning|afternoon)\b", _I)
# The app's own "Ask for an OK" email (pay_word.ask_draft): the answers it offers are nobody's.
_OUR_DRAFT = when_used(r"A\s+reply\s+with\s+[\"\u201c]OK\s+to\s+pay\b[^\"\u201d]{0,80}[\"\u201d],?\s+or\s+[\"\u201c]Hold\b[^\"\u201d]{0,80}[\"\u201d]\s+and\s+why,?\s+is\s+enough\.?", _I)

_SPLIT = when_used(r"(?<=[.!?])(?<!\b[Nn]o\.)(?<!\b[Ii]nv\.)(?<!\b[Aa]pp\.)\s+|\n(?=[^\S\n]*(?:\n|[A-Z0-9-]))")
# Between two things said in one sentence, when each has a word of paying or not.
_JOINTS = when_used(
    r"\s*[;:,]\s+|\s+(?:-{1,2}|[\u2013\u2014])\s+|\s*[\u2013\u2014]\s*|\s+(?:and|but|then|so|while|whereas)\s+(?:then\s+|please\s+)?(?!not\b)|\s+(?=(?:except(?:\s+for)?|but\s+not|excluding|other\s+than|apart\s+from|all\s+but)\b)", _I
)
_ACTS = when_used(
    r"\b(?:hold(?:ing)?|held|withhold\w*|pay(?:ing)?(?!\s?app)|releas\w+|approv\w+|ok(?:ay)?|fine|good|correct|clean|process\w*|issu(?:e|ing)|reject\w*|disput\w*|stop\w*|paus\w*|suspend|freeze|postpone|defer|delay|cut|wire|send|sit|skip|pull|wait\w*|lift\w*|void\w*|"
    r"cancel\w*|submit|leave|take|paid)\b",
    _I,
)
_LEFT_OUT = when_used(r"\W*(?:not|except|but\s+not|excluding|other\s+than|apart\s+from|all\s+but)\b", _I)


@dataclass(frozen=True)
class Said:
    kind: str  # "ok", "hold", "lift", or "wrote" when neither can be said
    words: str  # the sentence as it stands in the email (or its subject)
    clause: str = ""  # the part of it that says so, as the rules read it
    before: str = ""  # what stands before that part in the sentence
    doubt: bool = False  # "wrote", and it may be a stop
    paid: bool = False  # "wrote", and it says the bill is paid


def typed(body: str) -> str:
    """What the sender wrote above the first quoted line; "" for a bare forward, whose words are someone else's."""
    text = (body or "").replace("\r\n", "\n")
    quoted = QUOTE_START_RE.search(text)
    return (text[: quoted.start()] if quoted else text).strip()


def without_footers(text: str) -> str:
    """Without the legal footers: from the sentence that begins one to the end of its paragraph."""
    kept = []
    for paragraph in re.split(r"\n(?=[^\S\n]*\n)", text):
        if footer := DISCLAIMER_RE.search(paragraph):
            start = max((match.end() for match in _SPLIT.finditer(paragraph, 0, footer.start())), default=0)
            paragraph = paragraph[:start]
        kept.append(paragraph)
    return "\n".join(kept).strip()


def sentences(text: str) -> list[str]:
    return [part.strip() for part in _SPLIT.split(text) if part.strip()]


@lru_cache(maxsize=4000)
def read(subject: str, body: str) -> tuple[Said, ...]:
    """What an email says about paying, a clause at a time, in its sender's own words."""
    whole = typed(body)
    text = _OUR_DRAFT.sub(" ", without_footers(whole[:MOST_TEXT]))
    subject = subject or ""
    out: list[Said] = []
    if text and ANY.search(plain_text := normalize_text(text)):
        quoted = re.sub(r"\s*\n[\s>]*", " ", normalize_text((body or "")[len(whole) : len(whole) + 3000]))
        quoted = _OUR_DRAFT.sub(" ", quoted)[:1500]
        # An OK in the email that asks for one is nobody's answer.
        asked = "?" in subject and not _ANSWERS.match(subject)
        theirs = asked or len(whole) > MOST_FOR_OK
        quotes = 0
        for raw in sentences(text):
            sentence = normalize_text(raw)[:1000]
            for said in _said(raw, sentence, subject, plain_text, quoted):
                out.append(Said("wrote", said.words, said.clause, said.before) if said.kind == "ok" and (theirs or quotes % 2) else said)
            quotes += sum(raw.count(mark) for mark in "\"\u201c\u201d")
            theirs = theirs or _brings_others(sentence)
    if subject and not any(said.kind == "hold" for said in out) and not _ANSWERS.match(subject) and "?" not in subject:
        out += [said for said in _said(subject, normalize_text(subject)[:500], "", "", "") if said.kind == "hold"]
    return tuple(out)


def _brings_others(sentence: str) -> bool:
    """Whether what follows this sentence may be someone else's words."""
    found = _BRINGS.search(sentence)
    if not found or (_GREETS.match(sentence) and len(sentence) < 60):
        return False
    return found.group(0).lstrip().startswith(":") or not _OWN_PAPER.search(sentence)


def clauses(sentence: str) -> list[str]:
    """A sentence in the parts that each say something about paying: "Hold 7701 and 7702, pay 7703" is two. A part with
    no such word belongs to the one before it, or to the next when it leads up to it ("7701 and 7702 approved")."""
    cuts = [(0, 0), *((joint.start(), joint.end()) for joint in _JOINTS.finditer(sentence)), (len(sentence), len(sentence))]
    parts = [(cuts[n][1], cuts[n + 1][0]) for n in range(len(cuts) - 1) if cuts[n + 1][0] > cuts[n][1]]
    out: list[list] = []  # start, end, whether it says something, whether its numbers stand before its verb
    waiting: int | None = None
    for start, end in parts:
        part = sentence[start:end]
        left_out = bool(out) and bool(_LEFT_OUT.match(part)) and not _ACTS.search(_LEFT_OUT.sub("", part, count=1))
        verb = _ACTS.search(part)
        if left_out:
            out.append([start, end, False])
        elif verb:
            out.append([start if waiting is None else waiting, end, bool(re.search(r"\d", part[: verb.start()])) or waiting is not None])
            waiting = None
        elif not out or (out[-1][2] and re.search(r"\d", part)):
            waiting = start if waiting is None else waiting
        elif waiting is None:
            out[-1][1] = end
    if waiting is not None:
        if out:
            out[-1][1] = len(sentence)
        else:
            out.append([waiting, len(sentence), False])
    return [sentence[start:end] for start, end, _before in out]


def _said(raw: str, sentence: str, subject: str, text: str, quoted: str) -> list[Said]:
    if not ANY.search(sentence):
        return []
    out, before = [], ""
    for clause in clauses(sentence):
        kind = _kind(clause, before, sentence, subject, text, quoted)
        if kind:
            out.append(Said("wrote" if kind in ("doubt", "paid") else kind, raw, clause, before, kind == "doubt", kind == "paid"))
        before = sentence[: sentence.find(clause, len(before)) + len(clause)]
    return out


def _kind(clause: str, before: str, sentence: str, subject: str, text: str, quoted: str) -> str:
    """"hold", "lift", "ok", "wrote", "doubt" for what may be a stop, "paid", or ""."""
    # "OK to pay NO-3310", "Hold TAX-204": the letters are the number's, and no word.
    clause, before, sentence, subject, text, quoted = (_LETTERS.sub("N", part) for part in (clause, before, sentence, subject, text, quoted))
    if _LEFT_OUT.match(clause) and before and not _ACTS.search(clause):
        return ""
    asked = "?" in sentence
    if LIFT.search(clause) and not re.match(r"\W*(?:please\s+)?hold\s+off\b", clause, _I):
        return "" if asked else "doubt" if _LIFT_LATER.search(LIFT.sub(" ", clause)) else "lift"
    idle = _IDLE.search(clause) or (_FOR_PICKUP.search(clause) and not _WAITS_FOR.search(clause))
    left = _IDLE.sub(" ~ ", clause)
    if not _WAITS_FOR.search(clause):
        left = _FOR_PICKUP.sub(" ~ ", left)
    soft = _SOFT.search(left)
    left = _SOFT.sub(" ~ ", left)
    if hold := HOLD.search(left):
        lead = f"{before} {left[: hold.start()]}"
        if asked and not _CAN_YOU.match(sentence):
            return "doubt"
        if _PARTLY.search(_without_names(left)) and not re.search(r"\bin\s+full\b", left, _I):
            return "doubt"
        if _ASIDE.search(sentence) or (_MAYBE.search(lead) and not _IF_NOT_SENT.search(sentence) and not _CAN_YOU.match(sentence)):
            return "doubt"
        return "hold"
    if soft or DOUBT.search(left):
        return "doubt"
    if asked:
        return ""
    if all_paid(clause) and not _NOT_YET_PAID.search(before) and not _STILL_TO_PAY.search(sentence):
        return "paid"
    if (paid := _SAYS_PAID.search(left)) and not _NOT_YET_PAID.search(f"{before} {left[: paid.start()]}") and not _STILL_TO_PAY.search(sentence):
        return "paid"
    if idle:
        return "wrote"
    if not OK.search(clause) or ASKS.match(sentence):
        return ""
    # A bare "Approved" may answer a quoted question about holding it.
    answered = re.compile(r"\bhold", _I) if re.search(r"\bpay|\brelease|\bprocess", clause, _I) else WAITS
    if ELSE.search(f"{subject}\n{text}") or _care_beside(clause, _SENT_THE_REST.sub(" ", text)) or not _plain(sentence) or answered.search(quoted):
        return "wrote"
    return "ok"


def _plain(sentence: str) -> bool:
    """Whether nothing is in the sentence but the OK, the invoice, a job or code, names and thanks."""
    if re.search(r"[\"\u201c\u201d]|(?<!\w)'|\.\.\.|\u2026", sentence) or _SAID_BY.match(sentence) or _BY.search(sentence):
        return False  # someone else's words, or a sentence that trails off
    left = OK.sub(" ", sentence)
    words = re.findall(r"[A-Za-z][A-Za-z'&]*(?:-[A-Za-z]+)*", re.sub(r"\S*\d\S*", " ", left))
    shouted = sentence.upper() == sentence
    return all(word.lower() in PLAIN or (word[0].isupper() and not shouted) for word in words)
