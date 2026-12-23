"""An invoice corrected twice ("CP-5521-R-R", "CP-5521-R2"): only the newest is owed (all mail made up)."""

from __future__ import annotations

import pytest
from test_same_bill import _bills, client, read  # noqa: F401  (client is a fixture)


def _again(store, settings, name, number, before, amount, hours):
    body = f"This invoice replaces {before}.\nInvoice number: {number}\nAmount due: ${amount}\nDue date: October 15, 2026\n"
    return read(store, settings, name, number=number, amount=amount, hours=hours, body=body)


@pytest.mark.parametrize("first_new,second_new", [("CP-5521-R", "CP-5521-R-R"), ("CP-5521-R", "CP-5521-R2"), ("CP-5521A", "CP-5521B")])
@pytest.mark.parametrize("names_the_one_before", [True, False])
def test_only_the_newest_correction_is_added_up(store, settings, first_new, second_new, names_the_one_before):
    read(store, settings, "a")
    _again(store, settings, "b", first_new, "CP-5521", "950.00", 5)
    third = _again(store, settings, "c", second_new, first_new if names_the_one_before else "CP-5521", "875.00", 9)
    found, rows = _bills(store, settings)
    assert found["totals"] == ["$875.00"]
    assert rows[third]["counted"] and rows[third]["invoice"] == second_new


def test_the_newest_marked_done_brings_none_back(store, settings, client):  # noqa: F811
    read(store, settings, "a")
    _again(store, settings, "b", "CP-5521-R", "CP-5521", "950.00", 5)
    third = _again(store, settings, "c", "CP-5521-R-R", "CP-5521-R", "875.00", 9)
    client.post(f"/api/mail/{third}/done", json={"done": True})
    assert _bills(store, settings)[0]["totals"] == []
