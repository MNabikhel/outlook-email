"""Whose mail an address sends. Most addresses are one company's or one person's. Some pass on many companies' mail: a
billing service (QuickBooks, Bill.com), the office scanner, a colleague forwarding what they got. What is learnt from one
email of such an address (a category, a cost code, a field shown on a page, a table that isn't one) says nothing about the
others, unless both are surely the same vendor's.
"""

from __future__ import annotations

import re
from collections.abc import Collection
from dataclasses import dataclass
from typing import TYPE_CHECKING

from controller_inbox import company
from controller_inbox.models import DocumentType
from controller_inbox.patterns import when_used

if TYPE_CHECKING:
    from controller_inbox.models import EmailRecord
    from controller_inbox.store import Store

# Services that send many vendors' invoices from one address, under the vendor's name or their own.
BILLING_SERVICES = frozenset(
    "intuit.com quickbooks.com bill.com xero.com freshbooks.com stripe.com squareup.com square.com paypal.com melio.com meliopayments.com waveapps.com "
    "zohoinvoice.com zohobooks.com sage.com coupahost.com ariba.com tipalti.com avidxchange.com invoicely.com invoiced.com".split()
)


@dataclass(frozen=True)
class Vendor:
    printed: str = ""  # the name on the invoice
    sender: str = ""  # the sender's name, when the vendor sent it
    place: str = ""  # where the vendor's own mail is from, for one a colleague passed on
    stem: str = ""  # the name in the address's domain ("staples"), when the vendor sent it


def vendor_of(email: EmailRecord, ours: Collection[str] = ()) -> Vendor:
    """Whose invoice an email brings, as far as it can be told. A colleague's, a scanner's or a dropped file's sender is
    not the vendor, and neither is a billing service. ``ours``: the user's own company's domains (company.py), when they are known."""
    from controller_inbox import invoices
    from controller_inbox.fraud import FREEMAIL

    address = (email.sender_email or "").lower()
    domain = address.rpartition("@")[2]
    own = company.own_names(email, ours)
    files = [att.extracted_text for att in email.attachments if att.document_type == DocumentType.AP_INVOICE and att.extracted_text]
    paper = files[0][:20_000] if files else ""  # an email's own words ("FYI", "Good morning") name nobody
    if many_senders(email, ours) in ("nobody", "colleague"):
        name, sent_from = invoices.forwarded_from(email.body_text or "", own | {domain})
        place = sent_from if sent_from.rpartition("@")[2] in FREEMAIL else sent_from.rpartition("@")[2]
        return Vendor(invoices.vendor_name(paper, own, hint=sent_from), name, "" if billing_service(place) else place)
    service = billing_service(domain)
    name = re.split(r"\s+(?:via|through)\s+", (email.sender_name or "").strip(" \"'"), maxsplit=1, flags=re.I)[0]
    if service and ("@" in name or invoices._plain(name).startswith((service, "quickbooks"))):
        name = ""
    stem = "" if service or domain in FREEMAIL else re.sub(r"[^a-z0-9]", "", domain.rsplit(".", 2 if re.search(r"\.(?:co|com|org|net)\.[a-z]{2}$", domain) else 1)[0].rpartition(".")[2])
    return Vendor(invoices.vendor_name(paper, set(), hint=address), name or ("" if service else address), "", stem)


def billing_service(domain: str) -> str:
    """"bill" for hq.bill.com: the name of the billing service a domain is of, or ""."""
    return next((service.partition(".")[0] for service in BILLING_SERVICES if domain == service or domain.endswith(f".{service}")), "")


def same_vendor(one: Vendor, other: Vendor) -> bool:
    """Whether two invoices from one address are surely one vendor's."""
    from controller_inbox.invoices import _plain

    def begins(short: str, long: str) -> bool:
        # Whole words only: "Harbor Air" begins "Harbor Air Services", not "Harbor Aire Freshener".
        wanted, words = _plain(short), re.split(r"(?:[^\w'’]|_)+", long)  # "Depot#7001", "Grainger(Canada)"
        return len(wanted) >= 3 and any(_plain(" ".join(words[:n])) == wanted for n in range(1, len(words) + 1))

    def alike(a: str, b: str) -> bool:
        return bool(a and b) and (a.casefold() == b.casefold() or begins(a, b) or begins(b, a))

    def names_the_address(vendor: Vendor) -> bool:
        return len(vendor.stem) >= 3 and any(_plain(name).startswith(vendor.stem) for name in (vendor.printed, vendor.sender) if "@" not in name)

    if one.printed and other.printed:
        return alike(one.printed, other.printed) or (names_the_address(one) and names_the_address(other))
    if alike(one.sender, other.sender) or (one.place and one.place == other.place):
        return True
    return names_the_address(one) or names_the_address(other)  # the address is the vendor's own


# "scanner@", "copier2@", "xerox-3rdfloor@": a machine that mails whatever is put on it.
_SCANNER = when_used(r"(?:^|[._-])(?:scan(?:ner|s)?|scantomail|scan-?to-?e?mail|copier|printer|mfp|xerox|ricoh|konica|canon|kyocera)\d*(?=$|[._-])")


def many_senders(email: EmailRecord, ours: Collection[str] = ()) -> str:
    """Why this email's address stands for no one company: "nobody" (a file dropped in on its own), "colleague" (someone
    at the user's own company, or its scanner) or "service" (a billing service, or mail whose answers go to
    another company than sent it). "" for an address of one sender. ``ours``: the user's own company's domains
    (company.py). When they aren't known, one who may be a colleague counts as one: what was learnt from an email of theirs
    then holds only for the same vendor's."""
    from controller_inbox.fraud import FREEMAIL, _name_and_ending, domain_of

    address = (email.sender_email or "").strip().lower()
    local, _, domain = address.rpartition("@")
    if not domain:
        return "nobody"
    if company.colleague(email, ours) is not False or _SCANNER.search(local):
        return "colleague"
    if billing_service(domain):
        return "service"
    answers = domain_of(getattr(email, "reply_to", "") or "")
    # "mail.harbor.com" answered at "harbor.com" is one company.
    return "service" if answers and domain not in FREEMAIL and _name_and_ending(answers) != _name_and_ending(domain) else ""


def from_one_vendor(email: EmailRecord, other: EmailRecord, ours: Collection[str] = ()) -> bool:
    """Whether what was learnt from ``other``, an email from the same address, holds for ``email`` too."""
    if not many_senders(email, ours) and not many_senders(other, ours):
        return True
    return same_vendor(vendor_of(email, ours), vendor_of(other, ours))


def fixes_for(store: Store, email: EmailRecord, *, not_attachment: str = "") -> list[dict]:
    """What you fixed or showed on the pages of other files from this email's sender, newest first. From an address that
    passes on many companies' files, only the words fixed and what was shown on this same vendor's files."""
    found = store.sender_fixes(email.sender_email, not_attachment=not_attachment)
    if not any(fix["kind"] != "text" for fix in found) or not many_senders(email):
        return found
    same: dict[str, bool] = {}
    out = []
    for fix in found:
        if fix["kind"] != "text":
            file = fix["attachment_id"]
            if file not in same:
                taught_on = store.email_for_attachment(file)
                same[file] = taught_on is not None and (taught_on.id == email.id or from_one_vendor(email, taught_on))
            if not same[file]:
                continue
        out.append(fix)
    return out
