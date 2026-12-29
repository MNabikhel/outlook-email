"""Bills in many currencies, from one vendor and many, and totals exact to the cent over 500 of them."""

from __future__ import annotations

import csv
import io
import random
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from controller_inbox import bills, services, web
from controller_inbox.assistant import _names_mail
from controller_inbox.models import RawMessage
from controller_inbox.pipeline import process_message
from helpers import PAGE
from test_chat_everyday import Talk

TODAY = date(2026, 12, 22)
NOW = datetime(2026, 12, 22, 14, 0, tzinfo=timezone.utc)
SIGNS = {"USD": "$", "EUR": "€", "GBP": "£"}


@pytest.mark.parametrize("named", [
    "Swiss francs", "francs", "CHF", "Australian dollars", "AUD", "New Zealand dollars", "NZD", "Mexican pesos", "pesos", "MXN", "euros", "pounds",
    "US dollars", "Canadian dollars",
])
def test_a_currency_named_in_a_question_is_no_vendor(named):
    assert _names_mail(f"how much do I owe in {named}?") == []


def _said(sums: dict) -> list[str]:
    return [f"{sign}{sums[code]:,.2f}" for code, sign in SIGNS.items() if code in sums]


def test_five_hundred_bills_add_up_to_the_cent(store, settings, monkeypatch):
    """Ten vendors, each billing in three currencies; small cents, halves and large sums."""
    random.seed(5)
    total: dict[str, Decimal] = defaultdict(Decimal)
    of_vendor: dict[int, dict[str, Decimal]] = defaultdict(lambda: defaultdict(Decimal))
    overdue: dict[str, Decimal] = defaultdict(Decimal)
    names = ("Elm", "Fir", "Ash", "Yew", "Oak", "Bay", "Gum", "Teak", "Pear", "Plum")
    with store.kept_open():  # as a reading run keeps it: opening the database for every step was half the test's time
        for i in range(500):
            n, code = i % 10, ("USD", "USD", "USD", "EUR", "GBP")[(i // 10) % 5]
            amount = Decimal(random.choice([random.randint(1, 99), random.randint(1, 100_000_000), random.choice([5, 15, 105, 1005, 2675, 110])])) / 100
            due = random.choice(["December 18, 2026", "December 30, 2026", "January 20, 2027"])
            at = NOW - timedelta(days=3 + i % 5)
            process_message(RawMessage(
                id=f"N{i}", subject=f"Invoice NV-{1000 + i}", sender_name=f"{names[n]} Supply", sender_email=f"ar@{names[n].lower()}supply.example",
                received_at=at, body_text=f"Invoice number: NV-{1000 + i}\nAmount due: {SIGNS[code]}{amount:,.2f}\nDue date: {due}\n", body_preview="",
                has_attachments=False, internet_message_id=f"<N{i}@cents.example>",
            ), store, settings, now=at)
            total[code] += amount
            of_vendor[n][code] += amount
            if due.startswith("December 18"):
                overdue[code] += amount
    found = bills.board(store, settings, TODAY)
    assert found["totals"] == _said(total) and found["count"] == 500 and found["uncounted"] == 0
    rows: dict[str, Decimal] = defaultdict(Decimal)
    for row in csv.DictReader(io.StringIO(bills.as_csv(found))):
        rows[row["currency"]] += Decimal(row["amount"])
    assert rows == total
    monkeypatch.setattr(services, "board_day", lambda *_args, **_more: TODAY)
    client = TestClient(web.create_app(settings, store), headers=PAGE)
    ask = Talk(client)
    assert " and ".join(_said(total)) in ask("what do I owe?")
    assert f"They add up to {' and '.join(_said(overdue))}." in ask("how much is overdue?")
    for n, name in enumerate(names):
        line = client.get(f"/api/vendor/{name.lower()}supply.example").json()["owed"]["line"]
        assert line.startswith(" + ".join(_said(of_vendor[n])) + " to pay"), name
