"""Run a private copy of the bundled PoB GUI. Its native Import tab owns login and network access."""
import ctypes
import json
import os
import shutil
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from uuid import uuid4

from . import library
from .engine.pobcode import encode_pob_code
from .pobapp import BUNDLED_EXE, focus


def prepare(root: Path):
    repo = BUNDLED_EXE.parents[1]
    src = root / "src"
    src.mkdir()
    (src / "Builds").mkdir()
    shutil.copytree(repo / "runtime", root / "runtime")
    shutil.copyfile(repo / "manifest.xml", root / "manifest.xml")
    for folder in ("Classes", "Modules", "TreeData", "Data", "Assets"):
        shutil.copytree(repo / "src" / folder, src / folder)
    for lua in (repo / "src").glob("*.lua"):
        shutil.copyfile(lua, src / lua.name)
    with (src / "Launch.lua").open("ab") as out:
        out.write(b"\n" + Path(__file__).with_suffix(".lua").read_bytes())


def _foreground():
    if os.name != "nt":
        return None
    get = ctypes.windll.user32.GetForegroundWindow
    get.restype = ctypes.c_void_p
    return get()


def _return_to_app(hwnd, job):
    """Select only our marked browser tab, even if OAuth opened in the same window."""
    if not hwnd or os.name != "nt":
        return
    user = ctypes.windll.user32
    handle = ctypes.c_void_p(hwnd)
    if not user.IsWindow(handle):
        return
    if user.IsIconic(handle):
        user.ShowWindowAsync(handle, 9)
    if not user.SetForegroundWindow(handle):
        user.FlashWindow(handle, True)
    script = r"""
Add-Type -AssemblyName UIAutomationClient
$root = [System.Windows.Automation.AutomationElement]::FromHandle([IntPtr][long]$env:POE2LAB_WINDOW)
$condition = New-Object System.Windows.Automation.PropertyCondition(
  [System.Windows.Automation.AutomationElement]::ControlTypeProperty, [System.Windows.Automation.ControlType]::TabItem)
foreach ($tab in $root.FindAll([System.Windows.Automation.TreeScope]::Descendants, $condition)) {
  if ($tab.Current.Name.Contains($env:POE2LAB_TAB)) {
    $tab.GetCurrentPattern([System.Windows.Automation.SelectionItemPattern]::Pattern).Select()
    $root.SetFocus()
    break
  }
}
"""
    try:
        subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
                       env=dict(os.environ, POE2LAB_WINDOW=str(hwnd), POE2LAB_TAB="PoE2Lab "+job[:10]),
                       creationflags=subprocess.CREATE_NO_WINDOW, timeout=6, capture_output=True)
    except (OSError, subprocess.TimeoutExpired):
        pass


def _wake_window(pid):
    """Unblock PoB's background GUI loop without disturbing the browser login."""
    if os.name != "nt":
        return
    user = ctypes.windll.user32

    @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
    def visit(hwnd, _):
        owner = ctypes.c_ulong()
        handle = ctypes.c_void_p(hwnd)
        user.GetWindowThreadProcessId(handle, ctypes.byref(owner))
        if owner.value == pid and user.IsWindowVisible(handle):
            user.InvalidateRect(handle, None, False)
            user.PostMessageW(handle, 0, 0, 0)
        return True

    user.EnumWindows(visit, None)


class ImportWindow:
    def __init__(self):
        self.lock = threading.RLock()
        self.job = None
        self.stage = "closed"
        self.root = None
        self.characters = []
        self.saved = None

    def start(self):
        with self.lock:
            if self.stage not in ("closed", "failed", "done"):
                return self.job
            self.job = uuid4().hex
            self.hwnd = _foreground()
            self.deadline = time.monotonic() + 180
            self.stage = "starting"
            self.characters, self.saved = [], None
            threading.Thread(target=self._run, args=(self.job,), daemon=True).start()
            return self.job

    def _run(self, job):
        try:
            with tempfile.TemporaryDirectory(prefix="PoE2Lab-") as directory:
                root = Path(directory)
                prepare(root)
                with self.lock:
                    if job != self.job:
                        return
                    self.root = root / "src"
                    proc = subprocess.Popen([str(root / "runtime" / BUNDLED_EXE.name)], cwd=root,
                                            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                    self.proc = proc
                while proc.poll() is None:
                    with self.lock:
                        if job == self.job:
                            before = self.stage
                            self._read()
                            if self.stage != before and self.stage in ("choose", "done", "failed"):
                                threading.Thread(target=_return_to_app, args=(self.hwnd, job), daemon=True).start()
                    if job == self.job and self.stage in ("login", "importing"):
                        _wake_window(proc.pid)
                    time.sleep(.5)
                with self.lock:
                    if job == self.job:
                        self._read()
                        if self.stage not in ("done", "closed"):
                            self.stage = "failed"
        except (OSError, ValueError):
            with self.lock:
                if job == self.job and self.stage != "done":
                    self.stage = "failed"

    def _read(self):
        if self.stage in ("done", "failed", "closed"):
            return
        src = self.root
        if (src / "failed.flag").exists() or time.monotonic() > self.deadline:
            self.stage = "failed"
        elif self.stage == "importing" and (src / "result.xml").exists():
            xml = (src / "result.xml").read_text(encoding="utf-8")
            self.saved = encode_pob_code(xml)
            library.describe_code(self.saved)
            self.characters = []
            self.stage = "done"
        elif self.stage in ("starting", "login") and (src / "characters.json").exists():
            self.characters = json.loads((src / "characters.json").read_text(encoding="utf-8"))
            self.deadline = time.monotonic() + 300
            self.stage = "choose"
        elif self.stage == "starting" and (src / "ready.flag").exists():
            self.stage = "login"

    def request(self, job, index=None):
        with self.lock:
            if not self.job or self.job != job:
                raise ValueError("Expired PoB session")
            if index is not None:
                if self.stage != "choose" or not 0 <= index < len(self.characters):
                    raise ValueError("Invalid character")
                file = self.root / "choice.tmp"
                file.write_text(str(index + 1), encoding="ascii")
                file.replace(self.root / "choice.txt")
                self.stage = "importing"
                self.deadline = time.monotonic() + 60
                if self.proc.poll() is None:
                    focus(self.proc.pid)
            return {"stage": self.stage, "characters": self.characters if self.stage == "choose" else [],
                    "code": self.saved if self.stage == "done" else None}


window = ImportWindow()
