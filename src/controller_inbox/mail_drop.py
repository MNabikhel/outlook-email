"""Mail dropped on a page (or picked with its Add mail files button): saved into the drop folder, which is then read as
Process new mail reads it. A file is written under a name nobody reads and only then given its own, so half of one is
never read; its name never leads out of the folder, and never takes the place of a file that is there."""

from __future__ import annotations

import logging
import os
import re
import secrets
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import IO

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException as StarletteHTTPException

from controller_inbox import folder_mail, trouble, unread_files
from controller_inbox.config import Settings
from controller_inbox.web_common import doing

log = logging.getLogger(__name__)

# The page looks at the same limits before it sends anything (static/ui/drop_mail.js).
MAX_FILES = 500
MAX_ONE = 200_000_000
MAX_ALL = 1_000_000_000
SHORTCUTS = {".url", ".webloc", ".lnk", ".desktop"}
HIDDEN = ".closedesk-"  # what a file still being written is called: the drop folder's reader passes over such names
_CHUNK = 1 << 20


class TooLarge(ValueError):
    """More than was allowed came out of a file while it was written."""


def _megabytes(size: int) -> str:
    return f"{size // 1_000_000_000} GB" if size >= 1_000_000_000 else f"{size // 1_000_000} MB"


def file_name(name: str) -> str:
    """The name a file is saved under: without folders, and cut so that it keeps its ending (.msg says it is an email)."""
    base = re.split(r"[\\/]", name or "")[-1]
    stem, suffix = folder_mail._split_suffix(base)
    room = folder_mail.MAX_NAME_BYTES - 40
    stem = folder_mail._shorten(stem, folder_mail.MAX_NAME_CHARS - 20, room - len(suffix.encode("utf-8")))
    return folder_mail.safe_filename(f"{stem.rstrip(' .')}{suffix}")


def put(folder: Path, name: str, source: IO[bytes], *, most: int = MAX_ONE) -> Path:
    """Write ``source`` into ``folder`` as ``name``, or as "name (2)" when that is taken. Where it went."""
    folder.mkdir(parents=True, exist_ok=True)
    part = folder / f"{HIDDEN}{secrets.token_hex(8)}.part"
    try:
        with part.open("xb") as out:
            size = 0
            while chunk := source.read(_CHUNK):
                size += len(chunk)
                if size > most:
                    raise TooLarge(name)
                out.write(chunk)
        target = _own_name(folder, file_name(name))
        try:
            os.replace(part, target)
        except OSError:
            target.unlink(missing_ok=True)
            raise
        return target
    except BaseException:
        part.unlink(missing_ok=True)
        raise


def _own_name(folder: Path, name: str) -> Path:
    """An empty file under a name that was free, made in one step, so that two files dropped at once never share one."""
    stem, suffix = os.path.splitext(name)
    stem = folder_mail._that_fits(folder, stem, suffix)
    number = 1
    while True:
        target = folder / (f"{stem}{suffix}" if number == 1 else f"{stem} ({number}){suffix}")
        try:
            target.open("xb").close()
            return target
        except FileExistsError:
            number += 1
        except PermissionError:
            if not target.exists():  # Windows says so of a folder with that name too
                raise
            number += 1


def refused(name: str, size: int) -> str:
    """Why a file isn't added to the drop folder, or ""."""
    shown = file_name(name)
    suffix = Path(shown).suffix.lower()
    if shown.lower() in folder_mail.SKIP_NAMES or shown.startswith("~$"):
        return f"{shown} wasn't added: it belongs to another program and holds no mail."
    if suffix in SHORTCUTS:
        return f"{shown} wasn't added: it is only a link. Save the email itself as a file, then add that."
    if suffix in unread_files.ARCHIVES:
        return f"{shown} wasn't added. {unread_files.A_WHOLE_ARCHIVE}"
    if suffix in folder_mail.HALF_SAVED:
        return f"{shown} wasn't added: it is still being downloaded. Add it once the download is done."
    if not size:
        return f"{shown} wasn't added: it is empty. Save the email again, then add the new file."
    if size > MAX_ONE:
        return f"{shown} wasn't added: it is over {_megabytes(MAX_ONE)}."
    return ""


def save(settings: Settings, name: str, source: IO[bytes], size: int) -> tuple[Path | None, str]:
    """Save one dropped file: (where it is, ""), or (None, why not)."""
    if why := refused(name, size):
        return None, why
    try:
        return put(settings.inbox_incoming, name, source), ""
    except Exception as exc:
        log.warning("Couldn't save a dropped file", exc_info=True)
        why = trouble.said(exc, settings.data_dir) or trouble.not_allowed(exc) or "It couldn't be saved in the drop folder. Try again."
        return None, f"{file_name(name)} wasn't added. {why}"


def added_said(count: int, *, waits: bool) -> str:
    if not count:
        return "Nothing was added."
    one = count == 1
    files = "1 file added." if one else f"{count} files added."
    it = "it" if one else "them"
    if waits:
        return f"{files} CloseDesk reads {it} when it is done with what it is doing now."
    return f"{files} CloseDesk is reading {it} now."


def _sent_name(name: str) -> str:
    # A browser sends a quote or a line break in a file's name as %22, %0D or %0A.
    return re.sub("%(22|0D|0A)", lambda sent: chr(int(sent[1], 16)), name or "file")


def add_routes(app, settings: Settings, work, allowed: Iterable, start: Callable[[list[Path]], str]) -> None:
    """POST /api/mail/drop. ``allowed``: the checks every /api request passes (only CloseDesk's own page may send);
    ``start``: has the saved files read, now ("processing") or once the job that is running ends."""
    api = APIRouter(prefix="/api", dependencies=list(allowed))
    too_much = f"That is too much at once: add up to {MAX_FILES} files and {_megabytes(MAX_ALL)} at a time. Nothing was added."

    @api.post("/mail/drop")
    async def mail_drop(request: Request):
        # Looked at before anything is taken in. Browsers always say how much they send.
        said = request.headers.get("content-length", "")
        if not said.isdecimal() or int(said) > MAX_ALL:
            raise HTTPException(status_code=413, detail=too_much)
        with doing(work, "drop"):
            try:
                form = await request.form(max_files=MAX_FILES, max_fields=10)
            except StarletteHTTPException as exc:
                raise HTTPException(status_code=413, detail=too_much) from exc
            except OSError as exc:  # kept on the disk while it comes in
                raise HTTPException(status_code=507, detail=trouble.said(exc, settings.data_dir) or "The files couldn't be saved. Try again.") from exc
            async with _closing(form):
                problems: list[str] = []
                saved: list[Path] = []
                for upload in form.getlist("files"):
                    if isinstance(upload, str):
                        continue
                    where, why = await run_in_threadpool(save, settings, _sent_name(upload.filename), upload.file, upload.size or 0)
                    if where:
                        saved.append(where)
                    else:
                        problems.append(why)
            started = await run_in_threadpool(start, saved) if saved else ""
            return JSONResponse({
                "ok": bool(saved), "message": added_said(len(saved), waits=started != "processing"), "added": len(saved),
                "problems": problems, "job": app.state.job.snapshot(),
            })

    app.include_router(api)


class _closing:
    """The files of a request go from the disk once they are saved, or weren't."""

    def __init__(self, form) -> None:
        self.form = form

    async def __aenter__(self):
        return self.form

    async def __aexit__(self, *_exc) -> None:
        await self.form.close()
