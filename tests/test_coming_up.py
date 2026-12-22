"""Coming up in the next 7 days: the soonest first, under each day, one row for each email, and none the list already says."""

from datetime import date, datetime, timezone

import pytest
from fastapi.testclient import TestClient

from controller_inbox import services
from controller_inbox.digest import build_digest, coming_up, render_html, render_markdown
from controller_inbox.web import create_app

DAY = date(2026, 9, 22)
PAGE = {"X-CloseDesk": "1"}


def task(email_id, due, title="Send it", priority="medium"):
    return {"id": f"{email_id}-{due}-{title}", "email_id": email_id, "title": title, "due_date": due, "due_label": "", "priority": priority, "subject": f"About {email_id}"}


@pytest.fixture
def payload(loaded, settings):
    return build_digest(loaded, as_of=DAY, generated_at=datetime(2026, 9, 22, 12, tzinfo=timezone.utc), tz=settings.tz, save=False)


def test_the_soonest_day_comes_first_and_an_email_has_one_row():
    days = coming_up({"due_this_week": [task("audit", "2026-09-25", "Recs"), task("audit", "2026-09-25", "Aging"), task("audit", "2026-09-28"), task("lease", "2026-09-24", "Sign")]})
    assert [(day["label"], [(item["email_id"], item["title"], item["more"]) for item in day["items"]]) for day in days] == [
        ("Thu Sep 24", [("lease", "Sign", 0)]),
        ("Fri Sep 25", [("audit", "Recs", 2)]),
    ]


def test_a_day_the_list_says_already_is_left_out_and_another_of_the_same_email_is_not():
    focus = [{"email_id": "audit", "kind": "due_soon", "due": "2026-09-25"}, {"email_id": "lease", "kind": "due_today", "due": "2026-09-22"}]
    tasks = [task("audit", "2026-09-25", "Recs"), task("audit", "2026-09-25", "Aging"), task("lease", "2026-09-24")]
    assert [(day["day"], [item["email_id"] for item in day["items"]]) for day in coming_up({"focus": focus, "due_this_week": tasks})] == [("2026-09-24", ["lease"])]


def test_today_has_no_empty_box_when_its_list_says_every_day_already(loaded, settings):
    now = services.digest_now(loaded, settings, DAY, whole=True)
    said = {(row["email_id"], row["due"]) for row in now["focus"] if row["kind"] in ("due_soon", "due_week")}
    assert said >= {(item["email_id"], item["due_date"]) for item in now["due_this_week"]}
    assert now["coming_up"] == []
    assert "Also coming up in the next 7 days" not in TestClient(create_app(settings, loaded)).get("/").text


def test_every_page_has_the_days_and_a_digest_saved_before_them_too(loaded, settings, payload):
    payload["focus"] = []  # so that all of it is coming up
    labels = [day["label"] for day in coming_up(payload)]
    assert labels[0] == "Thu Sep 24" and len(labels) > 1
    payload.pop("coming_up")
    loaded.save_digest("2026-09-22", "2026-09-22T12:00:00+00:00", render_markdown(payload), render_html(payload), payload)
    client = TestClient(create_app(settings, loaded))
    assert [day["label"] for day in client.get("/api/digest", headers=PAGE).json()["payload"]["coming_up"]] == labels
    markdown = client.get("/api/digest", headers=PAGE).json()["markdown"]
    for text in (client.get("/digest").text, client.get("/digest/2026-09-22.html").text, markdown):
        coming = text[text.index("Also coming up in the next 7 days"):]
        assert 0 < coming.index(labels[0]) < coming.index(labels[1])
        assert "Besides what is in the list above." in coming, "or it seems to be all there is"
