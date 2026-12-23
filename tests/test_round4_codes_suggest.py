"""Cost codes suggested for bills: the job as a bill writes it, and one description kept for several jobs."""

from __future__ import annotations

import pytest

from controller_inbox import cost_codes
from test_cost_codes import JOBS, SUB, _codes_of, _coded_on, _invoice, _write_codes


@pytest.mark.parametrize("names", ["Job #: 24-118", "Job#: 24-118", "Project #: 24-118", "Job: #24-118", "Job Ref: 24-118"])
def test_the_job_is_read_however_the_bill_writes_its_number_sign(settings, store, names):
    coding = _coded_on(settings, store, "Job 23-092", names)
    assert _codes_of(coding["codes"]) == ["24118.03300.100"]
