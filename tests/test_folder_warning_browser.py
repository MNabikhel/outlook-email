"""The warning that CloseDesk's folder is synced, on a network drive, or open on another computer: in the
workspace and on the classic pages it has room of its own, and covers nothing a person needs."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

pytest.importorskip("playwright")

from controller_inbox import appearance, shared_folder, web  # noqa: E402
from liveserver import chromium_path, serving  # noqa: E402

LONG = shared_folder.place_warning(
    "/home/sam/OneDrive - Northwind Traders Holdings/Accounts Department/CloseDesk", platform="linux", home="/home/sam", mounts=""
)
DATA = LONG.replace("CloseDesk's folder", "CloseDesk's data folder")

# Each control, brought into view by the scrolling a person can do, must be what is under the pointer. And what is
# cut off by a box that doesn't scroll can't be reached at all.
BLOCKED = """() => {
  const bad = [];
  const scrolls = (el) => /(auto|scroll)/.test(getComputedStyle(el).overflowY + getComputedStyle(el).overflowX);
  for (const el of document.querySelectorAll("a[href], button, input:not([type=hidden]), select, textarea, summary")) {
    if (!el.checkVisibility({ visibilityProperty: true, opacityProperty: true }) || el.matches(".skip, :disabled")) continue;
    for (let box = el.parentElement; box; box = box.parentElement) {
      if (!scrolls(box)) continue;
      const r = el.getBoundingClientRect(), b = box.getBoundingClientRect();
      if (r.bottom > b.bottom) box.scrollTop += r.bottom - b.bottom;
      if (r.top < b.top) box.scrollTop -= b.top - r.top;
      if (r.right > b.right) box.scrollLeft += r.right - b.right;
      if (r.left < b.left) box.scrollLeft -= b.left - r.left;
    }
    const root = document.scrollingElement;
    let r = el.getBoundingClientRect();
    if (r.bottom > innerHeight && getComputedStyle(document.body).overflowY !== "hidden") root.scrollTop += r.bottom - innerHeight + 4;
    r = el.getBoundingClientRect();
    if (r.width < 2 || r.height < 2 || r.right <= 0 || r.left >= innerWidth) continue;
    const hit = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
    const name = (el.getAttribute("aria-label") || el.textContent || el.name || el.tagName).trim().slice(0, 40);
    if (!hit) bad.push("out of reach: " + name);
    else if (hit.closest(".folder-warning") && !el.closest(".folder-warning")) bad.push("under the warning: " + name);
    else {
      for (let box = el.parentElement; box && box !== document.body; box = box.parentElement) {
        const s = getComputedStyle(box), b = box.getBoundingClientRect();
        if (s.overflowY === "hidden" && box.closest(".ws") && r.top + r.height / 2 > b.bottom) { bad.push("cut off: " + name); break; }
      }
    }
  }
  return bad;
}"""


@pytest.fixture(scope="module")
def browser():
    from playwright.sync_api import sync_playwright

    path = chromium_path()
    if not path:
        pytest.skip("no Chromium")
    with sync_playwright() as p:
        launched = p.chromium.launch(executable_path=path)
        yield launched
        launched.close()


@pytest.fixture()
def site(settings, loaded, monkeypatch):
    monkeypatch.setattr(shared_folder, "warnings", lambda _settings: [LONG, DATA])
    app = web.create_app(settings, loaded)
    with serving(app) as base:
        app.state.mark = SimpleNamespace(other="")
        yield SimpleNamespace(url=base, app=app, store=loaded)


@pytest.fixture()
def page(browser):
    context = browser.new_context()
    context.set_default_timeout(15000)
    errors: list[str] = []
    context.on("weberror", lambda error: errors.append(str(error.error)))
    yield context.new_page()
    assert errors == []
    context.close()


@pytest.mark.browser
@pytest.mark.parametrize("width,height", [(1280, 720), (390, 844), (360, 640)])
@pytest.mark.parametrize("size,scheme", [("normal", "light"), ("larger", "dark")])
def test_the_folder_warning_covers_nothing(site, page, width, height, size, scheme):
    appearance.save(site.store, text_size=size)
    site.app.state.mark = SimpleNamespace(other="ACCOUNTS-LAPTOP-07")
    page.emulate_media(color_scheme=scheme)
    page.set_viewport_size({"width": width, "height": height})
    found = {}
    for path in ("/app", "/app/all", "/app/mail/demo-inv-10482", "/app/settings", "/", "/settings"):
        page.goto(site.url + path)
        page.wait_for_load_state("networkidle")
        shown = page.locator(".folder-warning").first
        assert shown.is_visible() and "ACCOUNTS-LAPTOP-07" in page.locator("body").inner_text(), path
        if path.startswith("/app"):
            over = page.evaluate(
                "() => { const a = document.querySelector('.folder-warning').getBoundingClientRect(), b = document.querySelector('.ws').getBoundingClientRect();"
                " return [a.bottom - b.top, b.bottom - innerHeight, b.height / innerHeight]; }"
            )
            if over[0] > 1 or over[1] > 1 or over[2] < 0.5:
                found[path + " room"] = over
        if bad := page.evaluate(BLOCKED):
            found[path] = bad[:6]
        page.screenshot(path=f"/tmp/claude-0/s/701467965623/scratchpad/pages-work/{width}-{size}{path.replace('/', '_')}.png")
    assert not found


@pytest.mark.browser
def test_another_computer_is_said_on_a_workspace_left_open(site, page):
    page.set_viewport_size({"width": 1280, "height": 720})
    page.goto(site.url + "/app/all")
    page.wait_for_selector("#list .item")
    site.app.state.mark = SimpleNamespace(other="ACCOUNTS-LAPTOP-07")
    page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")  # looks again at once, as on coming back
    page.wait_for_selector(".folder-warning >> text=ACCOUNTS-LAPTOP-07", timeout=20000)
    site.app.state.mark = SimpleNamespace(other="")
    page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
    page.wait_for_function("() => !document.body.innerText.includes('ACCOUNTS-LAPTOP-07')", timeout=20000)


@pytest.mark.browser
def test_the_folder_warning_is_left_off_paper(site, page):
    page.set_viewport_size({"width": 1280, "height": 720})
    page.goto(site.url + "/app/digest")
    page.wait_for_load_state("networkidle")
    page.emulate_media(media="print")
    said = page.evaluate("() => [getComputedStyle(document.body).display, getComputedStyle(document.querySelector('.folder-warning')).display]")
    assert said == ["block", "none"]
