"""Search by meaning with a local embedding model, next to keyword search.

"When does the Northwind contract renew?" should find a file that says "the agreement
renews automatically on 31 December", even though "contract" isn't in it. LM Studio
serves embedding models on the same server as chat models and ships one
(nomic-embed-text), so this uses whichever embedding model it has. The overnight run
stores one vector per email and per file section; with no embedding model, search
stays keyword-only. Nothing leaves the computer.
"""

from __future__ import annotations

import hashlib
import math
import re
import time
from array import array
from collections.abc import Callable
from datetime import datetime
from importlib.util import find_spec
from itertools import islice
from typing import Any

import httpx

from controller_inbox import documents, memo, pay_accounts
from controller_inbox.config import Settings
from controller_inbox.fraud import attachments_locked, for_the_model, held_neighbours, model_waits, subject_for_model
from controller_inbox.local_llm import auth_headers, http_method, lm_studio_root
from controller_inbox.models import AttachmentRecord, EmailRecord
from controller_inbox.patterns import module_when_used
from controller_inbox.store import Store

# Loaded the first time vectors are compared: most of what CloseDesk opened to start was numpy, and without an
# embedding model none of it is used.
np = module_when_used("numpy") if find_spec("numpy") else None

EMBED_CHARS = 1_500
SHORT_CHARS = 350  # of a text the model refuses whole: 512 tokens of nothing but figures is about this
BATCH = 16
MAX_PIECES = 250
# Emails read and indexed together when all the mail is.
AT_ONCE = 1_000
# Embedding models score unrelated text well above zero (nomic-embed-text: about 0.45-0.65), so a
# hit must also stand out from the rest of the mail for this query and be close to the best one.
MIN_SCORE = 0.6
MIN_LIFT = 2.5
NEAR_TOP = 0.08
_CACHE_SECONDS = 60.0
INDEXED_AT = "embeddings_indexed_at"
_model_cache: dict[str, tuple[float, str]] = {}
_vector_cache: dict[tuple[str, str], tuple[str, list[str], Any]] = {}


def base_url(settings: Settings) -> str:
    return (settings.embedding_base_url or settings.llm_base_url).rstrip("/")


def embedding_model(settings: Settings) -> str:
    """The embedding model to use: the setting, else one the server has. "" when there is none."""
    chosen = settings.embedding_model.strip()
    if chosen.lower() == "off" or settings.llm_mode == "off":
        return ""
    if chosen:
        return chosen
    base = base_url(settings)
    cached = _model_cache.get(base)
    if cached and time.monotonic() - cached[0] < _CACHE_SECONDS:
        return cached[1]
    found = _find_model(settings, base)
    _model_cache[base] = (time.monotonic(), found)
    return found


def forget_model() -> None:
    """Look for the embedding model again at the next use ("Check again"), not at what was found in the last minute."""
    _model_cache.clear()


def _find_model(settings: Settings, base: str) -> str:
    root = lm_studio_root(base)
    try:
        data = http_method("get")(root + "/api/v1/models", headers=auth_headers(settings), timeout=2.0).json()
        models = [m for m in data.get("models", []) if isinstance(m, dict) and "embed" in str(m.get("type", "")).lower()]
        models.sort(key=lambda m: not m.get("loaded_instances"))
        if models and models[0].get("key"):
            return str(models[0]["key"])
    except (httpx.HTTPError, ValueError, AttributeError, TypeError):
        pass
    try:
        data = http_method("get")(base + "/models", headers=auth_headers(settings), timeout=2.0).json()
        ids = [str(m.get("id")) for m in data.get("data", []) if isinstance(m, dict) and "embed" in str(m.get("id", "")).lower()]
        return ids[0] if ids else ""
    except (httpx.HTTPError, ValueError, AttributeError, TypeError):
        return ""


def embed(settings: Settings, texts: list[str], *, query: bool = False) -> list[array] | None:
    """Unit-length vectors for ``texts``, or None when no embedding model answers, or it refuses them."""
    try:
        return _embed(settings, texts, query=query)
    except httpx.HTTPStatusError:
        return None


def _embed(settings: Settings, texts: list[str], *, query: bool = False) -> list[array] | None:
    """``embed``, raising ``HTTPStatusError`` when the server answers and refuses: one of ``texts`` can be more than
    the model reads at once."""
    model = embedding_model(settings)
    if not model or not texts:
        return None
    if "nomic" in model.lower():
        texts = [("search_query: " if query else "search_document: ") + text for text in texts]
    texts = pay_accounts.texts_without_held(settings, texts)
    try:
        response = http_method("post")(
            base_url(settings) + "/embeddings",
            json={"model": model, "input": texts},
            headers=auth_headers(settings),
            timeout=httpx.Timeout(max(settings.llm_timeout, 60.0), connect=5.0),
        )
        response.raise_for_status()
        rows = sorted(response.json()["data"], key=lambda row: row.get("index", 0))
        vectors = [_unit(row["embedding"]) for row in rows]
    except httpx.HTTPStatusError:
        raise
    except (httpx.HTTPError, ValueError, KeyError, TypeError):
        return None
    return vectors if len(vectors) == len(texts) and all(len(v) for v in vectors) else None


def _each(settings: Settings, texts: list[str], *, held: Callable[[], bool] = lambda: False) -> list[array | None] | None:
    """A vector for each of ``texts`` that go together. A batch the server refuses is asked one text at a time, and a
    text it refuses again by its beginning only (a page of figures is more tokens than a model of 512 takes): None for
    one it won't take even so, or once mail has been held since (``held``: the rest wait for the next run). None for them all when it stopped answering, or refuses any text at all."""
    if (vectors := embed(settings, texts)) is not None:
        return vectors
    out: list[array | None] = []
    for text in texts:
        vector = None
        for piece in (text, text[: len(text) // 2], text[:SHORT_CHARS]):
            if held():
                return out + [None] * (len(texts) - len(out))
            try:
                found = _embed(settings, [piece])
            except httpx.HTTPStatusError:
                continue
            if found is None:
                return None
            vector = found[0]
            break
        out.append(vector)
        if len(out) == 1 and vector is None and embed(settings, ["A"]) is None:
            return None  # it refuses everything: no model loaded, or it crashed
    return out


def _unit(values) -> array:
    vector = array("f", (float(x) for x in values))
    norm = math.sqrt(sum(x * x for x in vector)) or 1.0
    return array("f", (x / norm for x in vector))


def _items_head(email: EmailRecord) -> list[tuple[str, str]]:
    if attachments_locked(email):
        # Held as possible payment fraud: the model is given nothing of it, not even who sent it. The words of its
        # subject and its sender's name still find it (``find_mail``). A vector made before it was held is deleted.
        return []
    head = f"{subject_for_model(email)}\nFrom {email.sender_name or email.sender_email}"
    return [(f"email:{email.id}", f"{head}\n{(email.body_text or '')[:EMBED_CHARS]}")]


def _items(email: EmailRecord) -> list[tuple[str, str]]:
    """(key, text) for the email and each section of its files. Files on flagged mail are left out."""
    items = _items_head(email)
    if attachments_locked(email):
        return items
    for att in email.attachments:
        items += _file_items(att)
    return items


def _file_items(att: AttachmentRecord) -> list[tuple[str, str]]:
    """(key, text) for each section of a file (PDF pages, sheets, slides, Word sections), long ones in pieces."""
    text = att.extracted_text or ""
    if not text.strip():
        return []
    pieces = [
        (f"file:{att.id}:{part.label}" + (f":{start}" if start else ""), f"{att.filename} · {part.label}\n{part.text[start: start + EMBED_CHARS]}")
        for part in documents.split_parts(text)
        for start in range(0, max(len(part.text), 1), EMBED_CHARS)
    ]
    return pieces[:MAX_PIECES]


def _key(text: str) -> str:
    return hashlib.sha1(text.encode("utf-8", "replace")).hexdigest()[:16]


# Each file's (key, ``_key`` of its text) pairs, by the file's id, name and a digest of its text: Setup's count of
# what is indexed goes over every file of the mail on each load, and splitting them into sections is most of it.
_FILE_KEYS = memo.LRU(12_000)


def _file_keys(att: AttachmentRecord) -> list[tuple[str, str]]:
    """``_file_items`` as (key, ``_key(text)``)."""
    text = att.extracted_text or ""
    if not text.strip():
        return []
    digest = hashlib.blake2b(text.encode("utf-8", "replace"), digest_size=16).digest()
    return _FILE_KEYS.get_or((att.id, att.filename, digest), lambda: [(key, _key(piece)) for key, piece in _file_items(att)])


def _item_keys(email: EmailRecord) -> list[tuple[str, str]]:
    """``_items`` as (key, ``_key(text)``)."""
    out = [(key, _key(text)) for key, text in _items_head(email)]
    if attachments_locked(email):
        return out
    for att in email.attachments:
        out += _file_keys(att)
    return out


def index_mail(
    store: Store,
    settings: Settings,
    *,
    emails: list[EmailRecord] | None = None,
    on_progress: Callable[[int, int, str], None] | None = None,
) -> int:
    """Store vectors for emails and file sections that don't have one for their current text (all mail, or
    ``emails``). Returns how many were added, or -1 when the embedding model stopped answering. A text the model
    won't take isn't added, and is tried again the next time."""
    if not embedding_model(settings) or model_waits(store):  # mail not checked for payment fraud yet: at a later run
        return 0
    if emails is not None:
        return _index(store, settings, emails, on_progress)
    # All of it, ``AT_ONCE`` emails at a time: a large mailbox's texts would take gigabytes held together.
    todo = 0
    if on_progress and store.count_emails() > AT_ONCE:
        todo = _waiting(store, settings)
    added = done = 0
    mail = store.every_email()
    while part := list(islice(mail, AT_ONCE)):
        last = 0

        def step(at: int, of: int, name: str) -> None:
            nonlocal last
            last = at
            on_progress(done + at, max(todo, done + of), name)

        got = _index(store, settings, part, step if on_progress else None)
        if got < 0:
            return -1
        added += got
        done += last
    store.set_state(INDEXED_AT, datetime.now(settings.tz).isoformat(timespec="seconds"))
    return added


def _waiting(store: Store, settings: Settings) -> int:
    """How many texts of all the mail have no vector yet, for the bar at the top."""
    have = store.embedding_keys(embedding_model(settings))
    near = held_neighbours(store)
    return sum(have.get(key) != text_key for email in store.every_email() if (given := for_the_model(store, email, near=near)) is not None for key, text_key in _item_keys(given))


def _index(store: Store, settings: Settings, emails: list[EmailRecord], on_progress: Callable[[int, int, str], None] | None) -> int:
    """``index_mail`` for these emails."""
    model = embedding_model(settings)
    have = store.embedding_keys(model)
    owners = store.embedding_owners(model)
    items: dict[str, tuple[str, str]] = {}
    indexed = set()
    held = set(store.held_ids())
    near = held_neighbours(store)
    for email in emails:
        indexed.add(email.id)
        # A reply quoting held mail is indexed by its own words (fraud.as_model_reads), as ``coverage`` counts it.
        if (given := for_the_model(store, email, near=near)) is None:
            continue
        for key, text in _items(given):
            items[key] = (email.id, text)
    # Sections a file no longer has (or files the email no longer has) would still be found by search.
    stale = [key for key, (email_id, _size) in owners.items() if email_id in indexed and key not in items]
    if stale:
        store.delete_embeddings(model, stale)
        _forget(store, model)
    todo = [key for key, (_email_id, text) in items.items() if have.get(key) != _key(text)]

    def as_held_now() -> None:
        """Mail held as possible payment fraud since the texts were taken goes to the model no more, nor what quotes
        it or passes its files on: their texts are taken again."""
        nonlocal held
        if (now := set(store.held_ids())) == held:
            return
        held, near = now, held_neighbours(store)
        texts: dict[str, tuple[str, str]] = {}
        for email_id in {email_id for email_id, _text in items.values()}:
            if (email := store.get_email(email_id)) is not None and (given := for_the_model(store, email, near=near)) is not None:
                texts.update((key, (email_id, text)) for key, text in _items(given))
        for key in list(items):
            if key in texts:
                items[key] = texts[key]
            else:
                del items[key]

    added = 0
    size = 0
    start = 0
    while start < len(todo):
        as_held_now()
        keys = todo[start: start + BATCH]
        start += len(keys)
        batch = [(key, *items[key]) for key in keys if key in items]
        if on_progress:
            on_progress(start, len(todo), "")
        if not batch:
            continue
        vectors = _each(settings, [text for _key_, _id, text in batch], held=lambda: model_waits(store) or set(store.held_ids()) != held)
        if vectors is None:
            return -1
        as_held_now()  # and what the model was given just before isn't kept
        made = [(row, vector) for row, vector in zip(batch, vectors) if vector is not None and items.get(row[0]) == row[1:]]
        if not made:
            continue
        if not size:
            # Another model loaded under the same name makes vectors of another size, which search can't
            # compare with the ones it has: those are made again with this model.
            size = len(made[0][1].tobytes())
            queued = set(todo)
            todo += [key for key in items if key not in queued and owners.get(key, ("", size))[1] != size]
        store.save_embeddings(model, [(key, email_id, _key(text), v.tobytes()) for (key, email_id, text), v in made])
        # The vectors kept for search are read again: after the mail was cleared, a new index can have as many rows
        # and the same last row number as the old one, which the version check alone takes for no change.
        _forget(store, model)
        added += len(made)
    return added


def coverage(store: Store, settings: Settings, *, limit: int = 5_000) -> dict[str, Any]:
    """How much of the mail search by meaning covers: the model, emails and file sections indexed for
    their current text, and when the last full run finished. ``model`` is "" when there is none. The newest ``limit``
    emails are gone through text by text; an older one is counted by whether it is indexed at all, as Settings shows
    this at every opening."""
    model = embedding_model(settings)
    out: dict[str, Any] = {"model": model, "emails": 0, "emails_done": 0, "sections": 0, "sections_done": 0}
    if not model:
        return out
    have = store.embedding_keys(model)
    near = held_neighbours(store)
    newest = store.list_emails(order="newest", limit=limit)
    for email in newest:
        if attachments_locked(email):
            continue  # held as possible payment fraud: never indexed, so neither counted nor waited for
        if (given := for_the_model(store, email, near=near)) is None:
            continue
        current = [(key, have.get(key) == text_key) for key, text_key in _item_keys(given)]
        out["emails"] += 1
        out["emails_done"] += all(done for _key_, done in current)
        files = [done for key, done in current if key.startswith("file:")]
        out["sections"] += len(files)
        out["sections_done"] += sum(files)
    if len(newest) >= limit:
        held = set(store.held_ids())
        older = [email_id for email_id in store.ids_after(limit) if email_id not in held]
        out["emails"] += len(older)
        out["emails_done"] += sum(f"email:{email_id}" in have for email_id in older)
        old = set(older)
        files = sum(key.startswith("file:") and email_id in old for key, (email_id, _size) in store.embedding_owners(model).items())
        out["sections"] += files
        out["sections_done"] += files
    out["waiting"] = out["emails"] - out["emails_done"]
    out["indexed_at"] = store.get_state(INDEXED_AT) or ""
    return out


def file_states(store: Store, settings: Settings, email: EmailRecord) -> dict[str, str]:
    """Each attachment's place in search by meaning: "indexed", "waiting" (not yet), "changed" (its text
    changed since), "locked" (possible fraud), "no_text", or "off" (no embedding model)."""
    model = embedding_model(settings)
    have = store.embedding_keys(model, email_id=email.id) if model else {}
    states = {}
    for att in email.attachments:
        items = _file_keys(att)
        if not items:
            states[att.id] = "no_text"
        elif attachments_locked(email):
            states[att.id] = "locked"
        elif not model:
            states[att.id] = "off"
        elif all(have.get(key) == text_key for key, text_key in items):
            states[att.id] = "indexed"
        else:
            prefix = f"file:{att.id}:"
            states[att.id] = "changed" if any(key.startswith(prefix) for key in have) else "waiting"
    return states


_question_cache: dict[tuple[str, str], array] = {}


def _forget(store: Store, model: str) -> None:
    """Drop what is kept of ``model``'s vectors once its index changes: the mail's, and the questions' (another model
    loaded under the same name places them differently)."""
    _vector_cache.pop((str(store.path), model), None)
    for key in [key for key in _question_cache if key[0] == model]:
        del _question_cache[key]


def rank_sections(store: Store, settings: Settings, att: AttachmentRecord, question: str, *, limit: int = 4) -> list[str]:
    """Labels of the file's sections closest in meaning to ``question``, best first. [] when the file
    isn't indexed for its current text or there is no embedding model."""
    model = embedding_model(settings)
    if not model or not question.strip() or _locked(store, att.email_id):
        return []
    current = dict(_file_keys(att))
    rows = [(key, blob) for key, text_key, blob in store.embedding_rows(model, prefix=f"file:{att.id}:") if current.get(key) == text_key]
    if not rows:
        return []
    asked = _asked(settings, model, question)
    if asked is None:
        return []
    best: dict[str, float] = {}
    prefix = len(f"file:{att.id}:")
    for (key, _blob), score in zip(rows, _score(asked, [blob for _key, blob in rows])):
        if score is None:
            continue
        label = re.sub(r":\d+$", "", key[prefix:])
        best[label] = max(best.get(label, -1.0), score)
    return sorted(best, key=best.get, reverse=True)[:limit]


def _asked(settings: Settings, model: str, question: str) -> array | None:
    """The question's vector, kept a while: the chat asks it of the mail and of each file it opens."""
    asked = _question_cache.get((model, question))
    if asked is None:
        vectors = embed(settings, [question], query=True)
        if not vectors:
            return None
        if len(_question_cache) > 64:
            _question_cache.clear()
        asked = _question_cache[(model, question)] = vectors[0]
    return asked


def search(store: Store, settings: Settings, query: str, *, limit: int = 5) -> list[EmailRecord] | None:
    """Emails whose text or files are closest in meaning to ``query``, best first. [] when there's no index or model,
    None when the model is there but didn't answer: nothing was searched."""
    if not query.strip() or not store.has_embeddings():
        return []
    model = embedding_model(settings)
    if not model:
        return []
    if store.embedding_version(model).startswith("0:"):
        return []
    asked = _asked(settings, model, query)
    if asked is None:
        return None
    ids, vectors = _vectors(store, model, len(asked))
    if not ids:
        return []
    scores = _score(asked, vectors)
    mean = sum(scores) / len(scores)
    spread = math.sqrt(sum((s - mean) ** 2 for s in scores) / len(scores))
    best: dict[str, float] = {}
    for email_id, score in zip(ids, scores):
        if score > best.get(email_id, -1.0):
            best[email_id] = score
    _without_locked_files(store, model, asked, best)
    if not best:
        return []
    top = max(best.values())
    # One section among n can stand at most sqrt(n - 1) deviations out, so small mailboxes ask for less.
    lift = min(MIN_LIFT, 0.75 * math.sqrt(len(scores) - 1))
    ranked = sorted(
        (
            (score, email_id)
            for email_id, score in best.items()
            if score >= MIN_SCORE and score >= top - NEAR_TOP and (not spread or (score - mean) / spread >= lift)
        ),
        reverse=True,
    )
    found = []
    for _rank, email_id in ranked:
        email = store.get_email(email_id)
        if email is not None:
            found.append(email)
        if len(found) == limit:
            break
    return found


def _locked(store: Store, email_id: str) -> bool:
    email = store.get_email(email_id) if email_id else None
    return email is not None and attachments_locked(email)


def _without_locked_files(store: Store, model: str, asked: array, best: dict[str, float]) -> None:
    """Score mail flagged as possible fraud by its own text only. Vectors stored for its files before it was
    flagged stay in the index, but they must not decide what the chat finds."""
    for email_id in [email_id for email_id, score in best.items() if score >= MIN_SCORE - NEAR_TOP]:
        if not _locked(store, email_id):
            continue
        blobs = [blob for key, _text_key, blob in store.embedding_rows(model, prefix=f"email:{email_id}") if key == f"email:{email_id}"]
        own = [score for score in _score(asked, blobs) if score is not None]
        if own:
            best[email_id] = max(own)
        else:
            del best[email_id]


def find_mail(store: Store, settings: Settings | None, query: str, terms: list[str], *, limit: int) -> tuple[list[EmailRecord], set[str], str]:
    """Keyword and meaning search together, best first, the ids only meaning found, and how it searched:
    "meaning", "words" (every word matched, or no search terms), "no_model", "no_index" or "no_answer" (the embedding
    model gave none).

    An email with every word of the question leads. Otherwise the keyword hits share only some words
    ("team" in an audit report for "team trip in Portugal"), and a close match in meaning goes first.
    """
    by_words = store.search_ranked(terms, limit=limit) if terms else []
    exact = any(_has_all(email, terms) for email in by_words)
    if settings is None or not terms or (exact and len(by_words) >= limit):
        return by_words[:limit], set(), "words"
    if not embedding_model(settings):
        return by_words[:limit], set(), "no_model"
    if not store.has_embeddings():
        return by_words[:limit], set(), "no_index"
    seen = {email.id for email in by_words}
    close = search(store, settings, query, limit=limit)
    if close is None:
        return by_words[:limit], set(), "no_answer"
    by_meaning = [email for email in close if email.id not in seen]
    found = by_words + by_meaning if exact else by_meaning + by_words
    return found[:limit], {email.id for email in by_meaning}, "meaning"


def search_step(how: str, settings: Settings, meaning_hits: int) -> str:
    """The chat's note on how it searched the mail."""
    if how == "meaning":
        found = f"{meaning_hits} email{'s' if meaning_hits != 1 else ''} found by meaning" if meaning_hits else "nothing extra by meaning"
        return f"Searched your mail by words and meaning ({embedding_model(settings)}): {found}"
    if how == "no_index":
        return "Searched your mail by words only: it isn't indexed for meaning yet (Settings → Search by meaning → Index all mail now)"
    if how == "no_model":
        return "Searched your mail by words only (no embedding model loaded)"
    if how == "no_answer":
        return "Searched your mail by words only: the model that searches by meaning didn't answer"
    return "Searched your mail by words (every word matched)"


def _has_all(email: EmailRecord, terms: list[str]) -> bool:
    text = "\n".join(
        [email.subject, email.sender_name, email.sender_email, email.summary or "", email.body_text or ""]
        + [f"{att.filename}\n{att.extracted_text or ''}" for att in email.attachments]
    ).lower()
    return all(term in text for term in terms)


def _numpy() -> Any:
    """numpy, or None: not installed, or it can't be loaded on this computer."""
    try:
        return np if np is not None and np.array else None
    except ImportError:
        return None


def _vectors(store: Store, model: str, size: int) -> tuple[list[str], Any]:
    """Email ids and their vectors of ``size`` numbers (the question's: vectors another model made under the same
    name can't be compared): a numpy matrix when numpy is installed (the OCR add-on brings it), else arrays."""
    version = f"{store.embedding_version(model)}:{size}"
    cache_key = (str(store.path), model)
    cached = _vector_cache.get(cache_key)
    if cached and cached[0] == version:
        return cached[1], cached[2]
    ids: list[str] = []
    vectors: list[array] = []
    for email_id, blob in store.embedding_vectors(model):
        vector = _decoded(blob)
        if len(vector) != size:
            continue
        ids.append(email_id)
        vectors.append(vector)
    matrix: Any = vectors
    if vectors and _numpy() is not None:
        matrix = np.array(vectors, dtype=np.float32)
    _vector_cache[cache_key] = (version, ids, matrix)
    return ids, matrix


def _decoded(blob: bytes) -> array:
    vector = array("f")
    vector.frombytes(blob)
    return vector


def _score(asked: array, vectors: Any) -> list[float | None]:
    """How close each vector is to the question: their dot product, as both are unit length. ``vectors`` are
    stored blobs, arrays, or ``_vectors``' numpy matrix. None for a vector of another size (another model made it
    under the same name), which can't be compared. numpy works it out when it is installed."""
    if not isinstance(vectors, list):
        if vectors.shape[1] != len(asked):
            return [None] * vectors.shape[0]
        return (vectors @ np.array(asked, dtype=np.float32)).tolist()
    rows = [vector if isinstance(vector, array) else _decoded(vector) for vector in vectors]
    scores: list[float | None] = [None] * len(rows)
    same = [index for index, vector in enumerate(rows) if len(vector) == len(asked)]
    if same and _numpy() is not None:
        found = (np.array([rows[index] for index in same], dtype=np.float32) @ np.array(asked, dtype=np.float32)).tolist()
    else:
        found = [sum(a * b for a, b in zip(asked, rows[index])) for index in same]
    for index, score in zip(same, found):
        scores[index] = score
    return scores
