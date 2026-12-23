"""A hold on a bill follows it to the invoice that replaces it, and stays with the vendor it was said of (all mail made up)."""

from __future__ import annotations

import pytest
from test_pay_word import MARCUS, _bill, _file, _mail, _page

from controller_inbox import services

VENDOR = ("Harbor Supply", "ar@harborsupply.example")


def _replacement(store, settings, number, says, *, sender=VENDOR, days=1.0, amount="480.00"):
    return _mail(store, settings, "new", f"Invoice {number}", f"{says}\nInvoice number: {number}\nAmount due: ${amount}\nDue date: December 28, 2026", sender=sender, days=days)


def _held(store, settings, number="HS-4042"):
    _bill(store, settings, number, "500.00", sender=VENDOR)
    _mail(store, settings, "stop", "Payment", f"Please hold payment on {number} until they fix the delivery.", sender=MARCUS, days=4)


@pytest.mark.parametrize("cancelled", [True, False])
@pytest.mark.parametrize("number", ["HS-4042-R", "HS-4042R", "HS-4042A", "HS-4042", "HS-4107"])
def test_the_invoice_that_replaces_a_held_one_is_on_hold(store, settings, number, cancelled):
    _held(store, settings)
    if cancelled:
        _mail(store, settings, "void", "Invoice HS-4042", "Invoice HS-4042 has been cancelled.", sender=VENDOR, days=2)
    _replacement(store, settings, number, "This invoice replaces HS-4042.")
    found, _rows = _page(store, settings)
    new = next(bill for group in found["groups"] for bill in group["bills"] if bill["id"] == "new")
    assert new["hold"] and new["group"] == "hold" and found["totals"] == []
    line = new["hold"]["line"]
    assert "Marcus Webb" in line and "hold payment on HS-4042" in line
    assert ("holds this one too" in line) == (number != "HS-4042")  # the same number is named outright


@pytest.mark.parametrize(
    "number, says, sender",
    [
        ("HS-4107", "Thank you for your order.", VENDOR),  # another invoice of theirs
        ("HS-4042-R", "Retainage held on the job.", VENDOR),  # nothing says it takes the other's place
        ("HS-4107", "This invoice replaces HS-4099.", VENDOR),  # takes another's place
        ("HS-4107", "If you need a corrected copy that replaces HS-4042, tell us.", VENDOR),
        ("HS-4107", "This invoice replaces HS-40421.", VENDOR),
        ("HS-4042-R", "This invoice replaces HS-4042.", ("Cedar Paving", "ar@cedarpaving.example")),  # not their number to replace
    ],
)
def test_a_look_alike_of_a_replacement_is_not_held(store, settings, number, says, sender):
    _held(store, settings)
    _replacement(store, settings, number, says, sender=sender)
    found, _rows = _page(store, settings)
    new = next(bill for group in found["groups"] for bill in group["bills"] if bill["id"] == "new")
    assert not new["hold"] and found["totals"] == ["$480.00"]


def test_lifting_the_hold_frees_the_replacement(store, settings):
    _held(store, settings)
    _replacement(store, settings, "HS-4042-R", "This invoice replaces HS-4042.")
    _mail(store, settings, "over", "Payment", "The hold on HS-4042 is over.", sender=MARCUS, days=0.5)
    found, _rows = _page(store, settings)
    assert found["on_hold"]["count"] == 0 and found["totals"] == ["$480.00"]


PINE = ("Pine Office", "billing@pineoffice.example")


@pytest.mark.parametrize("says", ["invoice PO-4007", "invoice no. PO-4007", "invoice #PO-4007", "Pine Office invoice PO4007", "inv PO-4007"])
def test_an_invoice_number_that_starts_po_is_held_when_called_an_invoice(store, settings, says):
    _bill(store, settings, "PO-4007", "210.00", sender=PINE)
    _mail(store, settings, "stop", "Payment", f"Please hold payment on {says}.", sender=MARCUS, days=2)
    found, rows = _page(store, settings)
    assert rows["PO-4007"]["hold"] and found["totals"] == [] and found["asks"] == []


@pytest.mark.parametrize("says", ["PO 4007", "PO-4007", "the invoice for PO-4007", "the invoice on PO 4007"])
def test_a_purchase_order_is_not_taken_for_that_invoice(store, settings, says):
    """A real purchase order's number stays no invoice's: the bill that is named like it isn't picked out by it."""
    _bill(store, settings, "PO-4007", "210.00", sender=PINE)
    _bill(store, settings, "CP-88", "95.00", sender=("Cedar Paving", "ar@cedarpaving.example"), name="cedar")
    _mail(store, settings, "stop", "Payment", f"Please hold payment on {says}.", sender=MARCUS, days=2)
    found, rows = _page(store, settings)
    assert not rows["PO-4007"]["hold"] and not rows["CP-88"]["hold"] and len(found["asks"]) == 1


def test_a_purchase_order_hold_still_goes_on_the_bill_it_is_written_under(store, settings):
    _mail(store, settings, "bill", "Invoice CP-9001", "Invoice number: CP-9001\nPO number: PO-4007\nAmount due: $95.00", sender=("Cedar Paving", "ar@cedarpaving.example"), days=5)
    _bill(store, settings, "PO-4007", "210.00", sender=PINE)
    _mail(store, settings, "stop", "RE: Invoice CP-9001", "Please hold payment on PO-4007.", sender=MARCUS, days=2, answers="bill")
    _found, rows = _page(store, settings)
    assert rows["CP-9001"]["hold"] and not rows["PO-4007"]["hold"]
