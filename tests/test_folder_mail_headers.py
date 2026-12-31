"""A line above an email longer than any program writes is read whole and without a wait: what Outlook shows of it is what
the check for payment fraud sees. An ordinary one is read as Python reads it."""

from __future__ import annotations

import base64
import time
from email import policy
from email.parser import BytesParser

import pytest

from controller_inbox import folder_mail, mail_headers
from controller_inbox.pipeline import process_message

SAID = "Our bank details have changed. Please wire $48,500.00 today."
LONG = "y" * 6_000


@pytest.mark.parametrize("kind, coding, file", [
    ('multipart/mixed; x="{long}"; boundary="cut"', "base64", 'attachment; filename="new bank.txt"'),
    ("multipart/mixed; x={long}; boundary=cut", "base64", 'attachment; filename="new bank.txt"'),
    ('multipart/mixed; x="; boundary=no; {long}"; boundary="cut"', "base64", 'attachment; filename="new bank.txt"'),
    (r'multipart/mixed; x="a\"; boundary=no; {long}"; boundary="cut"', "base64", 'attachment; filename="new bank.txt"'),
    ("multipart/mixed; " + "charset=utf-8; " * 25 + 'x={long}; boundary="cut"', "base64", 'attachment; filename="new bank.txt"'),
    ("multipart/mixed; " + "".join(f'name*{n}="a"; ' for n in range(25)) + 'x={long}; boundary="cut"', "base64", 'attachment; filename="new bank.txt"'),
    ('multipart/mixed; x={long}; boundary*0="cu"; boundary*1="t"', "base64", "attachment; x={long}; filename*0*=utf-8''new%20; filename*1=bank.txt"),
    ('multipart/mixed ({long}; boundary=no; (") z); boundary="cut"', "base64", "attachment; x={long}; filename=new bank.txt"),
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


BANK = "Our bank details have changed. Please send all future payments to the new account 123456789, routing 021000021."


def _eml(tmp_path, headers, body="See above."):
    given = {"From": "Dana Lee <dana@vendor.example>", "To": "me@office.example", "Subject": "Payment", "Message-ID": "<a@b.example>", "Date": "Tue, 1 Sep 2026 09:00:00 +0000", **headers}
    path = tmp_path / "long.eml"
    path.write_bytes(("".join(f"{name}: {said}\r\n" for name, said in given.items()) + "\r\n" + body).encode())
    return folder_mail._parse_eml(path)


@pytest.mark.parametrize("before", ["=?utf-8?Q??= " * 500, "Payment" + " " * 6_000, "Payment" + ("\r\n " + " " * 70) * 80 + "\r\n ", "word " * 4_000])
def test_a_request_at_the_end_of_a_long_subject_is_held(store, settings, tmp_path, before):
    raw = _eml(tmp_path, {"Subject": before + BANK})
    assert raw.subject.endswith(BANK)
    process_message(raw, store, settings)
    flags = store.get_email(raw.id).flags
    assert "do_not_process" in flags and "needs_model" not in flags


@pytest.mark.parametrize("sender", [
    f'"Dana L\u00e9a{" " * 5_000}" <x@evil.example>',
    f'"Dana L\u00e9a {LONG}" <x@evil.example>',
    f'"ap@taz.com {LONG}" <x@evil.example>',
    "=?utf-8?Q?Dana?= " * 400 + "<x@evil.example>",
])
def test_who_sent_it_is_kept_behind_a_long_name(tmp_path, sender):
    raw = _eml(tmp_path, {"From": sender, "Reply-To": sender})
    assert (raw.sender_email, raw.reply_to) == ("x@evil.example", "x@evil.example")
    inner = folder_mail.parsed_mail(f"From: {sender}\r\nSubject: s\r\n\r\nhello".encode())
    [text] = folder_mail.forwarded_attachments(inner)
    assert "<x@evil.example>" in text.content.decode()


@pytest.mark.parametrize("said, name", [
    ('filename="bank' + " " * 6_000 + '.html"', "bank .html"),
    (r'x={long}; filename="new \"bank\" details.html"', 'new "bank" details.html'),
    ("; ".join(f'filename*{n}="{"a" * 230}"' for n in range(22)) + '; filename*22=".html"', "a" * 230 * 22 + ".html"),
    ("x={long}; filename*0*=utf-8''r%C3; filename*1*=%A9sum%C3%A9.html", "r\u00e9sum\u00e9.html"),
    ("x={long}; filename=\"=?utf-8?Q?r=C3?= =?utf-8?Q?=A9sum=C3=A9.html?=\"", "r\u00e9sum\u00e9.html"),
])
def test_a_file_keeps_its_name_beside_a_long_setting(said, name):
    part = folder_mail.parsed_mail(f"Content-Disposition: attachment; {said.replace('{long}', LONG)}\r\n\r\nhi".encode())
    assert folder_mail._part_name(part) == name
    assert part.get_content_disposition() == "attachment" and part.is_attachment()


def test_everyone_in_a_long_list_is_kept_whatever_their_names():
    people = "".join(f'"L\u00e9e, Dana {n}" <d{n}@taz.com>, =?utf-8?Q?Lee=2C_Sam?= <s{n}@taz.com>, ' for n in range(20)) + "Lee, Ann <a@taz.com>, ap@taz.com <x@evil.example>"
    found = folder_mail.eml_threading(folder_mail.parsed_mail(f"To: {people}\r\n\r\nhi".encode()))["to"]
    assert found == [f"{who}{n}@taz.com" for n in range(20) for who in "ds"] + ["a@taz.com", "x@evil.example"]


def test_long_lines_are_read_in_time(tmp_path):
    began = time.process_time()
    for name in ("References", "In-Reply-To"):
        raw = _eml(tmp_path, {name: "<first@b.example> " + "\u00e9 " * 200_000 + "<last@b.example>"})
        assert "last@b.example" in str(raw.threading)
    parts = "".join(f'--cut\r\nContent-Type: text/plain; x{n}="{"a " * 2_450}"\r\n\r\nhi\r\n' for n in range(200))
    parts += "".join(f'--cut\r\nContent-Type: text/plain; y{n}="{"a " * 400}"\r\n\r\nhi\r\n' for n in range(200))
    raw = _eml(tmp_path, {"MIME-Version": "1.0", "Content-Type": 'multipart/mixed; boundary="cut"'}, parts + "--cut--\r\n")
    assert raw.body_text.split() == ["hi"] * 400
    assert time.process_time() - began < 6, "it took a minute"


@pytest.mark.parametrize("line", [
    'Content-Type: multipart/mixed; boundary="----=_Part_1 (a;b)"; type="text/html"',
    "Content-Type: text/plain; x=(a remark; charset=no); charset=\"utf-8\"; name*0*=utf-8''new%20; name*1=bank.txt",
    'Content-Disposition: attachment; filename="new \\"bank\\" details; (1).pdf"',
    "Content-Transfer-Encoding: BASE64",
    "Subject: =?utf-8?B?UsOpc3Vtw6k=?= =?iso-8859-1?Q?_Z=FCrich?=  due",
    'From: "Lee, Dana" <dana@vendor.example>',
    "Date: Tue, 1 Sep 2026 09:00:00 GMT",
])
def test_an_ordinary_line_is_read_as_python_reads_it_and_a_long_one_alike(line, monkeypatch):
    name = line.partition(":")[0]
    theirs = BytesParser(policy=policy.default).parsebytes(f"{line}\r\n\r\nhi".encode())

    def told(message):
        if not name.startswith("Content-"):
            return str(message[name])
        return message.get_content_type(), message.get_content_charset(), message.get_boundary(), message.get_filename(), message.get_content_disposition(), str(message.get("content-transfer-encoding") or "").lower()

    assert str(folder_mail.parsed_mail(f"{line}\r\n\r\nhi".encode())[name]) == str(theirs[name])
    if name.startswith("Content-") or name == "Subject":
        monkeypatch.setattr(mail_headers, "LONG", 5)
        plain = told(folder_mail.parsed_mail(f"{line}\r\n\r\nhi".encode()))
        assert plain == (told(theirs) if name != "Subject" else "R\u00e9sum\u00e9 Z\u00fcrich due"), "the blanks one, all else the same"


def test_an_email_written_out_again_keeps_its_long_lines():
    line = b"Content-Type: text/plain; x=" + LONG.encode() + b";\r\n name=a.txt"
    assert b"y" * 6_000 + b";\n name=a.txt\n" in folder_mail.parsed_mail(line + b"\r\n\r\nhi").as_bytes()


@pytest.mark.parametrize("given", [
    'boundary=<no>; x={long}; boundary="cut"',
    "boundary==no; x={long}; boundary=cut",
    'boundary=; x={long}; boundary="cut"',
    'boundary*=no; x={long}; boundary="cut"',
    'boundary*0="cu"; boundary*1="t"; x={long}; boundary=<no>',
    'boundary=cut:{long}',
    "boundary=cut; x={long}; boundary*=utf-8''no",
    '(one (two) ; boundary=no; {long}); boundary="cut"',
    'x={long}\\; boundary="cut"',
    "x={long}; boundary*=utf-8''\"cut\"",
])
def test_a_setting_python_passes_over_does_not_stand_before_the_right_one(tmp_path, given):
    """The parts are told apart as they are with a line of ordinary length, or the words in them would be read by nobody."""
    text = base64.b64encode(SAID.encode()).decode()
    lines = [
        "From: Dana <dana@vendor.example>", "Subject: Payment", "Date: Tue, 1 Sep 2026 09:00:00 +0000", "MIME-Version: 1.0",
        f"Content-Type: multipart/mixed; {given}", "",
        "--cut", "Content-Type: text/plain; charset=utf-8", "Content-Transfer-Encoding: base64", "", text,
        "--cut", "Content-Type: text/plain", "Content-Disposition: attachment; filename=<no>; x={long}; filename=\"new bank.txt\"", "", "IBAN", "--cut--", "",
    ]
    for long in ("y", LONG):
        path = tmp_path / f"{len(long)}.eml"
        path.write_bytes("\r\n".join(lines).replace("{long}", long).encode())
        read = folder_mail._parse_eml(path)
        assert (SAID in read.body_text, [one.filename for one in read.attachments]) == (True, ["new bank.txt"])


@pytest.mark.parametrize("said, name", [
    ("filename*=r%C3%A9sum%C3%A9.html", "r\u00e9sum\u00e9.html"),
    ('filename*="new bank.html"', "new bank.html"),
    ("filename==?utf-8?Q?r=C3=A9sum=C3=A9.html?=", "r\u00e9sum\u00e9.html"),
])
def test_a_file_name_written_oddly_is_read_when_it_is_the_only_one(said, name):
    part = folder_mail.parsed_mail(f"Content-Disposition: attachment; x={LONG}; {said}\r\n\r\nhi".encode())
    assert folder_mail._part_name(part) == name


@pytest.mark.parametrize("unit", ["a", "\u00e9", "a.", "(a", "a@"])
def test_a_long_line_of_people_without_an_address_is_read_in_time(unit):
    message = folder_mail.parsed_mail(f"To: {unit * 100_000}\r\n\r\nhi".encode())
    began = time.process_time()
    folder_mail.eml_threading(message)
    assert time.process_time() - began < 1.5, "it took half a minute"
