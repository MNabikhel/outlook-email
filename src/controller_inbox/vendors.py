"""Who is one vendor: one place that mail comes from, never a name. Anyone can type a vendor's name into an email or onto
an invoice, so two are one vendor only when their mail is from one company's domain. When that isn't sure they stay apart,
and the vendor's page says who else uses the name (vendor_page.py).

A vendor's key says what it goes by:

    summitelectric.com                 a company's own domain, its subdomains with it once it has written itself
    pat.tiling@gmail.com               the whole address, at a free mail service
    intuit.com~oakworks~oakworks.com   a billing service, for the name it sends under and where its answers go
    paper~summitelectric               a paper that a colleague passed on without its sender: only a name is printed on it
    (empty)                            nobody: mail held as possible payment fraud, or a bill whose vendor can't be told
"""

from __future__ import annotations

import re
from collections.abc import Collection
from typing import TYPE_CHECKING

from controller_inbox import company, invoices, memo
from controller_inbox.fraud import FREEMAIL, attachments_locked, canonical_domain, domain_matches, domain_of, same_or_under
from controller_inbox.patterns import when_used
from controller_inbox.senders import BILLING_SERVICES, billing_service

if TYPE_CHECKING:
    from controller_inbox.models import EmailRecord
    from controller_inbox.store import Store

PAPER = "paper"

# Endings and services under which many companies have a name of their own: what is under them is no one's subdomain.
_SHARED = frozenset(
    "onmicrosoft.com sharepoint.com us.com uk.com eu.com de.com gb.com cn.com co.com za.com jpn.com gb.net uk.net se.net in.net wixsite.com myshopify.com "
    "wordpress.com blogspot.com weebly.com squarespace.com webflow.io github.io herokuapp.com azurewebsites.net amazonaws.com amazonses.com sendgrid.net "
    "mailgun.org mailchimpapp.net mcsv.net rsgsv.net sparkpostmail.com mandrillapp.com postmarkapp.com constantcontact.com hubspotemail.net zendesk.com "
    "freshdesk.com netsuite.com salesforce.com sharefile.com googlegroups.com billtrust.com".split()
)
_COUNTRY_ENDING = when_used(r"(?:com|co|net|org|gov|gob|ac|edu|ltd|plc|or|ne)\.[a-z]{2}")

_SENDING = memo.LRU(4)


def sending(store: Store, word: str = "") -> frozenset[str]:
    """Every domain that has sent mail which isn't held as possible payment fraud. ``word``: the mail's
    (``store.bills_word``), when the caller has it."""
    word = word or store.bills_word()[1]
    return _SENDING.get_or((str(store.path), word), store.domains_not_held) if word else store.domains_not_held()


def plain(name: str) -> str:
    """A name for comparing with another: "Summit Electric, LLC" and "SUMMIT ELECTRIC" are one. A name in letters other than
    a to z is compared as it is written, or all of them would be the same nothing."""
    name = " ".join((name or "").split())
    short = invoices._plain(name) if name.isascii() else ""
    return short or re.sub(r"[\W_]+", "-", name.casefold()).strip("-")


# What a billing service puts beside its own name: "Intuit E-Commerce Service", "Melio Payments", "Sage Intacct".
_SERVICE_WORDS = frozenset("com billing payments payment invoices invoice invoicing payables receipts notifications service services team online network cloud e "
                           "commerce accounting no reply noreply support intacct inc llc".split())


def _own_name(name: str, service: str) -> bool:
    """Whether a billing service signs as itself. "Billings Electric" through Bill.com is a vendor, not Bill.com."""
    words = re.findall(r"[a-z0-9]+", name.lower())
    rest = [word for word in words if word not in _SERVICE_WORDS and word != service]
    return not rest or "".join(words) == service or words[0].startswith("quickbooks")


def of_address(address: str, name: str = "", reply_to: str = "", sent: Collection[str] = ()) -> str:
    """The vendor an address is of. ``name``: the sender's, which tells a billing service's customers apart. ``sent``: the
    domains that write here (``sending``)."""
    address = (address or "").strip().lower()
    domain = canonical_domain(domain_of(address))
    if not domain:
        return ""
    if service := billing_service(domain):
        name = re.split(r"\s+(?:via|through)\s+", (name or "").strip(" \"'"), maxsplit=1, flags=re.I)[0]
        who = "" if "@" in name else plain(name)
        if not who or _own_name(name, service):
            return ""  # under its own name it could be for anybody
        at = next(one for one in BILLING_SERVICES if domain == one or domain.endswith(f".{one}"))
        at = "intuit.com" if at == "quickbooks.com" else at  # one service, which writes from both
        answers = canonical_domain(domain_of(reply_to))
        answers = "" if not answers or billing_service(answers) else reply_to.strip().lower() if answers in FREEMAIL else answers
        return "~".join(part for part in (at, who, answers) if part)
    if domain in FREEMAIL:
        return f"{address.rpartition('@')[0]}@{domain}"
    labels = domain.split(".")
    for at in range(len(labels) - 2, 0, -1):  # the company itself first: harborsteel.com before eu.harborsteel.com
        above = ".".join(labels[at:])
        if above in sent and above not in FREEMAIL and above not in _SHARED and not billing_service(above) and not _COUNTRY_ENDING.fullmatch(above):
            return above
    return domain


def of_sender(email: EmailRecord, sent: Collection[str] = ()) -> str:
    """The vendor whose address an email is from."""
    return "" if attachments_locked(email) else of_address(email.sender_email, email.sender_name, email.reply_to, sent)


def passed_on(email: EmailRecord, ours: Collection[str]) -> tuple[str, str]:
    """Who sent the email that this one quotes: (name, address)."""
    return invoices.forwarded_from(email.body_text or "", company.own_names(email, ours) | {domain_of(email.sender_email)})


def _answers_outside(email: EmailRecord, ours: Collection[str]) -> bool:
    """Whether answers to a colleague's email go to somebody else: then it may not be theirs, and whom it quotes counts for nothing."""
    answers = domain_of(email.reply_to)
    return bool(answers) and not same_or_under(answers, domain_of(email.sender_email)) and not domain_matches(answers, list(ours))


def of_paper(email: EmailRecord, ours: Collection[str], quoted: tuple[str, str], printed: str, sent: Collection[str] = ()) -> str:
    """The vendor of a bill that a colleague passed on, or that was dropped in the folder: the one outside sender their
    email quotes, else the name printed on it, which joins no one. ``quoted``: from ``passed_on``.

    Only a colleague is believed on whom they had it from. When it can't be told whether the sender is one, a paper with
    their own company's name on it is theirs, and any other is only a paper."""
    if attachments_locked(email):
        return ""
    colleague = company.colleague(email, ours)
    if colleague and _answers_outside(email, ours):
        return ""
    if quoted[1] and email.sender_email:
        if colleague:
            return of_address(quoted[1], quoted[0], "", sent)
    elif printed and colleague is None and invoices.goes_with(printed, domain_of(email.sender_email)):
        return of_sender(email, sent)
    name = plain(printed or quoted[0])
    return f"{PAPER}~{name}" if name else ""


def of_mail(email: EmailRecord, ours: Collection[str], sent: Collection[str] = ()) -> str:
    """The vendor an email is from, or, when a colleague passed it on, the one it quotes; "" for a colleague's own."""
    if attachments_locked(email):
        return ""
    if company.colleague(email, ours):
        name, address = passed_on(email, ours) if not _answers_outside(email, ours) else ("", "")
        return of_address(address, name, "", sent)
    return of_sender(email, sent)


def _joined(key: str) -> bool:
    """Whether a key is a paper's or a billing service's: an address may have a "~" of its own."""
    first, mark, _ = key.partition("~")
    return bool(mark) and (first == PAPER or bool(billing_service(first)))


def settled(key: str, sent: Collection[str]) -> str:
    """The key as it is now: a link kept from before a subdomain's company wrote itself, or typed another way."""
    key = (key or "").strip().lower().rstrip("/")  # a stroke typed after it
    if _joined(key):
        return key
    return of_address(key if "@" in key else f"x@{key}", sent=sent)


def where(key: str) -> str:
    """Where a vendor's mail is from, to tell two apart that use one name."""
    if not _joined(key):
        return key
    first, _, rest = key.partition("~")
    if first == PAPER:
        return "passed on, its sender isn't known"
    answers = rest.partition("~")[2]
    return f"sent through {first}" + (f", answers go to {answers}" if answers else "")
