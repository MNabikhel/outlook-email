"""A made-up computer with LM Studio on it, for the tests: nothing on the real one is looked at or started.

``Computer`` stands in for what ``lm_studio.py`` does on a computer (its files, its program, ``lms``) and for LM
Studio's server. Time goes by only while CloseDesk waits, so a minute and a half takes no time. The rule under test
everywhere: LM Studio asked for its server while it isn't running starts a second, hidden one (``hidden``)."""

from __future__ import annotations

import json
from types import SimpleNamespace

import httpx

from controller_inbox import lm_studio, local_llm, model_ready

PROGRAM, LMS = "/made up/LM Studio", "/made up/.lmstudio/bin/lms"
GB = 1024**3
SMALL = "made-up/small-4b"
PORT = 1234


class Program:
    """LM Studio's program as CloseDesk started it: ``poll`` as subprocess says it."""

    def __init__(self) -> None:
        self.code: int | None = None

    def poll(self) -> int | None:
        return self.code


class Computer:
    def __init__(self, monkeypatch, *, installed: bool = True, opened_before: bool = True, models: tuple[str, ...] = (SMALL,)) -> None:
        self.now = 1000.0
        self.asleep = 0.0  # what the wall clock is ahead by, for sleep
        self.installed, self.has_lms = installed, installed and opened_before
        self.log: list[str] = []  # what was opened and asked, in order
        self.running = self.server = self.hidden = False
        self.takes = 5.0  # seconds until lms can see an LM Studio that was opened
        self.up_at: float | None = None
        self.program: Program | None = None
        self.refuses = self.refuses_lms = self.old_lms = False
        self.closes_at_once = False  # the person closes it while it starts
        self.server_starts = True
        self.other_program = self.wants_key = False
        self.models = {model: 5 * GB for model in models}
        self.loaded: list[str] = []
        self.loads: list[str] = []
        self.fails_to_load: bool | str = False  # or LM Studio's own words
        self.free: int | None = int(200e9)
        # Downloads: LM Studio's jobs, and what each look at one finds.
        self.jobs: dict[str, dict] = {}
        self.made = 0
        self.sizes: dict[str, int] = {}
        self.asked_for: list[str] = []
        self.a_look = 1e9  # bytes that come in between two looks
        self.at_wait = lambda: None  # called each time CloseDesk waits
        monkeypatch.setattr(model_ready, "time", SimpleNamespace(monotonic=lambda: self.now, sleep=self.wait, time=self.clock))
        monkeypatch.setattr(lm_studio, "look", lambda: lm_studio.Place(PROGRAM if self.installed else "", LMS if self.has_lms else ""))
        monkeypatch.setattr(lm_studio, "runs", self.runs)
        monkeypatch.setattr(lm_studio, "open_program", self.open_program)
        monkeypatch.setattr(lm_studio, "start_server", self.start_server)
        self.no_internet = False
        self.can_stop = True  # lms gives a download up when asked to (never tried on Windows)
        monkeypatch.setattr(lm_studio, "stop_download", self.stop_download)
        monkeypatch.setattr(lm_studio, "listening", lambda _url: self.tick() or self.server or self.other_program)
        monkeypatch.setattr(lm_studio, "free_space", lambda: self.free)
        monkeypatch.setattr(lm_studio, "cannot_run", lambda: "")
        client = httpx.Client(transport=httpx.MockTransport(self.answer))
        monkeypatch.setattr(local_llm.httpx, "get", lambda url, **kw: client.get(url, headers=kw.get("headers")))
        monkeypatch.setattr(local_llm.httpx, "post", lambda url, **kw: client.post(url, json=kw.get("json"), headers=kw.get("headers")))

    # ---- time ----

    def wait(self, seconds: float) -> None:
        self.now += seconds
        self.at_wait()
        self.tick()

    def clock(self) -> float:
        return self.now + self.asleep

    def tick(self) -> None:
        if self.up_at is not None and self.now >= self.up_at:
            self.up_at, self.running, self.has_lms = None, True, True

    # ---- the program and lms ----

    def open_program(self, program: str) -> Program:
        assert program == PROGRAM
        if self.refuses:
            raise lm_studio.Refused()
        self.log.append("opened")
        self.program = Program()
        if self.closes_at_once:
            self.program.code = 0
        else:
            self.up_at = self.now + self.takes
        return self.program

    def close(self, code: int = 0) -> None:
        """The person closes LM Studio's window: its server ends with it."""
        self.running = self.server = self.hidden = False
        self.up_at, self.loaded = None, []
        for job in self.jobs.values():  # as the real one: kept as far as it came, and not gone on with by itself
            job["status"] = "paused" if job["status"] == "downloading" else job["status"]
        if self.program:
            self.program.code = code

    def runs(self, lms: str) -> str:
        assert lms == LMS
        self.tick()
        if self.refuses_lms:
            return "refused"
        return "unknown" if self.old_lms else "open" if self.running else "closed"

    def start_server(self, lms: str, port: int, seconds: float) -> lm_studio.Asked:
        assert (lms, port) == (LMS, PORT) and seconds > 0
        self.log.append("server")
        if self.refuses_lms:
            return lm_studio.Asked(refused=True)
        if not self.running:
            self.running = self.hidden = True
        self.server = self.server_starts
        return lm_studio.Asked(ok=self.server_starts, said="" if self.server_starts else "Error: no")

    # ---- its server ----

    def answer(self, request: httpx.Request) -> httpx.Response:
        self.tick()
        if self.other_program:
            return httpx.Response(200, text="<html>another program</html>")
        if not self.server:
            raise httpx.ConnectError("refused", request=request)
        if self.wants_key:
            return httpx.Response(401, json={"error": "a key is needed"})
        path = request.url.path
        if path == "/v1/models":
            return httpx.Response(200, json={"data": [{"id": key} for key in self.models]})
        if path == "/api/v1/models":
            return httpx.Response(200, json={"models": [
                {"type": "llm", "key": key, "size_bytes": size, "max_context_length": 131072, "params_string": "4B",
                 "loaded_instances": [{"id": key, "config": {"context_length": 16384}}] if key in self.loaded else []}
                for key, size in self.models.items()
            ]})
        if path == "/api/v1/models/load":
            key = json.loads(request.content)["model"]
            self.loads.append(key)
            if self.fails_to_load:
                return httpx.Response(500, json={"error": self.fails_to_load if isinstance(self.fails_to_load, str) else "not enough memory to load the model"})
            self.loaded.append(key)
            return httpx.Response(200, json={"status": "loaded"})
        if path == "/api/v1/models/download":
            return self.download(json.loads(request.content)["model"])
        if path.startswith("/api/v1/models/download/status/"):
            return self.how_far(path.rsplit("/", 1)[1])
        return httpx.Response(404)

    def download(self, model: str) -> httpx.Response:
        self.asked_for.append(model)
        if model in self.models:
            return httpx.Response(200, json={"status": "already_downloaded"})
        if self.no_internet:
            return httpx.Response(500, json={"error": {"type": "unknown", "message": "Download failed: Network connection failed"}})
        job = next((name for name, kept in self.jobs.items() if kept["model"] == model), "")
        if job:  # asked again it goes on, under its own name, and tells a wrong size
            self.jobs[job]["status"] = "downloading"
            return httpx.Response(200, json={"job_id": job, "status": "downloading", "total_size_bytes": 64856})
        self.made += 1
        job = f"job_{self.made}"
        self.jobs[job] = {"model": model, "status": "downloading", "total_size_bytes": 4_000_000_000, "downloaded_bytes": 0}
        return httpx.Response(200, json={"job_id": job, "status": "downloading", "total_size_bytes": 4_000_000_000})

    def stop_download(self, lms: str, model: str) -> None:
        assert lms == LMS
        self.log.append("stop")
        if self.can_stop:
            self.jobs = {name: job for name, job in self.jobs.items() if job["model"] != model}

    def how_far(self, job: str) -> httpx.Response:
        if job not in self.jobs:
            return httpx.Response(404, json={"error": {"message": "no such job"}})
        found = self.jobs[job]
        if self.no_internet and found["status"] == "downloading":
            found["status"] = "failed"
        if found["status"] == "downloading":
            found["downloaded_bytes"] = min(found["total_size_bytes"], found["downloaded_bytes"] + self.a_look)
            if found["downloaded_bytes"] == found["total_size_bytes"]:
                found["status"], self.models[found["model"]] = "completed", self.sizes.get(found["model"], 4_000_000_000)
        return httpx.Response(200, json={"job_id": job, **found})


def finish(keeper: model_ready.Keeper) -> dict:
    """Wait for what CloseDesk is doing to LM Studio, and say how the model stands then."""
    while (worker := keeper._worker) is not None and worker.is_alive():  # a press meanwhile can start another
        worker.join(20)
        assert not worker.is_alive(), "CloseDesk never stopped waiting"
    return keeper.view(fresh=True)
