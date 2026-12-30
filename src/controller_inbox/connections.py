"""What is connected, in one line each: the mail, the calendar and the local model. The side bar of both views and the
top of Settings show these same lines, and the first set-up (first_setup.py) says what is wrong in their words. How the
model stands, and its button, are model_ready.py's words, here as in Settings and the set-up. Something switched off, or never set up, is no fault: only what was connected and
stopped working is ("trouble")."""

from __future__ import annotations

from typing import Any

from controller_inbox import outlook_desktop, outlook_sync
from controller_inbox.clock import format_when
from controller_inbox.config import Settings
from controller_inbox.store import Store


def _line(name: str, label: str, state: str, word: str, said: str, action: str = "", does: str = "") -> dict[str, Any]:
    """``word`` is what fits beside the name in the side bar, ``said`` the whole sentence. ``does``: what the button
    called ``action`` does ("connect", "sync", "sign-in"); without it, the button goes to the part of Settings to do it in."""
    return {"id": name, "label": label, "state": state, "word": word, "said": said,
            "action": {"id": does or "show", "label": action} if action else None}


def _mail(store: Store, settings: Settings, cfg: dict[str, Any], ready: bool, graph_note: str) -> dict[str, Any]:
    if cfg["consent"]:
        failed = outlook_sync.last_failure(store)
        if failed.get("error"):
            return _line("mail", "Mail", "trouble", "Needs a look", f"The last look at Outlook didn't work. {failed['error']}", "Try again", "sync")
        last = format_when(store.get_state(outlook_sync.LAST_SYNC_KEY) or "", settings.tz)
        read = f"Mail last read {last}." if last else "No mail read yet."
        return _line("mail", "Mail", "on", "Connected", f"Connected to Outlook. {read}{'' if cfg['auto'] else ' It is read only when you click Sync now.'}")
    if settings.graph_configured:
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
    if ready:
        return _line("mail", "Mail", "off", "Not connected", "Not connected to Outlook. CloseDesk reads the emails you put in its drop folder.", "Connect to Outlook", "connect")
    return _line("mail", "Mail", "on", "Drop folder", "CloseDesk reads the emails you put in its drop folder.", "How to add mail", "add")


def _calendar(store: Store, settings: Settings, cfg: dict[str, Any], ready: bool) -> dict[str, Any]:
    if cfg["consent"] and cfg["calendar"]:
        last = format_when(store.get_state(outlook_sync.CALENDAR_LAST_KEY) or "", settings.tz)
        read = f"Meetings last read {last}." if last else "No meetings read yet."
        if outlook_sync.last_failure(store):  # why, and Try again, are on the mail's line
            return _line("calendar", "Calendar", "trouble", "Needs a look", f"The last look at Outlook didn't work, so your calendar wasn't read either. {read}")
        failed = outlook_sync.calendar_failure(store)
        if failed:
            return _line("calendar", "Calendar", "trouble", "Needs a look", f"{failed['error']} {read}", "Try again", "sync")
        return _line("calendar", "Calendar", "on", "Connected", f"Connected to Outlook. {f'Meetings last read {last}.' if last else 'Meetings are read with the next sync.'}")
    if cfg["consent"]:
        return _line("calendar", "Calendar", "off", "Not connected", "Not connected. Only meetings from invitations in your mail are shown.", "Connect the calendar")
    if ready:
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


def mail(store: Store, settings: Settings) -> dict[str, Any]:
    """The mail's line alone."""
    from controller_inbox.overnight import GRAPH_NOTE_KEY

    note = (store.get_state(GRAPH_NOTE_KEY) or "") if settings.graph_configured else ""
    return _mail(store, settings, outlook_sync.config(store), not outlook_desktop.available(), note)


def lines(store: Store, settings: Settings, model: dict[str, Any]) -> list[dict[str, Any]]:
    """The three lines, in the order they are shown. ``model``: how the model stands (``model_ready.Keeper.known``)."""
    cfg = outlook_sync.config(store)
    ready = not outlook_desktop.available()
    return [mail(store, settings), _calendar(store, settings, cfg, ready), _model(model)]
