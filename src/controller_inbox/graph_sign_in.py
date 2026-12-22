"""Signing in to Microsoft 365 from Settings → Sync inbox, in both views: the page shows Microsoft's address and the
code to type there, and says when it is done. IT sets the connection up once (README); a sign-in runs out now and
then, and the people using CloseDesk never see a terminal to give it a new one."""

from __future__ import annotations

import logging
import threading
from typing import TYPE_CHECKING, Any

from controller_inbox.config import Settings
from controller_inbox.pipeline import SYNC_CURSOR
from controller_inbox.store import Store

if TYPE_CHECKING:  # loaded where it is used: what signs in to Microsoft is slow to load, and most never do
    from controller_inbox import graph

log = logging.getLogger(__name__)

DONE = "You're signed in to Microsoft 365{who}. Click Process new mail to read what came in."
RAN_OUT = "The sign-in wasn't finished in time, so nothing changed. Click the button for a new code."
OFFLINE = "CloseDesk couldn't reach Microsoft 365, so nothing changed. Check that this computer is online, then click the button again."
REFUSED = "Microsoft didn't finish the sign-in, so nothing changed. Try again; if it stays, ask your IT team to allow CloseDesk."


NOTHING = {"state": "", "code": "", "url": "", "said": ""}


def _why(exc: Exception) -> str:
    from controller_inbox import graph

    return OFFLINE if graph.said(exc) == graph.NOT_REACHED else REFUSED


class SignIn:
    """The sign-in asked for in Settings: one at a time, and a new one takes the last one's place."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._flow: dict[str, Any] = {}
        self._shown = dict(NOTHING)
        self._read = ""  # when Microsoft 365 had last been read as the sign-in ended

    def view(self, store: Store, settings: Settings) -> dict[str, Any]:
        """``can``: someone signs in on this computer (with an app's own secret, IT's set-up, nobody does). ``state``:
        "waiting" for the code to be typed at Microsoft, "done", "failed", or "". How it ended is said until mail is
        read again, or a new sign-in is needed: CloseDesk may stay open for weeks."""
        from controller_inbox.overnight import GRAPH_NOTE_KEY

        with self._lock:
            shown = self._shown
            if shown["state"] in ("done", "failed"):
                read = (store.get_state(SYNC_CURSOR) or "") != self._read
                if read or (shown["state"] == "done" and store.get_state(GRAPH_NOTE_KEY)):
                    shown = self._shown = dict(NOTHING)
            return {"can": settings.graph_configured and not settings.azure_client_secret, **shown}

    def start(self, store: Store, settings: Settings) -> dict[str, Any]:
        """Asks Microsoft for a code, and waits in the background until it is typed there or runs out."""
        from controller_inbox import graph
        from controller_inbox.cli import _graph_mailbox

        try:
            client = _graph_mailbox(settings).client
            flow = client.begin_sign_in()
        except Exception as exc:
            log.warning("Couldn't start the Microsoft 365 sign-in", exc_info=True)
            return self._show({}, "failed", said=_why(exc), read=store.get_state(SYNC_CURSOR) or "")
        shown = self._show(flow, "waiting", code=flow["user_code"], url=flow.get("verification_uri") or graph.SIGN_IN_PAGE)
        threading.Thread(target=self._finish, args=(client, flow, store), name="microsoft-sign-in", daemon=True).start()
        return shown

    def _show(self, flow: dict[str, Any], state: str, *, code: str = "", url: str = "", said: str = "", read: str = "") -> dict[str, Any]:
        with self._lock:
            self._flow["expires_at"] = 0  # the one before, if it still waits, stops
            self._flow, self._read = flow, read
            self._shown = {"state": state, "code": code, "url": url, "said": said}
            return dict(self._shown)

    def _finish(self, client: graph.GraphClient, flow: dict[str, Any], store: Store) -> None:
        from controller_inbox import graph
        from controller_inbox.overnight import GRAPH_NOTE_KEY

        try:
            who, why = client.finish_sign_in(flow)
            if not why:
                store.set_state(GRAPH_NOTE_KEY, "")
                state, said = "done", DONE.format(who=f" as {who}" if who else "")
            else:
                log.warning("The Microsoft 365 sign-in wasn't finished: %s", why)
                state, said = "failed", RAN_OUT if why in graph.RAN_OUT else REFUSED
        except Exception as exc:
            log.warning("The Microsoft 365 sign-in failed", exc_info=True)
            state, said = "failed", _why(exc)
        with self._lock:
            if self._flow is flow:
                self._read = store.get_state(SYNC_CURSOR) or ""
                self._shown = {"state": state, "code": "", "url": "", "said": said}
