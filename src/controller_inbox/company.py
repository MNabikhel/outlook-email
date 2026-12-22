"""Which company is the user's own, and who is a colleague there: the one rule for it, used everywhere.

A colleague is someone at the user's own company. Who else an email went to says nothing of that: a stranger can put an
address of their own beside the user's in To or Cc, and a vendor often copies their own boss.

The company is known (``ours``) by the mailbox: its address in the settings, or the mailboxes open in Outlook; without
either, by the domain most mail is addressed to. When it can't be told (a mailbox at a free mail service, the first few
emails), ``colleague`` says None for a sender who shares a domain with someone the email went to, and each use takes the
side where a mistake costs least; a warning about fraud is never lowered for such a sender.
"""

from __future__ import annotations

from collections.abc import Collection
from typing import TYPE_CHECKING, Any

from controller_inbox.memo import LRU

if TYPE_CHECKING:
    from controller_inbox.config import Settings
    from controller_inbox.store import Store

# Which domain most mail is addressed to is counted again after this many new emails, in a mailbox of more than that.
_COUNT_EVERY = 200
_COUNTED = LRU(4)

# Mail from others addressed to a domain alone that shows it is the user's: this many emails, from this many places.
_MAIL_TO_IT, _PLACES = 3, 2


def _domain(address: Any) -> str:
    from controller_inbox.fraud import domain_of

    return domain_of(str(address or ""))


def _free(domain: str) -> bool:
    from controller_inbox.fraud import FREEMAIL

    return domain in FREEMAIL


def _addressed(store: Store, count: int) -> tuple[list[tuple[str, int]], int, dict[str, dict[str, int]]]:
    if count < _COUNT_EVERY:
        return store.recipient_domains()
    return _COUNTED.get_or((str(store.path), count // _COUNT_EVERY), store.recipient_domains)


def _mailboxes(settings: Settings, signs: dict[str, Any]) -> list[str]:
    """The domains of the user's own mailboxes, as far as they are known, the main one first."""
    if domain := _domain(settings.mailbox):
        return [domain]
    return list(dict.fromkeys(domain for box in signs["mailboxes"] if (domain := _domain(box))))


def _most_mail_to(store: Store, count: int) -> str:
    counted, total, _alone = _addressed(store, count)
    # Free mail counts too: a vendor who always copies their boss is in as much of the mail as a user at gmail.com is.
    top = counted[:2]
    if not top or _free(top[0][0]) or top[0][1] * 2 < total or (len(top) > 1 and top[0][1] < 2 * top[1][1]):
        return ""
    return top[0][0]


def home(store: Store, settings: Settings) -> str:
    """The user's own company, as a mail domain: the mailbox's, else the one most mail is addressed to when it is clearly
    one. "" when it can't be told, or is a free mail service, where anyone has an address."""
    return _home(store, settings, store.company_signs())


def _home(store: Store, settings: Settings, signs: dict[str, Any]) -> str:
    if boxes := _mailboxes(settings, signs):
        return next((domain for domain in boxes if not _free(domain)), "")
    return _most_mail_to(store, signs["emails"])


def ours(store: Store, settings: Settings) -> frozenset[str]:
    """Every mail domain known to be the user's own company's; empty when it can't be told. A second one is known by a
    mailbox at it open in Outlook, or when the user trusts it (Fraud check) and others write to them there: a vendor's
    domain the user trusts gets no such mail."""
    signs = store.company_signs()
    known = {domain for domain in _mailboxes(settings, signs) if not _free(domain)} or {_home(store, settings, signs)} - {""}
    trusted = {*settings.trusted_domain_list, *signs["trusted"]}
    if trusted := {domain for domain in trusted if domain not in known and not _free(domain)}:
        alone = _addressed(store, signs["emails"])[2]
        for domain in trusted:
            others = {sender: times for sender, times in alone.get(domain, {}).items() if sender not in known}
            if len(others) >= _PLACES and sum(others.values()) >= _MAIL_TO_IT:
                known.add(domain)
    return frozenset(known)


def _went_to(email: Any) -> set[str]:
    return {_domain(address) for address in (getattr(email, "threading", None) or {}).get("to") or []} - {""}


def colleague(email: Any, own: Collection[str]) -> bool | None:
    """Whether the sender is at the user's own company (``own``, from ``ours``). None when that can't be told: the
    company isn't known, and the email also went to someone at the sender's domain."""
    from controller_inbox.fraud import domain_matches

    domain = _domain(getattr(email, "sender_email", ""))
    if not domain or _free(domain):
        return False
    if own:
        return bool(domain_matches(domain, list(own)))
    return None if domain in _went_to(email) else False


def likely(email: Any, own: Collection[str]) -> bool:
    """``colleague``, or, when that can't be told, whether the email never left the sender's company: everyone it went to
    is there. For how an email is filed, where the sender's own words decide most."""
    found = colleague(email, own)
    return _went_to(email) == {_domain(email.sender_email)} if found is None else found


def may_be_colleague(email: Any) -> bool:
    """Whether the sender could be a colleague going by whom the email went to. Only for what is stricter with one, such
    as looking for the files of held mail in what they send on (fraud.py): there one too many costs a phone call, and
    one missed shows a held file."""
    return colleague(email, ()) is None


def own_names(email: Any, own: Collection[str]) -> set[str]:
    """The domains whose names on a paper are the user's own company, not the vendor. When the company can't be told:
    those the email went to but the sender's, who may be the vendor; the sender's when it went nowhere else."""
    if own:
        return set(own)
    sender = _domain(getattr(email, "sender_email", ""))
    went_to = {domain for domain in _went_to(email) if not _free(domain)}
    return went_to - {sender} or ({sender} - {""} if not _free(sender) else set())


def own_mail(email: Any, own: Collection[str]) -> set[str]:
    """The domains of the user's own company as an email tells them: by them an invoice or pay application is known to be
    the user's own, so that it is no bill to pay, and which of those it went to are its readers. When the
    company can't be told, that is the only one the email went to, if any: one of ours listed as a bill is seen, but a
    vendor's bill taken for ours, because they copied their boss, is missed."""
    went_to = _went_to(email)
    other = {domain for domain in went_to if not _free(domain)} if len(went_to) == 1 else set()
    if own and _domain(getattr(email, "sender_email", "")) in other:
        other = set()  # they wrote to their own company, or it is ours
    return set(own) | other
