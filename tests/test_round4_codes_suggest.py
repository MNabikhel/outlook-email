"""Cost codes suggested for bills: the job as a bill writes it, and one description kept for several jobs."""

from __future__ import annotations

import pytest

from controller_inbox import cost_codes
from test_cost_codes import JOBS, SUB, _codes_of, _coded_on, _invoice, _write_codes


@pytest.mark.parametrize("names", ["Job #: 24-118", "Job#: 24-118", "Project #: 24-118", "Job: #24-118", "Job Ref: 24-118"])
def test_the_job_is_read_however_the_bill_writes_its_number_sign(settings, store, names):
    coding = _coded_on(settings, store, "Job 23-092", names)
    assert _codes_of(coding["codes"]) == ["24118.03300.100"]


def test_a_description_kept_for_several_jobs_is_offered_and_none_chosen(settings, store):
    # "Electrical" is in the workbook once for every job: a bill naming no job got the first one, as if it were sure.
    _write_codes(settings, JOBS)
    store.upsert_email(_invoice("s", text=SUB + "Electrical rough-in"))
    cost_codes.refresh(store, settings)
    coding = store.cost_coding("s")
    assert coding["codes"] == [] and coding["status"] == "unmatched"
    assert _codes_of(coding["others"]) == ["23092.03300.100", "24118.03300.100", "24119.02600.100"]


def test_the_job_named_still_picks_among_the_same_descriptions(settings, store):
    _write_codes(settings, JOBS)
    store.upsert_email(_invoice("s", text=SUB + "Job 24-118\nElectrical rough-in"))
    cost_codes.refresh(store, settings)
    assert _codes_of(store.cost_coding("s")["codes"]) == ["24118.03300.100"]


@pytest.mark.parametrize("names", ["Job/PO: 24-118", "Job: Riverside 24-118", "Job: Riverside Apartments - 24-118", "Job Name: Riverside, 24-118"])
def test_the_job_is_read_past_a_po_label_or_the_job_name(settings, store, names):
    coding = _coded_on(settings, store, "Job 23-092", names)
    assert _codes_of(coding["codes"]) == ["24118.03300.100"]


@pytest.mark.parametrize("text", ["Job: 2 days labour", "Job: call 555-0100", "Job: see invoice 24-118", "Job: replaced pump 12/04/2026", "Great job everyone, 24-118 units"])
def test_a_number_further_along_a_job_line_is_not_taken_for_the_job(text):
    assert cost_codes.jobs_on(_invoice("s", body=text)) == set()


def test_one_code_typed_twice_as_a_number_and_as_text_is_still_chosen(settings, store):
    # Excel drops the last zero of a number cell, so the same account reads as two codes.
    _write_codes(settings, [("Freight and delivery", "1100.6420.10")], numbers=(("Legal fees", 1100.725),))
    second = cost_codes.workbook_path(settings).with_name("Old codes.xlsx")
    cost_codes.workbook_path(settings).rename(second)
    _write_codes(settings, [("Legal fees", "1100.7250")])
    store.upsert_email(_invoice("s", text="Legal fees for September"))
    cost_codes.refresh(store, settings)
    assert len(store.cost_coding("s")["codes"]) == 1
