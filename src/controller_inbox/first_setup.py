"""The first set-up: getting from an empty CloseDesk to the first useful page, in three short steps (the mail, the
calendar, the local model). ``static/ui/setup.js`` draws it, in the workspace and on the classic first page alike.

What the person answered is kept here, once, so that nothing is asked twice: not after a reload, in a second window or
in the other view. Whether a step is *done* is looked at each time (is there mail, is the calendar read, does a model
answer), so a step finishes by itself however it came about, and one left open can be picked up later. One seen done
counts as answered from then on (``_seen_done``): LM Studio closed the next morning, or the calendar turned off in
Settings, isn't asked about again. Someone who already used CloseDesk when this came is never sent through it (``whose``).

This module only reads and remembers. Connecting Outlook, loading the sample and reading the drop folder are what the
rest of CloseDesk already does (web_api.py, services.py).
"""

from __future__ import annotations

import hashlib
import json
import threading
from pathlib import Path

from controller_inbox import connections, outlook_desktop, outlook_sync
from controller_inbox.config import Settings
from controller_inbox.folder_mail import MAX_NAME_BYTES, MAX_NAME_CHARS, MESSAGE_SUFFIXES, SKIP_NAMES, safe_filename, stuck_files
from controller_inbox.local_llm import check_model
from controller_inbox.store import Store

KEY = "first_setup"
STEPS = ("mail", "calendar", "model")
ANSWERS = ("", "later", "yes")  # not answered yet; "Not now"; the person said to get it ready
# Mail dropped on the page: one message at a time, and none larger than this (Outlook itself sends 20 to 150 MB at most).
MAX_MESSAGE_BYTES = 150_000_000
NOT_MAIL = (
    "{name} isn't an email, so it wasn't added. Drop the email itself: a .msg or .eml file. Its attachments come with it."
)
TOO_LARGE = "{name} is over 150 MB, so it wasn't added here. Put it in the drop folder instead."
READING = "CloseDesk is still reading your first mail. More comes onto this page by itself until it is done."
# The runs that bring mail in or read what came (``about``'s kind; "" is Process new mail): their first mail comes in with
# one of them. Any other (a scan read again, the search's index) brings nothing.
BRINGS_MAIL = ("", "startup", "outlook")
CALENDAR_NOT_READ = "CloseDesk hasn't read your calendar yet. Your meetings come with the next reading of Outlook."
EMPTY = "{name} is empty: nothing was saved in it. Save it from Outlook again, then add the new copy."


# Two windows can answer at the same moment: each answer is put with the others, not over them.
_keeping = threading.Lock()


def _keep(store: Store, **said) -> None:
    with _keeping:
        store.set_state(KEY, json.dumps({**state(store), **said}))


def state(store: Store) -> dict:
    """What was answered, and whether their first mail has been read to its end: {"whose", "calendar", "model", "closed",
    "read"}."""
    try:
        kept = json.loads(store.get_state(KEY) or "{}")
    except ValueError:
        kept = {}
    kept = kept if isinstance(kept, dict) else {}
    return {
        "whose": kept.get("whose") or "",
        **{step: kept[step] if kept.get(step) in ANSWERS else "" for step in STEPS[1:]},
        "closed": bool(kept.get("closed")),
        "read": bool(kept.get("read")),
    }


def whose(store: Store, settings: Settings) -> str:
    """"new": the set-up is for them. "before": they used CloseDesk already (their own mail is here, or Outlook is
    connected), so nothing asks them. "new" is kept from the first look on; "before" is kept by ``decide``, as CloseDesk
    opens, and otherwise only said: a page that shows Today writes nothing for someone who has used it all along."""
    kept = state(store)
    if not kept["whose"]:
        used = store.real_mail_count() or outlook_sync.routes(store, settings)
        kept["whose"] = "before" if used else "new"
        if not used:
            _keep(store, whose="new")
    return kept["whose"]


def decide(store: Store, settings: Settings) -> None:
    """As CloseDesk opens, before its first run brings mail in: whose it is, kept for good."""
    if not state(store)["whose"]:
        _keep(store, whose=whose(store, settings))


def answer(store: Store, settings: Settings, step: str, said: str) -> None:
    """Keep the answer to the calendar's or the model's step. (The mail's is the mail itself.)"""
    if step not in STEPS[1:] or said not in ANSWERS:
        raise ValueError("Choose one of the steps of the set-up.")
    whose(store, settings)
    _keep(store, **{step: said})


def close(store: Store, settings: Settings) -> None:
    """Today stops mentioning the set-up. Settings still has it."""
    whose(store, settings)
    _keep(store, closed=True)


def _seen_done(store: Store, settings: Settings, *, model_ready: bool) -> None:
    """A step that finished by itself, or in Settings, was answered: kept once, for someone the set-up is for."""
    kept = state(store)
    done = {"calendar": outlook_sync.calendar_on(store), "model": model_ready}
    said = {step: "yes" for step, yes in done.items() if yes and not kept[step]}
    if said and whose(store, settings) == "new":
        _keep(store, **said)


def first_reading(job: dict) -> bool:
    """Whether the run under way (a job's snapshot) brings mail in or reads what came."""
    return job["state"] == "running" and ((job.get("about") or {}).get("kind") or "") in BRINGS_MAIL


def left(store: Store, settings: Settings, *, model_ready: bool | None = None) -> list[str]:
    """The steps still to be answered, in their order. One that can't be done here isn't one: the calendar needs classic
    Outlook, connected (someone who adds saved emails instead isn't asked for it), and the model can be turned off for the whole of CloseDesk."""
    if model_ready is None:
        model_ready = settings.llm_mode != "off" and check_model(settings).active
    _seen_done(store, settings, model_ready=model_ready)
    kept = state(store)
    own = store.real_mail_count()
    found = [] if own else ["mail"]
    if not kept["calendar"] and not outlook_desktop.available() and (outlook_sync.config(store)["consent"] or not own):
        found.append("calendar")
    if not kept["model"] and settings.llm_mode != "off" and not model_ready:
        found.append("model")
    return found


def reminder(store: Store, settings: Settings, *, model_ready: bool, working: bool = False) -> dict | None:
    """Today's quiet line for someone new: that their first mail is still being read (``working``: CloseDesk is at it),
    so that a Today with little on it isn't taken for all there is; and what is left of the set-up, for someone who left
    it part way. None for anyone else."""
    if whose(store, settings) != "new":
        return None
    kept = state(store)
    reading = ""
    if not kept["read"] and store.real_mail_count():
        if working:
            reading = READING
        else:
            _keep(store, read=True)  # said for the first mail only, not each morning
    steps = left(store, settings, model_ready=model_ready)
    if kept["closed"] or not steps:
        return {"left": [], "said": reading} if reading else None
    named = {"mail": "your own mail", "calendar": "your calendar", "model": "the local AI model"}
    words = [named[step] for step in steps]
    said = words[0] if len(words) == 1 else f"{', '.join(words[:-1])} and {words[-1]}"
    if reading:
        return {"left": steps, "said": f"{reading} Still to set up, meanwhile or later: {said}."}
    sample = "This is invented sample mail, on the sample's own day. " if store.only_sample() else ""
    return {"left": steps, "said": f"{sample}Still to set up, when it suits you: {said}."}


def waiting(store: Store, settings: Settings) -> tuple[int, str]:
    """How many emails lie in the drop folder, not read yet, and a mark that changes when one comes, goes or grows: the
    page has them read once it stands still, not while one is still being copied in. One that was read and couldn't be moved away isn't
    counted, as on Today (folder_mail.waiting_files)."""
    found = []
    stuck = stuck_files(store)
    try:
        for path in settings.inbox_incoming.iterdir():
            if path.suffix.lower() in MESSAGE_SUFFIXES and path.name.lower() not in SKIP_NAMES and not stuck(path):
                stat = path.stat()
                found.append((path.name, stat.st_size, stat.st_mtime_ns))
    except OSError:
        pass  # one went while they were counted: the next look counts again
    return len(found), hashlib.sha256(repr(sorted(found)).encode()).hexdigest()[:12]


def add_mail(settings: Settings, name: str, data: bytes | bytearray) -> Path:
    """Put an email dropped on the page into the drop folder, as if it had been dragged there: read, filed and named in
    the same way, and never over another file. ValueError, in words, for what isn't an email."""
    shown = (name or "file").replace("\\", "/").rsplit("/", 1)[-1]
    if Path(shown).suffix.lower() not in MESSAGE_SUFFIXES:
        raise ValueError(NOT_MAIL.format(name=shown))
    if len(data) > MAX_MESSAGE_BYTES:
        raise ValueError(TOO_LARGE.format(name=shown))
    if not data:
        raise ValueError(EMPTY.format(name=shown))
    settings.inbox_incoming.mkdir(parents=True, exist_ok=True)
    # Outlook names a file after its subject, so long ones are common: cut before the ending, with room for " (2)".
    suffix = Path(shown).suffix
    stem = Path(shown).stem[: MAX_NAME_CHARS - len(suffix) - 7].encode("utf-8", "ignore")[: MAX_NAME_BYTES - len(suffix) - 7]
    wanted = Path(safe_filename(stem.decode("utf-8", "ignore").rstrip(" .") + suffix))
    for number in range(1, 10_000):
        path = settings.inbox_incoming / (wanted.name if number == 1 else f"{wanted.stem} ({number}){wanted.suffix}")
        try:
            with path.open("xb") as file:
                file.write(data)
            return path
        except FileExistsError:
            continue
        except OSError:
            path.unlink(missing_ok=True)  # half an email would be read as a damaged one
            raise
    raise ValueError(f"{shown} wasn't added: the drop folder holds too many files of that name.")


def outlook_now(store: Store, settings: Settings, *, running: dict | None = None) -> dict:
    """Outlook as the set-up shows it, from what the sync already keeps. What went wrong, and how Microsoft 365 stands,
    is said in the words of the side bar (connections.py)."""
    why = outlook_desktop.available()
    cfg = outlook_sync.config(store)
    read = len(store.outlook_items())
    on = outlook_sync.calendar_on(store)
    read_already = outlook_sync.calendar_read(store) is not None
    # Why the last look at the calendar failed, until one works; else that none has been taken yet.
    not_read = outlook_sync.calendar_failure(store).get("error", "") or ("" if read_already else CALENDAR_NOT_READ)
    shown = {
        "state": "needs_yes",
        "said": "",
        "action": {"id": "connect", "label": "Connect to Outlook"},
        "percent": None,
        "mail": {"on": cfg["consent"], "read": read},
        "calendar": {"on": on, "read": read_already, "said": not_read if on else ""},
        "mailboxes": [],
    }
    if settings.graph_configured and not cfg["consent"]:
        return {**shown, "state": "microsoft_365", "said": connections.mail(store, settings)["said"], "action": None}
    if why:
        return {**shown, "state": "not_windows" if "works on Windows" in why else "failed", "said": why, "action": None}
    if not cfg["consent"]:
        return shown
    if running and running.get("stage") == "outlook":
        total = running.get("total") or 0
        return {**shown, "state": "reading", "said": "Copying your mail from Outlook.", "action": None,
                "percent": round(100 * running.get("done", 0) / total) if total else None}
    if outlook_sync.last_failure(store):
        return {**shown, "state": "failed", "said": connections.mail(store, settings)["said"], "action": {"id": "again", "label": "Try again"}}
    return {**shown, "state": "connected", "said": "Outlook is connected.", "action": None}


def copies(store: Store) -> str:
    """What connecting Outlook copies, in words: its folders and how far back, as Settings has them."""
    cfg = outlook_sync.config(store)
    days = "the last year" if cfg["days"] == 365 else f"the last {cfg['days']} days"
    if cfg["folders"]:
        return f"the folders chosen in Settings, {days}"
    return f"your Inbox{' and the folders in it' if cfg['subfolders'] else ''}, {days}"


def model_now(settings: Settings) -> dict:
    """The local AI model as the set-up shows it: whether one answers, and what to do when none does."""
    shown = {"state": "off", "said": "", "action": None, "percent": None, "model": "", "suggested": None}
    if settings.llm_mode == "off":
        return {**shown, "said": "The local AI model is turned off for CloseDesk on this computer."}
    model = check_model(settings)
    if model.active and model.elsewhere:
        return {**shown, "state": "elsewhere", "said": f"The AI model runs at {model.elsewhere}, not on this computer.", "model": model.model}
    if model.active:
        return {**shown, "state": "ready", "said": "The local AI model is ready.", "model": model.model}
    if model.reachable:
        return {**shown, "state": "no_model", "said": "LM Studio is open, with no model loaded. Load one there: CloseDesk notices by itself."}
    return {**shown, "state": "closed",
            "said": "It needs LM Studio, a free program from lmstudio.ai. If you have it, open it and load a model: CloseDesk notices by itself."}
