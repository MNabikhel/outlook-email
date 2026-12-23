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
