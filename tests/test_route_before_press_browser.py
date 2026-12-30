"""The tests' own browser tab: what a test says is to happen to a page's questions is so from the next press on."""

from __future__ import annotations

import pytest

pytestmark = pytest.mark.browser


def test_a_press_right_after_a_route_is_set_doesnt_get_past_it(page, site):
    """Set while the page is busy, a route was missed by the press after it about every other time: the question
    reached CloseDesk, and the test was never told of it. A press on a busy computer looked lost for that reason."""
    page.goto(site)
    page.evaluate(
        "() => { const button = document.createElement('button');"
        "button.onclick = () => fetch('/api/day').then(() => (window.said = 'answered'), () => (window.said = 'refused'));"
        "document.body.append(button); button.focus(); }"
    )
    said = []
    for _ in range(30):
        page.evaluate(
            "() => { window.said = '';"
            "for (let i = 0; i < 10; i++) setTimeout(() => { const until = performance.now() + 5; while (performance.now() < until); }, i); }"
        )
        page.route("**/*", lambda route: route.abort("connectionrefused"))
        page.keyboard.press("Enter")
        page.wait_for_function("() => window.said")
        said.append(page.evaluate("window.said"))
        page.unroute("**/*")
    assert said == ["refused"] * 30
