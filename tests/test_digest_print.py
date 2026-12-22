"""The digest on paper: each email once, and nothing of a model to someone without one."""

import html
import re
from datetime import date, datetime, timezone

import pytest
from fastapi.testclient import TestClient

from controller_inbox.digest import build_digest, render_html, render_markdown
from controller_inbox.profile import set_profile
from controller_inbox.web import create_app

DAY = date(2026, 9, 22)


@pytest.fixture
def payload(loaded, settings):
    return build_digest(loaded, as_of=DAY, generated_at=datetime(2026, 9, 22, 12, tzinfo=timezone.utc), tz=settings.tz, save=False, finance=True)


def test_each_email_is_printed_once(payload):
    """The same email stood under the focus list, Needs you and Invoices to enter: two or three sheets."""
    page = render_html(payload)
    listed, _, _snapshot = page[page.index("<h1>") :].partition("<h2 class=\"snapshot")
    before, _, rest = listed.partition("<h2>Also coming up in the next 7 days</h2>")
    lists = before + rest[re.search("<h2>(Month-end|What came in)", rest).start() :]  # Coming up is tasks, by their day
    mail = [item for items in payload["new_mail"].values() for item in items]
    rows = [html.unescape(row) for row in lists.split("<li")]
    others = lambda item: any(item["subject"] in other["subject"] for other in mail if other["id"] != item["id"])  # noqa: E731
    counted = {item["id"]: sum(item["subject"] in row for row in rows) for item in mail if not others(item)}
    assert len(counted) > 10 and set(counted.values()) == {1}, counted
    # Each heading still says how many it has, and how many of them are above.
    assert re.search(rf"Needs you <small>{len(payload['new_mail']['important'])}, \d+ of them above</small>", page), page
    assert "<p>" not in lists.split("What came in since")[1], "one line each"


def test_the_digest_says_nothing_of_a_model_that_read_nothing(payload):
    assert "local model" not in render_html(payload) and "local model" not in render_markdown(payload)
    payload["kpis"]["read_by_bionic"], payload["kpis"]["waiting_on_bionic"] = 4, 2
    assert "4 read by the local model, 2 waiting for it" in render_html(payload) and "4 read by the local model" in render_markdown(payload)


def test_a_digest_with_only_a_held_email_has_no_empty_list(payload):
    held = payload["critical_alerts"][0]
    payload["focus"] = [row for row in payload["focus"] if row["email_id"] == held["id"]]
    assert payload["focus"] and "Your focus today" not in render_html(payload)


def test_both_views_show_close_and_reconcile(loaded, settings):
    set_profile(loaded, "finance")
    client = TestClient(create_app(settings, loaded), headers={"X-CloseDesk": "1"})
    client.post("/digest/rebuild")
    assert "Close / reconcile" in client.get("/digest").text
    assert client.get("/api/digest").json()["payload"]["close_items"]
    assert "sorted by the scripts" not in client.get("/digest").text
