"""A big mailbox kept open all week: the work a page does grows with the mail, not with its square, and what is asked
of the computer is asked once. Work is counted rather than timed, since test computers can stall."""

from __future__ import annotations

import gc
from datetime import date

from fastapi.testclient import TestClient

from controller_inbox import cli, month_end, today
from controller_inbox.config import Settings
from controller_inbox.pipeline import ingest_demo
from controller_inbox.web import create_app


def test_todays_count_looks_each_email_up_once(store, tmp_path):
    settings = Settings(data_dir=tmp_path, llm=False)
    ingest_demo(store, settings)
    asked = 0

    class Id(str):
        def __hash__(self):
            nonlocal asked
            asked += 1
            return str.__hash__(self)

    def payload(many: int) -> dict:
        rows = [{"email_id": Id(f"made-up-{n}"), "for_today": True, "overdue": False, "kind": "decide"} for n in range(many)]
        return {"focus": rows, "came": {"total": 0, "filed": [], "need_you": 0}, "window": {"since_label": "Monday"}}

    day = date(2026, 9, 22)
    first = today.board(store, settings, day, payload(600))
    asked = 0
    again = today.board(store, settings, day, payload(600))  # everything has been seen today
    assert again["left"] == first["left"] == 600 and again["dealt_with"] == 0
    assert asked < 600 * 10, asked


def test_month_end_asks_the_time_zone_a_few_times_whatever_the_mail(store, tmp_path, monkeypatch):
    settings = Settings(data_dir=tmp_path, llm=False)
    ingest_demo(store, settings)
    asked = 0
    real = Settings.tz.fget

    def counted(self):
        nonlocal asked
        asked += 1
        return real(self)

    monkeypatch.setattr(Settings, "tz", property(counted))

    class Row(dict):
        pass

    others = [Row(id=f"made-up-{n}", sender_email=f"sam{n}@example.example", sender_name="Sam", received_at="2026-08-05T10:00:00+00:00",
                  subject="Note", body="", unread="", unknown="", statement=0) for n in range(500)]
    month = date(2026, 8, 1)
    page = {"name": "August", "expected": [], "waiting": [], "unsure": [], "statements": []}
    month_end._expected(store, settings, page, month, date(2026, 9, 22), [date(2026, 6, 1), date(2026, 9, 22)], [], [], others, set(), None, ())
    assert asked < 20, asked


def test_today_is_not_sent_lists_it_never_shows(store, tmp_path):
    """Every overdue task in full was a third of what Today's page was sent in a big mailbox, and the page draws none of it."""
    settings = Settings(data_dir=tmp_path, llm=False)
    ingest_demo(store, settings)
    client = TestClient(create_app(settings, store), base_url="http://127.0.0.1:8765")
    sent = client.get("/api/focus", headers={"X-CloseDesk": "1"}).json()
    assert "overdue" not in sent and "due_today" not in sent
    assert sent["focus"] and sent["kpis"]["overdue_actions"] >= 0 and "coming_up" in sent


def test_a_running_closedesk_looks_for_garbage_less_often():
    was = gc.get_threshold()
    collections = 0

    def counted(phase, info):
        nonlocal collections
        collections += phase == "start"

    try:
        cli._tidy_memory_less_often()
        gc.collect()
        gc.callbacks.append(counted)
        kept = [{"row": n} for n in range(200_000)]
        assert len(kept) == 200_000 and gc.isenabled()
        assert collections < 20, collections
        # Old garbage is still cleared soon: less often all round held 150 MB more while mail was being read.
        young, middle, old = gc.get_threshold()
        assert young * middle * old <= 1_500_000, (young, middle, old)
    finally:
        if counted in gc.callbacks:
            gc.callbacks.remove(counted)
        gc.set_threshold(*was)


def test_stamping_a_cost_code_again_keeps_the_bills_page(store, settings):
    """Opening an email checks its code again. The same code with a new stamp threw the kept Bills page away."""
    from controller_inbox import folder_mail

    settings.inbox_incoming.mkdir(parents=True, exist_ok=True)
    (settings.inbox_incoming / "rent.eml").write_bytes(b"From: sam@aldersupply.example\nSubject: Rent\nMessage-ID: <rent@x.example>\n\nRent is due Friday.\n")
    folder_mail.ingest_folder(store, settings)
    with store.connect() as conn:
        (email_id,) = conn.execute("SELECT id FROM emails").fetchone()
    rent = [{"code": "6100", "name": "Rent"}]
    store.save_cost_coding(email_id, status="suggested", codes=rent, signature="before")
    word = store.bills_word()
    store.save_cost_coding(email_id, status="suggested", codes=rent, signature="after")
    assert store.bills_word() == word
    store.save_cost_coding(email_id, status="suggested", codes=[{"code": "6200", "name": "Power"}], signature="after")
    assert store.bills_word()[0] != word[0] and store.bills_word()[1] == word[1]
