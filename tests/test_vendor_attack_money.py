"""Money and identity on the vendor page: what it says must be so."""

from __future__ import annotations

import pytest

from controller_inbox import bills, services, statements, vendors
from test_vendor_page import page
from test_vendors import TODAY, mail, ours  # noqa: F401 (a fixture)

PAPER = "INVOICE\nInvoice number: {}\nTotal due: ${}\nDue date: 10/05/2026"
STATEMENT = ("STATEMENT OF ACCOUNT\n\nDate        Invoice    Amount\n09/01/2026  SE-2201    1,200.00\n09/05/2026  SE-2202    4,900.00\n"
             "09/06/2026  SE-2203    100.00\nTotal due   6,200.00\n")


def statement(store, settings):
    return mail(store, settings, "ST-1", subject="Statement of account", body="Our statement is attached.", paper=STATEMENT)


def test_what_you_said_you_have_is_not_said_to_agree_with_the_mail(store, ours):  # noqa: F811
    mail(store, ours, "SE-2201", days=60, paper=PAPER.format("SE-2201", "1,200.00"))
    mail(store, ours, "SE-2202", days=30, paper=PAPER.format("SE-2202", "4,900.00"))
    last = statement(store, ours)
    statements.have(store, ours, last, "SE-2203", True, TODAY)
    found = page(store, ours)["statement"]
    assert "2 agree with the bills in your mail" in found["text"]
    assert "1 you said you have: SE-2203." in found["facts"]


def test_an_invoice_they_sent_too_is_not_said_to_be_only_from_someone_else(store, ours):  # noqa: F811
    mail(store, ours, "SE-2201", days=60, sender="ar@summitelectrlc.com", paper=PAPER.format("SE-2201", "1,200.00"))
    mail(store, ours, "SE-2201", days=30, paper=PAPER.format("SE-2201", "1,200.00"))
    statement(store, ours)
    found = page(store, ours)["statement"]
    assert "1 agrees with the bills in your mail" in found["text"]
    assert not any("isn't from them" in fact for fact in found["facts"])


def test_a_persons_name_is_not_a_second_company_on_the_bills(store, ours):  # noqa: F811
    mail(store, ours, "SE-2201")
    mail(store, ours, "SE-2202", "50.00", sender="jo@summitelectric.com", name="Jo Diaz")
    assert page(store, ours)["two_names"] == ""


def test_two_companies_at_one_address_still_add_up_with_a_persons_bill(store, ours):  # noqa: F811
    mail(store, ours, "SE-2201")
    mail(store, ours, "SE-2202", "50.00", name="Pine Crest Supply Inc")
    mail(store, ours, "SE-2203", "7.00", name="Jo Diaz")
    said = page(store, ours)["two_names"]
    assert said.startswith("2 names on these bills: ") and "Jo Diaz" not in said
    assert said.endswith(", and $7.00 on bills with no company name.")


def test_bills_on_hold_with_no_amount_read_are_said(store, ours):  # noqa: F811
    one = mail(store, ours, "SE-2201")
    two = mail(store, ours, "SE-2202", body="Invoice number: SE-2202\nDue date: 10/05/2026")
    for email in (one, two):
        services.mark_paying(store, ours, email.id, bills.of_one(store, ours, email, TODAY)[0]["key"], "hold", TODAY, who="Dana Reyes", reason="Not inspected")
    assert page(store, ours)["owed"]["more"] == ["$1,200.00 on hold in 2 bills, not in this sum. No amount was read on 1 of them."]


@pytest.mark.parametrize("name, sender", [("Billings Electric", "messages@bill.com"), ("Sage Landscaping", "a@sage.com"), ("Stripes Painting", "a@stripe.com")])
def test_a_vendor_whose_name_begins_like_the_billing_service_is_still_one(name, sender):
    assert vendors.of_address(sender, name) == f"{sender.split('@')[1]}~{vendors.plain(name)}"


@pytest.mark.parametrize("name, sender", [("Bill.com", "messages@bill.com"), ("Intuit E-Commerce Service", "a@intuit.com"), ("QuickBooks Payments", "a@intuit.com"),
                                          ("PayPal", "a@paypal.com"), ("Melio Payments", "a@melio.com"), ("Zoho Invoice", "a@zohoinvoice.com"), ("Sage Intacct", "a@sage.com")])
def test_a_billing_services_own_name_is_still_nobody(name, sender):
    assert vendors.of_address(sender, name) == ""
