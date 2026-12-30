"""A short window (a 1366x768 laptop at 200% zoom is 683x384): what is held stays in sight, and the list has most of the room."""

import pytest

pytestmark = pytest.mark.browser

LAPTOP_AT_200 = {"width": 683, "height": 384}

# Whether a point in the middle of the part is that part: on the window, and not under anything.
SEEN = """el => {
  const r = el.getBoundingClientRect(), at = document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2);
  return r.width >= 12 && r.height >= 12 && r.bottom <= innerHeight && !!at && (el === at || el.contains(at) || at.contains(el) && at.matches('.rail-item'));
}"""


@pytest.mark.parametrize("size", ["", "larger"])
@pytest.mark.parametrize("path", ["/app", "/app/settings"])
def test_the_held_count_is_seen_without_scrolling_the_side_bar(site, page, path, size):
    page.set_viewport_size(LAPTOP_AT_200)
    page.goto(f"{site}{path}")
    page.evaluate("size => size && document.documentElement.setAttribute('data-text-size', size)", size)
    page.wait_for_function("() => (document.querySelector('.rail-count[data-count=fraud]') || {}).textContent === '1'")
    count = page.locator(".rail-count[data-count=fraud]")
    assert count.evaluate(SEEN), "the red count, on the side bar as it opens"
    assert count.evaluate("el => parseFloat(getComputedStyle(el).fontSize)") >= 10, "a number, not a dot alone"
    # And wherever the side bar is scrolled to.
    page.evaluate("() => { const nav = document.querySelector('#rail-nav'); nav.scrollTop = nav.scrollHeight; }")
    assert count.evaluate(SEEN)


def test_todays_list_has_most_of_a_short_window(site, page):
    page.set_viewport_size(LAPTOP_AT_200)
    page.goto(f"{site}/app")
    page.wait_for_selector("#list .items .item")
    top = page.locator("#list .list-body").bounding_box()["y"]
    assert top <= 384 * 0.4, f"the bar and the list's head take {top:.0f} of 384 pixels"
    for part in ("#list h1", "#list .list-sub p", "#list .list-search", "#list .fchip.on"):
        assert page.locator(part).first.is_visible(), part
