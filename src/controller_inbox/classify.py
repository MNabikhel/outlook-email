from __future__ import annotations

import html
import re
import unicodedata
from dataclasses import dataclass, field
from datetime import date, datetime
from functools import lru_cache

from controller_inbox import for_whom, mail_asks, mail_words, payapp, plain_bills, sent_to_many, who_is_asked, who_owes
from controller_inbox.clock import day_words
from controller_inbox.models import DocumentType, ExtractedFields, Importance
from controller_inbox.patterns import when_used
from controller_inbox.sealed import not_opened
from controller_inbox.the_day import days_said, the_day


@dataclass
class Classification:
    document_type: DocumentType
    confidence: float
    reasons: list[str] = field(default_factory=list)
    flags: list[str] = field(default_factory=list)
    importance: Importance = Importance.MEDIUM
    importance_score: int = 40
    importance_reasons: list[str] = field(default_factory=list)
    # What ``classify_email`` scored importance from (less the category and flags), so a learned category can be
    # scored again as itself (``learn.apply_learned``).
    scoring: dict = field(default_factory=dict, repr=False, compare=False)


@dataclass
class Rule:
    document_type: DocumentType
    weight: int
    keywords: tuple[str, ...] = ()
    regexes: tuple[re.Pattern[str], ...] = ()
    filename_keywords: tuple[str, ...] = ()
    sender_keywords: tuple[str, ...] = ()
    flags: tuple[str, ...] = ()
    reason: str = ""
    subject_regexes: tuple[re.Pattern[str], ...] = ()
    # Only look at what the sender wrote: no quoted thread, disclaimer or attachment text.
    own_words_only: bool = False
    # Names that say it only together with ``loose_needs`` in the text: "register" is a payroll register beside
    # "gross pay", and an AP or asset register beside anything else.
    loose_names: tuple[str, ...] = ()
    loose_needs: re.Pattern[str] | None = None


# Where a quoted email begins, as mail programs mark it. "Von:", "De :" and the like count only with a line for the
# sent date or the subject close below; "On ... wrote:" may be long and broken over lines, with a day or a time in it.
_SENT_OR_SUBJECT = (
    r"(?:sent|gesendet|envoy[ée]|enviad[oa](?:\s+el|\s+em)?|inviato|verzonden|sendt|skickat|date|datum|data|fecha|"
    r"subject|betreff|objet|asunto|oggetto|onderwerp|assunto|emne|[äa]mne)"
)
# "From: Northfork Seed" with "Document type: Invoice" under it is a portal's list of fields, and no email quoted.
_A_FIELD_NEXT = r"[^\n]{0,200}\n[^\S\n]{0,20}(?:document|invoice|bill|amount|balance|total|due|reference|terms|p\.?o\.?)\b[^\n:]{0,30}:"
QUOTE_START_RE = when_used(
    r"^[^\S\n]*(?:-{2,}\s*(?:original|forwarded)\s+message|_{5,}[^\S\n]*$|\*?(?:from|sent):\*?\s(?!" + _A_FIELD_NEXT + r")|on .{6,120} wrote:|>|begin forwarded message|"
    r"\*?(?:von|de|da|van|fra|fr[åa]n)\s?:\*?\s[^\n]{1,200}\n(?:[^\n]{0,300}\n){0,3}?[ \t]*\*?" + _SENT_OR_SUBJECT + r"\s?:|"
    r"on\s(?=[^\n]{0,60}\d)[^\n]{0,250}(?:\n[^\n]{1,250}){0,2}?\bwrote:[ \t]*$|"
    r"\d{1,4}[/.-]\d{1,2}[/.-]\d{1,4}\b[^\n]{0,200}?\b(?:wrote|schrieb|a\s+[ée]crit)\b[^\n]{0,200}?:[ \t]*$|"
    r"(?:am|le|el|il|op|em)\s(?=[^\n]{0,60}\d)[^\n]{0,250}(?:\n[^\n]{1,250}){0,2}?\b(?:schrieb|a\s+[ée]crit|escribi[óo]|ha\s+scritto|schreef|escreveu)\b"
    r"[^\n]{0,200}?:[ \t]*$)",
    re.I | re.M,
)

DISCLAIMER_RE = when_used(
    r"(intended\s+(?:only\s+)?(?:for\s+the\s+)?(?:named\s+)?recipient|received\s+this\s+(?:e-?mail|message|communication)\s+in\s+error|"
    r"confidentiality\s+notice|privileged\s+and\s+confidential|may\s+contain\s+(?:confidential|privileged)|"
    r"this\s+(?:e-?mail|message)\s+(?:and\s+any\s+attachments\s+)?(?:is|are|may\s+be)\s+(?:strictly\s+)?confidential|"
    r"originated\s+from\s+outside\s+(?:of\s+)?(?:the|your|our)\s+organi[sz]ation|"
    r"do\s+not\s+click\s+links\s+or\s+open\s+attachments)",
    re.I,
)


# Characters that show nothing but split a word for a pattern ("ba\u200bnk"): the soft hyphen, zero-width
# spaces and joiners, direction marks, the word joiner and the byte-order mark. Then the accents and other
# marks that sit on a letter once it is taken apart ("\u00e9" is "e" and a mark).
_HIDDEN_RE = when_used(
    "[\u00ad\u034f\u180e\u200b-\u200f\u202a-\u202e\u2060-\u2064\u2066-\u2069\ufeff"
    "\u0300-\u036f\u1ab0-\u1aff\u1dc0-\u1dff\u20d0-\u20ff\ufe20-\ufe2f]"
)
# Formatting tags left in plain text split a word without showing a space ("b<span></span>ank").
_INLINE_TAG_RE = when_used(
    r"</?(?:a|abbr|b|big|code|del|em|font|i|ins|mark|o:p|s|small|span|strike|strong|sub|sup|u|wbr)(?:\s[^<>]{0,300})?/?>",
    re.I,
)


def strip_html_comments(text: str) -> str:
    """Drop every "<!-- … -->" in one pass over the text. An "<!--" that is never closed stays as text.

    A pattern such as ``<!--.*?-->`` reads to the end of the text from every unclosed "<!--", so a long
    run of them took minutes.
    """
    if "<!--" not in text:
        return text
    out: list[str] = []
    pos = 0
    for start, end in _comment_spans(text):
        out.append(text[pos:start])
        pos = end
    out.append(text[pos:])
    return "".join(out)


def _comment_spans(text: str) -> list[tuple[int, int]]:
    spans = []
    pos = 0
    while True:
        start = text.find("<!--", pos)
        if start < 0:
            break
        end = text.find("-->", start + 4)
        if end < 0:
            break
        spans.append((start, end + 3))
        pos = end + 3
    return spans
# An HTML entity left in text: numbered ("&#8203;", "&#x200b;") or named with its closing ";" ("&amp;").
# A bare "&not" or "&copy" in plain text ("Smith&notary", "Print&copy") is written that way, not an entity.
_ENTITY_RE = when_used(r"&(?:#[0-9]+;?|#[xX][0-9a-fA-F]+;?|[A-Za-z][A-Za-z0-9]{1,31};)")
# Cyrillic and Greek letters drawn like Latin ones ("b\u0430nk" with a Cyrillic a), curly quotes and dashes.
_LOOKALIKES = str.maketrans(
    {
        **dict(zip("\u0430\u0435\u043e\u0440\u0441\u0443\u0445\u043a\u043c\u043d\u0442\u0455\u0456\u0458\u0501\u051b\u051d\u04bb\u04cf", "aeopcyxkmhtsijdqwhl")),  # Cyrillic
        **dict(zip("\u0410\u0412\u0415\u041a\u041c\u041d\u041e\u0420\u0421\u0422\u0425\u0423\u0405\u0406\u0408\u051a\u051c\u04ba\u04c0", "ABEKMHOPCTXYSIJQWHI")),  # Cyrillic capitals
        **dict(zip("\u03b1\u03b5\u03b9\u03ba\u03bd\u03bf\u03c1\u03c4\u03c5\u03c7\u03c9\u03f2\u03f3", "aeikvoptuxwcj")),  # Greek
        **dict(zip("\u0391\u0392\u0395\u0396\u0397\u0399\u039a\u039c\u039d\u039f\u03a1\u03a4\u03a5\u03a7\u03f9", "ABEZHIKMNOPTYXC")),  # Greek capitals
        **dict(zip("\u0131\u0237\u0251\u0261\u0585\u057d", "ijagou")),  # dotless i and j, Latin alpha and script g, Armenian o and u
        **dict.fromkeys("\u2018\u2019\u201a\u201b\u2032", "'"),  # curly quotes
        **dict.fromkeys("\u201c\u201d\u201e\u201f\u2033", '"'),  # curly double quotes
        **dict.fromkeys("\u2010\u2012\u2013\u2014\u2015\u2212", "-"),  # hyphens, dashes and the minus sign
    }
)


def normalize_text(text: str) -> str:
    """The text as the rules read it, so a disguised word still matches.

    HTML entities and inline tags are resolved, full-width and other compatibility
    forms become plain letters, invisible characters and accents are dropped, and
    Cyrillic or Greek look-alike letters are read as Latin ones. Only for matching:
    what is stored and shown is left as it was.
    """
    from controller_inbox.extract import without_long_blanks

    if not text:
        return ""
    as_written = text
    if "&" in text:
        text = _ENTITY_RE.sub(lambda entity: html.unescape(entity.group(0)), text)
    if "<" in text:
        text = _INLINE_TAG_RE.sub("", strip_html_comments(text))
    if not text.isascii():
        text = _HIDDEN_RE.sub("", unicodedata.normalize("NFKD", text)).translate(_LOOKALIKES)
    # With what nobody sees taken out from between them, blanks can stand thousands to a row, which they no longer did.
    return text if text == as_written else without_long_blanks(text)


def normalize_with_spans(text: str) -> tuple[str, list[int], list[int]]:
    """``normalize_text``, and for each character it returns, where in ``text`` it came from (start, end).

    So a phrase the rules found in the normalized text can be shown as it was written.
    """
    if not text:
        return "", [], []
    starts = list(range(len(text)))
    ends = list(range(1, len(text) + 1))
    if "&" in text:
        pieces: list[str] = []
        new_starts: list[int] = []
        new_ends: list[int] = []
        pos = 0
        for entity in _ENTITY_RE.finditer(text):
            pieces.append(text[pos : entity.start()])
            new_starts += starts[pos : entity.start()]
            new_ends += ends[pos : entity.start()]
            decoded = html.unescape(entity.group(0))
            pieces.append(decoded)
            new_starts += [starts[entity.start()]] * len(decoded)
            new_ends += [ends[entity.end() - 1]] * len(decoded)
            pos = entity.end()
        pieces.append(text[pos:])
        text, starts, ends = "".join(pieces), new_starts + starts[pos:], new_ends + ends[pos:]
    if "<" in text:
        text, starts, ends = _drop_spans(text, starts, ends, _comment_spans(text))
        text, starts, ends = _drop_spans(text, starts, ends, [tag.span() for tag in _INLINE_TAG_RE.finditer(text)])
    if text.isascii():
        return text, starts, ends
    pieces, new_starts, new_ends = [], [], []
    for run in re.finditer(r"[\x00-\x7f]+|[^\x00-\x7f]", text):
        piece = run.group(0)
        if not piece.isascii():
            piece = _HIDDEN_RE.sub("", unicodedata.normalize("NFKD", piece)).translate(_LOOKALIKES)
            new_starts += [starts[run.start()]] * len(piece)
            new_ends += [ends[run.start()]] * len(piece)
        else:
            new_starts += starts[run.start() : run.end()]
            new_ends += ends[run.start() : run.end()]
        pieces.append(piece)
    return "".join(pieces), new_starts, new_ends


def _drop_spans(text: str, starts: list[int], ends: list[int], spans: list[tuple[int, int]]):
    if not spans:
        return text, starts, ends
    pieces: list[str] = []
    new_starts: list[int] = []
    new_ends: list[int] = []
    pos = 0
    for start, end in spans:
        pieces.append(text[pos:start])
        new_starts += starts[pos:start]
        new_ends += ends[pos:start]
        pos = end
    pieces.append(text[pos:])
    return "".join(pieces), new_starts + starts[pos:], new_ends + ends[pos:]


_MEMO_HEAD = when_used(r"(?im)^[ \t]*(?:to|attn|attention|date|re|subject)[ \t]*:[^\n]*$")


def own_words(body: str, *, keep_disclaimers: bool = False) -> str:
    """The part of a message the sender actually wrote: no quoted thread, no legal footer or banner.

    ``keep_disclaimers=True`` keeps paragraphs that look like a legal footer, so the fraud
    check can see a request someone tucked into one.
    """
    return _own_words(body or "", keep_disclaimers)


# Reading one email asks this again and again for the same body: the last few are kept.
@lru_cache(maxsize=16)
def _own_words(body: str, keep_disclaimers: bool) -> str:
    text = body.replace("\r\n", "\n")
    quote = QUOTE_START_RE.search(text)
    # A bare forward has nothing of its own, so the forwarded message is what was sent. Nor has a letter that opens as a
    # memo does ("TO: Ridgeline Build", then "FROM: Maple Hollow Owners").
    if quote and _MEMO_HEAD.sub("", text[: quote.start()]).strip():
        text = text[: quote.start()]
    paragraphs = re.split(r"\n\s*\n", text)
    kept = [p for p in paragraphs if keep_disclaimers or not DISCLAIMER_RE.search(p)]
    return "\n\n".join(kept).strip()


_CREDIT_WORDS = when_used(r"\bcredit\s+(?:memo(?:randum)?|note|invoice)s?\b|(?:^|\n)\s*C[MN][-_ ]?\d{2,10}\b", re.IGNORECASE)


def reads_as_credit(text: str) -> bool:
    """Whether an email or a document is a credit memo: it says so near its start, before it says "invoice"
    ("Credit memo CM-310 for invoice AF-2001"). An invoice whose terms mention credit memos says "invoice" first."""
    head = (text or "")[:600]
    credit = _CREDIT_WORDS.search(head)
    invoice = re.search(r"\binvoices?\b", head, re.IGNORECASE)
    return bool(credit) and (invoice is None or credit.start() < invoice.start())


# Words that name where a payment goes. "Account" and "payment" on their own also name logins, account
# managers, card details and payment terms, so they count only next to one of these.
# "Beneficiary" only with "account" after it: "beneficiary information" is also a pension or insurance form.
_BANK = (
    r"(?:bank(?:ing|s)?|remit(?:tance)?|remit[- ]to|wire|wiring|ach|iban|swift|bic|sort\s+code|beneficiary(?=\s+account))"
)
# The details themselves: "bank details", "bank account number", "wire instructions", "our payment details".
_BANK_DETAILS = (
    r"(?:" + _BANK + r"\s+(?:account\s+)?(?:details|information|info|instructions|account|numbers?|data|coordinates)"
    r"|routing\s+(?:and\s+account\s+)?numbers?|account\s+and\s+routing\s+numbers?"
    r"|(?:payment|remittance)\s+instructions|our\s+payment\s+(?:details|information|info))"
)
_CHANGED = r"(?:changed|changing|updated|amended|revised|modified|replaced|moved|switched)"
# Up to 25 characters inside one sentence, but not across a "no", "not", "nicht", "pas"...: "datos bancarios no han
# cambiado" says the details have NOT changed.
_GAP = r"(?:(?!\b(?:no|not|nunca|jamas|pas|jamais|nicht|nie|kein\w*|nao|sin|sem)\b)[^.\n]){0,25}?"

# An account number as the rules read it: masked ("****9981") or seven digits or more. "6150" is a ledger account.
_NUMBER = r"(?:[*xX•]{2,12}[\s-]?\d{2,6}|\d{7,17})"
# The bank an account is at: "our Truist account", "our First Harbor Bank account".
_BANK_NAME = (
    r"(?:bank\s+of\s+\w+|(?:[\w&'-]+\s+){1,2}(?:bank|credit\s+union)|truist|(?:jp\s?morgan\s+)?chase|jp\s?morgan|wells\s+fargo|"
    r"bofa|citi(?:bank|zens)?|pnc|td|capital\s+one|regions|fifth\s+third|key\s?bank|huntington|m&t|bmo|rbc|cibc|scotiabank|"
    r"barclays|hsbc|lloyds|natwest|santander|nationwide|halifax|monzo|starling|revolut|wise|mercury|ally|chime|green\s+dot|"
    r"sofi|varo|payoneer)"
)
# An account money goes to, not "the account manager" or "another account listing".
_ACCOUNT = r"(?:account\b|acct\b\.?)(?!\s+(?:manager|rep\w*|executive|officer|owner|team|holder|statement|listing|codes?|analysis))"
# "Remittance address", "remit-to address", "lockbox address": where checks are mailed.
_REMIT_ADDRESS = r"(?:remit(?:tance)?(?:[- ]to)?|lock\s?box)\s+address"
_HAS_CHANGED = r"(?:has|have)\s+(?:(?:now|just|recently|also|since)\s+)?(?:been\s+)?" + _CHANGED

# A payment sent somewhere else in words that never say "bank details". Each of these also has to name an account, a
# reason or an old one to forget, so that "code it to account 6150 instead" and "the updated payment details for the
# October pay run" stay quiet.
_REDIRECT = (
    # "Our account details have changed". Not "your account details have changed": that is a notice to the reader.
    r"our\s+account\s+(?:details|information|info|number)\s+(?:" + _HAS_CHANGED + r"|(?:is|are)\s+changing)\b|"
    # "Please pay BL-7002 to our Truist account ending 7788 instead".
    r"(?:pay|paid|remit|send|wire|transfer|deposit|make)\b(?=[^.\n]{0,80}?\b(?:to|into)\b)(?=[^.\n]{0,200}?\binstead\b)"
    r"[^.\n]{0,80}?\b(?:to|into)\s+(?:(?:our|the|this|my|an?|new)\s+){0,2}"
    r"(?:" + _BANK_NAME + r"\s+" + _ACCOUNT + r"|(?:(?:bank|checking|savings)\s+)?" + _ACCOUNT +
    r"\s*(?:number|no\.?|#)?\s*(?:ending\s+(?:in\s+|with\s+)?[*xX•]*\d{3,6}|" + _NUMBER + r"))[^.\n]{0,60}?\binstead\b|"
    # "We have had to close our Barclays account. Please make payment to: sort code …, account …".
    r"(?:no\s+longer\s+(?:us(?:e|ing)|have)|stopped\s+using|clos(?:e|ed|ing))\s+"
    r"(?:our\s+(?:(?:" + _BANK_NAME + r"|bank|old|previous|current|usual|existing)\s+){0,2}|"
    r"the\s+(?:(?:" + _BANK_NAME + r"|bank|old|previous)\s+){1,2})" + _ACCOUNT + r"(?!\s*#?\d{3,6}\b)[\s\S]{0,200}?"
    r"\b(?:pay|remit|send|wire|transfer|deposit|make|direct)\b[^\n]{0,80}?\b(?:to|into)\b[^\n]{0,60}?"
    r"\b(?:" + _ACCOUNT + r"|sort\s+code|routing|iban)|"
    # "Our updated payment details", "the updated payment details. Please disregard the previous ones".
    r"our\s+(?:new|updated|revised)\s+payment\s+(?:details|information|info)\b|"
    r"(?:new|updated|revised)\s+payment\s+(?:details|information|info)\b[\s\S]{0,120}?"
    r"\b(?:disregard|ignore|discard|replaces?|supersedes?)\s+(?:all\s+)?(?:(?:the|our|any)\s+)?(?:previous|old|earlier|prior)\b"
    r"(?!\s+(?:files?|versions?|spreadsheets?|reports?|lists?|batch\w*)\b)|"
    r"(?:disregard|ignore|discard|replace)\s+(?:(?:the|our|any|all)\s+)?(?:previous|old|earlier|prior)\s+payment\s+(?:details|information|info)\b|"
    # "Our remittance address has changed", "our lockbox has moved", "our new remit-to address".
    r"(?:our|the)\s+" + _REMIT_ADDRESS + r"\s+(?:" + _HAS_CHANGED + r"|(?:is|are)\s+changing)\b|"
    r"our\s+lock\s?box\s+" + _HAS_CHANGED + r"\b|"
    r"(?<!your )(?<!provide )\b(?:new|updated)\s+" + _REMIT_ADDRESS + r"\b|"
    r"(?:chang(?:e|ed|es)|update[ds]?)\s+(?:(?:of|in|to)\s+)?(?:our|the)\s+" + _REMIT_ADDRESS + r"\b|"
    r"change\s+of\s+" + _REMIT_ADDRESS + r"\b|"
    # "Our bank info on file is out of date", "our banking details, which differ from those you have on file".
    r"(?<!if )\bour\s+(?:current\s+)?" + _BANK_DETAILS + r"(?:\s+(?:(?:that\s+)?you\s+have\s+)?on\s+file)?\s+(?:is|are|was|were)\s+(?:now\s+)?"
    r"(?:out\s+of\s+date|outdated|wrong|incorrect|obsolete|no\s+longer\s+(?:valid|correct|active|current|in\s+use))\b|"
    r"(?<!if )\bour\s+" + _BANK_DETAILS + r"[^.\n]{0,20}?\b(?:differs?|(?:is|are)\s+different)\s+from\b|"
    # "The bank acct on the last invoice was wrong, pls use 009128837712".
    r"bank\s+(?:account|acct|details|info|information)\b[^.\n]{0,40}?\b(?:is|are|was|were)\s+(?:wrong|incorrect|out\s+of\s+date|outdated)\b"
    r"[^\n]{0,40}?\b(?:use|pay|send|remit)\b[^\n]{0,30}?" + _NUMBER + r"|"
    # "We are unable to receive checks due to an ongoing audit", "… I will send our ACH information".
    r"(?:unable\s+to|can\s*not|can'?t|not\s+able\s+to|no\s+longer\s+able\s+to)\s+(?:receive|accept|deposit|process)\s+(?:any\s+)?"
    r"(?:paper\s+)?(?:checks?|cheques?|payments?|funds)\b(?:[^.\n]{0,80}?\baudit\b|"
    r"[\s\S]{0,250}?\b(?:will|can|'ll)\s+(?:then\s+)?(?:send|provide|forward|share|e-?mail)\b[^.\n]{0,30}?\b" + _BANK_DETAILS + r")|"
    # "Our account is under review by the bank and we would like you to use a different account".
    r"our\s+(?:bank\s+)?account\s+is\s+(?:currently\s+|now\s+)?(?:under\s+(?:review|audit|investigation)|being\s+(?:audited|reviewed))\b"
    r"[\s\S]{0,160}?\b(?:an?\s+(?:different|new|alternat(?:e|ive))|another)\s+(?:bank\s+)?" + _ACCOUNT + r"|"
    # A factoring notice: "we have assigned our accounts receivable to Apex. All payments must be sent to Apex, Acct …".
    r"(?:assigned|sold|factored|transferred)\s+(?:all\s+(?:of\s+)?)?(?:its|our|their)\s+(?:[\w-]+\s+){0,2}?"
    r"(?:accounts?\s+receivables?|receivables?|invoices)\b[^.\n]{0,40}?\bto\b(?=[^\d*]{0,450}+[\d*])(?=[\s\S]{0,300}?\bpayments?\b)[\s\S]{0,400}?"
    r"\b(?:account|acct|routing|aba|iban)\b[^\n\d*]{0,12}" + _NUMBER
)

# To be paid somewhere else, said without "bank details" or "changed": each needs the account, the bank, the address or
# the payee to be the writer's own, and a word that says it is not the one they had before.
_FROM_NOW = r"(?:instead|this\s+time|going\s+forward|from\s+now\s+on|for\s+now|until\s+further\s+notice|this\s+(?:month|week)\s+only)"
_SHUT = (
    r"(?:(?:is|was|it's|has\s+been|will\s+be|got|being)\s+(?:now\s+|currently\s+)?(?:being\s+)?(?:closed|closing|frozen|suspended|"
    r"blocked|shut)|is\s+no\s+longer\s+(?:active|valid|open|in\s+use|good))"
)
# "The account you have for us", "the account we gave you". Not "the account you have with us": that is the reader's own.
_OURS_ON_FILE = (
    r"(?:(?:that\s+)?(?:you\s+have\s+(?:on\s+file\s+for\s+us|for\s+us|on\s+file(?!\s+with\s+us))|(?:we|i)\s+gave\s+you)|on\s+file\s+for\s+us)"
)
_KIN = r"(?:subsidiary|parent|sister|affiliated?|holding|partner)(?:\s+(?:company|firm|entity))?"
_OTHER_ACCOUNT = r"our\s+(?:operating|reserve|other|secondary|savings|personal|main|corporate|treasury|" + _KIN + r"(?:'s|')?)\s+(?:bank\s+)?" + _ACCOUNT
_CHECKS = r"(?:(?:all|your|our|any|the|future)\s+){0,2}(?:checks?|cheques?|payments?|remittances?)"
_MORE = r"(?:all|any)\s+(?:(?:future|further|upcoming|subsequent|later|other)\s+){1,2}"
_FACTOR = r"factoring\s+(?:company|partner|agent|house)"
_ELSEWHERE = (
    # "Hold off on the ACH to the account you have for us, that account is being closed this week".
    r"(?:the|that|our)\s+(?:bank\s+)?account\s+" + _OURS_ON_FILE + r"\b[^.\n]{0,60}?\b" + _SHUT + r"\b|"
    # "Please do not send any payment to our old account", "hold the wire to our current account".
    r"(?:hold|stop|pause|do\s+not|don't)\b[^.\n]{0,50}?\b(?:pay|payments?|transfers?|deposits?|wires?|ach|money|funds|anything)\b"
    r"[^.\n]{0,30}?\b(?:to|into)\s+our\s+(?:old|previous|prior|current|usual|existing|regular|former)\s+(?:bank\s+)?" + _ACCOUNT + r"|"
    # "Send this payment to our subsidiary's account instead", "has to go to our operating account this time", "please pay
    # our sister company for this one instead".
    r"(?:to|into)\s+" + _OTHER_ACCOUNT + r"[^.\n]{0,60}?\b" + _FROM_NOW + r"\b|"
    r"" + _FROM_NOW + r"\b[^.\n]{0,100}?\b(?:to|into)\s+" + _OTHER_ACCOUNT + r"|"
    r"(?:pay|payments?\s+to|remit\s+to)\s+our\s+" + _KIN + r"\b[^.\n]{0,60}?\b" + _FROM_NOW + r"\b|"
    # "Send all payments to our new banking partner", "our new bank is Lumen Trust", "we have a new banking partner. The
    # ACH form is attached". Not "our new bank holiday schedule" or "your new banking partner".
    r"(?:to|into)\s+our\s+new\s+bank(?:ing\s+partner)?\b(?!\s+(?:rec\w*|holiday|feed|statement|branch\w*))|"
    r"our\s+new\s+bank(?:ing\s+partner)?\s+(?:is|will\s+be)\b|"
    r"(?:have|has|got|using|with)\s+a\s+new\s+bank(?:ing\s+partner)?(?=\s*(?:[.,;:!(\n]|now\b|and\b|from\b|as\s+of\b)"
    r"[\s\S]{0,200}?\b(?:pay\w*|remit\w*|wire|ach|invoices?|routing|deposit\w*)\b)|"
    # "Remit this and all future invoices to: ...". Not "send this and all future invoices to ap@...": that is where the
    # invoices go, not the money.
    r"(?:remit|pay|wire|transfer)\s+(?:payment\s+(?:for|of|on)\s+)?(?:this|it)\s+(?:(?:invoice|payment|bill|one)\s+)?and\s+" + _MORE +
    r"(?:invoices?|payments?|bills?|remittances?)\s+(?:to|into)\b|"
    r"(?:send|make|direct)\s+this\s+(?:payment|remittance)\s+and\s+" + _MORE + r"(?:payments?|remittances?)\s+(?:to|into)\b|"
    r"(?:future|further|upcoming|subsequent)\s+(?:payments?|remittances?)\s+(?:(?:should\s+|must\s+|will\s+)?(?:now\s+)?go\s+)?(?:to|into)\b"
    r"[^\n]{0,160}?\b(?:routing|aba|account|acct|iban|sort\s+code|swift)\b[^\n\d*]{0,15}" + _NUMBER + r"|"
    # "Disregard the banking on the invoice", "use the bank details in the attached instead of the ones on the invoice",
    # "wire details are attached. Please treat the earlier sheet as void". Not "treat the earlier invoice as void".
    r"(?:disregard|ignore|discard|void|do\s+not\s+use|don't\s+use)\s+(?:the|our|any|all)\s+(?:(?:earlier|previous|old|prior|other)\s+)?"
    r"(?:" + _BANK_DETAILS + r"|banking)\s+(?:(?:(?:that|which)\s+)?(?:is|are|was|were)\s+)?(?:(?:printed|shown|listed|given|stated)\s+)?"
    r"(?:(?:on|in|at)\s+(?:the|our|that|this|your|any|last)\s+(?:\w+\s+){0,2}?(?:invoices?|bills?|statements?|pdf|sheet|letter|footer|foot|"
    r"bottom|form|contract|quote)\b|(?:on|in|at)\s+(?:invoice\s+)?(?=[\w-]{0,20}\d)[\w-]{3,40}|(?:that\s+)?(?:we|i)\s+(?:sent|gave)\b|you\s+have\b)|"
    r"(?:use|follow)\b[^.\n]{0,20}?\b" + _BANK_DETAILS + r"\b[^.\n]{0,60}?\b(?:instead\s+of|rather\s+than|and\s+not)\s+(?:the\s+)?"
    r"(?:ones?|those|account)\b|"
    r"(?:wire|wiring|ach|bank(?:ing)?|remittance|payment)\s+(?:details|instructions|information|info|form|sheet)\b[\s\S]{0,200}?"
    r"(?:\b(?:treat|consider)\s+(?:the|our|any|all)\s+(?:earlier|previous|old|prior|last)\s+(?:(?:wire|bank|ach|payment|remittance)\s+)?"
    r"(?:sheet|form|letter|instructions|details|page|ones?)\s+(?:as\s+)?(?:void|cancell?ed|null|superseded|obsolete)\b|"
    r"\bvoid\s+the\s+(?:earlier|previous|old|prior)\s+(?:sheet|form|letter|instructions|details|page|ones?)\b)|"
    r"" + _BANK_DETAILS + r"[^.\n]{0,40}?\b(?:replaces?|supersedes?)\s+(?:the\s+ones?|those|(?:the|our|all|any)\s+(?:earlier|previous|old|prior))\b|"
    # "Our mailing address for checks has changed", "send the check to our new address". Not a new office, or where to
    # ship: "our new address" on its own is no place to pay.
    r"(?:our|the)\s+(?:(?:mailing|postal|remit\w*)\s+)?address\s+for\s+" + _CHECKS + r"\s+(?:" + _HAS_CHANGED + r"|is\s+(?:now|changing|different))\b|"
    r"(?:send|mail|post|remit|make|address)\b[^.\n]{0,40}?\b(?:checks?|cheques?|payments?|remittances?)\b[^.\n]{0,40}?\bto\s+(?:our|this)\s+new\s+"
    r"(?:(?:mailing|postal)\s+)?(?:address|lock\s?box|p\.?\s?o\.?\s+box)\b|"
    r"(?<!your )\bnew\s+(?:(?:mailing|postal)\s+)?address\s+for\s+" + _CHECKS + r"\b|"
    # "Our factoring company has changed", "payments should go to Apex Factors from now on". Not "payments should now go
    # to Jamie for approval".
    r"(?:our\s+factor|(?:our|the|their)\s+" + _FACTOR + r")\s+(?:" + _HAS_CHANGED + r"|is\s+changing)\b|"
    r"(?:a|our)\s+new\s+" + _FACTOR + r"\b|"
    r"payments?\b[^.\n]{0,40}?\b(?:should|must|will|need\s+to|are\s+to)\s+(?:now\s+go\s+to\b(?![^.\n]{0,60}\bfor\s+(?:approval|review|sign))|"
    r"go\s+to\b(?![^.\n]{0,60}\bfor\s+(?:approval|review|sign))[^.\n]{0,60}?\b" + _FROM_NOW + r"\b)|"
    r"(?:make|send|direct)\b[^.\n]{0,30}?\bpayments?\s+to\b[^.\n]{0,60}?\binstead\s+of\s+(?:to\s+)?us\b"
)

# A new account's number, with its account or IBAN word right before it. Not the reader's own or a customer's.
_NEW_NUMBER = r"(?:[a-z]{2}\d{2}(?:\s?[a-z0-9]{4}){2}|" + _NUMBER + r")"
_AFTER_ACCOUNT_WORD = (
    r"(?<!your )(?<!customer )\b(?:account|acct|a/c|iban)(?:\s+(?:number|no\b\.?))?(?:\s+is)?\s{0,4}[:#=-]?\s{0,4}" + _NEW_NUMBER
)

# The sentence itself says that nothing changes: "into account 44100299, as before". For the wordings below only.
_AS_IT_WAS = r"(?![^.!?\n]{0,160}?\b(?:as\s+(?:before|usual|always)|same\s+as|unchanged|nothing\s+changes)\b)"

# Someone's own pay sent to another account: the payroll version of the same fraud. "My" only: "your direct deposit
# information has been updated" and "employees who want to change their direct deposit" are payroll's own notices, and
# "the direct deposit schedule" is no account.
_DEPOSIT = r"direct\s+deposit"
_DEPOSIT_DETAILS = r"(?:information|info|details|accounts?)"
_CHANGE_IT = r"(?:chang(?:e|ing)|updat(?:e|ing)|switch(?:ing)?|mov(?:e|ing)|amend(?:ing)?)"
_PAYROLL = (
    r"" + _CHANGE_IT + r"\s+my\s+(?:payroll\s+)?" + _DEPOSIT + r"\b(?!\s+(?:slips?|stubs?|receipts?|reports?|statements?)\b)|"
    r"" + _CHANGE_IT + r"\s+(?:the\s+(?:payroll\s+)?|payroll\s+)" + _DEPOSIT + r"\s+(?:" + _DEPOSIT_DETAILS + r"|to\s+the\s+following|for\s+me)\b"
    r"(?![^.\n]{0,40}\b(?:portal|website|self[- ]service|online)\b)|"
    r"my\s+(?:new|updated)\s+(?:payroll\s+)?" + _DEPOSIT + r"\s+" + _DEPOSIT_DETAILS + r"\b|"
    r"my\s+(?:payroll\s+)?" + _DEPOSIT + r"\s+" + _DEPOSIT_DETAILS + r"\s+" + _HAS_CHANGED + r"\b|"
    r"payroll\b[^.\n]{0,40}?\bmy\s+new\s+(?:(?:checking|savings|bank)\s+)?account\b|"
    # "Please change the account my paycheck goes to", "can you update where my salary is paid".
    r"" + _CHANGE_IT + r"\s+(?:(?:the|my)\s+)?(?:(?:bank\s+)?(?:account|bank)\s+(?:(?:that|which|where)\s+)?|where\s+)"
    r"my\s+(?:pay|salary|wages?|pay\s?(?:checks?|cheques?)|payroll|" + _DEPOSIT + r")\s+(?:goes|is|gets|should)\b|"
    # "I just got a new bank and need my pay to go there", "can my paycheck go to the new account", "stop my direct deposit
    # to the Chase account and send it to the attached one".
    r"my\s+(?:pay|salary|wages|pay\s?(?:checks?|cheques?)|" + _DEPOSIT + r")\b[^.\n]{0,40}?(?:"
    r"\b(?:go|goes|going|sent|deposited|paid|put)\s+(?:in(?:to)?\s+)?there\b|"
    r"\b(?:to|into)\b[^.\n]{0,40}?\b(?:(?:a|the|my)\s+(?:new|different|other|attached)\s+(?:bank|account|one)|another\s+account|the\s+account\s+"
    r"(?:on|in|below))\b)|"
    # "Could you put my pay in this account: 4410029981". The account has to be given: "pay my wages into this account
    # as usual" and "did you put my salary into this account?" give none, or ask about the one that was used.
    r"(?:(?<!did you )(?:put|send|pay|deposit)\s+my\s+(?:pay|salary|wages|pay\s?(?:checks?|cheques?))\s+(?:in|into|to)|"
    r"my\s+(?:pay|salary|wages|pay\s?(?:checks?|cheques?))\s+(?:paid|sent|deposited|put)\s+(?:in(?:to)?|to))"
    r"\s+(?:this|the\s+following)\s+(?:bank\s+)?account\b" + _AS_IT_WAS +
    r"(?=(?:[^.!?\n]{0,40}?[:#,(-])?\s{0,4}" + _NEW_NUMBER + r"|[\s\S]{0,150}?" + _AFTER_ACCOUNT_WORD + r")|"
    # "I closed my old bank account. Where should I send the new one for payroll?"
    r"my\s+(?:old|previous|current)\s+bank\s+account\b[^\n]{0,100}?\bpayroll\b"
)

# "Please send it to our new account: routing 0914..., account 5566...", "use the account below for this one": the numbers of a
# bank account beside it tell it from a customer's account or one in the ledger.
_ITS_NUMBERS = r"(?=[^\n]{0,120}(?:\d{7}|\*{4}\d{4}))"  # or hidden already: "account ****6640"
_THIS_ONE_INSTEAD = (
    r"(?:send|mail|direct|put|get|drop)\b[^.\n]{0,30}?\b(?:to|into)\s+(?:our|my|a|the)\s+(?:new|different|other)\s+account\b" + _ITS_NUMBERS + r"|"
    r"(?:pay|send|remit|wire|transfer|deposit)\b[^.\n]{0,60}?\b(?:to|into)\s+(?:this|the\s+following|the)\s+(?:bank\s+)?account\s+instead\b" + _ITS_NUMBERS + r"|"
    r"use\s+(?:this|the)\s+(?:following\s+)?(?:bank\s+)?account\s+(?:(?:below|here)\s+)?(?:for\s+this\s+(?:one|time)|this\s+time|instead)\b" + _ITS_NUMBERS
)

# A number that is a bank's: hidden already, or eight digits or more. Seven may be a ledger account.
_LONG_NUMBER = r"(?:[*xX•]{2,12}[\s-]?\d{3,6}|\d{8,17})"
# "Our account number is now 4410029981", "updated our account to ...", "the account for payments is now ...".
_NUMBER_NOW = (
    r"(?:(?<!gl )(?<!ledger )(?<!expense )(?<!your )(?<!customer )(?:account|acct)\s+for\s+(?:[\w&'.-]+\s+){0,3}?payments?\s+is\s+now\s+"
    r"|updated?\s+our\s+account\s+(?:number\s+)?to\s+|our\s+account\s+number\s+is\s+now\s+)" + _LONG_NUMBER
)
_BANK_WORD = r"(?:\bsort[\s-]?code\b|\brouting\b(?=\s{0,4}(?:number|no\b|code|[#:*•\d]|x{2}))|\biban\b)"
# The account on file said to be another now, without "bank details have changed".
_NOW_ANOTHER = (
    # "Our remittance details are different now". Not "are different for wires than for ACH".
    r"(?<!if )our\s+(?:remittance|remit[- ]to|bank(?:ing)?|payment|ach|wire)\s+(?:account\s+)?(?:details|information|info|instructions|account)\s+"
    r"(?:is|are)\s+(?:now\s+different|different\s+now)\b|"
    # "Switched our receivables to a new bank". The words after it say it is a bank or an account that is meant, not a
    # new account manager, account portal, account code or bank holiday calendar.
    r"(?:switch|mov|transferr)(?:ed|ing)\s+our\s+(?:receivables|accounts\s+receivable|collections|deposits|remittances|ach|payments)\s+"
    r"(?:over\s+)?to\s+(?:a\s+|an\s+)?(?:new|different|another)\s+"
    r"(?:bank(?:ing\s+partner)?|financial\s+institution|lender|lock\s?box|(?:bank\s+)?account)"
    r"(?=\s*(?:[.;:!,(\n–—]|-\s|$)|\s+(?:at|with|effective|as\s+of|from|starting|ending|number|no\b|today\b|and\s+(?:the\s+)?(?:new\s+)?details\b|"
    r"(?:this|last|next)\s+(?:week|month|quarter|year)\b|[#*•\d]|[x]{2}))|"
    r"(?:no\s+longer\s+(?:use|bank\s+(?:with|at))|stopped\s+(?:using|banking\s+with))\s+" + _BANK_NAME + r"\b"
    r"(?=[\s\S]{0,200}?\b(?:remit|pay|send|wire|transfer|deposit)\b[^\n]{0,60}?\b(?:account|acct|routing|iban)\b[^\n\d*]{0,12}" + _NUMBER + r")|"
    # "Amend the account you pay us into", only with the new account in the same sentence: a portal tip says the same.
    r"(?<!how to )(?<!no need to )(?<!n't need to )(?<!not need to )(?<!n't have to )(?:amend|change|update|switch|replace)\s+the\s+(?:bank\s+)?account\s+(?:that\s+)?you\s+(?:currently\s+)?"
    r"(?:pay\s+us\s+(?:in)?to|(?:send|remit)\s+(?:our\s+(?:money|payments?)|payments?\s+to\s+us)\s+to)\b"
    + _AS_IT_WAS + r"(?=[^.!?\n]{0,100}?" + _AFTER_ACCOUNT_WORD + r")|"
    r"our\s+(?:bank\s+account\s+number\s+is\s+now\s+" + _LONG_NUMBER + r"|account\s+number\s+is\s+now\s+[a-z]{2}\d{2}(?:\s?[a-z0-9]{4}){2})|"
    # A customer's own number is said these ways too, so a sort code, routing number or IBAN has to stand in the sentence.
    + _NUMBER_NOW + r"(?=[^.!?\n]{0,100}?" + _BANK_WORD + r")|"
    + _BANK_WORD + r"[^.!?\n]{0,100}?" + _NUMBER_NOW + r"|"
    r"(?:bank(?:ing)?|remittance)\s+(?:account|details|information|info)\s+(?:printed\s+|shown\s+)?(?:on|in)\s+(?:the|our|that|this)\s+"
    r"(?:invoice|bill|pdf)\s+(?:is|are)\s+(?:old|out\s+of\s+date|outdated|wrong|incorrect)\b"
)

# Every phrasing starts a word, so the leading "\b(?=[a-z])" lets the many alternatives be tried only there:
# three times quicker on a long email than trying each of them at every character. None repeats that "\b", and the
# pattern is for text in lower case (``_BankChangePattern``): so one glance at the next letter rules most of them out,
# three times quicker again.
PAYMENT_CHANGE_RE = when_used(
    r"\b(?=[a-z])(new\s+(?:bank(?:ing)?|routing|account|wire)\s+instruct|"
    r"updated\s+(?:bank(?:ing)?|wire|account|payment)\s+instruct|"
    # "Change of bank details", "changes to our banking information", "notice of change of bank."
    # Not "changes to your bank account fees": a change to the reader's own account is not a payee's change.
    r"(?<!not a )(?<!not )\bchange[ds]?\s+(?:in|of|to)\s+(?:(?:our|the|my|its|their)\s+)?"
    r"(?:" + _BANK_DETAILS + r"|bank(?:ing|s)?(?=\s*(?:[.,;:!?)]|\n|$)))|"
    # "Our bank account has changed", "bank details were updated", "our bank is changing".
    # "The wire instructions for tomorrow's closing have been revised".
    r"(?:" + _BANK_DETAILS + r"|our\s+(?:(?:legal\s+|company\s+)?(?:name|address)\s+and\s+)?bank(?:ing|s)?)\s+(?:for\s+(?:[\w']+\s+){1,3}?(?:closings?|settlements?|escrow|transactions?|purchase|sale|deal|payments?|wires?|transfers?|invoices?|orders?)\s+)?(?:has|have|had|was|were|is|are)\s+"
    r"(?:(?:now|just|recently|also|all|since)\s+)?(?:been\s+)?" + _CHANGED + r"\b|"
    # "Our bank account change", "their bank details changed" (not "have your bank details changed?" or an
    # auditor's "the log of bank account changes": the details must be the writer's or the payee's own).
    r"(?:our|my|its|their)\s+(?:new\s+)?(?:" + _BANK_DETAILS + r"|(?:payment|remittance)\s+(?:details|information|info))"
    r"\s+change[ds]?\b|"
    # "New bank details", "updated ACH information", "new routing number". Not "send us your updated bank details"
    # or "please provide updated bank information": those ask for the reader's details, not a payee's change.
    r"(?<!your )(?<!provide )\b(?:new|updated|revised|changed|different|amended)\s+(?:" + _BANK + r"\s+(?:account\s+)?"
    r"(?:details|information|info|instructions|numbers?|data)|routing\s+numbers?|(?:payment|remittance)\s+instructions)|"
    # "We have a new bank account", "our new account details".
    r"(?:a|our)\s+new\s+bank(?:ing)?\s+account\b|our\s+new\s+(?:bank\s+)?account\s+(?:details|information|info|number)|"
    # "Update the bank account on file", "update your records with our payment information".
    r"update\s+(?:(?:your|the)\s+(?:records?|files?|vendor\s+(?:file|master|records?))\s+(?:with|to)\s+)?"
    r"(?:(?:our|the|its|their)\s+)?(?:new\s+)?" + _BANK_DETAILS + r"|"
    # "Please change our bank details to the following", "amend the bank account on file", "update the IBAN to…",
    # "we have updated our banking information" (not the reader's own: "change your bank details in the portal").
    r"(?:change|amend|modify|correct|replace)\s+(?:our|the|its|their)\s+(?:new\s+)?" + _BANK_DETAILS + r"|"
    r"(?:updated|amended|modified|replaced)\s+(?:our|its|their)\s+(?:new\s+)?" + _BANK_DETAILS + r"|"
    r"(?<!your )\b(?:new|updated|revised|changed|different)\s+(?:iban|swift|bic|sort\s+code)\b|"
    r"(?:update|change|amend)\s+(?:our|the|its|their)\s+(?:iban|swift|bic|sort\s+code)\b|"
    # "Payments should now be made to the account below", "all future payments must be sent to our account at…".
    # Not an invoice's own "payment should be made to the account below": that is how to pay it, not a change.
    r"(?:(?:all\s+)?(?:future|further|upcoming)\s+payments?\s+(?:should|must|will|are\s+to|need\s+to)\s+(?:now\s+)?be|"
    r"payments?\s+(?:should|must|will|are\s+to|need\s+to)\s+(?:now|henceforth|from\s+now\s+on|going\s+forward)\s+be)\s+"
    r"(?:made|sent|remitted|wired|paid|transferred|directed)\s+(?:to|into)\s+(?:the|our|this)\s+"
    r"(?:new\s+|following\s+|updated\s+)?(?:bank\s+)?account\b|"
    # "Please pay invoice 5521 to the new account", "send this payment to a different account" (not "send the W-9 to
    # the new account manager").
    r"(?:pay|paid|paying|payments?|remit\w*|wire[ds]?|wiring|transfer\w*|deposit\w*|funds)\b[^.\n]{0,60}?"
    r"\b(?:to|into)\s+(?:the|our|this|a|an|their|his|her|its)\s+(?:new|different|updated|alternate|alternative)\s+(?:bank\s+|beneficiary\s+)?account\b(?!\s+(?:managers?|reps?|representatives?|executives?|team)\b)|"
    # "Our usual bank account is on hold", "our previous account can no longer receive payments". Not a credit
    # notice's "the current account is on hold until the balance is paid": that account is the customer's.
    r"(?:our|the)\s+(?:usual|previous|old|current|existing)\s+(?:bank|beneficiary)\s+account\s+is\s+(?:now\s+)?(?:on\s+hold|closed|"
    r"frozen|no\s+longer\s+(?:active|in\s+use|valid))\b|"
    r"(?:our|the)\s+(?:usual|previous|old|current|existing)\s+(?:bank\s+|beneficiary\s+)?account\s+"
    r"(?:can\s*no\s+longer|cannot|can'?t)\s+(?:receive|accept)\s+(?:any\s+)?(?:payments?|funds)\b|"
    # "Please use the new account for all future payments", "use account ****9981 for all payments going forward".
    r"(?:use|pay|remit|wire|transfer|deposit)\b[^.\n]{0,30}?\b(?:new|different|other|following|bank)\s+account\s+"
    r"for\s+(?:all|any|future|upcoming|further)\b[^.\n]{0,25}?\bpayments?\b|"
    # The number must look like a bank account, masked ("****9981") or seven digits or more: "use account 6150
    # for all software payments going forward" is a ledger account.
    r"(?:use|pay|remit|wire|transfer|deposit)\b[^.\n]{0,30}?\b(?:account|acct\.?)\s*(?:number|no\.?|#)?\s*[:#]?\s*"
    r"(?:[*xX•]{2,12}[\s-]?\d{2,6}|\d{7,17})\b[^.\n]{0,50}?\b(?:for\s+(?:all|any|future|upcoming|further)\b[^.\n]{0,25}?\bpayments?\b|"
    r"going\s+forward|from\s+now\s+on|effective\s+immediately)|"
    # "Please use the following account for the next payment" (but not "the following account for coding").
    r"please\s+use\s+(?:the\s+)?following\s+(?:bank(?:ing)?\b|routing\b|(?:account|details)\b"
    r"(?=[^.\n]{0,60}\b(?:pay\w*|remit\w*|wir(?:e|ing)|ach|routing|bank\w*|transfer\w*|deposit\w*|iban|swift)\b))|"
    # "Please use the details below for future payments" (not an invoice's "use the details below to pay this invoice").
    r"please\s+use\s+(?:the\s+)?(?:(?:bank(?:ing)?|account|payment)\s+)?details\s+below\b"
    # Only with change wording: "use the bank details below for all payments" is a normal invoice footer.
    r"(?=[^.\n]{0,40}\b(?:(?:future|upcoming|further)\s+(?:payments?|remittances?)|going\s+forward|from\s+now\s+on|"
    r"new\s+(?:bank|account)\w*)\b)|"
    # "We are now banking with Wells Fargo", "we switched our bank account over to…", "we moved our account to
    # Chase Bank" (but not "we have moved our accounts to Xero", which is accounting software).
    r"(?:now|currently)\s+bank(?:ing|s)?\s+with\b|"
    r"(?:moved|switched|transferred|moving|switching|transferring)\s+our\s+(?:bank(?:ing)?\s+accounts?\s+(?:over\s+)?to\b|"
    r"banking\s+(?:over\s+)?to\b|"
    r"accounts?\s+(?:over\s+)?to\s+(?:a\s+(?:new|different)\s+bank|bank\s+of\s+\w+|(?!the\s)(?:[\w&'-]+\s+){1,2}bank)\b)|"
    r"do\s+not\s+use\s+(?:the\s+)?previous\s+account|"
    r"(?<!not )\b(?:changed|switched|moved|changing|switching|moving)\s+"
    r"(?:our\s+bank(?:s|ing\s+partner)?|banks|to\s+a\s+new\s+bank)\b|"
    # "Kindly remit to the account below".
    r"(?:remit|send|pay|wire|transfer|make)\w*\s+(?:all\s+|any\s+|future\s+|the\s+)*(?:payments?\s+|funds\s+)?"
    r"(?:to|into)\s+(?:the|our)\s+(?:bank\s+)?account\s+(?:below|listed\s+below|shown\s+below|details\s+below|as\s+follows)\b|"
    # The same in Spanish, French, German and Portuguese (read without accents, see normalize_text).
    r"(?:datos|cuenta|informacion|coordenadas)\s+bancari[oa]s?\b" + _GAP + r"\b(?:ha|han)\s+(?:sido\s+)?"
    r"(?:cambiad|actualizad|modificad)[oa]s?\b|"
    r"nuev[oa]s?\s+(?:datos|cuenta|informacion)\s+bancari[oa]s?\b|cambio\s+de\s+(?:(?:cuenta|datos)\s+bancari[oa]s?|banco)\b|"
    # "Hemos cambiado de banco", "nous avons changé de banque", "wir haben die Bank gewechselt".
    r"(?:(?:hemos|han|ha)\s+)?cambiado\s+de\s+(?:banco|cuenta\s+bancaria)\b|"
    r"(?<!pas )\bchange\s+de\s+(?:banque|compte\s+bancaire|rib)\b|"
    r"(?:bank|bankverbindung|konto|kontoverbindung)\s+gewechselt\b|"
    r"(?:coordonnees|informations|donnees|references)\s+bancaires\b" + _GAP + r"\b(?:ont|a)\s+(?:ete\s+)?"
    r"(?:change|modifie|mis\s+a\s+jour|mise\s+a\s+jour)e?s?\b|"
    r"nouve(?:au|l|lle|lles|aux)\s+(?:rib|iban|compte\s+bancaire|coordonnees\s+bancaires)\b|"
    r"changement\s+de\s+(?:coordonnees\s+bancaires|rib|compte\s+bancaire|banque)\b|"
    r"(?:rib|compte\s+bancaire|banque)\s+a\s+change\b|"
    r"(?:bankverbindung|bankdaten|kontodaten|kontoverbindung|bankkonto)\b" + _GAP +
    r"\b(?:(?:hat|haben)\s+sich\s+ge(?:a|ae)ndert|(?:wurde|wurden|ist|sind)\s+(?:ge(?:a|ae)ndert|aktualisiert))\b|"
    r"neue[nrs]?\s+(?:bankverbindung|bankdaten|kontodaten|kontoverbindung|bankkonto|iban)\b|"
    r"(?:a|ae)nderung\s+(?:der|unserer|ihrer)\s+(?:bankverbindung|bankdaten|kontodaten|kontoverbindung)\b|"
    r"(?:uberweisen|uberweisung|zahlen|zahlung\w*)\b[^.\n]{0,40}\b(?:auf|an)\s+(?:das|unser)\s+neue[sn]?\s+konto\b|"
    r"(?:dados|conta|informacoes)\s+bancari[oa]s?\s+(?:(?:foram|foi)\s+)?"
    r"(?:alterad[oa]s?|atualizad[oa]s?|modificad[oa]s?|mudaram|mudou)\b|"
    r"nov[oa]s?\s+(?:dados|conta|informacoes)\s+bancari[oa]s?\b|"
    r"(?:alteracao|mudanca|troca)\s+(?:de|dos|nos|da)\s+(?:dados|conta)\s+bancari|" + _THIS_ONE_INSTEAD + r"|" + _REDIRECT + r"|" + _ELSEWHERE + r"|" + _NOW_ANOTHER + r"|" + _PAYROLL + r")"
)

# A change the sentence says is not happening: "there is no change to our bank details", "we have not made any
# changes to our bank details", "keine Änderung unserer Bankverbindung", "aucun changement de RIB", "no hay cambio
# de cuenta bancaria", "sem alteração de dados bancários". Read up to two filler words back, within the clause.
_NEGATION_BEFORE_RE = when_used(
    r"(?:^|[^\w'])(?:no|not|never|without|nor|\w+n't|keine?[nrms]?|nicht|ohne|aucune?|sans|pas\s+de|ni|sin|"
    r"ningun[oa]?|nunca|nao|sem|nenhum[oa]?)"
    r"(?:\s+(?:any|recent|further|other|such|planned|the|a|an|been|made|have|had|has|be|is|are|was|were|there|"
    r"hay|ha|habido|houve|es|gibt)){0,2}\s+$",
    re.IGNORECASE,
)


def _negated(text: str, start: int) -> bool:
    head = text[max(0, start - 60) : start]
    stop = max(head.rfind(mark) for mark in ".,;:!?()\n")
    return bool(_NEGATION_BEFORE_RE.search(head[stop + 1 :]))


# "A new bank account" on its own: what comes just before it says whether anyone is asked to pay it.
_NEW_ACCOUNT_RE = when_used(r"(?:a|our)\s+new\s+bank(?:ing)?\s+account", re.IGNORECASE)
_PLANNED_BEFORE_RE = when_used(r"\b(?:open(?:ing)?|set(?:ting)?\s+up|need|apply(?:ing)?\s+for)\s+(?:up\s+)?$", re.IGNORECASE)
_OPENED_BEFORE_RE = when_used(r"\bopened\s+(?:up\s+)?$", re.IGNORECASE)
# Money to send, an account number, or details to come: then a new account is where someone wants to be paid.
_PAY_THERE_RE = when_used(
    r"\b(?:pay|remit|send|wire|transfer|deposit|direct|make|use)\b[^.\n]{0,60}?\b(?:payments?|funds|money|invoices?|balance|remittances?|"
    r"(?:to|into)\s+(?:it|this|that|(?:the|our|this)\s+(?:new\s+)?(?:bank\s+)?account))\b|"
    r"\b(?:future|upcoming|further|all)\s+payments?\b|"
    r"\b(?:details|information|info|numbers?)\s+(?:(?:are|is|will)\s+)?(?:to\s+follow|follow|below|attached|as\s+follows)\b|"
    r"\b(?:i|we)(?:\s+will|\s+can|'ll)\s+(?:send|share|provide|forward)\b[^.\n]{0,30}?\b(?:details|information|info|numbers?)\b|"
    r"\b(?:account|acct|routing|aba|iban|sort\s+code)\b[^\n\d*]{0,12}" + _NUMBER,
    re.IGNORECASE,
)


@lru_cache(maxsize=8)
def pays_there(text: str) -> bool:
    """Whether the text asks for money, gives an account number or promises details. One check asks several times."""
    return bool(_PAY_THERE_RE.search(text))


def account_only_opened(text: str, match: re.Match[str]) -> bool:
    """The match says only that a new bank account was opened ("we opened a new bank account at Truist for the Dayton
    entity"), with nothing to pay and no account number. From someone the user hears from that is news, not a request;
    from a stranger it is how a diverted payment starts."""
    before = text[max(0, match.start() - 20) : match.start()]
    return bool(_NEW_ACCOUNT_RE.fullmatch(match.group(0)) and _OPENED_BEFORE_RE.search(before)) and not pays_there(text)


# "Do you have a new bank account?", "whether you now have new bank details": a customer asks about the reader's own
# account. Not "do you have our new bank details?", nor "you have the new bank account details we sent": the sender's.
_ASKED_OF_YOU_RE = when_used(
    r"\b(?:do|did|have|are|whether|if)\s+you\s+(?:(?:now|just|recently|actually|also|guys)\s+){0,2}"
    r"(?:have|got|open(?:ed)?|us(?:e|ing)|set\s+up|(?:switch|mov|chang)(?:ed?|ing)?\s+to)\s+(?:now\s+|got\s+|any\s+){0,2}$",
    re.IGNORECASE,
)
_WRITERS_OWN_RE = when_used(r"\b(?:our|my)\b", re.IGNORECASE)


def _asked_of_you(text: str, match: re.Match[str]) -> bool:
    before = text[max(0, match.start() - 60) : match.start()]
    return bool(_ASKED_OF_YOU_RE.search(before)) and not _WRITERS_OWN_RE.search(match.group(0))


# "If your bank account has changed, bring the form to HR": the reader's own account, and only if it has.
_IF_YOURS_RE = when_used(r"\b(?:if|whether)\s+(?:any\s+of\s+)?your\s+(?:own\s+)?$", re.IGNORECASE)


def _if_yours(text: str, match: re.Match[str]) -> bool:
    return bool(_IF_YOURS_RE.search(text[max(0, match.start() - 30) : match.start()]))


class _BankChangePattern:
    """``PAYMENT_CHANGE_RE``: the bank-change wording, less a change the sentence says is not happening, a new account
    someone only plans to open ("we need to open a new bank account for the Dayton entity") and a customer's question
    whether the reader has one ("do you have a new bank account?").

    It is used like a compiled pattern (``search``, ``finditer``, ``pattern``), in any case; what a match holds is in
    lower case, in the same places.
    """

    def __init__(self, compiled: re.Pattern[str]):
        self.compiled = compiled
        self.pattern = compiled.pattern
        # One check reads the same words several times (the sender's own, with the thread, with the files).
        self._found = lru_cache(maxsize=8)(lambda text: tuple(self._read(text)))

    def finditer(self, text: str):
        return iter(self._found(text))

    def _read(self, text: str):
        low = text.lower()
        if len(low) != len(text):  # a letter that two make in lower case would move all that follows
            low = "".join(char.lower() if len(char.lower()) == 1 else char for char in text)
        for match in self.compiled.finditer(low):
            if _negated(text, match.start()) or _asked_of_you(text, match) or _if_yours(text, match):
                continue
            planned = _PLANNED_BEFORE_RE.search(text[max(0, match.start() - 20) : match.start()])
            if planned and _NEW_ACCOUNT_RE.fullmatch(match.group(0)) and not pays_there(text):
                continue
            yield match

    def search(self, text: str) -> re.Match[str] | None:
        return next(iter(self._found(text)), None)


PAYMENT_CHANGE_RE = _BankChangePattern(PAYMENT_CHANGE_RE)

NEWSLETTER_RE = when_used(
    r"(unsubscribe|view\s+in\s+browser|you\s+are\s+receiving\s+this|"
    r"weekly\s+roundup|this\s+week\s+in|newsletter)",
    re.IGNORECASE,
)

REPLY_RE = when_used(
    r"(\b(?:can|could|would)\s+you\b(?:[^.?!\n]|\.(?=\d)){0,120}\?|"
    r"\bplease\s+(?:confirm|advise|reply|respond|get\s+back\s+to\s+me)\b|"
    r"\blet\s+me\s+know\s+(?:by|before|whether|when\s+you|what\s+you|if\s+you\s+(?:can|could|are|agree))\b|"
    r"\blet\s+(?:me|us)\s+know\s+(?:which|who|where|how\s+(?:much|many)|when\s+(?:the|it|this|that|we)|the\s+(?!moment|minute|second|instant))\b|"
    r"\bwhat\s+do\s+you\s+think\b|\byour\s+thoughts\?|\bany\s+update\s+on\b|"
    r"\bwaiting\s+(?:on|for)\s+your\b|\bquick\s+question\b|\bare\s+you\s+(?:available|free|able)\b)",
    re.IGNORECASE,
)

APPROVAL_RE = when_used(
    r"(\bplease\s+sign\b(?!\s*(?:in|up|out|into|on\s+to|onto)\b)|"
    r"^\W{0,200}(?:is\s+it\s+)?ok(?:ay)?\s+(?:with\s+you\s+)?(?:if\s+(?:i|we)|to)\s+\w+(?:(?!\bor\b)[^.!?\n]){0,80}\?|\bneeds?\s+(?:an?\s+|your\s+)?(?:second|2nd|final|other)\s+approv(?:al|er)\b|"
    r"\bsign[- ]?off\s+on\b|\byour\s+sign[- ]?off\b|\bneed\s+(?:your\s+)?sign[- ]?off\b|"
    r"\b(?:sign|approve)\s+(?:the|this|attached)\s+(?:po|invoice|contract|agreement|request|document|form|quote)\b)",
    re.IGNORECASE | re.MULTILINE,
)

MEETING_SUBJECT_RE = when_used(
    r"^\s*(?:(?:re|fw|fwd):\s*)?(?:(?:updated\s+)?invitation|accepted|declined|tentative(?:ly\s+accepted)?|canceled|cancelled)\s*:",
    re.IGNORECASE,
)

MEETING_RE = when_used(
    r"\breschedul\w*\s+(?:the\s+|our\s+|this\s+|my\s+|a\s+)?(?:\w+\s+)?(?:meeting|call|sync|1:1|one-on-one|interview|catch[- ]?up|review)\b",
    re.IGNORECASE,
)

AUTOMATED_SENDERS = (
    "no-reply",
    "noreply",
    "donotreply",
    "do-not-reply",
    "notifications@",
    "notification@",
    "alerts@",
    "notify@",
    "mailer-daemon",
)

SYSTEM_ALERTS = (
    "password reset",
    "verification code",
    "your order has shipped",
    "sign-in attempt",
    "security alert",
    "unusual sign-in activity",
    "new sign-in",
)

# Words of a tax form that everyday mail uses too ("before the W-2s go out", "we need your W-9"): they make a tax document
# only beside something else that says so, or in a file's name.
_WEAK_TAX = {"irs", "w-2", "w-9"}
_TAX_SIGN = when_used(
    r"\btaxpayer\b|\bidentification\s+number\b|\bwage\s+and\s+tax\b|\bwithh(?:o|e)ld(?:ing)?\b|\bpenalt(?:y|ies)\b|\blevy\b|\binternal\s+revenue\b|\bform\s+w-?[29]\b|"
    r"\btax\s+(?:returns?|periods?|years?|due|notices?|forms?|deposits?|liabilit(?:y|ies)|filings?)\b|\bcp\s?\d{2,4}\b|"
    r"\b(?:notice|letter)\b[^.\n]{0,30}\birs\b|\birs\b[^.\n]{0,30}\b(?:notice|letter|audit|agent|payment)\b|\b(?:attached|enclosed)\b[^.\n]{0,40}\bw-?[29]\b",
    re.IGNORECASE,
)
# What a bank reconciliation is spoken of with, beside "bank rec" on its own.
_REC_SIGN = when_used(r"\b(?:reconcil\w+|unreconciled|outstanding|deposits?\s+in\s+transit|attached|enclosed|finish\w*|cleared)\b", re.IGNORECASE)
# "Auto Pay date" is no payroll's pay date.
_AUTO_PAY_DATE = when_used(r"\bauto(?:matic)?[\s-]?pay\s+date\b", re.IGNORECASE)
# A bank asks what to do with a check or a debit that doesn't match: it needs an answer the same day.
POSITIVE_PAY_RE = when_used(
    r"\bpositive\s+pay\b(?:[^.\n]|\.(?=\d)){0,100}\b(?:exceptions?|decision|review|did\s+not\s+match|unmatched)\b|"
    r"\b(?:exceptions?|review|decide|did\s+not\s+match)\b(?:[^.\n]|\.(?=\d)){0,60}\bpositive\s+pay\b",
    re.IGNORECASE,
)
_NO_EXCEPTIONS = when_used(r"\b(?:no|0|zero|without)\s+(?:new\s+|open\s+)?(?:positive\s+pay\s+)?(?:exceptions?|items?)\b", re.IGNORECASE)

# An invoice from a German, French, Spanish, Italian or Dutch supplier (``extract.in_english`` reads its fields).
FOREIGN_INVOICES = ("rechnung", "facture", "factura", "fattura", "factuur")

BANKS = ("chase.com", "bankofamerica.com", "wellsfargo.com", "pnc.com", "usbank.com", "bofa.com")

# How an invoice says it can be paid ("by ACH payment or wire transfer"). Beside an invoice they ask for no wire.
PAYMENT_METHODS = ("wire transfer", "ach payment", "beneficiary bank")

# What only a bank's statement says; "bank details" stand at the foot of any vendor's.
_BANKS_OWN = when_used(
    r"\b(?:ending|beginning|opening|closing)\s+balance\b|\bstatement\s+period\b|\bbank\s+(?:account\s+)?statements?\b|"
    r"\b(?:checking|savings|business\s+checking)\b|\bdeposits\s+and\s+(?:withdrawals|credits)\b",
    re.IGNORECASE,
)
# What a vendor's statement of the invoices still open with them says.
_VENDORS_OWN = when_used(
    r"\bpast[\s-]due\b|\bstatement\s+of\s+account\b|\b(?:open|outstanding|unpaid)\s+invoices?\b|\bplease\s+remit\b|"
    r"\baging\b|\b(?:0|1)\s*-\s*30\b|\b31\s*-\s*60\b",
    re.IGNORECASE,
)
# The heading of a list of invoices ("Invoice No | Date | Job | Amount"): a bank prints no invoice numbers.
_LISTS_BY_NUMBER = when_used(
    r"^(?=[^\n]*\binvoice\s*(?:no\b|number\b|#))(?=[^\n]*\bdate\b)(?=[^\n]*\b(?:amount|balance)\b)", re.IGNORECASE | re.MULTILINE
)
# "Statement date" stands on a phone or power bill.
_STATEMENT = when_used(r"\b(?:statement|stmt)s?\b(?!\s+date)", re.IGNORECASE)
_ACCOUNT_STATEMENT = when_used(r"\b(?:statement\s+of\s+(?:your\s+)?account|account\s+statement)\b", re.IGNORECASE)
_LISTS_BILLS = when_used(r"\binvoices?\b|\binv\b|\bpast[\s-]due\b|\baging\b|\b31\s*-\s*60\b", re.IGNORECASE)
# Statements that are reports: "Income_Statement_Nov.xlsx", "statement of cash flows", "statement of work".
_REPORT_STATEMENT = when_used(
    r"\b(?:income|financial|cash\s*flow|p\s?&\s?l|profit\s+and\s+loss)s?\s+statements?\b|\bstatements?\s+of\s+(?:cash|operations|income|work|"
    r"earnings|financial|changes)\b|\b(?:employer|physician|provider|witness|claimant|insured|applicant)(?:'?s)?[\s_]+statements?\b|\bstatements?\s+of\s+(?:claim|facts|disability|compliance|health)\b",
    re.IGNORECASE,
)
_MILEAGE_TO_PAY = when_used(r"\b(?:reimburs\w*|expenses?|receipts?|trips?|drove|driven|miles|(?:my|his|her|our)\s+mileage|mileage\s+(?:log|sheet|report|claim|form|rate|is\s+attached))\b|\$\s?\d|\b\d[\d,.]{0,12}\s{0,3}mi\b", re.IGNORECASE)

AUTO_REPLY_RE = when_used(r"^\s*(?:\[[^\]\n]{1,30}\]\s*)?(?:automatic\s+reply|auto(?:mated)?[\s-]?(?:reply|response)|out\s+of\s+(?:the\s+)?office)\b", re.IGNORECASE)
# A vendor's receipt for a payment already made.
PAID_RE = when_used(
    r"\bwe(?:'ve|\s+have)?\s+received\s+your\s+(?:recent\s+)?payment\b|\bthank\s+you\s+for\s+your\s+(?:recent\s+)?payment\b|"
    r"\byour\s+payment\b[^.\n]{0,60}?\b(?:has\s+been|was)\s+(?:received|processed|posted|applied)\b|"
    r"\bpayment\s+(?:received|receipt|confirmation)\b",
    re.IGNORECASE,
)
# A payment on its way to the reader ("Kessler Hardware sent you a payment"), not theirs to the sender ("if your payment is
# on its way, please disregard this notice").
PAID_TO_US_RE = when_used(
    r"\bsent\s+you\s+(?:a|the|another)\s+payment\b|\bpaid\s+you\b|\b(?<!your )payment\b(?:[^.?!\n]|\.(?=\d)){0,60}?\b(?:is|are)\s+on\s+(?:its|the)\s+way\s+to\s+you\b",
    re.IGNORECASE,
)
# What an email that brings a bill says of it, or how it sends one.
_BILLS_RE = when_used(
    r"\b(?:amount|balance|total|payment)\s+(?:now\s+)?(?:due|payable|owing)\b|\bdue\s+(?:date|on|by|upon|in|\d|january|february|march|april|may|june|july|"
    r"august|september|october|november|december)|\bpast\s+due\b|\bremit\s+to\b|\bbill\s+to\b|\bpayment\s+terms\b|\bnet\s+\d\d\b|\bpay\s+by\b",
    re.IGNORECASE,
)
_SENDS_INVOICE_RE = when_used(
    r"\b(?:your|our|new|the|this|an?)\s+(?:[\w&'.-]+\s+){0,3}?(?:invoice|bill)\s+(?:is|are|for|from|has|was|ready|attached|enclosed|available|below|dated)\b|"
    r"\b(?:view|see|pay|download|open)\s+(?:your\s+|the\s+|this\s+)?(?:invoice|bill)\b|\binvoice\s+(?:from|attached|enclosed|ready)\b|"
    r"\b(?:here\s+is|here's|find|sending|resending|submit\w*|send\s+you)\b[^.\n]{0,30}\binvoices?\b",
    re.IGNORECASE,
)


# "Invoice INV-7", "invoices 101 and 102": a short number is one here too, beside the word itself.
_NAMED_INVOICE_RE = when_used(r"\b(?:invoices?|inv|bill)\b\W{0,3}(?:(?:no|number|num)\b\W{0,3})?[a-z]{0,6}[-/]?\d", re.IGNORECASE)


# "We will invoice on delivery", "Invoice to: ap@ours.com" on a purchase order, "please send the invoice".
_NO_INVOICE_YET_RE = when_used(
    r"\b(?:will|shall|can|may|to|then)\s+(?:be\s+)?invoiced?\b(?!\s+(?:number|no\b|#|\w*\d))|\binvoices?\s+to\s*:|\binvoice\s+will\s+follow\b|"
    r"\binvoices?\s+(?:will|shall|are\s+to|may)\s+be\s+(?:rendered|issued|submitted|billed|sent|presented|prepared)\b|\bsend\s+(?:us\s+|me\s+)?(?:the|your|an|all)\s+invoices?\b",
    re.IGNORECASE,
)
_INVOICE_WORDS_RE = when_used(r"\b(?:invoices?|rechnung|factur[ea]|factuur|fattura|bill|amount\s+due|remit\s+to|payment\s+terms|net\s+\d\d)\b", re.IGNORECASE)


def brings_an_invoice(subject: str, body: str) -> bool:
    """Whether an email's own words bring an invoice, beside words of another kind (a contract's "Net 30 terms", a
    purchase order's "Invoice to:"): they number it, say it is here, or give an amount and when it is due."""
    from controller_inbox.extract import INVOICE_BARE_RE, INVOICE_RE, in_english, prints_a_sum

    own = _NO_INVOICE_YET_RE.sub(" ", in_english(f"{normalize_text(subject)}\n{own_words(normalize_text(body))}"))
    if INVOICE_RE.search(own) or INVOICE_BARE_RE.search(own) or _NAMED_INVOICE_RE.search(own) or _SENDS_INVOICE_RE.search(own):
        return True
    return bool(_BILLS_RE.search(own) and prints_a_sum(own))


def only_mentions_an_invoice(subject: str, body: str, *, colleague: bool = False, own_file: bool = False) -> bool:
    """Whether an email with "invoice" in it brings none to enter: an automatic reply, a newsletter, a vendor's thanks
    for a payment, a colleague writing about one ("can you hold invoice 88213?"), or a note that names no number, no
    amount and nothing due ("all invoices must be entered by December 29"). ``colleague``: it came from the user's own
    company, and isn't a forward. ``own_file``: it has files, which say for themselves what they are."""
    from controller_inbox.extract import ATTACHMENT_MENTION_RE, INVOICE_BARE_RE, INVOICE_RE, in_english, prints_a_sum

    subject, body = normalize_text(subject), normalize_text(body)
    own = in_english(f"{subject}\n{own_words(body)}")
    number = INVOICE_RE.search(own) or INVOICE_BARE_RE.search(own) or _NAMED_INVOICE_RE.search(own)
    amount = prints_a_sum(own)
    billed = _BILLS_RE.search(own) or mail_words.charge_failed(subject, own) or mail_words.SUM_DUE.search(own) or mail_words.SUM_TO_PAY.search(own) or mail_words.asks_to_be_paid(own) or mail_words.writes_out_a_bill(own) or mail_words.owes_by_a_day(own)
    if AUTO_REPLY_RE.search(subject):
        return True
    if NEWSLETTER_RE.search(f"{subject}\n{body}") and not mail_words.owes_by_a_day(own) and not (number and (amount or billed)):
        return True
    if PAID_RE.search(own) and not billed:
        return True
    if own_file:
        return False
    if colleague and not re.match(r"\s*(?:fw|fwd)\s*:", subject, re.IGNORECASE):
        return True
    if not number and not billed and not _INVOICE_WORDS_RE.search(_NO_INVOICE_YET_RE.sub(" ", own)):
        return True
    return not (number or amount or billed or _SENDS_INVOICE_RE.search(own) or ATTACHMENT_MENTION_RE.search(own))


RULES: tuple[Rule, ...] = (
    Rule(
        DocumentType.PAYMENT_INSTRUCTION_CHANGE,
        120,
        regexes=(PAYMENT_CHANGE_RE,),
        flags=("fraud_risk", "do_not_process"),
        reason="Banking / payment instructions appear to have changed",
    ),
    Rule(
        DocumentType.TAX_DOCUMENT,
        95,
        keywords=("cp2000", "irs", "form 941", "form 1099", "w-2", "w-9", "franchise tax", "notice of deficiency", "penalty notice"),
        filename_keywords=("w-9", "w9", "1099", "w-2", "w2", "941", "tax-notice"),
        regexes=(when_used(r"\bform\s+(?:1120|1065|1040|1096|94[0-5]|w-?3)\b|\bestimated\s+(?:income\s+)?tax\b", re.IGNORECASE),),
        sender_keywords=("irs.gov", "treasury.gov", "ftb.ca.gov"),
        flags=("tax", "deadline"),
        reason="Tax form or notice language",
    ),
    Rule(
        DocumentType.AUDIT_REQUEST,
        90,
        keywords=("pbc", "prepared by client", "audit request", "sample selection", "provided by client", "external audit", "testing request", "workpaper request"),
        filename_keywords=("pbc", "pbc-list", "audit"),
        sender_keywords=("deloitte", "pwc", "ey.com", "kpmg", "rsmus", "bdo.com"),
        flags=("audit",),
        reason="Audit / PBC request",
    ),
    Rule(
        DocumentType.WIRE_ACH_REQUEST,
        80,
        keywords=("wire request", "please wire", "initiate ach", "outgoing wire", *PAYMENT_METHODS),
        filename_keywords=("wire", "ach-request"),
        flags=("payment_approval",),
        reason="Wire or ACH payment request",
    ),
    Rule(
        DocumentType.AP_INVOICE,
        78,
        keywords=("invoice", "amount due", "remit to", "bill to", "invoice number", "payment terms", "net 30", "net 15", "fee note", *FOREIGN_INVOICES),
        filename_keywords=("invoice", "inv-", "inv_", "bill", *FOREIGN_INVOICES),
        # "Total due $480.00": the landlord's bill, which never says "invoice".
        regexes=(mail_words.SUM_DUE, mail_words.SUM_TO_PAY, when_used(r"\binv(?:\.|\s*#|\s+no\.?)\s*#?\s*[a-z]{0,4}[-\d]*\d{2}", re.IGNORECASE),
                 # A scan that runs the two words together, and a pay request's own last line.
                 when_used(r"\bcharge\s?invoice\b|\bnet\s+due\s+this\s+(?:request|application|draw)\b", re.IGNORECASE)),
        reason="Vendor invoice language",
    ),
    Rule(
        DocumentType.CREDIT_MEMO,
        76,
        keywords=("credit memo", "credit note", "credit invoice", "cm #", "amount credited"),
        filename_keywords=("credit-memo", "credit_memo", "cm-"),
        reason="Credit memo language",
    ),
    Rule(
        DocumentType.PURCHASE_ORDER,
        74,
        keywords=("purchase order", "po number", "ship to", "please fulfill"),
        filename_keywords=("purchase-order", "po-", "po_"),
        reason="Purchase order language",
    ),
    Rule(
        DocumentType.PACKING_SLIP,
        62,
        keywords=("packing slip", "packing list", "shipped qty", "delivery note", "delivery ticket", "load ticket"),
        filename_keywords=("packing", "delivery-note", "bol"),
        reason="Packing / receiving document",
    ),
    Rule(
        DocumentType.REMITTANCE_ADVICE,
        86,
        keywords=("remittance advice", "payment remittance", "cash application", "we have paid", "payment notification", "ach credit"),
        filename_keywords=("remittance", "remit", "payment-advice"),
        regexes=(PAID_TO_US_RE,),
        reason="Customer remittance / cash application",
    ),
    Rule(
        DocumentType.VENDOR_STATEMENT,
        83,
        reason="A vendor's statement of its open invoices",
    ),
    Rule(
        DocumentType.BANK_STATEMENT,
        82,
        keywords=("account statement", "ending balance", "beginning balance", "statement period", "checking statement", "business checking"),
        filename_keywords=("statement", "stmt", "bank-stmt"),
        sender_keywords=BANKS,
        flags=("reconcile",),
        reason="Bank statement",
    ),
    Rule(
        DocumentType.BANK_RECONCILIATION,
        80,
        keywords=("bank rec", "bank reconciliation", "outstanding checks", "deposits in transit", "reconciled balance"),
        filename_keywords=("bank-rec", "reconciliation", "bkrec"),
        flags=("month_end",),
        reason="Bank reconciliation workpaper",
    ),
    Rule(
        DocumentType.PAYROLL,
        84,
        keywords=("payroll register", "income withholding", "withhold income", "wage garnishment", "pay date", "gross pay", "net pay", "employer taxes", "direct deposit register"),
        filename_keywords=("payroll", "pay-register", "pay_register", "pay register"),
        loose_names=("register",),
        loose_needs=when_used(r"\b(?:payroll|gross\s+pay|net\s+pay|pay\s+(?:date|period)|employer\s+tax\w*|wages)\b", re.IGNORECASE),
        sender_keywords=("adp.com", "paychex.com", "gusto.com", "ukg.com", "paylocity.com"),
        flags=("payroll",),
        reason="Payroll register / payroll provider",
    ),
    Rule(
        DocumentType.EXPENSE_REPORT,
        72,
        keywords=("expense report", "expense reimbursement", "out of pocket", "mileage"),
        filename_keywords=("expense", "er-", "t&e", "tande"),
        flags=("approval",),
        reason="Expense report",
    ),
    Rule(
        DocumentType.CONTRACT,
        60,
        keywords=("master services agreement", "statement of work", "msa", "please countersign", "terms and conditions", "lease agreement", "amendment to lease", "subcontract agreement", "service agreement", "this agreement is", "engagement letter"),
        filename_keywords=("msa", "sow", "agreement", "contract", "nda", "engagement letter"),
        reason="Contract / agreement",
    ),
    Rule(
        DocumentType.INSURANCE,
        58,
        keywords=("certificate of insurance", "evidence of coverage", "additional insured", "coi"),
        filename_keywords=("coi", "insurance", "acord"),
        reason="Insurance / COI",
    ),
    Rule(
        DocumentType.WORKPAPER,
        55,
        keywords=("rollforward", "flux analysis", "tie-out", "accrual support", "prepaid schedule", "close checklist"),
        filename_keywords=("rollforward", "flux", "accrual", "prepaid", "tieout", "workpaper"),
        flags=("month_end",),
        reason="Close / accounting workpaper",
    ),
    Rule(
        DocumentType.APPROVAL_REQUEST,
        70,
        keywords=(
            "please approve",
            "approval needed",
            "needs your approval",
            "awaiting your approval",
            "for your approval",
            "approve or reject",
            "approve or decline",
            "signature requested",
            "docusign",
        ),
        regexes=(APPROVAL_RE,),
        flags=("approval",),
        reason="Someone is waiting on your approval",
        own_words_only=True,
    ),
    Rule(
        DocumentType.MEETING,
        50,
        keywords=(
            "meeting invitation",
            "calendar invite",
            "meeting request",
            "join zoom meeting",
            "microsoft teams meeting",
            "join the meeting",
            "google meet",
        ),
        regexes=(MEETING_RE,),
        subject_regexes=(MEETING_SUBJECT_RE,),
        filename_keywords=(".ics",),
        reason="Meeting or calendar invite",
        own_words_only=True,
    ),
    Rule(
        DocumentType.REPLY_NEEDED,
        45,
        regexes=(REPLY_RE,),
        reason="Someone asked you a question or is waiting on your reply",
        own_words_only=True,
    ),
    Rule(
        DocumentType.NOTIFICATION,
        36,
        keywords=(
            "this is an automated message",
            "do not reply to this email",
            "automated notification",
            "password reset",
            "verification code",
            "your order has shipped",
            "sign-in attempt",
            "security alert",
            "unusual sign-in activity",
            "new sign-in",
        ),
        subject_regexes=(AUTO_REPLY_RE,),
        sender_keywords=AUTOMATED_SENDERS,
        reason="Automated notification",
    ),
    Rule(
        DocumentType.INTERNAL_FYI,
        34,
        keywords=("fyi", "for your information", "heads up", "heads-up", "no action needed", "no action required", "for your awareness"),
        regexes=(PAID_RE,),
        reason="FYI, nothing asked of you",
        own_words_only=True,
    ),
    Rule(
        DocumentType.NEWSLETTER,
        40,
        regexes=(NEWSLETTER_RE,),
        keywords=("roundup", "industry news"),
        reason="Looks like a newsletter",
    ),
)


VIP_DEFAULT = (
    "cfo",
    "controller",
    "ceo@",
    "irs.gov",
    "treasury.gov",
    "deloitte",
    "pwc.com",
    "ey.com",
    "kpmg",
)


def _sender_hit(sender_low: str, needle: str) -> bool:
    """A domain ("ey.com") matches the sender's domain or a parent of it, not "surveymonkey.com"; any other
    needle ("noreply", "ceo@", "deloitte") matches anywhere in the address."""
    if "." in needle and "@" not in needle:
        domain = sender_low.rsplit("@", 1)[1].strip(">. ") if "@" in sender_low else ""
        needle = needle.strip(".")
        return domain == needle or domain.endswith("." + needle)
    return needle in sender_low


def _keyword_hit(blob: str, keyword: str) -> bool:
    """Whole-word match so 'irs' does not fire inside 'first' or 'irs.gov', but does end a sentence ("our invoice.")."""
    if not keyword:
        return False
    if keyword.lower() not in blob:  # most aren't there, and this says so far quicker on a long file
        return False
    pattern = r"(?<![\w.])" + re.escape(keyword.lower()) + r"s?(?![\w]|\.\w)"
    return re.search(pattern, blob) is not None


def _haystack(subject: str, body: str, filename: str, sender: str, extracted_text: str) -> str:
    return "\n".join([subject or "", body or "", filename or "", sender or "", extracted_text or ""]).lower()


FILENAME_BONUS = 25
KEYWORD_BONUS = 5


# File names with another kind's word in them: a bill of lading is no bill, and prepaid expenses no expense report.
_NAMED_OTHERWISE = when_used(r"(?<![a-z])bill[\W_]*of[\W_]*(?:lading|materials?|sale)|(?<![a-z])billing[\W_]*(?:contact|address|code)|(?<![a-z])wireless|prepaid[\W_]*expense|expense[\W_]*(?:account|accrual)")


def _name_hit(filename: str, keyword: str) -> bool:
    """``keyword`` starts a word of the file name: "nda" is in "NDA_signed.pdf" but not in "close_calendar.xlsx". A
    form's number is a number of its own: "1099" is in "1099-NEC_2026.pdf" and "Form941.pdf" but not in "INV-10994.pdf"."""
    before = r"(?:(?<![a-z\d])|(?<=form))" if keyword[0].isdigit() else r"(?<![a-z])"
    after = r"(?!\d)" if keyword[-1].isdigit() else ""
    return re.search(before + re.escape(keyword) + after, filename) is not None


_TAX_FORM_WORDS = when_used(r"\bforms?\s*(?:1099|941)\b|\b(?:1099|941)-?[a-z]{1,4}\b|\binternal\s+revenue\b|\bdepartment\s+of\s+the\s+treasury\b|\bnonemployee\s+compensation\b", re.IGNORECASE)


def _named_by_its_invoice_number(filename: str, text: str) -> bool:
    """Whether a file's name is only the number the invoice in it prints as its own: "SC-1099.pdf", "Invoice 1099.pdf". The
    number in it is then no tax form's. Not when the paper has a tax form's words, or can't be read."""
    from controller_inbox.extract import _invoice_numbers

    stem = re.sub(r"\.[a-z]{2,5}$", "", filename.strip(), flags=re.IGNORECASE)
    plain = lambda said: re.sub(r"[\W_]+", "", said).casefold()  # noqa: E731
    names = {plain(stem), plain(re.sub(r"^\s*invoice(?![a-z])[\W_]*(?:(?:number|no)(?![a-z])[\W_]*)?", "", stem, flags=re.IGNORECASE))}
    if not text.strip() or _TAX_FORM_WORDS.search(text):
        return False
    return any(plain(number) in names for number in _invoice_numbers(text, as_of=date.today()))


# The most of one email's text the rules below read to tell what it is and what it asks. Each of them goes over the
# whole text, so a pasted ledger of several megabytes took minutes to read. A longer one is read from its top and its
# end. The fraud check is not limited: it reads every word (fraud.py).
READ_LIMIT = 200_000
_READ_END = 50_000


def read_part(text: str) -> str:
    """``text`` as it is, or for one longer than ``READ_LIMIT`` its top and its end, cut between lines where it can."""
    from controller_inbox.extract import in_figures

    text = in_figures(text)
    if len(text or "") <= READ_LIMIT:
        return text
    top = READ_LIMIT - _READ_END
    stop = text.rfind("\n", top - 2_000, top)
    start = text.find("\n", len(text) - _READ_END, len(text) - _READ_END + 2_000)
    return f"{text[:stop if stop >= 0 else top]}\n\n{text[start + 1 if start >= 0 else -_READ_END:]}"


def score_rules(
    *,
    subject: str,
    body: str,
    filename: str = "",
    sender: str = "",
    extracted_text: str = "",
    payment_rule: bool = True,
) -> dict[DocumentType, tuple[int, list[str], list[str]]]:
    subject, body = normalize_text(subject), normalize_text(body)
    filename, extracted_text = normalize_text(filename), normalize_text(extracted_text)
    own = own_words(body)
    own_blob = f"{subject or ''}\n{own}".lower()
    # A reply with words of its own is about those words; the thread it quotes doesn't pick its category.
    replied = bool(QUOTE_START_RE.search(body or "")) and own_blob.strip() != (subject or "").strip().lower()
    if replied and not (filename or extracted_text):
        full_blob = f"{own_blob}\n{(sender or '').lower()}"
    else:
        full_blob = _haystack(subject, body, filename, sender, extracted_text)
    file_low = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", filename or "").lower()
    sender_low = (sender or "").lower()
    scores: dict[DocumentType, tuple[int, list[str], list[str]]] = {}
    for rule in RULES:
        if not payment_rule and rule.document_type == DocumentType.PAYMENT_INSTRUCTION_CHANGE:
            continue
        blob = own_blob if rule.own_words_only else full_blob
        if rule.document_type == DocumentType.REPLY_NEEDED and own and mail_words.REPLY_SUBJECT.match(subject or ""):
            blob = own.lower()  # "RE: Can you send the lease?" is the question this one answers
        elif rule.document_type == DocumentType.PAYROLL:
            blob = _AUTO_PAY_DATE.sub(" ", blob)
        hit = False
        reasons: list[str] = []
        matched = [k for k in rule.keywords if _keyword_hit(blob, k)]
        if matched:
            hit = True
            reasons.append(f"keyword:{matched[0]}")
        for rx in rule.regexes:
            if rx.search(blob):
                hit = True
                reasons.append(rule.reason or rx.pattern[:40])
        if any(rx.search(subject or "") for rx in rule.subject_regexes):
            hit = True
            reasons.append("subject")
        named = file_low if rule.document_type == DocumentType.PACKING_SLIP else _NAMED_OTHERWISE.sub(" ", file_low)
        named_so = any(_name_hit(named, k) for k in rule.filename_keywords)
        if not named_so and rule.loose_needs is not None:
            named_so = any(_name_hit(file_low, k) for k in rule.loose_names) and bool(rule.loose_needs.search(full_blob))
        if named_so and rule.document_type == DocumentType.TAX_DOCUMENT and _named_by_its_invoice_number(filename, extracted_text):
            named_so = False
        if named_so:
            hit = True
            reasons.append("filename")
        if rule.sender_keywords and any(_sender_hit(sender_low, k) for k in rule.sender_keywords):
            hit = True
            reasons.append("sender")
        if not hit or (set(reasons) & {"filename", "sender", "subject"} == set() and _in_passing(rule, matched, subject=subject, blob=blob)):
            continue
        prev = scores.get(rule.document_type, (0, [], []))
        flags = list(dict.fromkeys(list(prev[2]) + list(rule.flags)))
        # What a file is called says more about it than one word somewhere in its pages.
        named = FILENAME_BONUS if "filename" in reasons else 0
        # Many of a rule's own words say more than one stray word of another's: an invoice with its invoice number,
        # amount due, bill-to and payment terms is an invoice even when it says "we accept ACH credit or wire
        # transfer". Only from the fourth word on, so a remittance advice listing invoice numbers and amounts due,
        # or an auditor's list of invoice fields, is not taken for an invoice.
        many = KEYWORD_BONUS * min(4, max(0, len(matched) - 3))
        scores[rule.document_type] = (
            prev[0] + rule.weight + named + many,
            list(dict.fromkeys(prev[1] + reasons + ([rule.reason] if rule.reason else []))),
            flags,
        )
    if not filename and not extracted_text:  # what the email asks is not what its file is
        _score_asks(scores, subject=subject, own=own, sender=sender_low)
    _settle_statements(scores, subject=subject, own=own_blob, name=file_low, text=extracted_text, sender=sender_low)
    if extracted_text and _asks_a_premium(extracted_text) and DocumentType.AP_INVOICE not in scores:
        scores[DocumentType.AP_INVOICE] = (84, ["A premium notice that names what is now due"], [])
    _settle_invoices(scores, subject=subject, own=own_blob, name=file_low, text=extracted_text, blob=full_blob)
    # Bulk and machine mail asks questions nobody is waiting on.
    if DocumentType.NEWSLETTER in scores or DocumentType.NOTIFICATION in scores:
        scores.pop(DocumentType.REPLY_NEEDED, None)
    if DocumentType.NEWSLETTER in scores:
        scores.pop(DocumentType.MEETING, None)
    # Approval tools (Concur, DocuSign) send from no-reply addresses, so only
    # account and delivery alerts override an approval.
    if any(_keyword_hit(full_blob, k) for k in SYSTEM_ALERTS):
        scores.pop(DocumentType.APPROVAL_REQUEST, None)
    return scores


def _in_passing(rule: Rule, matched: list[str], *, subject: str, blob: str) -> bool:
    """Whether the one word that points to this kind is only said in passing: "before the W-2s go out", a close calendar's
    "Bank recs and cash posted". It takes a second sign beside it, or a file's name."""
    if rule.document_type == DocumentType.TAX_DOCUMENT:
        return bool(matched) and set(matched) <= _WEAK_TAX and not _TAX_SIGN.search(blob)
    if rule.document_type == DocumentType.BANK_RECONCILIATION:
        return set(matched) == {"bank rec"} and not re.search(r"\bbank\s+rec", subject or "", re.IGNORECASE) and not _REC_SIGN.search(blob)
    return False


def _fresh_subject(subject: str, own: str) -> str:
    """The subject where it can ask something: not a reply's, which is the question it answers, nor one whose email says it
    is only for you to know ("Invoice 88120 - duplicate?" over "I asked them for a credit, just so you know")."""
    if mail_words.REPLY_SUBJECT.match(subject) or (mail_words.JUST_TO_KNOW.search(own) and not mail_words.open_question(own) and not mail_words.requests(own)):
        return ""
    return subject


# The heading of a notice or bill for a premium or an instalment of one.
_PREMIUM_HEADED = when_used(r"\b(?:premium|instal?lment)\s+(?:notice|invoice|bill(?:ing)?)\b", re.IGNORECASE)
_NO_BILL_SAID = when_used(r"\b(?:not\s+a\s+bill|no\s+payment\s+(?:is\s+)?(?:due|needed|required)|do\s+not\s+pay)\b", re.IGNORECASE)


def _asks_a_premium(text: str) -> bool:
    """Whether a file is headed as a premium notice and names a sum that is due."""
    from controller_inbox.extract import OWED_RE

    if not _PREMIUM_HEADED.search(text[:400]) or _NO_BILL_SAID.search(text):
        return False
    return any(not match.group("not") and re.search(r"[1-9]", match.group("figure")) for match in OWED_RE.finditer(text))


def _score_asks(scores: dict, *, subject: str, own: str, sender: str) -> None:
    """What the sender's own words ask for, or say must be done by a day: a question, a request, an approval, a tax
    return, a contract to decide on."""
    fresh = _fresh_subject(subject or "", own)
    words = f"{fresh}\n\n{own}"

    def add(kind: DocumentType, weight: int, reason: str, *flags: str) -> None:
        old = scores.get(kind, (0, [], []))
        scores[kind] = (max(old[0], weight), list(dict.fromkeys([*old[1], reason])), list(dict.fromkeys([*old[2], *flags])))

    if not mail_words.BULK_ADDRESS.search(sender):
        if mail_words.open_question(words) or mail_words.requests(words):
            add(DocumentType.REPLY_NEEDED, 45, "Someone asked you a question or is waiting on your reply")
        if mail_words.asks_approval(words):
            add(DocumentType.APPROVAL_REQUEST, 70, "Someone is waiting on your approval", "approval")
    if (mail_words.asks_to_be_paid(own) or mail_words.writes_out_a_bill(own)) and not mail_words.sells(own):
        add(DocumentType.AP_INVOICE, 78, "They name a sum and ask to be paid")
    if mail_words.owes_by_a_day(own):
        add(DocumentType.AP_INVOICE, 84, "It names what is owed and the day to pay it by")
    if mail_words.charge_failed(subject, own) and not mail_words.sells(own):
        add(DocumentType.AP_INVOICE, 84, "A charge that failed: the sum is still owed")
    if POSITIVE_PAY_RE.search(own) and not _NO_EXCEPTIONS.search(own):
        add(DocumentType.APPROVAL_REQUEST, 70, "The bank is waiting for your decision", "approval")
    if mail_words.tax_return_due(fresh, own) and not re.search(r"\binvoice\b", words, re.IGNORECASE):
        add(DocumentType.TAX_DOCUMENT, 95, "A tax return is due", "tax", "deadline")
    if mail_words.renews_itself(subject, own) and DocumentType.NEWSLETTER not in scores:
        add(DocumentType.CONTRACT, 60, "It renews by itself unless you say no in time", "deadline")


# What says "statement" besides a subject or a file's name: the words "your statement is ready", and a statement's figures.
_STATEMENT_HERE = when_used(
    r"\bstatement\s+period\b|\b(?:account|bank|checking|savings|e-?)\s*statements?\b(?!\s+date)|\bstatements?\s+(?:is|are|for|dated|attached|enclosed)\b",
    re.IGNORECASE,
)
_OPENS_WITH = when_used(r"\b(?:beginning|opening)\s+balance\b", re.IGNORECASE)
_CLOSES_WITH = when_used(r"\b(?:ending|closing)\s+balance\b", re.IGNORECASE)


# A vendor's opens and closes with a balance too, but a bank never asks for its own.
_WANTS_IT_PAID = when_used(r"\b(?:please|kindly)\s+(?:remit|pay)\b|\bremit(?:tance)?\s+(?:to|by|payment)\b", re.IGNORECASE)
_A_BANK_ACCOUNT = when_used(r"\b(?:checking|savings|loan|mortgage)\b|\b(?:card|account)\s+ending\b|\bcard\s+statement\b|\bbank\s+(?:account\s+)?statements?\b|\bdeposits\s+and\s+(?:withdrawals|credits)\b", re.IGNORECASE)


def _settle_statements(scores: dict, *, subject: str, own: str, name: str, text: str, sender: str) -> None:
    """A statement is the bank's or a vendor's, or a report that is only called one ("Income_Statement_Nov.xlsx")."""
    named = re.sub(r"[_\-.]+", " ", name)
    head = f"{subject}\n{named}\n{(text or '')[:300]}"
    everything = f"{own}\n{named}\n{text}"
    banks_own = bool(_BANKS_OWN.search(everything)) and not (_ACCOUNT_STATEMENT.search(everything) and _WANTS_IT_PAID.search(everything) and not _A_BANK_ACCOUNT.search(everything))
    if DocumentType.BANK_STATEMENT in scores and not _STATEMENT.search(head) and not (
        _STATEMENT_HERE.search(everything) or (_OPENS_WITH.search(everything) and _CLOSES_WITH.search(everything))
    ):
        # A bank's alerts ("your wire transfer was sent", "your balance is below ...") bring no statement to reconcile.
        scores.pop(DocumentType.BANK_STATEMENT)
        if any(_sender_hit(sender, bank) for bank in BANKS) and DocumentType.REPLY_NEEDED not in scores:
            if not mail_words.sells(own):
                scores.pop(DocumentType.NEWSLETTER, None)  # "you are receiving this because you signed up for alerts"
            scores.setdefault(DocumentType.NOTIFICATION, (36, ["A notice from the bank"], []))
    if not _STATEMENT.search(head) and not _ACCOUNT_STATEMENT.search(own):
        return
    if DocumentType.BANK_STATEMENT in scores and mail_words.owes_by_a_day(text or own) and not banks_own and not (
        (_ACCOUNT_STATEMENT.search(everything) and _LISTS_BILLS.search(everything)) or re.search(r"\b(?:open|outstanding|unpaid)\s+invoices?\b", everything, re.IGNORECASE)
    ):
        # A card's, a tax office's or a store's: what is owed, and by when. There is nothing to reconcile it with. One that
        # lists invoices is a vendor's: each of those is a bill of its own already.
        scores.pop(DocumentType.BANK_STATEMENT)
        old = scores.get(DocumentType.AP_INVOICE, (0, [], []))
        scores[DocumentType.AP_INVOICE] = (max(84, old[0]), [*old[1], "It names what is owed and the day to pay it by"], old[2])
        return
    if DocumentType.BANK_STATEMENT in scores and _REPORT_STATEMENT.search(head) and not _BANKS_OWN.search(f"{own}\n{text}"):
        scores.pop(DocumentType.BANK_STATEMENT)
        return
    if banks_own:
        return
    from controller_inbox.extract import INVOICE_RE

    if text and re.search(r"\binvoice\b", text[:300], re.IGNORECASE) and not _STATEMENT.search(text):
        scores.pop(DocumentType.BANK_STATEMENT, None)  # an invoice in a file called "Statement 12-2026.pdf"
        return
    due = _ACCOUNT_STATEMENT.search(everything) and re.search(r"\b(?:amount|balance)\s+due\b", everything, re.IGNORECASE)
    adds_up = bool(text and re.search(r"\b(?:total|account|current)\s+balance\b|\btotal\s+outstanding\b", text, re.IGNORECASE))
    if not _VENDORS_OWN.search(everything) and not _LISTS_BY_NUMBER.search(text or "") and not adds_up and not (due and not re.search(r"\b(?:invoice|bill)\b", everything, re.IGNORECASE)):
        return
    if any(_sender_hit(sender, needle) for rule in RULES if rule.document_type == DocumentType.BANK_STATEMENT for needle in rule.sender_keywords):
        return
    if INVOICE_RE.search(subject) and not _STATEMENT.search(f"{subject}\n{named}"):
        return  # an overdue invoice's reminder that mentions the statement
    scores.pop(DocumentType.BANK_STATEMENT, None)
    top = max([weight for weight, _reasons, _flags in scores.values()], default=0)
    scores[DocumentType.VENDOR_STATEMENT] = (max(83, top + 1), ["A vendor's statement of its open invoices"], [])


def _settle_invoices(scores: dict, *, subject: str, own: str, name: str, text: str, blob: str) -> None:
    """Between an invoice and what uses its words: a credit memo names the invoice it is for, and an invoice names the
    ways to pay it."""
    if DocumentType.CREDIT_MEMO in scores and DocumentType.AP_INVOICE in scores:
        document = f"{name}\n{text}".strip()
        says = document if document and re.search(r"\binvoice|\bcredit\s+(?:memo|note)|(?:^|\n)c[mn][-_ ]?\d", document[:600], re.IGNORECASE) else own
        if reads_as_credit(says):
            weight, reasons, flags = scores[DocumentType.CREDIT_MEMO]
            scores[DocumentType.CREDIT_MEMO] = (max(weight, scores[DocumentType.AP_INVOICE][0] + 1), reasons, flags)
    if DocumentType.EXPENSE_REPORT in scores and DocumentType.AP_INVOICE in scores:
        # "Amount Due Employee" on an expense report is no vendor's bill.
        head = f"{subject}\n{re.sub(r'[_.-]+', ' ', name)}\n{(text or '')[:200]}"
        if re.search(r"\bexpense\s+reports?\b", head, re.IGNORECASE) and not re.search(r"\binvoice\b", f"{head}\n{own}", re.IGNORECASE):
            scores.pop(DocumentType.AP_INVOICE)
    if DocumentType.WIRE_ACH_REQUEST in scores and not scores.keys() & {DocumentType.REPLY_NEEDED, DocumentType.APPROVAL_REQUEST} and _MONEY_MOVED.search(f"{subject}\n{own}"):
        scores.pop(DocumentType.WIRE_ACH_REQUEST)
        scores.setdefault(DocumentType.NOTIFICATION, (36, ["A payment that went out or came in, not one to make"], []))
    if DocumentType.WIRE_ACH_REQUEST in scores and "filename" not in scores[DocumentType.WIRE_ACH_REQUEST][1]:
        rule = next(rule for rule in RULES if rule.document_type == DocumentType.WIRE_ACH_REQUEST)
        # Asked for in the email itself, or (with no invoice about) anywhere.
        asked = [k for k in rule.keywords if k not in PAYMENT_METHODS and _keyword_hit(own if text else blob, k)]
        from controller_inbox.extract import INVOICE_BARE_RE, INVOICE_RE

        if not asked and (INVOICE_RE.search(blob) or INVOICE_BARE_RE.search(blob) or (re.search(r"\binvoice\b", blob) and _BILLS_RE.search(blob))):
            scores.pop(DocumentType.WIRE_ACH_REQUEST)


# "Your wire transfer was sent", "a $2,450.00 ACH debit posted to your account": a notice of a payment already made.
_MONEY_MOVED = when_used(
    r"\b(?:wire(?:\s+transfer)?|ach(?:\s+(?:payment|debit|credit|transfer|deposit))?)\b(?:[^.?!\n]|\.(?=\d)){0,60}?"
    r"(?:\b(?:was|has\s+been|were)\s+(?:successfully\s+)?(?:sent|posted|completed|received|credited|debited|processed|delivered)\b|\bposted\b)",
    re.IGNORECASE,
)
A_QUOTE = "a quote, not an invoice"
A_RECEIPT = "a receipt, not a bill"
A_WAIVER = "a lien waiver, not a bill"
A_LETTER = "a letter that asks for something by a day"
BACK_PAY = "A colleague wants to be paid back"
A_LATE_BILL = "A bill that is late, and no other email brings it"
NOTHING_OPEN = "a statement that ends at 0.00"
_BILLED_TO = when_used(r"\b(?:bill(?:ed)?|sold|invoice|charge)\s*[- ]?to\b\s*:?|\bcustomer(?:\s+name)?\s*:|^[^\S\n]*to[^\S\n]*:", re.IGNORECASE | re.MULTILINE)


def _is_our_invoice(text: str, own_domains: frozenset[str] | set[str]) -> bool:
    """Whether an invoice was written by the user's own company: its name stands above "Bill to", and someone else's
    after it. With no such block, or with the name on both sides, it is taken for a vendor's."""
    text = (text or "")[:3000]
    names = {re.sub(r"[^a-z0-9]", "", domain.rsplit(".", 1)[0].rsplit(".", 1)[-1].lower()) for domain in own_domains}
    billed = _BILLED_TO.search(text)
    if not billed or not (names := {name for name in names if len(name) >= 5}):
        return False
    above, below = (re.sub(r"[^a-z0-9]", "", part.lower()) for part in (text[: billed.start()][:600], text[billed.end() : billed.end() + 200]))
    return any(name in above and name not in below for name in names) and len(below) > 5


# The mail system says that an email of yours never arrived.
BOUNCED = when_used(r"\s*(?:undeliverable|undelivered mail|delivery status notification \(failure\)|returned mail)\b\s*:?", re.IGNORECASE)
_THE_MAIL_SYSTEM = when_used(r"^\W*(?:postmaster|mailer-daemon|microsoftexchange\w*)@", re.IGNORECASE)


def _came_back(subject: str, sender: str) -> bool:
    return bool(BOUNCED.match(subject or "") and _THE_MAIL_SYSTEM.match(sender or ""))


def _sent_out(sender: str, body: str, own_domains: frozenset[str] | set[str], subject: str) -> bool:
    """Whether a colleague sends out the company's own bill: "payment is due to us by October 7". Or it is on an email of
    yours that came back."""
    if _came_back(subject, sender):
        return True
    domain = (sender or "").rsplit("@", 1)[-1].strip(" >").lower()
    return domain in own_domains and who_owes.due_to_us(own_words(normalize_text(body)))


def invoice_digits(text: str) -> str:
    """Letters and digits alone, so "CH-3301" is found in "Invoice CH 3301"."""
    return re.sub(r"[^a-z0-9]", "", (text or "").lower())


# The heading of the list of what a company owes its own vendors, by how late.
_OUR_AGING = when_used(r"(?<![\w/])(?:a/?p|accounts[ \t]+payable)[ \t]+ag(?:e)?ing\b", re.IGNORECASE)


_BILLED_APART = when_used(r"\bwill\s+be\s+(?:billed|invoiced)\s+(?:on\s+a\s+separate\s+invoice|separately)\b|\b(?:invoice|bill)\s+will\s+follow\b", re.IGNORECASE)
_ANY_MONEY = when_used(r"[$\u20ac\u00a3]\s?\d|\b(?:total|amount|balance)\b[^\n]{0,30}\d\.\d\d\b|\d\.\d\d[ \t]*(?:USD|EUR|GBP|CAD)\b", re.IGNORECASE)


def _not_an_invoice(subject: str, body: str, filename: str, text: str) -> str:
    """Why a file with an invoice's words is none: it is a quote, or a receipt for what is paid already. The file's own
    words decide; the email's only when the file says nothing against it."""
    subject, filename, text = normalize_text(subject), normalize_text(filename), normalize_text(text)
    own = own_words(normalize_text(body))
    name = re.sub(r"[_]+", " ", re.sub(r"(?<=[a-z])(?=[A-Z])", " ", filename or ""))
    if _OUR_AGING.search(text[:400]):
        return "An aging of what is owed to vendors: a report, not a bill"
    if mail_words.is_a_quote(name, text):
        return A_QUOTE
    says_invoice = re.search(r"\binvoice\b", f"{name}\n{text}", re.IGNORECASE)
    if not says_invoice and mail_words.brings_a_quote(subject, own):
        return A_QUOTE
    from controller_inbox import to_pay  # it reads extract.py, which reads this file

    if text.strip() and to_pay.says_it_is_paid(name, text):
        return A_RECEIPT
    # An hour sheet or a delivery list with no money on it: "Hours will be billed on a separate invoice".
    if _BILLED_APART.search(text) and not _ANY_MONEY.search(text):
        return "What it lists is billed later, on an invoice of its own"
    if mail_words.pays_itself(own):
        return "It pays itself"  # "The card ending 4406 will be charged $89.00 on September 25", over its invoice
    # The email says it is paid. A scan nobody could read, or a file with another number than the one it says was paid, may
    # be this month's bill beside last month's receipt.
    here = invoice_digits(f"{name}\n{text}")
    if text.strip() and not mail_words.still_owed(text) and mail_words.paid_already(subject, own):
        paid = mail_words.invoice_numbers(own)
        return A_RECEIPT if not paid or any(invoice_digits(number) in here for number in paid) else ""
    return ""


# Categories that say little about what an email asks for: a clearer one found in its words replaces them.
_LOOSE_TYPES = {DocumentType.OTHER, DocumentType.INTERNAL_FYI, DocumentType.REPLY_NEEDED, DocumentType.NOTIFICATION, DocumentType.MIXED}
_INVITATION_REASONS = {
    "CANCEL": "Meeting cancellation",
    "REPLY": "An answer to a meeting invitation",
    "COUNTER": "A new time proposed for a meeting",
    "DECLINECOUNTER": "An answer to a proposed new time",
}

# Kinds an email is filed under for the sum or the number it names.
_NAMES_MONEY = {DocumentType.AP_INVOICE, DocumentType.CREDIT_MEMO, DocumentType.VENDOR_STATEMENT}

# Papers that use an invoice's words without being one.
_PAPERS = {DocumentType.PURCHASE_ORDER, DocumentType.CONTRACT, DocumentType.INSURANCE, DocumentType.PACKING_SLIP, DocumentType.EXPENSE_REPORT}

# Files that don't say what they are for.
_NO_KIND = {DocumentType.OTHER, DocumentType.SPREADSHEET, DocumentType.IMAGE_SCAN}
# Kinds of money that aren't a vendor's bill, whatever sum they name.
_NO_VENDORS_BILL = {
    DocumentType.PAYROLL, DocumentType.WIRE_ACH_REQUEST, DocumentType.PAYMENT_INSTRUCTION_CHANGE, DocumentType.TAX_DOCUMENT, DocumentType.CREDIT_MEMO,
    DocumentType.REMITTANCE_ADVICE, DocumentType.AR_INVOICE, DocumentType.EXPENSE_REPORT, DocumentType.AUDIT_REQUEST, DocumentType.APPROVAL_REQUEST, DocumentType.NEWSLETTER,
}
_ASKS_FOR = {DocumentType.REPLY_NEEDED, DocumentType.APPROVAL_REQUEST}
_SAY_NOTHING_OF_IT = _NO_KIND | {DocumentType.INTERNAL_FYI}
# Kinds a person's email is filed under for the paper it is about, whoever has to act on it.
_ABOUT_A_PAPER = {DocumentType.PURCHASE_ORDER, DocumentType.PACKING_SLIP, DocumentType.CONTRACT, DocumentType.INSURANCE, DocumentType.NOTIFICATION}
# Papers an email may ask for or about ("did the payroll register go out?") without being one.
_CLOSE_PAPERS = (DocumentType.WORKPAPER, DocumentType.BANK_RECONCILIATION, DocumentType.BANK_STATEMENT, DocumentType.PAYROLL)
_OTHER_PAPERS = (DocumentType.PURCHASE_ORDER, DocumentType.PACKING_SLIP, DocumentType.CONTRACT, DocumentType.INSURANCE, DocumentType.EXPENSE_REPORT)


# "The invoice is attached", "view your bill", "your payment is past due": an invoice that is here, or a sum that is owed.
_HERE_OR_OWED = when_used(
    r"\b(?:attach\w*|enclos\w*|adjunt\w*|anex\w*|anbei|anhang|ci-joint\w*|allegat\w*|below|send(?:ing)?|sent|view|see|pay|paid|download|open|ready|available|submit\w*|find|forward\w*|new|due|here|heres|status|late|unpaid|outstanding|received?|dated)\b|"
    r"\b(?:past\s+due|overdue|(?:amount|balance|payment|total)\s+(?:is\s+|was\s+)?(?:due|owed|owing))\b", re.IGNORECASE
)
_OWED_WORDS = when_used(r"\b(?:past\s+due|overdue|you\s+owe|unpaid|outstanding|(?:amount|balance|payment|total|invoice|bill)\s+(?:is\s+|was\s+)?(?:now\s+)?(?:due|owed|owing))\b", re.IGNORECASE)
_BILL_WORD = when_used(r"\b(?:invoices?|inv|bills?|billed|billing\s+statement|factur[ae]|factuur|fattura|rechnung|charges?)\b(?!\s+(?:address|cop(?:y|ies))\b)", re.IGNORECASE)
# "$1,950 a push", "$185 per application": what one of something costs.
_A_RATE = when_used(r"\$\s?\d[\d,]*(?:\.\d\d)?\s*(?:/|\b(?:an?|per|each)\b)", re.IGNORECASE)


# "Bill is 7800", "total came to 1,250", "total 2,850.00": a sum said without its mark is still a sum.
_BILL_IS = when_used(r"\btotal:?[^\S\n]{1,5}\d[\d,]{0,11}\.\d\d\b(?![/%-])|\b(?:bill|invoice|total)\s+(?:is|was|comes?\s+to|came\s+(?:out\s+)?to)\s+(?:\d{1,3}(?:,\d{3})+|\d{2,7})\b(?![/%-])", re.IGNORECASE)
_NEEDS_INVOICES = when_used(r"\b(?:need|want|missing|looking\s+for|(?:send|get|find)\s+(?:me|us)|waiting\s+(?:on|for)|copies\s+of)\b[^.\n]{0,40}\binvoices?\b", re.IGNORECASE)
_PAYING = when_used(r"\b(?:pay|payable|payment|remit|due\s+(?:date|by|on|upon)|checks?\s+(?:to|payable)|net\s+\d\d)\b", re.IGNORECASE)


def _names_no_bill(subject: str, own: str) -> bool:
    """Whether an outsider's email that uses an invoice's words names no invoice, no sum but a price for one of something,
    nothing owed, and doesn't say that one is here either."""
    from controller_inbox.extract import INVOICE_BARE_RE, INVOICE_RE, prints_a_sum

    said = _A_RATE.sub(" ", f"{subject}\n{own}")
    if INVOICE_RE.search(said) or INVOICE_BARE_RE.search(said) or _NAMED_INVOICE_RE.search(said) or _OWED_WORDS.search(said) or _BILL_IS.search(said):
        return False
    naming = [part for part in mail_words.sentences(said)[:400] if _BILL_WORD.search(part)]
    if prints_a_sum(said):
        # An accountant's questions, with sums in them: "I need the invoices" is all it says of any.
        return bool(naming) and all(_NEEDS_INVOICES.search(part) for part in naming) and not _PAYING.search(said)
    return not any(_HERE_OR_OWED.search(part) for part in naming)


def _settle_mail(scores: dict, subject: str, own: str, attachments: list[Classification], *, colleague: bool, invoice_known: bool) -> None:
    """What an email is when its words use an invoice's (or a statement's, a tax form's) without bringing one: a thank-you,
    a customer about an invoice of ours, a quote, a receipt, a bill that pays itself, a parcel's notice, a vendor asking
    when it is paid. ``scores`` are of its words alone; a file that is an invoice speaks for itself."""
    from controller_inbox.extract import ATTACHMENT_MENTION_RE, prints_a_sum

    kinds = {item.document_type for item in attachments}
    says = {reason for item in attachments for reason in item.reasons}
    if DocumentType.PAYMENT_INSTRUCTION_CHANGE in scores or DocumentType.AP_INVOICE in kinds:
        return

    def only(kind: DocumentType, reason: str, weight: int = 60) -> None:
        flags = scores.get(kind, (0, [], []))[2]
        scores.clear()
        scores[kind] = (weight, [reason], flags)

    if not attachments and (mail_words.ends_the_thread(subject, own) or mail_words.only_thanks(subject, own)):
        return only(DocumentType.INTERNAL_FYI, "A thank-you that asks for nothing")
    if colleague and mail_words.wants_money_back(own) and not kinds & {DocumentType.EXPENSE_REPORT}:
        scores[DocumentType.EXPENSE_REPORT] = (86, [BACK_PAY], [])
        if prints_a_sum(own) or re.search(r"(?<![\d/.,-])\d[\d,]*\.\d\d(?!\d)", own):
            scores[DocumentType.AP_INVOICE] = (87, [BACK_PAY], [])
        return
    if not colleague and DocumentType.AP_INVOICE not in scores and (mail_words.charges_you(subject, own) or mail_words.says_what_to_pay(own) or mail_words.sends_a_bill(own) or (
        not mail_words.sells(own) and (who_owes.owed_by_the_last_day(subject, own) or who_owes.falls_due(own))
    )):
        scores[DocumentType.AP_INVOICE] = (78, ["It says what you owe, when and how to pay it"], [])
        scores.pop(DocumentType.NEWSLETTER, None)
    if DocumentType.NEWSLETTER in scores and (mail_words.owes_by_a_day(own) or mail_words.some_of_yours_stop(own)):
        scores.pop(DocumentType.NEWSLETTER)  # "Amount due $2,745.03, due 10/08", over "unsubscribe from reminders"
    if not colleague and scores.get(DocumentType.EXPENSE_REPORT, (0, [], []))[1] == ["keyword:mileage", "Expense report"] and not _MILEAGE_TO_PAY.search(f"{subject}\n{own}"):
        scores.pop(DocumentType.EXPENSE_REPORT)  # "you will need the mileage for last year and the number of vehicles"
    if not attachments and scores.keys() & (_NAMES_MONEY | {DocumentType.TAX_DOCUMENT}) and who_owes.settled(subject, own) and not (
        mail_words.requests(own) or mail_words.open_question(own) or mail_words.leans_on_you(subject, own)
    ):
        return only(DocumentType.INTERNAL_FYI, "It is paid or settled: nothing is owed")
    if not attachments and scores.keys() & {*_CLOSE_PAPERS, DocumentType.AUDIT_REQUEST} and who_owes.is_over(subject, own):
        return only(DocumentType.INTERNAL_FYI, "It is taken back or finished: nothing is left to do")
    if not colleague and scores.keys() & _NAMES_MONEY and who_owes.wants_your_invoice(subject, own):
        return only(DocumentType.REPLY_NEEDED, "They want an invoice from you, not one to pay")
    if not colleague and DocumentType.AP_INVOICE in scores and who_owes.wants_a_copy_elsewhere(own):
        return only(DocumentType.REPLY_NEEDED, "They want an invoice from you, not one to pay")
    if not colleague and DocumentType.AP_INVOICE in scores and _names_no_bill(subject, own):
        scores.pop(DocumentType.AP_INVOICE)  # "thank you for the invoice copy", "payment terms 30/70": a word, and nothing owed
    if (scores.keys() & _NAMES_MONEY or not (scores or attachments)) and who_owes.owed_to_you(subject, own, colleague=colleague):
        return only(DocumentType.REPLY_NEEDED, "About money owed to you, not a bill to pay")
    # A statement stays one: the invoice it lists comes by itself, and would be called a duplicate of it.
    if not colleague and not invoice_known and DocumentType.AP_INVOICE in scores and not ({DocumentType.VENDOR_STATEMENT} & (scores.keys() | kinds)) and who_owes.demands_a_late_bill(subject, own):
        return only(DocumentType.AP_INVOICE, A_LATE_BILL, 88)
    if not attachments and DocumentType.NEWSLETTER in scores and not mail_words.is_yours(subject, own):
        for kind in FOR_INFORMATION | {DocumentType.WORKPAPER, DocumentType.BANK_RECONCILIATION, DocumentType.CONTRACT, DocumentType.INSURANCE}:
            if kind in scores and "sender" not in scores[kind][1]:
                scores.pop(kind)  # what it writes about, not what it is
    if not attachments and DocumentType.AP_INVOICE in scores and scores[DocumentType.AP_INVOICE][1][0].startswith("keyword:net") and re.search(r"\b(?:limit|account\s+is\s+open)\b", own, re.IGNORECASE):
        scores.pop(DocumentType.AP_INVOICE)  # "net 30" alone: the terms of an account
    if mail_words.invoice_to_come(own) or plain_bills.no_bill_yet(own) or (not attachments and plain_bills.nobody_owes(subject, own)) or (not attachments and who_owes.tells_how_invoices_come(own)):
        scores.pop(DocumentType.AP_INVOICE, None)
    if not colleague and mail_words.pitches(own) and not mail_words.requests(own):
        scores.pop(DocumentType.REPLY_NEEDED, None)  # "Do you have 15 minutes for a quick demo?"
        if not attachments and not mail_words.states_a_bill(own) and scores.keys() <= _SALES_TALK:
            return only(DocumentType.NEWSLETTER, "Sells something", 40)  # expense reports are what it sells
    if mail_words.asked_list(own).items and DocumentType.AP_INVOICE in scores and not (
        mail_words.states_a_bill(own) or mail_words.owes_by_a_day(own) or mail_words.asks_to_be_paid(own) or _SENDS_INVOICE_RE.search(own)
    ):
        scores.pop(DocumentType.AP_INVOICE)  # an invoice is one of the papers it asks for
    if not attachments and not colleague and mail_words.asks_what_a_payment_was_for(subject, own) and not mail_words.states_a_bill(own):
        return only(DocumentType.REPLY_NEEDED, "About a payment they got, not a bill to pay")
    if not attachments and DocumentType.AP_INVOICE in scores and who_owes.lists_papers(subject, own):
        scores.pop(DocumentType.AP_INVOICE)
        scores.setdefault(DocumentType.REPLY_NEEDED, (45, ["It says what a request to them has to come with"], []))
    asks = DocumentType.REPLY_NEEDED in scores or bool(mail_words.requests(own))
    if not colleague and mail_words.about_our_invoice(subject, own) and scores.keys() & {DocumentType.AP_INVOICE, DocumentType.CREDIT_MEMO}:
        if asks or mail_words.disputes_our_invoice(subject, own):
            return only(DocumentType.REPLY_NEEDED, "About an invoice of yours, not a bill to pay")
        for kind in (DocumentType.AP_INVOICE, DocumentType.CREDIT_MEMO, DocumentType.VENDOR_STATEMENT):
            scores.pop(kind, None)
        scores.setdefault(DocumentType.INTERNAL_FYI, (34, ["About an invoice of yours, not a bill to pay"], []))
    if not colleague and mail_words.pays_you(subject, own) and not mail_words.states_a_bill(own):
        if DocumentType.REMITTANCE_ADVICE not in kinds:
            if asks or mail_words.disputes_our_invoice(subject, own):
                return only(DocumentType.REPLY_NEEDED, "About a payment to you, not a bill to pay")
            return only(DocumentType.REMITTANCE_ADVICE, "They pay you", 86)
    if DocumentType.AR_INVOICE in kinds:
        for kind in (DocumentType.AP_INVOICE, DocumentType.CREDIT_MEMO, DocumentType.VENDOR_STATEMENT, DocumentType.PURCHASE_ORDER):
            scores.pop(kind, None)
    if not attachments and DocumentType.CREDIT_MEMO in scores and mail_words.credit_to_come(own):
        scores.pop(DocumentType.CREDIT_MEMO)  # it is still to come
    if mail_words.wants_a_w9(subject, own) and DocumentType.TAX_DOCUMENT not in kinds and DocumentType.AP_INVOICE not in scores:
        return only(DocumentType.REPLY_NEEDED, "They ask for your W-9")
    if A_QUOTE in says or (not colleague and mail_words.brings_a_quote(subject, own)):
        for kind in (DocumentType.AP_INVOICE, DocumentType.PURCHASE_ORDER, DocumentType.PACKING_SLIP, DocumentType.NOTIFICATION):
            scores.pop(kind, None)
        old = scores.get(DocumentType.REPLY_NEEDED, (45, [], []))
        scores[DocumentType.REPLY_NEEDED] = (old[0], ["A quote to decide on", *old[1]], [*old[2], "quote"])
    if not attachments and DocumentType.AP_INVOICE in scores and mail_words.money_moved(own):
        return only(DocumentType.REPLY_NEEDED if "?" in own else DocumentType.NOTIFICATION, "The money it names has moved: nothing to pay")
    if DocumentType.AP_INVOICE in scores or A_RECEIPT in says:
        if A_RECEIPT in says or mail_words.paid_already(subject, own) or (not attachments and who_owes.ends_at_zero(own) and not mail_words.still_owed(own)):
            return only(DocumentType.NOTIFICATION, "A receipt: it is paid already")
        if DocumentType.AP_INVOICE not in kinds and mail_words.pays_itself(own):
            return only(DocumentType.NOTIFICATION, "It pays itself")
        bare = not (prints_a_sum(own) or _BILLS_RE.search(own) or ATTACHMENT_MENTION_RE.search(own))
        if not attachments and bare and mail_words.tracks_a_parcel(own):
            return only(DocumentType.NOTIFICATION, "A parcel on its way")
        if not attachments and bare and not re.search(r"\d", f"{subject} {own}") and mail_words.leans_on_you(subject, own):
            return only(DocumentType.REPLY_NEEDED, "About invoices, and brings none")
        brings = _SENDS_INVOICE_RE.search(own) or ATTACHMENT_MENTION_RE.search(own)
        if (invoice_known and mail_words.asks_when_paid(subject, own)) or (not (attachments or brings) and mail_words.chases_an_invoice(subject, own)):
            return only(DocumentType.REPLY_NEEDED, "They ask when it will be paid")
    if not attachments and mail_words.paid_already(subject, own) and DocumentType.REPLY_NEEDED not in scores and not scores.keys() & set(_TYPE_PRIORITY[:4]):
        return only(DocumentType.NOTIFICATION, "A receipt: it is paid already")
    if not attachments and not scores and mail_words.pays_itself(own):
        scores[DocumentType.NOTIFICATION] = (36, ["It pays itself"], [])
    if not attachments and DocumentType.REPLY_NEEDED in scores and mail_words.asks_for_a_paper(own):
        for kind in _CLOSE_PAPERS + (_OTHER_PAPERS if colleague else ()):
            if kind == DocumentType.EXPENSE_REPORT and DocumentType.APPROVAL_REQUEST in scores:
                continue  # "could you approve my expense report?" is about the report itself
            if kind in scores and "sender" not in scores[kind][1]:
                scores.pop(kind)


# Kinds that say what an email is about and are no answer to whether it needs the reader: news of a payroll that ran is
# filed under Payroll, and so is a request to run one.
FOR_INFORMATION = frozenset({
    DocumentType.PAYROLL, DocumentType.TAX_DOCUMENT, DocumentType.REMITTANCE_ADVICE, DocumentType.BANK_STATEMENT, DocumentType.EXPENSE_REPORT, DocumentType.AUDIT_REQUEST, DocumentType.AR_INVOICE,
})
_SYSTEM_NEWS = {DocumentType.PAYROLL, DocumentType.WORKPAPER, DocumentType.BANK_RECONCILIATION, DocumentType.EXPENSE_REPORT}
_SALES_TALK = FOR_INFORMATION | {DocumentType.WORKPAPER, DocumentType.BANK_RECONCILIATION, DocumentType.CONTRACT, DocumentType.INSURANCE, DocumentType.NOTIFICATION}
# How soon a date has to be for a notice about it to need the reader now.
SOON = 14
_STATEMENT_READY = when_used(r"\bstatements?\b.{0,40}\b(?:ready|available|online)\b", re.IGNORECASE)
_PAYROLL_WORD = when_used(r"\b(?:payroll|time\s?cards?|time\s?sheets?|paychecks?|direct\s+deposit)\b", re.IGNORECASE)


def _asks_in(own: str) -> bool:
    return bool(own.strip()) and bool(mail_words.open_question(own) or mail_words.requests(own) or mail_words.asks_approval(own))


# "RSVP on our site if interested": come or don't, nobody waits for an answer. One with a day to answer by, or that says
# more after it ("if you are interested in keeping your slot"), does.
_OPEN_INVITATION = when_used(
    r"\b(?:rsvp|register|sign\s+up|join\s+us)\b(?:(?!\b(?:before\b|by\s+(?!e-?mail\b|phone\b|text\b|replying\b)))[^.!?\n]){0,60}"
    r"\bif\s+(?:you(?:'re|\u2019re|\s+are)\s+)?interested\b(?=\s*(?:[.!]|$))", re.I)


# What the money is for, by name or number: it still has to be put against it.
_NAMES_WHAT = when_used(r"\b(?:invoices?|inv|remittance|bill|ref(?:erence)?)\b|#\s*\d|\b[a-z]{2,5}-\d{3,}", re.I)
_NO_ACTION = when_used(r"\bno\s+(?:further\s+)?action\s+(?:is\s+)?(?:needed|required)(?:\s+(?:from|by)\s+you)?\s*(?:[.!]|$)", re.I)


def _who_acts(
    category: DocumentType, said: DocumentType, subject: str, own: str, *, sender: str, colleague: bool, has_files: bool, as_of: date, to_another: bool = False
) -> tuple[DocumentType, list[str]]:
    """Who has to act on an email, whatever it is about: the reader, whom a person asks something ("asks_you") or a
    notice gives a day ("act_by"), or nobody, when it tells what is done ("for_information"). ``said``: what the email's
    own words are, beside its files. ``to_another``: it speaks to someone else and only copies the reader in."""
    if category in {DocumentType.NEWSLETTER, DocumentType.PAYMENT_INSTRUCTION_CHANGE} or said == DocumentType.NEWSLETTER or AUTO_REPLY_RE.search(subject):
        return category, []
    # "Your statement is ready. Please reconcile before month end." is the bank's standing line, not a person asking.
    ready = category == DocumentType.BANK_STATEMENT and not colleague and _STATEMENT_READY.search(subject)
    machine = mail_words.from_a_machine(sender) or said == DocumentType.NOTIFICATION or bool(ready)
    bulk = bool(mail_words.BULK_ADDRESS.search(sender)) or (not colleague and mail_words.pitches(own))
    fresh = _fresh_subject(subject, own)
    words = f"{fresh}\n\n{own}"
    asks = not to_another and not machine and not bulk and bool(mail_words.open_question(words) or mail_words.requests(words) or mail_words.asks_approval(words))
    waits = "" if (colleague and not mail_words.not_begun(own)) or bulk or asks or (machine and mail_words.is_on_its_way(subject, own)) else mail_words.duty(subject, own)
    if waits and not mail_words.must_be_done(waits):
        day = mail_words.duty_day(waits, as_of=as_of) or the_day(own, as_of=as_of)
        if (day is None and not mail_words.tells_you_to(waits)) or (day and (date.fromisoformat(day) - as_of).days > SOON):
            waits = ""
    asks = asks or (colleague and category in _SAY_NOTHING_OF_IT and not (to_another or machine or bulk) and not who_owes.settled(subject, own) and bool(mail_words.told_to_do(own)))
    if asks:
        if category in {DocumentType.OTHER, DocumentType.INTERNAL_FYI}:
            category = DocumentType.REPLY_NEEDED
        return category, ["asks_you"]
    if waits:
        if category in _LOOSE_TYPES | {DocumentType.BANK_STATEMENT} and _PAYROLL_WORD.search(f"{subject}\n{waits}"):
            category = DocumentType.PAYROLL
        elif category in {DocumentType.OTHER, DocumentType.INTERNAL_FYI}:
            category = DocumentType.NOTIFICATION
        return category, ["act_by"]
    if category == DocumentType.OTHER and mail_words.sets_a_time(subject, own):
        return DocumentType.MEETING, []
    if machine and not colleague and category in _SAY_NOTHING_OF_IT | {DocumentType.NOTIFICATION, DocumentType.REPLY_NEEDED} and mail_words.leaves_open(subject, own):
        return DocumentType.NOTIFICATION, ["act_by"]
    if category in _SAY_NOTHING_OF_IT | _ABOUT_A_PAPER and not (to_another or machine or bulk) and not (who_owes.settled(subject, own) or who_owes.is_over(subject, own) or sent_to_many.only_advice(subject, own)) and mail_words.leans_on_you(subject, own):
        return category if category in _ABOUT_A_PAPER else DocumentType.REPLY_NEEDED, ["asks_you"]
    if machine and (category in {DocumentType.OTHER, DocumentType.INTERNAL_FYI} or (category == DocumentType.REPLY_NEEDED and not mail_words.open_question(own))):
        category = DocumentType.NOTIFICATION  # nobody reads an answer to it, and nothing in it is open
    if category == DocumentType.OTHER and colleague and not has_files:
        return DocumentType.INTERNAL_FYI, []  # a colleague's news, which asks nothing
    if machine and not (colleague or has_files) and category in _SYSTEM_NEWS and not mail_words.leaves_open(subject, own):
        return category, ["for_information"]  # a system that names nothing open tells how it went
    if category not in FOR_INFORMATION or (category == DocumentType.BANK_STATEMENT and has_files):
        return category, []
    told = category == DocumentType.AR_INVOICE or mail_words.tells_only(subject, own)
    if category == DocumentType.REMITTANCE_ADVICE:
        told = mail_words.not_here_yet(subject, own) or who_owes.arrives_later(own, as_of=as_of) or (not has_files and (machine and not re.search(r"\binvoice\b|\bremittance\b", f"{subject}\n{own}", re.IGNORECASE)))
        # "We have paid £5,000.00 to your account today. No action is needed.": money told of, with no invoice to put it to.
        told = told or (not has_files and bool(_NO_ACTION.search(own)) and not _NAMES_WHAT.search(f"{subject}\n{own}"))
    if category == DocumentType.TAX_DOCUMENT and mail_words.tax_return_due(subject, own):
        told = False  # a return to file by a day is work, however it is worded
    if has_files and category in {DocumentType.TAX_DOCUMENT, DocumentType.AUDIT_REQUEST, DocumentType.PAYROLL}:
        told = False  # the notice, the list or the register itself came with it
    return category, ["for_information"] if told else []


INVOICE_DOCUMENTS = {DocumentType.AP_INVOICE, DocumentType.AR_INVOICE, DocumentType.CREDIT_MEMO}
DATA_FILE_EXTENSIONS = (".xlsx", ".xlsm", ".xls", ".csv", ".tsv")


def is_data_file(filename: str, content_type: str = "") -> bool:
    """A spreadsheet or CSV: rows of data rather than a document someone wrote."""
    ctype = (content_type or "").lower()
    return (filename or "").lower().endswith(DATA_FILE_EXTENSIONS) or "spreadsheet" in ctype or ctype in {"text/csv", "application/csv"}


# A workbook laid out as one invoice: its own number beside a label once, and a row saying what it comes to. A list
# of invoices has that label as a column's heading, with no number beside it.
_SHEET_OWN_NUMBER = when_used(
    r"(?im)(?:^|\|)[ \t]*(?:[A-Z]{1,3}\d{1,6}:[ \t]*)?inv(?:oice|\.)?[ \t]*(?:number|no\.?|num\.?|#|ref(?:erence)?\.?)[ \t]*:?[ \t]*"
    r"\|[ \t]*(?:[A-Z]{1,3}\d{1,6}:[ \t]*)?[A-Z/-]{0,8}\d[\w/-]{0,20}[ \t]*(?=\||$)"
)
_SHEET_OWN_TOTAL = when_used(r"(?i)\b(?:invoice[ \t]+total|(?:amount|balance|total)[ \t]+(?:now[ \t]+)?due)\b[^\n]*\d")


def _one_invoice_sheet(text: str) -> bool:
    return len(_SHEET_OWN_NUMBER.findall(text)) == 1 and _SHEET_OWN_TOTAL.search(text) is not None


_HEADED_INVOICE = when_used(r"(?im)^[^\S\n]*invoice\b[\s:#]*(?:no\.?|number)?[\s:#]*[\w-]*\d")
# An invoice whose waiver is behind it: "Invoice 311-R ... Due: 1,820.00, Net 30", and only then the waiver's own heading.
_INVOICE_FIRST = when_used(r"\A[^\n]{0,80}\binvoice\b[\s:#]*(?:no\.?|number)?[\s:#]*[\w-]*\d[\s\S]{0,1500}?\b(?:due|total|net\s+\d\d)\b", re.IGNORECASE)


def _waiver_behind(text: str) -> bool:
    first = _INVOICE_FIRST.match(re.sub(r"(?m)^\[[^\]\n]*\]\s*", "", text[:4000]).lstrip())  # without the marks of its pages and parts
    return first is not None and not mail_words.is_a_lien_waiver("", first.group(0)[:300])


_NO_PLAIN_PAPER = _NO_VENDORS_BILL - {DocumentType.APPROVAL_REQUEST, DocumentType.NEWSLETTER, DocumentType.AUDIT_REQUEST} | {DocumentType.AP_INVOICE, DocumentType.PACKING_SLIP}


# What only the slip at the foot of a bill says: it is sent back with a payment that hasn't been made.
_SLIP_TO_SEND_BACK = when_used(
    r"\bamount\s+(?:enclosed|remitted)\b|\b(?:return|send|include|enclose)\b[^.\n]{0,60}\bwith\s+your\s+(?:payment|remittance|che(?:ck|que))\b",
    re.IGNORECASE,
)


# The heading of a credit application or a budget: what is printed on one (a bank balance, a year's sales, what may be
# spent) is no amount that anyone owes.
_APPLICATION_HEAD = when_used(
    r"(?:\bcredit\s+(?:account\s+)?application\b|\bapplication\s+for\s+(?:a\s+)?(?:(?:business|commercial|trade)\s+)?credit\b)(?!\s+(?:fee|charge))", re.IGNORECASE)
# With a year or a word for what it is the budget of: "Budget" alone is also in companies' names.
_BUDGET_HEAD = when_used(
    r"^(?!.*\bbudget\s+(?:billing|plan|payment))(?=.*(?:\b(?:FY\s?\d{2,4}|20\d\d)\b|\b(?:operating|annual|departmental?|capital|project|marketing|proposed|draft)\b|\bbudget\s+(?:summary|proposal|request)\b))"
    r"[\w &'/.-]{0,40}\bbudget\b(?:[\s:-]*(?:FY\s?\d{2,4}|20\d\d|summary|proposal|request|draft|for\s+[\w &-]{1,30}))*\s*$", re.IGNORECASE)
# What a bill says of itself, whatever its heading.
_SAYS_BILL = when_used(r"\b(?:amount|balance|total|premium|payment)\s+due\b|\binvoice\s*(?:no\b|number|#|date)|^\W{0,200}(?:tax\s+)?invoice\W*$|\bplease\s+(?:remit|pay)\b|\bchecks?\s+payable\b", re.IGNORECASE | re.MULTILINE)


def asks_no_sum(text: str) -> bool:
    """Whether a file is a credit application or a budget, by its heading, and says nothing a bill says."""
    text = normalize_text(text[:4000])
    head = [line.strip() for line in text.splitlines() if line.strip() and not re.fullmatch(r"\[[\w ]+\]", line.strip())][:3]  # not "[page 1]"
    return any(len(line) <= 70 and (_APPLICATION_HEAD.search(line) or _BUDGET_HEAD.search(line)) for line in head) and not _SAYS_BILL.search(text)


def classify_document(
    *,
    subject: str = "",
    body: str = "",
    filename: str = "",
    sender: str = "",
    extracted_text: str = "",
    content_type: str = "",
    has_text: bool | None = None,
    empty: bool = False,
    payment_rule: bool = True,
    own_domains: frozenset[str] | set[str] = frozenset(),
    received_at: datetime | str = "",
) -> Classification:
    """``received_at``: when its email came, which a day on it is read against. ``payment_rule=False`` leaves bank-change wording to the fraud check in ``fraud.py``. ``empty``: the file has no
    bytes. ``own_domains``: the user's own mail domains, to tell their company's invoice or pay application from one to pay."""
    if empty and not extracted_text.strip():
        # Its name says what it was meant to be ("statement.pdf"), but there is nothing in it to work on.
        return Classification(DocumentType.OTHER, 0.2, ["empty file"], importance=Importance.LOW, importance_score=20)
    scores = score_rules(
        subject=subject,
        body=body,
        filename=filename,
        sender=sender,
        extracted_text=extracted_text,
        payment_rule=payment_rule,
    )
    if DocumentType.PAYMENT_INSTRUCTION_CHANGE not in scores and (app := payapp.read(extracted_text)):
        # A bill in its own form, as a workbook too, whatever other words are on it.
        if payapp.is_ours(app, own_domains):
            return Classification(DocumentType.AR_INVOICE, 0.9, ["your own pay application"])
        return Classification(DocumentType.AP_INVOICE, 0.9, ["a pay application"])
    if DocumentType.AP_INVOICE in scores and _sent_with_a_meeting(filename, extracted_text) and _meeting_about_bills(subject, body):
        scores.pop(DocumentType.AP_INVOICE)  # the agenda of a meeting about invoices, or the invitation itself
    if DocumentType.AP_INVOICE in scores and (only_mentions_an_invoice(subject, body, own_file=True) or mail_words.invoice_to_come(body) or plain_bills.no_bill_yet(own_words(normalize_text(body))) or (extracted_text.strip() and not _BILL_WORD.search(subject) and _names_no_bill(subject, own_words(normalize_text(body))))):
        # A logo on an out-of-office reply, a newsletter's PDF: "invoice" is only in the email's words.
        if DocumentType.AP_INVOICE not in score_rules(subject="", body="", filename=filename, extracted_text=extracted_text, payment_rule=False):
            scores.pop(DocumentType.AP_INVOICE)
    if scores.keys() >= {DocumentType.AP_INVOICE, DocumentType.CONTRACT} and not re.search(r"\binvoice", filename, re.IGNORECASE):
        # An engagement letter whose "invoices will be rendered as work progresses" brings none.
        text = normalize_text(extracted_text)
        if _NO_INVOICE_YET_RE.search(text) and not (_BILLS_RE.search(_NO_INVOICE_YET_RE.sub(" ", text)) or _NAMED_INVOICE_RE.search(text)):
            scores.pop(DocumentType.AP_INVOICE)
    # What the email asks is not what its file is.
    scores.pop(DocumentType.REPLY_NEEDED, None)
    no_sum = asks_no_sum(extracted_text)
    if no_sum:
        scores.pop(DocumentType.AP_INVOICE, None)  # "Terms: Net 30" on a credit application
    if scores.keys() >= {DocumentType.AP_INVOICE, DocumentType.REMITTANCE_ADVICE} and _SLIP_TO_SEND_BACK.search(extracted_text) and not PAID_TO_US_RE.search(extracted_text):
        scores.pop(DocumentType.REMITTANCE_ADVICE)  # a bill with a slip at its foot to send back with the payment
    if scores.keys() >= {DocumentType.AP_INVOICE, DocumentType.TAX_DOCUMENT} and (headed := _HEADED_INVOICE.search(extracted_text[:600])) and not mail_words.is_a_w9("", extracted_text[: headed.end()]) and re.search(r"\bw-?9\b", extracted_text, re.IGNORECASE):
        scores.pop(DocumentType.TAX_DOCUMENT)  # an invoice whose second page is the vendor's W-9
    if (not scores.keys() & _NO_PLAIN_PAPER or scores.keys() in ({DocumentType.AP_INVOICE, DocumentType.VENDOR_STATEMENT}, {DocumentType.AP_INVOICE, DocumentType.BANK_STATEMENT})) and not is_data_file(filename, content_type) and not _is_our_invoice(extracted_text, own_domains) and not _sent_out(sender, body, own_domains, subject):
        if plain_bills.of_paper(normalize_text(subject), own_words(normalize_text(body)), filename, extracted_text):
            return Classification(DocumentType.AP_INVOICE, 0.8, [plain_bills.REASON])
    if not no_sum and _asks_a_sum(scores, subject=subject, body=body, sender=sender, filename=filename, text=extracted_text, content_type=content_type, own_domains=own_domains, as_of=_day_of(received_at)):
        return Classification(DocumentType.AP_INVOICE, 0.8, [plain_bills.REASON])
    if DocumentType.PAYMENT_INSTRUCTION_CHANGE not in scores:
        if mail_words.is_a_lien_waiver(filename, extracted_text) and not (DocumentType.AP_INVOICE in scores and _waiver_behind(extracted_text)):
            return Classification(DocumentType.CONTRACT, 0.8, [A_WAIVER], importance=Importance.LOW, importance_score=30)
        if DocumentType.AP_INVOICE in scores and (_is_our_invoice(extracted_text, own_domains) or _sent_out(sender, body, own_domains, subject)):
            return Classification(DocumentType.AR_INVOICE, 0.8, ["your own invoice, not a bill"], importance=Importance.LOW, importance_score=30)
    if DocumentType.AP_INVOICE in scores and (kind := _not_an_invoice(subject, body, filename, extracted_text)):
        return Classification(DocumentType.OTHER, 0.6, [kind], importance=Importance.LOW, importance_score=20)
    if not scores:
        ctype = (content_type or "").lower()
        name = (filename or "").lower()
        if ctype.startswith("image/") or name.endswith((".png", ".jpg", ".jpeg", ".tif", ".tiff")):
            return Classification(DocumentType.IMAGE_SCAN, 0.45, ["image attachment"], importance=Importance.MEDIUM, importance_score=35)
        if name.endswith((".xlsx", ".xlsm", ".csv")) or "spreadsheet" in ctype:
            return Classification(DocumentType.SPREADSHEET, 0.4, ["spreadsheet without a stronger document type"], importance=Importance.MEDIUM, importance_score=40)
        if has_text is False and ("pdf" in ctype or name.endswith((".pdf", ".gif", ".bmp", ".webp", ".heic", ".heif"))):
            # Its pages are pictures. Another file with no text (a program, an empty one) is no scan.
            return Classification(DocumentType.IMAGE_SCAN, 0.3, ["no extractable text"], importance=Importance.LOW, importance_score=25)
        asks = _letter_asks(extracted_text, name)
        return Classification(DocumentType.OTHER, 0.2, [A_LETTER if asks else "no stronger pattern matched"], importance=Importance.LOW, importance_score=20)

    best_type, (weight, reasons, flags) = max(scores.items(), key=lambda item: item[1][0])
    if best_type in INVOICE_DOCUMENTS and is_data_file(filename, content_type) and "filename" not in reasons and not _one_invoice_sheet(extracted_text) and not re.search(r"(?i)\bnet\s+due\s+this\s+(?:request|application|draw)\b", extracted_text):
        # A workbook or CSV with an "Invoice" column lists invoices; it is one only when its name or the email says so.
        if best_type not in score_rules(subject=subject, body=body, sender=sender):
            rest = {kind: score for kind, score in scores.items() if kind not in INVOICE_DOCUMENTS}
            if not rest:
                return Classification(DocumentType.SPREADSHEET, 0.4, ["a list of invoices, not an invoice"], importance=Importance.MEDIUM, importance_score=40)
            best_type, (weight, reasons, flags) = max(rest.items(), key=lambda item: item[1][0])
    confidence = min(0.98, 0.35 + weight / 180)
    if best_type == DocumentType.VENDOR_STATEMENT and (who_owes.ends_at_zero(extracted_text) or who_owes.nothing_open_by_age(extracted_text)):
        reasons = [*reasons, NOTHING_OPEN]
    if best_type == DocumentType.TAX_DOCUMENT and mail_words.is_a_w9(filename, extracted_text):
        flags = ["vendor_form"]
    return Classification(
        document_type=best_type,
        confidence=round(confidence, 2),
        reasons=reasons,
        flags=flags,
    )


def _day_of(received_at: datetime | str) -> date:
    try:
        return date.fromisoformat(str(received_at)[:10])
    except ValueError:
        return date.today()


def _asks_a_sum(
    scores: dict, *, subject: str, body: str, sender: str, filename: str, text: str, content_type: str, own_domains: frozenset[str] | set[str], as_of: date
) -> bool:
    """Whether a file no rule takes for a bill asks for a sum all the same (asked_sums.py): a permit's fee, a deposit, a pro forma
    to be paid before it ships."""
    from controller_inbox import asked_sums

    none = _NO_PLAIN_PAPER - {DocumentType.AP_INVOICE}
    if mail_words.is_a_quote("", text):
        none -= {DocumentType.PACKING_SLIP}  # a pro forma whose email says that the packing list will follow
    if scores.keys() & none or not text.strip() or is_data_file(filename, content_type) or _sent_out(sender, body, own_domains, subject):
        return False
    if DocumentType.AP_INVOICE in scores and _not_an_invoice(subject, body, filename, text) != A_QUOTE:
        return False  # it is an invoice already, or paid
    subject, own = normalize_text(subject), own_words(normalize_text(body))
    colleague = (sender or "").rpartition("@")[2].strip(" >").lower() in own_domains
    if (colleague and not asked_sums.leaves_it_to_you(own, paper=True)) or mail_words.pays_itself(own) or mail_words.paid_already(subject, own):
        return False
    asks = asked_sums.on_paper(filename, normalize_text(text), as_of=as_of, ours=own_domains, need_day=not re.search(r"\b(?:deposit|advance|prepa\w+|paid)\b", own, re.IGNORECASE))
    return asks is not None


def _letter_asks(text: str, name: str) -> bool:
    """Whether a file no rule places is a letter with a request and a day: a scan from the copier whose email says nothing."""
    from controller_inbox.extract import asked_by

    text = normalize_text(text)[:20_000]
    if not text or name.endswith(DATA_FILE_EXTENSIONS) or mail_words.sells(text):
        return False
    return any(asked_by(part, as_of=date(2000, 1, 1)) for part in mail_words.requests(text) if len(part) <= 500)


def classify_email(
    *,
    subject: str,
    body: str,
    sender: str,
    outlook_importance: str,
    attachments: list[Classification],
    fields: ExtractedFields,
    as_of: date,
    high_amount: float = 10_000,
    vip_senders: list[str] | None = None,
    has_attachments: bool = False,
    duplicate_invoice: bool = False,
    finance: bool = True,
    fraud: str | None = None,
    invitation: str = "",
    colleague: bool = False,
    only_invitation: bool = False,
    invoice_known: bool = False,
    pay_hold: bool = False,
    readers: frozenset[str] | set[str] = frozenset(),
    filenames: tuple[str, ...] = (),
    owed: plain_bills.PlainBill | None = None,
    me: str = "",
    went_to: tuple[str, ...] = (),
    whole_body: str | None = None,
) -> Classification:
    """Pick the email's category and importance.

    ``fraud`` is the level from ``fraud.assess``. When it is given, only a
    ``high`` check makes the email a payment-instruction change; without it the
    bank-change wording rule decides on its own. ``invitation`` is what the email's
    invitation is (its METHOD, ``calendar_events.invitation_method``): an email with
    one is about a meeting, whatever its subject says, unless it is mail of a kind
    that matters more (an invoice with an invitation for the call about it). ``only_invitation``: it brings no file but
    the invitation, so it is a meeting whatever the meeting is about. ``colleague``: the sender is at the company it was
    sent to. ``invoice_known``: another email brings the invoice this one names. ``pay_hold``: a colleague asks to hold a
    payment (pay_word.py), which is about a bill and is no bill or credit itself when no file comes with it. ``readers``: the
    addresses at the user's own company that it was sent to. ``filenames``: what its files are called. ``owed``: the bill
    it is in plain words, without "invoice" and a number (plain_bills.py). ``me``: the reader's own address, where it is
    known, and ``went_to`` everyone's it went to, to tell a letter to one of the others (who_is_asked.py).
    """
    # ``whole_body``: all of a very long email, where ``body`` is only its top and end (``read_part``).
    if fraud is not None:
        attachments = [item for item in attachments if item.document_type != DocumentType.PAYMENT_INSTRUCTION_CHANGE]
    attachment_types = [item.document_type for item in attachments]
    combined_flags: list[str] = []
    for item in attachments:
        combined_flags.extend(item.flags)
    if fraud is not None:
        combined_flags = [flag for flag in combined_flags if flag not in {"fraud_risk", "do_not_process"}]
    email_scores = score_rules(subject=subject, body=body, sender=sender, extracted_text="", payment_rule=fraud is None)
    if DocumentType.AP_INVOICE in email_scores and not attachments:
        others = _PAPERS & set(email_scores)
        if only_mentions_an_invoice(subject, body, colleague=colleague) or (others and not brings_an_invoice(subject, body)):
            email_scores.pop(DocumentType.AP_INVOICE)
    own = own_words(normalize_text(body))
    # What it puts to somebody else by name is not for the reader.
    ours = for_whom.for_reader(own, normalize_text(body), readers)
    _settle_mail(email_scores, normalize_text(subject), own, attachments, colleague=colleague, invoice_known=invoice_known)
    if not (colleague or attachments or fields.primary_invoice) and mail_words.pitches(own) and not mail_words.states_a_bill(own) and not mail_words.owes_by_a_day(own):
        for kind in (DocumentType.REPLY_NEEDED, DocumentType.AP_INVOICE):  # "our payment terms", "share your drawings": a stranger's offer
            email_scores.pop(kind, None)
    # A meeting about invoices, with no number, sum or file of one: nothing to enter.
    # One the fraud check doubts keeps the kind that shows it is about money.
    if DocumentType.AP_INVOICE in email_scores and fraud not in {"high", "caution"} and (invitation or DocumentType.MEETING in email_scores) and not (
        fields.amounts or fields.invoice_numbers or DocumentType.AP_INVOICE in attachment_types or _says_one_is_here(own)
    ):
        email_scores.pop(DocumentType.AP_INVOICE)
        email_scores.setdefault(DocumentType.MEETING, (50, ["Meeting invitation"], []))
    theirs = who_is_asked.somebody_else(normalize_text(subject), own, normalize_text(body), me, went_to)
    to_another = theirs or mail_asks.speaks_to_another(own, readers) or (for_whom.only_copied(own, body, readers) and not _asks_in(ours))
    if to_another:  # the file it asks somebody else to approve
        attachments = [item for item in attachments if item.document_type not in _ASKS_FOR]
        attachment_types = [item.document_type for item in attachments]
        combined_flags = [flag for item in attachments for flag in item.flags if fraud is None or flag not in {"fraud_risk", "do_not_process"}]
    if ours != own and not _asks_in(ours) and for_whom.is_copied(own, body, readers):
        email_scores.pop(DocumentType.REPLY_NEEDED, None)
        email_scores.pop(DocumentType.APPROVAL_REQUEST, None)
        to_another = to_another or _asks_in(own)
    if to_another:
        email_scores.pop(DocumentType.REPLY_NEEDED, None)
        email_scores.pop(DocumentType.APPROVAL_REQUEST, None)
    given = for_whom.given_to(own, readers)
    if given and not to_another:
        email_scores.setdefault(DocumentType.REPLY_NEEDED, (45, ["It gives you something to do"], []))
    if not attachments and mail_asks.passes_on_a_bill(normalize_text(subject), normalize_text(body), own):
        email_scores[DocumentType.AP_INVOICE] = (84, ["It passes on a bill and asks to have it paid"], [])
    if not colleague and DocumentType.AP_INVOICE in email_scores and DocumentType.AP_INVOICE not in attachment_types and who_owes.answers_your_invoice(sender, normalize_text(body), own):
        email_scores.pop(DocumentType.AP_INVOICE)
        email_scores.setdefault(DocumentType.REPLY_NEEDED, (60, ["About an invoice of yours, not a bill to pay"], []))
    blocks = _NO_VENDORS_BILL if colleague else _NO_VENDORS_BILL - {DocumentType.EXPENSE_REPORT}  # an outsider's "mileage" is on their bill
    if owed and owed.laid_out:
        blocks = blocks - {DocumentType.NEWSLETTER, DocumentType.AUDIT_REQUEST}
    if owed and not to_another and set(attachment_types) <= _NO_KIND and not (blocks & {max(email_scores, key=lambda kind: email_scores[kind][0])} if email_scores else ()):
        email_scores[DocumentType.AP_INVOICE] = (max([90, *(score[0] + 1 for score in email_scores.values())]), [plain_bills.REASON], [])
    else:
        owed = None
    if email_scores:
        email_type, (weight, reasons, flags) = max(email_scores.items(), key=lambda item: item[1][0])
        combined_flags.extend(flags)
    else:
        email_type, weight, reasons = DocumentType.OTHER, 0, []

    if DocumentType.AP_INVOICE in attachment_types:
        # A vendor's W-9 sent along with their bill: the email is the bill, to be paid.
        attachment_types = [item.document_type for item in attachments if not (item.document_type == DocumentType.TAX_DOCUMENT and "vendor_form" in item.flags)]
    if attachment_types:
        ranked = _rank_types(attachment_types)
        primary = ranked[0]
        if len(set(attachment_types)) > 1 and ranked[0] != DocumentType.PAYMENT_INSTRUCTION_CHANGE:
            category = DocumentType.MIXED if len(set(t for t in attachment_types if t not in {DocumentType.OTHER, DocumentType.SPREADSHEET, DocumentType.IMAGE_SCAN})) > 1 else primary
            if category == DocumentType.MIXED:
                # Keep a useful primary if one attachment is clearly the point of the email.
                if _type_rank(primary) <= _type_rank(DocumentType.AP_INVOICE):
                    category = primary
        else:
            category = primary
        if set(attachment_types) <= _NO_KIND and (owed or BACK_PAY in reasons or (email_type == DocumentType.AP_INVOICE and mail_words.sends_a_bill(own)) or email_type in _ASKS_FOR or (category == DocumentType.OTHER and email_type != DocumentType.AP_INVOICE)):
            category = email_type  # the files say nothing of what the email is for, and its words do
        confidence = max((item.confidence for item in attachments), default=0.5)
        reasons = [f"attachment:{item.document_type.value}" for item in attachments] + reasons
    else:
        category = email_type
        confidence = min(0.9, 0.3 + weight / 180) if weight else 0.25

    to_act = ours if _asks_in(ours) else mail_words.NOT_BEGUN.sub("", own) if for_whom.is_anothers(own, readers) else own
    kind, told = _who_acts(
        category, email_type, normalize_text(subject), to_act, sender=sender, colleague=colleague, has_files=bool(attachments), as_of=as_of, to_another=to_another
    )
    if given and not told and not to_another:
        told = ["asks_you"]
    if not told and not to_another and fraud not in {"high", "caution"} and category in _SAY_NOTHING_OF_IT | {DocumentType.NOTIFICATION} and not mail_words.from_a_machine(sender):
        if any(A_LETTER in item.reasons for item in attachments) and not mail_words.wants_nothing(own):
            told = ["asks_you"]
        elif mail_asks.hands_on(subject, body, own):
            told = ["asks_you"]
            kind = DocumentType.REPLY_NEEDED if kind in _SAY_NOTHING_OF_IT else kind
        elif (
            kind in _SAY_NOTHING_OF_IT and not (colleague or invitation or mail_words.BULK_ADDRESS.search(sender) or AUTO_REPLY_RE.search(subject)) and len(own.split()) >= 7
            and not (who_owes.settled(subject, own) or who_owes.is_over(subject, own) or who_owes.tells_how_invoices_come(own) or mail_words.sells(own) or mail_words.pitches(own) or mail_words.to_everybody(own) or sent_to_many.only_advice(subject, own) or mail_words.says_nothing_is_wanted(subject, own) or _OPEN_INVITATION.search(own)
                     or (mail_words.is_on_its_way(subject, own) and not mail_words.leaves_open(subject, own)))  # "Your order has been dispatched"
            and (len(own.split()) >= 25 or not mail_words.is_news(subject, own) or any(one.weight == 3 for one in days_said(own, as_of=as_of)))
        ):
            told = ["asks_you"]  # someone outside writes to the reader and it doesn't sound like news: better read than missed
    if theirs and set(attachment_types) <= _NO_KIND | _ASKS_FOR:
        told = ["for_information"]
        kind = kind if kind not in INVOICE_DOCUMENTS | {DocumentType.REPLY_NEEDED} else DocumentType.INTERNAL_FYI
    elif to_another and not told and category in _SAY_NOTHING_OF_IT | {DocumentType.AP_INVOICE, DocumentType.CREDIT_MEMO} and not (set(attachment_types) & INVOICE_DOCUMENTS):
        told = ["for_information"]
        kind = kind if kind not in INVOICE_DOCUMENTS else DocumentType.INTERNAL_FYI
    if not (mail_words.open_question(own) or mail_words.leans_on_you(subject, own)) and any(
        NOTHING_OPEN in item.reasons or (A_RECEIPT in item.reasons and len(attachments) == 1 and not colleague) for item in attachments
    ) and category in {DocumentType.VENDOR_STATEMENT, DocumentType.BANK_STATEMENT, *_LOOSE_TYPES}:
        told = ["for_information"]
    if colleague and category == DocumentType.VENDOR_STATEMENT and not _asks_in(own) and who_owes.checked_by_a_colleague(own):
        told = ["for_information"]
    if colleague and category == DocumentType.BANK_RECONCILIATION and not (told or attachments or _asks_in(own)) and mail_words.found_and_ties(subject, own):
        told = ["for_information"]
    if not told and category in _SAY_NOTHING_OF_IT | {DocumentType.CONTRACT} and not mail_words.from_a_machine(sender) and mail_asks.answers_what_waits(body, own, readers):
        told = ["answers_you"]
        kind = DocumentType.REPLY_NEEDED if category in _SAY_NOTHING_OF_IT else category
    if not told and attachments and category in _NO_KIND | {DocumentType.INTERNAL_FYI} and not mail_words.from_a_machine(sender) and mail_asks.hands_over_receipts(subject, own, filenames):
        kind, told = DocumentType.EXPENSE_REPORT, ["receipts"]
    if _came_back(subject, sender):
        told = ["asks_you"]  # to send it again
    if fraud in {"high", "caution"}:
        # One the fraud check doubts is never put aside as news or as a meeting.
        told = [flag for flag in told if flag != "for_information"]
        kind = category if kind == DocumentType.MEETING else kind
    category = kind
    combined_flags.extend(told)
    # One the fraud check doubts keeps the kind that shows it is about money.
    doubted = fraud in {"high", "caution"} or category == DocumentType.PAYMENT_INSTRUCTION_CHANGE
    if invitation and (category in _LOOSE_TYPES | {DocumentType.MEETING} or (only_invitation and not doubted)):
        if category not in _LOOSE_TYPES | {DocumentType.MEETING}:
            combined_flags = []  # "audit", "deadline": what the meeting is about, not what this email is
        category = DocumentType.MEETING
        confidence = max(confidence, 0.8)
        reasons.append(_INVITATION_REASONS.get(invitation, "Meeting invitation"))

    if not_opened(body):
        combined_flags.append("not_read")

    # "Please find attached" in the quoted email a reply carries is no file this one forgot.
    from controller_inbox.extract import ATTACHMENT_MENTION_RE

    if fields.mentions_attachment and not has_attachments and ATTACHMENT_MENTION_RE.search(mail_asks.without_your_file(f"{subject}\n{own_words(body)}")):
        combined_flags.append("missing_attachment")
        reasons.append("Email says something is attached, but no attachment was found")

    # A credit memo with no number of its own names only the invoice it is for: that is no second copy of it.
    if duplicate_invoice and category in _INVOICE_TYPES and (category != DocumentType.CREDIT_MEMO or fields.credit_number):
        combined_flags.append("duplicate_invoice")
        reasons.append("Invoice number already seen on another email")

    if pay_hold:
        if not attachments and category in {DocumentType.CREDIT_MEMO, DocumentType.AP_INVOICE, DocumentType.INTERNAL_FYI}:
            category = DocumentType.OTHER
        combined_flags.append("pay_hold")

    if fraud == "high" or category == DocumentType.PAYMENT_INSTRUCTION_CHANGE or "fraud_risk" in combined_flags:
        combined_flags.extend(["fraud_risk", "do_not_process"])
        category = DocumentType.PAYMENT_INSTRUCTION_CHANGE
    elif fraud == "caution":
        combined_flags.append("payment_caution")
        # A request to pay new bank details that was cleared as not fraud (or comes from someone trusted) is still a
        # request to send money: filed with wire requests, not as other mail. Only a "high" check blocks it.
        if category in _LOOSE_TYPES and DocumentType.PAYMENT_INSTRUCTION_CHANGE in score_rules(subject=subject, body=whole_body or body, sender=sender, payment_rule=True):
            category = DocumentType.WIRE_ACH_REQUEST
            reasons.append("Asks to pay changed bank details: confirm by phone before paying")

    scoring = dict(
        fields=fields,
        outlook_importance=outlook_importance,
        sender=sender,
        as_of=as_of,
        high_amount=high_amount,
        vip_senders=vip_senders or [],
        subject=subject,
        body=body,
        finance=finance,
    )
    importance, score, imp_reasons = _importance(category=category, flags=combined_flags, **scoring)
    return Classification(
        document_type=category,
        confidence=round(confidence, 2),
        reasons=list(dict.fromkeys(reasons)),
        flags=list(dict.fromkeys(combined_flags)),
        importance=importance,
        importance_score=score,
        importance_reasons=imp_reasons,
        scoring=scoring,
    )


_OF_A_MEETING = when_used(r"(?i)\.ics$|(?<![a-z])agenda(?![a-z])|^(?:logo|signature)\d{0,2}\.(?:png|jpe?g|gif|bmp|svg)$")

_INVOICE_SENT = when_used(r"(?i)\b(?:sent|sending|send|enclosed|here\s+is|here['\u2019]s)\s+(?:you\s+)?(?:the|our|an?|your|my)\s+(?:[\w-]+\s+){0,2}(?:invoice|bill)\b")


def _has_a_figure(text: str) -> bool:
    """Whether a text names an invoice number or a sum."""
    from controller_inbox.extract import AMOUNT_WORDS_RE, INVOICE_BARE_RE, INVOICE_RE, prints_a_sum

    return prints_a_sum(text) or any(found.search(text) for found in (INVOICE_RE, INVOICE_BARE_RE, AMOUNT_WORDS_RE))


def _sent_with_a_meeting(filename: str, text: str) -> bool:
    """A file that is plainly the invitation, an agenda or a signature's logo. Any other may be the bill, read badly."""
    return bool(_OF_A_MEETING.search(filename) or re.match(r"\W*(?:meeting\s+)?agenda\b", text, re.I)) and not _has_a_figure(text)


def _says_one_is_here(own: str) -> bool:
    from controller_inbox.extract import ATTACHMENT_MENTION_RE

    return bool(_SENDS_INVOICE_RE.search(own) or _INVOICE_SENT.search(own) or ATTACHMENT_MENTION_RE.search(own) or mail_words.sends_a_bill(own))


def _meeting_about_bills(subject: str, body: str) -> bool:
    """An email that asks the reader to a call or a meeting and names no invoice number or sum: its files are an agenda,
    a signature's logo, the invitation itself. A file that is an invoice says so itself."""
    own = own_words(normalize_text(body))
    if DocumentType.MEETING not in score_rules(subject=subject, body=body, payment_rule=False):
        return False
    return not (_has_a_figure(f"{normalize_text(subject)}\n{own}") or _says_one_is_here(own))


_INVOICE_TYPES = {
    DocumentType.AP_INVOICE,
    DocumentType.AR_INVOICE,
    DocumentType.CREDIT_MEMO,
    DocumentType.MIXED,
}


_TYPE_PRIORITY = [
    DocumentType.PAYMENT_INSTRUCTION_CHANGE,
    DocumentType.TAX_DOCUMENT,
    DocumentType.AUDIT_REQUEST,
    DocumentType.WIRE_ACH_REQUEST,
    DocumentType.AP_INVOICE,
    DocumentType.BANK_STATEMENT,
    DocumentType.BANK_RECONCILIATION,
    DocumentType.PAYROLL,
    DocumentType.REMITTANCE_ADVICE,
    DocumentType.CREDIT_MEMO,
    DocumentType.VENDOR_STATEMENT,
    DocumentType.EXPENSE_REPORT,
    DocumentType.PURCHASE_ORDER,
    DocumentType.CONTRACT,
    DocumentType.WORKPAPER,
    DocumentType.AR_INVOICE,
    DocumentType.INSURANCE,
    DocumentType.PACKING_SLIP,
    DocumentType.SPREADSHEET,
    DocumentType.IMAGE_SCAN,
    DocumentType.APPROVAL_REQUEST,
    DocumentType.REPLY_NEEDED,
    DocumentType.MEETING,
    DocumentType.NEWSLETTER,
    DocumentType.NOTIFICATION,
    DocumentType.INTERNAL_FYI,
    DocumentType.OTHER,
]


def _type_rank(doc_type: DocumentType) -> int:
    try:
        return _TYPE_PRIORITY.index(doc_type)
    except ValueError:
        return len(_TYPE_PRIORITY)


def _rank_types(types: list[DocumentType]) -> list[DocumentType]:
    return sorted(types, key=_type_rank)


def _importance(
    *,
    category: DocumentType,
    flags: list[str],
    fields: ExtractedFields,
    outlook_importance: str,
    sender: str,
    as_of: date,
    high_amount: float,
    vip_senders: list[str],
    subject: str,
    body: str,
    finance: bool = True,
) -> tuple[Importance, int, list[str]]:
    score = 30
    reasons: list[str] = []
    blob = f"{subject}\n{own_words(body)}".lower()
    sender_low = (sender or "").lower()

    if "fraud_risk" in flags or category == DocumentType.PAYMENT_INSTRUCTION_CHANGE:
        return Importance.CRITICAL, 100, ["Possible payment-instruction / BEC fraud — verify by a known phone number"]

    if "for_information" in flags:
        category = DocumentType.INTERNAL_FYI  # what it is about is done, whatever it is filed under
    if "act_by" in flags:
        score += 40 if category in {DocumentType.NOTIFICATION, DocumentType.OTHER} else 10
        reasons.append("It says something has to be done by you")
    asked = 16 if "asks_you" in flags and category not in {DocumentType.REPLY_NEEDED, DocumentType.APPROVAL_REQUEST} else 0
    if asked:
        score += asked
        reasons.append("Someone is waiting on your reply")
    if category == DocumentType.TAX_DOCUMENT and "vendor_form" in flags:
        score += 10
        reasons.append("A vendor's W-9")
    elif category == DocumentType.TAX_DOCUMENT:
        score += 40
        reasons.append("Tax notice / filing document")
    if category == DocumentType.AUDIT_REQUEST:
        score += 35
        reasons.append("Auditor request")
    if category == DocumentType.WIRE_ACH_REQUEST:
        score += 32
        reasons.append("Outgoing payment request")
    if category == DocumentType.AP_INVOICE:
        score += 18
        reasons.append("Vendor invoice to enter / schedule")
    if category == DocumentType.PAYROLL:
        score += 22
        reasons.append("Payroll")
    if category == DocumentType.BANK_STATEMENT:
        score += 12
        reasons.append("Bank statement to reconcile")
    if category == DocumentType.VENDOR_STATEMENT:
        score += 12
        reasons.append("Vendor statement to check against AP")
    if category == DocumentType.REMITTANCE_ADVICE:
        score += 14
        reasons.append("Cash to apply")
    if category == DocumentType.APPROVAL_REQUEST:
        score += 24
        reasons.append("Waiting on your approval")
    if category == DocumentType.REPLY_NEEDED:
        score += 16
        reasons.append("Someone is waiting on your reply")
    if category == DocumentType.MEETING:
        score += 6
        reasons.append("Meeting or calendar change")
    if category == DocumentType.NOTIFICATION:
        score -= 18
        reasons.append("Automated notification")
    if category in {DocumentType.NEWSLETTER, DocumentType.INTERNAL_FYI}:
        score -= 20
        reasons.append("Informational / newsletter")
    if "pay_hold" in flags:
        score += 32
        reasons.append("A colleague asked you to hold a payment")
    if "not_read" in flags:
        score += 15
        reasons.append("Couldn't be read here: open it in Outlook")
    if "missing_attachment" in flags:
        score += 15
        reasons.append("Claimed attachment is missing")
    if "duplicate_invoice" in flags:
        score += 20
        reasons.append("Possible duplicate invoice")

    # A certificate's figures are limits of cover, and a W-9 has none.
    amount = None if category == DocumentType.INSURANCE or "for_information" in flags else fields.primary_amount
    if amount is not None and amount >= high_amount:
        score += 18
        reasons.append(f"Amount {fields.amount_text(amount)} is at or above the review threshold")
    if amount is not None and amount >= high_amount * 5:
        score += 10
        reasons.append("Very large amount")

    # A statement's dates are those of the invoices on it.
    if fields.primary_due and category != DocumentType.VENDOR_STATEMENT:
        try:
            due = date.fromisoformat(fields.primary_due)
            days = (due - as_of).days
            if days < 0:
                score += 25
                reasons.append(f"Past due ({day_words(due.isoformat())})")
                flags.append("overdue")
            elif days == 0:
                score += 22
                reasons.append("Due today")
            elif days <= 3:
                score += 16
                reasons.append(f"Due {day_words(due.isoformat())}")  # the day itself: "in 2 days" is wrong tomorrow
            elif days <= 7:
                score += 10
                reasons.append("Due within a week")
        except ValueError:
            pass

    last_day = _month_end(as_of)
    days_to_close = (last_day - as_of).days
    if finance and days_to_close <= 7 and (
        category
        in {
            DocumentType.BANK_STATEMENT,
            DocumentType.BANK_RECONCILIATION,
            DocumentType.WORKPAPER,
            DocumentType.AP_INVOICE,
            DocumentType.PAYROLL,
        }
        or "month_end" in flags
        or re.search(r"\bclose\b|month[- ]end", blob)
    ):
        score += 12
        reasons.append(f"Close to month-end ({day_words(last_day.isoformat())})")
        flags.append("month_end")

    if (outlook_importance or "").lower() == "high":
        score += 10
        reasons.append("Sender marked the message as high importance in Outlook")

    # The built-in domains match by domain ("ey.com" is not surveymonkey.com). The user's entries are looked for
    # anywhere in the address, as Settings.vip_list promises ("maya.chen"), unless written "@taz.com".
    if any(_sender_hit(sender_low, needle) for needle in VIP_DEFAULT) or any(
        _sender_hit(sender_low, needle[1:]) if needle.startswith("@") and "." in needle else needle in sender_low
        for needle in (str(n).strip().lower() for n in vip_senders) if needle
    ):
        score += 12
        reasons.append("VIP / elevated sender")

    if re.search(r"\b(urgent|asap|immediately|eod|cob|today)\b", blob):
        score += 8
        reasons.append("Urgent timing language")

    if score - asked < 85 <= score:
        score = 84  # high, but never critical for that alone: most mail asks for something
    score = max(0, min(99, score))
    if score >= 85:
        importance = Importance.CRITICAL
    elif score >= 62:
        importance = Importance.HIGH
    elif score >= 38:
        importance = Importance.MEDIUM
    else:
        importance = Importance.LOW
    return importance, score, list(dict.fromkeys(reasons))


def _month_end(as_of: date) -> date:
    if as_of.month == 12:
        nxt = date(as_of.year + 1, 1, 1)
    else:
        nxt = date(as_of.year, as_of.month + 1, 1)
    return date.fromordinal(nxt.toordinal() - 1)


def month_end(as_of: date) -> date:
    return _month_end(as_of)


def score_importance(**kwargs) -> tuple[Importance, int, list[str]]:
    """How important an email of a given category is, scored the way ``classify_email`` scores it."""
    return _importance(**kwargs)
