"""Month-end asked of Ask CloseDesk in ordinary words, with no model: "what's still missing for December?", "has the
electric bill come?", "which bills came late for November?", "can I close December?", "what did Acme bill us last month,
and the month before?".

Nothing is worked out here: what is missing, came later or is still open is read off the Month-end page
(``month_end.board``), and whether one vendor's bill came is ``bills_asked.whether_sent``. No amount is ever given for a
bill that isn't here.

A question is read this way only when the whole of it is one of these. It is put in plain spelling, without words that
change nothing ("still", "pls"), with "@" for each month it names, "#" for closing it and "$" for one vendor (``_plain``,
``_months``, ``_CLOSING``, ``_Names``). Then every word left must be one its kind of question knows (``_KINDS``), with the words
that make it that kind, and none that turn it round (our own bills to others). One word more and it goes on as typed."""

from __future__ import annotations

import re
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from typing import Any

from controller_inbox import asked, bills_asked, month_end, monthly_bills
from controller_inbox.actions import received_day
from controller_inbox.config import Settings
from controller_inbox.models import EmailRecord
from controller_inbox.patterns import plain_letters, when_used
from controller_inbox.store import Store

LONGEST = 200  # characters of a question of this kind
SHOWN = 8  # rows of a list; the rest are counted, and are on the page
MOST_MONTHS = 12

# How it is typed --------------------------------------------------------------------------------------------------

_SPELT = {
    "whats": "what is", "wats": "what is", "wat": "what", "wht": "what", "waht": "what", "wich": "which", "whch": "which", "whos": "who is", "wheres": "where is", "hows": "how is", "thats": "that is", "theres": "there is", "its": "its",
    "hasnt": "has not", "havent": "have not", "hvnt": "have not", "didnt": "did not", "isnt": "is not", "aint": "is not", "arent": "are not", "doesnt": "does not", "dont": "do not", "wasnt": "was not", "cant": "can not", "wont": "will not",
    "im": "i am", "ive": "i have", "were": "were", "weve": "we have", "hv": "have", "hav": "have", "r": "are", "u": "you", "n": "and", "w": "with", "b4": "before", "4": "for", "everythings": "everything is", "anythings": "anything is", "everyones": "everyone",
    "inv": "invoice", "invs": "invoices", "stmt": "statement", "stmts": "statements", "vendr": "vendor", "suppliers": "vendors", "supplier": "vendor", "recd": "received", "rcvd": "received", "rec'd": "received", "receved": "received",
    "elec": "electric", "prev": "last", "previous": "last", "prior": "last", "mth": "month", "mnth": "month", "mo": "month", "mos": "months", "mths": "months", "current": "this", "eom": "monthend", "everybody": "everyone", "anybody": "anyone", "everybodys": "everyone", "somebody": "someone", "hvae": "have", "ahve": "have",
    "gonna": "going to", "gotta": "have to", "til": "until", "till": "until", "thru": "through", "vs": "and", "versus": "and", "&": "and", "+": "and",
}
_NAMES = {name: n for n, full in enumerate(asked.MONTHS_ALL, start=1) for name in (full, full[:3])} | {"sept": 9, "decem": 12, "novem": 11}
# Words of the sentences below, for one letter wrong, missing, extra or swapped ("misisng", "decmber").
_KNOWN = frozenset(
    "missing statement statements invoice invoices vendor vendors billed invoiced arrived arrive received receive waiting electric electricity internet everyone anything everything anyone close closing ready before after "
    "still outstanding checklist status month months which accrue accrued accruals belong belongs behind monthly regular expected expecting finish stopping blocking holding which bills charge charged cleaning insurance telephone "
    "unreceived recurring should finalize arriving brought".split()) | {name for name in _NAMES if len(name) > 4}
_OWN = frozenset("match matched change changed changes changing writing write closet charger least number".split())  # words of their own, a letter from one of those
_NOTHING = frozenset("the a an our my us still yet now already just any currently exactly really actually else please pls plz thanks thx thank hey hi hello morning ok okay um so also again there usual then maybe quick question far lol haha btw fyi anyway honestly".split())
_ASIDE = when_used(
    r"\b(?:(?:can|could|would|will) you(?: please)?|(?:do you )?know (?:if|whether|what)|(?:tell|show|give) (?:me|us)|let me know|(?:i am |we are )?trying to (?:work out|see|find(?: out)?|figure out)|"
    r"(?:i )?(?:need|want) (?:a )?list of|(?:i )?(?:need|want) to (?:know|see)|(?:a )?list of|(?:i am )?wondering(?: if)?|(?:boss|manager|controller|cfo) (?:wants|asks|is asking)(?: to know)?|(?:please )?pull(?: up)?|by any chance|in total)\b|^(?:list|show|check(?:ing)?)\b|^(?:if|whether)\b")
_TOKEN = when_used(r"20\d\d-\d\d?|\d{1,2}/(?:20)?\d\d(?![/\d])|[a-z0-9&+]+(?:['\u2019][a-z]+)?")


def _slip(word: str) -> str:
    """The one known word this is a slip of; as it is when there is none, or more than one."""
    if len(word) < 4 or word in _KNOWN or word in _OWN or word in _NOTHING or word in _TOGETHER or word.isdigit():
        return word
    found = {known for known in _KNOWN if abs(len(known) - len(word)) <= 1 and len(known) > 3 and word[0] == known[0] and one_off(word, known)}
    return found.pop() if len(found) == 1 else word


def one_off(a: str, b: str) -> bool:
    """Whether one letter more, less, another or two swapped makes ``a`` of ``b``."""
    if a == b:
        return True
    at = next((n for n, (x, y) in enumerate(zip(a, b)) if x != y), min(len(a), len(b)))
    x, y = a[at:], b[at:]
    return x[1:] == y or x == y[1:] or x[1:] == y[1:] or (len(x) > 1 and len(y) > 1 and x[:2] == y[1::-1] and x[2:] == y[2:])


def _plain(sentence: str, *, slips: bool) -> str:
    out: list[str] = []
    for raw in _TOKEN.findall(plain_letters(sentence).replace("month-end", "monthend").replace("month end", "monthend").replace("u.s.", "us")):
        word = raw.replace("\u2019", "'")
        stem, _, end = word.partition("'")
        if end == "s":
            word = f"{stem} is" if stem in ("what", "who", "where", "how", "that", "there", "everything", "anything", "it") else stem
        elif end:
            word = _SPELT.get(stem + end, {"re": f"{stem} are", "ve": f"{stem} have", "m": f"{stem} am", "ll": f"{stem} will", "d": f"{stem} had"}.get(end, stem + end))
        else:
            word = _SPELT.get(word, word)
            word = _slip(word) if slips and " " not in word else word
        out += word.split()
    text = " ".join(out)
    while (less := " ".join(_ASIDE.sub(" ", text).split())) != text:  # "can u check if"
        text = less
    text = " ".join(word for word in text.split() if word not in _NOTHING)
    return " ".join(_ASIDE.sub(" ", _ASIDE.sub(" ", text).strip()).split())  # "hi, check whether"


# Other words for the same, put in the ones the kinds below know. Only a question that can't be read as typed is put so,
# after its months are found ("@").
_VENDOR = r"(?:vendors?|compan(?:y|ies)|regulars|suspects)"
_BILLS = r"(?:bills?|invoices?|billing|invoicing|paperwork)"
_OTHER_WORDS = tuple((when_used(said), meant) for said, meant in (
    # A question at the end that asks the same again.
    (r"(?: (?:yes|y) (?:or|and)(?: (?:no|n))?| or not| (?:have|did|do) (?:we|i|you) (?:get|got|have|receive|received|see|seen)(?: (?:it|one|that))?| got (?:it|one|that)| (?:did|have|has) (?:they|it|that|one) (?:not )?(?:send|sent|come|came|arrive|arrived|bill|billed)(?: (?:it|one|that|in))?| (?:is|was) it (?:in|here|sent|received))$", " ~"),
    (r"\bhow much (?:was|is|were) (?:it|that|they)(?: for)?$", "how much"),
    (r"^(?:double )?(?:confirm|verify|make sure)(?: (?:that|if))? ", ""),
    (r"^(?:i )?(?:can not (?:find|see|seem to find)|do not see|did not see)\b", "where is"),
    (r"^(?:has )?(?:anyone |we |i |you )?(?:have |has )?(?:seen|spotted) (?=\S)", "got "),
    (r"^(?P<who>\S+(?: \S+){0,2}) (?P<did>did|have) they (?:not )?(?P<sent>bill|billed|send|sent)\b", "did \\g<who> \\g<sent>"),
    # Regular bills.
    (rf"\b(?:standing|repeat|repeating|routine|typical|fixed|ongoing) (?={_VENDOR}\b|{_BILLS}\b)", "monthly "),
    # One that didn't come.
    (rf"\b(?:gaps?|holes?) (?:in|for|on|with) (?:monthly )?(?:@ )?{_BILLS}(?: (?:in|for) @)?", "bills missing"),
    (r"\bno shows?(?= (?:for|in) @)(?<=are no shows)", "missing"),
    (rf"^no shows?(?= for @| in @|$)|\b{_BILLS} no shows?\b", "bills missing"),
    (rf"\b(?:lacking|unaccounted for|awol(?=.*\b{_BILLS}\b))(?!\S)", "missing"),
    (rf"\b(?:forgot(?:ten)?|forget|failed|neglected|yet) to (?:bill|invoice|send)\b|\b(?:skipp?(?:ed|ing)?|missed) (?:(?:sending|their|on|a) )*{_BILLS}\b", "not billed"),
    (rf"\bnot (?:heard|hear) (?:back )?from\b(?=.*\b{_BILLS}\b)|(?<=vendors )(?:we |i )?(?:have |did )?not (?:heard|hear) (?:back )?from\b|(?<=vendor )(?:we |i )?(?:have |did )?not (?:heard|hear) (?:back )?from\b", "not billed"),
    (rf"\b(?:(?:is|are|has|have) )?(?:gone|been|is|are|went) (?:quiet|silent|dark)\b(?=.*\b(?:{_BILLS}|billing wise)\b)|(?<=vendors )(?:have |has )?(?:gone|been|is|are|went) (?:quiet|silent|dark)\b", "has not billed"),
    (r"(?<=vendors )(?:have|did) not (?:we|i) (?:heard|hear) (?:back )?from\b", "have not billed"),
    (r"\b(?:is |are |have |has )?everyone @ bills? (?=in$|here$)", "are all @ bills "),
    (r"\baccounted for\b", "here"),
    (r"\b(?:outstanding|missing|due|expected) from vendors\b", "missing"),
    (rf"(?<=vendors )(?:who |that )?(?:need|have) to (?:send|submit|provide) (?=(?:@ )?{_BILLS}\b)", "have not sent "),
    (r"\b(?P<sent>send|sent) @ one$", "\\g<sent> @ bill"),
    (r"^how much (?:more )?(?=is left to do\b)", "what "),
    (r"^are we (?:all )?(?:done|finished) with @$", "is @ complete"),
    (r"\b(?:after|since) new years?$", "late"),
    (r"\bneeds? accruals?$", "need to be accrued"),
    (r"^(?:i |we )?(?:need )?@ accruals? list$", "what to accrue for @"),
    (rf"\b(?P<what>{_BILLS}) (?:do )?(?:we|i) need(?= for @$)", "\\g<what> we are missing"),
    (rf"(?<=vendors) (?:that |who )?(?:have |has )?not (?:submitted|turned in|provided) (?:their |a )?{_BILLS}\b", " not billed"),
    (r"(?<=\S) (?:or )?(?:(?:is|are) )?(?:who|which|someone|anyone) (?:(?:has|have|is) )?(?:not|missing)$(?<!any vendors missing)", ""),  # "did everyone bill us, or is somebody missing?"
    (r"\b(?:had|got) everyone (?:bills?|invoices?)\b", "got all bills"),
    (rf"^(?P<who>who|which vendors?) (?P<do>should i|should we|do i need to|do we need to|do i have to|to) (?:ping|bug|hassle|hound|pester|email|call|contact|follow up with|get after) (?:for|about) (?=(?:@ |missing )?{_BILLS}\b)", "\\g<who> \\g<do> chase for "),
    (r"\bbilling wise\b", ""),
    # One that did.
    (r"\b(?:pop(?:ped)?|roll(?:ed)?|trickled?|dribbled?|filtered) (?:up|in)\b|\b(?:come|came|made it) through\b", "arrived"),
    (r"\bin (?:inbox|mail|email|hand)\b", "in"),
    # One that came after its month.
    (rf"\blate (?={_BILLS} (?:for|from) @)", "late arrivals "),
    (r"\bthat (?:is|are|was|were|should be|should have been) @$", "that belongs to @"),
    (r"\b(?:dribs and drabs|late ones|after the fact)\b", "stragglers"),
    # Closing.
    (r"\b(?:wrapup|wrap up|wrapped up|buttoned up|button up|put to bed|sign(?:ed)? off(?: on)?|lock(?:ed)? down|finali[sz]ed)\b", "close"),
    (r"(?<=be )locked\b|(?<=is )locked\b", "closed"),
    (r"\bneeds (?:doing|finishing|sorting)(?= before)", "is left"),
    (r"\b(?:hold ?up|roadblocks?|hang ?ups?|obstacles?)\b", "blockers"),
    (r"\b(?:in the way|standing in way|in way) of\b", "stopping"),
    (r"\bon (?:time|schedule)\b(?=.*\bclos)|(?:(?<=close )|(?<=closed )|(?<=close @ )|(?<=close books )|(?<=close month ))on (?:time|schedule)\b", ""),  # not "did they bill us on time?"
    # What a vendor billed.
    (r"\b(?:for )?each(?: (?:time|one|month))?$|\b(?:by|per) month$|\bmonth by month$", ""),
    (r"\b(?:did|does) \S+ (?:run|set) (?:we|i|us) (?:back )?", "billed "),
    (r"\bhow much (?:did|were) (?:we|i) (?:get )?(?:billed|charged|invoiced) (?:by|from)\b", "what billed"),
))


def _in_other_words(text: str) -> str:
    for said, meant in _OTHER_WORDS:
        text = said.sub(meant, text)
    return " ".join(text.split())


# Which months -----------------------------------------------------------------------------------------------------

_LONG = "|".join(sorted((name for name in _NAMES if name not in ("may", "mar", "march")), key=len, reverse=True))
_WHICH_MONTH = when_used(
    rf"\b(?:month\s+of\s+)?(?:(?P<of>month\s+before\s+(?=(?:last\s+)?(?:{_LONG})\b))|(?P<before>month\s+before(?:\s+(?P<last>last)|\s+(?:that|it))?)|(?P<many>last|past)\s+(?P<count>\d{{1,2}}|two|three|four|six|twelve|couple(?:\s+of)?|few)\s+months|(?P<quarters>last)\s+quarter|(?P<this>this|last)\s+months?(?!\s*end)|(?P<period>last)\s+(?:accounting\s+)?period|"
    r"q(?P<quarter>[1-4])(?:\s+(?P<in>20\d\d))?|(?P<iso>20\d\d-\d\d?)|(?P<number>\d{1,2})/(?P<short>(?:20)?\d\d)|"
    rf"(?<!late\s)(?<!early\s)(?<!mid\s)(?:(?P<which>last|this)\s+)?(?:(?P<name>{_LONG})s?|(?P<adj>may|march)(?=\s+(?:bills|invoices|statements|costs)\b)|(?:(?<=for\s)|(?<=in\s)|(?<=from\s)|(?<=to\s)|(?<=of\s)|(?<=and\s)|(?<=close\s)|(?<=about\s)|(?<=missing\s)|(?<=left\s)|^(?=\w+$))(?P<odd>may|mar|march)|(?P<end>may|mar|march)$)\b"
    r"(?:\s+(?P<year>20\d\d)|\s+(?P<yy>2\d)(?!\S))?)\b")
_COUNTS = {"two": 2, "three": 3, "four": 4, "six": 6, "twelve": 12, "couple": 2, "couple of": 2, "few": 3}


def _months(text: str, today: date, since: date | None = None) -> tuple[str, list[date], bool] | None:
    """The question with an "@" for each month, those months, and whether one is still to come. A month with no year is the last such one that has
    begun; ``since``: the one "the month before" goes back from. None when a month is said that can't be."""
    now, found = today.replace(day=1), []
    ahead = wrong = back = False
    end = 0

    def is_year(match: re.Match[str], two: str) -> bool:
        """Whether two digits after a month are its year ("dec 26"), and not a day of it ("by december 26", "12/24")."""
        return int(two) in (today.year % 100, today.year % 100 - 1) and not re.search(r"\b(?:on|by|since|after|before|until|through|dated)\s*$", match.string[: match.start()])

    def one(match: re.Match[str]) -> str:
        nonlocal ahead, wrong, back, end
        between, end = match.string[end : match.start()], match.end()
        if match["of"]:  # "the month before December"
            back = True
            return ""
        if match["before"]:
            found.append(month_end._back(now, 2) if match["last"] else month_end._back(found[-1] if found else since or now, 1))
        elif match["many"]:
            n = int(match["count"]) if match["count"].isdecimal() else _COUNTS[plain_letters(match["count"])]
            wrong = wrong or not 1 <= n <= MOST_MONTHS
            found.extend(month_end._back(now, back) for back in range(1, min(n, MOST_MONTHS) + 1))
        elif match["quarter"]:
            last = 3 * int(match["quarter"])
            these = [date((int(match["in"] or 0) or today.year - (last - 2 > today.month)), month, 1) for month in (last, last - 1, last - 2)]
            wrong = wrong or these[-1] > now  # it hasn't begun
            found.extend(these)
        elif match["quarters"]:
            first = date(today.year, 3 * ((today.month - 1) // 3) + 1, 1)
            found.extend(month_end._back(first, back) for back in (1, 2, 3))
        elif match["period"]:  # "what came in January for the prior period?"
            found.append(month_end._back(found[-1] if found else now, 1))
        elif match["this"]:
            found.append(now if match["this"] == "this" else month_end._back(now, 1))
        else:
            year = 0
            if match["iso"]:
                year, number = map(int, match["iso"].split("-"))
            elif match["number"]:
                number, year = int(match["number"]), int(match["short"]) % 100 + 2000
                wrong = wrong or len(match["short"]) == 2 and not is_year(match, match["short"])
            else:
                number = _NAMES[match["name"] or match["adj"] or match["odd"] or match["end"]]
                wrong = wrong or bool(match["yy"]) and not is_year(match, match["yy"])
                year = int(match["year"] or 0) or (int(match["yy"]) + 2000 if match["yy"] else 0)
            if not 1 <= number <= 12:
                wrong = True
                return "@"
            if not year:
                year = today.year - (number > today.month or (number == today.month and match["which"] == "last"))
                near = match["which"] != "last" and 0 < (number - today.month) % 12 <= 2
                if near and found and found[-1] < date(year + 1, number, 1) <= month_end._next(month_end._next(found[-1])):
                    year += 1  # "for December and January", asked in December
                if found and found[-1] > date(year, number, 1) and (number - found[-1].month) % 12 <= 6 and between.split() in (["to"], ["through"], ["until"]):
                    year += 1  # "October through January"
                ahead = ahead or near
            elif date(year, number, 1) > now:
                ahead = True
            found.append(month_end._back(date(year, number, 1), int(back)))
            back = False
        return "@"

    text = re.sub(rf"\b(after|before) ({_LONG}) (?:28|29|30|31)(?:st|th)?\b", r"\1 \2", text)  # "after December 31"
    text = re.sub(r"\b(after|before) (\d{1,2})/(?:28|29|30|31)\b", lambda match: f"{match[1]} {asked.MONTHS_ALL[int(match[2]) - 1]}" if 1 <= int(match[2]) <= 12 else match[0], text)
    text = _WHICH_MONTH.sub(one, text)
    found = [month for month in found if month <= now] if len(found) > 2 else found
    return None if wrong else (" ".join(text.split()), found, ahead)


# What is asked ----------------------------------------------------------------------------------------------------

_A_BILL = "bill bills invoice invoices"
_COME = "come came comes coming arrive arrived arriving arrives show showed shown turn turned up make made land landed hit receive received get got gotten in here through sent send sends submit submitted"
_SMALL = frozenset(
    "i we you me it them they that this these those which what there and or for in on at to of from by with as if all every each one ones is are was were be been being am do does did has have had not no never can could "
    "should would must get gets got thing things stuff into something anything everything anyone everyone more even though tho far ever how up out only because since its their theirs etc".split())
_DAYS = "monday tuesday wednesday thursday friday today tomorrow 31st 30th"


def _bag(words: str) -> frozenset[str]:
    return _SMALL | frozenset(words.split())


@dataclass(frozen=True)
class _Kind:
    name: str
    words: frozenset[str]  # all it may be asked with
    makes: Any  # what makes it this kind
    turns: Any  # what makes another question of the same words


# Our own side of it: what we billed or sent, and what they got from us.
_OURS = r"\b(?:we|i)(?: (?:have|did|ever))?(?: not| never)? (?:bill(?:ed)?|invoiced?|charge|sen[dt]|submit(?:ted)?)\b|\b(?:bills?|invoices?)(?: (?:that|which))?(?: (?:has|have|did|was|were|is|are))? not (?:(?:get|been|be) )?sent\b|\bto \$|\bto (?:them|everyone|vendors?)\b"
# They got a bill, or were billed: ours. And bills that go to them.
_THEY_GOT = (r"(?:\$|\b(?:who|everyone|anyone|vendors?|compan(?:y|ies)|all))(?: (?:has|have|had|did|does|do|is|are|was|were|not|never|ever|all|been|be))* (?:get|got|gotten|receive[d]?|have (?:@ )?(?:bills?|invoices?|theirs?)|been (?:billed|invoiced|charged|sent))\b|"
             r"\b(?:was|were|is|are) (?:not )?(?:\$|everyone|anyone|all)(?: not)? (?:billed|invoiced|charged|sent)\b|\b(?:who|vendors?) (?:was|were|is|are)(?: not)? (?:billed|invoiced|charged|sent)\b|\bthey (?:bill|charge|invoice)")
_TO_THEM = r"\b(?:went|go|gone|going|is|are) out\b|\b(?:is|are|was|were)\b.*\bout$|\b(?:bills?|invoices?)(?: \w+){0,2} sent\b|\bbeen sent\b|\b(?:is|are) \$(?: not)? (?:waiting|short|missing (?:an? )?(?:@ )?(?:bills?|invoices?))\b"
_WHEN_ELSE = r"\b(?:since|before|after|until) @"  # more than the month
_TOLD_TO = r"\bto send$|^(?:do|does) \$|^(?:send|get|give|find|make)\b|^can (?:we|i)?\b|\bnever\b|^\$ (?:is|does|do) not\b|^(?:could|would|will|may)\b"  # "send me the Acme bill"
_ARRIVED = r"(?:c[ao]me|coming|arriv(?:ed?|ing|es)|receive[d]?|unreceived|got|get|gotten|landed|hit|sent|send|show(?:ed|n)? up|turn(?:ed)? up|in|here|made it|make it|submit(?:ted)?|bill(?:ed)?|invoiced?)"
_SOONER = "before after until # % @ closing close closed 31st"
_KINDS = (
    _Kind("late", _bag(
        f"but {_A_BILL} {_COME} {_SOONER} cost costs charge charges charged expense expenses work service services date dates dated period cutoff cut off check billed invoiced belong belongs belonging relate relates relating related supposed meant "
        "booked book posted post put go goes gone went back backdate backdated backdating accrue accrued accruals accrual late later need needs needed ended over monthend month closed dropped done stragglers latecomers arrivals"),
        when_used(
            r"\b(?:accru|backdat|cut ?off|stragglers|latecomers|late arrivals)|\bbelong\w*(?: \w+)? (?:to|in|with) @|"
            r"@.*\b(?:for|dated?|dates|work|services?|relat\w+|costs?|back|supposed|should|belong\w*|meant|go)\b.*@|@ (?:bills?|invoices?|costs?|charges?|work|expenses?)\b.*@|\b(?:for|dated|costs?)\b.*@.*\b(?:but|and|that) .*@|\bdated? @ (?:that )?(?:came|come|received|arrived?|got|sent)\b.*@|"
            r"\b(?:came|come|arrived?|received|got|get|landed|sent|turned up|showed up|show up)\b(?: \w+){0,2} (?:late|later|after)\b|\b(?:go|goes|put|book\w*|post\w*)\b.*@.*@|\blate(?: in)? (?:coming|arriving|come|came)\b"),
        when_used(rf"{_OURS}|\b(?:late|early|mid) @|\b(?:never|isnt)\b|\bnot (?:come|came|belong|arrive|for|in|late)\b|\bdid (?:we|i) (?:accrue|post|book|put)\b|\b(?:is|are|was) (?:\w+ )?accrued\b|\bwhat (?:is|are) accrual|^do we accrue$|\baccrual$(?<!@ accrual)|\baccruals? (?:posted|done|booked)\b|\bwent to @|\bcut ?off (?:date|day|time)\b|\bdate\b.*\bcut ?off\b|^what (?:is )?cut ?off\b|\b(?:in|from) @ (?:and|or) (?:in |from )?@$|\bfrom @ to @|\bhow\b|\$")),
    _Kind("close", _bag(
        "will close closed closing # % @ ready left open outstanding remaining remains todo done finish finished finishing finalize clear cleared good ok fine set safe able hanging loose ends end pending stopping stops stop blocking blocks holding keeping "
        f"preventing delaying stands stand standing between checklist check list status state sort sorting sorted needs need needed leave unfinished undone roll over period books month items item work look looking going along coming complete completed incomplete "
        f"progress blockers blocker off shut go ahead happy {_DAYS} where when next week before after until monthend bits page update remain way resolve resolved fix handle about still else already deal get"),
        when_used(r"#|(?=.*\b(?:left|before|until|open|stop\w*|stands?|ready|far|off|between|blocking|holding|keeping|outstanding|remaining|remains|todo|to do|checklist|need|needs|needed|clear)\b).*%|"
                  r"(?=.*@).*\b(?:done|finished|unfinished|open|left|loose|remaining|todo|to do|hanging|complete|incomplete|checklist|ready|clear|status|pending|undone|closed)\b"),
        when_used(r"\$|\bwho\b|^when\b|\bwhen (?:do|does|is|are|did|will|should|can)\b|\bhow (?:do|can|should|to|does|would)\b|\b(?:i|we) (?:have )?(?:get )?(?:done|finish(?:ed)?|completed?)\b|^(?!.*@).*\b(?:it|this|that|them|these|those|one) %|% (?:it|this|that|them|these|those|one|item)\b|\b(?:next|this|last) (?:week|year)\b|\bwhat (?:is|was|are|got|were|has been) (?:done|finished|completed?)\b|"
                  r"^what # @$|\bafter #|^are we open\b|^are we #.*\b(?:31st|30th)\b|\bgo out\b|\b(?:items|work) (?:are |is |was |were )?(?:done|finished|complete)|\bleft of @|\bto ?do(?: list)? (?:in |by |before )?@$|\bget done @$|^(?:is|was) # @$|\b(?:needs? to be) done\b|\bhas to be done\b")),
    _Kind("missing", _bag(
        f"but owe owes who whose anyone vendor vendors company companies utility utilities subscription subscriptions phone phones rent internet electric electricity {_A_BILL} {_COME} {_SOONER} statement statements billed invoiced missing unreceived "
        f"waiting expecting expect expected expects short chase chasing nag nudge remind follow need needs list regular regulars usual usually normally normal always monthly recurring suspects month wise so type {_DAYS} absent mia ended over still else already "
        "monthend them give gave billing sending late behind outstanding"),
        when_used(
            rf"\b(?:missing|unreceived|mia|absent|chas(?:e|ing)|nag|nudge|remind|expect(?:ed|ing|s)?)\b|\bwaiting (?:on|for|to)\b|\b(?:are|am) (?:we|i) (?:waiting|short)\b|\b(?:we|i) (?:are|am) short\b|"
            rf"\b(?:not|never|no)\b(?: \w+){{0,5}} (?:{_ARRIVED}|have)\b|^(?:who|which vendors?|vendors who|anyone) owes? (?:@ )?(?:bills?|invoices?)\b|\b(?:have|get|got|received) everything for @|\b(?:have|get|got|received) (?:all|every)\b.*\b(?:bills?|invoices?|statements?)\b|^(?:has|have|did|is|are|do)\b(?: \w+){{0,3}} (?:everyone|everything|all|every)\b(?: [\w@]+){{0,4}} {_ARRIVED}\b|^(?:all|everyone|everything)\b(?: \w+){{0,2}} (?:in|here|received|billed)$|"
            rf"\b(?:to come|should be coming|to arrive)\b|\b(?:late|behind) (?:with|on|in|billing|sending)\b"),
        when_used(rf"{_OURS}|\$|\bremind (?:me|i|we)\b|{_THEY_GOT}|\b(?:we|i) (?:are |am )?(?:late|behind)\b|\b(?:are|am) (?:we|i) (?:late|behind)\b|^(?:who|which|what|is|are)(?: (?:vendors?|compan(?:y|ies)|anyone|everyone))?(?: (?:is|are))?(?: not)? (?:chasing|waiting|nagging)\b|"
                  rf"\bnot (?:be )?(?:missing|monthly)\b|\bnever (?:bill|send|invoice)|\b(?:bills?|invoices?|everything)(?: \w+){{0,2}} sent\b|\bdo(?:es)? not (?:bill|invoice|send)\b|\bi expect\b|\bexpected of\b|\bmissing (?:in|on|from) (?:@ )?(?:bill|invoice)\b|\bnot (?:come|came|arrived?) late\b|{_WHEN_ELSE}|"
                  r"^(?!.*\b(?:bills?|invoices?|statements?|billed|invoiced|sent|submitted|missing|vendors?|compan(?:y|ies)|waiting|chas(?:e|ing)|nag|nudge|expect\w*|short|utilities|regulars?|subscriptions?|billing)\b).*\b(?:who|everyone|anyone)\b|\bsomething (?:is )?missing (?:in|on|from)\b|\b(?:those|these)\b|\b(?:is|are) not (?:bills?|invoices?)$|\bwaiting (?:on|for) (?:me|i|we)\b|\bhow\b|\b(?:to|for) (?:me|you)\b|\bon (?:it|them|that|this)\b|\bfrom (?:it|them|that|this|bills?|invoices?)\b|\bmissing (?:in|on|from) (?:bills?|invoices?)\b|\bexpect(?:ed|ing|s)? to\b")),
    _Kind("came", _bag(f"$ ~ @ where when {_A_BILL} {_COME} billed invoiced missing waiting sign word news trace sight anywhere {_SOONER} month still already this"),
        when_used(
            r"~|\bwhere is\b|\bmissing\b|\bwaiting (?:on|for)\b|\b(?:sign|word|news|trace|sight)\b|\b(?:came|come|arrived?|received?|landed|sent|send|submitted|showed|shown|show up|turned|got|gotten|coming|made it|make it)\b|\b(?:in|here)$|\b(?:in|here) for @$|\bget\b|\bno\b.*\$|"
            r"\b(?:did|has|have)(?: not)? \$(?: not)? (?:bill(?:ed)?|invoiced?)\b|\$ (?:not )?(?:billed|invoiced)\b|\b(?:do|have) (?:we|i) have\b"),
        when_used(rf"{_OURS}|{_THEY_GOT}|{_TO_THEM}|{_TOLD_TO}|{_WHEN_ELSE}|\b(?:something|anyone)\b|\b(?:how|what|which)\b|\bwhen (?:is|does|do|will|are|should)\b|\b(?:it|that|this|them) (?:to|for|on)\b|\bfor (?:it|that|this|them|me)\b|\bwhy\b|\b(?:every|any)thing\b")),
    _Kind("billed", _bag(
        f"$ @ {_A_BILL} billed invoiced charge charges charged billing many much total totals together altogether amount amounts cost costs compare compared increase higher lower than same go gone went between over during sum run ran come came send sent "
        "through submit submitted issue issued month months what against difference spend spent"),
        when_used(r"^what do (?:we|i) get charged\b|(?=.*@).*\b(?:bills?|invoices?|billed|invoiced|billing|charges?|charged|costs?|amounts?|totals?|spen[dt]|compared?|much|sent|send|submit(?:ted)?|issued?|what (?:was|is|were)|@ (?:and|to) @)\b"),
        when_used(rf"{_OURS}|{_THEY_GOT}|{_TO_THEM}|{_TOLD_TO}|\b(?:before|after|until) @|\b(?:go|goes|gone|went) through\b|\bfor in @|^(?:is|are|was|were|should|do|does|can)\b|^(?:did|has|have) \$ (?:not )?(?:sen[dt]|bill(?:ed)?)\b(?! (?:go|gone|up|down|increase))|^(?!.*@.*@).*\b(?:up|higher|lower|same|than|increase|difference|compared?)\b|\bfor$|\bhow (?!much|many)|\bwhat (?:is|was|are|were) (?:on|in|for)\b|\bnot\b|\bto (?:it|that|this|them)\b|\bwho\b|\bcome (?:from|in)\b|\b(?:we|i)\b.*\bspen[dt]\b")),
)
# April, June, Jan and August are people too: "chase June", "is Jan waiting for it?". "Is June ready?" is the month
# only when that month is just over.
_PERSON = when_used(
    r"\b(?:chase|chasing|nudge|nag|remind|waiting on|(?:hear|expecting \w+|anything) from) (?:jan|april|june|august)\b(?!['\u2019]?s? (?:bills?|invoices?|statements?))|"
    r"\b(?:is|did|does|has|was) (?:jan|april|june|august) (?:\w+ing|send|sent|gets?|got|needs?|have|say|know)\b", re.I)
_MAYBE_PERSON = when_used(r"\b(?:is|has|was) (jan|april|june|august)\b", re.I)
_FROM_US = when_used(r"\b(?:from|on) (?:us|me)\b|\bour (?:\w+ )?(?:billing|invoicing)\b", re.I)  # "who is waiting on a bill from us?"
# "Is this ready to close?": the email open, or what was just talked of. After a bill or a month it is that one.
_POINTS = when_used(r"^(?:(?!\b(?:bills|invoices|costs|charges|stuff|things?|anything|something|everything|what|which)\b)[^@$])*?(?:\b(?:this|it|these|those|they|them)\b|\bthat (?:bill|invoice|one|to|for|late|belongs?)\b|\bthat$|^(?:is|was|did|does|has) that\b)"
                    r"|\b(?:is|was|does) (?:it|that|this) (?:for|belong)\b|\bthis (?:bill|invoice|one)\b|\baccrue (?:this|it|that)\b|^close (?:this|it)\b")
_TELLS = when_used(r"^(?:(?:i|we) (?!(?:are|am) (?:missing|short|waiting))|(?:@|#|books) (?:is|are) (?:#|%|done)$|\$ .*\b(?:came|arrived|sent)$|#$)")  # said, not asked, when there is no "?"
_ASKS = when_used(r"\b(?:what|which|who|whose|where|how|any\w*|left|missing|status|list|note)\b|~")
_NEEDS_MORE = when_used(r"@|#|\b(?:bills?|invoices?|statements?|billed|invoiced|billing|vendors?|compan(?:y|ies)|utilit(?:y|ies)|subscriptions?|regulars)\b|\b(?:usually|normally|always)\b")
_ALONE = when_used(r"(?:(?:(?:what |who )?are (?:we |i )|(?:what is |is |are )?(?:anything |we |i )?)missing(?: anything)?)")

_IS_NOTE = when_used(r"\b(?:note|summary|summari[sz]e|update|write\s*up|recap|email|something (?:for|to|i|we))\b")
_NOTE = when_used(
    r"(?:(?:write|summari[sz]e|draft|make|do|prepare|get|need|give|up|put|together)\s+)*(?:me\s+)?(?:up\s+)?(?:(?:@|#|%|close|tidy|short|quick|status|copyable|little)\s+)*(?:note|summary|update|write\s*up|recap|something|status\s+note|email)?(?:\s+(?:for|to|of|on|about|i|we|can|send|copy|manager|boss|controller|cfo|what|where|how|stands?|things|are|with|at|is|left|open|outstanding|@|#|month|status))*\W*")

# "Close the books for December", "wrap up November", "December close", "month end": "#". Only "close": "%".
_CLOSING = when_used(
    r"\b(?:(?:close|closing|closeout|lock|locking|wrap|wrapping|finish|finishing|finalize|shut|roll|rolling)(?: (?:out|off|up|down|over))? (?:books|month|period|accounts|ledger|gl|ap|@)(?: (?:of|for|in|to))?(?: (?:books|month|period|@))?(?: (?:out|off|up|down))?|"
    r"(?:for )?@ (?:monthend(?: close)?|close(?:out)?|closing|books|period)(?! (?:date|day)\b)|(?:monthend|month|books?|year end) (?:close|closing)(?: (?:(?:for|of|in) )?@)?|monthend(?: (?:for|in|of) @| @)?|"
    r"(?:close|closed|closing|closeout)(?: (?:out|off|up))? (?:for|of) @)\b|(?<!\S)(?:close|closing|lock|shut|finalize|wrap up) @(?!\S)|(?<!\S)(?:(?:books|period|month) (?:be )?closed)(?!\S)|(?<!\S)(?:@ (?:be )?closed)(?!\S)|(?<!\S)close (?:checklist|status) @(?!\S)")
_CLOSE_ALONE = when_used(r"\b(?:close|closed|closing|closeout)(?: (?:out|off|up))?\b")
_LEADS = when_used(r"\W*(?:(?:is|was)\s+it\s+(?:the\s+)?same|and|what\s+about|how\s+about|wat\s+about|same|or|ok|okay|so|also|then|n|but)\b", re.I)
_SENTENCES = when_used(r"[?!;\n]+|(?<=[a-z])\.(?:\s|$)", re.I)


@dataclass(frozen=True)
class Ask:
    """One question about a month's end. ``months``: those it names, none for the one the page opens on."""

    kind: str  # "missing", "late", "accrue", "close", "came", "billed" or "note"
    months: tuple[date, ...] = ()
    who: str = ""  # as typed, in plain spelling
    ahead: bool = False  # it names a month that may be the one still to come
    statements: bool = False  # only statements
    within: bool = False  # "in December": what came then for another month is told too
    turned: bool = False  # "is it missing?": no yes or no, which would read the wrong way round
    kinds: bool = False  # "which utilities": the page has no such kinds
    year: bool = False  # "close the year": the last month of it
    by_name: bool = True  # "for December", not "last month": a bill for it that came after counts


def read(question: str, today: date, earlier: list[str] | None = None, names: _Names | None = None) -> list[Ask]:
    """What ``question`` asks of the month's end, a sentence at a time; nothing when any part of it asks another thing.
    ``earlier``: the questions before it, for one that goes on from them ("and November?"). ``names``: the vendors."""
    if len(question) > LONGEST:
        return []
    parts = [part for part in _SENTENCES.split(question) if part and re.search(r"\w", part)]
    if not 1 <= len(parts) <= 3:
        return []
    return _asks(question, parts, today, earlier, names) or (_asks(question, [" ".join(parts)], today, earlier, names) if len(parts) > 1 else [])


def _asks(question: str, parts: list[str], today: date, earlier: list[str] | None, names: _Names | None) -> list[Ask]:
    out: list[Ask] = []
    for part in parts:
        if not _plain(part, slips=False):
            continue  # "Morning!", "thanks"
        one = next((one for other in (False, True) for slips in (False, True) if (one := _read(part + "?" * (other and "?" in question), today, names, slips=slips, other=other))), None)
        goes_on = _LEADS.match(part) is not None and not _ELSE.search(_SAME.sub(" ", part))
        if goes_on and (one is None or (not one.months and one.kind != "came")) and (last := out[-1] if out else _last(earlier, today, names)) is not None:
            if one is not None:
                one = replace(one, months=last.months, ahead=last.ahead, by_name=last.by_name, within=last.within)
            else:
                one = _goes_on(part, last, today, names)
                if one is None and last.months and ("?" in question or _ASKS.search(part)) and (said := _months(_plain(part, slips=True), today)) and not said[1]:  # "and which came late?"
                    one = _read(f"{part} for {last.months[0]:%B %Y}", today, names, slips=True)
        if one is None:
            return []
        out.append(one)
    if len(out) > 1 and (named := next((one for one in out if one.months), None)):  # "Can I close December? What's left?"
        out = [one if one.months else replace(one, months=named.months, ahead=named.ahead, by_name=named.by_name, within=named.within) for one in out]
    if any(one.kind == "close" for one in out):  # it has all that is missing or came later
        out = [one for one in out if one.kind not in ("missing", "late")]
    return list(dict.fromkeys(out))


def _last(earlier: list[str] | None, today: date, names: _Names | None) -> Ask | None:
    if not earlier:
        return None
    found = read(earlier[-1], today, earlier[-4:-1], names)
    return found[-1] if found else None


_SAME = when_used(r"\bit\s+(?=(?:the\s+)?same\b)", re.I)
_JOINS = when_used(r"@|\b(?:(?:is|was) it same(?: (?:story|thing|deal))?|same (?:story|thing|deal)|for|in|and|of|from|bills?|invoices?|one|about|what|how|same|then|or|did)\b")
# "And our bill to Acme?", "and is that for November?", "and who is in today?": not of the question before.
_ELSE = when_used(r"\b(?:our|my|to|that|it|them|they|today|tomorrow|done|this(?!\s+month))\b", re.I)


def _since(last: Ask, today: date) -> date | None:
    """The month that "the month before" goes back from: January asked for in December is the one to come."""
    if not last.months:
        return None
    month, now = last.months[-1], today.replace(day=1)
    coming = month.replace(year=month.year + 1)
    return coming if last.ahead and now < coming <= month_end._next(month_end._next(now)) else month


def _goes_on(part: str, last: Ask, today: date, names: _Names | None) -> Ask | None:
    """"And November?", "what about the rent?" after a question of these."""
    for slips in (False, True):
        if (found := _months(_plain(part, slips=slips), today, _since(last, today))) is None:
            return None
        text, months, ahead = found
        rest = " ".join(_JOINS.sub(" ", text).split())
        if months and not rest:
            return replace(last, months=tuple(dict.fromkeys(months)), ahead=ahead, by_name=_by_name(part), within=_within(text))
        if rest and names is not None and last.kind in ("came", "billed", "missing"):
            text, who = names.taken(rest)
            if who and not text.replace("$", "").strip():
                how = replace(last, by_name=_by_name(part), within=False, ahead=ahead, months=tuple(dict.fromkeys(months))) if months else last
                return replace(how, kind="came" if last.kind == "missing" else last.kind, who=who, turned=False, kinds=False)
    return None


# "Close out the year", "year-end close", "wrap up 2026".
_YEAR = when_used(r"(?<=\s)(?:for\s+)?(?:the\s+)?(?:(?P<which>20\d\d)\s+)?(?:(?:fiscal|calendar)\s+)?year(?:[\s-]*end)?\b(?=\W*(?:close|$|out|yet|books|what|on|up))|(?<=close)\s+(?:out\s+)?(?P<said>20\d\d)\b(?!-)|^\W*year[\s-]*end\b", re.I)
_ALREADY = when_used(r"^(?!.*\b(?:how|what|which)\b).*\balready\b", re.I)
_SHORT = when_used(r"\$ (?:(?:for|in) )?@(?: (?:and|or|through|to) @)*")  # "Granite Rentals Dec??"


_THIS_LAST = when_used(r"\b(?:this|last|prev|previous|prior|current)\s+(?:month|mo|mth|mnth)\b", re.I)


_FOR_LAST = when_used(r"\b(?:for|of)\s+(?:this|last|prev|previous|prior|current)\s+(?:month|mo|mth|mnth)\b|\b(?:month|mo|mth|mnth)(?:['\u2019]?s)?\s+(?:\w+\s+)?(?:bill|invoice|inv|statement)s?\b", re.I)


def _by_name(typed: str) -> bool:
    """Whether a bill *for* the month is asked for ("last month's bill"), not one that came in it ("did they bill us last month?")."""
    return _THIS_LAST.search(typed) is None or _FOR_LAST.search(typed) is not None


def _within(text: str) -> bool:
    return re.search(r"\bin @", text) is not None and " for @" not in text


def _read(typed: str, today: date, names: _Names | None, *, slips: bool, other: bool = False) -> Ask | None:
    """``other``: put in other words first (``_OTHER_WORDS``)."""
    year = other and _YEAR.search(typed) is not None
    if year:  # "can we close the year?": its last month, and that is said
        typed = _YEAR.sub(lambda match: f" december {match['said'] or match['which'] or ''}", typed)
    if _FROM_US.search(typed) or _PERSON.search(typed) or (found := _months(_plain(typed, slips=slips), today)) is None:
        return None
    text, months, ahead = found
    if not other and not months and _YEAR.search(typed):
        return None  # "the year-end close": the last month of the year, not the last one over
    if (person := _MAYBE_PERSON.search(typed)) and not any(month.month == _NAMES[plain_letters(person[1])] and month >= month_end._back(today.replace(day=1), 2) for month in months):
        return None
    ask = Ask("", tuple(dict.fromkeys(months)), ahead=ahead, year=year, within=_within(text), by_name=not months or _by_name(typed))
    asks = "?" in typed
    if other:
        if (put := _in_other_words(text)) == text and "?" not in typed and not year:
            return None
        asks = asks or put.endswith("~") or re.search(r"\b(?:confirm|verify|make sure)\b", text) is not None
        text = put
    if re.search(r"@ (?:to|through|until) @", text) and len(ask.months) == 2:  # "from September to November"
        first, last = sorted(ask.months)
        between = [last]
        while between[-1] > first and len(between) < MOST_MONTHS:
            between.append(month_end._back(between[-1], 1))
        ask = replace(ask, months=tuple(month for month in between if month <= today) or ask.months, ahead=False)
    text = " ".join(_CLOSING.sub("#", re.sub(r"\bfor month\b(?! of)", "", text)).split())
    text = _CLOSE_ALONE.sub("#" if "@" in text else "%", text)  # "is December good to close?"
    if _NOTE.fullmatch(text) and _IS_NOTE.search(text) and ("#" in text or (ask.months and re.search(r"\b(?:left|open|outstanding|manager|boss|controller|cfo)\b", text))):
        return replace(ask, kind="note")
    if text == "#" and not re.search(r"month[\s-]?end|\beom\b", typed, re.I):
        return None  # "close December": something to do, not a question
    text = re.sub(r"\bthis (?=[#%]|month\b)", "", text)  # "before this close"
    if not asks and _TELLS.match(text) and not _ASKS.search(text):
        return None
    if one := _kind_of(text, "", ask):
        return one
    if names is not None and names.may_name(text):
        whole, who = names.taken(text)
        if who and "~" not in whole and (re.search(r"\byet\b|\bstill no\b", typed, re.I) or _ALREADY.search(typed) or other and len(ask.months) == 1 and _SHORT.fullmatch(whole)):
            whole += " ~"  # "electric bill yet?"
        if other and len(ask.months) > 1 and _SHORT.fullmatch(whole):
            whole += " bills"  # "rent for the last three months"
        if who and (one := _kind_of(whole, who, ask)):
            if any(word in _NAMES for vendor in names.find(who)[0] for word in _name_words(vendor)):
                return None  # "April Showers": its name was read as a month
            if one.kind == "billed" and re.search(r"\bsince @", whole):
                since, one = min(one.months), replace(one, months=(today.replace(day=1),))
                while one.months[-1] > since and len(one.months) < MOST_MONTHS:
                    one = replace(one, months=(*one.months, month_end._back(one.months[-1], 1)))
            if one.kind == "billed" and re.match(r"\W*(?:show|list|find|get|give|open)\b", typed, re.I) and not re.search(r"\b(?:billed|charged|invoiced|sent)\b", typed, re.I):
                return None  # "show me Acme's December invoices": the emails
            if one.kind == "billed" and not one.months:
                now = today.replace(day=1)
                one = replace(one, months=(now, month_end._back(now, 1), month_end._back(now, 2)))
            return one
    return None


def _kind_of(whole: str, who: str, ask: Ask) -> Ask | None:
    if _POINTS.search(whole):
        return None
    words = set(whole.split())
    for kind in _KINDS:
        if not words <= kind.words or ("$" in words) != (kind.name in ("came", "billed")) or not kind.makes.search(whole) or kind.turns.search(whole):
            continue
        if kind.name == "missing" and len(words & _BY_SERVICE) == 1:
            continue  # "has the rent not come?": one vendor's
        if kind.name == "missing" and not (_NEEDS_MORE.search(whole) or _ALONE.fullmatch(whole)):
            continue
        if kind.name == "late":
            if not (_NEEDS_MORE.search(whole) or "accru" in whole):
                continue
            if (months := _they_are_for(whole, ask.months)) is None:
                continue
            return replace(ask, kind="accrue" if "accru" in whole else "late", months=months, ahead=False)
        if kind.name == "close" and len(ask.months) > 1:
            continue
        if kind.name == "came" and not words & {"bill", "bills", "invoice", "invoices", "billed", "invoiced", "~"} and not re.search(r"\$.* (?:did|has) (?:it|that) |^(?:is|are) \$ missing\b|^(?:has|have|did) \$ (?:not )?sen[dt] (?:for )?@|\b(?:have|got|get|received) \$ for @$|^is \$ (?:not )?in for @$|\bwaiting (?:on|for) \$", whole):
            continue
        if ask.year and kind.name != "close":
            return None
        return replace(ask, kind=kind.name, who=who, turned=kind.name == "came" and re.search(r"\b(?:missing|waiting|not|no|when|where)\b", whole) is not None, kinds=bool(words & {"utility", "utilities", "subscription", "subscriptions"}), statements="statements" in words or "statement" in words)
    return None


_IS_FOR = when_used(r"\b(?:belong\w*|relat\w+)(?: \w+){0,2} @|\bdated?(?: \w+)? @|\bfor(?: \w+){0,3} @|@ (?:bills?|invoices?|costs?|charges?|work|expenses?|services?|dates?)\b")


def _they_are_for(whole: str, months: tuple[date, ...]) -> tuple[date, ...] | None:
    """The months whose late bills are asked for. "What came in January that belongs to December?" has two months, and it
    is the earlier one; None when it asks for the later one, or can't be told."""
    if len(months) < 2 or whole.count("@") == 1:
        return tuple(sorted(months))
    if whole.count("@") > 2 or len(months) > 2:
        return None
    if re.search(r"@ (?:and|or) @", whole):
        return tuple(sorted(months))
    said = [months[whole[: found.end()].count("@") - 1 if found[0].endswith("@") else whole[: found.start()].count("@")] for found in _IS_FOR.finditer(whole)]
    if said and min(months) not in said:
        return None
    return (min(months),)


# Whose bill -------------------------------------------------------------------------------------------------------

# A bill named by what it is for: the words it is asked with, what the bills themselves say, and what such a company is called.
_SERVICES = {
    "electricity": (r"electric(?:ity|al)?|power|hydro|lights?", r"\bkwh\b|\belectric(?:ity)?\s+(?:service|usage|supply|charges?|consumption|bill)\b", r"\belectric(?:ity)?\b(?!\s+(?:contract|supply))|\bpower\b|\benergy\b"),
    "internet": (r"internet|wifi|wi fi|broadband", r"\b(?:internet|broadband|fib(?:er|re))\s+(?:service|access|plan|line|and\b|charges?)|\bbroadband\b", r"\b(?:internet|broadband|fib(?:er|re)|telecom\w*|cable)\b"),
    "phone": (r"(?:tele|cell\s*)?phones?|telecoms?|mobile|cell", r"\b(?:phone|telephone|mobile|wireless|voice)\s+(?:lines?|service|plan|charges?|bill)\b", r"\b(?:telecom\w*|telephone|mobile|wireless|phone)\b"),
    "water": (r"water(?:\s+and\s+sewer)?|sewer", r"\bwater\s+(?:service|usage|charges?|and\s+sewer|consumption)\b|\bsewer\b", r"\bwater\b"),
    "gas": (r"gas|natural\s+gas", r"\bnatural\s+gas\b|\btherms?\b|\bgas\s+(?:service|usage|supply)\b", r"\bgas\b"),
    "rent": (r"(?:office\s+)?rent|landlord|lease", r"\b(?:office|base|warehouse|suite|shop|store)\s+rent\b|\brent\s+(?:for|due|[-\u2013])|\brent\b.{0,40}\bsuite\b", r"\b(?:property|properties|realty|landlord)\b"),
    "cleaning": (r"clean(?:ing|ers?)|janitor(?:ial)?", r"\b(?:cleaning|janitorial)\s+services?\b", r"\b(?:clean\w*|janitor\w*)\b"),
    "insurance": (r"insurance", r"\binsurance\s+premium\b(?!\s+(?:is\s+)?included)|\bpremium\s+due\b", r"\b(?:insurance|assurance)\b"),
    "waste": (r"trash|waste|garbage|rubbish|bin", r"\b(?:waste|trash|refuse|garbage)\s+(?:collection|removal|service|pick\s?up)\b", r"\b(?:waste|disposal|trash|recycling)\b"),
}
_SERVICE_COMPANY = r"(?:\s+(?:company|co|guys?|people|folks|service))?"


class _Names:
    """The vendors whose bills are here, to find one in a question; read only when a question may name one."""

    def __init__(self, store: Store, settings: Settings, today: date) -> None:
        self._from = store, settings, today
        self._vendors: list[monthly_bills.Vendor] | None = None
        self.every: list[monthly_bills.Bill] = []
        self._since: date | None = None

    @property
    def since(self) -> date | None:
        return self._since

    @since.setter
    def since(self, month: date) -> None:
        """Read the bills back to ``month``, further than a name is looked for."""
        self._since, self._vendors = month, None

    @property
    def vendors(self) -> list[monthly_bills.Vendor]:
        if self._vendors is None:
            self.every = bills_asked.bills_read(*self._from, since=self._since)
            self._vendors = [vendor for vendor in monthly_bills.by_vendor(self.every) if vendor.bills]
        return self._vendors

    def may_name(self, text: str) -> bool:
        """Whether reading the bills is worth it: a few words nothing here knows, beside ones of a bill or its coming."""
        words = set(text.split())
        others = words - _TOGETHER
        return 0 < len(words - _SMALL - {"@", "#", "%"}) and len(others) <= 6 and bool(words & _OF_A_BILL or "@" in words)

    def taken(self, text: str) -> tuple[str, str]:
        """The question with "$" for the one vendor it names, and the words that name it; as it is with "" when none does."""
        words = text.split()
        # A vendor's name before a service: "how much rent did Maple bill?".
        for by_name, size in [(True, size) for size in range(5, 0, -1)] + [(False, size) for size in range(3, 0, -1)]:
            for at in range(len(words) - size + 1):
                part = words[at : at + size]
                if set(part) & {"@", "#", "%"} or all(word in _TOGETHER for word in part) or part[0] in _SMALL or part[-1] in _SMALL:
                    continue
                who = " ".join(part)
                found, service = self.find(who)
                if not found or by_name == bool(service):
                    continue
                rest = [*words[:at], "$", *words[at + size :]]
                if len(found) == 1:  # "how much rent did Maple bill": what the vendor's own bills are for
                    rest = [word for n, word in enumerate(rest) if word in ("$", "@", "#", "%") or word in _TOGETHER or abs(n - at) > 6 or not self._is_theirs(word, found[0])]
                return " ".join(rest), who
        return text, ""

    def _is_theirs(self, word: str, vendor: monthly_bills.Vendor) -> bool:
        return len(word) >= 4 and (word in _own_words(vendor) or any(re.fullmatch(typed, word) and vendor in _of_service(self.vendors, service) for service, (typed, _paper, _name) in _SERVICES.items()))

    def find(self, who: str) -> tuple[list[monthly_bills.Vendor], str]:
        """The vendors some words name, and what the words are for when they name a service, not a vendor."""
        words = [word for word in who.split() if word not in ("of", "at", "and", "folks", "people", "guys")]
        if not words:
            return [], ""
        for service, (typed, _paper, _name) in _SERVICES.items():  # before a name: Bolt Electric may be no one's "electric bill"
            if re.fullmatch(f"(?:{typed}){_SERVICE_COMPANY}", " ".join(words)):
                return _of_service(self.vendors, service)[:4], service
        if len(words) == 1 and words[0] in _IN_ANY:
            return [], ""
        exact = [vendor for vendor in self.vendors if all(word in _name_words(vendor) for word in words)]
        if exact:
            return exact[:4], ""
        near = [vendor for vendor in self.vendors if all(any(_like(word, name) for name in _name_words(vendor)) for word in words)]
        if len(near) == 1:  # "cobalts" is as typed; a letter off is a guess, and is said
            return near, "" if all(any(word in (name, f"{name}s") for name in _name_words(near[0])) for word in words) else who
        if len(words) == 1 and len(who) >= 5:  # "the forklift bill": a word on each bill of one vendor, and on no other's
            said = [vendor for vendor in self.vendors if any(re.search(rf"\b{re.escape(who)}\b", one.paper) for one in vendor.bills)]
            if len(said) == 1 and who in _own_words(said[0]):
                return said, who
        return [], ""


def _name_words(vendor: monthly_bills.Vendor) -> list[str]:
    return re.findall(r"[a-z0-9&]+", re.sub(r"['\u2019]s\b", "", vendor.shown.lower()))


# On a bill of anyone's, or in anyone's name: they tell nothing alone.
_ON_ANY = frozenset("number date dated amount account phone total service services period description quantity price address email terms page payment customer".split())
_IN_ANY = frozenset("group company property properties services service supply solutions systems partners associates center management products rentals national american city light inc llc corp ltd".split())


def _own_words(vendor: monthly_bills.Vendor) -> set[str]:
    """The words that each of a vendor's bills has, when it has sent two or more."""
    papers = [set(re.findall(r"[a-z]{4,}", one.paper)) for one in vendor.bills]
    return set.intersection(*papers) - _TOGETHER - _ON_ANY if len(papers) > 1 else set()


_BY_SERVICE = frozenset("phone phones rent internet electric electricity".split())
_TOGETHER = frozenset().union(*(kind.words for kind in _KINDS)) - _BY_SERVICE
_OF_A_BILL = frozenset("bill bills invoice invoices billed invoiced charge charged charges spend in yet".split())


def _like(typed: str, name: str) -> bool:
    """One slip in a name long enough to tell apart, or its possessive typed without the apostrophe."""
    return typed == name or typed == f"{name}s" or (len(name) >= 5 and typed[0] == name[0] and (one_off(typed, name) or one_off(typed.removesuffix("s"), name)))


def _of_service(known: list[monthly_bills.Vendor], service: str) -> list[monthly_bills.Vendor]:
    return _for_service(known, service)[0]


def _for_service(known: list[monthly_bills.Vendor], service: str) -> tuple[list[monthly_bills.Vendor], bool]:
    """Whose bills are for a service, and whether the bills themselves say so. By another word in a name, or one bill of several,
    it is only a guess ("Power Washing Pros"), and the answer says that."""
    _typed, paper, name = _SERVICES[service]
    said = [vendor for vendor in known if any(re.search(paper, one.paper) for one in vendor.bills)]
    named = [vendor for vendor in known if re.search(name, vendor.shown.lower())]
    if both := [vendor for vendor in said if vendor in named]:
        return both, True
    # The rent bill that "includes water service" is the landlord's: a company of another service, by its name.
    others = [own for one, (_typed, _paper, own) in _SERVICES.items() if one != service]
    said = [vendor for vendor in said if not any(re.search(own, vendor.shown.lower()) for own in others)]
    if each := [vendor for vendor in said if len(vendor.bills) > 1 and all(re.search(paper, one.paper) for one in vendor.bills)]:
        return each, True
    lines = [vendor for vendor in named if (line := _line_of(vendor.shown)) and re.search(rf"(?:{name})$", line) and not line.endswith("electric")]  # Bolt Electric may be an electrician
    return (lines, True) if lines else (named or said, False)


def _line_of(name: str) -> str:
    """A company's name up to its line of work: "metro water" of Metro Water District; Water Street Catering's is catering."""
    words = re.findall(r"[a-z0-9]+", name.lower())
    while words and words[-1] in _NO_LINE:
        words.pop()
    return " ".join(words)


_NO_LINE = frozenset("district company co corp corporation inc llc ltd plc service services department dept authority group system systems supply utility utilities management partners associates light of the and solutions holdings trust office board".split())


# The answers ------------------------------------------------------------------------------------------------------


@dataclass
class Told:
    """An answer and the emails it names, in the order of their numbers."""

    text: str
    emails: list[EmailRecord] = field(default_factory=list)
    # The emails it drew on beside those: one of them held later as possible payment fraud, the answer isn't shown again.
    drew_on: list[str] = field(default_factory=list)


class _Cited:
    """The numbers of the emails an answer names, each once. ``beside``: those it drew on and gives no number."""

    def __init__(self) -> None:
        self.ids: list[str] = []
        self.beside: list[str] = []

    def __call__(self, email_id: str) -> str:
        if not email_id:
            return ""
        if email_id not in self.ids:
            self.ids.append(email_id)
        return f" [{self.ids.index(email_id) + 1}]"


ONLY_MAIL = "CloseDesk only sees the mail: what came by post or from a website isn't known to it."


def _more_months(months: tuple[date, ...]) -> str:
    n = len(months) - 3
    return f"\n\n{n} more month{'' if n == 1 else 's'} asked for {'is' if n == 1 else 'are'} not shown: ask with {'its' if n == 1 else 'their'} name." if n > 0 else ""


def answer(store: Store, settings: Settings, question: str, today: date, *, open_email: bool = False, earlier: list[str] | None = None) -> Told | None:
    """What Month-end has for ``question``; None for any question that isn't about it, whole."""
    names = _Names(store, settings, today)
    asks = read(question, today, earlier, names)
    if not asks or (open_email and any(not one.months and one.kind == "missing" and _ALONE.fullmatch(_plain(question, slips=True)) for one in asks)):
        return None  # with an email open, "is anything missing?" may be of that one
    cited, said = _Cited(), []
    for one in asks:
        if one.kind in ("came", "billed"):
            text = _of_vendor(store, settings, one, names, today, cited)
        else:
            text = "\n\n".join(_of_month(store, settings, one, month, today, cited) for month in (one.months[:3] or (None,)))
            text += _more_months(one.months)
        if not text:
            return None
        said.append(text)
    by_id = store.get_emails(cited.ids)
    return Told("\n\n".join(said), [by_id[one] for one in cited.ids if one in by_id], cited.beside)


def _of_month(store: Store, settings: Settings, ask: Ask, month: date | None, today: date, cited: _Cited) -> str:
    if month is not None and (month > today or ask.ahead and ask.kind != "late" and len(ask.months) == 1):
        coming = month if month > today else month.replace(year=month.year + 1)
        return f"{coming:%B} {coming.year} hasn't started yet, so Month-end has nothing on it. For the last {coming:%B}, ask with its year: \u201c{coming:%B} {coming.year - 1}\u201d."
    board = month_end.board(store, settings, today, month)
    page = month_end.view(board)
    if page["empty"]:
        return f"**Month-end: {page['label']}**\nNo mail has been read yet."
    sections = {section["key"]: section for section in page["sections"]}
    if ask.kind == "note":
        # A note to pass on has no numbers in it, so none of the emails it says something of is named beside it.
        for section in page["sections"]:
            for row in [*section["rows"], *(row for fold in section["folds"] for row in fold["rows"])]:
                cited.beside += [row["email_id"], *(one["email_id"] for one in row["earlier"])]
            cited.beside += [one["email_id"] for one in section["unread"]]
        return note(page, over=board["over"])
    if ask.kind == "late":
        return "\n".join(_late(page, sections["late"], cited))
    if ask.kind == "missing":
        out = _missing(page, sections["expected"], cited, statements=ask.statements)
        if month == today.replace(day=1) and (closing := month_end.opens_on(today)) < month:
            # Early in the month, the month people are closing is the one before.
            other = month_end.view(month_end.board(store, settings, today, closing))
            n = other["sections"][0]["count"]
            if n:
                out.append(f"For {other['label']}, {n} {'is' if n == 1 else 'are'} missing: ask \u201cwhat's missing for {other['name']}?\u201d.")
        if ask.kinds:
            out.append("The list is of every monthly vendor: CloseDesk doesn't tell utilities or subscriptions apart.")
        return "\n".join(out)
    if ask.kind == "accrue":
        head = [f"CloseDesk can't say what to accrue for {page['label']}: it sees your mail, not your books. These are on the Month-end page:"]
        return "\n".join(dict.fromkeys([*head, *_missing(page, sections["expected"], cited), *_late(page, sections["late"], cited)]))
    return "\n".join(_all(page, board, cited, ask.year))


_put = bills_asked.put


def _row(row: dict[str, Any], cited: _Cited) -> str:
    """A row of the page in one line: what the page says of it, with the emails it rests on."""
    said = [f"**{_put(row['vendor'])}**"]
    if row["facts"]:
        said.append(_put(row["facts"]))
    if row["amount"]:
        said.append(row["amount"])
    line = ", ".join(said) + cited(row["email_id"])
    if row["earlier"]:  # one that isn't here: what came before, and never an amount for this one
        last = row["earlier"][-1]
        if isinstance(cited, _Cited):
            cited.beside += [one["email_id"] for one in row["earlier"]]  # when it is missed goes by all of them
        what = f"{last['label']}, {last['day']}" if last["label"] != last["day"] else last["day"]
        line += f". The last one came: {_put(what)}{cited(last['email_id'])}"
    for more in (row["why"], row["stands"], row["changed"], row["held_names"], f"Your note: {row['note']}" if row["note"] else ""):
        if more:
            line += f". {_put(more).rstrip('.')}"
    return f"{line}{' (ticked)' if row['ticked'] else ''}"


def _rows(rows: list[dict[str, Any]], cited: _Cited, most: int = SHOWN) -> list[str]:
    out = [f"- {_row(row, cited)}" for row in rows[:most]]
    return [*out, f"- and {len(rows) - most} more, on the Month-end page"] if len(rows) > most else out


def _left_out(page: dict[str, Any]) -> list[str]:
    n = page["held"]
    return [f"{n} email{' is' if n == 1 else 's are'} held as possible payment fraud and left out."] if n else []


def _may_be_held(page: dict[str, Any]) -> list[str]:
    """``_left_out``, and that a vendor whose own mail is held isn't in the list of who is missing."""
    return [f"{line} A vendor whose bill may be in {'it' if page['held'] == 1 else 'them'} isn't listed as missing: look in Fraud check too." for line in _left_out(page)]


def _unread(section: dict[str, Any], cited: Any) -> list[str]:
    files = ", ".join(f"{_put(one['label'])} ({one['day']}){cited(one['email_id'])}" for one in section["unread"])
    return [f"- One of these may be in a file CloseDesk couldn't read: {files}"] if files else []


def _nobody(section: dict[str, Any]) -> str:
    """What stands for an empty list; not that nobody is missing, when it couldn't be told of some below it."""
    unsure = any(fold["key"] == "unsure" for fold in section["folds"])
    return "None for certain." if unsure and section["empty"] == "No monthly vendor is missing." else section["empty"]


def _missing(page: dict[str, Any], section: dict[str, Any], cited: _Cited, *, statements: bool = False) -> list[str]:
    folds = {fold["key"]: fold for fold in section["folds"]}
    rows = section["rows"]
    if statements:
        rows = folds.pop("statements", {"rows": []})["rows"]
        folds = {}
    out = []
    if not rows and section["empty"] != "No monthly vendor is missing." or not rows and page["notes"]:
        out.append(bills_asked.NOT_COME)
    title = "Statements not here" if statements else section["title"]
    out.append(f"**Month-end: {page['label']}**")
    out.append(f"**{title}**: {len(rows)}")
    out += _rows(rows, cited)
    if not rows:
        out.append("No monthly statement is missing." if statements else _nobody(section) or "None that it can tell.")
    out += _unread(section, cited)
    for fold in folds.values():
        out.append(f"{fold['title']}: {len(fold['rows'])}")
        out += _rows(fold["rows"], cited)
    return [*out, *page["notes"], ONLY_MAIL, *_may_be_held(page)]


def _late(page: dict[str, Any], section: dict[str, Any], cited: _Cited) -> list[str]:
    out = [f"**{section['title']} {page['label'].split()[-1]}**: {section['count']}"]
    if not section["rows"]:
        return [*out, section["empty"], *_left_out(page)]
    return [*out, section["about"], *_rows(section["rows"], cited), *_left_out(page)]


def _all(page: dict[str, Any], board: dict[str, Any], cited: _Cited, year: bool = False) -> list[str]:
    """The whole page, after what it can and can't say about closing."""
    waits, left = page["count"], page["count"] - page["ticked"]
    out = [f"**Month-end: {page['label']}**"]
    if year:
        out.append("A year's end has more to it than its last month: this is that month only.")
    if left:
        out.append(f"{left} thing{'' if left == 1 else 's'} on the page {'is' if left == 1 else 'are'} not ticked yet.")
    elif waits:
        out.append("Everything on the page is ticked.")
    else:
        cant = page["sections"][0]["empty"] not in ("", "No monthly vendor is missing.") or page["notes"]
        out.append("Nothing on the page is waiting, but it can't tell who is missing." if cant else "Nothing on the page is waiting.")
    if not board["over"]:
        out.append(f"{page['name']} isn't over yet: more can still come.")
    out.append("Whether to close is yours to say: CloseDesk sees your mail, not your books.")
    out += page["notes"]
    for section in page["sections"]:
        out.append(f"**{section['title']}**: {section['count']}")
        out += _rows(section["rows"], cited, 5)
        if not section["count"] and section["empty"]:
            out.append(_nobody(section))
        out += _unread(section, cited)
        for fold in section["folds"]:
            out.append(f"{fold['title']}: {len(fold['rows'])}")
            out += _rows(fold["rows"], cited, 5)
        if section.get("to_pay"):
            out.append(section["to_pay"])
    return [*out, *_may_be_held(page)]


def _of_vendor(store: Store, settings: Settings, ask: Ask, names: _Names, today: date, cited: _Cited) -> str:
    months, first = _meant(ask, names, today), today - timedelta(days=400)
    if months and min(months) < first:  # further back than the bills are read to find a name
        names.since = min(months)
        months = _meant(ask, names, today)
    vendors, service = names.find(ask.who)
    every = names.every
    if not vendors or len(vendors) > 3:
        return ""
    out = []
    for vendor in vendors:
        text = _billed(store, settings, vendor, every, months, today, cited) if ask.kind == "billed" else _came(store, settings, vendor, months, today, cited, named=ask.by_name, within=ask.within, turned=ask.turned)
        if not text:
            return ""
        out.append(text)
    if ask.kind == "came" and ask.ahead and len(months) == 1 and months[0] <= today:
        out.insert(0, f"In {months[0]:%B} {months[0].year}:")
    if service:
        shown = " and ".join(f"**{_put(vendor.shown)}**" for vendor in vendors)
        if service in _SERVICES and not _for_service(names.vendors, service)[1]:
            out = [re.sub(r"^(?:Yes|No|It is here|It isn't here)\. ", "", text) for text in out]
            out.insert(0, f"CloseDesk can't tell whose bill is for {ask.who}: no vendor's bills say so each time. It may be {shown}, by {'their names or bills' if len(vendors) > 1 else 'its name or a bill'}.")
        else:
            out.insert(0, f"Read as {shown}, by {'their' if len(vendors) > 1 else 'its'} bills or name.")
    return "\n\n".join(out)


def _meant(ask: Ask, names: _Names, today: date) -> tuple[date, ...]:
    """The months asked for, with "January" asked late in the year as the one to come: a yes for the last one would be taken for it. What
    came "in January" is of the last one, when it has bills here, and the answer says so."""
    now, theirs = today.replace(day=1), [one for vendor in names.find(ask.who)[0] for one in vendor.bills]

    def meant(month: date) -> date:
        coming = month.replace(year=month.year + 1)
        near = now < coming <= month_end._next(month_end._next(now))
        if not ask.ahead or not near or month > now:
            return month
        told = any(bills_asked.is_for(one, coming) for one in theirs)
        past = any(bills_asked.is_for(one, month) or (one.day.year, one.day.month) == (month.year, month.month) for one in theirs)
        if past and ask.within:
            return month  # "what did they bill us in January?", asked in December: what is over
        return coming if told or ask.kind == "came" else month

    return tuple(meant(month) for month in ask.months)


def _came(store: Store, settings: Settings, vendor: monthly_bills.Vendor, months: tuple[date, ...], today: date, cited: _Cited, *, named: bool = True, within: bool = False, turned: bool = False) -> str:
    out = []
    for month in months[:3] or (None,):
        found = bills_asked.whether_sent(store, settings, vendor, today, month or today.replace(day=1), named=named and month is not None, asked_none=month is None, within=within)
        if found is None:
            return ""
        text, ids = found
        if turned:
            text = re.sub(r"^Yes\. ", "It is here. ", re.sub(r"^No\. ", "It isn't here. ", text))
        numbers = {n: cited(one).strip() for n, one in enumerate(ids, start=1)}
        out.append(re.sub(r"\[(\d+)\]", lambda match, numbers=numbers: numbers.get(int(match[1]), match[0]), text))
    return "\n".join(out) + _more_months(months)


_CREDIT = when_used(r"(?!(?:re|fw|fwd)\s*:)(?!.*\?)(?:[^:?]{0,60}\s)?credit\s+(?:memo|note)\s*(?:number|no\b\.?|#|:)*\s*[a-z-]{0,6}\d", re.I)  # with its number, not "about your credit memo"


def _credits(store: Store, settings: Settings, vendor: monthly_bills.Vendor, month: date, today: date) -> list[tuple[date, str]]:
    """The emails of a month that bring a credit of this vendor's, by what they are called: the day and the email."""
    out = []
    for row in store.mail_between((month - timedelta(days=1)).isoformat(), (month_end._next(month) + timedelta(days=1)).isoformat()):
        day = received_day(row["received_at"], settings.tz, fallback=today)
        if day.replace(day=1) == month and _CREDIT.match(row["subject"] or "") and monthly_bills._goes_by(row["sender_name"] or "", row["sender_email"] or "") & vendor.names:
            out.append((day, row["id"]))
    return out[:3]


def _billed(store: Store, settings: Settings, vendor: monthly_bills.Vendor, every: list[monthly_bills.Bill], months: tuple[date, ...], today: date, cited: _Cited) -> str:
    """The bills of theirs that came in each month, and those that came later for it, as the Month-end page has them."""
    replaced, or_that = bills_asked.replaced_refs(store, settings, every, today), bills_asked.said_of_them(store, settings, today)
    theirs = monthly_bills._once(one for one in vendor.bills if one.ref not in replaced and not one.not_bill and not one.asks and one.counts)
    # An email with no number and no amount may only write of a bill, unless theirs never have one.
    lacks = {one.ref: said for one in theirs if (said := monthly_bills.unlike(one, theirs))}
    bare, theirs = [one for one in theirs if one.ref in lacks], [one for one in theirs if one.ref not in lacks]
    out = [f"What **{_put(vendor.shown)}** billed, by the day it came:"]
    for month in months:
        came = [one for one in theirs if (one.day.year, one.day.month) == (month.year, month.month)]
        label = f"{month:%B} {month.year}"
        count = f"{len(came) or 'no'} bill{'' if len(came) == 1 else 's'}"
        if len(months) == 1:
            when = f"this month, {label}" if month == today.replace(day=1) else f"in {label}"
            out = [f"{count[:1].upper()}{count[1:]} from **{_put(vendor.shown)}** arrived {when}{':' if came else '.'}"]
        else:
            out.append(f"**{label}**: {count}")
        for one in came[:SHOWN]:
            said = " ".join(part for part in (one.number, one.amount_label or "amount not read") if part)
            another = bills_asked.says(one) and not bills_asked.says_month(one, month)
            out.append(f"- {said}, came {one.day:%b} {one.day.day}{cited(one.id)}{f'. It says “{_put(bills_asked.says(one))}”' if another else ''}{f'. {or_that[one.ref]}' if one.ref in or_that else ''}")
        if len(came) > SHOWN:
            out.append(f"- and {len(came) - SHOWN} more")
        if not came and (begins := bills_asked.mail_begins(store, settings, today, month)):
            out[-1] += f" {begins}" if len(months) == 1 else f". {begins}"
        page = month_end.board(store, settings, today, month) if month <= today else {}  # it has nothing on a month to come
        late = page["late"] if page else []
        for one in theirs:  # January's rent, which came in December, and a bill that came later than the page looks
            if one in came or one.day.replace(day=1) in months or not bills_asked.says_month(one, month) or any(row["email_id"] == one.id for row in late):
                continue
            what = " ".join(part for part in (one.number, one.amount_label or "amount not read") if part)
            out.append(f"- Came {'before' if one.day < month else 'later'}, for {month:%B}: {what}, came {one.day:%b} {one.day.day}{cited(one.id)}. It says \u201c{_put(bills_asked.says(one))}\u201d")
        for one in bare:
            if (one.day.year, one.day.month) == (month.year, month.month):
                out.append(f"- An email of {one.day:%b} {one.day.day}{cited(one.id)} may be a bill of theirs, but no {lacks[one.ref]} was read in it")
        gone = [one for one in vendor.bills if one.ref in replaced and (one.day.year, one.day.month) == (month.year, month.month)]
        if gone:
            out.append(f"- {len(gone)} that came then {'was' if len(gone) == 1 else 'were'} replaced by a later one, and {'is' if len(gone) == 1 else 'are'} not counted")
        out += [f"- A credit from them came {one:%b} {one.day}{cited(email_id)}: it isn't taken off here" for one, email_id in _credits(store, settings, vendor, month, today)]
        if not page:
            continue
        if page["stops"]:
            out.append(page["stops"])
        for row in page["late"]:
            if set(row["names"]) & vendor.names:
                out.append(f"- Came later, for {month:%B}: {' '.join(part for part in (row['number'], row['amount_label'] or 'amount not read') if part)}, came {row['came']}{cited(row['email_id'])}. {row['why']}")
        out += [f"- {line}" for line in bills_asked._month_end_says(page, vendor.names, one_came=bool(came))]
    if said := bills_asked.held_of(store, vendor):
        out.append(said)
    return "\n".join(out)


# A note to pass on ------------------------------------------------------------------------------------------------


def note(page: dict[str, Any], *, over: bool = True) -> str:
    """What is open for the month in plain lines, to copy into an email or a file: the page's own words, without what
    is ticked, and without numbers in brackets."""
    out = [f"Month-end {page['label']}, from mail up to {page['read_to']}", ""]
    if not over:
        out[1:1] = [f"{page['name']} isn't over yet: more can still come."]
    ticked, waits = 0, False
    for section in page["sections"]:
        if section["key"] == "off":
            continue
        for title, rows in [(section["title"], section["rows"]), *((fold["title"], fold["rows"]) for fold in section["folds"])]:
            ticked += sum(1 for row in rows if row["ticked"])
            rows = [row for row in rows if not row["ticked"]]
            if rows:
                waits = True
                out.append(f"{title}:")
                out += [f"- {re.sub(r'[*]{2}', '', _row(row, lambda _one: ''))}" for row in rows]
                out.append("")
            if rows and title == section["title"]:
                out[-1:-1] = _unread(section, lambda _one: "")
        if section["key"] == "expected" and not section["rows"] and section["empty"] != "No monthly vendor is missing.":
            waits = True  # it can't tell who is missing: not the same as nothing open
            out += [section["empty"] or "Who is missing can't be told yet.", ""]
        if section.get("to_pay"):
            out += [section["to_pay"].replace(", and are not listed here", "").replace(", and is not listed here", ""), ""]
    if not waits:
        out[2:2] = ["Nothing on the page is open.", ""]
    if ticked:
        out.append(f"Already dealt with: {ticked}.")
    return "\n".join([*out, *page["notes"], *_may_be_held(page), "This is from the mail, not from the books."])
