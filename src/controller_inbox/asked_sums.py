"""Mail and papers that ask for a sum under any name: a notice of a portal that lays out "Amount" and "Due date", a table of
accounts with a sum and a day each, a permit's fee "if postmarked by December 31", the deposit that holds a date, the
shortfall of a year's common area costs.

What they are called is not asked. One thing is looked for: a sum to be paid now, with the day it is wanted by or the way
to pay it, that isn't paid, doesn't pay itself, isn't the reader's own money and is no price still to be agreed. The words of a
plain bill are read in plain_bills.py, which asks here when its own rules find none.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Collection
from dataclasses import dataclass
from datetime import date, timedelta

from controller_inbox import mail_words, plain_bills, who_owes
from controller_inbox.extract import _ANY_DATE, _MONTH, parse_due_date
from controller_inbox.mail_words import _straight
from controller_inbox.patterns import when_used

MOST = plain_bills.MOST


@dataclass(frozen=True)
class Asked:
    """A sum that is asked for: how much, by which day ("" when none can be told), and the number it goes by, if any."""

    amount: float
    due: str = ""
    number: str = ""
    account: str = ""


# --- Sums and days ------------------------------------------------------------------------------------------------------------

_MONEY = r"(?:USD[ ]?|US\$[ ]?|\$[ ]?)?(?:\d{1,3}(?:,\d{3})+|\d{1,7})\.\d\d(?![\d%]|[.,]\d)|(?:USD[ ]?|US\$[ ]?|\$[ ]?)(?:\d{1,3}(?:,\d{3})+|\d{1,7})(?![\d%]|[.,]\d)|(?<![\d.,])\d{1,3}(?:,\d{3})+(?![\d%]|[.,]\d)"
_SUM = when_used(r"(?<![\w.,/-])(?:" + _MONEY + ")", re.IGNORECASE)
_DATE = r"(?:(?:mon|tue|wed|thu|fri|sat|sun)[a-z]{0,6}\.?,?[ ]+)?(?P<day>" + _ANY_DATE + r"|" + _MONTH + r"\.?[ ]+\d{1,2}(?:st|nd|rd|th)?\b(?![ ]*[-/\d])|\d{1,2}(?:st|nd|rd|th)?[ ]+" + _MONTH + r"\b)"
# "2.535,00": thousands with a full stop and cents after a comma, on a paper that writes no sum the other way round.
_EUROPEAN = when_used(r"(?<![\d.,])(\d{1,3}(?:\.\d{3}){0,3}),(\d\d)(?![\d,.])")


def _in_dollars_and_cents(text: str) -> str:
    if not re.search(r"\d\.\d{3},\d\d(?!\d)", text) or re.search(r"\d,\d{3}\.\d\d(?!\d)", text):
        return text
    return _EUROPEAN.sub(lambda match: match.group(1).replace(".", ",") + "." + match.group(2), text)


def as_printed(text: str) -> str:
    """A file's text with the rows of its tables as they stand on the paper. They are kept with the heading before each cell
    ("Named insured: MINIMUM DUE | Hollis Hall: $4,318.75"), and the first row of a notice is no heading."""
    rows = [line.split(" | ") if " | " in line else [line] for line in text.split("\n")]
    heads = Counter(cell.partition(": ")[0] for cells in rows if len(cells) > 1 for cell in cells if ": " in cell)
    if max(heads.values(), default=0) < 3:
        return text
    out = []
    for cells in rows:
        bare = [cell.partition(": ")[2] if heads.get(cell.partition(": ")[0], 0) > 2 and ": " in cell else cell for cell in cells]
        out.append(" | ".join(cell for cell in bare if cell.strip() != "not listed"))
    return "\n".join(out)


def _value(raw: str) -> float:
    return round(float(re.sub(r"[^\d.]", "", raw)), 2)


def _sums(text: str) -> list[float]:
    return [_value(match.group(0)) for match in _SUM.finditer(text)]


def _day(raw: str, as_of: date) -> str:
    read = parse_due_date(re.sub(r"(?<=\d)(?:st|nd|rd|th)\b", "", raw), as_of=as_of) or ""
    # A day long gone or far ahead is another one: the policy's, the lease's.
    return read if read and -400 < (date.fromisoformat(read) - as_of).days < 400 else ""


_LABELLED_DAY = when_used(r"\b(?:due(?:[ ]+date)?|pay[ ]+by|payable[ ]+by|payment[ ]+date)(?:[ ]+(?:on[ ]+or[ ]+before|no[ ]+later[ ]+than|by|on|before|is))?[ \t:.|]{1,60}" + _DATE, re.IGNORECASE)
_DAY_TO_PAY_BY = when_used(
    r"\b(?:if[ ]+)?(?:not[ ]+(?:received|paid)|unpaid|payable|paid|received|postmarked|due|reach(?:es)?[ ]+us|latest|no[ ]+later[ ]+than|in[ ]+hand)[ ]*,?[ ]*(?:(?:no[ ]+later[ ]+than|on[ ]+or[ ]+before|by|before|on|after)[ ]+)?(?:the[ ]+)?" + _DATE, re.IGNORECASE
)
_BY = when_used(r"\b(?:by|before|until|till?|latest|no[ ]+later[ ]+than)[ ]+(?:the[ ]+)?" + _DATE, re.IGNORECASE)
_HOW_MANY = {"ten": 10, "fourteen": 14, "fifteen": 15, "twenty": 20, "thirty": 30, "forty-five": 45, "sixty": 60}
_DAYS_OF_THIS = when_used(
    r"\b(?:payable|due|paid|pay|payment)\b[^.\n]{0,60}?\bwithin[ ]+(?:(?P<word>" + "|".join(_HOW_MANY) + r")\b(?:[ ]+\(\d\d\))?|(?P<n>\d\d))[ ]+(?:calendar[ ]+)?days[ ]+(?:of|from|after)[ ]+(?:the[ ]+)?(?:date[ ]+(?:of[ ]+(?:this|the)[ ]+(?:letter|notice|statement)|hereof)|this[ ]+(?:letter|notice|statement)|receipt)\b",
    re.IGNORECASE,
)


def _one_day(pattern: re.Pattern[str], text: str, as_of: date) -> str:
    days = {day for match in pattern.finditer(text) if (day := _day(match.group("day"), as_of))}
    return days.pop() if len(days) == 1 else ""


def day_asked(text: str, *, as_of: date) -> str:
    """The one day a paper or a letter wants its money by, or "": the one labelled so, the one it names as the last, or so many
    days from its own date."""
    joined = " ".join(text.split("\n"))
    if day := _one_day(_LABELLED_DAY, text, as_of):
        return day
    for pattern in (_DAY_TO_PAY_BY, _BY):
        if day := _one_day(pattern, joined, as_of):
            return day
        if pattern.search(joined):
            return ""  # several: which of them it is can't be told
    if within := _DAYS_OF_THIS.search(joined):
        from controller_inbox.invoices import invoice_date

        days = _HOW_MANY.get((within.group("word") or "").lower()) or int(within.group("n"))
        return ((invoice_date(text, as_of) or as_of) + timedelta(days=days)).isoformat()
    return ""


# --- What makes it none ---------------------------------------------------------------------------------------------------------

# Words of an estimate or a new rent beside what is owed: a year's settlement sets the one against the other.
_BESIDE_IT = when_used(
    r"\bestimat(?:e|es|ed)\b|\bbudget(?:ed)?\b|\bpro[\s-]?forma\b|\border\s+total\b|\b(?:starting|beginning|effective)\s+(?:in\s+|on\s+)?" + _MONTH + r"\b[^\n$]{0,60}\$|"
    r"\b(?:auto-?\s?pay|automatic\s+payments?)\s*[:=]?\s*(?:0|none|no|off)\b|\b(?:deposit\s+is\s+)?(?:not\s+|non-?\s?)?refundable\b[^.\n]{0,80}|\breceipt\s+of\b",
    re.IGNORECASE,
)
# A paper or notice headed as a price still to be agreed, or as an order. "Purchase order: 4471" is only a bill's reference.
_HEADED_A_PRICE = when_used(
    r"^[^\w\n]{0,8}(?:(?:quot(?:e|ation)|estimate|proposal|sales[ \t]+order|order[ \t]+confirmation|cotizaci[oó]n|presupuesto)\b|purchase[ \t]+order\b(?![ \t]*(?:no\.?|number|#)?[ \t]*:))|^[^\n]{0,40}\b(?:estimate|quotation)[ \t]*$",
    re.IGNORECASE | re.MULTILINE,
)


def _headed_a_price(head: str, text: str) -> bool:
    top = [line for line in text[:1500].split("\n") if line.strip()][:6]
    return bool(_HEADED_A_PRICE.search("\n".join([_straight(head), *top])))


# The date, the room or the place in the works that is held for the reader: they are not asked to join something.
_HELD_FOR_YOU = when_used(r"\b(?:to|we(?:'ll|\s+will)?|can|only)\s+(?:reserve|hold|save|book|keep)\b[^.\n$]{0,40}|\bpayments?\s+(?:is|are)\s+accepted\b[^.\n]{0,60}|\b(?:we|i)\s+will\s+send\s+(?:you\s+)?(?!a\s+check|payment|the\s+(?:check|payment|money))[^.\n]{0,40}", re.IGNORECASE)
_SIGN_UP = r"early[ -]bird|tickets?|conference|seminar|webinar|workshop|raffle|sweepstakes|donat\w+|sponsor\w*|pledge"
# Asked of anybody who likes to come. A licence's or a car's registration fee is owed, so the fee rule doesn't go by "register".
_FOR_WHOEVER_COMES = when_used(r"\b(?:" + _SIGN_UP + r")\b", re.IGNORECASE)
_OPEN_TO_ALL = when_used(r"\b(?:regist(?:er|ration)|enroll\w*|sign\s+up|seats?|spots?\s+(?:left|remain)|limited\s+time|\d\d?\s?%\s+off|" + _SIGN_UP + r")\b", re.IGNORECASE)
_PUT_TO_YOU = when_used(
    r"\b(?:quot(?:e|es|ed|ation)|proposal|bid)\b|\bif\s+you(?:'d|\s+would|\s+decide|\s+choose|\s+wish)\b[^.\n]{0,40}\b(?:go|proceed|accept|order|book|sign|like)\b|\b(?:let\s+(?:me|us)\s+know|tell\s+(?:me|us))\s+(?:if|whether)\s+you\b[^.\n]{0,40}\b(?:want|go\s+ahead|proceed|like)\b|\b(?:good|valid)\s+(?:for|until|through)\b|\bupon\s+(?:acceptance|award)\b",
    re.IGNORECASE,
)
_YOU_PAID = when_used(
    r"\bdeposit\s+(?:was|has\s+been|of\s+\S+\s+(?:was|has\s+been))\s+(?:paid|received|posted|returned|applied|credited)\b|\b(?:received|got|thank\s+you\s+for|thanks\s+for|return(?:ing)?|refund(?:ing)?|less)\s+(?:the\s+|your\s+)?(?:\$[\d,.]{1,14}\s+)?(?:\w+\s+)?(?:deposit|down\s+payment|advance)\b|"
    # Money on its way to the reader: a customer's deposit, their own given back, an advance on their pay.
    r"\b(?:i|we)(?:'ll|'ve|\s+will|\s+have)?\s+(?:send|sent|pay|paid|mail(?:ed)?|drop|wired?)\s+(?:you\s+)?(?:the|a|our)\s+(?:\$[\d,.]{1,14}\s+)?(?:deposit|down\s+payment|advance|retainer)\b|\bback\s+to\s+you\b|\b(?:paid|sent)\s+to\s+you\b|"
    r"\byou(?:'re|\u2019re|\s+are)\s+(?:due|owed)\s+\$|"
    r"\b(?:direct|mobile|bank|cash)\s+deposits?\b|\bdeposited\b|\b(?:our|my)\s+(?:deposit|down\s+payment|payment|check)\b|\byour\s+(?:invoice|customer)\b|\b(?:cash|salary|payroll|pay)\s+advance\b",
    re.IGNORECASE,
)


def _nothing_to_pay(head: str, text: str) -> bool:
    """Whether a text says that it is paid, pays itself, or is about somebody else's money or a price to be agreed."""
    said = _BESIDE_IT.sub(" ", plain_bills._FINE.sub(" ", f"{_straight(head)}\n{text}"))
    whole = " ".join(said.split())
    if plain_bills._NOT_OWED.search(said) or plain_bills._NOT_OWED.search(whole) or plain_bills.no_bill_yet(text):
        return True
    if plain_bills._not_the_readers(_HELD_FOR_YOU.sub(" ", said)):
        return True
    # "Less estimated payments received", "False alarm, 3rd": a line of figures tells how the sum came about.
    told = "\n".join(line for line in text.split("\n") if not plain_bills._LAST_ON_LINE.search(line))
    return bool(mail_words.pays_itself(said) or mail_words.paid_already(head, said) or who_owes.ends_at_zero(text) or who_owes.settled(head, told))


# --- 1. Fields laid out by a machine ---------------------------------------------------------------------------------------------

_FIELD = when_used(r"^[ \t>|*-]{0,12}(?P<label>[A-Za-z][A-Za-z .#/-]{1,30}?)[ \t]{0,20}(?::[ \t]{0,40}|\t[ \t]{0,40}|[ ]{2,60}|\.{3,60}[ ]{0,20}|\|[ ]{0,20})(?P<value>\S[^\n]{0,80})$", re.MULTILINE)
_AMOUNT_LABEL = when_used(r"(?:(?:invoice|bill|document|current|new|outstanding|open|net|total|gross)[ ]+)*(?:amount|balance|total)(?:[ ]+(?:now[ ]+)?(?:due|payable|owed|outstanding|to[ ]+pay))?", re.IGNORECASE)
_DAY_LABEL = when_used(r"(?:payment[ ]+|invoice[ ]+|net[ ]+)?due(?:[ ]+(?:date|by|on|on[ ]+or[ ]+before))?|pay(?:ment)?[ ]+(?:by|due|due[ ]+(?:date|by|on)|on[ ]+or[ ]+before)|payable[ ]+(?:by|on)", re.IGNORECASE)
_NUMBER_LABEL = when_used(r"(?:document|invoice|bill|doc\.?)(?:[ ]*(?:no\.?|number|num|nr\.?|id|#))?", re.IGNORECASE)
_KIND_LABEL = when_used(r"(?:(?:document|payment|invoice|bill)[ ]+)?(?:type|kind|status)", re.IGNORECASE)
_NO_BILL_VALUE = when_used(r"\b(?:quot\w*|estimate|proposal|(?:purchase|sales)\s+order|order|credit|receipt|remittance|paid|payment\s+(?:sent|advice)|scheduled|draft|void\w*|cancel\w*|closed|processing|refund\w*|payout)\b", re.IGNORECASE)
_WHOLE_SUM = when_used(r"(?P<sum>(?:" + _MONEY + r"))(?:[ ]*(?:USD|US\$))?", re.IGNORECASE)
_WHOLE_DAY = when_used(_DATE + r"\.?", re.IGNORECASE)
# A notice about what the reader sent out: their customer opened it, or it was sent for them.
_SENT_BY_YOU = when_used(
    r"\b(?:(?:your|to\s+your)\s+(?:customer|client)|you(?:'ve|\s+have)?\s+(?:sent|issued|created)|(?:was|has\s+been)\s+(?:sent\s+to|viewed\s+by|opened\s+by|paid\s+by)|sent\s+on\s+your\s+behalf|you(?:'ve|\s+have)\s+been\s+paid|will\s+be\s+(?:deposited|paid\s+to\s+you)|payout)\b", re.IGNORECASE
)


def laid_out(subject: str, text: str, *, as_of: date) -> Asked | None:
    """What a notice asks whose fields stand one to a line: an amount and the day it is due, whoever sent it."""
    amounts: dict[str, float] = {}
    days: set[str] = set()
    number = ""
    for match in _FIELD.finditer(text):
        label, value = match.group("label").strip(), match.group("value").strip()
        if _AMOUNT_LABEL.fullmatch(label) and (found := _WHOLE_SUM.fullmatch(value)):
            amounts[label.lower()] = _value(found.group("sum"))
        elif _DAY_LABEL.fullmatch(label) and (found := _WHOLE_DAY.fullmatch(value)):
            days.add(_day(found.group("day"), as_of))
        elif _KIND_LABEL.fullmatch(label) and _NO_BILL_VALUE.search(value):
            return None
        elif not number and _NUMBER_LABEL.fullmatch(label) and re.fullmatch(r"(?=[\w/.-]*\d)[\w/.-]{2,24}", value) and not _WHOLE_DAY.fullmatch(value):
            number = value
    due = {value for label, value in amounts.items() if re.search(r"due|payable|owed|to pay", label)}
    sums = due or set(amounts.values())
    if len(sums) != 1 or len(days) != 1 or not (day := days.pop()) or not (amount := sums.pop()):
        return None
    if _SENT_BY_YOU.search(f"{subject}\n{text}") or _headed_a_price(subject, text) or _nothing_to_pay(subject, text):
        return None
    return Asked(amount, day, number)


# --- 2. A table of accounts --------------------------------------------------------------------------------------------------------

_ACCOUNTS_HEAD = when_used(r"^(?=[^\n]{0,200}\b(?:account|acct|service|unit|location|property|meter|policy)\b)(?=[^\n]{0,200}\b(?:amount|balance|total)\b)(?=[^\n]{0,200}\b(?:due|pay[ ]+by)\b)[^\n]{1,200}$", re.IGNORECASE | re.MULTILINE)
# Who owes the reader, listed account by account. "Dear customer" says nothing of the kind.
_OWED_TO_THE_READER = when_used(r"\b(?:receivables?|customers\b|clients\b|tenants\b|(?:paid|payments?|deposits?)\s+to\s+you)\b", re.IGNORECASE)
_FULL_DATE = when_used(r"(?<![\w/-])(?:" + _ANY_DATE + r")(?![\w/-])", re.IGNORECASE)


def accounts(subject: str, text: str, *, as_of: date) -> tuple[Asked, ...]:
    """The bills a notice lists for several accounts, each on a line with its own sum and day: "Account  Address  Amount  Due".
    None when the lines can't all be read, or it is a vendor's list of invoices (each of those came by itself)."""
    text = _straight(text)[:MOST]
    head = _ACCOUNTS_HEAD.search(text)
    if head is None or re.search(r"\binvoice\b", head.group(0), re.IGNORECASE) or _OWED_TO_THE_READER.search(f"{subject}\n{text[: head.end()]}"):
        return ()
    found = []
    for line in text[head.end() :].lstrip("\n").split("\n")[:60]:
        if not line.strip():
            if found:
                break
            continue
        sums, days = _sums(line), [match.group(0) for match in _FULL_DATE.finditer(line)]
        if re.match(r"\W*(?:total|sum)\b", line, re.IGNORECASE) or not re.search(r"\w", line):
            break
        if len(sums) != 1 or not days:
            return ()
        if not sums[0] or re.search(r"\b(?:auto-?\s?pay|paid|scheduled|draft(?:ed)?)\b", line, re.IGNORECASE):
            continue
        first = re.match(r"[ \t|]*((?=[\w-]*\d)[\w-]{3,24})(?=[ \t|])", line)
        found.append(Asked(sums[0], _day(days[-1], as_of), account=first.group(1) if first else ""))
    if len(found) < 2 or not all(one.due for one in found):
        return ()
    return () if _SENT_BY_YOU.search(f"{subject}\n{text}") or _nothing_to_pay(subject, text) else tuple(found)


# --- 3. A fee by a day, a deposit, a sum called owed ----------------------------------------------------------------------------------

_FEE_BY = when_used(
    r"\b(?:total|fee|amount|pay|premium|dues)\b[^\n\d]{0,40}?\b(?:if[ ]+)?(?:postmarked|paid|received|pay)[ ]+(?:by|on[ ]+or[ ]+before|before|through)[ ]+" + _DATE + r"[ \t:.|]{0,60}(?P<sum>" + _MONEY + ")", re.IGNORECASE
)


def _fee_by_a_day(text: str, as_of: date) -> Asked | None:
    """"Total fee if postmarked by 12/31/2026   475.00", over a higher one for later: the first whose day hasn't passed."""
    found = sorted({(day, _value(match.group("sum"))) for match in _FEE_BY.finditer(text) if (day := _day(match.group("day"), as_of)) and day >= as_of.isoformat()})
    return Asked(found[0][1], found[0][0]) if found and [day for day, _sum in found].count(found[0][0]) == 1 else None


_PART = when_used(
    r"\b(?:deposit|down[ ]+payment|advance|pre-?payment|prepay|retainer|up[ ]+front|to[ ]+hold[ ]+(?:it|them|this|that|the|your)|\d\d[ ]?%[ ]+down|(?P<after>comes[ ]+off[ ]+(?:the|your)|goes[ ]+towards?))\b", re.IGNORECASE
)
_THE_REST = when_used(r"\b(?:balance|remain\w*|the\s+rest|rest|refund\w*|per\s+(?:day|night|week|month))\b", re.IGNORECASE)
_WANTED = when_used(r"\b(?:need|needs|required?|requires|ask\s+(?:for|you)|due|waits?|waiting|please|payable|hold(?:s|ing)?|held|received|reserve[sd]?|release[sd]?|send|prepay|by|latest)\b", re.IGNORECASE)
_HEADING = 40  # a line no longer than this can be the heading of the next


def _beside(text: str) -> dict[float, str]:
    """The sums that stand beside "deposit", "30% advance" or "to hold it", each with what is said right after it."""
    found: dict[float, str] = {}
    lines = text.split("\n")
    for n, line in enumerate(lines):
        for word in list(_PART.finditer(line))[:10]:
            after, before = line[word.end() : word.end() + 90], line[max(0, word.start() - 60) : word.start()]
            if not after.strip(" .:") and len(line) <= _HEADING and n + 1 < len(lines):
                after = lines[n + 1][:90]
            ahead, behind = _SUM.search(after), list(_SUM.finditer(before))
            if behind and (word.group("after") or not ahead or len(before) - behind[-1].end() < 4):
                found.setdefault(_value(behind[-1].group(0)), before[behind[-1].end() :] + line[word.start() :][:90])
            elif ahead and not _THE_REST.search(after[: ahead.start()]):
                found.setdefault(_value(ahead.group(0)), after[ahead.end() :])
    found.pop(0.0, None)
    return found


def _deposit(text: str) -> tuple[float, str] | None:
    """The part that is asked for now, not the whole price. When a share is given ("25% of the total"), it has to be that share
    of another sum that is printed."""
    if not _WANTED.search(text):
        return None
    near = _beside(text) or _beside(plain_bills._joined(text))
    if len(near) > 1:
        every, shares = set(_sums(text)), {int(one) for one in re.findall(r"(?<!\d)([1-9]\d)[ ]?%", text)}
        near = {value: said for value, said in near.items() if any(abs(whole * share / 100 - value) < 0.006 for whole in every for share in shares)}
    return next(iter(near.items())) if len(near) == 1 else None


def _wanted_day(own: str, as_of: date) -> str:
    """The last day a letter gives in its own way: "I can keep the dates until Tuesday the 15th"."""
    from controller_inbox.the_day import days_said

    days = {one.day for one in days_said(own, as_of=as_of) if one.weight > 1 or re.search(r"\b(?:until|till?|latest)\b", one.sentence, re.IGNORECASE)}
    return days.pop() if len(days) == 1 else ""


_PAY_TO = when_used(r"\b(?:payable\s+to|(?:pay|remit)\s+to\s{0,3}(?::|(?-i:[A-Z]))|(?:checks?|cheques?|money\s+order)\s+(?:(?:or|and)\s+[\w ]{3,20}\s+)?(?:out\s+)?to|by\s+(?:check|card)|write\s+[^.\n]{2,40}\s+on\s+(?:the|your)\s+check)\b", re.IGNORECASE)
_LIST_OF_THEM = when_used(r"\bstatement\s+of\s+account\b|\baccount\s+statement\b|\bopen\s+(?:invoices|items)\b|\baging\b", re.IGNORECASE)


def asked(head: str, text: str, *, as_of: date, letter: bool = False, need_day: bool = True) -> Asked | None:
    """What a paper or an outsider's letter asks to be paid now, or None. ``head``: the letter's subject or the file's name.
    ``need_day``: a deposit counts only with the day it is wanted by."""
    text = _in_dollars_and_cents(_straight(text)[:MOST])
    if not re.search(r"\d", text):
        return None
    if letter and (found := laid_out(head, text, as_of=as_of)):
        return found
    by_a_day, part = _fee_by_a_day(text, as_of), _deposit(text)
    if by_a_day is None and part is None and _owed(text)[0] is None:
        return None
    said = _BESIDE_IT.sub(" ", f"{_straight(head)}\n{text}")
    if _headed_a_price(head, text) or (by_a_day and _FOR_WHOEVER_COMES.search(said)):
        return None
    if _PUT_TO_YOU.search(said) or _LIST_OF_THEM.search(said) or _nothing_to_pay(head, text) or _SENT_BY_YOU.search(said):
        return None
    if letter and (mail_words.sells(text) or mail_words.pitches(text) or mail_words.invoice_to_come(text) or who_owes.owed_to_you(head, text) or who_owes.wants_your_invoice(head, text) or mail_words.pays_you(head, text)):
        return None
    if by_a_day is not None:
        return by_a_day
    if part is not None:
        # Its own day stands beside it: "Deposit (30%)  $444.00  due 27 November 2026", over the day of the balance.
        day = _one_day(_ITS_DAY, part[1], as_of) or _last_day(text, as_of, letter)
        if (day or not need_day or re.search(r"\bprepay\b", text, re.IGNORECASE)) and not (_OPEN_TO_ALL.search(said) or _YOU_PAID.search(said)):
            return Asked(part[0], day, _number(text))
    day = _last_day(text, as_of, letter)
    amount, how = _owed(text)
    if amount is None or _YOU_PAID.search(said) or not (day or _PAY_TO.search(text)) or (how != "owed" and not (how == "total" and day and _PAY_TO.search(text))):
        return None
    return None if part is not None and amount != part[0] else Asked(amount, day, _number(text))


_ITS_DAY = when_used(r"\b(?:due|by|before|latest)[ ]+(?:on[ ]+|the[ ]+)?" + _DATE, re.IGNORECASE)


def _last_day(text: str, as_of: date, letter: bool) -> str:
    text = _BESIDE_IT.sub(" ", text)  # "refundable until February 1"
    return day_asked(text, as_of=as_of) or (_wanted_day(text, as_of) if letter else "")


def _owed(text: str) -> tuple[float | None, str]:
    """What a text calls owed, or its total. Of a premium's notice the least that is due now, not what is left of the year."""
    if plain_bills._A_PREMIUM.search(text):
        least = {_value(match.group("sum") or match.group("sum2")) for match in plain_bills._MINIMUM_DUE.finditer(text)} - {0.0}
        if len(least) == 1:
            return least.pop(), "owed"
    return plain_bills.amount_said(text)


# "PRO FORMA  PF-2207", "Document no.: NS-70552", "write ROW-0417 on the check": what the payment goes by. An account's or a
# policy's number is no bill's: it comes again next month.
_GOES_BY = when_used(r"\bpro[ -]?forma(?:[ ]+invoice)?[ ]*(?:no\.?|number|#)?[ :]*(?P<a>(?=[\w-]*\d)[A-Z0-9][\w-]{2,20})(?![\w/.])|\b(?:write|put|include)[ ]+(?P<b>(?=[\w-]*\d)[A-Z][\w-]{3,20})[ ]+on[ ]+(?:the|your)[ ]+check\b", re.IGNORECASE)


def _number(text: str) -> str:
    found = {match.group("a") or match.group("b") for match in _GOES_BY.finditer(" ".join(text.split("\n")))}
    return found.pop() if len(found) == 1 else ""


# --- Papers ---------------------------------------------------------------------------------------------------------------------------

_ANOTHER_PAPER = when_used(
    r"\b(?:quot(?:e|ation)|estimate|proposal|bid|purchase\s+order|change\s+order|packing\s+(?:slip|list)|delivery\s+ticket|receipt|credit\s+(?:memo|note)|remittance|waiver|order\s+(?:confirmation|acknowledg\w+)|sales\s+order|price\s+list|"
    r"payroll|budget|register|time\s?sheet|bank\s+statement|account\s+statement|statement\s+of\s+account|w-?9|loan|minutes|resume)\b",
    re.IGNORECASE,
)


def on_paper(name: str, text: str, *, as_of: date, ours: Collection[str] = (), need_day: bool = True) -> Asked | None:
    """What a file asks to be paid now, whatever it is called. ``ours``: the reader's own mail domains: a paper of theirs asks
    their customer."""
    name = re.sub(r"[_.-]+", " ", name)
    text = as_printed(_straight(text)[:MOST])
    if _ANOTHER_PAPER.search(_BESIDE_IT.sub(" ", f"{name}\n{text[:200]}")) or plain_bills.lists_several(f"{name}\n{text}"):
        return None
    if _by_us(text, ours):
        return None
    return asked(name, text, as_of=as_of, need_day=need_day)


def _by_us(text: str, ours: Collection[str]) -> bool:
    """Whether the reader's own company is at the top of a paper, or is whom it asks to pay."""
    stems = [stem for domain in ours if len(stem := re.sub(r"[^a-z0-9]", "", domain.lower().split(".")[0])) >= 5]
    if not stems:
        return False
    top = [line for line in text[:1500].split("\n") if line.strip() and not line.startswith("[")][:3]
    paid = [text[match.end() : match.end() + 60] for match in _PAY_TO.finditer(text)]
    return any(re.sub(r"[^a-z0-9]", "", one.lower()).startswith(stem) for one in (*top, *paid) for stem in stems)


# --- What a colleague says over one they pass on -----------------------------------------------------------------------------------------

_DEALT_WITH = when_used(
    r"\b(?:paid|on\s+hold|hold\s+(?:off|this|it)|handled|(?:took|taken)\s+care|fyi|for\s+your\s+(?:records?|files?|information)|dispute\w*|ignore|disregard|(?:don't|do\s+not|dont|not|never)\s+(?:need\s+to\s+)?(?:pay|owe|ours|order\w*)|"
    r"(?:not|isn't|isnt)\s+(?:ours|right|correct|due)|wrong|i(?:'ll|\s+will)\s+(?:pay|handle|take|call|sort)|cancel\w*|too\s+(?:much|expensive|high)|scam|fake|suspicious|legit|did\s+(?:we|you)|do\s+we)\b(?!\s+for\b)",
    re.IGNORECASE,
)


def leaves_it_to_you(own: str, *, paper: bool = False) -> bool:
    """Whether what a colleague writes over it leaves it to the reader: it doesn't say that it is paid, held, wrong or only to
    know, and (of an email under theirs) asks nothing about it."""
    said = re.sub(r"(?i)\b(?:un|til\w*\s+(?:it'?s|its|they're)\s+|(?:to|gets?|be|just)\s+(?:be\s+|get\s+)?)paid\b", " ", _straight(own))
    return not (_DEALT_WITH.search(said) or who_owes.settled("", own) or mail_words.says_nothing_is_wanted("", said) or ("?" in said and not paper))
