"""The mailboxes tests read once and copy (`loaded` and `read_once` in conftest): a test's copy is all its own, so
nothing it does to the mail or the files reaches the reading the next test copies."""

from __future__ import annotations

from pathlib import Path

import pytest

from controller_inbox.folder_mail import ingest_folder
from msgfactory import write_msg


def _one_email(settings, store, patch):
    settings.ensure_data_dir()
    write_msg(settings.inbox_incoming / "note.msg", "A note", "Hello.", sender_email="ana@taz.com")
    return ingest_folder(store, settings)


@pytest.fixture(scope="module")
def _note_read(read_once):
    return read_once(_one_email)


def test_a_copy_of_a_reading_keeps_no_path_into_the_reading(_note_read, copy_of, store, settings):
    read, _emails = _note_read
    copy_of(read)
    (email,) = store.list_emails()
    kept = Path(email.source_path)
    assert kept.is_relative_to(settings.data_dir) and kept.is_file()
    assert (read.data_dir / kept.relative_to(settings.data_dir)).is_file()


def test_the_sample_mailbox_goes_to_the_inbox_folder_the_test_chose(request, settings, tmp_path):
    settings.inbox_dir = tmp_path / "another inbox"
    request.getfixturevalue("loaded")
    assert any(path.is_file() for path in settings.inbox_dir.rglob("*"))
