"""Ask CloseDesk's answers to what Bills to pay says beside the days and amounts: "what is on hold?", "who approved
SE-2201?", "which bills have no OK?", "how much retainage are we holding?", "which pay apps don't match?".

Nothing is worked out here: the bills, their holds and OKs, the sums and the retainage are the page's own
(``bills.board``), so the two can't differ. Mail held as possible payment fraud is counted, never told."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from controller_inbox import bills, payapp
from controller_inbox.config import Settings
from controller_inbox.models import EmailRecord
from controller_inbox.store import Store, invoice_key

_I = re.IGNORECASE
_A_BILL = r"(?:bills?|invoices?|payments?|pay(?:ment)? app(?:lication)?s?)"
_RETAINAGE = re.compile(r"\bretainage\b", _I)
# Asked of all pay apps, not of what the open email says: "how much retainage are we holding?".
_OF_ALL = re.compile(r"\b(?:we|we['’]re|us|our|all|total|every|each|subs?|subcontractors?|vendors?|held|holding|withheld|withholding)\b", _I)
_HOLD = re.compile(
    rf"\bon[- ]hold\b|\b(?:any|which|what|open|all|the|our|payment)\s+holds\b|\b{_A_BILL}\b[^?.!\n]{{0,60}}\bheld\b(?!\s+back)|"
    rf"\bheld\s+{_A_BILL}\b|\bwho\b[^?.!\n]{{0,40}}\b(?:hold|held)\b|\bholding\s+(?:up\s+)?(?:any\s+|the\s+|which\s+)?{_A_BILL}\b|"
    r"\bwhy\b[^?.!\n]{0,60}\bheld\b(?!\s+back)",
    _I,
)
# "Which bills are not on hold?", "bills without a hold", "all but those on hold". Not "I'm not sure which are on hold".
_NOT_HOLD = re.compile(
    r"(?:\bnot|\bno\s+longer|n['’]t|\b(?:is|are|was|were)nt)\s+(?:(?:currently|being|yet|now|still|already|actually|put|placed|all|the|ones|those)\s+){0,3}(?:on[- ]hold\b|held\b(?!\s+back))|"
    r"\b(?:no|without(?:\s+(?:an?|any))?)\s+(?:payment\s+)?holds?\b(?!\s+back)|"
    r"\b(?:except|excluding|besides|other\s+than|apart\s+from|but\s+not|but|minus|leaving\s+out|not\s+counting)\s+(?:(?:for|the|those|these|ones|bills|invoices|that|which|are|is|any|what|what['’]s)\s+){0,5}(?:on[- ]hold\b|held\b(?!\s+back))",
    _I,
)
_NO_OK = re.compile(
    rf"\b(?:no|without(?: an?)?|needs? an|need an|missing an?|waiting (?:for|on) an)\s+ok(?:ay)?\b(?!\s+to\s+(?!pay))|\b{_A_BILL}\b[^?.!\n]{{0,40}}(?:\bnot\b|n['’]t\b)[^?.!\n]{{0,20}}\b(?:approved|ok(?:ay)?(?:['’]?e?d)?)\b|"
    rf"\bunapproved\s+{_A_BILL}\b",
    _I,
)
_OK = re.compile(
    r"\b(?:ok(?:ay)?|good|cleared|approved|fine|safe)\s+to\s+(?:be\s+)?pa(?:y|id)\b|\b(?:ok(?:ay)?['’]?e?d)\b|\b(?:an?|any|whose|the)\s+ok(?:ay)?\b|\b(?:said|gave|says)\s+(?:it['’]?s\s+)?(?:the\s+)?ok(?:ay)?\b|"
    r"\b(?:who|has|have|did|was|were|is|are|which|what)\b[^?.!\n]{0,80}\bapproved?\b|(?<!what\s)(?<!\bbills\s)\bcan\s+(?:i|we)\s+pay\b",
    _I,
)
_APPROVE_NEXT = re.compile(r"\b(?:need|needs|waiting|have|has|want|wants|should|must|can|to)\s+(?:(?:i|we|you|to|for|be|my|your|me)\s+)*approved?\b", _I)  # "what do I have to approve?"
_DONT_MATCH = re.compile(
    r"\bmismatch\w*|\b(?:match|matches|matched|add(?:s|ed)? up|agree|agrees|tie|ties|tie out|wrong|right|correct|incorrect|errors?|mistakes?|problems?|off)\b", _I
)
_PAY_APP = re.compile(r"\b(?:pay(?:ment)?\s+app(?:lication)?s?)\b\.?\s*(?:(?:no\.?|number|#)\s*)?(\d{1,3})?(?![\d-])", _I)
_NOT = re.compile(r"\b\w+n['’]t\b", _I)  # "haven't", "don't"
_POINTS = re.compile(r"\b(?:this|it|that)\b", _I)
# What is left of such a question once these are out is whose bill it asks about.
_SAID = set(
    """hold holds holding held ok okay okayed ok'd ok’d oked okd okays approve approves approved approval unapproved good cleared clear fine safe pay pays paid paying payment
    retainage withheld withholding subcontractor subcontractors sub subs match matche matches matched mismatch mismatche mismatches add adds agree tie wrong right correct incorrect
    error mistake problem off figure number total put say said gave give why reason currently still already yet everyone anybody somebody someone nobody colleague any
    contract job jobs across newest each every line back owe keep keeping kept waiting without missing except excluding besides other apart longer placed""".split()
)
MOST = 12  # bills an answer lists


def drawn_on(rows: list[dict[str, Any]]) -> list[str]:
    """The colleagues' emails that ``rows`` quote."""
    return [one["email_id"] for row in rows for one in (row.get("hold"), row.get("ok"), row.get("credit")) if one and one.get("email_id")]


@dataclass
class Stands:
    """What Bills to pay says of the bills a question asks about: ``rows``, the page's own, or for retainage its rows by
    contract. ``named``: it asks about these bills alone, however they stand."""

    kind: str  # "hold", "not_hold", "ok", "no_ok", "check" or "retainage"
    rows: list[dict[str, Any]]
    named: bool
    board: dict[str, Any]
    said: str = ""  # "due this week", when it asks only for those
    checks: dict[str, list[str]] = field(default_factory=dict)  # by email, what comparing its pay app says

    @property
    def ids(self) -> list[str]:
        """The emails the answer draws on: the bills', then those that say to hold or pay them."""
        shown = self.rows[:MOST]
        words = [one["email_id"] for row in shown for one in (row.get("hold"), row.get("ok")) if one and one["email_id"]]
        return list(dict.fromkeys([*(row["id"] for row in shown), *words]))[: MOST + 1]

    @property
    def drew_on(self) -> list[str]:
        """Every email whose words the answer quotes."""
        return list(dict.fromkeys([*self.ids, *drawn_on(self.rows)]))


def kind_of(question: str) -> str:
    """What a question asks of Bills to pay; "" when it asks nothing of the kind."""
    if _RETAINAGE.search(question):
        return "retainage"
    if _NOT_HOLD.search(question):
        rest = _NOT_HOLD.sub(" ", question)  # "approved but not on hold": what is approved
        return "no_ok" if _NO_OK.search(rest) else "ok" if (_OK.search(rest) or re.search(r"\bapproved\b", rest, _I)) and not _APPROVE_NEXT.search(rest) else "not_hold"
    if _HOLD.search(question):
        return "hold"
    if _PAY_APP.search(question) and _DONT_MATCH.search(question):
        return "check"
    if _NO_OK.search(question):
        return "no_ok"
    return "ok" if _OK.search(question) and not _APPROVE_NEXT.search(question) else ""


def _own_words(row: dict[str, Any]) -> str:
    from controller_inbox.assistant import _spaced

    people = [one["who"] for one in (row.get("hold"), row.get("ok"), row.get("wrote")) if one]
    return _spaced(" ".join(str(row.get(key) or "") for key in ("vendor", "who", "contract", "invoice", "po_label", "file")) + " " + " ".join(people))


def _named(store: Store, rows: list[dict[str, Any]], question: str) -> tuple[list[dict[str, Any]], bool] | None:
    """The rows a question names by number, pay app, vendor or who wrote about them, and whether it names any; None
    when it names what none of them is."""
    from controller_inbox.assistant import _has_term, _is_about, _names_mail

    app = next((match[1] for match in _PAY_APP.finditer(question) if match[1]), "")
    terms = [term for term in _names_mail(_NOT.sub(" ", _PAY_APP.sub(" ", question))) if term not in _SAID]
    if app:
        rows = [row for row in rows if row["pay_app"] == f"Pay app {int(app)}"]
    numbers = {invoice_key(term) for term in terms if any(ch.isdigit() for ch in term)}
    if by_number := [row for row in rows if row.get("invoice") and invoice_key(row["invoice"]) in numbers]:
        return by_number, True  # "did Mike approve SE-2201?": that one, whoever wrote about it
    if terms:
        about = [row for row in rows if all(_has_term(_own_words(row), term) for term in terms)]
        if not about:
            emails = store.get_emails(list({row["id"] for row in rows}))
            about = [row for row in rows if row["id"] in emails and _is_about(emails[row["id"]], terms)]
        rows = about
    if (terms or app) and not rows:
        return None
    return rows, bool(terms or app)


def look(store: Store, settings: Settings, question: str, today: date, *, about: list[str] | None = None, on_screen: EmailRecord | None = None, window=None, limit=None) -> Stands | None:
    """What Bills to pay says for a question about holds, OKs, retainage or pay apps that don't match; None when it
    asks none of it, or about something the page doesn't have (the mail is searched for that). ``about``: the emails
    of the last answer, when the question goes on about them; ``on_screen``: the email that is open."""
    kind = kind_of(question)
    if not kind:
        return None
    from controller_inbox.assistant import _found_in, on_screen_question
    from controller_inbox.fraud import attachments_locked

    if on_screen is not None and attachments_locked(on_screen):
        if on_screen_question(question):
            return None  # answered as every question about a held email is
        on_screen = None
    points = on_screen is not None and (on_screen_question(question) or bool(_POINTS.search(question)))
    if kind == "retainage" and not about and on_screen is not None and (points or (_found_in(on_screen, ["retainage"]) and not _OF_ALL.search(question))):
        return None  # what the open email says of it
    if points and not about:
        about = [on_screen.id]
    board = bills.board(store, settings, today, also=on_screen if points else None)
    rows = board["retainage"]["rows"] if kind == "retainage" else [*(bill for group in board["groups"] for bill in group["bills"]), *board["extra"]]
    if about:
        ids = set(about)
        # The open email may be the colleague's that says to hold it, too.
        rows = [row for row in rows if row["id"] in ids or any(one["email_id"] in ids for one in row.get("said", []))]
        if not rows:
            return None
    found = _named(store, rows, question) if not (about and points) else (rows, True)
    if found is None:
        return None
    rows, named = found
    named = named or bool(about)
    if kind == "retainage":
        return Stands(kind, rows, named, board) if rows or not named and _OF_ALL.search(question) else None
    asks_which = not named or bool(re.search(r"\b(?:which|what|any|all|list|show|how (?:much|many))\b", question, _I))
    if window is not None:
        rows = [row for row in rows if row["due"] and window.holds(date.fromisoformat(row["due"]))]
    if limit is not None:
        rows = [row for row in rows if row["amount"] is not None and limit.compares(row["currency"]) and limit.holds(row["amount"])]
    if kind == "check":
        rows = [row for row in rows if row["pay_app"]]
        if named and not rows:
            return None
    fits = {
        "hold": lambda row: bool(row["hold"]), "ok": lambda row: bool(row["ok"]), "check": lambda row: bool(row["check"]),
        "no_ok": lambda row: bills.is_owed(row) and not row["ok"] and not row["hold"], "not_hold": lambda row: bills.is_owed(row) and not row["hold"],
    }[kind]
    wanted = [row for row in rows if fits(row) and not (kind == "ok" and row["hold"] and _NOT_HOLD.search(question))]
    if asks_which and (wanted or not named):
        rows, named = wanted, False
    out = Stands(kind, sorted(rows, key=lambda row: row["due"] or "9999"), named, board)
    out.said = " and ".join(part.said for part in (limit, window) if part is not None)
    if kind == "check" and named:
        for email in store.get_emails(out.ids).values():
            cards = payapp.view(store, settings, email)
            out.checks[email.id] = [f"{card['title']}: {said}" if len(cards) > 1 else said for card in cards for said in [card["trouble"], *(check["text"] for check in card["checks"])] if said]
    return out


def answer(note: str, stands: Stands, numbers: dict[str, int], *, for_model: bool = False) -> str:
    """The answer with no model, and what a model is told the page says."""
    if stands.kind == "retainage":
        return _retainage(note, stands, numbers)
    from controller_inbox.assistant import _bill_line

    rows, one = stands.rows, len(stands.rows) == 1
    those = "This bill" if one else f"These {len(rows)} bills"
    fell = f" and {stands.said}" if stands.said else ""
    lines: list[str] = []

    def listed(head: str, some: list[dict[str, Any]]) -> None:
        if some:
            lines.append(head)
            lines.extend(_bill_line(row, numbers) for row in some)

    if stands.named:
        shown = rows[:MOST]
        if stands.kind == "check":
            for row in shown:
                listed(f"{note} What Bills to pay says of it:" if not lines else "And:", [row])
                lines += [f"- {said}" for said in stands.checks.get(row["id"], [])]
        else:
            held = [row for row in shown if row["hold"]]
            fine = [row for row in shown if not row["hold"] and row["ok"]]
            rest = [row for row in shown if not row["hold"] and not row["ok"]]
            word = lambda some: f"{'This bill is' if len(some) == 1 else 'These bills are'}"  # noqa: E731
            listed(f"{note} {word(held)} on hold:", held)
            if stands.kind in ("hold", "not_hold"):
                listed(f"{note if not lines else ''} {word(fine + rest)} not on hold:".strip(), fine + rest)
            else:
                listed(f"{note if not lines else ''} {'This bill has' if len(fine) == 1 else 'These bills have'} an OK:".strip(), fine)
                listed(f"{note if not lines else ''} No OK was found in your mail, or noted by you, for {'this bill' if len(rest) == 1 else 'these bills'}:".strip(), rest)
    else:
        some, none = {
            "hold": (f"{those} {'is' if one else 'are'} on hold{fell}:", f"No bill is on hold{fell}."),
            "not_hold": (f"{those} {'is' if one else 'are'} not on hold{fell}:", f"No bill to pay was found that is not on hold{fell}."),
            "ok": (f"{those} {'has' if one else 'have'} an OK{fell}:", f"No bill has an OK{fell}, in your mail or noted by you."),
            "no_ok": (f"{those} {'has' if one else 'have'} no OK yet{fell}:", f"No bill is still without an OK{fell}."),
            "check": (f"{'This pay app has' if one else f'These {len(rows)} pay apps have'} figures that don't match{fell}:", f"No pay app has figures known not to match{fell}."),
        }[stands.kind]
        lines.append(f"{note} {some if rows else none}")
        lines += [_bill_line(row, numbers) for row in rows[:MOST]]
        if len(rows) > MOST:
            lines.append(f"The first {MOST} are listed: Bills to pay, in the left menu, has them all.")
        if len(rows) > 1 and (sums := bills.totals(rows)):
            lines.append(f"They add up to {' and '.join(sums)}.")
    if stands.kind == "hold" and not stands.named:
        if asks := len(stands.board["asks"]):
            lines.append(f"{'A colleague' if asks == 1 else f'{asks} emails from colleagues'} also asked to hold a payment, and it isn't clear which bill is meant: choose it on Bills to pay.")
        if held := len(stands.board["held"]):
            lines.append(f"{held} email{' held as possible payment fraud is' if held == 1 else 's held as possible payment fraud are'} not among these: verify by phone before paying anything.")
    if stands.kind in ("ok", "no_ok") and any(row["ok"] for row in rows):
        lines.append("An OK in an email isn't proof of who sent it: for a large payment, open the email and check.")
    if not for_model:
        lines.append("This is what Bills to pay, in the left menu, says.")
    return "\n".join(lines)


def _retainage(note: str, stands: Stands, numbers: dict[str, int]) -> str:
    found = stands.board["retainage"]
    if not stands.rows:
        return f"{note} No pay app in your mail of the last 12 months says retainage is held."
    lines = [f"{note} {'What the pay apps say is held' if stands.named else found['title']}:"]
    for row in stands.rows[:MOST]:
        what = " · ".join(part for part in (row["contract"], row["pay_app"] + (f" to {row['period']}" if row["period"] else "")) if part)
        ref = f" [{numbers[row['id']]}]" if row["id"] in numbers else ""
        lines.append(f"- **{row['vendor']}** · {what}: {row['amount_label']}" + (f" ({row['percent']})" if row["percent"] else "") + (f". {row['note']}" if row["note"] else "") + ref)
    if len(stands.rows) > MOST:
        lines.append(f"The first {MOST} are listed: Bills to pay, in the left menu, has them all.")
    return "\n".join([*lines, found["about"]])


def beside(store: Store, settings: Settings, emails: list[EmailRecord], today: date) -> dict[str, list[dict[str, Any]]]:
    """How the bills of the emails an answer uses stand, by email: those on hold, with an OK, with figures that don't
    match, or named by a held email."""
    from controller_inbox.fraud import attachments_locked

    ids = store.bringing_invoices([email.id for email in emails if email.source not in ("chat", "calendar") and not attachments_locked(email)])
    if not ids:
        return {}
    out: dict[str, list[dict[str, Any]]] = {}
    for group in bills.board(store, settings, today)["groups"]:
        for row in group["bills"]:
            if row["id"] in ids and (row["hold"] or row["ok"] or row["check"] or row["warned"]):
                out.setdefault(row["id"], []).append(row)
    return out


def said_of(rows: list[dict[str, Any]]) -> str:
    """How the bills of one email stand, in the page's words: "SE-2201: On hold: you, Dec 21: short shipped"."""
    out = []
    for row in rows:
        said = [row["check"], bills.WARNED if row["warned"] else "", *(one["line"].rstrip(".") for one in (row["hold"], row["ok"]) if one)]
        name = row["invoice"] or row["pay_app"]
        out.append((f"{name}: " if name else "") + "; ".join(part for part in said if part))
    return " · ".join(out)
