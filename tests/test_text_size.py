"""Settings → Appearance → Text size: kept for both views, on <html> as a page is sent, and every size of text follows it."""

import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from controller_inbox import appearance, web
from controller_inbox.web import create_app

PAGE = {"X-CloseDesk": "1"}
SAME = {"origin": "http://testserver"}
STATIC = Path(web.__file__).parent / "static"


@pytest.fixture
def client(loaded, settings):
    return TestClient(create_app(settings, loaded))


def html(client, path):
    return re.search(r"<html[^>]*>", client.get(path).text)[0]


def test_the_text_size_is_kept_and_both_views_are_sent_with_it(client, loaded):
    assert "data-text-size" not in html(client, "/app") and "data-text-size" not in html(client, "/")
    reply = client.post("/api/settings/text-size", json={"size": "larger"}, headers=PAGE).json()
    assert reply["appearance"]["text_size"] == "larger" and reply["message"] == web.NOTICES["text-size"]
    for path in ("/app", "/", "/settings", "/bills"):
        assert 'data-text-size="larger"' in html(client, path), path
    assert client.post("/settings/text-size", data={"size": "large"}, headers=SAME, follow_redirects=False).headers["location"] == "/settings?notice=text-size#text-size"
    assert client.get("/api/state", headers=PAGE).json()["appearance"]["text_size"] == "large"
    assert re.search(r'value="large"[^>]*checked', client.get("/settings").text)
    client.post("/api/settings/text-size", json={"size": "normal"}, headers=PAGE)
    assert appearance.current(loaded) == {"colors": "standard", "importance_words": False}


@pytest.mark.parametrize("size", ["huge", "", None])
def test_a_size_there_is_none_of_is_refused(client, loaded, size):
    assert client.post("/api/settings/text-size", json={"size": size}, headers=PAGE).status_code == 400
    loaded.set_state("text_size", "enormous")
    assert "text_size" not in appearance.current(loaded)


# Drawn as the file is, not as CloseDesk's own words: a workbook, a Word page, a slide, a thumbnail; and marks that are no text.
PICTURED = re.compile(r"\.(xl|doc|slide|file-thumb|text-file|pvw)[-\s{]|::before|::after|\.brand-mark")


@pytest.mark.parametrize("sheet", ["ui/app.css", "app.css"])
def test_every_size_of_text_follows_the_choice_and_none_is_under_12(sheet):
    css = re.sub(r"/\*.*?\*/", "", (STATIC / sheet).read_text(encoding="utf-8"), flags=re.S)
    css = css.split("@media print")[0]
    fixed, small = [], []
    for selector, rules in re.findall(r"([^{}]+)\{([^{}]*)\}", css):
        if PICTURED.search(selector + " "):
            continue
        for said in re.findall(r"\bfont(?:-size)?:[^;]*", rules):
            fixed += [f"{selector.strip()}: {said}" for one in re.findall(r"(?<!calc\()\b(?<![\d.])\d[\d.]*px", said) if one != "0px"]
            small += [f"{selector.strip()}: {said}" for one in re.findall(r"calc\(([\d.]+)px \* var\(--size\)\)", said) if float(one) < 12]
    assert not fixed, "Write it as calc(13px * var(--size)), so that Settings → Text size makes it larger: " + "; ".join(fixed)
    assert not small, "; ".join(small)


def test_the_settings_have_the_mail_first_and_what_is_seldom_needed_last(client):
    script = (STATIC / "ui" / "settings.js").read_text(encoding="utf-8")
    groups = script[script.index("const GROUPS = ["):script.index("];\n", script.index("const GROUPS = ["))]
    assert re.findall(r'^  \["([a-z]+)", "', groups, flags=re.M) == ["mail", "calendar", "model", "look", "safety", "more"]
    named = [part for parts in re.findall(r'^  \["[a-z]+", "[^"]+", \[(.*)\]\],$', groups, flags=re.M) for part in re.findall(r'\["([a-z-]+)", "', parts)]
    assert named[:2] == ["outlook", "mail-in"] and set(named[-7:]) >= {"search", "vision", "context"}
    built = script[script.index("const BUILDERS = {"):script.index("  };", script.index("const BUILDERS = {"))]
    assert re.findall(r'^    "?([a-z-]+)"?[:,]', built, flags=re.M) == named  # drawn in the order of the side list
    page = client.get("/settings").text
    # Here the two mail cards are stacked, the easier way in (Sync inbox) on top.
    order = [page.index(f"<h3>{title}") for title in ("Sync inbox", "Getting mail in", "Text size", "Colors", "Local model")]
    assert order == sorted(order)
