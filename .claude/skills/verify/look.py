"""Opens CloseDesk on its sample mailbox, as a person would, and looks at its pages in a real browser.

    python .claude/skills/verify/look.py [--shots FOLDER] [--dark] [--large] [--only WORD]

A new folder is made for the sample mail each time, and thrown away after: nothing of a person's own mail or settings is
read or written, no model is asked, and a page that asks the internet for something is stopped. It says what is wrong (a
page that doesn't open or has nothing on it, an error in its script, something cut off at the side, a request to the
internet) and ends with 1 when anything is. ``--shots`` keeps a picture of each page, from top to bottom.
"""

from __future__ import annotations

import argparse
import os
import re
import sys
import tempfile
from pathlib import Path
from urllib.parse import quote, urlsplit

ROOT = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "tests")]

CLASSIC = ("/", "/inbox", "/folder/important", "/later", "/actions", "/attachments", "/bills", "/month-end", "/coding", "/fraud", "/digest",
           "/digests", "/settings", "/chat/window")
WORKSPACE = ("/app", "/app/all", "/app/folder/important", "/app/tasks", "/app/later", "/app/bills", "/app/pay-run", "/app/month-end", "/app/fraud", "/app/coding",
             "/app/digest", "/app/calendar", "/app/settings", "/app/setup")
SIZES = {"desktop": (1440, 900), "small": (900, 700)}

# The page itself, or a part of it that scrolls up and down, with something in it cut off at the side. (The classic
# pages' wide tables, .table-wrap, scroll sideways in a box of their own.)
CUT_OFF = """() => [document.documentElement, ...document.querySelectorAll('body *')].flatMap(part => {
  const style = getComputedStyle(part), over = part.scrollWidth - part.clientWidth;
  const pane = part === document.documentElement || part.matches('main, .shell')
    || (/auto|scroll/.test(style.overflowY) && part.clientHeight > innerHeight / 2 && !part.matches('.table-wrap'));
  return pane && part.clientWidth && over > 1 ? [`${part.tagName.toLowerCase()}.${part.className} is cut off by ${over} pixels`] : [];
})"""

# How much there is to read beside the side bar and the top bar (the chat window has neither).
WORDS = """() => {
  const parts = [...document.querySelectorAll('main, #list')];
  return (parts.length ? parts : [document.body]).filter(part => part.checkVisibility()).map(part => part.innerText.trim()).join('').length;
}"""


def look(shots: Path | None, dark: bool, large: bool, only: str) -> list[str]:
    from playwright.sync_api import sync_playwright

    from controller_inbox import appearance
    from controller_inbox.config import load_settings
    from controller_inbox.fraud import attachments_locked, domain_of
    from controller_inbox.pipeline import ingest_demo
    from controller_inbox.store import Store
    from controller_inbox.web import create_app
    from liveserver import chromium_path, serving

    settings = load_settings()
    store = Store(settings.db_path)
    ingest_demo(store, settings)
    if large:
        appearance.save(store, text_size="larger")  # as Settings does
    emails = store.list_emails(limit=500)
    held = next(email for email in emails if attachments_locked(email))
    bill = next(email for email in emails if email.has_attachments and not attachments_locked(email))
    vendor = quote(domain_of(bill.sender_email))
    pages = [*CLASSIC, f"/inbox/{bill.id}", f"/inbox/{held.id}", f"/inbox/{bill.id}/files/1", f"/vendor/{vendor}",
             *WORKSPACE, f"/app/mail/{bill.id}", f"/app/mail/{held.id}", f"/app/mail/{bill.id}/file/1", f"/app/vendor/{vendor}"]
    pages = [path for path in pages if only in path]
    if not pages:
        return [f"no page has {only!r} in its address: nothing was checked"]
    wrong: list[str] = []
    with serving(create_app(settings, store)) as base, sync_playwright() as p:
        browser = p.chromium.launch(executable_path=chromium_path())
        for size, (width, height) in SIZES.items():
            context = browser.new_context(viewport={"width": width, "height": height},
                                          color_scheme="dark" if dark else "light")
            here = [""]
            context.on("weberror", lambda error: wrong.append(f"{here[0]}: error in the page: {error.error}"))
            context.on("console", lambda said: said.type == "error" and wrong.append(f"{here[0]}: {said.text}"))

            def outside(route):
                wrong.append(f"{here[0]}: asks the internet for {route.request.url}")
                route.abort()

            context.route(lambda url: url.startswith(("http", "ws")) and not url.startswith(base), outside)
            page = context.new_page()
            for path in pages:
                here[0] = f"{path} ({size})"
                answer = page.goto(base + path, wait_until="networkidle")
                if not answer or not answer.ok:
                    wrong.append(f"{here[0]}: didn't open ({answer and answer.status})")
                wrong += [f"{here[0]}: {said}" for said in page.evaluate(CUT_OFF)]
                if urlsplit(page.url).path != path:
                    wrong.append(f"{here[0]}: went to {page.url} instead")
                if page.evaluate(WORDS) < 40:
                    wrong.append(f"{here[0]}: nothing on the page")
                if shots:
                    name = re.sub(r"[^a-z0-9]+", "-", path.lower()).strip("-") or "today"
                    page.set_viewport_size({"width": width, "height": 2400})  # the lists scroll inside the page
                    page.screenshot(path=shots / f"{size}{'-dark' * dark}{'-large' * large}-{name}.png")
                    page.set_viewport_size({"width": width, "height": height})
            context.close()
        browser.close()
    print(f"{len(pages)} pages, each at {len(SIZES)} window sizes.")
    return wrong


def main() -> int:
    parser = argparse.ArgumentParser(description="Open every CloseDesk page on the sample mailbox and say what is wrong.")
    parser.add_argument("--shots", default="", help="Keep a picture of each page in this folder.")
    parser.add_argument("--dark", action="store_true", help="The dark colours (the workspace; the classic pages are light).")
    parser.add_argument("--large", action="store_true", help="The largest text size.")
    parser.add_argument("--only", default="", help="Only the pages whose address has this in it.")
    args = parser.parse_args()
    shots = Path(args.shots).resolve() if args.shots else None
    if shots:
        shots.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="closedesk-look-", ignore_cleanup_errors=True) as folder:
        for name in [name for name in os.environ if name.upper().startswith("CONTROLLER_INBOX_")]:
            del os.environ[name]
        os.environ |= {"CONTROLLER_INBOX_DATA_DIR": f"{folder}/data", "CONTROLLER_INBOX_INBOX_DIR": f"{folder}/inbox/incoming",
                       "CONTROLLER_INBOX_LLM": "false", "CONTROLLER_INBOX_UPDATE_CHECK": "false"}
        os.chdir(folder)
        wrong = look(shots, args.dark, args.large, args.only)
    print("\n".join(dict.fromkeys(wrong)) or "All opened, with nothing wrong.")
    return 1 if wrong else 0


if __name__ == "__main__":
    raise SystemExit(main())
