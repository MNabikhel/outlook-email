"""On the classic Bills to pay, an amount stays in its own column: also a million, and one with a currency's code."""

from __future__ import annotations

import pytest

from controller_inbox import web
from liveserver import serving
from test_other_currencies import TODAY, _mailbox

OVER = "[...document.querySelectorAll('table.bills td.num')].filter((cell) => cell.scrollWidth > cell.clientWidth + 1).map((cell) => cell.textContent.trim())"


@pytest.mark.parametrize("width", [1024, 1366])
def test_an_amount_never_runs_over_the_next_column(page, settings, store, monkeypatch, width):
    from controller_inbox import services

    monkeypatch.setattr(services, "board_day", lambda *_args, **_more: TODAY)
    _mailbox(store, settings, [("Elm", "KWD 1,250.500"), ("Fir", "$1,234,567.89")])
    page.set_viewport_size({"width": width, "height": 800})
    with serving(web.create_app(settings, store)) as site:
        page.goto(f"{site}/bills")
        assert "1,250.500" in page.locator("table.bills").first.inner_text()
        assert page.evaluate(OVER) == []
