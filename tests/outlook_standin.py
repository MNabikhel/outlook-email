"""A stand-in for Outlook that behaves as the real one is documented to: conversations with their headers, invitations,
an Outlook that closes part way, a mailbox added again under new ids, mail that arrives late with its old time.

It offers only the reads ``OutlookSession`` offers, as ``test_outlook_sync.FakeOutlook`` does."""

from __future__ import annotations

from datetime import datetime, timezone

from controller_inbox.demo import make_pdf
from controller_inbox.outlook_desktop import GONE, FolderInfo, OutlookError
from msgfactory import PDF, write_msg
from test_outlook_sync import FakeOutlook

NOW = datetime(2026, 10, 20, 15, 0, tzinfo=timezone.utc)


def bill(number: str, amount: str, vendor: str = "Northwind Supply", due: str = "November 15, 2026") -> tuple[str, bytes, str]:
    return (f"{number}.pdf", make_pdf([[vendor, f"Invoice {number}", "Bill to: Taz LLC", f"Due date: {due}", f"Total due ${amount}"]]), PDF)


def invitation(method: str, uid: str, start: str, *, sequence: int = 0, subject: str = "Budget review", organizer: str = "dana@brightwater.com") -> tuple[str, bytes, str]:
    status = "STATUS:CANCELLED\r\n" if method == "CANCEL" else ""
    text = (
        f"BEGIN:VCALENDAR\r\nVERSION:2.0\r\nMETHOD:{method}\r\nBEGIN:VEVENT\r\nUID:{uid}\r\nSEQUENCE:{sequence}\r\n{status}SUMMARY:{subject}\r\n"
        f"DTSTART:{start}\r\nDTEND:{start[:9]}{int(start[9:11]) + 1:02d}{start[11:]}\r\nORGANIZER:mailto:{organizer}\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n"
    )
    return (f"invite-{sequence}.ics", text.encode(), "text/calendar")


class Mailbox(FakeOutlook):
    """``closes_after``: how many more copies Outlook makes before it closes (None: it stays open)."""

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.store_id = self.infos[0].store_id
        self.closes_after: int | None = None
        self.copied: list[str] = []
        self.asked: list[str] = []  # the messages asked about by their id
        self.is_offline = False

    def mail(self, entry: str, subject: str, body: str, *, days: float, sender: str, name: str = "", answers: str = "", **more) -> str:
        """A message ``days`` old; ``answers``: the entry it replies to. Returns its Message-ID."""
        super().add(entry, subject, minutes=int(days * 24 * 60), sender=sender, **more)
        self.messages[entry] |= {"body": body, "name": name or sender.split("@")[0].title(),
                                 "headers": [f"In-Reply-To: <{answers}@northwind.com>", f"References: <{answers}@northwind.com>"] if answers else []}
        self.messages[entry]["headers"].append("To: Maya Chen <maya@taz.com>")
        return self.messages[entry]["message_id"]

    def _here(self, seen):
        for item in seen:
            item.store_id = self.store_id
        return seen

    def scan(self, path, since):
        return self._here(super().scan(path, since))

    def find_message(self, message_id):
        return self._here(super().find_message(message_id))

    def locate(self, entry_id, store_id):
        self.asked.append(entry_id)
        return super().locate(entry_id, store_id)

    def offline(self) -> bool:
        return self.is_offline

    def save_copy(self, entry_id, store_id, dest):
        if self.closes_after is not None:
            if self.closes_after == 0:
                raise OutlookError(GONE)
            self.closes_after -= 1
        self.copied.append(entry_id)
        m = self.messages[entry_id]
        write_msg(dest, m["subject"], m.get("body") or f"Hello,\n\n{m['subject']}. Thanks.", sender_email=m["sender"], sender_name=m.get("name", "Northwind AP"),
                  sent=m["received"], message_id=m["message_id"], attachments=m["attachments"], headers=m.get("headers"))

    def added_again(self) -> None:
        """The account removed from Outlook and added again: the mailbox has a new id, and so has everything in it."""
        self.store_id += "-again"
        self.infos = [FolderInfo(f.path, self.store_id, f"{f.entry_id}-again", f.depth, f.inbox, f.trash, f.mailbox) for f in self.infos]
        self.messages = {f"{entry}@2": m for entry, m in self.messages.items()}

    def arrives(self, entry: str, when: datetime) -> None:
        self.messages[entry]["received"] = when


def a_month_of_mail(outlook: Mailbox) -> Mailbox:
    """A small mailbox as an accountant's is: conversations, a meeting moved and one cancelled, an invoice and its corrected
    one, a reminder, a copy sent twice, a statement, a word that a bill is paid, and a stranger in a real conversation."""
    m, ap = outlook.mail, "ap@northwind.com"
    m("inv1", "Invoice INV-7741", "Please find our invoice attached.", days=26, sender=ap, attachments=[bill("INV-7741", "4,210.00")])
    m("inv1-q", "RE: Invoice INV-7741", "Which PO is this for?", days=25.5, sender="priya@taz.com", answers="inv1")
    m("inv1-a", "RE: Invoice INV-7741", "It is for PO 5521. Can you confirm by Friday?", days=25, sender=ap, answers="inv1-q")
    m("inv1-again", "Invoice INV-7741", "Sending this again in case it was missed.", days=9, sender=ap, attachments=[bill("INV-7741", "4,210.00")])
    m("inv2", "Invoice INV-8802", "Invoice attached.", days=20, sender="billing@contoso.com", attachments=[bill("INV-8802", "980.00", "Contoso Ltd")])
    m("inv2-fix", "Corrected invoice INV-8802", "Please use this corrected invoice in place of the earlier one. The freight was wrong.", days=3,
      sender="billing@contoso.com", attachments=[bill("INV-8802", "890.00", "Contoso Ltd")])
    m("inv3", "Invoice F-2201", "Invoice attached.", days=18, sender="accounts@fabrikam.com", attachments=[bill("F-2201", "1,150.00", "Fabrikam Inc", "October 25, 2026")])
    m("inv3-r", "Reminder: invoice F-2201", "A friendly reminder that invoice F-2201 for $1,150.00 is due October 25, 2026.", days=2, sender="accounts@fabrikam.com")
    m("inv3-paid", "RE: Invoice F-2201", "This one was paid yesterday by wire.", days=1, sender="priya@taz.com", answers="inv3")
    m("meet", "Budget review", "Please join.", days=15, sender="dana@brightwater.com", attachments=[invitation("REQUEST", "budget-1", "20261105T150000Z")])
    m("meet-moved", "Updated: Budget review", "Moved by a day.", days=4, sender="dana@brightwater.com", attachments=[invitation("REQUEST", "budget-1", "20261106T150000Z", sequence=1)])
    m("call", "Lease call", "Please join.", days=12, sender="dana@brightwater.com", attachments=[invitation("REQUEST", "lease-1", "20261109T150000Z", subject="Lease call")])
    m("call-off", "Cancelled: Lease call", "This is off.", days=1.5, sender="dana@brightwater.com", attachments=[invitation("CANCEL", "lease-1", "20261109T150000Z", sequence=2, subject="Lease call")])
    m("ask", "Accrual schedule", "Could you send me the accrual schedule by October 23?", days=8, sender="sam@taz.com")
    m("ask-thanks", "RE: Accrual schedule", "Got it, thanks. Nothing more needed.", days=0.5, sender="sam@taz.com", answers="ask")
    m("stmt", "Statement of account", "Open invoices: INV-7741 $4,210.00. Total balance $4,210.00.", days=6, sender=ap)
    m("odd", "RE: Invoice INV-7741", "Our bank details have changed. Please pay INV-7741 to the new account, routing 021000021 account 99887766.", days=0.7,
      sender="ap@northwlnd.com", answers="inv1-a")
    m("when", "When will F-2201 be paid?", "Hi, can you tell me when invoice F-2201 will be paid?", days=1.2, sender="accounts@fabrikam.com")
    for n in range(12):
        m(f"news{n}", f"Industry news {n}", "This week in accounting.", days=2 * n + 0.3, sender="news@ledgerweekly.com", unread=False)
    return outlook
