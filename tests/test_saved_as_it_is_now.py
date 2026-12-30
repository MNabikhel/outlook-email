"""What the user says about an email stays, whichever part of CloseDesk is reading or filing it at that moment.

Each way CloseDesk writes a stored email back is run here once for every moment it saves something, with the user's click
landing just before that save. A new way of writing one fails ``test_every_way_of_writing_an_email_back_is_walked``
until it is added."""

from __future__ import annotations

import ast
import shutil
import sqlite3
from contextlib import contextmanager, suppress
from datetime import date, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

import controller_inbox
from controller_inbox import calendar_events, fraud, learn, overnight, payapp, same_bill, sort_again, teach
from controller_inbox.fraud import attachments_locked
from controller_inbox.models import Changed, RawAttachment
from controller_inbox.reading import ReadingRefused, apply_bionic_reading
from controller_inbox.store import Store
from test_payapp import form
from test_undo_as_it_was import NOW, READING, _mail

SENDER, DOMAIN = "ar@redline.com", "redline.com"
TODAY = date(2026, 9, 22)
LATER = "2026-09-29"


def _file(n, number, total="1,234.00", more=""):
    text = f"REDLINE STEEL\nINVOICE\nInvoice Number: {number}\nOther ref ZZ-77{n}\nContract total $9,999.00\nNow asked ${total}\nDue Date: 10/20/2026\n{more}".encode()
    return RawAttachment(id=f"f{n}", filename=f"{number}-{n}.txt", content_type="text/plain", size_bytes=len(text), content=text)


def _bill(store, settings, email_id, number, *, sender=SENDER, files=None):
    return _mail(store, settings, email_id, f"Invoice {number}", "Please find our invoice attached.", sender=sender,
                 files=files or [_file(1, number), _file(2, number)])


def _taught(store, email_id="a", n=1, field="total", value="1234.0"):
    file = store.get_email(email_id).attachments[n - 1]
    return store.add_page_fix({"attachment_id": file.id, "sha256": file.sha256, "page": 1, "kind": "field", "x": 0.1, "y": 0.1, "w": 0.1, "h": 0.1,
                               "was": value, "now": field, "anchor": {"label": "Now asked", "position": "right", "value": value}, "sender": SENDER})


def _figure(store, was, now):
    file = store.get_email("a").attachments[0]
    return store.add_page_fix({"attachment_id": file.id, "sha256": file.sha256, "page": 1, "kind": "text", "x": 0.1, "y": 0.1, "w": 0.1, "h": 0.1,
                               "was": was, "now": now, "anchor": {}, "sender": SENDER})


@pytest.fixture(scope="module")
def mailbox(tmp_path_factory):
    """"a" and "b" are one vendor's bills; "c" is another sender's with a's number; "d" passes on "h", which is held."""
    from controller_inbox.config import Settings

    root = tmp_path_factory.mktemp("mailbox")
    settings = Settings(data_dir=root, _env_file=None)
    store = Store(root / "start.db")
    _bill(store, settings, "b", "RS-4002")
    _bill(store, settings, "a", "RS-4001")
    _bill(store, settings, "c", "RS-4001", sender="billing@otherco.com")
    with sqlite3.connect(root / "start.db") as conn:
        conn.execute(f"VACUUM INTO '{root / 'whole.db'}'")
    return root / "whole.db"


class World:
    """A copy of the mailbox, open in the window that works (``store``) and in the one the user clicks in (``user``)."""

    def __init__(self, mailbox, path, settings):
        shutil.copy(mailbox, path)
        self.settings, self.store, self.user = settings, Store(path), Store(path)
        self.saves: list[int] = []
        self.opened = 0

    def run(self, work, click=None, before=0):
        """Do the work; ``click`` happens just before the ``before``-th time it opens the database. Which times it wrote
        something is kept in ``saves``."""
        real, depth = Store.connect, [0]

        @contextmanager
        def connect():
            outermost = depth[0] == 0
            if outermost:
                self.opened += 1
                if click is not None and self.opened == before:
                    click(self)
            at = self.opened
            depth[0] += 1
            try:
                with real(self.store) as conn:
                    changes = conn.total_changes  # of an earlier opening too, when the connection is used again
                    yield conn
                    if outermost and conn.total_changes > changes:
                        self.saves.append(at)
            finally:
                depth[0] -= 1

        self.store.connect = connect
        try:
            work(self)
        finally:
            del self.store.connect


class Reader:
    model, stopped = "m", False
    stats = SimpleNamespace(typical_seconds=1.0, read=0, before_swap=0, failed=0, stopped_reason="", last_error="", too_slow=False, none_read=lambda settings: "")

    def read(self, packet):
        return READING


def _older(w):
    with w.store.connect() as conn:
        conn.execute("UPDATE emails SET read_version = 1")
        conn.execute("DELETE FROM sync_state WHERE key = 'figures_read'")


def _sort(w):
    judged, done = sort_again._Judged(w.store, w.settings), sort_again.Changes()
    sort_again._one(w.store, w.settings, "a", judged, done, look=1, now=NOW)


def _learnt_already(w):
    """a's files say what "Now asked" is, and b hasn't been read with it yet."""
    _taught(w.store)


def _fixed(w):
    w.fix = _figure(w.store, "RS-4001", "RS-4009")


def _corrected(w):
    learn.record_correction(w.store, w.settings, email_id="a", corrected_category="vendor_statement", reason="It is a statement", now=NOW)


def _shown(w):
    w.fix = _taught(w.store)
    teach.teach_file(w.store, w.settings, w.store.get_email("a"), 1, "total", "1234.0", label="Now asked")
    w.store.remove_page_fix(w.store.get_email("a").attachments[0].id, w.fix)


def _copied(w):
    """a passes on a held email, was let go, and the held one is gone from Outlook."""
    held = "Hi,\n\nOur bank details have changed. Please send every payment to the new account from today on, routing 021000021 account 991827364.\n\nLedger Team"
    _mail(w.store, w.settings, "h", "Invoice RS-9001", held, sender="x@fraudster.biz", now=NOW)
    assert attachments_locked(w.store.get_email("h"))
    _mail(w.store, w.settings, "a", "Fwd: Invoice RS-9001", f"See below.\n\n---------- Forwarded message ---------\nFrom: x@fraudster.biz\nSubject: Invoice RS-9001\n\n{held}",
          sender=SENDER, now=NOW + timedelta(minutes=5))
    fraud.record_fraud_verdict(w.store, w.settings, "a", verdict="safe", now=NOW)
    w.store.delete_emails(["h"])


def _invited(w):
    with w.store.transaction() as conn:
        conn.execute("UPDATE emails SET category = 'other' WHERE id = 'a'")
        conn.execute("UPDATE attachments SET filename = 'RS-4001-1.ics', extracted_text = 'METHOD:REQUEST' WHERE id = (SELECT MIN(id) FROM attachments WHERE email_id = 'a')")


def _learnt_from_another(w):
    """a is filed as a statement because b, of the same sender and kind, was corrected to one."""
    w.lesson = learn.record_correction(w.store, w.settings, email_id="b", corrected_category="vendor_statement", reason="They are statements", now=NOW)["id"]
    fraud.refile_checked(w.store, w.settings, w.store.get_email("a"), now=NOW)
    assert learn.lesson_of(w.store, w.store.get_email("a"))["id"] == w.lesson


def _wrong_pay_app(w):
    """"p" has a pay app whose lines don't add up, and the task to check it isn't there yet."""
    text = "[page 1]\n" + "\n".join(form(due=48700))
    app = RawAttachment(id="f1", filename="Pay app 4.txt", content_type="text/plain", size_bytes=len(text), content=text.encode())
    _bill(w.store, w.settings, "p", "RS-4020", files=[app, _file(2, "RS-4020")])
    assert w.store.drop_open_tasks("p", source=payapp.SOURCE) == 1


def _twice(w):
    """a came after c, which has the same number."""
    w.store.delete_emails(["a"])
    _bill(w.store, w.settings, "a", "RS-4001")
    assert "duplicate_invoice" in w.store.get_email("a").flags


def _better_text(w):
    file = w.store.get_email("a").attachments[0]
    w.store.set_attachment_text(file.id, file.extracted_text.replace("9,999.00", "8,888.00"))


BANK_LETTER = "We have changed banks. Please send all future payments to the new account.\nPlease process the wire today. This is urgent and confidential."


def _doubted(w):
    """Its answers go elsewhere and it is urgent: with a letter about new bank details, enough to hold it."""
    with w.store.connect() as conn:
        conn.execute("UPDATE emails SET reply_to = 'pay@elsewhere.example', body_text = 'Urgent: please process this payment today, before 5pm.' WHERE id = 'a'")


def _tool_reads(w):
    with suppress(ReadingRefused):  # corrected meanwhile: it says so
        apply_bionic_reading(w.store, "a", READING, w.settings.tz)


def _report_not_filed(w):
    """The sender is reported, and CloseDesk can't file "a" again."""
    real = fraud._recheck_one

    def fails(store, settings, email_id, **more):
        if store is w.store and email_id == "a":
            raise ValueError("can't be filed again")
        return real(store, settings, email_id, **more)

    with patch.object(fraud, "_recheck_one", fails):
        fraud.set_domain_trust(w.store, w.settings, DOMAIN, verdict="fraud", now=NOW)


# What works on the email: (the email the user clicks on meanwhile, what was done before, the work).
WORK = {
    "teach": ("a", None, lambda w: teach.teach_file(w.store, w.settings, w.store.get_email("a"), 1, "total", "1234.0", label="Now asked")),
    "untaught": ("a", _shown, lambda w: teach.untaught(w.store, w.settings, w.store.get_email("a"), 1, "total", as_of=TODAY)),
    "read_fixed": ("a", _fixed, lambda w: teach.read_fixed(w.store, w.settings, w.store.get_email("a"), 1, as_of=TODAY)),
    "spread": ("b", _learnt_already, lambda w: teach.spread(w.store, w.settings, SENDER, not_email="a", as_of=TODAY)),
    "bills": ("a", _older, lambda w: teach.bills_read_again(w.store, w.settings)),
    "refile": ("a", None, lambda w: fraud.refile_checked(w.store, w.settings, w.store.get_email("a"), now=NOW)),
    "recheck": ("a", None, lambda w: fraud.reassess_email(w.store, w.settings, w.store.get_email("a"), now=NOW)),
    "trust": ("a", None, lambda w: fraud.set_domain_trust(w.store, w.settings, DOMAIN, now=NOW)),
    "report": ("a", None, lambda w: fraud.set_domain_trust(w.store, w.settings, DOMAIN, verdict="fraud", now=NOW)),
    "report, not filed": ("a", None, _report_not_filed),
    "may pass on": ("a", None, lambda w: fraud._may_pass_on(w.store, "a")),
    "untrust": ("a", lambda w: w.store.set_trust("sender", SENDER, "safe", source="you"), lambda w: fraud.remove_sender_trust(w.store, w.settings, SENDER, now=NOW)),
    "same number": ("a", None, lambda w: fraud.record_fraud_verdict(w.store, w.settings, "c", verdict="fraud", now=NOW)),
    "copy gone": ("a", _copied, lambda w: fraud.held_email_gone(w.store, w.settings, "h", now=NOW)),
    "another copy": ("a", None, lambda w: _bill(w.store, w.settings, "a", "RS-4001", files=[_file(3, "RS-4001")])),
    "a file more": ("a", _corrected, lambda w: _bill(w.store, w.settings, "a", "RS-4001", files=[_file(3, "RS-4001")])),
    "model reads": ("a", None, lambda w: overnight.read_queue(w.store, w.settings.model_copy(update={"llm_mode": "off"}), now=NOW, reader=Reader())),
    "tool reads": ("a", None, _tool_reads),
    "sort again": ("a", _older, _sort),
    "correct": ("a", None, lambda w: learn.record_correction(w.store, w.settings, email_id="a", corrected_category="vendor_statement", reason="It is a statement", now=NOW)),
    "forget": ("a", _learnt_from_another, lambda w: learn.forget(w.store, w.settings, w.lesson)),
    "pay app": ("p", _wrong_pay_app, lambda w: payapp.settle(w.store, w.settings, w.store.get_email("p"), now=NOW)),
    "pages read": ("a", _better_text, lambda w: teach.pages_read(w.store, w.settings, "a", now=NOW)),
    "read as fraud": ("a", _doubted, lambda w: fraud.check_read(w.store, w.settings, w.store.get_email("a"), [("letter.txt", BANK_LETTER)], now=NOW)),
    "two bills": ("a", _twice, lambda w: same_bill.answer(w.store, w.settings, "a", "different", now=NOW)),
    "invitation": ("a", _invited, lambda w: calendar_events._refile_invitation(w.store, w.settings, "a", NOW)),
}

# Where a stored email is written back, or filed again and written back, in the code: the work above that goes there.
WHERE = {
    "calendar_events._refile_invitation": "invitation",
    "fraud._check_and_file": "refile",
    "fraud.held_email_gone": "copy gone", "fraud.reassess_email": "recheck", "fraud.refile_checked": "refile",
    "fraud.recheck_passed_on": "same number", "fraud.record_fraud_verdict": "same number",
    "fraud._recheck_one": "report", "fraud._held_all_the_same": "report, not filed", "fraud._may_pass_on": "may pass on",
    "learn._file_corrected": "correct", "learn.forget": "forget", "learn._drop_held_before": "forget",
    "overnight._read_waiting": "model reads",
    "payapp._set_tasks": "pay app",
    "pipeline._add_files": "a file more", "pipeline._read_message": "another copy", "pipeline._refile_others": "same number",
    "pipeline.rescore_stored": "refile",
    "reading.apply_bionic_reading": "tool reads",
    "sort_again._one": "sort again",
    "store.change_email": "bills", "teach.bills_read_again": "bills", "teach._saved_together": "bills", "teach.refile": "teach",
    "fraud.check_read": "read as fraud", "same_bill.answer": "two bills", "teach.pages_read": "pages read",
}
WRITES = {"upsert_email", "change_email", "rescore_stored", "refile_checked", "reassess_email", "_check_and_file"}


def _functions(tree):
    for part in tree.body:
        yield from [part] if isinstance(part, ast.FunctionDef) else [item for item in getattr(part, "body", []) if isinstance(item, ast.FunctionDef)]


def test_every_way_of_writing_an_email_back_is_walked():
    found = set()
    for path in Path(controller_inbox.__file__).parent.glob("*.py"):
        for function in _functions(ast.parse(path.read_text(encoding="utf-8"))):
            named = {getattr(node, "attr", getattr(node, "id", "")) for node in ast.walk(function)}
            if named & WRITES and function.name != "upsert_email":
                found.add(f"{path.stem}.{function.name}")
    assert found == set(WHERE), "add the new way to WORK, so each click is tried against it"
    assert set(WHERE.values()) <= set(WORK)


# What the user does meanwhile: (what was so before, the click, what must be true afterwards).


def _task(w, one):
    return [item.status.value for item in w.user.get_email(one).actions if item.source == "invoice"]


def _held(w, one):
    email = w.user.get_email(one)
    assert attachments_locked(email), email.flags
    assert "fraud_confirmed" in email.flags or "reported_sender" in email.flags, email.flags
    assert w.user.fraud_check(one)["level"] == "high"
    assert not _task(w, one), "nothing to enter and pay"
    assert not [item for item in email.actions if item.source == payapp.SOURCE and item.status.value == "open"], "nor a pay app to check before paying"


def _category(w, one):
    email = w.user.get_email(one)
    assert (email.category.value, email.model_status) == ("newsletter", "corrected")


def _away(w, one):
    assert w.user.later_day(one) == LATER
    assert "open" not in [item.status.value for item in w.user.get_email(one).actions]


def _back(w, one):
    assert not w.user.later_day(one)
    assert "snoozed" not in [item.status.value for item in w.user.get_email(one).actions]


def _not_done(w, one):
    assert "done" not in _task(w, one)


def _both_taught(w, one):
    email = w.user.get_email(one)
    file = next(att for att in email.attachments if att.id.endswith("f2"))
    assert file.extracted_fields.taught["invoice_number"]["value"] == "ZZ-772"
    assert email.extracted.taught["invoice_number"]["value"] == "ZZ-772"


def _tick(w, one, status):
    for item in w.user.get_email(one).actions:
        w.user.set_action_status(item.id, status)


CLICKS = {
    "fraud": (None, lambda w, one: fraud.record_fraud_verdict(w.user, w.settings, one, verdict="fraud", now=NOW), _held),
    "report": (None, lambda w, one: fraud.set_domain_trust(w.user, w.settings, DOMAIN, verdict="fraud", now=NOW), _held),
    "category": (None, lambda w, one: learn.record_correction(w.user, w.settings, email_id=one, corrected_category="newsletter", reason="It is a newsletter", now=NOW), _category),
    "later": (None, lambda w, one: w.user.set_later(one, LATER), _away),
    "bring back": (lambda w, one: w.store.set_later(one, LATER), lambda w, one: w.user.set_later(one, ""), _back),
    "reopen": (lambda w, one: _tick(w, one, "done"), lambda w, one: _tick(w, one, "open"), _not_done),
    "not done": (lambda w, one: w.store.set_done(one, True), lambda w, one: w.user.set_done(one, False), _not_done),
    "teach": (None, lambda w, one: teach.teach_file(w.user, w.settings, w.user.get_email(one), 2, "invoice_number", "ZZ-772", label="Other ref"), _both_taught),
}
# Not a clash: the user's own two words about one thing, where the later one wins; and a file that asks for a payment
# change holds the email, whatever its kind. An email that may pass on a held one keeps nothing read of it, taught or not.
SKIP = {("may pass on", "teach"), ("correct", "category"), ("trust", "report"), ("report", "category"), ("untaught", "teach"), ("read as fraud", "category")}

# An email marked done gets no pay app to check, so nothing is saved: the click is tried each time it is looked at.
NOTHING_TO_SAVE = {("pay app", "not done")}


@pytest.mark.parametrize("click", CLICKS)
@pytest.mark.parametrize("work", WORK)
def test_a_click_lands_at_any_moment(mailbox, settings, tmp_path, work, click):
    if (work, click) in SKIP:
        pytest.skip("both are the user's word on the same thing")
    one, first, do = WORK[work]
    ready, act, holds = CLICKS[click]

    def world(name):
        w = World(mailbox, tmp_path / f"{name}.db", settings)
        if first:
            first(w)
        if ready:
            ready(w, one)
        return w

    dry = world("dry")
    dry.run(do)
    assert bool(dry.saves) != ((work, click) in NOTHING_TO_SAVE), "the work writes something"
    moments = dry.saves or list(range(1, dry.opened + 1))
    for moment in moments:
        w = world(f"at{moment}")
        clicked = []
        w.run(do, lambda w: clicked.append(act(w, one)), moment)
        assert clicked, moment
        try:
            holds(w, one)
        except AssertionError as exc:
            raise AssertionError(f"{click} just before save {moments.index(moment) + 1} of {len(moments)} of {work}: {exc}") from exc


def _new_bill(w):
    _bill(w.store, w.settings, "n", "RS-4010")


def _new_forward(w):
    _mail(w.store, w.settings, "n", "Fwd: Invoice RS-4001", "See below.\n\n---------- Forwarded message ---------\nFrom: billing@otherco.com\n"
          "Subject: Invoice RS-4001\n\nPlease find our invoice attached.", sender="jamie@taz.com", now=NOW, files=[_file(1, "RS-4001")])


@pytest.mark.parametrize("read, click, flag", [
    (_new_bill, lambda w: fraud.set_domain_trust(w.user, w.settings, DOMAIN, verdict="fraud", now=NOW), "reported_sender"),
    (_new_forward, lambda w: fraud.record_fraud_verdict(w.user, w.settings, "c", verdict="fraud", now=NOW), "carries_held_mail"),
])
def test_a_report_made_while_a_new_email_is_read_counts_for_it_too(mailbox, settings, tmp_path, read, click, flag):
    """The check that follows a report looks at the mail stored by then, and the new email wasn't yet."""
    dry = World(mailbox, tmp_path / "dry.db", settings)
    dry.run(read)
    for moment in dry.saves:
        w = World(mailbox, tmp_path / f"at{moment}.db", settings)
        w.run(read, click, moment)
        email = w.user.get_email("n")
        assert flag in email.flags and not _task(w, "n"), (moment, email.flags)


def test_not_fraud_said_while_the_senders_report_reaches_an_email_wins(mailbox, settings, tmp_path, monkeypatch):
    w = World(mailbox, tmp_path / "w.db", settings)
    real, said = fraud.assess_email, []

    def slow(store, ctx, email, **more):
        check = real(store, ctx, email, **more)
        if store is w.store and email.id == "a" and check.level == "high" and not said:
            said.append(1)
            fraud.record_fraud_verdict(w.user, settings, "a", verdict="safe", now=NOW)
        return check

    monkeypatch.setattr(fraud, "assess_email", slow)
    fraud.record_fraud_verdict(w.store, settings, "b", verdict="fraud", scope="domain", now=NOW)
    email = w.user.get_email("a")
    assert said and "fraud_cleared" in email.flags and not attachments_locked(email)
    assert attachments_locked(w.user.get_email("b")) and _task(w, "a") == ["open"]


@pytest.mark.parametrize("work", ["teach", "refile"])
@pytest.mark.parametrize("click", ["undo", "another fix", "read better"])
def test_filing_an_email_again_never_writes_the_text_of_its_files(mailbox, settings, tmp_path, work, click):
    """A fix taken back meanwhile stayed in the text for good, and text read better was the old one again."""

    def meanwhile(w):
        file = w.user.get_email("a").attachments[0]
        if click == "undo":
            w.user.remove_page_fix(file.id, w.fix)
        elif click == "another fix":
            w.other = _figure(w.user, "ZZ-771", "ZZ-775")
        else:
            w.user.set_attachment_text(file.id, w.first + "Read better\n")

    def world(name):
        w = World(mailbox, tmp_path / f"{name}.db", settings)
        w.first = w.store.stored_text(w.store.get_email("a").attachments[0].id)
        _fixed(w)
        return w

    dry = world("dry")
    dry.run(WORK[work][2])
    for moment in dry.saves:
        w = world(f"at{moment}")
        w.run(WORK[work][2], meanwhile, moment)
        file = w.user.get_email("a").attachments[0]
        assert w.user.stored_text(file.id) == w.first + ("Read better\n" if click == "read better" else "")
        for fix in w.user.page_fixes(file.id):
            w.user.remove_page_fix(file.id, fix["id"])
        assert "RS-4009" not in w.user.get_email("a").attachments[0].extracted_text


def test_many_emails_filed_in_turn_follow_a_report_made_halfway(mailbox, settings, tmp_path, monkeypatch):
    """The trust list was read once, when they started."""
    w = World(mailbox, tmp_path / "w.db", settings)
    real, said = fraud.assess_email, []

    def slow(store, ctx, email, **more):
        check = real(store, ctx, email, **more)
        if store is w.store and not said:
            said.append(1)
            fraud.set_domain_trust(w.user, settings, DOMAIN, verdict="fraud", now=NOW)
        return check

    monkeypatch.setattr(fraud, "assess_email", slow)
    fraud.set_domain_trust(w.store, settings, DOMAIN, now=NOW)
    for one in ("a", "b"):
        _held(w, one)


def test_an_email_reported_meanwhile_keeps_the_words_of_a_held_one(mailbox, settings, tmp_path):
    """"May pass on a held email" isn't said of one that you have just reported itself."""
    w = World(mailbox, tmp_path / "w.db", settings)
    fraud.record_fraud_verdict(w.user, settings, "a", verdict="fraud", now=NOW)
    said = w.user.get_email("a").summary
    fraud._may_pass_on(w.store, "a")
    assert w.user.get_email("a").summary == said != fraud.MAY_PASS_ON


def test_an_email_gone_from_outlook_meanwhile_isnt_put_back(mailbox, settings, tmp_path):
    for work in ("teach", "refile", "tool reads"):
        w = World(mailbox, tmp_path / f"{work}.db", settings)
        email = w.store.get_email("a")
        with suppress(KeyError):
            w.run(WORK[work][2], lambda w: w.user.delete_emails(["a"]), 2)
        assert w.user.get_email("a") is None, work
        with pytest.raises(Changed):
            w.store.upsert_email(email)
