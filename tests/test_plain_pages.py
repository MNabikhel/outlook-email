"""What two readers of every page stumbled over, on the sample mailbox: said once, in words, and told apart."""

from __future__ import annotations

import re

JS = {"X-CloseDesk": "1"}


def test_a_vendors_two_tasks_for_one_bill_are_told_apart(client):
    """The sample's INV-10482 came twice: the vendor's page listed two tasks of the same words."""
    titles = [task["title"] for task in client.get("/api/vendor/northwindsupplies.com", headers=JS).json()["tasks"]]
    entering = [title for title in titles if "enter invoice INV-10482" in title]
    assert len(entering) == 2 and sum(title.startswith("Another copy: ") for title in entering) == 1, titles


def test_a_files_text_has_none_of_the_labels_it_was_read_with(client):
    text = client.get("/inbox/demo-inv-10482/files/1").text
    assert "INV-10482" in text and not re.search(r"^\[(notes|facts|table)\]$", text, re.M)
    found = client.get("/inbox/demo-inv-10482/files/1?q=INV-10482").text
    assert 'class="found"' in found and not re.search(r"^\[(notes|facts|table)\]$", found, re.M)


def test_the_button_that_lets_held_mail_go_is_not_the_boldest(client):
    text = client.get("/inbox/demo-bec-wire").text
    assert re.search(r'<button type="submit" class="ghost" name="choice" value="safe:email"[^>]*>Not fraud<', text)
    assert re.search(r'<button type="submit" class="danger" name="choice" value="fraud:email">This is fraud<', text)


def test_the_fraud_page_says_first_what_to_do(client):
    text = client.get("/fraud").text
    assert "phone the sender on a number you already have" in text
    assert text.index("phone the sender on a number") < text.index("Why an email is held, or marked Caution")
