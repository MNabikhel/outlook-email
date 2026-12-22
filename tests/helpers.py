"""Small helpers shared by the test modules (fixtures live in conftest.py)."""

from __future__ import annotations

import json

# The header CloseDesk's own pages send with every request; the JSON API refuses requests without it.
PAGE = {"X-CloseDesk": "1"}


def ndjson_events(response) -> list[dict]:
    """The events of a streamed answer (one JSON object per line), in order."""
    return [json.loads(line) for line in response.text.splitlines() if line.strip()]


def unwatched(conn) -> None:
    """The database as a version before Bills to pay was kept left it: no triggers that name its columns."""
    for (name,) in conn.execute("SELECT name FROM sqlite_master WHERE type = 'trigger'").fetchall():
        conn.execute(f"DROP TRIGGER {name}")
