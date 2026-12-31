"""An email whose header names the line between its parts wrongly is read as the mail program shows it, by the lines that
really stand in it: else a payment-fraud request in base64 is letters and figures to the check, and nobody is warned."""

from __future__ import annotations

import base64
import quopri
import time

import pytest

from controller_inbox import folder_mail, sealed
from controller_inbox.graph import GraphMailbox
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

    source = GraphMailbox.__new__(GraphMailbox)
    source.client = Client()
    [text] = source._item_attachment("m", {"id": "i", "name": "Payment"})
    assert BANK in text.content.decode()


def test_many_wrong_lines_are_looked_at_in_time():
    began = time.process_time()
    deep = "".join(f"--c:{n}\r\nContent-Type: multipart/mixed; boundary=c:{n + 1}\r\n\r\n" for n in range(1, 200))
    assert sealed.GARBLED in text_of(f"{TOP}Content-Type: multipart/mixed; boundary=c:1\r\n\r\n{deep}--c:200\r\n{coded()}{'z' * 70 * 20_000}".encode())
    many = "; ".join(f"boundary={'a ' * 400}" for _ in range(300))
    text_of(f"{TOP}Content-Type: multipart/mixed; {many}\r\n\r\n{'--a a' * 100_000}{'--x--' * 100_000}".encode())
    ended = "".join(f"--B\r\nContent-Type: multipart/mixed; boundary=e{n}\r\n\r\n--e{n}--\r\n" for n in range(2_000))
    text_of(f"{TOP}Content-Type: multipart/mixed; boundary=B\r\n\r\n{ended}{'y' * 2_000_000}".encode())
    assert time.process_time() - began < 6


def test_many_named_lines_are_looked_at_in_time():
    given = "boundary= " * 50 + "a " * 450
    began = time.process_time()
    text_of((f"{TOP}Content-Type: multipart/mixed; boundary=B\r\n\r\n" + f"--B\r\nContent-Type: multipart/mixed; {given}\r\n\r\nHello.\r\n" * 500).encode())
    assert time.process_time() - began < 4


def test_a_long_file_in_an_email_that_is_divided_is_looked_at_in_time():
    """The check looks at the whole email as it came too, as it would have before: that is most of the time."""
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


def test_parts_within_parts_no_header_speaks_of_are_looked_at_in_time():
    began = time.process_time()
    deep = "".join(f"--c{n}\r\nContent-Type : multipart/mixed; boundary=c{n + 1}\r\n\r\n" for n in range(1, 200))
    assert sealed.GARBLED in text_of(f"{TOP}Content-Type : multipart/mixed; boundary=c1\r\n\r\n{deep}--c200\r\n{coded()}{'z' * 70 * 20_000}".encode())
    assert time.process_time() - began < 12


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
    said, files = folder_mail._eml_content(folder_mail.parsed_mail(data))
    assert "We have not changed" not in parts[0] or "We have not changed our bank details." in said + "".join(file.content.decode("latin-1") for file in files)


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


def test_weak_doubts_that_hold_an_email_together_are_kept(store, settings, tmp_path):
    quoted = "Hello.\n-----Original Message-----\nFrom: Bob\nOur bank details have changed."
    weak = f"{IMAGE}{WIRE} It is urgent, keep this confidential. Account number 123456789, routing 021000021."
    data = parted("Reply-To: z@elsewhere.example\r\nContent-Type: multipart/mixed; boundary=cut:1", "cut:1", weak, coded(quoted))
    assert "do_not_process" in flags_from_somebody_known(data, store, settings, tmp_path)


def test_an_account_to_pay_that_was_cautioned_about_still_is(store, settings, tmp_path):
    data = parted("Content-Type: multipart/mixed; boundary=cut:1", "cut:1", coded("See below."), f"{IMAGE}Please wire $48,500 today. Account number 123456789, routing 021000021.")
    assert "payment_caution" in flags_of(data, store, settings, tmp_path)


def test_a_list_of_payments_in_a_file_is_not_shown_as_the_text():
    file = "Content-Type: text/csv\r\nContent-Disposition: attachment; filename=a.csv\r\n\r\nPlease pay invoice 7741 today"
    assert text_of(parted("Content-Type: multipart/mixed; boundary=cut:1", "cut:1", coded("See the list."), file)) == "See the list."


def test_a_file_that_was_doubted_by_its_name_is_kept():
    data = parted('Content-Type: multipart/mixed; boundary=cut:1; name="New bank details.pdf"', "cut:1", coded("Hello."))
    body, files = folder_mail._eml_content(folder_mail.parsed_mail(data))
    assert body == "Hello." and [file.filename for file in files] == ["New bank details.pdf"]


def test_accented_letters_that_are_not_encoded_are_kept():
    said = "Le café est réglé."
    for kind in ("Content-Type: multipart/mixed; boundary=cut:1", "Content-Type: text/plain; boundary=cut:1", "X-A: b", "Content-Type : multipart/mixed; boundary=cut:1"):
        assert said in text_of(parted(kind, "cut:1", f"Content-Type: text/plain; charset=utf-8\r\nContent-Transfer-Encoding: 8bit\r\n\r\n{said}")), kind


def test_a_character_set_that_is_no_name_does_not_stop_the_email():
    for name in ("utf-\x00", "undefined"):
        assert "Hello." in text_of(parted("X-A: b", "cut", f"Content-Type: text/plain; charset={name}\r\n\r\nHello."))
