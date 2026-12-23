"""What the local model answers may never take a bill's task off the list, show what it made up, or stop the run."""

from __future__ import annotations

import pytest

from controller_inbox.local_llm import Reply, _find_reading, parse_json_object



@pytest.mark.parametrize(
    "answer",
    ['{"category": "ap_invoice", "summary": ' + "9" * 5000 + "}", '{"category": "a", "x": ' + "[" * 100_000 + "]" * 100_000 + "}"],
    ids=["a number without end", "brackets without end"],
)
def test_an_answer_that_cannot_be_read_is_only_unusable(answer):
    assert _find_reading(Reply(content=answer)) is None
    parse_json_object(answer)  # nothing is raised: the run goes on to the next email
