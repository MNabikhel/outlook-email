"""Which Outlook is on this computer, told before anyone agreed to anything: from a stand-in for Windows' settings
(winreg), its files and its list of running programs. No Outlook is asked, started or changed."""

import ast
import sys
import types
from pathlib import Path

import pytest

from controller_inbox import outlook_found
from controller_inbox.outlook_found import BLOCKED, Found, look, say

SOURCE = Path(outlook_found.__file__)
C64 = r"C:\Program Files\Microsoft Office\root\Office16\OUTLOOK.EXE"
C32 = r"C:\Program Files (x86)\Microsoft Office\root\Office16\OUTLOOK.EXE"
C2013 = r"C:\Program Files\Microsoft Office\Office15\OUTLOOK.EXE"
ALIAS = r"C:\Users\ann\AppData\Local\Microsoft\WindowsApps\olk.exe"
APP = r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\OUTLOOK.EXE"
POLICY = r"Software\Policies\Microsoft\Office\16.0\Outlook\Security"
CLOUD = r"Software\Policies\Microsoft\Cloud\Office\16.0\Outlook\Security"
PREFERENCES = r"Software\Microsoft\Office\16.0\Outlook\Preferences"
PROFILES = r"Software\Microsoft\Office\16.0\Outlook\Profiles"


class Key:
    def __init__(self, values, inside):
        self.values, self.inside = values, inside

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class Computer:
    """A Windows computer: settings by (hive, 64 or 32, path), as winreg gives them. Only a person's own settings
    (HKCU) are one for both kinds of program; Windows ignores capitals in every name."""

    def __init__(self):
        self.keys, self.files, self.unreadable, self.locked = {}, set(), set(), set()
        self.programs, self.package, self.all_locked = [], False, False

    def set(self, hive, path, values=None, *, bits=64, inside=0):
        key = self.keys.setdefault(self._at(hive, bits, path), Key({}, 0))
        key.values.update({name.lower(): value for name, value in (values or {}).items()})
        key.inside = inside or key.inside

    @staticmethod
    def _at(hive, bits, path):
        return (hive, 0 if hive == "HKCU" else bits, path.lower())

    def winreg(self):
        def open_key(hive, path, reserved=0, access=0x20019):
            assert access & ~0x300 == 0x20019, "opened for more than reading"
            if self.all_locked or path.lower() in self.locked:
                raise PermissionError(13, "Access is denied")
            key = self.keys.get(self._at(hive, 32 if access & 0x200 else 64, path))
            if key is None:
                raise FileNotFoundError(2, "The system cannot find the file specified")
            return key

        def value(key, name):
            if name.lower() not in key.values:
                raise FileNotFoundError(2, "The system cannot find the file specified")
            return key.values[name.lower()], 1

        fake = types.ModuleType("winreg")
        fake.HKEY_LOCAL_MACHINE, fake.HKEY_CURRENT_USER = "HKLM", "HKCU"
        fake.KEY_READ, fake.KEY_WOW64_64KEY, fake.KEY_WOW64_32KEY = 0x20019, 0x100, 0x200
        fake.OpenKey, fake.QueryValueEx = open_key, value
        fake.QueryInfoKey = lambda key: (key.inside, len(key.values), 0)
        return fake

    def lstat(self, path):
        if path in self.unreadable:
            raise PermissionError(13, "Access is denied")
        if path not in self.files:
            raise FileNotFoundError(2, "The system cannot find the file specified")


@pytest.fixture
def pc(monkeypatch):
    computer = Computer()
    monkeypatch.setattr(outlook_found, "sys", types.SimpleNamespace(platform="win32"))
    monkeypatch.setitem(sys.modules, "winreg", computer.winreg())
    monkeypatch.setattr(outlook_found, "os", types.SimpleNamespace(lstat=computer.lstat))
    monkeypatch.setattr(outlook_found, "_programs", lambda: computer.programs)
    monkeypatch.setattr(outlook_found, "_package_installed", lambda family: computer.package)
    monkeypatch.setenv("LOCALAPPDATA", r"C:\Users\ann\AppData\Local")
    monkeypatch.setenv("ProgramFiles", r"C:\Program Files")
    monkeypatch.setenv("ProgramW6432", r"C:\Program Files")
    monkeypatch.setenv("ProgramFiles(x86)", r"C:\Program Files (x86)")
    return computer


def classic(pc, exe=C64, *, bits=64, profiles=1):
    pc.set("HKLM", APP, {"": exe}, bits=bits)
    pc.files.add(exe)
    if profiles:
        pc.set("HKCU", PROFILES, inside=profiles)


def test_off_windows_nothing_is_looked_at():
    if sys.platform == "win32":
        pytest.skip("this is Windows")
    assert look() == Found(False, False, False, False, False, None, "")
    assert "only on Windows" in say(look())[0]


def test_no_outlook(pc):
    assert look() == Found(True, False, False, False, False, None, "")
    assert say(look())[0] == "CloseDesk didn't find classic Outlook on this computer."


@pytest.mark.parametrize("how", ["alias", "package"])
def test_only_the_new_outlook(pc, how):
    if how == "alias":
        pc.files.add(ALIAS)
    else:
        pc.package = True
    # Its switch and an old profile say nothing where classic Outlook isn't installed.
    pc.set("HKCU", PREFERENCES, {"UseNewOutlook": 1})
    pc.set("HKCU", PROFILES, inside=1)
    assert look() == Found(True, False, True, False, False, None, "")
    assert "only the new Outlook" in say(look())[0]


def test_classic_closed_then_open(pc):
    classic(pc)
    assert look() == Found(True, True, False, False, False, True, "")
    assert say(look()) == ("Classic Outlook is on this computer, but it isn't open.", "Open Outlook (classic) from the Start menu.")
    pc.programs = ["explorer.exe", "OUTLOOK.EXE"]
    assert look() == Found(True, True, False, False, True, True, "")
    assert say(look()) == ("Classic Outlook is open on this computer.", "")


def test_the_new_outlook_running_is_not_classic_running(pc):
    classic(pc)
    pc.files.add(ALIAS)
    pc.programs = ["olk.exe"]
    assert not look().running


@pytest.mark.parametrize("bits", [64, 32])
def test_32_bit_outlook_on_64_bit_windows(pc, bits):
    # Windows 7 and later show this list alike to both kinds of program; one shown only to 32-bit ones is found too.
    classic(pc, C32, bits=bits)
    assert look().classic and look().set_up is True


def test_listed_for_this_person_only_and_written_other_ways(pc):
    pc.set("HKCU", APP, {"": r'"%ProgramFiles%\Microsoft Office\root\Office16\Outlook"'})
    pc.files.add(r"C:\Program Files\Microsoft Office\root\Office16\Outlook.exe")
    assert look().classic


def test_a_line_left_by_a_removed_outlook_does_not_count(pc):
    pc.set("HKLM", APP, {"": C64})
    assert not look().classic
    pc.set("HKLM", APP, {"": C32}, bits=32)
    pc.files.add(C32)  # but the other, whose file is there, does
    assert look().classic


def test_found_in_its_usual_place_when_not_listed(pc):
    pc.files.add(C64)
    assert look().classic


def test_a_file_windows_wont_show_is_there(pc):
    classic(pc)
    pc.files.clear()
    pc.unreadable.add(C64)
    assert look().classic


@pytest.mark.parametrize("value, on", [(1, True), (0, False), (None, False)])
def test_the_new_outlook_switch(pc, value, on):
    classic(pc)
    pc.files.add(ALIAS)
    if value is not None:
        pc.set("HKCU", PREFERENCES, {"UseNewOutlook": value})
    found = look()
    assert (found.classic, found.new, found.uses_new) == (True, True, on)
    what, do = say(found)
    assert ("set to open the new one" in what) == on
    assert ("Switch back to classic Outlook" in do) == on


def test_classic_open_is_ready_whatever_the_switch_says(pc):
    classic(pc)
    pc.set("HKCU", PREFERENCES, {"UseNewOutlook": 1})
    pc.programs = ["OUTLOOK.EXE"]
    assert look().uses_new and say(look())[1] == ""


def test_never_set_up(pc):
    classic(pc, profiles=0)
    assert look().set_up is False
    assert "hasn't been set up" in say(look())[0]
    pc.set("HKCU", PROFILES)  # the place for profiles, with none in it
    assert look().set_up is False
    pc.programs = ["OUTLOOK.EXE"]
    assert look().set_up is None


@pytest.mark.parametrize("elsewhere", [
    r"Software\Microsoft\Office\15.0\Outlook\Profiles",
    r"Software\Microsoft\Windows NT\CurrentVersion\Windows Messaging Subsystem\Profiles",
])
def test_a_profile_from_another_outlook_leaves_it_not_known(pc, elsewhere):
    classic(pc, profiles=0)
    pc.set("HKCU", elsewhere, inside=1)
    assert look().set_up is None
    assert "hasn't been set up" not in say(look())[0]


def test_outlook_2013_has_its_own_profiles(pc):
    classic(pc, C2013, profiles=0)
    pc.set("HKCU", r"Software\Microsoft\Office\15.0\Outlook\Profiles", inside=2)
    assert look().set_up is True


def test_an_outlook_of_unknown_version_is_not_called_not_set_up(pc):
    classic(pc, r"D:\Programs\Outlook\OUTLOOK.EXE", profiles=0)
    assert look().classic and look().set_up is None


def test_profiles_windows_wont_show_are_not_known(pc):
    classic(pc)
    pc.locked.add(PROFILES.lower())
    assert look().set_up is None


@pytest.mark.parametrize("place", [POLICY, CLOUD])
def test_blocked_when_it_refuses_saving_a_copy(pc, place):
    classic(pc)
    pc.set("HKCU", place, {"AdminSecurityMode": 3, "PromptOOMSaveAs": 0})
    assert look().blocked == BLOCKED
    pc.programs = ["OUTLOOK.EXE"]
    assert say(look())[0] == BLOCKED and "IT" in say(look())[1]


@pytest.mark.parametrize("values", [
    {"AdminSecurityMode": 3, "PromptOOMSaveAs": 1},  # asks the person
    {"AdminSecurityMode": 3, "PromptOOMSaveAs": 2},  # allows
    {"AdminSecurityMode": 3},  # nothing said about it: asks
    {"PromptOOMSaveAs": 0},  # IT's settings aren't in use
    {"AdminSecurityMode": 0, "PromptOOMSaveAs": 0},
    {"AdminSecurityMode": 3, "PromptOOMSend": 0},  # sending, which CloseDesk never does
    {"AdminSecurityMode": 3, "PromptOOMAddressInformationAccess": 0, "PromptOOMAddressBookAccess": 0},
    {"AdminSecurityMode": 3, "PromptOOMSaveAs": 0, "ObjectModelGuard": 2},  # the guard is off
])
def test_not_blocked(pc, values):
    classic(pc)
    pc.set("HKCU", POLICY, values)
    assert look().blocked == ""


def test_settings_from_microsoft_365_come_first(pc):
    classic(pc)
    pc.set("HKCU", POLICY, {"AdminSecurityMode": 3, "PromptOOMSaveAs": 0})
    pc.set("HKCU", CLOUD, {"PromptOOMSaveAs": 2})
    assert look().blocked == ""


def test_the_guard_turned_off_for_32_bit_outlook(pc):
    classic(pc, C32)
    pc.set("HKCU", POLICY, {"AdminSecurityMode": 3, "PromptOOMSaveAs": 0})
    pc.set("HKLM", r"SOFTWARE\Microsoft\Office\16.0\Outlook\Security", {"ObjectModelGuard": 2}, bits=32)
    assert look().blocked == ""


def test_policy_of_another_office_version_does_not_count(pc):
    classic(pc, C2013)
    pc.set("HKCU", POLICY, {"AdminSecurityMode": 3, "PromptOOMSaveAs": 0})
    assert look().blocked == ""


def test_every_setting_refused(pc):
    classic(pc)
    pc.all_locked = True
    assert look() == Found(True, True, False, False, False, None, "")


def test_every_question_failing(pc, monkeypatch):
    def fails(*args, **kwargs):
        raise RuntimeError("broken")

    for name in ("_open", "_there", "_programs", "_package_installed"):
        monkeypatch.setattr(outlook_found, name, fails)
    assert look() == Found(True, False, False, False, False, None, "")


def test_every_answer_is_a_plain_sentence():
    for windows in (True, False):
        for classic_, new, uses_new, running in [(a, b, c, d) for a in (0, 1) for b in (0, 1) for c in (0, 1) for d in (0, 1)]:
            for set_up in (True, False, None):
                for blocked in ("", BLOCKED):
                    what, do = say(Found(windows, bool(classic_), bool(new), bool(uses_new), bool(running), set_up, blocked))
                    for line in filter(None, (what, do)):
                        assert line.endswith(".") and line.count(". ") == 0
                        assert not any(word in line for word in ("registry", "COM ", "MAPI", "policy", ".exe"))


class Kernel32:
    """Windows' own list of programs, and of Windows apps, as (name, pid, who is signed in) and app names."""

    def __init__(self, programs=(), apps=(), listing=7):
        self.programs, self.apps, self.listing, self.closed = list(programs), apps, listing, []
        self.CreateToolhelp32Snapshot = lambda what, pid: self.listing
        self.Process32FirstW = lambda listing, into: self._next(into)
        self.Process32NextW = lambda listing, into: self._next(into)
        self.CloseHandle = lambda listing: self.closed.append(listing)
        self.ProcessIdToSessionId = lambda pid, into: self._who(pid, into)
        self.GetPackagesByPackageFamily = lambda family, count, names, length, room: self._apps(family, count)
        self._left = list(self.programs)

    def _next(self, into):
        if not self._left:
            return 0
        into._obj.name, into._obj.pid, _who = self._left.pop(0)
        return 1

    def _who(self, pid, into):
        into._obj.value = {p: who for _name, p, who in self.programs}.get(pid, 1)  # this test's own program: 1
        return 1

    def _apps(self, family, count):
        count._obj.value = int(family in self.apps)
        return 122 if family in self.apps else 0  # ERROR_INSUFFICIENT_BUFFER: there is something to list


def _with_kernel32(monkeypatch, kernel32):
    import ctypes

    monkeypatch.setattr(ctypes, "WinDLL", lambda name: kernel32, raising=False)
    return kernel32


@pytest.mark.parametrize("who, running", [(1, True), (2, False)])
def test_only_this_persons_outlook_counts_as_open(monkeypatch, who, running):
    kernel32 = _with_kernel32(monkeypatch, Kernel32([("System", 4, 0), ("OUTLOOK.EXE", 40, who), ("olk.exe", 50, 1)]))
    assert outlook_found._classic_running() is running
    assert kernel32.closed == [7]


def test_no_list_of_programs(monkeypatch):
    import ctypes

    _with_kernel32(monkeypatch, Kernel32([("OUTLOOK.EXE", 40, 1)], listing=ctypes.c_void_p(-1).value))
    assert outlook_found._classic_running() is False


def test_the_new_outlooks_app_is_asked_for_by_name(monkeypatch):
    _with_kernel32(monkeypatch, Kernel32(apps=("Microsoft.OutlookForWindows_8wekyb3d8bbwe",)))
    assert outlook_found._package_installed(outlook_found._NEW_PACKAGE) is True
    assert outlook_found._package_installed("Another_8wekyb3d8bbwe") is False


@pytest.mark.skipif(sys.platform != "win32", reason="asks the real Windows")
def test_the_real_windows_answers():
    names = outlook_found._programs()
    assert all(name.lower() == "outlook.exe" for name in names)
    assert outlook_found._package_installed("Nobody.HasThisApp_8wekyb3d8bbwe") is False
    assert look().windows


# The module only looks ----------------------------------------------------------------------------------

WINREG_READS = {
    "OpenKey", "QueryValueEx", "QueryInfoKey", "KEY_READ", "KEY_WOW64_64KEY", "KEY_WOW64_32KEY",
}
KERNEL32_READS = {
    "GetPackagesByPackageFamily", "CreateToolhelp32Snapshot", "Process32FirstW", "Process32NextW", "ProcessIdToSessionId", "CloseHandle",
}
IMPORTS = {"__future__", "ntpath", "os", "re", "sys", "dataclasses", "winreg", "ctypes"}


def _beyond_looking(source: str) -> list[str]:
    """What a module does that isn't in the lists above: another import, winreg or Windows call, or one of os's."""
    tree, wrong = ast.parse(source), []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            wrong += [alias.name for alias in node.names if alias.name.split(".")[0] not in IMPORTS]
        elif isinstance(node, ast.ImportFrom):
            wrong += [node.module] if node.module.split(".")[0] not in IMPORTS else []
        elif isinstance(node, ast.Attribute):
            owner = node.value
            if isinstance(owner, ast.Name) and owner.id == "winreg" and node.attr not in WINREG_READS:
                wrong.append(f"winreg.{node.attr}")
            if isinstance(owner, ast.Name) and owner.id == "os" and node.attr not in {"lstat", "getpid"}:
                wrong.append(f"os.{node.attr}")
            from_kernel32 = (isinstance(owner, ast.Name) and owner.id == "kernel32") or (
                isinstance(owner, ast.Call) and isinstance(owner.func, ast.Attribute) and owner.func.attr == "WinDLL")
            if from_kernel32 and node.attr not in KERNEL32_READS:
                wrong.append(f"kernel32.{node.attr}")
            if node.attr in {"windll", "oledll", "OleDLL", "CDLL", "cdll"}:
                wrong.append(node.attr)
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in {"open", "exec", "eval", "__import__"}:
            wrong.append(node.func.id)
    return wrong


def test_it_only_looks():
    source = SOURCE.read_text(encoding="utf-8")
    assert _beyond_looking(source) == []
    assert "win32com" not in source and "HKEY_LOCAL_MACHINE" in source


@pytest.mark.parametrize("line", [
    "import win32com.client", "import subprocess", "winreg.SetValueEx(k, 'a', 0, 1, 1)", "winreg.CreateKey(a, b)", "winreg.DeleteValue(k, 'a')",
    "winreg.EnumKey(k, 0)", "winreg.OpenKey(a, b, 0, winreg.KEY_ALL_ACCESS)", "os.startfile('outlook.exe')", "os.system('outlook')",
    "kernel32.CreateProcessW()", "ctypes.windll.shell32.ShellExecuteW()", "ctypes.WinDLL('kernel32').WinExec()",
])
def test_the_check_above_catches(line):
    assert _beyond_looking(line)
