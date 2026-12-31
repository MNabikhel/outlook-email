"""Common payment scams that change no bank details: money asked for in a way that can't be taken back, a card's number
with its security code, a new site to pay on, a file that opens with the password of your email or by scanning a code, the
sign-in to your bank, money sent by mistake that is to go back by wire.

Each is worth a phone call and never holds an email: a small vendor may take Zelle. A sentence that only lists ways to pay
("you can pay by check, card or Zelle") asks for none of this, and nor does one that warns of it."""

from __future__ import annotations

import re
from collections.abc import Iterator

from controller_inbox.classify import _negated
from controller_inbox.patterns import when_used

# A sentence, over line ends but not over an empty line. Its length has a limit, so a long email is still read quickly.
_SENTENCE = when_used(r"(?:[^.!?\n]|\.(?=\S)|\n(?![ \t]*\n)){1,500}")
_WORTH_READING = when_used(
    r"zelle|venmo|cash\s?app|bitcoin|\bbtc\b|crypto|ethereum|usd[tc]\b|tether|\bbc1|\b0x|prepaid|cvv|cvc|security\s+code|portal|website|page|link|password|code\s+on|bank\w{0,30}\s+(?:log|user|sign|pass|cred)|qr\s+code|difference|excess|remainder|overpa|(?:by|via)\s+wire",
    re.I,
)
_WARNS = when_used(r"\b(?:never|nobody|no\s+one|beware|scam\w*|phishing)\b", re.I)
_DENIES = when_used(r"\b(?:not|no\s+longer|cannot|won't|don't|doesn't|didn't|can't|fraud\w*)\b", re.I)

_COIN = r"(?:bitcoins?|btc|crypto(?:\s?currency)?|ethereum|usd[tc]|tether)"
_APP = r"(?:zelle|venmo|cash\s?app)"
_PREPAID = r"(?:prepaid|pre-paid)\s+(?:(?:debit|visa|money)\s+)?cards?"
_WAYS = r"(?:" + _COIN + r"|" + _APP + r"|" + _PREPAID + r")\b"
# "Send the funds by Zelle", "pay $7,912.44 in USDT", "Zelle the balance to 555-0177".
_PAID_SO = when_used(
    r"\b(?:pay|send|remit|transfer|wire|make\s+(?:(?:a|the|your|this)\s+)?(?:\w+\s+)?(?:payments?|deposit)|settle|submit|deposit)\b.{0,120}?\b(?:by|via|through|in|with|using|over|on|to\s+(?:our|my|this|the))\s+(?:(?:a|our|my)\s+)?"
    + _WAYS + r"|\b(?:zelle|venmo)\s+(?:(?:the|this|your)\s+(?:\w+\s+)?(?:payment|funds|money|balance|deposit|amount)|\$\s?\d)",
    re.I | re.S,
)
_MONEY = when_used(r"\b(?:payments?|funds|money|balance|invoices?|deposit|amount|bill|fees?|tax(?:es)?|penalty|total|pay|remit|settle)\b|\$\s?\d", re.I)
# Ways to pay to choose from. Bitcoin beside a prepaid card is no such list.
_OTHER_WAYS = when_used(
    r"\b(?:checks?|cheques?|credit\s+cards?|debit\s+cards?|cards?|cash(?!\s?app)|ach|online|paypal|bank\s+transfer)\b", re.I
)
_CHOICE = when_used(r"\b(?:you|customers|clients|guests)\s+(?:can|may|could)\b|\b(?:we|i)\s+(?:also\s+)?(?:accept|take)\b|\bif\s+you\b|\b(?:payment\s+)?(?:options|methods)\b", re.I)
_DONE = when_used(r"\b(?:i|we|they|he|she|you)\s+(?:already\s+)?(?:paid|sent)\b", re.I)
# A whole address: "error 0x80070005 on the payment upload" is none.
_WALLET = when_used(r"\b(?:bc1[a-z0-9]{8,80}|0x[a-f0-9]{20,40})\b", re.I)

_CARD_CODE = when_used(
    r"\b(?:e-?mail|send|reply|text|fax|forward|give|provide|confirm|verify)\b.{0,160}?\bcard\b.{0,120}?\b(?:cvv2?|cvc2?|security\s+code|3[- ]digit\s+code|code\s+on\s+the\s+(?:back|front))\b", re.I | re.S
)
_BY_PHONE = when_used(r"\b(?:by|over\s+the)\s+(?:tele)?phone\b|\bwhen\s+you\s+call\b|\bcall\s+us\b", re.I)

_NEW_PORTAL = when_used(
    r"\bnew\s+(?:(?:online|secure|vendor|customer|supplier)\s+)?(?:payments?|billing|remittance)\s+(?:portal|website|site|page|link|platform)\b", re.I
)
_USE_LINK = when_used(
    r"\b(?:use|click|follow|pay\s+(?:at|on|through|via|using|with))\s+(?:on\s+)?(?:this|the)\s+(?:(?:new|secure|following|payment)\s+)?(?:link|portal|website|site|page)\b", re.I
)
_FROM_NOW = when_used(r"\b(?:from\s+now\s+on|going\s+forward|from\s+today|in\s+(?:the\s+)?future|all\s+(?:future\s+)?(?:payments|invoices)|future\s+(?:payments|invoices)|instead\s+of)\b", re.I)

_MAIL_PASSWORD = when_used(
    r"\b(?:sign|log)(?:ging|ing)?[\s-]*(?:in|on)\b.{0,60}?\b(?:e-?mail|outlook|office\s?365|microsoft\s?365)\b.{0,30}?\bpassword\b"
    r"|\b(?:enter|confirm|use|verify)\s+your\s+.{0,40}?\be-?mail\b.{0,30}?\bpassword\b",
    re.I | re.S,
)
# "Sign in with your company email and password", from anyone but your own programs.
_WORK_SIGN_IN = when_used(r"\b(?:sign|log)[\s-]*in\s+with\s+your\s+(?:company|work|office|business)\s+e-?mail(?:\s+address)?\s+and\s+(?:e-?mail\s+)?password\b", re.I)
# "Your mailbox password expires today … keep the same password by signing in here".
_PASSWORD_ENDS = when_used(r"\b(?:mailbox|e-?mail|outlook|office\s?365|microsoft\s?365)\s+(?:account\s+)?password\s+(?:will\s+|is\s+(?:about\s+to\s+)?|has\s+)?expir", re.I)
_BY_LINK = when_used(r"\b(?:sign|log)(?:ging|ing)?[\s-]*in\s+(?:here|below)\b|\bclick\s+(?:here|below|the)\b|\b(?:keep|retain)\s+(?:the|your)\s+(?:same|current)\s+password\b|https?://", re.I)
_BANK_LOGIN = when_used(
    r"\b(?:verify|confirm|(?:re-?)?enter|provide|send|give|update|validate)\b[^.\n]{0,40}?\bbank(?:ing)?\s+(?:account\s+)?(?:log-?\s?ins?|user\s?names?|sign-?\s?in|passwords?|credentials)\b", re.I)
_SCAN = when_used(r"\bscan\b[^.\n]{0,40}\bqr\s+code\b", re.I)
# "Wire the difference back to our agent": a refund by check, or credited to the next bill, is an ordinary one.
_TOO_MUCH = when_used(r"\b(?:over-?pa(?:id|yment)|mistakenly|by\s+mistake|in\s+error|accident\w*|too\s+much)\b", re.I)
_BACK_BY_WIRE = when_used(
    r"\bwire\b[^.\n]{0,40}?\b(?:difference|excess|remainder|overpayment|extra|balance)\b|\b(?:difference|excess|remainder|overpayment|extra|balance)\b[^.\n]{0,60}?\b(?:by|via)\s+(?:wire|zelle)\b", re.I)
# "We'll send the balance by wire", "it was returned to you by wire": nothing for the reader to send.
_THEY_SEND = when_used(
    r"\b(?:we|i|they|he|she)(?:['’]ll|\s+will|\s+can|(?:['’]re|\s+are|\s+am)\s+going\s+to)\s+(?:\w+\s+){0,2}?(?:wire|send|pay|remit|return|refund)\b"
    r"|\b(?:was|were|has\s+been|have\s+been)\s+(?:wired|sent|paid|returned|refunded)\b(?!\s+(?:too\s+much|in\s+error|by\s+(?:mistake|accident)))", re.I)
_OWN_BILL = when_used(r"\bpay\b(?!\s+(?:statement|stub|slip))|\b(?:view|see|open|download)\s+(?:your|this|the)\s+(?:invoice|bill|statement)s?\b(?![^.\n]{0,60}\b(?:sign|log)\b)", re.I)
_LINKED = when_used(r"https?://|\bportal\b|\b(?:link|button)\b", re.I)
_TO_SEE = when_used(r"\b(?:view|open|see|access|review|sign|download|release)\b.{0,60}?\b(?:documents?|files?|invoices?|payments?|remittances?|authori[sz]ation|statements?|voicemail)\b", re.I | re.S)
# The thing named before the password is asked for: "a file was shared with you. Sign in … to view it."
_TO_SEE_IT = when_used(r"\bto\s+(?:view|open|see|access|review|read|download)(?:\s+(?:it|them))?\s*(?=[.!:\n]|$)", re.I)


# "Can you pay the $50 lunch with Venmo and expense it?": a colleague's small everyday spending, by an app.
_EVERYDAY = when_used(
    r"\b(?:lunch(?:es)?|dinners?|breakfasts?|coffees?|drinks|pizzas?|donuts|doughnuts|bagels|snacks|catering|parking|tolls?|taxi|cab|uber|lyft|tips?|flowers|birthday|office\s+supplies|"
    r"expense\s+(?:it|this|that|them)|expense\s+report)\b", re.I)
_NOT_EVERYDAY = when_used(r"\b(?:invoices?|balance|deposit|vendors?|suppliers?|contractors?|subs?|customers?|clients?|urgent\w*|confidential\w*|secret|between\s+us|quiet|wire)\b|" + _COIN + r"\b|" + _PREPAID, re.I)
# "$48.20", "$2k", "300 dollars", "send 2000 by Zelle".
_AMOUNT = when_used(
    r"\$\s?(\d[\d,]*(?:\.\d+)?)(\s?k\b)?|(?<![\w.,])(\d[\d,]*(?:\.\d+)?)(\s?k\b|\s*(?:dollars|bucks|usd)\b)|\b(?:pay|send|venmo|zelle|transfer)\s+(?:(?:him|her|them|me|over|about)\s+)?(\d[\d,]*(?:\.\d+)?)(?![\w-])", re.I)
_SMALL = 250
_SECRET = when_used(r"\b(?:urgent\w*|confidential\w*|secret|between\s+us|quiet)\b", re.I)

# A portal to send invoices to, where nothing is paid.
_SENDS_INVOICES = when_used(r"\b(?:submit|upload|send|enter|file|deliver)(?:ting|ing)?\s+(?:\w+\s+){0,4}?(?:invoices?|bills|w-?9s?|documents?|paperwork)\b", re.I)
# And what a customer says of its own paying: "so that we can pay you faster", "payment terms remain net 30".
_ONLY_LOOKS = when_used(
    r"\bpayments?\s+(?:status|history|dates?|terms|team|department)\b|\b(?:we|us)\s+(?:(?:can|will|may|to|then)\s+)*pay\s+you\b|\bfor\s+your\s+payment\b|\b(?:view|see|check|track|follow)(?:ing)?\s+(?:\w+\s+)?payments?\b", re.I)
_PAYS = when_used(r"\b(?:pay(?:ments?|ing)?|remit(?:tances?)?|wir(?:e|es|ing)|ach|bank(?:ing)?|cards?|deposits?|balance|funds|settle[ds]?)\b", re.I)


def found_in(text: str, *, ours: bool = False, colleague: bool = False) -> Iterator[tuple[str, re.Match[str]]]:
    """Each scam the sender's words show, with the sentence it is in. ``ours``: from a domain the user trusts, where a
    sign-in with the work password is how the company's own programs open. ``colleague``: from the user's own company, where a small lunch paid by
    Venmo is only that."""
    if not _WORTH_READING.search(text):
        return
    said: set[str] = set()
    before = ""
    for match in _SENTENCE.finditer(text):
        sentence, earlier = match.group(0), before
        before = sentence
        if not sentence.strip() or not _WORTH_READING.search(sentence) or _WARNS.search(sentence):
            continue
        denied = _DENIES.search(sentence)
        for key, found in (
            ("odd_payment", _odd_payment(sentence) and not (colleague and _everyday(f"{earlier} {sentence}", text[match.end() : match.end() + 300]))),
            ("card_details", not denied and _CARD_CODE.search(sentence) and not _BY_PHONE.search(sentence)),
            ("new_portal", _new_portal(sentence, earlier, text[match.end() : match.end() + 500])),
            ("mail_password", not ours and not denied and (_MAIL_PASSWORD.search(sentence) and (_TO_SEE.search(f"{earlier} {sentence}") or _TO_SEE_IT.search(sentence))
                                                           or _WORK_SIGN_IN.search(sentence) and _LINKED.search(text)
                                                           or _PASSWORD_ENDS.search(sentence) and _BY_LINK.search(text[match.start() : match.end() + 300]))),
            # Not the program that reads your statements: "your bank feed needs attention, update your bank login".
            ("bank_login", not denied and _BANK_LOGIN.search(sentence) and not re.search(r"\bbank(?:ing)?\s+(?:feeds?|connections?)\b", f"{earlier} {sentence}", re.I)),
            # Not "scan the QR code to view and pay your bill", or to view your invoice, as a utility prints it.
            ("scan_to_sign", not ours and not denied and _SCAN.search(sentence) and _TO_SEE.search(sentence) and not _OWN_BILL.search(sentence)),
            ("sent_too_much", _BACK_BY_WIRE.search(sentence) and not _THEY_SEND.search(sentence) and _TOO_MUCH.search(f"{earlier} {sentence}")),
        ):
            if found and key not in said:
                said.add(key)
                yield key, match


def _odd_payment(sentence: str) -> bool:
    if _WALLET.search(sentence) and _MONEY.search(sentence):
        return True
    asked = _PAID_SO.search(sentence)
    if not asked or not _MONEY.search(sentence) or _DONE.search(sentence) or _CHOICE.search(sentence) or _negated(sentence, asked.start()):
        return False
    # From the asking on: "our ACH is being updated, please send it by Zelle" gives no choice.
    return not _OTHER_WAYS.search(re.sub(_PREPAID, " ", sentence[asked.start() :], flags=re.I))


def _everyday(said: str, after: str) -> bool:
    # "Please pay the lunch by Venmo. The total is $3,900. Keep it between us.": what follows counts too.
    amounts = [float(re.sub(r"[^\d.]", "", found.group(0))) * (1000 if re.search(r"\dk|\d\sk", found.group(0), re.I) else 1) for found in _AMOUNT.finditer(f"{said}. {after}")]
    if _SECRET.search(after) or _NOT_EVERYDAY.search(said) or _WALLET.search(f"{said} {after}"):
        return False
    return bool(_EVERYDAY.search(said)) and all(amount <= _SMALL for amount in amounts)


def _new_portal(sentence: str, earlier: str, after: str) -> bool:
    both = f"{earlier} {sentence}"
    if not (_USE_LINK.search(sentence) and _NEW_PORTAL.search(both) and _FROM_NOW.search(both)):
        return False
    # "Use the portal to submit invoices" asks for no payment, unless something else around it does.
    rest = _ONLY_LOOKS.sub(" ", _NEW_PORTAL.sub(" ", _USE_LINK.sub(" ", f"{both}. {after}")))
    return not _SENDS_INVOICES.search(sentence) or bool(_PAYS.search(rest))
