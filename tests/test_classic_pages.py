"""What the classic pages say and count, without a browser: Done and what an Undo puts back, one number for what needs
you, "Find in this file", and plain words for what the local model did."""

from __future__ import annotations

import re
import threading
from dataclasses import replace
from datetime import date, datetime, timezone

import pytest
from fastapi.testclient import TestClient

from controller_inbox import documents, later, services, web
from controller_inbox.digest import build_digest
from controller_inbox.models import AttachmentRecord, DocumentType
from helpers import PAGE

TODAY = date(2026, 9, 22)


@pytest.fixture
def client(settings, loaded):
    app = web.create_app(settings, loaded)
    with TestClient(app, headers=PAGE, follow_redirects=False) as client:
        yield client


def _page(client, path):
    """A page's text as it is read: its apostrophes and quotes unescaped."""
    return client.get(path).text.replace("&#39;", "'").replace("&#34;", '"')


def _statuses(store, email_id):
    return [action.status.value for action in store.get_email(email_id).actions]


# Done, and what Undo puts back ----------------------------------------------------------------------------------


def test_done_goes_back_saying_how_many_tasks_were_closed_with_the_email(client, loaded):
    tasks = _statuses(loaded, "demo-inv-10482-dup").count("open")
    assert tasks > 1
    done = client.post("/inbox/demo-inv-10482-dup/done?next=/folder/important%3Flimit%3D400%23mail-demo-pbc")
    assert done.headers["location"] == f"/folder/important?limit=400&closed={tasks}&bills=1#mail-demo-pbc"
    # Said once: a form on the page that says it doesn't carry it on, and undoing it says nothing of the kind.
    page = client.get(f"/folder/important?closed={tasks}").text
    assert "closed=" not in page
    undone = client.post(f"/inbox/demo-inv-10482-dup/done?undo=1&next=/folder/important%3Fclosed%3D{tasks}")
    assert undone.headers["location"] == "/folder/important?last=back"
    assert client.post("/inbox/demo-newsletter/done?next=/").headers["location"] == "/?closed=0", "it had no open task, and brings no bill"


def test_done_on_an_email_says_when_its_bill_leaves_bills_to_pay(client, loaded):
    """An unpaid bill went from the total and the message named only a task."""
    owed = lambda: client.get("/api/bills").json()["totals"]  # noqa: E731
    done = lambda id, said=True: client.post(f"/api/mail/{id}/done", json={"done": said}).json()["bills"]  # noqa: E731
    before = owed()
    assert "its bill goes off Bills to pay" in client.get("/inbox/demo-missing-att").text
    assert "its bill goes off Bills to pay" not in client.get("/inbox/demo-tax").text
    assert done("demo-missing-att") == 1 and owed() != before
    assert done("demo-missing-att", False) == 0 and owed() == before


@pytest.mark.parametrize("copy", ["demo-inv-10482", "demo-inv-10482-dup"])
def test_done_on_either_copy_of_a_bill_says_the_bill_is_off_bills_to_pay(client, copy):
    """The other copy isn't added up any more then, so the total goes down by the bill."""
    owed = lambda: client.get("/api/bills").json()["totals"]  # noqa: E731
    before = owed()
    assert "its bill goes off Bills to pay" in client.get(f"/inbox/{copy}").text
    assert client.post(f"/api/mail/{copy}/done", json={"done": True}).json()["bills"] == 1
    assert owed() != before


def test_done_on_a_bill_whose_other_copy_is_still_to_pay_says_nothing_of_it(client, loaded, settings):
    """The same number, amount and vendor from another address: that one is still added up."""
    from controller_inbox import bills

    kept = bills.board(loaded, settings, TODAY)
    row = next(bill for group in kept["groups"] for bill in group["bills"] if bill["id"] == "demo-inv-10482")
    mine = {**row, "counted": True, "_copy_of": None, "_from": "a.example", "_sha256": ""}
    other = {**mine, "id": "other", "counted": False, "_copy_of": (mine["id"], mine["key"]), "_from": "b.example"}
    assert bills._leaving(loaded, [mine, other]) == {}
    assert bills._leaving(loaded, [mine, {**other, "_from": "a.example"}]) == {mine["id"]: 1, "other": 1}


def test_undo_puts_an_email_back_where_done_took_it_from(client, loaded):
    # Put away until a day, then marked done from Bills to pay or its own page: Undo puts it away again.
    later.put_away(loaded, "demo-tax", "2026-09-28", TODAY)
    before = _statuses(loaded, "demo-tax")
    client.post("/inbox/demo-tax/done?next=/bills")
    assert loaded.later_day("demo-tax") == "" and set(_statuses(loaded, "demo-tax")) == {"done"}
    client.post("/inbox/demo-tax/done?undo=1&next=/bills")
    assert not loaded.is_done("demo-tax") and loaded.later_day("demo-tax") == "2026-09-28"
    assert _statuses(loaded, "demo-tax") == before
    # One that had come back says so on Today again, and one that was never put away isn't.
    loaded.set_later("demo-tax", "", back="2026-09-22")
    loaded.set_done("demo-tax", True)
    loaded.set_done("demo-tax", False)
    assert loaded.back_days()["demo-tax"] == "2026-09-22" and loaded.later_day("demo-tax") == ""
    loaded.set_done("demo-pbc", True)
    loaded.set_done("demo-pbc", False)
    assert loaded.later_day("demo-pbc") == "" and "demo-pbc" not in loaded.back_days()


def test_show_200_more_goes_on_from_the_last_row_shown(client, loaded):
    base = replace(loaded.get_email("demo-newsletter"), folder="important", attachments=[], actions=[])
    for i in range(230):
        loaded.upsert_email(replace(base, id=f"row-{i:03}", read_as=b"", subject=f"Row {i:03}", importance_score=99 - i // 3))
    page = client.get("/folder/important?notice=corrected").text
    last = re.findall(r'<tr [^>]*id="(mail-[^"]+)"', page)[-1]
    more = re.search(r'<a href="([^"]+)">Show 200 more', page).group(1)
    assert more == f"/folder/important?limit=400#{last}"
    assert f'id="{last}"' in client.get("/folder/important?limit=400").text


# One number for what needs you ------------------------------------------------------------------------------------


def test_done_and_put_away_mail_leaves_the_lists_of_what_came_in(loaded, settings, as_of_now):
    def digest():
        return build_digest(loaded, as_of=TODAY, generated_at=as_of_now, tz=settings.tz, save=False)

    before = digest()
    assert "demo-inv-10482" in [row["id"] for row in before["invoices_to_enter"]]
    loaded.set_done("demo-inv-10482", True)
    later.put_away(loaded, "demo-tax", "2026-09-28", TODAY)
    loaded.set_done("demo-newsletter", True)
    loaded.set_done("demo-bec-wire", True)  # held: it needs its phone check still, so it stays
    after = digest()
    kept = {name: [row["id"] for row in rows] for name, rows in after["new_mail"].items()}
    assert not {"demo-inv-10482", "demo-tax", "demo-newsletter"} & {id for ids in kept.values() for id in ids}
    assert "demo-bec-wire" in kept["important"]
    assert after["kpis"]["need_you"] == len(kept["important"]) == before["kpis"]["need_you"] - 2
    assert after["kpis"]["dealt_with"] == 3 and after["kpis"]["emails"] == before["kpis"]["emails"]
    assert "demo-inv-10482" not in [row["id"] for row in after["invoices_to_enter"]]
    saved = build_digest(loaded, as_of=TODAY, generated_at=as_of_now, tz=settings.tz)
    assert f"### Needs you ({after['kpis']['need_you']})" in saved["markdown"]


def test_the_category_under_the_subject_and_todays_count_follow_a_change(client, loaded):
    """The pages keep what they worked out until something changes: asked for before and after each change here."""
    under = lambda: re.search(r'data-email="demo-inv-10482".*?kind-under">([^<]*)', client.get("/inbox").text, re.S).group(1)  # noqa: E731
    left = lambda: re.search(r'<p class="headline">(\d+) left on today', client.get("/").text).group(1)  # noqa: E731
    assert (under(), left()) == ("AP invoice", "13")
    loaded.set_done("demo-inv-10482", True)
    assert left() == "12"
    loaded.set_done("demo-inv-10482", False)
    assert left() == "13"
    data = {"category": "purchase_order", "reason": "It is our own order, sent back to us"}
    assert client.post("/inbox/demo-inv-10482/correct", data=data, headers={"origin": "http://testserver"}).status_code == 303
    assert under() == "Purchase order"


def test_today_and_the_digest_say_one_number_of_emails_that_need_you(client, loaded):
    loaded.set_done("demo-inv-10482", True)
    client.post("/digest/rebuild")
    today, digest = client.get("/").text, client.get("/digest").text
    left = re.search(r'<p class="headline">(\d+) left on today', today).group(1)
    assert re.search(r"(\d+) need you, 1 done, ", today).group(1) == left, "all of them came in since the last day"
    headline = re.search(r'<p class="headline">(\d+) of \d+ emails', digest).group(1)
    assert re.search(r'Needs you <small class="muted">(\d+)</small>', digest).group(1) == headline and "1 done or put away" in digest
    for path, page in (("/", today), ("/digest", digest)):
        # The strip counts all mail, not only what came in since the last day: the menu's name and number for it.
        strip, menu = re.search(r'<a class="kpi-link" href="/folder/important"><span>(.+?)</span><b>(\d+)</b>', page).groups(), loaded.counts()["important"]
        assert strip == ("Important", str(menu)), path


def test_the_digest_says_when_it_was_written_and_what_to_do(client, loaded, settings):
    from controller_inbox.clock import clock_time

    client.post("/digest/rebuild")
    page = client.get("/digest").text
    at = datetime.fromisoformat(loaded.get_digest("2026-09-22")["generated_at"]).astimezone(settings.tz)
    assert f"Written at {clock_time(at)}." in page
    assert "What you have done since is still on it" in page
    build_digest(loaded, as_of=date(2026, 9, 21), generated_at=datetime(2026, 9, 21, 12, tzinfo=timezone.utc), tz=settings.tz)
    older = client.get("/digest?date=2026-09-21").text
    assert re.search(r"Written Sep 21\S*( 2026)? at \d{1,2}(:\d\d)?[ap]m\.", older) and "still on it" not in older


def test_today_doesnt_ask_for_what_is_running(client):
    assert "mark a task done and it drops off" in client.get("/").text
    end = threading.Event()
    assert client.app.state.job.start(lambda progress: (progress("reading", 1, 4, "An email"), end.wait(30)) and {})
    try:
        page = client.get("/").text
        assert "<b>Process new mail</b>" not in page and "brought up to date when this is done" in page
    finally:
        end.set()


# Find in this file --------------------------------------------------------------------------------------------------


# What is typed, and the lines it finds. The workspace's reader finds the same (test_classic_pages_browser.py).
LINES = [
    "Total 12,850.00 due", "Total 12850", "Total $12,850.75", "112,850.00", "INV-128501", "12.850,00 EUR",
    "net terms 30 days", "Terms: Net 30", "harbor | packaging", "-450.5", "450.50", "450.55", "c++ (beta)",
    "Müller & O’Brien – Zürich", "12\u00a0850,00 and 3½ ﬁles",
]
FINDS = [
    ("12850", True, [0, 1, 2, 4, 5, 14]),  # figures alone: also part of an invoice's number
    ("12,850", True, [0, 1, 2, 5, 14]),
    ("$12,850.00", True, [0, 1, 5, 14]),
    ("12850.00", True, [0, 1, 5, 14]),
    ("net 30", True, [7]),  # as typed, before every word of it
    ("days net", False, [6]),
    ("HARBOR  packaging", True, [8]),
    ("muller", True, [13]),  # without the accent, a curly quote or a long dash
    ("MÜLLER & O'Brien - zurich", True, [13]),
    ("(450.50)", True, [9, 10]),
    ("C++ (", True, [12]),
    ("part 3", True, [2]),  # a section's name
    ("3", True, [6, 7, 14]),  # but figures alone aren't its name
    ("remittance", True, []),
    ("no such words", False, []),
]
# What each marks in the lines it finds, as the lines have it.
MARKED = {"muller": ["Müller"], "MÜLLER & O'Brien - zurich": ["Müller & O’Brien – Zürich"], "days net": ["net", "days"]}


@pytest.mark.parametrize("typed, whole, hits", FINDS)
def test_find_in_a_file_finds_what_was_typed_and_nothing_else(typed, whole, hits):
    parts = [documents.Part(f"part {i}", line) for i, line in enumerate(LINES, start=1)]
    found = documents.find_in_parts(parts, typed)
    assert (found.whole, found.hits) == (whole, hits)
    assert all("".join(piece for piece, _ in found.pieces(line)) == line for line in LINES)
    if typed in MARKED:
        assert [piece for i in hits for piece, hit in found.pieces(LINES[i]) if hit] == MARKED[typed]


def test_nothing_typed_finds_nothing():
    assert documents.find_in_parts([documents.Part("part 1", "text")], "  ") is None


@pytest.mark.parametrize(
    "note",
    [
        documents.STOPPED, "[240 more rows not shown; ask for a range such as rows 1001–1200.]", "[More slides not shown.]",
        "[The workbook has 44 sheets; CloseDesk read the first 40.]", "[CloseDesk read the first 300 of 412 pages.]",
        documents._columns_left_out(61, 80), documents._columns_left_out(61, 80, workbook=False),
    ],
)
def test_a_file_not_read_to_its_end_says_so(note):
    assert documents.read_in_part(f"[page 1]\nInvoice\n{note}\n")
    assert not documents.read_in_part("[page 1]\nInvoice [see 3 more rows not shown]\n")


def _with_file(store, text, name="ledger.csv", id="demo-newsletter"):
    att = AttachmentRecord(id=f"{id}:{name}", email_id=id, filename=name, content_type="text/csv", size_bytes=2_000, extracted_text=text, sha256="b" * 64, document_type=DocumentType.OTHER, document_confidence=0.5)
    store.upsert_email(replace(store.get_email(id), attachments=[att]))


def test_the_file_page_counts_every_section_and_marks_what_it_found(client, loaded):
    pages = [f"[page {i}]\nLedger page {i}\n" + ("Harbor 12,850.00\n" if i % 2 else "Other 77.10\n") for i in range(1, 41)]
    _with_file(loaded, "\n".join(pages), name="ledger.pdf")
    page = _page(client, "/inbox/demo-newsletter/files/1?q=12850")
    assert "“12850” is in 20 of 40 sections, marked below." in page
    assert page.count(">12,850.00</mark>") == 20 and page.count('id="found"') == 1
    assert page.count('class="panel file-part hit"') == 20
    # A find, not a search by meaning: a word of what was typed isn't enough.
    assert "“12850 remittance” isn't in this file." in _page(client, "/inbox/demo-newsletter/files/1?q=12850+remittance")
    assert "No section has “12,850 harbor” as you typed it. 20 of 40 have all its words" in client.get("/inbox/demo-newsletter/files/1?q=12%2C850+harbor").text
    assert "wasn't read to its end" not in page
    # What is marked is what the file says, never markup of its own.
    _with_file(loaded, "[page 1]\n<b>Harbor</b> & co\n")
    assert '&lt;b&gt;<mark class="found" id="found">Harbor</mark>&lt;/b&gt; &amp; co' in _page(client, "/inbox/demo-newsletter/files/1?q=harbor")


def test_a_find_in_a_file_read_in_part_says_there_may_be_more(client, loaded):
    _with_file(loaded, f'[sheet "GL" A1:C4000]\nA1: Harbor\n[3000 more rows not shown; ask for a range such as rows 1001–1200.]\n{documents.STOPPED}')
    found = _page(client, "/inbox/demo-newsletter/files/1?q=harbor")
    assert "is in this file, marked below. This file wasn't read to its end" in found
    missed = _page(client, "/inbox/demo-newsletter/files/1?q=zenith")
    assert "isn't in the part of this file CloseDesk read. This file wasn't read to its end" in missed
    assert client.get("/api/mail/demo-newsletter/files/1").json()["in_part"] is True


# Plain words ----------------------------------------------------------------------------------------------------------


def test_a_held_email_isnt_said_to_wait_for_the_model(client, loaded):
    held = _page(client, "/inbox/demo-bec-wire")
    assert "Held as possible payment fraud, so the local model doesn't read it." in held
    assert "it reads this too" not in held and "needs model" not in held
    assert "it reads this too" in client.get("/inbox/demo-inv-10482").text
    row = re.search(r'<tr [^>]*id="mail-demo-bec-wire".*?</tr>', client.get("/folder/important").text, re.S).group(0)
    assert "Not read by the model yet" not in row
    # With no model that has read anything, no row says it waits for one.
    waiting = r'<tr [^>]*id="mail-demo-inv-10482".*?</tr>'
    assert "Not read by the model" not in client.get("/folder/important").text and "Script draft" not in client.get("/folder/important").text
    with loaded.connect() as conn:
        conn.execute("UPDATE emails SET model_status = 'bionic' WHERE id = 'demo-newsletter'")
    assert "Not read by the model yet" in re.search(waiting, client.get("/folder/important").text, re.S).group(0)
    assert "Not read by the model yet" not in re.search(r'<tr [^>]*id="mail-demo-bec-wire".*?</tr>', client.get("/folder/important").text, re.S).group(0)


def test_the_pills_say_the_cautions_in_words(client, loaded):
    """No code names as pills. "Asks You" and "Act By" go (the line under the subject says who waits); every caution stays."""
    with loaded.connect() as conn:
        conn.execute("""UPDATE emails SET flags = '["asks_you", "act_by", "call_first", "payment_caution", "pay_hold"]' WHERE id = 'demo-newsletter'""")
    row = re.search(r'<tr [^>]*id="mail-demo-newsletter".*?</tr>', client.get("/inbox").text, re.S).group(0)
    said = re.findall(r'<span class="flag [a-z_]+">([^<]+)</span>', row)
    assert said[:3] == ["Call first", "Check before paying", "Asked to hold payment"], said
    page = client.get("/inbox/demo-newsletter").text
    assert ">Check before paying</span>" in page and ">payment caution<" not in page


def test_a_file_with_no_readable_text_can_be_opened_unless_it_is_held(client, loaded):
    _with_file(loaded, "", name="scan.png")
    link = '/inbox/demo-newsletter/files/1">Open</a>'
    assert link in client.get("/inbox/demo-newsletter").text and link in client.get("/inbox/demo-newsletter/preview").text
    _with_file(loaded, "", name="scan.png", id="demo-bec-wire")
    for path in ("/inbox/demo-bec-wire", "/inbox/demo-bec-wire/preview"):
        assert "/inbox/demo-bec-wire/files/1" not in client.get(path).text


def test_the_chat_in_its_own_window_names_the_email_it_is_about(client, loaded):
    page = client.get("/chat/window?email=demo-tax").text
    assert 'data-email-id="demo-tax"' in page and "About <a href=\"/inbox/demo-tax\">" in page and "Summarize this email" in page
    for path in ("/chat/window", "/chat/window?email=gone"):
        page = client.get(path)
        assert page.status_code == 200 and "data-email-id" not in page.text and "chat-about" not in page.text


def test_a_narrow_window_names_the_figures_of_a_row(client, settings, loaded):
    services.write_digest(loaded, settings, TODAY, datetime(2026, 9, 22, 12, tzinfo=timezone.utc))
    row = client.get("/digests").text
    assert [m for m in re.findall(r'<td data-label="([^"]+)">\d', row)] == ["New mail", "Needed you", "Open tasks", "Overdue"]
    folder = client.get("/folder/important").text
    assert re.search(r'<td data-label="Files">[1-9]', folder) and re.search(r'<td data-label="Files" class="empty">0', folder)


def test_done_says_the_call_before_paying_is_still_to_make(client, loaded):
    """Marked done, an email says that its task goes with it. Its other one, the call to make before the money moves, stays
    open: that has to be said too, or it looks as if both were done."""
    wire = "demo-wire-legit"
    done = client.post(f"/inbox/{wire}/done?next=/folder/important")
    assert done.headers["location"] == "/folder/important?closed=1&call=1"
    assert "Marked done, with its open task. The call to make before paying stays in Tasks." in client.get(done.headers["location"]).text
    assert [action.status.value for action in loaded.get_email(wire).actions if action.source == "caution_rule"] == ["open"]
    client.post(f"/inbox/{wire}/done?undo=1&next=/")
    assert client.post(f"/api/mail/{wire}/done", json={"done": True}).json()["call"] is True
    assert client.post(f"/api/mail/{wire}/done", json={"done": False}).json()["call"] is False
    assert client.post("/api/mail/demo-newsletter/done", json={"done": True}).json()["call"] is False


# What is flagged comes first on Fraud check ---------------------------------------------------------------------


def test_fraud_check_shows_what_is_flagged_before_its_explanation_and_forms(client):
    page = client.get("/fraud").text
    flagged = page.index('id="flagged"')
    assert flagged < page.index('<p class="lede">') and flagged < page.index('class="trust-form"')


# Controls that say what they are --------------------------------------------------------------------------------


def test_classic_filters_and_done_buttons_have_names_of_their_own(client):
    for path in ("/inbox", "/folder/important"):
        page = client.get(path).text
        assert '<select name="importance" aria-label="Importance">' in page and '<select name="category" aria-label="Category">' in page
    for path in ("/actions", "/folder/important", "/inbox/demo-pbc"):
        buttons = re.findall(r'<button class="tiny"[^>]*>(?:Done|Mark done)</button>', client.get(path).text)
        buttons = [button for button in buttons if "Mark done" not in button]
        names = [re.search('aria-label="(Done — [^"]+)"', button) for button in buttons]
        assert all(names), (path, buttons)


def test_an_emails_page_has_one_mark_done_and_its_tasks_a_small_done(client):
    page = client.get("/inbox/demo-pbc").text
    assert page.count(">Mark done</button>") == 1
    assert re.search(r'<button class="tiny" type="submit" aria-label="Done — [^"]+">Done</button>', page)


def test_classic_search_hint_is_short_enough_to_read(client):
    assert 'placeholder="Search mail and files"' in client.get("/inbox").text


def test_processing_started_is_said_only_where_no_progress_bar_is(client):
    job = client.app.state.job
    over = threading.Event()
    assert job.start(lambda progress: over.wait(30) and {"ingested": 0})
    try:
        today = client.get("/?notice=processing").text
        assert 'class="job running"' in today and "Processing started" not in re.sub(r"<script.*?</script>|data-said=\"[^\"]*\"", "", today, flags=re.S)
        assert "Processing started" in client.get("/bills?notice=processing").text  # no bar on that page
    finally:
        over.set()


def test_how_cost_codes_are_matched_is_folded_inside_the_workbook_card(client):
    page = client.get("/coding").text
    card = page[page.index('<section class="coding-top'):page.index('class="toolbar coding-toolbar"')]
    assert card.count("<article") == 1 and "<details" in card and "<summary>How codes are matched</summary>" in card
    assert card.index("Nothing is final until you confirm it") < card.index("<details")  # in sight


def test_a_task_done_with_its_email_has_reopen_beside_it_on_the_emails_page_and_preview(client, loaded):
    """A second invoice found after an update is done with its email: the email's page showed it as done, with no button
    beside it to say it isn't."""
    email_id = "demo-inv-10482-dup"
    client.post(f"/inbox/{email_id}/done?next=/")
    task = next(action for action in loaded.get_email(email_id).actions if action.status.value == "done")
    for path in (f"/inbox/{email_id}", f"/inbox/{email_id}/preview"):
        assert f'action="/actions/{task.id}/reopen?next=' in _page(client, path), path
    client.post(f"/actions/{task.id}/reopen?next=/inbox/{email_id}")
    assert next(a for a in loaded.get_email(email_id).actions if a.id == task.id).status.value == "open"
