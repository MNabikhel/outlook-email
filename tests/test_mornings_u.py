from datetime import datetime, timezone

import pytest

from controller_inbox.models import RawMessage
from controller_inbox.pipeline import process_message

NOW = datetime(2026, 12, 23, 9, 0, tzinfo=timezone.utc)


def _read(store, settings, subject, body, sender=("Priya Shah", "priya@brightco.example")):
    raw = RawMessage(id="one", subject=subject, sender_name=sender[0], sender_email=sender[1], received_at=NOW, body_text=body, body_preview="",
                     has_attachments=False, attachments=[], internet_message_id="<one@x>", threading={"to": ["dana@brightco.example"]})
    process_message(raw, store, settings, now=NOW)
    return store.get_email("one"), [action.title for action, _email in store.list_actions() if action.email_id == "one"]


@pytest.mark.parametrize("where", ["to HR system", "in Workday", "in the portal", "in SharePoint", "to the payroll system"])
def test_a_form_attached_in_another_system_is_no_missing_file(store, settings, where):
    email, titles = _read(store, settings, "Leaver: Sam Ortiz", f"Hi Dana,\n\nLeaver form attached {where}. Please process final pay by Thursday.\n\nThanks\nPriya")
    assert "missing_attachment" not in email.flags
    assert not any("missing attachment" in title for title in titles)
    assert any("final pay" in title.lower() for title in titles), titles


@pytest.mark.parametrize("question", [
    "Did Ridgeway send you a new W-9 this year?", "Has Ridgeway Electric sent you their W-9 yet?", "Did you get a new W-9 from Ridgeway this year?",
])
def test_asking_whether_you_received_a_w9_is_no_request_for_yours(store, settings, question):
    _email, titles = _read(store, settings, "Ridgeway W-9", f"Hi Dana,\n\n{question}\n\nThanks\nEd", sender=("Ed Marsh", "ed@brightco.example"))
    assert not any("W-9 to" in title for title in titles), titles


@pytest.mark.parametrize("words", [
    "Can you send us a new W-9?", "Did you send us your W-9? We need it before we can pay.", "Has anything changed? Please send us your W-9.",
])
def test_a_customer_asking_for_your_w9_still_makes_the_task(store, settings, words):
    _email, titles = _read(store, settings, "W-9", f"Hi Dana,\n\n{words}\n\nThanks\nJo", sender=("Jo Park", "jo@client.example"))
    assert any(title.startswith("Send the W-9 to") for title in titles), titles
