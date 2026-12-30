"""What CloseDesk is doing that stopping it now would cut off, in one sentence, the same wherever it is said: closing the
window asks with it ("CloseDesk is still making a backup. Close it anyway? ..."), and Update now waits with it ("... It
can update once that is done."). The page's background job (web.ProcessJob) is one such thing; the others are requests
that take a while (an answer in the chat, a file added to it, a backup), counted here while they run."""

from __future__ import annotations

import threading

# What it is doing ("CloseDesk is still ..."), and what becomes of it when CloseDesk is closed all the same.
WORK = {
    "mail": ("processing mail", "What it hasn't finished is picked up the next time CloseDesk opens."),
    "sort": ("sorting your mail again", "What is sorted stays so; go on with the rest in Settings."),
    "index": ("indexing your mail for search", "Mail not indexed yet is indexed the next time mail is processed."),
    "vision": ("reading scanned pages", "The pages read so far are kept; ask for the rest again from the file."),
    # The same as part of Process new mail, which opening CloseDesk doesn't go on with (cli.py: vision_minutes=0).
    "scans": ("reading scanned pages", "The pages read so far are kept; the next Process new mail goes on with the rest."),
    "backup": ("making a backup", "It isn't there yet, so make it again afterwards."),
    "file": ("adding a file to a conversation", "It isn't in the conversation yet, so add it again afterwards."),
    "drop": ("adding mail files", "They may not all be there yet, so add them again afterwards."),
    "answer": ("writing an answer", "What it has written so far is kept; ask again for the whole of it."),
    "late": ("writing the full answer to a question that waited", "The question waits, and gets its full answer the next time CloseDesk is open."),
    "reply": ("writing a reply", "Nothing of it is kept, so ask for it again afterwards."),
    "table-finder": ("downloading the table finder", "It isn't there yet, so turn it on again afterwards."),
    "sample": ("loading the sample mailbox", "Only part of it may be there, so load it again afterwards."),
}
STILL = "CloseDesk is still {doing}."
# How a sentence that holds Update now back ends (static/ui/update_ask.js knows by it that waiting helps).
WAITS_END = "It can update once that is done."
ANYWAY = "Close it anyway?"
STOPPING = "CloseDesk is closing to update, so this wasn't done. Do it again once CloseDesk is back."


class Work:
    """The requests under way, by what they do (``WORK``'s names). Once CloseDesk stops to update (``close``) none
    begins, so none is cut off."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._going: dict[str, int] = {}
        self._closed = False

    def begin(self, kind: str) -> bool:
        """False once CloseDesk stops to update. Else ``end`` is called once it is done, however it ended."""
        with self._lock:
            if self._closed:
                return False
            self._going[kind] = self._going.get(kind, 0) + 1
            return True

    def end(self, kind: str) -> None:
        with self._lock:
            self._going[kind] = max(0, self._going.get(kind, 0) - 1)

    def kinds(self) -> list[str]:
        with self._lock:
            return [kind for kind in WORK if self._going.get(kind)]

    def close(self) -> bool:
        """Nothing begins after this. False, and nothing closed, while something is under way."""
        with self._lock:
            self._closed = not any(self._going.values())
            return self._closed

    def reopen(self) -> None:
        with self._lock:
            self._closed = False


def _job_kind(snapshot: dict) -> str:
    """What the page's background job is, among ``WORK``."""
    kind = str((snapshot.get("about") or {}).get("kind") or "")
    if kind in ("sort", "index", "vision"):
        return kind
    return "scans" if snapshot.get("stage") == "vision" else "mail"


def going(app_state, *, own: bool) -> list[str]:
    """What is under way. ``own``: with what CloseDesk reads by itself, which Update now doesn't wait for."""
    job, work = getattr(app_state, "job", None), getattr(app_state, "work", None)
    snapshot = job.snapshot() if job is not None else {}
    found = []
    waiting = snapshot.get("stage") == "waiting"  # for another run to end (cli._read_behind): nothing to cut off yet
    if snapshot.get("state") == "running" and not waiting and (own or not (snapshot.get("about") or {}).get("auto")):
        found.append(_job_kind(snapshot))
    return found + (work.kinds() if work is not None else [])


def _still(kinds: list[str]) -> str:
    doing = list(dict.fromkeys(WORK[kind][0] for kind in kinds))
    return STILL.format(doing=" and ".join([", ".join(doing[:-1]), doing[-1]] if len(doing) > 1 else doing))


def update_waits(kinds: list[str]) -> str:
    """Why Update now waits ("" when nothing is under way)."""
    return f"{_still(kinds)} {WAITS_END}" if kinds else ""


def close_question(kinds: list[str]) -> str:
    """What closing the window asks ("" when nothing is under way)."""
    if not kinds:
        return ""
    if len(kinds) == 1:
        return f"{_still(kinds)} {ANYWAY} {WORK[kinds[0]][1]}"
    # Of several things, what becomes of each is said with its name: "it" would be any of them.
    each = " ".join(f"{WORK[kind][0].capitalize()}: {WORK[kind][1][0].lower()}{WORK[kind][1][1:]}" for kind in kinds)
    return f"{_still(kinds)} {ANYWAY} {each}"
