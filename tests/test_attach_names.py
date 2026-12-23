"""A colleague's reply that only talks of paying leaves the bill listed, and no pattern takes another's name."""

import ast
from collections import Counter
from pathlib import Path

import pytest

from test_bills import _listed, _note, _original

SRC = Path(__file__).resolve().parents[1] / "src" / "controller_inbox"


@pytest.mark.parametrize("body", [
    "Let me know once HP-100 is paid.",
    "Tell the vendor when HP-100 is paid.",
    "Ship it after HP-100 is paid, not before. If HP-100 is paid they release it.",
])
def test_a_reply_about_a_payment_still_to_make_is_still_listed(store, settings, body):
    _note(store, settings, body, to="")
    _original(store, settings)
    assert "note" in _listed(store, settings)


def test_no_module_gives_two_things_the_same_name_in_bills():
    named = Counter()
    for node in ast.parse((SRC / "bills.py").read_text(encoding="utf-8")).body:
        for target in node.targets if isinstance(node, ast.Assign) else []:
            if isinstance(target, ast.Name):
                named[target.id] += 1
    assert [name for name, count in named.items() if count > 1] == []
