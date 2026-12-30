"""A zip of saved emails in the drop folder: taken apart into those emails, so that each is read, dated and checked on
its own. A zip of documents, or with a single email, stays one file, read with what is in it (extract.explode_archives).

Anyone can send a zip, so it is taken apart within limits (how many files, how large, how tightly packed, how many zips
inside one another), and its folder names are never used as paths. What was left in it is named, and the zip kept."""

from __future__ import annotations

import io
import logging
import shutil
import zipfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from controller_inbox import folder_mail, mail_drop
from controller_inbox.extract import MAX_ZIP_DEPTH, MAX_ZIP_RATIO, _entry_name

log = logging.getLogger(__name__)

LEAST = 2  # a zip with one email is read as before: one file, with the email as a forwarded one
MAX_FILES = 2000
MAX_BYTES = 2_000_000_000
MAX_INNER_ZIPS = 200_000_000  # of zips inside the zip, which are held in memory
UNPACKED = "(unpacked"  # in the name of the folder a zip's emails wait in until they are read


@dataclass
class _Part:
    folder: tuple[str, ...]  # the folders it is in, within the zip: only to tell which files belong to which email
    name: str
    info: zipfile.ZipInfo
    archive: zipfile.ZipFile

    @property
    def is_mail(self) -> bool:
        return self.suffix in folder_mail.MESSAGE_SUFFIXES

    @property
    def suffix(self) -> str:
        return PurePosixPath(self.name).suffix.lower()

    @property
    def stem(self) -> str:
        return PurePosixPath(self.name).stem.casefold()

    @property
    def why_not(self) -> str:
        """Why it isn't unpacked, whatever else is in the zip."""
        if self.info.flag_bits & 0x1:
            return "password-protected"
        if self.info.file_size > mail_drop.MAX_ONE:
            return "too large"
        if self.info.file_size > 1_000_000 and self.info.file_size > MAX_ZIP_RATIO * self.info.compress_size:
            return "unpacks to too much"
        return ""


def _parts(archive: zipfile.ZipFile, room: list[int], where: tuple[str, ...] = (), depth: int = 1) -> list[_Part]:
    """What a zip holds, and the zips of mail inside it hold. ``room``: how much of inner zips is still opened."""
    found = []
    for info in archive.infolist():
        *folders, name = _entry_name(info).replace("\\", "/").split("/")
        if info.is_dir() or not name or name.startswith((".", "~$")) or name.lower() in folder_mail.SKIP_NAMES or "__MACOSX" in folders:
            continue
        part = _Part((*where, *folders), name, info, archive)
        inner = []
        if part.suffix == ".zip" and depth < MAX_ZIP_DEPTH and not part.why_not and info.file_size <= room[0]:
            room[0] -= info.file_size
            try:
                inner = _parts(zipfile.ZipFile(io.BytesIO(archive.read(info))), room, (*part.folder, name), depth + 1)
            except Exception:  # damaged: kept as the file it is
                log.info("A zip in a zip couldn't be opened", exc_info=True)
        found += inner if _is_mail(inner) else [part]
    return found


def _belongings(parts: list[_Part]) -> dict[int, list[_Part]]:
    """Each email's files (by the email's place in ``parts``), as the drop folder pairs them: "<name>.pdf" beside
    "<name>.msg", or anything in a folder "<name>" beside it."""
    owner: dict[tuple, int] = {}
    for number, part in enumerate(parts):
        if part.is_mail:
            owner.setdefault((part.folder, part.stem), number)
    files: dict[int, list[_Part]] = {}
    for part in parts:
        if part.is_mail:
            continue
        number = owner.get((part.folder, part.stem))
        if number is None and part.folder:
            number = owner.get((part.folder[:-1], part.folder[-1].casefold()))
        files.setdefault(-1 if number is None else number, []).append(part)
    return files


def _is_mail(parts: list[_Part], least: int = 1) -> bool:
    """At least as many emails as documents of no email, and ``least``. One saved email among a vendor's many papers
    doesn't make them separate mail."""
    mails = sum(part.is_mail for part in parts)
    return mails >= least and mails >= len(_belongings(parts).get(-1, []))


def unpack(path: Path, incoming: Path, taken: set[str], should_stop: Callable[[], bool] | None = None) -> list[tuple[str, str]] | None:
    """Take a zip of emails apart into a folder of its own in ``incoming``. None when it is no such zip (or can't be
    opened, or everything in it has a password), which is read as one file; else what stayed in it, each with why.
    ``taken``: names (without ending, casefolded) of the emails in the drop folder: an email of the zip gets another,
    or files that belong to one would go to the other. Raises OSError, with nothing unpacked, when the disk is full."""
    try:
        archive = zipfile.ZipFile(path)
    except OSError:
        raise
    except Exception:
        return None
    with archive:
        try:
            parts = _parts(archive, [MAX_INNER_ZIPS])
        except OSError:
            raise
        except Exception:  # damaged in some way of its own
            return None
        if not _is_mail(parts, LEAST) or all(part.why_not for part in parts if part.is_mail):
            return None
        root = _new_folder(incoming, path.stem)
        try:
            return _write(root, parts, taken, should_stop or (lambda: False))
        except BaseException:
            shutil.rmtree(root, ignore_errors=True)
            raise


def _new_folder(incoming: Path, stem: str) -> Path:
    name = folder_mail.safe_filename(folder_mail._shorten(stem, 40, 120))
    number = 1
    while True:
        folder = incoming / f"{name} {UNPACKED}{'' if number == 1 else f' {number}'})"
        try:
            folder.mkdir()
            return folder
        except FileExistsError:
            number += 1


class Stopped(Exception):
    """Stop was clicked while a zip was taken apart: it is left whole for the next run."""


def _write(root: Path, parts: list[_Part], taken: set[str], should_stop: Callable[[], bool]) -> list[tuple[str, str]]:
    left: list[tuple[str, str]] = []
    room = {"files": MAX_FILES, "bytes": MAX_BYTES}

    def write(part: _Part, folder: Path, name: str) -> Path | None:
        if should_stop():
            raise Stopped
        why = part.why_not
        if not why and room["files"] <= 0:
            why = f"past the first {MAX_FILES:,} files"
        if not why and part.info.file_size > room["bytes"]:
            why = "unpacks to too much"
        if why:
            left.append((part.name, why))
            return None
        try:
            source = part.archive.open(part.info)
        except Exception:
            left.append((part.name, "damaged"))
            return None
        try:
            # zipfile stops at the size the zip states; more than that is no sound file.
            with source:
                written = mail_drop.put(folder, name, _Sound(source), most=part.info.file_size)
        except (_Damaged, mail_drop.TooLarge):
            left.append((part.name, "damaged"))
            return None
        room["files"] -= 1
        room["bytes"] -= part.info.file_size
        return written

    files = _belongings(parts)
    for number, part in enumerate(parts):
        if not part.is_mail:
            continue
        name = _free(mail_drop.file_name(part.name), taken)
        where = write(part, root, name)
        # Its files after it, in a folder with its name: closed half-way, CloseDesk never finds a bill without its email.
        for own in files.get(number, []):
            write(own, root / where.stem if where else root / "_files_", own.name)
    for part in files.get(-1, []):
        write(part, root / "_files_", part.name)
    return left


def _free(name: str, taken: set[str]) -> str:
    path = PurePosixPath(name)
    stem, number = path.stem, 1
    while stem.casefold() in taken:
        number += 1
        stem = f"{path.stem} ({number})"
    taken.add(stem.casefold())
    return f"{stem}{path.suffix}"


class _Damaged(Exception):
    pass


class _Sound:
    """An entry of a zip as it is read; whatever is wrong with it is the entry's fault, not the disk's."""

    def __init__(self, source) -> None:
        self.source = source

    def read(self, size: int) -> bytes:
        try:
            return self.source.read(size)
        except Exception as exc:
            raise _Damaged from exc


def left_said(left: list[tuple[str, str]]) -> str:
    """What to do about the files that stayed in the zip."""
    shown = "; ".join(f"{name} ({why})" for name, why in left[:5])
    more = f"; and {len(left) - 5:,} more" if len(left) > 5 else ""
    one = len(left) == 1
    return (
        f"CloseDesk took this zip apart, but {'1 file' if one else f'{len(left):,} files'} stayed in it: {shown}{more}. "
        f"Open the zip yourself, take {'it' if one else 'them'} out and add {'it' if one else 'them'} without the zip."
    )


def tidy(incoming: Path) -> None:
    """The folders zips were unpacked into go once everything in them is read. One with a file still in it stays."""
    for root in incoming.glob(f"* {UNPACKED}*)"):
        if not root.is_dir() or root.is_symlink():
            continue
        for folder in (*(child for child in root.iterdir() if child.is_dir() and not child.is_symlink()), root):
            try:
                folder.rmdir()
            except OSError:
                pass
