"""Ordinary replies in ordinary office threads: none of them closes or moves a task that still has something to do."""

from __future__ import annotations

from datetime import timedelta

import pytest
from test_mornings_c import ASKED, mail, open_tasks

ONE = "Dana, please send me the P&L by Thursday."
BOTH = "Dana, please send me the P&L and balance sheet by Thursday."
SIG = "\n\nThanks,\nRaj\n--\nRaj Patel | Controller | Northbeam\n"
QUOTE = "\n\nFrom: Dana Reyes\nSent: Monday\nSubject: RE: Board deck numbers\n\nNever mind, you can ignore it. All set."

REPLIES = [
    "Thanks Dana.",
    "Thank you, looking forward to it.",
    "Thanks for your reply. I still need the numbers.",
    "Thanks for the reply, when will the rest come?",
    "Got the first one, thank you.",
    "Got one of them, thank you.",
    "One down, one to go. Thank you!",
    "One down! Got the trial balance, thank you.",
    "Got the P&L, thank you. Now the balance sheet.",
    "Got the P&L, thank you. Balance sheet next?",
    "Got the P&L, thank you. Balance sheet to follow, I assume.",
    "Got the draft, thank you. Looking forward to the final.",
    "Got the draft P&L, thank you.",
    "Received the draft, thanks. Final by Thursday please.",
    "Got the prelim numbers, thank you!",
    "Got the P&L attachment, thank you. The other tab didn't come through.",
    "Got the file, thank you. It opens empty.",
    "Got your note, thank you.",
    "I got it, but only the first page.",
    "Got the old version, thank you. Can you send the new one?",
    "Got the January one, thank you. February is the one I need.",
    "Got the P&L, thank you, and the balance sheet when you can.",
    "Got the P&L, thank you - balance sheet whenever it's ready.",
    "Got the P&L, thank you. No rush on the balance sheet.",
    "Scratch the balance sheet line, but send the rest.",
    "Scratch that. Send the P&L as a PDF.",
    "Scratch that line, the rest stands.",
    "Never mind, send it to Lena instead.",
    "Never mind, send it to Lena.",
    "Never mind, Lena needs it, not me.",
    "Never mind. Please email it to the auditors.",
    "Never mind, give it to Sam.",
    "Never mind, upload it to the portal.",
    "Never mind, drop it in the shared drive.",
    "Never mind, a PDF is fine.",
    "Never mind. Lena will collect it from you.",
    "No need to send it to me, copy Lena.",
    "No need to reply, just upload the file.",
    "You can skip the call. The file is what matters.",
    "You can ignore my last, see attached.",
    "Disregard my last email, see attached.",
    "Please disregard my last email. Updated template attached, use that one.",
    "Ignore my last question. The deadline stands.",
    "Disregard the earlier request, the attached list replaces it.",
    "Cancel the 3pm, still need the file.",
    "Cancel the 3pm. The file is all I need.",
    "3pm is cancelled. Send the file when ready.",
    "No need for the call anymore.",
    "No longer needed: the 3pm. Send the numbers as planned.",
    "No rush.",
    "No rush, but don't forget.",
    "No rush on this, whenever you get a chance.",
    "I'll send it.",
    "I'll send you the template tonight.",
    "I'll send the mapping file instead, use that.",
    "Sending the template instead of the old one.",
    "Use the new template instead.",
    "Excel instead of PDF, please.",
    "Send it to me and Lena instead of just me.",
    "Can you put it in one file instead?",
    "Let's do it in Excel.",
    "Change of plan: Lena presents, so send it to her.",
    "Actually I need it broken out by entity.",
    "Actually we want the Q4 view too.",
    "Also send the cash flow.",
    "Also, can you add the AR aging?",
    "One more thing: include the headcount schedule.",
    "Great. And the flux commentary with it, please.",
    "Out of office until Monday.",
    "I am out of the office Thursday. Please send it to Lena.",
    "All set on my end for the template; over to you.",
    "All set for Thursday's meeting once you send it.",
    "You're all set to send it.",
    "Signed copy received, all set on that. Numbers next.",
    "Nothing else is needed besides the file.",
    "Nothing more needed from Lena.",
    "No need to send anything else with it.",
    "No need to do anything else, just the file.",
    "If nothing changed, you can ignore the notes tab.",
    "The meeting moved to Friday.",
    "My flight is pushed to Friday.",
    "Friday's review is now Wednesday.",
    "Thanks for the answers. Now the file, please.",
    "Thank you for your explanation, it helps. Looking forward to the numbers.",
    "Perfect, thank you!",
    "Sounds good." + SIG,
    "Thanks." + QUOTE,
    "Got the P&L, thank you." + SIG + QUOTE,
]


@pytest.mark.parametrize("ask", [ONE, BOTH], ids=["one", "both"])
@pytest.mark.parametrize("reply", REPLIES)
def test_a_task_with_something_left_stays_as_it_was(store, settings, ask, reply):
    # With only the P&L asked, "got the P&L" is all of it: those replies are tried against both things.
    if ask == ONE and reply.startswith("Got the P&L, thank you") and "balance sheet" not in reply.lower():
        pytest.skip("all that was asked has come")
    mail(store, settings, "a", ask, subject="Board deck numbers")
    [first] = open_tasks(store)
    mail(store, settings, "b", reply, subject="RE: Board deck numbers", when=ASKED + timedelta(days=1), reply="a")
    assert first in open_tasks(store)
