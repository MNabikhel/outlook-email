"""Learn the weights of ``worth_a_look.json`` (``controller_inbox/worth_a_look.py``) from made-up, labelled mail.

    python scripts/train_worth_a_look.py scripts/look_mail/*.json            # try it: each file in turn left out
    python scripts/train_worth_a_look.py scripts/look_mail/*.json --write    # and write the weights

Each file is a list of made-up emails by one writer: subject, from_name, from_email, body, attachment_name,
attachment_text and needs_them ("yes", "no" or "either"). None of it is anyone's mail. The emails are filed by the app
itself, without a model, so what is weighed here is what is weighed in use. Needs nothing beyond the app; a few minutes.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import sys
import tempfile
import textwrap
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "tests")]
os.environ["CONTROLLER_INBOX_LLM"] = "false"

from controller_inbox import worth_a_look  # noqa: E402

NOW = datetime(2026, 9, 22, 14, 0, tzinfo=timezone.utc)
WRITERS = 2  # a word counts when this many writers used it
STEPS, PULL = 250, 0.1  # how long to learn, and how strongly each weight is pulled back to nothing
WORTH = 3  # one email filed away by mistake is as bad as this many brought up for nothing


def as_pdf(text: str) -> bytes:
    from pdffactory import Text, build_pdf

    lines = [part for line in text.split("\n") for part in (textwrap.wrap(line, 95, drop_whitespace=False) or [""])]
    pages = [lines[at : at + 50] for at in range(0, len(lines), 50)]
    return build_pdf([[Text(50, 750 - 14 * n, line.replace("\t", "  "), size=9) for n, line in enumerate(page) if line.strip()] for page in pages])


def read(path: Path) -> list[dict]:
    """The emails of one file as the app reads them: what is weighed, the answer, and whether the rules file
    it away without knowing that it is settled."""
    from controller_inbox import pipeline
    from controller_inbox.config import Settings
    from controller_inbox.fraud import attachments_locked
    from controller_inbox.models import RawAttachment, RawMessage
    from controller_inbox.store import Store

    found, seen = [], []

    def keep(classified, me, record, *, fraud, **said) -> bool:
        given = pipeline._weighed(classified, me, record, **said)
        settled = worth_a_look.settled(subject=given["subject"], own=given["own"], files=given["files"], flags=classified.flags, colleague=given["colleague"])
        seen.append((worth_a_look.signs(**given), settled))
        return False

    pipeline._worth_a_look = keep
    for n, mail in enumerate(json.loads(path.read_text(encoding="utf-8"))):
        with tempfile.TemporaryDirectory() as folder:
            settings = Settings(data_dir=Path(folder), inbox_dir=Path(folder) / "inbox", timezone="America/New_York", _env_file=None)
            settings.ensure_data_dir()
            name, files = mail["attachment_name"], []
            if name:
                data = as_pdf(mail["attachment_text"])
                name = name if name.lower().endswith(".pdf") else f"{name}.pdf"
                files = [RawAttachment(id="a", filename=name, content_type="application/pdf", size_bytes=len(data), content=data)]
            seen.clear()
            email = pipeline.process_message(
                RawMessage(
                    id=str(n), subject=mail["subject"], sender_name=mail["from_name"], sender_email=mail["from_email"], body_text=mail["body"],
                    body_preview=mail["body"][:240], received_at=NOW, has_attachments=bool(files), attachments=files, threading={"to": ["dana.reed@ridgelinebuild.example"]},
                ),
                Store(settings.db_path), settings, now=NOW,
            )
            if seen and not attachments_locked(email):
                found.append({"signs": sorted(seen[0][0]), "needs": mail["needs_them"], "filed": email.folder != "important" and not seen[0][1]})
    return found


def names(files: list[Path]) -> set[str]:
    """The made-up people and companies: the words written "Hollis" in a sentence and never "hollis". No weight is theirs."""
    said = "\n".join(str(text) for path in files for mail in json.loads(path.read_text(encoding="utf-8")) for text in (mail["subject"], mail["body"], mail["attachment_text"]))
    said = re.sub(r"\S*@\S*|\S*\.(?:example|com)\S*", " ", said)
    return {word.lower() for word in re.findall(r"(?<=[a-z,] )[A-Z][a-z]+\b", said)} - set(re.findall(r"\b[a-z]+\b", said))


def learn(writers: list[list[dict]], left: set[str]) -> dict:
    """The weights that tell the mail that needed someone from the rest (logistic regression, by plain descent).
    ``left``: the words that get none."""
    used = defaultdict(set)
    for n, mails in enumerate(writers):
        for mail in mails:
            for sign in mail["signs"]:
                used[sign].add(n)
    known = sorted(sign for sign, by in used.items() if len(by) >= WRITERS and not left & set(sign.partition(":")[2].split()))
    place = {sign: n for n, sign in enumerate(known)}
    rows = [
        ([place[sign] for sign in mail["signs"] if sign in place], 1 / math.sqrt(max(len(mail["signs"]), 1)), float(mail["needs"] == "yes"))
        for mails in writers for mail in mails if mail["needs"] != "either"
    ]
    end = len(known)  # the start value sits after the weights
    weights, pace, size = [0.0] * (end + 1), [0.0] * (end + 1), [0.0] * (end + 1)
    for step in range(1, STEPS + 1):
        slope = [PULL * weight for weight in weights[:end]] + [0.0]
        for found, share, needed in rows:
            total = weights[end] + share * sum(weights[n] for n in found)
            off = 1 / (1 + math.exp(-max(-30.0, min(30.0, total)))) - needed
            slope[end] += off
            for n in found:
                slope[n] += off * share
        for n, by in enumerate(slope):
            pace[n] = 0.9 * pace[n] + 0.1 * by
            size[n] = 0.99 * size[n] + 0.01 * by * by
            weights[n] -= 0.05 * (pace[n] / (1 - 0.9**step)) / (math.sqrt(size[n] / (1 - 0.99**step)) + 1e-8)
    # A weight that hardly tips anything is left out: the file stays small.
    return {"start": round(weights[end], 3), "weights": {sign: round(weights[n], 2) for sign, n in place.items() if abs(weights[n]) >= 0.05}}


def left_out(writers: list[list[dict]], left: set[str]) -> list[tuple[float, dict]]:
    """Each email scored by weights learned from the other writers' mail only."""
    scored = []
    for n, mails in enumerate(writers):
        learned = learn(writers[:n] + writers[n + 1 :], left)
        scored += [(worth_a_look.score(set(mail["signs"]), learned), mail) for mail in mails if mail["needs"] != "either"]
    return scored


def choose(scored: list[tuple[float, dict]]) -> float:
    """The score from which mail is brought up: where it saves most, one filed away by mistake counting as WORTH brought
    up for nothing."""
    filed = [(score, mail["needs"] == "yes") for score, mail in scored if mail["filed"]]
    saved = {at / 100: sum((WORTH if yes else -1) for score, yes in filed if score >= at / 100) for at in range(35, 91)}
    most = max(saved.values())
    return max(at for at, by in saved.items() if by == most)


def main() -> None:
    ask = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ask.add_argument("files", nargs="+", type=Path)
    ask.add_argument("--write", action="store_true", help="write the weights the app uses")
    given = ask.parse_args()
    writers = [read(path) for path in given.files]
    left = names(given.files)
    scored = left_out(writers, left)
    for at in sorted({0.4, 0.5, 0.6, 0.7, choose(scored)}):
        filed = [(score >= at, mail["needs"] == "yes") for score, mail in scored if mail["filed"]]
        needed = sum(yes for _up, yes in filed)
        print(f"at {at}: {sum(up and yes for up, yes in filed)} of {needed} filed away by mistake brought up, "
              f"and {sum(up and not yes for up, yes in filed)} of {len(filed) - needed} that rightly were")
    if given.write:
        learned = {"enough": choose(scored), **learn(writers, left)}
        worth_a_look.WEIGHTS.write_text(json.dumps(learned, indent=0, sort_keys=True) + "\n", encoding="utf-8")
        print(f"{len(learned['weights'])} weights written to {worth_a_look.WEIGHTS}")


if __name__ == "__main__":
    main()
