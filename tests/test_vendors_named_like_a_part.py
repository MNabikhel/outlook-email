"""A stop or an OK for a vendor whose name has a word for a part of a bill in it: "Cobalt Freight" isn't the freight."""

import pytest

from controller_inbox import pay_sentences
from test_pay_word import _bill, _mail, _states

VENDORS = [("Cobalt Freight", "CF-9001"), ("Valley Fuel", "VF-2210"), ("Pacific Shipping", "PS-5512"), ("Harbor Materials", "HM-3318"), ("Keystone Labor", "KL-4410")]


@pytest.mark.parametrize(("vendor", "number"), VENDORS)
@pytest.mark.parametrize(
    "words",
    ["Please do not pay {vendor} invoice {number}.", "Please hold {vendor} invoice {number}.", "Do not pay {vendor} until I say so.", "please dont pay {lower} invoice {number}", "PLEASE HOLD {upper} INVOICE {number}"],
)
def test_a_stop_holds_the_bill(store, settings, vendor, number, words):
    _bill(store, settings, number, sender=(vendor, f"ar@{vendor.split()[0].lower()}.example"), name="bill")
    _mail(store, settings, "word", f"Re: Invoice {number}", words.format(vendor=vendor, number=number, lower=vendor.lower(), upper=vendor.upper()), answers="bill")
    assert _states(store, settings) == {number: "hold"}


@pytest.mark.parametrize(("vendor", "number"), VENDORS)
@pytest.mark.parametrize("words", ["OK to pay {vendor} invoice {number}.", "{vendor} invoice {number} is approved."])
def test_an_ok_counts(store, settings, vendor, number, words):
    assert [said.kind for said in pay_sentences.read(f"Re: Invoice {number}", words.format(vendor=vendor, number=number))] == ["ok"]
    if vendor == "Harbor Materials":
        return  # its OK waits for a look all the same, as for every vendor with a word of many names in its own ("Harbor Products")
    _bill(store, settings, number, sender=(vendor, f"ar@{vendor.split()[0].lower()}.example"), name="bill")
    _mail(store, settings, "word", f"Re: Invoice {number}", words.format(vendor=vendor, number=number), answers="bill")
    assert _states(store, settings) == {number: "ok"}


@pytest.mark.parametrize(
    "words",
    ["Don't pay the freight.", "Don't pay the freight on invoice 3301.", "Do not pay the materials on 3301", "Hold the shipping on invoice 3301", "Hold Freight on 3301", "Don't pay Acme Freight on 3301.",
     "Do not pay Harbor Freight charges", "Hold the fuel surcharge on 3301", "OK to pay the freight on 3301", "OK to pay invoice 3301 freight", "OK to pay Acme Freight", "OK to pay 3301 less freight",
     "Pay the labor, hold the materials", "OK to pay 3301, not the freight", "OK to pay all but the freight invoice CF-9", "OK to pay materials only"],
)
def test_a_part_of_a_bill_is_still_only_a_part(words):
    assert {said.kind for said in pay_sentences.read("Re: Invoice 3301", words)} <= {"wrote"}


@pytest.mark.parametrize(
    "words",
    ["OK to pay. Deposit 10k now.", "OK to pay. Missing freight invoice CF-9.", "OK to pay. Less tax invoice 3301.", "OK to pay. Credit freight 15th.", "OK to pay. Without tax invoice 3301.",
     "OK to pay less freight invoice CF-9", "OK to pay. Send Freight invoice CF-9.", "OK to pay. Fuel 10k to follow", "OK TO PAY. MISSING FREIGHT INVOICE CF-9"],
)
def test_a_word_of_caution_beside_it_is_still_seen(words):
    """What stood before "freight invoice CF-9" was left out as a vendor's name, whatever it was."""
    assert "ok" not in {said.kind for said in pay_sentences.read("Re: Invoice 3301", words)}
