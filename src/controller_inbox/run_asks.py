"""Questions to Ask CloseDesk about payment runs: what is in run 1, what it comes to, whether it was marked paid, which runs
there are, whether a bill is in one, and how to make one. Answered as the page of the run has it (pay_run.py), with no
model. Only when every word is about runs and bills, or is the number of a bill here: "payment run 12" in a vendor's email
is theirs. A bill whose email is held as possible payment fraud is counted, and not named."""

from __future__ import annotations

import re
from datetime import date
from typing import Any

from controller_inbox import bills, pay_run
from controller_inbox.config import Settings
from controller_inbox.models import EmailRecord
from controller_inbox.month_asks import Told
from controller_inbox.patterns import when_used
from controller_inbox.store import Store, invoice_key

SHOWN = 15  # bills of a run, and runs, listed; the rest are counted, and are on the page
WHERE = "Payment runs are under **Bills to pay**, **Make a payment run**."
HOW = (
    "To make a payment run, open **Bills to pay** and choose **Make a payment run**. Tick the bills to pay together, and you get one page to "
    "print for whoever approves it. Once they are paid, mark the run paid, and its bills are marked done together. CloseDesk itself pays nothing."
)
_RUN = when_used(r"\bpay(?:ment)?[\s-]+runs?\b(?:\s*(?:#|no\.?|number|nr\.?)?\s*(?P<n>\d{1,6})(?![\w/.,:-]*\d))?", re.IGNORECASE)
_ASKS_HOW = when_used(r"\bhow\s+(?:do|can|would|should|to)\b[^?.!\n]{0,20}\b(?:make|create|start|set\s+up|do|add|build)\b", re.IGNORECASE)
_NEWEST = when_used(r"\b(?:last|latest|newest|most\s+recent|current)\b", re.IGNORECASE)
_WORD = when_used(r"[^\s?!,;:\"“”()]+")
_SAYS = frozenset(
    """a all an and any are at been bill bills can check close closed come comes contain contains could create did do does done each everything for from get give
    got has have how i in included includes inside into invoice invoices is it its list look made make many mark marked me much my new number of on one open our
    paid part pay please right run runs set show so start status still sum tell that the their there these this those to total totals up us was we went were what
    what's whats when which who with yet you add adds amount amounts build last latest newest most recent current vendor vendors not isn't aren't hey hi ok okay
    now already anything about together finished approved every payment payments""".split()
)


def answer(store: Store, settings: Settings, question: str, day: date) -> Told | None:
    """What the payment runs say to ``question``; None for any question that isn't about them alone."""
    found = _RUN.search(question) if len(question) <= 200 else None
    if found is None or (not found["n"] and not found[0].lower().startswith("payment")):
        return None  # "pay run" without its number is what goes out by a day (bills_asked.py)
    rest = f"{question[: found.start()]} {question[found.end():]}".replace("’", "'")
    names, others = [], []
    for word in _WORD.findall(rest):
        word = word.strip(".'-#").removesuffix("'s")
        if word and word.lower() not in _SAYS:
            (names if re.search(r"\d", word) else others).append(word)
    if others:
        return None
    runs = store.pay_runs()
    if names and (len(names) > 1 or not (named_of := _bill_named(store, settings, day, runs, names[0]))):
        return None
    if names:
        named, bill_of = named_of
        n, of = int(found["n"]) if found["n"] else None, [bill_of]
        there = [run for run in runs if any(invoice_key(one["said"].get("invoice") or "") == invoice_key(names[0]) for one in run["bills"]) and run["state"] != "aside"]
        if n is not None and all(run["n"] != n for run in there):
            return Told(f"{named} isn't in payment run {n}.{_in(there)} {WHERE}", drew_on=of)
        return Told(f"{named} isn't in a payment run. {WHERE}", drew_on=of) if not there else Told(f"{named}{_in(there)[3:]} {WHERE}", drew_on=of)
    if _ASKS_HOW.search(question):
        return Told(HOW)
    if found["n"]:
        if any(run["n"] == int(found["n"]) for run in runs):
            return _one(store, settings, day, int(found["n"]))
        return Told(f"There is no payment run {int(found['n'])}. " + (_all(store, settings, day, runs) if runs else f"None has been made yet. {HOW}"), drew_on=_brought(runs))
    if not runs:
        return Told(f"No payment run has been made yet. {HOW}")
    if not found[0].lower().endswith("s") and (len(runs) == 1 or _NEWEST.search(question)):
        return _one(store, settings, day, runs[0]["n"])
    return Told(_all(store, settings, day, runs), drew_on=_brought(runs))


def _brought(runs: list[dict[str, Any]]) -> list[str]:
    """The emails that brought the bills of the runs listed: their sums are those bills'."""
    return list(dict.fromkeys(one["email_id"] for run in runs[:SHOWN] for one in run["bills"]))


def _bill_named(store: Store, settings: Settings, day: date, runs: list[dict[str, Any]], number: str) -> tuple[str, str] | None:
    """The invoice as its bill writes it, for a bill to pay or in a run, and the email that brought it; None for a number
    no bill here has."""
    key, held = invoice_key(number), store.held_ids()
    if not key:
        return None
    there = [(one["email_id"], one["said"].get("invoice") or "") for run in runs for one in run["bills"]]
    there += [(bill["id"], bill["invoice"]) for group in bills.board(store, settings, day)["groups"] for bill in group["bills"]]
    return next(((invoice, email_id) for email_id, invoice in there if email_id not in held and invoice_key(invoice) == key), None)


def _in(runs: list[dict[str, Any]]) -> str:
    """" It is in payment run 2, marked paid.", of the runs a bill is in."""
    said = " and ".join(f"payment run {run['n']}, {'marked paid' if run['state'] == 'paid' else 'not paid yet'}" for run in runs[:3])
    return f" It is in {said}." if said else ""


def _all(store: Store, settings: Settings, day: date, runs: list[dict[str, Any]]) -> str:
    heads = pay_run.choices(store, settings, day)["runs"]
    lines = [f"There {'is 1 payment run' if len(heads) == 1 else f'are {len(heads)} payment runs, the newest first'}:"]
    lines += [f"- **Payment run {head['n']}** · made {head['made']} · {_state(head)} · {_sum(head)}" for head in heads[:SHOWN]]
    if len(heads) > SHOWN:
        lines.append(f"- and {len(heads) - SHOWN} more")
    return "\n".join([*lines, f"Ask *what is in payment run {heads[0]['n']}?* for its bills. {WHERE}"])


def _state(head: dict[str, Any]) -> str:
    return f"marked paid {head['paid_on']}" if head["state"] == "paid" else "set aside" if head["state"] == "aside" else "not paid yet"


def _sum(head: dict[str, Any]) -> str:
    return f"{' + '.join(head['totals']) or 'no amount'} in {head['count']} bill{'' if head['count'] == 1 else 's'}"


def _one(store: Store, settings: Settings, day: date, n: int) -> Told:
    run = pay_run.view(store, settings, day, n)
    here = store.get_emails(list({row["id"] for row in (*run["bills"], *run["out"]) if not row["held"]}))
    emails: list[EmailRecord] = []

    def line(row: dict[str, Any]) -> str:
        notes = [*row["checks"], row["why"]]
        if row["held"]:
            return f"- A bill whose email is held as possible payment fraud{f', {label}' if (label := row['amount_label']) else ''}: {'; '.join(filter(None, notes))}"
        name = " · ".join(part for part in (f"**{row['vendor']}**", row["invoice"]) if part)
        due = f" · due {row['due_label']}" if row["due_label"] else ""
        said = f" — {'; '.join(filter(None, notes))}" if any(notes) else ""
        cite = ""
        if (email := here.get(row["id"])) is not None:
            if email not in emails:
                emails.append(email)
            cite = f" [{emails.index(email) + 1}]"
        return f"- {name} {row['amount_label'] or 'no amount read'}{due}{said}{cite}"

    lines = [f"**Payment run {n}** · made {run['made']} · {_state(run)} · {_sum(run)}{':' if run['bills'] else '.'}", *map(line, run["bills"][:SHOWN])]
    if len(run["bills"]) > SHOWN:
        lines.append(f"- and {len(run['bills']) - SHOWN} more")
    if run["out"]:
        lines += ["Not marked paid with it:" if run["state"] == "paid" else "In it, and not in its sum:", *map(line, run["out"][:SHOWN])]
        if len(run["out"]) > SHOWN:
            lines.append(f"- and {len(run['out']) - SHOWN} more")
    if run["state"] == "paid":
        lines.append("CloseDesk can't see what the bank paid: marked paid is what you said.")
    # Its sum is of every bill in it, and what is noted of one may be a colleague's words or come from earlier bills.
    drew_on = [one for row in (*run["bills"], *run["out"]) for one in (row["id"], *row["quoted"])]
    return Told("\n".join([*lines, WHERE]), emails, drew_on)
