"""Payment runs: bills chosen on Bills to pay to be paid together, on one page for whoever approves, and marked done
together once they are paid (/app/pay-run, static/ui/pay_run.js; to print: templates/pay_run.html).

CloseDesk pays nothing and sends nothing: a run is a list on this computer. A bill has one state, the one Bills to pay
gives it. A run only keeps which bills were chosen and what they said then, and is held against Bills to pay each time it
is shown: a bill that was paid elsewhere, put on hold, cancelled, corrected or held as possible payment fraud since, or
that gives another amount now, is said to be so, isn't in the sum and isn't marked paid with the rest.

What can be chosen is what Bills to pay adds up, and what is long past due, which says so. Held mail is never offered, nor
an email that passes some on, and it is refused when it is asked for. A bill whose mail isn't checked for payment fraud
yet (a first reading of Outlook under way) can't be chosen, isn't in a sum and isn't marked paid until it is. A bill is in one open run at most, or it could be
paid twice; the same invoice in two of them (a corrected one, another copy) says so in both. A bill with no amount can be
in a run, is in no sum, and says so.

The page is taken to a bank: no account number, payment link or pay-app address is on it, whatever the mail says
(``no_bank``, which rather leaves out too much).
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import re
from collections.abc import Collection, Iterable
from datetime import date
from functools import lru_cache
from itertools import permutations
from typing import Any

from controller_inbox import bills, fraud, usual
from controller_inbox.clock import day_words
from controller_inbox.config import Settings
from controller_inbox.extract import redact_financial_secrets
from controller_inbox.money import IN_THOUSANDTHS, NO_CENTS, THREE_DECIMALS, in_figures, symbol_for
from controller_inbox.patterns import when_used
from controller_inbox.services import BILLS_LOCK, Invalid, Missing, mark_bill, one_at_a_time
from controller_inbox.store import Store, invoice_key

ABOUT = "It is a list on your computer: CloseDesk pays nothing and sends nothing."
USE_FILE = "Pay to the bank details you already have on file for each vendor, never to details in an email."
HELD = "Now held as possible payment fraud: don't pay it. Check it by phone first"
UNCHECKED = bills.UNCHECKED
NO_AMOUNT = "No amount was read: write it in from the bill. It isn't in the total"
LONG_AGO = f"Due more than {bills.OLD_DAYS} days ago: {bills.CHECK_PAID}"
LONG_HERE = f"It came long ago and has no due day: {bills.CHECK_PAID}"
NOT_FROM_HERE = "Set aside: do not pay from this list"
NO_OK = "No one at your company has written an OK for it"
GONE = "Its email isn't here any more"
READ_AGAIN = "Its email was read again: choose the bill again"
HELD_SINCE = "Its email is held as possible payment fraud since: check this payment by phone"
SAID_IN_HELD = "What was written about it is in an email held as possible payment fraud since: check this payment by phone"
NOT_USUAL = "Not what they usually charge"
NOT_MARKED = "Not marked: CloseDesk was closed before it was done"
LEFT_OUT = "bank details left out"
NUMBER_OUT = "number left out"  # nothing beside it says that it is an account's
LINK_OUT = "link left out"
ADDRESS_OUT = "address left out"
STATES = {"open": "Not paid yet", "paid": "Paid", "aside": "Set aside"}
# What stays with a bill in a run, as it was when it was chosen or marked paid.
_KEPT = (
    "vendor", "who", "address", "invoice", "what", "billed_to", "due", "due_label", "due_note", "amount", "currency", "amount_label", "saving", "saving_by", "subject", "received",
    "ok", "no_ok", "checks", "quoted",
)
# What may not read otherwise since a bill was chosen without its being chosen again.
_SAME = ("amount", "currency", "invoice", "vendor")


# --- Words from the mail, with no bank details -------------------------------------------------------------------

# Characters nobody sees, which can stand inside a number or a link, and those a bill's own number is put away as below.
_UNSEEN = when_used(r"[\u00ad\u180e\u200b-\u200f\u202a-\u202e\u2060-\u2064\ufeff\ue000-\uf8ff]")
# What may stand between the digits of one number.
_GAP = r"(?: ?[-.,:;/_|~+*'()=\\\u2010-\u2015\u00b7\u2022\u2219\u22c5\u203a\u30fb] ?|[#&]|[ \u00a0\u202f]{1,2})"
# "ap(at)harbor [dot] example", "paypal[.]me", "ap @ harbor.example": written so that no program sees an address.
_DOT_IN_WORDS = when_used(r"(?i)(?<=[A-Z0-9])\s?[\[({]\s?(?:\.|dot)\s?[\])}]\s?(?=[A-Z0-9])")
_AT_IN_WORDS = when_used(
    r"(?i)(?<=[A-Z0-9])(?:\s?[\[({]\s?(?:@|at)\s?[\])}]\s?|\s?@\s?|\sat\s(?=[A-Z0-9-]{1,63}\sdot\s))(?=[0-9-]{0,20}[A-Z][A-Z0-9-]{0,62}(?:\.|\s\.\s|\sdot\s)[A-Z])"
)
_SPACED_DOT = when_used(r"(?i)(@[A-Z0-9-]{1,63}|(?<![A-Z])pay\s?pal)\s(?:\.|dot)\s(?=[A-Z])")
# How long an IBAN is, by its country.
_IBAN_LONG = {
    "AD": 24, "AE": 23, "AL": 28, "AT": 20, "AZ": 28, "BA": 20, "BE": 16, "BG": 22, "BH": 22, "BR": 29, "BY": 28, "CH": 21, "CR": 22, "CY": 28, "CZ": 24, "DE": 22,
    "DK": 18, "DO": 28, "EE": 20, "EG": 29, "ES": 24, "FI": 18, "FO": 18, "FR": 27, "GB": 22, "GE": 22, "GI": 23, "GL": 18, "GR": 27, "GT": 28, "HR": 21, "HU": 28,
    "IE": 22, "IL": 23, "IQ": 23, "IS": 26, "IT": 27, "JO": 30, "KW": 30, "KZ": 20, "LB": 28, "LC": 32, "LI": 21, "LT": 20, "LU": 20, "LV": 21, "LY": 25, "MC": 27,
    "MD": 24, "ME": 22, "MK": 19, "MR": 27, "MT": 31, "MU": 30, "NL": 18, "NO": 15, "PK": 24, "PL": 28, "PS": 29, "PT": 25, "QA": 29, "RO": 24, "RS": 22, "SA": 24,
    "SC": 31, "SE": 24, "SI": 19, "SK": 24, "SM": 27, "ST": 25, "SV": 28, "TL": 23, "TN": 24, "TR": 26, "UA": 29, "VA": 22, "VG": 24, "XK": 20,
}
# Where else a SWIFT code's bank may be.
_OTHER_BANKS = dict.fromkeys(("US", "CA", "AU", "NZ", "JP", "CN", "HK", "SG", "IN", "ZA", "MX", "KR", "TW", "TH", "MY", "PH", "ID", "VN", "NG", "KE", "PA", "CL", "CO", "PE", "AR"), 0)
_IBAN = when_used(rf"(?i)(?<![A-Z0-9])[A-Z]{{2}}\d{{2}}(?:{_GAP}?[A-Z0-9]){{11,30}}")
_IBAN_SAID = when_used(rf"(?i)((?<![A-Z])IBAN(?![A-Z])[^A-Z0-9\n]{{0,5}}(?:(?:is|no|number|code)\b[^A-Z0-9\n]{{0,5}}){{0,2}})[A-Z]{{2}}\d{{2}}(?:{_GAP}?(?=[A-Z]*\d)[A-Z0-9]+)*")
_BANK = when_used(
    r"(?i)(?<![A-Z])(?:routing|aba|rtn|sort|s/c|swift|bic|iban|(?:bank)?(?:accounts?|accts?|acc)(?:number|num|no|nr)?|checking|savings|dda|bacs|chaps|eft|acnt|a/c|a\.c\.|konto(?:nummer|nr)?|kto|blz|ifsc|compte|cuenta|conto|rekening|giro|bsb|clabe|card|visa|mastercard|amex|ach|beneficiary"
    r"|(?:pay|deposit|transfer|remit)(?:\s+(?:in)?to(?![A-Z])|(?=\s+\d))"
    r"|bank(?:s|ing)?(?!\s+(?:street|st|road|rd|lane|avenue|ave)\b)|wire(?=\s+(?:to|transfer|details|instructions|payment|\d)))(?![A-Z])"
)
_SWIFT = when_used(
    r"(?i)((?<![A-Z])(?:swift|bic)(?:\s*/\s*(?:swift|bic))?(?:[\s_-]?code(?![A-Z]))?(?:\s*[:#=]\s*|(?<=code)\s+|\s+(?=(?:is|no|number)\b))(?:(?:code|is|no|number)\b[^A-Z0-9\n]{0,4}){0,3})"
    r"[A-Z]{6}[A-Z0-9]{2}(?:[A-Z0-9]{3})?(?![A-Z0-9])"
)
_SWIFT_CODE = when_used(r"(?<![A-Za-z0-9])[A-Z]{4}([A-Z]{2})[A-Z0-9]{2}(?:[A-Z0-9]{3})?(?![A-Za-z0-9])")
_BANK_CODE = when_used(r"((?<![A-Za-z])(?i:swift|bic|bank)[^A-Za-z0-9\n]{1,5})([A-Z]{4}([A-Z]{2})[A-Z0-9]{2}(?:[A-Z0-9]{3})?)(?![A-Za-z0-9])")
# Words that would pass for one after "SWIFT", which is a name too.
_NO_CODE = {"HOLDINGS", "MACHINES", "COURIERS", "CARRIERS", "SUPPLIES", "ELECTRIC", "TRUCKING"}
_IFSC = when_used(r"(?<![A-Za-z0-9])[A-Z]{4}0[A-Z0-9]{6}(?![A-Za-z0-9])")
_LAST_FOUR = r"(?<![A-Z])last\s+(?:four|4)(?:\s+digits)?(?:\s+(?:is|are|of))?"
_MASKED = when_used(rf"(?i)(?:(?<![*\u2022])[*\u2022]+|(?<![A-Z0-9])x+|(?<!\.)\.{{2,}}|\u2026|(?<![A-Z])end(?:ing|s)(?:\s+(?:in|with))?|{_LAST_FOUR})[\s:-]{{0,3}}\d{{2,6}}(?!\d)")
_MASKED_BY_ITSELF = when_used(rf"(?i)(?:(?<![*\u2022])[*\u2022]{{2,}}|(?<![A-Z0-9])x{{2,}}|(?<![A-Z])end(?:ing|s)(?:\s+(?:in|with))?\s+(?!(?:19|20)\d\d)|{_LAST_FOUR})[\s:-]{{0,3}}\d{{4}}(?!\d)")
_SORT = when_used(rf"(?i)((?<![A-Z])(?:sort(?:[\s_-]*code)?|s/c)[^A-Z0-9\n]{{0,4}})\d\d{_GAP}\d\d{_GAP}\d\d(?!\d)")  # "12/10/26" too, which looks like a day
# A sort code that could be a day, with an account number after it: "12/10/26 60214433".
_SORT_AND_ACCOUNT = when_used(r"(?<!\d)\d\d([-/. ])\d\d\1\d\d[^\w\n]{0,3}(?:(?i:an|a/c|acc?t?)[^\w\n]{1,3})?\d{7,8}(?!\d)")

# A link, with its "https://" or without ("paypal.me/harbor"), and a site by its name alone where it says to pay there.
_LINK = when_used(r"(?i)(?:(?<![A-Z0-9+])[A-Z][A-Z0-9+]{1,20}://|(?<![A-Z0-9])www\.|(?<![A-Z0-9@._-])(?:(?:[A-Z0-9-]{1,63}\.){0,8}[A-Z0-9-]{3,63}\.[A-Z]{2,24}|(?:t|wa|g|fb)\.[A-Z]{2,4})/)[^\s\"<>\u201d]+")
_PAY_AT = when_used(
    r"(?i)((?<![A-Z])(?:pay|paid|payment|payable|portal|link|click|settled?|settlement|remit|remittance)(?:\s{1,3}(?:here|now|online|us|at|on|via|by|through|link|page|portal|is|it)(?![A-Z])){0,4}[\s:]{1,4})"
    r"(?<![A-Z0-9])(?:[A-Z0-9-]{1,63}\.){1,8}(?!(?:pdf|docx?|xls[xm]?|csv|txt|png|jpe?g|gif|tiff?|heic|zip|html?|eml|msg)(?![A-Z]))[A-Z]{2,24}(?![A-Z0-9@])"
)
# A site named for paying ("harbor-pay.example", "pay.harbor.example"), whatever is written beside it.
_PAY_SITE = when_used(
    r"(?i)(?<![A-Z0-9.@_-])(?:[A-Z0-9-]{1,63}\.){0,4}(?:pay(?:ments?)?\.(?:[A-Z0-9-]{1,63}\.){1,4}|(?:[A-Z0-9]{1,30}-){1,4}pay(?:ments?)?\.(?:[A-Z0-9-]{1,63}\.){0,4}|pay(?:ments?)?(?:-[A-Z0-9]{1,30}){1,4}\.(?:[A-Z0-9-]{1,63}\.){0,4})"
    r"(?!(?:pdf|docx?|xls[xm]?|csv|txt|png|jpe?g|gif|tiff?|heic|zip|html?|eml|msg)(?![A-Z]))[A-Z]{2,24}(?![A-Z0-9@-])"
)
# The ways to pay by an app, and an address after one: "Zelle ap@...", "Venmo: harbor-pack", "PayPal ID harbor".
_APPS = (
    r"(?<![A-Z])(?:zelle|venmo|cash\s?app|pay\s?pal|upi|pay\s?id|paytm|g(?:oogle)?\s?pay|apple\s?pay|revolut|interac|e-?\s?transfer|chime|alipay|wechat|bizum|swish|pix|m-?pesa"
    r"|bitcoin|btc|usdt|crypto|wallet)(?![A-Z])"
)
_APP = when_used(rf"(?i){_APPS}")
_APP_ADDRESS = when_used(
    rf"(?i)({_APPS}(?:[\s:#=(]{{1,4}}(?:to|at|id|handle|username|user|tag|address|account|via|me|us)(?![A-Z0-9@.-])){{0,4}}[\s:#=(]{{1,4}})[^\s@,;]{{0,64}}@[^\s,;)]{{1,200}}"
    rf"|({_APPS}(?:\s{{0,2}}[:#=]\s{{0,2}}|(?:[\s:#=(]{{1,4}}(?:to|at|id|is|me|us|name|handle|username|user|tag|address)(?![A-Z0-9@.-])){{1,4}}[\s:#=(]{{1,4}}|\s{{1,3}}(?=[^\s,;)]{{0,60}}[-_.\d])))[^\s,;)\[\ue000-\uf8ff][^\s,;)]{{1,200}}"
)
# A name alone after one ("Venmo harborpack", "PayPal HarborPack"): one word that isn't one people write there ("PayPal
# fees"). "Zelle Harbor Packaging" and "PayPal Canada" only say who.
_AFTER_AN_APP = (
    r"(?!(?i:fees?|invoices?|invoiced|payments?|payouts?|receipts?|refund(?:s|ed)?|transactions?|transfers?|transferred|statements?|accounts?|orders?|charge[sd]?|credits?|debits?|cards?|balances?|disputes?|checkout"
    r"|business|process(?:ing|or|ed)|subscriptions?|activity|reports?|summary|settlements?|deposits?|sales|purchases?|integration|buttons?|links?|apps?|users?|username|working|capital|holdings|costs?|bills?|billing"
    r"|request(?:s|ed)?|sent|received|accepted|approved|confirmed|confirmation|declined|available|allowed|paid|pays?|only|please|thanks|thank|okay|ok|instead|today|now|here|again|too|also|per|website|monthly|weekly|annual|yearly"
    r"|yesterday|tomorrow|last|next|first|online|terms|money|details|address|email|notices?|reminders?|support|team|services?|merchants?|sellers?|buyers?|customers?|vendors?|suppliers?|options?|methods?|total|names?|handles?|tag|id|acct|amounts?|taxes"
    r"|and|or|for|to|on|in|at|by|is|are|was|were|has|have|had|the|an|from|of|with|as|if|not|no|but|so|then|when|until|before|after|because|since|via|using|you|your|our|we|us|me|my|it|its|this|that|these|them|him|her|they"
    r"|will|would|can|could|should|may|might|does|doesn|didn|don|isn|wasn|january|february|march|april|june|july|august|september|october|november|december|jan|feb|mar|apr|jun|jul|aug|sept?|oct|nov|dec)(?![A-Za-z0-9]))"
)
# What may stand between the two: "Venmo acct harborpack", "PayPal - harborpack".
_TO_ITS_NAME = r"(?:[\s:#=(/]{1,4}|\s?[-\u2013]\s)(?:(?i:names?|handle|tag|id|user(?:name)?|acct|account|address|is|me|to|at)(?:[\s:#=(/]{1,4}|\s?[-\u2013]\s)){0,3}"
_APP_NAME = when_used(
    rf"((?<![A-Za-z])(?i:zelle|venmo|cash\s?app|pay\s?pal(?:\s?\.?\s?me)?|revolut){_TO_ITS_NAME}){_AFTER_AN_APP}"
    r"(?:[a-z][a-z0-9]{2,60}|[A-Z]{1,3}[a-z0-9]{1,40}[A-Z][A-Za-z0-9]{0,40}|[A-Z][A-Z0-9]{5,40}(?!\s[A-Z]))(?![A-Za-z0-9])"
    rf"|((?<![A-Za-z])(?i:venmo|cash\s?app){_TO_ITS_NAME}){_AFTER_AN_APP}[A-Z][a-z0-9]{{2,60}}(?![A-Za-z0-9]|\s[A-Z])"
)
_MAIL = when_used(r"(?i)(?<![A-Z0-9._%+'-])[A-Z0-9._%+'-]{1,64}@[A-Z0-9-]{1,63}(?:\.[A-Z0-9-]{1,63}){0,8}")
_HANDLE = when_used(r"(?<![A-Za-z0-9._%+'-])@(?=[\d.]{0,40}[A-Za-z])[\w.-]{2,60}|(?<![A-Za-z0-9])\$[A-Za-z][\w-]{1,60}")
_COINS = when_used(r"(?<![A-Za-z0-9])(?:(?i:bc|tb|ltc)1[A-Za-z0-9]{20,80}|(?=[A-Za-z]{0,60}\d)[1348TLMDr][1-9A-HJ-NP-Za-km-z]{25,105}|0x[0-9A-Fa-f]{40})(?![A-Za-z0-9])")

# Figures that are what they look like, money and days. Any other of five digits or more is left out.
_IN_MILS = "|".join(THREE_DECIMALS)  # counted in thousandths: "KWD 1,250.500"
_CODES = rf"(?:USD|EUR|GBP|CAD|AUD|NZD|CHF|JPY|CNY|INR|MXN|SEK|NOK|DKK|PLN|SGD|HKD|ZAR|AED|SAR|{_IN_MILS})"
# A sum with its currency after it, or with spaces in it: "12 500 EUR", "12.500 €", "12500 euros", "EUR 1 250 000,00".
_SUM = (
    rf"(?<![\d])(?<!\d[-./_:, ])(?:\d{{1,3}}(?P<apart>[., '\u2019\u00a0\u202f])\d{{3}}(?:(?P=apart)\d{{3}}){{0,2}}|\d{{1,6}})(?:[.,]\d{{1,2}})?\s?(?:{_CODES}(?![A-Za-z])|[\u20ac\u00a3](?!\s?\d)|(?i:euros?|dollars?|pounds?)(?![A-Za-z]))"
    rf"|(?<![A-Za-z]){_CODES}\s?\d{{1,3}}(?:[ '\u2019\u00a0\u202f]\d{{3}}){{1,2}}(?:[.,]\d{{1,2}})?(?![\d]|[-.,/_ ]\d)"
)
_MONEY = (
    rf"(?P<mils>(?<![A-Za-z])(?:{_IN_MILS})\s?(?:\d{{1,3}}(?:,\d{{3}}){{1,2}}\.|\d{{1,3}}(?:\.\d{{3}}){{1,2}},|\d{{4,6}}[.,])\d{{3}}(?![\d]|[-.,/_ ]\d)"
    rf"|(?<![\d])(?<!\d[-./_:, ])(?:\d{{1,3}}(?:,\d{{3}}){{0,2}}\.|\d{{1,3}}(?:\.\d{{3}}){{0,2}},|\d{{4,6}}[.,])\d{{3}}\s?(?:{_IN_MILS})(?![A-Za-z]))|"
    rf"[$\u20ac\u00a3\u00a5\u20b9]\s?(?:\d{{1,3}}(?:[.,]\d{{3}})+|\d{{1,6}}|\d+(?=\.\d\d))(?:[.,]\d{{1,2}})?(?![\d]|[-.,/_]\d)"
    rf"|(?<![A-Za-z]){_CODES}\s?(?:\d{{1,3}}(?:[.,]\d{{3}})+|\d{{1,6}})(?:[.,]\d{{1,2}})?(?![\d]|[-.,/_]\d)"
    rf"|(?<![\d])(?<!\d[-./_: ])\d{{1,6}}(?:\.\d{{1,2}})?\s?{_CODES}(?![A-Za-z])"
    r"|(?<![\d])(?<!\d[-./_])\d{1,3}(?:,\d{3})+(?:\.\d{1,2})?(?![\d]|[-./_,]\d)"
    r"|(?<![\d])(?<!\d[-./_])\d{1,3}(?:\.\d{3})+,\d{2}(?![\d]|[-./_,]\d)"
    r"|(?<![\d])(?<!\d[-./_])\d+\.\d{2}(?![\d]|[-./_]\d)"
)
_A_DAY = r"(?:0?[1-9]|1[0-2])/(?:0?[1-9]|[12]\d|3[01])(?:/(?:20)?\d{2})?"
_YEAR = r"(?:19|20)\d{2}(?![\d]|[-./_ ]\d)"
_MONTH = r"(?<![A-Za-z])(?i:jan|feb|mar|apr|may|jun|jul|aug|sept?|oct|nov|dec)[a-z]{0,6}\.?"
_PLACE = r"(?<![A-Za-z])(?i:unit|week|wk|draw|phase|building|bldg|suite|ste|floor|lot|block|tower|room|period|month|section|stage|step|milestone|part|batch|estimate|pay\sapp|application|level|area)"
_DAYS = (
    # "Q3 2026", "Week 38 2026", "Draw 4 2026", "Sep 1 - 15 2026", "Sep 21, 2026 10:30".
    rf"(?<![A-Za-z])(?i:[qh][1-4])[ -]?{_YEAR}|{_PLACE}\s#?\d{{1,3}}\s{_YEAR}"
    rf"|{_MONTH}\s\d{{1,2}}\s?[-\u2013]\s?\d{{1,2}},?\s{_YEAR}|{_MONTH}\s\d{{1,2}},?\s(?:19|20)\d{{2}},?\s(?:[01]?\d|2[0-3]):[0-5]\d(?![\d]|[-./:_ ]\d)|"
    r"(?<![A-Za-z])(?i:jan|feb|mar|apr|may|jun|jul|aug|sept?|oct|nov|dec)[a-z]{0,6}\.?\s\d{1,2},?\s(?:19|20)\d{2}(?![\d]|[-./_ ]\d)"
    rf"|(?<![\d])(?<!\d[-./_: ]){_A_DAY}\s?[-\u2013]\s?{_A_DAY}(?![\d]|[-./_ ]\d)"
    r"|(?<![\d])(?<!\d[-./_: ])20\d{2}\s?[-/\u2013]\s?20\d{2}(?![\d]|[-./_ ]\d)"
    r"|(?<![\d])(?<!\d[-./_: ])(?:0?[1-9]|1[0-2])/(?:19|20)\d{2}(?![\d]|[-./_ ]\d)"
    r"|(?<![\d])(?<!\d[-./_: ])(?:19|20)\d{2}[-/]\d{2}(?![\d]|[-./_ ]\d)"
    r"|(?<![\d])(?<!\d[-./_: ])(?:[01]?\d|2[0-3]):[0-5]\d(?![\d]|[-.:/_ ]\d)"
    r"|(?<![\d])(?<!\d[-./_])(?:19|20)\d{2}(?P<ymd>[-./])(?:0?[1-9]|1[0-2])(?P=ymd)(?:0?[1-9]|[12]\d|3[01])(?![\d]|[-./_]\d)"
    r"|(?<![\d])(?<!\d[-./_])(?:0?[1-9]|[12]\d|3[01])(?P<mdy>[-./])(?:0?[1-9]|[12]\d|3[01])(?P=mdy)(?:19|20)\d{2}(?![\d]|[-./_]\d)"
    r"|(?<![\d])(?<!\d[-./_ ])(?:0?[1-9]|1[0-2])/(?:0?[1-9]|[12]\d|3[01])/\d{2}(?![\d]|[-./_]\d)"
    r"|(?<![\d])(?<!\d[-./_ ])(?:19|20)\d{2}(?![\d]|[-./_ ]\d)"
    r"|(?P<stamp>(?<![\d])(?<!\d[-./_ ])20[0-4]\d(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])(?![\d]|[-./_ ]\d))"  # "Invoice_20260921.pdf"
)
_NUMBERS = when_used(rf"(?P<sum>{_SUM})|(?P<money>{_MONEY})|(?P<day>{_DAYS})|(?P<figure>\d(?:{_GAP}?\d)*)")
# Of six digits in twos, a day: "21/09/26", "09-21-26". A sort code can look like one, so only where nothing speaks of a bank.
_SHORT_DAY = when_used(r"(?:(?:0?[1-9]|[12]\d|3[01])([-/.])(?:0?[1-9]|1[0-2])|(?:0?[1-9]|1[0-2])([-/.])(?:0?[1-9]|[12]\d|3[01]))(?:\1|\2)[23]\d")
# And two numbers side by side, a period or a place and what comes after it: "Fiscal 09 2026", "Building 7 1200 Main St".
_NUMBER_AND_YEAR = when_used(r"\d{1,2} (?:19|20)\d{2}")
_NUMBER_AND_NUMBER = when_used(r"\d{1,3} \d{3,4}")
_IN_A_PLACE = when_used(rf"{_PLACE}\s#?$")
# What may stand between "account" and its number.
_ITS_NUMBER = when_used(r"(?i)[^A-Z0-9\n]*(?:(?:n|no|nr|number|num|is|was|be|should|must|will|code|ending|in|with|last|four|digits|the|our|new|from|to|at|for|payments?|now|has|been|changed|updated|\d{2,20})[^A-Z0-9\n]+)*$")
# "account with HSBC: 4417", "account name Harbor no 1234".
_ITS_BANK = when_used(r"(?i)\s+(?:name|with|at|in|of|for)\b(?![^\n]{0,60}\b(?:invoice|order|po|job|unit|project|suite|building)\b)[^\d\n]{1,40}(?:[:#=]|\b(?:no|nr|number)\b\.?)\s{0,3}$")
_THEN_A_DAY = when_used(r" (?:\d{1,2}/\d{1,2}/\d{2,4}|20\d\d-\d\d-\d\d|20\d\d)(?!\d|[-./ ]\d)")


def _iban(match: re.Match[str]) -> str:
    """An IBAN left out, with what follows it kept: words may be read on from its end."""
    raw = match.group()
    ends = [at + 1 for at, one in enumerate(raw) if one.isalnum()]
    known = _IBAN_LONG.get(raw[:2].upper())
    for long in (known,) if known else range(min(34, len(ends)), 14, -1):
        if len(ends) < long:
            continue
        said = "".join(one for one in raw[: ends[long - 1]] if one.isalnum()).upper()
        if said.isascii() and int("".join(str(int(one, 36)) for one in said[4:] + said[:4])) % 97 == 1:
            return f"[{LEFT_OUT}]{_IBAN.sub(_iban, raw[ends[long - 1]:])}"
    return raw


def _after_bank(before: str) -> bool:
    """Whether a number comes straight after "account", "routing" and the like."""
    last = None
    for last in _BANK.finditer(before):
        pass
    return last is not None and bool(_ITS_NUMBER.match(before, last.end()) or _ITS_BANK.match(before, last.end()))


# "INV-2026-10051", "INV/2026/10051", "Bill 2026/10051", "INV-2026-09-10051": what may stand before a number of a bill where an invoice is
# named. A year with its month, or up to four figures: more could be an account's.
_WHOLE_NUMBER = when_used(
    r"(?i)(?<![A-Z0-9])(?:invoices?|inv|bills?)(?:\s{1,2}(?:number|num|nr|no)\b\.?)?[\s:#_/.-]{0,4}(?:[A-Z]{1,6}[-_/.]?)?(?:(?:19|20)\d{2}[-/.](?:0[1-9]|1[0-2])|\d{1,4})[-/.](\d{1,12})(?![A-Z0-9]|[-/.]\d)"
)


@lru_cache(maxsize=256)
def _numbers_of(numbers: tuple[str, ...]) -> frozenset[str]:
    found = {" ".join(_UNSEEN.sub("", one).split()) for one in numbers if one and "@" not in one and re.search(r"\d", one)}
    return frozenset(found | {part for one in found for part in re.findall(r"\d{5,}", one)})  # "20431" of "INV-20431"


@lru_cache(maxsize=16)
def _by_figures(numbers: tuple[str, ...]) -> dict[str, list[tuple[str, str]]]:
    """``_numbers_of``, each with its small letters, under the longest run of figures in it ("" when it has none in 0 to
    9). A text that names a number has that run in it with no other figure beside it, so only a few need looking for."""
    found: dict[str, list[tuple[str, str]]] = {}
    for one in _numbers_of(numbers):
        found.setdefault(max(re.findall(r"[0-9]+", one), key=len, default=""), []).append((one, one.lower()))
    return found


def _put_away(text: str, keep: Collection[str], others: Collection[str] = ()) -> tuple[str, list[str]]:
    """The numbers of the bill itself, and of the ``others`` on Bills to pay, taken out of its words, so that nothing below
    reads them as a bank's: a character that no mail has here stands for each. One of digits alone isn't when it touches
    other digits, as "2144" in "60-2144-33": it is a part of another number there. Nor is another bill's after "account"."""
    low, own_ones = text.lower(), _numbers_of(tuple(keep))
    theirs = _by_figures(tuple(others))
    names = own_ones | {one for run in {"", *re.findall(r"[0-9]+", text)} for one, small in theirs.get(run, ()) if small in low}
    away: list[str] = []
    if not names:
        return text, away
    names |= {match.group() for match in _WHOLE_NUMBER.finditer(text) if match.group(1) in names}  # the number read is only its end

    def put(match: re.Match[str]) -> str:
        own, whole = match.group(), match.string
        touches = re.search(r"\d[-./ ]?$", whole[max(0, match.start() - 2) : match.start()]) or re.match(r"[-./ ]?\d", whole[match.end() :]) and not _THEN_A_DAY.match(whole, match.end())
        alone = not re.search(r"[^\W\d_]", own)  # digits and nothing else
        if touches and alone or len(away) > 6000 or alone and own not in own_ones and _after_bank(whole[max(0, match.start() - 60) : match.start()]):
            return own
        away.append(own)
        return chr(0xE000 + len(away) - 1)

    own = "|".join(rf"(?<!\d){one}" if one.isdigit() else rf"(?<![A-Za-z0-9]){re.escape(one)}" for one in sorted(names, key=len, reverse=True))
    return re.sub(rf"(?i)(?:{own})(?![A-Za-z0-9])", put, text), away


def no_bank(text: str, keep: Collection[str] = (), others: Collection[str] = ()) -> str:
    """Words from an email without any account, routing or card number in them, not even its last four digits, and
    without a link or an address to pay to. Any other number of five digits or more goes too, as one with no word beside
    it may be an account's. ``keep``: the numbers of the bill itself (its invoice and PO), which stay, also as the end of
    a longer one ("INV-2026-10051"), and its sender's address. ``others``: those of the other bills to pay. Money and days stay as they are."""
    left_out = f"[{LEFT_OUT}]"
    text = _DOT_IN_WORDS.sub(".", _UNSEEN.sub("", text or ""))
    text = _SPACED_DOT.sub(r"\1.", _AT_IN_WORDS.sub("@", text))
    text = _IBAN.sub(_iban, _IBAN_SAID.sub(rf"\1{left_out}", text))
    text, away = _put_away(text, keep, others)
    text = _PAY_AT.sub(rf"\1[{LINK_OUT}]", _PAY_SITE.sub(f"[{LINK_OUT}]", _LINK.sub(f"[{LINK_OUT}]", text)))
    for after_app in (_APP_ADDRESS, _APP_NAME):
        text = after_app.sub(lambda match: f"{match.group(1) or match.group(2)}[{ADDRESS_OUT}]", text)
    text = _COINS.sub(f"[{ADDRESS_OUT}]", text)
    text = _SORT.sub(rf"\1{left_out}", _SORT_AND_ACCOUNT.sub(left_out, text))
    text = _IFSC.sub(left_out, _SWIFT.sub(rf"\1{left_out}", redact_financial_secrets(text)))
    text = _BANK_CODE.sub(lambda match: match.group(1) + left_out if match.group(3) in _IBAN_LONG | _OTHER_BANKS and match.group(2) not in _NO_CODE else match.group(), text)
    text = _SWIFT_CODE.sub(lambda match: left_out if match.group(1) in _IBAN_LONG | _OTHER_BANKS and re.search(r"\d|^.{8}XXX$", match.group()) else match.group(), text)
    near = bool(_BANK.search(text.replace(LEFT_OUT, "")))
    pays = near or bool(_APP.search(text))
    theirs = {one.lower() for one in keep if one and "@" in one}
    text = _MAIL.sub(lambda match: match.group() if match.group().lower() in theirs else f"[{ADDRESS_OUT}]", text)  # any other may be where to pay
    text = _HANDLE.sub(f"[{ADDRESS_OUT}]", text)
    text = (_MASKED if near else _MASKED_BY_ITSELF).sub(left_out, text)
    number = left_out if pays else f"[{NUMBER_OUT}]"

    def figure(match: re.Match[str]) -> str:
        raw = match.group()
        after = near and _after_bank(match.string[max(0, match.start() - 60) : match.start()])
        if match.group("day") is not None:
            return left_out if near and match.group("stamp") else raw
        digits = re.sub(r"\D", "", raw)
        if match.group("sum") is not None:
            whole = len(re.sub(r"\D", "", re.sub(r"[.,]\d{1,2}(?!\d)", "", raw)))  # its digits before the cents
            return number if whole > 7 or after and (whole >= 6 or re.search(r"\d[^\d,]\d{3}(?!\d)", raw)) else raw
        if match.group("money") is not None:  # "$12345678.90" and "account no 12,345,678" are written to pass for money
            return number if re.search(r"\d{7}", raw) or after and match.group("mils") or after and re.search(r"\d{6}|^\d{1,3}(?:,\d{3}){2,}$", raw) else raw
        if not near and ", " in raw:  # "unit 12, 2026"
            return ", ".join(number if len(re.sub(r"\D", "", part)) >= 5 else part for part in raw.split(", "))
        if not pays and (_SHORT_DAY.fullmatch(raw) or _NUMBER_AND_YEAR.fullmatch(raw) or _NUMBER_AND_NUMBER.fullmatch(raw) and _IN_A_PLACE.search(match.string[max(0, match.start() - 20) : match.start()])):
            return raw
        return number if len(digits) >= (4 if after else 5) else raw

    text = _NUMBERS.sub(figure, text)
    return re.sub(r"[\ue000-\uf8ff]", lambda match: away[ord(match.group()) - 0xE000], text) if away else text


# --- What a bill says on a run ------------------------------------------------------------------------------------


_LONGEST = 400  # letters of one line on the page


def _row(bill: dict[str, Any], coding: dict[str, Any], paid_before: str, others: Collection[str] = ()) -> dict[str, Any]:
    """A bill of Bills to pay as a run has it. ``others``: the numbers of the other bills there, which CloseDesk's own
    notes name ("HP-20432 says it replaces this one"), and colleagues ("OK to pay HP-20431, not HP-20433")."""
    mine = (bill["invoice"], bill["po"], bill["po_label"], *bill["codes"], *(one for one in (bill["vendor_email"], bill["sender"]) if "@" in one))

    def said(text: str, also: Collection[str] = ()) -> str:
        line = no_bank(" ".join(str(text or "")[:4 * _LONGEST].split()), (*mine, *also), others)
        return line if len(line) <= _LONGEST else line[:_LONGEST].rstrip() + "\u2026"

    codes = ", ".join(" ".join(part for part in (code.get("code", ""), code.get("description", "")) if part) for code in coding.get("codes", []))
    if codes and bill["codes_status"] == "suggested":
        codes += " (suggested)"
    checks = [
        bill["unchecked"], fraud.CHECK_FIRST if bill["caution"] else "", bills.WARNED if bill["warned"] else "", said(bill["note"]), said(bill["check"]), paid_before,
        f"{NOT_USUAL}: {bill['unusual']['line']}" if bill.get("unusual") else "",
        (LONG_AGO if bill["due"] else LONG_HERE) if bill["group"] == "old" else "",
        said(bill["wrote"]["line"]) if bill["wrote"] else "", said(bill["credit"]["line"], bill["credit"]["numbers"]) if bill["credit"] else "",
        NO_AMOUNT if bill["amount"] is None else "",
    ]
    due = {"due": bill["due"], "due_note": said(bill["due_note"])}
    return {
        "vendor": said(bill["vendor"]), "who": said(bill["who"]), "address": said(bill["vendor_email"]), "invoice": said(bill["invoice"]),
        "what": [part for part in (said(bill["pay_app"]), said(bill["po_label"]), said(codes, [code.get("code", "") for code in coding.get("codes", [])]), said(bill["file"] or "")) if part],
        "billed_to": said(bill["billed_to"]), **due, "due_label": bill["due_label"], "amount": bill["amount"], "currency": bill["currency"],
        "amount_label": bill["amount_label"], "saving": _by_its_day(said(bill["discount"]["line"]), bill["discount"]["day"]) if bill["discount"] else "", "saving_by": bill["discount"]["day"] if bill["discount"] else "",
        "subject": said(bill["subject"]), "received": bill["received_on"] if bill["received_at"] else "", "ok": said(bill["ok"]["line"]) if bill["ok"] else "",
        # That nobody has written an OK is said, and stops nothing: most bills have none.
        "no_ok": NO_OK if bill["no_ok"] else "", "checks": [check.rstrip(".") for check in [*checks, *_day_checks(due)] if check],
        # The emails some of these words are from, and the earlier bills whose sums are said: held one day, what is said of
        # them goes from the runs that were paid too.
        "quoted": sorted({one["email_id"] for one in (bill["wrote"], bill["ok"], bill["credit"], bill["hold"]) if one and one["email_id"]}
                         | set((bill.get("unusual") or {}).get("compared", ()))),
    }


def _by_its_day(saving: str, day: str) -> str:
    """A saving with its last day by name: the page is kept, and signed on another day than "today"."""
    return re.sub(r" if paid by today$", lambda _: f" if paid by {day_words(day)}", saving) if day else saving


def _day_checks(due: dict[str, Any]) -> list[str]:
    """A note on the due day ("Net 30 from Dec 2") only explains it, unless it stands in place of one."""
    return [due["due_note"]] if due["due_note"] and not due["due"] else []


def _cant(bill: dict[str, Any], others: Collection[str] = ()) -> str:
    """Why a bill that is still to pay can't be in a run; "" when it can. What Bills to pay doesn't add up can't."""
    if bill["locked"] or bill["passes_held"]:
        return HELD
    if bill["hold"] or bill["group"] == "hold":
        return no_bank(bill["hold"]["line"], (bill["invoice"], bill["po"]), others) if bill["hold"] else "On hold"
    if not bill["counted"] or bill["copy_of"]:
        return no_bank(bill["note"], (bill["invoice"], bill["po"]), others) or "Bills to pay doesn't add it up"
    if bill["amount"] is not None and bill["amount"] <= 0:
        return "Nothing to pay on it"
    return ""


def _look(bill: dict[str, Any], row: dict[str, Any]) -> bool:
    """Whether a bill is to be ticked by hand only, never with "due by": its ``row`` says to check something before it is
    paid, or it is long past due or put away until later."""
    return bool(row["checks"] or bill["cancelled"] or bill["paid_word"] or bill["later"] or bill["group"] == "old")


def _one_ends_in_the_other(store: Store, open_bills: Iterable[dict[str, Any]]) -> dict[tuple[str, str], str]:
    """The bills that may be another one with its number cut short ("10051" and "INV-2026-10051"), each with that one's
    number: one vendor's, with one amount and one due day."""
    alike: dict[tuple[Any, ...], list[dict[str, Any]]] = {}
    for bill in open_bills:
        if bill["invoice"] and bill["vendor_key"] and bill["amount"] and bill["due"] and bill["counted"] and not bill["hold"]:
            alike.setdefault((bill["vendor_key"], bill["amount"], bill["currency"], bill["due"]), []).append(bill)
    found: dict[tuple[str, str], str] = {}
    for same in alike.values():
        for one, other in permutations(same[:50], 2):
            short, whole = one["invoice"], other["invoice"]
            if one["id"] != other["id"] and re.search(r"\d{4}$", short) and len(whole) > len(short) and re.search(rf"(?<!\d){re.escape(short)}$", whole, re.I) and other["id"] not in store.different_bills(one["id"]):
                found.setdefault((one["id"], one["key"]), whole)
                found.setdefault((other["id"], other["key"]), short)
    return found


class _Now:
    """Bills to pay and the runs as they are at this moment."""

    def __init__(self, store: Store, settings: Settings, today: date):
        self.store, self.today = store, today
        self.runs = store.pay_runs()
        self.board = bills.board(store, settings, today)
        self.open = {(bill["id"], bill["key"]): bill for group in self.board["groups"] for bill in group["bills"]}
        # Whoever approves sees only the run's page: an amount far from the vendor's others is said there too.
        usual.attach(store, settings, list(self.open.values()), today)
        self.off = {(bill["id"], bill["key"]): bill for bill in bills.taken_off(store, settings, today)}
        self.twins = _one_ends_in_the_other(store, self.open.values())
        self.numbers = tuple({bill["invoice"] for bill in self.open.values() if bill["invoice"]})
        self.codings = store.cost_codings_for(list({email_id for email_id, _key in self.open}))
        # The bills of paid runs, by number: asked for again, perhaps by an email that came since.
        self.paid: dict[str, list[tuple[dict[str, Any], dict[str, Any]]]] = {}
        self.paid_itself: dict[tuple[str, str], dict[str, Any]] = {}  # and by which bill it is, with a number or without
        self.waiting: dict[tuple[str, ...], list[tuple[int, dict[str, Any]]]] = {}  # and the bills of open runs, by what another of the same invoice has
        for run in self.runs:
            _settle(store, run)
            for one in run["bills"] if run["state"] == "open" else ():
                there = self.open.get((one["email_id"], one["bill"]), {})
                for name in (("number", invoice_key(one["said"].get("invoice") or "")), ("by", *(there.get("replaced_by") or ("",))), ("rest", there.get("rest_on", "")), ("copy", (there.get("copy_of") or {}).get("id", ""))):
                    if name[1]:
                        self.waiting.setdefault(name, []).append((run["n"], one))
            for one in run["bills"] if run["state"] == "paid" else ():
                if one["marked"]:
                    self.paid_itself.setdefault((one["email_id"], one["bill"]), run)
                if one["marked"] and (number := invoice_key(one["said"].get("invoice") or "")):
                    self.paid.setdefault(number, []).append((run, one))

    def held(self, email_id: str) -> bool:
        return _is_held(self.store, email_id)

    def cant(self, bill: dict[str, Any]) -> str:
        """Why a bill that is still to pay can't be in a run now; "" when it can."""
        return _cant(bill, self.numbers) or (UNCHECKED if bill["unchecked"] == UNCHECKED else "")

    def paid_before(self, bill: dict[str, Any]) -> str:
        if run := self.paid_itself.get((bill["id"], bill["key"])):
            return f"It was marked paid in payment run {run['n']} on {day_words(run['paid_on'])}, and put back since: {bills.CHECK_PAID}"
        for run, one in self.paid.get(invoice_key(bill["invoice"]) or "", ()) if bill["invoice"] else ():
            if one["said"].get("amount") == bill["amount"] and one["said"].get("currency") == bill["currency"]:
                return f"An invoice with this number and amount was marked paid in payment run {run['n']} on {day_words(run['paid_on'])}: {bills.CHECK_PAID}"
        return ""

    def in_another(self, bill: dict[str, Any], n: int | None) -> str:
        """Whether another open run than ``n`` has this same invoice: the one it corrects or gives the rest of, or another
        copy. That run's page may be on somebody's desk to be approved. Not said of two vendors' invoice 1001."""
        for name in (("by", bill["id"], bill["key"]), ("rest", bill["id"]), ("copy", bill["id"]), ("number", invoice_key(bill["invoice"] or ""))):
            for run, one in self.waiting.get(name, ()) if name[1] else ():
                which, said = (one["email_id"], one["bill"]), one["said"]
                if run == n or which[0] == bill["id"] or which[0] in self.store.different_bills(bill["id"]):
                    continue
                there = self.open.get(which)
                if there is None and (which in self.off or self.store.done_day(which[0])):
                    continue  # paid since: Bills to pay says so itself
                same = (said.get("amount"), said.get("currency")) == (bill["amount"], bill["currency"])
                theirs = there["vendor_key"] == bill["vendor_key"] != "" if there else said.get("address") == bill["vendor_email"] != ""
                customers = said.get("billed_to"), bill["billed_to"]
                if name[0] in ("by", "rest") or same or (name[0] == "number" and theirs and (not all(customers) or customers[0] == customers[1])):
                    return f"{_ALSO_IN}{run} too, not paid yet: take it out there first, or it could be paid twice"
        return ""

    def row(self, bill: dict[str, Any], n: int | None) -> dict[str, Any]:
        """A bill as the run ``n`` has it, or a new one (None)."""
        coding = self.codings.get(bill["id"], {}) if bill["codes"] else {}
        row = _row(bill, coding, self.paid_before(bill), self.numbers)
        if twin := self.twins.get((bill["id"], bill["key"])):
            row["checks"].append(no_bank(f"{twin} is to be paid too, with the same amount and due day: check it isn't the same invoice", (bill["invoice"], twin), self.numbers))
        if other := self.in_another(bill, n):
            row["checks"].append(other)
        return row


_ALSO_IN = "This invoice is in payment run "


def _to_keep(row: dict[str, Any]) -> dict[str, Any]:
    """A bill as its run keeps it. What another run has is so only for now."""
    return {**{name: row[name] for name in _KEPT}, "checks": [check for check in row["checks"] if not check.startswith(_ALSO_IN)]}


# --- Choosing -----------------------------------------------------------------------------------------------------


def choices(store: Store, settings: Settings, today: date, n: int | None = None) -> dict[str, Any]:
    """The page that makes a run, or changes which bills the open run ``n`` has: every bill to pay, first due first, with
    why it can't be chosen or what to check first, and the runs there are."""
    now = _Now(store, settings, today)
    run = next((one for one in now.runs if one["n"] == n), None) if n is not None else None
    if n is not None and run is None:
        raise Missing(str(n))
    if run is not None and run["state"] != "open":
        raise Invalid("This run isn't open any more, so its bills can't be changed.")
    mine = {(one["email_id"], one["bill"]): one["said"] for one in run["bills"]} if run else {}
    elsewhere = {(one["email_id"], one["bill"]): other["n"] for other in now.runs if other["state"] == "open" and other["n"] != n for one in other["bills"]}
    groups = []
    for group in now.board["groups"]:
        rows = []
        for bill in group["bills"]:
            which = bill["id"], bill["key"]
            cant = now.cant(bill) or (f"In payment run {elsewhere[which]}, not paid yet" if which in elsewhere else "")
            row = now.row(bill, n)
            rows.append({
                **row, "id": bill["id"], "bill": bill["key"], "symbol": (symbol := symbol_for(bill["currency"])), "places": 3 if symbol in IN_THOUSANDTHS else 2, "no_cents": symbol in NO_CENTS, "due_in": bill["due_in"], "which": no_bank(bill.get("which", ""), (bill["invoice"], bill["po"])),
                "cant": cant, "look": not cant and _look(bill, row), "chosen": not cant and which in mine and _reads_same(row, mine[which]), "later": bill["later"],
            })
        if rows:
            groups.append({"key": group["key"], "label": group["label"], "bills": rows})
    still = {(row["id"], row["bill"]) for group in groups for row in group["bills"] if row["chosen"]}
    friday = date.fromordinal(today.toordinal() + (4 - today.weekday()) % 7)
    return {
        "n": n, "groups": groups, "held": len(now.board["held"]), "today": today.isoformat(), "due_by": friday.isoformat(),
        "gone": [{"key": "#".join(which), "name": _said_name(one["said"]) + (f" ({HELD[0].lower()}{HELD[1:]})" if now.held(one["email_id"]) else "")} for one in (run["bills"] if run else ()) if (which := (one["email_id"], one["bill"])) not in still],
        "made_of": _made_of(run), "runs": [_head(one, now) for one in now.runs], "about": ABOUT, "use_file": USE_FILE,
    }


def _reads_same(fresh: dict[str, Any], said: dict[str, Any]) -> bool:
    return all(fresh[part] == said.get(part) for part in _SAME)


def _made_of(run: dict[str, Any] | None) -> str:
    """Which bills a run has, in short: a page that began from others is out of date."""
    return hashlib.sha256(json.dumps(sorted([one["email_id"], one["bill"]] for one in run["bills"])).encode()).hexdigest()[:20] if run else ""


@one_at_a_time
def save(store: Store, settings: Settings, today: date, chosen: Any, n: int | None = None, was: str | None = None) -> int:
    """Make a run of these bills, or give them to the open run ``n``. Each is ``{"id": its email, "bill": which,
    "amount_label": as the page showed it}``. ``was``: which bills the run had when the page was opened (``made_of``). Nothing is saved when one of them can't be in a run, or reads otherwise now."""
    if not isinstance(chosen, list) or not all(isinstance(one, dict) for one in chosen):
        raise Invalid("Choose the bills on the page.")
    if not chosen:
        raise Invalid("Tick at least one bill first.")
    now = _Now(store, settings, today)
    run = next((one for one in now.runs if one["n"] == n), None) if n is not None else None
    if n is not None and run is None:
        raise Missing(str(n))
    if run is not None and was is not None and was != _made_of(run):
        raise Invalid("This run was changed in another window since, so nothing was saved. Its bills are ticked as they are now: look again.")
    held = {bill["id"] for bill in now.board["held"]}
    picked: dict[tuple[str, str], dict[str, Any]] = {}
    for one in chosen:
        which = _text(one.get("id")), _text(one.get("bill"))
        bill = now.open.get(which)
        if which[0] in held or _is_held(store, which[0]):
            raise Invalid(f"{_name(bill)} can't be in a run. {HELD}.") if bill else Invalid(notice="bill-held")
        if bill is None:
            raise Invalid("One of these bills isn't to pay any more. The list is as it is now: look again.")
        name = _name(bill)
        if why := now.cant(bill):
            raise Invalid(f"{name} can't be in a run. {why}.")
        if one.get("amount_label") != bill["amount_label"]:
            raise Invalid(f"{name} says {bill['amount_label'] or 'no amount'} now, not what the page showed. The list is as it is now: look again.")
        picked[which] = now.row(bill, n)
    made, taken = store.save_pay_run(n, [(*which, _to_keep(said)) for which, said in picked.items()], made_on=today.isoformat())
    if taken:
        raise Invalid(f"{_name(now.open[taken])} is in another payment run that isn't paid yet.")
    if made is None:
        raise Invalid("This run isn't open any more, so its bills can't be changed.")
    return made


def _text(value: Any) -> str:
    """What a page sent as text the store can look up: half of a character pair can't be."""
    return str(value or "").encode("utf-8", "replace").decode()


def _said_name(said: dict[str, Any]) -> str:
    return " ".join(part for part in (said.get("vendor"), said.get("invoice")) if part)


def _is_held(store: Store, email_id: str) -> bool:
    """Held as possible payment fraud, or held when it was deleted in Outlook."""
    email = store.get_email(email_id)
    return _doubted(email) if email is not None else bool(store.held_gone([email_id]))


def _doubted(email: Any) -> bool:
    """Held as possible payment fraud, or passing on an email that is."""
    return fraud.attachments_locked(email) or "carries_held_mail" in email.flags


def _name(bill: dict[str, Any]) -> str:
    return no_bank(" ".join(part for part in (bill["vendor"], bill["invoice"]) if part), (bill["invoice"],))


# --- A run --------------------------------------------------------------------------------------------------------


def view(store: Store, settings: Settings, today: date, n: int) -> dict[str, Any]:
    """One run: its bills as they are now, which of them are in the sum, and why the others aren't."""
    now = _Now(store, settings, today)
    return _view(_found(now, n), now)


def _found(now: _Now, n: int) -> dict[str, Any]:
    run = next((one for one in now.runs if one["n"] == n), None)
    if run is None:
        raise Missing(str(n))
    return run


def _head(run: dict[str, Any], now: _Now) -> dict[str, Any]:
    rows = _rows(run, now)
    counted = [row for row in rows if row["counted"]]
    return {
        "n": run["n"], "state": run["state"], "state_label": f"Paid {day_words(run['paid_on'], now.today)}" if run["state"] == "paid" else STATES[run["state"]],
        "made": day_words(run["made_on"]), "paid_on": day_words(run["paid_on"]) if run["paid_on"] else "", "paid_day": run["paid_on"] or "", "count": len(counted), "totals": bills.totals(counted),
        "left": len(rows) - len(counted), "no_amount": sum(1 for row in counted if row["amount"] is None),
    }


def _view(run: dict[str, Any], now: _Now) -> dict[str, Any]:
    rows = _rows(run, now)
    seen = json.dumps([run["state"], [[row["id"], row["bill"], row["counted"], row["amount_label"], row["vendor"], row["invoice"], row["due"], row["due_note"], row["no_ok"], row["why"], row["checks"]] for row in rows]])
    return {
        **_head(run, now), "bills": [row for row in rows if row["counted"]], "out": [row for row in rows if not row["counted"]],
        "today": day_words(now.today.isoformat()), "about": ABOUT, "use_file": USE_FILE, "seen": hashlib.sha256(seen.encode()).hexdigest()[:20],
    }


def _rows(run: dict[str, Any], now: _Now) -> list[dict[str, Any]]:
    emails = now.store.get_emails([one["email_id"] for one in run["bills"]])
    held_gone = now.store.held_gone([one["email_id"] for one in run["bills"] if one["email_id"] not in emails])
    rows = []
    for one in run["bills"]:
        which = one["email_id"], one["bill"]
        said = {"checks": [], "what": [], "quoted": [], "due_note": "", "no_ok": "", **one["said"]}
        email, bill = emails.get(which[0]), now.open.get(which)
        said["saving"] = _by_its_day(said.get("saving") or "", said.get("saving_by") or "")  # one kept before this was so
        held = _doubted(email) if email is not None else which[0] in held_gone  # deleted since, it is no safer
        said.update(due_label=day_words(said.get("due") or "", now.today), received_label=day_words(said.get("received") or "", now.today))
        row = {**said, "quoted": [], "id": which[0], "bill": which[1], "here": email is not None, "held": held, "counted": False, "why": ""}
        if run["state"] == "paid":
            row["counted"], row["quoted"] = bool(one["marked"]), said["quoted"]  # as it was then
            row["why"] = "" if one["marked"] else one["left_out"] or NOT_MARKED
            since = [SAID_IN_HELD] if any(_is_held(now.store, email_id) for email_id in said["quoted"] if email_id != which[0]) else []
            if since:
                row.update(ok="", checks=since, why=row["why"] and SAID_IN_HELD)
            if one["marked"] and held:
                row["checks"] = [HELD_SINCE]
            elif one["marked"] and bill is not None:
                row["checks"] = ["Put back since: it is on Bills to pay again", *since]
        elif held:
            row["why"] = HELD
        elif bill is None:
            row["why"] = _gone(which, email, now)
        elif why := now.cant(bill):
            row["why"] = why
            if bill["hold"] and bill["hold"]["email_id"]:
                row["quoted"] = [bill["hold"]["email_id"]]  # the reason may be a colleague's words
        else:
            fresh = now.row(bill, run["n"])
            if not _reads_same(fresh, said):
                was, is_ = (" ".join(part for part in (one_["vendor"], one_["invoice"], one_["amount_label"] or "no amount") if part) for one_ in ({"vendor": "", "invoice": "", "amount_label": "", **said}, fresh))
                row["why"] = f"It reads differently since it was chosen: {is_} now, {was} then. Change the bills of this run and tick it again to take it as it is now"
            else:
                row.update(fresh, counted=True)
                if said.get("saving") and not fresh["saving"]:
                    what = re.split(r" if paid by | for paying early", said["saving"])[0]
                    row["checks"] = [*row["checks"], f"The saving for paying {f'by {day_words(by)}' if (by := said.get('saving_by')) else 'early'} can't be had any more: {what}"]
                if fresh["due"] != said.get("due"):
                    row["checks"] = [*row["checks"], f"Its due day was {said.get('due_label') or 'not known'} when it was chosen"]
        if not row["counted"]:  # why it isn't is all there is to say of it; the rest may be the words of an email held since
            row.update(checks=[], ok="", no_ok="")
        if run["state"] != "paid" and bill is not None and bills.NOT_READ_AGAIN in bill["note"]:
            row.update(amount=None, amount_label="")  # as on Bills to pay: it has no amount until you opened it
        if held:  # nothing more of held mail than what names it
            row.update(what=[], subject="", saving="", ok="", who="")
            if not row["counted"]:
                row.update(amount=None, amount_label="")
        rows.append(row)
    return rows


def _gone(which: tuple[str, str], email: Any, now: _Now) -> str:
    """Why a bill that was chosen isn't among those to pay."""
    if email is None:
        return GONE
    if which in now.off:
        off = now.off[which]
        return "Marked not a bill" if off["mark"] == "not_bill" else f"Already marked done{_on(off['marked_at'])}: {bills.CHECK_PAID}"
    if day := now.store.done_day(which[0]):
        return f"Already marked done{_on(day)}: {bills.CHECK_PAID}"
    return READ_AGAIN


def _on(stamp: str) -> str:
    return f" on {day_words(stamp[:10])}" if stamp else ""


def _stamp(store: Store, email_id: str, bill: str) -> str:
    """The mark that says this bill is done: its own, or its email's."""
    mark = store.bill_marks([email_id]).get(email_id, {}).get(bill)
    if mark is not None:
        return mark["at"] if mark["mark"] == "done" else ""
    return store.done_day(email_id)


_ON_ITS_WAY = "?"


def _settle(store: Store, run: dict[str, Any]) -> None:
    """A run read after CloseDesk was closed between marking a bill and noting it on the run: whether it was marked. Noted
    then, so a bill marked by hand later isn't taken for the run's; not while a run is being marked just now."""
    for one in run["bills"]:
        if one["marked"] != _ON_ITS_WAY:
            continue
        free = BILLS_LOCK.acquire(blocking=False)
        try:
            one["marked"] = _stamp(store, one["email_id"], one["bill"])
            if free:
                store.settle_run_mark(run["n"], one["email_id"], one["bill"], one["marked"])
        finally:
            if free:
                BILLS_LOCK.release()


def settle_all(store: Store) -> None:
    """As CloseDesk is opened, before anything else is marked."""
    for run in store.pay_runs("paid"):
        _settle(store, run)


@one_at_a_time
def mark_paid(store: Store, settings: Settings, today: date, n: int, seen: str) -> dict[str, Any]:
    """Mark the bills of an open run done, those in its sum and no other. ``seen``: the run as the page showed it
    (``view``); refused when it is otherwise now, so nothing is marked that the person hasn't looked at."""
    now = _Now(store, settings, today)
    run = _found(now, n)
    if run["state"] != "open":
        raise Invalid("This run is marked paid already." if run["state"] == "paid" else "This run is set aside. Take it up again first.")
    shown = _view(run, now)
    if seen != shown["seen"]:
        raise Invalid("Something about these bills changed since the page was opened, so nothing was marked. The page is as it is now: look again.")
    if any(row["why"] == UNCHECKED for row in shown["out"]):  # left out now, it would stay so: the run is over once it is marked
        raise Invalid(f"{fraud.STILL_CHECKING}, with bills of this run among it, so nothing was marked. Mark the run paid once that is done.")
    if not shown["bills"]:
        raise Invalid("No bill of this run is to pay as it stands, so nothing was marked.")
    moved, _taken = store.move_pay_run(n, "open", "paid", paid_on=today.isoformat())
    if not moved:
        raise Invalid("This run is marked paid already.")
    for row in shown["out"]:
        store.set_run_marks(n, {(row["id"], row["bill"]): ("", row["why"], {**_as_kept(run, row), "quoted": row["quoted"]})})
    marked = 0
    for row in shown["bills"]:
        try:
            if on := _stamp(store, row["id"], row["bill"]):  # from another page, since the run was worked out
                stamp, why = "", f"Already marked done{_on(on)}: {bills.CHECK_PAID}"
            else:
                store.set_run_marks(n, {(row["id"], row["bill"]): (_ON_ITS_WAY, "", _to_keep(row))})
                mark_bill(store, settings, row["id"], row["bill"], "done", today)
                stamp, why = _stamp(store, row["id"], row["bill"]), ""
        except (Missing, Invalid):
            stamp, why = "", HELD if _is_held(store, row["id"]) else READ_AGAIN
        marked += bool(stamp)
        store.set_run_marks(n, {(row["id"], row["bill"]): (stamp, why, {**_to_keep(row), "quoted": row["quoted"] if stamp else []})})
    if not marked:
        store.move_pay_run(n, "paid", "open")
        raise Invalid("None of these bills could be marked. The page is as it is now: look again.")
    return {"marked": marked, "left": len(shown["bills"]) + len(shown["out"]) - marked}


def _as_kept(run: dict[str, Any], row: dict[str, Any]) -> dict[str, Any]:
    return next(one["said"] for one in run["bills"] if (one["email_id"], one["bill"]) == (row["id"], row["bill"]))


@one_at_a_time
def undo_paid(store: Store, settings: Settings, today: date, n: int) -> dict[str, Any]:
    """The bills a run marked done are to pay again, and the run is open. One that was put back or marked again since, or
    whose email is gone, stays as it is."""
    run = store.pay_run(n)
    if run is None:
        raise Missing(str(n))
    if run["state"] != "paid":
        raise Invalid("This run isn't marked paid any more.")
    _settle(store, run)
    _none_elsewhere(store, run)
    # Open again last: closed half-way, the run is still paid and the rest can be undone.
    back = left = 0
    for one in reversed(run["bills"]):
        if not one["marked"]:
            continue
        which = one["email_id"], one["bill"]
        try:
            if _stamp(store, *which) != one["marked"]:
                raise Invalid
            _put_back(store, settings, *which, today)
            back += 1
        except (Missing, Invalid):
            left += 1
        store.set_run_marks(n, {which: ("", "", one["said"])})
    store.set_run_marks(n, {(one["email_id"], one["bill"]): ("", "", one["said"]) for one in run["bills"]})
    _reopen(store, run, "paid", "This run isn't marked paid any more.")
    return {"back": back, "left": left}


def _put_back(store: Store, settings: Settings, email_id: str, bill: str, today: date) -> None:
    keys = {one.key for one in bills.of_email(store, settings, store.get_email(email_id), today)}
    if not keys and store.done_day(email_id):
        store.set_done(email_id, False)  # it passes on an email held since, and brings no bill any more: only the email is put back
    else:  # its file was read since, so the bill goes by another key: "" is the one the email has
        known = bill in keys or bill in store.bill_marks([email_id]).get(email_id, {})
        mark_bill(store, settings, email_id, bill if known else "", "", today)


@one_at_a_time
def set_aside(store: Store, n: int, undo: bool = False) -> None:
    """Put away an open run that won't be paid as it is: its bills stay to pay and can be chosen for another. Or take it up again."""
    run = store.pay_run(n)
    if run is None:
        raise Missing(str(n))
    if undo:
        return _reopen(store, run, "aside", "This run isn't set aside any more.")
    if not store.move_pay_run(n, "open", "aside")[0]:
        raise Invalid("This run isn't open any more.")


def _none_elsewhere(store: Store, run: dict[str, Any]) -> None:
    """A run can't be open again while one of its bills is in another that is."""
    there = {(one["email_id"], one["bill"]) for other in store.pay_runs("open") if other["n"] != run["n"] for one in other["bills"]}
    for one in run["bills"]:
        if (one["email_id"], one["bill"]) in there:
            raise Invalid(f"{_said_name(one['said'])} is in another payment run that isn't paid yet. Take it out there, or set that run aside, first.")


def _reopen(store: Store, run: dict[str, Any], was: str, not_so: str) -> None:
    moved, taken = store.move_pay_run(run["n"], was, "open")
    if taken:
        _none_elsewhere(store, run)
    if not moved:
        raise Invalid(not_so)


def in_runs(store: Store) -> dict[str, int]:
    """The open run each bill is in, by "email#which", for the rows of Bills to pay."""
    return {f"{email_id}#{bill}": n for (email_id, bill), n in bills.in_runs(store).items()}


def with_runs(store: Store, paying: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The bills of one email (``bills.paying``), each with the open run it is in, or 0."""
    runs = in_runs(store) if paying else {}
    return [{**bill, "in_run": runs.get(f"{bill['id']}#{bill['key']}", 0)} for bill in paying]


def as_csv(found: dict[str, Any]) -> str:
    """A run as a spreadsheet: a row a bill, those that aren't in its sum last, with why (``view``). Each row says whether
    the run is paid or set aside: one that is set aside adds up nothing, as its bills may be in another run."""
    buf = io.StringIO()
    writer = csv.writer(buf)
    aside = found["state"] == "aside"
    writer.writerow(["payment_run", "run_state", "paid_on", "vendor", "invoice", "for", "billed_to", "due", "due_note", "amount", "currency", "in_total", "early_payment", "check_first", "ok", "from", "email_subject", "received", "email_id"])
    cell = fraud._cell
    for row in [*found["bills"], *found["out"]]:
        writer.writerow([
            found["n"], STATES[found["state"]], found["paid_day"], cell(row["vendor"]), cell(row["invoice"]), cell("; ".join(row["what"])), cell(row.get("billed_to", "")), row["due"], cell(row["due_note"]),
            "" if row["amount"] is None else in_figures(row["amount"], row["currency"]), row["currency"] or "USD", "yes" if row["counted"] and row["amount"] is not None and not aside else "no",
            cell(row["saving"]), cell("; ".join(part for part in (NOT_FROM_HERE if aside else "", row["why"], *row["checks"]) if part)), cell(row["ok"] or row["no_ok"]), cell(row["address"]), cell(row["subject"]), row["received"], row["id"],
        ])
    return buf.getvalue()
