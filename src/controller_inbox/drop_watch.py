"""While CloseDesk is open, files put into the drop folder are read by themselves, within a minute.

Quiet: a file is read once it has stopped changing, never beside another run, and one that is still in the folder after
a run (it couldn't be moved, say) isn't tried by itself again until it changes; Process new mail tries it. Only the drop
folder is looked at. Nothing is asked of Outlook or Microsoft 365."""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from pathlib import Path

from controller_inbox import folder_mail, services, vision
from controller_inbox.config import Settings
from controller_inbox.overnight import RunBusy, run_overnight
from controller_inbox.store import Store

log = logging.getLogger(__name__)

LOOK_SECONDS = 15
SOON_SECONDS = 0.5  # between looks whether the job that is running has ended, for files dropped on the page
BUSY_SECONDS = 120  # after another CloseDesk run (the scheduled one) was found reading

Seen = dict[Path, tuple[int, int]]


class DropWatch:
    def __init__(self, store: Store, settings: Settings, job, closing: Callable[[], bool]) -> None:
        """``job``: the page's background job, one at a time. ``closing``: CloseDesk is stopping to update."""
        self.store, self.settings, self.job, self.closing = store, settings, job, closing
        self._before: Seen = {}  # the files as they were at the last look
        self._tried: Seen = {}  # still in the folder after a run
        self._not_until = 0.0
        self._lock = threading.Lock()
        self._waiting: list[Path] = []  # dropped on the page while a job was running
        self._started = False

    # --- Files dropped on the page

    def read_now(self, added: list[Path]) -> str:
        """Read the files just added, as Process new mail does: "processing", or "waiting" when a job is running, which
        they are read after."""
        if services.start_processing(self.store, self.settings, self.job) == "processing":
            return "processing"
        with self._lock:
            begin = not self._waiting
            self._waiting += added
        if begin:
            threading.Thread(target=self._read_after, name="read-dropped", daemon=True).start()
        return "waiting"

    def _read_after(self) -> None:
        while not self.closing():
            time.sleep(SOON_SECONDS)
            if self.job.snapshot()["state"] == "running":
                continue
            with self._lock:
                # The run that was going may have come to them itself.
                if any(path.exists() for path in self._waiting) and services.start_processing(self.store, self.settings, self.job) != "processing":
                    continue
                self._waiting = []
                return

    # --- Files put into the folder

    def start(self) -> None:
        """Look every ``LOOK_SECONDS`` until CloseDesk closes. Called where the dashboard is run for real (cli._serve)."""
        if not self._started:
            self._started = True
            threading.Thread(target=self._go_on, name="drop-folder", daemon=True).start()

    def _go_on(self) -> None:
        failing = False
        while not self.closing():
            time.sleep(LOOK_SECONDS)
            try:
                self.look()
                failing = False
            except Exception:  # the folder is on a drive that is away, say: the next look tries again
                if not failing:
                    log.warning("Couldn't look in the drop folder", exc_info=True)
                failing = True

    def _files(self) -> Seen:
        found: Seen = {}
        for path, beside in folder_mail.collect_batches(self.settings):
            for file in (path, *beside):
                try:
                    stat = file.stat()
                except OSError:
                    continue
                found[file] = (stat.st_size, stat.st_mtime_ns)
        return found

    def look(self) -> bool:
        """One look. Whether a run was started: there is a file that wasn't tried, and nothing changed since the last
        look, so nothing is still being copied in."""
        if self.closing() or self.job.snapshot()["state"] == "running" or time.monotonic() < self._not_until:
            return False
        now, before = self._files(), self._before
        self._before = now
        self._tried = {path: seen for path, seen in self._tried.items() if now.get(path) == seen}
        new = [path for path in now if path not in self._tried]
        if not new or now != before or folder_mail._still_copying(new):
            return False
        if not any(_opens(path) for path in new):
            return False
        return self.job.start(self._read, about={"kind": "folder", "auto": True})

    def _read(self, progress) -> dict:
        before = self._files()
        try:
            result = run_overnight(
                self.store, self.settings, on_progress=progress, sync_graph=False, sync_outlook=False,
                vision_minutes=vision.process_minutes(self.settings), should_stop=lambda: self.job.stopping, page_ahead=False,
            )
        except RunBusy:
            self._not_until = time.monotonic() + BUSY_SECONDS
            return {"kind": "folder", "quiet": True}
        except Exception:
            self._tried = before  # said once, not every few seconds
            raise
        now = self._files()
        # One another program had open is read once it lets go of it.
        self._tried = {path: seen for path, seen in before.items() if now.get(path) == seen and _opens(path)}
        services._month_end_later(self.store, self.settings)
        result["quiet"] = not (result["ingested"] or result["already_read"] or any(row.get("moved") for row in result["failed_files"]))
        return result


def _opens(path: Path) -> bool:
    try:
        with path.open("rb"):
            return True
    except OSError:
        return False
