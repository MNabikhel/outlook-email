"""What an email's own words say it is for: a question, a request, a thank-you that ends a thread, a receipt, a quote, a
customer writing about an invoice of yours, a contract about to renew. ``classify.py`` picks the kind of email with these,
and ``actions.py`` its tasks.

Each function takes the sender's own words (``classify.own_words``), never the thread quoted under them. None of them
looks at who sent it: mail from automated senders and newsletters is left out where they are used."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, timedelta
from functools import lru_cache

from controller_inbox.patterns import when_used

# A sentence ends at ".", "!" or "?", but not at a month's short form ("by Oct. 15, 2026" is one date) or a title
# before a name ("reimburse Mrs. Kelly"). "4 Oak Dr. Please sign" is two: no name starts with those words.
SENTENCE_SPLIT = when_used(
    r"(?<=[.!?])(?<!\b(?:jan|feb|mar|apr|jun|jul|aug|sep|oct|nov|dec)\.)(?<!\bsept\.)"
    r"(?:(?<!\bmr\.)(?<!\bmrs\.)(?<!\bms\.)(?<!\bdr\.)(?<!\bfr\.)(?<!\brev\.)\s+"
    r"|\s+(?=(?:please|can\s+you|could\s+you|would\s+you|also|then|thanks|thank\s+you|let\s+me)\b))|\n+",
    re.IGNORECASE,
)
# Mail programs break long lines at about 72 characters: a long line that ends mid-sentence goes on in the next one,
# unless that starts a list item or a line of its own ("Owen - bank recs by Friday").
_WRAPPED = when_used(r"(?m)^(?P<line>[^\n]{58,}[^\s.!?:;])[ \t]*\n(?=[ \t]*(?![-*•\d>|]|[A-Z][\w/&]*(?: [\w/&]+)?(?::| [-\u2013]) )[^\s])")
# Up to the end of the sentence; the full stop inside "$5,625.00" does not end it.
_REST = r"(?:[^.?!\n]|\.(?=\d))"


@lru_cache(maxsize=16)  # one email is asked many things, each of the same words
def unwrap(text: str) -> str:
    """The text with the line breaks a mail program put into its sentences taken out."""
    return _WRAPPED.sub(lambda match: match.group("line") + " ", text or "")


def sentences(text: str) -> list[str]:
    return [part.strip() for part in SENTENCE_SPLIT.split(unwrap(text)) if part.strip()]


# What people type on a phone, in full: "can u file it tmrw". Only for matching.
_TYPED = {"u": "you", "ur": "your", "tmrw": "tomorrow", "tmw": "tomorrow", "tomorow": "tomorrow", "lmk": "let me know", "dont": "don't", "cant": "can't", "wont": "won't", "didnt": "didn't", "doesnt": "doesn't", "isnt": "isn't", "havent": "haven't", "hasnt": "hasn't", "thx": "thanks"}
_TYPED_SHORT = when_used(r"(?<![\w.&/@-])(?:" + "|".join(_TYPED) + r")(?![\w&/@-]|\.\w)")


def _straight(text: str) -> str:
    return _TYPED_SHORT.sub(lambda word: _TYPED[word.group(0)], (text or "").replace("\u2019", "'").replace("\u2018", "'"))


# Addresses that write to everyone: their questions and requests are adverts.
BULK_ADDRESS = when_used(r"(?:^|<)(?:news(?:letters?)?|marketing|promo(?:tions?)?|offers?|deals|campaigns?|webinars?)[\w.+-]*@", re.IGNORECASE)

# Questions --------------------------------------------------------------------------------------------------------

_ASKS = when_used(r"\?[\s!?\"')\]]*$")
# The same without its question mark, as people type: "can you put this one through please", "Dana, could you call him".
# Not "would you believe it", nor the invitation at the end of a letter ("can you imagine").
_ASKS_UNMARKED = when_used(
    r"\b(?:what|who|where|how)\s+(?:do|should|can)\s+(?:i|we)\s+(?:do|call|ask|send\s+(?:it|this|them))(?:\s+(?:now|here|about\s+(?:it|this|that)|with\s+(?:it|this|that)|to|next))?\W*$|"  # "lost my receipt. what do i do"
    r"^\W*(?:(?:hi|hey|hello)\s+)?(?:[a-z]+\s*[,-]\s*)?(?:(?:so|and|also|please|pls)\s+)?(?:can|could|would|will)\s+you\s+(?!believe\b|imagine\b|like\b|rather\b|prefer\b|guess\b|be\s+(?:able\s+to\s+)?(?:see|find)\b|see\b|find\b|hear\b)[a-z]{2,}\b",
    re.IGNORECASE,
)
# "did the roofer ever get paid", "is the march rec done", "where are we on the audit": the verb before whoever it is about makes a
# question of it. Not "Do the rec today", "Have the forms ready" or "Should the bank call, ...", nor a heading.
_ABOUT = r"(?:the|that|this|those|these|we|he|she|they|it|my|our|your|his|her|their|any(?:one|body|thing)|some(?:one|body)|everyone|all\s+of)"
_ASKS_TURNED = when_used(
    r"^\W*(?:(?:hi|hey|hello)\s+)?(?:[a-z]+\s*[,-]\s*)?(?:(?:so|and|also|but|ok|quick\s+question|question)[\s,:-]+)?(?:"
    r"(?:didn't|did)\s+" + _ABOUT + r"\s+(?:[\w'-]+\s+){0,4}?(?:ever|get|go|come|pay|send|sign|call|say|clear|post|arrive|work|finish|need|have|want|file|match|balance|land|show|make|approve|bring|leave|take|give|ask|tell|find|reply|answer|cash|bill|"
    r"book|enter|close|agree|happen|do|start|end|receive|see|hear|charge|order|ship|deliver|change|add|return|fix)\b|"
    r"(?:does|has|is|are|was|were|hasn't|isn't|wasn't|aren't)\s+" + _ABOUT + r"\s+\w|(?:do|have|are|were)\s+(?:we|they)\s+\w|(?:did|have|are|were)\s+you\s+(?!know\b)\w|did\s+(?!not\b|n't|so\b|it\b|that\b|this\b|a\b|an\b|some\b|my\b|you\b)[a-z'-]+\s+(?:[a-z'-]+\s+)?(?:ever|get|send|pay|sign|call|say|go|come|clear|post)\b|"
    r"(?:what|where|when|who|why|how(?:\s+(?:much|many|long|far))?)\s+(?:is|are|was|were|did|does|do|should|has|have)\s+(?:the|that|this|those|we|he|she|they|it|our|my)\b)", re.IGNORECASE)


def _is_asked(part: str) -> bool:
    return bool(_ASKS.search(part) or _ASKS_UNMARKED.search(part)) or _turned(part)


def _turned(part: str) -> bool:
    """A question without its mark, told by the order of its words. Only a short one, with nothing after it that makes it a
    condition or a heading."""
    return bool(_ASKS_TURNED.search(part)) and 4 <= len(part.split()) <= 25 and part.rstrip()[-1:] not in ".:!,;" and "\t" not in part


# Questions nobody waits on an answer to: pleasantries, a tag after a statement, an offer of help, a survey, an advert.
_NO_ANSWER_WANTED = when_used(
    r"^\W*(?:(?:so|and|hey|hi|hello|well|but|also|ha(?:ha)*|lol|wow|oh|man|ugh|yeah|hmm|gosh)\b[\s,.!]*)*(?:"
    r"(?:makes?\s+sense|sounds?\s+(?:good|ok(?:ay)?|right|fair)|right|ok(?:ay)?|cool|deal|good|agreed|yes|no|you\s+know|know\s+what\s+i\s+mean)\W*$|"
    r"(?:(?:do\s+you\s+)?(?:have|got|any)\s+)?(?:(?:any|other|further|more|additional)\s+)*(?:questions|comments|concerns|feedback)\b(?!\s+(?:on|from|for)\b)|"
    r"(?:do\s+you\s+)?need\s+(?:(?:any|more|some|extra)\s+)?(?:help|assistance|support|a\s+hand|(?:more\s+)?(?:time|info\w*))\b|"
    r"need\s+to\s+(?:return|exchange|track|cancel|change|update|reschedule|make)\s+(?:something|anything|(?:an?|any|your)\s+(?:\w+\s+)?(?:items?|orders?|changes?|delivery|address|return|package|appointment|account|subscription))\W*$|"
    r"(?:having\s+)?trouble\s+(?:viewing|reading|seeing|with\s+this)|(?:can't|cannot|can\s+not)\s+(?:see|read|view)\b|(?:is\s+)?this\s+(?:e-?mail\s+)?not\s+display|"
    r"didn't\s+(?:make|request|expect|sign)|(?:was(?:n't| not)|not)\s+(?:this\s+)?you\b|forgot\s+(?:your|my)|already\b|no\s+longer\s+(?:want|wish)|"
    r"did\s+you\s+know\b|guess\s+(?:what|who)|who\s+(?:knew|says|doesn't|wouldn't|would(?:'ve|\s+have)?\s+(?:thought|guessed|known|believed))|(?:isn't|wasn't|aren't)\s+(?:it|that|this|he|she|they|we)\b|can\s+you\s+believe|"
    r"how\s+(?:cool|great|nice|fun|crazy|funny|lucky)\b|why\s+(?:not|wait)\W*$|what's\s+not\s+to|what\s+are\s+you\s+waiting\s+for|what\s+if\s+you\s+(?:could|never|didn't)|"
    r"ready\s+to\s+(?:save|upgrade|get\s+started|start|switch|grow|shop|learn|go\s+paperless|try|transform|simplify|streamline|take|ditch|join)\b|"
    r"ready\s+for\s+(?:the\s+|a\s+)?(?:holidays?|new\s+year|tax\s+season|year[\s-]?end|summer|change|better|more)\b|"
    r"(?:looking|searching)\s+(?:for|to)\b|tired\s+of\b|sound\s+familiar|(?:wondering|curious)\s+(?:how|what|if|why|about)\b|"
    r"want\s+to\s+(?:save|learn|see\s+how|know\s+(?:how|more)|get\s+(?:more|paid|started)|grow|cut|stop|go\s+paperless|be\s+the\s+first)\b|"
    r"how\s+(?:did|are)\s+we\s+do(?:ing)?\b|how\s+(?:satisfied|likely)\b|would\s+you\s+recommend\b|(?:was|did)\s+this\s+(?:e-?mail\s+|article\s+|page\s+)?(?:helpful|help|answer)|"
    r"would\s+you\s+like\s+(?:to\s+(?:see|schedule|book|get|try|start)\s+)?(?:a|your|our)\s+(?:free|quick|live|short|personal\w*)?\s*(?:demo|trial|tour|quote\s+today)|"
    r"how\s+(?:are|have|is|was|were)\s+(?:you|things|everything|everyone|it\s+going|life|the\s+(?:weekend|holidays?|trip|vacation|family|break)|"
    r"your\s+(?:day|week|weekend|morning|afternoon|evening|holidays?|trip|vacation|family|break|summer|thanksgiving|christmas|new\s+year|visit|stay|experience|order|flight))\b|"
    r"do\s+you\s+really\s+need\s+to\s+print)",
    re.IGNORECASE,
)
# What an announcement asks so that it can answer itself: "What's changing? From January ...".
_ASKS_ITSELF = when_used(
    r"^\W*(?:what(?:'s|\s+is|\s+are\s+we|\s+will\s+be)?\s+(?:changing|new|different|happening|next)|what\s+(?:does\s+(?:this|it|that)\s+mean|happens\s+(?:next|now|then))|"
    r"what\s+do\s+(?:you|i|we)\s+(?:need|have)\s+to\s+do|(?:do|will)\s+(?:i|you)\s+need\s+to\s+do\s+anything|who\s+(?:is\s+affected|does\s+(?:this|it)\s+(?:affect|apply)|is\s+(?:this|it)\s+for)|"
    r"why\s+(?:are\s+we\s+(?:doing|making|changing)|(?:the|this)\s+change|does\s+(?:this|it)\s+matter|now)|when\s+(?:does\s+(?:this|it)|will\s+(?:this|it))\s+(?:start|take\s+effect|happen|begin)|"
    r"how\s+(?:does\s+(?:this|it)\s+work|do\s+i\b))",
    re.IGNORECASE,
)
_YES_OR_NO = when_used(
    r"^\W*(?:yes(?!\s+or\s+no)|yep|yeah|nope|no(?!\s+(?:rush|hurry|worries|problem|pressure|big\s+deal|need|later|doubt|one|idea))|not\s+yet|nothing|none|never|absolutely|of\s+course)\b",
    re.IGNORECASE,
)
_YOU_ASKED = when_used(r"^\W*(?:as\s+)?you(?:'d|'ve|\s+had|\s+have)?\s+(?:also\s+)?asked\b", re.IGNORECASE)
_SELLS = when_used(
    r"\bfree\s+trial\b|\b(?:book|schedule|request|get)\s+(?:a|your)\s+(?:free\s+|live\s+|quick\s+)?demo\b|\b\d+\s*%\s+off\b|\blimited[\s-]time\b|\bspecial\s+offer\b|\bpromo\s+code\b|"
    r"\b(?:shop|buy|order|call|sign\s+up|register|enroll|subscribe)\s+(?:now|today)\b|\b(?:save|earn)\s+up\s+to\b|\blearn\s+more\b|(?<!needs to )(?<!wants to )(?<!need to )(?<!want to )\bget\s+started\b(?!\s+(?:early|before|on|again|right\s+away)\b)|\bleave\s+(?:us\s+)?a\s+review\b|"
    r"\b(?:read|download|get|watch)\s+(?:the|our|this|your)\s+(?:\w+\s+){0,2}?(?:guide|article|blog|post|e-?book|white\s?paper|webinar|video|playbook|checklist)\b|"
    r"\b(?:start|try)\s+(?:it\s+)?(?:for\s+)?free\b|\bmeet\s+the\s+(?:new\s+)?(?:tool|app|platform|software)\b|\b(?:save|reserve|claim)\s+your\s+(?:seat|spot|place)\b|"
    r"\b(?:take|complete|fill\s+out)\s+(?:the|our|this|a)\s+(?:\w+[\s-]){0,3}?survey\b|\brefer\s+a\s+friend\b|\b(?:register|join\s+us|sign\s+up)\s+for\s+(?:our|the|a|this)\s+(?:free\s+|live\s+)?(?:webinar|event|demo|workshop)\b",
    re.IGNORECASE,
)


# A salesperson's letter, which reads like a person's: its question is an advert too.
_PITCH = when_used(
    r"\b(?:companies|teams|controllers|cfos|accountants|businesses|firms|finance\s+leaders)\s+like\s+you(?:rs|rself)?\b|"
    r"\bwe\s+help\s+(?:\w+\s+){0,2}?(?:companies|teams|controllers|cfos|accountants|businesses|firms)\b|"
    r"\bworth\s+(?:a|your)\s+(?:quick\s+|short\s+)?(?:chat|call|look|conversation)\b|\bopen\s+to\s+(?:learning|chatting|exploring)\b|"
    r"\b(?:quick|live|product|personali[sz]ed)\s+demo\b|\b(?:intro(?:ductory)?|discovery)\s+call\b|\babout\s+our\s+(?:\w+\s+){0,3}?(?:platform|solution|software)\b|"
    r"\b(?:save|saves|saving)\s+(?:you\s+|them\s+)?(?:up\s+to\s+)?\d+\+?\s*(?:hours|hrs)\b|"
    r"\b(?:following|circling)\s+(?:up\s+|back\s+)?(?:on|to)\s+my\s+(?:last|previous|earlier)\s+(?:e-?mail|note|message)\b(?=[\s\S]{0,300}?\b(?:offer|rates?|funding|program|pre-?approved|services|solutions?|platform)\b)|"
    r"\bpre-?(?:approved|qualified)\s+for\b|\b(?:working\s+capital|same[\s-]day\s+funding|business\s+(?:loan|funding)|line\s+of\s+credit)\b[\s\S]{0,200}?\b(?:up\s+to|as\s+low\s+as|talk|call|chat)\b|"
    r"\bi\s+(?:have|represent)\s+(?:\w+\s+){0,4}?(?:candidates?|accountants?|bookkeepers?|professionals|resumes)\b" + r"[^.!?\n]{0,80}?\bavailable\b|"
    r"\b(?:introduce|tell\s+you\s+(?:more\s+)?about|walk\s+you\s+through)\s+(?:you\s+to\s+)?(?:our|myself|my\s+company)\b|"
    r"\b(?:our|we)\s+(?:clients|customers)\s+(?:typically\s+|often\s+)?(?:save|see|cut|reduce)\b|\bi\s+(?:came\s+across|noticed|saw)\s+(?:your|that\s+your)\s+(?:company|business|website|profile|team)\b",
    re.IGNORECASE,
)
# What a letter from someone who sells says one of now and then; two of them make it one: it was written to a stranger, asks
# who the right person is and for fifteen minutes, and takes "no thanks" for an answer.
_COLD = tuple(when_used(words, re.IGNORECASE) for words in (
    r"\b(?:right|best|correct)\s+person\b|\bpoint\s+me\s+(?:to|toward|in)\b",
    r"\b(?:bump|float|push|mov|bring)(?:ing)?\s+(?:this|it|my\s+(?:note|e-?mail))\s+(?:back\s+)?(?:up\s+)?to\s+the\s+top\s+of\s+your\s+inbox\b",
    r"\b(?:i(?:'ve|\s+have)?\s+)?reached\s+out\s+(?:to\s+you\s+)?(?:a\s+(?:couple|few)|several|twice|before|last)\b|\b(?:don't|do\s+not)\s+want\s+to\s+be\s+a\s+(?:pest|bother|nuisance)\b",
    r"\bwe(?:'ve|\s+have)?\s+help(?:ed)?\s+(?:an?\s+)?(?:[\w-]+\s+){0,4}?(?:contractors|manufacturers?|distributors?|owners|practices|restaurants|nonprofits|agencies|startups|retailers|clients|compan(?:y|ies)|firms?|business(?:es)?|teams?|"
    r"builders?|shops?|stores?|brands)\b|\b(?:businesses|contractors|firms|compan(?:y|ies)|manufacturers?|firm\s+owners)\s+(?:like|your\s+size|of\s+your\s+size)\b",
    r"\b(?:quick\s+|short\s+)?(?:10|15|20|30)[\s-]*min(?:ute)?s?\b[^.?!\n]{0,40}(?:\b(?:chat|call|demo|this\s+week|next\s+week)\b|\b(?:mon|tues|wednes|thurs|fri)day\s+or\s+(?:mon|tues|wednes|thurs|fri)day\b)",
    r"\breply\s+(?:back\s+)?(?:with\s+)?[\"'\u201c]?(?:not\s+now|no\s+thanks|no|stop|unsubscribe|remove)\b|\bnot\s+interested\?|\b(?:close|closing)\s+your\s+file\b|\brather\s+not\s+hear\s+from\b",
    # A maker abroad who found the company somewhere and would like its business.
    r"\b(?:came\s+to\s+know|got\s+(?:to\s+know|your\s+(?:contact|details|e-?mail))|learn(?:ed|t)|found)\s+(?:about\s+)?(?:you|your\s+(?:esteemed\s+|good\s+|company|firm|contact|details)|of\s+you)[^.\n]{0,40}\b(?:internet|online|website|web|google|linkedin|directory|trade\s+(?:show|fair))\b|\byour\s+(?:esteemed|good)\s*(?:company|firm|self|organi[sz]ation)\b",
    r"\b(?:we\s+are|myself\b[^.\n]{0,60}\bfrom|as)\s+(?!your\b|our\b|the\b)(?:an?\s+|one\s+of\s+the\s+)?(?:[\w:-]+\s+){0,6}?(?:manufacturers?|exporters?|suppliers?|agency|provider)\b",
    r"\b(?<!your )(?:most\s+)?(?:competitive|best)\s+(?:offer|prices?|quot\w+|rates?)\b|\bfree\s+samples?\b|\bno\s+moq\b|\b\d+\s*(?:%|to|-)[\s\d%]{0,8}\s*(?:saving|savings|cheaper|lower)\b",
    r"\bgift\s+card\s+for\s+your\s+time\b|\bfigured\s+(?:you|your|expense|it)\b|\bi\s+noticed\s+(?:that\s+)?(?:you|your|[A-Z])",
))
# "Where can I park? Use lots B and C.": an announcement that asks for its readers.
# "Did you see the new map? It's pretty good.", "Thought you'd find this interesting. Do rates matter anymore?"
_POINTS_AT = when_used(r"^\W*(?:did|have)\s+you\s+(?:see|seen|hear|heard|catch|notice|noticed)\b(?!\s+(?:my|our|back|from|anything)\b)", re.IGNORECASE)
_OPINION = when_used(
    r"^\W*(?:it|they|that|this|looks?|sounds?)(?:'s|'re|\s+is|\s+are|\s+was|\s+were|\s+looks?)?\s+(?:pretty|so|really|very|quite|super|great|good|nice|cool|funny|hilarious|awful|amazing|beautiful|huge|crazy)\b", re.IGNORECASE
)
_TO_READ = when_used(r"\bthought\s+(?:that\s+)?you(?:'d|\s+would|\s+might|\s+may|\s+all\s+(?:would|might))\s+(?:find|like|enjoy|appreciate|want\s+to\s+(?:read|see))\b|\binteresting\s+(?:read|article|piece)\b", re.IGNORECASE)
_FOR_READERS = when_used(r"^\W*(?:who|what|where|when|how|which)\b[^?]{0,30}?\b(?:can|do|should|will|must)\s+i\b", re.IGNORECASE)
_ASKER_GOES_ON = when_used(r"^\W*(?:i|i'm|i've|i'd|we|we're|my|our|thanks?|please|the\s+(?:vendor|customer|bank))\b", re.IGNORECASE)


_INVOICE_TO_COME = when_used(r"\b(?:when|once|until|before|after|till)\s+(?:the|their|its|his|her|that|an?)\s+(?:\w+\s+)?(?:invoice|bill)\s+(?:comes?|arrives?|gets?\s+here|shows?\s+up|is\s+(?:in|here))\b", re.IGNORECASE)


# "Please accrue $4,200.00 for the legal fees; the invoice will arrive in January."
_ACCRUE_FOR_IT = when_used(r"\baccrue\b[\s\S]{0,200}?\binvoice\s+(?:will|should)\s+(?:arrive|follow|come)\b", re.IGNORECASE)

_SUM_BESIDE = when_used(r"[$€£]\s?\d|\d[.,]\d\d\d?\b|\d\s+(?:dollars|euros|pounds)\b", re.IGNORECASE)
# A bill that is here already, beside something else to accrue.
_INVOICE_HERE = when_used(r"\b(?:invoice|inv|bill)\s*(?:no\.?|number|#)?\s*[\w/-]{0,12}\d|\b(?:invoice|bill)\s+(?:is\s+)?(?:attached|enclosed)\b|\b(?:please|kindly)\s+(?:pay|remit|settle)\b|\b(?:amount|balance)\s+due\b", re.IGNORECASE)


def invoice_to_come(own: str) -> bool:
    """ "Tickets for Tuesday's pour, for when their invoice comes.": the invoice isn't here yet. """
    text = _straight(own)
    if _INVOICE_TO_COME.search(text):
        return True
    accrued = _ACCRUE_FOR_IT.search(text)
    if not accrued or _INVOICE_HERE.search(text):
        return False
    # Another sum beside the one to accrue is a bill of its own: "November is $2,000.00. Please accrue $900 for December".
    return not _SUM_BESIDE.search(f"{text[: accrued.start()]} {text[accrued.end():]}")


def pitches(own: str) -> bool:
    """Whether a stranger's letter sells something ("Do you have 15 minutes for a quick demo?"). Said by a colleague,
    the same words are a plain question: the caller leaves those out."""
    text = _straight(own)
    return bool(_PITCH.search(text)) or sum(bool(sign.search(text)) for sign in _COLD) > 1


def sells(own: str) -> bool:
    """Whether the email advertises something, or offers to be unsubscribed from."""
    return bool(_SELLS.search(_straight(own)) or re.search(r"\bunsubscribe\b|\bview\s+in\s+(?:your\s+)?browser\b", own or "", re.IGNORECASE))


def open_question(own: str) -> str:
    """The first question in ``own`` that waits for an answer, or "". Not a pleasantry ("How was your weekend?"), an
    offer ("Any questions?"), an advert's ("Ready to save?"), nor one the sender answers in the next sentence."""
    parts = [_straight(part) for part in sentences(own)]
    asked = [n for n, part in enumerate(parts) if _is_asked(part)]
    among = set(asked)
    if not asked or _TO_READ.search("\n".join(parts)) or _SELLS.search("\n".join(part for n, part in enumerate(parts) if n not in among)):
        return ""
    answered = [
        n for n in asked
        if _FOR_READERS.search(parts[n]) and n + 1 < len(parts) and n + 1 not in among and len(parts[n + 1].split()) > 2 and not _ASKER_GOES_ON.search(parts[n + 1])
    ]
    for n in asked:
        if len(answered) > 1 and n in answered:
            continue
        after = parts[n + 1] if n + 1 < len(parts) else ""
        if _NO_ANSWER_WANTED.search(parts[n]) or _YOU_ASKED.search(parts[n]) or _YES_OR_NO.search(after):
            continue
        if _POINTS_AT.search(parts[n]) and _OPINION.search(after):
            continue
        if _ASKS_ITSELF.search(parts[n]) and len(after.split()) > 2 and not _THANKS.match(after):
            continue
        return parts[n]
    return ""


# Requests ---------------------------------------------------------------------------------------------------------

# What follows "please" without asking for work: a courtesy, a way to get in touch, a direction for everyone.
_COURTESY = (
    r"(?:find|see|note|notice|contact|call|phone|text|disregard|ignore|feel|let|do|don't|never|always|only|visit|click|tap|log|login|refer|accept|excuse|pardon|forgive|"
    r"allow|expect|enjoy|join|consider|keep|retain|save|print|reference|quote|include|reach|stay|stand|bear|wait|continue|understand|know|trust|rest|"
    r"welcome|congratulate|thank|scroll|watch|enable|whitelist|plan|use|park|wear|dress|read|listen|subscribe|unsubscribe|follow\s+us|celebrate|observe|beware|"
    r"pay\s+(?:only\s+)?from\s+(?:the\s+|your\s+|each\s+|our\s+|individual\s+|original\s+|separate\s+){0,2}(?:\w+\s+)?(?:invoices?|bills|charges)|"
    r"proceed|exit|evacuate|gather|arrive|leave\s+(?:through|by|via|from|the\s+(?:building|room|office)|your|enough|time)|rate|vote|choose\s+from|select\s+from|browse|shop|try|help\s+(?:us|yourself)|drive|mark\s+(?:your|the)\s+calendars?|sign\s*[- ]?(?:in|up|out|into)|"
    r"look\s+(?:for|out|forward|to)|go\s+(?!ahead\b)|be\s+(?!sure\s+to\b|ready\b|prepared\b)|remember\s+(?!to\b)|hold\s+(?:on|the\s+line)|have\s+(?:a|an)\s+(?!look\b)|"
    r"make\s+(?:a\s+note|note|sure\s+you\s+have|(?:all\s+)?(?:checks?|cheques?))|take\s+(?:note|notice|a\s+(?:moment|minute|seat)|our|this\s+survey|advantage)|"
    r"give\s+(?:my|our)\s+(?:best|regards|thanks)|e-?mail\s+(?!me\b|us\b|him\b|her\b|them\b|it\b|the\b|a\b|your\b|over\b)|check\s+(?:your|out|back)|"
    r"share\s+(?:this|with|widely)|place\s+your|update\s+your\s+(?:browser|app|address\s+book|password|payment)|respond\s+to\s+this\s+survey)"
)
# Words after "please" that are no verb at all: "Could you, please?", "please by Friday".
_NO_VERB = (
    r"(?:and|or|the|this|that|these|those|a|an|your|our|my|his|her|by|before|after|if|when|while|as|asap|it|for|to|with|in|on|at|of|no|not|so|but|i|we|you|"
    r"thanks?|also|all|any|every|each)"
)
_PLEASE = when_used(
    r"\b(?:please|pls|plz|kindly)[\s,]+(?:(?:also|just|now|then|first|please|kindly|quickly)\s+)*(?!" + _COURTESY + r"\b|" + _NO_VERB + r"\b)[a-z][a-z-]*[a-z]\b",
    re.IGNORECASE,
)
# "please call me", "please contact Luis" ask for something; "please call us with any questions" does not.
_PLEASE_CALL = when_used(r"\b(?:please|pls|kindly)\s+(?:call|phone|text|contact)\s+(?:me|him|her|them)\b", re.IGNORECASE)
_WORK = (
    r"(?:void|stop|cancel|reverse|re-?issue|refund|correct|fix|update|change|revise|amend|adjust|book|accrue|reclass(?:ify)?|record|post|file|pay|send|resend|submit|"
    r"close|lock|issue|approve|sign|reconcile|write\s+off|transfer|replace|renew|return|enter|upload|pull|print|finish|complete|review|confirm|move|get|order|hold)"
)
_BY_SELF = r"(?<!\bi )(?<!\bwe )(?<!\bhe )(?<!\bshe )(?<!\bthey )(?<!\bi'll )(?<!\bwe'll )(?<!\bhe'll )(?<!\bshe'll )(?<!\bthey'll )(?<!\bwill )(?<!\bto )(?<!\bcould )(?<!\bshould )(?<!\blet me )"
_TELLS = when_used(
    _BY_SELF + r"\bgo\s+ahead\s+and\s+[a-z]{2,}|"
    r"^[^\w\n]*(?:[a-z]+,\s*)?go\s+ahead\s+with\b|"
    r"^[^\w\n]*(?:[a-z]+\s*[,-]\s*)?(?:don't|do\s+not|dont|hold\s+off\s+on)\s+(?:pay(?:ing)?|releas(?:e|ing)|process(?:ing)?|post(?:ing)?|approv(?:e|ing)|cut(?:ting)?|mail(?:ing)?)\b|"
    r"\b(?:don't|do\s+not|dont)\s+forget\s+(?:to\s+[a-z]{2,}|the\b|your\b|about\s+the\b)|"
    r"(?:^|[.,;:]\s*|\b(?:please|and|but|also)\s+)remember\s+to\s+[a-z]{2,}|"
    r"(?:^|[.,;:]\s*|\b(?:please|and|but|also)\s+)(?:make|be)\s+sure\s+(?!you\s+have\b)[a-z]+\s+[a-z]{2,}|"
    r"\b(?:i|we)\s+(?:(?:'ll|will|do|still|also|really|just)\s+)*need\s+(?:you|someone|somebody)\s+to\s+[a-z]{2,}|"
    r"(?<!if )(?<!do )\byou(?:'ll|\s+will)?\s+(?:(?:still|also|just)\s+)?need\s+to\s+" + _WORK + r"\b|"
    r"^[^\w\n]*(?:[a-z]+\s*[,-]\s*)?(?:please\s+)?(?:send|forward|e-?mail|get)\s+(?:me|us)\s+(?!to\b|a\s+(?:break|moment|minute)\b)[a-z]|"
    # "Post it on the 31st and send me the number", "Book it to 6400": said to the reader with no "please".
    r"^[^\w\n]{0,20}(?:(?:ok(?:ay)?|yes|yep|sure|then|just|so|[a-z]+,)[\s,-]+){0,2}(?!book\s+it\s*!)(?:post|book|accrue|reclass(?:ify)?|record|void|reverse|pay|enter|code|reconcile|write|submit|correct|charge|expense)\s+(?:it|them|those|these|this|that|both)\b"
    r"(?!\s+(?:forward|online|was|were|is|are|note|has|had|sold|said|came|no\s+(?:mind|attention|heed)))|"
    # "Reissue in Thursday's run pls."
    r"^[^\w\n]{0,20}(?:[a-z]+\s*,\s*)?(?:void|stop|cancel|reverse|re-?issue|reprint|book|accrue|record|post|pay|send|resend|approve|sign|release|enter|upload|call|order|add|remove|fix|correct|set\s+up|run|prepare|chase|renew|arrange)\s+(?!(?:to|in|at|on|it|them|this|these|those|that)\b)[^.?!\n]{3,120}?[\s,]+(?:please|pls|plz)(?:\W*$|,\s+(?:and\s+)?includ\w+\b)",
    re.IGNORECASE | re.MULTILINE,
)
_NEEDS = when_used(
    r"(?:^\W*(?:[a-z]+\s*[,-]\s*)?(?:still\s+)?|(?<!do )(?<!don't )\b(?:i|we)(?:'ll|\s+will)?\s+(?:(?:still|also|just|really|only|now)\s+)*)need\s+"
    r"(?:the|your|those|these|that|all\s+(?:the|your|of)|copies|proof|a\s+(?:\w+\s+)?(?:copy|list|signed|completed|revised|new|current|breakdown|response|reply|decision)|"
    r"an\s+(?:updated|approved|answer|explanation)|signed|updated)\b",
    re.IGNORECASE,
)
# "We need to void check 10502" from a colleague asks for it; it is taken for a request only when nothing plainer is.
_WE_NEED_TO = when_used(
    r"(?<!do )(?<!don't )(?<!if )\bwe(?:'ll|\s+will)?\s+(?:(?:still|also|just|really)\s+)*(?:need|have)\s+to\s+(?:void|stop|reverse|re-?issue|refund|correct|fix|adjust|book|accrue|"
    r"reclass(?:ify)?|record|post|file|pay|send|submit|issue|write\s+off|reconcile|lock|close\s+(?:out\s+)?(?:the\s+)?(?:books|month|period|quarter|year|q[1-4]|jan|feb|mar|apr|may|jun|jul|aug|"
    r"sep|oct|nov|dec)[a-z]*)\b",
    re.IGNORECASE,
)
# A courtesy that only counts when something is wrong or wanted: "If you have any questions, please ...".
_ONLY_IF = when_used(
    r"^\W*(?:and\s+|but\s+)?if\s+(?!you\b|you'|possible\b|it's\s+ok|not\b)|"  # "If the roads are bad tomorrow, please work from home."
    r"\bif\s+(?:you(?:'d\s+like|'ve\s+already|\s+(?:would\s+like|have\s+(?:any|additional|further|other|more|questions|concerns|trouble|problems|already|received|paid|sent)|"
    r"need|require|believe|received?|did\s*(?:n't|\s+not)|no\s+longer|want|wish|think|suspect|are\s+not|aren't|cannot|can't))|this\s+(?:was|is\s+not|isn't)|"
    r"payment\s+(?:has|was)|there\s+(?:are|is)\s+any|(?:any|anything)\b|not\s+already)|\bshould\s+you\s+(?:have|need|require|wish)\b|\bquestions?\b[^.!?\n]{0,30}\bplease\b",
    re.IGNORECASE,
)
# "If you could get it over to me today, I'd really appreciate it" asks as plainly as "please" does.
_KIND_WORDS = r"(?:appreciat\w*|great|helpful|amazing|awesome|wonderful|lovely|fantastic|perfect|a\s+(?:big|huge|great)\s+help|grateful|thank\w*)"
_IF_YOU_COULD = when_used(
    r"\bif\s+you\s+(?:could|can|would|will)(?!\W?t\b|not\b|\s+not\b)\s+(?:please\s+)?(?:just\s+)?[a-z]{2,}\b" + _REST + r"{0,200}?\b" + _KIND_WORDS + r"\b|"
    r"\b" + _KIND_WORDS + r"\s+(?:it\s+)?if\s+you\s+(?:could|can|would)(?!\W?t\b|not\b|\s+not\b)\s+[a-z]{2,}\b",
    re.IGNORECASE,
)
# "If I can have a corrected application, or an explanation, by then, payment will go out".
_IF_I_CAN_HAVE = when_used(
    r"\bif\s+(?:i|we)\s+(?:can|could)\s+(?:please\s+|just\s+)?(?:have|get|see|receive)\s+(?:an?|the|your)\s+(?:\w+\s+){0,2}?(?:application|explanation|copy|copies|answer|response|reply|form|invoice|certificate|statement|list|letter|"
    r"waivers?|w-?9|coi|schedule|report|version|breakdown|signature|receipts?|confirmation|backup)\b(?!\s+from\s+(?!you\b))", re.IGNORECASE)
# "Call me", "give me a ring when you get a sec": the whole of what a colleague writes. Not "call me at 555-0110 with any
# questions", which ends a letter.
_CALL_ME = when_used(
    r"^\W*(?:(?:hi|hey|hello)\s+)?(?:[a-z]+\s*[,-]\s*)?(?:please\s+|pls\s+)?(?:(?:call|ring|phone)\s+me|give\s+me\s+a\s+(?:call|ring|buzz|shout))"
    r"(?:\s+back)?(?=\W*$|\s+(?:when|asap|about|re\b|regarding|today|tomorrow|this|before|as\s+soon|later|first|now)\b)",
    re.IGNORECASE,
)
_FOR_QUESTIONS = when_used(r"\b(?:with|for)\s+(?:any|your|additional|further)?\s*(?:questions?|concerns?|assistance|help)\b", re.IGNORECASE)


# "Let me know which works", "so need your ok", "you tell me which one makes more sense": an answer is wanted. Not "let me know if
# you have questions".
_WANTED_BY = (
    r"(?:the\s+\d{1,2}(?:st|nd|rd|th)\b|(?:the\s+)?end\s+of\b|noon\b|tomorrow\b|(?:next\s+)?(?:mon|tues|wednes|thurs|fri|satur|sun)day\b|(?:jan|feb|mar|apr|may|june?|july?|aug|sept?|oct|nov|dec)[a-z]*\.?\s+\d|\d{1,2}/\d)"
)
_NEEDS_IT_BY = when_used(r"\b(?:i|we|they)(?:'ll|\s+will)?\s+(?:just\s+|only\s+|really\s+|still\s+)?need\s+(?:it|this|that|these|those|them|both|everything)\b", re.IGNORECASE)
_WANTS_WORD = when_used(
    r"\b(?:let\s+(?:me|us)\s+know|(?<!to )(?<!can )(?<!will )(?<!'ll )tell\s+(?:me|us))\s+(?:(?:please|asap|today|soon)\s+)*(?:which|what|whether|who|where|how\s+(?:you|many|much|to|we(?!\s+(?:did|do|are|can))|i|the)|when\s+(?:you|we|i|the|it|is|this)|your|by|"
    r"if\s+(?!you(?:'d|'ve|\s+(?:have|need|want|would|run|see|get|are|require|find|prefer))\b|there|anything|something|any\b|questions?|i\s+(?:can|may)\b|we\s+(?:can|may)\s+(?:help|be|assist|do)|this\s+(?:raises|causes)|more\b))\b|"
    r"(?<!don't )(?<!doesn't )(?<!not )(?<!longer )(?<!may )(?<!might )\b(?:needs?|wants?)\s+(?:to\s+get\s+|just\s+)?your\s+(?:\w+\s+){0,2}?(?:yes|ok(?:ay)?|o\.k\.|approval|sign[\s-]?off|signature|go[\s-]?ahead|answer|decision|say[\s-]?so|input|blessing|pick|call|numbers?|help|initials|review|response|confirmation)\b|"
    r"\b(?:still\s+)?waiting\s+(?:on|for)\s+(?:you(?!r\s+(?:order|delivery|visit))\b|your\b)|\bfor\s+your\s+(?:ok(?:ay)?|sign[\s-]?off|say[\s-]?so)\b|"
    r"\b(?:i|we|they|he|she)\s+(?:just\s+|only\s+|really\s+|still\s+)?need\s+(?!to\b(?!\s+(?:know|have|hear|see|get)\b)|anything|nothing)\w+" + _REST + r"{0,80}?\b(?:by|before)\s+(?!(?:the\s+)?(?:way|hand|phone|email|mail)\b)\w|"
    r"\bplease\s+(?:call|phone|contact|e-?mail)\s+(?:me|us|our\s+\w+|the\s+\w+)\b" + _REST + r"{0,40}?\bto\s+(?:set|schedule|arrange|book|confirm|give|make|discuss|update|pay)\b|"
    r"(?:^|,\s*|\b(?:so|but|and)\s+)need\s+(?:an?|the|to\s+know|this|it)\b" + _REST + r"{0,80}?\b(?:by|before)\s+\w|"
    # "He'd want the vendor list, and the W-9s for anyone new, by the 4th", "Colin would like your numbers before Friday".
    r"(?:'d|\bwould)\s+(?:really\s+|also\s+|still\s+)?(?:want|like|need|appreciate|love)\s+(?:the|your|those|these|that|a|an|all|any|copies|everything)\b" + _REST + r"{0,200}?\b(?:by|before|no\s+later\s+than)\s+" + _WANTED_BY + r"|"
    r"\b(?:wants|needs)\s+(?:the|your|those|these|copies|everything)\b" + _REST + r"{0,200}?\b(?:by|before|no\s+later\s+than)\s+" + _WANTED_BY,
    re.IGNORECASE,
)


# "Lovely evening, please pass that on to the kitchen": thanks to hand on, and no work.
_HANDS_ON_THANKS = when_used(r"\bpass\s+(?:that|this|it|(?:on\s+)?(?:my|our)\s+\w+)\s+(?:on|along)\b|\b(?:tell|give|send|let)\s+(?:him|her|them|(?:my|our)\s+\w+|the\s+\w+|[A-Z][a-z]+)\b", re.IGNORECASE)
_PRAISE = when_used(r"\b(?:lovely|wonderful|great|amazing|fantastic|delicious|excellent|brilliant|thank(?:s|\s+you)|compliments?|congratulations|enjoyed|loved|regards|best\s+wishes)\b", re.IGNORECASE)
_NO_COMPLIMENT = when_used(r"\d|\b(?:invoices?|bills?|checks?|payments?|pay|copy|file|attached|need\w*|wrong|by\s+\w+day|before|and\s+(?:send|ask|get|let|check|confirm))\b", re.IGNORECASE)


def _is_a_compliment(text: str) -> bool:
    return bool(_HANDS_ON_THANKS.search(text) and _PRAISE.search(text)) and not _NO_COMPLIMENT.search(text)


# Asked without "please": "your turn on the rate fix", "he wants the corrected report no later than Thursday", "I'm still short
# two things from your side", "your mileage log never came in", "we'd also like the bank reconciliation".
_WAITED_ON = when_used(
    r"\byour\s+turn\s+(?:on\s+[a-z]+ing|to\s+(?!be\b)[a-z]{2,})\b|"
    r"\b(?:i'm|i\s+am|we're|we\s+are)\s+(?:still\s+)?(?:(?:short|missing)\b[^.?!\n]{0,80}?\b(?:from\s+you(?:r\s+(?:side|end))?|your)\b|"
    r"(?:waiting\s+(?:on|for)|chasing)\b(?:[^.?!\n]{0,80}?\bfrom\s+you(?:r\s+(?:side|end))?\b|\s+your\s+(?:signature|approval|sign[\s-]?off|ok(?:ay)?|reply|answer|figures|numbers|timesheets?|receipts|confirmation)\b))|"
    r"\byour\s+(?:[\w-]+\s+){1,4}?(?:never\s+(?:came|arrived|showed)|(?:still\s+)?(?:hasn't|has\s+not|haven't|have\s+not)\s+(?:come|arrived|turned\s+up))\b|"
    r"\b(?:i|we)(?:'d|\s+would)?\s+(?:also|further)\s+(?:like|require|need|appreciate)\s+(?!to\b)(?:the|a|an|your|copies|copy)\b|"
    r"\bwe\s+require,?\s+(?:within\b[^,.\n]{0,60},\s*)?(?:a\s+written|your|copies\s+of)\b",
    re.IGNORECASE,
)

# "He wants the corrected report no later than this Thursday": taken for the ask only when nothing plainer is.
_THEY_WANT = when_used(
    r"\b(?:he|she|they)\s+(?:wants?|needs?|expects?|requires?)\s+(?:the|a|an|your|our|it|them)\b[^.?!\n]{0,60}?\b(?:no\s+later\s+than|by|before)\s+(?:(?:this|next|the)\s+)?"
    r"(?:(?:mon|tues|wednes|thurs|fri)day|end\s+of|close\s+of|(?:jan|feb|mar|apr|may|june?|july?|aug|sept?|oct|nov|dec)[a-z]*\.?\s+\d|\d{1,2}(?:st|nd|rd|th)\b)",
    re.IGNORECASE,
)


# "If there have been any new loans, send over copies": asked, though only in that case. "If you have questions, send us a
# note" is a courtesy, and stays one.
_IF_THEN_SEND = when_used(
    r"^\W*(?:[a-z]+\s*[,-]\s*)?(?:(?:and|also|oh,?\s+and)\s+)?if\s+(?!you\s+(?:have\s+(?:any\s+)?(?:questions?|concerns?|problems?|trouble|issues?)|need|would|want|wish|like|prefer|require))"
    r"[^.?!\n]{3,120}?,\s*(?:(?:then|please|pls)\s+)?(?:send|forward|e-?mail|get)\s+(?:(?:over|me|us)\s+){0,2}(?:(?:a\s+)?cop(?:y|ies)\b|(?:over\s+)?the\s+(?:agreements?|paperwork|contracts?|details|documents?)\b)",
    re.IGNORECASE,
)


# Asked of the same few sentences for how an email is filed, scored and what its tasks are: the last ones are kept.
@lru_cache(maxsize=128)
def asks_for_something(sentence: str) -> bool:
    """Whether a sentence asks the reader to do a piece of work: "please book the entry", "go ahead and post it", "I need
    the lease schedule". Not a courtesy ("please find attached", "if you have any questions, please call")."""
    text = _straight(sentence)
    if (_IF_YOU_COULD.search(text) or _IF_I_CAN_HAVE.search(text) or _IF_THEN_SEND.search(text)) and not _ASKS.search(text):
        return True
    if _ONLY_IF.search(text) or _ASKS.search(text) or _is_a_compliment(text):
        return False
    if _WANTS_WORD.search(text) or _WAITED_ON.search(text):
        return True
    if _CALL_ME.search(text):
        return not _FOR_QUESTIONS.search(text)
    if _PLEASE.search(text) or _TELLS.search(text) or _NEEDS.search(text):
        return not (_FOR_QUESTIONS.search(text) and len(text.split()) < 16)
    return bool(_PLEASE_CALL.search(text)) and not _FOR_QUESTIONS.search(text)


def only_in_case(sentence: str) -> bool:
    """ "If any of these have been paid, please send me the remittance": asked only if so."""
    case = _ONLY_IF.search(_straight(sentence))
    return bool(case and case.start() < 2)


def requests(own: str) -> list[str]:
    """The sentences of ``own`` that ask the reader for work, as they are written."""
    parts = sentences(own)
    if _SELLS.search(_straight(own)):
        return []
    lead = asked_list(own).lead
    asked = [part for part in parts if asks_for_something(part) or part == lead]
    return asked or [part for part in parts if (_WE_NEED_TO.search(_straight(part)) or _THEY_WANT.search(_straight(part))) and not _ONLY_IF.search(_straight(part)) and not _ASKS.search(part)]


# Several asks ----------------------------------------------------------------------------------------------------------

_JOB = (
    r"(?:" + _WORK[3:-1] + r"|reprint|provide|prepare|check|e-?mail|forward|ask|call|chase|add|remove|verify|schedule|attach|fill\s+(?:in|out)|run|explain|find|look\s+(?:into|over|at)|set\s+up|release|remind|"
    r"break\s+(?:out|down)|bill|code|set|fill|double[\s-]check|figure\s+out|chase|make|let|tell|give|show|take|bring|put|pick|split|merge|archive|drop\s+off|deposit|apply|reach\s+out)"
)
_THAT_ONE = r"(?:it|them|this|that|these|those|both|one)\b(?!\s+[a-z]+(?:\s+(?:from|for|on|in|of|to)\b|\s*[,.?]|\s*$))"
# "Can you move the $8,000 to electrical?" asks for work as "please move it" does. "Could you send it by Friday?" leans on
# another sentence, and "will you be there" is a question.
_CAN_YOU = when_used(
    r"\b(?:can|could|would|will)\s+you\s+(?:(?:please|pls|also|just|kindly|then)\s+)*(?!(?:let|tell|give)\s+(?:me|us)\s+(?:know\s+)?(?:if|whether|when)\b)" + _JOB + r"\s+(?!(?:(?:me|us|over|back|to|at|into|on)\s+)?" + _THAT_ONE + r"|(?:and|or)\b)\S", re.IGNORECASE
)
# Where a second piece of work begins in a sentence: "... on small tools, and send me the August job cost". What only
# finishes the first ("sign the form and return the copy", "check it and tell me if ...") begins none.
# What a next piece of work looks like, from its verb on.
_NEXT_JOB = (
    r"(?="
    r"(?!(?:let|tell|give|show)\s+(?:me|us|him|her|them)\s+(?:know\s+)?(?:if|whether|what\s+you|when|that|your)\b|(?:confirm|return|make\s+sure|get\s+back|move\s+on|take\s+care)\b)"
    + _JOB + r"\s+(?:(?:me|us|him|her|them|out|over|up|down)\s+)*(?:the|a|an|your|my|our|his|her|their|any|all|some|who|where|how|why|what|which|to\s+the|for\s+the|\$?\d[\w,.]*|[A-Z][a-z]+)\s+\S)"
)
_AND_DO = when_used(
    r"(?<!\s)(?:\s*[,;])?\s+(?:and|then|plus)\s+(?:(?:also|then|please|pls|just|kindly|can\s+you|could\s+you)\s+)*" + _NEXT_JOB
)
# "Send me the schedule, confirm the balance and chase the waiver": a comma parts them too, when an "and" ends the list.
_COMMA_DO = when_used(r"(?<!\s)\s*,\s+(?:(?:also|then|please|pls|just|kindly)\s+)*(?:" + _NEXT_JOB + r"|(?=confirm\s+(?:the|your|our|a|an)\s+\S))")
# The first half is no whole job of its own: "sign the form and mail the original", "pull the tickets and send me the total".
_FIRST_HALF = when_used(r"\b(?<!\bthe )(?<!\ba )(?:find|reach\s+out|sign|print|complete|fill|download|open|pull|gather|take|go|try|review|look|check|correct|fix|update|revise|stop\s+by|log\s*in|copy|scan)\b", re.IGNORECASE)
_FINISHES = when_used(r"(?:find\s+out|approve|sign|return|send|e-?mail|forward|mail|give|let|tell|show|fix|submit|upload|attach)\b", re.IGNORECASE)

# "... and make a list of what's missing", "and send the vendor a copy", "and run it again": of what the first half is about.
_OF_THE_FIRST = when_used(r"[^,;.?!\n]*?\b(?:a\s+copy|copies|the\s+(?:original|total|result|answer)s?|again|a\s+list\s+of\s+what|a\s+new\s+one|give\s+(?:me|us)\s+a\s+(?:call|shout|ring|buzz|holler)|(?:after|afterwards|when\s+(?:it\s+is|it's|you're)\s+done)(?=\s*(?:[.!?]|$)))\b", re.IGNORECASE)


def wants_work(sentence: str) -> bool:
    """Whether a question asks for a piece of work, and says which: "Can you move the temp power to electrical?" """
    text = _straight(sentence)
    return bool(_CAN_YOU.search(text)) and not (_ONLY_IF.search(text) or _FOR_QUESTIONS.search(text))


def asks_apart(sentence: str) -> list[str]:
    """The pieces of work one sentence asks for: "Please void the check and send me the August WIP" is two. One, in the
    sentence's own words, when a second verb only finishes the first."""
    ask = _PLEASE.search(sentence) or _CAN_YOU.search(sentence)
    start = ask.start() if ask else 0
    pieces: list[str] = []
    joins = list(_AND_DO.finditer(sentence, start))
    if joins:
        joins = sorted([*(comma for comma in _COMMA_DO.finditer(sentence, start) if comma.start() < joins[-1].start()), *joins], key=lambda match: match.start())
    for match in joins:
        if match.start() < start:
            continue
        before = sentence[start : match.start()]
        if len(before.split()) < 3 or re.search(r"\b(?:so|because|which|who|before|after|until|when|if)\b", before, re.IGNORECASE) or (
            (_FIRST_HALF.search(before) and _FINISHES.match(sentence, match.end())) or _OF_THE_FIRST.match(sentence, match.end())
        ):
            continue
        pieces.append(sentence[0 if not pieces else start : match.start()].strip())
        start = match.end()
    return [*pieces, sentence[start if pieces else 0 :].strip()]


# "Void check 10442 and reissue it", "Pay the Harlan bill Friday", "Call Harlan about the credit": work a colleague gives with no
# "please". Not "Post office is closed Friday", nor "Check run went out": the verb needs a thing behind it, and no verb after that.
_PLAIN_WORK = when_used(
    r"^[^\w\n]{0,20}(?:(?:ok(?:ay)?|yes|yep|then|also|so|and|[a-z]{2,15},)[\s,-]+){0,2}(?:"
    r"(?:void|reverse|post|pay|book|accrue|reclass(?:ify)?|record|enter|code|re-?issue|correct|fix|update|cancel|move|transfer|remove|delete|close(?:\s+out)?|apply|split|cut|add|send|scan|file|change|email|release)\s+"
    r"(?:(?:the|that|this|these|those|his|her|their|our|my|all|both|each|an?)\s+(?!(?:rest|best|way|link|day|night|time|same|other|hell)\b)\w|(?:checks?|p\.?o\.?|invoices?|inv|bills?|je|entry)\s+#?(?:[a-z]{1,4}-?)?\d)|"
    r"add\s+\w+\s+to\s+(?:the|our|my)\b|(?:call|ask|tell|email)\s+(?!me\b|us\b|it\b|in\b|out\b|off\b)\w+(?:\s+\w+)?\s+(?:about|for|to|if|whether|that)\b|use\s+(?:account\s+|gl\s+)?\d{4,}\b)", re.IGNORECASE)
_IT_WAS = when_used(r"^\W*(?:\w+\W+){1,3}?(?:is|are|was|were|went|came|has|have|had|will|did|looks?|got)\b", re.IGNORECASE)


# "The steps are:", "this is how I closed November:", "... - all done today": how it is done, or that it has been.
_HOW_IT_IS_DONE = when_used(
    r"\b(?:the|these)\s+(?:steps|instructions)\s+(?:are|were|to)\b|\b(?:this|here)(?:\s+is|'s)\s+how\s+(?:i|we|you|it|to)\b|\bhow\s+(?:i|we)\s+(?:do|did|closed?|post(?:ed)?|r[au]n|handled?)\b[^.?!\n]{0,60}:\s*$|"
    r"\b(?:steps|instructions|how)\s+to\s+\w+[^.?!\n]{0,60}:\s*$", re.IGNORECASE | re.MULTILINE)
_ALL_DONE = when_used(r"\b(?:all|is|are)\s+done\b", re.IGNORECASE)


_IN_A_KITCHEN = when_used(r"\b(?:recipe|oven|preheat|simmer|bake|whisk|tablespoons?|tbsp|teaspoons?|tsp|foil)\b", re.IGNORECASE)
_COOKING = when_used(r"\b(?:recipe|oven|preheat|flour|dough|butter|sugar|simmer|bake|whisk|tablespoons?|tbsp|teaspoons?|tsp|foil|garlic)\b", re.IGNORECASE)


def told_to_do(own: str) -> list[str]:
    """The sentences in which a colleague gives the reader work in plain words, without asking: only for a colleague's mail, as a
    vendor's or a system's "Send the payment to ..." is their standing line."""
    if to_everybody(own) or sells(own) or _HOW_IT_IS_DONE.search(_straight(own)) or (_IN_A_KITCHEN.search(own) and len({word.lower() for word in _COOKING.findall(own)}) > 1):
        return []
    return [part for part in sentences(own) if len(part) <= 400 and not _ASKS.search(part) and not _ALL_DONE.search(part) and _PLAIN_WORK.search(_straight(part)) and not _IT_WAS.search(_straight(part)) and not _ONLY_IF.search(_straight(part)) and not _FOR_QUESTIONS.search(part) and not _is_a_compliment(_straight(part))]


_GOES_ON = when_used(r"^\W*(?:(?:then|and|also)\W+)?(?:post|book|accrue|record|void|reverse|re-?issue|pay|enter|code|correct|charge|expense)\s+(?:it|them)\b", re.IGNORECASE)


def goes_on_from(asked: list[str]) -> bool:
    """Whether a sentence that asks says "it" for what an instruction before it names ("Reverse it on January 4")."""
    return any(_GOES_ON.search(_straight(part)) for part in asked)


def wants_a_call(sentence: str) -> bool:
    """ "Call me.": the sentence says no more than that, and the task has to say whom and about what. """
    return len(sentence.split()) <= 9 and bool(_CALL_ME.search(_straight(sentence))) and not re.search(r"\b(?:about|re|regarding)\b", sentence, re.IGNORECASE)


# A list of things ---------------------------------------------------------------------------------------------------

_ITEM = when_used(r"^[ \t]*(?:[-*\u2022\u2013\u00b7\u25cf\u25aa]|\[ ?\]|\(?(?:\d{1,2}|[a-h])[.)])[ \t]+(?P<item>\S.*)$")
# The line above the list asks for what is on it: "From you I need:", "please send me the following:", "we need you to:".
_LEADS_IN = when_used(
    r"\b(?:i|we)(?:'ll|\s+will)?\s+(?:(?:still|also|just|only)\s+)*need\b|\bneeds?\s+(?:you|these|the\s+following)\b|\b(?:can|could|would|will)\s+you\b|"
    r"\b(?:please|pls|kindly)\s+(?:(?:also|just)\s+)?(?:send|provide|e-?mail|forward|upload|submit|return|get|give|complete|prepare|confirm|pull|supply|share|bring|do|take\s+care|help)\b|"
    r"\b(?:waiting|missing|outstanding)\b[^.?!\n]{0,40}\bfrom\s+you\b|^\W*(?:still\s+)?(?:from|left\s+(?:for|on|with)|open\s+(?:for|on|with))\s+you(?:r\s+(?:side|end|part))?\b(?=\s*(?:[:,(-]|$|(?:by|before|for|this|next|today|still|please)\b))",
    re.IGNORECASE,
)
# "What's left", above what is still to come from the reader.
_STILL_OPEN = when_used(r"^\W*what(?:'s|\s+is)\s+(?:still\s+)?(?:left|missing|outstanding)(?:\s+(?:from|for)\s+you)?\W*$", re.IGNORECASE)
_A_PAPER = when_used(r"\b(?:statements?|forms?|letters?|certificates?|cop(?:y|ies)|reports?|returns?|signed|signatures?|policy|licen[cs]es?|w-?9|documents?)\b", re.IGNORECASE)  # not the punch list, nor the sandwiches
# Papers of the accounts that go by a word or two: "AR aging", "Bank rec", "P&L".
_ACCOUNTS_PAPER = when_used(
    r"\b(?:aging|recs?|reconciliations?|p\s?&\s?l|balance\s+sheets?|cash\s+flows?|trial\s+balance|tb|schedules?|roll-?forwards?|registers?|ledgers?|gl|journals?|accruals?|statements?|"
    r"reports?|budgets?|forecasts?|invoices?|receipts?|contracts?|leases?|agreements?|returns?|certificates?|coi|timesheets?|w-?[29]s?|1099s?|941s?)\b", re.IGNORECASE)
_SOMEBODYS = when_used(r"[A-Z][a-z]+(?:\s*/\s*[A-Z][a-z]+)?(?::|\s+[-\u2013])\s")  # "Owen - price the steel": not all of it is the reader's
# A list inside a sentence: "Can you (a) set up the deduction and (b) tell me who signs?", "I need by Friday: the contract; the date of
# first work".
_NUMBERED_INSIDE = when_used(r"(?:(?<!\S)|(?<=:))\(?(?:([1-6])|([a-f]))\)\s+(?=\S)")


def _listed_out(text: str) -> str:
    """The text with a list that stands inside one sentence put on lines of its own."""
    out = []
    for line in text.split("\n"):
        if len(_NUMBERED_INSIDE.findall(line)) < 2 and ";" not in line:
            out.append(line)
            continue
        for part in SENTENCE_SPLIT.split(line):
            marks = list(_NUMBERED_INSIDE.finditer(part))
            pieces: list[str] = []
            if len(marks) > 1 and [mark.group(1) or "_abcdef".index(mark.group(2)) for mark in marks][:2] in (["1", "2"], [1, 2]):
                ends = [*(mark.start() for mark in marks[1:]), len(part)]
                lead, pieces = part[: marks[0].start()] or (out.pop() if out else ""), [part[mark.end() : end] for mark, end in zip(marks, ends, strict=True)]
            elif part.count(";") and (colon := part.find(": ")) > 0 and _LEADS_IN.search(part[:colon]):
                lead, pieces = part[:colon], part[colon + 2 :].split(";")
            if any(re.search(r"\bor\s*$", piece) for piece in pieces[:-1]) or any(re.match(r"\s*or\b", piece) for piece in pieces[1:]):
                pieces = []  # "(a) the blue tile or (b) the gray tile?": one thing, to choose
            if pieces and _LEADS_IN.search(lead):
                pieces[-1] = pieces[-1].rstrip(" ?")
                out += [f"{lead.strip().rstrip(':')}:", *("- " + re.sub(r"^(?:and|or)\s+", "", piece.strip()) for piece in pieces if piece.strip())]
            else:
                out += [lead, part] if marks and not marks[0].start() and pieces else [part]
    return "\n".join(out)
# Or a sentence below it does: "Could we have these by Friday?", "Would like these by Monday", "All three by Wednesday please".
_ASKS_FOR_THESE = when_used(
    r"\b(?:can|could|may|would|please|need|get|have|send|want|like)\b[^.?!\n]{0,40}\b(?:these|those|them|all\s+(?:of\s+(?:these|them|it)|two|three|four|five|six|this))\b|"
    r"\b(?:these|those|all\s+(?:two|three|four|five|six))\b[^.?!\n]{0,60}\b(?:please|needed)\b",
    re.IGNORECASE,
)
_THINGS_OPEN = when_used(r"\b(?:items?|documents?|things|pieces|points|requests?)\b", re.IGNORECASE)
# "Two things:", with an ask or a question under each number.
_SOME_THINGS = when_used(r"\b(?:a\s+(?:couple|few)|two|three|four|five|2|3|4|5|some)\b[^.?!\n]{0,30}\b(?:things?|questions?|items?|asks|favou?rs|points)\b[^.?!\n]{0,60}[:.-]?\s*$", re.IGNORECASE)
# A list that tells how something goes, or the parts of one thing ("the following details: name, address, phone").
_NO_LIST_OF_ASKS = when_used(r"\b(?:steps?|instructions?|agenda|how\s+to|guidelines?|rules|details|information|info|entr(?:y|ies)|as\s+follows)\b|\bplease\s+(?:note|see|find|be\s+aware|remember)\b", re.IGNORECASE)
MOST_ITEMS = 6


@dataclass(frozen=True)
class AskedList:
    """What an email asks for as a list: the line above it, its items, and the sentences that speak of the whole list."""

    lead: str = ""
    items: tuple[str, ...] = ()
    about_all: tuple[str, ...] = ()


@lru_cache(maxsize=64)
def asked_list(own: str) -> AskedList:
    """The list of things a person asks for, each of them a piece of work of its own: three documents to send, two forms to
    sign. Empty when the email has none, when it is a list of something else, or when it is longer than ``MOST_ITEMS`` (an
    auditor's forty lines are one job)."""
    whole = unwrap(_straight(own))
    lines = [line.rstrip() for line in (_listed_out(whole) if ";" in whole or _NUMBERED_INSIDE.search(whole) else whole).split("\n")]
    marked = [(n, match.group("item").strip()) for n, line in enumerate(lines) if (match := _ITEM.match(line))]
    if len(marked) < 2:
        return AskedList()
    first = marked[0][0]
    items: list[str] = []
    last = first
    for n, item in marked:
        if items and any(line.strip() and not line.startswith(("  ", "\t")) for line in lines[last + 1 : n]):
            break  # words between them: another list
        items.append(item)
        last = n
    above = [part for part in sentences("\n".join(lines[:first])[-600:])]
    lead = above[-1] if above else ""
    after = sentences("\n".join(line for line in lines[last + 1 :] if not line.startswith(("  ", "\t")))[:1500])
    about_all = tuple(part for part in after if _ASKS_FOR_THESE.search(part))
    if not 2 <= len(items) <= MOST_ITEMS or not lead or _NO_LIST_OF_ASKS.search(lead) or _ONLY_IF.search(lead):
        return AskedList()
    asking = [any(_is_asked(part) or asks_for_something(part) for part in sentences(item)) or bool(_STARTS_WITH_WORK.match(item) or _OPENS_A_QUESTION.match(item)) for item in items]
    each_asks = _SOME_THINGS.search(lead) and all(asking)
    wanted = (_STILL_OPEN.search(lead) and not any(_SOMEBODYS.match(item) for item in items) and (all(asking) or any(_A_PAPER.search(item) for item in items) or not re.search(r"\bleft\W*$", lead))) or lead.endswith(":") and (_LEADS_IN.search(lead) or (_THINGS_OPEN.search(lead) and about_all))
    if not (each_asks or wanted) or (not each_asks and sum(len(item.split()) > 2 or bool(_ACCOUNTS_PAPER.search(item)) for item in items) * 2 < len(items)):
        return AskedList()
    return AskedList(lead, tuple(re.sub(r"[;,]?(?:\s+(?:and|or))?\s*$", "", item) for item in items), about_all)


_STARTS_WITH_WORK = when_used(r"^(?:please\s+)?" + _JOB + r"\b", re.IGNORECASE)


# A question under a number, typed without its mark: "- are you and Greg planning to use the extra cash".
_OPENS_A_QUESTION = when_used(r"^(?:are|is|do|does|did|can|could|will|would|should|have|has|why|what|when|where|which|who|how)\s+(?:you|we|it|the|this|that|they|there|i|he|she|much|many|do|did|is|are|was)\b", re.IGNORECASE)


# The full stop of the sentence the item stood in; a shortened word keeps its own ("Acme Inc.", "Sept.").
_LAST_STOP = when_used(r"(?<=[A-Za-z0-9)]{3})(?<!\binc)(?<!\bltd)(?<!\bllc)(?<!\bcorp)(?<!\bbros)(?<!\betc)(?<!\bdept)(?<!\bacct)(?<!\bsept)(?<!\bmisc)(?<!\bapprox)(?<!\b[a-z]\.[a-z])\.$", re.IGNORECASE)


def item_title(item: str, who: str) -> str:
    """An item of a list as a task: "Confirm the person is still an active employee" as it is, "Quarterly 941s" with who
    needs it."""
    said = " ".join(item.split())
    if _STARTS_WITH_WORK.match(said) or any(_is_asked(part) or asks_for_something(part) for part in sentences(said)):
        return said
    return f"{who} needs: {_LAST_STOP.sub('', said)}"


_SEND_IT = when_used(r"\b(?:send|resend|share|forward|e-?mail|give|get|upload|provide|need|submit)\b", re.IGNORECASE)


def asks_for_a_paper(own: str) -> bool:
    """Whether the email asks a question, or to be sent something: "I need the support for the bonus accrual" is about
    that, and is no workpaper itself."""
    return bool(open_question(own)) or any(_SEND_IT.search(part) for part in requests(own))


_ASKS_APPROVAL = when_used(
    r"\b(?:can|could|would|will)\s+you\s+(?:please\s+|kindly\s+)?(?:approve|sign\s+off|sign(?!\s*(?:in|up|out|into)\b))\b" + _REST + r"{0,160}\?", re.IGNORECASE
)


def asks_approval(own: str) -> bool:
    """ "Can you approve the Granite Supply invoice GS-6120 for $6,215.00?" """
    return bool(_ASKS_APPROVAL.search(_straight(unwrap(own))))


# "Thanks!" --------------------------------------------------------------------------------------------------------

REPLY_SUBJECT = when_used(r"^\s*(?:(?:\[[^\]\n]{1,30}\]|ext(?:ernal)?\s*:)\s*){0,2}(?:re|aw|sv|vs|antw|odp|rif|res)\s*:", re.IGNORECASE)
_THANKS = when_used(r"^\W*(?:thanks?|thank\s+you|thx|tks|cheers|many\s+thanks|best|regards)\b", re.IGNORECASE)
_HELLO = when_used(r"^\W*(?:(?:hi|hello|hey|dear)\b[^\n,.!?:;-]{0,30}|good\s+(?:morning|afternoon|evening)\b[^\n,.!?:;-]{0,20})[,.!:;-]*\s*", re.IGNORECASE)
_DONE_WORD = (
    r"(?:thanks|thank\s+you|thx|tks|ty|many\s+thanks|much\s+appreciated|(?:i\s+|we\s+)?(?:really\s+)?appreciate|got\s+(?:it|them|this)|(?:well\s+)?received|noted|understood|will\s+do|"
    r"(?:all\s+)?done|all\s+(?:set|good|clear)|completed?|finished|approved|posted|paid|sent|booked|entered|uploaded|signed|filed|fixed|cleared|resolved|confirmed|agreed|"
    r"perfect|great|excellent|wonderful|awesome|terrific|super|fantastic|brilliant|lovely|nice|(?:that\s+)?(?:sounds|looks)\s+(?:good|great|fine)|ok(?:ay)?|yes|yep|correct|"
    r"(?:that\s+)?works(?:\s+for\s+(?:me|us))?|(?:that's\s+)?fine\s+(?:by|with)\s+(?:me|us)|no\s+objections?|exactly|just\s+what\s+i|no\s+(?:problem|worries)|you're\s+welcome|my\s+pleasure|cheers)"
)
_ACKNOWLEDGES = when_used(r"^\W*(?!(?:" + _DONE_WORD + r")\b)(?:[a-z]+\s*[,:-]\s*)?" + _DONE_WORD + r"\b|^\W*" + _DONE_WORD + r"\b", re.IGNORECASE)
_NOTHING_ELSE = when_used(
    r"\b(?:nothing|no\s+(?:further|other|more)\s+\w+|no\s+action|no\s+need)\b[^.!?\n]{0,40}\b(?:need(?:ed)?|require[ds]?|from\s+you|do|reply)\b|\bno\s+need\s+to\s+\w+(?:\s+\w+)?|\bnot\s+a\s+problem\b|\bcan't\s+wait\b|"
    r"\blet\s+(?:me|us)\s+know\s+if\s+(?:you\s+(?:need|have|want)|anything|something|there)\b[^.!?\n]*",
    re.IGNORECASE,
)
# Words that carry news or a condition: such a reply is read as before.
_BUT = when_used(
    r"\b(?:but|however|although|though|except|only|unless|until|once|pending|provided|subject\s+to|as\s+long\s+as|instead|if|please|pls|kindly|go\s+ahead|need|needs|should|must|"
    r"not|no|never|n't|doesn't|didn't|isn't|can't|won't|don't|haven't|hasn't|wasn't|off|wrong|missing|short|differ\w*|issue|problem|error|still|waiting|hold|wait|declin\w+|reject\w+|"
    r"attached|enclosed|below|see|up\s+to|less|minus|due|forget|remember|make\s+sure|send\s+(?:me|us))\b",
    re.IGNORECASE,
)
_SIGNATURE_LINE = when_used(r"^(?:sent\s+from\s+my\b.*|get\s+outlook\s+for\b.*|[-\u2013\u2014_=*\s]+|[+()\d\s.xX-]{7,}|(?:[A-Z0-9&][\w.'&/-]*|\||,|and|of|the|-|\u2013|\u00b7)(?:[\s,|]+(?:[A-Z0-9&][\w.'&/-]*|\||and|of|the|&|-|\u2013|\u00b7)){0,7}[,.]?)$")


def ends_the_thread(subject: str, own: str) -> bool:
    """Whether a reply says no more than "Thanks!", "Got it", "Done" or "Approved.": the subject it answers is
    settled, and the email asks for nothing. Not one that adds a condition, a question or a new request."""
    if not REPLY_SUBJECT.match(subject or ""):
        return False
    lines = []
    for line in _straight(own).splitlines():
        line = _HELLO.sub("", line.strip()) if not lines else line.strip()
        if line and (re.match(r"\W*(?:" + _DONE_WORD + r")\b", line, re.IGNORECASE) or not _SIGNATURE_LINE.match(line)):
            lines.append(line)
    said = " ".join(lines)
    if not said or len(said.split()) > 30 or "?" in said or not _ACKNOWLEDGES.match(said):
        return False
    return not _BUT.search(_NOTHING_ELSE.sub(" ", said))


_THANKS_TITLE = when_used(r"^\W*(?:(?:many\s+|a\s+big\s+|big\s+)?thanks|thank\s+you|thx)\b(?!\s+for\s+your\s+(?:order|payment|purchase|business|remittance|interest|inquiry|request))[^\d?]{0,60}$", re.IGNORECASE)


def only_thanks(subject: str, own: str) -> bool:
    """Whether an email of its own is a thank-you and no more: "Thank you!!", "Dana, thanks for sorting out my mileage check
    so quick". Not one with a figure, a file or a request in it."""
    text = _straight(own)
    if not _THANKS_TITLE.match(_straight(subject)) or len(text.split()) > 90 or re.search(r"\d{3}|[$€£]|\battached\b|\benclosed\b", text):
        return False
    return not open_question(text) and not requests(text) and not still_owed(text)


# Paid already, or paid by itself ------------------------------------------------------------------------------------

_MONEY = r"(?:[A-Z]{0,3}\s?[$€£]\s?|(?:USD|EUR|GBP|CAD)\s?)?"
_NOT_ZERO = r"(?!0+(?:[.,]0+)?(?![\d.,]*[1-9]))\d[\d.,]*"
_CARD = r"(?:(?:credit|debit|company|corporate|business|payment)\s+)?(?:card|visa|master\s?card|amex|american\s+express|discover)\b"
_CHARGED = when_used(
    r"\b(?:charged|billed|debited)\b" + _REST + r"{0,40}?\bto\s+(?:(?:your|the|a)\s+)?(?:[\w.*-]+\s+){0,3}?" + _CARD + r"|"
    r"\b(?:charged|debited)\s+(?:your|the)\s+(?:[\w.*-]+\s+){0,2}?" + _CARD + r"|"
    r"\byour\s+(?:[\w.*-]+\s+){0,2}?" + _CARD + _REST + r"{0,40}?\b(?:was|were|has\s+been|will\s+be)\s+(?:successfully\s+|automatically\s+)?(?:charged|billed|debited)\b"
    + r"|"
    # A receipt's own line, "Automatically collected from card ending 4417", as a scan may run its words together.
    # Done already: not "will be collected from".
    r"(?:^\W*|\b(?:was|has\s+been)\s+)(?:(?:automatically|auto)[\s-]*)?(?:collected|charged|debited)\s*(?:from|to|on)\s*(?:(?:your|the)\s+)?(?:(?:credit|debit)\s+)?"
    r"(?:card|visa|master\s?card|amex)\s*(?:on\s+file\s*)?(?:ending\s*)?(?:in\s*)?[*x.#\s]*\d{4}(?!\d)",
    re.IGNORECASE,
)
_PAID_ALREADY = when_used(
    r"\bamount\s+paid\b[\s:|]*" + _MONEY + r"\s*" + _NOT_ZERO + r"|"
    r"\bprocessed\s+(?:your|the|a)\s+payment\b|\bpayment\s+(?:has\s+been\s+|was\s+|is\s+)?(?:successfully\s+)?(?:processed|successful|complete[d]?)\b|"
    r"\bpayment\s+method\b[\s:|-]*(?:visa|master\s?card|amex|american\s+express|discover)\b|\bpaid\s+in\s+full\b|\b(?:payment\s+)?status\b[\s:|]*paid\b|"
    r"\bpaid\s*:\s*" + _MONEY + r"\s*" + _NOT_ZERO + r"|\bpaid\s+(?:on\s+)?(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+\d",
    re.IGNORECASE,
)
# "I've sent $640 today which clears invoices 221 and 224", "We received $1,800 with no reference": money already moved.
_MONEY_MOVED = when_used(
    r"\b(?:i|we)(?:'ve|\s+have)?\s+(?:just\s+)?(?:sent|wired|transferred)\s+(?:you\s+)?\$\s?\d[\d,.]*[^.?!\n]{0,40}?\bwhich\s+(?:clears|covers|settles|pays)\b|"
    r"\bwe\s+(?:have\s+)?received\s+\$\s?\d[\d,.]*[^.?!\n]{0,60}?\bwith\s+no\s+reference\b|"
    r"\b(?:i|we)(?:'ve|\s+have)?\s+(?:just\s+)?(?:sent|wired|transferred|paid)\s+(?:you\s+)?(?:the\s+)?\$\s?\d[\d,.]*\s+for\s+(?:your\s+)?invoice\b|"
    # A client with a question about your own invoice: "we got invoice 1062 but it shows 14 hours".
    r"\bwe\s+(?:got|received)\s+(?:your\s+)?invoice\s+#?[a-z]{0,6}-?\d[\w-]*\s+but\s+it\b", re.IGNORECASE)
_RECEIPT = when_used(r"\breceipt\s+(?:from|for|number|no\b|#)|\b(?:your|payment|sales|order|purchase|e-?)[\s-]?receipt\b", re.IGNORECASE)
# "Rental Invoice 4409 - PAID", "Invoice 9012 [PAID]": stamped on its title.
_STAMPED_PAID = when_used(r"(?:[\u2013\u2014:(\[]|\s-)\s*paid\s*[\])!.]*\s*$|^\W*paid\s*[:\u2013\u2014-]", re.IGNORECASE)
_NOT_A_BILL = when_used(r"\bthis\s+is\s+not\s+(?:a|an)\s+(?:bill|invoice)\b|\bnot\s+a\s+bill\b|\bdo\s+not\s+(?:send\s+)?pay(?:ment)?\b[^.\n]{0,20}\bthis\s+(?:receipt|statement|notice)\b", re.IGNORECASE)
_ZERO_DUE = when_used(
    r"\b(?:amount|balance|total)\s+(?:now\s+|still\s+)?(?:due|owing|outstanding|payable|remaining)\b[\s:|]*" + _MONEY + r"\s*0+(?:[.,]0+)?(?![\d.,]*\d)|"
    r"\b(?:remaining|account)\s+balance\b[\s:|]*" + _MONEY + r"\s*0+(?:[.,]0+)?(?![\d.,]*\d)|\bnothing\s+(?:is\s+)?(?:past\s+)?due\b|\bno\s+(?:amount|balance|payment)\s+(?:is\s+)?(?:now\s+)?due\b",
    re.IGNORECASE,
)
_OWED = when_used(
    r"\b(?:amount|balance|total|payment)\s+(?:now\s+|still\s+)?(?:due|payable|owing|outstanding)\b|\bdue\s+(?:date|on|by|upon|in\b|\d|jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)|"
    r"\b(?:past|over)\s?due\b|\bplease\s+(?:pay|remit)\b|\bpay\s+(?:this\s+invoice|now|by|online|within)\b|\bremit\s+(?:to|payment)\b|\bremaining\s+balance\b",
    re.IGNORECASE,
)
_NET_TERMS = when_used(r"\bnet[\s-]*(?:7|10|14|15|20|21|25|28|30|35|40|45|50|60|75|90|120)\b", re.IGNORECASE)
_A_CONDITION = when_used(r"\b(?:if|unless|fee|fees|surcharge|late|interest|may\s+be)\b", re.IGNORECASE)


# A payment for something else than this invoice: "your prior balance was paid in full", "your deposit was paid", "we charged
# your card for November; December is open".
_ANOTHER_PAYMENT = when_used(r"\b(?:prior|previous|last|earlier|deposit|retainer|down\s+payment|first\s+(?:half|payment|instal+ment)|open|remaining|rest|once|when|next)\b", re.IGNORECASE)


def _says(pattern: re.Pattern[str], text: str) -> bool:
    """``pattern`` in a sentence about this payment that sets no condition ("a 3% fee will be charged to your card if ...")."""
    return any(pattern.search(part) and not _A_CONDITION.search(part) and not _ANOTHER_PAYMENT.search(part) for part in sentences(_straight(text)))


def still_owed(text: str) -> bool:
    """Whether a bill's words ask for money: an amount or a day it is due, less a balance of 0.00."""
    return bool(_OWED.search(_ZERO_DUE.sub(" ", text or "")))


# "We have collected £612.40 by direct debit", "£612.40 has been taken by direct debit": gone from the bank already. Not
# "will be collected", and not when part of it is still to be paid some other way.
_TAKEN_SUM = r"(?:[$€£]|(?:USD|EUR|GBP|CAD)\s?)\s?" + _NOT_ZERO
_BY_DEBIT = r"(?:by|via|through)\s+direct\s+debit\b"
_COLLECTED = when_used(
    r"\bwe(?:'ve|\s+have)?\s+(?:now\s+|today\s+|successfully\s+)?(?:collected|taken|debited)\s+" + _TAKEN_SUM + _REST + r"{0,30}?\b" + _BY_DEBIT + r"|"
    + _TAKEN_SUM + r"\s+(?:has\s+been|was)\s+(?:successfully\s+)?(?:collected|taken|debited)\s+(?:from\s+your\s+(?:bank\s+)?account\s+)?" + _BY_DEBIT + r"|"
    r"\bdirect\s+debit\s+(?:payment\s+)?(?:of|for)\s+" + _TAKEN_SUM + r"\s+(?:has\s+been|was)\s+(?:successfully\s+)?(?:collected|taken)\b",
    re.IGNORECASE,
)
_SOME_LEFT = when_used(r"\b(?:balance|remainder|remaining|outstanding|arrears|shortfall|unpaid|returned|failed|rejected|bounced|unsuccessful|due|to\s+pay|still\s+owe\w*|bank\s+transfer|bacs|cheque|not\s+(?:been\s+)?collected)\b", re.IGNORECASE)


# A stamp on a line of its own: "*** PAID IN FULL ***", "Paid by VISA ending 4411", "Paid by check #1042".
# The whole line, so "to be paid in full by ...", "PAID IN FULL?" and a blank "Paid by: ____" are not one.
_STAMP = when_used(
    r"[\s*=|<>~-]{0,20}paid(?:\s+in\s+full)?(?P<how>\s+(?:by|with|via)\s+(?:visa|master\s?card|amex|american\s+express|discover|(?:(?:credit|debit)\s+)?card|check|cheque|ach|eft|wire(?:\s+transfer)?|cash))?"
    r"(?:\s+ending(?:\s+in)?)?(?:\s*(?:\#|no\.|[*x]{2,})?\s*\d{3,8}(?![\d/.,]))?(?P<sum>\s*[:-]?\s*\$\s?\d[\d,]*\.\d\d|\s+\d[\d,]*\.\d\d)?"
    r"(?:\s*[,-]?\s*(?:on\s+)?(?:\d{1,2}[/-]\d{1,2}[/-]\d{2,4}|(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+\d{1,2}(?:,?\s+\d{4})?))?"
    r"(?:\s*[,.!-]*\s*thank\s+you)?[\s*=|<>~.!-]{0,20}", re.IGNORECASE)
_TOTAL_PRINTED = when_used(r"\b(?P<name>total|amount\s+due|balance(?:\s+due)?)\b[^\n]*?(?P<sum>\d[\d,]*\.\d\d)[ \t|]*$", re.IGNORECASE)
_PART_OF_IT = when_used(r"\b(?:deposit|down[\s-]?payment|retainer|previous|prior|partial\w*|last\s+(?:invoice|month))\b", re.IGNORECASE)


# The one word, in capitals, on a line of its own, with or without its day: "*** PAID ***", "PAID 12/15/2026".
_BARE_STAMP = when_used(r"[\s*=<>~-]{0,20}PAID(?:\s*[,-]?\s*(?:(?:on|ON)\s+)?\d{1,2}[/-]\d{1,2}[/-]\d{2,4})?[\s*=<>~.!-]{0,20}")
# What a column is headed: with one over or under it, "PAID" is a heading or a status of a list, and no stamp.
_HEADS_A_COLUMN = when_used(r"(?:status|date|paid|unpaid|open|amount|invoice(?:\s*(?:no\.?|#|number))?|description|balance|due(?:\s+date)?|qty|reference|ref\.?|method|type|terms)\s*:?", re.IGNORECASE)
# A sentence that runs on to the next line: "please ensure this is / PAID".
_RUNS_ON = when_used(r"\b(?:is|are|be|been|being|was|as|not|un|marked|mark|get|gets|it|this|to|if|when|once|until|and|or|the|of|has|have|yet)$", re.IGNORECASE)


_A_STATEMENT = when_used(r"(?:[a-z]+\s+)?statement(?:\s+of\s+account)?", re.IGNORECASE)


# "Paid by check" or "Paid with credit card" with nothing more, not in capitals: a stamp, or a printed choice of how to pay.
_MAY_BE_A_CHOICE = when_used(r"[\s*=|<>~-]{0,20}(?-i:[Pp]aid)\s+(?i:(?:by|with|via)\s+(?:check|cheque|cash|(?:(?:credit|debit)\s+)?card))[\s.]*")


def stamp_line(text: str) -> tuple[str, bool]:
    """The line of a bill that says it is paid, and whether it may only be a choice of how to pay; ("", False) for none."""
    lines = [line for line in (line.strip() for line in (text or "")[:60_000].split("\n")) if line and len(line) <= 200]
    a_list = any(_A_STATEMENT.fullmatch(line) for line in lines)
    totals: list[float] = []
    due: list[float] = []
    stamp = None
    said = ""
    for n, line in enumerate(lines):
        if total := _TOTAL_PRINTED.search(line):
            figure = float(total.group("sum").replace(",", ""))
            totals.append(figure)
            if total.group("name").lower() != "total":
                due.append(figure)
            continue
        if stamp is not None or "paid" not in line.lower():
            continue
        before = lines[n - 1] if n else ""
        after = lines[n + 1] if n + 1 < len(lines) else ""
        bare = _BARE_STAMP.fullmatch(line)
        found = _STAMP.fullmatch(line)
        if not bare and not (found and (found.group("how") or "in full" in " ".join(line.lower().split()))):
            continue
        if _PART_OF_IT.search(before) or before.endswith(":"):
            continue
        if bare or not totals:  # where a heading or one of several choices could stand
            if a_list or _HEADS_A_COLUMN.fullmatch(before) or _HEADS_A_COLUMN.fullmatch(after):
                continue
            if _RUNS_ON.search(before) or after[:1].islower() or _STAMP.fullmatch(before) or _STAMP.fullmatch(after):
                continue
        stamp, said = bare or found, line
    if stamp is None or not totals:
        return "", False
    whole = max(totals)
    paid = stamp.groupdict().get("sum")
    if paid and float(re.sub(r"[^\d.]", "", paid.lstrip(" :-"))) != whole:
        return "", False
    if any(figure < whole for figure in due):  # a balance of 0.00 is read elsewhere: "It says nothing is due"
        return "", False
    return said.strip(" *=|<>~-"), _MAY_BE_A_CHOICE.fullmatch(said) is not None


def stamped_paid(text: str) -> bool:
    """Whether a bill is stamped as paid: "PAID", "PAID IN FULL", or "Paid by" a card, check or bank payment, on a line
    of its own under the total or over it (a stamp is often read before what it is stamped across). Not when a balance
    other than the whole is printed, or the line above is about a deposit or an earlier bill. A statement's "PAID" is
    one of its rows', and counts only as a stamp under its total that says how it was paid. Nor when several invoices are
    written out and it stands under some of them alone."""
    from controller_inbox import bills_in_blocks

    said, unsure = stamp_line(text)
    return bool(said) and not unsure and not bills_in_blocks.paid_alone(text)


def may_be_paid(text: str) -> str:
    """The line of a bill that may say it is paid, or may be how to pay it ("Paid by check"); else ""."""
    said, unsure = stamp_line(text)
    return said if unsure else ""


def money_moved(own: str) -> bool:
    """Whether the words tell of money that has been sent or has come in, with nothing left to pay."""
    return _says(_MONEY_MOVED, own) and not still_owed(own)


def paid_already(head: str, text: str) -> bool:
    """Whether a message or a file is a receipt: a card was charged, or the payment went through, and nothing says an
    amount is still due. ``head`` is its subject or title, where "receipt" says what it is."""
    if stamped_paid(text):
        return True
    text = f"{head}\n{text}"
    if _NOT_A_BILL.search(text) and not re.search(r"\bstatement\b", text, re.IGNORECASE):
        return True
    if still_owed(text) or (_NET_TERMS.search(text) and not _ZERO_DUE.search(text)):
        return False
    titled = any(_RECEIPT.search(line) and not _ANOTHER_PAYMENT.search(line) and not re.search(r"\battached|\bwill\b", line, re.IGNORECASE) for line in (head or "").splitlines())
    titled = titled or any(_STAMPED_PAID.search(line) for line in (head or "").splitlines())
    return titled or _says(_CHARGED, text) or _says(_PAID_ALREADY, text) or (_says(_COLLECTED, text) and not _SOME_LEFT.search(text))


_AUTO_PAY = r"auto(?:matic)?[\s-]?(?:pay(?:ments?)?|debit|draft)"
_PAYS_ITSELF = when_used(
    # Said as a fact ("This account is on autopay", "You're on AutoPay"), not "once you are on" or "whether your account is on".
    r"(?:^\W*|[.;:!,]\s*|\b(?:because|since|as|note\s+that)\s+)(?:(?:this|your|the|our)\s+(?:account|bill)\s+is|you\s+are|you're|we\s+are|we're)\s+(?:already\s+|currently\s+)?on\s+" + _AUTO_PAY + r"\b(?!\s+(?:hold|pause))|"
    r"\benrolled\s+in\s+(?:our\s+|the\s+)?" + _AUTO_PAY + r"\b|\b" + _AUTO_PAY + r"\s*:?\s+(?:date|amount|is\s+(?:on|active|set|scheduled)|scheduled|will)\b|"
    r"\bautomatically\s+(?:be\s+)?(?:deducted|debited|withdrawn|drafted|paid)\b|\b(?:deducted|debited|withdrawn|drafted|paid)\s+automatically\b|"
    r"\b(?:scheduled|set\s+up)\s+(?:for|on)\s+" + _AUTO_PAY + r"\b|\bpaid\s+(?:by|through|via|with)\s+" + _AUTO_PAY + r"\b|\b" + _AUTO_PAY + r"\s*(?::|is)\s*(?:on|enabled|active)\b|"
    # "The card ending 4406 will be charged $89.00 on September 25."
    r"\b(?:card|visa|mastercard|amex)\s+(?:on\s+file|(?:ending\s+)?(?:in\s+|with\s+)?[*x.]*\d{4})\s+will\s+be\s+(?:charged|billed)\b(?!\s+(?:only|if|unless)\b)",
    re.IGNORECASE,
)
# A UK Direct Debit notice: "will be collected by Direct Debit", "we will take £88.40 from your account by Direct Debit",
# "payable in 10 monthly instalments of £960.00 by Direct Debit". Not of a numbered invoice, which is still to be entered.
_BY_DIRECT_DEBIT = when_used(
    r"\bwill\s+be\s+(?:collected|taken|debited|paid)\b(?:[^.;]|\.(?=\d)){0,60}?\b(?:by|via)\s+direct\s+debit\b|"
    r"\b(?:we\s+will|we'll)\s+(?:collect|take|debit)\b(?:[^.;]|\.(?=\d)){0,80}?\b(?:by|via)\s+direct\s+debit\b|"
    r"\binstal+ments?\b(?:[^.;]|\.(?=\d)){0,60}?\bby\s+direct\s+debit\b",
    re.IGNORECASE,
)
# Said anywhere in such a notice, it is yours after all: it bounced, or something is wanted of you first.
_DEBIT_TROUBLE = when_used(r"\b(?:failed|unpaid|unsuccessful|rejected|declined|bounced|(?:was|been)\s+returned|could\s+not|couldn't|unable\s+to)\b|\bplease\s+(?:check|confirm|update|sign|return|approve|complete|provide|send|pay)\b", re.IGNORECASE)
_NOT_ENROLLED = when_used(r"\bnot\s+(?:\w+\s+)?enrolled\b|\bto\s+(?:be\s+)?enroll|\benroll\s+(?:in|now|today)\b|\bsign\s+up\b|\bset\s+up\b|\bsave\b|\bavoid\b|\bswitch\b|\b(?:cancel\w*|ends|ended|failed|declined|starts?|begins?)\b|\bnext\s+(?:bill|statement)\b", re.IGNORECASE)


_CHARGE_FAILED = when_used(
    r"\b(?:charge|payment|card|autopay|debit|renewal)\b" + _REST + r"{0,60}?\b(?:declined|failed|unsuccessful|didn't\s+go\s+through|did\s+not\s+go\s+through|not\s+be\s+processed)\b|\b(?:couldn't|could\s+not|unable\s+to|weren't\s+able\s+to)\s+(?:charge|process|collect)\b", re.IGNORECASE
)


def charge_failed(subject: str, own: str) -> bool:
    """Whether a card was declined for a sum, which is still owed then: "we tried to charge $149.00 and it was declined"."""
    text = _straight(unwrap(own))
    return bool(_A_SUM.search(text)) and any(_CHARGE_FAILED.search(part) and not _A_CONDITION.search(part) and not _ASKS.search(part) for part in sentences(f"{_straight(subject)}\n{text}"))


def pays_itself(own: str) -> bool:
    """Whether a bill's notice says it is paid without anyone doing it: AutoPay is on, or the bank account is debited.
    Not an offer to sign up for it, nor a payment that failed."""
    text = _straight(own)
    parts = sentences(text)
    mine = bool(re.search(r"(?i)\binvoice\b", text)) or any(_DEBIT_TROUBLE.search(part) and not _A_CONDITION.search(part) for part in parts)
    return any(
        (_PAYS_ITSELF.search(part) or (not mine and _BY_DIRECT_DEBIT.search(part))) and not _A_CONDITION.search(part) and not _NOT_ENROLLED.search(part) for part in parts
    )


# Bills that never say "invoice" --------------------------------------------------------------------------------------

# "Total due $14,375.00", "Balance due: $480.00": a bill, whether or not it says "invoice".
SUM_DUE = when_used(
    r"\b(?:total|balance|payment|rent)\s+(?:amount\s+|payment\s+)?(?:now\s+)?due\b(?:\s+(?:is|of|this\s+month|now))?[\s:|-]*(?:\([A-Z]{3}\)\s*)?"
    r"(?:[A-Z]{0,3}[$€£]\s?|(?:USD|EUR|GBP|CAD)\s?)" + _NOT_ZERO + r"|"  # "$14,375.00"
    # "Your bill of $310.22 is due January 9.", "Your lease payment of $1,450.00 is due January 1."
    r"\b(?:your|our|the|this)\s+(?:[\w-]+\s+){0,3}(?:bill|payment|rent|premium|instal+ment)\b" + _REST + r"{0,40}?[$€£]\s?" + _NOT_ZERO + _REST
    + r"{0,30}?\b(?:(?:is|falls)\s+(?:now\s+)?(?:due|payable)|(?:must|should|needs\s+to|has\s+to)\s+be\s+paid|payable\s+by)\b|"
    r"\byou\s+owe\s+(?:us|me)\s+(?:a\s+total\s+of\s+)?[$€£]\s?" + _NOT_ZERO + r"|\bbill\s*(?:no\.?|number|\#)\s*:?\s*[a-z]{0,4}-?\d",
    re.IGNORECASE,
)


_PAY_US = when_used(
    r"\b(?:please|kindly)\s+(?:pay|remit)\s+(?:us\s+|me\s+)?(?:the\s+(?:sum|amount|total)\s+of\s+)?[$€£]\s?\d|\b(?:please|kindly)\s+(?:send|mail|make|drop\s+off)\s+(?:(?:us|me|out)\s+)?(?:a|the|your)\s+(?:check|cheque|payment)\b|"
    r"\b(?:checks?|cheques?|payment)\s+(?:is\s+|are\s+)?payable\s+to\b|\bmake\s+(?:the\s+|your\s+)?(?:checks?|cheques?)\s+(?:out\s+)?(?:payable\s+)?to\b|\bpayable\s+by\b|"
    r"\byou\s+can\s+(?:venmo|zelle|pay|mail\s+(?:a|the|your)\s+(?:check|cheque))\b",
    re.IGNORECASE,
)
_A_SUM = when_used(r"[$€£]\s?" + _NOT_ZERO)


# "Pay this amount: $418.20", "Total to pay $418.20", "Rechnungsbetrag EUR 1.234,00", "Net à payer : 1 234,00 €": the sum a bill asks for by a
# name that no quote or order uses, so it is a bill though it never says "invoice".
_IN_MONEY = r"(?:(?:[A-Z]{0,3}[$€£]|(?<![A-Z])(?:USD|EUR|GBP|CAD|CHF))\s?" + _NOT_ZERO + r"|(?!0+[.,]0+(?!\d))\d{1,3}(?:[., \u00a0\u202f]?\d{3}){0,4}(?:[.,]\d\d)?\s?(?:€|(?:EUR|CHF|USD|GBP|CAD)\b))"
# Paid already, taken by itself, or on a paper of another kind: a receipt, a payslip, an offer, an order. In English these are
# told by their own rules. Read with and without its accents ("Payé le 3 septembre"); "noch nicht bezahlt" and "muss bezahlt werden" say the opposite.
_NOT_TO_PAY = (
    r"(?<!nicht )\bbezahlt\b(?! werden)|\b(?:beglichen|abgebucht|eingezogen|lastschrift|quittung|kassenbon|(?:lohn|gehalts|entgelt)abrechnung|angebot|(?:bestell|auftrags)best[äa]e?tigung)\b|"
    r"(?<!non )(?<!pas )(?<![êe]tre )\b(?:(?:pay|r[ée]gl|acquitt|pr[ée]lev)[ée]s?|(?:r[ée]gl|acquitt|pr[ée]lev)[ée]es?|pay[ée]es?\s+(?:le|par))\b(?!\s+avant)|\b(?:pr[ée]l[èe]vement|re[çc]u|devis|bulletin\s+de\s+paie)\b|"
    r"(?<!no )(?<!ser )\b(?:pagad[oa]|cobrad[oa])\b|\b(?:domiciliad[oa]|recibo|presupuesto|n[óo]mina)\b|(?<!non )(?<!essere )\bpagat[oa]\b|\b(?:ricevuta|preventivo|busta\s+paga)\b|(?<!niet )\bbetaald\b(?! worden)|\b(?:offerte|loonstrook|kassabon)\b|"
    r"(?:^|\n)[ \t]*(?:your[ \t]+|sales[ \t]+|cash[ \t]+)?receipt\b(?![ \t]+of\b)|"
    # What is bought or worked for, and not billed: a shop's basket, an order form, a timesheet, an order paid by card.
    r"\b(?:your|shopping)\s+(?:cart|basket|checkout)\b|\bcheck\s?out\s+now\b|(?:^|\n)[ \t]*(?:(?:weekly|signed)[ \t]+)?(?:order\s+form|time\s?sheet)\b|"
    r"\b(?:vielen\s+)?dank\s+f[\u00fcu]e?r\s+(?:ihre|deine)\s+bestellung\b|\bzahlungsart\s*:\s*(?:kreditkarte|paypal)|\bgracias\s+por\s+(?:su|tu)\s+(?:pedido|compra)\b|\bpago\s+con\s+tarjeta\b"
)
SUM_TO_PAY = when_used(
    r"\A(?![\s\S]{0,12000}?(?:" + _NOT_TO_PAY + r"))[\s\S]{0,12000}?"
    r"\b(?:pay\s+this\s+amount|(?:total|amount|sum)\s+to\s+pay|rechnungsbetrag|zahlbetrag|zu\s+zahlen(?:der\s+(?:gesamt)?betrag)?|(?:montant|net|total|somme|solde)\s+(?:ttc\s+)?[àa]\s+payer|"
    r"(?:total|importe|saldo)\s+a\s+pagar|(?:totale|importo)\s+da\s+pagare|(?:totaal\s+)?te\s+(?:betalen|voldoen))(?:\s+(?:is|von))?[\s:|=-]{0,20}" + _IN_MONEY + r"(?![\d.,]{0,20}\s?\?)",
    re.IGNORECASE,
)


def asks_to_be_paid(own: str) -> bool:
    """Whether someone names a sum and asks for the check: "Your total for December comes to $540. Please send a check"."""
    return bool(_PAY_US.search(_straight(own)) and _A_SUM.search(own))


# Quotes ---------------------------------------------------------------------------------------------------------------

_QUOTE_WORD = r"(?:quote|quotation|estimate|proposal|pro[\s-]?forma)"
_QUOTE = when_used(r"(?<!\bq[1-4] )(?<!\btax )(?<!\bfederal )(?<!\bstate )(?<!\bquarterly )\b" + _QUOTE_WORD + r"\b(?!\s+of\s+the\b)", re.IGNORECASE)
_PRO_FORMA = when_used(r"\bpro[\s-]?forma\s+(?:invoice|bill)\b", re.IGNORECASE)
_HEADS_A_BILL = when_used(r"\binvoices?\b(?!\s+to\b)|\bbill\b(?!\s+to\b)|\bstatement\b(?!\s+of\s+work)|\breceipt\b|\bpurchase\s+order\b|\bcredit\s+(?:memo|note)\b", re.IGNORECASE)
_NUMBERS_AN_INVOICE = when_used(r"\binvoice\s*(?:no\b|number|num\b|#|date|id\b)|\binvoice\s+[a-z]{0,5}[-/]?\d", re.IGNORECASE)
_WANTS_A_QUOTE = when_used(
    r"\brf[qp]\b|\brequest\w*\s+(?:for\s+)?(?:a\s+|an\s+|your\s+)?" + _QUOTE_WORD + r"|\b(?:need|want|like|get|give|send|provide)\s+(?:(?:me|us)\s+)?(?:a|an|your)\s+(?:\w+\s+)?" + _QUOTE_WORD, re.IGNORECASE
)
_BRINGS_A_QUOTE = when_used(
    r"\b(?:here(?:'s|\s+is|\s+are)|attached\s+(?:is|are)|enclosed\s+is|please\s+(?:find|see|review)|(?:have\s+)?attached|sending(?:\s+you)?)\b[^.\n]{0,40}\b" + _QUOTE_WORD + r"s?\b|"
    r"\b" + _QUOTE_WORD + r"s?\s+(?:is\s+|are\s+)?(?:attached|enclosed|below)\b",
    re.IGNORECASE,
)


def _titled_a_quote(head: str) -> bool:
    head = re.sub(r"[_]+|(?<=\w)[-.](?=\D)", " ", head or "")
    head = _PRO_FORMA.sub("pro forma", head)
    return bool(_QUOTE.search(head)) and not _HEADS_A_BILL.search(head)


def is_a_quote(name: str, text: str) -> bool:
    """Whether a file is a quote, an estimate, a proposal or a pro forma: its name or its heading says so, and no
    invoice number stands in it."""
    if _PRO_FORMA.search(f"{name}\n{(text or '')[:200]}"):
        return not still_owed(text)
    return _titled_a_quote(f"{name}\n{(text or '')[:200]}") and not _NUMBERS_AN_INVOICE.search(text or "")


def brings_a_quote(subject: str, own: str) -> bool:
    """Whether an email brings a quote to decide on, going by its subject ("Quote Q-3391 - pallet racking") or its words
    ("here's the quote for the guard rail"). Not one that asks for a quote, nor an invoice that names one."""
    own = _straight(own)
    if REPLY_SUBJECT.match(subject or "") and not _BRINGS_A_QUOTE.search(own):
        return False
    if _WANTS_A_QUOTE.search(f"{subject}\n{own}") or _NUMBERS_AN_INVOICE.search(f"{subject}\n{own}") and not _PRO_FORMA.search(f"{subject}\n{own}"):
        return False
    if _PRO_FORMA.search(f"{subject}\n{own}") and still_owed(own):
        return False
    if _BRINGS_A_QUOTE.search(own):
        return not _HEADS_A_BILL.search(_PRO_FORMA.sub("pro forma", subject or ""))
    return _titled_a_quote(subject) and not re.search(r"\b(?:the|our|your|my|an?)\s+(?:final\s+)?invoice\s+(?:is|attached|enclosed|below)|\binvoice\s+(?:attached|enclosed)\b", own, re.IGNORECASE)


def quote_word(subject: str) -> str:
    """What the subject calls the quote ("estimate"), or "quote"."""
    found = _QUOTE.search(subject or "")
    return found.group(0).lower() if found else "quote"


_NUMBERED = when_used(r"\binvoice\s*(?:(?:no|number|num)\b\.?|#)?\s*[:#]?\s*[a-z]{0,5}[-/]?\d", re.IGNORECASE)
_WHEN_DUE = when_used(r"\b(?:is|are|falls)\s+(?:now\s+)?due\b|\bdue\s+(?:date|on|by|upon|\d|jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)", re.IGNORECASE)
_LATE = when_used(r"\b(?:past\s+due|overdue|late|unpaid|outstanding|open|still)\b|\bwas\s+due\b", re.IGNORECASE)


def invoice_numbers(own: str) -> list[str]:
    """The invoice numbers an email names."""
    return re.findall(r"\binvoice\s*(?:(?:no|number|num)\b\.?|#)?\s*[:#]?\s*((?=[\w-]*\d)[a-z0-9][\w-]*)", own or "", re.IGNORECASE)


def states_a_bill(own: str) -> bool:
    """Whether the email gives an invoice's number, its amount and when it is due: that is a bill to pay, whatever else
    is said beside it ("your invoice was approved by Tomas", "let us know when the payment is sent")."""
    return bool(_NUMBERED.search(own) and _A_SUM.search(own) and _WHEN_DUE.search(own))


# An invoice that is ours, or one paid already ---------------------------------------------------------------------------

_YOUR_INVOICE = r"(?:(?:your|the|this|these|those)\s+)?(?:[\w#.-]+\s+){0,2}?(?:invoices?|bill)\b"
_WE_PAY = (
    r"\b(?:we|i)(?:'ll|'re|'ve)?\s+(?:(?:will|are|am|have|can|cannot|can't|could|would|plan|plan\s+to|intend|now|only|just|not|be|shall|like|happy|able|about|going|ready|prepared|to)\s+){0,5}"
    r"(?:pay|paying|paid|settle|settling|settled|process(?:ing|ed)?|releas(?:e|ing)|issu(?:e|ing)|remit(?:ting)?|schedul(?:e|ed|ing)|approv(?:e|ed|ing)|short[\s-]?pay(?:ing)?|short[\s-]?paid)\b"
)
_CUSTOMER_PAYS = when_used(
    r"\bwe(?:'ll|'re|\s+will|\s+are)?\s+(?:be\s+|going\s+to\s+|planning\s+to\s+)?(?:pay|paying)\s+(?:the\s+|this\s+)?invoices?\b|"
    r"\binvoices?\b" + _REST + r"{0,40}?\b(?:is|was|are|were)\s+(?:on\s+hold|held|blocked|stuck|rejected)\s+(?:in|by)\s+our\b|" +
    _WE_PAY + _REST + r"{0,30}?\byour\s+(?:[\w#.-]+\s+){0,2}?invoices?\b|"
    r"\b(?:issue|release|process|make|send)\s+(?:the\s+|a\s+|any\s+)?payments?\s+(?:on|for|of|against|to)\s+(?:your|you)\b|\b(?:can't|cannot|can\s+not|unable\s+to)\s+(?:release|issue|process|make)\s+(?:the\s+)?payment\b|"
    r"\byour\s+(?:[\w#.-]+\s+){0,2}?invoices?\b" + _REST + r"{0,60}?\b(?:is|are|was|were|has\s+been|have\s+been)\s+(?:now\s+|partially\s+)?"
    r"(?:disputed|rejected|returned|placed\s+on\s+hold|on\s+hold|short[\s-]?paid|approved(?:\s+for\s+payment)?|scheduled\s+(?:for\s+payment|to\s+be\s+paid))\b",
    re.IGNORECASE,
)
_CUSTOMER_DISPUTES = when_used(
    r"\bwe(?:'re|\s+are|\s+have\s+to|\s+must|\s+would\s+like\s+to|\s+need\s+to|\s+hereby)?\s+(?:formally\s+)?(?:disput(?:e|ing)|reject(?:ing)?|return(?:ing)?|contest(?:ing)?)\s+" + _YOUR_INVOICE + r"|"
    r"\bwe(?:'ll|'re|'ve|\s+will|\s+are|\s+have|\s+be|\s+will\s+be)?\s+(?:be\s+)?short[\s-]?(?:pay\w*|paid)\b|"
    r"\bwe(?:'ll|'re|\s+will|\s+are)?\s+(?:be\s+)?(?:hold|withhold)(?:ing)?\s+(?:the\s+|your\s+)?payment\b|"
    r"\b(?:you|you've|you\s+have)\s+(?:over)?(?:billed|charged|invoiced)\s+us\b|\byou\s+(?:billed|charged|invoiced)\s+(?:\w+\s+){0,2}?(?:for|at)\b" + _REST + r"{0,60}?\bbut\s+(?:we|our)\b|"
    r"\byou(?:'ve|\s+have)?\s+(?:billed|charged|invoiced)\s+(?:for\s+)?[$\d]|"
    r"\byour\s+(?:[\w#.-]+\s+){0,2}?invoices?\s+(?:[\w#.-]+\s+){0,2}?(?:shows?|says?|lists?|has|have|does(?:n't|\s+not)\s+match|is\s+(?:wrong|incorrect|missing))\b" + _REST
    + r"{0,60}?(?:\bour\s+(?:po|p\.o\.|purchase\s+order|order|records?|receiv\w+|contract|logs?|tickets?|time\s?sheets?|counts?|agreement)\b|\bwrong\b|\bincorrect\b|\bmissing\b|\bmatch\b)",
    re.IGNORECASE,
)
_CUSTOMER_WANTS_IT = when_used(
    r"\b(?:send|provide|issue|e-?mail|need|require)\s+(?:(?:us|me)\s+)?(?:with\s+)?(?:a|an)\s+(?:corrected|revised|amended|updated)\s+invoice\b|"
    r"\b(?:do\s+you\s+have|send|provide|need|share|forward)\s+(?:(?:us|me)\s+)?(?:with\s+)?(?:a\s+|the\s+)?(?:signed\s+)?(?:proof\s+of\s+delivery|pod)\b|"
    r"\bwe\s+(?:don't|do\s+not|can't|cannot)\s+(?:seem|appear)\s+to\s+(?:have|find)\s+(?:a\s+copy\s+of\s+)?(?:your\s+|the\s+)?(?:[\w#.-]+\s+){0,2}?invoices?\b|"
    r"\b(?:please|kindly|(?:can|could|would|will)\s+you)\s+(?:please\s+)?re-?send\s+(?:(?:us|me)\s+)?(?:the\s+|that\s+|this\s+)?(?:[\w#.-]+\s+){0,2}?invoices?\b|"
    r"\b(?:please|kindly|(?:can|could|would|will)\s+you)\s+(?:please\s+)?(?:re-?send|send|provide|forward|e-?mail|share|get)\s+(?:(?:us|me|over|again|along)\s+)*"
    r"(?:(?:a|an|the|another|new|clean|pdf|signed)\s+)*(?:cop(?:y|ies)\s+of\s+(?:your\s+|the\s+|this\s+)?(?:[\w#.-]+\s+){0,2}?invoices?|your\s+(?:[\w#.-]+\s+){0,2}?invoices?)\b|"
    r"\bwe\s+(?:(?:still|do|have)\s+)?(?:need|require|don't\s+have|do\s+not\s+have|never\s+received|didn't\s+receive|haven't\s+received|have\s+not\s+received|are\s+missing|can't\s+find|cannot\s+find)\s+"
    r"(?:a\s+copy\s+of\s+)?your\s+(?:[\w#.-]+\s+){0,2}?invoices?\b|"
    r"\b(?:send|provide|give|confirm|share)\s+(?:us\s+|me\s+)?(?:with\s+)?your\s+(?:bank(?:ing)?|ach|wire|remittance|remit|payment)\s+(?:account\s+)?(?:details|information|info|instructions)\b",
    re.IGNORECASE,
)
_PAID_TWICE = when_used(
    r"\b(?:we|i)(?:'ve|\s+have)?\s+(?:just\s+)?(?:received|got|have|show|see)\s+(?:two|2|duplicate|double|a\s+duplicate|a\s+second|an?\s+extra|an?\s+over)\s*-?\s*payments?\b|"
    r"\b(?:invoice\s+)?(?:was|were|has\s+been|been|got)\s+paid\s+twice\b|\byou(?:'ve|\s+have)?\s+(?:over\s?paid|paid\s+(?:[\w#.-]+\s+){0,4}?twice)\b",
    re.IGNORECASE,
)


# "Everett viewed your invoice 2026-092": what a billing service tells who sent it.
_OURS_WAS_SEEN = when_used(r"(?<!you )(?<!you've )(?<!you have )\b(?:viewed|opened)\s+your\s+invoice\b", re.IGNORECASE)


def about_our_invoice(subject: str, own: str) -> bool:
    """Whether the email writes about an invoice there is nothing to pay on: a customer about one of ours (they pay it,
    dispute it, want a copy or our bank details), or a vendor who was paid twice. A vendor's "your invoice is
    attached", "if you dispute this invoice" and "please pay your invoice" stay what they are."""
    text = _straight(unwrap(own))
    if not re.search(r"\binvoices?\b", f"{subject}\n{text}", re.IGNORECASE) and not _CUSTOMER_DISPUTES.search(text):
        return False
    patterns = ((_CUSTOMER_PAYS,) if not states_a_bill(text) else ()) + (_CUSTOMER_DISPUTES, _CUSTOMER_WANTS_IT, _PAID_TWICE, _OURS_WAS_SEEN)
    return any(
        pattern.search(part) and not re.search(r"\b(?:if|unless|when)\s+you\b", part, re.IGNORECASE)
        for part in sentences(f"{_straight(subject)}\n{text}")
        for pattern in patterns
    )


def disputes_our_invoice(subject: str, own: str) -> bool:
    """Whether they dispute it, send it back or pay less than it says, so somebody has to act even if nothing is asked."""
    text = f"{_straight(subject)}\n{_straight(unwrap(own))}"
    return bool(_CUSTOMER_DISPUTES.search(text) or re.search(r"\b(?:disputed|rejected|returned|on\s+hold|short[\s-]?paid)\b", text, re.IGNORECASE))


_GOT_OURS = when_used(
    r"\b(?:we|i)(?:'ve|\s+have)?\s+(?:(?:just|also|only)\s+)?(?:got|received|had|see|show)\s+(?:an?|the|your|one|two)\s+(?:\w+\s+){0,2}?(?:ach|wire|e?check|cheque|payment|deposit|transfer|eft)s?\b" + _REST
    + r"{0,60}?\b(?:from|by)\s+(?:you|your)\b|\b(?:the|your)\s+(?:ach|wire|check|cheque|payment|deposit|transfer|eft)\b" + _REST + r"{0,60}?\b(?:came|arrived|posted|hit|landed)\b",
    re.IGNORECASE,
)
_WHICH_ONES = when_used(r"\b(?:which|what)\s+(?:of\s+(?:our|the|my)\s+)?invoices?\b|\bremittance\b|\bhow\s+(?:to|should\s+(?:we|i))\s+apply\b|\bwhat\b" + _REST + r"{0,30}?\bfor\b", re.IGNORECASE)


def asks_what_a_payment_was_for(subject: str, own: str) -> bool:
    """Whether a vendor who was paid asks which invoices the payment covers. The sum it names is paid, not owed."""
    text = _straight(unwrap(own))
    return bool(_GOT_OURS.search(text) and _WHICH_ONES.search(f"{subject}\n{text}") and (open_question(own) or requests(own)))


_WHEN_PAID = when_used(
    r"\bwhen\s+(?:can|could|should|may|might|will|would|do|does|is|are)\b" + _REST + r"{0,60}?\b(?:payment|paid|pay|remit\w*|funds|settled?)\b" + _REST + r"{0,60}?\?|"
    r"\b(?:when|whether|if|what)\b" + _REST + r"{0,50}?\b(?:payment|invoices?)\b" + _REST + r"{0,40}?\b(?:will|can|has|is|was|to)\b" + _REST + r"{0,30}?\b(?:made|sent|issued|paid|released|expected|received|coming|scheduled)\b|"
    r"\b(?:know|update|updates|on|about|check|confirm|provide|share|get|need|give|what's|what\s+is|advise)\b[^.?!\n]{0,40}?\b(?:payment\s+status|status\s+(?:of|on|for)\s+(?:the\s+|this\s+|our\s+|your\s+|my\s+)?(?:[\w#.-]+\s+){0,2}?(?:payment|remittance|invoices?|bill|balance))\b|"
    r"\b(?:check(?:ing)?|follow(?:ing)?|circl(?:e|ing))\s+(?:in\s+|up\s+|back\s+)*(?:on|about|regarding)\s+(?:the\s+|this\s+|our\s+|my\s+|that\s+|an?\s+)?(?:status\s+of\s+)?(?:[\w#.-]+\s+){0,3}?(?:invoices?|payment|bill|balance)\b|"
    r"\bany\s+(?:news|updates?|word|idea)\s+(?:on|about|as\s+to|when|regarding)\b" + _REST + r"{0,60}?(?:\b(?:invoices?|payment|paid|check|bill|balance|this|that)\b)|"
    r"\b(?:has|have|was|did)\b" + _REST + r"{0,40}?\b(?:invoices?|payment)\b" + _REST + r"{0,40}?\b(?:been\s+)?(?:paid|sent|gone?\s+out|issued|processed|approved)\b" + _REST + r"{0,30}?\?",
    re.IGNORECASE,
)
_ABOUT_PAYING = when_used(r"\b(?:invoices?|payments?|(?:un)?paid|pay|money|bills?|balance|past\s+due|overdue|outstanding)\b", re.IGNORECASE)
# "Where is our payment?", "wondering where our money is". Not where one is to be sent.
_WHERE_IS_IT = when_used(
    r"\bwhere(?:'s|\s+is|\s+are|\s+was)?\s+(?:the|our|my|this|that)\s+(?:[\w-]+\s+)?(?:payments?|money|checks?|cheque|remittance|funds)\b(?!\s+(?:supposed|address|portal|link|details|form|stub|page|to\b|should|goes|sent\s+to))",
    re.IGNORECASE,
)
# The same question in other words, some of which are one only when asked ("?") or asked for ("please").
_WHEN_WE = when_used(
    r"\bwhen\s+(?:we|i)\s+(?:can|could|should|might|may|will)\s+(?:expect|get|see|receive|be)\b" + _REST + r"{0,60}?\b(?:payments?|paid|funds|remit\w*|check|money)\b|"
    r"(?<!will\s)\b(?:advise|confirm|provide|share|know|give|need|tell)\b[^.?!\n]{0,40}?\b(?:payment|pay|remittance)\s+(?:dates?|day|schedule|eta|timing)\b|"
    r"\bwhy\b" + _REST + r"{0,60}?\b(?:not|hasn't|haven't|isn't|wasn't|weren't|aren't)\b" + _REST + r"{0,20}?\bpaid\b",
    re.IGNORECASE,
)
_WHEN_IF_ASKED = when_used(
    r"\bwhen\s+(?:this|it|that|they|these|those|(?:invoice\s+)?[\w-]*\d[\w-]*)\s+(?:one\s+|ones\s+)?(?:will|is|are|can|might|may|gets?)\b" + _REST + r"{0,30}?\b(?:paid|settled)\b|"
    r"\bwhen\s+(?:the\s+|our\s+|these\s+|your\s+)?invoices?\b" + _REST + r"{0,200}?\b(?:will|is|are|can|might|may)\s+(?:finally\s+|all\s+)?(?:be\s+)?(?:paid|settled)\b|"
    r"\b(?:did|have)\s+(?:we|you)\s+(?:ever\s+|already\s+)?(?:pay|paid)\s+(?:for\s+)?(?:this|it|that|them|these|us|(?:the\s+|our\s+)?(?:invoices?|bill)|[\w-]*\d)|"
    r"^\W*(?:the\s+)?(?:payment\s+)?status\s+(?:of|on|for)\s+(?:the\s+|this\s+|our\s+|my\s+)?(?:payments?|invoices?|bill)\b",
    re.IGNORECASE,
)
# An invoice named by its number alone: "VP-2051", "#20418", "55120". Not "unit 204", "12 days", nor a year.
_ITS_NUMBER = r"(?:\#\s?\d{2,}[\w-]*|(?!(?:19|20)\d\d\b)(?:[a-z]{1,6}[-/]?\d{2,}|\d{4,})[\w-]*)"
_KNOW_IF = r"\b(?:know|tell\s+(?:me|us)|confirm|check|see|find\s+out|wondering|advise)\s+(?:if|whether|when)"  # not "if VP-2051 is paid by Friday"
_NOT_AN_ORDER = r"(?!(?:po|so|wo|rfi|rfq|co|ro)[-\s]?\d)"
# The question asked of such a number, and of "the check": "Has VP-2051 been paid yet?", "When can we expect the check?".
_ASKED_OF_A_NUMBER = when_used(
    r"(?:" + _KNOW_IF + r"|(?<!\bwe\s)(?<!\bi\s)(?<!\byou\s)\b(?:has|have|was|were|did|is|are|will|when\s+(?:will|is|can|are)))\s+" + _REST + r"{0,30}?\b" + _ITS_NUMBER + _REST
    + r"{0,40}?\b(?:paid|settled|(?:scheduled|set|approved|slated|queued|lined\s+up)\s+for\s+payment)\b|"
    r"(?:" + _KNOW_IF + r"|\b(?:has|have|was|were|did|is|when\s+(?:will|is|was)))\s+(?:the|a|our|that|any)\s+checks?\b(?=" + _REST + r"{0,80}?\b" + _ITS_NUMBER + r")" + _REST
    + r"{0,60}?\b(?:cut|mailed|sent|issued|printed|go(?:ne|ing)?\s+out|went\s+out|ready)\b|"
    r"\bwhat(?:'s|\s+is)\s+(?:the\s+)?(?:hold[\s-]?up|delay)\b" + _REST + r"{0,30}?\b(?:" + _ITS_NUMBER + r"|invoices?|payment)\b|"
    r"\b(?:updates?|status|news|word)\s+(?:on|of|for|about)\s+" + _NOT_AN_ORDER + _ITS_NUMBER + r"\b",
    re.IGNORECASE,
)
_WHERE_WE_ARE = when_used(
    r"\b(?:where|how)\s+(?:are|do|does|is)\s+(?:we|you|things|it|this|that)\s+(?:(?:stand|standing|at|looking|now|currently)\s+){0,2}(?:on|with|regarding|about|for)\s+(?:(?:the|our|your|my|this|these)\s+)?"
    r"(?:payments?|paying)\b(?!\s+(?:terms|methods?|portal|apps?|plans?|system))|"
    r"\bwhen\s+(?:can|could|should|might|may|will|would|do)\s+(?:we|i)\s+(?:expect|see|get|receive|have)\s+(?:to\s+(?:see|get|receive|have)\s+)?(?:the|a|our|that|your|my)\s+checks?\b(?![\s-]*(?:in|up|list|lists|to\s+be\s+(?:done|run))\b)|"
    r"\bis\s+there\s+(?:a|an|any)\s+(?:\w+\s+)?payment\s+(?:date|status|eta|update)\b",
    re.IGNORECASE,
)
_A_CHECK_FOR_ONE = when_used(r"\bchecks?\b", re.IGNORECASE), when_used(r"\b" + _ITS_NUMBER, re.IGNORECASE)
_ASKING = when_used(r"\?|\b(?:please|kindly|(?:let\s+(?:me|us)|to|don't|do\s+not)\s+know|tell\s+(?:me|us)|advise|confirm|wondering|idea|any\s+word)\b", re.IGNORECASE)
_NOT_COME = when_used(
    r"\b(?:we|i)\s+(?:still\s+)?(?:have\s+not|haven't|have\s+yet\s+to|never|did\s+not|didn't)\s+(?:yet\s+|still\s+)?(?:receiv\w*|got(?:ten)?|get|seen?)\s+(?:the\s+|your\s+|any\s+|a\s+)?(?:payment|remittance|check)\b",
    re.IGNORECASE,
)
# "Please let us know when it was mailed", "Please advise.": asked without a question mark. Not "let us know if you have questions".
_LET_US_KNOW = when_used(
    r"\b(?:let\s+(?:us|me)\s+know|tell\s+(?:us|me)|(?:please|kindly)\s+(?:confirm|check))\s+(?:when|if|whether|what|where|how|why|the\s+(?:status|date)|on\s+(?:this|it))\b(?!\s+(?:you|there)\s+(?:have|has|need|are|is)\s+(?:any\s+)?(?:questions?|concerns?|anything|further|additional|a\b|copies|copy))"
    r"|\b(?:please|kindly)\s+(?:advise|update\s+(?:us|me))\b",
    re.IGNORECASE,
)
_ASKS_IN_SUBJECT = when_used(r"\s*(?:(?:re|fwd?)\s*:\s*)*payment\s+(?:status|inquiry|enquiry|query|date)\b(?!\s*:?\s*(?:paid|sent|complete|processed|scheduled|approved|received)\b)", re.IGNORECASE)
# A customer asking whether theirs came, and an approval that says when one goes out.
_THEIRS_CAME = when_used(
    r"\b(?:payments?|checks?|wire|ach|remittance)\b" + _REST + r"{0,60}?\b(?:been|was|were)\s+(?:received|credited|applied|posted)\b|"
    r"\b(?:did|have|has|if|whether|that)\s+you(?:'ve|\s+have)?\s+(?:\w+\s+)?(?:receiv\w*|got|gotten|get)\s+(?:our|the|my|a)\s+(?:payment|check|wire|ach|remittance)\b",
    re.IGNORECASE,
)
_APPROVES = when_used(r"^\W*(?:approved|ok(?:ay)?\s+to\s+pay|go\s+ahead)\b", re.IGNORECASE)


def _asks_when(part: str) -> bool:
    """Whether a sentence asks when something is paid."""
    if _APPROVES.search(part) or _THEIRS_CAME.search(part):
        return False
    if not _ASKING.search(part) and re.match(r"\W*(?:when|if|once)\s+(?:this|the|your|our|these|those|it|payment|invoice)\b", part, re.IGNORECASE):
        return False  # "When this invoice is paid we will release the lien."
    if re.search(r"\bplease\s+(?:contact|call|visit)\b|\bif\s+(?:payment|you)\s+(?:has|have)\b", part, re.IGNORECASE):
        return False
    return bool(_WHEN_PAID.search(part) or _WHERE_IS_IT.search(part) or _WHEN_WE.search(part) or _WHERE_WE_ARE.search(part) or (_ASKING.search(part) and _WHEN_IF_ASKED.search(part))
                or ("?" in part or re.search(_KNOW_IF, part, re.IGNORECASE)) and _ASKED_OF_A_NUMBER.search(part))


# Asked several times of the email being read, and for each bill read of the vendor's mail that brought no file.
@lru_cache(maxsize=32)
def asks_when_paid(subject: str, own: str) -> bool:
    """Whether the email asks when an invoice will be paid, or if it has been: "When can we expect payment?", "Could you
    let me know the status of payment?", "any news on this one?" under "Invoice 2231"."""
    text = _straight(unwrap(own))
    if _SELLS.search(text) or not (_ABOUT_PAYING.search(f"{subject}\n{text}") or all(one.search(f"{subject}\n{text}") for one in _A_CHECK_FOR_ONE)):
        return False
    if states_a_bill(text) and not _LATE.search(text):
        return False  # "Invoice 5550 for $900.00 is due January 9. Let us know when the payment is sent."
    parts = sentences(text)
    if any(_asks_when(part) for part in parts) or _WHERE_IS_IT.search(_straight(subject)):
        return True
    asks = any(_ASKS.search(part) for part in parts)
    return bool((asks or _LET_US_KNOW.search(text)) and _NOT_COME.search(text)) or bool(_ASKS_IN_SUBJECT.match(_straight(subject)) and (asks or requests(own)))


# Parcels, taxes, renewals -----------------------------------------------------------------------------------------------

_PARCEL = when_used(
    r"\btracking\s+(?:number|no\b|#|id\b|information)|\b(?:scheduled|estimated|expected)\s+delivery\b|\bout\s+for\s+delivery\b|\b(?:your|the)\s+(?:package|parcel|shipment|order)\s+(?:is\s+on|has\s+(?:(?:shipped|d[ie]spatched)|been\s+(?:shipped|d[ie]spatched|delivered))|was\s+(?:shipped|d[ie]spatched|delivered)|will\s+(?:arrive|be\s+delivered))\b|"
    r"\bpackage\s+(?:delivered|scheduled)\b",
    re.IGNORECASE,
)


def tracks_a_parcel(own: str) -> bool:
    """A carrier's or a shop's notice of a delivery."""
    return bool(_PARCEL.search(own or ""))


_ON_ITS_WAY = when_used(r"^\W*(?:shipped|dispatched|despatched|out\s+for\s+delivery|delivered|shipping\s+confirmation|your\s+(?:\w+\s+){0,3}?(?:order|package|parcel|shipment|delivery)\b[^\n]{0,40}?\b(?:shipped|dispatched|despatched|on\s+(?:its|the)\s+way|out\s+for\s+delivery|arriv\w+|delivered))\b", re.IGNORECASE)
_NOT_DELIVERED = when_used(r"\b(?:delay\w*|missed|attempt\w*|undeliverable|on\s+hold|held|returned\s+to|unable|could\s?n[o']t|failed|action|customs|duty|damaged|not\s+(?:be\s+)?deliver\w*|declined|re-?schedule)\b", re.IGNORECASE)


def is_on_its_way(subject: str, own: str) -> bool:
    """Whether a carrier or a shop only tells that a parcel is coming or has come: "Signature needed" is for whoever is at
    the door. Not one that is late, was missed or is held for something."""
    return bool(_ON_ITS_WAY.search(_straight(subject)) and _PARCEL.search(f"{subject}\n{own}")) and not _NOT_DELIVERED.search(_straight(f"{subject}\n{own}"))


_RETURN = (
    r"(?:(?:(?:sales(?:\s+(?:and|&)\s+use)?|use|franchise|property|payroll|excise|income|withholding|unemployment|occupancy|lodging|gross\s+receipts|business|corporate|estimated|federal|state|quarterly|annual)\s+){1,8}"
    r"tax(?:es)?\s+(?:returns?|reports?|filings?|payments?|deposits?)|tax\s+(?:returns?|reports?|filings?)|(?:business\s+)?personal\s+property\s+returns?|annual\s+report(?=\s+must\b))"
)
_RETURN_DUE = when_used(
    r"\b" + _RETURN + r"\b" + _REST + r"{0,120}?\b(?:(?:is|are|was|were)\s+(?:now\s+)?(?:due|overdue|late|past\s+due|delinquent)|due\s+(?:date|on|by|\d|jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)|must\s+be\s+(?:filed|submitted)|"
    r"(?:has|have)\s+not\s+(?:yet\s+)?been\s+(?:filed|received|submitted))\b|\b" + _RETURN + r"\s+(?:due|overdue)\b(?!\s+(?:diligence|dates\b))|\bfile\s+(?:and\s+pay\s+)?(?:your|the|a|our)\s+" + _RETURN + r"\b" + _REST + r"{0,60}?\bby\b",
    re.IGNORECASE,
)


def tax_return_due(subject: str, own: str) -> bool:
    """Whether the email says a tax return is due: "your Sales and Use Tax return ... is due January 20". Not a question
    about one, nor an invoice for preparing it."""
    return any(_RETURN_DUE.search(part) and not _ASKS.search(part) for part in sentences(f"{subject}\n{unwrap(own)}"))


_TAX_OFFICE = when_used(
    r"(?i)\b(?:department\s+of\s+(?:the\s+)?(?:taxation|revenue|treasury|tax\w*)|(?:revenue|tax(?:ation)?)\s+department|treasury|internal\s+revenue|irs|"
    r"franchise\s+tax\s+board|comptroller|tax\s+(?:office|commission|collector|administration))\b")
# "or a penalty of $500.00 will be assessed", "may result in a penalty of $500.00": not charged yet.
_THREATENED = when_used(r"(?i)\b(?:will|may|shall|could|would|can)\s+(?:be\s+(?:assessed|imposed|charged|added|applied)|(?:result\s+in|apply))\b")
# The sum is the penalty itself: not "your $1,200.00 is overdue and a penalty will be assessed".
_PENALTY_SUM = when_used(r"(?i)\bpenalt(?:y|ies)\s+(?:of\s+)?(?:up\s+to\s+)?\$\s?\d|\$\s?\d[\d,]*(?:\.\d\d)?\s+(?:late(?:[- ]filing)?\s+)?penalty\b")
_OWED_NOW = when_used(
    r"(?i)\b(?:(?:balance|amount|total)\s+(?:now\s+)?due|you\s+(?:now\s+)?owe|(?:has|have)\s+been\s+(?:assessed|imposed|charged)|was\s+(?:assessed|imposed|charged)|"
    r"voucher|pay|payment|payable|remit)\b")


def from_a_tax_office(sender: str) -> bool:
    return bool(_TAX_OFFICE.search(sender))


def only_threatens_a_penalty(sender: str, text: str) -> bool:
    """Whether a tax office names no sum but a penalty it has yet to charge: something to act on, with nothing to pay."""
    if not from_a_tax_office(sender) or _OWED_NOW.search(text):
        return False
    sums = [part for part in sentences(unwrap(text)) if re.search(r"\$\s?\d|\b\d[\d,]*\.\d\d\b", part)]
    return bool(sums) and all(_PENALTY_SUM.search(part) and _THREATENED.search(part) and len(re.findall(r"\$\s?\d", part)) == 1 for part in sums)


_WANTS_W9 = when_used(
    r"\b(?:send|provide|return|submit|complete|e-?mail|forward|upload|attach|needs?|requires?|request\w*|fill\s+(?:out|in)|have|get|missing|update)\b" + _REST + r"{0,80}?\bw-?9s?\b|"
    r"\bw-?9s?\b" + _REST + r"{0,30}?\b(?:needed|required|requested?|missing|on\s+file|expired)\b",
    re.IGNORECASE,
)
_GIVES_W9 = when_used(
    r"\b(?:attached|enclosed|here)\b" + _REST + r"{0,30}?\b(?:our|my|the|a)\s+(?:\w+\s+)?w-?9\b|\b(?:our|my)\s+(?:\w+\s+){0,2}?w-?9\s+(?:is\s+)?(?:attached|enclosed)\b|\bw-?9\s+(?:is\s+)?attached\b|"
    r"\b(?:thank\w*|received|got)\b" + _REST + r"{0,40}?\bw-?9\b",
    re.IGNORECASE,
)


# "If you need our W-9, let us know": theirs, for you.
_OFFERS_W9 = when_used(r"\b(?:our|my)\s+(?:\w+\s+)?w-?9|\byou\s+need\b|^\W*need\b[^?]*\?|\bavailable\b|\bupon\s+request\b", re.IGNORECASE)


# "Did Ridgeway send you a W-9?", "Did you get a W-9 from Ridgeway?": whether you have someone else's.
_ASKS_IF_YOU_GOT = when_used(
    r"\b(?:did|has|have)\s+(?!(?:you|i|we)\b)(?:[\w&'.-]+\s+){1,5}?(?:send|sent|give|given|gave|e-?mail(?:ed)?)\s+(?:you|us)\b"
    r"|\b(?:did|have)\s+(?:you|we)\s+(?:ever\s+|already\s+)?(?:get|got|gotten|receive[d]?)\b[^?]{0,60}\bw-?9\b[^?]{0,30}\bfrom\s+(?!(?:you|us)\b)",
    re.IGNORECASE,
)


# "Send me the list of vendors needing a W-9", "flag anyone with no W-9", "which vendors still owe us a W-9?", "the W-9s
# you collected": other people's, not yours. Only what is said for certain: "all vendors without a W-9 must send one" and
# "the list of items we need: W-9, COI" are asked of you.
_OTHERS_W9 = when_used(
    r"\b(?:send|give|get|pull|make|prepare|run|e-?mail|share|need|want|update)\s+(?:me\s+|us\s+)?(?:(?:a|the|your|our)\s+)?(?:\w+\s+)?list\s+of\s+(?:(?:all|the|our|any)\s+)*(?:\w+\s+)?"
    r"(?:vendors?|subs|subcontractors?|contractors?|suppliers?)\b[^.?!:\n]{0,40}\bw-?9s?\b|"
    r"\bflag\s+(?:any(?:one|body)?|all|the|every)\b[^.?!:\n]{0,40}\bw-?9s?\b|"
    r"\b(?:which|what)\s+(?:of\s+)?(?:(?:the|our)\s+)?(?:vendors?|subs|subcontractors?|contractors?|suppliers?)\b[^.?!:\n]{0,40}\bw-?9s?\b[^.!\n]{0,40}\?|"
    r"\bw-?9s\s+(?:that\s+)?(?:you|we)(?:'ve|\s+have)?\s+(?:collected|got|received|have|on\s+file)\b",
    re.IGNORECASE,
)
_YOUR_W9 = when_used(r"\byour\s+(?:[\w-]+\s+){0,3}?w-?9|\bfrom\s+you\b", re.IGNORECASE)


def wants_a_w9(subject: str, own: str) -> bool:
    """Whether the email asks for your W-9, and brings none itself."""
    text = f"{subject}\n{unwrap(own)}"
    return any(_WANTS_W9.search(part) and not _OFFERS_W9.search(part) and not _ASKS_IF_YOU_GOT.search(part)
               and (_YOUR_W9.search(part) or not _OTHERS_W9.search(part)) for part in sentences(text)) and not _GIVES_W9.search(text)


def sends_the_w9(sentence: str) -> bool:
    """A sentence that only asks for the W-9, or for it to be returned: the task to send it says as much."""
    return bool(re.search(r"\bw-?9s?\b|\b(?:send|return|e-?mail|complete|sign|upload|submit|fill|provide)\b[^.\n]{0,15}\b(?:it|them|this|one|the\s+form|both|(?:an?\s+)?(?:(?:current|signed|new|updated|completed|fresh)\s+)+(?:copy|form|one|version))\b", sentence, re.IGNORECASE))


_RENEWS = when_used(r"\brenews?\s+automatically\b|\bautomatic(?:ally)?\s+(?:be\s+)?renew\w*|\bauto[\s-]?renew\w*|\brenew\w*\s+(?:on|for\s+another|for\s+a\s+further)\b|\bup\s+for\s+renewal\b|\b(?:extends?|rolls?\s+over)\s+automatically\b", re.IGNORECASE)
_AGREEMENT = when_used(r"\b(?:agreement|contract|lease|licen[cs]e|subscription|maintenance\s+plan|service\s+plan|policy|term)\b", re.IGNORECASE)
_NOTICE = when_used(
    r"\b(?:written\s+)?notice\b|\b(?:cancel|terminate|opt\s+out|decline|non-?renew\w*|hear\s+from\s+you|end\s+(?:it|the\s+\w+)|make\s+(?:any\s+)?changes|let\s+(?:us|me)\s+know|tell\s+us)\b", re.IGNORECASE
)
_DAYS_BEFORE = when_used(r"\b(\d{1,3})\s*(?:\)\s*)?[- ]?(?:calendar\s+|business\s+)?days?\b(?:'|\s|\bof\b|\bwritten\b|\badvance\b|\bnotice\b|\bin\s+advance\b)*", re.IGNORECASE)


def renews_itself(subject: str, own: str) -> bool:
    """Whether a contract renews unless someone says otherwise in time."""
    text = f"{subject}\n{own}"
    return bool(_RENEWS.search(text) and _AGREEMENT.search(text) and _NOTICE.search(own or ""))


def says_no_in_time(sentence: str) -> bool:
    """The sentence of a renewal that says how to stop it, which the task to decide already covers."""
    return bool(_NOTICE.search(sentence))


def renewal_notice_day(own: str, *, as_of: date) -> str | None:
    """The last day to say no to a renewal: the day in the sentence about notice or cancelling, or so many days before
    the day it renews. None when the email gives neither."""
    from controller_inbox.extract import asked_by, parse_due_date

    parts = sentences(unwrap(own))
    for part in parts:
        if _NOTICE.search(part) and (day := asked_by(part, as_of=as_of)):
            return day
    text = " ".join(parts)
    days = next((int(m.group(1)) for part in parts if _NOTICE.search(part) for m in _DAYS_BEFORE.finditer(part)), 0)
    renews = re.search(r"\b(?:renew\w*|expir\w+|ends?|term)\b[^.\n]{0,40}?\bon\s+((?:[A-Z][a-z]+\.?\s+\d{1,2},?\s+\d{4})|\d{1,2}/\d{1,2}/\d{2,4})", text)
    if not days or not renews or not (day := parse_due_date(renews.group(1), as_of=as_of)):
        return None
    return (date.fromisoformat(day) - timedelta(days=days)).isoformat()


# A second task that says what the first one does --------------------------------------------------------------------------

_JUST_REVIEW = when_used(
    r"\W*(?:(?:please|kindly|(?:can|could)\s+you)\s+)+(?:review|see|check|view|find)\s+(?:and\s+(?:review|check)\s+)?(?:the|your|our|this|these)?\s*(?:(?:attached|enclosed|following|new|above|below|latest|detailed)\s+)*"
    r"(?:invoices?|bill|estimate|quote|quotation|proposal)(?:\s+(?:[a-z]{0,5}[-#]?\d[\w-]*|below|above|attached|enclosed|here|details?|carefully|for|at|your|earliest|convenience|records?|and|let|us|me|know|if|you|have|with|any|"
    r"questions?|or|concerns?|reference))*\W*",
    re.IGNORECASE,
)


_EXPENSE_REPORT = when_used(
    r"^\W*(?:[\w.' -]{1,30}[,:]\s*)?(?:please|kindly|(?:can|could|would|will)\s+you(?:\s+please)?)\s+(?:please\s+)?"
    r"(?:(?:review|approve|check|process|sign(?:\s+off)?(?:\s+on)?|look\s+(?:over|at))(?:\s*(?:,|and|&)\s*)?\s*){1,3}"
    r"(?P<whose>(?:[\w'-]+\s+){0,5}?)expenses?(?:\s+(?:reports?|claims?|sheets?))?\b(?P<rest>.*)$",
    re.I | re.S,
)
_MONTHS_TOO = when_used(r"\b(?:and|&)\s+(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\b", re.I)


def expense_report_of(sentence: str) -> str | None:
    """Whose expense report a sentence only asks to approve ("Please approve Kim's expense report by Friday": "kim"; ""
    for the sender's own), or None when it asks for anything else too."""
    match = _EXPENSE_REPORT.match(" ".join(sentence.replace("\u2019", "'").split()))
    if match is None or re.search(r"\b(?:and|then|also|but|plus)\b|&|;|,\s*(?:please\s+)?(?:send|forward|call|e-?mail|pay|book|post|enter|code|tell|ask|give|get)\b", _MONTHS_TOO.sub(" ", match["rest"]), re.I) or re.search(r"\band\b", match["whose"], re.I):
        return None
    named = re.search(r"([\w-]+)'s\b", match["whose"])
    return named[1].lower() if named and not _MONTHS_TOO.match(f"and {named[1]}") else ""


_APPROVE_IT = when_used(
    r"\W*(?:please|kindly|(?:can|could|would|will)\s+you(?:\s+please)?)\s+(?:please\s+)?(?:(?:review|approve|check|process|sign(?:\s+off\s+on)?|look\s+(?:over|at))(?:\s*(?:,|and|&)\s*)?\s*){1,3}"
    r"(?:it|this|(?:the\s+)?attached)(?:\s+(?:by|before|today|tomorrow|this|when|asap|as\s+soon|so|for)\b(?:(?!\b(?:and|then|also)\b)(?:[^,;&]|,(?=\s?\d)))*)?\W*", re.I)


def approves_it(sentence: str) -> bool:
    """ "Please approve it by Friday.", and nothing else: what it is stands in the sentence before. """
    return bool(_APPROVE_IT.fullmatch(_straight(sentence)))


def only_says_review(sentence: str) -> bool:
    """ "Please review the invoice below.": beside the task to enter the invoice, it asks for nothing more. """
    return bool(_JUST_REVIEW.fullmatch(_straight(sentence)))


# Who writes, and who has to act -----------------------------------------------------------------------------------------

# An address that no person writes from: "no.reply.alerts@", "TrackingUpdates@", and those at a mailing subdomain
# ("capitalone@notification.capitalone.com").
_MACHINE_NAME = when_used(
    r"no\W?reply|do\W?not\W?reply|notif(?:y|ication)|\balerts?\b|auto[\W_]?confirm|mailer|\bmessages\b|e[\W_]?statements?\b|\btracking|\breminders?\b|\breceipts?\b|\be[\W_]?bill", re.IGNORECASE
)
# The whole name before the "@": "status@", "payouts@" send notices; "billing@" and "support@" are read by people.
_NOTICES_ONLY = when_used(r"(?:status|payouts?|updates?|system|maintenance)", re.IGNORECASE)
_MACHINE_HOSTS = frozenset(
    "e em eml email emails ecrm ecrmemail mailer info inform news notify notification notifications notice notices alerts ealerts "
    "reply welcome order orders marketing mktg service billing-mail t go".split()
)


def from_a_machine(sender: str) -> bool:
    """Whether an address is one that only sends notices: no one reads an answer to it."""
    name, _at, host = (sender or "").strip().strip("<>").rpartition("@")
    labels = host.split(".")
    return bool(_MACHINE_NAME.search(name) or _NOTICES_ONLY.fullmatch(name.rpartition("<")[2])) or (len(labels) > 2 and labels[0].lower() in _MACHINE_HOSTS)


_NOTHING_WANTED = when_used(
    r"\bno\s+(?:further\s+|other\s+)?(?:action|reply|response|decision|approval|payment)\s+(?:is\s+|are\s+)?(?:needed|required|necessary)\b|\b(?:don't|do\s+not)\s+(?:need|have)\s+to\s+do\s+(?:anything|a\s+thing)\b|"
    r"\bno\s+action\s+(?:for\s+you\b|on\s+your\s+(?:part|side|end)\b)|"
    r"\bnothing\s+(?:else\s+|more\s+|further\s+)*(?:for\s+you\s+to\s+do|(?:is\s+)?(?:needed|required)|(?:that\s+)?you\s+(?:need|have)\s+to\s+do|(?:i|we)\s+need)\b|"
    r"\bnothing\s+(?:(?:else|more|further|left)\s+)+to\s+do\b|\bno\s+need\s+to\s+(?:reply|respond|do\s+anything)\b|\bfor\s+your\s+(?:own\s+)?(?:records?|files?|information|reference)\b|\b(?:just|only)\s+for\s+your\s+(?:\w+\s+)?(?:files?|folder|records?|binder)\b|^\W*for\s+your\s+(?:\w+\s+)?(?:folder|binder)\b|\bkeep\s+(?:this|it|a\s+copy)\b" + _REST + r"{0,40}\brecords\b|"
    r"\byou're\s+all\s+set\b|\b(?:we're|you're)\s+(?:all\s+)?(?:caught\s+up|square)\b|\bthis\s+is\s+(?:just\s+)?(?:an?\s+)?(?:fyi|courtesy\s+copy)\b|\b(?:just|only)\s+(?:so\s+(?:that\s+)?you\s+(?:know|have\s+it)|an?\s+fyi|fyi)\b",
    re.IGNORECASE,
)
# "Just so you know in case you see it on the aging."
JUST_TO_KNOW = when_used(r"\b(?:just|only)\s+(?:so\s+(?:that\s+)?you\s+(?:know|have\s+it)|an?\s+fyi|fyi|letting\s+you\s+know)\b|\bnothing\s+for\s+you\s+to\s+do\b", re.IGNORECASE)
_THING = (
    r"(?:payroll|payments?|pay\s?ment|wires?|ach|transfers?|deposits?|(?:tax\s+)?returns?|reports?|filings?|claims?|orders?|reimbursements?|refunds?|documents?|registrations?|"
    r"renewals?|applications?|expenses?|forms?|941s?|1099s?|w-2s?)"
)
_WENT_THROUGH = (
    r"(?:processed|completed?|accepted|filed|e-?filed|sent|posted|submitted|reimbursed|closed|delivered|received|deposited|paid|issued|approved|renewed|cleared|recorded|finali[sz]ed|signed)"
)
# "Your payroll has been processed", "Payroll complete", "your return was e-filed and accepted": it is behind them.
_BEHIND = when_used(
    r"\b" + _THING + r"\b" + _REST + r"{0,80}?\b(?:has|have|was|were|is|are|been)\s+(?:(?:been|now|successfully|already|all)\s+){0,3}" + _WENT_THROUGH + r"\b|"
    r"\b" + _THING + r"\s+(?:(?:successfully|now)\s+)?(?:processed|completed?|confirmation|accepted|submitted|filed)\b(?!\s+(?:by|before|the|your|and\s+return)\b)|"
    r"^\W{0,200}(?:completed|confirmed|accepted|delivered|processed)\s*:",
    re.IGNORECASE | re.MULTILINE,
)
_NOT_BEHIND = when_used(r"\b(?:not|never|until|unless|once|when|before|if|must|should|to\s+be|will|cannot|can't|n't|re-?submit\w*|rejected|incomplete)\b", re.IGNORECASE)
# "Your statement is ready to view", "Payroll reports are now available": it can be read, and nobody waits.
_TO_LOOK_AT = when_used(
    r"\b(?:e-?statements?|statements?|reports?|registers?|documents?|pay\s?stubs?|payslips?|tax\s+forms?|summary)\b" + _REST + r"{0,80}?\b(?:is|are|has\s+been|have\s+been)\s+(?:now\s+)?(?:ready|available|posted)\b", re.IGNORECASE
)


def tells_only(subject: str, own: str) -> bool:
    """Whether an email says that something is done, or lies ready to be read, or that nothing is wanted of the reader.
    Whether it also asks for something is for the caller to look at."""
    parts = sentences(f"{_straight(subject)}\n{_straight(unwrap(own))}")
    return any(
        (_NOTHING_WANTED.search(part) and not re.search(r"\b(?:if|unless|until|once|when)\b", part, re.IGNORECASE))
        or ((_BEHIND.search(part) or _TO_LOOK_AT.search(part)) and not _NOT_BEHIND.search(part) and not _ASKS.search(part))
        for part in parts
    )


# What waits for the reader, said without a "please": a filing that is due, a licence that runs out, a charge that failed.
_OWED_THING = (
    r"(?:confirmation\s+statements?|returns?|reports?|tax(?:es)?|filings?|payroll|timecards?|time\s?sheets?|premiums?|renewals?|registrations?|licen[cs]es?|permits?|fees?|forms?|responses?|certificates?|coverage|polic(?:y|ies)|"
    r"contracts?|agreements?|domains?|\w[\w-]*\.(?:com|net|org|co|io|biz|us)|subscriptions?|insurance|bonds?|deposits?|payments?|w-2s?|1099s?|941s?|decisions?|dues|inspections?)"
)
_DAY_SAID = (
    r"(?:(?:mon|tues?|wed(?:nes)?|thu(?:rs)?|fri|sat(?:ur)?|sun)(?:day)?\b|today|tomorrow|tonight|noon|(?:jan|feb|mar|apr|may|june?|july?|aug|sept?|oct|nov|dec)[a-z]*\.?\s+\d|\d{1,2}/\d{1,2}|\d{4}-\d\d-\d\d|"
    # Day first, as written in the UK: "22 April", "the 3rd of May".
    r"\d{1,2}(?:st|nd|rd|th)?\s+(?:of\s+)?(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\b|"
    r"\d{1,2}(?::\d\d)?\s*(?:[ap]\.?m\b)|(?:the\s+)?end\s+of|(?:in\s+)?\d{1,2}\s+days?\b|\d{1,2}(?:st|nd|rd|th)\b)"
)
_BY_THEN = r"(?:\s+(?:by|before|on|in|on\s+or\s+before|no\s+later\s+than|is|date|:|for)){0,3}\s*:?\s*(?:the\s+)?"
_SOME_STOP = r"\b(?:\d{1,3}|one|two|three|four|five|six|seven|eight|nine|ten|some)\s+of\s+your\s+(?:\w+\s+){1,3}?(?:" + _REST + r"{0,60}?\s)?will\s+stop\s+working\b"
_MUST_DO = when_used(
    r"\baction\s+(?:is\s+)?(?:required|needed)\b|\b(?:response|reply|decision|signature|approval)\s+(?:is\s+)?(?:required|needed|requested)\b|"
    r"\b(?:awaiting|waiting\s+(?:for|on)|needs?|need|pending|requires?)\s+your\s+(?:\w+\s+)?(?:approval|review|signature|response|decision|action|attention)\b|"
    r"\b(?:to\s+review\s+and\s+sign|ready\s+for\s+(?:your\s+)?signature)\b|\byou\s+(?:must|are\s+required\s+to|have\s+to)\s+(?:begin|withhold|file|respond|submit|pay|renew|complete|report|provide|return|sign|register|post|act)\w*\b|"
    r"\b(?:couldn't|could\s+not|unable\s+to|can't|cannot|weren't\s+able\s+to|were\s+not\s+able\s+to)\s+(?:be\s+)?(?:charged?|process(?:ed)?|collect(?:ed)?|complete[d]?|file[d]?|submit(?:ted)?|renew(?:ed)?)\b|"
    r"\b(?:has|have)\s+not\s+(?:yet\s+)?been\s+(?:submitted|approved|completed|signed|filed|certified|returned|acknowledged)\b|\bstatus\s*:\s*(?:rejected|failed|declined|overdue|action\s+\w+|pending\s+your)\b|"
    r"\byou\s+must\s+(?:approve|verify|update|confirm|correct|change|log|sign|respond|act|select|choose)\b|\bto\s+(?:avoid|prevent|keep)\b" + _REST + r"{0,60}?,\s*(?:please\s+)?(?:pay|update|submit|approve|renew|respond|verify|complete|confirm|send|sign|call|add)\b|"
    r"\b(?:payment|charge|card|payroll|direct\s+deposit|autopay|return)\b" + _REST + r"{0,30}?\b(?:failed|(?:was|were|been)\s+(?:declined|rejected)|didn't\s+go\s+through|did\s+not\s+go\s+through)\b|\b(?:is|are)\s+(?:now\s+)?(?:delinquent|past\s+due|overdue)\b|"
    # "No hours report has been received for the month above", "three of your cards will stop working at the pump that day".
    r"\bno\s+(?:\w+\s+){0,3}(?:report|return|filing|form)\s+has\s+(?:yet\s+)?been\s+(?:received|filed|submitted)\b|"
    + _SOME_STOP,
    re.IGNORECASE,
)
_DUE_THEN = when_used(
    r"\b" + _OWED_THING + r"\b" + _REST + r"{0,120}?\b(?:(?:is|are|now)\s+)?(?:due|expir(?:es?|ing|ation)|lapses?|runs?\s+out)" + _BY_THEN + _DAY_SAID + r"|"
    r"\b" + _OWED_THING + r"\b" + _REST + r"{0,80}?\bdue\s*$|"
    r"^\W*report\s+(?!will\b|is\b|was\b|shows?\b|for\b|from\b|on\b|of\b|has\b|due\b)" + _REST + r"{0,100}?\b(?:by|before|no\s+later\s+than)\s+(?:the\s+)?" + _DAY_SAID + r"|"
    r"\b(?:run|file|pay|renew|submit|approve|respond|complete|sign|add|upload|register|return|provide|post|finish|make\s+(?:a|your)\s+(?:\w+\s+){0,3}?decision)\b" + _REST
    + r"{0,100}?\b(?:by|before|no\s+later\s+than)\s+(?:the\s+)?(?:on\s+)?" + _DAY_SAID,
    re.IGNORECASE,
)
# What runs out without a loss: a password, an offer, a link.
_NO_DUTY = when_used(
    r"\b(?:password|passcode|offers?|sale|savings?|deals?|coupons?|points|rewards?|promo\w*|(?:this|the|your)\s+(?:link|code|session|trial)|early[\s-]bird|webinar|register\s+(?:now|today|by)|discount|\d+\s*%\s+off)\b|"
    r"\b(?:was|were)\s+due\b|\bnext\s+billing\b",
    re.IGNORECASE,
)


# A notice that tells the reader what to do ("Correct the return and retransmit.", "Open CrewClock to review and submit.") and
# what is lost if nobody does: the two together are a duty, whatever the thing is called.
_DO_IT = when_used(
    r"^\W*(?:(?:to|if\s+you\s+want\s+to)\s+[^,.\n]{3,80},\s*)?(?:please\s+)?(?:approve|submit|correct|resubmit|retransmit|update|renew|sign|complete|confirm|respond|reply|pay|verify|re-?connect|re-?authori[sz]e|upload|provide|file|add|enter|replace|return|"
    r"call|(?:open|log\s+in|log\s+on|sign\s+in|go|visit|review|use)\b" + _REST + r"{1,80}?\b(?:to|and)\s+(?:review|submit|approve|update|re-?connect|re-?authori[sz]e|confirm|renew|pay|sign|complete|correct|verify|respond|decide|choose))\b",
    re.IGNORECASE,
)
_IS_LOST = when_used(
    r"\bto\s+(?:avoid|prevent)\b|\botherwise\b|\bfailure\s+to\b|\blate\s+(?:fees?|charges?|penalt\w+)\b|\bread[\s-]only\b|\b(?:will|may)\s+(?:be\s+)?(?:paused?|(?:shut|cut|turned)\s+off|suspend\w*|cancel\w*|closed?|locked?|disconnect\w*|interrupt\w*|"
    r"shut\s+off|turned\s+off|deleted?|delay\w*|returned|rejected|declined|stop\w*|lapse|expire|deactivat\w*|remove\w*|lose|not\s+be\s+(?:able|paid|processed|released|filed))\b|\b(?:won't|can't|cannot|has\s+(?:stopped|expired|not)|have\s+(?:stopped|expired|not)|"
    r"is\s+(?:missing|rejected|disconnected|incomplete)|was\s+(?:rejected|declined|returned))\b|\brejected\b|\bnot\s+enrolled\s+in\s+auto",
    re.IGNORECASE,
)


# "Open enrollment closes on October 2. ... your enrollment is: NOT STARTED": what lapses because the reader did nothing yet.
_WINDOW_CLOSES = when_used(
    r"\b(?:enrol+ment|election|certification|registration|submission|application|renewal|response|comment|appeal)s?\b(?:\s+(?:window|period|portal))?" + _REST + r"{0,60}?\b(?:closes?|ends?|is\s+open\s+(?:until|through))\s+(?:on\s+)?" + _DAY_SAID,
    re.IGNORECASE,
)
_YOU_HAVE_NOT = when_used(
    r"\byou\s+(?:have\s+not|haven't|did\s+not|didn't|still\s+(?:need|have))\b|\byour\b" + _REST + r"{0,60}?\b(?:is|are|shows?)\b\W*(?:not\s+(?:started|complete\w*|submitted|received|signed)|incomplete|missing|pending)\b|"
    r"\bif\s+you\s+(?:do\s+nothing|take\s+no\s+action|don't\s+act)\b",
    re.IGNORECASE,
)


# "Due: 30 Sep / Progress: 0%": a course or a form given to the reader, and not begun.
_DUE_LINE = when_used(r"^\W*(?:due(?:\s+(?:date|by|on))?|deadline|complete\s+by)\s*:\s*(?:" + _DAY_SAID + r"|\d{1,2}\s+(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec))", re.IGNORECASE)
NOT_BEGUN = when_used(r"^[^\w\n]{0,20}(?:progress\s*:\s*0\s*%|(?:status|progress)\s*:\s*(?:not\s+(?:yet\s+)?(?:started|begun|complete\w*|submitted)|incomplete|assigned|to\s+do))", re.IGNORECASE | re.MULTILINE)


_TO_BUY = when_used(r"\b(?:purchase|order|booking|checkout|check-?out|cart|survey|profile|sign-?up|registration|review\s+of|feedback|questions?|re-?open)\b", re.IGNORECASE)


def _within_days(sentence: str) -> bool:
    """ "Approve it within 5 business days, or it is filed as is": not "complete your purchase within 24 hours"."""
    from controller_inbox.extract import within_days

    return bool(_DO_IT.search(sentence) and within_days(sentence, as_of=date(2026, 1, 5))) and not any(no.search(sentence) for no in (_NO_DUTY, _ONLY_IF, _ASKS, _TO_BUY))


def not_begun(own: str) -> str:
    """The line that says when something given to the reader is due, when it also says that nothing is done yet; else ""."""
    text = _straight(own)
    return next((line.strip() for line in text.split("\n") if _DUE_LINE.match(line)), "") if NOT_BEGUN.search(text) else ""


def some_of_yours_stop(own: str) -> bool:
    """Whether some of what the reader has stops: "three of your cards will stop working at the pump that day"."""
    text = _straight(own)
    return bool(re.search(_SOME_STOP, text, re.IGNORECASE)) and not _SELLS.search(text) and not re.search(r"\b(?:buy\s+(?:one|a|an|any|our|the\s+new)|on\s+sale)\b", text, re.IGNORECASE)


def _window_closing(subject: str, own: str) -> str:
    """The sentence that says when a window closes on something the reader has not done, or ""."""
    parts = [part for part in sentences(f"{_straight(subject)}\n{_straight(unwrap(own))}") if len(part) <= 400]
    if not any(_YOU_HAVE_NOT.search(part) for part in parts):
        return ""
    return next((part for part in parts if _WINDOW_CLOSES.search(part) and not _ASKS.search(part) and not _ONLY_IF.search(part)), "")


def duty(subject: str, own: str) -> str:
    """The first sentence that says something waits for the reader, or "": a return is due December 20, payroll must be run
    by 4pm, the card couldn't be charged. For notices, which ask without saying "please"; not for an advert's "ends soon",
    nor for a password that runs out."""
    from controller_inbox.who_owes import settled

    if settled(subject, own) or _SELLS.search(_straight(own)) or (sells(own) and not is_yours(subject, own)) or pays_itself(own) or paid_already(subject, own) or any(_NOTHING_WANTED.search(part) and not _A_CONDITION.search(part) for part in sentences(_straight(own))):
        return ""
    for part in sentences(f"{_straight(subject)}\n{_straight(unwrap(own))}"):
        if len(part) <= 400 and (_MUST_DO.search(part) or _DUE_THEN.search(part)) and not _NO_DUTY.search(part) and not _ONLY_IF.search(part) and not _ASKS.search(part):
            return part
    if part := next((part for part in sentences(_straight(unwrap(own))) if len(part) <= 400 and _within_days(part)), ""):
        return part
    if closing := _window_closing(subject, own):
        return closing
    if line := not_begun(own):
        return line
    if _IS_LOST.search(_straight(own)):
        for part in sentences(_straight(unwrap(own))):
            if len(part) <= 400 and _DO_IT.search(part) and not _NO_DUTY.search(part) and not _ONLY_IF.search(part) and not re.search(r"\bquestions?\b", part, re.IGNORECASE):
                return part
    return ""


_A_DAY = when_used(r"\b(?:jan|feb|mar|apr|may|june?|july?|aug|sept?|oct|nov|dec)[a-z]*\.?\s+\d{1,2}(?:,?\s+\d{4})?\b|(?<![\d./])\b\d{1,2}(?:st|nd|rd|th)?\s+(?:of\s+)?(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\b(?:,?\s+\d{4})?|\b\d{1,2}/\d{1,2}(?:/\d{2,4})?\b|\b\d{4}-\d\d-\d\d\b", re.IGNORECASE)


# "Payroll for check date 09/25 has not been submitted": the day says which payroll.
_OF_A_PERIOD = when_used(r"\b(?:(?:check|pay|statement|invoice)\s+date|(?:period|week|month|quarter)(?:\s+(?:ending|ended|of))?|ending|ended|dated)\W+(?:\w{3,9}\W+)?$", re.IGNORECASE)


def duty_day(sentence: str, *, as_of: date, of_a_period: bool = False) -> str | None:
    """The day a ``duty`` names: "expires December 30, 2026", "is due by 4pm Tuesday". ``of_a_period``: also the check date
    of the payroll it is about."""
    from controller_inbox.extract import asked_by, parse_due_date
    from controller_inbox.the_day import the_day

    if (day := asked_by(sentence, as_of=as_of) or the_day(sentence, as_of=as_of)) and day >= as_of.isoformat():
        return day
    return next((day for match in _A_DAY.finditer(sentence) if (of_a_period or not _OF_A_PERIOD.search(sentence[: match.start()])) and (day := parse_due_date(match.group(0), as_of=as_of)) and day >= as_of.isoformat()), None)


def is_yours(subject: str, own: str) -> bool:
    """Whether a bulk email speaks of the reader's own ("your return for November is due December 20"), not of returns."""
    return any(re.search(r"\byour\b", part, re.IGNORECASE) and (_DUE_THEN.search(part) or _MUST_DO.search(part)) for part in sentences(f"{subject}\n{unwrap(own)}") if len(part) <= 400)


def tells_you_to(sentence: str) -> bool:
    """Whether a ``duty`` is said as an order ("Sign in and reauthorize"), which waits though it names no day."""
    return bool(_DO_IT.search(_straight(sentence)))


def must_be_done(sentence: str) -> bool:
    """Whether a ``duty`` holds whatever its day is: "action required", a charge that failed. The other kind is only a date."""
    return bool(_MUST_DO.search(sentence))


_LEADS = when_used(r"^\s*(?:(?:re|fwd?|reminder|(?:friendly|final|second|last|courtesy)\s+reminder|action\s+(?:required|needed)|important|urgent|notice|alert|\[[^\]\n]{1,30}\])\s*[:!-]+\s*)+", re.IGNORECASE)


def without_lead(subject: str) -> str:
    """A subject without "Reminder:" or "Action required:" in front of it."""
    rest = _LEADS.sub("", subject or "").strip()
    return rest[:1].upper() + rest[1:] if len(rest) > 5 else (subject or "").strip()


# Money on its way to the reader ---------------------------------------------------------------------------------------

_SUM_OR_SO = r"(?:\s+(?:of|for)\s+" + _MONEY + r"\s*[\d.,]+)?"
_PAYS_YOU = when_used(
    r"\b(?:we|i)(?:'ll|'ve|'re|\s+will|\s+have|\s+are|\s+just)*\s+(?:(?:be|just|also|now|already|going\s+to)\s+)*(?:mail|send|sent|cut|put|drop|overnight|issu|releas|wir|initiat)\w*\s+(?:out\s+|you\s+){0,2}"
    r"(?:(?:a|the|your|an)\s+)(?:ach\s+|wire\s+)?(?:checks?|cheques?|payments?|ach|wire|transfer)\b(?!\s+(?:request|link|form|reminder|instructions|details|confirmation))|"
    r"\bsent\s+you\s+(?:a|the|another)\s+payment\b|\bsent\s+you\s+[$€£]\s?\d|\bpaid\s+you\b|\bpayment\s+(?:is\s+)?on\s+(?:the|its)\s+way\s+(?:to\s+you|from)\b|"
    r"\b(?:payout|payment)\b" + _REST + r"{0,60}?\bon\s+(?:the|its)\s+way\s+to\s+your\b|\b(?:our|the)\s+(?:next\s+|weekly\s+)?(?:check|payment|pay)\s+run\b" + _REST + r"{0,60}?\byour\b",
    re.IGNORECASE,
)
_YOUR_MONEY = when_used(r"\byour\s+(?:payment|check|cheque|ach|remittance)\b" + _SUM_OR_SO + _REST + r"{0,80}?\b(?:is|was|has\s+been|will\s+be)\s+(?:(?:now|being)\s+)?(?:scheduled|sent|issued|mailed|released|initiated|remitted)\b", re.IGNORECASE)
_COMES_TO_YOU = when_used(r"\binvoices?\b|\b(?:will|should)\s+(?:arrive|be\s+deposited|receive)\b|\bdeposit(?:ed)?\s+(?:to|in(?:to)?)\b", re.IGNORECASE)
_NOT_HERE_YET = when_used(r"\bscheduled\b|\ballow\s+(?:up\s+to\s+)?\d+(?:\s*(?:-|to)\s*\d+)?\s+(?:business\s+|banking\s+|working\s+)?days\b|\bin\s+\d+(?:\s*(?:-|to)\s*\d+)?\s+(?:business|banking|working)\s+days\b|\bwill\b|'ll\b|\bon\s+(?:the|its)\s+way\b|\b(?:estimated|expected)\b|\bshould\s+(?:arrive|be)\b|\bgoing\s+to\b", re.IGNORECASE)


def pays_you(subject: str, own: str) -> bool:
    """Whether the sender pays the reader: "your payment of $12,400.00 for invoice 1201 is scheduled", "we will mail a
    check on Friday", "Ridgeline sent you a payment". Not a vendor's "we received your payment", nor a request for one."""
    text = _straight(unwrap(own))
    parts = [part for part in sentences(f"{_straight(subject)}\n{text}") if not re.search(r"\b(?:if|unless|once|until|when)\b|\?", part, re.IGNORECASE)]
    if any(_PAYS_YOU.search(part) for part in parts):
        return True
    if any(_YOUR_MONEY.search(part) for part in parts) and _COMES_TO_YOU.search(text):
        return True
    from controller_inbox.who_owes import sends_you_money

    return sends_you_money(subject, own)


def not_here_yet(subject: str, own: str) -> bool:
    """Whether the money is only announced: there is no cash to apply yet."""
    return any(_NOT_HERE_YET.search(part) for part in sentences(f"{subject}\n{own}") if re.search(r"\b(?:payment|payout|check|ach|wire|deposit|funds|it|arriv\w+)\b", part, re.IGNORECASE))


# Bills in other words ---------------------------------------------------------------------------------------------------

# A card's or a store's statement: what is owed stands beside the day it is due.
_OWED_FIGURE = when_used(
    r"\b(?:(?:statement|new|current|total|outstanding)\s+balance|(?:total\s+)?amount\s+(?:now\s+)?due|balance\s+due|total\s+due|(?:your\s+)?(?:new\s+)?bill(?:\s+total|\s+amount)?|total\s+amount\s+due|(?:current|new)\s+charges|(?:[a-z]+\s+)?fees?\s+(?:is\s+)?(?:now\s+)?due|(?<!\w )amount(?=\s*:))\b[\s:|]*(?:is\s+|of\s+)?" + _MONEY + r"\s*" + _NOT_ZERO,
    re.IGNORECASE,
)
_PAY_THEN = when_used(
    r"\b(?:payment\s+due(?:\s+(?:date|by|on))?|due\s+(?:date|by|on)|pay\s+by|(?:payment|fee|it)\s+(?:must\s+be|is\s+not|is|not)\s+received\s+by|due)\b[\s:|]*(?:is\s+)?(?:on\s+|by\s+)?" + _DAY_SAID, re.IGNORECASE
)
_OPENS_AND_CLOSES = when_used(r"\b(?:beginning|opening)\s+balance\b|\bdeposits\s+and\s+(?:credits|withdrawals)\b|\bstatement\s+period\b", re.IGNORECASE)


# A fee that something waits for, with the day to pay it by: "It will not be registered until the filing fee of
# £50.00 has been paid. Please pay by 30 December".
_WAITS_FOR_A_FEE = when_used(
    r"\bnot\b[^.!?]{0,80}?\b(?:until|unless)\s+(?:the|your|a|this)\s+(?:[a-z]+\s+){0,3}fee\s+of\s+" + _MONEY + r"\s*" + _NOT_ZERO + r"\s+(?:has\s+been|is)\s+(?:paid|received)",
    re.IGNORECASE,
)
_PLEASE_PAY_THEN = when_used(r"\bplease\s+pay\s+(?:it\s+|this\s+)?by\s+(?=" + _DAY_SAID + r"|\d{1,2}\s+[a-z]{3})", re.IGNORECASE)


def owes_by_a_day(text: str) -> bool:
    """Whether a notice or a statement names what is owed and the day to pay it by: "Statement balance: $14,208.66.
    Payment due date: January 8", "Total amount due $21,880.14, due by January 31". Not a bank account's statement."""
    text = _straight(text)
    if _WAITS_FOR_A_FEE.search(text) and _PLEASE_PAY_THEN.search(text):
        return True
    return bool(_OWED_FIGURE.search(text) and _PAY_THEN.search(text)) and not _OPENS_AND_CLOSES.search(text)


_MY_BILL = when_used(r"\b(?:here(?:'?s|\s+is|\s+are)|attached\s+is|this\s+is|sending(?:\s+you)?|below\s+is)\s+(?:my|our)\s+(?:[\w-]+\s+)?(?:bill|invoice)\b", re.IGNORECASE)
_A_TOTAL = when_used(r"\b(?:total|comes\s+to|altogether)\b[\s:=]*" + _MONEY + r"\s*" + _NOT_ZERO, re.IGNORECASE)


def sends_a_bill(own: str) -> bool:
    """Whether someone says that the file is their bill: "attached is my bill for August"."""
    return bool(_MY_BILL.search(_straight(own)))


def writes_out_a_bill(own: str) -> bool:
    """Whether someone writes their bill in the email itself: "heres my bill for the sidewalk ... total 2,850.00"."""
    text = _straight(own)
    return bool(_MY_BILL.search(text) and (_A_TOTAL.search(text) or _A_SUM.search(text)))


# Papers -----------------------------------------------------------------------------------------------------------------

_WAIVER = when_used(
    r"\bwaiver\s+(?:and|&)\s+release\b|\blien\s+(?:waiver|release)s?\b|\b(?:waiver|release)\s+of\s+(?:\w+\s+){0,2}?liens?\b|\b(?:un)?conditional\s+(?:\w+\s+){0,2}?(?:waiver|release)\b|\bfinal\s+waiver\b", re.IGNORECASE
)
_W9_FORM = when_used(r"\brequest\s+for\s+taxpayer\s+identification\b|\bform\s+w-?9\b|(?<![a-z])w[-_ ]?9(?!\d)", re.IGNORECASE)


def is_a_lien_waiver(name: str, text: str) -> bool:
    """Whether a file is a lien waiver, which names the invoice and the check it is given for: its name or its first
    lines say so."""
    return bool(_WAIVER.search(f"{re.sub(r'[_.-]+', ' ', name or '')}\n{(text or '')[:300]}"))


def is_a_w9(name: str, text: str) -> bool:
    """Whether a file is a W-9: a vendor's to be set up with, or a blank one to fill in."""
    return bool(_W9_FORM.search(f"{name}\n{(text or '')[:300]}"))


# A meeting said in words --------------------------------------------------------------------------------------------------

_GATHERS = when_used(r"\b(?:meeting|call|zoom|teams|sync|catch[\s-]?up|walk[\s-]?through|lunch|interview|conference|review|kick[\s-]?off|webinar|appointment|site\s+visit|training|stand[\s-]?up|1:1)\b", re.IGNORECASE)
_WHEN_IT_IS = when_used(
    r"\b(?:mon|tues?|wed(?:nes)?|thu(?:rs)?|fri|sat(?:ur)?|sun)(?:day)?\b|\btomorrow\b|\btoday\b|\b(?:jan|feb|mar|apr|may|june?|july?|aug|sept?|oct|nov|dec)[a-z]*\.?\s+\d{1,2}\b|\b\d{1,2}/\d{1,2}\b", re.IGNORECASE
)
_CLOCK = when_used(r"\b\d{1,2}(?::\d\d)?\s*[ap]\.?m\b|\bat\s+(?:noon|\d{1,2}(?::\d\d)?)\b(?!\s*(?:%|percent|per\b|each\b|[$€£]))|\b\d{1,2}:\d\d\b", re.IGNORECASE)


def sets_a_time(subject: str, own: str) -> bool:
    """Whether a short email is about when people meet: "Budget review Tuesday 10am", "moving the close meeting to
    Friday at 9"."""
    if len((own or "").split()) > 90:
        return False
    parts = [subject or "", *sentences(unwrap(own))]
    text = "\n".join(parts)
    return any(_GATHERS.search(part) and _WHEN_IT_IS.search(part) for part in parts) and bool(_CLOCK.search(text))


# One ask, one task ------------------------------------------------------------------------------------------------------

_BILL_VERB = when_used(r"\b(?:pay|remit|process|review|enter|code|post|see|find|view|open|check|schedule|submit|send|make|mail|wire|transfer|release)\b", re.IGNORECASE)
_OTHER_ASK = when_used(
    r"\b(?:approve|approval|sign|confirm|correct|revise|fix|hold|wait|not|don't|copy|copies|call|advise|let|answer|reply|respond|po|purchase\s+order|w-?9|waiver|certificate|update|change|which|who|why|receipts?|address|"
    r"complete|return|verify|provide|forward|split|void|cancel|credit|tell|ask|explain|account|statement)\b",
    re.IGNORECASE,
)


# "code it to 6100", "review the hours on it with Tomas": more than to enter it. So is what to pay of it ("the Dayton
# entity's share only", "half now", "less the deposit"), and to pay it after something.
_MORE_THAN_PAYING = when_used(
    r"\bto\s+(?:gl\s+|account\s+|job\s+)?\d{3,}|\b(?:with|against)\s+[A-Z]|\b(?:hours|quantit\w+|coding|job|jobs)\b|"
    r"\b(?:only|share|portion|half|partial(?:ly)?|part\s+of|less|minus|deduct\w*|except|excluding)\b|"
    r"\b(?:pay|process|enter|code|post|release)\s+(?:\w+\s+){0,2}(?:after|once)\b"
)


# "Please forward payment of $310.00 by Friday", "can you send the other $300?", "Action required: overdue balance on your
# account": the money asked for, in words another ask has too. Not with something else in one breath.
_FOR_THE_MONEY = when_used(
    r"\W*(?:(?:action|payment)\s+(?:required|needed|due)\W+)?(?:(?:please|kindly|(?:can|could|would|will)\s+you(?:\s+(?:please|kindly))?)\s+(?:send|forward|remit|mail|pay|submit|settle|arrange)\s+(?:(?:me|us|in|along)\s+)?"
    r"(?:(?:the|your|a|this|our)\s+)?(?:(?:full|other|remaining|outstanding|past[\s-]due|overdue|open|final|prompt)\s+)*(?:payment|balance|remainder|rest|amount|check|\$\s?\d)|(?:past[\s-]due|overdue|unpaid)\s+(?:balance|account|amount|charges?)\b)",
    re.IGNORECASE,
)
_WITH_IT = when_used(r"\b(?:and|or|but)\s+(?!(?:mail|remit|send|pay|avoid|include)\b)\w+|\b(?:confirm|copy|w-?9|certificate|waiver|sign\w*|call|reply|tell|know|instead|details|address)\b|;", re.IGNORECASE)


# "Please send payment or call with a date we can expect it": not to pay is no second job.
_OR_SAY_WHY = when_used(r",?\s+or\b(?![^\n]{0,200}\band\s+(?!(?:when|why|how|we|i)\b))(?=[^\n]{0,140}\b(?:when|why|dates?|expect\w*|status|questions?|if|arrange\w*|already)\b)[^.?!\n]{0,60}?\b(?:call|tell|let|advise|reply|contact)\b.*", re.IGNORECASE | re.DOTALL)
_GOT_IT = when_used(r"\W*(?:please|kindly)\s+(?:confirm|acknowledge)\s+(?:receipt|(?:that\s+)?you\s+(?:got|received)\s+(?:it|this))\b(?:\s+of\s+(?:this|the)\s+(?:e-?mail|invoice|message))?\W*", re.IGNORECASE)


# "Please confirm this one will make it into the October 9 payment run."
_IN_THE_RUN = when_used(r"(?:please\s+confirm|can\s+you\s+confirm)\s+(?:that\s+)?(?:this|it)(?:\s+one)?\s+will\s+(?:make\s+it\s+into|be\s+in|go\s+in(?:to)?)\s+[^.;?!\n]{0,40}\b(?:payment|check|pay)\s+run\b[.?!]?", re.IGNORECASE)


def only_about_the_bill(sentence: str) -> bool:
    """Whether a sentence beside a bill asks no more than to enter or pay it: "Please remit payment today to avoid a hold",
    "pay app 4 attached for your review". The task to enter the bill says as much."""
    text = _OR_SAY_WHY.sub("", whole) if _FOR_THE_MONEY.match(whole := _straight(sentence)) else whole
    if _MORE_THAN_PAYING.search(text):
        return False
    if _IN_THE_RUN.fullmatch(text.strip()) or _GOT_IT.fullmatch(text):
        return True
    if _FOR_THE_MONEY.match(text) and len(text.split()) <= 20 and not _WITH_IT.search(text):
        return True
    return bool((_BILL_VERB.search(text) or re.search(r"\bfor\s+your\s+(?:review|payment|processing)\b", text, re.IGNORECASE)) and not _OTHER_ASK.search(text) and not _ASKS.search(text))


# "send it by Wednesday", "need these before", "look it over": what the ask is about stands in another sentence.
_ASKS_FOR_IT = when_used(
    r"\b(?:send|resend|get|have|need|review|approve|confirm|sign|pay|check|look|finish|complete|return|fix|change|correct|post|enter|process|submit|forward|do|update|handle|void|chase(?:\s+(?:up|down))?|follow\s+up\s+(?:on|with)|take\s+care\s+of|look\s+at)\s+"
    r"(?:(?:me|us|over|at|into)\s+)?(?:it|this|them|these|those|that|both|one)\b(?=\s*(?:$|[.,;:!?)]|(?:by|before|when|so|if|or|and|to|for|back|over|in|on|at|as|asap|today|tomorrow|please|first|soon|until|with)\b))",
    re.IGNORECASE,
)


_FOR_AN_OK = when_used(r"^\W*(?:(?:i|we)\s+)?needs?\s+(?:your\s+)?(?:ok(?:ay)?|sign[\s-]?off|approval|signature|go[\s-]?ahead)\b(?!\s+(?:on|for|of)\b)", re.IGNORECASE)
_JUST_ANSWER = when_used(
    r"\W*(?:please|kindly)\s+(?:respond|reply|answer|advise|let\s+(?:me|us)\s+know)\b(?:[\s,]+(?:to|me|us|this|e-?mail|request|by|before|on|end|of|day|asap|soon|at|your|earliest|convenience|the|morning|afternoon|noon|week|"
    r"today|tomorrow|(?:mon|tues|wednes|thurs|fri|satur|sun)day|(?:jan|feb|mar|apr|may|june?|july?|aug|sept?|oct|nov|dec)[a-z]*|\d[\d:/-]*(?:[ap]m|st|nd|rd|th)?))*\W*",
    re.IGNORECASE,
)


def only_wants_an_answer(sentence: str) -> bool:
    """ "Please respond by December 22.": the task to approve or to reply says as much, on that day. """
    text = _straight(sentence)
    return len(text) < 120 and bool(_JUST_ANSWER.fullmatch(text))


def waits_on_a_word(sentence: str) -> bool:
    """Whether it only says that your answer or your ok is wanted ("Let me know which entries you need", "3 items need your
    decision"), or when "it" is needed: what "it" is, another sentence says."""
    text = _straight(sentence)
    return bool(_WANTS_WORD.search(text)) and (not _PLEASE.search(text) or bool(_JUST_ANSWER.match(text))) and not (_NEEDS.search(text) and not _NEEDS_IT_BY.search(text)) and not _WAITED_ON.search(text)


_CREDIT_TO_COME = when_used(r"\b(?:will|'ll|going\s+to|asked\s+(?:\w+\s+)?for|requested|waiting\s+(?:on|for)|need|send|expect(?:ing)?|get|issue)\b" + _REST + r"{0,60}?\bcredit\s+(?:memo|note)\b", re.IGNORECASE)


def credit_to_come(own: str) -> bool:
    """Whether a credit memo is only spoken of: promised ("I'll get a credit memo over next week") or asked for."""
    return any(_CREDIT_TO_COME.search(part) for part in sentences(_straight(own)))


_ON_ONE_ALREADY = when_used(r"\b(?:what(?:'s|\s+is)\s+the\s+status|any\s+(?:update|news|word)|where\s+(?:are\s+(?:we|you)|(?:does|do)\s+(?:this|we)\s+stand)|did\s+(?:you|this)\s+(?:get|go))\b", re.IGNORECASE)


def gives_the_invoice(own: str) -> bool:
    """Whether the words give an invoice as one is written (its number, its amount and its terms or due day), and not as
    one that is late: it is there to be entered, whatever is asked beside it."""
    text = _straight(own)
    return bool(_NUMBERED.search(text) and _A_SUM.search(text) and (_WHEN_DUE.search(text) or _NET_TERMS.search(text)) and not _LATE.search(text))


def chases_an_invoice(subject: str, own: str) -> bool:
    """Whether someone asks after an invoice they sent: when it is paid, or "What's the status?" under its subject. One that gives
    the invoice's number and its amount is left out: if that invoice never came, this is all there is of it."""
    text = _straight(own)
    if _NUMBERED.search(text) and _A_SUM.search(text):
        return False
    return asks_when_paid(subject, own) or bool(re.search(r"\binvoice\b", subject or "", re.IGNORECASE) and any(_ON_ONE_ALREADY.search(part) and _ASKS.search(part) for part in sentences(text)))


def says_nothing_alone(sentence: str) -> bool:
    """ "Can you send it by Wednesday?" names nothing: as a task it needs the subject beside it. """
    return len(sentence.split()) <= 13 and bool(_ASKS_FOR_IT.search(_straight(sentence)) or _FOR_AN_OK.search(_straight(sentence)))


# Weak signs that a person wants something of the reader, though no sentence asks outright: "I'd like to have this wrapped up
# before the 5th", "it's stuck until you're back", "your call". Any one of them brings the email up, unless it also says that
# nothing is wanted: an email too many on the page is a smaller fault than one that was filed away.
_LEANS = when_used(
    r"\byou(?:'ll|\s+will|\s+may|\s+might)?\s+(?:(?:\w+\s+)?(?:need|want)\s+to|should|must|have\s+to|(?:'ve|have)\s+got\s+to|still\s+(?:owe|have|need))\b|\b(?:unless|until|till|whenever|as\s+soon\s+as|once)\s+(?:i\s+hear|we\s+hear|you(?:'re|\s+(?!see\b|need\b|want\b))|your)|"
    r"\b(?:i|we)(?:'d|\s+would)\s+(?:really\s+)?(?:like|love|appreciate|rather|need|prefer)\b|\b(?:hoping|wondering|was\s+going\s+to\s+ask|need\s+(?:a\s+hand|help|you|someone|somebody))\b|"
    r"\b(?:your\s+(?:call|thoughts?|say|pick|take|move|side)|up\s+to\s+you|say\s+the\s+word|(?:ok|okay|fine|good|works?)\s+(?:with|by|for)\s+you|on\s+your\s+(?:desk|chair|plate|list|end)|in\s+your\s+court|over\s+to\s+you)\b|"
    r"\b(?:still\s+(?:need|missing|haven't|hasn't|waiting|open|outstanding|don't\s+have|no\s+word)|(?:is|are|it's|we're|i'm)\s+(?:stuck|missing|on\s+hold|held\s+up|blocked|short)|haven't\s+(?:heard|seen|received|gotten|got)|doesn't\s+(?:match|add\s+up|tie|look\s+right)|can't\s+find)\b|"
    r"\b(?:deadline|due\s+back|asap|urgent)\b",
    re.IGNORECASE,
)
# Something is wrong, or can't go on: told to the reader, it is the reader's, unless the email says that it is over.
_TROUBLE = when_used(
    r"\b(?:wrong(?!\s+(?:thread|person|button|window))|incorrect|missing|blank|unsigned|unpaid|overdue|rejected|declined|bounced|returned|paused|stopped|stuck|broken|disputed?|invalid|expired|short\s+(?:by|on|\$)|off\s+by|"
    r"(?:isn't|aren't|wasn't|not|never)\s+(?:been\s+)?(?:signed|dated|filled|attached|included|approved|entered|posted|paid|recorded|coded|filed)|"
    r"(?:won't|can't|cannot|can\s+not|couldn't|unable\s+to|not\s+able\s+to)\s+(?!wait\b|believe\b|thank\b|be\s+(?:in|there|reached)\b|make\s+it\b|come\b|say\b|stress\b)\w+|(?:didn't|did\s+not|don't|doesn't)\s+(?:make|order|match|recognize|tie|have\s+(?:a|the|your)|agree|show|see)|"
    r"without\s+(?:a|the|your|it|one|them|that)|(?:has|have)\s+to\s+come\s+from\s+you|should\s+(?:(?:have\s+)?(?:been|go|gone)|be\s+(?!there\b|here\b|in\b|with\b|ready\b|able\b|good\b|fine\b|ok\b|back\b))|belongs?\s+(?:to|in|on)|"
    r"you(?:'re|\s+are)\s+the\s+(?:one|person)|asking\s+for\s+you|for\s+(?:your\s+)?review|(?:i|we)\s+want\s+to\s+\w+\s+(?:\w+\s+){0,3}?by|(?:wants?|asked|needs?)\s+to\s+know|supposed\s+to|(?<!we )(?<!i )(?<!you )(?<!no )needs\s+(?!to\b|no\b|nothing\b)\w+|(?:down|up)\s+to\s+\$|still\s+(?:has|shows?|says|\$|at\s+\$)|that's\s+you|if\s+(?:we|you)\s+miss|waiting\s+(?:here|at|in|for\s+you)|(?:once|when|until|after)\s+(?:we|i)\s+(?:have|get|receive)\s+(?:it|them|this|that|the|your)|problem\s+with|(?:dismissed|dissolved|forfeited))\b",
    re.IGNORECASE,
)
_NOT_WANTED = when_used(
    r"\b(?:fyi|f\.y\.i|for\s+your\s+(?:records?|files?|information|reference)|just\s+(?:so|to\s+let)\s+you|no\s+(?:rush\s+and\s+no|need|worries|prep)|never\s*mind|all\s+(?:set|good|done|clear)|(?:don't|do\s+not|doesn't)\s+(?:need|have)\s+(?:to\s+)?(?:anything|do|you|reply)|"
    r"nothing\s+(?:\w+\s+){0,2}?(?:needed|required|left|to\s+do|else|outstanding|more|further|from\s+you)|(?:that's|thats|that\s+is)\s+(?:all|everything|exactly|perfect|what)|(?:we're|we\s+are)\s+good|(?:hi|hello|hey|dear|morning)\s+(?:all|everyone|everybody|team|folks)|"
    r"^(?:all|team|everyone|everybody|folks)\s*[,:!])",
    re.IGNORECASE | re.MULTILINE,
)


# "I'll send the receipt when I get it": the sender's own promise. Not "we'll ship the parts when we get it", which may wait for a PO.
_THEIR_PROMISE = when_used(
    r"\b(?:i|we)(?:'ll|\s+will)\s+(?:send|forward|bring|scan|pass|get|drop|e-?mail)\s+(?:you\s+)?(?:(?:the|a|an|its|their)\s+(?:\w+\s+)?(?:receipts?|invoice|bill|copy|quote|report|photos?|pictures?|paperwork|tickets?|estimate)|it|them)"
    r"(?:\s+(?:to\s+you|over|along|on|in|off))?\s+(?:when|once|as\s+soon\s+as|after)\s+(?:i|we)\s+(?:get|have|receive)\s+(?:it|them)\s*(?:$|[.!,])", re.IGNORECASE)


def leans_on_you(subject: str, own: str) -> str:
    """The first sentence with a weak sign that something is wanted of the reader, or ""."""
    text = _straight(unwrap(own))
    if _NOT_WANTED.search(f"{_straight(subject)}\n{text}") or sells(own) or _SELLS.search(text) or only_thanks(subject, own):
        return ""
    over = bool(re.search(r"\b(?:fixed|sorted|solved|resolved|corrected|found\s+(?:it|them|the|his|her)|scratch\s+that|good\s+news|no\s+longer|took\s+care|taken\s+care|moved\s+(?:it|them)|by\s+mistake|back\s+(?:up|to\s+normal))\b", text, re.IGNORECASE))
    return next((part for part in sentences(text)[:40] if len(part) <= 400 and (_LEANS.search(part) or (not over and _TROUBLE.search(_THEIR_PROMISE.sub(" ", part)))) and not _ONLY_IF.search(part) and not _FOR_QUESTIONS.search(part)), "")


# A notice from a system says how things stand: something still open ("pending", "not received", "expires", "rejected") is for
# the reader, unless it adds that nothing is needed, or its subject says that it is over.
_LEFT_OPEN = when_used(
    r"\b(?:pending|awaiting|waiting\s+(?:for|on)|outstanding|incomplete|missing|overdue|past\s+due|not\s+(?:yet\s+)?(?:\w+\s+)?(?:received|submitted|completed|filed|approved|signed|paid|enrolled|on\s+file|matched?|cleared|verified|acknowledged)|"
    r"unable\s+to|couldn't|could\s+not|failed|rejected|declined|returned|suspended|paused|stopped|on\s+hold|until\s+you|past\s+its|expired|will\s+expire|expires\s+(?:on|in)|(?:is|are)\s+(?:now\s+)?(?:due|required|needed|open)|requires?\s+(?:your|a|an|action|attention)|"
    r"needs?\s+(?:your|to\s+be|attention)|respon(?:d|se)\s+(?:by|due|needed|required)|due\s+(?:date|by|on)|deadline|no\s+later\s+than|must\s+be)\b",
    re.IGNORECASE,
)
_IS_OVER = when_used(
    r"\b(?:accepted|approved|processed|issued|mailed|posted|filed|finished|finalized|installed|completed?|confirm(?:ed|ation)|shipped|delivered|scheduled|received|receipt|renewed|enrolled|resolved|closed|on\s+(?:the|its)\s+way|out\s+for\s+delivery|will\s+be\s+(?:drafted|debited|charged|mailed|sent)|drafted\s+automatically|canceled|cancelled|maintenance|out\s+of\s+(?:the\s+)?office|"
    r"(?:statement|report|document|invoice)s?\s+(?:is|are)\s+(?:now\s+)?(?:ready|available)|no\s+(?:reply|problems?|issues?|exceptions?|change))\b",
    re.IGNORECASE,
)


_NOW_OVER = when_used(
    r"^[^\w\n]*(?:(?:new|current|present)\s+)?(?:\w+\s+)?status\s*:?\s*(?:is\s+)?(?:now\s+)?(?:issued|approved|closed|completed?|resolved|paid(?:\s+in\s+full)?|granted|active|accepted|passed|delivered)[^\w\n]*$", re.IGNORECASE | re.MULTILINE)
# What a good status doesn't settle: a sum or a paper still to come.
_STILL_WANTED = when_used(r"\b(?:amount|balance|payment)\s+due\b|\bdue\s+date\b|\b(?:is|are)\s+(?:still\s+)?missing\b", re.IGNORECASE)


def _status_ends_it(own: str) -> bool:
    return bool(_NOW_OVER.search(own)) and not _STILL_WANTED.search(own)


_PAY_LINE = when_used(
    r"\bpayments?\s+(?:is\s+|are\s+)?due\b|\bpay\s+(?:this\s+(?:bill|amount)\s+)?(?:by|before|on\s+or\s+before)\s+(?:the\s+)?" + _DAY_SAID + r"|(?:^|[.\d]\s+)due\s+(?:date\W{0,3})?(?:on\s+|by\s+)?" + _DAY_SAID
    + r"|\bterms\s+(?:are|is|:)\s*net\b|\bcame\s+to\s+(?:\$\s?)?\d",
    re.IGNORECASE | re.MULTILINE,
)
_HOW_TO_PAY = when_used(
    r"\blate\s+(?:fees?|charges?|payments?)\b|\b(?:avoid|stop|prevent)\s+(?:\w+\s+){0,2}?(?:interest|penalt\w+|fees?|charges?)\b|\b(?:mail|send|drop\s+off|leave)\s+(?:me\s+|us\s+)?(?:a|the|your|it|my)\s*(?:check|payment)?\s+(?:to|with|at|payable)\b|\bchecks?\s+(?:payable\s+)?to\b|\bpayable\s+to\b|\bcoupon\b|\bremit\b|\bpay\s+(?:online|by\s+(?:phone|mail|check|card))\b",
    re.IGNORECASE,
)


def charges_you(subject: str, own: str) -> bool:
    """Whether somebody bills the reader without the word: a sum, when it is to be paid and how ("The assessment is $375.00.
    Payment is due October 5. A late fee applies after")."""
    text = _straight(unwrap(own))
    if not (_PAY_LINE.search(_straight(own)) and _HOW_TO_PAY.search(text)) or pays_itself(own) or paid_already(subject, own) or pays_you(subject, own) or _SELLS.search(text) or _OPENS_AND_CLOSES.search(text):
        return False
    return bool(_A_SUM.search(text) or re.search(r"\bcame\s+to\s+\d", text, re.IGNORECASE)) and not re.search(r"\bwill\s+be\s+(?:drafted|debited|charged|withdrawn)\b", text, re.IGNORECASE)


def says_it_is_over(subject: str, own: str) -> bool:
    """Whether a notice gives a status that ends the matter ("New status: ISSUED"), and names nothing that must be done."""
    return _status_ends_it(own) and not leaves_open(subject, own) and not duty(subject, own)


def leaves_open(subject: str, own: str) -> str:
    """The first line of a system's notice that says something is still open, or ""."""
    text = _straight(unwrap(own))
    if sells(own) or _NOT_WANTED.search(text) or _NOTHING_WANTED.search(text) or _IS_OVER.search(_straight(subject)) or pays_itself(own) or paid_already(subject, own):
        return ""
    # "New status: ISSUED": the conditions printed under it are no open matter, only what must be done is.
    left_open = _MUST_DO if _status_ends_it(own) else _LEFT_OPEN
    return next(
        (part for part in sentences(f"{_straight(subject)}\n{text}")[:60] if len(part) <= 400 and left_open.search(part) and not _NO_DUTY.search(part) and not _ONLY_IF.search(part) and not _IS_OVER.search(part) and not _FOR_QUESTIONS.search(part)), ""
    )


# Money a colleague laid out and wants back.
_LAID_OUT = when_used(
    r"\b(?:my\s+own\s+(?:card|money|pocket|credit\s+card)|(?:my|a)\s+personal\s+(?:card|credit\s+card|account|visa)|out\s+of\s+(?:my\s+(?:own\s+)?)?pocket|(?:i|we)\s+(?:paid|bought|covered|fronted|picked\s+up)|mileage|my\s+(?:card|visa|amex)|i\s+put\s+(?:it|this|them)\s+on\s+my)\b",
    re.IGNORECASE,
)
_WANTS_IT_BACK = when_used(
    r"\b(?:reimburs\w*|pay\s+me\s+back|paid\s+back|get\s+(?:(?:my\s+|the\s+)?money|it|this|that)\s+back|refund\s+me|owed\s+to\s+me|owes?\s+me|(?:cut|get)\s+me\s+(?:a|my)\s+check|add\s+(?:it|this|that)\s+to\s+my\s+(?:next\s+)?(?:pay\s?check|check|pay))\b", re.IGNORECASE
)


def wants_money_back(own: str) -> bool:
    """Whether a colleague asks to be paid back what they laid out: "I paid the permit on my own card, $85. Can I get
    reimbursed?" Not thanks for having been, nor a company card."""
    text = _straight(unwrap(own))
    if not _LAID_OUT.search(text) or re.search(r"\bcompany\s+card\b", text, re.IGNORECASE) or _NOT_WANTED.search(text):
        return False
    return any(_WANTS_IT_BACK.search(part) and not re.search(r"\b(?:thanks?|thank\s+you|got|received|was|were|already|policy)\b", part, re.IGNORECASE) for part in sentences(text))


_BESIDE = when_used(r"\b(?:also|another\s+(?:thing|question)|one\s+(?:more|other|last)\s+(?:thing|question|item)|(?:on\s+a\s+)?separate(?:ly|\s+note)|second(?:ly|\s+question|\s+thing)?[,:]|while\s+i\s+have\s+you|unrelated)\b", re.IGNORECASE)


# A sentence that only asks after what another one asks for: "Could you send it by Friday?", "Does that work?"
_OF_THE_SAME = when_used(r"\b(?:can|could|would|will)\s+you\s+(?:(?:please|also|just|kindly)\s+)*[a-z]+\s+(?:(?:me|us)\s+)?(?:it|them|this|that|these|those|one|both)\b|\bplease\s+[a-z]+\s+(?:it|them|this|that|these|those)\b", re.IGNORECASE)


def several_asks(own: str) -> bool:
    """Whether an email asks for more than one thing and says so itself: "also", "and can you", "two things". A second
    sentence about the same thing, a courtesy and "if you have questions" are not counted."""
    text = _straight(own)
    parts = [part for part in sentences(text) if len(part) <= 400 and not _ONLY_IF.search(part) and not _FOR_QUESTIONS.search(part)]
    asks = [part for part in parts if _is_asked(part) or wants_work(part) or asks_for_something(part)]
    if not asks:
        return False
    if any(len(asks_apart(part)) > 1 for part in asks if wants_work(part) or asks_for_something(part)) or any(_AND_ALSO_ASKS.search(part) for part in asks) or any(_SOME_THINGS.search(part) for part in parts):
        return True
    return any(_AND_ANOTHER.search(part) and not _OF_THE_SAME.search(part) and (part in asks or _WANTED_TOO.search(part)) for part in parts[1:])


# A second ask joined to the first, and one that opens by saying it is another.
_AND_ALSO_ASKS = when_used(r"\b(?:and|,)\s+(?:also\s+(?:can|could|would|will)\s+you|(?:can|could|would|will)\s+you\s+also|also\s+(?:please\s+)?(?:let|tell|send|drop|confirm|check|update)\b|\b(?:can|could|would|will)\s+you\b[^?\n]{0,160}\band\s+(?:drop|tell|let|send)\s+(?:me|us)\b)", re.IGNORECASE)
_WANTED_TOO = when_used(r"\b(?:need|send|please)\b|\?\s*$", re.IGNORECASE)
_AND_ANOTHER = when_used(r"^\W*(?:(?:and|oh)[\s,]+)?(?:also|one\s+(?:more|other)\s+thing|another\s+thing|second(?:ly)?|separately)\b|\b(?:can|could|would|will)\s+you\s+also\b", re.IGNORECASE)


def questions_beside(own: str) -> list[str]:
    """The questions a person puts beside the first thing they ask, and says so: "Does the camp count? Also, are we ok for
    October?" Each waits for its own answer."""
    parts = sentences(own)
    found, asked_before = [], False
    for n, part in enumerate(parts):
        question = _is_asked(_straight(part))
        if question and asked_before and (_BESIDE.search(part) or _BESIDE.search(parts[n - 1])):
            found.append(part)
        asked_before = asked_before or question or asks_for_something(part)
    return found


def wants_nothing(own: str) -> bool:
    """Whether an email says outright that nothing is needed: "fyi", "for your records", "no action required"."""
    text = _straight(unwrap(own))
    return bool(_NOT_WANTED.search(text) or _NOTHING_WANTED.search(text))


def says_nothing_is_wanted(subject: str, own: str) -> bool:
    """Whether an email tells how things stand ("fyi", "all set", "received", "shipped", "thanks") and leaves it there."""
    text = _straight(unwrap(own))
    return bool(_NOT_WANTED.search(text) or _NOTHING_WANTED.search(text) or _IS_OVER.search(f"{_straight(subject)}\n{text}") or re.search(r"\bthank(?:s\b(?!\s*(?:$|[,.!]?\n))|\s+you\s+(?:so|for|very)\b)|\blife\s?saver\b", text, re.IGNORECASE))


# How news sounds: something was done, came, works or is as it should be; the writer's own plan or absence; something for
# everybody. What a person writes to the reader and that sounds like none of these is most often left for the reader.
_HOW_IT_WENT = when_used(
    r"\b(?:went|ran|came|arrived|landed|finished|agreed|counted|dropped|gave|took|told|spoke|talked|met|moved|swapped|changed|updated|added|sent|bought|picked|found|got|saw|heard|loved|liked|fixed|sorted|handled|cleared|matched|tied|"
    r"(?:is|are|was|were|has\s+been|have\s+been|it's|they're)\s+(?:now\s+|all\s+|already\s+|both\s+|finally\s+)*(?:done|set|open|in|up|back|here|ready|live|fine|good|great|complete|finished|over|closed|available|online|attached|booked|dismissed|dropped|settled|paid|signed|installed|running|working)|"
    r"works?\s+(?:now|again|fine|great)|already|welcome|congrat\w*|good\s+news|great\s+news|see\s+you|talk\s+soon|have\s+a\s+(?:great|good|nice)|looking\s+forward|nice\s+(?:work|job)|last\s+day)\b",
    re.IGNORECASE,
)
_OWN_PLAN = when_used(
    r"\b(?:i|we|he|she|they|it)(?:'ll|\s+will|\s+may|\s+might|(?:'m|'re|\s+am|\s+are|'s|\s+is)\s+(?:going\s+to|out|off|away|in|at|on|running|heading|taking|planning|working))\b|\bwill\s+be\b|\b(?:running\s+late|start\s+without|reminder|lunch|birthday|cake|potluck|party|"
    r"holiday|break\s*room|fridge|office\s+(?:is|will|closed)|parking|taco|coffee|if\s+you\s+(?:ever|want|like|can't)|(?:our|dear)\s+(?:customers?|members?|clients?|tenants?|friends)|read\s+(?:our|more)|online)\b",
    re.IGNORECASE,
)


_TO_EVERYBODY = when_used(r"\b(?:dear|hello|hi|to|attention)\s+(?:all\s+)?(?:our\s+)?(?:valued\s+)?(?:customers|members|clients|tenants|friends|neighbou?rs|owners|vendors|suppliers|subscribers|residents|guests)\b", re.IGNORECASE)


def to_everybody(own: str) -> bool:
    """Whether it is a letter to all customers or tenants at once."""
    return bool(_TO_EVERYBODY.search(_straight(own)[:400]))


# "I put it on the company card today so it's all paid", "coded and paid already".
_LAID_TO_REST = when_used(
    r"\b(?:it's|its|they're|theyre|it\s+is|they\s+are|this\s+is|is|are|was|were)\s+(?:already|all)\s+(?:been\s+)?(?:paid|settled|taken\s+care\s+of|handled)\b|\balready\s+(?:paid|settled)\s+(?:for\b|it\b|them\b|with\b|on\b|by\b)", re.IGNORECASE)


def paid_and_told(own: str) -> bool:
    """Whether a colleague tells that something was bought or settled and is paid, and asks nothing about it."""
    text = _straight(unwrap(own))
    return any(_LAID_TO_REST.search(part) and not re.search(r"\b(?:not|never|if|until|unless|twice|wrong|but)\b|n't\b|\?", part, re.IGNORECASE) for part in sentences(text)) and not (
        re.search(r"\b(?:due|balance|owe[ds]?)\b", text, re.IGNORECASE) or open_question(own) or requests(own) or asks_approval(own) or wants_money_back(own) or leans_on_you("", own))


_ALL_TIES = when_used(r"\b(?:all|it|they|everything|now|rec|bank|balances?|we)\s+(?:now\s+)?(?:ties|tie|tied|balances|balanced|agrees|reconciles|reconciled|matches)\b(?:\s+(?:now|out|again|to\s+the\s+penny))?|\b(?:all|now)\s+(?:reconciled|balanced|matched)\b", re.IGNORECASE)


def found_and_ties(subject: str, own: str) -> bool:
    """Whether a colleague tells that a difference is found and the account agrees now ("found it, it was the voided check.
    all ties now"), and leaves nothing open."""
    text = _straight(unwrap(own))
    return bool(_ALL_TIES.search(text)) and not re.search(r"\b(?:not|but|except|until|if|once|still|almost|unless|need\w*|please|should|when)\b|n't\b|\?", text, re.IGNORECASE)


def is_news(subject: str, own: str) -> bool:
    """Whether a person's email sounds like news: how something went, what the writer will do, something for everybody."""
    text = _straight(unwrap(own))
    return says_nothing_is_wanted(subject, own) or bool(_HOW_IT_WENT.search(text) or _OWN_PLAN.search(text))


_WAYS_TO_PAY = when_used(r"\b(?:venmo|zelle|paypal|cash|checks?|card|wire|ach)\b" + _REST + r"{0,30}?\b(?:is\s+fine|works|is\s+ok|are\s+fine|to\s+(?:me|us)|either)\b|\b(?:you\s+can|please|pls|just|could\s+you|can\s+you)\s+(?:just\s+)?(?:drop|mail|send|leave|cut|write)\s+(?:(?:me|us)\s+)?(?:(?:a|the|my)\s+check\b|it\s+to\b)", re.IGNORECASE)
_THE_PRICE = when_used(r"\b(?:total|each|comes?\s+to|came\s+to|altogether|that's|deposit|balance|owe|owed|for\s+the\s+(?:job|work))\b", re.IGNORECASE)


def says_what_to_pay(own: str) -> bool:
    """Whether someone names what their work costs and how they take the money: "175 each so 350 total. Check is fine"."""
    text = _straight(unwrap(own))
    said = _THE_PRICE.search(text) and any(_WAYS_TO_PAY.search(part) and not part.rstrip().endswith("?") for part in sentences(text)) and (_A_SUM.search(text) or re.search(r"\b\d{2,6}(?:\.\d\d)?\s+(?:total|each|altogether|even)\b", text, re.IGNORECASE))
    return bool(said) and not re.search(r"\b(?:received|got|came\s+through|paid|thanks\s+for\s+the|your\s+(?:refund|credit)|(?:we|i)(?:'ll|\s+will|'m|\s+am|\s+can|'ve)|your\s+(?:invoice|bill|draw|pay\s+app))\b", text, re.IGNORECASE)
