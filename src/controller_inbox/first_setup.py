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

from controller_inbox import connections, outlook_state, outlook_sync
from controller_inbox.config import Settings
from controller_inbox.folder_mail import collect_batches, stuck_files
from controller_inbox.local_llm import check_model
from controller_inbox.store import Store

KEY = "first_setup"
STEPS = ("mail", "calendar", "model")
ANSWERS = ("", "later", "yes")  # not answered yet; "Not now"; the person said to get it ready
READING = "CloseDesk is still reading your first mail. More comes onto this page by itself until it is done."
# The runs that bring mail in or read what came (``about``'s kind; "" is Process new mail, "folder" what the drop folder
# starts by itself): their first mail comes in with one of them. Any other (a scan read again, the search's index) brings nothing.
BRINGS_MAIL = ("", "startup", "outlook", "folder")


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
    if not kept["calendar"] and not outlook_state.cant_connect(store)[0] and (outlook_sync.config(store)["consent"] or not own):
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
    """How many files the next run has to read (as Today counts them, folder_mail.waiting_files), and a mark that changes
    when one comes, goes or grows: the page has them read once it stands still, not while one is still being copied in."""
    found, count = [], 0
    stuck = stuck_files(store)
    try:
        for path, beside in collect_batches(settings):
            if stuck(path):
                continue
            count += 1
            for file in (path, *beside):
                stat = file.stat()
                found.append((str(file), stat.st_size, stat.st_mtime_ns))
    except OSError:
        pass  # one went while they were counted: the next look counts again
    return count, hashlib.sha256(repr(sorted(found)).encode()).hexdigest()[:12]


def outlook_now(store: Store, settings: Settings, job: dict) -> dict:
    """Outlook as the set-up shows it: as Settings and the side bar have it (outlook_state.py), or the state
    "microsoft_365" where the mail comes from there, said in the side bar's words. ``job``: the run in progress."""
    outlook = outlook_state.now(store, settings, job)
    if settings.graph_configured and not outlook["mail"]["on"]:
        return {**outlook, "state": "microsoft_365", "said": connections.mail(store, settings, outlook)["said"], "action": None}
    return outlook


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
