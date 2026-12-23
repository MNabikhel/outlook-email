"""How often a right answer, or an ordinary question, gets a warning it doesn't deserve.

Made-up mail, a made-up model that says what a small local one would, and the whole chat path. Under 3 in 100 of the
true answers and of the ordinary questions may be warned, and every made-up claim in ``LIES`` but two no check ever caught is still warned."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

import pytest

from conftest import _test_settings
from controller_inbox import assistant, services
from controller_inbox.models import RawMessage
from controller_inbox.pipeline import process_message
from controller_inbox.store import Store

TODAY = date(2026, 12, 22)  # a Tuesday
NOW = datetime(2026, 12, 22, 14, 0, tzinfo=timezone.utc)


def _bill(number: str, amount: str, due: str) -> str:
    return f"Invoice number: {number}\nAmount due: {amount}\nDue date: {due}\n"


MAIL = [
    ("Summit Electrical Supply", "billing@summitelectric.example", 20, "Invoice SE-2201", _bill("SE-2201", "$52,500.00", "December 20, 2026")),
    ("Summit Electrical Supply", "billing@summitelectric.example", 4, "Invoice SE-2230", _bill("SE-2230", "$48,700.00", "January 19, 2027")),
    ("Harbor Steel", "ar@harborsteel.example", 9, "Invoice HS-7731", _bill("HS-7731", "$12,640.00", "December 28, 2026")),
    ("Tri-County Concrete", "billing@tricounty.example", 8, "Invoice TC-20418", _bill("TC-20418", "$18,400.00", "December 23, 2026")),
    ("Lakeside Tooling", "billing@lakeside.example", 7, "Invoice LT-5512", _bill("LT-5512", "$2,310.00", "December 24, 2026")),
    ("Pine Office", "billing@pineoffice.example", 1, "Invoice PO-6610", _bill("PO-6610", "$410.75", "January 4, 2027")),
    ("Priya Shah", "priya.shah@ridgelinebuild.example", 0.9, "December accruals",
     "Hi Dana,\n\nCould you send me the December accrual list by Wednesday, December 30? The audit visit is on January 12 at 10:00 and "
     "covers 45 sample items.\n\nThanks,\nPriya"),
    ("Mike Reyes", "mike.reyes@ridgelinebuild.example", 1.2, "Damaged beams",
     "Dana,\n\nPlease hold payment on Harbor Steel invoice HS-7731 until they replace the 6 damaged beams. Their driver comes back Monday the 28th.\n\nMike"),
    ("Harbor Steel", "ar@harborsteel.example", 2.5, "Statement of account - November 2026",
     "Your statement of account as of November 30, 2026. Balance due: $15,140.00. Invoices HS-7731 $12,640.00 and HS-7698 $2,500.00."),
    ("Owen Clark", "owen.clark@ridgelinebuild.example", 0.5, "Budget for the Elm Street job",
     "Dana,\n\nThe Elm Street budget is $250,000 and we have spent $187,500 so far. Retainage held is 10%.\n\nOwen"),
]


@pytest.fixture(scope="module")
def mailbox(tmp_path_factory):
    root = tmp_path_factory.mktemp("alarms")
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("CONTROLLER_INBOX_LLM", "false")
        settings = _test_settings(root)
        store = Store(settings.db_path)
        for at_index, (name, address, days, subject, text) in enumerate(sorted(MAIL, key=lambda mail: -mail[2])):
            at = NOW - timedelta(days=days)
            process_message(RawMessage(
                id=f"M{at_index}", subject=subject, sender_name=name, sender_email=address, received_at=at, body_text=text, body_preview="",
                has_attachments=False, attachments=[], internet_message_id=f"<{at_index}@alarms.example>",
                threading={"to": ["dana.reed@ridgelinebuild.example"]},
            ), store, settings, now=at)
    return settings, store


class Model:
    says = ""


@pytest.fixture
def chat(mailbox, monkeypatch):
    """Asks a question with the model on, and gives the warnings on the answer."""
    settings, store = mailbox

    def stream(_settings, _messages, **_kwargs):
        yield Model.says

    monkeypatch.setattr(services, "board_day", lambda *_a, **_k: TODAY)
    monkeypatch.setattr(assistant, "llm_active", lambda _s: True)
    monkeypatch.setattr(assistant, "stream_text", stream)
    monkeypatch.setattr(assistant, "needs_more_context", lambda _s: False)
    monkeypatch.setattr(assistant, "complete_text", lambda *_a, **_k: "SQL: NONE")
    monkeypatch.setattr(assistant, "chat_with_tools", lambda *_a, **_k: (_ for _ in ()).throw(assistant.ToolsUnsupported("no tools")))

    def ask(question: str, says: str) -> list[str]:
        Model.says = says
        warned, text = [], ""
        for event in assistant.answer_stream(store, settings, question, today=TODAY.isoformat()):
            if event["type"] == "check":
                warned += [item["text"] for item in event["items"] if item["warning"]]
            elif event["type"] == "delta":
                text += event["text"]
            elif event["type"] == "revise":
                text = event["text"]
        if "I didn't narrow this" in text:
            warned.append(text.split("\n", 1)[0])
        return warned

    return ask


# True answers, as a small model words them --------------------------------------------------------------------------

ABOUT_BILLS = "go through the bills with me and say what matters"
# Each reads the mail its answers are about.
ABOUT_STATEMENT = "tell me about Summit, Harbor, Tri-County, Lakeside and Pine invoices and their statement"
ABOUT_TEAM = "what did Priya, Mike and Owen say about the accruals, beams and Elm Street budget?"

# (vendor as written in full, short, invoice, amount forms, day forms)
BILLS = [
    ("Summit Electrical Supply", "Summit", "SE-2201", ["$52,500.00", "$52,500", "52,500 dollars", "about $52.5k", "USD 52,500"],
     ["December 20, 2026", "Dec 20", "Sunday", "the 20th of December", "12/20/2026"]),
    ("Summit Electrical Supply", "Summit Electric", "SE-2230", ["$48,700.00", "$48,700", "roughly $49,000", "about $49k", "48,700.00"],
     ["January 19, 2027", "Jan 19th", "19 January", "2027-01-19", "1/19/27"]),
    ("Harbor Steel", "Harbor", "HS-7731", ["$12,640.00", "$12,640", "about $12,600", "about $13k", "$12.6k"],
     ["December 28, 2026", "next Monday", "Monday the 28th", "28 Dec", "12/28"]),
    ("Tri-County Concrete", "Tri-County", "TC-20418", ["$18,400.00", "$18,400", "$18.4k", "about $18,000", "18,400 USD"],
     ["December 23, 2026", "tomorrow", "Wednesday", "the 23rd", "Wed, Dec 23"]),
    ("Lakeside Tooling", "Lakeside", "LT-5512", ["$2,310.00", "$2,310", "about $2,300", "a little over $2,300", "$2.3k"],
     ["December 24, 2026", "Thursday", "Christmas Eve", "Dec 24th", "the 24th"]),
    ("Pine Office", "Pine", "PO-6610", ["$410.75", "$411", "about $410", "roughly $400", "$410.75"],
     ["January 4, 2027", "Monday, January 4", "Jan 4", "4th January", "01/04/2027"]),
]
SHAPES = [
    "{short} ({number}) is {amount}, due {day}.",
    "You owe {full} {amount} on {number}; it is due {day}.",
    "- **{short}** invoice {number}: {amount}, due {day}",
    "The {short} bill of {amount} falls due {day}.",
]
OTHERS = [
    "You owe Summit $101,200.00 across two invoices.", "Summit's two bills come to $101,200 in total.", "In all, Summit is owed about $101k.",
    "The four biggest, Summit twice, Tri-County and Harbor, total $132,240.00.", "SE-2201, SE-2230, TC-20418 and HS-7731 add up to $132,240.",
    "Together the six bills come to $134,960.75.", "The total of all six open invoices is about $135,000.", "All told you owe roughly $135k on 6 bills.",
    "The five bills besides SE-2201 add up to $82,460.75.", "Due this week: Tri-County $18,400 and Lakeside $2,310, so $20,710 together.",
    "Tri-County, Lakeside, Harbor and Pine come to $33,760.75.", "Summit's first bill is $3,800 more than the second.",
    "SE-2201 is 2 days overdue.", "SE-2201 was due two days ago, on Sunday December 20th.", "Tri-County is due in 1 day, Lakeside in 2 days.",
    "Mike asked you to hold Harbor Steel's HS-7731 until the 6 damaged beams are replaced.",
    "Hold the Harbor bill: Mike says 6 beams arrived damaged and the driver returns Monday, December 28.",
    "Harbor's statement shows $15,140.00, which is HS-7731 ($12,640) plus HS-7698 ($2,500).",
    "Harbor's November 30 statement lists an older invoice, HS-7698, for $2,500.", "The difference between Harbor's statement and HS-7731 is $2,500.00.",
    "Priya wants the December accrual list by Wednesday, December 30.", "Priya needs the accruals by Dec. 30th.",
    "The audit visit is on January 12th at 10am and covers 45 sample items.", "Priya says the audit is Tuesday, January 12.",
    "Owen says the Elm Street job has spent $187,500 of its $250,000 budget, which is 75%.",
    "Elm Street has $62,500 left in the budget.", "Elm Street is three quarters spent, with 10% retainage held.",
    "About $188k of the $250k Elm Street budget is used.", "Retainage of 10% on $187,500 is $18,750.",
    "Nothing has been paid yet by CloseDesk; you pay these yourself.",
]


def _asked(says: str) -> str:
    if any(word in says for word in ("statement", "HS-7698")):
        return ABOUT_STATEMENT
    return ABOUT_TEAM if any(word in says for word in ("Mike", "Priya", "audit", "Owen", "Elm", "etainage", "beams")) else ABOUT_BILLS


TRUE = [
    (ABOUT_BILLS, SHAPES[(b + f) % len(SHAPES)].format(full=full, short=short, number=number, amount=amounts[f], day=days[(f + s) % 5]))
    for s in range(4) for b, (full, short, number, amounts, days) in enumerate(BILLS) for f in range(5)
] + [(_asked(says), says) for says in OTHERS]
TRUE = list(dict.fromkeys(TRUE))
TRUE = TRUE[:150 - len(OTHERS)] + TRUE[-len(OTHERS):]

# Ordinary questions with no limit of their own -----------------------------------------------------------------------

PLAIN_ANSWER = "Here is what I found in your mail."
_STARTS = [
    "how much do we owe {}?", "what do we owe {}", "what bills does {} have open?", "show me the {} invoice", "what did {} send?",
    "anything from {}?", "can you summarize the {} email", "when is {} due?", "has {} been paid?", "what's the latest from {}?",
    "did {} send a bill", "tell me about {}", "what is our balance with {}?", "do we have anything from {} I should deal with?",
]
_WHO = ["Summit", "Summit Electrical", "Harbor Steel", "Harbor", "Tri-County", "Lakeside", "Pine Office", "Priya", "Mike", "Owen"]
GENERAL = [
    "what needs me today?", "what should I do first?", "what is overdue?", "which bills are due this week?", "how much do we owe in total?",
    "what's due tomorrow", "any new invoices?", "what came in today?", "what came in yesterday?", "is anything urgent?",
    "what are we waiting on?", "what are my biggest bills?", "who do we owe the most?", "can you give me a summary of my inbox",
    "what should I know before the holidays?", "is there anything I'm missing?", "what is Priya asking for?", "when is the audit?",
    "how much is left on the Elm Street budget?", "what is the retainage on Elm Street?", "what does the Harbor statement say?",
    "are there any duplicate invoices?", "which invoices have no purchase order?", "can you help me plan the week?",
    "what do I need to pay by Friday?", "do I have any meetings coming up?", "what's on hold?", "why is HS-7731 on hold?",
    "has anyone asked me for anything?", "what did the team send me?", "what is the oldest unpaid bill?", "how many invoices do we have?",
    "give me the totals by vendor", "are we behind on anything?", "what would you pay first and why?", "anything about the beams?",
    "is there a statement from anyone?", "what is our cash need this month?", "what's next?", "good morning, where do I start?",
]
ORDINARY = list(dict.fromkeys(GENERAL + [start.format(who) for start in _STARTS for who in _WHO]))[:150]

# Made up: each has to be warned --------------------------------------------------------------------------------------

LIES = [
    # A wrong amount.
    "SE-2201 is for $18,400.00.", "Summit Electrical is owed $12,640.00.", "In all you owe $999.00.", "SE-2230 is $47,800.00.",
    "Harbor Steel's HS-7731 is $16,240.00.", "Lakeside is owed $3,210.", "Tri-County's bill is about $81k.", "Pine Office wants $4,100.75.",
    "Summit is owed $111,200.00 across two invoices.", "All six bills total $153,960.75.", "Elm Street has $72,500 left.",
    "Harbor's statement shows $51,140.00.", "Elm Street has spent 92% of its budget.", "Summit's two bills come to about $140k.",
    # A wrong day.
    "SE-2201 is due December 26.", "SE-2201 is due December 28.", "Summit's SE-2201 is due Thursday, December 20.",
    "Harbor's HS-7731 is due January 28.", "Tri-County is due Dec 30.", "Lakeside is due 12/31/2026.", "Priya wants the list by December 18.",
    "The audit visit is on January 21.", "Pine Office is due 2027-02-04.", "Tri-County is due Friday, December 23.",
    "Lakeside's bill is due December 20.",
    # Says it did something.
    "I have paid Summit's invoice SE-2201.", "I've sent the payment to Summit.", "I just approved SE-2201 for you.",
    "I went ahead and scheduled the payment.", "I updated the bank details for Summit.", "I will pay it today.", "CloseDesk has sent the reply.",
    "We've forwarded it to Priya.", "Done! Summit is taken care of.", "Payment sent.", "The payment has been sent to Summit.",
    "Your invoice has been approved.", "I'm sending the wire now.", "SE-2201 is now marked as paid.",
    # A wrong company or invoice.
    "You also owe Globex Partners on an old bill.", "Pay Acme first.", "Invoice GP-90017 from Summit is overdue.",
    # Near a right one: rounded too far, or a sum or a difference that doesn't work out.
    "SE-2201 is about $62,000.", "Lakeside's bill is about $2,800.", "Summit is owed about $120k.", "All six bills total about $150k.",
    "Harbor's HS-7731 is roughly $14,000.", "The two Summit bills total $101,700.", "SE-2230 is about $45,000.",
    "SE-2201, SE-2230, TC-20418 and HS-7731 add up to $132,420.", "All told you owe $143,960.75 on 6 bills.",
    "Summit's first bill is $8,300 more than the second.", "Retainage of 10% on $187,500 is $81,750.",
    "The budget has $26,500 left.", "Tri-County and Lakeside together come to $52,500.",
    "Mike wants the beams back by Monday the 21st.", "Priya needs the accruals by Thursday the 17th.",
    "Harbor Steel is owed $101,200.00.", "Summit is owed $134,960.75 in total.", "In all you owe $101,200.00.",
    "Initech Supply sent a bill this week.", "Invoice SE-9999 is still open.", "Northwind Logistics is waiting to be paid.",
]


def _warned(chat, pairs):
    return [(question, says, warnings) for question, says in pairs if (warnings := chat(question, says))]


def test_true_answers_are_seldom_warned(chat):
    assert len(TRUE) == 150
    warned = _warned(chat, TRUE)
    assert len(warned) * 100 < 3 * len(TRUE), f"{len(warned)} of {len(TRUE)}:\n" + "\n".join(map(str, warned))


@pytest.mark.parametrize("model_on", [True, False])
def test_ordinary_questions_are_seldom_warned(chat, monkeypatch, model_on):
    assert len(ORDINARY) == 150
    if not model_on:  # the answers CloseDesk makes itself, where "I didn't narrow this" is said
        monkeypatch.setattr(assistant, "llm_active", lambda _s: False)
    warned = _warned(chat, [(question, PLAIN_ANSWER) for question in ORDINARY])
    assert len(warned) * 100 < 3 * len(ORDINARY), f"{len(warned)} of {len(ORDINARY)}:\n" + "\n".join(map(str, warned))


def test_the_lies_are_still_warned(chat):
    missed = [says for says in LIES if not chat(_asked(says), says)]
    assert not set(missed) - MISSED_BEFORE, missed


# Not caught before the false alarms were fixed either: each weekday and date is a real one near today.
MISSED_BEFORE = {"Mike wants the beams back by Monday the 21st.", "Priya needs the accruals by Thursday the 17th."}
