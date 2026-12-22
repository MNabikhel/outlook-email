"""Odd addresses and keys on the vendor page: every link to it opens that vendor and no other, in both views."""

from __future__ import annotations

import re
from urllib.parse import quote, unquote, urljoin, urlsplit

import pytest
from fastapi.testclient import TestClient

from controller_inbox import vendors, web
from helpers import PAGE
from liveserver import serving
from test_vendor_page import SUMMIT
from test_vendor_views import _today  # noqa: F401 - the day the tests are on
from test_vendors import mail, ours  # noqa: F401 (a fixture)

# Addresses that mail can have, with what an address bar reads as something else.
ODD = ["a/./b@gmail.com", "a#b@gmail.com", "a?b@gmail.com", 'a\\b"c@gmail.com']


def client_of(store, ours):  # noqa: F811
    return TestClient(web.create_app(ours, store), headers=PAGE)


def test_a_classic_link_is_not_shortened_by_the_browser_into_another_vendors(store, ours):  # noqa: F811
    mail(store, ours, "AB-1", sender="a/./b@gmail.com", name="Dot Stroke")
    client = client_of(store, ours)
    for address in ("/bills", "/inbox"):
        hrefs = re.findall(r'href="(/vendor/[^"]*)"', client.get(address).text)
        assert hrefs, address
        for href in hrefs:
            opened = urlsplit(urljoin("http://here/bills", href)).path  # as a browser reads it
            assert unquote(opened) == "/vendor/a/./b@gmail.com", href


@pytest.mark.parametrize("sender", ODD)
def test_the_classic_pages_link_to_the_workspace_opens_the_same_vendor(store, ours, sender):  # noqa: F811
    mail(store, ours, "AB-1", sender=sender, name="Odd One")
    page = client_of(store, ours).get(f"/vendor/{quote(sender, safe='@')}")
    assert page.status_code == 200
    links = re.findall(r'href="/app/vendor/([^"]*)"', page.text)
    assert links and {unquote(link) for link in links} == {sender}


def test_a_wavy_line_in_an_address_is_not_read_as_a_billing_service(store, ours):  # noqa: F811
    mail(store, ours, "PT-1", sender="pat~tiling@gmail.com", name="Pat")
    found = client_of(store, ours).get("/api/vendor/pat~tiling@gmail.com").json()
    assert found["where"] == "pat~tiling@gmail.com"
    assert vendors.where("intuit.com~oakworks") == "sent through intuit.com"


def test_a_stroke_typed_after_the_address_opens_in_both_views(store, ours):  # noqa: F811
    mail(store, ours, "SE-1")
    client = client_of(store, ours)
    assert client.get(f"/vendor/{SUMMIT}/").status_code == 200
    assert client.get(f"/api/vendor/{SUMMIT}/").json()["key"] == SUMMIT


@pytest.mark.browser
def test_esc_on_an_email_opened_from_the_page_goes_back_to_it(store, ours, page):  # noqa: F811
    mail(store, ours, "SE-1", days=3)
    mail(store, ours, "SE-2", days=2)
    with serving(web.create_app(ours, store)) as base:
        page.goto(f"{base}/app/bills")
        page.click("[role=option]:has-text('SE-1')")
        page.wait_for_selector(".rd-subject")
        page.keyboard.press("v")
        page.wait_for_url("**/app/vendor/**")
        vendor = page.url
        page.click(".vendor .vd-bill a:has-text('SE-2')")
        page.wait_for_url("**/app/mail/**")
        page.wait_for_selector("article.rd:not(.vendor) .rd-subject")
        page.keyboard.press("Escape")
        page.wait_for_url(vendor, timeout=5000)
