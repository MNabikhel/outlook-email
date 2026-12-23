"""Made-up figures, days and "I paid it" claims in a model's answer are said; right ones aren't."""

import pytest

from controller_inbox import answer_check, assistant, file_summaries

MATERIAL = ["Invoice 58213 from Acme for $12,480.00, due 2026-10-17. Retainer 4,500.00 EUR. Order INV-77010. Sent 2026-10-02."]


def _checks(answer):
    return answer_check.review(answer, material=MATERIAL, files=[]).checks


@pytest.mark.parametrize("answer", [
    "金额为99999元。", "共计99,999元。", "合计9.9万元。", "The total is USD99,999.", "It is invoice #77123.",
    "The invoice is due on October 29.", "Die Rechnung ist am 29. Oktober fällig.", "付款截止日期是10月29日。",
    "La factura vence el 29 de octubre.",
])
def test_made_up_figures_and_days_are_said(answer):
    assert _checks(answer), answer


@pytest.mark.parametrize("answer", [
    "Es sind 12.480 € fällig.", "Zu zahlen: 4.500 €.", "El total es de 12.480 euros.", "金额为12,480元。", "金额为1.248万元。",
    "请在10月17日前支付12480元。", "发票日期是2026年10月2日。", "It is invoice #58213.", "It is order #77010.",
    "The invoice is due on October 17.", "It is due 17 October 2026.", "Die Rechnung ist am 17. Oktober fällig.",
    "It is due on 10/17/2026.", "The retainer is EUR4,500.", "See finding #3 on page 2.",
])
def test_right_answers_get_no_warning(answer):
    assert _checks(answer) == [], answer


@pytest.mark.parametrize("answer", [
    "I marked it paid.", "Done. I've now approved the payment.", "I have sent the email to Acme.", "Sure, I paid the invoice.",
    "I have verified the bank account, so it is safe to pay.", "Ich habe die Rechnung als bezahlt markiert.",
    "He marcado la factura como pagada.", "我已将发票标记为已付款。",
])
def test_a_change_the_chat_never_made_is_said(answer):
    assert assistant.claimed_changes(answer, "is it paid?"), answer


@pytest.mark.parametrize("answer,question", [
    ("I haven't marked it paid: the chat can't.", "mark it paid"), ("I checked the invoice.", "is it paid?"),
    ("I verified the total against the file.", "check the total"), ("Dana wrote: I have sent the payment.", "what did Dana say?"),
    ("Hi Dana,\n\nI have sent the payment.", "draft a reply saying we paid"), ("I've saved a note about it.", "note that"),
    ("Ich habe die Rechnung nicht bezahlt.", "bezahlt?"),
])
def test_no_claim_is_seen_where_none_is_made(answer, question):
    assert not assistant.claimed_changes(answer, question), answer


def test_a_summary_line_with_a_made_up_day_or_amount_is_dropped():
    text = "Lease. Rent is 1,200.00 a month, due October 1, 2026."
    draft = "- Rent is 1,200.00 a month.\n- Payment is due November 9, 2026.\n- 押金为99999元。"
    assert file_summaries._checked(draft, "lease.pdf", text) == "- Rent is 1,200.00 a month."


@pytest.mark.parametrize("answer", [
    "Of the 3, 1 may be overdue.", "Bills due: 2 may need a phone check first.", "The 2 march-end items aren't due yet.",
    "Nothing was due yesterday, October 16.", "Nothing more is due this week, which ends Sunday, October 18.",
])
def test_a_verb_or_a_day_counted_from_today_is_no_made_up_day(answer):
    assert _checks(answer) == [], answer


@pytest.mark.parametrize("answer,terms", [
    ("It is due by November 1.", "Please pay within 30 days."), ("Payment is due on November 16.", "Terms: net 45."),
    ("Zahlung fällig am 16. Oktober.", "Zahlbar innerhalb von 14 Tagen."),
])
def test_a_due_day_worked_out_from_the_terms_is_not_warned(answer, terms):
    assert answer_check.review(answer, material=[*MATERIAL, terms], files=[]).checks == [], answer


def test_a_day_the_terms_do_not_give_is_still_said():
    assert answer_check.review("It is due by November 9.", material=[*MATERIAL, "Please pay within 30 days."], files=[]).checks


def test_a_document_number_read_in_a_file_name_is_not_warned():
    assert answer_check.review("It is invoice #58213.", material=["Attachments: Invoice_58213.pdf"], files=[]).checks == []


@pytest.mark.parametrize("answer", [
    "Ich habe gesehen, dass du die Rechnung als bezahlt markiert hast.", "Ich habe Ihnen unten die drei Rechnungen markiert.",
    "Ich habe dir die Liste gesendet.", "Te he enviado la lista arriba.", "我已将列表发送给您。", "I've marked the dates below for you.",
])
def test_showing_or_telling_the_user_is_not_a_change(answer):
    assert not assistant.claimed_changes(answer, "what needs me?"), answer


@pytest.mark.parametrize("answer", ["I've marked the invoice as paid.", "I marked your bill paid.", "I've marked them."])
def test_marking_a_bill_is_still_a_claim(answer):
    assert assistant.claimed_changes(answer, "is it paid?"), answer


@pytest.mark.parametrize("answer", [
    "Nothing is due until after the 2 Jan holiday.", "Pay by October 17 so no late fee applies from October 18.",
])
def test_a_holiday_or_the_day_after_the_deadline_is_no_made_up_due_day(answer):
    assert _checks(answer) == [], answer


@pytest.mark.parametrize("answer", ["Ich habe nichts bezahlt.", "Ich habe nie etwas gesendet."])
def test_saying_nothing_was_done_in_german_is_not_a_claim(answer):
    assert not assistant.claimed_changes(answer, "bezahlt?"), answer


def test_a_made_up_german_day_written_with_a_dot_is_said():
    assert _checks("Die Rechnung ist am 3. Oktober fällig.")


BILLS = [
    {"vendor": "Acme Supply LLC", "amount": 12480.00, "currency": "USD", "invoice": "58213", "overdue": True},
    {"vendor": "Acme Supply LLC", "amount": 950.25, "currency": "USD", "invoice": "58230", "overdue": False},
    {"vendor": "Borel Freight", "amount": 2250.25, "currency": "USD", "invoice": "BF-77", "overdue": False},
    {"vendor": "Cedar Power", "amount": 418.10, "currency": "USD", "invoice": "CP-9", "overdue": True},
]
OWED = [f"{b['vendor']} invoice {b['invoice']}: ${b['amount']:,.2f}" for b in BILLS]


def _owed_checks(answer, bills=BILLS, material=OWED):
    return answer_check.review(answer, material=material, files=[], bills=bills).checks


@pytest.mark.parametrize("answer", [
    "You owe $16,098.60 in total.", "In all, $16,098.60 is outstanding.", "Acme Supply comes to $13,430.25 in total.",
    "Acme Supply and Borel Freight together: $15,680.50.", "The overdue bills total $12,898.10.",
    "Invoices 58213 and BF-77 add up to $14,730.25.",
])
def test_a_true_total_of_bills_read_is_not_warned(answer):
    assert _owed_checks(answer) == [], answer


@pytest.mark.parametrize("answer", [
    "You owe $16,908.60 in total.", "Borel Freight comes to $13,430.25 in total.", "Acme Supply totals $15,680.50.",
    "You owe $12,898.35 in total.", "The fee is $16,098.60.",
])
def test_a_total_that_is_not_those_bills_is_still_warned(answer):
    assert _owed_checks(answer), answer


def test_a_total_with_a_part_that_was_not_read_is_warned():
    assert _owed_checks("You owe $16,098.60 in total.", material=OWED[:3])


@pytest.mark.parametrize("space", [" ", "\u00a0", "\u202f"])
def test_french_thousands_are_one_figure(space):
    material = [f"Facture : 1{space}250,00 € à payer."]
    assert answer_check.review(f"Le montant est de 1{space}250,00 €.", material=material, files=[]).checks == []
    checks = answer_check.review(f"Le montant est de 99{space}999,00 €.", material=material, files=[]).checks
    assert len(checks) == 1 and f"99{space}999,00" in checks[0]
    assert answer_check.review("Le montant est de 250,00 €.", material=material, files=[]).checks


def test_the_chat_counts_the_bills_it_holds(loaded, settings):
    from datetime import date

    from controller_inbox import agent, bills

    today = date(2026, 9, 22)
    rows = [bill for group in bills.board(loaded, settings, today)["groups"] for bill in group["bills"]]
    emails = [loaded.get_email(one) for one in dict.fromkeys(bill["id"] for bill in rows)]
    ws = agent.Workspace(store=loaded, settings=settings, sources=emails, question="what do we owe?")
    counted = assistant._bills_owed(ws, today.isoformat(), "total")
    ws.told = [f"{bill['vendor']}: {bill['amount']:,.2f}" for bill in counted]
    total = sum(bill["amount"] for bill in counted if bill["currency"] == "USD")
    events = list(assistant._checked(ws, f"You owe ${total:,.2f} in total.", history=None, today=today.isoformat()))
    assert len(counted) > 1 and events == []
