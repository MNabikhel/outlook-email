"""An email that can't be gone through again, beside what is kept of the pages (bills.py, usual.py, pay_run.py,
month_end.py, vendor_page.py): the other emails stay as they are, and what you do with it shows at once."""

from __future__ import annotations

import importlib
from datetime import date

import pytest

from controller_inbox import bills, invoices, money, month_asks, month_end, pay_run, services, statements, usual, vendor_page
from controller_inbox.config import Settings
from controller_inbox.models import EmailRecord
from controller_inbox.store import Store
from test_one_bad_email import MARK, TODAY, _came, _client, _fails_for, _forget, _invoice, _shown

AR = "ar@harborsteel.example"


def _bill(store: Store, settings: Settings, msg_id: str, number: str, total: str, *, days: int = 0, words: str = "", sender: str = AR) -> None:
    _came(store, settings, msg_id, f"Invoice {number}", sender, f"Please see the attached. {words}", ((f"{number}.txt", f"{_invoice(number, total)}\nSteel for the yard {words}".encode()),), days=days)


@pytest.fixture
def desk(store: Store, settings: Settings, monkeypatch) -> tuple[Store, Settings]:
    """A vendor's bills month after month, the last one far higher than usual, and one email with ``MARK`` of each kind."""
    monkeypatch.setattr(services, "local_today", lambda *args, **kwargs: TODAY)
    for n, total in enumerate(("$1,000.00", "$1,010.00", "$990.00", "$1,005.00", "$1,002.00", "$998.00"), 1):
        _bill(store, settings, f"old{n}", f"HS-90{n}", total, days=30 * n, words=MARK if n == 3 else "")
    for n in range(1, 7):
        store.set_done(f"old{n}", True)
    _bill(store, settings, "new", "HS-950", "$9,000.00")
    _bill(store, settings, "bad", "HS-951", "$1,234.00", days=1, words=MARK)
    _came(store, settings, "note", "Bills", "pat@taz.example", f"Please hold ZZ-1 for now. {MARK}")
    _bill(store, settings, "oth", "ZZ-1", "$75.00", days=1, sender="billing@lakeside.example")
    _came(store, settings, "stm", "Statement of account", AR, f"Statement of account {MARK}\nInvoice HS-950 12/22/2026 $9,000.00\nInvoice HS-999 12/01/2026 $50.00\nTotal due $9,050.00", days=1)
    return store, settings


def _fails(monkeypatch: pytest.MonkeyPatch, place: str) -> None:
    """The function ``place`` fails on an email, or any words, with ``MARK``, wherever it is known by its name."""
    module, name = place.split(".")
    real = getattr(importlib.import_module(f"controller_inbox.{module}"), name)

    def marked(one: object) -> bool:
        if isinstance(one, EmailRecord):
            return MARK in (one.body_text or "") or any(MARK in (att.extracted_text or "") for att in one.attachments)
        return isinstance(one, str) and MARK in one

    def reader(*args, **kwargs):
        if any(marked(one) for one in (*args, *kwargs.values())):
            raise RuntimeError("no reading of this one")
        return real(*args, **kwargs)

    for path in ("agent", "assistant", "bills", "bills_in_blocks", "classify", "company", "documents", "extract", "fraud", "invoices", "learn", "monthly_bills", "open_email",
                 "part_payments", "senders", "services", "statement_lines", "statements", "usual", "vendor_page", "vendors", "web", "web_api"):
        found = importlib.import_module(f"controller_inbox.{path}")
        for key in [key for key, one in vars(found).items() if one is real]:
            monkeypatch.setattr(found, key, reader)
    _forget()


PLACES = ["bills._as_printed", "bills._work_out_bill", "bills._vendor", "bills_in_blocks._read", "classify.own_words", "documents.search_parts", "extract.in_english", "fraud._held_in", "invoices.of_email",
          "invoices.terms_due", "learn.lesson_view", "monthly_bills._accounts_in", "monthly_bills._print_of", "monthly_bills._whose", "open_email.summary", "part_payments.read", "senders.many_senders",
          "services.findings", "statement_lines.read", "statements._facts", "statements.check", "usual._charge", "usual.words_of"]


@pytest.mark.parametrize("place", PLACES)
def test_whatever_fails_of_some_emails_every_page_opens_with_the_others_as_they_are(desk, monkeypatch, place: str):
    store, settings = desk
    chosen = [{"id": one["id"], "bill": one["key"], "amount_label": one["amount_label"]} for one in _shown(store, settings) if one["id"] in ("new", "bad")]
    n = pay_run.save(store, settings, TODAY, chosen)
    client = _client(store, settings)
    whose = next(one["vendor_key"] for one in _shown(store, settings) if one["id"] == "new")
    _fails(monkeypatch, place)
    pages = ("/", "/bills", "/bills.csv", "/month-end", "/coding", "/attachments", f"/pay-run/{n}", f"/pay-run/{n}/list.csv", "/api/bills", "/api/pay-runs", f"/api/pay-runs/{n}", "/api/month-end", "/api/tasks",
             "/api/focus", "/api/coding", f"/api/vendor/{whose}", f"/vendor/{whose}", "/api/chat/starters?view=bills", "/api/mail", "/api/mail/new", "/api/mail/bad", "/inbox/bad", "/inbox/bad/preview", "/api/trace/bad", "/api/trace/new")
    assert not {page: code for page in pages if (code := client.get(page).status_code) != 200}
    for question in ("how much do we owe?", "which bills are unusual?", "what is in payment run 1?", "is month-end done?", "did Harbor Steel send their invoice?", "what's urgent today?"):
        assert "went wrong" not in client.post("/chat", json={"message": question, "chat_id": "", "email_id": ""}).text, question
    [new] = [one for one in _shown(store, settings) if one["id"] == "new"]
    assert new["amount"] == 9000.0 and new["counted"]


def test_an_earlier_bill_that_fails_leaves_the_others_to_compare_with(desk, monkeypatch):
    store, settings = desk

    def line() -> str:
        found = [one for one in _shown(store, settings) if one["id"] == "new"]
        assert usual.attach(store, settings, found, TODAY)
        return (found[0]["unusual"] or {}).get("line", "")

    was = line()
    assert was.startswith("$9,000.00.")
    _fails(monkeypatch, "bills._work_out_bill")
    # The five others are still between $998.00 and $1,010.00.
    assert "990" in was and line().startswith("$9,000.00.") and "990" not in line() and "998" in line()


def test_a_bill_of_a_payment_run_that_fails_is_not_added_up_and_says_why(desk, monkeypatch):
    store, settings = desk
    n = pay_run.save(store, settings, TODAY, [{"id": one["id"], "bill": one["key"], "amount_label": one["amount_label"]} for one in _shown(store, settings) if one["id"] in ("new", "bad")])
    assert pay_run.view(store, settings, TODAY, n)["totals"] == ["$10,234.00"]
    _fails(monkeypatch, "bills._work_out_bill")
    seen = pay_run.view(store, settings, TODAY, n)
    [row] = [one for one in seen["out"] if one["id"] == "bad"]
    assert seen["totals"] == ["$9,000.00"]
    assert not row["counted"] and row["amount"] is None and bills.NOT_READ_AGAIN in row["why"] and "1,234" not in str(seen)


def test_a_bill_that_fails_can_be_marked_and_put_back_beside_what_is_kept(desk, monkeypatch):
    store, settings = desk
    _fails(monkeypatch, "bills._work_out_bill")

    def pages() -> tuple[bool, bool, bool]:
        on_month_end = month_end.board(store, settings, TODAY, TODAY.replace(day=1))
        return any(one["id"] == "bad" for one in _shown(store, settings)), any(one["email_id"] == "bad" for group in on_month_end["open"] for one in group["rows"]), "bad" in store.done_ids()

    key = next(one["key"] for one in _shown(store, settings) if one["id"] == "bad")
    was = pages()
    assert was[0] and not was[2]
    for mark in ("done", "", "not_bill", ""):
        services.mark_bill(store, settings, "bad", key, mark, TODAY)
        assert pages()[0] is (mark == ""), mark
    assert pages() == was


def test_an_email_done_whose_bill_fails_says_a_bill_went_with_it(desk, monkeypatch):
    """So "Keep it to pay" is offered, as with any other bill."""
    store, settings = desk
    client = _client(store, settings)
    _fails(monkeypatch, "bills._work_out_bill")
    said = client.post("/api/mail/bad/done", json={}).json()
    assert (said["bills"], said["keep"]) == (1, True)
    client.post("/api/mail/bad/keep-to-pay", json={})
    assert any(one["id"] == "bad" for one in _shown(store, settings))


def test_what_failed_is_shown_in_full_once_the_mail_changed_and_it_can_be_read(desk, monkeypatch):
    """The page is kept while the mail stays as it is. Nothing read of one email alone is kept of one that failed."""
    store, settings = desk
    whose = next(one["vendor_key"] for one in _shown(store, settings) if one["id"] == "new")

    def seen() -> str:
        found = _shown(store, settings)
        usual.attach(store, settings, found, TODAY)
        return str((found, month_end.board(store, settings, TODAY, TODAY.replace(day=1)), vendor_page.page(store, settings, whose, TODAY)))

    _forget()
    was = seen()
    with monkeypatch.context() as failing:
        for place in ("bills._work_out_bill", "statements.check", "monthly_bills._print_of"):
            _fails(failing, place)
        assert seen() != was
    store.upsert_email(store.get_email("note"))
    assert seen() == was


def test_a_statement_that_cannot_be_compared_says_so(desk, monkeypatch):
    store, settings = desk
    whose = next(one["vendor_key"] for one in _shown(store, settings) if one["id"] == "new")
    assert "HS-999" in str(vendor_page.page(store, settings, whose, TODAY)["statement"])
    _fails_for(monkeypatch, statements, "check", "stm")
    assert vendor_page.page(store, settings, whose, TODAY)["statement"]["text"] == "Couldn't be compared: open it to check"
    [row] = [one for group in month_end.board(store, settings, TODAY, TODAY.replace(day=1))["open"] for one in group["rows"] if one["email_id"] == "stm"]
    assert row["why"] == "Couldn't be compared: open it to check"


# Letters that a search takes for others whatever their case: the dotless i of a Turkish keyboard, the long s of a scan. ----


def test_the_name_of_a_dinar_in_other_letters_is_read():
    assert money.with_thousandths("Total: 1,250.500 kuwa\u0131t\u0131 dinars") == money.with_thousandths("Total: 1,250.500 kuwaiti dinars")


@pytest.mark.parametrize("question, plain", [
    ("which bills are mi\u017fsing for Augu\u017ft?", "which bills are missing for August?"),
    ("\u0131s month-end done?", "is month-end done?"),
    ("which bills are missing for the last \u017fix months?", "which bills are missing for the last six months?"),
])
def test_a_question_about_month_end_in_other_letters_is_answered(store: Store, settings: Settings, question: str, plain: str):
    day = date(2027, 1, 5)
    names = month_asks._Names(store, settings, day)
    assert month_asks.read(plain, day, [], names)
    month_asks.read(question, day, [], names)  # it isn't always understood, and it never fails


def test_a_bill_kept_from_before_is_not_what_a_failing_email_shows(store: Store, settings: Settings, monkeypatch):
    """Changed in Outlook to words that can't be gone through, a bill loses the amount its page had."""
    _bill(store, settings, "odd", "AB-1", "$1,200.00")
    assert [one["amount"] for one in _shown(store, settings)] == [1200.0]
    real = invoices.of_email
    monkeypatch.setattr(invoices, "of_email", lambda email, received: 1 / 0 if MARK in (email.body_text or "") else real(email, received))
    email = store.get_email("odd")
    email.body_text += f"\n{MARK}"
    store.upsert_email(email)
    [bill] = _shown(store, settings)
    assert bill["amount"] is None and bills.NOT_READ_AGAIN in bill["note"]
