"""The AP coding list says when a row's bill is another copy, in Bills to pay's words, on both views."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient

from controller_inbox.models import RawMessage
from controller_inbox.pipeline import process_message
from controller_inbox.web import create_app
from helpers import PAGE

NOW = datetime.now(timezone.utc)


def _mail(store, settings, one, days):
    due = (NOW + timedelta(days=5)).strftime("%B %d, %Y")
    process_message(RawMessage(
        id=one, subject="Invoice TR-1001", sender_name="Harbor Steel", sender_email="ar@harborsteel.example",
        received_at=NOW - timedelta(days=days), body_text=f"Invoice number: TR-1001\nAmount due: $101.00\nDue date: {due}",
        body_preview="", has_attachments=False, attachments=[], internet_message_id=f"<{one}@x.example>",
    ), store, settings, now=NOW)


def test_the_coding_list_says_which_row_is_another_copy(store, settings):
    _mail(store, settings, "first", 3)
    _mail(store, settings, "again", 1)
    web = TestClient(create_app(settings, store))
    rows = {row["id"]: row for row in web.get("/api/coding?status=all", headers=PAGE).json()["items"]}
    assert set(rows) == {"first", "again"}
    (copy,) = [row for row in rows.values() if row["copy"]]
    assert copy["copy"]["id"] in rows and copy["copy"]["id"] != copy["id"] and copy["copy"]["words"]
    page = web.get("/coding?status=all").text
    assert 'class="copy-note"' in page and f'href="/inbox/{copy["copy"]["id"]}"' in page
