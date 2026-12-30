"""Putting a copy back (or starting over) stopped between removing the database's -wal and the new file taking its
place: the last changes were only in that -wal, and the next start opened the database without them."""

from __future__ import annotations

import os
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

from controller_inbox import backups
from controller_inbox.store import Store

pytestmark = pytest.mark.opens_for_real  # about the database's files, or how it is opened (conftest.py)

ROOT = Path(__file__).resolve().parents[1]

# The last changes are left in the -wal by a program of their own, which ends without closing the database: Windows
# refuses to remove a -wal that is still open.
WRITES = """
import os, sys
from pathlib import Path
from controller_inbox.store import Store
conn = Store(Path(sys.argv[1]))._opened()
conn.execute("PRAGMA wal_autocheckpoint=0")
conn.execute("INSERT OR REPLACE INTO sync_state(key, value) VALUES ('last', 'only in the wal')")
conn.commit()
os._exit(0)
"""

KILLED = """
import os, sys
from pathlib import Path
from controller_inbox import backups
from controller_inbox.store import Store
database = Path(sys.argv[1])
ready = database.with_name(database.name + ".part")
Store(ready)
real = os.replace
def dies(source, target):
    if Path(target) == database:
        os._exit(9)  # the window closed just here
    real(source, target)
os.replace = dies
backups._take_its_place(ready, database, database.with_name("closedesk-damaged-x.db"))
"""


def _run(code: str, database: Path) -> int:
    return subprocess.run([sys.executable, "-c", code, str(database)], env={**os.environ, "PYTHONPATH": str(ROOT / "src")}, timeout=60).returncode


def _killed(database: Path) -> None:
    assert _run(WRITES, database) == 0 and database.with_name(database.name + "-wal").stat().st_size
    assert _run(KILLED, database) == 9


def _last(database: Path):
    conn = sqlite3.connect(database)
    try:
        return conn.execute("SELECT value FROM sync_state WHERE key = 'last'").fetchone()
    finally:
        conn.close()


@pytest.mark.parametrize("links", [True, False], ids=["second name", "copied"])
def test_a_swap_killed_before_the_new_file_is_in_loses_nothing(settings, monkeypatch, links):
    settings.ensure_data_dir()
    database = settings.db_path
    Store(database)
    if not links:
        monkeypatch.setenv("PYTHONWARNINGS", "")
        monkeypatch.setitem(globals(), "KILLED", KILLED.replace("real = os.replace", "def no(*a): raise OSError(1, 'no links')\nos.link = no\nreal = os.replace"))
    _killed(database)
    backups.finish_swap(settings)
    assert _last(database) == ("only in the wal",)
    assert not list(database.parent.glob("*.part")) and not list(database.parent.glob("closedesk-damaged-x*"))
    backups.finish_swap(settings)  # nothing left to do
    assert _last(database) == ("only in the wal",)


def test_a_finished_swap_gets_nothing_of_the_old_database(settings):
    settings.ensure_data_dir()
    database = settings.db_path
    Store(database)
    ready = database.with_name(database.name + ".part")
    Store(ready)
    backups._take_its_place(ready, database, database.with_name("closedesk-damaged-x.db"))
    backups.finish_swap(settings)
    assert _last(database) is None


def test_every_way_of_opening_the_database_finishes_a_killed_swap_first(settings):
    settings.ensure_data_dir()
    database = settings.db_path
    Store(database)
    _killed(database)
    backups.opens(settings)  # what the launcher, the window and the self-check ask before they open it
    assert _last(database) == ("only in the wal",)
