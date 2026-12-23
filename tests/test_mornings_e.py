"""A charity treasurer's mail: British wordings, and what still shows after days away."""

from datetime import datetime, timezone

import pytest

from controller_inbox.models import RawMessage
from controller_inbox.pipeline import process_message


@pytest.mark.parametrize("word", ["dispatched", "despatched"])
def test_a_dispatched_order_asks_nothing(store, settings, word):
    settings.ensure_data_dir()
    body = f"Your order of 2 x A4 paper has been {word}. Order total: £11.98. Paid with Visa ending 4421."
    raw = RawMessage(
        id=word, subject=f"Your order has been {word}", sender_name="Amazon", sender_email="order-update@amazon.co.uk",
        received_at=datetime(2027, 3, 2, 9, tzinfo=timezone.utc), body_text=body, body_preview=body, has_attachments=False,
        source="folder", attachments=[],
    )
    email = process_message(raw, store, settings)
    assert email.actions == [] and email.folder != "important"
