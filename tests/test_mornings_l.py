"""The second look at the UK mornings: what broke in them."""

from __future__ import annotations

from test_mail_kinds import VENDOR, bills, drop, tasks  # noqa: F401


def test_bills_to_pay_opens_when_one_bill_has_several_copies_and_versions(drop, bills):  # noqa: F811
    for subject, body in [
        ("Invoice 55 overdue", "Your invoice 55 for £500.00 is now overdue. We have no PO number on your order. Can you send it so we can close this out? Please pay."),
        ("Invoice 55", "Your invoice INV-55 (£500.00) was due on 1 December and remains unpaid. We cannot find a PO number on file for your order; could you let us have it with your payment? Please pay."),
        ("Invoice INV-55", "Hi, the invoice for your order PO 7781 is attached: INV-55, £500.00, due 30 December. Let us know if there is no PO number on your copy. Please pay."),
        ("Overdue account", "Your invoice 55 (£500.00) is overdue. We were asked for a PO: there is a missing PO on our side, so we have re-sent your invoice with your PO 7781. Kindly settle. Please pay."),
    ]:
        drop(subject, body, sender=VENDOR)
    assert bills()
