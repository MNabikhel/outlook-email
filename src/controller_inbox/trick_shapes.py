"""Payment tricks known by their shape, where no word of money or bank details gives them away: a boss who writes from a
free address and can't be rung, a thread that goes on from an address almost like the real one, a page to sign in on
that is somebody else's, a fee from a register nobody ordered from.

``found_in`` gives what an email shows of them, for ``fraud.assess``. Each is a caution, a call to make or a look to take.
Only an address almost like the real one, with bank details beside it, is a request to pay a new account, and holds the
email (``double_with_bank``).

``without_advice`` is the other way round: a list of how fraud is done, in a warning about it, asks for nothing."""

from __future__ import annotations

import re
from collections.abc import Collection, Iterator
from dataclasses import dataclass

from controller_inbox.patterns import when_used


@dataclass(frozen=True)
class Said:
    """What an email with this trick says about itself: its task, that task's detail, and its summary."""

    title: str
    detail: str
    summary: str
    alone: bool = False  # no other task beside it: to answer, or to sign in, is the trick itself


# Each is a signal of the fraud check and the flag the email gets for it, in the order that decides which one is told.
TRICKS = {
    "look_alike_sender": Said(
        "Call the sender on a number you already have before paying or sending anything",
        "The address is not quite theirs: it is almost the same as the one you know. Compare the two letter by letter, and don't use a number or an address from this email.",
        "Comes from an address almost, but not quite, like the real one. Call them on a number you already have before you answer or pay.",
    ),
    "favour_asked": Said(
        "Don't reply: check with the sender in person or on a number you already have",
        "Asks for something without saying what, from an address outside your company, and says not to call. That is how someone posing as a boss begins.",
        "Wants a favour without saying what, from an outside address, and can't be called. Check with the person on a number you already have before you reply.",
        alone=True,
    ),
    "sign_in_asked": Said(
        "Don't sign in from this email: open the site the way you always do",
        "Its page asks for a password, a code or bank details, or stands on somebody else's site. If you are unsure, call the company on a number you already have.",
        "Wants you to sign in or give details on a page that may not be the real one. Don't use its link; open the site the way you always do.",
        alone=True,
    ),
    "unordered_fee": Said(
        "Don't pay before you know who ordered this",
        "A fee from a register, directory, web address or records office you haven't heard from. Ask whether anybody at your company ordered it; a government office is on its own government site.",
        "Looks like a bill, but may be an offer nobody ordered. Ask who ordered it before anything is paid.",
        alone=True,
    ),
    "own_reply_outside": Said(
        "Don't reply or pay: check with the sender in person or on a number you already have",
        "It shows your own company's address, but answers to it go to somebody outside. Don't answer it, and don't use an account or a link it gives.",
        "Shows your company's address, but replies go outside. Check with the person on a number you already have before you answer or pay.",
        alone=True,
    ),
    "call_this_number": Said(
        "Don't call the number in this email: check the card or bank statement first",
        "It says money has been or is about to be taken, and to ring if you didn't order it. The number may be the trick. If a charge is real, your statement shows it.",
        "Says you have been or will be charged, and to call to stop it. Don't call that number; look at your own card or bank statement.",
        alone=True,
    ),
    "release_fee": Said(
        "Don't pay from this email's link: check on the carrier's or agency's own site",
        "A small fee to release a parcel or settle a toll, with a link to enter a card. If you expect one, open the company's site the way you always do.",
        "Asks for a small parcel or toll fee through a link. Check on the company's own site before any card is entered.",
        alone=True,
    ),
}


# Where answering at all is what the trick wants: no reply is written for these, and no mail link to their sender.
NO_REPLY = {"favour_asked", "own_reply_outside", "call_this_number", "release_fee"}

# Where the money asked for and the day given for it are the trick's own: nothing to add up, and no day to keep.
NOT_A_BILL = NO_REPLY | {"unordered_fee"}


def words_for(flags: Collection[str]) -> Said | None:
    return next((said for key, said in TRICKS.items() if key in flags), None)


# ---- a favour, from outside, and no phone ----

_NO_PHONE = when_used(
    r"\b(?:can'?t|cannot|can\s+not|unable\s+to|not\s+able\s+to|won'?t\s+be\s+able\s+to)\s+(?:(?:really|currently|make\s+or)\s+)?(?:talk|speak|chat|be\s+on\s+(?:the\s+|my\s+)?phone|answer|pick\s+up|call|phone|(?:take|receive|make|have)\s+(?:\w+\s+){0,2}calls?)\b"
    r"|\b(?:don'?t|do\s+not|please\s+no|no)\s+(?:phone\s+)?(?:call(?:s|ing)?|ring|phone)\b|\bnot\s+(?:by\s+|on\s+)?(?:the\s+)?(?:\w+\s+)?(?:phone|text|calls?|line)\b"
    r"|\b(?:reply|respond|answer|write|e-?mail|message)\s+(?:to\s+)?(?:me\s+)?(?:back\s+)?(?:only\s+)?(?:right\s+)?here\b|\b(?:just|through|only\s+(?:by|on|via|through))\s+(?:reply\s+)?(?:my\s+|this\s+)?e-?mail\b|\b(?:only\s+by|by)\s+e-?mail\s+only\b|\be-?mail\s+(?:only|is\s+(?:best|easiest|better))\b|\bonly\s+(?:(?:\w+\s+)?(?:by|on|via|through)\s+)?e-?mail\b"
    r"|\b(?:phone|cell|mobile)\s+(?:(?:is\s+|has\s+)?(?:dead|died|broken|off|bad|acting\s+up)|(?:is\s+not|isn'?t|not|does\s?n[o']t|does\s+not)\s+work(?:ing)?)\b|\b(?:limited|no|poor)\s+(?:phone|cell)\s+(?:access|service|signal|reception)\b|\bunreachable\b"
    r"|\btext\s+me\s+(?:on|at)\b"
    r"|\b(?:your|ur|a)\s+(?:(?:direct|personal)\s+)?(?:cell|mobile|whats\s?app)\b|\bwith\s+(?:cell|mobile)\s+(?:phone\s+)?number\b", re.I)
# Busy just now, which keeps the reader from ringing as well, though nobody says so.
_BUSY = when_used(r"\b(?:in|into|at|stuck\s+in|with)\s+(?:an?\s+|the\s+|back\s+to\s+back\s+)?(?:\w+\s+){0,2}(?:meetings?|conference|presentation|seminar)\b|\btied\s+up\b|\bpresenting\b|\bboarding\b", re.I)
_KIND = r"(?:(?:quick|small|little|personal|urgent|discreet|private|confidential|important|simple|special)\s+){0,2}"
_FAVOUR = when_used(
    r"\b(?:need|want|like|have|got|do|help|handle|assist|run|there(?:'s|\s+is))\b[^.?!\n]{0,50}?\b(?:something|some\s?thing|an?\s+" + _KIND + r"(?:task|favou?r|errand|assignment|request|thing|matter))\b(?!\s+(?:is|was|isn'?t|seems|(?:\w+ly\s+)?wrong)\b)"  # "something is leaking" is news, not a favour
    r"|\b(?:quick|small|little|personal)\s+(?:task|favou?r|errand)\b"
    r"|\bneed\s+(?:an?|the)\s+(?:\w+\s+){0,2}(?:payment|wire|transfer)\s+(?:\w+\s+){0,2}?(?:out|sent|made|done|today|processed)\b"
    r"|\bneed\s+your\s+(?:help|assistance)(?:\s+(?:urgently|right\s+(?:now|away)|asap))?\s*(?=[.!\n]|$)"  # help with what, not said
    r"|\b(?:take\s+care\s+of|handle|make|process|complete|arrange)\s+a\s+(?:\w+\s+)?(?:payment|transfer|wire)\b", re.I)
_WANTED = when_used(r"\b(?:need|want|help|assist|favou?r|task|errand|assignment|payment|transfer|wire)\b", re.I)
_OFFERED = when_used(r"\b(?:show|tell|offer|share\s+with|give|introduce)\s+you\b|\bbooth\b|\bdemo\b", re.I)
_THERE = when_used(
    r"\b(?:do\s+you\s+have|have\s+you\s+got|got)\s+a\s+(?:moment|minute|sec(?:ond)?)\b|"
    r"\b(?:you|u)\s+(?:(?:still|currently|now)\s+)?(?:at\s+(?:your|the|ur)\s+(?:desk|office|computer)|in\s+the\s+office|around|free|available)\s*(?:$|[?.,!\n]|\b(?:right\s+now|now|at\s+the\s+moment|today|for\s+a\s+\w+)\b)", re.I)
# What the favour is about: named, it is a request like any other.
_NAMED = when_used(
    r"[$£€]\s?\d|\b(?:my|the|our|your|this|that)\s+(?:\w+\s+)?(?:w-?2|w-?9|i-?9|1099|pay\s?stubs?|stubs?|pay\s?check|check|cheque|time\s?sheets?|hours|invoices?|statements?|receipts?|lease|schedule|contract|forms?|reports?|orders?|"
    r"appointment|keys?|quotes?|estimate|account|application|deposit|refund|samples?|delivery)\b|\battached\b|\bask(?:ing)?\s+(?:you\s+)?about\b|\b(?:invoice|order|unit|job|lot|ticket|account|claim|po)\s*(?:no\.?|number|#)?\s*#?\d{2,}", re.I)
# The favour said in the next breath, after a colon or a dash.
_SPELT_OUT = when_used(r"(?: to ask)?\s{0,3}[:–—-]\s{0,3}(?:can|could|would)\s+(?:you|we)\s+(?!(?:help|handle|assist|do)\b)\w", re.I)
_CALL_ME = when_used(
    r"(?<!not )(?<!n't )(?<!never )(?<!no )\b(?:call|ring|phone)\s+(?:me|us|back|my\s+\w+)\b(?!\s+(?:can|not))|\bgive\s+(?:me|us)\s+a\s+(?:quick\s+)?(?:call|ring|shout|buzz)\b", re.I)


def _favour(own: str) -> re.Match[str] | None:
    """A short email that wants something it doesn't name, or only to know that the reader is there, from someone who
    says they can't be rung."""
    words = len(own.split())
    if len(own) > 900 or words > 90 or _CALL_ME.search(own) or _NAMED.search(own):
        return None
    if not (no_phone := _NO_PHONE.search(own)) and not _BUSY.search(own):
        return None
    asked = _FAVOUR.search(own)
    if asked and _SPELT_OUT.match(own, asked.end()):
        return None  # "a small favour: could you move my visit to Thursday?"
    if asked and not no_phone and (not _WANTED.search(asked.group(0)) or _OFFERED.search(own)):
        return None  # "at the trade conference next week, I have something to show you"
    return asked or (_THERE.search(own) if no_phone and words <= 40 else None)


# ---- an address almost like the real one ----

# Each run of an address's characters is tried once, however long it is.
_ADDRESS = when_used(r"(?<![\w.+-])([\w.+-]{1,64})@([\w-]{1,63}(?:\.[\w-]{1,63}){1,6})")
# "Paul Tessa <paul@...": the name before the address, on its line.
_SHOWN_NAME = when_used(r"([^\n:<>\";,]{3,60})\"?\s{0,3}[<\[(]\s{0,3}(?:mailto:)?$")
_SHARED_BOX = when_used(r"^(?:info|accounts?|accounting|ar|ap|billing|invoices?|office|sales|admin|contact|hello|mail|support|service|orders|payments?|no-?reply)$")
_BANK = r"(?:banks?|banking|accounts?|acct|remittance|remit|iban|ach|wire|routing|receivables)"
_NEW = r"(?:new|changed?|changing|moved?|moving|switch\w*|migrat\w*|updat\w*|clos(?:ed|ing)|old|former|different|no\s+longer|replac\w+)"
_NEW_BANK = when_used(r"\b" + _BANK + r"\b[^.\n]{0,80}\b" + _NEW + r"\b|\b" + _NEW + r"\b[^.\n]{0,80}\b" + _BANK + r"\b"
                       # "Current" alone is how every statement reads; "our current bank details" is not.
                       r"|\b(?:current|latest)\s+(?:(?:bank(?:ing)?|account|remittance|remit|ach|wire)\s+){1,2}(?:details|information|info|instructions)\b", re.I)


def _plain(name: str) -> str:
    return re.sub(r"[-_.]", "", name)


def alike(domain: str, other: str) -> str:
    """How far one domain could be taken for another: "near" when they read almost the same (a hyphen, a letter or two),
    "part" when one is a longer form of the other or has another ending, as a company's own second domain may be. ""
    for two of one company's own names and for two that differ."""
    from controller_inbox.fraud import FREEMAIL, _distance, _name_and_ending, canonical_domain, same_or_under

    if not domain or not other or domain in FREEMAIL or other in FREEMAIL or same_or_under(domain, other) or same_or_under(other, domain):
        return ""
    (mine, my_ending), (theirs, their_ending) = _name_and_ending(domain), _name_and_ending(other)
    a, b = _plain(mine), _plain(theirs)
    if min(len(a), len(b)) < 4:
        return ""
    if a == b:
        if my_ending != their_ending:
            return "near" if mine != theirs else "part"
        # "mail.taz.com" beside "books.taz.com" is one company; "taz-co.com" beside "tazco.com" is not, nor "acrne" beside "acme".
        written = [canonical_domain(item)[: -len(ending)].rsplit(".", 1)[-1] for item, ending in ((domain, my_ending), (other, their_ending))]
        return "near" if written[0] != written[1] else ""
    limit = 2 if min(len(a), len(b)) >= 10 else 1 if min(len(a), len(b)) >= 6 else 0
    if limit and _distance(a, b, limit) <= limit:
        return "near"
    short, long = sorted((a, b), key=len)
    return "part" if len(short) >= 5 and short in long else ""


def double(sender: str, name: str, quoted: str, *, ours: Collection[str] = ()) -> tuple[str, str]:
    """The address the sender's passes for, and how near it is (``alike``): the user's own company's, or one in the
    thread the email quotes. A longer form or another ending counts only when it is the same person's."""
    from controller_inbox.fraud import domain_of, name_key

    domain = domain_of(sender)
    for item in ours:
        if alike(domain, item) == "near":
            return item, "near"
    if "@" not in quoted:
        return "", ""
    box, who = sender.partition("@")[0], name_key(name)
    found, seen = ("", ""), set()
    for match in _ADDRESS.finditer(quoted[:60_000]):
        address = match.group(0).lower().rstrip(".-")
        if address in seen:
            continue
        seen.add(address)
        how = alike(domain, domain_of(address))
        if how == "near":
            return address, how
        if how and not found[0]:
            shown = _SHOWN_NAME.search(quoted[max(0, match.start() - 70) : match.start()])
            same_box = box == match.group(1).lower() and not _SHARED_BOX.match(box)
            if same_box or (shown and " " in who and name_key(shown.group(1)) == who):
                found = address, how
    return found


def double_with_bank(how: str, own: str, files: list[str]) -> re.Match[str] | None:
    """Bank details beside an address almost like the real one, in the email or its files. A company's own second domain
    puts its account on an invoice too, so there it has to be a new one."""
    from controller_inbox.fraud import ACCOUNT_RE

    for text in (own, *files):
        found = _NEW_BANK.search(text) or (ACCOUNT_RE.search(text) if how == "near" else None)
        if found:
            return found
    return None


# ---- a page to sign in on ----

_PASSWORD = r"(?:pass\s?words?|pass\s?codes?|user\s?names?|credentials|log-?\s?in)"
_CODE = r"(?:(?:one[- ]time|verification|authentication|security|access)\s+(?:pass)?codes?|otp)"
_BANK_DATA = r"(?:bank(?:ing)?\s+(?:\w+\s+){0,2}(?:details|information|info|accounts?|numbers?|data)|routing\s+(?:\w+\s+){0,3}numbers?|account\s+numbers?|iban|social\s+security\s+numbers?|ssn)"
_PASSWORD_RE, _CODE_RE, _BANK_RE = (when_used(rf"\b{item}\b", re.I) for item in (_PASSWORD, _CODE, _BANK_DATA))
_GIVE = r"\b(?:confirm|verify|re-?validate|validate|enter|provide|submit|re-?enter)\s+(?:[\w'’-]+\s+){0,5}?"
_GIVE_THEM = when_used(_GIVE + rf"(?:{_PASSWORD}|{_CODE}|{_BANK_DATA})\b", re.I)
_GIVE_PASSWORD = when_used(
    _GIVE + r"(?:pass\s?word|credentials)\b|\bkeep\s+(?:\w+\s+){1,3}?pass\s?word\b(?!\s+(?:safe|secret|private|to\s+yourself))|\b(?:sign|log)\s?(?:in|on)\s+with\s+your\s+(?:\w+\s+)?(?:e-?mail|mailbox|webmail|outlook|office)\s+(?:\w+\s+){0,3}?pass\s?word\b", re.I)
# A card is checked by nobody by email; one that is only to be put in anew pays for a plan.
_VERIFY_CARD = when_used(r"\b(?:confirm|verify|validate)\s+(?:[\w'’-]+\s+){0,5}?card\s+(?:number|details|information)\b", re.I)
_OR_ELSE = when_used(
    r"\b(?:on\s+hold|hold\s+on\s+your|held|paused|suspend\w*|locked|blocked|frozen|restricted|deactivat\w*|disabled|delet\w+|expired?|terminat\w+|cancell?ed|withheld|quarantin\w*)\b", re.I)
# "We never ask", "do not share". Not "do not wait to verify", which asks.
_NOT_ASKED = when_used(
    r"\b(?:never|nobody|no\s+one|will\s+not|won'?t|do\s+not|don'?t|did\s+not|didn'?t)\s+(?:(?!(?:wait|ignore|delay|lose|miss|forget|hesitate|fail)\b)[\w'’-]+\s+){0,4}?"
    r"(?:ask\w*|request\w*|share|send|give|enter|provide|confirm|verify|submit|reply|click|tell|disclose)\b", re.I)
_MAILBOX = when_used(r"\b(?:mail\s?box|messages?|e-?mail\s+(?:account|storage)|webmail|voice\s?mail)\b", re.I)
_SENTENCE = when_used(r"[^.!?\n]{1,400}")

_LINK = when_used(r"\bhttps?://([^\s/<>\"'?#)\]]{4,253})", re.I)
# A whole name before the real one: "harbor.com.sign-in.net".
_FRONT = when_used(r"(?:^|\.)([a-z0-9-]{2,63}\.(?:com|net|org|gov|edu))\.((?:[a-z0-9-]{1,63}\.){1,5}[a-z]{2,24})$")
# Security filters and hosts that put the real name in front of their own on purpose.
_WRAPS = ("mcas.ms", "mcas-gov.us", "mcas-gov.ms", "translate.goog", "amazonaws.com", "cloudflare.net", "googleapis.com", "windows.net", "edgekey.net", "akamaized.net", "fastly.net", "wpengine.com")


def _foreign_link(own: str, names: Collection[str]) -> str:
    """The host of a link that begins with a company's whole domain and is somebody else's: the reader's own, or any."""
    from controller_inbox.fraud import same_or_under

    for host in dict.fromkeys(match.group(1).lower().rsplit("@", 1)[-1].partition(":")[0].strip(".") for match in _LINK.finditer(own)):
        if any(same_or_under(host, item) for item in (*_WRAPS, *names)):
            continue
        if any(f".{item}." in f".{host}" for item in names):
            return host
        front = _FRONT.search(host)
        # "ontario.gov.on.ca" is a place's own ending.
        if front and not re.fullmatch(r"[a-z]{2,3}\.[a-z]{2}", front.group(2)):
            return host
    return ""


def _sign_in(own: str) -> re.Match[str] | None:
    """Asks to be given a password with a code or bank details, or the password of the mailbox, or else something stops."""
    if not _PASSWORD_RE.search(own) or not _OR_ELSE.search(own):
        return None
    asked = [match for match in _SENTENCE.finditer(own) if not _NOT_ASKED.search(match.group(0))]
    text = "\n".join(match.group(0) for match in asked)
    if not _PASSWORD_RE.search(text):
        return None
    if (_CODE_RE.search(text) or _BANK_RE.search(text)) and (found := _GIVE_THEM.search(text)):
        return found
    if found := _VERIFY_CARD.search(text):
        return found
    return _GIVE_PASSWORD.search(text) if _MAILBOX.search(own) else None


# Online banking or a way to send money is said to be stopped, and a link in the email is how to get it back.
_BANKING = r"\b(?:(?:online|business|mobile)\s+banking|bank(?:ing)?\s+(?:access|account|profile)|(?:ach|wire)(?:\s+(?:access|services?|origination|transfers?))?)\b"
_STOPPED = r"\b(?:suspended|locked|restricted|frozen|disabled|deactivated|blocked|limited)\b"
_BANKING_STOPPED = when_used(rf"{_BANKING}[^.!?\n]{{0,80}}?{_STOPPED}|{_STOPPED}[^.!?\n]{{0,40}}?{_BANKING}", re.I)
_GET_BACK = r"\b(?:restore|reactivate|unlock|re-?enable|regain|reinstate|within\s+\d{1,3}\s+hours)\b"
_ACT = r"\b(?:sign|log)\s?(?:in|on)\b|\b(?:click|verify|confirm|validate)\b"
_ACT_TO_GET_BACK = when_used(rf"(?:{_ACT})[^.!?\n]{{0,80}}?{_GET_BACK}|{_GET_BACK}[^.!?\n]{{0,80}}?(?:{_ACT})", re.I)


_WITH_WORK = when_used(
    r"\bsign(?:ing)?[\s-]*in\s+with\s+your\s+(?:work|company|office|business|microsoft\s?365|office\s?365|outlook)\s+(?:e-?mail(?:\s+address)?(?:\s+and\s+password)?|account|password|log-?in)\b", re.I)


_A_PAPER = when_used(r"\b(?:password|document|file|invoice|remittance|statement|message|voicemail|confirm|verify)\b", re.I)


def _with_work(own: str) -> re.Match[str] | None:
    found = _WITH_WORK.search(own)
    return found if found and _A_PAPER.search(own) else None


def _locked_out(own: str) -> re.Match[str] | None:
    if not _LINK.search(own) or not _BANKING_STOPPED.search(own):
        return None
    for sentence in _SENTENCE.finditer(own):
        if not _NOT_ASKED.search(sentence.group(0)) and (found := _ACT_TO_GET_BACK.search(sentence.group(0))):
            return found
    return None


# ---- a fee nobody ordered ----

_REGISTER = when_used(
    r"\b(?:records?|certificates?|registr(?:y|ies|ation)|registers?|compliance|filings?|trade\s?marks?|patents?|director(?:y|ies)|publications?|listings?|year\s?book|business\s+guide)\b", re.I)
_PAPERS = when_used(
    r"\b(?:annual|corporate|corporation|business|company|entity|llc|compliance|labou?r\s+law|ownership)\s+(?:\w+\s+){0,2}?(?:records?|minutes|compliance|filings?|disclosure|posters?|certificate)\s+(?:(?!inspection|testing|training)\w+\s+){0,2}?"
    r"(?:statements?|requirements?|forms?|notices?|filings?|certificates?|reports?|updates?|posters?|fees?)\b"
    r"|\bcertificate\s+of\s+(?:good\s+standing|status|existence)\b|\bbeneficial\s+ownership\b", re.I)
_A_MARK = when_used(r"\btrade\s?marks?\b|\b(?:your|protected|the)\s+marks?\b|\bpatents?\b", re.I)
_MARK_FEE = when_used(r"\b(?:publication|publishing|registration|register|database|monitoring|renewal|entry)\b[^.\n]{0,60}(?:\bfees?\b|\d\.\d\d\b)", re.I)
_LISTED = when_used(r"\b(?:listing|entry|inclusion|profile|advert\w*|search(?:\s+engine)?\s+registration)\b", re.I)
_LISTED_IN = when_used(
    r"\b(?:director(?:y|ies)|registers?|registry|(?:business|trade|city)\s+guide|year\s?book|(?:print|online)\s+edition|catalogue)\b"
    # A paid place in web searches, billed as if the web address depended on it.
    r"|\b(?:search(?:\s+engine)?|domain(?:\s+name)?|web(?:site)?)\s+listing\b|\bsearch(?:\s+engine)?\s+registration\b", re.I)
_FEE = when_used(r"\bfees?\b|\bpay\s+[$£€]\s?\d|\b(?:total|balance|amount\s+due)\b[^\n]{0,60}\d\.\d\d\b", re.I)
_BY_WHEN = when_used(
    r"\b(?:respond|reply|return|pay|payment|due|settled?|remit)\b(?:[^.\n]|\.(?=\d)){0,50}?\b(?:by|before|within)\b|\bno\s+later\s+than\b|\bwithin\s+(?:\w+\s+)?\(?\d{1,3}\)?\s+(?:business\s+)?(?:days|hours)\b", re.I)
_THREAT = when_used(
    r"\b(?:final|last|second)\s+(?:notice|reminder|demand)\b|\bfailure\s+to\b|\brecovery\b|\bcollections?\s+(?:agency|department)\b|\b(?:further|additional|late)\s+(?:charges?|fees?|submissions?)\b|"
    r"\bpenalt(?:y|ies)\b|\bavoid\s+\w+|\bmay\s+(?:affect|result\s+in|lose)\b|\bunless\s+cancell?ed\b|\blegal\s+action\b", re.I)
_BELONGS = when_used(r"\bdues\b|\bmembership\b|\bmember\s+(?:since|no|number|id)\b|\bchapter\b", re.I)
_GOVERNMENT = when_used(r"(?:^|\.)(?:gov|mil|edu|int|gov\.[a-z]{2}|gob\.[a-z]{2}|gouv\.[a-z]{2}|govt\.nz|gc\.ca|gov\.[a-z]{2}\.ca|state\.[a-z]{2}\.us|[a-z]{2}\.us|europa\.eu)$")


def _fee(domain: str, name: str, subject: str, own: str, files: list[str]) -> re.Match[str] | None:
    """A private register, directory or records office that charges for a statement, a mark or a listing, with a day to pay
    by or a threat. A listing is ordered from honest directories too, so it takes a threat."""
    if _GOVERNMENT.search(domain):
        return None
    heads = [text[:300] for text in files]
    if not _REGISTER.search(f"{name}\n{re.sub(r'[.-]', ' ', domain)}\n" + "\n".join(heads)):
        return None
    text = "\n".join([subject, own[:20_000], *(text[:20_000] for text in files)])
    if _BELONGS.search(text) or not _FEE.search(text):
        return None
    threat = _THREAT.search(text)
    if not threat and not _BY_WHEN.search(text):
        return None
    if papers := _PAPERS.search(text):
        return papers
    if (mark := _A_MARK.search(text)) and _MARK_FEE.search(text):
        return mark
    return _LISTED.search(text) if threat and _LISTED_IN.search(text) else None


# ---- money to go to another account, said in other words ----

# A sentence or two around the words: where the bank and the number are named.
_AROUND = 260
_AN_ACCOUNT = (
    r"(?:\d[\d \-]{6,}\d|\b(?:ending|ends)\s+(?:in\s+|with\s+)?\d{3,6}\b|[*xX•]{2,}[\s-]?\d{3,6}|\b[A-Z]{2}\d{2}(?:\s?[A-Z0-9]{4}){3,7})")
_NUMBERED = when_used(_AN_ACCOUNT)
_AT_A_BANK = when_used(r"\b(?:bank(?:ing|s)?|credit\s+union|building\s+society|sort\s+code|routing|aba|iban|swift|bic|beneficiary)\b", re.I)
# Not the accounts a company numbers for other things.
_OTHER_ACCOUNT = r"(?:customer|client|gl|g/l|ledger|expense|cost|user|login|member(?:ship)?|policy|software|utility|meter|email|loyalty|store)"
_NOT_PAID_TO = when_used(r"\b" + _OTHER_ACCOUNT + r"\s+(?:account|acct)\b|\bbank\s+(?:feeds?|rec(?:onciliation)?)\b|\bchart\s+of\s+accounts\b|\bPO\s+Box\b", re.I)
_WE_OPENED = when_used(r"\b(?:we|i)(?:\s+have|'ve)?\s+(?:just\s+)?(?:opened|set\s+up)\s+(?:a\s+|the\s+)?$", re.I)
_HANDED_ON = when_used(
    r"(?<!\bcustomer )(?<!\bclient )(?<!\bledger )(?<!\bgl )\bnew\s+(?:bank(?:ing)?\s+)?(?:account|acct)\b"
    r"|\b(?:account|acct)(?:\s+(?:number|no\.?|details))?\s+(?:is|are)\s+now\b|\bswitched\s+banks?\b"
    r"|\buse\s+(?:this|these)\s+(?:one|instead|for\b)|\bgave\s+me\s+(?:their|the|his|her)\s+new\b", re.I)
# Where money goes, said of it: with an account named nearby, as above.
_GOES_ELSEWHERE = when_used(
    r"\b(?:incoming\s+payments?|payments?|the\s+(?:retention|balance|money|funds|invoice|release))\b[^.\n]{0,60}?\b(?:should|must|will|need(?:s)?\s+to)\s+(?:now\s+|instead\s+|for\s+now\s+)*(?:(?:be\s+)?(?:paid|sent|made|remitted|directed)\s+(?:in)?to|go(?:es)?\s+to)\b(?!\s+(?:the\s+)?(?:same|usual|existing)\b)"
    r"|\bfor\s+now\s+(?:incoming\s+)?payments?\s+(?:should\s+)?go(?:es)?\s+to\b", re.I)
# These say by themselves that the account on file is no longer the one: with replacement details spoken of.
_NO_LONGER = when_used(
    r"\b(?:put|added|shown)\s+(?:our|the)\s+new\s+bank(?:\s+details)?\s+on\s+(?:it|the\s+invoice|there)\b"
    r"|(?<!\byour )\baccount\s+(?:you\s+(?:hold|have)\s+(?:for\s+[\w&' -]{2,40}?\s+)?|ending\s+(?:in\s+)?\d{3,6}\s+)(?:was|is|has\s+been)\s+(?:now\s+)?(?:closed|frozen|shut)\b(?!\s+(?:out\s+)?in\s+the\s+(?:ledger|books|system))"
    r"|\baccount\s+on\s+(?:the|our|that)\s+invoice\s+is\s+(?:out\s+of\s+date|wrong|old|no\s+longer\s+(?:right|valid|in\s+use))\b"
    r"|\bpayment\s+(?:now\s+)?goes\s+to\s+[\w&' -]{2,40}?,?\s+whose\s+(?:bank\s+)?details\b", re.I)
# The account on file is not to be used, or somebody else now collects: said outright, no account need be named.
_DO_NOT_USE = when_used(
    r"\b(?:do\s+not|don'?t|stop)\s+(?:remit(?:ting)?\s+(?:(?:in)?to\s+)?there\b|(?:remit|pay(?:ing)?|send(?:ing)?\s+(?:money|funds|payments?))\s+(?:(?:in)?to\s+)?(?:the|our|that)\s+(?:usual|old|previous|existing|current)\s+(?:bank\s+)?account\b)"
    r"|\bassigned\s+(?:its|their|our|all)\s+(?:book\s+debts|receivables|accounts\s+receivable)\b(?!\s+(?:report|review|task|ledger|aging|ageing|work))"
    r"|\b(?:can|could)\s+(?:my|our)\s+(?:wages|salary|pay(?:cheque|check)?)\s+go\s+(?:somewhere\s+else|(?:in)?to\s+(?:a\s+|my\s+)?(?:new|different|another))\b"
    r"|\b(?:my|our)\s+(?:wages?|salary|pay(?:cheque|check)?)\s+(?:to\s+)?(?:go|be\s+(?:paid|sent))\s+(?:somewhere\s+else|(?:in)?to\s+(?:a\s+|my\s+)?(?:new|different|another))\b", re.I)
# Money said to be over, or a credit to be paid out, to an account named or given there.
_OVER = when_used(r"\b(?:over-?pa(?:id|yment)|paid\s+(?:us\s+)?(?:twice|too\s+much)|double\s+payment|duplicate\s+payment|in\s+error|by\s+mistake|credit\s+(?:note|memo|balance))\b", re.I)
_BACK_TO = when_used(
    r"\b(?:return|refund|repay|reimburse|send|pay|transfer|remit|wire)\b[^.\n]{0,80}?\b(?:(?:to|into)\s+(?:(?:this|the\s+following|our\s+new|a\s+different|another)\s+(?:bank\s+)?account\b|(?:the\s+)?(?:bank\s+)?account\s+(?:below|here)\b|(?:this\s+|the\s+)?iban\b|sort\s+code\b|\d\d-\d\d-\d\d\b))", re.I)
# A cheque to go to a new place, or made out to somebody else.
_CHEQUES_ELSEWHERE = when_used(
    r"(?<!your )\bnew\s+(?:che(?:ck|que)|lockbox|remittance)\s+(?:mailing\s+)?address\b"
    r"|\b(?:send|post|mail|drop)\s+(?:(?:the|their|all|future|our|any)\s+){0,2}che(?:ck|que)s?\b[^.\n]{0,30}?\b(?:to|at)\s+(?=(?:p\.?\s?o\.?\s+box|\d+\s+[A-Za-z]|our\s+new|this\s+address|the\s+address))[^.\n]{0,60}?\b(?:instead|from\s+now\s+on|going\s+forward)\b"
    r"|\bmake\s+(?:(?:the|their|that|this)\s+)?che(?:ck|que)s?\s+(?:out|payable)\s+to\b[^.\n]{0,60}?\binstead\b", re.I)
# "Our remittance particulars have been refreshed: …": with the account beside it, not a change of routine.
_REFRESHED = when_used(
    r"\b(?:previous|old|former|earlier)\s+(?:(?:bank|payment|remittance)\s+(?:details|instructions)|particulars)\s+(?:are|is|have\s+been|has\s+been)\s+(?:now\s+)?(?:retired|withdrawn|superseded|obsolete|no\s+longer)\b"
    r"|\b(?:remittance|bank(?:ing)?)\s+(?:particulars|arrangements)\s+(?:have|has)\s+(?:been\s+)?(?:changed|refreshed|revised|updated|moved)\b", re.I)
# These take replacement details, spoken of beside them.
_USE_INSTEAD = when_used(
    r"\b(?:rather\s+than|instead\s+of)\s+(?:what|any|the\s+ones?|those)\s+(?:that\s+)?(?:you|we)(?:'ve|\s+have)?\s+(?:hold|have|got)\b"
    r"|\b(?:send|pay|remit|wire|transfer)\s+(?:(?:the|this|your|that)\s+)?(?:deposit|payment|balance|funds|money|amount|invoice)\b[^.\n]{0,40}?\bto\s+(?:our|a|the)\s+(?:[\w-]+\s+){0,3}(?:partner|affiliate|subsidiary|collection\s+agent)\b"
    r"|\bmoved\s+(?:our\s+)?banking\b", re.I)
_DETAILS_COME = when_used(r"\bdetails\b|\bnew\s+bank\b|\bgoing\s+forward\b|\biban\b|\brouting\b|\bsort\s+code\b|\d\d-\d\d-\d\d\b", re.I)


# "We will refund it to your account": nothing for the reader to send.
_THEY_WILL = when_used(r"\b(?:we|i)(?:['’]ll|\s+will|\s+can|\s+have|['’]ve)\s+(?:\w+\s+){0,2}?(?:return|refund|repay|reimburse|send|sent|pay|paid|transfer|wire)\w*\b|\b(?:to|into)\s+your\b|\b(?:was|were|been|will\s+be)\s+(?:sent|paid|refunded|returned)\b", re.I)


def personal_handover(own: str) -> re.Match[str] | None:
    """From a mailbox anyone can open, never heard from: an account to pay, with its number and bank."""
    found = _NUMBERED.search(own)
    return found if found and _AT_A_BANK.search(own) and not _NOT_PAID_TO.search(own) else None


# The account itself is kept out of the email, to be had by answering or ringing: "we'll give you the new account over
# the phone", "reply and we will send the new coordinates".
_NEW_TO_COME = when_used(
    r"\bwe(?:['’]ll|\s+will|\s+can)\s+(?:then\s+)?(?:send|give|share|provide|read)\s+(?:you\s+)?(?:the|our)\s+(?:new|updated)\s+"
    r"(?:(?:bank(?:ing)?|payment|remittance)\s+(?:account|details|information|coordinates)|account\b(?!\s+(?:manager|team|rep))|coordinates\b)",
    re.I,
)


def another_account(own: str) -> re.Match[str] | None:
    """Money said to go somewhere new in words the bank-change wording misses: a colleague passing on an account
    ("the new account for them is …, at …"), or "our old account is shut", "payments should now go to …"."""
    if found := _DO_NOT_USE.search(own) or _CHEQUES_ELSEWHERE.search(own):
        return found
    if (found := _NEW_TO_COME.search(own)) and not _NOT_PAID_TO.search(own):
        return found
    if _OVER.search(own) and (found := _BACK_TO.search(own)) and not _THEY_WILL.search(own[max(0, found.start() - 60) : found.end()]):
        return found
    if (found := _NO_LONGER.search(own) or _USE_INSTEAD.search(own)) and _DETAILS_COME.search(own):
        return found
    for pattern in (_REFRESHED, _GOES_ELSEWHERE, _HANDED_ON):
        for found in pattern.finditer(own):
            near = own[max(0, found.start() - _AROUND) : found.end() + _AROUND]
            if _WE_OPENED.search(own[max(0, found.start() - 30) : found.start()]):
                continue  # "we opened a new account at …": the company's own, told as news
            # "Remittance particulars" already says it is about a bank.
            if _NUMBERED.search(near) and (pattern is _REFRESHED or _AT_A_BANK.search(near)) and not _NOT_PAID_TO.search(near):
                return found
    return None


# ---- a charge to ring about, and a fee to release something ----

_CHARGED = when_used(
    r"\b(?:auto(?:matically)?[\s-]?)?renew(?:ed|al)\b|\bpayment\s+received\b|\bwill\s+show\s+on\b|\bauto[\s-]?charge\b|\bhas\s+been\s+(?:charged|debited|processed)\b|\bwill\s+(?:appear\s+on|be\s+(?:charged|debited|deducted))\b|\byou\s+(?:have\s+been|were)\s+charged\b", re.I)
_NOT_YOU = when_used(
    r"\b(?:did\s?n[o'’]?t|did\s+not|have\s?n[o'’]?t|have\s+not|do\s?n[o'’]?t|do\s+not)\s+(?:you\s+)?(?:order|authori[sz]e|recogni[sz]e|approve|make|request)|\bto\s+(?:cancel|dispute|stop|reverse)\b|\bfor\s+a\s+(?:full\s+)?refund\b|\bcancell?ations?\s+(?:desk|department|team)\b|\b(?:was\s?n[o'’]?t|was\s+not|is\s?n[o'’]?t)\s+expected\b|\bcould\s+not\s+be\s+(?:completed|taken|processed)\b", re.I)
_RING = when_used(r"\b(?:call|ring|phone|telephone|contact|speak\s+(?:to|with)|(?:team|desk|line)\s+is\s+on)\b", re.I)
_NUMBER_TO_RING = when_used(r"(?<![\w.])(?:\+?\d{1,3}[\s.-])?(?:\(\d{3}\)|\d{3,4})[\s.-]\d{3}[\s.-]\d{3,4}(?!\d)|(?<![\w.])0800[\s.-]?\d{3}[\s.-]?\d{3,4}(?!\d)")
_SUM = when_used(r"[$£€]\s?\d|(?<![\w.])\d{1,4}\.\d\d(?![\w.])")
_PARCEL = when_used(r"\b(?:parcel|package|pallet|consignment|shipment|delivery|deliver|toll|customs|import\s+(?:duty|charges))\b", re.I)
_UNPAID = when_used(r"\b(?:fee|duty|duties|charges?|toll|unpaid|underpaid|shortfall|outstanding|owed|awaiting\s+payment)\b", re.I)
_PAY_HERE = when_used(r"\b(?:enter|click|tap|pay|settle|release|update|wire|transfer)\b", re.I)
_OR_LOSE = when_used(r"\b(?:destroyed|returned|goes\s+back|sent\s+back|billed\s+daily|held|penalt\w*|suspend\w*|within\s+\d+\s+hours|immediately|today|avoid)\b", re.I)
_EXPIRES = when_used(r"\b(?:expir\w+|renew\w*|lapse\w*)\b", re.I)


def _ring_us(text: str) -> re.Match[str] | None:
    """A charge said to have gone through, with a number to ring if it wasn't ordered."""
    if not (_SUM.search(text) and _NUMBER_TO_RING.search(text) and _RING.search(text) and _NOT_YOU.search(text)):
        return None
    return _CHARGED.search(text)


# A button or an account to pay, where the link's own address isn't in the text.
_PRESS = when_used(r"\b(?:button|link)\s+below\b|\bthe\s+(?:button|link)\b|\bagent'?s\s+account\b", re.I)


def _release(text: str) -> re.Match[str] | None:
    """A sum to pay through a link to get a parcel, or to settle a toll, or else something happens."""
    if not ((_LINK.search(text) or _PRESS.search(text)) and _SUM.search(text) and _UNPAID.search(text) and _PAY_HERE.search(text) and _OR_LOSE.search(text)):
        return None
    return _PARCEL.search(text)


def _our_address(text: str, ours: Collection[str]) -> re.Match[str] | None:
    """The company's own web address said to be running out, with a fee, by somebody it never heard from."""
    lower = text.lower()
    if not any(item in lower for item in ours) or not _SUM.search(text) or not _NUMBER_TO_RING.search(text) and not _LINK.search(text):
        return None
    for found in _EXPIRES.finditer(text):
        near = lower[max(0, found.start() - 90) : found.end() + 90]
        # The address itself, not a mailbox at it ("ap@…").
        if any(re.search(rf"(?<![@\w.-]){re.escape(item)}", near) for item in ours):
            return found
    return None


# ---- the company's own address, answered outside ----

_MONEY_OR_PAY = when_used(r"[$£€]\s?\d|\b(?:invoices?|payments?|pay(?:roll)?|bank\w*|wire|routing|account\s+numbers?|direct\s+deposit|gift\s+cards?|password)\b", re.I)


def own_answered_outside(domain: str, reply_domain: str, text: str, ours: Collection[str]) -> bool:
    """From the company's own domain, with replies going to a free mailbox or a stranger's, about money or a sign-in."""
    from controller_inbox.fraud import FREEMAIL, same_or_under

    if not reply_domain or not any(same_or_under(domain, item) for item in ours) or any(same_or_under(reply_domain, item) for item in ours):
        return False
    stranger = reply_domain in FREEMAIL or any(alike(reply_domain, item) for item in ours) or re.search(r"payroll|verify|secure|portal|hr-", reply_domain)
    return bool(stranger) and bool(_MONEY_OR_PAY.search(text))


# ---- all of them ----

def found_in(
    *, subject: str, own: str, files: list[str], domain: str, name: str, ours: Collection[str], outside: bool, stranger: bool, answers: bool,
) -> Iterator[tuple[str, str, str]]:
    """Each trick the email shows (all but an address almost like the real one, see ``double``), with what to show for it: a
    text the sender wrote, or a note. ``outside``: from a free address or another company's, or answered there.
    ``stranger``: nobody the user hears from. ``answers``: a reply to something they quote."""
    whole = f"{subject}\n{own[:20_000]}"
    if stranger and not answers and (asked := _ring_us(whole)):
        yield "call_this_number", asked.group(0), ""
    if stranger and not answers and (asked := _release(whole)):
        yield "release_fee", "", f"asks for a fee (“{asked.group(0)}”), paid through its link"
    if stranger and not answers and (asked := _our_address(whole, ours)):
        yield "unordered_fee", asked.group(0), ""
    if outside and (asked := _favour(own)):
        yield "favour_asked", asked.group(0), ""
    host = _foreign_link(own, ours) if "://" in own else ""
    if host:
        yield "sign_in_asked", "", f"its link goes to {host[:120]}, which belongs to whoever has the end of that name"
    elif stranger and (asked := _sign_in(own) or _locked_out(own) or _with_work(own)):
        yield "sign_in_asked", asked.group(0), ""
    if stranger and not answers and (asked := _fee(domain, name, subject, own, files)):
        yield "unordered_fee", "", f"“{' '.join(asked.group(0).split())[:120]}”, from {name or domain}"


# ---- advice about fraud ----

_WARNED = when_used(
    r"\b(?:fraud\w*|criminals?|scam\w*|phish\w*|imperson\w*|imp[oe]stors?|spoof\w*|pretend\w*|fakes?|tricks?|red\s+flags?|warning\s+signs?|suspicious|claim(?:s|ing)?\s+to\s+be)\b", re.I)
_ITEM = when_used(r"[ \t]*(?:[*•·‣▪–-]|\d{1,2}[.)])[ \t]+\S")
# What makes a line of such a list the sender's own request after all.
_THEIRS = when_used(r"\b(?:our|ours|my|we|us|i|me|please|kindly|attached|enclosed|below|following|https?)\b|\d{6}", re.I)
_IN_QUOTES = when_used(r"[\"“][^\"“”\n]{1,200}[\"”]")


def without_advice(text: str) -> str:
    """The text without the lists that tell how fraud is done: the lines under a paragraph that warns of it, which speak
    of others ("* An email says the supplier's bank account has changed"). A line that speaks for the sender stays, and
    all of them stay where the email gives an account to pay."""
    from controller_inbox.fraud import ACCOUNT_RE

    if not _WARNED.search(text):
        return text
    lines = text.split("\n")
    kept: list[str] = []
    warned = opened = begun = prose = False  # the paragraph before warns; it ends with ":"; its list has begun; still in it
    at = 0
    while at < len(lines):
        line, end = lines[at], at + 1
        if not line.strip():
            opened, prose = opened and not begun, False
            kept.append(line)
        elif (marked := bool(_ITEM.match(line))) or opened:
            while marked and end < len(lines) and lines[end].strip() and not _ITEM.match(lines[end]):
                end += 1  # the item goes on in the next line
            if not warned or _THEIRS.search(_IN_QUOTES.sub(" ", "\n".join(lines[at:end]))):
                kept += lines[at:end]
            begun, prose = True, False
        else:
            warned = bool(_WARNED.search(line)) or (warned and prose)
            opened, begun, prose = line.rstrip().endswith(":"), False, True
            kept.append(line)
        at = end
    return text if len(kept) == len(lines) or ACCOUNT_RE.search(text) else "\n".join(kept)
