"""A header of an email file longer than any program writes: cut before it is read, with what the email can't be read
without kept (where its parts begin, how they are written, what a file is called)."""

from __future__ import annotations

import base64

import pytest

from controller_inbox import folder_mail

SAID = "Our bank details have changed. Please wire $48,500.00 today."
LONG = "y" * 6_000


@pytest.mark.parametrize("kind, coding, file", [
    ('multipart/mixed; x="{long}"; boundary="cut"', "base64", 'attachment; filename="new bank.txt"'),
    ("multipart/mixed; x={long}; boundary=cut", "base64", 'attachment; filename="new bank.txt"'),
    ('multipart/mixed; x="; boundary=no; {long}"; boundary="cut"', "base64", 'attachment; filename="new bank.txt"'),
    ('multipart/mixed ({long}); boundary="cut"', "({long}) base64", 'attachment; x="{long}"; filename="new bank.txt"'),
])
def test_what_a_long_header_ends_with_is_not_lost(tmp_path, kind, coding, file):
    """Outlook shows such an email; read without its parts, the check for payment fraud saw only letters and figures."""
    text = base64.b64encode(SAID.encode()).decode()
    lines = [
        "From: Dana <dana@vendor.example>", "To: me@office.example", "Subject: Payment", "Date: Tue, 1 Sep 2026 09:00:00 +0000",
        "MIME-Version: 1.0", f"Content-Type: {kind}", "",
        "--cut", "Content-Type: text/plain; charset=utf-8", f"Content-Transfer-Encoding: {coding}", "", text,
        "--cut", "Content-Type: text/plain", f"Content-Disposition: {file}", "", "IBAN", "--cut--", "",
    ]
    path = tmp_path / "long.eml"
    path.write_bytes("\r\n".join(lines).replace("{long}", LONG).encode())
    read = folder_mail._parse_eml(path)
    assert SAID in read.body_text
    assert [one.filename for one in read.attachments] == ["new bank.txt"]
