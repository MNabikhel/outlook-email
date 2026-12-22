"""Words for someone with no local model, and words that are still true tomorrow."""

from datetime import date

from controller_inbox.models import FILED, ActionItem, Importance, plain_reasons, plain_summary


def test_mail_with_an_open_task_is_not_filed_for_reference(loaded):
    """A Reference email with an open task said "Filed for reference, not an overnight task." right above it."""
    email = loaded.get_email("demo-newsletter")
    email.folder, email.summary, email.actions = "reference", f"Bank statement · $10.00. {FILED}", []
    loaded.upsert_email(email)
    assert loaded.get_email(email.id).summary == f"Bank statement · $10.00. {FILED}"
    email = loaded.get_email(email.id)
    email.actions = [ActionItem(id="t1", email_id=email.id, title="Tie it out", detail="", due_date=None, priority=Importance.MEDIUM, source="rule")]
    loaded.upsert_email(email)
    assert loaded.get_email(email.id).summary == "Bank statement · $10.00."
    loaded.set_action_status("t1", "done")
    assert loaded.get_email(email.id).summary == f"Bank statement · $10.00. {FILED}"


def test_words_kept_by_an_older_closedesk():
    assert plain_summary("Payroll. Filed for reference, not an overnight task.", False) == "Payroll. Filed for reference."
    assert plain_reasons(["Due in 1 day(s)", "Month-end is in 3 day(s)", "Due today"]) == ["Due soon when it was read", "Close to month-end", "Due today"]


def test_why_it_was_flagged_names_the_day_it_is_due():
    """ "Due in 1 day(s)" was kept with the email, and still said so the next day."""
    from controller_inbox.classify import score_importance
    from controller_inbox.models import DocumentType, ExtractedFields

    fields = ExtractedFields(due_dates=["2026-09-23"])
    reasons = score_importance(category=DocumentType.AP_INVOICE, flags=[], fields=fields, outlook_importance="normal", sender="", as_of=date(2026, 9, 22),
                               high_amount=1000.0, vip_senders=[], subject="Invoice", body="")[2]
    assert "Due Sep 23, 2026" in reasons and not any("day(s)" in reason for reason in reasons), reasons


def test_a_run_without_the_model_says_so_only_to_someone_who_uses_one(loaded, settings):
    from fastapi.testclient import TestClient

    from controller_inbox.web import create_app

    client = TestClient(create_app(settings, loaded))
    job = client.app.state.job
    assert job.start(lambda progress: {"ingested": 1, "already_read": 0, "model": "", "read_by_bionic": 0})
    while job.snapshot()["state"] == "running":
        pass
    assert "No local model was running" not in client.get("/").text
    email = loaded.get_email("demo-newsletter")
    email.model_status = "bionic"
    loaded.upsert_email(email)
    assert "No local model was running, so your mail was sorted without it." in client.get("/").text
