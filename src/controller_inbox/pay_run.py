"""Payment runs: bills chosen on Bills to pay to be paid together, on one page for whoever approves, and marked done
together once they are paid (/app/pay-run, static/ui/pay_run.js; to print: templates/pay_run.html).

CloseDesk pays nothing and sends nothing: a run is a list on this computer. A bill has one state, the one Bills to pay
gives it. A run only keeps which bills were chosen and what they said then, and is held against Bills to pay each time it
is shown: a bill that was paid elsewhere, put on hold, cancelled, corrected or held as possible payment fraud since, or
that gives another amount now, is said to be so, isn't in the sum and isn't marked paid with the rest.

What can be chosen is what Bills to pay adds up, and nothing else. Held mail is never offered, and is refused when it is
asked for. A bill is in one open run at most, or it could be paid twice. A bill with no amount can be in a run, is in no
sum, and says so.

The page is taken to a bank: no account number is on it, whatever the mail says (``no_bank``).
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import re
from collections.abc import Collection
from datetime import date
from typing import Any

from controller_inbox import bills, fraud
from controller_inbox.clock import day_words
from controller_inbox.config import Settings
from controller_inbox.extract import redact_financial_secrets
from controller_inbox.money import NO_CENTS, symbol_for
from controller_inbox.patterns import when_used
from controller_inbox.services import Invalid, Missing, mark_bill, one_at_a_time
from controller_inbox.store import Store, invoice_key

ABOUT = "It is a list on your computer: CloseDesk pays nothing and sends nothing."
USE_FILE = "Pay to the bank details you already have on file for each vendor, never to details in an email."
HELD = "Now held as possible payment fraud: don't pay it. Check it by phone first"
NO_AMOUNT = "No amount was read: write it in from the bill. It isn't in the total"
NO_OK = "No one at your company has written an OK for it"
GONE = "Its email isn't here any more"
READ_AGAIN = "Its email was read again: choose the bill again"
NOT_MARKED = "Not marked: CloseDesk was closed before it was done"
LEFT_OUT = "bank details left out"
STATES = {"open": "Not paid yet", "paid": "Paid", "aside": "Set aside"}
# What stays with a bill in a run, as it was when it was chosen or marked paid.
_KEPT = ("vendor", "who", "address", "invoice", "what", "billed_to", "due", "due_label", "amount", "currency", "amount_label", "saving", "subject", "received", "ok", "checks")


# --- Words from the mail, with no bank details -------------------------------------------------------------------

# What may stand between the digits of one number, invisible characters too.
_GAP = r"(?: ?[-.,:/_\u2010-\u2015] ?|[ \u00a0\u00ad\u200b-\u200d\u2060\u202f]{1,2})"
# How long an IBAN is, by its country.
_IBAN_LONG = {
    "AD": 24, "AE": 23, "AL": 28, "AT": 20, "AZ": 28, "BA": 20, "BE": 16, "BG": 22, "BH": 22, "BR": 29, "BY": 28, "CH": 21, "CR": 22, "CY": 28, "CZ": 24, "DE": 22,
    "DK": 18, "DO": 28, "EE": 20, "EG": 29, "ES": 24, "FI": 18, "FO": 18, "FR": 27, "GB": 22, "GE": 22, "GI": 23, "GL": 18, "GR": 27, "GT": 28, "HR": 21, "HU": 28,
    "IE": 22, "IL": 23, "IQ": 23, "IS": 26, "IT": 27, "JO": 30, "KW": 30, "KZ": 20, "LB": 28, "LC": 32, "LI": 21, "LT": 20, "LU": 20, "LV": 21, "LY": 25, "MC": 27,
    "MD": 24, "ME": 22, "MK": 19, "MR": 27, "MT": 31, "MU": 30, "NL": 18, "NO": 15, "PK": 24, "PL": 28, "PS": 29, "PT": 25, "QA": 29, "RO": 24, "RS": 22, "SA": 24,
    "SC": 31, "SE": 24, "SI": 19, "SK": 24, "SM": 27, "ST": 25, "SV": 28, "TL": 23, "TN": 24, "TR": 26, "UA": 29, "VA": 22, "VG": 24, "XK": 20,
}
# Where else a SWIFT code's bank may be.
_OTHER_BANKS = dict.fromkeys(("US", "CA", "AU", "NZ", "JP", "CN", "HK", "SG", "IN", "ZA", "MX", "KR", "TW", "TH", "MY", "PH", "ID", "VN", "NG", "KE", "PA", "CL", "CO", "PE", "AR"), 0)
_IBAN = when_used(rf"(?i)(?<![A-Z0-9])[A-Z]{{2}}\d{{2}}(?:{_GAP}?[A-Z0-9]){{11,30}}")
_IBAN_SAID = when_used(rf"(?i)((?<![A-Z])IBAN(?![A-Z])[^A-Z0-9\n]{{0,5}}(?:(?:is|no|number|code)\b[^A-Z0-9\n]{{0,5}}){{0,2}})[A-Z]{{2}}\d{{2}}(?:{_GAP}?(?=[A-Z]*\d)[A-Z0-9]+)*")
_BANK = when_used(
    r"(?i)(?<![A-Z])(?:routing|aba|rtn|sort|s/c|swift|bic|iban|accounts?|acc|accts?|acnt|a/c|a\.c\.|konto(?:nummer|nr)?|kto|blz|ifsc|compte|cuenta|conto|rekening|giro|bsb|clabe|card|visa|mastercard|amex|ach|beneficiary"
    r"|(?:pay|deposit|transfer|remit)(?:\s+(?:in)?to(?![A-Z])|(?=\s+\d))"
    r"|bank(?:s|ing)?(?!\s+(?:street|st|road|rd|lane|avenue|ave)\b)|wire(?=\s+(?:to|transfer|details|instructions|payment|\d)))(?![A-Z])"
)
_SWIFT = when_used(
    r"(?i)((?<![A-Z])(?:swift|bic)(?:\s*/\s*(?:swift|bic))?(?:\s*[:#=]\s*|\s+(?=(?:code|is|no|number)\b))(?:(?:code|is|no|number)\b[^A-Z0-9\n]{0,4}){0,3})"
    r"[A-Z]{6}[A-Z0-9]{2}(?:[A-Z0-9]{3})?(?![A-Z0-9])"
)
_SWIFT_CODE = when_used(r"(?<![A-Za-z0-9])[A-Z]{4}([A-Z]{2})[A-Z0-9]{2}(?:[A-Z0-9]{3})?(?![A-Za-z0-9])")
_BANK_CODE = when_used(r"((?<![A-Za-z])(?i:swift|bic|bank)[^A-Za-z0-9\n]{1,5})([A-Z]{4}([A-Z]{2})[A-Z0-9]{2}(?:[A-Z0-9]{3})?)(?![A-Za-z0-9])")
# Words that would pass for one after "SWIFT", which is a name too.
_NO_CODE = {"HOLDINGS", "MACHINES", "COURIERS", "CARRIERS", "SUPPLIES", "ELECTRIC", "TRUCKING"}
_IFSC = when_used(r"(?<![A-Za-z0-9])[A-Z]{4}0[A-Z0-9]{6}(?![A-Za-z0-9])")
_MASKED = when_used(r"(?i)(?:(?<![*\u2022])[*\u2022]+|(?<![A-Z0-9])x+|(?<!\.)\.{2,}|\u2026|(?<![A-Z])ending(?:\s+(?:in|with))?)[\s-]{0,3}\d{2,6}(?!\d)")
_MASKED_BY_ITSELF = when_used(r"(?i)(?:(?<![*\u2022])[*\u2022]{2,}|(?<![A-Z0-9])x{2,})[\s-]{0,3}\d{4}(?!\d)")
_SORT = when_used(rf"(?i)((?<![A-Z])(?:sort(?:[\s_-]*code)?|s/c)[^A-Z0-9\n]{{0,4}})\d\d{_GAP}\d\d{_GAP}\d\d(?!\d)")  # "12/10/26" too, which looks like a day
_CARD = when_used(rf"\d{{4}}(?:{_GAP}\d{{4}}){{3}}")
# Numbers that are what they look like: money, days, years, and a number that says what it is of ("INV-20431").
_PLAIN = (
    r"[$\u20ac\u00a3\u00a5]\s?(?:\d{1,3}(?:[.,]\d{3})+|\d{1,6}|\d+(?=\.\d\d))(?:[.,]\d{1,2})?(?![\d]|[-.,/_]\d)"
    r"|(?<![\d])(?<!\d[-./_: ])\d{1,7}(?:\.\d{1,2})?\s?(?:USD|EUR|GBP|CAD|AUD|CHF|JPY)(?![A-Za-z])"
    r"|(?<![A-Za-z])(?i:jan|feb|mar|apr|may|jun|jul|aug|sept?|oct|nov|dec)[a-z]{0,6}\.?\s\d{1,2},?\s(?:19|20)\d{2}(?![\d]|[-./_ ]\d)"
    r"|(?<![\d])(?<!\d[-./_: ])(?:0?[1-9]|1[0-2])/(?:19|20)\d{2}(?![\d]|[-./_ ]\d)"
    r"|(?<![\d])(?<!\d[-./_: ])(?:19|20)\d{2}[-/]\d{2}(?![\d]|[-./_ ]\d)"
    r"|(?<![\d])(?<!\d[-./_: ])(?:[01]?\d|2[0-3]):[0-5]\d(?![\d]|[-.:/_ ]\d)"
    r"|(?<![\d])(?<!\d[-./_])\d{1,3}(?:,\d{3})+(?:\.\d{1,2})?(?![\d]|[-./_,]\d)"
    r"|(?<![\d])(?<!\d[-./_])\d+\.\d{2}(?![\d]|[-./_]\d)"
    r"|(?<![\d])(?<!\d[-./_])(?:19|20)\d{2}([-./])(?:0?[1-9]|1[0-2])\1(?:0?[1-9]|[12]\d|3[01])(?![\d]|[-./_]\d)"
    r"|(?<![\d])(?<!\d[-./_])(?:0?[1-9]|[12]\d|3[01])([-./])(?:0?[1-9]|[12]\d|3[01])\2(?:19|20)\d{2}(?![\d]|[-./_]\d)"
    r"|(?<![\d])(?<!\d[-./_ ])(?:0?[1-9]|1[0-2])/(?:0?[1-9]|[12]\d|3[01])/\d{2}(?![\d]|[-./_]\d)"
    r"|(?<![\d])(?<!\d[-./_ ])(?:19|20)\d{2}(?![\d]|[-./_ ]\d)"
    r"|(?P<named>(?<![A-Za-z])(?:(?i:inv|invoices?|p\.?o|bill|job|project|order|quote|estimate|contract|lot|unit|suite|phase))[ #:._-]{0,3}(?:(?i:no|number)[ #:._-]{0,3})?\d[\d-]{0,12}(?![\d]|[-./_ ]\d)"
    r"|(?<![A-Za-z0-9])(?!(?:AC|ACC|ACCT|RTN|ABA|BSB|IBAN|SC|BIC|BANK|CARD)-)[A-Z]{2,5}-\d{1,6}(?![\d]|[-./_ ]\d))"
)
_FIGURE = rf"(?P<figure>\d(?:{_GAP}?\d)*)"
_NUMBERS = when_used(rf"{_PLAIN}|{_FIGURE}")


# What may stand between "account" and its number, and what comes before a telephone's.
_ITS_NUMBER = when_used(r"(?i)[^A-Z0-9\n]*(?:(?:no|nr|number|num|is|code|ending|in|with|last|four|digits|the|our|new|to|at|now)[^A-Z0-9\n]+)*$")
_PHONE = when_used(r"(?i)(?<![A-Z])(?:tel|telephone|phone|call|fax|mobile|cell)[^A-Z0-9\n]{0,4}$")


def _is_routing(digits: str) -> bool:
    return len(digits) == 9 and digits.isascii() and digits != "0" * 9 and sum(int(one) * by for one, by in zip(digits, (3, 7, 1) * 3)) % 10 == 0


def _iban(match: re.Match[str]) -> str:
    """An IBAN left out, with what follows it kept: words may be read on from its end."""
    raw = match.group()
    ends = [at + 1 for at, one in enumerate(raw) if one.isalnum()]
    known = _IBAN_LONG.get(raw[:2].upper())
    for long in (known,) if known else range(min(34, len(ends)), 14, -1):
        if len(ends) < long:
            continue
        said = "".join(one for one in raw[: ends[long - 1]] if one.isalnum()).upper()
        if said.isascii() and int("".join(str(int(one, 36)) for one in said[4:] + said[:4])) % 97 == 1:
            return f"[{LEFT_OUT}]{no_bank(raw[ends[long - 1]:])}"
    return raw


def _after_bank(before: str) -> bool:
    """Whether a number comes straight after "account", "routing" and the like."""
    last = None
    for last in _BANK.finditer(before):
        pass
    return last is not None and bool(_ITS_NUMBER.match(before, last.end()))


def no_bank(text: str, keep: Collection[str] = ()) -> str:
    """Words from an email without any account, routing or card number in them, not even its last four digits. ``keep``:
    the numbers of the bill itself (its invoice and PO), which may be as long. Money, days and years stay as they are."""
    left_out = f"[{LEFT_OUT}]"
    text = _SORT.sub(rf"\1{left_out}", _IBAN.sub(_iban, _IBAN_SAID.sub(rf"\1{left_out}", text or "")))
    text = _IFSC.sub(left_out, _SWIFT.sub(rf"\1{left_out}", redact_financial_secrets(text)))
    text = _BANK_CODE.sub(lambda match: match.group(1) + left_out if match.group(3) in _IBAN_LONG | _OTHER_BANKS and match.group(2) not in _NO_CODE else match.group(), text)
    near = bool(_BANK.search(text.replace(LEFT_OUT, "")))
    if near:
        text = _SWIFT_CODE.sub(lambda match: left_out if match.group(1) in _IBAN_LONG | _OTHER_BANKS and re.search(r"\d", match.group()) else match.group(), text)
    text = (_MASKED if near else _MASKED_BY_ITSELF).sub(left_out, text)
    mine = sorted({" ".join(one.split()) for one in keep if one and re.search(r"\d", one)}, key=len, reverse=True)

    def figure(match: re.Match[str]) -> str:
        raw, named = match.group("figure"), match.group("named")
        before = match.string[max(0, match.start() - 60) : match.start()]
        if named is not None:  # "PO 12345678" is an order, "account PO 12345678" isn't
            digits = re.sub(r"\D", "", named)
            return left_out if len(digits) >= 5 and _after_bank(before) else named
        if raw is None:
            return match.group()
        digits = re.sub(r"\D", "", raw)
        if near and (len(digits) >= 6 or (len(digits) >= 4 and _after_bank(before))):
            return left_out
        by_itself = len(digits) >= 9 and not re.search(r"[^\d\s\u00ad\u200b-\u200d\u2060]", raw) and not _PHONE.search(before)
        return left_out if by_itself or _is_routing(digits) or _CARD.search(raw) else raw

    if not mine:
        return _NUMBERS.sub(figure, text)
    own = "|".join(re.escape(one) for one in mine)
    return re.sub(rf"(?<![A-Za-z0-9])(?i:{own})(?![A-Za-z0-9])|{_PLAIN}|{_FIGURE}", figure, text)


# --- What a bill says on a run ------------------------------------------------------------------------------------


_LONGEST = 400  # letters of one line on the page


def _row(bill: dict[str, Any], coding: dict[str, Any], paid_before: str) -> dict[str, Any]:
    """A bill of Bills to pay as a run has it."""
    mine = (bill["invoice"], bill["po"], bill["po_label"], *bill["codes"])

    def said(text: str) -> str:
        line = no_bank(" ".join(str(text or "")[:4 * _LONGEST].split()), mine)
        return line if len(line) <= _LONGEST else line[:_LONGEST].rstrip() + "\u2026"

    codes = ", ".join(" ".join(part for part in (code.get("code", ""), code.get("description", "")) if part) for code in coding.get("codes", []))
    if codes and bill["codes_status"] == "suggested":
        codes += " (suggested)"
    checks = [
        fraud.CHECK_FIRST if bill["caution"] else "", bills.WARNED if bill["warned"] else "", bill["note"], bill["check"], paid_before,
        bill["wrote"]["line"] if bill["wrote"] else "", bill["credit"]["line"] if bill["credit"] else "",
        NO_OK if bill["no_ok"] else "", NO_AMOUNT if bill["amount"] is None else "", bill["due_note"],
    ]
    return {
        "vendor": said(bill["vendor"]), "who": said(bill["who"]), "address": said(bill["vendor_email"]), "invoice": said(bill["invoice"]),
        "what": [part for part in (bill["pay_app"], said(bill["po_label"]), said(codes), said(bill["file"] or "")) if part],
        "billed_to": said(bill["billed_to"]), "due": bill["due"], "due_label": bill["due_label"], "amount": bill["amount"], "currency": bill["currency"],
        "amount_label": bill["amount_label"], "saving": said(bill["discount"]["line"]) if bill["discount"] else "",
        "subject": said(bill["subject"]), "received": bill["received_on"] if bill["received_at"] else "", "ok": said(bill["ok"]["line"]) if bill["ok"] else "",
        "checks": [said(check).rstrip(".") for check in checks if check],
    }


def _cant(bill: dict[str, Any]) -> str:
    """Why a bill that is still to pay can't be in a run; "" when it can. What Bills to pay doesn't add up can't."""
    if bill["locked"]:
        return HELD
    if bill["hold"] or bill["group"] == "hold":
        return no_bank(bill["hold"]["line"], (bill["invoice"], bill["po"])) if bill["hold"] else "On hold"
    if not bill["counted"] or bill["copy_of"]:
        return no_bank(bill["note"], (bill["invoice"], bill["po"])) or "Bills to pay doesn't add it up"
    if bill["amount"] is not None and bill["amount"] <= 0:
        return "Nothing to pay on it"
    return ""


def _look(bill: dict[str, Any], row: dict[str, Any]) -> bool:
    """Whether a bill is to be ticked by hand only, never with "due by": its ``row`` says to check something before it is
    paid, or it is long past due or put away until later."""
    return bool(row["checks"] or bill["cancelled"] or bill["paid_word"] or bill["later"] or bill["group"] == "old")


class _Now:
    """Bills to pay and the runs as they are at this moment."""

    def __init__(self, store: Store, settings: Settings, today: date):
        self.store, self.today = store, today
        self.runs = store.pay_runs()
        self.board = bills.board(store, settings, today)
        self.open = {(bill["id"], bill["key"]): bill for group in self.board["groups"] for bill in group["bills"]}
        self.off = {(bill["id"], bill["key"]): bill for bill in bills.taken_off(store, settings, today)}
        self.codings = store.cost_codings_for(list({email_id for email_id, _key in self.open}))
        # The bills of paid runs, by number: asked for again, perhaps by an email that came since.
        self.paid: dict[str, list[tuple[dict[str, Any], dict[str, Any]]]] = {}
        self.paid_itself: dict[tuple[str, str], dict[str, Any]] = {}  # and by which bill it is, with a number or without
        for run in self.runs:
            _settle(store, run)
            for one in run["bills"] if run["state"] == "paid" else ():
                if one["marked"]:
                    self.paid_itself.setdefault((one["email_id"], one["bill"]), run)
                if one["marked"] and (number := invoice_key(one["said"].get("invoice") or "")):
                    self.paid.setdefault(number, []).append((run, one))

    def held(self, email_id: str) -> bool:
        return _is_held(self.store, email_id)

    def paid_before(self, bill: dict[str, Any]) -> str:
        if run := self.paid_itself.get((bill["id"], bill["key"])):
            return f"It was marked paid in payment run {run['n']} on {day_words(run['paid_on'])}, and put back since: {bills.CHECK_PAID}"
        for run, one in self.paid.get(invoice_key(bill["invoice"]) or "", ()) if bill["invoice"] else ():
            if one["said"].get("amount") == bill["amount"] and one["said"].get("currency") == bill["currency"]:
                return f"An invoice with this number and amount was marked paid in payment run {run['n']} on {day_words(run['paid_on'])}: {bills.CHECK_PAID}"
        return ""

    def row(self, bill: dict[str, Any]) -> dict[str, Any]:
        coding = self.codings.get(bill["id"], {}) if bill["codes"] else {}
        return _row(bill, coding, self.paid_before(bill))


# --- Choosing -----------------------------------------------------------------------------------------------------


def choices(store: Store, settings: Settings, today: date, n: int | None = None) -> dict[str, Any]:
    """The page that makes a run, or changes which bills the open run ``n`` has: every bill to pay, first due first, with
    why it can't be chosen or what to check first, and the runs there are."""
    now = _Now(store, settings, today)
    run = next((one for one in now.runs if one["n"] == n), None) if n is not None else None
    if n is not None and run is None:
        raise Missing(str(n))
    if run is not None and run["state"] != "open":
        raise Invalid("This run isn't open any more, so its bills can't be changed.")
    mine = {(one["email_id"], one["bill"]) for one in run["bills"]} if run else set()
    elsewhere = {(one["email_id"], one["bill"]): other["n"] for other in now.runs if other["state"] == "open" and other["n"] != n for one in other["bills"]}
    groups = []
    for group in now.board["groups"]:
        rows = []
        for bill in group["bills"]:
            which = bill["id"], bill["key"]
            cant = _cant(bill) or (f"In payment run {elsewhere[which]}, not paid yet" if which in elsewhere else "")
            row = now.row(bill)
            rows.append({
                **row, "id": bill["id"], "bill": bill["key"], "symbol": symbol_for(bill["currency"]), "no_cents": symbol_for(bill["currency"]) in NO_CENTS, "due_in": bill["due_in"], "which": no_bank(bill.get("which", ""), (bill["invoice"], bill["po"])),
                "cant": cant, "look": not cant and _look(bill, row), "chosen": not cant and which in mine, "later": bill["later"],
            })
        if rows:
            groups.append({"key": group["key"], "label": group["label"], "bills": rows})
    still = {(row["id"], row["bill"]) for group in groups for row in group["bills"] if row["chosen"]}
    friday = date.fromordinal(today.toordinal() + (4 - today.weekday()) % 7)
    return {
        "n": n, "groups": groups, "held": len(now.board["held"]), "today": today.isoformat(), "due_by": friday.isoformat(),
        "gone": [{"key": "#".join(which), "name": _said_name(one["said"]) + (f" ({HELD[0].lower()}{HELD[1:]})" if now.held(one["email_id"]) else "")} for one in (run["bills"] if run else ()) if (which := (one["email_id"], one["bill"])) not in still],
        "made_of": _made_of(run), "runs": [_head(one, now) for one in now.runs], "about": ABOUT, "use_file": USE_FILE,
    }


def _made_of(run: dict[str, Any] | None) -> str:
    """Which bills a run has, in short: a page that began from others is out of date."""
    return hashlib.sha256(json.dumps(sorted([one["email_id"], one["bill"]] for one in run["bills"])).encode()).hexdigest()[:20] if run else ""


@one_at_a_time
def save(store: Store, settings: Settings, today: date, chosen: Any, n: int | None = None, was: str | None = None) -> int:
    """Make a run of these bills, or give them to the open run ``n``. Each is ``{"id": its email, "bill": which,
    "amount_label": as the page showed it}``. ``was``: which bills the run had when the page was opened (``made_of``). Nothing is saved when one of them can't be in a run, or reads otherwise now."""
    if not isinstance(chosen, list) or not all(isinstance(one, dict) for one in chosen):
        raise Invalid("Choose the bills on the page.")
    if not chosen:
        raise Invalid("Tick at least one bill first.")
    now = _Now(store, settings, today)
    run = next((one for one in now.runs if one["n"] == n), None) if n is not None else None
    if n is not None and run is None:
        raise Missing(str(n))
    if run is not None and was is not None and was != _made_of(run):
        raise Invalid("This run was changed in another window since, so nothing was saved. Its bills are ticked as they are now: look again.")
    held = {bill["id"] for bill in now.board["held"]}
    picked: dict[tuple[str, str], dict[str, Any]] = {}
    for one in chosen:
        which = _text(one.get("id")), _text(one.get("bill"))
        if which[0] in held or _is_held(store, which[0]):
            raise Invalid(notice="bill-held")
        bill = now.open.get(which)
        if bill is None:
            raise Invalid("One of these bills isn't to pay any more. The list is as it is now: look again.")
        name = _name(bill)
        if why := _cant(bill):
            raise Invalid(f"{name} can't be in a run. {why}.")
        if one.get("amount_label") != bill["amount_label"]:
            raise Invalid(f"{name} says {bill['amount_label'] or 'no amount'} now, not what the page showed. The list is as it is now: look again.")
        picked[which] = now.row(bill)
    made, taken = store.save_pay_run(n, [(*which, {name: said[name] for name in _KEPT}) for which, said in picked.items()], made_on=today.isoformat())
    if taken:
        raise Invalid(f"{_name(now.open[taken])} is in another payment run that isn't paid yet.")
    if made is None:
        raise Invalid("This run isn't open any more, so its bills can't be changed.")
    return made


def _text(value: Any) -> str:
    """What a page sent as text the store can look up: half of a character pair can't be."""
    return str(value or "").encode("utf-8", "replace").decode()


def _said_name(said: dict[str, Any]) -> str:
    return " ".join(part for part in (said.get("vendor"), said.get("invoice")) if part)


def _is_held(store: Store, email_id: str) -> bool:
    """Held as possible payment fraud, or held when it was deleted in Outlook."""
    email = store.get_email(email_id)
    return fraud.attachments_locked(email) if email is not None else bool(store.held_gone([email_id]))


def _name(bill: dict[str, Any]) -> str:
    return no_bank(" ".join(part for part in (bill["vendor"], bill["invoice"]) if part), (bill["invoice"],))


# --- A run --------------------------------------------------------------------------------------------------------


def view(store: Store, settings: Settings, today: date, n: int) -> dict[str, Any]:
    """One run: its bills as they are now, which of them are in the sum, and why the others aren't."""
    now = _Now(store, settings, today)
    return _view(_found(now, n), now)


def _found(now: _Now, n: int) -> dict[str, Any]:
    run = next((one for one in now.runs if one["n"] == n), None)
    if run is None:
        raise Missing(str(n))
    return run


def _head(run: dict[str, Any], now: _Now) -> dict[str, Any]:
    rows = _rows(run, now)
    counted = [row for row in rows if row["counted"]]
    return {
        "n": run["n"], "state": run["state"], "state_label": f"Paid {day_words(run['paid_on'], now.today)}" if run["state"] == "paid" else STATES[run["state"]],
        "made": day_words(run["made_on"]), "paid_on": day_words(run["paid_on"]) if run["paid_on"] else "", "count": len(counted), "totals": bills.totals(counted),
        "left": len(rows) - len(counted), "no_amount": sum(1 for row in counted if row["amount"] is None),
    }


def _view(run: dict[str, Any], now: _Now) -> dict[str, Any]:
    rows = _rows(run, now)
    seen = json.dumps([run["state"], [[row["id"], row["bill"], row["counted"], row["amount_label"], row["vendor"], row["invoice"], row["due"], row["why"], row["checks"]] for row in rows]])
    return {
        **_head(run, now), "bills": [row for row in rows if row["counted"]], "out": [row for row in rows if not row["counted"]],
        "today": day_words(now.today.isoformat()), "about": ABOUT, "use_file": USE_FILE, "seen": hashlib.sha256(seen.encode()).hexdigest()[:20],
    }


def _rows(run: dict[str, Any], now: _Now) -> list[dict[str, Any]]:
    emails = now.store.get_emails([one["email_id"] for one in run["bills"]])
    held_gone = now.store.held_gone([one["email_id"] for one in run["bills"] if one["email_id"] not in emails])
    rows = []
    for one in run["bills"]:
        which = one["email_id"], one["bill"]
        said = {"checks": [], "what": [], **one["said"]}
        email, bill = emails.get(which[0]), now.open.get(which)
        held = fraud.attachments_locked(email) if email is not None else which[0] in held_gone  # deleted since, it is no safer
        said.update(due_label=day_words(said.get("due") or "", now.today), received_label=day_words(said.get("received") or "", now.today))
        row = {**said, "id": which[0], "bill": which[1], "here": email is not None, "held": held, "counted": False, "why": ""}
        if run["state"] == "paid":
            row["counted"] = bool(one["marked"])  # as it was then
            row["why"] = "" if one["marked"] else one["left_out"] or NOT_MARKED
            if one["marked"] and held:
                row["checks"] = ["Its email is held as possible payment fraud since: check this payment by phone"]
            elif one["marked"] and bill is not None:
                row["checks"] = ["Put back since: it is on Bills to pay again"]
        elif held:
            row["why"] = HELD
        elif bill is None:
            row["why"] = _gone(which, email, now)
        elif why := _cant(bill):
            row["why"] = why
        else:
            fresh = now.row(bill)
            if [fresh[part] for part in ("amount", "currency", "invoice", "vendor")] != [said.get(part) for part in ("amount", "currency", "invoice", "vendor")]:
                was, is_ = (" ".join(part for part in (one_["vendor"], one_["invoice"], one_["amount_label"] or "no amount") if part) for one_ in ({"vendor": "", "invoice": "", "amount_label": "", **said}, fresh))
                row["why"] = f"It reads differently since it was chosen: {is_} now, {was} then. Change the bills of this run to take it as it is now"
            else:
                row.update(fresh, counted=True)
                if fresh["due"] != said.get("due"):
                    row["checks"] = [*fresh["checks"], f"Its due day was {said.get('due_label') or 'not known'} when it was chosen"]
        if held:  # nothing more of held mail than what names it
            row.update(what=[], subject="", saving="", ok="", who="")
            if not row["counted"]:
                row.update(amount=None, amount_label="", checks=[])
        rows.append(row)
    return rows


def _gone(which: tuple[str, str], email: Any, now: _Now) -> str:
    """Why a bill that was chosen isn't among those to pay."""
    if email is None:
        return GONE
    if which in now.off:
        off = now.off[which]
        return "Marked not a bill" if off["mark"] == "not_bill" else f"Already marked done{_on(off['marked_at'])}: {bills.CHECK_PAID}"
    if day := now.store.done_day(which[0]):
        return f"Already marked done{_on(day)}: {bills.CHECK_PAID}"
    return READ_AGAIN


def _on(stamp: str) -> str:
    return f" on {day_words(stamp[:10])}" if stamp else ""


def _stamp(store: Store, email_id: str, bill: str) -> str:
    """The mark that says this bill is done: its own, or its email's."""
    mark = store.bill_marks([email_id]).get(email_id, {}).get(bill)
    if mark is not None:
        return mark["at"] if mark["mark"] == "done" else ""
    return store.done_day(email_id)


_ON_ITS_WAY = "?"


def _settle(store: Store, run: dict[str, Any]) -> None:
    """A run read while CloseDesk was closed between marking a bill and noting it on the run: whether it was marked."""
    for one in run["bills"]:
        if one["marked"] == _ON_ITS_WAY:
            one["marked"] = _stamp(store, one["email_id"], one["bill"])


@one_at_a_time
def mark_paid(store: Store, settings: Settings, today: date, n: int, seen: str) -> dict[str, Any]:
    """Mark the bills of an open run done, those in its sum and no other. ``seen``: the run as the page showed it
    (``view``); refused when it is otherwise now, so nothing is marked that the person hasn't looked at."""
    now = _Now(store, settings, today)
    run = _found(now, n)
    if run["state"] != "open":
        raise Invalid("This run is marked paid already." if run["state"] == "paid" else "This run is set aside. Take it up again first.")
    shown = _view(run, now)
    if seen != shown["seen"]:
        raise Invalid("Something about these bills changed since the page was opened, so nothing was marked. The page is as it is now: look again.")
    if not shown["bills"]:
        raise Invalid("No bill of this run is to pay as it stands, so nothing was marked.")
    moved, _taken = store.move_pay_run(n, "open", "paid", paid_on=today.isoformat())
    if not moved:
        raise Invalid("This run is marked paid already.")
    for row in shown["out"]:
        store.set_run_marks(n, {(row["id"], row["bill"]): ("", row["why"], _as_kept(run, row))})
    marked = 0
    for row in shown["bills"]:
        try:
            if on := _stamp(store, row["id"], row["bill"]):  # from another page, since the run was worked out
                stamp, why = "", f"Already marked done{_on(on)}: {bills.CHECK_PAID}"
            else:
                store.set_run_marks(n, {(row["id"], row["bill"]): (_ON_ITS_WAY, "", {name: row[name] for name in _KEPT})})
                mark_bill(store, settings, row["id"], row["bill"], "done", today)
                stamp, why = _stamp(store, row["id"], row["bill"]), ""
        except (Missing, Invalid):
            stamp, why = "", HELD if _is_held(store, row["id"]) else READ_AGAIN
        marked += bool(stamp)
        store.set_run_marks(n, {(row["id"], row["bill"]): (stamp, why, {name: row[name] for name in _KEPT})})
    if not marked:
        store.move_pay_run(n, "paid", "open")
        raise Invalid("None of these bills could be marked. The page is as it is now: look again.")
    return {"marked": marked, "left": len(shown["bills"]) + len(shown["out"]) - marked}


def _as_kept(run: dict[str, Any], row: dict[str, Any]) -> dict[str, Any]:
    return next(one["said"] for one in run["bills"] if (one["email_id"], one["bill"]) == (row["id"], row["bill"]))


@one_at_a_time
def undo_paid(store: Store, settings: Settings, today: date, n: int) -> dict[str, Any]:
    """The bills a run marked done are to pay again, and the run is open. One that was put back or marked again since, or
    whose email is gone, stays as it is."""
    run = store.pay_run(n)
    if run is None:
        raise Missing(str(n))
    if run["state"] != "paid":
        raise Invalid("This run isn't marked paid any more.")
    _settle(store, run)
    _none_elsewhere(store, run)
    # Open again last: closed half-way, the run is still paid and the rest can be undone.
    back = left = 0
    for one in reversed(run["bills"]):
        if not one["marked"]:
            continue
        which = one["email_id"], one["bill"]
        try:
            if _stamp(store, *which) != one["marked"]:
                raise Invalid
            mark_bill(store, settings, *which, "", today)
            back += 1
        except (Missing, Invalid):
            left += 1
        store.set_run_marks(n, {which: ("", "", one["said"])})
    store.set_run_marks(n, {(one["email_id"], one["bill"]): ("", "", one["said"]) for one in run["bills"]})
    _reopen(store, run, "paid", "This run isn't marked paid any more.")
    return {"back": back, "left": left}


@one_at_a_time
def set_aside(store: Store, n: int, undo: bool = False) -> None:
    """Put away an open run that won't be paid as it is: its bills stay to pay and can be chosen for another. Or take it up again."""
    run = store.pay_run(n)
    if run is None:
        raise Missing(str(n))
    if undo:
        return _reopen(store, run, "aside", "This run isn't set aside any more.")
    if not store.move_pay_run(n, "open", "aside")[0]:
        raise Invalid("This run isn't open any more.")


def _none_elsewhere(store: Store, run: dict[str, Any]) -> None:
    """A run can't be open again while one of its bills is in another that is."""
    there = {(one["email_id"], one["bill"]) for other in store.pay_runs("open") if other["n"] != run["n"] for one in other["bills"]}
    for one in run["bills"]:
        if (one["email_id"], one["bill"]) in there:
            raise Invalid(f"{_said_name(one['said'])} is in another payment run that isn't paid yet. Take it out there, or set that run aside, first.")


def _reopen(store: Store, run: dict[str, Any], was: str, not_so: str) -> None:
    moved, taken = store.move_pay_run(run["n"], was, "open")
    if taken:
        _none_elsewhere(store, run)
    if not moved:
        raise Invalid(not_so)


def in_runs(store: Store) -> dict[str, int]:
    """The open run each bill is in, by "email#which", for the rows of Bills to pay."""
    return {f"{one['email_id']}#{one['bill']}": run["n"] for run in store.pay_runs("open") for one in run["bills"]}


def as_csv(found: dict[str, Any]) -> str:
    """A run as a spreadsheet: a row a bill, those that aren't in its sum last, with why (``view``)."""
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["payment_run", "vendor", "invoice", "for", "billed_to", "due", "amount", "currency", "in_total", "early_payment", "check_first", "ok", "from", "email_subject", "received", "email_id"])
    cell = fraud._cell
    for row in [*found["bills"], *found["out"]]:
        writer.writerow([
            found["n"], cell(row["vendor"]), cell(row["invoice"]), cell("; ".join(row["what"])), cell(row.get("billed_to", "")), row["due"],
            "" if row["amount"] is None else f"{row['amount']:.2f}", row["currency"] or "USD", "yes" if row["counted"] and row["amount"] is not None else "no",
            cell(row["saving"]), cell("; ".join([row["why"], *row["checks"]] if row["why"] else row["checks"])), cell(row["ok"]), cell(row["address"]), cell(row["subject"]), row["received"], row["id"],
        ])
    return buf.getvalue()
