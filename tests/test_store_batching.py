"""Emails read in bulk (list_emails, search_ranked, get_emails) are the same records get_email gives, the one-query
counts match what the separate queries counted, and an existing database gets the lookup indexes."""

from __future__ import annotations

import sqlite3
import threading
from dataclasses import replace

import pytest

from controller_inbox.models import DocumentType
from controller_inbox.store import Store, _invoice_key

NEW_INDEXES = {
    "idx_att_email",
    "idx_actions_email",
    "idx_emails_message_id",
    "idx_emails_sender",
    "idx_corrections_email",
    "idx_corrections_sender",
    "idx_fraud_log_email",
    "idx_embeddings_email",
    "idx_emails_held",
    "idx_emails_later",
    "idx_emails_done",
    "idx_emails_by_domain",
    "idx_emails_invoices",
    "idx_att_invoices",
}


def test_listed_emails_are_the_records_get_email_gives(loaded: Store):
    listed = loaded.list_emails(limit=-1)
    assert listed
    assert any(len(email.actions) > 1 for email in listed)  # the task order is really compared
    for email in listed:
        assert email == loaded.get_email(email.id)
    assert loaded.get_emails([e.id for e in listed] + ["missing"]) == {e.id: e for e in listed}


def test_files_come_in_the_same_order_however_read(loaded: Store):
    email = next(e for e in loaded.list_emails(limit=-1) if e.attachments)
    first = email.attachments[0]
    email.attachments = [
        replace(first, id=f"{email.id}:{n}", filename=name) for n, name in enumerate(["b.pdf", "a.pdf", "c.pdf", "a.pdf"])
    ]
    loaded.upsert_email(email)
    stored = loaded.get_email(email.id)
    assert [att.id.rsplit(":", 1)[1] for att in stored.attachments] == ["1", "3", "0", "2"]
    assert next(e for e in loaded.list_emails(limit=-1) if e.id == email.id) == stored
    assert loaded.get_emails([email.id])[email.id] == stored


def test_search_ranked_gives_full_records(loaded: Store):
    found = loaded.search_ranked(["invoice"])
    assert found
    for email in found:
        assert email == loaded.get_email(email.id)


def test_flag_filter_still_applies(loaded: Store):
    flagged = loaded.list_emails(flag="fraud_risk", limit=-1)
    assert flagged
    assert all("fraud_risk" in email.flags for email in flagged)
    assert {e.id for e in flagged} == {e.id for e in loaded.list_emails(limit=-1) if "fraud_risk" in e.flags}


def _old_counts(store: Store) -> dict[str, int]:
    with store.connect() as conn:
        one = lambda sql, *args: conn.execute(sql, args).fetchone()[0]  # noqa: E731
        folder = "SELECT COUNT(*) FROM emails WHERE folder = ? AND COALESCE(done_at, '') = '' AND COALESCE(later_until, '') = ''"
        return {
            "emails": one("SELECT COUNT(*) FROM emails"),
            "high_importance": one("SELECT COUNT(*) FROM emails WHERE importance IN ('critical','high')"),
            "open_actions": one("SELECT COUNT(*) FROM action_items WHERE status = 'open'"),
            "attachments": one("SELECT COUNT(*) FROM attachments"),
            "fraud_alerts": one("SELECT COUNT(*) FROM emails WHERE flags LIKE '%fraud_risk%'"),
            "important": one(folder, "important"),
            "informational": one(folder, "informational"),
            "reference": one(folder, "reference"),
            "later": one("SELECT COUNT(*) FROM emails WHERE COALESCE(later_until, '') != ''"),
            "waiting_on_bionic": one(
                "SELECT COUNT(*) FROM emails WHERE model_status = 'script_draft' AND NOT ((flags LIKE '%\"fraud_risk\"%' "
                "OR category = 'payment_instruction_change') AND flags NOT LIKE '%\"fraud_cleared\"%')"
            ),
            "read_by_bionic": one("SELECT COUNT(*) FROM emails WHERE model_status = 'bionic'"),
        }


def test_counts_match_the_separate_queries(store: Store, loaded: Store):
    first = loaded.list_emails(folder="important", limit=1)[0]
    loaded.set_done(first.id, True)
    loaded.set_later(loaded.list_emails(folder="informational", limit=1)[0].id, "2026-12-31")
    counts = loaded.counts()
    assert counts == _old_counts(loaded)
    assert list(counts) == list(_old_counts(loaded))
    assert counts["fraud_alerts"] and counts["important"] and counts["later"] == 1


def test_counts_of_an_empty_store(store: Store):
    assert store.counts() == _old_counts(store)
    assert set(store.counts().values()) == {0}


def test_only_sample_and_has_email(store: Store, loaded: Store):
    assert loaded.only_sample() == (bool(loaded.counts()["emails"]) and not loaded.real_mail_count())
    assert loaded.only_sample()
    some = loaded.list_emails(limit=1)[0]
    assert loaded.has_email(some.id) and not loaded.has_email("nope")
    with loaded.connect() as conn:
        conn.execute("UPDATE emails SET source = 'folder' WHERE id = ?", (some.id,))
    assert not loaded.only_sample()


def test_only_sample_is_false_without_mail(store: Store):
    assert not store.only_sample()


def test_an_existing_database_gets_the_indexes(tmp_path):
    path = tmp_path / "old.db"
    Store(path)
    with sqlite3.connect(path) as conn:
        for name in NEW_INDEXES:
            conn.execute(f"DROP INDEX {name}")
    Store(path)
    with sqlite3.connect(path) as conn:
        names = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'index'")}
        assert NEW_INDEXES <= names
        plan = " ".join(
            str(row[3]) for row in conn.execute("EXPLAIN QUERY PLAN SELECT * FROM attachments WHERE email_id = 'x'")
        )
        assert "idx_att_email" in plan
        plan = " ".join(
            str(row[3])
            for row in conn.execute("EXPLAIN QUERY PLAN SELECT COUNT(*) FROM emails WHERE lower(sender_email) = 'a@b.com'")
        )
        assert "idx_emails_sender" in plan


def test_email_correction_is_the_latest_for_that_email(store: Store):
    def row(n: int, email_id: str, at: str) -> dict:
        return {
            "id": f"c{n}", "email_id": email_id, "previous_category": "other", "corrected_category": "ap_invoice",
            "reason": f"r{n}", "sender_email": "a@b.com", "subject": "s", "created_at": at,
        }

    store.add_correction(row(1, "e1", "2026-01-01T00:00:00+00:00"))
    store.add_correction(row(2, "e1", "2026-03-01T00:00:00+00:00"))
    store.add_correction(row(3, "e2", "2026-04-01T00:00:00+00:00"))
    expected = next(r for r in store.list_corrections() if r["email_id"] == "e1")
    assert store.email_correction("e1") == expected
    assert expected["id"] == "c2"
    assert store.email_correction("e9") is None


def test_a_run_uses_its_connections_again(store):
    with store.kept_open():
        with store.connect() as first:
            with store.connect() as second:
                assert second is not first
        with store.connect() as again:
            assert again in (first, second)
        with pytest.raises(RuntimeError):
            with store.connect() as conn:
                conn.execute("INSERT INTO sync_state (key, value) VALUES ('half', '1')")
                raise RuntimeError("stopped half way")
        assert store.get_state("half") is None
        with store.connect() as after:
            assert after is not conn, "one that something went wrong on isn't used again"
        with store.kept_open():  # one inside another ends with the outer one
            store.set_state("a", "1")
        assert store.get_state("a") == "1"
    with pytest.raises(sqlite3.ProgrammingError):
        after.execute("SELECT 1")
    with store.connect() as later:
        assert later is not after


def test_other_work_has_connections_of_its_own(store):
    """A page opened while mail is read doesn't share what the reading has open, and sees what it has saved."""
    seen = []
    with store.kept_open():
        store.set_state("a", "1")
        with store.connect() as mine:
            pass

        def page():
            with store.kept_open(), store.connect() as conn:
                seen.append((conn is mine, conn.execute("SELECT value FROM sync_state WHERE key = 'a'").fetchone()[0]))

        thread = threading.Thread(target=page)
        thread.start()
        thread.join(10)
    assert seen == [(False, "1")]


def test_a_page_opens_the_database_once(client, store, monkeypatch):
    opened = []
    real = type(store)._opened
    monkeypatch.setattr(type(store), "_opened", lambda self: opened.append(1) or real(self))
    assert client.get("/api/state", headers={"X-CloseDesk": "1"}).status_code == 200
    assert 1 <= len(opened) <= 3


def test_what_every_page_asks_reads_no_mail_through(store):
    """The held mail, what is put away and who mail comes from are looked up, not found by reading every email."""
    plans = []
    real = store._opened

    def opened():
        conn = real()
        conn.set_trace_callback(plans.append)
        return conn

    store._opened = opened
    store.held_mail(), store.wake_later("2026-12-22"), store.sender_domains(cleared=True), store.done_ids()
    store._opened = real
    asked = [sql for sql in plans if "FROM emails" in sql]
    assert len(asked) == 3  # who mail comes from is counted as it is stored (``mail_from``)
    with store.connect() as conn:
        for sql in asked:
            [step] = [row[3] for row in conn.execute(f"EXPLAIN QUERY PLAN {sql}") if "emails" in row[3]]
            assert "INDEX idx_emails_" in step, (sql, step)


def _plans(store, ask) -> list[str]:
    """How SQLite finds what ``ask`` asks of the emails and their files."""
    asked = []
    real = store._opened

    def opened():
        conn = real()
        conn.set_trace_callback(asked.append)
        return conn

    store._opened = opened
    ask()
    store._opened = real
    with store.connect() as conn:
        return [row[3] for sql in asked if "SELECT" in sql for row in conn.execute(f"EXPLAIN QUERY PLAN {sql}")]


def test_what_every_email_read_asks_goes_through_no_other_mail(loaded):
    """Whatever is asked for each new email costs the same in a mailbox of 200 as in one of 20,000."""
    plans = _plans(loaded, lambda: (
        loaded.sender_history("a@b.example", exclude="x"), loaded.domain_history("b.example", exclude="x"), loaded.sender_domains(limit=-1, cleared=True),
        loaded.names_at_domains({"b.example"}), loaded.find_duplicate_invoices("INV-1234", ""), loaded.held_word(),
    ))
    through = [step for step in plans if step.startswith("SCAN") and ("emails" in step or "attachments" in step) and "COVERING INDEX" not in step]
    assert plans and not through, through


def _counted(store) -> tuple[list, list]:
    with store.connect() as conn:
        kept = conn.execute("SELECT sender_email, flags, source, n FROM mail_from ORDER BY 1, 2, 3").fetchall()
        there = conn.execute("SELECT COALESCE(sender_email, ''), COALESCE(flags, ''), COALESCE(source, ''), COUNT(*) FROM emails GROUP BY 1, 2, 3 ORDER BY 1, 2, 3").fetchall()
    return [tuple(row) for row in kept], [tuple(row) for row in there]


def test_who_mail_comes_from_is_counted_with_every_change(loaded, tmp_path):
    def same():
        kept, there = _counted(loaded)
        assert kept == there
        return kept

    before = same()
    assert before
    emails = loaded.list_emails(limit=-1)
    first = emails[0]
    first.flags = [*first.flags, "fraud_risk"]
    loaded.upsert_email(first)
    assert same() != before
    loaded.upsert_email(first)  # saved as it was
    with loaded.connect() as conn:
        conn.execute("UPDATE emails SET flags = NULL, sender_email = NULL WHERE id = ?", (emails[1].id,))
        conn.execute("UPDATE emails SET source = 'folder'")
    same()
    domain = emails[2].sender_email.rpartition("@")[2]
    assert dict(loaded.sender_domains(limit=-1))[domain] == sum((e.sender_email or "").endswith(f"@{domain}") for e in loaded.list_emails(limit=-1))
    loaded.delete_emails([emails[2].id])
    same()
    # A database from before it was kept, or written to without it, is counted when it opens.
    with loaded.connect() as conn:
        conn.execute("DROP TRIGGER mail_from_delete")
        conn.execute("DELETE FROM mail_from WHERE rowid IN (SELECT rowid FROM mail_from LIMIT 2)")
    Store(loaded.path)
    same()
    loaded.clear_mail()
    assert same() == []


def test_earlier_mail_is_counted_without_the_email_itself(loaded):
    emails = [email for email in loaded.list_emails(limit=-1) if "@" in email.sender_email][:4]
    for email, flags in zip(emails, ([], ["fraud_risk"], ["fraud_risk", "fraud_cleared"], []), strict=True):
        email.sender_email, email.flags = "Pat@Corner.example", flags
        loaded.upsert_email(email)
    for ask, who in ((loaded.sender_history, "pat@corner.example"), (loaded.domain_history, "corner.example")):
        assert [ask(who), *(ask(who, exclude=email.id) for email in emails)] == [3, 2, 3, 2, 2]


def test_the_held_mail_is_read_again_only_when_it_changes(loaded, monkeypatch):
    from controller_inbox import held_text

    reads = []
    real = type(loaded).held_mail
    monkeypatch.setattr(type(loaded), "held_mail", lambda self: reads.append(1) or real(self))

    def held():
        """What is kept, after checking it is what is held now."""
        got = held_text.held_texts(loaded)
        assert got == list(held_text._held_texts(loaded))
        reads.pop()
        return [text.id for text in got]

    first = held()
    assert first and reads == [1]
    other = next(email for email in loaded.list_emails(limit=-1) if email.id not in first and not email.flags)
    other.summary = "Another summary"
    loaded.upsert_email(other)
    assert held() == first and reads == [1]
    other.flags = ["fraud_risk"]
    loaded.upsert_email(other)
    assert other.id in held() and len(reads) == 2
    other.body_text = "Another text altogether, as it was read again this morning."
    loaded.upsert_email(other)
    held()
    assert len(reads) == 3
    other.flags = ["fraud_risk", "fraud_cleared"]
    loaded.upsert_email(other)
    assert held() == first and len(reads) == 4
    loaded.delete_emails([first[0]])  # its copies stay locked
    assert first[0] in held() and len(reads) == 5
    with loaded.connect() as conn:
        conn.execute("DELETE FROM held_gone")
    assert held() == first[1:] and len(reads) == 6



def test_mail_of_the_same_second_stays_in_the_order_it_was_read(loaded):
    """A colleague's "hold it" and "pay it" sent in one minute are told apart by which was read last, not by what else
    the lookup by domain holds."""
    with loaded.connect() as conn:
        ids = [row[0] for row in conn.execute("SELECT id FROM emails ORDER BY rowid LIMIT 6")]
        marks = ", ".join("?" * len(ids))
        conn.execute(
            f"UPDATE emails SET sender_email = 'sam@ours.example', received_at = '2026-09-20T10:00:00+00:00', category = 'ap_invoice', model_status = 'corrected' WHERE id IN ({marks})", ids)
        conn.execute(f"DELETE FROM attachments WHERE email_id IN ({marks})", ids)
        for n, email_id in enumerate(ids):  # as the lookup sorts them, the last read is the first
            conn.execute("UPDATE emails SET flags = ? WHERE id = ?", (f'["{"zyxwvu"[n]}"]', email_id))
    assert [row["id"] for row in loaded.mail_from_domain("ours.example", "2026-09-01", 9)] == ids
    assert [row["id"] for row in loaded.mail_from_domain("ours.example", "2026-09-01", 3)] == ids[:3]
    assert loaded.filed_by_lessons("ours.example") == ids
    assert loaded.bills_without_file(["ours.example"]) == ids


@pytest.mark.parametrize("asked", ["INV-001234", "inv 1234", "A-12/0045", "12-345", "123-45", "Ünit 77", "no digits", "0", "٣٤"])
def test_a_repeat_is_found_as_when_every_number_is_read(loaded, asked):
    """Only what has the number's digits in it is looked into, which leaves none out."""
    ways = ["INV-001234", "inv_1234", "INV1234", "1234", "A-12/45", "a 12 0045", "12-345", "123-45", "12345", "ünit-077", "No Digits", "0", "٣٤", "--", "51234"]
    for email, number in zip(loaded.list_emails(limit=-1), ways, strict=False):
        email.extracted.invoice_numbers = [number]
        email.extracted.several = False
        for att in email.attachments[:1]:
            att.extracted_fields.invoice_numbers = [number]
        email.category = DocumentType.AP_INVOICE
        loaded.upsert_email(email)
    wanted = _invoice_key(asked)
    every = {email_id for email_id, number in loaded.invoice_numbers() if number == wanted}
    assert set(loaded.find_duplicate_invoices(asked, "")) == every
    if asked in ways:
        assert every


def test_a_new_invoice_number_has_no_long_pattern_made_for_it(monkeypatch):
    from datetime import date

    from controller_inbox import invoices

    invoices.invoice_date("Net 30\nTF-0911 / 09/12/2026", date(2026, 9, 20), "TF-0911")  # the module's own patterns are made ready when first used
    made = []
    compiled = invoices.re.compile
    monkeypatch.setattr(invoices.re, "compile", lambda pattern, flags=0: made.append(pattern) or compiled(pattern, flags))
    came = date(2026, 9, 20)
    assert invoices.invoice_date("Net 30\nTF-0912 / 09/12/2026", came, "TF-0912") == date(2026, 9, 12)
    assert invoices.invoice_date("Invoice TF-0913      12 Sept 2026\nNet 30", came, "TF-0913") == date(2026, 9, 12)
    assert invoices.invoice_date("Payment due\nTF-0914   12 Sept 2026\nNet 30", came, "TF-0914") is None
    assert [len(pattern) < 100 for pattern in made] == [True] * 3
