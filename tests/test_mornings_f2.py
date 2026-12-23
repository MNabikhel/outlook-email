"""A request list in a file, and a close calendar in an email: what is still owed keeps a task."""

from __future__ import annotations


import pytest

from controller_inbox.actions import extract_actions
from controller_inbox.models import DocumentType, ExtractedFields, Importance
from test_mornings_c import ASKED, ME

BODY = "Hi Dana,\n\nAttached is our request list for the audit. Please upload each item by the date shown.\n\nHelen"


def tasks(body, files=()):
    return extract_actions(email_id="x", subject="Year-end audit: request list", body=body, category=DocumentType.AUDIT_REQUEST,
                           importance=Importance.MEDIUM, fields=ExtractedFields(), flags=[], as_of=ASKED.date(),
                           files=list(files), mailbox=ME, sender="Helen Ward <helen@brightline.example>")


def sheet(*rows):
    heads = ("Request", "Due date", "Status")
    return "\n".join(" | ".join(f"{'ABC'[c]}{n} ({heads[c]}): {value}" for c, value in enumerate(row) if value) for n, row in enumerate(rows, 2))


def general(found):
    return [item for item in found if item.source != "list"]


FIRST = ("Bank statements", "2027-03-01", "")


@pytest.mark.parametrize("row", [
    ("Lease agreements", "ASAP", ""),
    ("Lease agreements", "TBD", ""),
    ("Lease agreements", "", "Open"),
    ("Lease agreements", "", ""),
])
def test_an_owed_row_with_no_day_keeps_the_general_task(row):
    assert general(tasks(BODY))
    found = tasks(BODY, [sheet(FIRST, row)])
    assert general(found)
    assert [item for item in found if item.source == "list"]


@pytest.mark.parametrize("status", ["Received partial", "Received - partially", "Sent back", "Uploaded, returned", "Received - incomplete"])
def test_what_came_back_or_in_part_is_still_owed(status):
    found = tasks(BODY, [sheet(FIRST, ("Lease agreements", "2027-03-02", status))])
    assert any("Lease agreements" in item.title for item in found)


def test_a_list_with_every_owed_row_dated_still_replaces_the_general_task():
    found = tasks(BODY, [sheet(FIRST, ("Lease agreements", "", "Received"), ("Board minutes", "2027-03-02", ""))])
    assert not general(found)
    assert len(found) == 2
