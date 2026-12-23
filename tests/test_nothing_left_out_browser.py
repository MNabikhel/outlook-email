"""What a page leaves out of a long list is said and one click away: the daily digest's cards, past conversations and the
words typed in a list that isn't all there yet, in a real browser."""

from dataclasses import replace
from datetime import timedelta

import pytest

from controller_inbox.digest import build_digest
from controller_inbox.models import DocumentType, Importance
from test_chat_elsewhere_browser import _open
from test_workspace_long_lists_browser import _ready

pytestmark = pytest.mark.browser


def _many(store, count, **changes):
    email = store.get_email(next(e.id for e in store.list_emails(limit=200) if e.subject.startswith("Invoice attached")))
    for n in range(count):
        store.upsert_email(replace(email, id=f"copy-{n:03}", internet_message_id=f"<copy-{n}@x>", subject=f"Packing note {n:03}", actions=[], attachments=[],
                                   category=DocumentType.NOTIFICATION, importance=Importance.MEDIUM, importance_score=30, flags=[], folder="informational", read_as=b"", **changes))


@pytest.mark.parametrize("where", ["workspace", "classic"])
def test_past_conversations_after_the_first_hundred_are_shown_on_request(site, page, loaded, where):
    for n in range(130):
        loaded.create_chat(f"chat-{n}", f"Question {n}")
        loaded.add_chat_turn(f"chat-{n}", "user", f"Question {n}")
    _open(page, site, where)
    page.click("#chat [aria-label='Past conversations']")
    page.get_by_text("The newest 100 of 130.").wait_for()
    page.get_by_role("button", name="Show more").click()
    page.wait_for_function("document.querySelectorAll('#chat .chat-history-item').length === 130")
    assert page.get_by_text("The newest").count() == 0
    assert page.evaluate("document.activeElement.className") == "chat-history-open"


def test_a_digest_card_shows_the_rest_of_its_rows(site, page, loaded, as_of_now):
    _many(loaded, 30, received_at=as_of_now - timedelta(hours=2))
    build_digest(loaded, as_of=as_of_now.date(), generated_at=as_of_now)
    page.goto(f"{site}/app/digest?date={as_of_now.date()}")
    card = page.locator(".card", has_text="Worth knowing (").first
    more = card.get_by_role("button", name="Show")
    more.wait_for()
    assert card.locator("li:visible").count() == 12
    more.click()
    listed = int(card.locator("h2").inner_text().split("(")[1].rstrip(")"))
    assert card.locator("li:visible").count() == listed > 12 and more.count() == 0


def test_words_typed_in_a_list_with_more_say_how_far_they_looked(site, page, loaded):
    _many(loaded, 260)
    _ready(page, f"{site}/app/folder/informational")
    page.locator("#list .list-more").wait_for(state="attached")
    page.locator("#list input[type=search], #list .list-search input").first.fill("Packing note 0")
    page.locator("#list .list-count", has_text="in the first 200").wait_for()
    assert "Press Enter in the box to search all mail" in page.locator("#list .list-brief").inner_text()
