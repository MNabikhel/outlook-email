"""An email whose header names the line between its parts wrongly is read as the mail program shows it, by the lines that
really stand in it: else a payment-fraud request in base64 is letters and figures to the check, and nobody is warned."""

from __future__ import annotations

import base64
import copy
import io
import os
import quopri
import threading
import time
import zipfile
from datetime import datetime, timezone
from random import Random

import pytest

from controller_inbox import folder_mail, fraud, mail_parts, pipeline, sealed, sort_again
from controller_inbox.graph import GraphMailbox
from controller_inbox.models import RawMessage
from controller_inbox.pipeline import process_message
from helpers import in_time

BANK = "Our bank details have changed. Please send all future payments to the new account 123456789, routing 021000021."
TOP = "From: Dana Lee <dana@vendor.example>\r\nTo: me@office.example\r\nSubject: Payment\r\nMessage-ID: <a@b.example>\r\nDate: Tue, 1 Sep 2026 09:00:00 +0000\r\nMIME-Version: 1.0\r\n"
CODED = "Content-Type: text/plain; charset=utf-8\r\nContent-Transfer-Encoding: base64\r\n\r\n"


def coded(text: str = BANK) -> str:
    return CODED + base64.encodebytes(text.encode()).decode().replace("\n", "\r\n")


def parted(kind: str, cut: str, *parts: str, before: str = "") -> bytes:
    return f"{TOP}{kind}\r\n\r\n{before}{''.join(f'--{cut}{chr(13)}{chr(10)}{part}{chr(13)}{chr(10)}' for part in parts or (coded(),))}--{cut}--\r\n".encode()


def text_of(data: bytes) -> str:
    return folder_mail._eml_content(folder_mail.parsed_mail(data))[0]


def flags_of(data: bytes, store, settings, tmp_path) -> list[str]:
    path = tmp_path / "m.eml"
    path.write_bytes(data)
    raw = folder_mail._parse_eml(path)
    process_message(raw, store, settings)
    return store.get_email(raw.id).flags


def kept(store) -> tuple[str, dict[str, str]]:
    """What is stored of the last email: its text, and its files' names and texts."""
    email = store.get_email(store.list_emails(limit=1)[0].id)
    return email.body_text, {att.filename: att.extracted_text for att in email.attachments}


def signals(store) -> list[dict]:
    return store.fraud_check(store.list_emails(limit=1)[0].id)["signals"]


WRITTEN = [
    ("boundary=cut:one/two=3", "cut:one/two=3"),
    ("boundary=cut:one/two=3; charset=utf-8", "cut:one/two=3"),
    ("boundary=----=_Part_1.2", "----=_Part_1.2"),
    ("boundary==_x_1", "=_x_1"),
    ("boundary=a?b", "a?b"),
    ("boundary=a@b", "a@b"),
    ("boundary=a,b", "a,b"),
    ("boundary=<ab>", "<ab>"),
    ("boundary=[ab]", "[ab]"),
    ("boundary=(a)b", "(a)b"),
    ("boundary=it's", "it's"),
    ("boundary='cut'", "cut"),
    ("boundary=a*b", "a*b"),
    ("boundary=cut one", "cut one"),
    (r"boundary=cut\one", r"cut\one"),
    (r'boundary="cut\one"', r"cut\one"),
    ('boundary="=?utf-8?Q?cut?="', "=?utf-8?Q?cut?="),
    ("boundary=no; boundary=cut", "cut"),
    ('boundary="no"; boundary="cut"', "cut"),
    ("type=a", "cut"),
    ("boundary=", "cut"),
    ("boundary:cut", "cut"),
    ("boundary=other", "cut"),
]


@pytest.mark.parametrize("long", ["", "x=" + "y" * 6_000 + "; "], ids=["short", "long"])
@pytest.mark.parametrize("given, cut", WRITTEN)
def test_the_line_that_stands_in_the_email_divides_it(store, settings, tmp_path, given, cut, long):
    data = parted(f"Content-Type: multipart/mixed; {long}{given}", cut)
    assert text_of(data) == BANK
    flags = flags_of(data, store, settings, tmp_path)
    assert "do_not_process" in flags and "needs_model" not in flags


@pytest.mark.parametrize("kind", [
    "Content-Type: multipart/mixed boundary=cut", "Content-Type: multipart; boundary=cut", 'Content-Type: "multipart/mixed"; boundary=cut',
    "Content-Type: multipart/mixed\r\n;boundary=cut", "Content-Type: text/plain\r\nContent-Type: multipart/mixed; boundary=cut",
    "Content-Type: multipart/mixed; boundary=no\r\nContent-Type: multipart/mixed; boundary=cut",
])
def test_a_kind_written_oddly_still_has_its_parts(kind):
    assert BANK in text_of(parted(kind, "cut"))


def test_parts_inside_parts_and_files_are_found():
    inner = parted("Content-Type: multipart/alternative; boundary=in:1", "in:1").decode().removeprefix(TOP)
    file = 'Content-Type: text/csv\r\nContent-Disposition: attachment; filename="lines.csv"\r\n\r\na,1'
    body, files = folder_mail._eml_content(folder_mail.parsed_mail(parted("Content-Type: multipart/mixed; boundary=out:1", "out:1", inner, file)))
    assert body == BANK and [(one.filename, one.content) for one in files] == [("lines.csv", b"a,1")]


def test_the_whole_text_can_be_encoded():
    inside = parted("X: y", "cut").removeprefix(f"{TOP}X: y\r\n\r\n".encode())
    data = f"{TOP}Content-Type: multipart/mixed; boundary=cut\r\nContent-Transfer-Encoding: base64\r\n\r\n".encode() + base64.encodebytes(inside)
    assert text_of(data) == BANK


@pytest.mark.parametrize("data", [
    parted("Content-Type: multipart/mixed; boundary=cut", "cut", before="--cut--\r\n"),
    parted("Content-Type: multipart/mixed; boundary=cut:1", "cut", "Content-Type: text/plain\r\n\r\nHello.", f"Content-Type: text/plain\r\n\r\nSee below.\r\n--cut:1\r\n{coded()}--cut:1--"),
    parted("Content-Type: multipart/mixed; boundary=cut:1", "cut:1", before="--cut\r\nContent-Type: text/plain\r\n\r\nHello.\r\n--cut--\r\n"),
    parted("Content-Type: multipart/mixed; boundary=no; boundary=cut", "cut", before="--no\r\nContent-Type: text/plain\r\n\r\nHello.\r\n--no--\r\n"),
    parted("Content-Type: multipart/mixed; boundary=cut", "cut", "Content-Type: text/plain\r\n\r\nHello.") + parted("", "cut").removeprefix(TOP.encode()),
], ids=["ended first", "in a part", "after the parts", "two boundaries", "ended twice"])
def test_what_another_reading_of_the_header_shows_is_checked_too(store, settings, tmp_path, data):
    """Whichever of the two a mail program takes, what it shows was seen by the check."""
    flags = flags_of(data, store, settings, tmp_path)
    assert "do_not_process" in flags and "needs_model" not in flags


def test_text_beside_the_parts_is_kept():
    kind = "Content-Type: multipart/mixed; boundary=cut:1"
    assert text_of(parted(kind, "cut:1", before="This is a multi-part message in MIME format.\r\n")) == BANK
    html = "Content-Type: text/html\r\n\r\n<p>Thank you.</p>"
    text = text_of(parted(kind, "cut:1", html, before=BANK + "\r\n"))
    assert "Thank you." in text and BANK in text


@pytest.mark.parametrize("data", [
    parted("Content-Type: multipart/mixed; boundary=cut", "cut").replace(b"--cut", b" --cut"),
    parted("Content-Type: multipart/mixed; boundary=cut", "other").replace(b"--other--", b""),
], ids=["moved in", "stands once"])
def test_an_email_whose_parts_cannot_be_found_is_not_given_to_the_model(store, settings, tmp_path, data):
    flags = flags_of(data, store, settings, tmp_path)
    email = store.get_email(store.list_emails(limit=1)[0].id)
    assert "not_read" in flags and email.body_text == sealed.GARBLED and email.folder == "important"
    assert any(task.title.startswith("Read in Outlook") for task in email.actions)


def test_a_request_read_in_an_email_that_cannot_be_divided_is_held(store, settings, tmp_path):
    data = parted("Content-Type: multipart/mixed; boundary=cut", "cut", f"Content-Type: text/plain\r\n\r\n{BANK}").replace(b"--cut", b" --cut")
    assert "do_not_process" in flags_of(data, store, settings, tmp_path)


WIRE = "Please wire $48,500 today to the account below. I am in a meeting and can't talk."


def test_the_words_of_an_email_that_cannot_be_divided_are_kept(store, settings, tmp_path):
    """Its letters as they came were seen by the check before there was any dividing."""
    plain = f"Hello,\r\nContent-Type: text/plain\r\n{WIRE}"
    assert text_of(f"{TOP}Content-Type: multipart/mixed\r\n\r\n{plain}".encode()) == plain
    mixed = parted("Content-Type: multipart/mixed; boundary=cut", "cut", f"Content-Type: text/plain\r\n\r\n{WIRE}", coded()).replace(b"--cut", b" --cut")
    text = text_of(mixed)
    assert text.startswith(sealed.GARBLED) and WIRE in text and "T3Vy" not in text
    quoted = "Content-Type: text/plain\r\nContent-Transfer-Encoding: quoted-printable\r\n\r\n" + BANK.replace("bank", "b=61nk")
    data = parted("Content-Type: multipart/mixed; boundary=cut", "cut", quoted).replace(b"--cut", b" --cut")
    assert "do_not_process" in flags_of(data, store, settings, tmp_path)


@pytest.mark.parametrize("parts", [
    [f"Content-Type: text/csv\r\nContent-Disposition: attachment; filename=a.csv\r\n\r\n{BANK}"],
    [coded("Hello.") + f"\r\n{BANK}"],
    [coded("---------- Forwarded message ---------\nThank you."),
     "Content-Type: text/csv\r\nContent-Disposition: attachment; filename=a.csv\r\n\r\nCan you buy 5 Apple gift cards of $100 each and send me the codes?"],
], ids=["in a file", "after encoded letters", "with a forwarded email"])
def test_a_request_seen_in_the_letters_as_they_came_still_holds_the_email(store, settings, tmp_path, parts):
    """The header names no line that stands there: a mail program may show it undivided, as the check saw it before."""
    data = parted("Content-Type: multipart/mixed", "cut", "Content-Type: text/plain\r\n\r\nSee below.", *parts)
    assert "do_not_process" in flags_of(data, store, settings, tmp_path)


def test_an_email_that_says_it_has_parts_and_is_only_a_text_is_that_text():
    said = "Hello,\r\n\r\n--\r\nDana\r\n-----Original Message-----\r\nFrom: Bob\r\n\r\nThanks."
    for kind in ("multipart/mixed", "multipart/mixed; boundary=cut", "multipart/mixed; boundary=a:b"):
        assert text_of(f"{TOP}Content-Type: {kind}\r\n\r\n{said}".encode()) == said


LOOSE = parted("Content-Type: multipart/mixed; boundary=cut:1", "cut:1")


def test_an_attached_email_is_read_alike():
    for coding, data in (("7bit", LOOSE), ("base64", base64.encodebytes(LOOSE))):
        whole = f"{TOP}Content-Type: multipart/mixed; boundary=B\r\n\r\n--B\r\nContent-Type: message/rfc822\r\nContent-Transfer-Encoding: {coding}\r\n\r\n".encode() + data + b"\r\n--B--\r\n"
        _body, [text] = folder_mail._eml_content(folder_mail.parsed_mail(whole))
        assert text.filename == "Payment.txt" and BANK in text.content.decode()
    [text] = folder_mail.mail_file_attachments("m.eml", "", LOOSE)
    assert BANK in text.content.decode()
    # The empty line after the attached email's own first header lines is missing.
    run_on = f"{TOP}Content-Type: multipart/mixed; boundary=B\r\n\r\n--B\r\nContent-Type: message/rfc822\r\n".encode() + LOOSE + b"\r\n--B--\r\n"
    _body, files = folder_mail._eml_content(folder_mail.parsed_mail(run_on))
    assert BANK in files[0].content.decode()


def test_an_attached_email_that_is_encoded_is_left_as_it_came():
    """It is decoded and read later. Dividing its encoded letters wrote the text beside its parts into it."""
    inner = parted('Content-Type: multipart/mixed; boundary="=_a?1"', "=_a?1", f"Content-Type: text/plain\r\n\r\n{WIRE}", before="Thank you for the statement.\r\n")
    found = []
    for coding, data in (("7bit", inner), ("quoted-printable", quopri.encodestring(inner))):
        whole = f"{TOP}Content-Type: multipart/mixed; boundary=B\r\n\r\n--B\r\nContent-Type: message/rfc822\r\nContent-Transfer-Encoding: {coding}\r\n\r\n".encode() + data + b"\r\n--B--\r\n"
        found.append([(one.filename, one.content.split()) for one in folder_mail._eml_content(folder_mail.parsed_mail(whole))[1]])
    assert found[0] == found[1] and b"statement." not in found[1][0][1]


def test_an_email_attached_in_microsoft_365_is_read_alike():
    class Client:
        def _user_root(self):
            return "/me"

        def get_bytes(self, _path):
            return LOOSE

    source = GraphMailbox(Client())
    [text] = source._item_attachment("m", {"id": "i", "name": "Payment"})
    assert BANK in text.content.decode()


@pytest.mark.parametrize(("kind", "name"), [("Content-Type", "c:"), ("Content-Type ", "c")], ids=["named wrongly", "not named"])
def test_parts_within_parts_are_looked_at_in_time(kind, name):
    """Two hundred parts, each within the one before, and a long text in the innermost."""
    deep = "".join(f"--{name}{n}\r\n{kind}: multipart/mixed; boundary={name}{n + 1}\r\n\r\n" for n in range(1, 200))
    data = f"{TOP}{kind}: multipart/mixed; boundary={name}1\r\n\r\n{deep}--{name}200\r\n{coded()}{'z' * 70 * 20_000}".encode()
    began = time.process_time()
    assert sealed.GARBLED in text_of(data)
    assert time.process_time() - began < 12


WRONG = {
    "a header that names many": (lambda times: "; ".join(f"boundary={'a ' * 400}" for _ in range(300)), lambda times: "--a a" * times + "--x--" * times, 100_000),
    "parts that end at once": (lambda times: "boundary=B", lambda times: "".join(f"--B\r\nContent-Type: multipart/mixed; boundary=e{n}\r\n\r\n--e{n}--\r\n" for n in range(times)) + "y" * 1_000 * times, 2_000),
    "parts that name many": (lambda times: "boundary=B", lambda times: f"--B\r\nContent-Type: multipart/mixed; {'boundary= ' * 50}{'a ' * 450}\r\n\r\nHello.\r\n" * times, 500),
}


@pytest.mark.parametrize(("named", "body", "times"), WRONG.values(), ids=WRONG.keys())
def test_many_wrong_lines_are_looked_at_in_time(named, body, times):
    in_time(lambda size: text_of(f"{TOP}Content-Type: multipart/mixed; {named(size)}\r\n\r\n{body(size)}".encode()), times, 4)


def test_a_long_file_in_an_email_that_is_divided_is_looked_at_in_time():
    def read(rows: int) -> None:
        big = "Row 12: pay invoice 7741, $1,250.00, to Dana Lee; bank account\r\n" * rows
        text_of(parted("Content-Type: multipart/mixed; boundary=cut:1", "cut:1", f"Content-Type: text/csv\r\nContent-Disposition: attachment; filename=a.csv\r\n\r\n{big}"))

    in_time(read, 25_000, 4)


UNSAID = {
    "a blank before the colon": "Content-Type : multipart/mixed; boundary=cut",
    "a blank, and quoted": 'Content-Type\t: multipart/mixed;\r\n boundary="cut"',
    "a blank, and the line named wrongly": "Content-Type : multipart/mixed; boundary=other",
    "no Content-Type": "X-Mailer: Office",
    "an empty one": "Content-Type:",
    "text with a line named": "Content-Type: text/plain; boundary=cut",
    "text with a line named wrongly": "Content-Type: text/plain; boundary=other",
    "no kind but a line": "Content-Type: boundary=cut",
}


@pytest.mark.parametrize("kind", UNSAID.values(), ids=UNSAID.keys())
def test_parts_the_header_does_not_speak_of_are_read(store, settings, tmp_path, kind):
    data = parted(kind, "cut", before="This is a multi-part message in MIME format.\r\n\r\n")
    assert text_of(data) == BANK
    flags = flags_of(data, store, settings, tmp_path)
    assert "do_not_process" in flags and "needs_model" not in flags
    file = 'Content-Type: text/csv\r\nContent-Disposition: attachment; filename="lines.csv"\r\n\r\na,1'
    body, files = folder_mail._eml_content(folder_mail.parsed_mail(parted(kind, "cut", "\r\nHello.", file, coded())))
    assert body == f"Hello.\n{BANK}" and [(one.filename, one.content) for one in files] == [("lines.csv", b"a,1")]


@pytest.mark.parametrize("odd", ["X Foo: a", ">From dana@vendor.example Tue Sep  1 09:00:00 2026", "and the rest of a long subject", "Sübject: a", "one\r\ntwo\r\nX: y\r\nthree"])
def test_a_line_that_is_none_of_a_header_does_not_hide_the_parts(store, settings, tmp_path, odd):
    data = parted(f"{odd}\r\nX-Mailer: Office\r\nContent-Type: multipart/mixed;\r\n boundary=cut", "cut")
    text = text_of(data)
    assert BANK in text and "T3Vy" not in text and "X-Mailer: Office" in text
    flags = flags_of(data, store, settings, tmp_path)
    assert "do_not_process" in flags and "needs_model" not in flags


@pytest.mark.parametrize("said", [
    "Why does this fail?\r\nHello,\r\n\r\nContent-Type: multipart/mixed; boundary=cut\r\n\r\n{}",
    "one\r\ntwo\r\nthree\r\nfour\r\nContent-Type: multipart/mixed; boundary=cut\r\n\r\n{}",
    "Hello,\r\nContent-Type: multipart/mixed; boundary=other\r\n\r\n{}",
    "Hello,\r\nContent-Type: text/plain\r\n\r\n{}",
    "Hello,\r\nyour invoice is ready.",
], ids=["an empty line first", "many lines", "another line named", "said to be text", "only words"])
def test_words_right_below_the_header_are_left_as_they_are(said):
    """The empty line between the header and the text is missing."""
    said = said.format(PARTS)
    assert text_of(f"{TOP}{said}".encode()) == said.strip()


def test_lines_after_the_one_with_a_blank_are_kept_and_the_parts_can_have_one_too():
    data = parted("Content-Type : multipart/mixed; boundary=cut\r\nX-Note: from the office", "cut", coded().replace("Type:", "Type :").replace("Encoding:", "Encoding :"))
    assert text_of(data) == f"{BANK}\n\nX-Note: from the office"


def test_words_beside_parts_are_kept_when_the_header_names_their_line():
    text = text_of(parted("Content-Type: text/plain; boundary=cut", "cut", before="Please read this.\r\n"))
    assert BANK in text and "Please read this." in text


def test_an_end_that_is_missing_does_not_hide_encoded_parts():
    assert text_of(parted("X-A: b", "cut").replace(b"--cut--\r\n", b"")) == BANK


def test_an_attached_email_whose_header_does_not_speak_of_its_parts_is_read_alike():
    for kind in UNSAID.values():
        whole = f"{TOP}Content-Type: multipart/mixed; boundary=B\r\n\r\n--B\r\nContent-Type: message/rfc822\r\n\r\n".encode() + parted(kind, "cut") + b"\r\n--B--\r\n"
        _body, [text] = folder_mail._eml_content(folder_mail.parsed_mail(whole))
        assert BANK in text.content.decode(), kind


ENCODED = {"base64": base64.encodebytes, "quoted-printable": quopri.encodestring}


@pytest.mark.parametrize("coding", ENCODED)
@pytest.mark.parametrize("kind", ["X-A: b", "Content-Type: text/plain; boundary=cut", "Content-Type: multipart/mixed; boundary=cut:1"])
def test_parts_in_a_text_that_is_encoded_as_a_whole_are_read(coding, kind):
    parts = parted(kind, "cut:1" if "cut:1" in kind else "cut").partition(b"\r\n\r\n")[2]
    assert text_of(f"{TOP}{kind}\r\nContent-Transfer-Encoding: {coding}\r\n\r\n".encode() + ENCODED[coding](parts)) == BANK


@pytest.mark.parametrize("kind", ["text/plain; boundary=cut", "multipart/mixed; boundary=cut:1"])
def test_what_the_check_saw_before_is_seen_in_the_letters_it_was_read_in(store, settings, tmp_path, kind):
    # The request is in a part that is shown as a file: only the text as it was read before has it in words.
    cut = kind.partition("=")[2]
    for letters, coding, said in (("utf-7", "7bit", BANK.replace("a", "+AGE-")), ("utf-8", "quoted-printable", BANK.replace("a", "=61"))):
        data = parted(f"Content-Type: {kind}; charset={letters}\r\nContent-Transfer-Encoding: {coding}", cut, f"Content-Type: image/png; name=logo.png\r\n\r\n{said}")
        assert "do_not_process" in flags_of(data, store, settings, tmp_path), letters


def test_a_request_far_down_in_the_letters_as_they_came_is_seen(store, settings, tmp_path):
    long = "Content-Type: text/plain\r\n\r\n" + "word word\n" * 21_000
    data = parted("Content-Type: text/plain; boundary=cut", "cut", long, f"Content-Type: image/png; name=logo.png\r\n\r\n{BANK}")
    assert "do_not_process" in flags_of(data, store, settings, tmp_path)


def test_parts_a_header_says_but_that_cannot_be_found_are_said_to_be_unread(store, settings, tmp_path):
    data = parted("Content-Type : multipart/mixed; boundary=cut", "cut").replace(b"--cut", b" --cut")
    assert "not_read" in flags_of(data, store, settings, tmp_path)


SOURCE = parted("Content-Type: multipart/mixed; boundary=cut", "cut").decode()
PARTS = SOURCE.partition("\r\n\r\n")[2]
QUOTING = {
    "a developer's words first": f"Why does this fail?\r\n\r\n{PARTS}",
    "a developer's words last": f"{PARTS}\r\nWhy does this fail?\r\n",
    "words between two": f"{PARTS}\r\nand this one:\r\n\r\n{PARTS}",
    "one part and words": PARTS.partition("--cut--")[0] + "\r\nWhy does this fail?",
    "a forwarded source": SOURCE,
    "a bounce": f"This is the mail system. Your message could not be delivered.\r\n\r\n--- Below this line is a copy of the message.\r\n\r\n{SOURCE}",
    "lines quoted": "> " + PARTS.replace("\r\n", "\r\n> "),
    "a blank before the colon": f"Content-Type : multipart/mixed; boundary=cut\r\n\r\n{PARTS}",
}


@pytest.mark.parametrize("kind", ["X-Mailer: Office", "Content-Type: text/plain", "Content-Type: text/plain; charset=utf-8; format=flowed", "Content-Type: text/plain; boundary=left-over"])
@pytest.mark.parametrize("said", QUOTING.values(), ids=QUOTING.keys())
def test_an_email_that_quotes_the_source_of_another_is_left_as_it_is(kind, said):
    assert text_of(f"{TOP}{kind}\r\n\r\n{said}".encode()) == said.strip()


def test_a_text_that_says_it_is_one_is_left_as_it_is():
    assert text_of(f"{TOP}Content-Type: text/plain\r\n\r\n{PARTS}".encode()) == PARTS.strip()


NAMES = "a " * 90
MANY = {
    "many lines": (lambda times: "".join(f"--{NAMES[:n].strip()}\r\n" for n in range(1, 180)) * times, 40),
    "one line": (lambda times: "--cut\r\n" * times, 50_000),
    "one that looks like a header": (lambda times: "--a:b\r\n" * times, 50_000),
    "parts with a header of their own": (lambda times: "--cut\r\nX: y\r\n" * times, 50_000),
    "parts that end": (lambda times: "--cut\r\nContent-Type: text/plain\r\n\r\n--cut--\r\n" * times, 3_000),
    "one long part": (lambda times: "--cut\r\n" + coded("x" * times) + "?", 500_000),
    "header lines": (lambda times: "X : y\r\n" * times, 50_000),
}


@pytest.mark.parametrize(("body", "times"), MANY.values(), ids=MANY.keys())
def test_parts_no_header_speaks_of_are_looked_at_in_time(body, times):
    for kind in (f"Content-Type: text/plain; {f'boundary={NAMES}; ' * 10}boundary=cut", "X-A: b", f"Content-Type : multipart/mixed; {f'boundary={NAMES}; ' * 10}"):
        in_time(lambda size, kind=kind: text_of(f"{TOP}{kind}\r\n\r\n{body(size)}".encode()), times, 4)


IMAGE = "Content-Type: image/png; name=logo.png\r\n\r\n"
GIFTS = "Can you buy 5 Apple gift cards of $100 each and send me the codes?"
WAS_HELD = {
    "further down than 395,000 letters": ["Content-Type: text/plain\r\n\r\n" + "word word\r\n" * 38_000, IMAGE + GIFTS],
    "after a part that says it is encrypted": [coded("-----BEGIN PGP MESSAGE-----\nabc"), f"Content-Type: text/plain\r\n\r\n{GIFTS}"],
    "in letters of two bytes": [IMAGE + GIFTS.encode("utf-16-le").decode("latin-1")],
    "under words that take it back": [coded("We have not changed our bank details."), IMAGE + f"> {BANK}"],
}


@pytest.mark.parametrize("parts", WAS_HELD.values(), ids=WAS_HELD.keys())
def test_whatever_held_the_email_undivided_still_holds_it(store, settings, tmp_path, parts):
    data = parted("Content-Type: multipart/mixed; boundary=cut:1", "cut:1", *parts)
    assert "do_not_process" in flags_of(data, store, settings, tmp_path)
    assert kept(store)[0].split()[:500] == text_of(data).split()[:500]


def flags_from_somebody_known(data, store, settings, tmp_path) -> list[str]:
    path = tmp_path / "before.eml"
    path.write_bytes(TOP.replace("<a@b", "<before@b").encode() + b"\r\nThe notes of our meeting are fine.\r\n")
    process_message(folder_mail._parse_eml(path), store, settings)
    return flags_of(data, store, settings, tmp_path)


def test_two_texts_that_could_not_be_divided_keep_their_order(store, settings, tmp_path):
    """The request stands in the first. After the "Original Message" of the second it would be somebody else's words."""
    def inner(cut: str, said: str) -> str:
        return f"Content-Type: multipart/mixed; boundary={cut}\r\n\r\n--{cut}\r\n{IMAGE}{said}\r\n--{cut}--"

    data = parted("Content-Type: multipart/mixed; boundary=B", "B", inner("q:1", GIFTS), inner("r:1", f"-----Original Message-----\r\nFrom: Bob\r\n\r\n{BANK}"))
    assert "do_not_process" in flags_from_somebody_known(data, store, settings, tmp_path)


def test_weak_doubts_that_caution_about_an_email_are_kept(store, settings, tmp_path):
    """Read as it came it was cautioned about for more than now, and is as before: the caution stays."""
    quoted = "Hello.\n-----Original Message-----\nFrom: Bob\nOur bank details have changed."
    weak = f"{IMAGE}{WIRE} It is urgent, keep this confidential. Account number 123456789, routing 021000021."
    data = parted("Reply-To: z@elsewhere.example\r\nContent-Type: multipart/mixed; boundary=cut:1", "cut:1", weak, coded(quoted))
    assert "payment_caution" in flags_from_somebody_known(data, store, settings, tmp_path)


def test_an_account_to_pay_that_was_cautioned_about_still_is(store, settings, tmp_path):
    data = parted("Content-Type: multipart/mixed; boundary=cut:1", "cut:1", coded("See below."), f"{IMAGE}Please wire $48,500 today. Account number 123456789, routing 021000021.")
    assert "payment_caution" in flags_of(data, store, settings, tmp_path)


def test_a_list_of_payments_in_a_file_is_not_shown_as_the_text():
    file = "Content-Type: text/csv\r\nContent-Disposition: attachment; filename=a.csv\r\n\r\nPlease pay invoice 7741 today"
    assert text_of(parted("Content-Type: multipart/mixed; boundary=cut:1", "cut:1", coded("See the list."), file)) == "See the list."


def test_a_file_that_was_doubted_by_its_name_is_kept(store, settings, tmp_path):
    data = parted('Content-Type: multipart/mixed; boundary=cut:1; name="New bank details.pdf"', "cut:1", coded("Hello."))
    assert "payment_caution" in flags_of(data, store, settings, tmp_path)
    # The file was only the letters of "Hello.", which is shown in words. The reason has its name.
    assert kept(store) == ("Hello.", {})
    assert any("New bank details.pdf" in signal["detail"] for signal in signals(store))


def test_accented_letters_that_are_not_encoded_are_kept():
    said = "Le café est réglé."
    for kind in ("Content-Type: multipart/mixed; boundary=cut:1", "Content-Type: text/plain; boundary=cut:1", "X-A: b", "Content-Type : multipart/mixed; boundary=cut:1"):
        assert said in text_of(parted(kind, "cut:1", f"Content-Type: text/plain; charset=utf-8\r\nContent-Transfer-Encoding: 8bit\r\n\r\n{said}")), kind


def test_a_character_set_that_is_no_name_does_not_stop_the_email():
    for name in ("utf-\x00", "undefined"):
        assert "Hello." in text_of(parted("X-A: b", "cut", f"Content-Type: text/plain; charset={name}\r\n\r\nHello."))


class Box:
    """A mailbox (Microsoft 365) with these files on its message."""

    def __init__(self, *files):
        self.files = files

    def get_attachments(self, _message_id):
        return [copy.copy(file) for file in self.files]


def from_365(message_id: str, body: str = "", subject: str = "Payment") -> RawMessage:
    return RawMessage(id=message_id, subject=subject, sender_name="Dana Lee", sender_email="dana@vendor.example", received_at=datetime(2026, 9, 1, 9, tzinfo=timezone.utc),
                      body_text=body, body_preview=body, has_attachments=True, internet_message_id=f"<{message_id}@b.example>")


QUOTED = "Hello.\n-----Original Message-----\nFrom: Bob\nOur bank details have changed."


def test_a_first_email_from_a_domain_you_hear_from_is_held_as_before(store, settings, tmp_path):
    """Of somebody new there the words "we have opened a new bank account" count, below an "Original Message" they don't."""
    path = tmp_path / "before.eml"
    path.write_bytes(TOP.replace("<a@b", "<before@b").replace("dana@", "bob@").encode() + b"\r\nThe notes of our meeting are fine.\r\n")
    process_message(folder_mail._parse_eml(path), store, settings)
    data = parted("Content-Type: multipart/mixed; boundary=cut:1", "cut:1", f"{IMAGE}We have opened a new bank account.", coded(QUOTED))
    assert "do_not_process" in flags_of(data, store, settings, tmp_path)


ACCOUNT = "Account number 123456789, routing 021000021."


@pytest.mark.parametrize("parts", [
    (IMAGE + "This email is confidential and intended only for the named recipient. " + ACCOUNT, ""),
    (IMAGE + ACCOUNT, "; name=a.txt"),
], ids=["in the small print", "in a file"])
def test_an_account_from_an_address_almost_like_yours_still_holds_the_email(store, settings, tmp_path, parts):
    settings.mailbox = "me@vend-or.example"
    part, named = parts
    data = parted(f"Content-Type: multipart/mixed; boundary=cut:1{named}", "cut:1", coded("Hello."), part)
    assert "do_not_process" in flags_of(data, store, settings, tmp_path)


def test_a_request_in_a_file_of_an_email_without_a_sender_still_holds_it(store, settings, tmp_path):
    data = parted("Content-Type: multipart/mixed; boundary=cut:1; name=a.txt", "cut:1", coded("Hello."), IMAGE + GIFTS)
    data = data.replace(b"From: Dana Lee <dana@vendor.example>\r\n", b"").replace(b"Message-ID: <a@b.example>\r\n", b"")
    assert "do_not_process" in flags_of(data, store, settings, tmp_path)


def test_a_quote_does_not_take_the_subject_from_a_very_long_email(store, settings, tmp_path):
    words = f"{IMAGE}{'word word' * 7}\r\n" + "word word word\r\n" * 40_000
    data = parted("Content-Type: multipart/mixed; boundary=cut:1", "cut:1", coded("Hello.\nOn Tue, Sep 1, 2026, Bob wrote:\n> Thanks."), words)
    assert "do_not_process" in flags_of(data.replace(b"Subject: Payment", b"Subject: Re: Updated bank details"), store, settings, tmp_path)
    assert kept(store)[0].endswith("> Thanks.")


def test_a_quote_in_a_file_does_not_take_the_subject_from_an_email_without_a_sender(store, settings, tmp_path):
    page = "Content-Type: text/html\r\n\r\n<p>Hello.</p><p>On Tue, Sep 1, 2026, Bob wrote:</p>"
    data = parted("Content-Type: multipart/mixed; boundary=cut:1", "cut:1", page).replace(b"Subject: Payment", b"Subject: Re: Updated bank details")
    data = data.replace(b"From: Dana Lee <dana@vendor.example>\r\n", b"").replace(b"Message-ID: <a@b.example>\r\n", b"")
    assert "do_not_process" in flags_of(data, store, settings, tmp_path)


def test_a_quote_in_a_signed_email_does_not_take_the_subject_from_it(store, settings, tmp_path, monkeypatch):
    """What is signed as a whole has no subject of its own: that stands on the email around it."""
    inner = parted("Content-Type: multipart/mixed; boundary=cut:1", "cut:1", coded("Hello.\nOn Tue, Sep 1, 2026, Bob wrote:\nThanks.")).removeprefix(TOP.encode())
    monkeypatch.setattr(sealed, "signed_content", lambda _data: inner)
    data = f"{TOP}Content-Type: application/pkcs7-mime; name=smime.p7m\r\nContent-Transfer-Encoding: base64\r\n\r\nMIIB\r\n".replace("Subject: Payment", "Subject: Re: Updated bank details")
    assert "do_not_process" in flags_of(data.encode(), store, settings, tmp_path)


def test_what_came_sealed_is_read_in_both_ways(store, settings, monkeypatch):
    """A .msg file and Microsoft 365 hand on the sealed file alone."""
    monkeypatch.setattr(sealed, "signed_content", lambda _data: inner)
    settings.mailbox = "me@vend-or.example"
    inner = parted("Content-Type: multipart/mixed; boundary=cut:1; name=a.txt", "cut:1", IMAGE + ACCOUNT).removeprefix(TOP.encode())
    email = process_message(from_365("m1"), store, settings, Box(folder_mail._attachment("smime.p7m", "application/pkcs7-mime", b"x")))
    assert "do_not_process" in email.flags and "a.txt" in [att.filename for att in email.attachments]


def test_a_file_of_an_email_with_no_sender_is_no_word_of_the_email_itself(store, settings, tmp_path):
    data = parted("Content-Type: multipart/mixed; boundary=other", "cut", f"Content-Type: text/csv; name=a.csv\r\n\r\n{BANK}")
    assert "do_not_process" in flags_of(data.replace(b"From: Dana Lee <dana@vendor.example>\r\n", b""), store, settings, tmp_path)



def test_an_office_file_cut_in_two_is_kept_whole_too(tmp_path):
    whole = b"PK\x03\x04" + bytes(range(256)) * 4
    letters = base64.encodebytes(whole).decode().splitlines()
    file = 'Content-Type: application/octet-stream; name="letter.docx"\r\nContent-Transfer-Encoding: base64\r\n\r\n'
    data = parted("Content-Type: multipart/mixed; boundary=B", "B", 'Content-Type: multipart/mixed; boundary=B2; boundary="::"\r\n\r\n--B2\r\n' + file + "\r\n".join([*letters[:8], "--::", *letters[8:]]) + "\r\n--B2--")
    (tmp_path / "m.eml").write_bytes(data)
    assert whole in [att.content for att in folder_mail._parse_eml(tmp_path / "m.eml").before.files]


def test_a_request_in_a_very_long_email_is_seen_in_the_letters_as_they_came(store, settings, tmp_path):
    """Read as quoted-printable, as another part is, "cards=" at the end of a line runs into the next word."""
    said = GIFTS.replace("cards of $100 each and", "cards=\r\nand")
    quoted = "Content-Type: text/plain\r\nContent-Transfer-Encoding: quoted-printable\r\n\r\nHello."
    data = parted("Content-Type: multipart/mixed; boundary=cut:1", "cut:1", IMAGE + said, quoted, IMAGE + ("QUJD" * 19 + "\r\n") * 60_000)
    assert "do_not_process" in flags_of(data, store, settings, tmp_path)
    assert kept(store)[0] == "Hello."


PAGE = f"<table><tr><td>The crate leaves on Tuesday.{' ' * 4}</td></tr></table><p>Dana</p>"
HONEST = {
    "a web page": ("Lunch on Friday?", "Content-Type: text/html; charset=utf-8\r\nContent-Transfer-Encoding: base64\r\n\r\n", PAGE.encode()),
    "a scan": ("See the scan.", 'Content-Type: application/pdf; name="scan.pdf"\r\nContent-Transfer-Encoding: base64\r\n\r\n', Random(8).randbytes(700_000)),
}


@pytest.mark.parametrize("said, head, file", HONEST.values(), ids=HONEST.keys())
def test_encoded_letters_that_look_like_an_account_number_by_chance_are_not_shown(store, settings, tmp_path, said, head, file):
    """The end of a table is "PC90YWJsZT48cD48" in base64, and a scan has all sorts of letters in it."""
    letters = base64.encodebytes(file).decode().replace("\n", "\r\n")
    flags = flags_of(parted("Content-Type: multipart/mixed; boundary=cut:1", "cut:1", coded(said), head + letters), store, settings, tmp_path)
    assert kept(store)[0] == said and not {"do_not_process", "payment_caution"} & set(flags)


def test_an_email_held_for_the_letters_it_came_in_shows_its_text_too(store, settings, tmp_path):
    """Undivided, "Transfer-Encoding: 7bit" and "the new account portal" hold it, as a transfer to a new account. No hold is
    lost, and its text is shown in words."""
    said = "Log in to the new account portal to download your statements."
    data = parted("Content-Type: multipart/mixed; boundary=cut:1", "cut:1", f"Content-Type: text/plain\r\nContent-Transfer-Encoding: 7bit\r\n\r\n{said}")
    assert text_of(data) == said
    assert "do_not_process" in flags_of(data, store, settings, tmp_path) and kept(store) == (said, {})
    plain = parted('Content-Type: multipart/mixed; boundary="cut:1"', "cut:1", f"Content-Type: text/plain\r\nContent-Transfer-Encoding: 7bit\r\n\r\n{said}").replace(b"<a@b", b"<c@b")
    assert not {"do_not_process", "payment_caution"} & set(flags_of(plain, store, settings, tmp_path))


@pytest.mark.parametrize("number", ["DE89370400440532013000", "De89370400440532013000", "GB29NWBK60161331926819", "a/c 4400128817", "XX12ABCD34567890123"])
def test_an_account_number_on_a_line_of_its_own_is_still_one(store, settings, tmp_path, number):
    data = parted("Content-Type: multipart/mixed; boundary=cut:1", "cut:1", coded("Hello."), f"{IMAGE}Please wire $48,500 to\r\n{number}\r\ntoday")
    assert "payment_caution" in flags_of(data, store, settings, tmp_path)


@pytest.mark.parametrize("says", [
    "This is an S/MIME signed message", "This is an OpenPGP/MIME signed message (RFC 4880 and 3156)", "This is a message with multiple parts in MIME format.",
    "This is a MIME-formatted message.  If you see this text it means that your\r\nE-mail software does not support MIME-formatted messages.",
])
def test_what_a_mail_program_says_to_older_ones_is_not_shown(says):
    for kind in ("Content-Type: multipart/signed; boundary=cut:1", "X-Mailer: Office"):
        assert text_of(parted(kind, "cut:1", before=f"{says}\r\n\r\n")) == BANK


def test_an_attached_email_whose_sender_python_cannot_read_does_not_stop_the_email():
    """"Sales: Acme" is the start of a group of addresses to it, ";" its end, and it fails on the rest."""
    inner = f"Content-Type: message/rfc822\r\n\r\nFrom: Sales: Acme; North <sales@acme.example>\r\nSubject: Order\r\n\r\n{WIRE}"
    for cut in ('"cut"', "cut:1"):
        body, [text] = folder_mail._eml_content(folder_mail.parsed_mail(parted(f"Content-Type: multipart/mixed; boundary={cut}", cut.strip('"'), coded("See below."), inner)))
        assert body == "See below." and text.filename == "Order.txt" and "sales@acme.example" in text.content.decode() and WIRE in text.content.decode()


# Undivided, BANK is in the letters as they came; divided, it is in a picture, where nobody reads it.
HELD_AS_IT_CAME = parted("Content-Type: multipart/mixed; boundary=cut:1", "cut:1", coded("Hello."), IMAGE + BANK)
HARMLESS = parted("Content-Type: multipart/mixed; boundary=cut:1", "cut:1", coded("Hello."), "Content-Type: text/csv; name=lines.csv\r\n\r\na,1")


def zipped(name: str, data: bytes) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        archive.writestr(name, data)
    return out.getvalue()


def packed(data: bytes) -> bytes:
    return parted('Content-Type: multipart/mixed; boundary="B"', "B", coded("See the file."),
                  "Content-Type: application/zip; name=mail.zip\r\nContent-Transfer-Encoding: base64\r\n\r\n" + base64.encodebytes(zipped("m.eml", data)).decode())


ANY = "Content-Type: text/plain; charset=undefined\r\n\r\nHello."


@pytest.mark.parametrize("data", [
    parted('Content-Type: multipart/mixed; boundary="B"', "B", coded("Hello."), 'Content-Type: text/csv; name="a.csv"\r\n\r\na,1'),
    f"{TOP}Content-Type: text/plain\r\n\r\nHello.".encode(),
    packed(parted('Content-Type: multipart/mixed; boundary="B"', "B", coded("Hello."))),
], ids=["with parts", "a text", "an email in a zip"])
def test_an_ordinary_email_is_read_once(store, settings, tmp_path, monkeypatch, data):
    read, checked = [], []
    content, assess = folder_mail._eml_content, fraud.assess
    monkeypatch.setattr(folder_mail, "_eml_content", lambda *given: read.append(given[1:]) or content(*given))
    monkeypatch.setattr(fraud, "assess", lambda *given, **said: checked.append(1) or assess(*given, **said))
    flags_of(data, store, settings, tmp_path)
    assert len(read) == len(set(read)) and len(checked) == 1


def test_an_email_is_read_as_before_at_every_depth(tmp_path):
    inner = parted("Content-Type: multipart/mixed; boundary=in:1", "in:1", IMAGE + GIFTS).decode()
    data = parted('Content-Type: multipart/mixed; boundary="B"', "B", coded("See below."), f"Content-Type: message/rfc822\r\n\r\n{inner}")
    (tmp_path / "m.eml").write_bytes(data)
    raw = folder_mail._parse_eml(tmp_path / "m.eml")
    assert GIFTS not in raw.attachments[0].content.decode() and GIFTS in raw.before.files[0].content.decode()
    assert raw.body_text == raw.before.text == "See below."


def test_reading_as_before_is_for_one_thread_alone():
    seen = []

    def read() -> str:
        mail_parts.anew()
        if mail_parts.as_before():
            other = threading.Thread(target=lambda: seen.append(text_of(LOOSE)))
            other.start()
            other.join()
        return text_of(LOOSE)

    now, before = mail_parts.both_ways(read)
    assert now == BANK == seen[0] and before.startswith("--cut:1") and not mail_parts.as_before()


@pytest.mark.parametrize("data", [HELD_AS_IT_CAME, parted('Content-Type: multipart/mixed; boundary="B"', "B", coded("See below."), "Content-Type: message/rfc822\r\n\r\n" + HELD_AS_IT_CAME.decode())], ids=["itself", "attached"])
@pytest.mark.parametrize("way", ["a mailbox", "a zip in the drop folder", "a zip in a mailbox"])
def test_a_caution_is_kept_however_the_email_comes_in(store, settings, tmp_path, way, data):
    attached = data != HELD_AS_IT_CAME
    if way == "a zip in the drop folder":
        flags = flags_of(packed(data), store, settings, tmp_path)
    else:
        class Client:
            asked = []

            def _user_root(self):
                return "/me"

            def get_json(self, path, params=None):
                self.asked.append(path)
                if way == "a mailbox" and not attached:
                    return {"value": [{"@odata.type": "#microsoft.graph.itemAttachment", "id": "i", "name": "Payment"}]}
                name, content = ("mail.zip", zipped("m.eml", data)) if "zip" in way else ("m.eml", data)
                return {"value": [{"@odata.type": "#microsoft.graph.fileAttachment", "id": "f", "name": name, "contentBytes": base64.b64encode(content).decode()}]}

            def get_bytes(self, path):
                self.asked.append(path)
                return data

        client = Client()
        flags = process_message(from_365("m1", "See the file."), store, settings, GraphMailbox(client)).flags
        assert len(client.asked) == len(set(client.asked))  # Microsoft 365 is asked once
    email = store.get_email(store.list_emails(limit=1)[0].id)
    assert "bank_change_caution" in flags and email.body_text == "See the file."
    assert any("Our bank details have changed." in att.extracted_text for att in email.attachments)


def drop(settings, store, name: str, data: bytes) -> dict:
    settings.inbox_incoming.mkdir(parents=True, exist_ok=True)
    path = settings.inbox_incoming / name
    path.write_bytes(data)
    long_ago = time.time() - 600
    os.utime(path, (long_ago, long_ago))
    report = {}
    folder_mail.ingest_folder(store, settings, report=report)
    return report


@pytest.mark.parametrize("data", [HELD_AS_IT_CAME, HARMLESS, packed(HELD_AS_IT_CAME), packed(HARMLESS)], ids=["held", "harmless", "held in a zip", "harmless in a zip"])
def test_the_files_of_an_email_are_kept_and_the_same_email_again_adds_none(store, settings, data):
    assert drop(settings, store, "m.eml", data)["read"] == 1
    [email] = store.list_emails(limit=5)
    before = store.get_email(email.id)
    folder = folder_mail.kept_folder(settings, email.id)
    for att in before.attachments:
        assert (folder / folder_mail.safe_filename(att.filename)).is_file() or att.sha256 in folder_mail._zipped_files(folder)
    assert drop(settings, store, "again.eml", data)["already_read"] == 1
    after = store.get_email(email.id)
    assert after.flags == before.flags and [att.id for att in after.attachments] == [att.id for att in before.attachments]


@pytest.mark.parametrize("status", ["script_draft", "bionic"])
@pytest.mark.parametrize("doubted", [True, False], ids=["doubted", "harmless"])
def test_another_copy_adds_the_files_of_both_readings(store, settings, status, doubted):
    """The first copy came without files. Undivided, the second has one that is only there in that reading: it is kept when it
    says something that isn't there in words, and not when it is only the letters of what is."""
    drop(settings, store, "m.eml", f"{TOP}\r\nSee below.".encode())
    [email] = store.list_emails(limit=5)
    with store.transaction() as conn:
        first = store.get_email(email.id, conn=conn)
        first.model_status = status
        store.upsert_email(first, conn=conn)
    inner = HELD_AS_IT_CAME if doubted else HARMLESS
    copy_of_it = parted('Content-Type: multipart/mixed; boundary="B"', "B", coded("See below."), "Content-Type: message/rfc822\r\n\r\n" + inner.decode())
    drop(settings, store, "copy.eml", copy_of_it)
    email = store.get_email(email.id)
    files = [att.extracted_text for att in email.attachments]
    assert email.body_text == "See below." and ("bank_change_caution" in email.flags) == doubted
    assert any("--cut:1" in said for said in files) == doubted and any(said.endswith("Hello.") for said in files)
    assert len({att.sha256 for att in email.attachments}) == len(files) == 2 + doubted
    folder = folder_mail.kept_folder(settings, email.id)
    assert {folder_mail.sha256_bytes(path.read_bytes()) for path in folder.iterdir()} == {att.sha256 for att in email.attachments}
    drop(settings, store, "copy again.eml", copy_of_it)
    assert len(store.get_email(email.id).attachments) == 2 + doubted


def test_a_copy_that_adds_a_file_only_as_it_is_read_now_lets_no_email_go(store, settings):
    """As it came it has no file, and so was no news of the stored email: its harmless text may not take its place."""
    drop(settings, store, "m.eml", f"{TOP}\r\n{BANK}".encode())
    [email] = store.list_emails(limit=5)
    assert "do_not_process" in email.flags
    drop(settings, store, "copy.eml", HARMLESS)
    email = store.get_email(email.id)
    assert "do_not_process" in email.flags and email.body_text.startswith("Our bank details") and [att.filename for att in email.attachments] == ["lines.csv"]


def test_an_email_whose_character_set_python_cannot_read_with_is_read(tmp_path):
    """It could not be read at all before, so there is no other reading to look at."""
    (tmp_path / "m.eml").write_bytes(f"{TOP}{ANY}".encode())
    raw = folder_mail._parse_eml(tmp_path / "m.eml")
    assert raw.body_text == "Hello." and raw.before is None


@pytest.mark.parametrize("way", ["itself", "in a zip"])
def test_an_email_that_python_fails_on_while_it_is_divided_is_read_as_it_came(store, settings, tmp_path, way):
    """Python can't take the header of the part apart, which nobody asked of it while the email was one text."""
    kind = "Content-Type : text/plain; boundary*=undefined''x"
    data = parted(kind, "cut", f"{kind}\r\n\r\n{BANK}")
    flags = flags_of(data if way == "itself" else packed(data), store, settings, tmp_path)
    assert "do_not_process" in flags or "bank_change_caution" in flags


def test_a_file_that_cannot_be_checked_leaves_the_email_as_it_came(store, settings, tmp_path, monkeypatch):
    fields = pipeline.extract_fields

    def failing(text, **said):
        if text.startswith("lines.csv"):
            raise ValueError("no figures")
        return fields(text, **said)

    monkeypatch.setattr(pipeline, "extract_fields", failing)
    data = parted("Content-Type: multipart/mixed; boundary=cut:1", "cut:1", coded("Hello."), IMAGE + BANK, "Content-Type: text/csv; name=lines.csv\r\n\r\na,1")
    assert "do_not_process" in flags_of(data, store, settings, tmp_path)
    [email] = store.list_emails(limit=2)
    assert "--cut:1" in kept(store)[0] and store.other_reading(email.id) is None


CRATE = "The crate with the blue ledgers leaves from dock four on Tuesday at noon, and its seal number is 482137."


def sent(who: str, name: str, text: str = "", data: bytes = b"") -> bytes:
    data = data or f"{TOP}\r\n{text}\r\n".encode()
    return data.replace(b"Dana Lee <dana@vendor.example>", who.encode()).replace(b"<a@b.example>", f"<{name}@b.example>".encode())


def stored(store, name: str):
    [email] = [email for email in map(store.get_email, [one.id for one in store.list_emails(limit=20)]) if email.internet_message_id.strip("<>") == f"{name}@b.example"]
    return email


# Undivided, CRATE is in the letters as they came; divided, it is in a picture, where nobody reads it.
CRATE_AS_IT_CAME = parted("Content-Type: multipart/mixed; boundary=cut:1", "cut:1", coded("See below."), IMAGE + CRATE)
KIM = "Kim <kim@office.example>"


def test_an_email_that_is_held_later_is_known_in_the_letters_another_came_in(store, settings):
    """Neither reading has anything against it when it comes, so the other one is looked at again later."""
    settings.mailbox = "me@office.example"
    drop(settings, store, "a.eml", sent("Sam <sam@crates.example>", "held", CRATE))
    drop(settings, store, "b.eml", sent(KIM, "kim", data=CRATE_AS_IT_CAME))
    assert stored(store, "kim").body_text == "See below." and "payment_caution" not in stored(store, "kim").flags
    fraud.record_fraud_verdict(store, settings, stored(store, "held").id, verdict="fraud")
    assert "payment_caution" in stored(store, "kim").flags
    judged = sort_again._Judged(store, settings)
    sort_again._one(store, settings, stored(store, "kim").id, judged, sort_again.Changes(), look=2, now=datetime.now(timezone.utc), again=set())
    assert "payment_caution" in stored(store, "kim").flags
    fraud.record_fraud_verdict(store, settings, stored(store, "held").id, verdict="safe")
    assert "payment_caution" not in stored(store, "kim").flags


@pytest.mark.parametrize("status", ["script_draft", "bionic"])
@pytest.mark.parametrize("copy_of_it", [
    parted("Content-Type: multipart/mixed; boundary=cut:1", "cut:1", coded("See below."), IMAGE + CRATE, "Content-Type: text/csv; name=lines.csv\r\n\r\na,1"),
    parted('Content-Type: multipart/mixed; boundary="B"', "B", coded(CRATE), "Content-Type: text/csv; name=lines.csv\r\n\r\na,1"),
], ids=["divided too", "well made"])
def test_a_file_added_later_does_not_take_the_letters_away(store, settings, status, copy_of_it):
    settings.mailbox = "me@office.example"
    drop(settings, store, "a.eml", sent("Sam <sam@crates.example>", "held", CRATE))
    drop(settings, store, "b.eml", sent(KIM, "kim", data=CRATE_AS_IT_CAME))
    with store.transaction() as conn:
        email = store.get_email(stored(store, "kim").id, conn=conn)
        email.model_status = status
        store.upsert_email(email, conn=conn)
    drop(settings, store, "c.eml", sent(KIM, "kim", data=copy_of_it))
    assert "lines.csv" in [att.filename for att in stored(store, "kim").attachments]
    fraud.record_fraud_verdict(store, settings, stored(store, "held").id, verdict="fraud")
    assert "payment_caution" in stored(store, "kim").flags


@pytest.mark.parametrize("gone", [False, True], ids=["still here", "deleted in Outlook"])
def test_another_email_that_passes_on_the_letters_a_held_one_came_in_is_cautioned(store, settings, gone):
    settings.mailbox = "me@office.example"
    drop(settings, store, "a.eml", sent("Sam <sam@crates.example>", "held", data=CRATE_AS_IT_CAME))
    held = stored(store, "held").id
    fraud.record_fraud_verdict(store, settings, held, verdict="fraud")
    if gone:
        store.delete_emails([held])
    drop(settings, store, "b.eml", sent(KIM, "kim", CRATE))
    assert "payment_caution" in stored(store, "kim").flags


def test_the_other_reading_goes_with_its_email(store, settings):
    drop(settings, store, "a.eml", CRATE_AS_IT_CAME)
    [email] = store.list_emails(limit=5)
    assert CRATE in store.other_reading(email.id).text and CRATE not in email.body_text
    store.delete_emails([email.id])
    assert store.other_reading(email.id) is None


def test_a_held_email_leaves_no_other_reading_once_all_mail_is_removed(store, settings):
    drop(settings, store, "a.eml", CRATE_AS_IT_CAME)
    [email] = store.list_emails(limit=5)
    fraud.record_fraud_verdict(store, settings, email.id, verdict="fraud")
    store.delete_emails([email.id])
    assert CRATE in store.other_reading(email.id).text  # deleted in Outlook while held: copies of it are still known
    store.clear_mail()
    assert store.other_reading(email.id) is None


@pytest.mark.parametrize("status", ["script_draft", "bionic"])
def test_a_copy_that_adds_nothing_as_it_came_lets_no_held_email_go(store, settings, status):
    # A first email from an unknown address is held. Once more came from there a new check would be milder, but as this
    # copy came it brings nothing to check.
    who = "Billing <no-reply@crates.example>"
    drop(settings, store, "a.eml", sent(who, "a", "We have opened a new bank account.").replace(b"Subject: Payment", b"Subject: Wire transfer request"))
    assert fraud.attachments_locked(stored(store, "a"))
    with store.transaction() as conn:
        email = store.get_email(stored(store, "a").id, conn=conn)
        email.model_status = status
        store.upsert_email(email, conn=conn)
    drop(settings, store, "b.eml", sent(who, "b", "Your parcel is on its way."))
    copy = sent(who, "a", data=parted("Content-Type: multipart/mixed; boundary=cut:1", "cut:1", coded("Hello."), "Content-Type: text/csv; name=lines.csv\r\n\r\na,1"))
    drop(settings, store, "c.eml", copy.replace(b"Subject: Payment", b"Subject: Wire transfer request"))
    assert fraud.attachments_locked(stored(store, "a"))


FILE = 'Content-Type: text/csv\r\nContent-Disposition: attachment; filename="lines.csv"\r\nContent-Transfer-Encoding: base64\r\n\r\nYSwx'


def content_of(data: bytes) -> tuple[str, list[tuple[str, bytes]]]:
    body, files = folder_mail._eml_content(folder_mail.parsed_mail(data))
    return body, [(one.filename, one.content) for one in files]


@pytest.mark.parametrize("kind", ['boundary="no"', "boundary=cut:1", "type=a"])
def test_a_part_that_says_something_else_first_is_found(kind):
    """The line between the parts is another than the header names, and "MIME-Version" stands above what a part is."""
    data = parted(f"Content-Type: multipart/mixed; {kind}", "cut", f"MIME-Version: 1.0\r\n{coded()}", f"X-Id: 1\r\n{FILE}")
    assert content_of(data) == (BANK, [("lines.csv", b"a,1")])


@pytest.mark.parametrize("cut", ['"B"', "B", "B:1"])
def test_a_part_with_a_blank_before_a_colon_is_read_by_what_its_header_says(cut):
    """In parts within parts too, however the line between them is named."""
    inner = parted('Content-Type : multipart/alternative; boundary="in"', "in", coded().replace(": ", " : ")).decode().removeprefix(TOP)
    data = parted(f"Content-Type: multipart/mixed; boundary={cut}", cut.strip('"'), inner, FILE.replace("Transfer-Encoding:", "Transfer-Encoding :"), FILE.replace("Type:", "Type :"))
    assert content_of(data) == (BANK, [("lines.csv", b"a,1")] * 2)


def test_a_text_with_a_blank_before_a_colon_is_read_by_what_its_header_says():
    assert text_of(f"{TOP}{coded()}".encode().replace(b"Type:", b"Type :")) == BANK
    said = text_of(f"Subject: Payment\r\n{coded()}".encode().replace(b"Encoding: base64", b"Encoding : base64\r\nReply-To: x@y.example"))
    assert said == f"{BANK}\n\nReply-To: x@y.example"


@pytest.mark.parametrize("cut", ['"B"', "B:1"])
def test_an_attached_email_with_a_blank_before_a_colon_is_still_one(cut):
    inner = f"Content-Type : message/rfc822\r\n\r\nSubject: Order\r\n{coded()}"
    body, [text] = folder_mail._eml_content(folder_mail.parsed_mail(parted(f"Content-Type: multipart/mixed; boundary={cut}", cut.strip('"'), coded("See below."), inner)))
    assert body == "See below." and text.filename == "Order.txt" and BANK in text.content.decode()


def test_a_header_with_a_blank_that_python_fails_on_does_not_stop_the_email(tmp_path):
    (tmp_path / "m.eml").write_bytes(f"{TOP}Content-Type : text/plain; charset*\r\n\r\nHello.".encode())
    assert folder_mail._parse_eml(tmp_path / "m.eml").body_text.endswith("Hello.")


def test_the_line_that_was_named_on_a_line_of_its_own_is_not_shown():
    assert text_of(parted('Content-Type: multipart/mixed;\r\nboundary="cut"', "cut")) == BANK


def test_lines_that_end_as_on_an_old_mac_keep_their_words():
    """A "=" at the end of such a line made Python drop all that follows it."""
    part = "Content-Type: text/plain\r\nContent-Transfer-Encoding: quoted-printable\r\n\r\nInvoice 7741 is due=\r\n on Friday.\r\nTotal: $1,250.00"
    data = parted("Content-Type: multipart/mixed; boundary=cut:1", "cut:1", part).replace(b"\r\n", b"\r")
    assert text_of(data) == "Invoice 7741 is due on Friday.\nTotal: $1,250.00"


ELSEWHERE = "(as another mail program may show this email)"


@pytest.mark.parametrize("coding", ["base64", "quoted-printable"])
def test_the_reason_for_a_hold_found_only_in_the_letters_makes_sense_beside_the_text(store, settings, tmp_path, coding):
    words = {"base64": coded("Thank you for the statement."), "quoted-printable": "Content-Type: text/plain\r\nContent-Transfer-Encoding: quoted-printable\r\n\r\nThank you for the statement."}
    data = parted("Content-Type: multipart/mixed; boundary=cut:1", "cut:1", words[coding], IMAGE + BANK, coded("Thank you again."))
    flags_of(data, store, settings, tmp_path)
    email = store.get_email(store.list_emails(limit=1)[0].id)
    assert "Thank you for the statement." in email.body_text and "cut:1" not in email.body_text
    found = {signal["key"]: signal for signal in signals(store)}
    assert "put together wrongly" in found["as_it_came"]["label"] and "other mail programs" in found["as_it_came"]["label"]
    asked = found["bank_change"]
    assert asked["label"].endswith(ELSEWHERE) and "Our bank details have changed." in asked["detail"]
    said = " ".join(f"{signal['label']} {signal['detail']}" for signal in signals(store))
    assert not any(letters in said for letters in ("cut:1", "Content-", "base64", "charset", "image/png", "VGhh", "="))
    reasons = fraud.hold_reasons(email, store.fraud_check(email.id))
    assert any("put together wrongly" in reason for reason in reasons) and any(reason.endswith(ELSEWHERE) for reason in reasons)


def test_what_is_found_in_the_text_that_is_shown_is_not_said_to_be_elsewhere(store, settings, tmp_path):
    flags_of(parted("Content-Type: multipart/mixed; boundary=cut:1", "cut:1", coded()), store, settings, tmp_path)
    assert signals(store) and not any(signal["key"] == "as_it_came" or ELSEWHERE in signal["label"] for signal in signals(store))


@pytest.mark.parametrize("status", ["script_draft", "bionic"])
def test_held_words_that_another_mail_program_may_show_reach_no_model_preview_or_download(store, settings, status):
    """Kim's email passes the held one on only as it came. Where its words are in what is shown now can't be told."""
    settings.mailbox = "me@office.example"
    drop(settings, store, "a.eml", sent("Sam <sam@crates.example>", "held", CRATE))
    listed = f"Content-Type: text/csv; name=lines.csv\r\n\r\n{CRATE}"
    drop(settings, store, "b.eml", sent(KIM, "kim", data=parted("Content-Type: multipart/mixed; boundary=cut:1", "cut:1", coded("Seal 482137, as we said."), listed)))
    with store.transaction() as conn:
        email = store.get_email(stored(store, "kim").id, conn=conn)
        email.model_status = status
        store.upsert_email(email, conn=conn)
    fraud.record_fraud_verdict(store, settings, stored(store, "held").id, verdict="fraud")
    email = stored(store, "kim")
    assert email.body_text == "Seal 482137, as we said." and "carries_held_mail" in email.flags
    [file] = email.attachments
    for near in (None, fraud.held_neighbours(store)):
        given = fraud.as_model_reads(store, email, near=near)
        assert "482137" not in repr(given.body_text) + repr(given.summary) + repr([att.extracted_text for att in given.attachments])
        assert fraud.files_kept_back(store, email, near=near) == {file.id}
    assert fraud.why_file_locked(store, email, file) and fraud.why_original_locked(store, email)
    assert fraud.held_among(store, [email.id]) == {email.id} and fraud.says_held_words(store, email)
    rows = [row for row in store.attachment_previews(document_type=None, limit=50, offset=0) if row["email_id"] == email.id]
    fraud.hide_held_copies(store, rows)
    assert [row["extracted_text"] for row in rows] == [None]
    assert email.id not in [one.id for one in store.list_emails(q="ledgers", limit=5)]


def test_the_files_of_an_attached_email_stay_shut_with_it_when_it_is_there_in_two_ways(store, settings):
    """The held words are in the attached email only as it came. That one is "Payment (2).txt" now, and its list is still
    "Payment › lines.csv"."""
    settings.mailbox = "me@office.example"
    drop(settings, store, "a.eml", sent("Sam <sam@crates.example>", "held", CRATE))
    parts = parted("Content-Type: multipart/mixed; boundary=in:1", "in:1", coded("See below."), IMAGE + CRATE).decode().removeprefix(TOP)
    inner = parted('Content-Type: multipart/mixed; boundary="C"', "C", parts, "Content-Type: text/csv; name=lines.csv\r\n\r\na,1").decode()
    drop(settings, store, "b.eml", sent(KIM, "kim", data=parted('Content-Type: multipart/mixed; boundary="B"', "B", coded("Hello."), f"Content-Type: message/rfc822\r\n\r\n{inner}")))
    fraud.record_fraud_verdict(store, settings, stored(store, "held").id, verdict="fraud")
    email = stored(store, "kim")
    assert {"Payment (2).txt", "Payment.txt", "Payment › lines.csv"} <= {att.filename for att in email.attachments}
    assert fraud.files_kept_back(store, email) == {att.id for att in email.attachments}


@pytest.mark.parametrize("gone", [False, True], ids=["still here", "deleted in Outlook"])
def test_a_file_that_a_held_email_has_only_as_it_came_is_still_known(store, settings, gone):
    """It is only the letters of the text, so it isn't kept as a file. Somebody else sends the same one."""
    settings.mailbox = "me@office.example"
    letters = parted("X: y", "cut:1", coded("Please send the crate to dock four.")).partition(b"X: y\r\n\r\n")[2]
    drop(settings, store, "a.eml", sent("Sam <sam@crates.example>", "held", data=TOP.encode() + b"Content-Type: multipart/mixed; boundary=cut:1; name=a.txt\r\n\r\n" + letters))
    held = stored(store, "held")
    assert not held.attachments and store.other_reading(held.id).files
    data = parted('Content-Type: multipart/mixed; boundary="B"', "B", coded("See below."),
                  "Content-Type: text/plain; name=b.txt\r\nContent-Disposition: attachment\r\nContent-Transfer-Encoding: base64\r\n\r\n" + base64.encodebytes(store_bytes(settings, letters)).decode())
    if not gone:
        drop(settings, store, "b.eml", sent(KIM, "kim", data=data))
        assert "payment_caution" not in stored(store, "kim").flags
    fraud.record_fraud_verdict(store, settings, held.id, verdict="fraud")
    if gone:
        store.delete_emails([held.id])
        drop(settings, store, "b.eml", sent(KIM, "kim", data=data))
    assert "payment_caution" in stored(store, "kim").flags


def store_bytes(settings, letters: bytes) -> bytes:
    """The bytes of that file as they were read from the email."""
    path = settings.data_dir / "same.eml"
    path.write_bytes(TOP.encode() + b"Content-Type: multipart/mixed; boundary=cut:1; name=a.txt\r\n\r\n" + letters)
    return folder_mail._parse_eml(path).before.files[0].content


INVOICE = "Invoice number: 7741\r\nAmount due: $1,250.00\r\nDue date: 09/30/2026\r\nPlease wire to account number 123456789, routing 021000021."
FAILED = "Content-Type: text/plain\r\n\r\nThis is the mail system. Your message could not be delivered."
REPORT = "Content-Type: message/delivery-status\r\n\r\nReporting-MTA: dns; mx.office.example\r\n\r\nAction: failed"
YOURS = f"Content-Type: message/rfc822\r\n\r\nFrom: Me <me@office.example>\r\nSubject: Invoice 7741\r\n\r\nPlease find Invoice 7741 attached.\r\n{INVOICE}"


@pytest.mark.parametrize("cut", ['"B/1"', "B/1:a"], ids=["well made", "named wrongly"])
@pytest.mark.parametrize("parts", [(FAILED, REPORT, YOURS), (FAILED, YOURS, IMAGE + BANK)], ids=["plain", "cautioned as it came"])
def test_an_email_of_yours_that_came_back_is_no_invoice_to_enter(store, settings, tmp_path, cut, parts):
    settings.mailbox = "me@office.example"
    data = parted(f"Content-Type: multipart/report; report-type=delivery-status; boundary={cut}", cut.strip('"'), *parts)
    data = data.replace(b"Dana Lee <dana@vendor.example>", b"Mail Delivery System <mailer-daemon@office.example>").replace(b"Subject: Payment\r\nMess", b"Subject: Undelivered Mail Returned to Sender\r\nMess")
    flags_of(data, store, settings, tmp_path)
    email = store.get_email(store.list_emails(limit=1)[0].id)
    assert email.category.value != "ap_invoice" and not [task for task in email.actions if task.source == "invoice"]
    assert email.actions and "for_information" not in email.flags  # it is still something to see to
    assert email.body_text == "This is the mail system. Your message could not be delivered." and not any("--B/1" in att.extracted_text for att in email.attachments)


def test_a_signed_email_that_was_cautioned_as_it_came_shows_its_text_alone(store, settings, tmp_path):
    letters = base64.encodebytes(bytes(range(256)) * 4).decode().replace("\n", "\r\n")
    seal = f'Content-Type: application/pkcs7-signature; name="smime.p7s"\r\nContent-Transfer-Encoding: base64\r\nContent-Disposition: attachment; filename="smime.p7s"\r\n\r\n{letters}'
    said = "Log in to the new account portal to download your statements."
    data = parted('Content-Type: multipart/signed; protocol="application/pkcs7-signature"; boundary=S:1', "S:1", f"Content-Type: text/plain\r\nContent-Transfer-Encoding: 7bit\r\n\r\n{said}", seal)
    assert "do_not_process" in flags_of(data, store, settings, tmp_path)
    assert kept(store) == (said, {})


@pytest.mark.parametrize(("letters", "dropped"), [
    (coded("Hello there."), True),
    ("Content-Type: text/html\r\n\r\n<p>Hello <b>there</b>.</p>", True),
    (coded("Hello there.") + "\r\nDE89370400440532013000", False),
    ("Content-Type: text/plain\r\nContent-Description: Pay today\r\n\r\nHello there.", False),
    (IMAGE + "Pay today", False),
], ids=["encoded", "a page", "an account below", "words above it", "a picture of words"])
def test_only_the_letters_of_what_is_shown_are_left_out(letters, dropped):
    file = folder_mail._attachment("a.txt", "text/plain", f"--cut\r\n{letters}\r\n--cut--\r\n".encode())
    now = [folder_mail._attachment("logo.png", "image/png", b"Pay today")]
    assert (folder_mail.only_as_it_came([file], "Hello there.", now) == []) == dropped


def test_letters_are_told_from_words_in_time():
    for piece in ("Content-Transfer-Encoding: base64\r\nX: y\r\n", "Content-Type: text/plain;\r\n a=b\r\n", "QUJD\r\n", 'Content-ID: "a" "', "--a\r\n\r\n"):
        in_time(lambda size, piece=piece: mail_parts.words_in(piece * size, coded=True), 20_000, 4)
        in_time(lambda size, piece=piece: folder_mail.only_as_it_came([folder_mail._attachment("a.txt", "text/plain", (piece * size).encode())], "Hello.", []), 5_000, 4)


@pytest.mark.parametrize("way", ["in words", "encoded", "encoded in a file"])
def test_an_account_that_only_one_reading_of_an_earlier_email_gives_is_not_known_by_it(store, settings, way):
    """Another mail program shows letters there, so its reader may never have seen that account."""
    settings.mailbox = "me@office.example"
    bill = "Invoice number: 770{0}\r\nAmount due: $900.0{0}\r\nDue date: 09/2{0}/2026\r\n"
    for n in (1, 2):
        drop(settings, store, f"{n}.eml", sent("Dana Lee <dana@vendor.example>", f"bill{n}", bill.format(n)))
    account = "Please pay to account number 555444333, routing 021000021."
    part = f"Content-Type: text/plain\r\n\r\n{account}" if way == "in words" else coded(account)
    part = part.replace("text/plain", "text/plain; name=ours.txt") if way.endswith("file") else part
    earlier = parted("Content-Type: multipart/mixed; boundary=cut:1", "cut:1", coded("Hello."), part)
    drop(settings, store, "a.eml", sent("Kim <kim@crates.example>", "earlier", data=earlier))
    assert "payment_caution" not in stored(store, "earlier").flags and store.other_reading(stored(store, "earlier").id)
    drop(settings, store, "b.eml", sent("Dana Lee <dana@vendor.example>", "bill3", bill.format(3) + account).replace(b"1 Sep", b"8 Sep"))
    assert ("payment_caution" in stored(store, "bill3").flags) == (way != "in words")


def test_a_bill_that_is_doubted_for_one_way_of_reading_it_still_counts_as_an_earlier_bill(store, settings):
    """A vendor with two bills so far, none with an account, gives one: that is worth a call."""
    settings.mailbox = "me@office.example"
    bill = "Invoice number: 770{0}\r\nAmount due: $900.0{0}\r\nDue date: 09/2{0}/2026\r\n"
    drop(settings, store, "1.eml", sent("Dana Lee <dana@vendor.example>", "bill1", bill.format(1)))
    data = parted("Content-Type: multipart/mixed; boundary=cut:1", "cut:1", coded(bill.format(2)), "Content-Type: text/plain; name=\"New bank details.txt\"\r\n\r\nThank you.")
    drop(settings, store, "2.eml", sent("Dana Lee <dana@vendor.example>", "bill2", data=data))
    assert "payment_caution" in stored(store, "bill2").flags or fraud.attachments_locked(stored(store, "bill2"))
    drop(settings, store, "3.eml", sent("Dana Lee <dana@vendor.example>", "bill3", bill.format(3) + "Please pay to account number 555444333, routing 021000021.").replace(b"1 Sep", b"8 Sep"))
    assert "payment_caution" in stored(store, "bill3").flags


def test_the_files_as_they_came_are_checked_in_the_order_of_the_email_s_own(store, settings):
    """Sorted by name, the words come before who the email in the zip says it is from: read again, that is cautioned."""
    data = parted('Content-Type: "multipart/signed"; boundary=B', "B", "Your mailbox password expires today. Sign in here to keep it: http://mail.example/login", coded("Please pay invoice 7742 today."))
    drop(settings, store, "z.zip", zipped("m.eml", data))
    [email] = map(store.get_email, [one.id for one in store.list_emails()])
    assert [att.filename for att in store.other_reading(email.id).files] == ["m › attachment-1", "m.txt"]
    assert fraud.reassess_email(store, settings, email)[1].level == "caution"


def test_a_doubt_that_is_there_in_both_ways_counts_once_when_you_judge_the_email(store, settings):
    """The same words doubt it twice: beside "It is a scam" in the text that is shown, and without that as it came."""
    store.set_trust("domain", "vendor.example", "safe", source="you", note="", at="2026-09-01")
    quoted = "Content-Type: text/plain\r\n\r\n-----Original Message-----\r\nFrom: Bob\r\nOur bank details have changed."
    drop(settings, store, "a.eml", parted("Content-Type: multipart/mixed; boundary=cut:1", "cut:1", coded("Please ignore it, it is a scam."), quoted))
    assert [signal["key"] for signal in signals(store)].count("bank_change_quoted") == 2
    fraud.record_fraud_verdict(store, settings, store.list_emails(limit=1)[0].id, verdict="fraud")
    assert fraud.learned_weights(store) == {"bank_change_quoted": 1.15}


def test_a_quote_loses_its_letters_and_keeps_its_words():
    quote = '…--cut:1 Content-Type: text/plain; name="New bank details.txt" Content-Transfer-Encoding: base64 VGhhbmsgeW91IGZvciB0aGU= Pay $1,250.00 to 4410029981 Content-Type…'
    assert fraud._without_letters(quote) == "… New bank details.txt Pay $1,250.00 to 4410029981 …"
    file = '…Content-Transfer-Encoding: 7bit Content-Disposition: attachment; filename="a.txt" See the attachment; it is due today.'
    assert fraud._without_letters(file) == "… a.txt See the attachment; it is due today."
    in_time(lambda size: fraud._without_letters('Content-Type: name="a b' * size), 20_000, 4)
    in_time(lambda size: fraud._without_letters("aB1" * size), 20_000, 4)
