"""Setting CloseDesk up and keeping it set up: what the launchers run on every start (scripts/launch.py), the
self-check (``doctor``), a dashboard port that is taken, and the one-step update."""

from __future__ import annotations

import errno
import importlib.util
import json
import os
import shutil
import socket
import subprocess
import sys
import time
import zipfile
from pathlib import Path

import pytest

from controller_inbox import cli, doctor, version, web
from liveserver import serving

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture
def launch(tmp_path, monkeypatch):
    """scripts/launch.py, pointed at an empty CloseDesk folder in tmp_path with nothing left to install."""
    spec = importlib.util.spec_from_file_location("launch_under_test", ROOT / "scripts" / "launch.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    root = tmp_path / "CloseDesk"
    (root / ".venv").mkdir(parents=True)
    (root / "pyproject.toml").write_text(
        '[project]\nname = "controller-inbox"\ndependencies = ["fastapi>=0.1"]\n'
        '[project.optional-dependencies]\nocr = ["surely-not-installed-ocr>=1"]\ntables = ["surely-not-installed-tables>=1"]\n',
        encoding="utf-8",
    )
    monkeypatch.setattr(module, "ROOT", root)
    monkeypatch.setattr(module, "VENV", root / ".venv")
    monkeypatch.setattr(module, "STATE", root / ".venv" / "closedesk-setup.json")
    monkeypatch.setattr(module, "LOG", root / ".venv" / "closedesk-setup.log")
    monkeypatch.setattr(module, "runs_this_folder", lambda: True)
    # The real one rewrites a line in the environment it runs in: here, the one running the tests.
    module.really_point_at_this_folder = module.point_at_this_folder
    monkeypatch.setattr(module, "point_at_this_folder", lambda: False)
    for name in ("CLOSEDESK_MANAGED_TRIED", "CLOSEDESK_PYTHON", "CLOSEDESK_REBUILT", "CLOSEDESK_UPDATE_URL"):
        monkeypatch.delenv(name, raising=False)
    module.installs = []
    module.install_works = True

    def install(*what, longest=None):
        module.installs.append(what)
        return module.install_works

    module.really_install = module.install
    monkeypatch.setattr(module, "install", install)
    return module


# Every start: install what is missing, and only that --------------------------------------------------------


def test_a_start_with_everything_in_place_installs_nothing_but_tries_each_add_on_once(launch):
    assert launch.ensure_packages() == 0
    assert launch.installs == [("surely-not-installed-ocr>=1",), ("surely-not-installed-tables>=1",)]
    launch.installs.clear()
    assert launch.ensure_packages() == 0
    assert launch.installs == [], "an add-on that can't install here isn't tried on every start"


def test_an_add_on_is_tried_again_when_the_update_changes_what_it_needs(launch):
    launch.ensure_packages()
    launch.installs.clear()
    text = (launch.ROOT / "pyproject.toml").read_text(encoding="utf-8")
    (launch.ROOT / "pyproject.toml").write_text(text.replace("surely-not-installed-ocr>=1", "surely-not-installed-ocr>=2"), encoding="utf-8")
    launch.ensure_packages()
    assert launch.installs == [("surely-not-installed-ocr>=2",)]


def test_a_package_an_update_added_is_installed_before_starting(launch):
    launch.ensure_packages()
    launch.installs.clear()
    text = (launch.ROOT / "pyproject.toml").read_text(encoding="utf-8")
    (launch.ROOT / "pyproject.toml").write_text(text.replace('"fastapi>=0.1"', '"fastapi>=0.1", "surely-new-package>=1"'), encoding="utf-8")
    assert launch.ensure_packages() == 0
    assert launch.installs == [("-e", ".")]


def test_a_folder_that_was_moved_or_replaced_is_pointed_at_or_else_installed_again(launch, monkeypatch, capsys):
    """The environment would otherwise run the code of the folder it was set up in (or none, once that is gone).
    Pointing it at this folder takes no download; only an environment without that pointer is installed again."""
    launch.ensure_packages()
    launch.installs.clear()
    monkeypatch.setattr(launch, "runs_this_folder", lambda: False)
    monkeypatch.setattr(launch, "point_at_this_folder", lambda: True)
    assert launch.ensure_packages() == 0
    assert launch.installs == [] and "moved, renamed or replaced" in capsys.readouterr().out
    monkeypatch.setattr(launch, "point_at_this_folder", lambda: False)
    assert launch.ensure_packages() == 0
    assert launch.installs == [("-e", ".")]


NO_INTERNET = {name: "http://127.0.0.1:9" for name in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy", "ALL_PROXY", "all_proxy")}


def _a_set_up_folder(tmp_path) -> Path:
    """A CloseDesk folder as a set-up leaves it: an environment of its own, whose one pointer names the folder's src."""
    folder = tmp_path / "Close Desk"
    (folder / "scripts").mkdir(parents=True)
    for name in ("launch.py", "check_deps.py"):
        shutil.copy(ROOT / "scripts" / name, folder / "scripts" / name)
    (folder / "pyproject.toml").write_text('[project]\nname = "controller-inbox"\ndependencies = []\n', encoding="utf-8")
    (folder / "src" / "controller_inbox").mkdir(parents=True)
    (folder / "src" / "controller_inbox" / "__init__.py").write_text("", encoding="utf-8")
    (folder / "src" / "controller_inbox" / "__main__.py").write_text("print('ran', ascii(__file__))\n", encoding="utf-8")
    subprocess.run([sys.executable, "-m", "venv", "--without-pip", str(folder / ".venv")], check=True)
    site = subprocess.run(
        [str(_python_in(folder)), "-c", "import sysconfig; print(sysconfig.get_path('purelib'))"], capture_output=True, text=True, check=True
    ).stdout.strip()
    (Path(site) / "__editable__.controller_inbox-0.1.0.pth").write_text(f"{folder / 'src'}\n", encoding="utf-8")
    (folder / ".venv" / "closedesk-setup.json").write_text('{"extras": {}}', encoding="utf-8")
    return folder


def _python_in(folder: Path) -> Path:
    return folder / ".venv" / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")


def _check(folder: Path) -> subprocess.CompletedProcess:
    env = {**os.environ, **NO_INTERNET, "PIP_NO_CACHE_DIR": "1", "UV_OFFLINE": "1"}
    env.pop("PYTHONPATH", None)
    return subprocess.run(
        [str(_python_in(folder)), str(folder / "scripts" / "launch.py"), "--check"], cwd=folder, env=env,
        stdin=subprocess.DEVNULL, capture_output=True, text=True, errors="replace", timeout=300,
    )


def test_a_folder_renamed_or_moved_without_the_internet_still_opens(tmp_path):
    """It fetched its build tools again to say where the folder is, and without the internet the working set-up was
    deleted. Everything it needs is there: it is pointed at the folder's new place."""
    folder = _a_set_up_folder(tmp_path)
    done = _check(folder)
    assert done.returncode == 0 and "moved, renamed" not in done.stdout, done.stdout + done.stderr
    renamed = tmp_path / "Bürö → Close Desk"  # a name an older Windows code page can't write
    folder.rename(renamed)
    done = _check(renamed)
    assert done.returncode == 0 and "moved, renamed or replaced" in done.stdout, done.stdout + done.stderr
    assert (renamed / ".venv" / "closedesk-setup.json").exists()
    # The pointer is from the environment to the folder it is in, so another move changes nothing.
    again = tmp_path / "elsewhere" / "Close Desk"
    again.parent.mkdir()
    renamed.rename(again)
    done = _check(again)
    assert done.returncode == 0 and "moved, renamed" not in done.stdout, done.stdout + done.stderr


@pytest.mark.parametrize("arguments", [["--get-python"], ["--get-python", "--check"]])
def test_asking_for_a_python_without_the_internet_leaves_the_set_up_as_it_was(tmp_path, arguments):
    """The launchers removed the environment before the download that was to replace it."""
    folder = tmp_path / "Close Desk"
    (folder / ".venv").mkdir(parents=True)
    (folder / ".venv" / "mine.txt").write_text("the set-up there is", encoding="utf-8")
    windows = sys.platform == "win32"
    launcher = "CloseDesk.bat" if windows else "CloseDesk.command"
    shutil.copy(ROOT / launcher, folder / launcher)
    (folder / "scripts").mkdir()
    (folder / "scripts" / "launch.py").write_text("raise SystemExit('nothing to start')\n", encoding="utf-8")
    without_uv = [d for d in os.environ["PATH"].split(os.pathsep) if d and not any((Path(d) / n).exists() for n in ("uv", "uv.exe"))]
    env = {**os.environ, **NO_INTERNET, "PATH": os.pathsep.join(without_uv), "CLOSEDESK_UV_URL": "http://127.0.0.1:9/none",
           "HOME": str(tmp_path / "home"), "XDG_DATA_HOME": str(tmp_path / "home"), "LOCALAPPDATA": str(tmp_path / "home")}
    (tmp_path / "home").mkdir()
    command = ["cmd", "/c", str(folder / launcher)] if windows else ["bash", str(folder / launcher)]
    done = subprocess.run([*command, *arguments], cwd=folder, env=env, stdin=subprocess.DEVNULL, capture_output=True,
                          text=True, errors="replace", timeout=300)
    assert done.returncode == 1 and "The download didn't work" in done.stdout and "Nothing was changed." in done.stdout, done.stdout
    assert (folder / ".venv" / "mine.txt").exists()


@pytest.mark.skipif(sys.platform == "win32", reason="a stand-in uv is a shell script")
def test_a_python_download_that_stops_half_way_leaves_the_set_up_as_it_was(tmp_path):
    """uv is there, and the Python it fetches doesn't arrive; then it does, and the environment is made with it."""
    folder = tmp_path / "Close Desk"
    (folder / ".venv").mkdir(parents=True)
    (folder / ".venv" / "mine.txt").write_text("the set-up there is", encoding="utf-8")
    (folder / "scripts").mkdir()
    (folder / "scripts" / "launch.py").write_text("import sys; print('ran by', sys.prefix)\n", encoding="utf-8")
    shutil.copy(ROOT / "CloseDesk.command", folder)
    tools = tmp_path / "tools"
    tools.mkdir()
    (tools / "uv").write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
    (tools / "uv").chmod(0o755)

    def start():
        return subprocess.run(["bash", str(folder / "CloseDesk.command"), "--get-python"], cwd=folder, text=True, capture_output=True,
                              env={**os.environ, "PATH": f"{tools}{os.pathsep}{os.environ['PATH']}"}, stdin=subprocess.DEVNULL, timeout=300)

    done = start()
    assert done.returncode == 1 and "Nothing was changed." in done.stdout, done.stdout
    assert (folder / ".venv" / "mine.txt").exists()
    (tools / "uv").write_text(f'#!/bin/sh\nfor last; do :; done\nexec "{sys.executable}" -m venv --without-pip "$last"\n', encoding="utf-8")
    done = start()
    assert done.returncode == 0 and f"ran by {folder / '.venv'}" in done.stdout, done.stdout + done.stderr
    assert not (folder / ".venv" / "mine.txt").exists()


@pytest.mark.skipif(sys.platform == "win32", reason="a stand-in uv is a shell script")
def test_a_second_environment_that_cant_be_made_leaves_the_one_there_was(tmp_path):
    """The Python arrives and then there is no room for the environment: the old one had been removed already, under
    "Nothing was changed"."""
    folder = tmp_path / "Close Desk"
    (folder / ".venv").mkdir(parents=True)
    (folder / ".venv" / "mine.txt").write_text("the set-up there is", encoding="utf-8")
    (folder / "scripts").mkdir()
    (folder / "scripts" / "launch.py").write_text("raise SystemExit('nothing to start')\n", encoding="utf-8")
    shutil.copy(ROOT / "CloseDesk.command", folder)
    tools = tmp_path / "tools"
    tools.mkdir()
    (tools / "uv").write_text(
        f'#!/bin/sh\nfor last; do :; done\n[ "$last" = .venv ] && {{ mkdir -p .venv; exit 1; }}\n'
        f'exec "{sys.executable}" -m venv --without-pip "$last"\n', encoding="utf-8")
    (tools / "uv").chmod(0o755)
    done = subprocess.run(["bash", str(folder / "CloseDesk.command"), "--get-python"], cwd=folder, text=True, capture_output=True,
                          env={**os.environ, "PATH": f"{tools}{os.pathsep}{os.environ['PATH']}"}, stdin=subprocess.DEVNULL, timeout=300)
    assert done.returncode == 1 and "Nothing was changed." in done.stdout, done.stdout
    assert "disk isn't full" in done.stdout, done.stdout
    assert (folder / ".venv" / "mine.txt").exists()
    assert not (folder / ".venv-before").exists()


def test_a_persons_own_file_in_closedesks_folders_outlives_the_next_updates(launch, monkeypatch, tmp_path):
    """Saved in docs or scripts, it went to .previous with one update and was deleted with the next."""
    _whole_folder(launch)
    (launch.ROOT / "docs" / "My vendor notes.xlsx").write_text("mine", encoding="utf-8")
    (launch.ROOT / "scripts" / "my list.txt").write_text("also mine", encoding="utf-8")
    for number in (1, 2, 3):
        version = {**FULL, "outlook-email-main/scripts/launch.py": f"# launcher {number}\n",
                   "outlook-email-main/.git_archival.txt": f"commit: {str(number) * 40}\n"}
        monkeypatch.setenv("CLOSEDESK_UPDATE_URL", _download(tmp_path, extra=version).as_uri())
        assert launch.update() == 0
    kept = launch.ROOT / launch.OWN_FILES
    assert (kept / "docs" / "My vendor notes.xlsx").read_text(encoding="utf-8") == "mine"
    assert (kept / "scripts" / "my list.txt").read_text(encoding="utf-8") == "also mine"
    assert not (kept / "scripts" / "gone.py").exists(), "CloseDesk's own old code isn't the person's"
    assert not (kept / "docs" / "guide.pptx").exists(), "a file the new version has isn't either"


def test_runs_this_folder_only_when_the_installed_code_is_this_folders(launch, monkeypatch, tmp_path):
    monkeypatch.undo()  # the real runs_this_folder
    spec = importlib.util.spec_from_file_location("launch_real", ROOT / "scripts" / "launch.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.runs_this_folder() is True  # the tests run this checkout's code
    monkeypatch.setattr(module, "ROOT", tmp_path)
    assert module.runs_this_folder() is False


# The computer's Python is used; none is downloaded unasked --------------------------------------------------


def test_the_environment_is_made_with_the_python_that_runs_this_whatever_its_version(launch, monkeypatch):
    handed = []
    monkeypatch.setattr(launch, "_hand_over", lambda cmd: handed.append(cmd) or 0)
    assert launch.create_environment(["--check"]) == 0
    assert launch.venv_python().exists()
    made_with = (launch.VENV / "pyvenv.cfg").read_text(encoding="utf-8")
    assert "uv =" not in made_with, "a Python was fetched, not the computer's used"
    assert handed and handed[0][0] == str(launch.venv_python()) and handed[0][-1] == "--check"


def test_an_install_that_fails_has_the_environment_made_again_once_then_says_why(launch, monkeypatch, capsys):
    """Made again only where a package is missing or too old: something in the environment may be in the way."""
    text = (launch.ROOT / "pyproject.toml").read_text(encoding="utf-8")
    (launch.ROOT / "pyproject.toml").write_text(text.replace('"fastapi>=0.1"', '"surely-new-package>=1"'), encoding="utf-8")
    launch.install_works = False
    assert launch.ensure_packages() == launch.REBUILD
    monkeypatch.setenv("CLOSEDESK_REBUILT", "1")
    assert launch.ensure_packages() == 1
    out = capsys.readouterr().out
    assert "couldn't install what it needs" in out and "try again when it is back" in out


def test_a_set_up_with_every_package_in_place_is_never_made_again(launch, monkeypatch, capsys):
    """A download that failed says nothing about the environment: with all it needs there, it is left as it is."""
    monkeypatch.setattr(launch, "runs_this_folder", lambda: False)
    monkeypatch.setattr(launch, "point_at_this_folder", lambda: False)
    launch.install_works = False
    assert launch.ensure_packages() == 1
    out = capsys.readouterr().out
    assert "couldn't install what it needs" in out and "try again when it is back" in out


@pytest.mark.parametrize(("running", "said"), [((3, 11, 9), False), ((3, 12, 3), False), ((3, 14, 0), True)])
def test_another_python_is_only_suggested_where_it_could_help(launch, monkeypatch, capsys, running, said):
    monkeypatch.setattr(launch, "runs_this_folder", lambda: False)
    monkeypatch.setattr(launch, "point_at_this_folder", lambda: False)
    monkeypatch.setattr(launch.sys, "version_info", running)
    monkeypatch.setenv("CLOSEDESK_REBUILT", "1")
    launch.install_works = False
    assert launch.ensure_packages() == 1
    assert ("Python 3.12 is the safe choice" in capsys.readouterr().out) is said


def test_nothing_in_the_start_up_downloads_a_python():
    """Fetching a Python is the launchers' --get-python, done only when asked: launch.py has no part in it."""
    source = (ROOT / "scripts" / "launch.py").read_text(encoding="utf-8")
    assert "python install" not in source and '"venv", "--python"' not in source and "only-managed" not in source
    for launcher in ("CloseDesk.command", "CloseDesk.bat"):
        text = (ROOT / launcher).read_text(encoding="utf-8")
        calls = [line for line in text.splitlines() if ("make_managed" in line or "call :managed" in line) and not line.lstrip().startswith(("#", "rem", "make_managed()"))]
        assert len(calls) == 1, f"{launcher}: the download must be reachable from --get-python only: {calls}"


def test_the_start_runs_the_everyday_command_a_check_or_a_named_command(launch, monkeypatch):
    monkeypatch.setattr(launch, "in_venv", lambda: True)
    handed = []
    monkeypatch.setattr(launch, "_hand_over", lambda cmd: handed.append(cmd[1:]) or 0)
    launch.main(["--no-browser"])
    launch.main(["--check"])
    launch.main(["--command", "overnight", "--limit", "3"])
    assert handed == [
        ["-m", "controller_inbox", "run", "--no-browser"],
        ["-m", "controller_inbox", "doctor"],
        ["-m", "controller_inbox", "overnight", "--limit", "3"],
    ]


# The one-step update ------------------------------------------------------------------------------------------


def _download(tmp_path, *, commit="b" * 40, name="controller-inbox", extra=None) -> Path:
    """A ZIP as GitHub makes it: one folder holding the new version."""
    path = tmp_path / "download.zip"
    with zipfile.ZipFile(path, "w") as bundle:
        top = "outlook-email-main/"
        bundle.writestr(top + "pyproject.toml", f'[project]\nname = "{name}"\ndependencies = []\n')
        bundle.writestr(top + "scripts/launch.py", "# the new launcher\n")
        bundle.writestr(top + "src/controller_inbox/__init__.py", "NEW = True\n")
        bundle.writestr(top + "CloseDesk.command", "#!/bin/bash\n# new\n")
        bundle.writestr(top + ".git_archival.txt", f"commit: {commit}\ndate: 2026-11-10\n")
        bundle.writestr(top + "inbox/incoming/.gitkeep", "")
        for item, text in (extra or {}).items():
            bundle.writestr(item, text)
    return path


def _installed(launch) -> None:
    root = launch.ROOT
    (root / "src" / "controller_inbox").mkdir(parents=True)
    (root / "src" / "controller_inbox" / "__init__.py").write_text("OLD = True\n", encoding="utf-8")
    (root / "src" / "controller_inbox" / "gone_in_the_new_version.py").write_text("", encoding="utf-8")
    (root / "data").mkdir()
    (root / "data" / "closedesk.db").write_text("my mail", encoding="utf-8")
    (root / "inbox" / "incoming").mkdir(parents=True)
    (root / "inbox" / "incoming" / "invoice.msg").write_text("dropped", encoding="utf-8")
    (root / ".env").write_text("CONTROLLER_INBOX_PORT=8765\n", encoding="utf-8")
    (root / ".git_archival.txt").write_text(f"commit: {'a' * 40}\ndate: 2026-10-21\n", encoding="utf-8")


def test_an_update_replaces_closedesks_files_and_keeps_the_mail_and_settings(launch, monkeypatch, tmp_path):
    _installed(launch)
    monkeypatch.setenv("CLOSEDESK_UPDATE_URL", _download(tmp_path).as_uri())
    assert launch.update() == 0
    root = launch.ROOT
    assert (root / "src" / "controller_inbox" / "__init__.py").read_text() == "NEW = True\n"
    assert not (root / "src" / "controller_inbox" / "gone_in_the_new_version.py").exists()
    assert (root / "data" / "closedesk.db").read_text() == "my mail"
    assert (root / "inbox" / "incoming" / "invoice.msg").read_text() == "dropped"
    assert (root / ".env").read_text() == "CONTROLLER_INBOX_PORT=8765\n"
    assert (root / ".venv").is_dir()
    assert (root / ".previous" / "src" / "controller_inbox" / "__init__.py").read_text() == "OLD = True\n"
    assert launch.installed_commit() == "b" * 40
    assert [item.name for item in root.iterdir() if item.name.startswith(".update-")] == []


def test_an_update_to_the_version_already_here_changes_nothing(launch, monkeypatch, tmp_path, capsys):
    _installed(launch)
    monkeypatch.setenv("CLOSEDESK_UPDATE_URL", _download(tmp_path, commit="a" * 40).as_uri())
    assert launch.update() == 0
    assert "already the newest" in capsys.readouterr().out
    assert (launch.ROOT / "src" / "controller_inbox" / "__init__.py").read_text() == "OLD = True\n"


@pytest.mark.parametrize(
    "download",
    [
        lambda tmp: _download(tmp, name="something-else"),
        lambda tmp: _download(tmp, extra={"outlook-email-main/../../outside.txt": "x"}),
        lambda tmp: _download(tmp, extra={"a-second-folder/file.txt": "x"}),
        lambda tmp: (tmp / "not-a.zip").write_text("<html>blocked by the proxy</html>") and (tmp / "not-a.zip"),
        lambda tmp: tmp / "missing.zip",
    ],
    ids=["another project", "a path outside the folder", "two folders", "not a zip", "no download"],
)
def test_a_download_that_isnt_closedesk_changes_nothing(launch, monkeypatch, tmp_path, download):
    _installed(launch)
    monkeypatch.setenv("CLOSEDESK_UPDATE_URL", download(tmp_path).as_uri())
    assert launch.update() == 1
    assert (launch.ROOT / "src" / "controller_inbox" / "__init__.py").read_text() == "OLD = True\n"
    assert not (tmp_path / "outside.txt").exists()
    assert (launch.ROOT / "data" / "closedesk.db").read_text() == "my mail"


FULL = {
    "outlook-email-main/docs/guide.pptx": "the new guide", "outlook-email-main/scripts/check_deps.py": "# new\n",
    "outlook-email-main/scripts/new.py": "# new\n", "outlook-email-main/new-folder/file.txt": "new",
}


def _whole_folder(launch) -> dict[str, str]:
    """An older CloseDesk with a file or two in each folder: what each file holds."""
    _installed(launch)
    for name, text in {"docs/a.md": "a", "docs/guide.pptx": "the old guide", "docs/z.md": "z", "scripts/launch.py": "# old\n",
                       "scripts/check_deps.py": "# old\n", "scripts/gone.py": "# old\n", "CloseDesk.command": "# old\n"}.items():
        (launch.ROOT / name).parent.mkdir(exist_ok=True)
        (launch.ROOT / name).write_text(text, encoding="utf-8")
    return _files(launch)


def _files(launch) -> dict[str, str]:
    files = (path for path in launch.ROOT.rglob("*") if path.is_file())
    return {path.relative_to(launch.ROOT).as_posix(): path.read_text(encoding="utf-8") for path in files
            if path.name not in (launch.SETUP_LOCK, launch.UPDATING_MARK)}


def _hold(launch, monkeypatch, name: str) -> list[str]:
    """``name`` of CloseDesk's folder is open in another program, as Windows treats it: neither it nor a folder it is in
    can be renamed, replaced or deleted. The list is emptied to close it."""
    open_files = [str(launch.ROOT / name)]

    def refusing(real):
        def do(path, *more, **options):
            for held in open_files:
                if any(held == str(one) or held.startswith(str(one) + os.sep) for one in (path, *more[:1])):
                    raise PermissionError(13, "The process cannot access the file", str(path), None, *map(str, more[:1]))
            return real(path, *more, **options)
        return do

    monkeypatch.setattr(launch, "WINDOWS", True)
    # As many tries as Windows gets, without the seconds between them: the file stays open until the test closes it.
    monkeypatch.setattr(launch, "HELD_WAITS", (0,) * len(launch.HELD_WAITS))
    for call in ("rename", "replace"):
        monkeypatch.setattr(os, call, refusing(getattr(os, call)))
    really_unlink = os.unlink

    def unlink(path, *more, **options):
        this = os.stat(path, follow_symlinks=False, **options)  # rmtree names a file within its open folder
        if any(os.path.exists(held) and os.path.samestat(this, os.stat(held)) for held in open_files):
            raise PermissionError(13, "The process cannot access the file", str(path))
        return really_unlink(path, *more, **options)

    monkeypatch.setattr(os, "unlink", unlink)
    return open_files


@pytest.mark.parametrize("held", ["docs/guide.pptx", "src/controller_inbox/__init__.py", "scripts/launch.py", "scripts/gone.py", "pyproject.toml"])
def test_an_update_that_meets_an_open_file_changes_nothing_and_names_it(launch, monkeypatch, tmp_path, capsys, held):
    """A folder with an open file in it was copied, then deleted up to that file: docs, src or the scripts were half
    gone, "CloseDesk is as it was" was said, and CloseDesk didn't open again."""
    before = _whole_folder(launch)
    monkeypatch.setenv("CLOSEDESK_UPDATE_URL", _download(tmp_path, extra=FULL).as_uri())
    open_files = _hold(launch, monkeypatch, held)
    assert launch.update() == 1
    assert _files(launch) == before
    out = capsys.readouterr().out
    assert str(Path(held)) in out and "Close it there" in out and "CloseDesk is as it was." in out, out
    open_files.clear()  # closed: the update goes in
    assert launch.update() == 0
    after = _files(launch)
    assert after["docs/guide.pptx"] == "the new guide" and after["scripts/new.py"] == "# new\n" and "docs/a.md" not in after
    assert "scripts/gone.py" not in after and after[".previous/scripts/gone.py"] == "# old\n"
    assert after[".previous/scripts/launch.py"] == "# old\n" and after["scripts/launch.py"] == "# the new launcher\n"
    assert after["data/closedesk.db"] == "my mail" and not any("unfinished" in name for name in after)


@pytest.mark.parametrize("where", ["download", "unpacking", "in place"])
def test_an_update_on_a_full_disk_says_to_free_some_space(launch, monkeypatch, tmp_path, capsys, where):
    """It said to try again "when the internet is back", that the download "isn't a CloseDesk update", or to close other
    windows: none of them frees the disk."""
    before = _whole_folder(launch)
    monkeypatch.setenv("CLOSEDESK_UPDATE_URL", _download(tmp_path, extra=FULL).as_uri())

    def full(*_args, **_options):
        raise OSError(errno.ENOSPC, "No space left on device")

    if where == "download":
        monkeypatch.setattr(launch.shutil, "which", lambda name: None)
        monkeypatch.setattr("urllib.request.urlopen", full)
    elif where == "unpacking":
        monkeypatch.setattr(launch.zipfile.ZipFile, "extractall", full)
    else:
        monkeypatch.setattr(launch.shutil, "copyfile", full)
    assert launch.main(["--update"]) == 1
    out = capsys.readouterr().out
    assert "disk is full. Free some space" in out and ("nothing was changed" in out or "CloseDesk is as it was." in out), out
    assert not any(wrong in out for wrong in ("internet", "isn't a CloseDesk", "Close any other", "Traceback")), out
    assert {name: text for name, text in _files(launch).items() if not name.startswith(".closedesk")} == before


FULL_DISK = "error: [Errno 28] No space left on device"
LOG_FULL = OSError(errno.ENOSPC, "No space left on device")


@pytest.mark.parametrize("uv", ["uv", ""], ids=["with uv", "pip alone"])
@pytest.mark.parametrize(("platform", "machine", "ready_made"), [
    ("darwin", "x86_64", True), ("darwin", "arm64", False), ("linux", "x86_64", False), ("win32", "AMD64", False),
])
def test_an_intel_mac_is_never_asked_to_build_cryptography(launch, monkeypatch, uv, platform, machine, ready_made):
    """Its newest versions have no ready-made file for an Intel Mac: the set-up built one there, which needs a compiler
    most people don't have. The newest that has a file is taken instead."""
    ran = []
    monkeypatch.setattr(launch.sys, "platform", platform)
    monkeypatch.setattr(launch, "_machine_here", lambda: machine)
    monkeypatch.setattr(launch, "find_uv", lambda: uv)
    monkeypatch.setattr(launch.importlib.util, "find_spec", lambda name: name)
    monkeypatch.setattr(launch, "_run", lambda cmd, **_options: ran.append(cmd) or True)
    assert launch.really_install("-e", ".")
    [cmd] = ran
    assert cmd[-2:] == ["-e", "."] and (cmd[-4:-2] == ["--only-binary", "cryptography"]) is ready_made


@pytest.mark.parametrize("uv", ["uv", ""], ids=["with uv", "pip alone"])
@pytest.mark.parametrize("full", [FULL_DISK, LOG_FULL], ids=["said in the log", "the log can't be written either"])
def test_an_install_on_a_full_disk_says_to_free_some_space(launch, monkeypatch, capsys, uv, full):
    """It blamed the internet, also where the disk was so full that the set-up log couldn't say why; and yesterday's
    full disk, further up in the log, was taken for today's."""
    monkeypatch.setattr(launch, "install", launch.really_install)
    monkeypatch.setattr(launch, "runs_this_folder", lambda: False)
    monkeypatch.setattr(launch, "find_uv", lambda: uv)
    monkeypatch.setattr(launch.importlib.util, "find_spec", lambda name: name)
    monkeypatch.setattr(launch.shutil, "disk_usage", lambda path: shutil._ntuple_diskusage(10**12, 0, 10**12))
    says = [full]

    def run(cmd, stdout=None, **_options):
        if isinstance(says[0], OSError):
            raise says[0]
        stdout.write(says[0] + "\n")
        return subprocess.CompletedProcess(cmd, 1)

    monkeypatch.setattr(launch.subprocess, "run", run)
    assert launch.ensure_packages() == 1
    out = capsys.readouterr().out
    assert "disk is full. Free some space" in out and "Most often the internet" not in out, out
    says[0] = "Could not connect"  # freed; now it is the internet
    assert launch.ensure_packages() == 1
    out = capsys.readouterr().out
    assert "Most often the internet" in out and "disk is full" not in out, out
    # So full that nothing at all is left: whatever the installers said, or couldn't.
    monkeypatch.setattr(launch.shutil, "disk_usage", lambda path: shutil._ntuple_diskusage(10**12, 10**12, 4096))
    assert launch.ensure_packages() == 1 and "disk is full. Free some space" in capsys.readouterr().out


def test_a_full_disk_never_has_the_environment_made_again(launch, monkeypatch, capsys):
    """An update needs a new package and the disk is full: the environment there was removed to be made again, every
    package with it, on a disk without room for one."""
    (launch.ROOT / "pyproject.toml").write_text('[project]\nname = "controller-inbox"\ndependencies = ["surely-not-installed>=1"]\n', encoding="utf-8")
    launch.install_works = False
    monkeypatch.setattr(launch.shutil, "disk_usage", lambda path: shutil._ntuple_diskusage(10**12, 10**12, 4096))
    assert launch.ensure_packages() == 1 and "disk is full. Free some space" in capsys.readouterr().out


def test_a_first_set_up_on_a_full_disk_says_to_free_some_space(launch, monkeypatch, capsys):
    monkeypatch.setattr(launch.subprocess, "run", lambda cmd, **_: subprocess.CompletedProcess(cmd, 1, "", "Error: [Errno 28] No space left on device"))
    assert launch.create_environment([]) == 1
    out = capsys.readouterr().out
    assert "disk is full. Free some space" in out and "python3-venv" not in out, out


class _SwitchedOff(BaseException):
    """The computer is switched off: nothing after this runs."""


def test_an_update_stopped_at_any_moment_is_undone_by_the_next_start(launch, monkeypatch, tmp_path, capsys):
    """Stopped between two files, CloseDesk had no src or no scripts, counted as the newest version already, and neither
    a start nor CloseDesk-Update put it right."""
    before = _whole_folder(launch)
    monkeypatch.setenv("CLOSEDESK_UPDATE_URL", _download(tmp_path, extra=FULL).as_uri())
    (launch.ROOT / "CloseDesk.command").chmod(0o755)
    handed: list = []
    monkeypatch.setattr(launch, "_hand_over", lambda cmd: handed.append(cmd) or 0)
    real = os.replace
    stopped = 0
    for moment in range(100):
        for when in ("before", "after"):
            left = [moment]

            def replace(source, target):
                if left[0] == 0 and when == "before":
                    raise _SwitchedOff
                real(source, target)
                if left[0] == 0:
                    raise _SwitchedOff
                left[0] -= 1

            monkeypatch.setattr(os, "replace", replace)
            try:
                launch.update()
            except _SwitchedOff:
                stopped += 1
            else:
                break
            finally:
                monkeypatch.setattr(os, "replace", real)
            assert (launch.ROOT / "scripts" / "launch.py").is_file()
            assert os.access(launch.ROOT / "CloseDesk.command", os.X_OK), "a double-click still opens it"
            # The next start is stopped half way too, and the one after it does what is left.
            monkeypatch.setattr(os, "replace", replace)
            left[0] = 2
            try:
                launch.undo_stopped_update([])
            except _SwitchedOff:
                pass
            monkeypatch.setattr(os, "replace", real)
            launch.undo_stopped_update([])
            now = {name: text for name, text in _files(launch).items() if name in before or name.startswith(("src/", ".previous"))}
            if launch.installed_commit() == "a" * 40:
                assert now == before, (moment, when)
                assert handed.pop()[1].endswith("launch.py")
            else:  # stopped once all was in place
                assert when == "after"
            handed.clear()
        else:
            continue
        break
    assert stopped > 10
    assert launch.installed_commit() == "b" * 40, "not stopped, it is done"
    assert launch.undo_stopped_update([]) is None and handed == []


def test_files_marked_read_only_are_updated_too(launch, monkeypatch, tmp_path):
    before = _whole_folder(launch)
    for name in ("CloseDesk.command", "scripts/launch.py", "docs/a.md"):
        (launch.ROOT / name).chmod(0o444)  # Windows replaces no such file
    monkeypatch.setenv("CLOSEDESK_UPDATE_URL", _download(tmp_path, extra=FULL).as_uri())
    assert launch.update() == 0
    after = _files(launch)
    assert after["CloseDesk.command"] == "#!/bin/bash\n# new\n" and after["scripts/launch.py"] == "# the new launcher\n"
    assert after[".previous/CloseDesk.command"] == before["CloseDesk.command"]


def test_an_older_closedesks_stopped_update_is_undone_too(launch, monkeypatch, capsys):
    """An older CloseDesk's update left no word that it wasn't done: src is in .previous, and there is no other."""
    before = _whole_folder(launch)
    previous = launch.ROOT / ".previous"
    previous.mkdir()
    for name in (".git_archival.txt", "docs", "src"):
        shutil.move(launch.ROOT / name, previous / name)
    (launch.ROOT / ".git_archival.txt").write_text(f"commit: {'b' * 40}\n", encoding="utf-8")
    monkeypatch.setattr(launch, "_hand_over", lambda cmd: 0)
    assert launch.undo_stopped_update([]) == 0
    assert _files(launch) == before


def test_a_file_that_wont_go_back_yet_is_named_and_goes_back_later(launch, monkeypatch, tmp_path, capsys):
    before = _whole_folder(launch)
    monkeypatch.setenv("CLOSEDESK_UPDATE_URL", _download(tmp_path, extra=FULL).as_uri())
    real = launch._put_file

    def put(new, target, kept):  # the new src is opened, then another file can't be put in place
        if target.name == "launch.py":
            put.open_files = _hold(launch, monkeypatch, "src/controller_inbox/__init__.py")
            raise PermissionError(13, "refused", str(target))
        return real(new, target, kept)

    monkeypatch.setattr(launch, "_put_file", put)
    assert launch.update() == 1
    out = capsys.readouterr().out
    assert "CloseDesk is as it was" not in out and "__init__.py" in out and "open CloseDesk again" in out, out
    monkeypatch.setattr(launch, "_hand_over", lambda cmd: 0)
    assert launch.undo_stopped_update([]) == 1, "not opened as half of each version"
    put.open_files.clear()
    assert launch.undo_stopped_update([]) == 0
    assert {name: text for name, text in _files(launch).items() if name in before} == before


def test_an_update_goes_ahead_when_a_file_of_the_one_before_cant_be_deleted(launch, monkeypatch, tmp_path):
    _whole_folder(launch)
    (launch.ROOT / ".previous" / "docs").mkdir(parents=True)
    (launch.ROOT / ".previous" / "docs" / "held.pptx").write_text("two versions ago", encoding="utf-8")
    open_files = _hold(launch, monkeypatch, ".previous/docs/held.pptx")
    monkeypatch.setenv("CLOSEDESK_UPDATE_URL", _download(tmp_path, extra=FULL).as_uri())
    assert launch.update() == 0
    assert launch.installed_commit() == "b" * 40
    assert (launch.ROOT / ".previous-2" / "docs" / "guide.pptx").read_text() == "the old guide"
    open_files.clear()
    monkeypatch.setenv("CLOSEDESK_UPDATE_URL", _download(tmp_path, commit="c" * 40, extra=FULL).as_uri())
    assert launch.update() == 0
    assert [path.name for path in launch.ROOT.glob(".previous*")] == [".previous"], "cleared once it can be"


# A folder CloseDesk can't be set up in, and two starts at once ---------------------------------------------------


def _refuse_writing(launch, monkeypatch) -> None:
    real = Path.write_text

    def write_text(path, *more, **options):
        if launch.ROOT in path.parents:
            raise PermissionError(13, "Permission denied", str(path))
        return real(path, *more, **options)

    monkeypatch.setattr(Path, "write_text", write_text)


@pytest.mark.parametrize("args", [[], ["--update"]], ids=["first start", "update"])
def test_a_folder_that_cant_be_written_says_to_move_it(launch, monkeypatch, tmp_path, capsys, args):
    _installed(launch)
    monkeypatch.setenv("CLOSEDESK_UPDATE_URL", _download(tmp_path).as_uri())
    monkeypatch.setattr(launch, "in_venv", lambda: False)
    monkeypatch.setattr(launch.subprocess, "run", lambda *a, **k: pytest.fail("nothing is tried"))
    _refuse_writing(launch, monkeypatch)
    assert launch.main(list(args)) == 1
    out = capsys.readouterr().out
    assert "can't write in its folder" in out and str(Path.home()) in out and "Documents" not in out and "Debian" not in out, out
    assert (launch.ROOT / ".venv").is_dir()


@pytest.mark.skipif(sys.platform == "win32", reason="Windows has no colon in a folder's name")
def test_a_folder_python_makes_no_environment_in_says_to_rename_it(launch, monkeypatch, capsys):
    root = launch.ROOT.parent / "Clients 10:2026" / "CloseDesk"
    root.mkdir(parents=True)
    monkeypatch.setattr(launch, "ROOT", root)
    monkeypatch.setattr(launch.subprocess, "run", lambda *a, **k: pytest.fail("nothing is tried"))
    assert launch.create_environment([]) == 1
    out = capsys.readouterr().out
    assert "Rename that folder" in out and "Clients 10" in out and "Debian" not in out and "First run" not in out, out


@pytest.mark.parametrize(("platform", "said"), [("linux", True), ("darwin", False), ("win32", False)])
def test_the_debian_package_is_only_named_on_linux(launch, monkeypatch, capsys, platform, said):
    monkeypatch.setattr(launch.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 1, "", "no ensurepip"))
    monkeypatch.setattr(launch.sys, "platform", platform)
    assert launch.create_environment([]) == 1
    out = capsys.readouterr().out
    assert "no ensurepip" in out and ("python3-venv" in out) is said


def test_a_second_start_while_the_first_sets_up_waits_and_installs_nothing_beside_it(tmp_path):
    """Both installed at once, and one then said that CloseDesk can't start, with everything in order."""
    folder = _a_set_up_folder(tmp_path)
    (folder / ".venv" / "closedesk-setup.json").unlink()
    text = (folder / "scripts" / "launch.py").read_text(encoding="utf-8")
    log = folder / "installs.txt"
    assert "def runs_this_folder() -> bool:" in text
    # An install that takes a while, as the first one does.
    (folder / "scripts" / "launch.py").write_text(text.replace('if __name__ == "__main__":', f"""
def install(*what, longest=None):
    with open({str(log)!r}, "a") as out:
        out.write("starts\\n")
    time.sleep(3)
    (VENV / "installed").write_text("")
    with open({str(log)!r}, "a") as out:
        out.write("ends\\n")
    return True


def runs_this_folder():
    return (VENV / "installed").exists()


def point_at_this_folder():
    return False


if __name__ == "__main__":""", 1), encoding="utf-8")
    env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
    env.pop("PYTHONPATH", None)
    cmd = [str(_python_in(folder)), str(folder / "scripts" / "launch.py"), "--check"]
    starts = []
    for _ in range(2):
        starts.append(subprocess.Popen(cmd, cwd=folder, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True))
        time.sleep(1)
    said = [start.communicate(timeout=60)[0] for start in starts]
    assert [start.returncode for start in starts] == [0, 0], said
    assert log.read_text().split() == ["starts", "ends"], said
    assert "being set up in another window" in said[1] and "being set up" not in said[0], said
    assert "moved, renamed" not in said[1], said


def test_an_environment_another_start_just_made_is_used_not_made_again(launch, monkeypatch):
    shutil.rmtree(launch.VENV)
    subprocess.run([sys.executable, "-m", "venv", "--without-pip", str(launch.VENV)], check=True)
    mark = launch.VENV / "the first start's.txt"
    mark.write_text("", encoding="utf-8")
    handed: list = []
    monkeypatch.setattr(launch, "_hand_over", lambda cmd: handed.append(cmd) or 0)
    assert launch.create_environment(["--check"]) == 0
    assert mark.exists() and handed[0][0] == str(launch.venv_python()) and handed[0][-1] == "--check"


@pytest.mark.skipif(sys.platform == "win32", reason="Windows starts no Python in an environment without pyvenv.cfg")
def test_an_environment_that_lost_its_settings_file_is_made_again_not_removed_under_its_own_python(launch, monkeypatch):
    """The launcher found .venv's Python running and used it, but without pyvenv.cfg it is no environment: the folder
    was removed with that Python in it, and a Python error was all the window said."""
    shutil.rmtree(launch.VENV)
    subprocess.run([sys.executable, "-m", "venv", "--without-pip", "--symlinks", str(launch.VENV)], check=True)
    (launch.VENV / "pyvenv.cfg").unlink()
    monkeypatch.setattr(launch.sys, "executable", str(launch.venv_python()))
    handed: list = []
    monkeypatch.setattr(launch, "_hand_over", lambda cmd: handed.append(cmd) or 0)
    assert launch.create_environment(["--check"]) == 0
    assert (launch.VENV / "pyvenv.cfg").is_file() and handed[0][0] == str(launch.venv_python())


@pytest.mark.skipif(sys.platform == "win32", reason="Ctrl+C sent as a signal")
def test_ctrl_c_during_the_set_up_says_stopped_and_no_traceback(tmp_path):
    import signal

    folder = _a_set_up_folder(tmp_path)
    launch_py = folder / "scripts" / "launch.py"
    launch_py.write_text(launch_py.read_text(encoding="utf-8").replace('if __name__ == "__main__":', """
def ensure_packages():
    say("installing")
    time.sleep(30)


if __name__ == "__main__":""", 1), encoding="utf-8")
    start = subprocess.Popen([str(_python_in(folder)), str(launch_py)], cwd=folder, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    assert start.stdout.readline().strip() == "installing"
    start.send_signal(signal.SIGINT)
    said = start.communicate(timeout=30)[0]
    assert start.returncode == 130 and "Stopped." in said and "Traceback" not in said, said


# Which version this is ----------------------------------------------------------------------------------------


def test_a_download_knows_its_version_and_a_checkout_says_it_is_one(monkeypatch, tmp_path, settings):
    assert version.describe() == "a developer's copy (not a download)"  # the placeholder GitHub fills in is still there
    assert version.label() == "CloseDesk, a developer's copy (not a download)"
    monkeypatch.setattr(version, "ROOT", tmp_path)
    (tmp_path / ".git_archival.txt").write_text("commit: 0ec5783d4cbd3e0414a927b22be4549cb7c1405d\ndate: 2026-10-21\n", encoding="utf-8")
    assert version.installed() == ("0ec5783d4cbd3e0414a927b22be4549cb7c1405d", "2026-10-21")
    assert version.describe() == "2026.10.21 (0ec5783)"
    assert version.label() == "CloseDesk 2026.10.21 (0ec5783)"
    # The self-check's first line says it the same way.
    assert doctor.checks(port=False, settings=settings)[0].text == "CloseDesk 2026.10.21 (0ec5783)"


def test_a_version_number_is_the_downloads_date_year_first():
    assert version.number("2026-11-16") == "2026.11.16"
    assert version.number("2026-01-05T23:59:59Z") == "2026.01.05", "GitHub's API gives a date with its time"
    assert version.number("") == version.number("$Format:%cs$") == version.number("November 16") == ""
    assert version.short("e8926db0" * 5, "2026-11-16") == "2026.11.16 (e8926db)"
    assert version.short("e8926db0" * 5, "") == "version e8926db", "a download without its date still names its commit"


# The self-check -----------------------------------------------------------------------------------------------


@pytest.fixture
def here(tmp_path, monkeypatch):
    """A CloseDesk folder of its own: the settings the check reads are this folder's."""
    monkeypatch.chdir(tmp_path)
    for name in ("CONTROLLER_INBOX_DATA_DIR", "CONTROLLER_INBOX_INBOX_DIR", "CONTROLLER_INBOX_PORT", "CONTROLLER_INBOX_HOST"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("CONTROLLER_INBOX_LLM_BASE_URL", "http://127.0.0.1:9/v1")
    monkeypatch.setenv("CONTROLLER_INBOX_PORT", str(_unused_port()))
    return tmp_path


def _unused_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def test_the_check_passes_on_a_new_folder_and_makes_what_it_needs(here):
    found = doctor.checks()
    assert [check for check in found if check.state == doctor.PROBLEM] == []
    assert (here / "inbox" / "incoming").is_dir() and (here / "data").is_dir()
    assert "Everything CloseDesk needs is in order." in doctor.report(found)


def test_the_check_names_the_line_in_env_that_isnt_valid(here, capsys):
    (here / ".env").write_text("CONTROLLER_INBOX_POLL_SECONDS=often\n", encoding="utf-8")
    assert doctor.main() == 1
    out = capsys.readouterr().out
    assert "CONTROLLER_INBOX_POLL_SECONDS" in out and "FIX" in out and "Traceback" not in out


def test_starting_with_a_bad_setting_says_what_to_fix_instead_of_a_traceback(here, capsys):
    (here / ".env").write_text("CONTROLLER_INBOX_POLL_SECONDS=often\n", encoding="utf-8")
    assert cli.main(["status"]) == 1
    out = capsys.readouterr().out
    assert "CloseDesk can't start yet" in out and "CONTROLLER_INBOX_POLL_SECONDS" in out


def test_the_check_says_when_the_database_cant_be_read(here):
    (here / "data").mkdir()
    doctor.checks()  # makes the database
    from controller_inbox.config import Settings

    Settings().db_path.write_bytes(b"this is not a database at all" * 50)
    problems = [check for check in doctor.checks() if check.state == doctor.PROBLEM]
    assert len(problems) == 1 and "Database" in problems[0].text and problems[0].todo


# A dashboard port that is taken -------------------------------------------------------------------------------


def test_a_port_another_program_has_moves_closedesk_to_the_next_free_one(capsys):
    with socket.socket() as other:
        other.bind(("127.0.0.1", 0))
        other.listen(1)
        taken = other.getsockname()[1]
        port, running = cli._port_to_use("127.0.0.1", taken)
    assert running is False and port > taken
    assert f"using port {taken}" in capsys.readouterr().out


def test_a_closedesk_already_open_is_shown_instead_of_starting_a_second(settings, store, monkeypatch):
    with serving(web.create_app(settings, store)) as base:
        port = int(base.rsplit(":", 1)[1])
        assert doctor.is_closedesk("127.0.0.1", port) is True
        assert cli._port_to_use("127.0.0.1", port) == (port, True)
        opened, served = [], []
        monkeypatch.setattr("webbrowser.open", lambda url: opened.append(url))
        monkeypatch.setattr(cli, "_serve", lambda *a, **k: served.append(1) or 0)
        args = type("Args", (), {"no_serve": False, "no_browser": False, "limit": 0, "host": "127.0.0.1", "port": port})()
        assert cli._run(settings, store, args) == 0
        assert opened == [f"http://127.0.0.1:{port}/"] and served == []


def test_a_free_port_is_used_as_it_is():
    port = _unused_port()
    assert cli._port_to_use("127.0.0.1", port) == (port, False)


@pytest.fixture
def computers_proxy(monkeypatch):
    """A proxy set for the whole computer, as many company PCs have in Windows' Internet Options: Python reads it from
    the registry without the list of addresses to go to directly (no NO_PROXY). It answers every request with 502, as
    a company proxy asked for 127.0.0.1 does, and keeps what it was asked."""
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    import threading

    asked: list[str] = []

    class Proxy(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802 (http.server's name)
            asked.append(self.path)
            self.send_response(502)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, *args):
            pass

    proxy = ThreadingHTTPServer(("127.0.0.1", 0), Proxy)
    threading.Thread(target=proxy.serve_forever, daemon=True).start()
    for name in ("NO_PROXY", "no_proxy", "ALL_PROXY", "all_proxy", "HTTPS_PROXY", "https_proxy"):
        monkeypatch.delenv(name, raising=False)
    for name in ("HTTP_PROXY", "http_proxy"):
        monkeypatch.setenv(name, f"http://127.0.0.1:{proxy.server_port}")
    try:
        yield asked
    finally:
        proxy.shutdown()
        proxy.server_close()


def test_a_closedesk_already_open_is_found_on_a_computer_set_to_use_a_proxy(settings, store, computers_proxy, capsys):
    # The proxy answered for 127.0.0.1 instead of CloseDesk: the shortcut started a second CloseDesk on the next port.
    with serving(web.create_app(settings, store)) as base:
        port = int(base.rsplit(":", 1)[1])
        assert cli._port_to_use("127.0.0.1", port) == (port, True)
    assert computers_proxy == [], "127.0.0.1 is asked directly, never through the proxy"
    assert "Another program" not in capsys.readouterr().out


class _Health:
    """A CloseDesk-like /health on a port of its own, saying whose it is (``body``)."""

    def __init__(self, body: dict) -> None:
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        import threading

        said = json.dumps(body).encode()

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):  # noqa: N802
                self.send_response(200 if self.path == "/health" else 404)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(said)))
                self.end_headers()
                self.wfile.write(said)

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_port
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


def test_health_says_whose_closedesk_answers_without_saying_who_or_where(settings, store):
    from fastapi.testclient import TestClient

    body = TestClient(web.create_app(settings, store)).get("/health").json()
    assert body["folder"] == version.whose()["folder"] and body["user"] == version.whose()["user"]
    assert str(version.ROOT) not in json.dumps(body) and len(body["folder"]) == len(body["user"]) == 16


@pytest.mark.parametrize("who", ["folder", "user"])
def test_another_folders_or_another_persons_closedesk_on_the_port_isnt_shown_this_one_opens_on_the_next(who, capsys):
    # A shared Windows computer (Remote Desktop, Citrix, fast user switching) shares 127.0.0.1: the shortcut showed
    # another person's CloseDesk, their mail and all. Or, on one computer, the shortcut for one CloseDesk folder showed
    # another folder's.
    theirs = {**version.whose(), who: "0" * 16}
    other = _Health({"ok": True, "app": "closedesk", "emails": 3, "graph": False, **theirs})
    try:
        assert doctor.is_closedesk("127.0.0.1", other.port) is False
        port, running = cli._port_to_use("127.0.0.1", other.port)
    finally:
        other.close()
    assert running is False and port > other.port
    assert "Another CloseDesk" in capsys.readouterr().out


def test_this_closedesk_found_on_the_port_it_moved_to_is_shown_not_started_again(settings, store):
    # Another program had the port, so CloseDesk opened on the next one: started again, it found the port taken and
    # moved on past its own, opening a second CloseDesk.
    with socket.socket() as other:
        other.bind(("127.0.0.1", 0))
        other.listen(8)
        taken = other.getsockname()[1]
        sock = socket.socket()
        try:
            sock.bind(("127.0.0.1", taken + 1))
        except OSError:
            pytest.skip("the port after the one taken is in use here")
        import threading

        import uvicorn

        server = uvicorn.Server(uvicorn.Config(web.create_app(settings, store), log_level="warning", lifespan="off"))
        thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()
        try:
            deadline = time.monotonic() + 20
            while not server.started:
                assert time.monotonic() < deadline
                time.sleep(0.02)
            assert cli._port_to_use("127.0.0.1", taken) == (taken + 1, True)
        finally:
            server.should_exit = True
            thread.join(10)
            sock.close()


def test_the_check_says_when_another_closedesk_has_the_port(monkeypatch):
    theirs = _Health({"ok": True, "app": "closedesk", "emails": 3, "graph": False, **version.whose(), "user": "0" * 16})
    try:
        check = doctor._port(type("S", (), {"host": "127.0.0.1", "port": theirs.port})())
    finally:
        theirs.close()
    assert check.state == doctor.NOTE and "another CloseDesk" in check.text and "already running" not in check.text


def test_an_older_closedesk_that_doesnt_say_whose_it_is_is_still_shown():
    older = _Health({"ok": True, "app": "closedesk", "emails": 3, "graph": False})
    try:
        assert cli._port_to_use("127.0.0.1", older.port) == (older.port, True)
    finally:
        older.close()


def test_the_setup_state_is_kept_as_json(launch):
    launch.ensure_packages()
    state = json.loads(launch.STATE.read_text(encoding="utf-8"))
    assert set(state["extras"]) == {"ocr", "tables"} and state["python"].startswith(f"{sys.version_info[0]}.{sys.version_info[1]}")


# The check, from Settings -------------------------------------------------------------------------------------


def test_settings_shows_which_copy_this_is_and_runs_the_check(settings, store):
    from fastapi.testclient import TestClient

    from helpers import PAGE

    client = TestClient(web.create_app(settings, store))
    about = client.get("/api/settings", headers=PAGE).json()["about"]
    assert about["version"] == version.label() and about["python"].startswith(f"{sys.version_info[0]}.{sys.version_info[1]}")
    reply = client.get("/api/settings/check", headers=PAGE)
    assert reply.status_code == 200
    found = reply.json()["checks"]
    assert found[0]["text"] == version.label() and {item["state"] for item in found} <= {"ok", "note", "problem"}
    assert not any("Dashboard:" in item["text"] for item in found), "asked from the dashboard, the port would only find itself"
    assert client.get("/api/settings/check").status_code == 403, "only CloseDesk's own page may ask"


@pytest.mark.browser
def test_the_check_runs_from_settings_and_lists_what_it_found(site, page):
    page.goto(f"{site}/app/settings")
    page.wait_for_selector("#set-about")
    page.click("#set-about button:has-text('Check the set-up')")
    page.wait_for_selector("#set-about .set-check")
    lines = page.locator("#set-about .set-check").all_inner_texts()
    assert any(line.startswith("CloseDesk") for line in lines) and any("Database: in order" in line for line in lines), lines


def test_the_check_prints_in_a_windows_console_that_cant_show_every_character(here, monkeypatch):
    # A Windows console writes cp1252: a check whose text has a character it lacks ("→") must still print, not crash
    # the self-check (it did, in CI, with "Settings → Sync inbox").
    import io

    raw = io.BytesIO()
    console = io.TextIOWrapper(raw, encoding="cp1252", errors="strict")
    monkeypatch.setattr(sys, "stdout", console)
    monkeypatch.setattr(doctor, "checks", lambda: [doctor.Check(doctor.OK, "Classic Outlook: not connected (Settings → Sync inbox) ✓")])
    assert doctor.main() == 0
    console.flush()
    assert "Classic Outlook: not connected" in raw.getvalue().decode("cp1252")


# The dashboard opens first; new mail is read behind it ------------------------------------------------------------


def test_the_dashboard_opens_before_the_new_mail_is_read(settings, store, monkeypatch, capsys):
    # A local model that took a minute an email held the page back until all of them were read ("Model reading 1/20",
    # and nothing opened). The page opens first and the reading is its background job.
    import threading

    from controller_inbox import overnight

    release, started = threading.Event(), threading.Event()
    reading: list = []

    def slow_reading(_store, _settings, *, on_progress=None, **_kw):
        on_progress("reading", 1, 20, "Prop 12 invoice")
        started.set()
        assert release.wait(10)
        reading.append("done")
        return {"headline": "1 new", "ingested": 1, "read_by_bionic": 1, "folders": {"important": 1, "informational": 0, "reference": 0},
                "waiting_on_bionic": 0, "digest_path": "d", "log_path": "l"}

    served: list = []

    def server(app, **_kw):
        # The page is served now: the reading has started behind it, and isn't done.
        assert started.wait(10)
        snapshot = app.state.job.snapshot()
        served.append((snapshot["state"], snapshot["stage"], snapshot["done"], snapshot["total"], list(reading)))
        release.set()

    monkeypatch.setattr(overnight, "run_overnight", slow_reading)
    monkeypatch.setattr(cli, "_run_server", server)
    monkeypatch.setattr(cli, "_link_stored_mail", lambda *_a: None)
    args = type("Args", (), {"no_serve": False, "no_browser": True, "limit": 0, "host": "127.0.0.1", "port": _unused_port()})()
    assert cli._run(settings, store, args) == 0
    assert served == [("running", "reading", 1, 20, [])], "the page was up while the first email was being read"
    out, deadline = "", time.monotonic() + 10
    while "1 new" not in out and time.monotonic() < deadline:
        out += capsys.readouterr().out
        time.sleep(0.05)
    assert "Model reading 1/20: Prop 12 invoice" in out and "1 new" in out, "the console window still says what it read"


def test_run_without_the_dashboard_still_reads_before_it_ends(settings, store, monkeypatch):
    # The overnight schedule runs `run --no-serve`: there the reading is the whole job, done before it returns.
    from controller_inbox import overnight

    calls: list = []
    monkeypatch.setattr(overnight, "run_overnight", lambda *_a, **_k: calls.append(1) or {
        "headline": "", "ingested": 0, "read_by_bionic": 0, "folders": {"important": 0, "informational": 0, "reference": 0},
        "waiting_on_bionic": 0, "digest_path": "d", "log_path": "l"})
    args = type("Args", (), {"no_serve": True, "no_browser": True, "limit": 0, "host": "127.0.0.1", "port": 0})()
    assert cli._run(settings, store, args) == 0 and calls == [1]


def test_opened_again_while_the_closed_one_still_ends_the_new_mail_is_read_once_it_has(monkeypatch, capsys):
    # A CloseDesk just closed holds the run's lock until it ends, 15 seconds at worst: opened again meanwhile, CloseDesk
    # skipped reading the new mail, left it in the drop folder and said nothing.
    from controller_inbox.overnight import RunBusy

    monkeypatch.setattr(cli, "BUSY_LOOK", 0.01)
    monkeypatch.setattr(cli, "_print_overnight", lambda result: None)
    tries, shown = [], []

    def read(_progress):
        tries.append(1)
        if len(tries) < 4:
            raise RunBusy()
        return {"headline": "Read 3 new files."}

    result = cli._read_behind(read, lambda *_a: None, lambda stage, *_a: shown.append(stage))
    assert result == {"headline": "Read 3 new files."} and shown == ["waiting"] * 3
    assert "skipped" not in capsys.readouterr().out


def test_waiting_for_another_run_ends_when_closedesk_is_to_stop(monkeypatch):
    from controller_inbox.overnight import RunBusy

    monkeypatch.setattr(cli, "BUSY_LOOK", 0.01)
    tries: list = []

    def busy(_progress):
        tries.append(1)
        raise RunBusy()

    result = cli._read_behind(busy, lambda *_a: None, lambda *_a: None, lambda: len(tries) == 3)
    assert result["quiet"] is True and len(tries) == 3


def test_a_reading_already_under_way_at_the_start_is_said_in_the_window_not_as_an_error_on_the_page(capsys, monkeypatch):
    # The overnight schedule (or another run) holds the lock as CloseDesk opens: nothing the user did.
    from controller_inbox.overnight import RunBusy

    def busy(_progress):
        raise RunBusy()

    monkeypatch.setattr(cli, "BUSY_WAIT", 0)
    result = cli._read_behind(busy, lambda *_a: None, lambda *_a: None)
    assert result == {"kind": "outlook", "quiet": True, "message": str(RunBusy())}
    assert "already processing mail" in capsys.readouterr().out


def test_a_start_up_reading_that_fails_says_so_in_the_window(capsys):
    def broken(_progress):
        raise OSError("the inbox folder can't be read")

    with pytest.raises(OSError):
        cli._read_behind(broken, lambda *_a: None, lambda *_a: None)
    assert "Reading the new mail stopped: the inbox folder can't be read" in capsys.readouterr().out


def test_the_check_says_the_store_python_keeps_what_it_writes_to_itself(monkeypatch):
    # Typing python in a Command Prompt offers the Microsoft Store's: CloseDesk works with it, but its Start menu
    # shortcut and its log go where only that Python sees them. The check says so, and what to install instead.
    from controller_inbox import app_log

    monkeypatch.setattr(app_log, "store_python", lambda sys_module=None: True)
    check = doctor._python()
    assert check.state == doctor.NOTE and "Microsoft Store" in check.text
    assert "python.org" in check.todo and "Start menu" in check.todo and ".venv" in check.todo
    monkeypatch.setattr(app_log, "store_python", lambda sys_module=None: False)
    assert "Microsoft Store" not in doctor._python().text


def test_closedesk_bat_gives_back_the_update_s_exit_code():
    """CloseDesk.bat --update gives back what launch.py --update ended with (77: another update runs). A bare
    ``exit /b`` at the end of its block gave ``cmd /c`` the last command's own code, 0, so a second update at the same
    time looked as if it had worked (CI's Windows launcher check)."""
    text = (ROOT / "CloseDesk.bat").read_text(encoding="utf-8")
    blocks = [part.split("\n)", 1)[0] for part in text.split('"--update" (')[1:]]
    assert len(blocks) == 2, "the start and the start after --get-python"
    for block in blocks:
        lines = [line.strip() for line in block.splitlines() if line.strip() and not line.strip().startswith("rem")]
        assert lines[-2:] == ["setlocal EnableDelayedExpansion", "exit /b !CODE!"], lines


@pytest.mark.skipif(sys.platform == "win32", reason="the .bat files are run by tests/launcher_smoke.py")
@pytest.mark.parametrize("name", ["CloseDesk.command", "CloseDesk-Update.command"])
def test_a_launcher_opened_inside_the_zip_says_to_extract_it(tmp_path, name):
    shutil.copy(ROOT / name, tmp_path / name)
    done = subprocess.run(["bash", str(tmp_path / name)], stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60)
    assert done.returncode == 1 and "extract the ZIP first" in done.stdout and "can't open file" not in done.stderr, done
    assert [path.name for path in tmp_path.iterdir()] == [name]


@pytest.mark.skipif(sys.platform == "win32", reason="the .bat files are run by tests/launcher_smoke.py")
def test_the_launcher_puts_back_the_scripts_an_older_update_took_away(tmp_path):
    """Stopped there, every double-click said "can't open file 'scripts/launch.py'"."""
    folder = _a_set_up_folder(tmp_path)
    shutil.copy(ROOT / "CloseDesk.command", folder / "CloseDesk.command")
    (folder / ".git_archival.txt").write_text(f"commit: {'b' * 40}\n", encoding="utf-8")
    (folder / ".previous").mkdir()
    (folder / ".previous" / ".git_archival.txt").write_text(f"commit: {'a' * 40}\n", encoding="utf-8")
    (folder / "scripts").rename(folder / ".previous" / "scripts")
    env = {name: value for name, value in os.environ.items() if name != "PYTHONPATH"}
    done = subprocess.run(["bash", str(folder / "CloseDesk.command"), "--check"], env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60)
    assert done.returncode == 0 and "ran" in done.stdout, done
    assert "a" * 40 in (folder / ".git_archival.txt").read_text(), "still to be updated"


def test_the_batch_files_are_ascii_and_never_let_windows_download_a_python_unasked():
    for name in ("CloseDesk.bat", "CloseDesk-Update.bat"):
        data = (ROOT / name).read_bytes()
        data.decode("ascii")  # cmd reads it in the computer's own code page
        assert data.count(b"\n") == data.count(b"\r\n"), f"{name} needs Windows' line ends"
        assert "Extract All" in data.decode("ascii")
    text = (ROOT / "CloseDesk.bat").read_text(encoding="ascii")
    # Python's install manager installs one when "python" or "py" is run and it has none.
    assert text.index('set "PYTHON_MANAGER_AUTOMATIC_INSTALL=false"') < text.index("call :try")


@pytest.mark.parametrize("started", [-31 * 60, 5 * 60], ids=["asleep over half an hour", "the clock set back"])
def test_an_update_still_running_after_the_laptop_slept_is_left_alone(launch, monkeypatch, started):
    """The laptop slept in the middle of an update (or its clock was put right): a second double-click took the update
    for a stale one, removed what it had downloaded and put its files back under it. It still holds the set-up's lock."""
    holder = subprocess.Popen(
        [sys.executable, "-c",
         "import sys, time; sys.path.insert(0, sys.argv[1]); import launch; "
         "handle = open(sys.argv[2], 'a+b'); launch._lock(handle); print('held', flush=True); time.sleep(60)",
         str(ROOT / "scripts"), str(launch.ROOT / launch.SETUP_LOCK)],
        stdout=subprocess.PIPE, text=True,
    )
    try:
        assert holder.stdout.readline().strip() == "held"
        # Running since before it said so (asked of the system, this stand-in started only now).
        monkeypatch.setattr(launch, "_alive", lambda pid, started=0.0, **_: pid == holder.pid and holder.poll() is None)
        download = launch.ROOT / ".update-abc"
        download.mkdir()
        mark = launch.ROOT / launch.UPDATING_MARK
        mark.write_text(json.dumps({"pid": holder.pid, "started": time.time() + started, "folder": download.name}),
                        encoding="utf-8")
        assert launch.update_under_way()
        assert download.is_dir() and mark.is_file()
    finally:
        holder.kill()
        holder.wait()
    # Ended (its window closed): no lock and no program, and what it left goes.
    assert not launch.update_under_way()
    assert not download.exists() and not mark.exists()


def _damaged(path: Path) -> Path:
    """The same ZIP with what one file's compressed bytes are spoiled: its list of files still reads."""
    with zipfile.ZipFile(path, "a", compression=zipfile.ZIP_DEFLATED) as bundle:
        bundle.writestr("outlook-email-main/big.txt", "a line of text\n" * 2000)
    with zipfile.ZipFile(path) as bundle:
        info = bundle.getinfo("outlook-email-main/big.txt")
    data = bytearray(path.read_bytes())
    start = info.header_offset + 30 + len(info.filename)
    data[start:start + 8] = b"\xff" * 8
    path.write_bytes(bytes(data))
    return path


def test_a_damaged_download_is_said_not_to_be_an_update_rather_than_a_traceback(launch, monkeypatch, tmp_path, capsys):
    _installed(launch)
    before = _files(launch)
    monkeypatch.setenv("CLOSEDESK_UPDATE_URL", _damaged(_download(tmp_path)).as_uri())
    assert launch.update() == 1
    assert "isn't a CloseDesk update" in capsys.readouterr().out
    assert {name: text for name, text in _files(launch).items() if not name.startswith(".closedesk")} == before


@pytest.mark.parametrize("refused", [PermissionError(errno.EACCES, "Access is denied"),
                                     FileNotFoundError(errno.ENOENT, "No such file or directory")],
                         ids=["held by an antivirus", "a path too long for Windows"])
def test_a_good_download_that_cant_be_unpacked_isnt_called_a_bad_download(launch, monkeypatch, tmp_path, capsys, refused):
    _installed(launch)
    before = _files(launch)
    monkeypatch.setenv("CLOSEDESK_UPDATE_URL", _download(tmp_path).as_uri())

    def cant(*_args, **_options):
        raise refused

    monkeypatch.setattr(launch.zipfile.ZipFile, "extractall", cant)
    assert launch.update() == 1
    out = capsys.readouterr().out
    assert "couldn't be unpacked" in out and "Nothing was changed" in out and "isn't a CloseDesk update" not in out, out
    assert {name: text for name, text in _files(launch).items() if not name.startswith(".closedesk")} == before


@pytest.mark.parametrize("name", ["CloseDesk.bat", "CloseDesk-Update.bat"])
def test_a_windows_launcher_calls_itself_so_a_percent_sign_in_the_folder_is_kept(name):
    """``call`` reads its line a second time: written out there, a folder such as "100% done" or "a^b" lost its sign,
    and the update (and the start after Update now) said "The system cannot find the path specified"."""
    text = (ROOT / name).read_text(encoding="ascii")
    code = [line.strip() for line in text.splitlines() if line.strip() and not line.strip().lower().startswith("rem")]
    calls = [line for line in code if line.lower().startswith("call ") and ".bat" in line.lower() or
             line.lower().startswith("call ") and "%~" in line and not line.startswith("call :")]
    assert not calls, "name it through a variable: call \"%%CLOSEDESK_BAT%%\""
    assert any(line.startswith('call "%%CLOSEDESK_BAT%%"') for line in code)
    assert any(line.startswith('set "CLOSEDESK_BAT=%~') for line in code)


@pytest.mark.parametrize("app", [False, True], ids=["launcher", "app"])
def test_a_set_up_folder_moved_where_nothing_can_be_written_says_so(launch, monkeypatch, capsys, app):
    """Moved to a read-only share (or a folder of another person's) after it was set up, the install that the move asks
    for failed: it blamed the internet, and with a package missing went on to remove the environment."""
    told: list = []
    monkeypatch.setattr(launch, "runs_this_folder", lambda: False)
    monkeypatch.setattr(launch, "cant_write", lambda: True)
    monkeypatch.setattr(launch, "install", lambda *what, **k: False)
    monkeypatch.setattr(launch, "in_venv", lambda: True)
    monkeypatch.setattr(launch, "tell", lambda text, **k: told.append(text))
    monkeypatch.setattr(launch, "notice", lambda text, **k: None)
    monkeypatch.setattr(launch, "APP_LOGS", False)
    monkeypatch.delenv("CLOSEDESK_APP", raising=False)
    (launch.ROOT / "pyproject.toml").write_text(
        '[project]\nname = "controller-inbox"\ndependencies = ["surely-not-installed>=1"]\n', encoding="utf-8")
    assert launch.main(["--app"] if app else []) == 1
    said = " ".join(told) if app else capsys.readouterr().out
    assert "can't write in its folder" in said and "internet" not in said, said
    os.environ.pop("CLOSEDESK_APP", None)


def test_the_mac_mark_is_only_taken_off_once_this_is_closedesks_own_folder():
    """CloseDesk.command moved on its own into Downloads took the mark off everything there."""
    text = (ROOT / "CloseDesk.command").read_text(encoding="utf-8")
    assert text.index('echo "CloseDesk\'s other files aren\'t beside this one."') < text.index("xattr -dr com.apple.quarantine")


@pytest.mark.skipif(sys.platform == "win32", reason="a stand-in Python is a shell script")
def test_asking_for_a_python_while_closedesk_is_open_is_refused(tmp_path):
    """--get-python moved the environment out from under the CloseDesk that was running from it."""
    folder = tmp_path / "Close Desk"
    (folder / ".venv" / "bin").mkdir(parents=True)
    (folder / ".venv" / "bin" / "python").write_text('#!/bin/sh\ncase "$*" in *open_here*) exit 3 ;; esac\nexit 1\n', encoding="utf-8")
    (folder / ".venv" / "bin" / "python").chmod(0o755)
    (folder / "scripts").mkdir()
    (folder / "scripts" / "launch.py").write_text("raise SystemExit('nothing to start')\n", encoding="utf-8")
    shutil.copy(ROOT / "CloseDesk.command", folder)
    tools = tmp_path / "tools"
    tools.mkdir()
    (tools / "uv").write_text(f"#!/bin/sh\ntouch '{tmp_path / 'fetched'}'\nexit 1\n", encoding="utf-8")
    (tools / "uv").chmod(0o755)
    done = subprocess.run(["bash", str(folder / "CloseDesk.command"), "--get-python"], cwd=folder, text=True, capture_output=True,
                          env={**os.environ, "PATH": f"{tools}{os.pathsep}{os.environ['PATH']}"}, stdin=subprocess.DEVNULL, timeout=300)
    assert done.returncode == 1 and "Close CloseDesk first" in done.stdout, done.stdout
    assert (folder / ".venv" / "bin" / "python").exists() and not (tmp_path / "fetched").exists()


def test_open_here_is_only_this_folders_closedesk(monkeypatch):
    from controller_inbox import doctor

    monkeypatch.setattr(doctor, "listening", lambda host, port: True)
    for found, moved, expected in (("mine", False, True), ("other", True, True), ("other", False, False), ("", False, False)):
        monkeypatch.setattr(doctor, "closedesk_on", lambda host, port, found=found: found)
        monkeypatch.setattr(doctor, "next_port", lambda host, port, moved=moved: (port + 1, moved))
        assert doctor.open_here() is expected, (found, moved)
    monkeypatch.setattr(doctor, "listening", lambda host, port: False)
    monkeypatch.setattr(doctor, "can_open", lambda host, port: True)
    assert doctor.open_here() is False


@pytest.mark.parametrize(("windows", "deep", "said"), [(True, True, True), (True, False, False), (False, True, False)])
def test_an_install_that_fails_in_a_very_deep_windows_folder_says_that(launch, monkeypatch, capsys, tmp_path, windows, deep, said):
    """Windows makes no file past about 260 characters, and it was blamed on the internet."""
    monkeypatch.setattr(launch, "WINDOWS", windows)
    monkeypatch.setattr(launch, "ROOT", Path("C:/Users/someone") / ("folder " * 20 if deep else "CloseDesk"))
    assert ("path is very long" in launch._why_install_failed()) is said
    assert launch._why_install_failed().startswith("Most often the internet") is not said
