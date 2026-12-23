"""Ordinary replies in ordinary threads: none of them finishes or moves what was asked, so the task stays as it was."""

from __future__ import annotations

from datetime import timedelta

import pytest

from test_mornings_c import ASKED, mail

ASKS = {
    "pl": ("P&L", "Dana, please send me the P&L by Thursday."),
    "both": ("Board deck numbers", "Dana, please send me the P&L and balance sheet by Thursday."),
    "recon": ("Bank rec", "Dana, can you send me the February bank reconciliation by Thursday?"),
    "w9": ("Vendor W-9", "Dana, please upload the signed W-9 for Acme by Thursday."),
}

REPLIES = [
    # thanks for something else
    ("pl", "Got the P&L notes, thanks."),
    ("pl", "Got the P&L template, thank you."),
    ("pl", "Got your P&L question, thanks."),
    ("pl", "Received the P&L from last year, thanks."),
    ("pl", "Got the budget P&L, thanks."),
    ("pl", "Got the January P&L, thank you."),
    ("pl", "Thanks for the P&L explanation."),
    ("pl", "Thanks for your reply about the P&L."),
    ("recon", "Got the January bank reconciliation, thank you."),
    ("recon", "Received the bank statement, thanks."),
    ("recon", "Got the February bank statements, thank you."),
    ("recon", "Got the reconciliation template, thanks."),
    ("w9", "Got the Acme invoice, thank you."),
    ("w9", "Received the signed copy of the lease, thanks."),
    ("w9", "Got the W-9 for Zenith, thanks."),
    ("w9", "Got the unsigned W-9, thanks."),
    ("both", "Got the P&L, thank you."),
    ("both", "Got the balance sheet, thanks."),
    ("both", "Got the P&L and balance sheet notes, thanks."),
    ("both", "Thanks for the answers on payroll."),
    # got it all except
    ("both", "Got it all except the balance sheet, thanks."),
    ("both", "Got everything but the balance sheet, thank you."),
    ("both", "Received everything apart from the balance sheet, thanks."),
    ("both", "Got all of it bar the balance sheet, thank you."),
    ("both", "Got everything, thanks. The balance sheet doesn't tie."),
    ("both", "Got both, thank you. The balance sheet is last month's."),
    ("pl", "Got the P&L, thanks. Page 2 is cut off."),
    ("pl", "Got the P&L, thank you. It looks like the old one."),
    ("pl", "Got the P&L, thanks, minus the December column."),
    ("pl", "Received the P&L, thank you - the file won't open."),
    ("recon", "Got the February bank reconciliation, thank you, without the outstanding list."),
    ("w9", "Got the W-9, thanks. It isn't signed."),
    ("w9", "Got the W-9, thank you, unsigned though."),
    # thanks plus a new ask, no "please"
    ("pl", "Got the P&L, thanks. Could use the balance sheet as well."),
    ("pl", "Got the P&L, thanks - the balance sheet would be great."),
    ("pl", "Got the P&L, thank you. Balance sheet when you have a sec."),
    ("pl", "Got the P&L, thanks. Now the balance sheet."),
    ("pl", "Got the P&L, thanks. I'd love the cash flow."),
    ("pl", "Got the P&L, thank you. Any chance of the cash flow?"),
    ("pl", "All set on the figures from Lena, thanks. Could use yours."),
    ("recon", "Got the February bank reconciliation, thank you. Also looking for the card one."),
    ("recon", "Got the February bank reconciliation, thanks. Let's have the card one Friday."),
    ("w9", "Got the W-9, thanks. The COI would help."),
    ("both", "Got everything, thanks. Could use the cash flow as well."),
    # questions
    ("pl", "Did you get the P&L?"),
    ("pl", "Is it all set?"),
    ("pl", "Have you received the P&L, thanks?"),
    ("pl", "Can you move it to the shared drive?"),
    ("pl", "Do you need the template instead?"),
    ("pl", "Should I ignore my question about the P&L?"),
    ("recon", "Was it received, all set?"),
    ("recon", "Can it wait until Friday?"),
    ("w9", "Do they still need to sign, or can you skip it?"),
    ("both", "Did the balance sheet move to Friday?"),
    # moved days of other things
    ("pl", "The board meeting moved to Friday."),
    ("pl", "The audit call is pushed to Monday."),
    ("pl", "Payroll has moved up to Wednesday."),
    ("pl", "Lunch can wait until Friday."),
    ("pl", "I'm out Friday instead."),
    ("pl", "The P&L review moved to Friday."),
    ("pl", "The P&L walkthrough is pushed to Monday."),
    ("pl", "FYI the pre-read moved to Friday, so plan for it."),
    ("pl", "The deck it feeds is pushed back to Monday."),
    ("recon", "The bank feed switch moved to Friday."),
    ("recon", "The bank visit is pushed to Friday."),
    ("recon", "The reconciliation training moved to Friday."),
    ("w9", "Acme's delivery moved to Friday."),
    ("w9", "The Acme onboarding is pushed back to Monday."),
    ("both", "The board deck review moved to Friday."),
    ("both", "Change of plan: the offsite is Friday."),
    # other ordinary words
    ("pl", "Never mind the noise from the builders today."),
    ("pl", "You can ignore the P&L tab called scratch."),
    ("pl", "No need to send the backup."),
    ("pl", "Never mind the cover page, just the numbers."),
    ("both", "You can skip the balance sheet."),
    ("both", "No need to send the balance sheet."),
    ("recon", "Nothing else needed from Lena."),
    ("w9", "You can disregard the email from IT."),
    ("w9", "Ignore my approval request for the laptop."),
    ("pl", "Thanks, Dana."),
    ("pl", "Got it, thanks."),
    ("pl", "Got the P&L. Thanks for the coffee."),
    ("pl", "Got the deck, thanks. All set for Monday."),
    ("pl", "Never mind, I will ring you about it."),
    ("pl", "No need to reply, just send it."),
    ("pl", "You can ignore my approval email."),
    ("pl", "Ignore my last email, wrong thread."),
    ("pl", "Disregard my question about parking."),
    ("pl", "The vendor call moved, so do it when you can."),
    ("pl", "I moved it to the shared drive."),
    ("pl", "We need it for the board, pushed to Friday maybe."),
    ("pl", "Actually we need the cash flow."),
    ("pl", "Actually I need the cash flow by Friday."),
    ("pl", "It moved to Friday, the meeting that is."),
    ("pl", "Can you do it instead of Lena?"),
    ("pl", "Friday is fine to skip."),
    ("pl", "Thanks, all set on my end for the lunch order."),
    ("recon", "Got the bank letter, thanks. All set."),
    ("recon", "Payroll is done, you can ignore that one."),
    ("w9", "The auditors can wait until Friday."),
    ("w9", "Move the Acme call to Friday."),
    ("pl", "Take until Friday on the expense report."),
    ("pl", "Change of plan for lunch: Friday."),
    ("pl", "Move the standup to Friday."),
    ("recon", "The accrual is pushed back to Monday."),
    ("recon", "Let us do it Friday for the team photo."),
    ("both", "The balance sheet can wait until Friday."),
    ("both", "Take until Friday on the balance sheet."),
    ("both", "Never mind the balance sheet."),
    ("both", "Got the figures from Lena, thank you! All set."),
    ("pl", "You can drop it off at the desk."),
    ("pl", "Never mind, Lena can have a go and you check it."),
    ("pl", "All sorted on the lease, you can ignore."),
]


def test_there_are_eighty():
    assert len(REPLIES) >= 80


@pytest.mark.parametrize("ask,reply", REPLIES)
def test_the_task_stays_as_it_was(store, settings, ask, reply):
    subject, body = ASKS[ask]
    mail(store, settings, "a", body, subject=subject)
    before = [(task.id, task.title, task.due_date) for task, _email in store.list_actions(status="open")]
    assert len(before) == 1
    mail(store, settings, "b", reply, subject=f"RE: {subject}", when=ASKED + timedelta(days=1), reply="a")
    after = {(task.id, task.title, task.due_date) for task, _email in store.list_actions(status="open")}
    assert before[0] in after
