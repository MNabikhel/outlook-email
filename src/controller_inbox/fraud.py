"""Payment-fraud check: scored signals, trusted senders, and verdicts the user teaches.

An email is blocked ("high") when the sender, in their own words, asks to change
bank details or buy gift cards and nothing vouches for them. Weaker signals add
up to a "caution" note that does not stop work. Quoted threads, legal footers and
"we will never change our bank details by email" notices do not count as a
request. Every check and verdict goes to the fraud log, and verdicts adjust how
much each signal counts next time.
"""

from __future__ import annotations

import csv
import io
import json
import logging
import re
import threading
import unicodedata
import uuid
from bisect import bisect_left, bisect_right
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from itertools import chain
from types import SimpleNamespace
from typing import TYPE_CHECKING

from controller_inbox import company, pay_accounts, pay_scams, trick_shapes, trouble
from controller_inbox.held_text import HeldText, begins, carried, held_texts, text_key
from controller_inbox.classify import (
    AUTOMATED_SENDERS,
    PAYMENT_CHANGE_RE,
    QUOTE_START_RE,
    account_only_opened,
    normalize_text,
    normalize_with_spans,
    own_words,
    pays_there,
)
from controller_inbox.models import Changed
from controller_inbox.patterns import when_used

if TYPE_CHECKING:
    import sqlite3
    from collections.abc import Callable, Iterable

    from controller_inbox.config import Settings
    from controller_inbox.models import AttachmentRecord, EmailRecord, OtherReading
    from controller_inbox.store import Store

log = logging.getLogger(__name__)

POINTS = {
    "bank_change": 50,
    "bank_change_quoted": 10,
    "bank_change_attachment": 20,
    "bank_change_told": 10,
    "payment_route": 15,
    "account_passed_on": 15,
    "odd_payment": 15,
    "card_details": 15,
    "new_portal": 15,
    "mail_password": 15,
    "bank_login": 15,
    "scan_to_sign": 15,
    "sent_too_much": 15,
    "look_alike_sender": 40,
    "favour_asked": 25,
    "sign_in_asked": 25,
    "unordered_fee": 20,
    "own_reply_outside": 20,
    "call_this_number": 20,
    "release_fee": 20,
    "gift_cards": 35,
    "account_numbers": 12,
    "payment_request": 5,
    "reply_to_mismatch": 25,
    "lookalike_domain": 40,
    "display_name_spoof": 25,
    "freemail_request": 10,
    "pressure": 10,
    "first_contact": 10,
    "model_said_bank_change": 12,
    "carries_held": 20,
    "held_file": 20,
    "follows_held": 20,
    "held_account": 20,
    "account_changed": 20,
    "account_unseen": 20,
    "reported": 60,
    "as_it_came": 20,
    "automated_sender": -20,
    "trusted_domain": -30,
    "trusted_sender": -60,
}

LABELS = {
    "bank_change": "Asks to change bank or payment details",
    "bank_change_quoted": "Bank-change wording in the quoted thread, not the sender's own words",
    "bank_change_attachment": "Attachment mentions changed bank details",
    "bank_change_told": "Says someone else's changed bank details were checked",
    "payment_route": "Asks to be paid another way than before",
    "account_passed_on": "Says money should go to another or a new account",
    "odd_payment": "Asks to be paid in a way that can't be taken back",
    "card_details": "Asks for a card number with its security code",
    "new_portal": "Says to pay on a new site from now on",
    "mail_password": "Asks you to sign in with the password of your email",
    "bank_login": "Asks for the sign-in to your bank",
    "scan_to_sign": "Asks you to scan a code to see or sign a paper",
    "sent_too_much": "Says you were sent too much, and to pay some of it back",
    "look_alike_sender": "The sender's address is almost, but not quite, one you know",
    "favour_asked": "From an outside address, wants something it doesn't name and says not to call",
    "sign_in_asked": "Asks you to sign in or give details on a page that may not be the real one",
    "unordered_fee": "A fee from an office you haven't heard from: maybe nobody ordered it",
    "own_reply_outside": "Shows your company's address, but replies go to somebody outside",
    "call_this_number": "Says you are being charged, and to call a number to stop it",
    "release_fee": "Asks for a small fee through a link, to release a parcel or settle a toll",
    "gift_cards": "Asks for gift cards",
    "account_numbers": "Gives account or routing numbers",
    "payment_request": "Asks for a payment or wire",
    "reply_to_mismatch": "Replies go to a different domain",
    "lookalike_domain": "Sender domain looks like a known one",
    "display_name_spoof": "Display name borrowed from someone else",
    "freemail_request": "Money request from a free email account",
    "pressure": "Urgency or secrecy",
    "first_contact": "First email from this address",
    "model_said_bank_change": "The local model read a bank-detail change",
    "carries_held": "Passes on an email held as possible payment fraud",
    "held_file": "Has a file that also came on an email held as possible payment fraud",
    "follows_held": "From the sender of an email held as possible payment fraud, in the same conversation",
    "held_account": "Gives the bank account of an email held as possible payment fraud",
    "account_changed": "Gives another account to pay than this sender did before",
    "account_unseen": "Asks to pay an account not seen before",
    "reported": "You reported this sender as fraud",
    "as_it_came": "This email is put together wrongly: other mail programs may show it differently",
    "automated_sender": "Automated sender",
    "trusted_domain": "Trusted domain",
    "trusted_sender": "Sender you trusted",
}

# A bank-change request in the sender's own words, or gift cards, is what can block an email.
CORE = {"bank_change", "gift_cards"}
SOFT_BANK = {"bank_change_quoted", "bank_change_attachment", "model_said_bank_change"}
# Without one of these there is nothing to steal, so other oddities stay quiet.
# Worth a phone call before paying, from anyone and whatever the score: never enough to hold an email.
CALL_FIRST = {"bank_change_told", "payment_route", "account_passed_on"}
# And so is one that shows a common scam, though it is about no bank details (pay_scams).
SCAMS = {"odd_payment", "card_details", "new_portal", "mail_password", "bank_login", "scan_to_sign", "sent_too_much", *trick_shapes.TRICKS}
CONTEXT = CORE | SOFT_BANK | CALL_FIRST | SCAMS | {"account_numbers", "payment_request", "lookalike_domain", "display_name_spoof", "reported"}
# What a caution about something else than bank details or gift cards is worth a phone call for.
ASKS = SCAMS | {"account_numbers", "payment_request", "lookalike_domain"}
# What a report teaches to weigh more: what sets the email apart. Not that it asks for a payment, gives an account or is due
# today, as every vendor's ordinary invoice does.
LEARNABLE = {
    key for key, points in POINTS.items()
    if points > 0 and key not in {"reported", "as_it_came", "carries_held", "held_file", "follows_held", "held_account", "account_changed", "account_unseen", "account_numbers", "payment_request", "pressure", "first_contact"}
}

# What a check puts on an email besides the hold itself: all of it goes when the check comes out otherwise.
CAUTION_FLAGS = {"payment_caution", "bank_change_caution", "call_first", "gift_card_request", "reported_sender", "carries_held_mail", "quotes_held_mail", "follows_held_mail", *trick_shapes.TRICKS}

# Said beside every email with a caution, wherever it is offered as work: the lists, Today, the tasks, the digest, the
# spreadsheets and the chat.
CHECK_FIRST = "Check before paying"
HELD_NOTE = "Held as possible payment fraud: verify by phone"  # and beside a held one, in the spreadsheets
MARKED_NOTE = "Held: you marked it as fraud"

# Signals that are about who sent an email, however it is shown.
_OF_THE_SENDER = {"reported", "lookalike_domain", "display_name_spoof", "look_alike_sender", "reply_to_mismatch", "own_reply_outside", "freemail_request", "first_contact"}

HIGH_AT = 50
CAUTION_AT = 20

# Providers that hand out mailboxes under their name in many countries: yahoo.co.uk, hotmail.fr, outlook.com.br, gmx.de.
_FREEMAIL_PROVIDERS = {
    "gmail", "googlemail", "yahoo", "ymail", "rocketmail", "outlook", "hotmail", "live", "msn", "windowslive", "aol",
    "gmx", "yandex",
}
# What follows the provider's name: a country code ("fr"), or "com", "net", "org" or "co", maybe with one ("co.uk").
_FREEMAIL_TAIL_RE = when_used(r"(?:(?:com|net|org|co)(?:\.[a-z]{2})?|[a-z]{2})")


class _FreeMail(frozenset):
    """The free-mail and ISP domains, where anyone can get an address. ``domain in FREEMAIL`` also covers a known
    provider under any country ending (``yahoo.co.uk``, ``hotmail.fr``), not only the domains listed."""

    def __contains__(self, domain: object) -> bool:
        if not isinstance(domain, str):
            return False
        domain = domain.strip().lower().strip(".")
        if frozenset.__contains__(self, domain):
            return True
        label, _, tail = domain.partition(".")
        return label in _FREEMAIL_PROVIDERS and bool(_FREEMAIL_TAIL_RE.fullmatch(tail))


FREEMAIL = _FreeMail({
    "gmail.com", "googlemail.com", "yahoo.com", "ymail.com", "outlook.com", "hotmail.com", "live.com", "msn.com",
    "aol.com", "icloud.com", "me.com", "mac.com", "proton.me", "protonmail.com", "pm.me", "gmx.com", "gmx.net",
    "mail.com", "yandex.com", "zoho.com", "zohomail.com", "fastmail.com", "tutanota.com", "tuta.io", "hey.com",
    # Country mail services.
    "web.de", "t-online.de", "freenet.de", "orange.fr", "wanadoo.fr", "free.fr", "laposte.net", "sfr.fr", "libero.it",
    "virgilio.it", "mail.ru", "inbox.ru", "rambler.ru", "qq.com", "163.com", "126.com", "naver.com", "rediffmail.com",
    "seznam.cz", "wp.pl", "o2.pl", "interia.pl",
    # Internet providers' mailboxes.
    "btinternet.com", "sky.com", "virginmedia.com", "talktalk.net", "ntlworld.com", "comcast.net", "att.net",
    "verizon.net", "sbcglobal.net", "bellsouth.net", "cox.net", "charter.net", "earthlink.net", "optonline.net",
    "frontier.com", "rogers.com", "shaw.ca", "sympatico.ca", "bigpond.com", "optusnet.com.au",
})

# A warning that frames the sentence as hypothetical ("we will never…", "if you receive…"), including
# the usual footer "we will never notify you of a change to our bank details by email".
_NEVER_DO = r"(?:change|ask|request|send|update|contact|email|notify|inform|tell|advise|alert)"
# "Nobody at TAZ", "none of our managers", "no executive": who will never ask, in a warning to the whole company.
_NOBODY = (
    r"(?:nobody|no[- ]?one|none\s+of\s+(?:us|(?:our|the|your)\s+\w+)|"
    r"no\s+(?:manager|executive|director|officer|employee|colleague|partner|leader|supervisor|member\s+of\s+\w+))"
)
STRONG_NOTICE_RE = when_used(
    r"(\bnever\s+" + _NEVER_DO + r"\b|\b(?:will\s+not|won'?t)\s+" + _NEVER_DO + r"\b|"
    r"\b" + _NOBODY + r"\b[^.,;:!?\n]{0,50}?\b(?:will|would|should|may)\s+(?:ever\s+)?(?:" + _NEVER_DO + r"|text|message|call|need)\b|"
    # Not "if you get a chance, buy gift cards": that is a request, said politely.
    r"\bif\s+you\s+(?:receive|get(?!\s+(?:a\s+)?(?:chance|moment|minute|second|sec)\b)|are\s+contacted)\b|"
    r"\bif\s+(?:anyone|anybody|someone|somebody)\s+(?:tells?|says?|claims?|emails?|calls?|contacts?)\b|"
    r"\b(?:scam|phishing|fraudulent|spoofed)\s+(?:e-?mails?|messages?|requests?|calls?)\b)",
    re.I,
)
# A warning word that can just as well introduce a real request ("please be aware our bank details have changed").
WEAK_NOTICE_RE = when_used(r"(\bbeware\b|\bbe\s+(?:aware|alert|vigilant)\b|\balways\s+(?:call|verify|confirm)\b)", re.I)
# Where one part of a sentence ends and the next begins ("…, but our bank details have changed"). A "please"
# starts a new part even without a comma: "if you receive our next invoice please pay it to our new account"
# asks for the change itself. Not "asked to please update", which still reports the hypothetical message.
CLAUSE_RE = when_used(
    r"[,;:]|\s[-–—]+\s|\s(?=(?:but|however|although|though|yet|whereas|so(?!\s+that\b))\b)|(?<!\bto)\s(?=(?:please|kindly)\b)", re.I
)
# Words that report what a hypothetical message says ("…, claiming to be us, saying our bank details have changed").
REPORTING_RE = when_used(
    r"\b(?:say(?:s|ing)?|said|claim(?:s|ed|ing)?|stat(?:es|ed|ing)|advis(?:es|ed|ing)|notif(?:y|ies|ied|ying)|"
    r"inform(?:s|ed|ing)?|tell(?:s|ing)?|told|ask(?:s|ed|ing)?|request(?:s|ed|ing)?|purport(?:s|ed|ing)?|"
    r"suggest(?:s|ed|ing)?|indicat(?:es|ed|ing)|alert(?:s|ed|ing)?)\b",
    re.I,
)
# A part of the sentence that turns away from the warning: what to do about it ("…, please call us") or a
# contrast ("…, but our bank details have changed"). A warning's reach ends there.
TURN_RE = when_used(
    r"\s*(?:(?:and|so|then)\s+)?(?:but|however|although|though|yet|whereas|(?:please\s+|kindly\s+)?(?:call|phone|telephone|"
    r"ring|contact|verify|confirm|check|ignore|delete|report|forward|speak|talk|do\s+not|don'?t|let\s+us\s+know))\b",
    re.I,
)
# What someone else's message claims, told as a warning: "emails claiming", "fraudsters may … claim",
# "criminals are sending emails purporting to come from us stating". It must lead straight to the change, and
# not be the sender's own message ("as our letter said our bank details have changed" is the sender's claim).
HEARSAY_RE = when_used(
    r"(?<!\bour )(?<!\bmy )\b(?:e-?mails?|messages?|letters?|calls?|texts?|requests?|notifications?|anyone|anybody|someone|somebody|"
    r"fraudsters?|criminals?|scammers?|imp[oe]stors?)\b[^.,;:!?\n]{0,60}?"
    r"\b(?:claim(?:s|ed|ing)?|say(?:s|ing)?|said|stat(?:es|ed|ing)|purport(?:s|ed|ing)?|tell(?:s|ing)?|told|"
    r"pretend(?:s|ed|ing)?|suggest(?:s|ed|ing)?|advis(?:es|ed|ing)|notif(?:y|ies|ied|ying)|inform(?:s|ed|ing)?)"
    r"(?:\s+(?:you|us|to\s+you|to\s+us|that))*(?:\s+(?:our|the|their|its|my|an?\s+(?:vendor|supplier)['’]s))?\s*$",
    re.I,
)
# "Emails claiming our vendors have new bank details and asking you to pay into a different account": nobody says of
# their own message that it claims or pretends something, so these need no word of fraud beside them.
CLAIMED_RE = when_used(
    r"(?<!\bour )(?<!\bmy )\b(?:e-?mails?|messages?|letters?|calls?|callers?|texts?|requests?)\b[^.,;:!?\n]{0,60}?"
    r"\b(?:claim(?:s|ed|ing)?|pretend(?:s|ed|ing)?|purport(?:s|ed|ing)?)\b[^.,;:!?\n]{0,100}$",
    re.I,
)
# A change some vendor or employee might ask for, spoken of in general: "when a vendor asks to change their bank
# details, who does the call back?", "a policy for vendors who want to update their bank details". The change is theirs,
# never "ours" (``_WRITERS_CHANGE_RE``).
_PAYEE = r"(?:vendors?|suppliers?|customers?|clients?|payees?|contractors?|employees?|staff|people|anyone|someone|somebody|anybody)"
ANY_PAYEE_RE = when_used(
    r"\b(?:when|whenever|if|where|before|after|once|every\s+time|any\s+time|how|what|process|policy|procedure|rules?|steps?)\b[^.,;:!?\n]{0,60}?"
    r"(?<!\byour )(?<!\bthis )(?<!\bthat )\b" + _PAYEE + r"\b[^.,;:!?\n]{0,50}$|"
    r"(?<!\byour )\b" + _PAYEE + r"\s+(?:who|that|asking|wanting|requesting|wishing|trying)\b[^.,;:!?\n]{0,40}$",
    re.I,
)
_WRITERS_CHANGE_RE = when_used(r"(?:[\w-]+\s+){0,3}?(?:our|my)\b", re.I)
# A colleague tells that the vendor was called and its new details checked: the call this app asks for, made already.
CALLED_BACK_RE = when_used(
    r"\b(?:called|phoned|telephoned|rang|(?:spoke|talked|checked)\s+(?:to|with))\b[^.;:!?\n]{0,80}?"
    r"\b(?:confirm(?:ed)?|verif(?:y|ied)|check(?:ed)?)\b[^.;:!?\n]{0,40}$",
    re.I,
)
# From checks to a wire or an ACH, or onto a new payment system: as often a vendor's ordinary wish as the start of a
# diverted payment, so it gets a phone call and no hold. The bank it goes to must be theirs: a form, a number or details.
ROUTE_RE = when_used(
    r"\b(?:no\s+longer|not|stopped|cannot|can'?t|don'?t|unable\s+to)\s+(?:be\s+)?(?:accept(?:ing)?|tak(?:e|ing)|process(?:ing)?|receiv(?:e|ing))\s+"
    r"(?:(?:any|paper|physical|more)\s+){0,2}(?:checks?|cheques?)\b(?=[\s\S]{0,300}?\b(?:our\s+(?:ach|bank|wire)|"
    r"(?:ach|wire|bank)\s+(?:form|details|information|info|instructions)|routing|account\s+below|sort\s+code|iban)\b)|"
    r"\b(?:please|kindly|could\s+you|can\s+you|need|want|prefer|like)\b[^.\n]{0,80}?\b(?:pay|paid|payment|send|remit|settle)\b[^.\n]{0,60}?"
    r"\b(?:by|via|through|as|with)\s+(?:an?\s+)?(?:ach|wire|eft|bank\s+transfer|electronic\s+(?:payment|transfer)|zelle)\b[^.\n]{0,40}?"
    r"\b(?:instead\s+of|rather\s+than|in\s+place\s+of|not)\s+(?:(?:by|with|via|an?|the|paper|mailing)\s+){0,2}(?:checks?|cheques?)\b|"
    r"\bre-?enrol?l?\s+(?:our|us)\b",
    re.I,
)
# A picture or a scan isn't read, but its name can say what it is: "new_bank_details.png". The change has to be what the
# name is about, so little may follow it: "change of bank holiday hours" and "bank change log" are something else.
NAMED_CHANGE_RE = when_used(
    r"(?<!\bno )\b(?:(?:new|updated?|revised|changed?|amended)\s+(?:bank(?:ing)?|remittance|ach|wire)\s+(?:account\s+)?(?:details|info(?:rmation)?|"
    r"account|instructions|letter|form)|(?:new|updated?|revised|changed?|amended)\s+payment\s+(?:details|info(?:rmation)?|instructions)|"
    r"(?:bank|remittance)\s+(?:account\s+|details\s+)?change|banking\s+(?:account|details)\s+change|change\s+of\s+bank(?:ing)?)"
    r"(?:\s+(?:account|details|info(?:rmation)?|form|letter|notice|notification|instructions|signed|final|copy|scan(?:ned)?|v?\d{1,8})){0,4}"
    r"(?:\s+from(?:\s+\w{1,30}){1,5})?\s*$",
    re.I,
)
# Words that make a sentence a warning about fraud, so reported claims in it are not the sender's own.
FRAUD_WORD_RE = when_used(r"\b(?:fraud\w*|criminals?|scam\w*|phish\w*|imperson\w*|imp[oe]stors?|spoof\w*)\b", re.I)
# A change spoken of in general: "any notification of a change of bank details", "all requests to update".
ANY_CHANGE_RE = when_used(
    r"\b(?:any|all|every)\s+(?:notifications?|notices?|requests?|e-?mails?|messages?|letters?|calls?|instructions?)\s+"
    r"(?:of|about|regarding|for|to|asking\s+(?:you\s+)?to)\s+(?:a\s+)?$",
    re.I,
)
# A colleague saying the quoted request was fake (not "this is not phishing", which vouches for it).
DISAVOW_RE = when_used(
    r"\b(?:(?:was|is|it'?s)\s+not\s+(?:them|legit\w*|genuine|real)|(?:wasn'?t|isn'?t)\s+(?:them|legit\w*|genuine|real)|"
    r"(?:is|was|looks\s+like|seems\s+like)\s+(?:a\s+)?(?:scam|phish\w*|fake|spoof\w*)|"
    r"(?<!not )(?<!n't )(?<!not a )(?<!no )phishing|"
    r"blocked\s+(?:the|this)\s+sender|reported\s+(?:it|this|the\s+sender))\b",
    re.I,
)
# "eGift cards" and "e-gift cards" are gift cards too.
GIFT_RE = when_used(
    r"(?:\b(?:(?:itunes|apple|google\s+play|steam|amazon|visa|target|walmart|ebay|best\s*buy)\s+)?(?:e-?)?gift\s*-?\s*cards?\b|"
    r"\b(?:itunes|google\s+play|steam)\s+cards?\b|"
    # "Vouchers" only where the numbers on their backs are wanted: an accountant's vouchers are something else.
    r"\bvouchers?\b(?=[^\n]{0,160}?\b(?:numbers?|codes?|photos?)\b[^.\n]{0,30}?\bbacks?\b))",
    re.I,
)
# "Our gift card program", "the gift card policy", "your gift card balance": not an ask by themselves.
GIFT_PROGRAM_RE = when_used(r"[^.\n]{0,40}\b(?:program|policy|balance)\b", re.I)
# ...unless it is asked to buy those cards: the buying word comes just before the mention, in the same part of
# the sentence, and is not "do not purchase" or a "purchase order" ("buy 10 Amazon gift cards for our program")...
GIFT_BUY_BEFORE_RE = when_used(
    r"(?<!not )(?<!n't )(?<!never )\b(?:buy|purchase(?!\s+orders?\b)|pick\s+up|grab)\b[^.?!;:\n]{0,40}$", re.I
)
# ...or the sentence asks for their codes.
GIFT_SEND_CODES_RE = when_used(r"(?<!not )(?<!n't )(?<!never )\bsend\b[^.\n]{0,40}\b(?:codes?|card\s+numbers|pins?)\b", re.I)
# Gift cards only count when someone is asked to get them or hand over their codes. Not "employees may not
# purchase gift cards" or "never buy gift cards for anyone who emails you".
GIFT_ASK_RE = when_used(
    r"(?<!not )(?<!n't )(?<!never )"
    # "Your gift card purchase receipt" tells of a purchase already made.
    r"\b(?:buy|purchase(?!\s+(?:receipts?|confirmation|summary|(?:is|was)\s+(?:complete|successful|confirmed))\b)|"
    r"pick\s+up|get\s+(?:me|us|some|them|a\s+few)|grab|send\s+(?:me|us)|need|scratch|codes?|card\s+numbers|pins?)\b",
    re.I,
)
# Store and prepaid cards that aren't called gift cards: "five Apple cards", "Amazon e-codes", "Vanilla Visa prepaid
# cards". A company also has Visa cards of its own, so these count only where someone is to buy them and send what is
# on them (``_buys_cards``).
_CARD_BRAND = (
    r"(?:itunes|apple|google\s+play|steam|amazon|visa|vanilla|mastercard|amex|american\s+express|target|walmart|ebay|best\s*buy|sephora|"
    r"razer(?:\s+gold)?|xbox|playstation)"
)
CARD_RE = when_used(
    r"\b(?:" + _CARD_BRAND + r"\s+){1,3}(?:pre-?paid\s+)?(?:cards?|(?:e-?)?(?:gift\s+)?(?:codes?|vouchers?))\b|"
    r"\bpre-?paid\s+(?:debit\s+)?(?:" + _CARD_BRAND + r"\s+)?cards?\b|\be-?gift\s+(?:codes?|vouchers?)\b|"
    r"\b(?:store|shopping|gift|retail)\s+vouchers?\b",
    re.I,
)
CARD_BUY_RE = when_used(r"(?<!not )(?<!n't )(?<!never )\b(?:buy|purchase|grab|get\s+(?:me|us)|pick\s+up|need\s+\d+)\b", re.I)
CARD_CODES_RE = when_used(
    r"\bscratch\b|\b(?:send|text|e-?mail|give|read|reply(?:\s+to\s+me)?\s+with)\b[^.\n]{0,60}?\b(?:codes?|pins?|card\s+numbers?|pictures?|photos?)\b", re.I
)
CARD_PRICE_RE = when_used(r"[$£€]\s?\d[\d,.]*\s+each\b|\bat\s+[$£€]\s?\d", re.I)
# "Pay within 24 hours by wire or by prepaid gift cards": no tax office or vendor is paid in gift cards. Not a shop's
# "customers who pay with gift cards", or staff given them.
CARD_PAYS_RE = when_used(r"\b(?:pay|paid|payments?|payable|settle[ds]?)\b", re.I)
CARD_BY_RE = when_used(r"\b(?:by|with|via|in|using|through)\s+(?:\w+\s+){0,3}$", re.I)
CARD_TAKEN_RE = when_used(
    r"\b(?:customers?|guests?|shoppers?|clients?|members?|employees?|staff|bonus(?:es)?|awards?|incentives?|accept\w*|redeem\w*|"
    r"liabilit\w*|polic(?:y|ies)|never|not|nobody|no\s+one)\b|n't\b",
    re.I,
)
# "I want to surprise the team with e-gift cards. Can you help me order them": the ask is in the next sentence.
GIFT_THEN_BUY_RE = when_used(r"(?<!not )(?<!n't )(?<!never )\b(?:buy|purchase|order)\s+(?:them|some)\b", re.I)
ACCOUNT_RE = when_used(
    r"(\b(?:routing|aba|account|acct|iban|swift|bic|sort\s+code)\b[\s#:.no]{0,12}(?:\*{2,}|[x•]{2,})?[\dA-Z][\d\- ]{5,}|"
    r"\b(?:routing|account|iban)\s+\*{4}\d{4}\b|\b[A-Z]{2}\d{2}[A-Z0-9]{11,30}\b)",
    re.I,
)
# Up to an amount's figures too ("release the $96,200.00 ACH batch"): a point between digits ends no sentence.
PAYMENT_ASK_RE = when_used(
    r"\b(?:process|send|release|make|initiate|pay|wire|transfer|remit|expedite)\b(?:[^.\n]|\.(?=\d)){0,60}"
    r"(?:\b(?:wire|payment|invoice|funds|transfer|ach|balance)|[$£€]\s?\d)|"
    r"[$£€]\s?\d[^\n]{0,80}?\b(?:must|needs?\s+to|has\s+to|have\s+to)\s+be\s+(?:wired|transferred|paid|sent)\b|"
    r"\b(?:wire|transfer)\s+(?:it|this|that)\b[^.\n]{0,40}?(?:(?<!\d)\d{7}|\*{4}\d{4})",  # "wire it today to 5566778812"
    re.I,
)
# A wire, an ACH or a sum to send is itself what is asked for: "process a wire of $61,200.00", "release the ACH
# batch". Not "please make payment by ACH or wire transfer", which is how an ordinary invoice says to pay it.
WIRE_ASK_RE = when_used(
    r"\b(?:process|send|release|make|initiate|expedite)\s+(?:(?:an?|the|this|that|our|my|attached|following|outgoing|urgent|quick|"
    r"immediate|confidential|same[- ]day|bank|[$£€]?\d[\d,.]*)\s+){0,4}(?:wire|ach|transfer)\b"
    r"(?!\s+(?:confirmations?|details|instructions|information|info|forms?|receipts?|advice|reports?|numbers?|fees?)\b)|"
    r"(?<!wire )(?<!bank )\b(?:wire|transfer)\s+(?:(?:me|us|them|the|out|outstanding|remaining)\s+){0,2}(?:funds|money|payment|balance|[$£€]\s?\d)",
    re.I,
)
# "Keep this between us", not "the contract between us and Acme".
_BETWEEN_US = r"keep\s+(?:this|it)\s+quiet|(?:keep\s+(?:this|it)|stays?|remains?|just|strictly)\s+(?:just\s+|strictly\s+)?between\s+us"
PRESSURE_RE = when_used(
    r"\b(?:urgent(?:ly)?|asap|immediately|right\s+away|today|within\s+the\s+hour|before\s+(?:noon|eod|cob)|"
    r"confidential|" + _BETWEEN_US + r"|don'?t\s+call|(?:don'?t|do\s+not)\s+(?:tell|mention|discuss)|"
    r"in\s+(?:a\s+)?meetings?|can'?t\s+(?:talk|take\s+calls?)|quick\s+favou?r)\b",
    re.I,
)
# Of those, the ones that keep the reader from checking: a secret, or a sender who can't be reached.
SECRECY_RE = when_used(
    r"\b(?:confidential|" + _BETWEEN_US + r"|don'?t\s+call|(?:don'?t|do\s+not)\s+(?:tell|mention|discuss)|"
    r"in\s+(?:a\s+)?meetings?|can'?t\s+(?:talk|take\s+calls?))\b",
    re.I,
)
_HOW_TO_RE = when_used(r"\bhow\s+(?:do|can|would|should|does)\s+(?:i|we|one|someone)\s+(?:\w+\s+)?$", re.I)
_BILLS_RE = when_used(r"\b(?:invoices?|payments?|pay|ach|bank(?:ing)?|remit\w*|wire|checks?|deposit)\b", re.I)
REPLY_PREFIX_RE = when_used(r"^\s*(?:(?:re|fw|fwd|aw|wg|tr)\s*:\s*)+", re.I)
EMBEDDED_ADDRESS_RE = when_used(r"(?<![\w.+-])[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_HOMOGLYPHS = (("rn", "m"), ("vv", "w"), ("cl", "d"), ("0", "o"), ("1", "l"), ("5", "s"))


@dataclass
class Signal:
    key: str
    points: int
    detail: str = ""
    elsewhere: str = ""  # ``_ELSEWHERE`` for one that isn't in the text a person sees

    @property
    def label(self) -> str:
        return LABELS.get(self.key, self.key.replace("_", " ")) + self.elsewhere


LEVELS = ("none", "caution", "high")
# What is said of a signal that was found only in an email as it came (``FraudCheck.with_other``).
_ELSEWHERE = " (as another mail program may show this email)"
# The lines about the parts of an email, in a quote of its letters, and what may be encoded letters.
_LETTERS = when_used(r"(?<![^\s“…])(?:--\S{1,200}|Content-[A-Za-z-]{1,40}(?:[ \t]?:|(?=…))|(?:charset|boundary|format)=\S{1,200}|(?:text|image|application|multipart|message)/\S{1,200}|base64|quoted-printable|[78]bit|(?:attachment|inline);(?=\s{0,9}(?:filename|[”…])))(?![^\s”…])|(?<![^\s“…])(?:file)?name=(?:\"([^\"”…]{0,200})\"?)?", re.I)
_CODED = when_used(r"(?<![^\s“…])(?=[A-Za-z0-9+/]*(?:=|\d[A-Za-z]|[a-z][A-Z][a-z0-9]*[A-Z])|[A-Za-z0-9+/]{30})[A-Za-z0-9+/]{10,}={0,2}(?![^\s”…])")


@dataclass
class FraudCheck:
    score: int
    level: str
    signals: list[Signal] = field(default_factory=list)
    trust: str = ""
    verdict: str = ""
    # What it passes on of mail held as possible payment fraud. "Not fraud" on this email itself puts that aside: the
    # user looked at it and knows.
    carried: Carried | None = None

    def with_other(self, other: FraudCheck, email: EmailRecord, came: EmailRecord) -> FraudCheck:
        """The check of an email that is put together wrongly, and that another mail program may show as it ``came``: as strict as
        this one and the ``other``, on the email as it came, and saying what was found only there."""
        both = replace(self, carried=(self.carried or Carried()).with_other(other.carried, email, came) if other.carried else self.carried)
        stricter = LEVELS.index(other.level) > LEVELS.index(self.level)
        if not stricter and set(other.flags) <= set(both.flags):
            return both
        here = {item.key for item in self.signals}
        there = [item for item in other.signals if item.points > 0 and item.key not in _OF_THE_SENDER]
        found = [item for item in there if item.key not in here] or (there if stricter else [])
        more = [item for item in other.signals if item.key in _OF_THE_SENDER - here]
        if found:
            more += [Signal("as_it_came", POINTS["as_it_came"], f"What says “{_ELSEWHERE.strip(' ()')}” was found only there"),
                     *(replace(item, detail=_without_letters(item.detail), elsewhere=_ELSEWHERE) for item in found)]
        return replace(both, level=other.level if stricter else self.level, score=max(self.score, other.score), signals=[*self.signals, *more])

    @property
    def passes_on(self) -> bool:
        return self.level != "high" and self.verdict != "safe" and self.carried is not None and bool(self.carried.passes_on)

    @property
    def cuts_quote(self) -> bool:
        """Whether it is filed by what its sender wrote: it passes a held email on, or has a held email's words in what
        it quotes, whoever sends it."""
        if self.level == "high" or self.verdict == "safe" or self.carried is None:
            return False
        return bool(self.carried.passes_on or self.carried.quoted_words)

    @property
    def quote_only_cut(self) -> bool:
        """Filed without its quote though it passes nothing on, which no flag says (``QUOTE_CUT``)."""
        return self.cuts_quote and not self.passes_on

    @property
    def flags(self) -> list[str]:
        passed_on = ["quotes_held_mail" if self.carried.own_invoice else "carries_held_mail"] if self.passes_on else []
        if self.level == "high":
            # What it is held for, when that isn't changed bank details, so the summary and the task say so
            # (actions.held_words).
            keys = {item.key for item in self.signals}
            why = "reported_sender" if "reported" in keys else "gift_card_request" if "gift_cards" in keys and "bank_change" not in keys else ""
            return ["fraud_risk", "do_not_process", *([why] if why else [])]
        if self.level == "caution":
            # "bank_change_caution" says the caution is about changed bank details, so the summary and tasks say so.
            bank = {item.key for item in self.signals} & ({"bank_change", "account_changed", "account_unseen", "held_account"} | SOFT_BANK | CALL_FIRST)
            gifts = any(item.key == "gift_cards" for item in self.signals)
            # Neither, and still about money, or from a copy of an address you know: a call before anything is paid or
            # sent. Not a borrowed name alone, on an email that asks for nothing.
            call = not bank and not gifts and not passed_on and any(item.key in ASKS for item in self.signals)
            follows = any(item.key == "follows_held" for item in self.signals)
            passed_on += ["follows_held_mail"] if follows else []
            # Only another way to pay: no account of theirs changed, so the words shown don't say one did.
            route = ["paid_another_way"] if bank == {"payment_route"} else []
            return ["payment_caution", *(["bank_change_caution"] if bank else []), *route, *(["gift_card_request"] if gifts else []),
                    *(["call_first", *(key for key in trick_shapes.TRICKS if any(item.key == key for item in self.signals))] if call else []), *passed_on]
        return passed_on

    def signal_dicts(self) -> list[dict]:
        return [{"key": item.key, "points": item.points, "detail": item.detail, "label": item.label} for item in self.signals]


@dataclass
class TrustContext:
    domains: set[str] = field(default_factory=set)
    senders: dict[str, str] = field(default_factory=dict)
    fraud_domains: set[str] = field(default_factory=set)
    known: dict[str, int] = field(default_factory=dict)
    names: dict[str, str] = field(default_factory=dict)
    ours: frozenset[str] = frozenset()  # the user's own company's domains (company.py)
    weights: dict[str, float] = field(default_factory=dict)
    mark: str = ""  # what the user had said when this was read (``Store.said_by_user``)
    # (sender, Reply-To) of the emails you marked Not fraud: that sender's answers do go there.
    answers: set[tuple[str, str]] = field(default_factory=set)
    _read: list[tuple] | None = field(default=None, repr=False)

    def __post_init__(self) -> None:
        self.names = name_index(self.names)

    def renew(self, store: "Store", settings: "Settings") -> None:
        """Read it again when the user trusted or reported someone, or gave a verdict, since: whoever files many emails
        with it goes on with what is so now."""
        if self.mark != store.said_by_user():
            vars(self).update(vars(trust_context(store, settings)))

    def known_read(self) -> list[tuple]:
        """The known domains, the most frequent first, each as ``_lookalike`` compares it: read once."""
        if self._read is None:
            self._read = [(item, count, *_as_compared(item)) for item, count in self.known.items()]
        return self._read


def name_key(name: str) -> str:
    """A display name as the fraud check reads it: "José García" and "Jose Garcia", or "O’Brien" and
    "O'Brien", are the same name. So are "Chen, Maya" and "Maya Chen"."""
    name = normalize_text(name or "")
    last, comma, first = name.partition(",")
    if comma and first.strip() and "," not in first:
        name = f"{first} {last}"
    return " ".join(name.lower().split())


def name_index(names: dict[str, str]) -> dict[str, str]:
    """Display names seen from trusted domains, keyed the way the fraud check reads a sender's name."""
    return {name_key(name): address for name, address in names.items() if name_key(name)}


def domain_of(address: str) -> str:
    address = (address or "").strip().lower()
    return address.rsplit("@", 1)[1].strip(">. ") if "@" in address else ""


@lru_cache(maxsize=4096)
def canonical_domain(domain: str) -> str:
    """One spelling of a domain, so "müller.de" and its punycode form "xn--mller-kva.de" are the same domain:
    lower case, with each punycode label read as the letters it stands for."""
    labels = []
    for label in (domain or "").strip().lower().split("."):
        if label.startswith("xn--"):
            try:
                label = label.encode("ascii").decode("idna")
            except UnicodeError:
                pass
        labels.append(unicodedata.normalize("NFC", label))
    return ".".join(labels)


def same_or_under(domain: str, other: str) -> bool:
    """``domain`` is ``other`` or one of its subdomains, however either is spelled (Unicode or punycode)."""
    domain, other = canonical_domain(domain), canonical_domain(other)
    return domain == other or domain.endswith("." + other)


def domain_matches(domain: str, trusted: set[str] | list[str]) -> str:
    """The trusted entry covering ``domain`` (itself or a parent domain), or ""."""
    for item in trusted:
        if same_or_under(domain, item):
            return item
    return ""


def trust_context(store: "Store", settings: "Settings") -> TrustContext:
    # Not a free-mail domain, though: a mailbox at gmail.com does not make every gmail.com sender a colleague.
    ctx = TrustContext(domains={domain for domain in settings.trusted_domain_list if domain not in FREEMAIL}, mark=store.said_by_user(), ours=company.ours(store, settings))
    for row in store.trust_entries():
        if row["kind"] == "domain":
            (ctx.domains if row["verdict"] == "safe" else ctx.fraud_domains).add(row["value"])
        elif row["kind"] == "sender":
            ctx.senders[row["value"]] = row["verdict"]
    ctx.fraud_domains -= ctx.domains
    # Every domain you hear from, however many newsletters write more often. Not one whose mail was held or that you
    # reported: the real vendor would be taken for a copy of it.
    ctx.known = {
        domain: count for domain, count in store.sender_domains(limit=-1, cleared=True)
        if not (ctx.fraud_domains and domain_matches(domain, ctx.fraud_domains))
    }
    ctx.names = name_index(store.names_at_domains(ctx.domains))
    verdicts = _verdicts(store)
    ctx.weights = learned_weights(store, verdicts)
    answers: dict[str, set[tuple[str, str]]] = {"marked_safe": set(), "marked_fraud": set()}
    for row in verdicts:
        for item in row["signals"]:
            if isinstance(item, dict) and item.get("key") == "reply_to_mismatch":
                answers[row["event"]].add(((row["sender_email"] or "").lower(), (item.get("detail") or "").lower()))
    ctx.answers = answers["marked_safe"] - answers["marked_fraud"]
    return ctx


def _verdicts(store: "Store") -> list[dict]:
    """What you said of each email, "fraud" or "not fraud": your latest word on it, however often you gave one,
    with every signal it had at any of them."""
    latest: dict[str, dict] = {}
    for row in store.fraud_log(limit=-1, events=("marked_fraud", "marked_safe")):
        kept = latest.setdefault(row["email_id"] or f"log {row['id']}", {**row, "signals": []})
        for item in row["signals"]:
            if isinstance(item, dict) and item.get("key") not in {one.get("key") for one in kept["signals"]}:
                kept["signals"].append(item)
    return list(latest.values())


def learned_weights(store: "Store", verdicts: list[dict] | None = None) -> dict[str, float]:
    """How much each signal counts, raised by every email you reported as fraud. A "not fraud" takes back what reports
    raised, never more: what is right about one sender's email says nothing about a stranger's."""
    tally: dict[str, list[int]] = {}
    for row in _verdicts(store) if verdicts is None else verdicts:
        for item in row["signals"]:
            key = item.get("key") if isinstance(item, dict) else None
            if key in LEARNABLE:
                counts = tally.setdefault(key, [0, 0])
                counts[0 if row["event"] == "marked_fraud" else 1] += 1
    weights = {}
    for key, (fraud_n, safe_n) in tally.items():
        weights[key] = round(max(1.0, min(1.6, 1 + 0.15 * (fraud_n - safe_n))), 2)
    return weights


def _requests(text: str) -> list[int]:
    """Where in the text a bank change or gift cards are asked for."""
    starts = [match.start() for match in PAYMENT_CHANGE_RE.finditer(text)]
    return starts + [match.start() for match in _gift_asks(text)]


def asks_in(text: str) -> bool:
    """Whether the text asks to change bank details or to buy gift cards, as the check reads it."""
    return bool(_requests(strip_notices(normalize_text(text))))


# The sender's own words, the thread and the files' are each gone through, and most of their sentences are the same ones.
@lru_cache(maxsize=128)
def _is_notice(sentence: str) -> bool:
    if STRONG_NOTICE_RE.search(sentence):
        # A warning covers the words after it, to the end of that part of the sentence:
        # "if you receive an email saying our bank details have changed, call us" is a warning.
        # A change asked for anywhere else is a request, whatever the sentence says after it:
        # "our bank details have changed, pay the new account, and if you receive other instructions call us",
        # "we will never ask for gift cards, but our bank details have changed".
        requests = _requests(sentence)
        if not requests:
            return True
        # Where each part of the sentence ends, found once for every warning in it.
        cuts = list(CLAUSE_RE.finditer(sentence))
        cut_starts = [cut.start() for cut in cuts]
        markers = list(STRONG_NOTICE_RE.finditer(sentence))
        scopes = []
        for marker in markers:
            after = bisect_left(cut_starts, marker.end())
            scopes.append((marker.start(), cut_starts[after] if after < len(cuts) else len(sentence)))
        inside = _spans_test(scopes)
        # A later part of the sentence that reports what the hypothetical message says is still the warning:
        # "if you receive an email from us, or anyone claiming to be us, saying our bank details have
        # changed, please call us". Its reach ends where the sentence turns to what to do, or to a contrast.
        turns = [cut.end() for cut in cuts if TURN_RE.match(sentence, cut.end())]
        reports = list(REPORTING_RE.finditer(sentence))
        report_starts = [report.start() for report in reports]
        marker_ends = [marker.end() for marker in markers]

        def reported(at: int) -> bool:
            before = bisect_left(cut_starts, at)
            part = cuts[before - 1].end() if before else 0
            last = bisect_left(report_starts, at) - 1
            if last < 0 or reports[last].start() < part or reports[last].end() > at:
                return False
            warning = bisect_right(marker_ends, part) - 1
            if warning < 0:
                return False
            turn = bisect_left(turns, marker_ends[warning])
            return not (turn < len(turns) and turns[turn] <= part)

        spoken_of = _spoken_test(sentence)
        return all(inside(at) or reported(at) or spoken_of(at) for at in requests)
    # "Beware of scams" is a notice; "please be aware our bank details have changed" is not.
    requests = _requests(sentence)
    if not requests:
        return bool(WEAK_NOTICE_RE.search(sentence))
    # "Beware of emails claiming our bank details have changed" and "any notification of a change of bank
    # details must be verified by phone" speak of a change; they do not ask for one.
    return all(map(_spoken_test(sentence), requests))


def _spoken_test(sentence: str):
    """A test for whether the change asked for at a point is one the sentence speaks of rather than asks for.

    In general terms ("any notification of a change of bank details", "any change of bank details", "when a vendor
    asks to change their bank details"), or as what someone else's message claims ("emails claiming our vendors have
    new bank details"; in a sentence that warns of fraud, "fraudsters may send emails saying our bank details have
    changed" too). Only that part of the sentence counts, so "beware, our bank details have changed" still asks.

    The sentence is read once for all the changes in it, and of each part only what comes just before the change: a
    long text with no full stop is one sentence, and stays quick.
    """
    parts = [cut.end() for cut in CLAUSE_RE.finditer(sentence)]
    warned = bool(WEAK_NOTICE_RE.search(sentence) or FRAUD_WORD_RE.search(sentence))

    def spoken_of(at: int) -> bool:
        before = bisect_right(parts, at)
        near = sentence[max(parts[before - 1] if before else 0, at - 240) : at]
        if ANY_CHANGE_RE.search(near):
            return True
        if sentence[at : at + 6].lower() == "change" and re.search(r"\b(?:any|all|every)\s+$", near, re.I):
            return True
        if CLAIMED_RE.search(near) or (ANY_PAYEE_RE.search(near[-160:]) and not _WRITERS_CHANGE_RE.match(sentence, at)):
            return True
        return bool(warned and HEARSAY_RE.search(near))

    return spoken_of


def _spans_test(spans: list[tuple[int, int]]):
    """A test for whether a point falls inside one of the spans (start included, end not)."""
    merged: list[list[int]] = []
    for start, end in sorted(spans):
        if merged and start <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    starts = [start for start, _end in merged]

    def inside(at: int) -> bool:
        index = bisect_right(starts, at) - 1
        return index >= 0 and at < merged[index][1]

    return inside


def strip_notices(text: str, read: dict[str, bool] | None = None) -> str:
    """Drop anti-fraud notices ("we will never change our bank details by email") before looking for a request.

    Only warnings are dropped: a sentence that asserts a change ("please be aware our banking
    details have changed") stays, whatever warning words it starts or ends with.

    A line that goes on in lower case is the same sentence, wrapped by the sender's mail program
    ("if you receive an email from anyone\\nsaying our bank details have changed, call us"), so it is
    read with the line before it. A new paragraph, or a line that starts afresh, is a part of its own.

    ``read`` keeps what was found of each part, for a check that asks about the same words more than once.
    """
    read = {} if read is None else read
    parts = re.split(r"(?<=[.!?])\s+|\n[ \t]*\n\s*|\n(?![ \t]*[a-z])", trick_shapes.without_advice(text or ""))
    parts = [re.sub(r"(?<![ \t])[ \t]*\n[ \t]*", " ", part) for part in parts]
    for part in parts:
        if part not in read:
            read[part] = _is_notice(part)
    return " ".join(part for part in parts if not read[part])


def _gift_ask(text: str) -> re.Match[str] | None:
    """A gift-card mention in a sentence that asks someone to buy them or send their codes."""
    found = _gift_asks(text)
    return found[0] if found else None


@lru_cache(maxsize=8)
def _gift_asks(text: str) -> tuple[re.Match[str], ...]:
    """Every gift-card mention in a sentence that asks someone to buy them or send their codes.

    Each sentence is read once, however many mentions it has, so a long run of them stays quick. One check reads
    the same text several times (the body, then with its files), so the last few are kept.
    """
    text = text or ""
    # A store's card called something else comes with its own ask.
    cards = [match for match in CARD_RE.finditer(text) if _buys_cards(text, match)]
    mentions = list(GIFT_RE.finditer(text))
    if not mentions:
        return tuple(cards)
    stops = [stop.start() for stop in re.finditer(r"\.(?!\d)|\n", text)]
    buying = [ask.start() for ask in GIFT_THEN_BUY_RE.finditer(text)]
    pays, taken = bool(CARD_PAYS_RE.search(text)), bool(CARD_TAKEN_RE.search(text))
    read: dict[tuple[int, int], tuple[bool, bool]] = {}
    found = []
    for match in mentions:
        before = bisect_left(stops, match.start())
        after = bisect_left(stops, match.end())
        span = (stops[before - 1] + 1 if before else 0, stops[after] if after < len(stops) else len(text))
        if span not in read:
            sentence = text[span[0] : span[1]]
            read[span] = (bool(GIFT_ASK_RE.search(sentence)), bool(GIFT_SEND_CODES_RE.search(sentence)))
        asks, sends = read[span]
        # "Buy 10 gift cards for our staff rewards program and send me the codes" is still an ask; "thank you for
        # your gift card program purchase" and "our gift card policy: do not purchase them" are not.
        if GIFT_PROGRAM_RE.match(text, match.end()) and not sends:
            lead = text[max(span[0], match.start() - 60) : match.start()]
            if not GIFT_BUY_BEFORE_RE.search(lead):
                continue
        then = bisect_left(buying, match.end())
        if asks or (then < len(buying) and buying[then] - match.end() <= 160) or (pays and _paid_in_cards(text, span, match, taken)):
            found.append(match)
    return tuple(sorted([*found, *cards], key=lambda match: match.start()))


def _buys_cards(text: str, match: re.Match[str]) -> bool:
    """Someone is asked to buy these cards for what is on them: a word for buying just before, and the codes, or a
    price for each, just after."""
    buying = CARD_BUY_RE.search(text[max(0, match.start() - 60) : match.start()])
    if not buying:
        return False
    after = text[match.end() : match.end() + 250]
    return bool(CARD_CODES_RE.search(after) or (not buying.group(0).lower().startswith("need") and CARD_PRICE_RE.search(after[:80])))


def _paid_in_cards(text: str, span: tuple[int, int], match: re.Match[str], taken: bool = True) -> bool:
    """The sentence asks to be paid in gift cards. ``taken``: somewhere the text says who else pays with them, or gets
    them."""
    before = text[max(span[0], match.start() - 200) : match.start()]
    if not (CARD_BY_RE.search(before[-60:]) and CARD_PAYS_RE.search(before)):
        return False
    return not taken or not CARD_TAKEN_RE.search(before) and not CARD_TAKEN_RE.search(text[match.end() : min(span[1], match.end() + 100)])


def told_of_a_call(text: str, match: re.Match[str]) -> bool:
    """The change found is someone else's, and the sentence says they were called about it ("I called Olsen Freight and
    confirmed their new bank details"), with nothing to pay and no account number."""
    before = text[max(0, match.start() - 180) : match.start()]
    return (
        not re.search(r"\b(?:our|my)\b", match.group(0), re.I)
        and not re.search(r"\b(?:our|my)\s+$", before, re.I)
        and bool(CALLED_BACK_RE.search(before))
        and not pays_there(text)
    )


def asks_for_more(text: str, other: str) -> bool:
    """``text`` asks to change bank details or buy gift cards where ``other``, a copy of the same email, doesn't:
    in the sender's own words, or anywhere in it."""

    def asks(words: str) -> tuple[bool, bool]:
        words = normalize_text(words)
        return tuple(bool(_requests(strip_notices(part))) for part in (own_words(words, keep_disclaimers=True), words))

    return any(here and not there for here, there in zip(asks(text), asks(other), strict=True))


def assess(
    ctx: TrustContext,
    *,
    subject: str,
    body: str,
    sender_name: str,
    sender_email: str,
    reply_to: str = "",
    attachments: list[tuple[str, str]] | None = None,
    history: int = 0,
    flags: list[str] | tuple[str, ...] = (),
    domain_history: int = 0,
    reply_domain_history: int = 0,
) -> FraudCheck:
    """``history`` counts earlier mail from this address, ``domain_history`` earlier mail from its domain and
    ``reply_domain_history`` earlier mail from the Reply-To's domain."""
    sender = (sender_email or "").strip().lower()
    domain = domain_of(sender)
    signals: list[Signal] = []
    # A zero-width space, an empty <span> or a Cyrillic "a" inside "bank" still reads as "bank". What the
    # user is shown as evidence is quoted from the email as written.
    evidence = _Evidence(subject, body)
    shown_name = sender_name
    subject, body, sender_name = normalize_text(subject), normalize_text(body), normalize_text(sender_name)

    def add(key: str, detail: str = "") -> None:
        points = POINTS[key]
        if points > 0:
            points = round(points * ctx.weights.get(key, 1.0))
        signals.append(Signal(key, points, detail))

    # A reply's subject repeats the thread it answers, so it is left out of the sender's own words, but
    # only when the body quotes that thread. "RE:" over a body with no quote is just a subject line.
    is_reply = bool(REPLY_PREFIX_RE.match(subject or "")) and bool(QUOTE_START_RE.search(body or ""))
    read: dict[str, bool] = {}
    mine = strip_notices(own_words(body), read)
    own = mine if is_reply else f"{subject or ''}. {mine}"
    everything = strip_notices(f"{subject or ''}.\n{body or ''}", read)
    # The sender's words with legal-footer paragraphs kept: a request tucked into a
    # "this email is confidential" paragraph is still the sender's request.
    mine_full = strip_notices(own_words(body, keep_disclaimers=True), read)
    own_full = mine_full if is_reply else f"{subject or ''}. {mine_full}"

    trusted_domain = domain_matches(domain, ctx.domains) if domain else ""
    # A ">" or "From:" line costs nothing to write: from a domain never seen before that you don't trust, wording
    # below one is still theirs, unless their own words disown it ("we have not changed our bank details"). A
    # reply's subject still belongs to the thread.
    stranger = (
        history == 0
        and domain_history == 0
        and not trusted_domain
        and ctx.senders.get(sender) != "safe"
        and not DISAVOW_RE.search(mine)
    )
    known = history > 0 or bool(trusted_domain) or ctx.senders.get(sender) == "safe"

    reply_domain = domain_of(reply_to)
    elsewhere = bool(reply_domain and domain and not same_or_under(reply_domain, domain) and not same_or_under(domain, reply_domain))

    def change_in(words: str) -> re.Match[str] | None:
        """The bank change the words ask for. That a new account was opened, with nothing to pay there, is only
        news from someone the user hears from. That someone else's new details were checked by phone, with nothing
        to pay, asks for nothing."""
        found = PAYMENT_CHANGE_RE.finditer(words)
        if trusted_domain and not elsewhere and not pays_there(words):  # "How do I change my direct deposit? Is there a form?"
            found = (item for item in found if not _HOW_TO_RE.search(words, max(0, item.start() - 40), item.start()))
        return next((item for item in found if not (known and account_only_opened(words, item)) and not told_of_a_call(words, item)), None)

    text = own
    match = change_in(own)
    if not match:
        text = own_full
        match = change_in(own_full)
    if not match and stranger:
        text = strip_notices(body or "", read) if is_reply else everything
        match = change_in(text)
    if match:
        add("bank_change", evidence.quote(text, match))
    else:
        quoted = change_in(everything)
        if quoted:
            add("bank_change_quoted", evidence.quote(everything, quoted))
        for filename, text in attachments or []:
            hit = PAYMENT_CHANGE_RE.search(strip_notices(normalize_text(text or "")))
            if hit:
                add("bank_change_attachment", filename)
                # A stranger's "RE: Updated bank details" over a quoted thread is still theirs when they attach the
                # bank-change letter too: a forged thread is how such a request is dressed up.
                said = PAYMENT_CHANGE_RE.search(subject or "") if stranger and is_reply else None
                if said:
                    add("bank_change", evidence.quote(subject or "", said))
                break
        if not trusted_domain and ctx.senders.get(sender) != "safe" and "bank_change_attachment" not in {item.key for item in signals}:
            for filename, _text in attachments or []:
                if NAMED_CHANGE_RE.search(re.sub(r"[\W_]+", " ", normalize_text(filename).rpartition(".")[0])):
                    add("bank_change_attachment", filename)
                    break
        if not known and not {item.key for item in signals} & SOFT_BANK:
            told = next((item for item in PAYMENT_CHANGE_RE.finditer(own_full) if told_of_a_call(own_full, item)), None)
            if told:
                add("bank_change_told", evidence.quote(own_full, told))
        route = ROUTE_RE.search(own_full)
        if route:
            add("payment_route", evidence.quote(own_full, route))
        moved = trick_shapes.another_account(own_full)
        if not moved and domain in FREEMAIL and history == 0:
            moved = trick_shapes.personal_handover(own_full)
        if moved:
            add("account_passed_on", evidence.quote(own_full, moved))
    gift = _gift_ask(own) or _gift_ask(own_full)
    if gift:
        add("gift_cards", evidence.quote(gift.string, gift))
    # Where the user's own company isn't known, a domain they trust stands for it.
    colleague = bool(domain and domain_matches(domain, list(ctx.ours))) if ctx.ours else bool(trusted_domain)
    for key, said in pay_scams.found_in(own_full, ours=bool(trusted_domain), colleague=colleague):
        add(key, evidence.quote(own_full, said))
    account = ACCOUNT_RE.search(own)
    if account:
        add("account_numbers", evidence.quote(own, account))
    ask = PAYMENT_ASK_RE.search(own)
    if ask:
        add("payment_request", evidence.quote(own, ask))
    pressure = PRESSURE_RE.search(own)
    if pressure:
        add("pressure", evidence.words(pressure.group(0)))
    if "model_said_bank_change" in flags:
        add("model_said_bank_change")

    keys = {item.key for item in signals}
    if domain in FREEMAIL and keys & (CORE | SOFT_BANK | {"payment_request", "account_numbers"}):
        add("freemail_request", domain)
    # A first email that asks for money in secret, or for a wire: the "boss" who writes from an unknown address and
    # is in meetings all day. Not a new vendor's first invoice, whatever it says about calling today.
    secret_ask = "payment_request" in keys and bool(SECRECY_RE.search(own) or WIRE_ASK_RE.search(own))
    if history == 0 and (keys & (CORE | {"bank_change_attachment"}) or secret_ask) and sender:
        add("first_contact", sender)

    if (
        elsewhere
        and not domain_matches(reply_domain, ctx.domains)
        and (sender, reply_to.lower()) not in ctx.answers
    ):
        add("reply_to_mismatch", reply_to.lower())

    # A free-mail provider is a company of its own, not a lookalike of another ("mail.com", "gmail.com").
    look = ""
    if domain and not trusted_domain and domain not in FREEMAIL:
        # A known name under another ending ("yourcompany.net") counts only when there is something to pay: the first
        # email from a real amazon.co.uk asks for nothing.
        money = bool(keys & (CORE | SOFT_BANK | {"payment_request", "account_numbers"}))
        look = _lookalike(domain, ctx, established=domain_history > 0, money=money)
        # A few polite emails first don't make it a domain you know.
        if not look and (domain_history == 0 and _BILLS_RE.search(own) or domain_history <= 3 and "account_numbers" in keys):
            look = _with_a_word(domain, ctx)
        if look:
            add("lookalike_domain", f"{domain} looks like {look}")
    # Answers go to the Reply-To, so it is checked as a sender would be. A domain you already get mail from
    # ("taz-uk.com" for the London office) is a real one of its own; anyone can have an address at a free-mail one.
    reply_known = bool(reply_domain) and reply_domain not in FREEMAIL and reply_domain_history > 0
    if not look and any(item.key == "reply_to_mismatch" for item in signals) and reply_domain not in FREEMAIL and not reply_known:
        look = _lookalike(reply_domain, ctx)
        if look:
            add("lookalike_domain", f"{reply_domain} looks like {look}")
    # Mail that shows one of the tricks known by their shape (trick_shapes), from nobody the user trusts.
    free = domain in FREEMAIL
    elsewhere = any(item.key == "reply_to_mismatch" for item in signals)  # then the sender's address proves nothing
    if domain and (elsewhere or not (trusted_domain or colleague or ctx.senders.get(sender) == "safe")):
        new = history == 0 and (free or domain_history == 0)
        thread = QUOTE_START_RE.search(body or "")
        quoted = body[thread.start() :] if thread else ""
        passed_for, how = trick_shapes.double(sender, sender_name, quoted, ours=ctx.ours)
        shown_as = sender
        if not how and elsewhere:
            passed_for, how = trick_shapes.double(reply_to.strip().lower(), sender_name, quoted, ours=ctx.ours)
            shown_as = reply_to.strip().lower()
        file_texts = [normalize_text((text or "")[:_LOOKED_AT]) for _name, text in attachments or []] if how or new else []
        paid_there = trick_shapes.double_with_bank(how, own_full, file_texts) if how else None
        # Mail from both domains is what a company with two of them sends, unless there is an account to pay in it.
        if how and (domain_history == 0 or paid_there):
            add("look_alike_sender", f"{shown_as} is not {passed_for}")
            if paid_there and not {item.key for item in signals} & CORE:
                add("bank_change", f"Bank details come with an address that is not {passed_for}")
        for key, said, note in trick_shapes.found_in(
            subject=subject or "", own=own_full if not is_reply else mine_full, files=file_texts, domain=domain, name=sender_name, ours=ctx.ours,
            outside=history == 0 and (free or elsewhere) or new and bool(ctx.ours), stranger=new, answers=is_reply,
        ):
            # Asked for the mailbox or bank sign-in already (pay_scams): that says it, with the call to make.
            if key == "sign_in_asked" and said and {item.key for item in signals} & {"mail_password", "bank_login"}:
                continue
            add(key, f"“{evidence.words(said)}”" if said else note)
        if any(item.key == "reply_to_mismatch" for item in signals) and trick_shapes.own_answered_outside(domain, reply_domain, f"{subject}\n{own_full}", ctx.ours):
            add("own_reply_outside", f"replies go to {reply_to.strip().lower()[:120]}")
    spoof = _display_name_spoof(sender_name, sender, domain, trusted_domain, ctx, shown=shown_name, money=history == 0 and bool(_BILLS_RE.search(own)))
    if spoof:
        add("display_name_spoof", spoof)

    # Machine mail ("no-reply@") rarely asks for anything, but anyone can pick that address on a domain of
    # their own. So it counts only from a sender you have mail from or a domain you trust, and never
    # against bank-change wording.
    keys = {item.key for item in signals}
    familiar = history > 0 or bool(trusted_domain)
    if any(needle in sender for needle in AUTOMATED_SENDERS) and familiar and not keys & ({"bank_change"} | SOFT_BANK):
        add("automated_sender")
    verdict_for_sender = ctx.senders.get(sender, "")
    reported = verdict_for_sender == "fraud" or (domain and domain_matches(domain, ctx.fraud_domains))
    trust = ""
    if reported:
        add("reported", sender if verdict_for_sender == "fraud" else domain)
    elif "reply_to_mismatch" in keys and not reply_known:
        # No trust, of the sender or their domain, when answers go to a domain you don't hear from: a trusted From is
        # easily forged, the Reply-To is where money goes.
        pass
    elif verdict_for_sender == "safe":
        add("trusted_sender", sender)
        trust = "sender"
    elif trusted_domain:
        add("trusted_domain", trusted_domain)
        trust = "domain"

    score = max(0, sum(item.points for item in signals))
    keys = {item.key for item in signals}
    verdict = "fraud" if "fraud_confirmed" in flags else "safe" if "fraud_cleared" in flags else ""
    if verdict == "fraud" or ("reported" in keys and verdict != "safe"):
        # Reporting a sender takes back an earlier "Not fraud" on their mail (``Store.hold_at_once``), so one that is
        # still here was given after the report, for this email.
        level = "high"
    elif verdict == "safe":
        # "Not fraud" lifts the block, a reported sender's too, but a request to change bank details still gets a
        # phone call before anyone pays, as it would from someone you trust.
        level = "caution" if keys & ({"bank_change"} | SOFT_BANK) else "none"
    elif keys & CORE:
        # The sender asks, in their own words, to change bank details or buy gift cards: that blocks
        # unless you trust them. From someone trusted it is still worth a phone call.
        level = "high" if not trust or score >= HIGH_AT else "caution"
    elif keys & SOFT_BANK and score >= HIGH_AT + 10:
        level = "high"
    elif score >= CAUTION_AT and keys & CONTEXT:
        level = "caution"
    elif keys & {"bank_change_quoted", "bank_change_attachment"} and not (trust and DISAVOW_RE.search(mine)):
        # Bank-change wording below a quote marker ("From:", ">") can be a forged thread, and a
        # colleague forwarding a vendor's change, under their own words or in a file, still needs a phone call before
        # anyone pays. So does a letter that says it, whoever sent it: trust is no reason to stay silent about it.
        # Only someone you trust saying it was fake ("it was not them") keeps it quiet: anyone
        # can write "this is not phishing" above a forged thread.
        level = "caution"
    elif keys & (CALL_FIRST | SCAMS):
        level = "caution"
    elif "model_said_bank_change" in keys:
        # The local model read a bank-detail change (reading.overlay_reading raised a caution for it). Its points
        # alone don't reach CAUTION_AT, but nothing about the email changed, so a later recheck keeps the caution.
        level = "caution"
    else:
        level = "none"
    return FraudCheck(score=score, level=level, signals=signals, trust=trust, verdict=verdict)


def dropped_file_body(email_id: str, sender_email: str, body: str, files: list[tuple[str, str]]) -> str:
    """A file dropped in the inbox folder on its own has no email around it: its text is the sender's own words."""
    if sender_email or not email_id.startswith("file-"):
        return body
    return "\n\n".join([body, *(text or "" for _name, text in files)])


# How long the pieces are that a scan's readings are looked at in.
_LOOKED_AT = 60_000


def _in_pieces(name: str, texts: "Iterable[str]") -> list[tuple[str, str]]:
    """The pages of a file, put together in pieces that ``assess`` looks at whole."""
    out, piece = [], ""
    for text in texts:
        if piece and len(piece) + len(text) > _LOOKED_AT:
            out.append((name, piece))
            piece = ""
        piece += f"{text}\n\n"
    return [*out, (name, piece)] if piece.strip() else out


def _every_reading(store: "Store", email: "EmailRecord") -> list[tuple[str, str]]:
    """The text of the email's files as each reader read it. A page read two ways is shown one way, and what only the
    other one could make out ("we have changed banks") counts all the same."""
    from controller_inbox.vision import page_text

    readings = store.file_readings([att.id for att in email.attachments])
    out = [(att.filename, att.extracted_text) for att in email.attachments]
    for att in email.attachments:
        pages = [row for _page, row in sorted(readings.get(att.id, {}).items()) if not att.sha256 or row["sha256"] in ("", att.sha256)]
        out += _in_pieces(att.filename, [row["first"] or "" for row in pages])
        out += _in_pieces(att.filename, [page_text(row["model_text"] or "") for row in pages])
    return out


def check_read(store: "Store", settings: "Settings", email: "EmailRecord", read: list[tuple[str, str]], *,
               ctx: TrustContext | None = None, now: datetime | None = None) -> bool:
    """New text of a stored email's files (file name, text), checked before it is kept: an email it would have been held
    for when it came is held now, before anybody or any model reads that text. Never lets one go. Returns whether the
    email is held."""
    if attachments_locked(email):
        return True
    ctx = ctx or trust_context(store, settings)
    ctx.renew(store, settings)
    also = [piece for name, text in read for piece in _in_pieces(name, _cut(text))]
    if assess_email(store, ctx, email, also=also).level != "high":
        return False
    from controller_inbox import pipeline

    with store.transaction() as conn:  # closed on the way, what follows the hold is done at the next start
        pipeline._note_unfiled(store, conn, add=email.id, key=pipeline.REFILED_KEY)
    email, _check = _check_and_file(store, settings, email, ctx=ctx, now=now, also=also)
    if held := attachments_locked(email):
        recheck_passed_on(store, settings, [email.id], ctx=ctx, now=now)
    with store.transaction() as conn:
        pipeline._note_unfiled(store, conn, drop=email.id, key=pipeline.REFILED_KEY)
    return held


def held_now(store: "Store", settings: "Settings", email: "EmailRecord", *, ctx: TrustContext | None = None, now: datetime | None = None) -> None:
    """An email just held: its meetings go, and the mail that passes it on is checked again."""
    from controller_inbox import calendar_events

    calendar_events.follow_hold(store, settings, email, now=now)
    recheck_passed_on(store, settings, [email.id], ctx=ctx, now=now)


def _cut(text: str) -> list[str]:
    """A long text in pieces of what ``assess`` looks at, each beginning a little before the last one ended."""
    text = text or ""
    return [text[at : at + _LOOKED_AT - 2] for at in range(0, max(len(text), 1), _LOOKED_AT - 1_000)]


def _file_of_held(store: "Store", email: "EmailRecord") -> str:
    """The name of a file of this email that also came, byte for byte, on a held one: on one that came before it, or
    from another address. Only files with words in them: a logo under every email proves nothing."""
    read = {att.sha256: att.filename for att in email.attachments if att.sha256 and (att.extracted_text or "").strip()}
    sender = (email.sender_email or "").lower()
    for row in store.mail_with_files(read):
        if row["held"] and row["id"] != email.id and (
            (row["sender_email"] or "").lower() != sender or (row["received_at"] or "") < (email.received_at or "")
        ):
            return f"“{read[row['sha256']]}”"
    return ""


def assess_email(store: "Store", ctx: TrustContext, email: "EmailRecord", *, also: "Iterable[tuple[str, str]]" = (), other: "OtherReading | None" = None) -> FraudCheck:
    """The check of a stored email, or one about to be (``assess_reading``). One that was divided anew is checked as it came too,
    each time: what makes that reading doubtful can come later, a verdict or another email. ``other``: how it came, when that
    isn't stored yet."""
    also = list(also)
    check = assess_reading(store, ctx, email, also=also)
    if check.level == "high" or (other := other or store.other_reading(email.id)) is None:
        return check
    came = other.of(email)
    return check.with_other(assess_reading(store, ctx, came, also=also), email, came)


def assess_reading(store: "Store", ctx: TrustContext, email: "EmailRecord", *, also: "Iterable[tuple[str, str]]" = ()) -> FraudCheck:
    """The check of an email stored, or about to be, in one way of reading it: what it says itself (``assess``), and
    whether it passes on one that is held, which nobody should pay from either. ``also``: text just read from its files
    (file name, text), not kept with it yet."""
    files = [*_every_reading(store, email), *also]
    check = assess(
        ctx,
        subject=email.subject,
        body=dropped_file_body(email.id, email.sender_email, email.body_text, files),
        sender_name=email.sender_name,
        sender_email=email.sender_email,
        reply_to=email.reply_to,
        attachments=files,
        history=store.sender_history(email.sender_email, exclude=email.id),
        flags=email.flags,
        domain_history=store.domain_history(domain_of(email.sender_email), exclude=email.id),
        reply_domain_history=store.domain_history(domain_of(email.reply_to), exclude=email.id),
    )
    if check.level == "high":
        return check
    check.carried = carried = _carried_as_read(store, email)
    own = carried.own(email.body_text)
    # Someone you trust saying it was fake passes on nothing to pay.
    told = bool(check.trust and DISAVOW_RE.search(strip_notices(own_words(normalize_text(own)))))
    if carried.passes_on:
        passed = carried.passes_on[0]
        check.signals.append(Signal("carries_held", POINTS["carries_held"], f"“{passed.subject}” from {passed.sender_name or passed.sender_email}"))
        check.score += POINTS["carries_held"]
        if check.level == "none" and check.verdict != "safe" and not told:
            check.level = "caution"
    if check.verdict != "safe" and not carried.passes_on and not told and (also_on := _file_of_held(store, email)):
        check.signals.append(Signal("held_file", POINTS["held_file"], also_on))
        check.score += POINTS["held_file"]
        if check.level == "none":
            check.level = "caution"
    if check.verdict != "safe":
        about = ("", "")
        if not carried.passes_on and (first := _follows_held(store, email)) is not None:
            about = ("follows_held", f"“{first.subject}” from {first.sender_name or first.sender_email}")
        elif not carried.passes_on and not told:
            about = ("held_account", pay_accounts.of_held(store, email, own_words(own), colleague=bool(check.trust) or company.colleague(email, ctx.ours) is not False))
        if about[1]:
            check.signals.append(Signal(about[0], POINTS[about[0]], about[1]))
            check.score += POINTS[about[0]]
            if check.level == "none":
                check.level = "caution"
        # Not one the wording gives away: a vendor's invoice that looks as it always did, with another account on it.
        another = pay_accounts.changed(store, email, ours=ctx.ours, leave_out=carried.files,
                                       own=dropped_file_body(email.id, email.sender_email, own_words(own), files))
        key = "account_changed" if another else "account_unseen"
        if not another and not {"bank_change", "held_account"} & {item.key for item in check.signals} and not told:
            whole = strip_notices(normalize_text(email.body_text or ""))
            another = pay_accounts.unseen(store, email, strip_notices(own_words(normalize_text(own))), whole, colleague=company.likely(email, ctx.ours), ours=ctx.ours, leave_out=carried.files)
        if another:
            check.signals.append(Signal(key, POINTS[key], another))
            check.score += POINTS[key]
            if check.level == "none":
                check.level = "caution"
    return check


# What a page says when it won't open, show or download a held email's files (or its original, which has them).
LOCKED_FILES = (
    "This email is flagged as possible payment fraud, so its files don't open. "
    "Verify it by phone, then press Not fraud in its fraud check."
)
LOCKED_ORIGINAL = (
    "This email is flagged as possible payment fraud, so it doesn't open in your mail app or download: there its "
    "links and files would work. Verify it by phone, then press Not fraud in its fraud check."
)
# And for one you said is fraud: there is no call left to ask for.
LOCKED_FILES_MARKED = "You marked this email as fraud, so its files don't open."
LOCKED_ORIGINAL_MARKED = "You marked this email as fraud, so it doesn't open in your mail app or download: there its links and files would work."
# The same for a held email's file, or the whole of it, that another email passes on (``held_files``).
LOCKED_COPY = (
    "This file is from an email held as possible payment fraud, so it doesn't open here either. "
    "Verify that email by phone, then press Not fraud in its fraud check."
)
LOCKED_COPY_ORIGINAL = (
    "This email has files from an email held as possible payment fraud, so it doesn't open in your mail app or "
    "download. Verify that email by phone, then press Not fraud in its fraud check."
)
# And when that email was deleted in Outlook since: there is nothing left to mark but this one.
_GONE = "Verify that email by phone, then press Not fraud in its fraud check."
_GONE_NOW = "That email is no longer in your mail: verify by phone, then mark this one Not fraud in its fraud check."
LOCKED_COPY_GONE = LOCKED_COPY.replace(_GONE, _GONE_NOW)
LOCKED_COPY_ORIGINAL_GONE = LOCKED_COPY_ORIGINAL.replace(_GONE, _GONE_NOW)


# While much mail is read from Outlook the newest first, and for the short while after it that puts it in order.
STILL_CHECKING = "CloseDesk is still reading your mail and checking it for payment fraud"
_IF_IT_STANDS_STILL = (
    "If Outlook is closed, open it: the rest of your mail is read from it. Settings → Sync inbox says how it stands. If Outlook "
    "won't be read on this computer any more, press Disconnect there."
)
LOCKED_FILES_UNCHECKED = f"{STILL_CHECKING}, so this email's files don't open yet. They open by themselves once it is done. {_IF_IT_STANDS_STILL}"
LOCKED_ORIGINAL_UNCHECKED = f"{STILL_CHECKING}, so this email doesn't open in your mail app or download yet. It does once that is done."
# The same in the fraud check of an email the finished checks may still hold, and over the ones flagged so far.
NOTHING_FOUND_YET = f"{STILL_CHECKING}. What it finds about this email shows here by itself once that is done."
NOT_ALL_CHECKED = f"{STILL_CHECKING}: what is flagged so far may not be all."
MODEL_WAITS = f"{STILL_CHECKING}, so the local model isn't asked anything until it is done. {_IF_IT_STANDS_STILL}"
NOT_WITH_ALL = "Some mail in Outlook couldn't be read, so your mail wasn't compared with all of it: what is flagged may not be all. Settings → Sync inbox says what to do."
# Of mail that was checked while a part of it was missing for good, as far as anyone knew (``outlook_sync.part_read``).
PART_CHECKED = "This email was compared only with the mail CloseDesk could read from Outlook, not with all of it. Check a vendor you don't know by phone before you pay."


def attachments_locked(email: "EmailRecord") -> bool:
    """Files on a suspected-fraud email are not opened or given to the model until the user clears it."""
    from controller_inbox.models import DocumentType

    if "fraud_cleared" in email.flags:
        return False
    return "fraud_risk" in email.flags or email.category == DocumentType.PAYMENT_INSTRUCTION_CHANGE


def not_checked_yet(store: "Store", email: "EmailRecord") -> bool:
    """Whether the email came with a reading of Outlook whose checks for payment fraud aren't finished
    (``outlook_sync.unsorted_since``). It isn't held, but may be once they are: its files stay shut until then."""
    from controller_inbox.outlook_sync import unsorted_since

    if email.source == "chat" or "fraud_cleared" in email.flags:  # a file you added yourself, or mail you checked
        return False
    since = unsorted_since(store)
    return bool(since) and (email.created_at or "") >= since


def unchecked_among(store: "Store", email_ids: "Iterable[str]") -> set[str]:
    """Which of these emails aren't checked for payment fraud yet (``not_checked_yet``), and aren't held as they are."""
    if not model_waits(store):
        return set()
    found = store.get_emails(list(dict.fromkeys(email_ids)), brief=True)
    return {email.id for email in found.values() if not attachments_locked(email) and not_checked_yet(store, email)}


def model_waits(store: "Store") -> bool:
    """Whether the local model is asked nothing just now: mail that may turn out to be payment fraud is here, and any
    question may look at it."""
    from controller_inbox.outlook_sync import unsorted_since

    return bool(unsorted_since(store))


def not_all_checked(store: "Store") -> str:
    """What is said with the mail that is flagged, or with there being none, while the checks aren't finished or lack a
    folder or message Outlook won't hand over; "" when they went by all of it."""
    from controller_inbox import outlook_sync

    return NOT_ALL_CHECKED if model_waits(store) else NOT_WITH_ALL if outlook_sync.gaps(store) else ""


def doubted(email: "EmailRecord") -> bool:
    """Whether the email has a caution: it isn't held, and is to be checked by phone before anything is paid."""
    return "payment_caution" in email.flags and not attachments_locked(email)


def caution_for_model(email: "EmailRecord") -> str:
    """What the model is told of an email with a caution, wherever it is given one: to have it checked first, and the
    addresses, as a name alone looks the same on a copy of someone's mail. "" for any other email."""
    if not doubted(email):
        return ""
    reply_to = (email.reply_to or "").strip()
    answers = f"; answers go to {reply_to}" if reply_to and domain_of(reply_to) != domain_of(email.sender_email) else ""
    return (
        "Warning: check before paying — tell the user to call the sender first, on a number they already have. "
        f"The address it came from is {email.sender_email or 'not given'}{answers}."
    )


QUOTED_HELD = "(The quoted thread below this is left out: it includes an email held as possible payment fraud.)"
HELD_FILE = "(This file is left out: it is from an email held as possible payment fraud.)"
# The same for a file of mail whose checks aren't finished (``not_checked_yet``).
UNCHECKED_FILE = f"({STILL_CHECKING}, so this file doesn't open yet. It does once that is done.)"
# How an email attached to another is kept among its files (folder_mail._forward_text).
ATTACHED_MAIL = "Forwarded message\nSubject: "
# What the second file of a name has in it (folder_mail.unique_attachments).
_NUMBERED = when_used(r" \(\d{1,9}\)\Z")


@dataclass
class Carried:
    """What an email has of mail held as possible payment fraud."""

    quotes: bool = False  # its text quotes some, or may: the conversation has a held email, and it quotes a thread
    cut: int | None = None  # where in its text what its sender wrote ends and the quote begins
    files: set[str] = field(default_factory=set)  # the ids of its files that are a held email's
    passes_on: list[HeldText] = field(default_factory=list)  # the held emails that are in it for certain, the latest first
    own_invoice: bool = False  # it brings an invoice that isn't a held email's
    numbers: set[str] = field(default_factory=set)  # the held emails' invoice numbers (``links.number_key``)
    same_subject: bool = False  # its subject is a held email's
    names: bool = False  # the same, also where nothing else of that email is in it: a plain "Will do" that answers it
    gone: bool = False  # every held email it has something of was deleted in Outlook since
    quoted_words: bool = False  # a held email's words are in what it quotes
    under: str = ""  # what its sender wrote below that quote

    def own(self, body: str) -> str:
        """What its sender wrote of ``body``."""
        body = (body or "").replace("\r\n", "\n")
        return body if self.cut is None else body[: self.cut].rstrip()

    def with_other(self, other: Carried, email: EmailRecord, came: EmailRecord) -> Carried:
        """This, and what the email has of held mail as it ``came``. Where in the text that is shown the held words of that one
        are can't be told, nor which of the files it hasn't has them: nothing of them counts as the sender's own then."""
        if not (other.quotes or other.files or other.names):
            return self
        ids = {text.id for text in self.passes_on}
        same = self.cut is not None and {text.id for text in other.passes_on} <= ids
        there = {att.sha256 for att in came.attachments} - {""}
        unknown = {att.id for att in email.attachments if att.sha256 not in there} if other.quotes or other.files else set()
        return Carried(
            quotes=self.quotes or other.quotes, cut=self.cut if other.cut is None or same else 0, files=self.files | other.files | unknown,
            passes_on=sorted([*self.passes_on, *(text for text in other.passes_on if text.id not in ids)], key=lambda text: text.came, reverse=True),
            own_invoice=self.own_invoice and other.own_invoice, numbers=self.numbers | other.numbers, same_subject=self.same_subject or other.same_subject,
            names=self.names or other.names, gone=other.gone and (self.gone or not self.quotes), quoted_words=self.quoted_words or other.quoted_words,
            under=self.under if other.cut is None or same else "",
        )


@dataclass
class HeldNear:
    """The mail held as possible payment fraud, for telling which other emails carry its words. Worked out once for a
    run over much mail, such as indexing it for search by meaning (``held_neighbours``)."""

    ids: set[str]  # the emails in a conversation with a held one, not the held ones themselves
    heads: list[HeldText]  # the held emails
    others: dict[str, OtherReading] | None = None  # how the emails that were divided anew came (``Store.other_readings``)


def held_neighbours(store: "Store") -> HeldNear:
    from controller_inbox.links import conversation_of_keys, members_of_each

    texts = held_texts(store)
    near: set[str] = set()
    here = []
    for text in texts:
        email = None if text.gone else store.get_email(text.id)
        if email is not None:
            here.append(email)
        elif text.keys:
            near |= conversation_of_keys(store, text.keys)
    near = near.union(*members_of_each(store, here).values())
    return HeldNear(near - {text.id for text in texts}, texts, store.other_readings() if texts else {})


def _in_conversation(store: "Store", email: "EmailRecord", held: list[HeldText]) -> set[str]:
    """The held emails that are in the email's conversation, those deleted in Outlook since among them."""
    from controller_inbox.links import conversation_keys, conversation_members

    members = conversation_members(store, email.id, email.threading, email.internet_message_id, email.conversation_id)
    found = members & {text.id for text in held}
    if any(text.keys for text in held):
        mine = {value for _kind, value in conversation_keys(email.threading, email.internet_message_id, email.conversation_id)}
        for kind in ("thread", "msg"):
            mine |= set(store.link_values_of(sorted(members), kind))
        found |= {text.id for text in held if text.keys & mine}
    return found


def _follows_held(store: "Store", email: "EmailRecord") -> HeldText | None:
    """The held email whose sender writes again in the same conversation ("Can you confirm the update is done?"): what
    they ask now waits for the same phone call. Only of one that came before it."""
    held = [text for text in held_texts(store) if text.id != email.id and text.before(email.received_at or "")]
    if not held:
        return None
    there = _in_conversation(store, email, held)
    mine = {(address or "").strip().lower() for address in (email.sender_email, email.reply_to)} - {""}
    for text in sorted((text for text in held if text.id in there), key=lambda text: text.came, reverse=True):
        other = None if text.gone else store.get_email(text.id)
        if mine & {text.sender_email, ((other.reply_to if other else "") or "").strip().lower()}:
            return text
    return None


_QUOTED_SUBJECT_RE = when_used(r"^[ \t>*]*subject[ \t]*:[ \t*]*(\S.*)$", re.I | re.M)
_SUBJECT_TAG_RE = when_used(r"^\s*\[[^\]\n]{1,20}\]\s*")


@lru_cache(maxsize=4096)
def _plain_subject(subject: str) -> str:
    """The subject without "RE:", "FW:" and a gateway's "[EXTERNAL]", for matching a quote to the email quoted."""
    text, before = " ".join((subject or "").split()).lower(), None
    while text != before:
        before, text = text, _SUBJECT_TAG_RE.sub("", REPLY_PREFIX_RE.sub("", text)).strip()
    return text


def _held_named(text: str, heads: list[HeldText], subject: str = "") -> set[str]:
    """The held emails that ``text`` (a quoted thread, or an email attached to another) carries, going by its header
    lines: the subject is a held one's, and its sender is named. ``subject``: of the email quoting it, for the mail
    programs that write only "On Monday, Dana wrote:"."""
    subjects = {_plain_subject(line) for line in [subject, *_QUOTED_SUBJECT_RE.findall(text)]} - {""}
    said = text.lower()
    found = set()
    for head in heads:
        if _plain_subject(head.subject) not in subjects:
            continue
        name = head.sender_name.lower()
        if (head.sender_email and head.sender_email in said) or (len(name) >= 4 and name in said):
            found.add(head.id)
    return found


def _spaced(text: str) -> str:
    words = re.findall(r"[^\W_]+", text.lower())
    return f" {' '.join(words)} "


def _written_under(body: str, held: list[HeldText]) -> str:
    """What is written under a quote marked with ">" on every line: the sender's own, when they answer below it. "" for
    a quote with any other line in it, and where a held email's words are down there too."""
    quote = QUOTE_START_RE.search(body)
    if not quote:
        return ""
    lines = body[quote.start():].split("\n")
    if not lines[0].lstrip().startswith(">"):
        lines = lines[1:]  # "On Monday, Dana wrote:"
    marked = [at for at, line in enumerate(lines) if line.lstrip().startswith(">")]
    if not marked or any(line.strip() and not line.lstrip().startswith(">") for line in lines[: marked[-1]]):
        return ""
    under = "\n".join(lines[marked[-1] + 1 :]).strip()
    said = _spaced(under)
    return "" if any(sentence.said in said for text in held for sentence in text.sentences) else under


def _held_below(body: str, held: list[HeldText], subject: str, sent: str) -> set[str]:
    """The held emails whose words are in what ``body`` quotes: named by the quote's header lines, or a sentence of
    theirs (or all of a short one) below where the quote begins."""
    quote = QUOTE_START_RE.search(body)
    if not quote:
        return set()
    tail = body[quote.start():]
    said = _spaced(tail)
    found = _held_named(tail, held, subject)
    for text in held:
        if not text.before(sent):
            continue
        whole = f" {' '.join(text.words)} "
        if any(sentence.said in said for sentence in text.sentences) or (len(text.words) >= 6 and whole in said):
            found.add(text.id)
    return found


def _held_in(store: "Store", email: "EmailRecord", near: HeldNear | None = None) -> Carried:
    """What an email has of the mail held as possible payment fraud (``_carried``); a held one isn't asked."""
    return Carried() if attachments_locked(email) else _carried(store, email, near)


def _carried(store: "Store", email: "EmailRecord", near: HeldNear | None = None) -> Carried:
    """What the email has of mail held as possible payment fraud (``_carried_as_read``), as it is shown and as it came."""
    carries = _carried_as_read(store, email, near)
    others = near.others if near is not None and near.others is not None else store.other_readings([email.id])
    if (other := others.get(email.id)) is None:
        return carries
    came = other.of(email)
    return carries.with_other(_carried_as_read(store, came, near), email, came)


def _carried_as_read(store: "Store", email: "EmailRecord", near: HeldNear | None = None) -> Carried:
    """What an email has of held mail in one way of reading it: whether it quotes some and from where on, and those
    of its files that are a held email's.

    Outlook quotes the earlier emails under a reply or forward, the held one's text included: known by the held
    email's own sentences, whatever the line above them looks like (``held_text``), by the conversation, or by the
    quote's own header lines when nothing else ties the two together. A forward brings the held email's files too, and
    an email attached to another is one of its files. A colleague may also send on the file alone."""
    from controller_inbox.links import number_key
    from controller_inbox.models import DocumentType

    out = Carried()
    held = [text for text in (near.heads if near is not None else held_texts(store)) if text.id != email.id]
    if "fraud_cleared" in email.flags:
        # A held email that is gone can't be marked Not fraud any more: the user says it on the one that passes it on.
        held = [text for text in held if not text.gone]
    if not held:
        return out
    body = (email.body_text or "").replace("\r\n", "\n")
    quote = QUOTE_START_RE.search(body)
    sent = email.received_at or ""
    # A vendor who copies their boss counts as one here too: a held email's file found once too often is only asked about.
    colleague = company.may_be_colleague(email)
    # One from outside that you said is not fraud, with nothing quoted in it, says its own words: another vendor's mail
    # that is still held may well say the same ("our bank details have changed").
    its_own = "fraud_cleared" in email.flags and not colleague and not quote
    passed = set() if its_own else {text.id for text in carried(body, held, sender_email=email.sender_email, received_at=sent, colleague=colleague)}
    starts = [at for text in held if text.id in passed and (at := begins(body, text)) is not None]
    quoted = set(passed)
    if quote:
        if near is None or email.id in near.ids:
            quoted |= _in_conversation(store, email, held)
        named = _held_named(body[quote.start():], held, email.subject)
        quoted |= named
        # One with no sentence to know it by ("See attached.") is known by its header lines alone.
        passed |= {text.id for text in held if text.id in named and not text.sentences and text.before(sent)}
    below = _held_below(body, held, email.subject, sent)
    out.quoted_words = bool(below)
    out.under = _written_under(body, held) if below else ""
    quoted |= below
    if quote and quoted:
        starts.append(quote.start())
    out.quotes, out.cut = bool(quoted), min(starts, default=None)

    gone = store.held_gone([text.id for text in held if text.gone])
    theirs = {digest for held_id in quoted & gone.keys() for digest in gone[held_id]["files"]}
    said = {key for held_id in quoted & gone.keys() for key in gone[held_id]["texts"]}
    for att in _files_of(store, quoted - gone.keys()):
        theirs |= {att.sha256} - {""}
        said |= {text_key(att.extracted_text)} - {""}
    out.files |= {att.id for att in email.attachments if att.sha256 in theirs or (said and text_key(att.extracted_text) in said)}
    if colleague:
        for held_id, digest in _held_files_alone(store, email, held):
            passed.add(held_id)
            quoted.add(held_id)
            out.files |= {att.id for att in email.attachments if att.sha256 == digest}
    for att in email.attachments:
        inner = att.extracted_text or ""
        # One attached too deep to be read as an email is kept as the file it came in.
        if not inner.startswith(ATTACHED_MAIL) and not att.filename.lower().endswith(".eml"):
            continue
        inside = {text.id for text in carried(inner, held, sender_email=email.sender_email, received_at=sent, colleague=colleague)}
        named = _held_named(inner[:2_000], held)
        if inside or named:
            passed |= inside | {text.id for text in held if text.id in named and not text.sentences}
            quoted |= inside | named
            # The second of that name is "Payment (2).txt", and its files are still "Payment › ...".
            name = att.filename.removesuffix(".txt")
            under = (f"{name} › ", f"{_NUMBERED.sub('', name)} › ")
            out.files |= {att.id} | {other.id for other in email.attachments if other.filename.startswith(under)}
    out.passes_on = sorted((text for text in held if text.id in passed), key=lambda text: text.came, reverse=True)
    out.gone = bool(quoted) and quoted <= gone.keys()
    if theirs_too := passed | below:
        others = store.get_emails(sorted(theirs_too)).values()
        numbers = [number for other in others for number in other.extracted.invoice_numbers]
        numbers += [number for held_id in theirs_too & gone.keys() for number in gone[held_id]["invoices"]]
        out.numbers = {number_key(number) for number in numbers} - {""}
        out.same_subject = _plain_subject(email.subject) in {_plain_subject(text.subject) for text in held if text.id in theirs_too}
        for att in email.attachments:
            if att.id not in out.files and att.document_type == DocumentType.AP_INVOICE:
                numbers = {number_key(number) for number in att.extracted_fields.invoice_numbers} - {""}
                out.own_invoice |= bool(numbers) and not numbers & out.numbers
    out.names = out.same_subject or _named_as_held(store, email, held, near)
    return out


def _files_of(store: "Store", email_ids: "Iterable[str]") -> "list[AttachmentRecord]":
    """The files of these emails, also those that one has only as it came."""
    ids = list(email_ids)
    shown = [att for email in store.get_emails(ids).values() for att in email.attachments]
    return shown + [att for other in store.other_readings(ids).values() for att in other.files]


def _named_as_held(store: "Store", email: "EmailRecord", held: list[HeldText], near: HeldNear | None) -> bool:
    """Whether the email's subject is one a held email came with: a reply to it has it even with nothing quoted. A subject
    says as much as the email ("Invoice 7741, $48,613.27, due Friday"). Not one the conversation had before the held email
    did, nor another email's that only happens to be called the same."""
    if not (plain := _plain_subject(email.subject)):
        return False
    sent = email.received_at or ""
    same = [text for text in held if text.before(sent) and _plain_subject(text.subject) == plain]
    if not same or ("fraud_cleared" in email.flags and not company.may_be_colleague(email)):
        return False
    if (near is None or email.id in near.ids) and (there := _in_conversation(store, email, same)):
        from controller_inbox.links import conversation_members

        first = min(text.came for text in same if text.id in there)
        members = conversation_members(store, email.id, email.threading, email.internet_message_id, email.conversation_id)
        return not any((other.received_at or "") < first and not attachments_locked(other) and _plain_subject(other.subject) == plain
                       for other in store.get_emails(sorted(members - {email.id})).values())
    # A reply with nothing to link it by, to a subject with a number in it: no two emails are called that by chance.
    return bool(re.search(r"\d", plain)) and plain != " ".join((email.subject or "").split()).lower()


# A signature's logo is on everyone's mail.
_LOGO_BYTES = 60_000


def _held_files_alone(store: "Store", email: "EmailRecord", held: list[HeldText]) -> list[tuple[str, str]]:
    """The held emails, and which file of theirs, that a colleague sends on without a word of the email itself. Not a
    file that also came with mail that isn't held: a lookalike copies the vendor's own invoice."""
    hashes = [att.sha256 for att in email.attachments
              if att.sha256 and not ((att.content_type or "").startswith("image/") and att.size_bytes < _LOGO_BYTES)]
    if not hashes:
        return []
    came = {text.id: text for text in held}
    ours = domain_of(email.sender_email)
    rows = [row for row in store.mail_with_files(hashes) if row["id"] != email.id and domain_of(row["sender_email"]) != ours]
    clean = {row["sha256"] for row in rows if not row["held"]}
    return [(row["id"], row["sha256"]) for row in rows
            if row["held"] and row["sha256"] not in clean and row["id"] in came and came[row["id"]].before(email.received_at or "")]


# The mail filed without what it quotes: checked again whenever a hold changes, so it gets its figures back.
QUOTE_CUT = "quote_cut_mail"


def quote_cut(store: "Store") -> set[str]:
    return set(json.loads(store.get_state(QUOTE_CUT) or "[]"))


def note_quote_cut(store: "Store", email_id: str, cut: bool = True, conn=None) -> None:
    ids = json.loads(store.get_state(QUOTE_CUT, conn=conn) or "[]")
    if (email_id in ids) != cut:
        ids = [*ids, email_id] if cut else [one for one in ids if one != email_id]
        store.set_state(QUOTE_CUT, json.dumps(ids), conn=conn)


# Kept per email: the model's reading of it was made with the quoted thread left out (``as_model_reads``).
READ_CUT = "read_cut:"


def recheck_passed_on(store: "Store", settings: "Settings", email_ids: "Iterable[str]", *, ctx: TrustContext | None = None,
                      now: datetime | None = None) -> None:
    """The mail that passes these emails on, checked and filed again now that they are held or no longer held: its
    tasks to enter or pay wait for the check, and come back with it."""
    from controller_inbox import calendar_events
    from controller_inbox.agent import is_invitation
    from controller_inbox.links import conversation_members

    changed = set(email_ids)
    if not changed:
        return
    others = store.other_readings()  # what the mail that was divided anew says as it came: searched as the rest is
    targets = set(store.passing_on_held()) | quote_cut(store)
    # One of these that only passes another on is checked again too: it may have been read while that was still held.
    again = targets & changed
    # A copy of one of their files is cautioned while they are held, and no longer once they aren't (_file_of_held).
    theirs = [att.sha256 for att in _files_of(store, changed)]
    targets |= {row["id"] for row in store.mail_with_files(theirs) if not row["held"]}
    held = [text for text in held_texts(store) if text.id in changed]
    if held:
        # A word of each sentence that others are unlikely to use finds the few emails worth comparing.
        words = {max(sentence.said.split(), key=len) for text in held for sentence in text.sentences}
        accounts = {last4 for row in store.held_mail() if row["id"] in changed for last4 in pay_accounts.named(pay_accounts.held_says(store, row))}
        first = min(text.came for text in held)
        came = [{"id": email.id, "sender_email": email.sender_email, "received_at": email.received_at, "text": text}
                for email in store.get_emails(list(others), brief=True).values() if (email.received_at or "") >= first
                for text in (others[email.id].text, *(att.extracted_text for att in others[email.id].files if (att.extracted_text or "").startswith(ATTACHED_MAIL)))]
        for row in chain(store.mail_since(first), came):
            text = row["text"] or ""
            low = text.lower()
            if accounts and accounts & pay_accounts.named(text).keys():
                targets.add(row["id"])
            if row["id"] not in targets and any(word in low for word in words):
                said = text.replace("\r\n", "\n")
                if (carried(said, held, sender_email=row["sender_email"], received_at=row["received_at"], colleague=True)
                        or _held_below(said, held, "", row["received_at"])):
                    targets.add(row["id"])
        for text in held:
            email = store.get_email(text.id)
            if email is not None:
                targets |= conversation_members(store, email.id, email.threading, email.internet_message_id, email.conversation_id)
    ctx = ctx or trust_context(store, settings)
    for email_id in sorted(targets - changed | again):
        email = store.get_email(email_id)
        if email is None or attachments_locked(email):
            continue
        try:
            email, _check = reassess_email(store, settings, email, ctx=ctx, now=now)
            earlier = [text for text in held if text.before(email.received_at or "")]  # no later one can be quoted
            if earlier and not store.get_state(READ_CUT + email.id) and _carried(store, email, HeldNear({email.id}, earlier)).quotes:
                # What a model said of it before may be the held email's words: it is read again without them.
                store.forget_ai_links(email.id)
                if email.model_status == "bionic":
                    email = refile_checked(store, settings, email, ctx=ctx, now=now)
            if any(is_invitation(att) for att in email.attachments):
                calendar_events.follow_hold(store, settings, email, now=now, again=True)
        except Exception as exc:
            trouble.in_one_email(email_id, exc)
            if held:
                _may_pass_on(store, email_id)


MAY_PASS_ON = "CloseDesk couldn't tell whether this passes on an email held as possible payment fraud: verify by phone before paying anything it asks for"


def _may_pass_on(store: "Store", email_id: str) -> None:
    """An email that couldn't be checked again after another was held, which it may pass on: what was read of it before, its
    sum and its task to enter it, may be the held one's and goes. It is checked again with the next verdict on either."""
    from controller_inbox.models import ExtractedFields

    def cautioned(email: "EmailRecord") -> bool | None:
        if attachments_locked(email):
            return False  # reported itself meanwhile: it is held, and says so
        email.flags = list(dict.fromkeys([*email.flags, "payment_caution", "carries_held_mail"]))
        email.extracted, email.summary, email.importance_reasons = ExtractedFields(), MAY_PASS_ON, [MAY_PASS_ON]
        email.actions = [task for task in email.actions if task.source != "invoice" or task.status != "open"]

    store.drop_open_tasks(email_id, source="invoice")
    store.change_email(email_id, cautioned)
    store.forget_ai_links(email_id)


def held_email_gone(store: "Store", settings: "Settings", email_id: str, *, now: datetime | None = None) -> None:
    """A held email was deleted in Outlook. Its copies stay locked (``Store.held_gone``), and can be let go only one by
    one from now on. So a copy marked Not fraud while the held email was still here waits again: that said the
    colleague's email is genuine, not the one it passes on."""
    from controller_inbox.links import conversation_of_keys

    if email_id not in store.held_gone([email_id]):
        return
    held = [text for text in held_texts(store) if text.id == email_id]
    near = HeldNear(conversation_of_keys(store, held[0].keys), held)
    for other_id in store.cleared_ids():
        waits = False

        def take_back(email: "EmailRecord") -> bool:
            nonlocal waits
            cleared, email.flags = "fraud_cleared" in email.flags, [flag for flag in email.flags if flag != "fraud_cleared"]
            carries = _carried(store, email, near)
            waits = cleared and bool(carries.passes_on or carries.files)
            return waits

        email = store.change_email(other_id, take_back)
        if email is not None and waits:
            reassess_email(store, settings, email, now=now)


def held_files(store: "Store", email: "EmailRecord", *, near: HeldNear | None = None) -> set[str]:
    """The ids of the email's files that are those of an email held as possible payment fraud (``_held_in``)."""
    return _held_in(store, email, near).files


def files_kept_back(store: "Store", email: "EmailRecord", *, near: HeldNear | None = None) -> set[str]:
    """``held_files``, and every file of an email that can't be gone through again: any of them may be the held one's."""
    try:
        return held_files(store, email, near=near)
    except Exception as exc:
        trouble.in_one_email(email.id, exc)
        return {att.id for att in email.attachments}


def hide_held_copies(store: "Store", rows: list[dict]) -> None:
    """Take the excerpt off the rows of the Attachments page (``Store.attachment_previews``) whose file is a held
    email's that another email passes on, as on the held email itself. Only an email with a file that may be one is
    read whole: the same file as a held email's, or a file of an email attached to it. So goes the excerpt of mail
    whose checks aren't finished (``unchecked``)."""
    if model_waits(store):
        waiting = {email.id for email in store.get_emails(list({row["email_id"] for row in rows})).values() if not_checked_yet(store, email)}
        for row in rows:
            if row["email_id"] in waiting and not row["held"]:
                row.update(unchecked=True, extracted_text=None)
    if not store.held_ids():
        return
    hashes = store.held_file_hashes()
    others = store.other_readings()
    locked: dict[str, set[str]] = {}
    for row in rows:
        inside = " › " in row["filename"] or (row["extracted_text"] or "").startswith(ATTACHED_MAIL)
        if row["held"] or row.get("unchecked") or not (inside or row["sha256"] in hashes or row["email_id"] in others):
            continue
        if row["email_id"] not in locked:
            email = store.get_email(row["email_id"])
            locked[row["email_id"]] = files_kept_back(store, email) if email is not None else set()
        if row["id"] in locked[row["email_id"]]:
            row.update(held=True, extracted_text=None)


def _marked(email: "EmailRecord") -> bool:
    from controller_inbox.actions import marked_fraud

    return marked_fraud(email.flags)


def all_marked(store: "Store", emails: "Iterable | None" = None) -> bool:
    """Whether you have said of every one of these held emails (all held mail, with none given) that it is fraud: then
    no phone call is left to ask for."""
    found = list(store.list_emails(held=True, limit=-1, brief=True) if emails is None else emails)
    return bool(found) and all(_marked(email) for email in found)


def left_out_advice(marked: bool) -> str:
    """What is said after "N emails held as possible payment fraud are left out:"."""
    return "you marked that mail as fraud, so don't pay anything because of it" if marked else "verify by phone before paying anything"


# For one that couldn't be gone through: what it has of a held email isn't known, so nothing of it opens.
LOCKED_NOT_KNOWN = (
    "CloseDesk couldn't tell whether this is from an email held as possible payment fraud, so it doesn't open here. "
    "Verify it by phone, then open it from Outlook."
)


def why_file_locked(store: "Store", email: "EmailRecord", att) -> str:
    """Why this file of the email isn't shown or downloaded, or "" when it is."""
    if attachments_locked(email):
        return LOCKED_FILES_MARKED if _marked(email) else LOCKED_FILES
    if not_checked_yet(store, email):
        return LOCKED_FILES_UNCHECKED
    try:
        held = _held_in(store, email)
    except Exception as exc:
        trouble.in_one_email(email.id, exc)
        return LOCKED_NOT_KNOWN
    return (LOCKED_COPY_GONE if held.gone else LOCKED_COPY) if att.id in held.files else ""


def why_original_locked(store: "Store", email: "EmailRecord") -> str:
    """Why the email itself doesn't open in a mail app or download, or "" when it does: held, or with a held email's
    files in it, which would open from there."""
    if attachments_locked(email):
        return LOCKED_ORIGINAL_MARKED if _marked(email) else LOCKED_ORIGINAL
    if not_checked_yet(store, email):
        return LOCKED_ORIGINAL_UNCHECKED
    try:
        held = _held_in(store, email)
    except Exception as exc:
        trouble.in_one_email(email.id, exc)
        return LOCKED_NOT_KNOWN
    return (LOCKED_COPY_ORIGINAL_GONE if held.gone else LOCKED_COPY_ORIGINAL) if held.files else ""


def carries_held_mail(store: "Store", email: "EmailRecord") -> bool:
    """Whether the email quotes mail held as possible payment fraud, or has it or its files attached: what a model
    said of the whole of it may be the held email's words."""
    held = _held_in(store, email)
    return held.quotes or bool(held.files)


def says_held_words(store: "Store", email: "EmailRecord") -> bool:
    """Whether the email is held as possible payment fraud or passes one on that is: a note made from reading it may
    say what the held one says."""
    return attachments_locked(email) or carries_held_mail(store, email)


def drew_on_held(store: "Store", email_ids: "Iterable[str]", *, subjects: bool = False) -> bool:
    """Whether any of the emails something was written from (an earlier answer, a note) is ``held_among`` them: what was
    written may say what it says."""
    return bool(held_among(store, email_ids, subjects=subjects))


def held_among(store: "Store", email_ids: "Iterable[str]", *, subjects: bool = False) -> set[str]:
    """Of these emails, those held as possible payment fraud now, those that were when they were deleted in Outlook, and
    those that pass such an email on. ``subjects``: also those with the subject it came with (``Carried.names``), for
    what a model is given again."""
    ids = list(dict.fromkeys(email_ids))
    if not ids or not store.held_ids():
        return set()
    near = held_neighbours(store) if len(ids) > 8 else None
    found = set(store.held_gone(ids))
    for email in store.get_emails(ids).values():
        carries = Carried() if attachments_locked(email) else _carried(store, email, near)
        if attachments_locked(email) or carries.quotes or carries.files or (subjects and carries.names):
            found.add(email.id)
    return found


def held_file_marks(store: "Store") -> tuple[set[str], set[str]]:
    """What the files of held mail are known by (the SHA-256 of each, and of its text), so that a copy of one is known
    wherever it turns up."""
    ids = store.held_ids()
    gone = store.held_gone(ids)
    digests = {digest for held in gone.values() for digest in held["files"]}
    said = {key for held in gone.values() for key in held["texts"]}
    for att in _files_of(store, [one for one in ids if one not in gone]):
        digests |= {att.sha256} - {""}
        said |= {text_key(att.extracted_text)} - {""}
    return digests, said


def _held_file_name(filename: str, number: int) -> str:
    """What a held email's file is called to the model: its own name can give an amount, a supplier or a bank."""
    suffix = re.search(r"\.[A-Za-z0-9]{1,5}$", filename or "")
    return f"held file {number}{suffix.group(0).lower() if suffix else ''}"


HELD_SUBJECT = "Held as possible payment fraud"


def held_subject(subject: str) -> str:
    """A held email's subject as the chat and a model may have it: one with a figure in it (a sum, an account, an
    invoice number) is its sender's words to act on, so it isn't said. "Updated bank details" stays, to know it by."""
    return HELD_SUBJECT if re.search(r"[\d$€£]", subject or "") else subject


def subject_for_model(email: "EmailRecord") -> str:
    """The subject as a model may have it. A reply to a held email, or a forward of it, repeats the held one's, so it is
    left out of the copy ``as_model_reads`` makes."""
    from controller_inbox.mail_words import without_lead

    if attachments_locked(email):
        return HELD_SUBJECT
    if email.subject_held or (left_out_held(email) and without_lead(email.subject or "") != (email.subject or "")):
        return "A reply or forward of an email held as possible payment fraud"
    return email.subject


def named_for_model(email: "EmailRecord", *, address: bool = False, marks: str = "“”") -> str:
    """Who sent an email and its subject, as a line of a model's prompt says them. Of a held one it says only that it is
    held: a scammer picks the name and the subject too. The page beside the answer shows you which email it is."""
    if attachments_locked(email):
        return "an email held as possible payment fraud"
    who = email.sender_name or email.sender_email
    return f"from {who}{f' <{email.sender_email}>' if address else ''} · {marks[0]}{subject_for_model(email)}{marks[1]}"


def as_model_reads(store: "Store", email: "EmailRecord", *, near: HeldNear | None = None) -> "EmailRecord":
    """The email as a model may be given it. A reply quoting held mail keeps only what its sender wrote above the
    quote, and an email with held mail or its files attached goes without those, so a colleague's ordinary reply
    doesn't hand the model the held email's text, nor what the scripts read in it: its amounts and numbers, summary
    and tasks are those of what is kept (``_without_held``). A reply whose subject is the held email's goes without what
    that says too, and is marked (``subject_held``), for ``subject_for_model``. A held email itself is never read to it; its files, and
    those passed on, go by their number, not their names."""
    from dataclasses import replace

    if attachments_locked(email):
        named = [replace(att, filename=_held_file_name(att.filename, number)) for number, att in enumerate(email.attachments, start=1)]
        subject = held_subject(email.subject)
        return replace(email, subject=subject, attachments=named) if named or subject != email.subject else email
    held = _held_in(store, email, near)
    quotes, files = held.quotes, held.files
    if not quotes and not files and not held.names:
        return email
    from controller_inbox.models import ExtractedFields

    mine = held.own(email.body_text) if quotes else email.body_text or ""
    text = f"{mine}\n\n{QUOTED_HELD}".strip() if quotes else mine
    # Left in its place, so the files keep their numbers, with nothing in it to read.
    files_kept = [
        replace(att, filename=_held_file_name(att.filename, number), extracted_text=HELD_FILE, extracted_fields=ExtractedFields(), sha256="", classification_reasons=[])
        if att.id in files else att
        for number, att in enumerate(email.attachments, start=1)
    ]
    # Why it is important was worked out from the whole of it ("Amount $73,415.22 is above the review threshold").
    email = replace(email, body_text=text, body_preview=text[:240], attachments=files_kept, importance_reasons=[], subject_held=held.names)
    return _without_held(email, mine)


def for_an_answer(store: "Store", email: "EmailRecord", *, near: HeldNear | None = None) -> "EmailRecord":
    """``as_model_reads`` for one of several emails an answer is about: when it can't be told whether one passes on held
    mail, the others are still answered from, and of that one only who sent it and when is given."""
    from dataclasses import replace

    from controller_inbox.models import ExtractedFields

    try:
        return as_model_reads(store, email, near=near)
    except Exception as exc:
        trouble.in_one_email(email.id, exc)
        return replace(email, subject="(no subject)", body_text=QUOTED_HELD, body_preview="", attachments=[], extracted=ExtractedFields(), summary="", actions=[], importance_reasons=[])


def for_the_model(store: "Store", email: "EmailRecord", *, near: HeldNear | None = None) -> "EmailRecord | None":
    """``as_model_reads`` where many emails are gone through one after the other; None for one of which it can't be told
    whether it passes on held mail: the model isn't given it, and the others go on."""
    try:
        return as_model_reads(store, email, near=near)
    except Exception as exc:
        trouble.in_one_email(email.id, exc)
        return None


def as_chat_reads(store: "Store", emails: "Iterable[EmailRecord]") -> "list[EmailRecord]":
    """The emails an answer of the chat is written from, with a model or without one: each with nothing of held mail in
    it (``for_an_answer``), and with none of its files' text while it isn't checked for payment fraud yet, as those
    don't open anywhere else either (``why_file_locked``). A held email stays as it is, for the page to name it."""
    from dataclasses import replace

    from controller_inbox.models import ExtractedFields

    emails, out = list(emails), []
    near = held_neighbours(store) if len(emails) > 8 else None
    for email in emails:
        if attachments_locked(email):
            out.append(email)
            continue
        waits = bool(email.attachments) and not_checked_yet(store, email)
        email = for_an_answer(store, email, near=near)
        if waits:
            shut = [att if att.extracted_text == HELD_FILE else replace(att, extracted_text=UNCHECKED_FILE, extracted_fields=ExtractedFields())
                    for att in email.attachments]
            email = replace(email, attachments=shut)
        out.append(email)
    return out


def as_model_is_told(email: "EmailRecord") -> "EmailRecord":
    """One of ``as_chat_reads``'s emails as a list written for the model names it: without a held subject, which a reply
    or a forward repeats, and without who sent a held one (``named_for_model``)."""
    from dataclasses import replace

    if attachments_locked(email):
        return replace(email, subject=HELD_SUBJECT, sender_name="sender not said here", sender_email="")
    return replace(email, subject=subject) if (subject := subject_for_model(email)) != email.subject else email


def left_out_held(email: "EmailRecord") -> bool:
    """Whether this is the copy ``as_model_reads`` gives of an email that carries held mail."""
    return (email.body_text or "").endswith(QUOTED_HELD) or any(att.extracted_text == HELD_FILE for att in email.attachments)


def rows_as_model_reads(store: "Store", rows: list[dict], *, near: HeldNear | None = None) -> list[dict]:
    """Rows of the digest (the focus list, its email and task cards) as a model may be given them: one about an email
    that carries held mail says what ``as_model_reads`` keeps of it, and one about the held email that it is held. A
    task that came only from the held email's words is left out."""
    from controller_inbox.reading import script_summary

    near = near or (held_neighbours(store) if rows else None)
    out = []
    for row in rows:
        task_id = row.get("action_id") or (row.get("id") if row.get("email_id") else "")
        email = store.get_email(str(row.get("email_id") or row.get("id") or ""))
        if email is not None and attachments_locked(email):
            new = {"summary": script_summary(email), "amount": None, "amount_label": "", "invoice": "", "why": "", "reasons": []}
            # Nor its subject or who sent it: the row says that one is held, and what to do.
            new |= dict.fromkeys(("title", "subject"), HELD_SUBJECT) | dict.fromkeys(("sender", "sender_name", "sender_email", "who", "from"), "")
            out.append(row | {key: value for key, value in new.items() if key in row})
            continue
        read = for_an_answer(store, email, near=near) if email is not None else None
        if read is None or read is email:
            out.append(row)
            continue
        task = next((item for item in read.actions if item.id == task_id), None)
        if "due_date" in row:  # a task's card, listed by its day
            if task is not None and row["due_date"] in (task.due_date, task.own_day or task.due_date):
                out.append(row | {"title": task.title, "detail": task.detail})
            continue
        fields = read.extracted
        due = task.due_date if task is not None else fields.primary_due
        new = {
            "title": task.title if task is not None else subject_for_model(read),
            "subject": subject_for_model(read),
            "summary": read.summary,
            "due": due,
            "amount": fields.primary_amount,
            "amount_label": fields.primary_amount_text,
            "invoice": fields.invoice_label,
            "why": "",
            "reasons": [],
        }
        if row.get("due") and not due and str(row.get("kind") or "").startswith(("due", "overdue")):
            new["label"] = "Needs a look"  # not "Due Friday": only the held email said so
        out.append(row | {key: value for key, value in new.items() if key in row or key == "label"})
    return out


def _without_held(email: "EmailRecord", mine: str) -> "EmailRecord":
    """An email whose quote or files were left out, with the facts, summary and tasks worked out from the whole of it
    cut down to what its own words (``mine``), its subject unless that is the held email's, and the files kept give."""
    from dataclasses import replace

    from controller_inbox import invoices
    from controller_inbox.actions import extract_actions
    from controller_inbox.classify import normalize_text as plain
    from controller_inbox.extract import extract_fields
    from controller_inbox.models import TAUGHT_LISTS
    from controller_inbox.pipeline import _email_fields
    from controller_inbox.reading import script_summary

    subject = "" if email.subject_held else email.subject
    own = f"{subject}\n{mine}"
    try:
        sent = datetime.fromisoformat(email.received_at).date()
    except (TypeError, ValueError):
        sent = datetime.now(timezone.utc).date()
    # "By Friday" was read from the day it was sent where the user is, which may be the day before or after.
    reads = [extract_fields(own, as_of=sent + timedelta(days=days)) for days in (0, -1, 1)]
    for att in email.attachments:
        reads.append(_email_fields(att, att.document_type))

    def kept(name: str, items: list) -> list:
        given = {str(item) for fields in reads for item in getattr(fields, name)}
        return [item for item in items if str(item) in given]

    stored = email.extracted
    fields = replace(
        stored,
        # A vendor's name is the sender's own, or one it wrote.
        vendor_candidates=[name for name in stored.vendor_candidates if name == email.sender_name or plain(name).lower() in plain(own).lower()
                           or name in kept("vendor_candidates", [name])],
        # An account number is stored masked ("****3322"), so its last digits are looked for as they are written.
        account_last4=[last4 for last4 in stored.account_last4 if re.search(rf"{re.escape(last4)}(?!\d)", own) or kept("account_last4", [last4])],
        mentions_routing_or_account=any(item.mentions_routing_or_account for item in reads),
        **{name: kept(name, getattr(stored, name)) for name in ("invoice_numbers", "po_numbers", "amounts", "not_owed", "due_dates")},
        # What it asks to be paid may be the held invoice's figure, and the credit memo's number a held one's.
        payable=stored.payable if stored.payable in {item.payable for item in reads} else None,
        payable_in_file=stored.payable_in_file and stored.payable in {item.payable for item in reads if item.payable_in_file},
        credit_number=stored.credit_number if stored.credit_number in {item.credit_number for item in reads} else "",
        as_read={key: kept(TAUGHT_LISTS[key], items) for key, items in stored.as_read.items() if key in TAUGHT_LISTS},
    )
    fields = replace(fields, currencies={amount: code for amount, code in stored.currencies.items()
                                         if amount in {f"{value:.2f}" for value in [*fields.amounts, *fields.as_read.get("total", [])]}})
    # What its own invoice files come to, without the held ones.
    fields = invoices.sum_up(fields, [(att, att.document_type) for att in email.attachments], sent)
    email = replace(email, extracted=fields)
    # A task is kept when these words give it too; one that named the quote's figures is said without them.
    given = extract_actions(
        email_id=email.id, subject=subject, body=mine, category=email.category, importance=email.importance,
        fields=fields, flags=email.flags, as_of=sent, received_on=sent, sender=email.sender_name or email.sender_email,
        bills=invoices.of([(att, att.document_type) for att in email.attachments], fields, mine, sent),
    )
    by_title = {task.title.strip().lower(): task for task in given}
    dropped_days = set(stored.due_dates) - set(fields.due_dates)
    tasks = []
    for task in email.actions:
        same = by_title.pop(task.title.strip().lower(), None)
        if same is None:
            title = next((key for key, item in by_title.items() if item.source == task.source), None)
            same = by_title.pop(title) if title else None
        if same is not None:
            due = None if task.due_date in dropped_days else task.due_date
            tasks.append(replace(task, title=same.title, detail=same.detail, due_date=due))
    email = replace(email, actions=tasks)
    return replace(email, summary=script_summary(replace(email, subject=subject))) if email.summary else email


TAUGHT_HOLD = "You taught this sender's mail as a payment-instruction change"


def taught_hold(email: "EmailRecord") -> bool:
    """Held because of a correction you saved for its sender (``learn.apply_learned``), whatever the check found."""
    from controller_inbox.models import DocumentType

    return (
        attachments_locked(email)
        and "user_trained" in email.flags
        and "fraud_confirmed" not in email.flags
        and email.category == DocumentType.PAYMENT_INSTRUCTION_CHANGE
    )


def hold_reasons(email: "EmailRecord", check: dict | None, *, limit: int = 5) -> list[str]:
    """Why an email is held, strongest first: your own word on it, then the check's signals that count against it.
    Signals that count for it ("Trusted domain") are no reason to hold it."""
    own = ["You marked it as fraud"] if "fraud_confirmed" in email.flags else [TAUGHT_HOLD] if taught_hold(email) else []
    if own and (check or {}).get("level") != "high":
        return own  # the check didn't hold it: its weaker signals are no reason it is held
    signals = [signal for signal in (check or {}).get("signals") or [] if isinstance(signal, dict) and signal.get("label")]
    against = sorted((signal for signal in signals if int(signal.get("points") or 0) > 0), key=lambda signal: -int(signal["points"]))
    return list(dict.fromkeys([*own, *(signal["label"] for signal in against)]))[:limit]


def flagged(store: "Store", *, limit: int = 100, offset: int = 0) -> list[dict]:
    """The Fraud check page's list (``Store.flagged``), each with ``why`` it is there: your own teaching when that is
    what holds it, and the signals that count against it."""
    from controller_inbox.actions import held_words

    rows = store.flagged(limit=limit, offset=offset)
    for row in rows:
        filed = SimpleNamespace(flags=row["flags"], category=row["category"])
        against = [signal.get("label", "") for signal in row["signals"] if (signal.get("points") or 0) > 0]
        if taught_hold(filed):
            against = [TAUGHT_HOLD, *(against if row["checked"] == "high" else [])]
        row["why"] = against or ([held_words(row["flags"]).reason] if attachments_locked(filed) else [])
    return rows


def save_check(store: "Store", email: "EmailRecord", check: FraudCheck, *, conn: "sqlite3.Connection", now: datetime | None = None,
               event: str = "") -> None:
    """Remember the check; log it when it flags something new or changes level. In the same transaction (``conn``) as the
    email it was made on is saved, so an older check never takes the place of a newer one."""
    at = _stamp(now)
    previous = store.fraud_check(email.id, conn=conn)
    store.save_fraud_check(email.id, check.score, check.level, check.signal_dicts(), at, conn=conn)
    changed = (previous is None and check.level != "none") or (previous is not None and previous["level"] != check.level)
    if event or changed:
        store.log_fraud(
            {
                "at": at,
                "email_id": email.id,
                "event": event or ("flagged" if previous is None else "level_changed"),
                "level": check.level,
                "score": check.score,
                "sender_email": email.sender_email,
                "subject": email.subject,
                "signals": check.signal_dicts(),
                "note": f"was {previous['level']}" if previous and previous["level"] != check.level else "",
            },
            conn=conn,
        )


def reassess_email(store: "Store", settings: "Settings", email: "EmailRecord", *, ctx: TrustContext | None = None,
                   now: datetime | None = None, event: str = "", at_once: bool = False) -> tuple["EmailRecord", FraudCheck]:
    """Run the check again on a stored email and refile it when it is held now or no longer, or when what the check
    says about it changed: its summary and tasks say why it is held, or what to call about. ``at_once``: it was held
    before it was checked (``Store.hold_at_once``), and is let go again when the check doesn't hold it."""
    from controller_inbox.actions import held_words

    def said_otherwise(email: "EmailRecord", check: FraudCheck) -> bool:
        said = CAUTION_FLAGS - {"payment_caution"}
        held = check.level == "high"
        kept = [flag for flag in email.flags if flag not in CAUTION_FLAGS]
        return bool(
            check.quote_only_cut != (email.id in quote_cut(store))
            or held != ("fraud_risk" in email.flags)
            or said & set(email.flags) != said & set(check.flags)
            # Marked as fraud when it was held already: it says so now.
            or (held and email.model_status == "script_draft" and email.summary != held_words([*kept, *check.flags]).summary)
        )

    def not_held_yet(email: "EmailRecord") -> None:
        email.flags = [flag for flag in email.flags if flag != "fraud_risk"]

    return _check_and_file(store, settings, email, ctx=ctx, now=now, event=event, when=said_otherwise, change=not_held_yet if at_once else None)


def refile_checked(store: "Store", settings: "Settings", email: "EmailRecord", *, ctx: TrustContext | None = None,
                   now: datetime | None = None, settle: bool = True, change: "Callable[[EmailRecord], object] | None" = None,
                   keep: "Callable[[EmailRecord], None] | None" = None) -> "EmailRecord":
    """File a stored email again under a fresh fraud check, and keep that check: saved (logged when its level
    changed) and its meetings following a hold, as ``reassess_email`` does. An email held by a refile then says
    why it is held: the panel, the log and Ask CloseDesk give the signals that hold it. ``change`` and ``keep``: see
    ``_check_and_file``."""
    return _check_and_file(store, settings, email, ctx=ctx, now=now, settle=settle, change=change, keep=keep)[0]


def _check_and_file(
    store: "Store", settings: "Settings", email: "EmailRecord", *, ctx: TrustContext | None, now: datetime | None, event: str = "",
    settle: bool = True, when: "Callable[[EmailRecord, FraudCheck], bool] | None" = None,
    change: "Callable[[EmailRecord], object] | None" = None, keep: "Callable[[EmailRecord], None] | None" = None,
    also: "Iterable[tuple[str, str]]" = (),
) -> tuple["EmailRecord", FraudCheck | None]:
    """The one way a stored email is checked and filed again. It and its check are saved together, and only on what they
    were worked out from: when the user gave a verdict on it, corrected it, showed a value on it, or trusted or reported
    someone meanwhile, it is all done again from what is so now. A hold is never let go by work that began before it.

    ``when``: whether it needs filing again under this check; otherwise only its caution follows. ``change``: something
    to change on it first, given the email as it is now each time; nothing is done when it returns False. ``keep``: what
    is put back on it once it is filed, before it is saved. ``also``: see ``assess_email``."""
    from controller_inbox import calendar_events
    from controller_inbox.pipeline import kept_in_part, rescore_stored

    ctx = ctx or trust_context(store, settings)
    while True:
        ctx.renew(store, settings)
        if change is not None and change(email) is False:
            return email, None
        check = assess_email(store, ctx, email, also=also)
        # Of a very long email only the start is kept, so this check can't see what may hold it further down. It was
        # held on all of it: only your Not fraud on it lets it go.
        if check.level != "high" and attachments_locked(email) and (kept_in_part(email.body_text) or (other := store.other_reading(email.id)) and kept_in_part(other.text)):
            return email, check

        def save(filed: "EmailRecord", changed: bool = True, check: FraudCheck = check) -> None:
            if keep is not None and changed:
                keep(filed)
            with store.transaction() as conn:
                if store.said_by_user(conn=conn) != ctx.mark:
                    raise Changed(filed.id)
                if changed:
                    store.upsert_email(filed, conn=conn)
                else:
                    store.still_as_read(filed, conn)
                if changed and not check.quote_only_cut:
                    note_quote_cut(store, filed.id, False, conn=conn)
                save_check(store, filed, check, conn=conn, now=now, event=event)

        try:
            if when is None or when(email, check):
                email = rescore_stored(store, settings, email, check, now=now, settle=settle, save=save)
            else:
                caution = (check.level == "caution") != ("payment_caution" in email.flags)
                if caution:
                    email.flags = [flag for flag in email.flags if flag not in CAUTION_FLAGS] + check.flags
                save(email, caution or change is not None)
        except Changed:
            if (latest := store.get_email(email.id)) is None:
                return email, check  # deleted in Outlook meanwhile
            email = latest
            continue
        break
    # Held now, its invitation's meetings go (only which it named stays); cleared, they are read again.
    calendar_events.follow_hold(store, settings, store.get_email(email.id) or email, now=now)
    return email, check


# What a verdict leaves to do: the email, or each email of the sender or domain, checked and filed again. Kept in the
# database, written with the verdict itself, so CloseDesk closed halfway through finishes it at its next run.
_RECHECKS_KEY = "fraud_rechecks"  # [{"id", "kind": "email", "sender" or "domain", "value", "held": [ids], "also": [ids]}]
_RECHECKED_KEY = "fraud_rechecked_to"  # {"id": the one being done, "after": the last email of it that is done}
RECHECK_NOW = 50  # with no more emails than this to check again, the click does it before it answers
_KEEP_EVERY = 25  # emails between two notes of how far it got
_finishing = threading.Lock()


def _to_recheck(store: "Store", conn=None) -> list[dict]:
    return json.loads(store.get_state(_RECHECKS_KEY, conn=conn) or "[]")


def _note_recheck(store: "Store", conn, kind: str, value: str, *, hold: bool, also: "Iterable[str]" = ()) -> str:
    """Keep that this sender's or domain's mail is to be checked again, in the transaction (``conn``) that saves the
    verdict. ``hold``: they were reported, so their mail is held at once, before it is checked. ``also``: other emails to
    check with it. Its id."""
    notes, held = [], set()
    for note in _to_recheck(store, conn):
        if (note["kind"], note["value"]) == (kind, value):  # this takes the place of one not finished yet
            held |= set(note["held"])
            also = [*also, *note["also"]]
        else:
            notes.append(note)
    if hold:
        ids = [value] if kind == "email" else store.email_ids_from(**{kind: value}, conn=conn)
        held |= set(store.hold_at_once(ids, conn=conn))
    note = {"id": uuid.uuid4().hex, "kind": kind, "value": value, "held": sorted(held), "also": sorted(set(also))}
    store.set_state(_RECHECKS_KEY, json.dumps([*notes, note]), conn=conn)
    return note["id"]


def rechecks_waiting(store: "Store") -> bool:
    """Whether mail of a sender or domain the user gave a verdict on is still to be checked again."""
    return bool(_to_recheck(store))


def finish_rechecks(store: "Store", settings: "Settings", *, now: datetime | None = None, on_progress=None) -> None:
    """Check the mail again that verdicts on its sender or domain left to do. One that is at it already goes on alone.
    ``on_progress(done, total, sender or domain)``."""
    while rechecks_waiting(store):
        if not _finishing.acquire(blocking=False):
            return  # it looks again for more once it is done
        try:
            while notes := _to_recheck(store):
                _recheck(store, settings, notes[0], now=now, on_progress=on_progress)
        finally:
            _finishing.release()


def _recheck_or_leave(store: "Store", settings: "Settings", note_id: str, *, wait: bool, now: datetime | None) -> int:
    """Check again what a verdict just left to do when it isn't much, or when asked to ``wait`` for it; else it is left
    for ``finish_rechecks``. How many emails are held, cautioned or cleared by it."""
    note = next((note for note in _to_recheck(store) if note["id"] == note_id), None)
    if note is None or not (wait or len(_emails_of(store, note)) <= RECHECK_NOW):
        return 0
    return _recheck(store, settings, note, now=now)


def _emails_of(store: "Store", note: dict) -> list[str]:
    if note["kind"] == "email":
        return [note["value"]]
    return sorted({*store.email_ids_from(**{note["kind"]: note["value"]}), *note["also"]})


def _recheck(store: "Store", settings: "Settings", note: dict, *, now: datetime | None = None, on_progress=None) -> int:
    from controller_inbox import trouble

    ctx = trust_context(store, settings)
    ids = _emails_of(store, note)
    held = set(note["held"])
    got = json.loads(store.get_state(_RECHECKED_KEY) or "{}")
    after = got.get("after", "") if got.get("id") == note["id"] else ""
    changed = 0
    for index, email_id in enumerate(ids, start=1):
        if email_id <= after:
            continue  # done before CloseDesk was closed
        if on_progress:
            on_progress(index, len(ids), note["value"])
        try:
            changed += _recheck_one(store, settings, email_id, ctx=ctx, at_once=email_id in held, now=now)
        except Exception as exc:
            if trouble.said(exc):
                raise  # a full disk, a busy database: it goes on at the next run
            log.warning("Couldn't check %s again", email_id, exc_info=True)
            _held_all_the_same(store, email_id)
        if index % _KEEP_EVERY == 0:
            with store.transaction() as conn:
                if all(other["id"] != note["id"] for other in _to_recheck(store, conn)):
                    return changed  # another verdict on them took its place, or the mail was cleared
                store.set_state(_RECHECKED_KEY, json.dumps({"id": note["id"], "after": email_id}), conn=conn)
    recheck_passed_on(store, settings, ids, ctx=ctx, now=now)
    with store.transaction() as conn:
        left = [other for other in _to_recheck(store, conn) if other["id"] != note["id"]]
        store.set_state(_RECHECKS_KEY, json.dumps(left), conn=conn)
    return changed


def _held_all_the_same(store: "Store", email_id: str) -> None:
    """An email you reported that couldn't be filed again: it is held, so nothing of it is to be entered, and it says why."""
    from controller_inbox.actions import held_words

    def said(email: "EmailRecord") -> bool | None:
        if not attachments_locked(email):
            return False
        email.summary = held_words(email.flags).summary
        email.actions = [task for task in email.actions if task.source != "invoice" or task.status != "open"]

    email = store.change_email(email_id, said)
    if email is not None and attachments_locked(email):
        store.drop_open_tasks(email_id, source="invoice")


def _recheck_one(store: "Store", settings: "Settings", email_id: str, *, ctx: TrustContext, at_once: bool, now: datetime | None) -> int:
    """Check one email again; 1 when it is held, cautioned or cleared by it. ``at_once``: it was held before it was
    checked (``Store.hold_at_once``), so it is filed from what it was, and what follows a hold is done."""
    record = store.get_email(email_id)
    if record is None:
        return 0
    at_once = at_once and "fraud_risk" in record.flags
    before = "high" if "fraud_risk" in record.flags and not at_once else "caution" if "payment_caution" in record.flags else "none"
    _, check = reassess_email(store, settings, record, ctx=ctx, now=now, at_once=at_once)
    return check.level != before


def record_fraud_verdict(
    store: "Store",
    settings: "Settings",
    email_id: str,
    *,
    verdict: str,
    scope: str = "email",
    note: str = "",
    now: datetime | None = None,
    wait: bool = True,
) -> dict:
    """The user says an email is (or is not) fraud, for this email, its sender, or the sender's domain. Their other
    mail is held at once when it is fraud, then checked and filed again: before this returns, or with ``wait`` False
    and much of it, by ``finish_rechecks``."""
    if verdict not in {"safe", "fraud"}:
        raise ValueError("Verdict must be 'safe' or 'fraud'.")
    if scope not in {"email", "sender", "domain"}:
        raise ValueError("Scope must be 'email', 'sender', or 'domain'.")
    email = store.get_email(email_id)
    if email is None:
        raise KeyError(email_id)
    sender = (email.sender_email or "").lower()
    domain = domain_of(sender)
    if scope == "sender" and not sender:
        raise ValueError("This email has no sender address to remember.")
    if scope == "domain":
        if not domain:
            raise ValueError("This email has no sender domain to remember.")
        if domain in FREEMAIL:
            raise ValueError(f"{domain} is a free email service anyone can use. Trust the sender's address instead.")
    at = _stamp(now)
    # Not fraud on an email you taught as a payment-instruction change takes that lesson back.
    taught_held = verdict == "safe" and (store.email_correction(email.id) or {}).get("corrected_category") == "payment_instruction_change"
    before = store.fraud_check(email.id)
    ctx = trust_context(store, settings)
    try:
        signals = before["signals"] if before else assess_email(store, ctx, email).signal_dicts()
    except Exception as exc:  # noqa: BLE001 - what you say of it counts, though its words can't be gone through
        trouble.in_one_email(email.id, exc)
        signals = []

    keep, drop = ("fraud_cleared", "fraud_confirmed") if verdict == "safe" else ("fraud_confirmed", "fraud_cleared")
    also = []
    if verdict == "safe" and domain:
        # An account the user says is right is known from now on: later mail cautioned for giving it is checked again.
        also = [row["email_id"] for row in store.flagged(limit=-1)
                if domain_of(row["sender_email"]) == domain and any(item.get("key") == "account_changed" for item in row["signals"] or [])]
    # On the email as it is this moment: a run may have read or filed it again while the check above was made.
    with store.transaction() as conn:
        email = store.get_email(email_id, conn=conn)
        if email is None:
            raise KeyError(email_id)
        level_before = "high" if "fraud_risk" in email.flags else "caution" if "payment_caution" in email.flags else "none"
        email.flags = [flag for flag in email.flags if flag != drop]
        if keep not in email.flags:
            email.flags.append(keep)
        store.upsert_email(email, conn=conn)
        value = {"email": email.id, "sender": sender, "domain": domain}[scope]
        if scope != "email":
            store.set_trust(scope, value, verdict, source="you", note=note[:300], at=at, conn=conn)
        # Written with the verdict, and reported mail held at once: CloseDesk closed before the check below is done
        # leaves nothing to pay, and checks it at its next start.
        left = _note_recheck(store, conn, scope, value, hold=verdict == "fraud", also=also)
    store.log_fraud(
        {
            "at": at,
            "email_id": email.id,
            "event": "marked_safe" if verdict == "safe" else "marked_fraud",
            "level": before["level"] if before else "",
            "score": before["score"] if before else 0,
            "sender_email": sender,
            "subject": email.subject,
            "signals": signals,
            "note": f"scope: {scope}" + (f" — {note.strip()[:300]}" if note.strip() else ""),
        }
    )

    ctx = trust_context(store, settings)
    targets = [email.id, *(also if scope == "email" else [])]
    at_once = next((email.id in other["held"] for other in _to_recheck(store) if other["id"] == left), False)
    changed = 0
    for target in dict.fromkeys(targets):
        record = store.get_email(target)
        if record is None:
            continue
        if target != email.id:
            level_before = "high" if "fraud_risk" in record.flags else "caution" if "payment_caution" in record.flags else "none"
        try:
            _, check = reassess_email(store, settings, record, ctx=ctx, now=now, at_once=at_once and target == email.id)
        except Exception as exc:
            trouble.in_one_email(target, exc)  # what you said of it is saved, and it is held or let go by that alone
            _held_all_the_same(store, target)
            continue
        changed += check.level != level_before
    recheck_passed_on(store, settings, targets, ctx=ctx, now=now)
    with store.transaction() as conn:  # the one clicked is done; a verdict on it alone leaves nothing more
        notes = _to_recheck(store, conn)
        for other in notes:
            if other["id"] == left:
                other["held"] = [one for one in other["held"] if one != email.id]
        store.set_state(_RECHECKS_KEY, json.dumps([one for one in notes if not (one["id"] == left and scope == "email")]), conn=conn)
    if scope != "email":
        changed += _recheck_or_leave(store, settings, left, wait=wait, now=now)
    if taught_held:
        from controller_inbox.learn import _drop_held_before

        _drop_held_before(store, domain)
    email = store.get_email(email.id) or email
    return {"email": email, "check": store.fraud_check(email.id), "changed": changed, "scope": scope, "verdict": verdict}


def set_domain_trust(store: "Store", settings: "Settings", domain: str, *, verdict: str = "safe", note: str = "",
                     remove: bool = False, now: datetime | None = None, wait: bool = True) -> int:
    """Add or remove a trusted (or reported) domain from the fraud page, then recheck its mail (``wait`` as in
    ``record_fraud_verdict``). How many emails it has."""
    domain = domain.strip().lower().lstrip("@").strip(".")
    # What is on the list can always be taken off it: "Trust everyone at" keeps a domain as the email spells it, also
    # one with an accented letter or an underscore, which can't be typed in here.
    if not remove and ("." not in domain or not re.fullmatch(r"[a-z0-9.-]+", domain)):
        raise ValueError("Enter a domain such as taz.com.")
    if not remove and verdict == "safe" and domain in FREEMAIL:
        raise ValueError(f"{domain} is a free email service anyone can use. Trust individual senders instead.")
    at = _stamp(now)
    with store.transaction() as conn:
        if remove:
            store.remove_trust("domain", domain, conn=conn)
        else:
            store.set_trust("domain", domain, verdict, source="you", note=note[:300], at=at, conn=conn)
        left = _note_recheck(store, conn, "domain", domain, hold=verdict == "fraud" and not remove)
    store.log_fraud(
        {
            "at": at,
            "event": "untrusted" if remove else ("trusted" if verdict == "safe" else "reported"),
            "sender_email": "@" + domain,
            "note": note.strip()[:300],
        }
    )
    _recheck_or_leave(store, settings, left, wait=wait, now=now)
    return len(store.email_ids_from(domain=domain))


def remove_sender_trust(store: "Store", settings: "Settings", sender: str, *, now: datetime | None = None, wait: bool = True) -> None:
    sender = sender.strip().lower()
    with store.transaction() as conn:
        store.remove_trust("sender", sender, conn=conn)
        left = _note_recheck(store, conn, "sender", sender, hold=False)
    store.log_fraud({"at": _stamp(now), "event": "untrusted", "sender_email": sender})
    _recheck_or_leave(store, settings, left, wait=wait, now=now)


def restore_trust(store: "Store", settings: "Settings", row: dict, *, now: datetime | None = None, wait: bool = True) -> None:
    """Put a name taken off the lists back as it was (its note and the day it was added), and check its mail again.
    Not held to what can be typed in: whatever was on the list can go back on it."""
    kind, value, verdict = row["kind"], row["value"], row["verdict"]
    with store.transaction() as conn:
        store.set_trust(kind, value, verdict, source=row["source"], note=row["note"] or "", at=row["created_at"] or "", conn=conn)
        left = _note_recheck(store, conn, kind, value, hold=verdict == "fraud")
    store.log_fraud(
        {
            "at": _stamp(now),
            "event": "trusted" if verdict == "safe" else "reported",
            "sender_email": "@" + value if kind == "domain" else value,
            "note": "Removed, then put back",
        }
    )
    _recheck_or_leave(store, settings, left, wait=wait, now=now)


def suggested_domains(store: "Store", settings: "Settings", *, limit: int = 8) -> list[tuple[str, int]]:
    """Frequent sender domains nobody has trusted or reported yet (free-mail and flagged senders left out)."""
    ctx = trust_context(store, settings)
    flagged = {domain_of(row["sender_email"]) for row in store.flagged(limit=-1)}
    out = []
    for domain, count in store.sender_domains(limit=-1):
        if domain in FREEMAIL or domain in flagged or domain_matches(domain, ctx.domains) or domain_matches(domain, ctx.fraud_domains):
            continue
        out.append((domain, count))
    return out[:limit]


def log_csv(store: "Store") -> str:
    """The whole fraud log as a file: every check that warned and every verdict, the newest first."""
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["at", "event", "level", "score", "sender", "subject", "signals", "note", "email_id"])
    for row in store.fraud_log(limit=-1):
        signals = "; ".join(
            f"{item['key']} {int(item.get('points') or 0):+}" for item in row["signals"] if isinstance(item, dict) and item.get("key")
        )
        writer.writerow(
            [_cell(row.get(name)) for name in ("at", "event", "level")]
            + [row.get("score") if row.get("level") else ""]
            + [_cell(row.get(name)) for name in ("sender_email", "subject")]
            + [signals, _cell(row.get("note")), row.get("email_id") or ""]
        )
    return buf.getvalue()


def _cell(value) -> str:
    """Senders write the subject; keep a spreadsheet from running it as a formula."""
    text = "" if value is None else str(value)
    return "'" + text if text[:1] in {"=", "+", "-", "@", "\t", "\r"} else text


# The ending of a domain: "com", or two parts such as "co.uk" and "com.co".
_ENDING_RE = when_used(r"\.(?:(?:com|co|net|org|gov|gob|ac|edu|ltd|plc|or|ne)\.[a-z]{2}|[^.]+)$")


def _name_and_ending(domain: str) -> tuple[str, str]:
    """A domain's own name, as it reads on screen, and its ending: ("harborpointgroup", ".com.co") for
    "mail.harborpointgroup.com.co"."""
    domain = canonical_domain(domain)
    ending = _ENDING_RE.search(domain)
    name = domain[: ending.start()].rsplit(".", 1)[-1] if ending else domain
    return _skeleton(name), ending.group(0) if ending else ""


def _lookalike(domain: str, ctx: TrustContext, *, established: bool = False, money: bool = False) -> str:
    """The trusted or frequent domain this one passes for, or "".

    ``established``: you already have mail from this domain. Then being one letter off another name is not
    a sign by itself: with "pnc.com" trusted, your auditor at "pwc.com", or "usps.com" next to "ups.com", is
    a real company of its own. Domains that read the same ("tаz.com" with a Cyrillic "а") still count.

    ``money``: the email asks for a payment or gives bank details. Then a name you hear from under another ending
    ("harborpointgroup.net" for "harborpointgroup.com") is a lookalike too, unless you already have mail from it.
    """
    mine = max(ctx.known.get(domain, 0), 1)
    shown = _skeleton(domain)
    letters = _letters(shown)
    name, ending = _name_and_ending(domain)
    tokens = re.split(r"[.-]", shown.rsplit(".", 1)[0])
    for other in ctx.domains:
        if same_or_under(domain, other) or same_or_under(other, domain):
            continue
        if _stands_before(domain, other):
            return other
        theirs = _skeleton(other)
        if shown == theirs:
            return other
        # One letter off a name you trust ("tax.com", "tazz.com", "t4z.com" for "taz.com").
        limit = 2 if len(other) >= 10 else 1
        if not established and len(other.split(".")[0]) >= 3 and _distance(shown, theirs, limit) <= limit:
            return other
        # A trusted name inside another domain ("taz-payments.net"), both read the same way.
        if len(other.split(".")[0]) >= 3 and theirs.split(".")[0] in tokens:
            return other
        if money and not established and _other_ending(name, ending, *_name_and_ending(other), other):
            return other
        if not established and _plural(name, _name_and_ending(other)[0]):
            return other
    for place, (other, count, theirs, their_letters, label, their_name, their_ending) in enumerate(ctx.known_read()):
        if count <= mine:
            break  # the most frequent come first
        # A domain you merely hear from needs a longer name, so "pwc.com" is not taken for "pnc.com", and among the
        # many that write now and then only one letter off counts: two real companies are easily two apart.
        limit = 2 if len(other) >= 10 and place < OFTEN else 1
        close = not established and label >= (4 if place < OFTEN else 6) and (letters ^ their_letters).bit_count() <= 2 * limit
        close = close and _distance(shown, theirs, limit) <= limit
        same_name = money and not established and _other_ending(name, ending, their_name, their_ending, other)
        same_name = same_name or not established and _plural(name, their_name)
        if (shown == theirs or close or same_name or _stands_before(domain, other)) and not same_or_under(domain, other) and not same_or_under(other, domain):
            return other
    return ""


def _with_a_word(domain: str, ctx: TrustContext) -> str:
    """A domain you hear from often, whose whole name has a word put to it: "harborsteel-billing.com"."""
    words = re.split(r"[.-]", canonical_domain(domain).rsplit(".", 1)[0])
    return next((other for other, count in ctx.known.items() if count > 1 and other not in FREEMAIL and len(name := _name_and_ending(other)[0]) >= 8 and name in map(_skeleton, words)
                 and not same_or_under(domain, other) and not same_or_under(other, domain)), "") if len(words) > 1 else ""


def _stands_before(domain: str, other: str) -> bool:
    """A name you know, with somebody else's after it: "harborsteel.com.pay-portal.net". Not "amazon.com.au"."""
    return domain.startswith(other + ".") and "." in domain[len(other) + 1 :]


def passes_for(domain: str, other: str) -> bool:
    """Whether two domains could be taken for one another: one under the other, one name with another ending or inside
    the other, or a letter or two apart. Two free mail addresses are told apart by the address, not here."""
    if not domain or not other or (domain == other and domain in FREEMAIL):
        return False
    if same_or_under(domain, other) or same_or_under(other, domain):
        return True
    (mine, _), (theirs, _) = _name_and_ending(domain), _name_and_ending(other)
    short, long = sorted((mine, theirs), key=len)
    return short == long or (len(short) >= 4 and short in long) or _distance(mine, theirs, 2 if len(long) >= 7 else 1) <= (2 if len(long) >= 7 else 1)


# How many of the domains that write most are compared as closely as the ones you trust.
OFTEN = 200


@lru_cache(maxsize=32768)
def _as_compared(domain: str) -> tuple:
    """A known domain as ``_lookalike`` compares it: kept, as every email read is compared with all of them."""
    shown = _skeleton(domain)
    return shown, _letters(shown), len(domain.split(".")[0]), *_name_and_ending(domain)


def _letters(text: str) -> int:
    """Which characters are in it, as bits: two texts a letter apart differ in two at most, which rules most out at once."""
    bits = 0
    for char in text:
        bits |= 1 << (ord(char) & 127)
    return bits


def _other_ending(name: str, ending: str, their_name: str, their_ending: str, other: str) -> bool:
    """The same name with another ending. A short one ("ups.net") is often another company's own."""
    return len(name) >= 6 and name == their_name and ending != their_ending and other not in FREEMAIL


def _plural(name: str, their_name: str) -> bool:
    """A long name in the plural, or out of it: "northwind-supplies" for "northwind-supply"."""
    one, other = sorted((name, their_name), key=len)
    return len(one) >= 8 and one.endswith("y") and other == f"{one[:-1]}ies"


def _display_name_spoof(name: str, sender: str, domain: str, trusted_domain: str, ctx: TrustContext, *,
                        shown: str = "", money: bool = False) -> str:
    """``name`` is the display name as the rules read it, ``shown`` as written (for the message). ``money``: it is a
    new address, and writes of a bill or a payment."""
    name = (name or "").strip()
    shown = (shown or name).strip()
    embedded = EMBEDDED_ADDRESS_RE.search(name)
    if embedded and embedded.group(0).lower() != sender:
        written = EMBEDDED_ADDRESS_RE.search(shown)
        return f"name shows {(written or embedded).group(0).lower()}"
    if trusted_domain or not domain:
        return ""
    if domain in FREEMAIL and money and (theirs := _company_in(sender, ctx)):
        return f"{sender} has the name of {theirs}, which writes from its own address"
    seen = ctx.names.get(name_key(name))
    if seen and not same_or_under(domain_of(seen), domain) and len(name) >= 5:
        return f"“{shown}” usually writes from {seen}"
    return ""


def _company_in(sender: str, ctx: TrustContext) -> str:
    """The domain you hear from whose name a free-mail address has in it: "harborsteel.billing@gmail.com"."""
    mailbox = re.sub(r"[^a-z0-9]", "", sender.rsplit("@", 1)[0])
    names = ((other, re.sub(r"[^a-z0-9]", "", canonical_domain(other).split(".")[0])) for other in [*ctx.domains, *ctx.known] if other not in FREEMAIL)
    return next((other for other, name in names if len(name) >= 8 and name in mailbox), "")


def _skeleton(domain: str) -> str:
    """How a domain reads on screen: punycode labels ("xn--tz-7kc") decoded, Cyrillic, Greek and full-width
    look-alike letters read as Latin, and pairs that pass for one another ("rn" and "m", "0" and "o") made the same."""
    text = normalize_text(canonical_domain(domain)).lower()
    for old, new in _HOMOGLYPHS:
        text = text.replace(old, new)
    return text


def _distance(a: str, b: str, limit: int) -> int:
    if abs(len(a) - len(b)) > limit:
        return limit + 1
    previous = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        current = [i]
        for j, cb in enumerate(b, 1):
            current.append(min(previous[j] + 1, current[j - 1] + 1, previous[j - 1] + (ca != cb)))
        if min(current) > limit:
            return limit + 1
        previous = current
    return previous[-1]


def _without_letters(quote: str) -> str:
    """A quote from an email as it came, without the encoded letters around the words, and the lines about its parts."""
    return " ".join(_CODED.sub(" ", _LETTERS.sub(r" \1 ", quote)).split())


def _quote(text: str, match: re.Match[str]) -> str:
    return _snippet(text, match.start(), match.end())


def _snippet(text: str, start: int, end: int) -> str:
    """The words found with some of what is around them: whole words, and "…" where more was left out."""
    begin, stop = max(0, start - 40), min(len(text), end + 40)
    if begin and not text[begin - 1].isspace():
        begin = next((i for i in range(begin, start) if text[i - 1].isspace()), begin)
    if stop < len(text) and not text[stop].isspace():
        stop = next((i for i in range(stop, end, -1) if text[i].isspace()), stop)
    before, rest = "…" if begin else "", bool(text[stop:].strip())
    snippet = " ".join(text[begin:stop].split())
    if len(snippet) > 160:
        snippet, rest = snippet[:160].rsplit(" ", 1)[0], True
    return f"{before}{snippet}{'…' if rest else ''}"


class _Evidence:
    """Quotes for the fraud panel, taken from the subject and body as written.

    The rules read a normalized copy (accents dropped, look-alike letters read as Latin, "¹" as "1"), which
    must not change the figures, names or disguised letters the user is shown. A phrase found in that copy
    is looked up again in the normalized whole and mapped back to the characters it came from.
    """

    def __init__(self, subject: str, body: str):
        # Subject and body read as one text, joined the way the rules join them ("Subject. Body").
        self.text = f"{subject}. {body or ''}" if subject else body or ""
        self._read: tuple[str, list[int], list[int]] | None = None

    def _span(self, found: str) -> tuple[int, int] | None:
        # The quote shows at most 160 characters, so the start of a long match is enough to place it.
        words = found[:200].split()
        if len(found) > 200 and len(words) > 1:
            words.pop()
        if not words:
            return None
        if self._read is None:
            self._read = normalize_with_spans(self.text)
        normalized, starts, ends = self._read
        hit = re.search(r"\s+".join(map(re.escape, words)), normalized, re.IGNORECASE)
        if hit is None:
            return None
        return starts[hit.start()], ends[hit.end() - 1]

    def quote(self, text: str, match: re.Match[str]) -> str:
        span = self._span(match.group(0))
        return _snippet(self.text, *span) if span else _quote(text, match)

    def words(self, found: str) -> str:
        span = self._span(found)
        return self.text[span[0] : span[1]] if span else found


def _stamp(now: datetime | None) -> str:
    return (now or datetime.now(timezone.utc)).astimezone(timezone.utc).replace(microsecond=0).isoformat()
