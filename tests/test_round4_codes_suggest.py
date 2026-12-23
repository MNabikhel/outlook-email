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
