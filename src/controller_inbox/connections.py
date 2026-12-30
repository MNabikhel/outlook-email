"""What is connected, in one line each: the mail, the calendar and the local model. The side bar of both views and the
top of Settings show these same lines, and the first set-up (first_setup.py) says what is wrong in their words. Something
switched off, or never set up, is no fault: only what was connected and stopped working is ("trouble"). What is said of
Outlook is what outlook_state.py says; how the model stands, and its button, are model_ready.py's words, here as in
Settings and the set-up."""

from __future__ import annotations

from typing import Any

from controller_inbox import outlook_state, outlook_sync
from controller_inbox.clock import format_when
from controller_inbox.config import Settings
from controller_inbox.store import Store


def _line(name: str, label: str, state: str, word: str, said: str, action: str = "", does: str = "") -> dict[str, Any]:
    """``word`` is what fits beside the name in the side bar, ``said`` the whole sentence. ``does``: what the button
    called ``action`` does ("connect", "sync", "sign-in"); without it, the button goes to the part of Settings to do it in."""
    return {"id": name, "label": label, "state": state, "word": word, "said": said,
            "action": {"id": does or "show", "label": action} if action else None}


# How the connection to Outlook stands (outlook_state.py), as a line says it: how it is, and the word beside the name.
_STANDS = {
    "connected": ("on", "Connected"), "reading": ("busy", "Reading…"), "closed": ("off", "Outlook is closed"),
}
_TROUBLE = ("trouble", "Needs a look")
_DOES = {"again": "sync", "drop": "add"}  # what is to press there, as the buttons here call it


def _stands(outlook: dict[str, Any]) -> tuple[str, str]:
    state, word = _STANDS.get(outlook["state"], _TROUBLE)
    if outlook["state"] == "reading" and outlook["action"]:  # nothing reads it just now
        return "on", "Not read yet"
    return state, f"Reading {outlook['percent']}%" if state == "busy" and outlook["percent"] is not None else word


def mail(store: Store, settings: Settings, outlook: dict[str, Any]) -> dict[str, Any]:
    """The mail's line. ``outlook``: how Outlook stands (``outlook_state.now``)."""
    from controller_inbox.overnight import GRAPH_NOTE_KEY

    if _outlook_read(outlook):
        action = outlook["action"] or {"id": "", "label": ""}
        return _line("mail", "Mail", *_stands(outlook), outlook["said"], action["label"], _DOES.get(action["id"], ""))
    if settings.graph_configured:
        graph_note = store.get_state(GRAPH_NOTE_KEY) or ""
        if graph_note:
            return _line("mail", "Mail", "trouble", "Needs a look", graph_note, "Show me")
        last = format_when(store.get_state("last_sync_at") or "", settings.tz)
        read = f"Mail last read {last}." if last else "No mail read yet."
        if settings.azure_client_secret:
            # Nobody signs in here (IT's set-up): the first mail read shows that it works.
            word, said = ("Connected", "Connected to Microsoft 365.") if last else ("Not read yet", "Microsoft 365 is set up on this computer.")
            return _line("mail", "Mail", "on" if last else "off", word, f"{said} {read}")
        if not settings.token_cache_path.exists():  # written once someone has signed in
            return _line("mail", "Mail", "off", "Not signed in", f"Microsoft 365 is set up on this computer and waits for you to sign in. {read}",
                         "Sign in to Microsoft 365", "sign-in")
        return _line("mail", "Mail", "on", "Connected", f"Connected to Microsoft 365. {read}")
    if outlook["state"] == "needs_yes":
        return _line("mail", "Mail", "off", "Not connected", "Not connected to Outlook. CloseDesk reads the emails you put in its drop folder.", "Connect to Outlook", "connect")
    return _line("mail", "Mail", "on", "Drop folder", "CloseDesk reads the emails you put in its drop folder.", "How to add mail", "add")


def _outlook_read(outlook: dict[str, Any]) -> bool:
    """Whether the user connected Outlook, on a computer that can have it (as Settings → Sync inbox shows it)."""
    return outlook["mail"]["on"] and outlook["state"] != "not_windows"


def _calendar(store: Store, outlook: dict[str, Any]) -> dict[str, Any]:
    calendar = outlook["calendar"]
    if _outlook_read(outlook) and calendar["on"]:
        state, word = _stands(outlook)
        if state == "trouble":  # why, and what to press, are on the mail's line
            return _line("calendar", "Calendar", state, word, f"Outlook couldn't be read, so your calendar wasn't read either. {calendar['said']}")
        if outlook_sync.calendar_failure(store):
            return _line("calendar", "Calendar", *_TROUBLE, calendar["said"], "Try again", "sync")
        if state == "off":
            return _line("calendar", "Calendar", state, word, f"Outlook is closed, so your calendar isn't read. {calendar['said']}")
        return _line("calendar", "Calendar", "on", "Connected", calendar["said"])
    if _outlook_read(outlook):
        return _line("calendar", "Calendar", "off", "Not connected", "Not connected. Only meetings from invitations in your mail are shown.", "Connect the calendar")
    if outlook["state"] == "needs_yes":
        return _line("calendar", "Calendar", "off", "Not connected", "Not connected. Your calendar comes from Outlook, together with your mail.", "Connect to Outlook", "connect")
    return _line("calendar", "Calendar", "off", "Not connected", "Reading a calendar needs classic Outlook on Windows. Meetings from invitations in your mail are shown.")


# How each of the model's states stands on its line, and the word beside its name. static/ui/standing.js has the same.
MODEL = {
    "off": ("off", "Off"), "not_installed": ("off", "Off"), "never_opened": ("off", "Off"), "closed": ("off", "Off"),
    "no_model": ("off", "No model yet"), "starting": ("busy", "Starting…"), "downloading": ("busy", "Downloading…"),
    "loading": ("busy", "Loading…"), "ready": ("on", "On"), "elsewhere": ("on", "On"),
    "blocked": ("trouble", "Needs a look"), "failed": ("trouble", "Needs a look"),
}


def _model(view: dict[str, Any]) -> dict[str, Any]:
    state, word = MODEL["closed" if view["state"] == "elsewhere" and not view["model"] else view["state"]]
    paused = view["state"] == "downloading" and (view["action"] or {}).get("id") == "download"
    if paused:  # nothing goes on until its button is pressed
        state, word = "off", "Paused"
    elif state == "busy" and view["percent"] is not None:
        word = word.replace("…", f" {view['percent']}%")
    if view["state"] == "off":
        return _line("model", "Local AI model", state, word, view["said"], "How to turn it on")
    return _line("model", "Local AI model", state, word, view["said"], (view["action"] or {}).get("label", ""), "model")


def lines(store: Store, settings: Settings, model: dict[str, Any], job: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """The three lines, in the order they are shown. ``model``: how the model stands (``model_ready.Keeper.known``).
    ``job``: the run in progress (``Job.snapshot``)."""
    outlook = outlook_state.now(store, settings, job or {})
    return [mail(store, settings, outlook), _calendar(store, outlook), _model(model)]
