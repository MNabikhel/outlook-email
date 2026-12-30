"""The local model getting ready by itself: LM Studio opened, its server started, a model loaded, and all of it said.

When CloseDesk opens and the person uses a model, this opens LM Studio with its window, waits until it runs, has it
start its server and load the model, in the background: no page and no reading of mail waits for it. Later in the day it
notices when LM Studio has gone (closed, crashed, the computer slept) and brings it back once; closed again, it is left
closed. With no model downloaded it offers one that fits this computer, and LM Studio downloads it after one yes.

Never for someone who turned the model off, and only when the model's address is on this computer. Settings turns it off
(``AUTO_KEY``), or has LM Studio start without its window (``WINDOW_KEY``).

``Keeper.view`` is what ``GET /api/setup/model`` answers, and ``Keeper.do`` what a press of its one button does. What
is run on the computer is in ``lm_studio.py``.
"""

from __future__ import annotations

import json
import logging
import subprocess
import threading
import time
import webbrowser
from typing import TYPE_CHECKING, Any, Callable

import httpx

from controller_inbox import lm_studio, local_llm, model_choice
from controller_inbox.local_llm import ModelStatus, check_model

if TYPE_CHECKING:
    from controller_inbox.config import Settings
    from controller_inbox.store import Store

log = logging.getLogger(__name__)

AUTO_KEY = "lm_studio_auto"  # "0": CloseDesk doesn't open LM Studio by itself
WINDOW_KEY = "lm_studio_window"  # "0": LM Studio starts without its window
OTHER_KEY = "model_server_other"  # the model's address, when another program than LM Studio serves it (Ollama)
DOWNLOAD_KEY = "lm_studio_download"  # the download the person said yes to, until it is in or stopped

START_SECONDS = 180.0  # LM Studio can take a minute and a half on a slow computer
FIRST_SECONDS = 900.0  # the first opening waits for the person, who has a welcome to click through
HANDED_OVER_SECONDS = 45.0  # its program ended without a fault: another one may still be coming up
UNKNOWN_SECONDS = 15.0  # an lms that can't say whether LM Studio runs: asked for the server after this
SERVER_SECONDS = 15.0  # the least the server is given
WATCH_SECONDS = 10.0
GONE_SECONDS = 40.0  # not answering for this long is gone, not LM Studio opening itself again after an update
SLEPT_SECONDS = 60.0  # a gap this long between two looks: the computer slept
VIEW_SECONDS = 2.0  # pages asking at the same time share one look
KEPT_FREE = 3e9  # disk space a download leaves for the computer
STILL_SECONDS = 120.0  # a download that hasn't moved for this long is said to stand still
AGAIN_SECONDS = 30.0  # between two tries of a download that broke off
GIVE_UP_SECONDS = 1800.0  # a download that has brought nothing for this long is left for the person to try again


class Keeper:
    """One for each CloseDesk. At most one thing is done to LM Studio at a time (``_worker``)."""

    def __init__(self, settings: Settings, store: Store, *, on_ready: Callable[[], None] | None = None,
                 sleep: Callable[[float], None] = time.sleep, clock: Callable[[], float] = time.time) -> None:
        self.settings, self.store, self.on_ready = settings, store, on_ready
        self._sleep, self._clock = sleep, clock
        self._lock = threading.RLock()  # what is being done
        self._looking = threading.Lock()  # a look, which can take seconds: a press never waits for it
        self._worker: threading.Thread | None = None
        self._phase: dict | None = None  # what is being done now, as the view says it
        self._trouble: dict | None = None  # how the last try ended, when it didn't work
        self._opened: subprocess.Popen | None = None  # LM Studio's program, as CloseDesk last opened it
        self._seen: dict | None = None
        self._seen_at = 0.0
        self._was_up = False
        self._settled = False  # a model answered since LM Studio came up: its server isn't asked again each time
        self._tried_with: set[str] | None = None  # the downloaded models when one was last loaded: not over and over
        self._gone_since: float | None = None
        self._brought_back = False
        self._last_tick: float | None = None
        self._place: tuple[str, str] | None = None
        self._shown: model_choice.Suggested | None = None  # the model last offered: what a yes is a yes to
        self._stop = threading.Event()  # the person stopped the download
        self._go_on = threading.Event()  # the person asked for a download that stands still to go on

    # ---- the settings ----

    @property
    def auto(self) -> bool:
        return self.store.get_state(AUTO_KEY) != "0"

    @property
    def window(self) -> bool:
        return self.store.get_state(WINDOW_KEY) != "0"

    def choose(self, *, auto: bool | None = None, window: bool | None = None) -> None:
        for key, on in ((AUTO_KEY, auto), (WINDOW_KEY, window)):
            if on is not None:
                self.store.set_state(key, "1" if on else "0")

    def choices(self) -> dict[str, Any]:
        """For Settings: ``shown`` when there is something to choose (the model is on, and this computer's)."""
        return {"shown": bool(self._port()), "auto": self.auto, "window": self.window}

    def _port(self) -> int:
        """The port LM Studio's server is to answer on; 0 when the model is off, elsewhere, or another program's."""
        if self.settings.llm_mode == "off" or self.store.get_state(OTHER_KEY) == self.settings.llm_base_url:
            return 0
        return lm_studio.port_here(self.settings.llm_base_url)

    def _whose(self, status: ModelStatus) -> None:
        """Remember an address another program serves the model at, so LM Studio is never started for it."""
        if not status.reachable:
            return
        kept = self.store.get_state(OTHER_KEY) or ""
        theirs = status.base_url != "" and status.server != "lm_studio" and status.active
        now = self.settings.llm_base_url if theirs else "" if status.server == "lm_studio" else kept
        if now != kept:
            self.store.set_state(OTHER_KEY, now)

    # ---- what is so, without starting anything ----

    def view(self, *, fresh: bool = False) -> dict[str, Any]:
        """How the model stands: ``state``, ``said`` (a sentence), ``action`` (the one button), ``percent``, ``model``
        and ``suggested``. Asks LM Studio's server and ``lms daemon status`` at most every ``VIEW_SECONDS``."""
        if phase := self._phase:
            return dict(phase)
        with self._looking:
            seen = self._seen
            if fresh or not seen or time.monotonic() - self._seen_at > VIEW_SECONDS:
                seen = self._look()
                self._seen, self._seen_at = seen, time.monotonic()
            return dict(self._phase or seen)

    def _look(self) -> dict[str, Any]:
        settings = self.settings
        if settings.llm_mode == "off":
            return _view("off", "The local model is turned off in CloseDesk's settings file (.env).")
        here = ModelStatus(mode=settings.llm_mode, reachable=False, base_url=settings.llm_base_url)
        if here.elsewhere:
            status = check_model(settings)
            if status.active:
                return _view("elsewhere", f"{status.model} answers on {here.elsewhere}, which is another computer. The text of your mail is sent there.", model=status.model)
            return _view("elsewhere", f"The model is set to run on {here.elsewhere}, which is another computer, and it isn't answering. Start it there.")
        if lm_studio.listening(settings.llm_base_url):
            return self._look_at_server(check_model(settings, use_cache=False))
        if not self._port():
            name = local_llm.server_called(settings)
            name = "The program that runs your model" if name in ("LM Studio", "your model server") else name
            return _view("closed", f"{name} isn't running. Start it, and CloseDesk finds it by itself.")
        place = lm_studio.look()
        if self._trouble and place.state != "none":
            return dict(self._trouble)
        if place.state == "none":
            if why := lm_studio.cannot_run():
                return _view("not_installed", f"{why} CloseDesk works without a model.")
            return _view("not_installed", "LM Studio, the free program a local model runs in, isn't on this computer. CloseDesk works without it.", GET)
        if place.state == "unopened":
            return _view("never_opened", "LM Studio is installed but hasn't been opened yet. Open it once, and CloseDesk does the rest.", OPEN)
        if self._was_up and self.auto and not self._brought_back:
            return _view("closed", "LM Studio stopped answering. CloseDesk opens it again in a moment.", START)
        return _view("closed", "LM Studio is closed, so the model isn't running.", START)

    def _look_at_server(self, status: ModelStatus) -> dict[str, Any]:
        """The same, for a server that takes connections."""
        self._whose(status)
        if not status.reachable:
            if "key" in status.error:
                return _view("blocked", "LM Studio's server asks for a key. In LM Studio, open the Developer tab, then Server Settings, and switch off the one that asks for it.", AGAIN)
            if status.error.startswith("something else"):
                return _view("blocked", "Another program answers at LM Studio's address, so the model can't start. Close that program, then try again.", AGAIN)
            return _view("starting", "LM Studio is busy and hasn't answered yet.")
        loaded = model_choice.loaded_chat(status)
        if status.active and (loaded or not status.lm_studio or not local_llm.loading_now()):
            self._trouble, self._settled = None, True
            later = "" if loaded or not status.lm_studio else " It loads when you ask something."
            return _view("ready", f"The model is ready: {status.model}.{later}", model=status.model)
        if local_llm.loading_now():
            model = status.model or local_llm.remembered_model(self.settings)
            return _view("loading", _loading(model), model=model)
        if self._trouble:
            return dict(self._trouble)
        if not status.lm_studio:
            if status.server == "lm_studio":
                return _view("failed", "This LM Studio is too old for CloseDesk to load a model in it. Update LM Studio, then try again.", AGAIN)
            return _view("no_model", "The model server is running, but it has no model.")
        keys = model_choice._chat_keys(status)
        if model_choice.pinned(self.settings):
            return _view("failed", f"CloseDesk's settings file (.env) names the model {self.settings.llm_model}, and LM Studio doesn't have it. Download it in LM Studio, or delete that line.", AGAIN)
        if keys and model_choice.can_load(self.settings, status):
            return _view("closed", "LM Studio is running, but no model is loaded.", {"id": "start", "label": "Load the model"})
        return self._offer(bool(keys))

    def _offer(self, has_models: bool) -> dict[str, Any]:
        """No chat model that fits: the one to download, with its size, or why there is none."""
        begins = "None of the models in LM Studio fits this computer's memory." if has_models else "LM Studio has no chat model yet."
        model, why = model_choice.to_download(self.settings, lm_studio.free_space(), KEPT_FREE)
        if not model:
            return _view("no_model", f"{begins} {why}", AGAIN if "disk" in why else None)
        self._shown = model
        return _view(
            "no_model", f"{begins} {model.name} fits this computer: LM Studio downloads {_gb(model.gb)} from the internet, once.",
            {"id": "download", "label": f"Download {_gb(model.gb)}"}, suggested={"name": model.name, "gb": model.gb},
        )

    # ---- doing it ----

    def do(self, what: str) -> dict[str, Any]:
        """A press of the button: "start", "again", "download", "stop_download", or "get" (LM Studio's own download
        page, in the browser). Answers at once with how the model stands now; the rest goes on behind it."""
        if what == "get":
            if self._port() and not lm_studio.cannot_run():
                webbrowser.open(lm_studio.DOWNLOAD_PAGE)
            return self.view()
        if what == "stop_download":
            self._stop_download()
            return self.view(fresh=True)
        if what not in ("start", "again", "download"):
            raise ValueError("CloseDesk doesn't know that step.")
        if (phase := self._phase) and phase["state"] == "downloading":
            self._go_on.set()
            return self.view()
        if what == "again":
            local_llm.try_loads_again()
        self.start(by_person=True, download=what == "download")
        return self.view()

    def start(self, *, by_person: bool = False, download: bool = False, back: bool = False) -> bool:
        """Get the model ready in the background. False when that is being done already, so that two presses, or a
        press as CloseDesk opens, never open LM Studio twice; or when there is nothing of CloseDesk's to do."""
        with self._lock:
            if self._worker is not None and self._worker.is_alive():
                return False
            if not (self._port() or (by_person and lm_studio.listening(self.settings.llm_base_url))):
                return False
            if by_person:
                self._brought_back = False  # wanted again
            offered = self._shown if download else None
            if download and offered is None:  # nothing was offered yet, so this is no yes to its name and size
                return False
            if offered and (free := lm_studio.free_space()) is not None and free < offered.gb * 1e9 + KEPT_FREE:
                self._shown = self._seen = None  # the disk filled up since: said, or a smaller one offered
                return False
            self._trouble = self._seen = None
            self._stop.clear()
            self._go_on.clear()
            if by_person:
                self._say("starting", "Getting the model ready.")
            self._worker = threading.Thread(target=self._work, args=(by_person, back, offered), name="lm-studio", daemon=True)
            self._worker.start()
            return True

    def begin(self) -> None:
        """As CloseDesk opens (``cli._serve``): get the model ready, unless Settings says not to, and look after it
        from then on."""
        if self.auto:
            self.start()
        threading.Thread(target=self._watch, name="lm-studio-watch", daemon=True).start()

    def _say(self, state: str, said: str, action: dict | None = None, **more: Any) -> None:
        with self._lock:
            self._phase = _view(state, said, action, **more)

    def _ends(self, state: str, said: str, action: dict | None = None) -> bool:
        """How a try that didn't work ended, shown until the next one. Returns False, for the caller to."""
        self._trouble = _view(state, said, action or AGAIN)
        return False

    def _work(self, by_person: bool, back: bool, offered: model_choice.Suggested | None) -> None:
        ready = False
        try:
            if lm_studio.listening(self.settings.llm_base_url) or self._bring_up(by_person, back):
                ready = self._model(offered)
        except Exception:  # noqa: BLE001 - said on the page, and nothing else of CloseDesk depends on it
            log.exception("Getting the local model ready stopped")
            self._ends("failed", "Something went wrong while CloseDesk got the model ready. Try again, or open LM Studio yourself.")
        finally:
            with self._lock:
                self._phase, self._seen = None, None
                self._place = ("here", "closed")  # LM Studio seen open from here on is one the person opened
        if ready and self.on_ready:
            threading.Thread(target=self.on_ready, name="read-with-model", daemon=True).start()

    def _bring_up(self, by_person: bool, back: bool) -> bool:
        """Open LM Studio, wait until it runs, and have it start its server. True once the server answers."""
        port, place = self._port(), lm_studio.look()
        if not port or place.state == "none" or (place.state == "unopened" and not by_person):
            return False  # the first opening shows a welcome to click through: only when the person asks
        first = place.state == "unopened"
        until = time.monotonic() + (FIRST_SECONDS if first else START_SECONDS)
        if (first or self.window) and not self._open(place, until, back):
            return False
        place = lm_studio.look() if first else place
        if lm_studio.listening(self.settings.llm_base_url):  # it can switch its server on by itself
            return True
        if not self.window:
            self._say("starting", "Starting LM Studio without its window.")
        elif not self._phase or self._phase["state"] != "starting":
            self._say("starting", "Starting LM Studio's server.")
        asked = lm_studio.start_server(place.lms, port, max(until - time.monotonic(), SERVER_SECONDS))
        for _ in range(20 if asked.ok else 4):
            if lm_studio.listening(self.settings.llm_base_url):
                return True
            self._sleep(0.5)
        if asked.refused:
            return self._refused_tool()
        if asked.late or asked.ok:
            return self._late()
        if not place.program:
            return self._ends("failed", "CloseDesk couldn't start LM Studio: it isn't in any of its usual folders. Open LM Studio yourself, and CloseDesk goes on by itself.")
        return self._ends("failed", "LM Studio didn't start its server. Open LM Studio, go to its Developer tab and switch the server on.")

    def _open(self, place: lm_studio.Place, until: float, back: bool) -> bool:
        """LM Studio's program, open and seen by ``lms``. An LM Studio that runs already is left as it is."""
        runs = lm_studio.runs(place.lms) if place.lms else "unknown"
        if runs == "refused":
            return self._refused_tool()
        if runs == "open":
            return True
        first = not place.lms
        if self._opened is None or self._opened.poll() is not None:
            if not place.program:
                return True  # not found: lms starts it, without its window, or says that it can't
            try:
                self._opened = lm_studio.open_program(place.program)
            except lm_studio.Refused:
                return self._ends("blocked", "This computer didn't let CloseDesk open LM Studio: a security setting may block it. Open LM Studio yourself, and CloseDesk goes on by itself.")
            except FileNotFoundError:
                return self._ends("failed", "LM Studio was there a moment ago, and now it isn't. It may be updating itself: wait a minute, then try again.")
        self._say("starting", FIRST if first else (BACK if back else "") + OPENING)
        opened, asked_at, ended_at = self._opened, time.monotonic(), 0.0
        on_mac = place.program.endswith(".app")
        while time.monotonic() < until:
            self._sleep(1.0)
            if lm_studio.listening(self.settings.llm_base_url):
                return True
            lms = place.lms or lm_studio.look().lms
            runs = lm_studio.runs(lms) if lms else "closed"
            if runs == "refused":
                return self._refused_tool()
            if runs == "open" or (runs == "unknown" and time.monotonic() - asked_at > UNKNOWN_SECONDS):
                return True
            code = opened.poll()
            if code is None:
                continue
            if on_mac and code:  # macOS' "open" says no itself
                return self._ends("blocked", "This Mac didn't open LM Studio. Open LM Studio yourself, and CloseDesk goes on by itself.")
            ended_at = ended_at or time.monotonic()
            # It handed over to one that is still coming up (as "open" on a Mac does), or the person closed it.
            if time.monotonic() - ended_at > (FIRST_SECONDS if first and on_mac else HANDED_OVER_SECONDS):
                break
        else:
            return self._late()
        return self._ends("closed", "LM Studio was closed before it was ready, so the model isn't running.", START)

    def _refused_tool(self) -> bool:
        return self._ends("blocked", "This computer didn't let CloseDesk start LM Studio's server: a security setting may block it. In LM Studio, open the Developer tab and switch the server on.")

    def _late(self) -> bool:
        return self._ends("failed", "LM Studio is taking long to start, and may still be starting. Wait a minute, then try again.")

    # ---- the model in it ----

    def _model(self, offered: model_choice.Suggested | None) -> bool:
        """LM Studio's server answers: download the model the person said yes to, and load one when none is loaded.
        True once a model answers."""
        local_llm._status_cache.clear()
        status = check_model(self.settings, use_cache=False)
        for _ in range(20):  # just started, it can take a moment to list its models
            if status.reachable or not status.error.startswith("it "):
                break
            self._sleep(0.5)
            status = check_model(self.settings, use_cache=False)
        self._whose(status)
        if not status.reachable or not status.lm_studio:
            return status.active
        if offered:
            self._keep_download({"id": offered.id, "name": offered.name, "gb": offered.gb})
        self._was_up, self._tried_with = True, set(status.chat_models)
        if (wanted := self._kept_download()) and not self._download(wanted):
            return False
        for _ in range(20 if wanted else 1):  # it lists a model that just came in a moment later
            status = check_model(self.settings, use_cache=False)
            if status.chat_models:
                break
            self._sleep(0.5)
        self._tried_with = set(status.chat_models)
        if not model_choice.loaded_chat(status) and not model_choice.pinned(self.settings):
            key = model_choice.auto_choice(self.settings, status)
            if key:
                self._say("loading", _loading(key), model=key)
                load = model_choice.load_at_start(self.settings)
                if load.get("failed"):
                    return self._ends("failed", load["message"])
        return check_model(self.settings, use_cache=False).active

    # ---- the download, which is LM Studio's ----

    def _kept_download(self) -> dict | None:
        try:
            kept = json.loads(self.store.get_state(DOWNLOAD_KEY) or "null")
        except ValueError:
            return None
        # Only what is offered is ever downloaded, whatever is kept.
        return kept if isinstance(kept, dict) and any(model.id == kept.get("id") for model in model_choice.SUGGESTED) else None

    def _keep_download(self, wanted: dict | None) -> None:
        self.store.set_state(DOWNLOAD_KEY, json.dumps(wanted) if wanted else "")

    def _stop_download(self) -> None:
        with self._lock:
            self._stop.set()
            if self._worker is None or not self._worker.is_alive():
                self._keep_download(None)
                self._trouble = None
            elif self._phase and self._phase["state"] == "downloading":
                self._say("downloading", "Stopping the download.", percent=self._phase["percent"])

    def _ask(self, path: str, body: dict | None = None) -> tuple[int, dict]:
        """One request about the download to LM Studio's own server: its answer, or 0 when none came."""
        url = local_llm.lm_studio_root(self.settings.llm_base_url) + "/api/v1/models/download" + path
        headers = local_llm.auth_headers(self.settings)
        try:
            # Asked for one, LM Studio first looks on the internet what belongs to it.
            answer = local_llm.http_method("get")(url, headers=headers, timeout=10) if body is None else local_llm.http_method("post")(url, json=body, headers=headers, timeout=60)
            said = answer.json()
        except httpx.HTTPError:
            return 0, {}
        except ValueError:
            said = {}
        return answer.status_code, said if isinstance(said, dict) else {}

    def _download(self, wanted: dict) -> bool:
        """Have LM Studio download the model, and say how far it is until it is in. True once it is. LM Studio keeps
        what it has when it is closed or the internet goes, and asked again it goes on from there; so does this, for as
        long as the person's yes is kept (``DOWNLOAD_KEY``)."""
        name, job, got, percent = wanted["name"], str(wanted.get("job") or ""), -1, None
        moved = asked = time.monotonic()
        ask = not job
        if job:  # from before CloseDesk closed: one the person has since stopped in LM Studio isn't started again
            code, answer = self._ask(f"/status/{job}")
            ask = answer.get("status") in ("paused", "failed")
        self._say("downloading", f"Asking LM Studio for {name}.", STOP, percent=percent)
        while True:
            if self._stop.is_set():
                return self._stopped(wanted, job, percent)
            if ask or self._go_on.is_set():
                self._go_on.clear()
                ask, asked = False, time.monotonic()
                code, answer = self._ask("", {"model": wanted["id"]})
                if self._stop.is_set():
                    job = str(answer.get("job_id") or job)
                    continue
                if answer.get("status") in ("already_downloaded", "completed"):
                    self._keep_download(None)
                    return True
                if code == 404:
                    self._keep_download(None)
                    return self._ends("failed", f"LM Studio doesn't find {name} any more. Download a chat model in LM Studio itself, and CloseDesk goes on by itself.")
                if answer.get("job_id"):
                    job = str(answer["job_id"])
                    self._keep_download({**wanted, "job": job})
                elif code and not job:
                    return self._ends("failed", "LM Studio couldn't start the download: it may not reach the internet from here. Check the connection, then try again.", AGAIN)
            code, answer = self._ask(f"/status/{job}") if job else (0, {})
            status = answer.get("status")
            if status == "completed":
                self._keep_download(None)
                return True
            if code == 404:
                self._keep_download(None)
                return False  # stopped in LM Studio: offered again
            now = time.monotonic()
            if not code:
                if not lm_studio.listening(self.settings.llm_base_url):
                    return self._ends("closed", "LM Studio was closed during the download. What it has is kept, and the download goes on when LM Studio runs again.", START)
                if not job:
                    ask = now - asked > AGAIN_SECONDS
            else:
                have, total = _number(answer.get("downloaded_bytes")), _number(answer.get("total_size_bytes")) or wanted["gb"] * 1e9
                if have != got:
                    got, moved = have, now
                percent = min(99, int(100 * have / total))
                far = f"{_gb(have / 1e9)[:-3]} of {_gb(total / 1e9)}"
                if status == "paused":
                    moved = now  # the person did that in LM Studio
                    self._say("downloading", f"The download of {name} is paused in LM Studio, at {far}.", {"id": "download", "label": "Go on with it"}, percent=percent)
                elif (free := lm_studio.free_space()) is not None and free < 5e8 and status == "failed":
                    return self._ends("failed", f"The disk is full, so the download of {name} stopped at {far}. Make room, then try again.")
                elif status == "failed" or now - moved > STILL_SECONDS:
                    self._say("downloading", f"The download of {name} stands still at {far}. It goes on by itself once the internet is back.", STOP, percent=percent)
                    ask = status == "failed" and now - asked > AGAIN_SECONDS
                else:
                    self._say("downloading", f"LM Studio is downloading {name}: {far}. You can go on working.", STOP, percent=percent)
            if now - moved > GIVE_UP_SECONDS:
                return self._ends("failed", f"The download of {name} doesn't go on. Check the internet connection; at work, it may not be allowed. Then try again.")
            self._sleep(1.0)

    def _stopped(self, wanted: dict, job: str, percent: int | None) -> bool:
        """The person stopped the download: LM Studio is asked to give it up, and what came of that is said."""
        self._keep_download(None)
        self._shown = None
        if not job:
            return False
        self._say("downloading", "Stopping the download.", percent=percent)
        if self._ask(f"/status/{job}")[1].get("status") != "completed" and (lms := lm_studio.look().lms):
            lm_studio.stop_download(lms, wanted["id"])
        for _ in range(5):
            code, answer = self._ask(f"/status/{job}")
            if code != 200 or answer.get("status") == "completed":
                return False
            self._sleep(1.0)
        return self._ends("no_model", f"CloseDesk doesn't wait for {wanted['name']} any more, but LM Studio may go on downloading it. To stop it, open LM Studio and stop it in its list of downloads.", AGAIN)

    # ---- the rest of the day ----

    def _watch(self) -> None:
        while True:
            self._sleep(WATCH_SECONDS)
            try:
                self.tick()
            except Exception:  # noqa: BLE001 - the next look tries again
                log.warning("Looking after the local model failed", exc_info=True)

    def tick(self) -> None:
        """One look: LM Studio that has gone is brought back, once; one just installed, or that the person opened, has
        its server started and a model loaded; one a model was just downloaded into has it loaded."""
        now = self._clock()
        slept = self._last_tick is not None and now - self._last_tick > SLEPT_SECONDS
        self._last_tick = now
        if self._worker is not None and self._worker.is_alive():
            self._gone_since = None
            return
        if not self.auto or not self._port():
            self._was_up = False
            return
        if slept and self._was_up:
            self._brought_back, self._gone_since = False, None  # the computer closed it, not the person
        if lm_studio.listening(self.settings.llm_base_url):
            self._up()
            return
        if self._was_up:
            self._gone_since = now if self._gone_since is None else self._gone_since
            if now - self._gone_since < GONE_SECONDS:
                return
            self._was_up = self._settled = False
            self._gone_since = self._place = self._tried_with = None
            if self._brought_back:  # brought back already: the person closes it on purpose
                self._ends("closed", LEFT, START)
                return
            self._brought_back = True
            self.start(back=True)
            return
        place = lm_studio.look()
        before, self._place = self._place, (place.state, lm_studio.runs(place.lms) if place.lms else "closed")
        if before and self._place != before and self._place[0] == "here" and (before[0] != "here" or self._place[1] == "open"):
            self.start()

    def _up(self) -> None:
        """LM Studio's server answers."""
        self._was_up, self._gone_since, self._place = True, None, None
        if self._settled or self.view()["state"] == "ready":
            return
        status = check_model(self.settings)
        if status.lm_studio and not status.active and self._tried_with != set(status.chat_models) and (model_choice.auto_choice(self.settings, status) or self._kept_download()):
            self.start()


GET = {"id": "get", "label": "Get LM Studio"}
OPEN = {"id": "start", "label": "Open LM Studio"}
START = {"id": "start", "label": "Start LM Studio"}
AGAIN = {"id": "again", "label": "Try again"}
STOP = {"id": "stop_download", "label": "Stop the download"}
OPENING = "Opening LM Studio. You can minimise its window, but closing it stops the model."
FIRST = "LM Studio is opening for the first time. Click through its welcome, and CloseDesk does the rest."
BACK = "LM Studio had closed. "
LEFT = "LM Studio was closed again, so CloseDesk leaves it closed. Start it when you want the model."


def _view(state: str, said: str, action: dict | None = None, *, percent: int | None = None, model: str = "", suggested: dict | None = None) -> dict[str, Any]:
    return {"state": state, "said": said, "action": dict(action) if action else None, "percent": percent, "model": model, "suggested": suggested}


def _loading(model: str) -> str:
    return f"Loading {model or 'the model'} in LM Studio. This can take a minute or two."


def _number(value: Any) -> float:
    return float(value) if isinstance(value, (int, float)) and value > 0 else 0.0


def _gb(size: float) -> str:
    return f"{size:.1f} GB"
