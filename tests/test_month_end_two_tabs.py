"""A Month-end note typed and not saved, the same note open in two tabs, and pages left open while new mail arrives."""

from __future__ import annotations

from controller_inbox import month_end
from test_month_end import box, client, filled, page as month  # noqa: F401  (fixtures)

HERE = "?month=2026-11"


def _row(store, settings):
    return month(store, settings)["expected"][0]


def test_a_note_written_from_an_older_one_is_refused(filled, settings):  # noqa: F811
    which = month_end.item(_row(filled, settings))
    web = client(filled, settings)

    def save(note, was):
        return web.post("/api/month-end/mark", json={"month": "2026-11", "item": which, "note": note, "was": was})

    assert save("from the first tab", "").status_code == 200
    refused = save("from the second tab", "")
    assert refused.status_code == 400 and "changed somewhere else" in refused.json()["detail"]
    assert filled.month_marks("2026-11")[0]["note"] == "from the first tab"
    assert save("from the first tab", "").status_code == 200  # the same words: nothing is written over
    assert save("from the second tab", "from the first tab").status_code == 200
    assert save("", "from the first tab").status_code == 400  # emptied from an older one
    assert save("", "from the second tab").status_code == 200
    # A tick with no note, and a note saved with line breaks as a form sends them.
    assert web.post("/api/month-end/mark", json={"month": "2026-11", "item": which, "ticked": True}).status_code == 200
    assert save("one\ntwo", "").status_code == 200
    assert save("three", "one\r\ntwo").status_code == 200


def test_the_classic_form_says_what_it_started_from(filled, settings):  # noqa: F811
    which = month_end.item(_row(filled, settings))
    web = client(filled, settings)
    assert 'name="was" value="="' in web.get("/month-end" + HERE).text

    def save(note, was):
        return web.post("/month-end/mark", data={"month": "2026-11", "item": which, "note": note, "was": was}, follow_redirects=False)

    assert save("first", "=").status_code == 303
    refused = web.post("/month-end/mark", data={"month": "2026-11", "item": which, "note": "second", "was": "="}, headers={"Accept": "text/html"}, follow_redirects=False)
    assert refused.status_code == 303 and "notice=month-note-taken" in refused.headers["location"] and "#row-" in refused.headers["location"]
    assert filled.month_marks("2026-11")[0]["note"] == "first"
    assert save("second", "=first").status_code == 303
    assert web.post("/month-end/mark", data={"month": "2026-11", "item": which, "tick": "1"}, follow_redirects=False).status_code == 303
    assert filled.month_marks("2026-11")[0]["note"] == "second"


def test_your_own_long_note_is_never_taken_for_anothers(filled, settings):  # noqa: F811
    which = month_end.item(_row(filled, settings))
    web = client(filled, settings)
    long = "x" * 999 + " and more"  # cut at 1,000 characters, it ends in a space
    saved = web.post("/api/month-end/mark", json={"month": "2026-11", "item": which, "note": long, "was": ""}).json()
    assert web.post("/api/month-end/mark", json={"month": "2026-11", "item": which, "note": "shorter", "was": saved["note"]}).status_code == 200
