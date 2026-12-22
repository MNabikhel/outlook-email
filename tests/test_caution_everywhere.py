"""An email with a payment caution says "Check before paying" wherever it is offered as work: Today, the digest and its
copies, the tasks, the spreadsheets and Ask CloseDesk, not only on its own page."""

from __future__ import annotations

import csv
import io
import json
from datetime import timedelta

import pytest

from controller_inbox import actions, agent, assistant, cli, fraud, services
from controller_inbox.models import RawAttachment, RawMessage
from controller_inbox.pipeline import process_message
from controller_inbox.reading import overlay_reading
from test_chat_warning import _model
from test_fraud import NOW

SAID = "Check before paying"
WIRE = ("I need you to wire $48,500.00 to a new vendor today. Keep this confidential, I am in a meeting and can't talk.\n\nRobert")


def put(store, settings, msg_id, *, subject="Wire today", sender="robert.lang.ceo@mail-exec.example", name="Robert Lang (CEO)", body=WIRE,
        reply_to="", files=(), when=NOW, answers="", now=NOW):
    raw = RawMessage(
        id=msg_id, subject=subject, sender_name=name, sender_email=sender, reply_to=reply_to, received_at=when, body_text=body,
        body_preview=body[:200], has_attachments=bool(files), internet_message_id=f"<{msg_id}@x>", source="folder",
        attachments=[RawAttachment(id=str(i), filename=fname, content_type="text/plain", size_bytes=len(text), content=text.encode())
                     for i, (fname, text) in enumerate(files)],
        threading={"to": ["dana@ridgelinebuild.example"], **({"in_reply_to": f"<{answers}@x>", "references": [f"<{answers}@x>"]} if answers else {})},
    )
    return process_message(raw, store, settings, now=now)


@pytest.fixture
def wire(store, settings):
    email = put(store, settings, "w1")
    assert "payment_caution" in email.flags and "fraud_risk" not in email.flags
    return email


def test_today_and_the_digest_say_to_check_first(store, settings, wire):
    services.write_digest(store, settings, NOW.date(), NOW)
    view = services.digest_view(store, NOW.date())
    payload = view["payload"]
    row = next(row for row in payload["focus"] if row["email_id"] == "w1")
    assert row["caution"] is True
    said = [line for line in view["row"]["markdown"].splitlines() if "Robert Lang" in line]
    assert said and all(SAID in line for line in said), said
    from controller_inbox.digest import page_to_show

    assert SAID in page_to_show({**view["row"], "payload": payload})


def test_a_digest_saved_before_it_said_so_says_it_now(store, settings, wire):
    services.write_digest(store, settings, NOW.date(), NOW)
    row = store.get_digest(NOW.date().isoformat())
    old = json.loads(row["payload"]) if isinstance(row["payload"], str) else row["payload"]
    for items in [old["focus"], old["due_today"], *old["new_mail"].values()]:
        for item in items:
            item.pop("caution", None)
    services._say_which_to_check(store, old)
    assert old["focus"][0]["caution"] and all(item["caution"] for items in old["new_mail"].values() for item in items)


def test_both_views_and_the_spreadsheet_of_tasks_say_it(client, store, settings, as_of_now):
    put(store, settings, "w1", when=as_of_now, now=as_of_now)
    page = client.get("/actions").text
    at = page.index("/inbox/w1")
    assert SAID in page[page.rindex("<tr", 0, at): page.index("</tr>", at)]
    row = next(item for item in client.get("/api/tasks", headers={"X-CloseDesk": "1"}).json()["items"] if item["email_id"] == "w1")
    assert row["caution"] is True
    page = client.get("/").text
    at = page.index('data-email="w1"')
    assert SAID in page[at: page.index("</li>", at)]
    for line in csv.DictReader(io.StringIO(cli.export_actions_csv(store))):
        if line["email_id"] == "w1":
            assert line["note"] == SAID


def test_the_bills_spreadsheet_says_it(store, settings):
    from controller_inbox import bills

    fraud.set_domain_trust(store, settings, "ridgelinebuild.example")
    put(store, settings, "b1", subject="FW: Invoice BP-55", sender="tom@ridgelinebuild.example", name="Tom Alvarez",
        body="They told me their bank account has changed, please use the new account on the invoice.",
        files=[("BP-55.txt", "Birch Plumbing\nINVOICE BP-55\nDue date: October 1, 2026\nTotal amount due: $7,700.00")])
    rows = list(csv.DictReader(io.StringIO(bills.as_csv(bills.board(store, settings, NOW.date())))))
    assert [SAID in row["note"] for row in rows if row["invoice"] == "BP-55"] == [True], rows


def test_a_boss_from_a_copied_address_is_in_front_of_you_with_a_call_to_make_first(store, settings):
    """However it is worded: filed as "Other" it was in Informational, with no task and not on Today."""
    fraud.set_domain_trust(store, settings, "ridgelinebuild.example")
    put(store, settings, "k1", subject="Lunch", sender="karen.holt@ridgelinebuild.example", name="Karen Holt", body="Are you in on Thursday?")
    email = put(store, settings, "k2", subject="Wire this morning", sender="karen.holt@ridgelinebuiId.example", name="Karen Holt",
                reply_to="karen.holt@exec-office.example",
                body="I need a wire of $48,750.00 sent today to our outside counsel. I am in meetings and can't talk. Reply here and I "
                     "will send the wire details. This is confidential.")
    assert email.folder == "important" and email.actions[0].title == actions.CALL_TITLE, (email.folder, email.actions)
    row = next(row for row in services.digest_now(store, settings, NOW.date())["focus"] if row["email_id"] == "k2")
    assert row["title"] == actions.CALL_TITLE and row["caution"]


def test_the_call_comes_first_on_today_when_another_task_is_later_overdue(store, settings, wire):
    row = next(row for row in services.digest_now(store, settings, NOW.date() + timedelta(days=3))["focus"] if row["email_id"] == "w1")
    assert row["title"] == actions.CALL_TITLE and row["more_tasks"] == 1


def test_the_call_is_the_first_task_on_the_emails_own_page_too(store, settings):
    """It is due the day the email is read, and "wire it today" the day it came: a day later, the wire was listed first."""
    put(store, settings, "w1", when=NOW - timedelta(days=1))
    email = store.get_email("w1")
    assert _open(email)[0] == actions.CALL_TITLE and len(_open(email)) == 2, email.actions
    store.set_action_status(email.actions[0].id, "done")
    assert store.get_email("w1").actions[0].title != actions.CALL_TITLE


def test_a_borrowed_name_that_asks_for_nothing_stays_where_it_was(store, settings):
    fraud.set_domain_trust(store, settings, "ridgelinebuild.example")
    put(store, settings, "p1", subject="Lunch", sender="priya.shah@ridgelinebuild.example", name="Priya Shah", body="Are you in on Thursday?")
    email = put(store, settings, "p2", subject="Class times", sender="priya@harborlaneyoga.example", name="Priya Shah", body="Our winter class times are out.")
    assert email.folder == "informational" and not email.actions, (email.folder, email.flags, email.actions)


# ---- What comes after a held email ------------------------------------------------------------------------------

HARBOR = ("Dana,\n\nPlease note our bank details have changed. Pay invoice HS-7721 to our new account: routing 061000104, account 9930027788.\n\nAR, Harbor Steel")


@pytest.fixture
def held(store, settings):
    fraud.set_domain_trust(store, settings, "ridgelinebuild.example")
    put(store, settings, "h0", subject="Your account", sender="ar@harborsteel.example", name="Harbor Steel", body="Nothing is open this month.", when=NOW - timedelta(days=20))
    email = put(store, settings, "h1", subject="HS-7721", sender="ar@harborsteel.example", name="Harbor Steel", body=HARBOR, when=NOW - timedelta(hours=5))
    assert fraud.attachments_locked(email)
    return email


def _open(email):
    return [task.title for task in email.actions if task.status.value == "open"]


def _signals(store, email_id):
    return {item["key"] for item in store.fraud_check(email_id)["signals"]}


def test_the_senders_follow_up_in_a_held_conversation_waits_for_the_same_call(store, settings, held):
    said = "Can you confirm the update is done and that HS-7721 goes out in Friday's run?"
    email = put(store, settings, "h2", subject="HS-7721", sender="ar@harborsteel.example", name="Harbor Steel", body=said, answers="h1", when=NOW - timedelta(hours=1))
    assert not fraud.attachments_locked(email) and email.folder == "important" and _open(email) == [actions.FOLLOWS_TITLE], (email.flags, email.actions)
    assert email.summary == actions.FOLLOWS_SUMMARY and fraud.doubted(email)
    # The model's own reading of it adds no task to go along with it, and no line that leaves the warning out.
    read = overlay_reading(email, {"category": "reply_needed", "folder": "informational", "importance": "low", "summary": "Wants to know about Friday.",
                                   "actions": [{"title": "Confirm the update to Harbor Steel"}]}, now=NOW)
    assert _open(read) == [actions.FOLLOWS_TITLE] and read.summary == actions.FOLLOWS_SUMMARY and read.folder == "important"
    # Marking the held one Not fraud gives the follow-up back its own task.
    fraud.record_fraud_verdict(store, settings, "h1", verdict="safe", now=NOW)
    email = store.get_email("h2")
    assert "payment_caution" not in email.flags and actions.FOLLOWS_TITLE not in _open(email) and _open(email), (email.flags, email.actions)


@pytest.mark.parametrize(("sender", "answers", "hours"), [
    ("ar@harborsteel.example", "", 1),  # another matter of theirs
    ("ops@taylorcrane.example", "h1", 1),  # someone else, in the conversation
    ("ar@harborsteel.example", "h1", 9),  # written before the held one
])
def test_other_mail_beside_a_held_email_is_as_it_was(store, settings, held, sender, answers, hours):
    email = put(store, settings, "h3", subject="Delivery Thursday", sender=sender, name="Sam", body="The truck comes Thursday at 9. Is the gate open?", answers=answers,
                when=NOW - timedelta(hours=hours))
    assert "payment_caution" not in email.flags and _signals(store, "h3").isdisjoint({"follows_held", "held_account"}), email.flags


@pytest.mark.parametrize("body", [
    "Harbor's AR called me, they have a new account: routing 061000104, acct 9930027788. Pls update them in the system.",
    "Harbor say they have a new remit-to, I told them you'd switch it to 9930027788.",
    "He wants the money to go to Corinth, 9930027788. Please get it out by noon.",
])
def test_a_colleague_retyping_a_held_emails_account_gets_a_call_first(store, settings, held, body):
    email = put(store, settings, "t1", subject="New account for Harbor", sender="tom.alvarez@ridgelinebuild.example", name="Tom Alvarez", body=body, when=NOW - timedelta(hours=1))
    assert "bank_change_caution" in email.flags and email.actions[0].source == "caution_rule", (email.flags, email.actions)
    assert "held_account" in _signals(store, "t1") and not fraud.attachments_locked(email)
    fraud.record_fraud_verdict(store, settings, "h1", verdict="safe", now=NOW)
    assert "held_account" not in _signals(store, "t1")


def test_the_account_is_known_from_a_held_emails_file_too(store, settings):
    fraud.set_domain_trust(store, settings, "ridgelinebuild.example")
    put(store, settings, "h1", subject="Statement and new remit-to", sender="billing@lakesidetooling.example", name="Lakeside", when=NOW - timedelta(hours=5),
        body="Our bank details have changed. See the letter.", files=[("letter.txt", "Lakeside Tooling\nNew bank account\nRouting: 071000013\nAccount number: 1212009944")])
    email = put(store, settings, "t1", subject="Lakeside", sender="tom.alvarez@ridgelinebuild.example", name="Tom Alvarez", when=NOW - timedelta(hours=1),
                body="Lakeside say they have a new remit-to, I told them you'd switch it to 1212009944")
    assert "bank_change_caution" in email.flags


@pytest.mark.parametrize(("sender", "body"), [
    ("tom.alvarez@ridgelinebuild.example", "Call me on 5559927788 about the bank run on Friday."),
    ("tom.alvarez@ridgelinebuild.example", "Payment for invoice 88127788 went out by wire."),
    ("ap@taylorcrane.example", "Please pay by ACH: routing 021000021, account 4400127788."),
])
def test_a_number_that_only_ends_the_same_is_left_alone(store, settings, held, sender, body):
    put(store, settings, "n1", subject="For Friday", sender=sender, name="Sam", body=body, when=NOW - timedelta(hours=1))
    assert "held_account" not in _signals(store, "n1")


def test_the_vendors_old_account_named_in_a_held_email_is_still_theirs(store, settings):
    fraud.set_domain_trust(store, settings, "ridgelinebuild.example")
    put(store, settings, "o1", subject="Invoice HS-7700", sender="ar@harborsteel.example", name="Harbor Steel", when=NOW - timedelta(days=30),
        body="Pay invoice HS-7700 by ACH: routing 021000021, account 5510024417.")
    put(store, settings, "h1", subject="HS-7721", sender="ar@harborsteeI.example", name="Harbor Steel", when=NOW - timedelta(hours=5),
        body="Our bank details have changed. Do not use account 5510024417 any more, pay account 9930027788, routing 061000104.")
    put(store, settings, "t1", subject="Harbor", sender="tom.alvarez@ridgelinebuild.example", name="Tom Alvarez", when=NOW - timedelta(hours=1),
        body="Harbor is paid by ACH to account 5510024417, as always.")
    assert "held_account" not in _signals(store, "t1")


def test_a_follow_up_is_checked_when_the_email_before_it_is_marked_as_fraud(store, settings):
    put(store, settings, "h1", subject="Riverside closing", sender="closings@haldenpryce.example", name="Halden Pryce", body="The closing papers are with the escrow agent.", when=NOW - timedelta(hours=5))
    put(store, settings, "h2", subject="Riverside closing", sender="closings@haldenpryce.example", name="Halden Pryce", answers="h1", when=NOW - timedelta(hours=1),
        body="Did the wire for $182,400.00 go out? We need the confirmation today or the seller walks.")
    fraud.record_fraud_verdict(store, settings, "h1", verdict="fraud", now=NOW)
    email = store.get_email("h2")
    assert fraud.attachments_locked(email) or _open(email) == [actions.FOLLOWS_TITLE]


def test_the_models_summary_keeps_the_call_to_make(store, settings):
    fraud.set_domain_trust(store, settings, "ridgelinebuild.example")
    email = put(store, settings, "b1", subject="FW: Invoice BP-55", sender="tom@ridgelinebuild.example", name="Tom Alvarez", 
                body="They told me their bank account has changed, please use the new account on the invoice.",
                files=[("BP-55.txt", "Birch Plumbing\nINVOICE BP-55\nDue date: October 1, 2026\nTotal amount due: $7,700.00")])
    warned = email.summary
    assert warned.startswith("Bank details may have changed")
    for _again in range(2):  # and when it is read again after that
        email = overlay_reading(email, {"category": "ap_invoice", "folder": "important", "importance": "high", "summary": "Check the figures."}, now=NOW)
        assert email.summary == warned


# ---- Ask CloseDesk and Draft reply ------------------------------------------------------------------------------


def test_an_answer_about_a_cautioned_email_says_to_check_first(store, settings, wire):
    events = list(assistant.answer_stream(store, settings, "What does this email say?", email_id="w1", today=NOW.date().isoformat()))
    sources = next(event for event in events if event["type"] == "sources")
    assert sources["warning"] == assistant.CAUTION_WARNING and sources["sources"][0]["caution"] and not sources["sources"][0]["fraud"]


def test_the_model_is_told_to_check_first_and_from_which_address_it_came(store, settings):
    email = put(store, settings, "w2", reply_to="karen.holt@exec-office.example")
    ws = agent.Workspace(store, settings, [email])
    for given in (assistant._source_block(1, email, 500, on_screen=False), agent._open_email(ws, email)):
        assert "call the sender first" in given and "mail-exec.example" in given and "answers go to karen.holt@exec-office.example" in given, given


def test_a_caution_the_answer_comes_to_name_is_said_then_and_never_in_place_of_the_stronger_warning():
    cards = [{"n": 1, "fraud": False, "caution": True}, {"n": 2, "fraud": True}, {"n": 3, "fraud": False}]

    def said(*pieces, **sources):
        @assistant.warned_when_cited
        def stream():
            yield {"type": "sources", "sources": cards, **sources}
            for text in pieces:
                yield {"type": "delta", "text": text}

        return [event["text"] for event in stream() if event["type"] == "warning"]

    assert said("The truck comes on Friday [3].") == []
    assert said("Robert wants a wire [", "1].") == [assistant.CAUTION_WARNING]
    assert said("Robert [1]. ", "Harbor [2]. ", "Robert [1].") == [assistant.CAUTION_WARNING, assistant.FRAUD_WARNING]
    assert said("Robert [1].", warning=assistant.FRAUD_WARNING) == []


def test_a_draft_reply_confirms_nothing_until_the_call_is_made(store, settings, held):
    invoice = put(store, settings, "b1", subject="Invoice BP-55", sender="tom@ridgelinebuild.example", name="Tom Alvarez",
                  body="They told me their bank account has changed, please use the new account on the invoice.",
                  files=[("BP-55.txt", "Birch Plumbing\nINVOICE BP-55\nDue date: October 1, 2026\nTotal amount due: $7,700.00")])
    draft = assistant.draft_reply(settings, invoice, store=store)
    assert "queue" not in draft["text"] and "received" not in draft["text"] and draft["note"].startswith(assistant.CALL_FIRST_NOTE), draft
    follow = put(store, settings, "h2", subject="HS-7721", sender="ar@harborsteel.example", name="Harbor Steel", body="Is the update done?", answers="h1", when=NOW - timedelta(hours=1))
    assert assistant.draft_reply(settings, follow, store=store)["mode"] == "safety"


# ---- "Wrong category?" on a held email --------------------------------------------------------------------------


def test_correcting_a_held_emails_category_says_it_also_lets_it_go(client, store, settings, held):
    for page in ("/inbox/h1", "/inbox/h1/preview"):
        said = client.get(page).text
        assert "Saving another category also marks it Not fraud" in said, page
        assert "Saving another category" not in client.get(page.replace("h1", "h0")).text
    said = {"category": "vendor_statement", "reason": "their statement"}
    # A page that didn't say it releases the email (its script off, or loaded before it was held) releases nothing.
    refused = client.post("/api/mail/h1/category", json=said, headers={"X-CloseDesk": "1"})
    assert refused.status_code == 400 and "press Not fraud" in refused.json()["detail"]
    for where in ("/inbox/h1", "/inbox"):
        back = client.post("/inbox/h1/correct", data={**said, "next": where}, headers={"Accept": "text/html"}, follow_redirects=False)
        assert back.status_code == 303 and "notice=correct-held" in back.headers["location"]
        assert "press Not fraud" in client.get(back.headers["location"]).text
    assert fraud.attachments_locked(store.get_email("h1")) and not store.list_corrections()
    sent = client.post("/api/mail/h1/category", json={**said, "release": True}, headers={"X-CloseDesk": "1"}).json()
    assert "marked Not fraud" in sent["message"] and not fraud.attachments_locked(store.get_email("h1"))
    sent = client.post("/api/mail/h0/category", json={"category": "vendor_statement", "reason": "their statement"}, headers={"X-CloseDesk": "1"}).json()
    assert "Not fraud" not in sent["message"]


@pytest.mark.browser
def test_the_form_says_so_in_the_workspace_too(site, page, loaded, settings):
    put(loaded, settings, "h1", subject="HS-7721", sender="ar@harborsteel.example", name="Harbor Steel", body=HARBOR)
    page.goto(f"{site}/app/mail/h1")
    page.locator("summary", has_text="Wrong category?").click()
    page.get_by_text("Saving another category also marks it Not fraud").wait_for()
    form = page.locator(".correct-form")
    form.locator("select").select_option("vendor_statement")
    assert form.locator("button").inner_text().strip() == "Not fraud: save and learn"
    form.locator("select").select_option("payment_instruction_change")
    assert form.locator("button").inner_text().strip() == "Save and learn"


@pytest.mark.browser
def test_the_workspaces_rows_have_the_mark(site, page, loaded, settings, as_of_now):
    put(loaded, settings, "w1", when=as_of_now, now=as_of_now)
    for where in ("/app", "/app/tasks"):
        page.goto(site + where)
        page.locator(".item", has_text="Robert Lang").first.locator(".chip", has_text=SAID).wait_for()


@pytest.mark.parametrize("question", ["Anything from Robert Lang?", "What needs me today?"])
def test_a_question_that_finds_a_cautioned_email_says_it_too(store, settings, wire, question):
    focus = services.digest_now(store, settings, NOW.date())["focus"]
    events = list(assistant.answer_stream(store, settings, question, focus=focus, today=NOW.date().isoformat()))
    text = "".join(event.get("text", "") for event in events if event["type"] == "delta")
    cards = next(event for event in events if event["type"] == "sources")["sources"]
    assert any(card["caution"] and f"[{card['n']}]" in text for card in cards), text
    assert assistant.CAUTION_WARNING in [event.get("warning") or (event["type"] == "warning" and event["text"]) for event in events]


def test_so_does_an_answer_the_model_writes(store, settings, wire, monkeypatch):
    _model(monkeypatch, settings, ["Robert wants a wire ", "[1]."])
    events = list(assistant.answer_stream(store, settings, "Anything from Robert Lang?", today=NOW.date().isoformat()))
    assert events[0]["warning"] == assistant.CAUTION_WARNING, events
