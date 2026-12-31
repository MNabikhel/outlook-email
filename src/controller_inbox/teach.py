"""Teach a field: drag a box round a value on a file's page and say what it is (the invoice number, the total, the due
date...). CloseDesk uses that value for the email at once, and remembers the label printed beside it ("Invoice No.",
"Amount due") for that sender, so their next invoice is read the same way.

How a later file is read: its text is searched for the same label, and the value is taken from just after it on the
same line, or from the line below when the label was printed above the value. Only a value that reads as that kind
of field is taken (a date for a date, an amount for the total), so a label the sender prints elsewhere doesn't
fill a field with the wrong thing. A label is only learnt when it finds the value you showed on the file you showed
it on, and it is looked for in the same way after that (the last "Total", say, where the line items' column is headed
"Total" too). One address can send several vendors' bills (a payment portal): what was learnt from one vendor's file
doesn't change what another's says of itself (``letterhead``).

A taught field is a page fix of kind "field" (``fixes.py``): ``now`` is the field, ``was`` the value as read, and
``anchor`` holds the label and where the value is from it. Taking the fix back (Undo) forgets it: the email, and the
sender's other emails that learnt it, go back to what was read, or to what their files still teach.
"""

from __future__ import annotations

import copy
import math
import re
import time
from collections.abc import Callable
from dataclasses import replace
from datetime import date
from itertools import islice
from typing import TYPE_CHECKING

from controller_inbox import trouble
from controller_inbox.actions import tasks_before
from controller_inbox.extract import names_the_amount_due, own_due_days, own_numbers, parse_due_date, says_left_to_pay
from controller_inbox.money import POINT, THREE_DECIMALS, fmt_money, parse_amount, with_thousandths
from controller_inbox.models import TAUGHT_LISTS, ActionItem, ActionStatus, Changed, DocumentType, ExtractedFields
from controller_inbox.patterns import when_used

if TYPE_CHECKING:
    from controller_inbox.models import AttachmentRecord, EmailRecord
    from controller_inbox.store import Store

FIELDS = {
    "invoice_number": "Invoice number",
    "total": "Total",
    "due_date": "Due date",
    "invoice_date": "Invoice date",
    "po_number": "PO number",
    "vendor": "Vendor",
}
MAX_LABEL = 60
# Two boxes are on the same line when their middles are within this much of a line's height.
SAME_LINE = 0.6
# A label above a value is at most this far up the page (a fraction of its height).
ABOVE = 0.06

# An id as printed: a few letters, then a figure and what follows it ("KP-55120", "INV-7", "7741").
_ID = when_used(r"(?<![\w-])([A-Za-z]{0,6}[#\-/]?\d[\w\-/.]{0,28})(?![\w-])")
# Words a label for each field usually has: a label with one of them beats a nearer one without.
_HINTS = {
    "invoice_number": when_used(r"(?i)\b(invoice|inv|ref|reference|number|no|doc|document|bill)\b|#|№"),
    "po_number": when_used(r"(?i)\b(p\.?o|purchase|order)\b"),
    "total": when_used(r"(?i)\b(total|amount|balance|due|payable|pay)\b"),
    "due_date": when_used(r"(?i)\b(due|pay|payable|by)\b"),
    "invoice_date": when_used(r"(?i)\b(date|dated|issued)\b"),
    "vendor": when_used(r"(?i)\b(vendor|supplier|from|remit|company|payee)\b"),
}
# An amount, written 1,234.56 or 1.234,56 (group 4 is the thousands mark), with its currency when printed. Not a
# figure that is part of a longer one, a date ("11/30/2026") or a percentage ("20%").
_CURRENCY = r"(?:[$€£]|\b(?:USD|CAD|EUR|GBP|" + "|".join(THREE_DECIMALS) + r")\b)"
_MONEY = when_used(
    r"(?<![\w.,/-])\(?-?\s*(" + _CURRENCY + r"\s*)?-?\s*"
    r"(\d{1,15}" + POINT + r"\d{3}|\d{1,3}(?:([.,])\d{3})+(?:(?!\3)[.,]\d{1,2})?|\d+(?:[.,]\d{1,2})?)"
    r"\)?(?![\w/-]|\s*%|[.,]\d)"
)
_MONTH = r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?"
_DATE = when_used(
    r"(?i)\b(\d{4}[-/.]\d{1,2}[-/.]\d{1,2}|\d{1,2}[/.-]\d{1,2}[/.-]\d{2,4}|"
    r"" + _MONTH + r"\s+\d{1,2}(?:st|nd|rd|th)?,?\s+\d{4}|"
    r"\d{1,2}(?:st|nd|rd|th)?[\s-]+" + _MONTH + r",?[\s-]+\d{4})\b"
)


# Where a value starts in a box that also holds its label ("Total due $4,210.00", "Pay by Nov 15, 2026").
_VALUE_AT = {
    "total": _MONEY,
    "due_date": _DATE,
    "invoice_date": _DATE,
    "invoice_number": when_used(r"[#№]?\s*[A-Za-z]{0,6}[#\-/]?\d"),
    "po_number": when_used(r"[#№]?\s*[A-Za-z]{0,6}[#\-/]?\d"),
}


def _amounts(text: str) -> list[tuple[float, bool]]:
    """The amounts in ``text``, in order: (amount, printed as money: with a currency or a thousands mark or cents).
    A credit is negative: written in brackets ("(450.00)"), with a minus, or followed by "CR"."""
    out = []
    text = with_thousandths(_DATE.sub(" ", text))
    for found in _MONEY.finditer(text):
        figure, thousands = found.group(2), found.group(3)
        # The match holds its brackets and minus; a "CR" is the next word.
        credit = re.match(r"\s*CR\b", text[found.end():], re.IGNORECASE)
        amount = parse_amount(found.group(0) + (" CR" if credit else ""))
        if amount is None or amount == 0:
            continue
        out.append((float(amount), bool(found.group(1) or thousands or POINT in figure or re.search(r"[.,]\d{1,2}$", figure))))
    return out


def value_of(field: str, text: str, *, as_of: date) -> str | None:
    """The field's value from ``text`` as CloseDesk keeps it (an ISO date, an amount as a number, an id as printed),
    or None when the words don't read as one."""
    text = " ".join((text or "").split())
    if not text:
        return None
    if field in ("due_date", "invoice_date"):
        found = _DATE.search(text)
        return parse_due_date(found.group(1), as_of=as_of) if found else None
    if field == "total":
        # The first amount printed as money ("$4,210.00 incl. 20% VAT" is 4,210.00), else the first figure.
        amounts = _amounts(text)
        best = next((amount for amount, as_money in amounts if as_money), None)
        if best is None and amounts:
            best = amounts[0][0]
        return str(best) if best is not None else None
    if field in ("invoice_number", "po_number"):
        # An amount ("$2,118.40") isn't an id: its figures are left out first.
        words = _MONEY.sub(lambda m: " " if m.group(1) or m.group(3) else m.group(0), text)
        for found in _ID.finditer(words):
            token = found.group(1).strip(" .#")
            if len(token) < 2 or _DATE.search(token) or not re.search(r"\d", token):
                continue
            if re.fullmatch(r"\d+[.,]\d{2}", token):
                continue
            return token
        return None
    if field == "vendor":
        words = re.sub(r"\s+", " ", text).strip(" :-,")
        return words[:120] if re.search(r"[A-Za-z]{2}", words) else None
    raise ValueError(field)


def shown(field: str, value: str, fields: ExtractedFields | None = None) -> str:
    """The value as the page and messages show it; a total with the mark of its currency, from the ``fields`` it is
    one of."""
    if field == "total":
        try:
            amount = float(value)
        except ValueError:
            return value
        return fields.amount_text(amount) if fields is not None else fmt_money(amount)
    return value


# On the page -------------------------------------------------------------------------------------------


def _overlap_share(region: dict, box: dict) -> float:
    """How much of the region lies inside the box."""
    x0, y0 = max(region["x"], box["x"]), max(region["y"], box["y"])
    x1 = min(region["x"] + region["w"], box["x"] + box["w"])
    y1 = min(region["y"] + region["h"], box["y"] + box["h"])
    if x1 <= x0 or y1 <= y0:
        return 0.0
    area = max(region["w"] * region["h"], 1e-9)
    return (x1 - x0) * (y1 - y0) / area


def _label_words(text: str) -> str:
    """A label as it's matched on later files: its words, without figures, at most a few of them."""
    words = [word for word in re.sub(r"\S*\d\S*", " ", text or "").split() if re.search(r"[A-Za-z]", word) or word in ("#", "№")]
    while words and not re.search(r"[A-Za-z]", words[0]):
        words.pop(0)
    return " ".join(words[-6:]).strip()[:MAX_LABEL]


def field_fix(found: list[dict], box: dict, field: str, *, as_of: date) -> dict:
    """A taught field at ``box`` (fractions of the page) on a page whose boxes are ``found``. ValueError (with a
    sentence to show) when the words there don't read as that field."""
    if field not in FIELDS:
        raise ValueError("Choose what this is: invoice number, total, due date, invoice date, PO number or vendor.")
    try:
        box = {key: float(box[key]) for key in ("x", "y", "w", "h")}
    except (TypeError, KeyError, ValueError):
        raise ValueError("Drag a box round the value.") from None
    if not all(math.isfinite(v) for v in box.values()):
        raise ValueError("Drag a box round the value.")
    box = {key: min(max(v, 0.0), 1.0) for key, v in box.items()}
    inside = sorted((r for r in found if _overlap_share(r, box) >= 0.3), key=lambda r: (round(r["y"], 3), r["x"]))
    words = " ".join(r["text"] for r in inside)
    value = value_of(field, words, as_of=as_of)
    if value is None:
        what = FIELDS[field].lower()
        raise ValueError(f"The words in that box ({words[:60] or 'none'}) don't read as {'an' if what[0] in 'aeiou' else 'a'} {what}. Drag across just the {what}.")
    label, position = _label(found, inside, box, field)
    return {
        "kind": "field",
        **box,
        "was": shown(field, value),
        "now": field,
        "anchor": {"label": label, "position": position, "value": value},
    }


def _label(found: list[dict], inside: list[dict], box: dict, field: str) -> tuple[str, str]:
    """The label printed beside the value: in the same box as it ("Total due $4,210.00"), before it on its line
    ("Invoice No:  7741"), or on the line above. Of several, one with a word that fits the field ("Amount Due" for a
    total) beats a nearer one without; then the nearest. ("", "") when there's none.

    A label is never the value's own words. A vendor is words itself, so a box round it holds no label, and only a
    label that says it is one ("From", "Supplier") is learnt for it: a heading beside the name isn't."""
    starts = _VALUE_AT.get(field)
    for region in inside if starts is not None else []:
        at = starts.search(region["text"])
        lead = _label_words(region["text"][: at.start()]) if at else ""
        if lead and region["text"].strip().startswith(lead.split()[0]):
            return lead, "right"
    middle = box["y"] + box["h"] / 2
    height = max(box["h"], 0.008)
    hint = _HINTS.get(field)
    candidates: list[tuple[bool, float, str, str]] = []
    for r in found:
        words = _label_words(r["text"])
        if r in inside or not words:
            continue
        fits = bool(hint and hint.search(words))
        if field == "vendor" and not fits:
            continue
        same_line = abs((r["y"] + r["h"] / 2) - middle) <= height * SAME_LINE + 0.004
        if same_line and r["x"] + r["w"] <= box["x"] + 0.01:
            gap = box["x"] - (r["x"] + r["w"])
            if gap <= 0.35:
                candidates.append((not fits, gap, words, "right"))
        elif r["y"] + r["h"] <= box["y"] + 0.002 and box["y"] - (r["y"] + r["h"]) <= ABOVE:
            if r["x"] < box["x"] + box["w"] and r["x"] + r["w"] > box["x"] - 0.02:
                aligned = abs(r["x"] - box["x"]) <= 0.05 or abs((r["x"] + r["w"]) - (box["x"] + box["w"])) <= 0.05
                gap = (box["y"] - (r["y"] + r["h"])) * (2 if aligned else 4)
                candidates.append((not fits, gap, words, "below"))
    if not candidates:
        return "", ""
    _unfit, _gap, words, position = min(candidates, key=lambda c: (c[0], c[1]))
    return words, position


# On the email ------------------------------------------------------------------------------------------


def with_taught(fields: ExtractedFields, field: str, value: str, *, by: str, label: str = "") -> ExtractedFields:
    """``fields`` with the taught value put first, and noted as taught. The list as the scripts read it is kept
    (``as_read``) the first time, so Undo can put it back."""
    taught = {**fields.taught, field: {"value": value, "by": by, "label": label}}
    updated = ExtractedFields.from_dict({**fields.to_dict(), "taught": taught})
    name = TAUGHT_LISTS.get(field)
    if name is None:
        return updated
    if field not in updated.as_read:
        updated.as_read = {**updated.as_read, field: list(getattr(updated, name))}
    first: str | float = float(value) if field == "total" else value
    keep = 6 if field in ("due_date", "vendor") else 8
    setattr(updated, name, [first, *[v for v in getattr(updated, name) if v != first]][:keep])
    return updated


def without_taught(fields: ExtractedFields, field: str) -> ExtractedFields:
    """``fields`` with a taught value taken back (Undo): no longer preferred, and its list back as the scripts read
    it."""
    taught = {key: entry for key, entry in fields.taught.items() if key != field}
    updated = ExtractedFields.from_dict({**fields.to_dict(), "taught": taught})
    if field in updated.as_read:
        setattr(updated, TAUGHT_LISTS[field], list(updated.as_read[field]))
        updated.as_read = {key: items for key, items in updated.as_read.items() if key != field}
    return updated


def _email_taught(email: EmailRecord, field: str) -> None:
    """The email's field as its files now teach it: what you showed on one of them, else what was learnt, else
    what was read."""
    entries = [a.extracted_fields.taught.get(field) or {} for a in email.attachments]
    entries = [entry for entry in entries if entry.get("value")]
    entry = next((e for e in entries if e.get("by") == "you"), entries[0] if entries else None)
    email.extracted = without_taught(email.extracted, field)
    if entry is not None:
        email.extracted = with_taught(email.extracted, field, entry["value"], by=entry.get("by", "you"), label=entry.get("label", ""))


def templates(store: Store, email: EmailRecord | str, *, not_attachment: str = "") -> list[dict]:
    """What was taught on the files of this email's sender, newest first, one per field and vendor: {field, label,
    position}, with the way the label is looked for (``pick``) and the name at the top of the file it was taught on
    (``vendor``) when they are known. From an address that sends many vendors' files, only what was taught on this
    vendor's (``senders.fixes_for``); by the address alone when that is all that is given."""
    from controller_inbox.senders import fixes_for

    taught = store.sender_fixes(email, not_attachment=not_attachment) if isinstance(email, str) else fixes_for(store, email, not_attachment=not_attachment)
    seen: set[tuple[str, str]] = set()
    wrong: set[tuple[str, str, str]] = set()  # labels that led to a value you have since put right, and on whose file
    out = []
    for fix in taught:
        anchor = fix.get("anchor") or {}
        key = (fix["now"], anchor.get("vendor") or "")
        if fix["kind"] != "field":
            continue
        theirs = anchor.get("vendor") or ""
        overruled = any(
            (field, label) == (fix["now"], anchor.get("label")) and (not on or not theirs or on == theirs) for field, label, on in wrong
        )
        if anchor.get("overrules") and not overruled:  # a slip since put right has no say
            wrong.add((fix["now"], anchor["overrules"], anchor.get("on") or ""))  # for the older ones: newest come first
        if overruled or key in seen or not anchor.get("label"):
            continue
        seen.add(key)
        known = {name: anchor[name] for name in ("pick", "vendor", "over_own") if anchor.get(name)}
        out.append({"field": fix["now"], "label": anchor["label"], "position": anchor.get("position") or "right", **known})
    return out


# Words a file starts with that name no one: what kind of paper it is, and a month.
_NO_NAME = frozenset(
    """invoice invoices bill statement tax credit debit memo note receipt page of date dated no number num original copy customer
    account order purchase estimate quote quotation proforma pro forma sales commercial final remittance advice due total amount
    document ref reference scanned with the and a for from id january february march april may june july august september
    october november december""".split()
)
_INVOICE_LABEL = when_used(r"(?i)\b(?:invoice|inv|bill)\b")
_ADDRESSED = when_used(r"(?i)\W*(?:bill|sold|ship|invoice|deliver)(?:ed)?\s*to\b|\W*(?:to|attn|attention|customer|client)\s*:")


def letterhead(text: str) -> str:
    """The name printed at the top of a file, as its letters: the first words that are neither what kind of paper it
    is ("INVOICE"), a number nor a date, before the block that says who it is to. "" when it can't be told."""
    lines = [line for line in (text or "")[:4000].splitlines() if line.strip() and not line.startswith("[")]
    for line in lines[:8]:
        for cell in line.split(" | "):
            if _ADDRESSED.match(cell):
                return ""
            words = [word for word in re.findall(r"[A-Za-z][A-Za-z'&.]*", re.sub(r"\S*\d\S*", " ", cell)) if word.strip(".").lower() not in _NO_NAME]
            name = re.sub(r"[^a-z]", "", " ".join(words).lower())
            if len(name) >= 4 and not cell.rstrip().endswith(":"):
                return name[:60]
    return ""


# How a label is looked for on a file, in the order tried: where it stands ("own": as the label of its line or cell;
# "any": as a column's name too; "loose": after other words on its line, as on a scan whose cells run together) and
# which of the places counts. A total is the last one on the page, anything else the first.
_PICKS = {
    True: ("own last", "own first", "any last", "any first", "loose last", "loose first"),
    False: ("own first", "own last", "any first", "any last", "loose first", "loose last"),
}
_STANDS = {"own": {"own"}, "any": {"own", "column"}, "loose": {"own", "loose"}}
# A word that makes a longer label of the one after it: "Sub Total", "Order Date".
_LONGER = when_used(
    r"(?i)\b(?:sub|order(?:ed)?|ship(?:ping|ped)?|delivery|due|invoice|statement|purchase|p\.?o\.?|customer|account|tax|vat|net|gross|prior|previous|project|job)[\s.-]*$"
)
_CELL_END = when_used(r" \| |\s{2,}|: ")


def _found(lines: list[str], template: dict, *, as_of: date) -> list[tuple[str, str]]:
    """Every value the template's label finds in a file's lines, top to bottom, with how the label stands there."""
    pattern = _label_pattern(template["label"])
    if pattern is None:
        return []
    field, below = template["field"], template["position"] == "below"
    out: list[tuple[str, str]] = []
    for index, line in enumerate(lines):
        # A label isn't printed dozens of times on one line: a file that is one long line is still read quickly.
        for found in islice(pattern.finditer(line), 20):
            before = _CELL_END.split(line[max(0, found.start() - 200) : found.start()])[-1]
            words = bool(re.search(r"[A-Za-z]", before))
            if _LONGER.search(before) or (words and " | " in line):
                continue  # the end of a longer label: "Total" in "Sub Total", "Date" in "Order Date"
            rest = line[found.start("after"):][:400]
            if found.group("after") == " " and not _starts_value(field, rest[1:]):
                continue  # the start of a longer label: "Total" in "Total VAT"
            if below:
                after = next((ln for ln in lines[index + 1 : index + 3] if ln.strip()), "")
                value = _below(field, line, after, found.start(), as_of=as_of)
            else:
                value = value_of(field, rest.partition(" | ")[0] if field == "vendor" and rest.strip(" :|") else rest[:120], as_of=as_of)
            if value is None:
                continue
            first = " | " not in line[: found.start()]
            alone = rest.lstrip(" :.#").startswith("|") or not rest.strip(" :.#")
            out.append((value, "loose" if words else "own" if first or alone or below else "column"))
            break
    return out


def _picked(places: list[tuple[str, str]], pick: str) -> str | None:
    stands, _, which = pick.partition(" ")
    values = [value for value, stand in places if stand in _STANDS[stands]]
    return values[-1 if which == "last" else 0] if values else None


def _same_value(field: str, one: str, two: str) -> bool:
    if field == "total":
        return abs(float(one) - float(two)) < 0.005
    return re.sub(r"\W", "", one).lower() == re.sub(r"\W", "", two).lower()


def learnable(fix: dict, text: str, *, as_of: date) -> dict:
    """The taught field with how its label finds the value again (``pick``) on the file it was shown on, whose text
    is ``text``, and the name at the top of that file. When the label doesn't find it (it is printed in other places,
    over other figures), it isn't learnt: the fix keeps the value and has no label."""
    from controller_inbox.documents import without_deletions
    from controller_inbox.extract import extract_fields

    anchor = dict(fix["anchor"])
    if not anchor.get("label"):
        return fix
    template = {"field": fix["now"], "label": anchor["label"], "position": anchor["position"]}
    places = _found(without_deletions(text or "").splitlines(), template, as_of=as_of)
    for pick in _PICKS[fix["now"] == "total"]:
        value = _picked(places, pick)
        if value is not None and _same_value(fix["now"], value, anchor["value"]):
            known = {"pick": pick, "vendor": letterhead(text)}
            # Shown where the file says another value under its proper name: that was the choice, for the next files too.
            if not _names(fix["now"], anchor["label"]) and _says_another(fix["now"], extract_fields(text, as_of=as_of), text, anchor["value"], as_of=as_of):
                known["over_own"] = True
            return {**fix, "anchor": {**anchor, **known}}
    return {**fix, "anchor": {**anchor, "label": "", "position": "", "unread": anchor["label"]}}


def overruling(fix: dict, att: AttachmentRecord) -> dict:
    """The taught field, noting the label that had read this file differently (``overrules``): you have put it right,
    so what was taught before with that label isn't used any more.

    A box with no label of its own (a total written in by hand, say) may only be this file's exception, so an earlier
    label that names the field is kept. "Subtotal", "Deposit" or "Total" are not: a box shown on one by mistake would
    go on giving the next files a wrong figure."""
    had = att.extracted_fields.taught.get(fix["now"]) or {}
    if not had.get("label") or _same_value(fix["now"], str(had["value"]), fix["anchor"]["value"]):
        return fix
    if not fix["anchor"].get("label") and _names(fix["now"], had["label"]):
        return fix
    return {**fix, "anchor": {**fix["anchor"], "overrules": had["label"], "on": letterhead(att.extracted_text or "")}}


def _names(field: str, label: str) -> bool:
    """Whether a label says outright that the field follows it. "Total", "Date" and "Ref" don't: they stand beside the
    amount due, the due date or the invoice number on one bill and beside something else on another."""
    if field == "total":
        return names_the_amount_due(label)
    if field == "due_date":
        return bool(_HINTS["due_date"].search(label))
    if field == "invoice_number":
        return bool(_INVOICE_LABEL.search(label))
    return True


def _says_another(field: str, read: ExtractedFields, text: str, value: str, *, as_of: date) -> bool:
    """Whether the file says itself, by its proper name, that the field (``read`` from ``text``) is other than ``value``."""
    if field == "total":
        own = read.payable
        return own is not None and not _same_value(field, str(own), value) and says_left_to_pay(text, own, float(value))
    if field == "due_date":
        own = read.due_dates[0] if read.due_dates else None
        return bool(own) and own != value and own in own_due_days(text, as_of=as_of)
    own = read.primary_invoice if field == "invoice_number" else None
    return bool(own) and not _same_value(field, own, value) and any(_same_value(field, number, own) for number in own_numbers(text))


def read_with(text: str, learnt: list[dict], *, as_of: date) -> dict[str, dict]:
    """The fields read from ``text`` with what was taught on the sender's other files: {field: {value, label}}. A
    value found with a label taught on another vendor's file also has ``other_vendor``, and one taught where the file
    said another value under its proper name has ``over_own``."""
    from controller_inbox.documents import without_deletions

    text = without_deletions(text or "")
    lines = text.splitlines()
    letters = re.sub(r"[^a-z]", "", text.lower()) if any(template.get("vendor") for template in learnt) else ""

    def strange(template: dict) -> bool:
        return bool(template.get("vendor")) and template["vendor"] not in letters

    out: dict[str, dict] = {}
    # What this vendor's own files taught first, then what can't be told, then another vendor's.
    for template in sorted(learnt, key=lambda t: 2 if strange(t) else 0 if t.get("vendor") else 1):
        field, total = template["field"], template["field"] == "total"
        if field in out:
            continue
        picks = _PICKS[total]
        if template.get("pick"):
            # As it was found on the file it was taught on; a total's label isn't then taken for a column's name.
            picks = (template["pick"], *(pick for pick in picks if pick != template["pick"] and not (total and pick.startswith("any"))))
        places = _found(lines, template, as_of=as_of)
        value = next((value for pick in picks if (value := _picked(places, pick)) is not None), None)
        if value is not None:
            out[field] = {"value": value, "label": template["label"], **({"other_vendor": True} if strange(template) else {})}
            if template.get("over_own"):
                out[field]["over_own"] = True
    return out


def _was_read(fields: ExtractedFields, field: str) -> bool:
    """Whether the file says the field itself, by a label the scripts know."""
    read = without_taught(fields, field)
    if field == "total":
        return read.primary_amount is not None
    name = TAUGHT_LISTS.get(field)
    return bool(name and getattr(read, name))


def with_learnt(fields: ExtractedFields, text: str, learnt: list[dict], *, as_of: date) -> tuple[ExtractedFields, list[str]]:
    """A file's ``fields`` with what its sender's other files teach read from its ``text``, and which were filled. What
    you taught on the file itself stays, and so does what the file says of itself when the label was learnt from
    another vendor's file. The file's own amount due, due date and invoice number stay too, when the label learnt is only
    "Total", "Date" or "Ref"."""
    filled = []
    for field, got in read_with(text, learnt, as_of=as_of).items():
        if (fields.taught.get(field) or {}).get("by") == "you":
            continue
        # A bare label doesn't beat what the file says by its proper name; nor does another vendor's label, or the
        # paper's own date shown as its due date.
        bare = not got.get("over_own") and not _names(field, got["label"])
        said = bare and _says_another(field, without_taught(fields, field), text, got["value"], as_of=as_of)
        if said or (got.get("other_vendor") or day_written(field, got["label"])) and _was_read(fields, field):
            if field in fields.taught:
                fields = without_taught(fields, field)
            continue
        fields = with_taught(fields, field, got["value"], by="learnt", label=got["label"])
        filled.append(field)
    return fields, filled


def _label_pattern(label: str) -> re.Pattern | None:
    # A label's closing mark isn't part of it: one learnt as "No." is found as "No:" on the next file.
    words = [re.escape(word.rstrip(":.,;") or word) for word in label.split() if word.strip(":.,;")]
    if not words or len("".join(label.split())) < 3:
        return None
    # The whole label, not the start of a longer word ("Ref" isn't "Reference"). What follows it is ``after``.
    return re.compile(r"(?i)(?<![A-Za-z])" + r"\W{0,3}".join(words) + r"(?![A-Za-z])(?P<after>\W{0,4})")


# A label that names the day a paper was written, not the day it is due.
_WRITTEN_ON = when_used(
    r"(?i)^(?:(?:(?:invoice|inv|bill|statement|order|issue|tax)[\s.]*)?(?:date[d]?|issued)"
    r"|tax\s*point|date\s+(?:of\s+(?:issue|invoice)|de\s+(?:la\s+)?facture)"
    r"|(?:rechnungs|factuur)?datum|fecha(?:\s+de\s+(?:la\s+)?factura)?)\W*$"
)


def day_written(field: str, label: str) -> bool:
    """Whether a due date was taught after the label of the paper's own date: most likely the wrong box."""
    return field == "due_date" and bool(_WRITTEN_ON.match(label or ""))


def _starts_value(field: str, text: str) -> bool:
    """Whether ``text`` starts with a value of the field, not another word of a longer label."""
    if field == "vendor":
        return True
    if field in ("due_date", "invoice_date"):
        return bool(_DATE.match(text))
    if field == "total":
        return bool(re.match(r"(?i)\(?-?\s*" + _CURRENCY + r"?\s*-?\d", text))
    return bool(re.match(r"[#№]?\s*[A-Za-z]{0,6}[#\-/]?\d", text))


def _below(field: str, heading: str, line: str, column: int, *, as_of: date) -> str | None:
    """The value on the line under a label: in the same cell when the page's rows were read as cells ("Date | Due |
    Total" over "10/01/2026 | 11/15/2026 | $1,250.00"), else the one starting nearest the label's column."""
    if " | " in heading and " | " in line:
        cells = line.split(" | ")
        cell = heading[:column].count(" | ")
        if cell < len(cells):
            value = value_of(field, cells[cell], as_of=as_of)
            if value is not None or len(cells) == heading.count(" | ") + 1:
                return value
    best = None
    for found in re.finditer(r"\S+(?:\s\S+){0,3}", line):
        value = value_of(field, found.group(0), as_of=as_of)
        if value is None:
            continue
        distance = abs(found.start() - column)
        if best is None or distance < best[0]:
            best = (distance, value)
    if best is None:
        return value_of(field, line, as_of=as_of)
    return best[1]


def apply_learnt(store: Store, email: EmailRecord, *, as_of: date) -> list[str]:
    """Read each of the email's files with what its sender's earlier files taught. Returns the fields filled.
    A field you taught on this file yourself stays as you taught it."""
    if not email.sender_email:
        return []
    filled: list[str] = []
    merged = email.extracted
    for att in email.attachments:
        learnt = templates(store, email, not_attachment=att.id)
        if not learnt:
            continue
        att.extracted_fields, found = with_learnt(att.extracted_fields, att.extracted_text or "", learnt, as_of=as_of)
        for field in found:
            got = att.extracted_fields.taught[field]
            if (merged.taught.get(field) or {}).get("by") != "you":
                merged = with_taught(merged, field, got["value"], by="learnt", label=got["label"])
            filled.append(field)
    email.extracted = merged
    return list(dict.fromkeys(filled))


# Saving it -------------------------------------------------------------------------------------------


def refile(
    store: Store, settings, email: EmailRecord, change: Callable[[EmailRecord], object] | None = None, *, ctx=None, codes: bool = True,
) -> EmailRecord:
    """Put on the stored email what is taught now (``change``), and file it again from that: due dates, tasks, priority
    and the AP cost code follow. Tasks already done stay done. ``change`` is given the email as it is stored, again when
    it was corrected, reported or taught something else before it was saved; returning False, it leaves it as it is.
    ``ctx`` is the fraud check's trust context, when the caller files several emails; ``codes=False`` leaves the cost
    codes for the caller to refresh."""
    from controller_inbox import cost_codes, fraud, payapp, statements

    before: list[ActionItem] = []
    read: tuple[str, str, str] | None = None
    held = left = False

    def taught(email: EmailRecord) -> bool:
        nonlocal before, read, held, left
        left = change is not None and change(email) is False
        before, held = tasks_before(email), fraud.attachments_locked(email)
        read = (email.folder, email.summary, email.model_status) if email.model_status != "script_draft" else None
        return not left

    def keep(email: EmailRecord) -> None:
        # The local model's reading (its folder, summary and tasks) stays: a field shown on the page doesn't undo it.
        # Not on an email held from now on, which says why it is held.
        stays = read is not None and (held or not fraud.attachments_locked(email))
        email.actions = _same_tasks(before, tasks_before(email), keep_dropped=stays)
        if stays:
            email.folder, email.summary, email.model_status = read

    if (stored := store.get_email(email.id)) is None:
        return email  # deleted in Outlook meanwhile
    email = fraud.refile_checked(store, settings, stored, ctx=ctx, change=taught, keep=keep)
    if left:
        return email
    statements.forget(store)
    payapp.settle(store, settings, email)
    if codes:
        cost_codes.refresh(store, settings, email_ids=[email.id])
    return store.get_email(email.id) or email


def _same_tasks(before: list[ActionItem], after: list[ActionItem], *, keep_dropped: bool) -> list[ActionItem]:
    """The tasks after filing again, with what the user did with them kept. A task's title carries the amount
    and the invoice number ("Code and enter invoice KP-55120 ($2,118.40)"), so a taught field gives it a new
    title: the one task of that kind it had before is the same task, and keeps its id and status (done stays
    done, and no second open task is made for it). With ``keep_dropped`` (the local model read the email) the
    tasks filing again didn't make, the model's own among them, are kept too."""
    old_ids = {item.id for item in before}
    new = [item for item in after if item.id not in old_ids]
    claimed: dict[str, ActionItem] = {}
    for item in new:
        same = [b for b in before if b.source == item.source]
        if len(same) != 1 or sum(1 for n in new if n.source == item.source) != 1:
            continue
        old = same[0]
        if old.status == ActionStatus.OPEN and any(a.id == old.id for a in after):
            continue  # still asked for under its own title
        claimed[item.id] = old
    taken = {old.id for old in claimed.values()}
    out = []
    for item in after:
        if item.id in claimed:
            old = claimed[item.id]
            out.append(replace(item, id=old.id, status=old.status, created_at=old.created_at))
        elif item.id not in taken:
            out.append(item)
    if keep_dropped:
        held = {item.id for item in out}
        out += [item for item in before if item.id not in held]
    return out


def read_fixed(store: Store, settings, email: EmailRecord, n: int, *, as_of: date) -> tuple[EmailRecord, bool]:
    """The email's file ``n`` read again from its text as now fixed (a figure put right on its page, or that fix
    taken back), as it was read when it came: its fields, then the email's (its own text's and its files'), and
    the email filed again from them (``refile``: done tasks and the model's reading stay). What you taught on the
    file stays as you taught it, and what its sender's other files teach is read again from the new text. ``email``
    is as loaded after the fix (or after Undo). Returns the email and whether its file's fields changed."""
    from controller_inbox import fraud
    from controller_inbox.pipeline import sent_date

    if fraud.check_read(store, settings, email, []):  # what you put right is the file's text too
        return store.get_email(email.id) or email, False
    file_id = email.attachments[n - 1].id
    anchor = sent_date(email.received_at, settings, fallback=as_of)
    changed = False

    def read(email: EmailRecord) -> bool:
        nonlocal changed
        att = _file_of(email, file_id)
        fresh = file_read_again(store, email, att, anchor) if att else None
        changed = fresh is not None and fresh.to_dict() != att.extracted_fields.to_dict()
        if changed:
            att.extracted_fields = fresh
            email.extracted = email_read_again(email, anchor)
        return changed

    return refile(store, settings, email, read), changed


def _file_of(email: EmailRecord, file_id: str) -> AttachmentRecord | None:
    return next((att for att in email.attachments if att.id == file_id), None)


def file_read_again(store: Store, email: EmailRecord, att: AttachmentRecord, anchor: date) -> ExtractedFields:
    """One of the email's files' fields, read from its text again, with the user's fixes laid over it: each page as the
    reading it is shown as. Where the other reading of a scan has another total, day due or number, that one is kept
    beside it (``ExtractedFields.other_reading``), for whoever pays the bill to check."""
    from controller_inbox import fixes, invoices, payapp, vision
    from controller_inbox.extract import extract_fields

    vendor = email.sender_name if email.sender_email else ""
    old = att.extracted_fields
    first = store.stored_text(att.id)
    own = [fix for fix in store.page_fixes(att.id, att.sha256) if fix["kind"] == "text"]
    text = fixes.apply_to_text(first, own) if first is not None else (att.extracted_text or "")
    def read(words: str) -> ExtractedFields:
        return payapp.with_pay_app(extract_fields(f"{att.filename}\n{words}", as_of=anchor, extra_vendor=vendor), att.filename, words)

    fresh = read(text)
    rows = store.page_readings(att.id, att.sha256) if first is not None else {}
    if rows:
        text, fresh = _of_both_readings(first, own, rows, text, fresh, read)
        old = replace(old, account_last4=list(dict.fromkeys([*old.account_last4, *(accounts := vision.accounts_read(rows))])),
                      mentions_routing_or_account=old.mentions_routing_or_account or bool(accounts))
    # The bank numbers were read from the file before its text was masked: the masked text has none to read again.
    fresh = replace(fresh, account_last4=list(old.account_last4), mentions_routing_or_account=old.mentions_routing_or_account or fresh.mentions_routing_or_account)
    for field, entry in old.taught.items():
        if entry.get("by") == "you" and entry.get("value"):
            fresh = with_taught(fresh, field, str(entry["value"]), by="you", label=entry.get("label", ""))
    learnt = templates(store, email, not_attachment=att.id) if email.sender_email else []
    fresh, _filled = with_learnt(fresh, text, learnt, as_of=anchor)
    return invoices.of_file(replace(att, extracted_text=text, extracted_fields=fresh), anchor)


def _of_both_readings(first: str, own: list[dict], rows: dict[int, dict], text: str, fields: ExtractedFields, read) -> tuple[str, ExtractedFields]:
    """A file with pages the page reader read: the text it is shown as and the fields in it (``read``), those of its
    first reading (``text``, ``fields``) where it has none, and what the two have differently."""
    from controller_inbox import fixes, vision

    shown, doubtful = vision.first_and_shown(first, rows)
    shown = fixes.apply_to_text(shown, own, note=False)
    if shown == text:
        return text, fields
    fresh, reader = read(shown), next(iter(vision.reader_name(row.get("model") or "") or "The page reader" for row in rows.values()))
    if not vision.said_something("\n".join(body for _page, body in vision.page_bodies(text)) or text):
        return shown, replace(fresh, other_reading={"alone": reader})
    if fresh.payable is None and fields.payable is not None:
        # The page reader's page doesn't say what is to pay, and the first reading does.
        fresh = replace(fresh, payable=fields.payable, amount_unsure=False, currencies={**fields.currencies, **fresh.currencies},
                        amounts=list(dict.fromkeys([*fresh.amounts, fields.payable])))
    if not fresh.due_dates:
        fresh = replace(fresh, due_dates=list(fields.due_dates))
    if not fresh.invoice_numbers:
        fresh = replace(fresh, invoice_numbers=list(fields.invoice_numbers))
    # The page reader's are used and OCR's are named, unless its own rows don't come to the total it read: then the other
    # way round.
    total, due, number = fresh.payable, fresh.primary_due, fresh.primary_invoice
    others = {}
    if swap := doubtful and None not in (total, fields.payable) and total != fields.payable:
        others["total"] = fresh.amount_text(total)
        fresh = replace(fresh, payable=fields.payable, amounts=list(dict.fromkeys(fields.payable if amount == total else amount for amount in fresh.amounts)))
    elif total != fields.payable:
        others["total"] = fields.amount_text(fields.payable) if fields.payable is not None else NOTHING
    if due != fields.primary_due:
        others["due_date"] = _day_shown(due if swap else fields.primary_due or "") or NOTHING
        if swap and fields.primary_due:
            fresh = replace(fresh, due_dates=list(fields.due_dates))
    if number != fields.primary_invoice and (swap or not fields.primary_invoice or fields.primary_invoice not in fresh.invoice_numbers):
        others["invoice_number"] = (number if swap else fields.primary_invoice) or NOTHING
        if swap and fields.primary_invoice:
            fresh = replace(fresh, invoice_numbers=list(fields.invoice_numbers))
    return shown, replace(fresh, other_reading={**others, "by": reader if swap else "OCR"} if others else {})


# What the bill says a reading has where it has no total, day due or number at all ("OCR read nothing for the total").
NOTHING = "nothing"


def _day_shown(day: str) -> str:
    try:
        return f"{date.fromisoformat(day):%m/%d/%Y}"
    except ValueError:
        return day


def pages_read(store: Store, settings, email_id: str, *, now=None) -> None:
    """After the page reader read pages of an email's files: the email read again from them, as it would have been read
    with that text when it came (``sort_again.read_again``: what you did with it stays, and so does a hold). Its bill, its
    tasks and its due date then say what the file does."""
    from datetime import datetime, timezone

    from controller_inbox import fraud, pipeline, sort_again

    now = now or datetime.now(timezone.utc)
    for _again in range(5):  # you may be marking it done meanwhile
        said = store.said_by_user()
        stored = store.get_email(email_id)
        if stored is None:
            return
        if held := fraud.attachments_locked(stored):  # it stays as it is filed; its figures are there when you let it go
            email, check = copy.deepcopy(stored), None
            anchor = pipeline.sent_date(email.received_at, settings, fallback=now.astimezone(settings.tz).date())
            for att in email.attachments:
                att.extracted_fields = file_read_again(store, email, att, anchor)
            email.extracted = email_read_again(email, anchor)
        else:
            email, check = sort_again.read_again(store, settings, stored, fraud.trust_context(store, settings), now=now)
        with store.transaction() as conn:
            if store.get_emails([email_id], conn=conn).get(email_id) != stored or store.said_by_user(conn=conn) != said:
                continue
            if changed := email != stored:
                store.upsert_email(email, conn=conn)
                if not held:  # until what follows is done (below, or at the next start: ``pipeline.finish_filing``)
                    pipeline._note_unfiled(store, conn, add=email_id, key=pipeline.READ_KEY)
            if check is not None:
                fraud.save_check(store, email, check, now=now, conn=conn)
            break
    else:
        return
    if held or not changed:
        return
    settle_read(store, settings, email, now=now)
    with store.transaction() as conn:
        pipeline._note_unfiled(store, conn, drop=email_id, key=pipeline.READ_KEY)


def settle_read(store: Store, settings, email: EmailRecord, *, now) -> None:
    """What follows when an email is filed again from pages read after it came: its pay application and cost code, then
    its hold, or what its number settles."""
    from controller_inbox import cost_codes, fraud, payapp, pipeline, statements
    from controller_inbox.links import conversation_members

    statements.forget(store)
    payapp.settle(store, settings, email, now=now)
    cost_codes.refresh(store, settings, email_ids=[email.id])
    if fraud.attachments_locked(email):
        fraud.held_now(store, settings, email, now=now)
    else:
        conversation = conversation_members(store, email.id, email.threading, email.internet_message_id, email.conversation_id)
        pipeline._settle_conversation(store, settings, email, conversation, now=now)
        pipeline._settle_questions(store, settings, email, now=now)  # its number may be known only now


def scans_read_again(store: Store, settings, *, batch: int = 20) -> int:
    """Once after an update: the mail whose scans the page reader read under an older version, which didn't check what it
    read for fraud, nor give the bill its amount. ``batch`` at a time; resumes where the last call stopped. Returns how
    many emails were looked at."""
    after = store.get_state("scans_read") or "0"
    if after == "all":
        return 0
    with store.connect() as conn:
        rows = conn.execute(
            "SELECT e.rowid, e.id FROM emails e WHERE e.rowid > ? AND EXISTS (SELECT 1 FROM attachments a JOIN page_readings p "
            "ON p.attachment_id = a.id WHERE a.email_id = e.id) ORDER BY e.rowid LIMIT ?", (int(after), batch),
        ).fetchall()
    for _rowid, email_id in rows:
        try:
            pages_read(store, settings, email_id)
        except Exception as exc:
            trouble.in_one_email(email_id, exc)
    store.set_state("scans_read", str(rows[-1][0]) if rows else "all")
    return len(rows)


def email_read_again(email: EmailRecord, anchor: date) -> ExtractedFields:
    """The email's fields: its own text's, read again, with its files'."""
    from controller_inbox import bills_in_blocks, invoices, money, plain_bills
    from controller_inbox.extract import extract_fields
    from controller_inbox.pipeline import merged_files

    vendor = email.sender_name if email.sender_email else ""
    before = email.extracted
    merged = extract_fields(f"{email.subject}\n{email.body_text}", as_of=anchor, extra_vendor=vendor)
    merged = merged_files(merged, [(other, other.document_type) for other in email.attachments], sent=anchor)
    merged.account_last4 = list(dict.fromkeys([*before.account_last4, *merged.account_last4]))
    merged.mentions_routing_or_account = before.mentions_routing_or_account or merged.mentions_routing_or_account
    merged.mentions_attachment = before.mentions_attachment or merged.mentions_attachment
    told = None
    if email.category == DocumentType.AP_INVOICE and not any(att.document_type == DocumentType.AP_INVOICE for att in email.attachments):
        told = invoices.of_words(merged, email.subject, email.body_text, anchor)
    if told is not None and told.several:
        merged = told  # also where one of them was all that was read before
    elif merged.payable is None and before.payable is not None and not before.payable_in_file and not merged.several and not before.several and not before.taught.get("total"):
        # What a bill in plain words says is owed, and by when (plain_bills.py): in its own text, which hasn't changed.
        owed, text = before.payable, money.with_commas(email.body_text)
        a_table = bills_in_blocks.rows_written_out(text) != text
        bill = plain_bills.in_mail(email.subject, email.body_text, colleague=False, as_of=anchor) if a_table or text != email.body_text or money.cut_sums(text) else None
        if a_table and email.category == DocumentType.AP_INVOICE and (bill is None or bill.several):
            merged = invoices.of_words(merged, email.subject, email.body_text, anchor)  # kept by a version that took an invoice's number in a table for money
        else:
            owed = bill.amount if bill else owed  # kept by a version that read only a part of "$4 500"
            merged.payable, merged.amount_unsure = owed, owed is None
            merged.amounts = list(dict.fromkeys([*([] if owed is None else [owed]), *merged.amounts]))[:8]
        merged.due_dates = merged.due_dates or list(before.due_dates)
    elif told is not None:
        merged = told
    # The email's taught fields are its files' (what you showed beats what was learnt), put first in its lists.
    for field, entry in dict(merged.taught).items():
        if entry.get("value"):
            merged = with_taught(merged, field, str(entry["value"]), by=entry.get("by", "you"), label=entry.get("label", ""))
    return merged


# Changed whenever a bill's number, total or day due is read differently, so stored bills are read again.
FIGURES_VERSION = "16"


# How many bills are read again before they are saved together, and for how long at most (seconds). Each save makes the pages
# work everything out afresh: with one for every bill they never came to rest, and with none till the end, closing CloseDesk
# meanwhile would lose it all.
READ_TOGETHER, TOGETHER_FOR = 500, 20.0


def bills_read_again(store: Store, settings, *, batch: int = READ_TOGETHER, until: float | None = None) -> int:
    """Bills stored by an older version get their numbers, totals and days due as this one reads them, from the text
    kept, ``batch`` at a time, oldest first; resumes where the last call stopped. Their tasks to enter them and their
    summary say the same. How they were filed, and everything you did with them, stays (of an email that brings more bills
    than were listed: now_apart.py); one held as possible payment fraud is left as it is. A page asked for meanwhile goes
    first, and those read are saved in one go, by ``until`` (``time.monotonic``) if not all are. Returns how many emails were
    looked at."""
    from controller_inbox import fraud, pages_first, payapp

    def read(email: EmailRecord) -> bool:
        if fraud.attachments_locked(email):
            return False
        stored = copy.deepcopy(email)
        return bill_read_again(store, settings, email) != stored

    version, _, after = (store.get_state("figures_read") or "").partition(":")
    if after == "all" and version == FIGURES_VERSION:
        return 0
    with store.connect() as conn:
        rows = conn.execute(
            "SELECT e.rowid, e.id FROM emails e WHERE e.rowid > ? AND (e.category = 'ap_invoice' OR EXISTS ("
            "SELECT 1 FROM attachments a WHERE a.email_id = e.id AND a.document_type = 'ap_invoice')) ORDER BY e.rowid LIMIT ?",
            (int(after) if version == FIGURES_VERSION and after.isdecimal() else 0, batch),
        ).fetchall()
    stop = min(time.monotonic() + TOGETHER_FOR, until if until is not None else math.inf)
    said = store.said_by_user()  # before any is read
    looked: list[tuple[int, str]] = []
    changed: list[EmailRecord] = []
    for rowid, email_id in rows:
        if looked and time.monotonic() >= stop:
            break
        pages_first.give_way()
        looked.append((rowid, email_id))
        try:
            if (email := store.get_email(email_id)) is not None and read(email):
                changed.append(email)
        except Exception as exc:
            trouble.in_one_email(email_id, exc)  # it stays as it was read, and the others are read again
    again = _saved_together(store, changed, said)
    for _ in range(3):  # you clicked something meanwhile: read once more, and still saved in one go
        if not again:
            break
        said, changed = store.said_by_user(), []
        for email_id in again:
            pages_first.give_way()
            try:
                if (email := store.get_email(email_id)) is not None and read(email):
                    changed.append(email)
            except Exception as exc:
                trouble.in_one_email(email_id, exc)
        again = _saved_together(store, changed, said)
    for email_id in again:
        pages_first.give_way()
        try:
            store.change_email(email_id, read)
        except Exception as exc:
            trouble.in_one_email(email_id, exc)
    for email in store.get_emails([email_id for _rowid, email_id in looked]).values():
        try:
            payapp.settle(store, settings, email)
        except Exception as exc:
            trouble.in_one_email(email.id, exc)
    store.set_state("figures_read", f"{FIGURES_VERSION}:{looked[-1][0] if looked else 'all'}")
    return len(looked)


def _saved_together(store: Store, emails: list[EmailRecord], said: str) -> list[str]:
    """Save emails that were read again in one go. Which are to be read once more, as they are now: those you did something
    with meanwhile, and all of them when you said something of a sender or an email since ``said``."""
    if not emails:
        return []
    with store.transaction() as conn:
        if store.said_by_user(conn=conn) != said:
            return [email.id for email in emails]
        again = []
        for email in emails:
            conn.execute("SAVEPOINT one_email")
            try:
                store.upsert_email(email, conn=conn)
            except Exception as exc:
                conn.execute("ROLLBACK TO one_email")
                if isinstance(exc, Changed):
                    again.append(email.id)
                else:
                    trouble.in_one_email(email.id, exc)
            conn.execute("RELEASE one_email")
    return again


def bill_read_again(store: Store, settings, email: EmailRecord) -> EmailRecord:
    from controller_inbox import invoices
    from controller_inbox.actions import extract_actions, keep_task_status, local_today
    from controller_inbox import company, fraud
    from controller_inbox.pipeline import _readers, sent_date
    from controller_inbox.reading import script_summary

    if email.id in fraud.quote_cut(store):
        return email  # reading its own text again would bring back what it quotes
    today = local_today(settings.tz)
    anchor = sent_date(email.received_at, settings, fallback=today)
    before = email.extracted.to_dict()
    for att in email.attachments:
        att.extracted_fields = file_read_again(store, email, att, anchor)
    email.extracted = email_read_again(email, anchor)
    said, files = email.body_text, email.attachments
    if {"carries_held_mail", "quotes_held_mail"} & set(email.flags):
        # One that passes on a held email is read by what is its own (pipeline.without_held), and shows no figure of its files.
        from controller_inbox import fraud
        from controller_inbox.pipeline import without_held

        check = fraud.assess_email(store, fraud.trust_context(store, settings), email)
        if check.passes_on:
            said, own, files = without_held(check, email.subject, email.body_text, email.attachments, anchor=anchor,
                                            vendor=email.sender_name if email.sender_email else "")
            if check.carried.files:
                email.extracted = own
    old = [item for item in tasks_before(email) if item.source == "invoice"]
    if old:
        fresh = extract_actions(
            email_id=email.id, subject=email.subject, body=said, category=email.category, importance=email.importance,
            fields=email.extracted, flags=email.flags, as_of=today, received_on=anchor,
            bills=invoices.of([(att, att.document_type) for att in files], email.extracted, said or "", anchor),
            sender=email.sender_name or email.sender_email, readers=_readers(email, company.ours(store, settings)), files=[att.extracted_text for att in files], mailbox=settings.mailbox,
        )
        at = next(n for n, item in enumerate(email.actions) if item.source == "invoice")
        rest = [item for item in email.actions if item.source != "invoice"]
        email.actions = [*rest[:at], *keep_task_status([item for item in fresh if item.source == "invoice"], old), *rest[at:]]
    if email.extracted.to_dict() != before and email.model_status in ("script_draft", "corrected"):
        email.summary = script_summary(email)
    return email


def teach_file(store: Store, settings, email: EmailRecord, n: int, field: str, value: str, *, label: str) -> EmailRecord:
    """The field you showed on the email's file ``n``: used for the file and the email from now on."""
    file_id = email.attachments[n - 1].id

    def shown(email: EmailRecord) -> bool:
        if (att := _file_of(email, file_id)) is None:
            return False
        att.extracted_fields = with_taught(att.extracted_fields, field, value, by="you", label=label)
        email.extracted = with_taught(email.extracted, field, value, by="you", label=label)
        return True

    return refile(store, settings, email, shown)


def untaught(store: Store, settings, email: EmailRecord, n: int, field: str, *, as_of: date) -> EmailRecord:
    """A taught field taken back (Undo; its fix is already gone): the file and the email go back to what was read,
    or to an earlier fix of the same field on the file when there is one, or to what the sender's other files
    still teach. The sender's other emails that had learnt it from this file are read again the same way."""
    from controller_inbox.pipeline import sent_date

    file_id = email.attachments[n - 1].id

    def take_back(email: EmailRecord) -> bool:
        if (att := _file_of(email, file_id)) is None:
            return False
        att.extracted_fields = without_taught(att.extracted_fields, field)
        kept = [fix for fix in store.page_fixes(att.id) if fix["kind"] == "field" and fix["now"] == field]
        if kept:
            anchor = kept[-1].get("anchor") or {}
            if anchor.get("value"):
                att.extracted_fields = with_taught(att.extracted_fields, field, str(anchor["value"]), by="you", label=anchor.get("label") or "")
        apply_learnt(store, email, as_of=sent_date(email.received_at, settings, fallback=as_of))
        _email_taught(email, field)
        return True

    email = refile(store, settings, email, take_back)
    spread(store, settings, email.sender_email, not_email=email.id, as_of=as_of, forget=field)
    return store.get_email(email.id) or email


def spread(store: Store, settings, sender: str, *, not_email: str, as_of: date, forget: str = "", limit: int = 200) -> int:
    """Read the sender's other stored emails again with what was just taught. Returns how many changed. With
    ``forget`` (a field taken back), what they had learnt of that field goes first, so only what the sender's
    files still teach is used. An email held as suspected fraud is left as it is."""
    from controller_inbox import cost_codes, fraud
    from controller_inbox.pipeline import sent_date

    if not sender:
        return 0
    with store.connect() as conn:
        ids = [
            row["id"]
            for row in conn.execute(
                "SELECT id FROM emails WHERE lower(sender_email) = ? AND id != ? ORDER BY received_at DESC LIMIT ?",
                (sender.strip().lower(), not_email, limit),
            ).fetchall()
        ]
    ctx = None
    changed: list[str] = []

    def read(email: EmailRecord) -> bool:
        """What its sender's files teach now, on one of their emails. Whether that changed anything."""
        if fraud.attachments_locked(email):
            return False
        before = {key: (entry or {}).get("value") for key, entry in email.extracted.taught.items()}
        if forget:
            for att in email.attachments:
                if (att.extracted_fields.taught.get(forget) or {}).get("by") == "learnt":
                    att.extracted_fields = without_taught(att.extracted_fields, forget)
        apply_learnt(store, email, as_of=sent_date(email.received_at, settings, fallback=as_of))
        if forget and (email.extracted.taught.get(forget) or {}).get("by") != "you":
            _email_taught(email, forget)
        return before != {key: (entry or {}).get("value") for key, entry in email.extracted.taught.items()}

    for email_id in ids:
        email = store.get_email(email_id)
        if email is None or not email.attachments or not read(email):
            continue
        # One trust context for the batch: building it reads every verdict and trusted sender.
        ctx = ctx or fraud.trust_context(store, settings)
        refile(store, settings, email, read, ctx=ctx, codes=False)
        changed.append(email.id)
    if changed:
        cost_codes.refresh(store, settings, email_ids=changed)
    return len(changed)
