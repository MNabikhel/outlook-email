"""Found by opening the app only on Fridays: what the week's mail did to the answers."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from controller_inbox import services, web
from test_chat_everyday import Talk, filled, new_talk, talk  # noqa: F401 (the made-up mailbox)
from test_mornings_m import TODAY, _mail


@pytest.mark.parametrize("question", ["what do I have to pay?", "what bills do we need to pay?", "list my bills"])
def test_what_is_there_to_pay_gives_the_total_and_every_bill_as_the_page_does(new_talk, question):  # noqa: F811
    page, asked = new_talk(), new_talk()
    total = page("how much do we owe?")
    said = asked(question)
    assert said == total, said


def test_what_did_i_miss_this_week_lists_what_still_waits_before_the_newest_mail(store, settings, monkeypatch):
    monkeypatch.setattr(services, "board_day", lambda *_args, **_more: TODAY)
    ask = _mail(store, settings, "ask", "nora@whitfieldhomes.com", "Lien waiver", "Can you send me the signed lien waiver by Tuesday?", days=2)
    for n in range(15):
        _mail(store, settings, f"note{n}", "news@builderweekly.com", f"Builder Weekly {n}", "Market notes and headlines. Read online. Unsubscribe at any time.")
    assert ask.actions
    chat = Talk(TestClient(web.create_app(settings, store)))
    said = chat("what did I miss this week?")
    assert chat.ids[0] == ask.id, said
    assert "1 of them has a task still to do" in said, said
