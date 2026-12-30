"""Search by meaning: a local embedding model finds mail that says the same thing in other words."""

from __future__ import annotations

import math
import re

import httpx
import pytest

from controller_inbox import agent, semantic
from controller_inbox.assistant import pick_sources

# Each dimension is one idea; the fake model maps words onto them the way a real one maps meaning.
CONCEPTS = [
    {"trip", "offsite", "travel", "retreat"},
    {"portugal", "lisbon", "porto"},
    {"bank", "remittance", "account", "payments"},
    {"quote", "acme", "support"},
    {"budget", "totals", "q4"},
]
MODEL = "text-embedding-nomic-embed-text-v1.5"


class _FakeEmbeddings:
    """LM Studio with a chat model and an embedding model loaded."""

    def __init__(self, *, embedding_loaded: bool = True):
        self.embedding_loaded = embedding_loaded
        self.inputs: list[str] = []
        self.calls = 0

    def get(self, url, **_kwargs):
        request = httpx.Request("GET", url)
        models = [{"type": "llm", "key": "qwen/qwen3-4b", "loaded_instances": [{"id": "qwen/qwen3-4b"}]}]
        if self.embedding_loaded:
            models.append({"type": "embedding", "key": MODEL, "loaded_instances": [{"id": MODEL}]})
        return httpx.Response(200, request=request, json={"models": models})

    def post(self, url, json=None, **_kwargs):
        assert url.endswith("/v1/embeddings") and json["model"] == MODEL
        self.calls += 1
        self.inputs += json["input"]
        data = [{"index": i, "embedding": _vector(text)} for i, text in enumerate(json["input"])]
        return httpx.Response(200, request=httpx.Request("POST", url), json={"data": data})


def _vector(text: str) -> list[float]:
    words = set(re.findall(r"[a-z0-9]+", text.lower()))
    return [float(len(words & concept)) for concept in CONCEPTS] + [0.3]


@pytest.fixture(autouse=True)
def _model_on(settings):
    settings.llm = True


@pytest.fixture
def server(monkeypatch):
    fake = _FakeEmbeddings()
    monkeypatch.setattr(semantic.httpx, "get", fake.get)
    monkeypatch.setattr(semantic.httpx, "post", fake.post)
    return fake


def test_mail_is_found_by_meaning_when_no_words_match(store, settings, mail, server):
    budget, scam = mail["Q4 budget draft"], mail["Updated remittance details"]
    assert store.search_ranked(["team", "trip", "portugal"], limit=5) == [], "keyword search misses it"

    added = semantic.index_mail(store, settings)
    assert added >= 5 and server.inputs[0].startswith("search_document: ")
    assert not any("5566778899" in text for text in server.inputs), "files on flagged mail aren't indexed"

    found = semantic.search(store, settings, "team trip in Portugal")
    assert [email.id for email in found] == [budget.id], "the offsite memo mentions Lisbon, not Portugal"
    assert server.inputs[-1] == "search_query: team trip in Portugal"
    assert semantic.search(store, settings, "changed bank account") == [], "held mail is never given to the model"
    assert scam.id in {email.id for email in semantic.find_mail(store, settings, "remittance", ["remittance"], limit=5)[0]}, "its words find it"
    assert semantic.search(store, settings, "weather forecast") == [], "nothing close enough"

    calls = server.calls
    assert semantic.index_mail(store, settings) == 0 and server.calls == calls, "nothing new to index"
    budget.body_text = "The Q4 budget draft moved to the shared drive."
    store.upsert_email(budget)
    assert semantic.index_mail(store, settings) == 1, "only the changed email is indexed again"


def test_chat_and_the_search_tool_add_mail_close_in_meaning(store, settings, mail, server):
    budget = mail["Q4 budget draft"]
    semantic.index_mail(store, settings)

    sources, _today, _hits = pick_sources(store, "Where is the team trip in Portugal?", settings=settings)
    assert budget.id in [email.id for email in sources]
    assert pick_sources(store, "Where is the team trip in Portugal?")[0] == [], "keyword-only without settings"

    partial = pick_sources(store, "The trip in Portugal last year", settings=settings)[0]
    assert partial[0].id == budget.id and "FW: Acme quote" in [email.subject for email in partial], "a match on one word goes after"
    assert pick_sources(store, "Acme quote", settings=settings)[0][0].subject == "FW: Acme quote", "every word matches: it leads"

    ws = agent.Workspace(store=store, settings=settings, sources=[])
    listing = agent._search_mail(ws, "team trip in Portugal")
    assert "Q4 budget draft" in listing and "related in meaning, not by the same words" in listing
    keyword = agent._search_mail(ws, "Acme quote")
    assert "FW: Acme quote" in keyword.splitlines()[1] and "related in meaning" not in keyword.splitlines()[1]


def test_without_an_embedding_model_search_stays_keyword_only(store, settings, mail, monkeypatch):
    fake = _FakeEmbeddings(embedding_loaded=False)
    monkeypatch.setattr(semantic.httpx, "get", fake.get)
    monkeypatch.setattr(semantic.httpx, "post", fake.post)
    assert semantic.embedding_model(settings) == ""
    assert semantic.index_mail(store, settings) == 0 and fake.calls == 0
    assert semantic.search(store, settings, "team trip in Portugal") == []

    def refuse(*_args, **_kwargs):
        raise httpx.ConnectError("refused")

    semantic._model_cache.clear()
    monkeypatch.setattr(semantic.httpx, "get", refuse)
    assert semantic.index_mail(store, settings) == 0, "no server: nothing indexed, no error"

    settings.embedding_model = "off"
    monkeypatch.setattr(semantic.httpx, "post", refuse)
    assert semantic.search(store, settings, "team trip in Portugal") == []


def test_vectors_are_unit_length_and_a_named_model_skips_the_lookup(store, settings, mail, server, monkeypatch):
    settings.embedding_model = MODEL
    monkeypatch.setattr(semantic.httpx, "get", lambda *_a, **_k: pytest.fail("no lookup when the model is named"))
    vectors = semantic.embed(settings, ["Lisbon offsite", "bank account"])
    assert [round(math.sqrt(sum(x * x for x in v)), 4) for v in vectors] == [1.0, 1.0]
    assert semantic.index_mail(store, settings) > 0 and store.has_embeddings()


def test_a_new_index_with_as_many_vectors_is_searched_not_the_old_one(store, settings, mail, server, monkeypatch):
    budget = mail["Q4 budget draft"]
    semantic.index_mail(store, settings)
    assert [email.id for email in semantic.search(store, settings, "team trip in Portugal")] == [budget.id]
    # The mail's vectors are cleared (loading the sample mailbox does it) and the same rows indexed again with a
    # model that places ideas differently: as many rows, the same last row number, other vectors.
    with store.connect() as conn:
        conn.execute("DELETE FROM embeddings")
    original = semantic.httpx.post

    def other_model(url, json=None, **kwargs):
        response = original(url, json=json, **kwargs)
        data = response.json()["data"]
        for row in data:
            v = row["embedding"]
            row["embedding"] = [v[2], v[3], v[0], v[1], *v[4:]]
        return httpx.Response(200, request=response.request, json={"data": data})

    monkeypatch.setattr(semantic.httpx, "post", other_model)
    semantic.index_mail(store, settings)
    assert [email.id for email in semantic.search(store, settings, "team trip in Portugal")] == [budget.id]


def test_a_model_swapped_in_under_the_same_name_is_indexed_again(store, settings, mail, server, monkeypatch):
    budget, quote = mail["Q4 budget draft"], mail["FW: Acme quote"]
    semantic.index_mail(store, settings)
    rows = len(store.embedding_keys(MODEL))
    # Another embedding model is loaded under the same name: its vectors have twice as many numbers.
    original = semantic.httpx.post

    def bigger(url, json=None, **kwargs):
        response = original(url, json=json, **kwargs)
        data = response.json()["data"]
        for row in data:
            row["embedding"] = row["embedding"] * 2
        return httpx.Response(200, request=response.request, json={"data": data})

    monkeypatch.setattr(semantic.httpx, "post", bigger)
    quote.body_text += " Remittance advice to follow."
    store.upsert_email(quote)
    assert semantic.index_mail(store, settings) == rows, "the old model's vectors are made again"
    assert semantic.index_mail(store, settings) == 0
    assert [email.id for email in semantic.search(store, settings, "team trip in Portugal")] == [budget.id]


def test_search_compares_only_vectors_the_size_of_the_question(store, settings, mail, server):
    budget = mail["Q4 budget draft"]
    semantic.index_mail(store, settings)
    # One stray row from another model sorts first; it mustn't hide the rest.
    store.save_embeddings(MODEL, [("email:stray", "stray", "x", semantic._unit([1.0] * 12).tobytes())])
    with store.connect() as conn:
        conn.execute("UPDATE embeddings SET rowid = -1 WHERE key = 'email:stray'")
    assert [email.id for email in semantic.search(store, settings, "team trip in Portugal")] == [budget.id]


def test_sections_a_file_no_longer_has_are_dropped_from_the_index(store, settings, mail, server):
    budget = mail["Q4 budget draft"]
    memo = next(att for att in budget.attachments if att.filename == "Offsite memo.docx")
    memo.extracted_text = "[page 1]\nOpen item: confirm the deposit.\n\n[page 2]\nThe offsite moves to Lisbon on 14 November."
    store.upsert_email(budget)
    semantic.index_mail(store, settings)
    assert [email.id for email in semantic.search(store, settings, "Porto Portugal")] == [budget.id]

    # The file is read again and page 2 is gone: nothing in the mail mentions Lisbon now.
    memo.extracted_text = "[page 1]\nOpen item: confirm the deposit."
    store.upsert_email(budget)
    semantic.index_mail(store, settings)
    assert [key for key, _t, _b in store.embedding_rows(MODEL, prefix=f"file:{memo.id}:")] == [f"file:{memo.id}:page 1"]
    assert semantic.search(store, settings, "Porto Portugal") == []


def test_every_part_of_a_long_file_is_indexed(store, mail):
    budget = mail["Q4 budget draft"]
    memo = next(att for att in budget.attachments if att.filename == "Offsite memo.docx")
    memo.extracted_text = "\n\n".join(f"[page {n}]\n" + "Routine section. " * 120 for n in range(1, 60))
    memo.extracted_text += "\n\n[page 60]\n" + "Routine section. " * 100 + "FINDING: call-backs were skipped."
    pieces = [text for key, text in semantic._items(budget) if key.startswith(f"file:{memo.id}:")]
    assert pieces[-1].endswith("call-backs were skipped."), "every page, all of each page"
    body = sum(len(text.split("\n", 1)[1]) for text in pieces)
    assert body >= len(memo.extracted_text) * 0.95 and all(len(text.split("\n", 1)[1]) <= semantic.EMBED_CHARS for text in pieces)


def test_the_overnight_run_indexes_mail_for_search(store, settings, mail, server):
    from controller_inbox.overnight import run_overnight
    from test_bionic import AgreeingReader

    settings.overnight_file_summaries = 0
    result = run_overnight(store, settings, limit=1, sync_graph=False, reader=AgreeingReader())
    assert result["indexed_for_search"] >= 5
    assert "added to search by meaning: " in open(result["log_path"], encoding="utf-8").read()


def test_the_pages_show_what_is_indexed_and_index_on_request(store, settings, mail, server):
    import time

    from fastapi.testclient import TestClient

    from controller_inbox import web

    budget, scam = mail["Q4 budget draft"], mail["Updated remittance details"]
    app = web.create_app(settings, store)
    client = TestClient(app)

    setup = client.get("/settings").text
    assert "Search by meaning" in setup and MODEL in setup and "Index all mail now" in setup and "Last indexed <b>never</b>" in setup
    page = client.get(f"/inbox/{budget.id}").text
    assert "Add to search by meaning" in page and page.count("Not in search by meaning yet") == 2
    assert set(semantic.file_states(store, settings, scam).values()) == {"locked"}
    assert "Add to search by meaning" not in client.get(f"/inbox/{scam.id}").text, "flagged mail's files are never indexed"

    done = client.post(f"/inbox/{budget.id}/index", follow_redirects=False)
    assert done.status_code == 303 and done.headers["location"] == f"/inbox/{budget.id}?notice=indexed#files"
    page = client.get(f"/inbox/{budget.id}").text
    assert "search-state" not in page and "Add to search by meaning" not in page, "no button once everything is indexed, and no mark"
    assert "search-state" not in client.get(f"/inbox/{budget.id}/files/1").text
    coverage = semantic.coverage(store, settings)
    assert coverage["emails_done"] == 1 and coverage["waiting"] == coverage["emails"] - 1 and coverage["indexed_at"] == ""

    started = client.post("/settings/index", follow_redirects=False)
    assert started.headers["location"] == "/settings?notice=indexing#search"
    deadline = time.monotonic() + 60  # the job runs in the background; a slow machine needs more than a few seconds
    while app.state.job.snapshot()["state"] == "running" and time.monotonic() < deadline:
        time.sleep(0.05)
    assert app.state.job.snapshot()["result"]["kind"] == "index"
    setup = client.get("/settings").text
    assert "✓ Everything is indexed" in setup and "Index all mail now" not in setup and "Last indexed <b>never</b>" not in setup
    coverage = semantic.coverage(store, settings)
    assert coverage["waiting"] == 0 and coverage["sections_done"] == coverage["sections"] > 0

    memo = next(att for att in budget.attachments if att.filename == "Offsite memo.docx")
    memo.extracted_text += "\nA late addition."
    store.upsert_email(budget)
    page = client.get(f"/inbox/{budget.id}").text
    assert "Changed since it was added" in page and "Add to search by meaning" in page


def test_a_long_file_is_read_where_it_matches_in_meaning(store, settings, mail, server):
    budget = mail["Q4 budget draft"]
    memo = next(att for att in budget.attachments if att.filename == "Offsite memo.docx")
    memo.filename = "Notes.docx"
    memo.extracted_text = "\n\n".join(
        f"[page {n}]\n" + ("The retreat is booked in Porto for May. " if n == 25 else "Routine section. ") * 60 for n in range(1, 31)
    )
    store.upsert_email(budget)
    budget = store.get_email(budget.id)
    question = "Which country is the travel in?"

    ws = agent.Workspace(store=store, settings=settings, sources=[budget], question=question, current_id=budget.id)
    blocks = agent.file_context(ws, "Notes.docx: " + question, 6_000)
    assert "Porto" not in blocks[budget.id], "not indexed: the file is read from the start"
    assert any("from the start" in read for read in ws.reads)

    semantic.index_mail(store, settings)
    ws = agent.Workspace(store=store, settings=settings, sources=[budget], question=question, current_id=budget.id)
    blocks = agent.file_context(ws, "Notes.docx: " + question, 6_000)
    assert "The retreat is booked in Porto" in blocks[budget.id], "page 25 is picked by meaning"
    assert any(read.startswith("Read ") and "sections of Notes.docx" in read and read.endswith("(picked by meaning)") for read in ws.reads)


def test_the_chat_says_how_it_searched(store, settings, mail, server):
    report: dict = {}
    pick_sources(store, "Where is the team trip in Portugal?", settings=settings, report=report)
    assert report == {"how": "no_index", "meaning_hits": 0}
    assert "isn't indexed for meaning yet" in semantic.search_step(report["how"], settings, 0)

    semantic.index_mail(store, settings)
    pick_sources(store, "Where is the team trip in Portugal?", settings=settings, report=report)
    assert report == {"how": "meaning", "meaning_hits": 1}
    assert semantic.search_step("meaning", settings, 1) == f"Searched your mail by words and meaning ({MODEL}): 1 email found by meaning"


@pytest.mark.parametrize("with_numpy", [True, False])
def test_score_is_one_dot_product_for_blobs_arrays_and_the_matrix(monkeypatch, with_numpy):
    from array import array

    if not with_numpy:
        monkeypatch.setattr(semantic, "np", None)
    asked = array("f", [0.6, 0.8, 0.0])
    same, other, short = array("f", [0.6, 0.8, 0.0]), array("f", [0.0, 0.0, 1.0]), array("f", [1.0, 0.0])
    want = [1.0, 0.0, None]
    for vectors in ([same, other, short], [v.tobytes() for v in (same, other, short)]):
        got = semantic._score(asked, vectors)
        assert [None if g is None else round(g, 6) for g in got] == want
    assert semantic._score(asked, []) == []
    if with_numpy and semantic.np is not None:
        matrix = semantic.np.array([same, other], dtype=semantic.np.float32)
        assert [round(g, 6) for g in semantic._score(asked, matrix)] == [1.0, 0.0]
        assert semantic._score(short, matrix) == [None, None]


def test_search_asks_the_model_for_a_question_once(store, settings, mail, server):
    semantic.index_mail(store, settings)
    server.calls = 0
    first = semantic.search(store, settings, "team trip in Portugal")
    assert semantic.search(store, settings, "team trip in Portugal") == first
    assert server.calls == 1, "the question's vector is kept, as it is for the file sections"


def _index_from_settings(client, app) -> dict:
    """Index all mail now, and the job once it has ended."""
    import time

    assert client.post("/settings/index", follow_redirects=False).headers["location"] == "/settings?notice=indexing#search"
    deadline = time.monotonic() + 60
    while app.state.job.snapshot()["state"] == "running" and time.monotonic() < deadline:
        time.sleep(0.05)
    return app.state.job.snapshot()


def test_an_index_that_stopped_says_so_and_one_with_nothing_new_too(store, settings, mail, server, monkeypatch):
    """With LM Studio's server closed since the page was opened, "Indexed for search: 0 emails" was said, in green."""
    from fastapi.testclient import TestClient

    from controller_inbox import web

    app = web.create_app(settings, store)
    client = TestClient(app)
    assert semantic.embedding_model(settings) == MODEL

    def refuse(*_args, **_kwargs):
        raise httpx.ConnectError("refused")

    with monkeypatch.context() as closed:
        closed.setattr(semantic.httpx, "post", refuse)
        job = _index_from_settings(client, app)
    assert job["state"] == "error" and job["about"] == {"kind": "index"}
    assert job["error"].startswith("the search model stopped answering. Check the model in Settings → Local model")
    assert "Indexing stopped." in client.get("/").text and "Indexed for search" not in client.get("/").text
    assert _index_from_settings(client, app)["result"]["indexed"] > 0
    assert "file sections added" in client.get("/").text
    assert _index_from_settings(client, app)["result"]["indexed"] == 0
    assert "Nothing new to index." in client.get("/").text


def test_check_again_looks_for_the_search_model_too(store, settings, mail, server, monkeypatch):
    """Started after Settings was opened, the search model stayed "Off" for up to a minute of pressing Check again."""
    from fastapi.testclient import TestClient

    from controller_inbox import web

    client = TestClient(web.create_app(settings, store))
    page = {"X-CloseDesk": "1"}
    server.embedding_loaded = False
    assert client.get("/api/settings", headers=page).json()["search"]["model"] == ""
    server.embedding_loaded = True
    assert client.get("/api/settings", headers=page).json()["search"]["model"] == "", "asked again once a minute at most"
    assert client.get("/api/settings?recheck=1", headers=page).json()["search"]["model"] == MODEL
    server.embedding_loaded = False
    assert "Index all mail now" in client.get("/settings").text
    assert "Index all mail now" not in client.get("/settings?recheck=1").text


def test_the_sample_mailbox_loaded_again_puts_the_last_runs_result_away(settings, loaded, server):
    """Today went on saying "Indexed for search. 32 emails and file sections added." of the mail just replaced."""
    from fastapi.testclient import TestClient

    from controller_inbox import web

    app = web.create_app(settings, loaded)
    client = TestClient(app)
    assert _index_from_settings(client, app)["result"]["indexed"] > 0
    assert "Indexed for search" in client.get("/").text
    assert client.post("/api/settings/sample", headers={"X-CloseDesk": "1"}).status_code == 200
    assert "Indexed for search" not in client.get("/").text and app.state.job.snapshot()["state"] == "idle"


# A text the embedding model refuses, a model that fails, and mail held while it is indexed ---------------------------


def _refusing(server, monkeypatch, refused, status=400):
    """The server refuses every request with a text ``refused`` says yes to, as llama.cpp does one that is too long."""
    answer = server.post

    def post(url, json=None, **kwargs):
        if any(refused(text) for text in json["input"]):
            server.calls += 1
            said = {"error": "input is too large to process. increase the physical batch size"}
            return httpx.Response(status, request=httpx.Request("POST", url), json=said)
        return answer(url, json=json, **kwargs)

    monkeypatch.setattr(semantic.httpx, "post", post)


@pytest.mark.parametrize("status", [400, 500])
def test_one_text_the_model_wont_take_doesnt_stop_the_rest(store, settings, mail, server, monkeypatch, status):
    budget = mail["Q4 budget draft"]
    budget.body_text = "4410 " * 300
    store.upsert_email(budget)
    _refusing(server, monkeypatch, lambda text: text.count("4410") > 100, status)
    assert semantic.index_mail(store, settings) == len(store.embedding_keys(MODEL)) > 1
    assert semantic.coverage(store, settings)["waiting"] == 0, "the long one by its beginning"
    assert semantic.index_mail(store, settings) == 0


def test_a_text_refused_even_when_shortened_is_left_out_alone(store, settings, mail, server, monkeypatch):
    subject = mail["Q4 budget draft"].subject
    _refusing(server, monkeypatch, lambda text: subject in text)
    assert semantic.index_mail(store, settings) > 0
    done = semantic.coverage(store, settings)
    assert done["waiting"] == 1 and done["emails_done"] == done["emails"] - 1
    assert semantic.index_mail(store, settings) == 0, "not a server that stopped answering"


def test_a_server_that_refuses_everything_has_stopped(store, settings, mail, server, monkeypatch):
    _refusing(server, monkeypatch, lambda _text: True)
    assert semantic.index_mail(store, settings) == -1
    assert server.calls < 6, "it isn't asked about every text"


def test_a_run_says_when_search_by_meaning_wasnt_brought_up_to_date(store, settings, mail, monkeypatch):
    from controller_inbox import overnight

    settings.llm = False
    monkeypatch.setattr(overnight, "index_mail", lambda *_a, **_k: -1)
    result = overnight.run_overnight(store, settings, sync_graph=False)
    assert "Search by meaning isn't up to date" in result["model_note"] and result["indexed_for_search"] == 0


def test_a_search_the_model_didnt_answer_says_it_was_by_words_only(store, settings, mail, server, monkeypatch):
    semantic.index_mail(store, settings)
    semantic._question_cache.clear()
    _refusing(server, monkeypatch, lambda _text: True)
    found, by_meaning, how = semantic.find_mail(store, settings, "team trip in Portugal", ["trip", "portugal"], limit=5)
    assert not by_meaning and how == "no_answer"
    said = semantic.search_step(how, settings, 0)
    assert "by words only" in said and "nothing extra by meaning" not in said


def test_mail_held_while_the_mail_is_indexed_isnt_given_to_the_model(store, settings, mail, server, monkeypatch):
    from controller_inbox import fraud

    monkeypatch.setattr(semantic, "BATCH", 1)
    budget = mail["Q4 budget draft"]
    budget.body_text = "SECRETWORD " + budget.body_text
    store.upsert_email(budget)
    answer = server.post
    given = []

    def post(url, json=None, **kwargs):
        given.append(json["input"])
        if len(given) == 1:  # the user marks it as fraud while another email is being indexed
            fraud.record_fraud_verdict(store, settings, budget.id, verdict="fraud", scope="email", note="")
        return answer(url, json=json, **kwargs)

    monkeypatch.setattr(semantic.httpx, "post", post)
    order = sorted(store.list_emails(limit=50), key=lambda email: email.id == budget.id)  # that one last
    semantic.index_mail(store, settings, emails=order)
    assert len(given) >= 3 and not any("SECRETWORD" in text for batch in given for text in batch)
    said = [text for batch in given for text in batch]
    assert not any(budget.subject in text for text in said), "nor its subject"


def test_a_vector_made_of_mail_held_meanwhile_isnt_kept(store, settings, mail, server, monkeypatch):
    from controller_inbox import fraud

    budget = mail["Q4 budget draft"]
    answer = server.post

    def post(url, json=None, **kwargs):
        fraud.record_fraud_verdict(store, settings, budget.id, verdict="fraud", scope="email", note="")
        return answer(url, json=json, **kwargs)

    monkeypatch.setattr(semantic.httpx, "post", post)
    semantic.index_mail(store, settings, emails=[store.get_email(budget.id)])
    assert not store.embedding_keys(MODEL, email_id=budget.id)


def test_an_email_that_cant_be_checked_for_held_mail_leaves_the_others_to_index_and_count(settings, loaded, server, monkeypatch):
    """One such email stopped the index of all the mail, and Settings with it. What it says never goes to the model."""
    from controller_inbox import fraud

    settings.llm = True
    odd = next(email for email in loaded.list_emails(limit=-1) if not fraud.attachments_locked(email) and email.body_text)
    real = fraud._held_in

    def held_in(store, email, near=None):
        if email.id == odd.id:
            raise RuntimeError("no reading of this one")
        return real(store, email, near)

    before = semantic.coverage(loaded, settings)
    monkeypatch.setattr(fraud, "_held_in", held_in)
    assert semantic.index_mail(loaded, settings) > 0
    after = semantic.coverage(loaded, settings)
    assert after["emails"] == after["emails_done"] == before["emails"] - 1
    assert not any(odd.body_text.strip()[:60] in text for text in server.inputs)
