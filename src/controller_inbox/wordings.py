"""The many ways one everyday question is typed, read as one: "northwnd balance??", "amt owed northwind pls" and "total
we owe northwind" are all "what do we owe Northwind Lumber?".

A question is read this way only when every word of it is one the reading knows. One word more ("except", "last
month", "over $5,000", a name not in the mail) and it stays as typed, for the rest of the chat to read."""

from __future__ import annotations

import re

# Slips and shorthand, a word at a time.
_WORDS = {
    "wat": "what", "wut": "what", "waht": "what", "wats": "what is", "whats": "what is", "wich": "which", "whos": "who is",
    "tmrw": "tomorrow", "tmr": "tomorrow", "tmw": "tomorrow", "tomorow": "tomorrow", "2day": "today", "tdy": "today", "todays": "today",
    "yday": "yesterday", "ystrdy": "yesterday", "ystrday": "yesterday", "yest": "yesterday", "yesterdays": "yesterday", "ystrdays": "yesterday", "ydays": "yesterday",
    "wk": "week", "wks": "week", "weeks": "week", "mo": "month", "mth": "month", "months": "month", "nxt": "next", "eom": "month end", "eod": "today",
    "b4": "before", "thier": "their", "hv": "have", "hav": "have", "snt": "sent", "r": "are", "u": "you", "n": "and", "frm": "from", "w": "with",
    "inv": "invoice", "invs": "invoices", "invoic": "invoice", "disc": "discount", "discs": "discounts", "pymt": "payment", "pymts": "payments",
    "pmt": "payment", "pmts": "payments", "amt": "amount", "bal": "balance", "msg": "message", "anythign": "anything", "anythng": "anything",
}
_PLEASE = {"rn", "pls", "plz", "please", "thx", "thanks", "hey", "hi", "ok", "okay", "so", "um"}
# Words that change nothing about what is asked.
_FILLER = set("a an the is are am be do does did we i us our me my you can could tell show give list any anything there got get have has of for to from on in and "
              "what which all now right still just".split())
_HOLD = set("hold holds held up blocked pay paying payment payments why reason reasons how come with bill bills invoice invoices shouldnt should not yet".split())
_MISSING = set("who anyone anybody vendor vendors missing waiting havent hasnt not aint sent send in yet this month bill bills invoice invoices "
               "whose are we were".split())
_DISCOUNT = set("discount discounts early pay paying payment payments expire expiring expires end ending ends soon closing close deadline deadlines open available "
                "save take $ money whats this week 2/10 net 30 by".split())
_OVERDUE = set("overdue pastdue past due late behind bill bills invoice invoices payment payments pay paying".split())
_CAME = set("came come comes arrive arrived landed new mail mails email emails inbox received receive rundown recap catch up summary stuff far morning this am today "
            "yesterday".split())
_SENT = set("sent send in yet received come came arrived their bill bills billed invoice invoices this month there thru through".split())
_OWE = set("how much owe owed owing balance outstanding payable payables total amount everybody everyone vendor vendors altogether".split())
_DUE = set("due bill bills invoice invoices need needs gotta hasta paid pay paying something smth by before this next tomorrow today week month end deadline deadlines payables".split())
_SAID = set("say said says note notes message wrote hear heard anything".split())


def _words(question: str) -> list[str]:
    text = re.sub(r"['\u2019]", "", question.lower())
    out: list[str] = []
    for word in re.findall(r"2/10|\$(?![\d])|[a-z0-9]+(?:[.,/:\-]\d+)*|[^\sa-z0-9?!.,:;/\-()]", text):
        out += _WORDS.get(word, word).split()
    return [word for word in out if word not in _PLEASE]


def _close(typed: str, real: str) -> bool:
    """One letter left out of a name long enough to tell apart: "northwnd". Any other near miss ("Harbour Steele") may be
    someone else, so it is left for the chat to ask about."""
    return typed == real or len(typed) >= 6 and len(typed) == len(real) - 1 and any(real[:at] + real[at + 1:] == typed for at in range(len(real)))


def _named(words: list[str], names: list[str]) -> tuple[str, list[str]]:
    """The one of ``names`` the question has, by its whole name or its first word, and the other words. ("", words) when
    it has none, or could mean two."""
    found: dict[str, set[int]] = {}
    for name in names:
        parts = re.findall(r"[a-z0-9]+", name.lower())
        for take in (len(parts), 1):
            if not parts or (take == 1 and len(parts[0]) < 4):
                continue
            for at in range(len(words) - take + 1):
                if all(_close(word, part) for word, part in zip(words[at:at + take], parts[:take], strict=True)):
                    found.setdefault(name, set()).update(range(at, at + take))
    if len(found) != 1:
        return "", words
    name, taken = next(iter(found.items()))
    return name, [word for at, word in enumerate(words) if at not in taken]


def _only(words: list[str], known: set[str]) -> bool:
    return all(word in _FILLER or word in known for word in words)


def _other_way(whole: str, text: str, vendor: str) -> bool:
    """Whether it asks about our own side of it: what they owe us, what we sent them, what they got from us."""
    if re.search(r"\bowe[sd]? (?:us|me)\b|\b(?:we|i) (?:ever |not )?sen[dt]\b|\bsen[dt]\b.* to\b|\bour\b|\b(?:invoice|bill)s? to\b(?! (?:us|me)\b)", text):
        return True
    # "owed to us", "discounts we give", "did we bill Acme".
    if re.search(r"\b(?:to|from) (?:us|me)\b|\bwe (?:give|gave|offer)\b|\b(?:we|i) (?:ever |not |already )?(?:bill|billed|invoice|invoiced)\b", whole):
        return True
    if not vendor:
        return False
    first = re.findall(r"[a-z0-9]+", vendor.lower())[0]
    # "does Acme owe us", "has Acme received it": the vendor is the one who does it.
    return re.search(rf"\b(?:does|do|did|has|have|will) {first}\w*(?: \w+)? (?:owe|get|got|receive|received)\b|\b{first}\w* owes?\b", whole) is not None


def _when(text: str) -> str:
    # "before next week", "next month end" and "the end of next week" are other days than the ones below.
    if re.search(r"\bbefore\b|\bnext month\b|\bend of (?:(?:the|this|next) )?week\b", text):
        return ""
    said = [when for pattern, when in ((r"\btomorrow\b", "tomorrow"), (r"\btoday\b", "today"), (r"\bthis week\b", "this week"), (r"\bnext week\b", "next week"),
                                       (r"\bmonth end\b|\bend of (?:the )?month\b", "month end"), (r"\bthis month\b", "this month")) if re.search(pattern, text)]
    return said[0] if len(said) == 1 else ""


def plain(question: str, vendors: list[str], people: list[str]) -> str:
    """``question`` in the chat's own words when it is one of the everyday ones; else as it was typed.

    ``vendors``: who Bills to pay has bills of. ``people``: who has written."""
    words = _words(question)
    if not words or len(words) > 14 or words[0] == "and" or re.search(r"\bof (?:the|those|these|them)\b", " ".join(words)):
        return question
    vendor, rest = _named(words, vendors)
    text = " ".join(rest)
    has = lambda pattern: re.search(pattern, text) is not None
    if _other_way(" ".join(words), text, vendor) or re.search(r"\bok(?:ay)? to pay\b|\bapproved\b", question, re.I):
        return question
    if not vendor:
        person, others = _named(words, people)
        if person and has_word(others, r"say|said|says|note|notes|message|wrote|heard|hear") and "to" not in others and _only(others, _SAID):
            return f"what did {person.split()[0]} say?"
        if has(r"\bholds?\b|\bheld up\b|\bblocked\b|\bshould ?n[o]?t pay\b") and has(r"\b(?:what|why|which|any|anything|list|show|holds|on hold)\b") and _only(rest, _HOLD) and not has(r"\b(?:not|shouldnt)\b(?! pay)"):
            return "what is on hold and why?"
        if has(r"\b(?:who|anyone|anybody|vendors?)\b|\bmissing bills?\b") and has(r"\b(?:bills?|invoices?)\b") and has(r"\b(?:missing|waiting|havent|hasnt|not|aint)\b") and _only(rest, _MISSING):
            return "who hasn't sent a bill this month?"
    if has(r"\bdiscounts?\b|2/10|\bpay(?:ing)? early\b|\bearly pay") and not vendor and _only(rest, _DISCOUNT):
        return "which discounts end soon?"
    if has(r"\boverdue\b|\bpast ?due\b|\blate (?:bills?|invoices?|payments?)\b|\bbehind on\b") and _only(rest, _OVERDUE):
        bills = "bills " if has(r"\b(?:bills?|invoices?)\b") else ""
        return f"which {vendor} bills are overdue?" if vendor else "which bills are overdue?" if bills else "what is overdue?"
    if not vendor and has(r"\b(?:today|yesterday|this am)\b") and has(r"\b(?:came|come|arrived|landed|new|mails?|emails?|inbox|got|get|received)\b") and _only(rest, _CAME):
        return f"what came in {'yesterday' if has(r'yesterday') else 'today'}?"
    if vendor and has(r"\b(?:bills?|billed|invoices?)\b") and has(r"\b(?:did|sent|send|got|received|in|come|came|arrived|have|has|yet|billed|there)\b") \
            and not has(r"\b(?:what|which|how)\b|^(?:send|show|list|give)\b") and _only(rest, _SENT):
        return f"did {vendor} send their invoice?"
    if (has(r"\b(?:owe|owed|owing|balance|payables?)\b") or vendor and has(r"\boutstanding\b")) and _only(rest, _OWE):
        return f"what do we owe {vendor}?" if vendor else "what do we owe?"
    if not vendor and has(r"\bdue\b|\bpayables\b|\b(?:need|needs|gotta|hasta|have to)\b.*\b(?:pay|paid)\b|\bget paid\b") and not has(r"\bby\b") and (when := _when(text)) and _only(rest, _DUE) \
            and (has(r"\bdue\b") or not has(r"\b(?:did|was|were)\b") and (not has(r"\bpaid\b") or has(r"\b(?:get|be) paid\b"))):
        # What there is to pay is the bills due then, as Bills to pay has them; "due" alone takes in every deadline.
        start = "which bills are" if has(r"\b(?:bills?|invoices?)\b") or not has(r"\b(?:due|deadlines?)\b") else "what is"
        return f"{start} due {'at ' if when == 'month end' else ''}{when}?"
    return question


def has_word(words: list[str], pattern: str) -> bool:
    return any(re.fullmatch(pattern, word) for word in words)
