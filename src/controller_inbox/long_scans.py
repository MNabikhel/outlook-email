"""A long scan doesn't hold up the mail behind it: while mail comes in, the pictures in one file get a minute.

The pages read by then are kept and the rest are marked in the file's text (``NOT_YET``), which says so at its top, so
the file's card, its page and Ask CloseDesk do too. ``read_rest`` reads them once the mail is in, a minute's worth at a
time, each kept as it is read: closed on the way, CloseDesk goes on from there. The email is then filed again from the
whole text, after the fraud check has seen it.
"""

from __future__ import annotations

import contextvars
import io
import json
import logging
import re
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING

from controller_inbox import ocr
from controller_inbox.patterns import when_used

if TYPE_CHECKING:
    from controller_inbox.config import Settings
    from controller_inbox.store import Store

log = logging.getLogger(__name__)

# How long the pictures in one file, and in all the files of one email, are read for while mail comes in. The page being
# read when it ends is finished. The first page of each file is read all the same until the email's time is up.
FILE_SECONDS = 60.0
EMAIL_SECONDS = 180.0
# How long a damaged PDF may take to open.
OPEN_SECONDS = 60.0
# Times CloseDesk may be closed while reading one page before that page is left alone.
TRIES = 3

NOT_YET = "(a picture CloseDesk hasn't read yet)"
LEFT = "(a picture CloseDesk didn't read)"
NO_TEXT = "(no text on this page)"
_WAITING_KEY = "scans_being_read"  # {attachment id: times begun with nothing read}


class Patience:
    """The time the pictures of an email's files still have. ``over``: whether the next page is left for later."""

    def __init__(self, stop: Callable[[], bool] | None, *, file_seconds: float, email_seconds: float, clock: Callable[[], float]) -> None:
        self.stop, self.clock = stop, clock
        self.file_seconds, self.email_seconds = file_seconds, email_seconds
        self.file_from = self.email_from = 0.0

    def next_file(self) -> None:
        self.file_from = 0.0

    def over(self, read: int) -> bool:
        """``read``: how many of the file's pictures were read already."""
        now = self.clock()
        self.email_from = self.email_from or now
        self.file_from = self.file_from or now
        if self.stop is not None and self.stop():
            return True
        return now - self.email_from >= self.email_seconds or (read > 0 and now - self.file_from >= self.file_seconds)


_stop: contextvars.ContextVar[Callable[[], bool] | None] = contextvars.ContextVar("long_scans_stop", default=None)
_patience: contextvars.ContextVar[Patience | None] = contextvars.ContextVar("long_scans_patience", default=None)


@contextmanager
def stopped_by(stop: Callable[[], bool] | None) -> Iterator[None]:
    """The files read inside are left after the page being read once ``stop`` says so."""
    token = _stop.set(stop)
    try:
        yield
    finally:
        _stop.reset(token)


@contextmanager
def mail_coming_in() -> Iterator[None]:
    """The files read inside are one email's, with other mail waiting behind it."""
    token = _patience.set(Patience(_stop.get(), file_seconds=FILE_SECONDS, email_seconds=EMAIL_SECONDS, clock=time.monotonic))
    try:
        yield
    finally:
        _patience.reset(token)


def next_file() -> None:
    if (patience := _patience.get()) is not None:
        patience.next_file()


def over(read: int) -> bool:
    """Whether the file's next picture is left for later. Never for a file read by itself (one dropped in a chat)."""
    patience = _patience.get()
    return patience is not None and patience.over(read)


def stopping() -> bool:
    stop = _stop.get()
    return stop is not None and stop()


class Timed(io.BytesIO):
    """A file's bytes, which stop being given once ``seconds`` have passed (``until`` None: no longer counted)."""

    def __init__(self, data: bytes, seconds: float) -> None:
        super().__init__(data)
        self.until: float | None = time.monotonic() + seconds

    def _still(self) -> None:
        if self.until is not None and (time.monotonic() > self.until or stopping()):
            raise TimeoutError("this file takes too long to open")

    def read(self, *size) -> bytes:
        self._still()
        return super().read(*size)

    def readline(self, *size) -> bytes:
        self._still()
        return super().readline(*size)


# What the file's text says ---------------------------------------------------------------------


def page_ranges(numbers: list[int]) -> str:
    """ "4 to 30", "2, 5 and 7", "1 to 3 and 9"."""
    runs: list[list[int]] = []
    for number in sorted(numbers):
        if runs and number == runs[-1][1] + 1:
            runs[-1][1] = number
        else:
            runs.append([number, number])
    said = [str(first) if first == last else f"{first} {'and' if last == first + 1 and len(runs) == 1 else 'to'} {last}" for first, last in runs]
    if len(said) > 8:
        said = [*said[:8], "more"]
    return said[0] if len(said) == 1 else f"{', '.join(said[:-1])} and {said[-1]}"


def _pages(numbers: list[int]) -> str:
    return f"scanned page{'' if len(numbers) == 1 else 's'} {page_ranges(numbers)}"


def notes(waiting: list[int], left: list[int]) -> list[str]:
    """The lines at the top of a file's text for the pages not read yet, and those that won't be."""
    out = []
    if waiting:
        out.append(f"[CloseDesk hasn't read {_pages(waiting)} yet, so what {'it says' if len(waiting) == 1 else 'they say'} is missing here. "
                   f"It reads {'it' if len(waiting) == 1 else 'them'} once the other mail is in.]")
    if left:
        out.append(f"[CloseDesk didn't read {_pages(left)}. Open the file to see {'it' if len(left) == 1 else 'them'}.]")
    return out


def all_waiting(pages: int) -> str:
    """The text of a picture none of whose pages was read yet."""
    numbers = list(range(1, pages + 1))
    return "\n\n".join([*notes(numbers, []), *(f"[page {number}]\n{NOT_YET}" for number in numbers)])


_NOTE = when_used(r"^\[CloseDesk (?:hasn't|didn't) read scanned pages? [^\]\n]*\]\n*", re.M)
_OCR_NOTE = when_used(r"^\[Scanned pages? ([\d, ]+)(?: and (\d+) more)? read with OCR: check figures against the file\.\]\n*", re.M)


def _sections(text: str) -> tuple[str, list[tuple[int, str]]]:
    """What comes before the first page, and each page's number and text."""
    from controller_inbox.documents import PAGE_MARKER_RE

    marks = []
    for mark in PAGE_MARKER_RE.finditer(text):
        if int(mark.group(1)) == len(marks) + 1:  # one printed on the page itself ("[page 1]" at its foot) starts no page
            marks.append(mark)
    ends = [mark.start() for mark in marks[1:]] + [len(text)]
    return text[: marks[0].start()] if marks else text, [(int(mark.group(1)), text[mark.end() : end].strip()) for mark, end in zip(marks, ends)]


def waits(text: str) -> bool:
    """Whether a file has pictures still to be read."""
    return (text or "").startswith("[CloseDesk hasn't read scanned page")


def waiting_pages(text: str) -> list[int]:
    return [number for number, body in _sections(text)[1] if body.startswith(NOT_YET)]


def with_page(text: str, page: int, read: str | None, *, pdf: bool = True) -> str:
    """The file's text with what was read on ``page`` in the place of its mark (None: it can't be read), and the notes
    at its top put right. A page that isn't there (the text is cut where it is too long to keep) is no longer waited for."""
    from controller_inbox.documents import _SCANNED_NOTE, cap

    head, sections = _sections(text)
    bodies = dict(sections)
    here = bodies.get(page, "").startswith(NOT_YET)
    if here:
        typed = bodies[page][len(NOT_YET) :].strip()
        bodies[page] = f"{LEFT}\n{typed}".strip() if read is None else joined(read, typed) or NO_TEXT
    was = _OCR_NOTE.search(head)
    numbers = {int(number) for number in re.findall(r"\d+", was.group(1))} if was else set()
    if here and read is not None and (read.strip() or not typed):
        numbers.add(page)
    tops = notes([number for number, body in bodies.items() if body.startswith(NOT_YET)],
                 [number for number, body in bodies.items() if body.startswith(LEFT)])
    words = sum(len(body.split()) for body in bodies.values() if body != NO_TEXT)
    if pdf and numbers and not tops and words < 5 * len(bodies):
        tops.append(_SCANNED_NOTE)  # as when it is read at once (documents.pdf_text): open the file
    elif numbers:
        tops.append(read_with_ocr(sorted(numbers), int(was.group(2) or 0) if was else 0))
    if rest := _OCR_NOTE.sub("", _NOTE.sub("", head)).strip():
        tops.append(rest)
    return cap("\n\n".join([*tops, *(f"[page {number}]\n{body}" for number, body in bodies.items())]))


def read_with_ocr(numbers: list[int], more: int = 0) -> str:
    """The line that says which pages are OCR's. ``more``: others not named here."""
    from controller_inbox.documents import _page_list

    return f"[Scanned {'page' if len(numbers) + more == 1 else 'pages'} {_page_list(numbers, more)} read with OCR: check figures against the file.]"


def joined(read: str, typed: str) -> str:
    """A scanned page's text: what OCR read, then the words typed on it (a scanning app's name, an envelope's ID) that it
    doesn't have."""
    def letters(line: str) -> str:
        return re.sub(r"[^a-z0-9]", "", line.lower())

    if not read.strip():
        return typed.strip()
    seen = letters(read)
    return "\n".join([read.strip(), *(line for line in typed.splitlines() if not line.strip() or letters(line) not in seen)]).strip()


# The rest of the pages, once the mail is in ----------------------------------------------------


def _begun(store: Store) -> dict[str, int]:
    try:
        begun = json.loads(store.get_state(_WAITING_KEY) or "{}")
    except ValueError:
        begun = {}
    return begun if isinstance(begun, dict) else {}


def read_rest(
    store: Store, settings: Settings, *, on_progress: Callable[[int, int, str], None] | None = None,
    should_stop: Callable[[], bool] | None = None,
) -> int:
    """Read the pages that were left while mail came in. Stopped or closed partway, the next run goes on from the page it
    was at; one CloseDesk was closed on ``TRIES`` times is left, and the file says so. Returns how many files got more."""
    stop = should_stop or (lambda: False)
    begun = _begun(store)
    # One closed after its last page was read is still to be filed from it; those that went wrong before come last.
    files = sorted({*store.scans_waiting(), *begun}, key=lambda one: begun.get(one, 0))
    more = 0
    for index, attachment_id in enumerate(files, start=1):
        if stop():
            break
        try:
            more += _read_file(store, settings, attachment_id, begun, stop,
                               lambda note, index=index: on_progress(index, len(files), note) if on_progress else None)
        except Exception as exc:
            from controller_inbox import trouble

            if trouble.said(exc, settings.data_dir):
                raise  # the disk is full or the database in use: no fault of the file
            log.warning("Couldn't read the rest of %s", attachment_id, exc_info=True)
    return more


def _read_file(store: Store, settings: Settings, attachment_id: str, begun: dict[str, int], stop, said) -> int:
    from controller_inbox import teach

    def note(times: int | None) -> None:
        if times is None:
            begun.pop(attachment_id, None)
        else:
            begun[attachment_id] = times
        store.set_state(_WAITING_KEY, json.dumps(begun) if begun else "")

    row = store.attachment_file(attachment_id)
    if row is None:  # deleted meanwhile
        note(None)
        return 0
    email_id, filename = row.email_id, row.filename
    pages = waiting_pages(row.text)
    data = _kept(settings, store, email_id, attachment_id, filename, row.sha256) if pages else None
    changed = attachment_id in begun
    for page in pages:
        if stop():
            break
        said(f"{filename}, page {page}")
        tries = begun.get(attachment_id, 0) + 1
        note(tries)
        read = None if data is None or tries > TRIES else _picture(filename, data, page)
        if not _keep(store, settings, email_id, attachment_id, filename, page, read):
            note(None)
            return 0
        changed = True
        note(0)
    if not stop() and (row := store.attachment_file(attachment_id)) and waits(row.text) and not waiting_pages(row.text):
        # The text is cut where it is too long to keep, before those pages: it says so there.
        _keep(store, settings, email_id, attachment_id, filename, 0, None)
        changed = True
    if changed:
        teach.pages_read(store, settings, email_id)
    note(None)
    return int(changed)


def _keep(store: Store, settings: Settings, email_id: str, attachment_id: str, filename: str, page: int, read: str | None) -> bool:
    """One page's text, put in the file's as it is now; None: it can't be read. False when the file is gone. The fraud
    check sees it first."""
    from dataclasses import replace

    from controller_inbox import fraud, vision
    from controller_inbox.extract import redact_financial_secrets

    said = redact_financial_secrets(read or "")
    email = store.get_email(email_id)
    if email is None:
        return False
    if said.strip():
        fraud.check_read(store, settings, email, [(filename, said)])
    accounts = vision._accounts(read) if read else []
    with store.transaction() as conn:
        row = store.attachment_file(attachment_id, conn=conn)
        if row is None:
            return False
        fields = row.fields
        if accounts:
            # Only the last four are kept, read before they are masked, as when a file comes.
            fields = replace(fields, account_last4=list(dict.fromkeys([*fields.account_last4, *accounts])), mentions_routing_or_account=True)
        store.save_file_reading(attachment_id, with_page(row.text, page, None if read is None else said, pdf=not _is_tiff(filename)), fields, conn=conn)
    return True


def _is_tiff(filename: str) -> bool:
    return Path(filename or "").suffix.lower().startswith(".tif")


def _picture(filename: str, data: bytes, page: int) -> str:
    """What OCR reads on one page of a PDF or a TIFF."""
    from controller_inbox.documents import _ocr_page
    from controller_inbox.file_kinds import true_name

    filename = true_name(filename, data)

    if not _is_tiff(filename) and data[:1024].find(b"%PDF") >= 0:
        from pypdf import PdfReader

        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            reader.decrypt("")
        return _ocr_page(data, page, reader.pages[page - 1])
    return ocr._page_text(ocr.picture_page(data, page))


def _kept(settings: Settings, store: Store, email_id: str, attachment_id: str, filename: str, sha: str) -> bytes | None:
    """The file as it came, whatever its size, or None when it wasn't kept."""
    from controller_inbox import agent
    from controller_inbox.extract import sha256_bytes
    from controller_inbox.folder_mail import kept_folder, safe_filename

    path = kept_folder(settings, email_id) / safe_filename(filename)
    if path.is_file():
        data = path.read_bytes()
        if sha256_bytes(data) == sha:
            return data
    email = store.get_email(email_id)
    att = next((att for att in email.attachments if att.id == attachment_id), None) if email else None
    return agent.original_data(settings, email, att) if att else None
