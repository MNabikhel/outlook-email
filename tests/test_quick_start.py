"""What opening CloseDesk leaves for later, so that its first page is there sooner, and that nothing is lost by it."""

from __future__ import annotations

import os
import subprocess
import sys
import threading

import openpyxl
import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from controller_inbox import cli, cost_codes, web
from controller_inbox.quick_routes import QuickRoute


def _routes(app) -> list[QuickRoute]:
    return [route for route in app.routes if isinstance(route, QuickRoute)]


def test_an_address_is_made_ready_when_it_is_first_asked_for(settings, store):
    app = web.create_app(settings, store)
    routes = _routes(app)
    assert len(routes) > 100 and len(routes) == sum(isinstance(route, APIRoute) for route in app.routes)
    assert not [route.path for route in routes if "dependant" in vars(route)]
    client = TestClient(app, headers={"X-CloseDesk": "1"})
    assert client.get("/health").status_code == 200 and client.get("/api/state").status_code == 200
    assert {route.path for route in routes if "dependant" in vars(route)} == {"/health", "/api/state"}
    assert client.post("/health").status_code == 405 and client.get("/api/no-such-thing").status_code == 404


def test_every_address_can_be_made_ready(settings, store):
    """A mistake in one would else be met only by the first person to ask for it."""
    for route in _routes(web.create_app(settings, store)):
        path, methods = route.path, route.methods
        assert route.dependant is not None and route.app
        assert (route.path, route.methods) == (path, methods)
        with pytest.raises(AttributeError):
            route.no_such_thing


def test_a_workspace_address_still_asks_for_closedesks_own_page(settings, store):
    client = TestClient(web.create_app(settings, store))
    assert client.get("/api/state").status_code == 403


def test_the_first_page_loads_nothing_it_can_do_without(settings, store):
    """numpy, what reads Excel files and what signs in to Microsoft take as long to load as the rest of CloseDesk."""
    settings.ensure_data_dir()
    cost_codes.load(settings)  # an earlier start read the workbook
    start = (
        "import sys; from fastapi.testclient import TestClient; from controller_inbox import web; "
        "from controller_inbox.config import load_settings; from controller_inbox.store import Store; "
        "s = load_settings(); page = TestClient(web.create_app(s, Store(s.db_path)), base_url='http://127.0.0.1').get('/'); "
        "print(page.status_code, *sorted({'numpy', 'openpyxl', 'msal', 'requests', 'pypdf', 'pdfminer', 'PIL'} & set(sys.modules)))"
    )
    done = subprocess.run(
        [sys.executable, "-c", start], capture_output=True, text=True, timeout=120, cwd=settings.data_dir,
        env={**os.environ, "PYTHONPATH": str(web.PACKAGE_DIR.parent), "CONTROLLER_INBOX_LLM": "false",
             "CONTROLLER_INBOX_DATA_DIR": str(settings.data_dir), "CONTROLLER_INBOX_INBOX_DIR": str(settings.inbox_dir),
             "CONTROLLER_INBOX_COST_CODES_DIR": str(settings.cost_codes_folder)},
    )
    assert done.stdout.strip() == "200", done.stdout + done.stderr


# The cost codes, kept from one start to the next -------------------------------------------------------------------


def _write_codes(settings, *rows) -> None:
    book = openpyxl.Workbook()
    for row in [("Description", "Cost Code"), *rows]:
        book.active.append(row)
    settings.cost_codes_folder.mkdir(parents=True, exist_ok=True)
    book.save(cost_codes.workbook_path(settings))


@pytest.fixture
def opened(monkeypatch) -> list[str]:
    """The workbooks that were opened."""
    real, seen = openpyxl.load_workbook, []
    monkeypatch.setattr(openpyxl, "load_workbook", lambda path, *a, **k: seen.append(path.name) or real(path, *a, **k))
    return seen


def test_the_workbook_is_read_once_and_again_when_it_changes(settings, opened):
    _write_codes(settings, ("Office supplies", "1100.6110.100"), ("Crème légère – 5″", 1100.611))
    read = cost_codes.load(settings)
    cost_codes._cache.clear()  # the next start
    again = cost_codes.load(settings)
    assert again == read and again.signature == read.signature and again.codes[1].loose and read.warnings
    assert opened == ["AP cost codes.xlsx"]
    _write_codes(settings, ("Legal", "1100.6230.100"))
    cost_codes._cache.clear()
    assert [code.code for code in cost_codes.load(settings).codes] == ["1100.6230.100"] and len(opened) == 2


@pytest.mark.parametrize("left", ["", "{", "[]", '{"stamp": 1}', "\0" * 40])
def test_kept_codes_that_arent_whole_are_read_again(settings, opened, left):
    _write_codes(settings, ("Office supplies", "1100.6110.100"))
    cost_codes.load(settings)
    (settings.data_dir / cost_codes.KEPT).write_text(left, encoding="utf-8")
    cost_codes._cache.clear()
    assert [code.code for code in cost_codes.load(settings).codes] == ["1100.6110.100"] and len(opened) == 2


def test_a_workbook_that_couldnt_be_read_is_never_kept(settings):
    _write_codes(settings, ("Office supplies", "1100.6110.100"))
    (settings.cost_codes_folder / "More.xlsx").write_bytes(b"not a workbook")
    assert cost_codes.load(settings).warnings and not (settings.data_dir / cost_codes.KEPT).exists()


# The pages' templates ----------------------------------------------------------------------------------------------


def test_a_kept_page_that_isnt_whole_is_made_ready_again(tmp_path):
    from jinja2 import Environment, FileSystemLoader

    kept = tmp_path / "__pycache__"
    (tmp_path / "a.html").write_text("Hello {{ name }}", encoding="utf-8")

    def shown() -> str:
        env = Environment(loader=FileSystemLoader(tmp_path), bytecode_cache=web.PagesKept(str(kept)))
        return env.get_template("a.html").render(name="Ana")

    assert shown() == "Hello Ana"
    file = next(kept.iterdir())
    whole = file.read_bytes()
    for part in (whole[:-10], whole[:30], b""):
        file.write_bytes(part)
        assert shown() == "Hello Ana"
    (tmp_path / "a.html").write_text("Bye {{ name }}", encoding="utf-8")
    assert shown() == "Bye Ana"


def test_pages_open_where_nothing_can_be_kept(tmp_path):
    from jinja2 import DictLoader, Environment

    (tmp_path / "file").write_text("")
    env = Environment(loader=DictLoader({"a": "Hello"}), bytecode_cache=web.PagesKept(str(tmp_path / "file" / "none")))
    assert env.get_template("a").render() == "Hello"


# The first page before CloseDesk's own work --------------------------------------------------------------------------


def test_the_first_page_comes_before_what_closedesk_does_by_itself(settings, store, monkeypatch):
    monkeypatch.setattr(web.FirstPage, "LONGEST", 60.0)
    monkeypatch.setattr(web.FirstPage, "ITS_OWN", 0.0)
    done, order = threading.Event(), []

    def reading(_progress, _stopping) -> dict:
        order.append("reading")
        done.set()
        return {}

    def server(app, **_where) -> None:
        client = TestClient(app, base_url="http://127.0.0.1")
        client.get("/health")  # what the window asks until CloseDesk answers: no page
        assert not done.wait(0.3)
        order.append("page")
        assert client.get("/").status_code == 200
        assert done.wait(10)

    monkeypatch.setattr(cli, "_run_server", server)
    assert cli._serve(settings, store, host="127.0.0.1", port=1, startup=reading) == 0
    assert order == ["page", "reading"]


def test_closedesk_reads_new_mail_though_no_page_is_opened(monkeypatch):
    monkeypatch.setattr(web.FirstPage, "LONGEST", 0.2)
    web.FirstPage().wait()  # comes back
    monkeypatch.setattr(web.FirstPage, "LONGEST", 600.0)
    web.FirstPage().wait(lambda: True)  # and at once when it is to stop
