"""Found by opening the app only on Fridays: what the week's mail did to the answers."""

from __future__ import annotations

import pytest

from test_chat_everyday import filled, new_talk, talk  # noqa: F401 (the made-up mailbox)


@pytest.mark.parametrize("question", ["what do I have to pay?", "what bills do we need to pay?", "list my bills"])
def test_what_is_there_to_pay_gives_the_total_and_every_bill_as_the_page_does(new_talk, question):  # noqa: F811
    page, asked = new_talk(), new_talk()
    total = page("how much do we owe?")
    said = asked(question)
    assert said == total, said
