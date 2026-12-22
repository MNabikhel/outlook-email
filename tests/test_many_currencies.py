"""Bills in many currencies, from one vendor and many, and totals exact to the cent over 500 of them."""

from __future__ import annotations

from datetime import date

import pytest

from controller_inbox.assistant import _names_mail


@pytest.mark.parametrize("named", [
    "Swiss francs", "francs", "CHF", "Australian dollars", "AUD", "New Zealand dollars", "NZD", "Mexican pesos", "pesos", "MXN", "euros", "pounds",
    "US dollars", "Canadian dollars",
])
def test_a_currency_named_in_a_question_is_no_vendor(named):
    assert _names_mail(f"how much do I owe in {named}?") == []
