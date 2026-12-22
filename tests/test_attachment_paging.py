"""The classic Attachments page reads one page of excerpts, even on a large mailbox."""

from fastapi.testclient import TestClient

from controller_inbox.web import create_app


def _fill(store, count):
    with store.connect() as conn:
        conn.execute(
            "INSERT INTO emails(id, subject, received_at, flags, category) VALUES ('mail', 'Bills', ?, '[]', 'ap_invoice')",
            ("2026-09-01T00:00:00+00:00",),
        )
        # Insert in reverse order to exercise the tie-breaker for files from the same email.
        conn.executemany(
            "INSERT INTO attachments(id, email_id, filename, document_type, extracted_text) VALUES (?, 'mail', ?, ?, ?)",
            ((f"a{i:04}", f"bill{i:04}.pdf", "other" if i == 0 else "ap_invoice", "é" * 280 + "tail")
             for i in reversed(range(count + 1))),
        )


def test_attachment_pages_keep_the_type_and_reach_old_files(settings, store):
    _fill(store, 2001)
    client = TestClient(create_app(settings, store))
    first = client.get("/attachments?type=ap_invoice").text
    assert "Showing 200 of 2001" in first and "type=ap_invoice&amp;page=2" in first
    assert "bill0000.pdf" not in first and "bill0001.pdf" in first
    assert "bill0200.pdf" in first and "bill0201.pdf" not in first
    assert "é" * 280 in first and "tail</pre>" not in first
    second = client.get("/attachments?type=ap_invoice&page=2").text
    assert "bill0200.pdf" not in second and "bill0201.pdf" in second
    last = client.get("/attachments?type=ap_invoice&page=11").text
    assert "bill2001.pdf" in last and "type=ap_invoice&amp;page=10" in last
    assert "Show 200 more" not in last
    assert "Showing 200 of 2002" in client.get("/attachments").text


def test_attachment_previews_truncate_in_storage_and_hide_held_text(store):
    _fill(store, 1)
    row = store.attachment_previews(document_type="ap_invoice", limit=1, offset=0)[0]
    assert row["extracted_text"] == "é" * 280
    assert "extracted_fields" not in row
    with store.connect() as conn:
        conn.execute("UPDATE emails SET flags = ?", ('["fraud_risk"]',))
    held = store.attachment_previews(document_type="ap_invoice", limit=1, offset=0)[0]
    assert held["held"] and not held["extracted_text"]
    assert store.list_attachments(document_type="ap_invoice")[0]["extracted_text"].endswith("tail")
