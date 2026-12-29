"""Windows input, windows and app launching. Nothing here decides whether an action is allowed;
see safety.py for that."""
from __future__ import annotations

import ctypes as C
import ctypes.wintypes as W
import difflib
import os
import re
import subprocess
import threading
import time
import webbrowser
from urllib.parse import urlparse

user32 = C.WinDLL("user32", use_last_error=True)
kernel32 = C.WinDLL("kernel32", use_last_error=True)

ULONG_PTR = C.c_size_t


class MOUSEINPUT(C.Structure):
    _fields_ = [("dx", W.LONG), ("dy", W.LONG), ("mouseData", W.DWORD), ("dwFlags", W.DWORD),
                ("time", W.DWORD), ("dwExtraInfo", ULONG_PTR)]


class KEYBDINPUT(C.Structure):
    _fields_ = [("wVk", W.WORD), ("wScan", W.WORD), ("dwFlags", W.DWORD), ("time", W.DWORD),
                ("dwExtraInfo", ULONG_PTR)]


class _INPUTUNION(C.Union):
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT)]


class INPUT(C.Structure):
    _fields_ = [("type", W.DWORD), ("u", _INPUTUNION)]


user32.SendInput.argtypes = [W.UINT, C.POINTER(INPUT), C.c_int]
user32.GetForegroundWindow.restype = W.HWND
user32.GetAncestor.restype = W.HWND
user32.GetAncestor.argtypes = [W.HWND, W.UINT]
user32.WindowFromPoint.restype = W.HWND
user32.WindowFromPoint.argtypes = [W.POINT]
user32.GetWindowThreadProcessId.argtypes = [W.HWND, C.POINTER(W.DWORD)]
user32.SetForegroundWindow.argtypes = [W.HWND]
user32.ShowWindow.argtypes = [W.HWND, C.c_int]
user32.IsIconic.argtypes = [W.HWND]
user32.IsWindowVisible.argtypes = [W.HWND]
user32.GetWindowTextW.argtypes = [W.HWND, W.LPWSTR, C.c_int]
user32.GetClassNameW.argtypes = [W.HWND, W.LPWSTR, C.c_int]
user32.GetWindowRect.argtypes = [W.HWND, C.POINTER(W.RECT)]
user32.GetClipboardData.restype = W.HANDLE
user32.SetClipboardData.argtypes = [W.UINT, W.HANDLE]
user32.OpenClipboard.argtypes = [W.HWND]
kernel32.GlobalAlloc.restype = W.HGLOBAL
kernel32.GlobalAlloc.argtypes = [W.UINT, C.c_size_t]
kernel32.GlobalLock.restype = C.c_void_p
kernel32.GlobalLock.argtypes = [W.HGLOBAL]
kernel32.GlobalUnlock.argtypes = [W.HGLOBAL]
kernel32.OpenProcess.restype = W.HANDLE
kernel32.OpenProcess.argtypes = [W.DWORD, W.BOOL, W.DWORD]
kernel32.CloseHandle.argtypes = [W.HANDLE]
kernel32.QueryFullProcessImageNameW.argtypes = [W.HANDLE, W.DWORD, W.LPWSTR, C.POINTER(W.DWORD)]

VK = {
    "ctrl": 0x11, "control": 0x11, "shift": 0x10, "alt": 0x12, "win": 0x5B, "windows": 0x5B,
    "enter": 0x0D, "return": 0x0D, "tab": 0x09, "esc": 0x1B, "escape": 0x1B, "space": 0x20,
    "backspace": 0x08, "delete": 0x2E, "del": 0x2E, "insert": 0x2D, "home": 0x24, "end": 0x23,
    "pageup": 0x21, "pagedown": 0x22, "up": 0x26, "down": 0x28, "left": 0x25, "right": 0x27,
    "plus": 0xBB, "minus": 0xBD, "comma": 0xBC, "period": 0xBE, "slash": 0xBF, "printscreen": 0x2C,
    "volumeup": 0xAF, "volumedown": 0xAE, "volumemute": 0xAD, "playpause": 0xB3,
    "nexttrack": 0xB0, "prevtrack": 0xB1, "=": 0xBB, "-": 0xBD, ",": 0xBC, ".": 0xBE, "/": 0xBF,
    "`": 0xC0, "[": 0xDB, "]": 0xDD, "\\": 0xDC, ";": 0xBA, "'": 0xDE,
    **{f"f{i}": 0x6F + i for i in range(1, 25)},
}
MODIFIERS = {0x11, 0x10, 0x12, 0x5B}
EXTENDED = {0x2E, 0x2D, 0x24, 0x23, 0x21, 0x22, 0x26, 0x28, 0x25, 0x27, 0x5B}


# ---------------------------------------------------------------- input

# Where the agent last put the mouse, so the user's own movement can be told apart from ours.
last_agent_pos: tuple[int, int] | None = None
last_agent_move = 0.0


def _send(inputs: list[INPUT]) -> None:
    if inputs:
        arr = (INPUT * len(inputs))(*inputs)
        sent = user32.SendInput(len(inputs), arr, C.sizeof(INPUT))
        if sent != len(inputs):
            raise OSError("Windows blocked the input. The app in front may be running as administrator.")


def _mouse(flags: int, data: int = 0) -> INPUT:
    return INPUT(0, _INPUTUNION(mi=MOUSEINPUT(0, 0, data & 0xFFFFFFFF, flags, 0, 0)))


def _key(vk: int, up: bool = False) -> INPUT:
    flags = (2 if up else 0) | (1 if vk in EXTENDED else 0)
    return INPUT(1, _INPUTUNION(ki=KEYBDINPUT(vk, user32.MapVirtualKeyW(vk, 0), flags, 0, 0)))


def _uni(unit: int, up: bool) -> INPUT:
    return INPUT(1, _INPUTUNION(ki=KEYBDINPUT(0, unit, 4 | (2 if up else 0), 0, 0)))


def cursor() -> tuple[int, int]:
    p = W.POINT()
    user32.GetCursorPos(C.byref(p))
    return p.x, p.y


def move(x: int, y: int) -> None:
    global last_agent_pos, last_agent_move
    last_agent_move = time.monotonic()
    user32.SetCursorPos(int(x), int(y))
    last_agent_pos = cursor()  # the real position, after Windows clamps it to a monitor
    last_agent_move = time.monotonic()


_BUTTONS = {"left": (2, 4), "right": (8, 16), "middle": (32, 64)}


def click(x: int, y: int, button: str = "left", count: int = 1) -> None:
    move(x, y)
    time.sleep(0.012)  # lets the app see the hover before the press
    down, up = _BUTTONS.get(button, _BUTTONS["left"])
    for _ in range(max(1, min(3, count))):
        _send([_mouse(down), _mouse(up)])
        time.sleep(0.02)


def drag(x1: int, y1: int, x2: int, y2: int) -> None:
    move(x1, y1)
    time.sleep(0.03)
    _send([_mouse(2)])
    try:
        for i in range(1, 16):
            move(round(x1 + (x2 - x1) * i / 15), round(y1 + (y2 - y1) * i / 15))
            time.sleep(0.01)
        time.sleep(0.04)
    finally:
        _send([_mouse(4)])


def scroll(direction: str, amount: int = 5, at: tuple[int, int] | None = None) -> None:
    if at:
        move(*at)
    n = 120 * max(1, min(30, amount))
    flag, sign = {"down": (0x800, -1), "up": (0x800, 1), "left": (0x1000, -1), "right": (0x1000, 1)}[direction]
    _send([_mouse(flag, sign * n)])


def parse_keys(combo: str) -> list[int]:
    combo = combo.strip().lower().replace("page up", "pageup").replace("page down", "pagedown")
    parts = [p for p in re.split(r"\s*\+\s*|\s+", combo) if p]
    if combo.endswith("+") and combo != "+":
        parts.append("plus")
    out = []
    for p in parts:
        if p in VK:
            out.append(VK[p])
        elif len(p) == 1 and p.isalnum():
            out.append(ord(p.upper()))
        else:
            raise ValueError(f"I don't know the key '{p}'")
    if not out:
        raise ValueError("No key given")
    return out


def press(combo: str) -> None:
    keys = parse_keys(combo)
    _send([_key(k) for k in keys] + [_key(k, True) for k in reversed(keys)])


def type_text(text: str, cancelled=lambda: False) -> None:
    """Type text. Line breaks never press Enter on their own, because Enter sends in chat apps."""
    text = text.replace("\r\n", "\n")
    if ("\n" in text or len(text) > 240) and _paste(text):
        return
    for start in range(0, len(text), 40):
        if cancelled():
            return
        batch: list[INPUT] = []
        for ch in text[start:start + 40]:
            if ch == "\n":
                batch += [_key(0x10), _key(0x0D), _key(0x0D, True), _key(0x10, True)]
            else:
                raw = ch.encode("utf-16-le")
                for i in range(0, len(raw), 2):
                    unit = int.from_bytes(raw[i:i + 2], "little")
                    batch += [_uni(unit, False), _uni(unit, True)]
        _send(batch)
        time.sleep(0.004)


# ---------------------------------------------------------------- clipboard

def copies() -> int:
    """Goes up whenever anything is copied. Says nothing about what."""
    return user32.GetClipboardSequenceNumber()


def _open_clipboard() -> bool:
    for _ in range(10):
        if user32.OpenClipboard(None):
            return True
        time.sleep(0.01)
    return False


def _clip_get() -> tuple[bool, str | None]:
    """(safe to replace, current text). Not safe when it holds something we could not put back."""
    if not _open_clipboard():
        return False, None
    try:
        if user32.CountClipboardFormats() == 0:
            return True, None
        h = user32.GetClipboardData(13)
        if not h:
            return False, None
        p = kernel32.GlobalLock(h)
        try:
            return True, C.wstring_at(p) if p else None
        finally:
            kernel32.GlobalUnlock(h)
    finally:
        user32.CloseClipboard()


def _clip_set(text: str | None) -> bool:
    if not _open_clipboard():
        return False
    try:
        user32.EmptyClipboard()
        if text is None:
            return True
        data = text.encode("utf-16-le") + b"\0\0"
        h = kernel32.GlobalAlloc(2, len(data))
        C.memmove(kernel32.GlobalLock(h), data, len(data))
        kernel32.GlobalUnlock(h)
        return bool(user32.SetClipboardData(13, h))
    finally:
        user32.CloseClipboard()


def _paste(text: str) -> bool:
    safe, old = _clip_get()
    if not safe or not _clip_set(text.replace("\n", "\r\n")):
        return False
    press("ctrl+v")
    time.sleep(0.25)  # the app reads the clipboard after the key press
    _clip_set(old)
    return True


# ---------------------------------------------------------------- windows

def title(hwnd) -> str:
    buf = C.create_unicode_buffer(512)
    user32.GetWindowTextW(hwnd, buf, 512)
    return buf.value


def class_name(hwnd) -> str:
    buf = C.create_unicode_buffer(256)
    user32.GetClassNameW(hwnd, buf, 256)
    return buf.value


def pid_of(hwnd) -> int:
    pid = W.DWORD()
    user32.GetWindowThreadProcessId(hwnd, C.byref(pid))
    return pid.value


def exe_of(hwnd) -> str:
    h = kernel32.OpenProcess(0x1000, False, pid_of(hwnd))
    if not h:
        return ""
    try:
        buf, n = C.create_unicode_buffer(1024), W.DWORD(1024)
        ok = kernel32.QueryFullProcessImageNameW(h, 0, buf, C.byref(n))
        return os.path.basename(buf.value).lower() if ok else ""
    finally:
        kernel32.CloseHandle(h)


def rect(hwnd) -> tuple[int, int, int, int]:
    r = W.RECT()
    user32.GetWindowRect(hwnd, C.byref(r))
    return r.left, r.top, r.right, r.bottom


def foreground():
    return user32.GetForegroundWindow()


def _integrity(pid: int) -> int | None:
    """How trusted Windows holds a program to be. None when it won't say, which it does for those above us."""
    k, a = C.WinDLL("kernel32", use_last_error=True), C.WinDLL("advapi32", use_last_error=True)
    k.OpenProcess.restype, k.OpenProcess.argtypes, k.CloseHandle.argtypes = W.HANDLE, [W.DWORD, W.BOOL, W.DWORD], [W.HANDLE]
    a.OpenProcessToken.argtypes = [W.HANDLE, W.DWORD, C.POINTER(W.HANDLE)]
    a.GetTokenInformation.argtypes = [W.HANDLE, C.c_int, C.c_void_p, W.DWORD, C.POINTER(W.DWORD)]
    a.GetSidSubAuthorityCount.restype, a.GetSidSubAuthorityCount.argtypes = C.POINTER(C.c_ubyte), [C.c_void_p]
    a.GetSidSubAuthority.restype, a.GetSidSubAuthority.argtypes = C.POINTER(W.DWORD), [C.c_void_p, W.DWORD]
    process, token, size, buf = k.OpenProcess(0x1000, False, pid), W.HANDLE(), W.DWORD(), C.create_string_buffer(128)
    if not process:
        return None
    try:
        if not a.OpenProcessToken(process, 8, C.byref(token)):
            return None
        try:
            if not a.GetTokenInformation(token, 25, buf, 128, C.byref(size)):
                return None
            sid = C.cast(buf, C.POINTER(C.c_void_p))[0]
            return a.GetSidSubAuthority(sid, a.GetSidSubAuthorityCount(sid)[0] - 1)[0]
        finally:
            k.CloseHandle(token)
    finally:
        k.CloseHandle(process)


def out_of_reach(hwnd) -> bool:
    """True for a program running as administrator. Windows silently drops our clicks and keys there."""
    pid = pid_of(hwnd) if hwnd else 0
    if not pid or pid == os.getpid():
        return False
    theirs, ours = _integrity(pid), _integrity(os.getpid())
    return ours is not None and (theirs is None or theirs > ours)


def root_at(x: int, y: int):
    return user32.GetAncestor(user32.WindowFromPoint(W.POINT(int(x), int(y))), 2)


def _cloaked(hwnd) -> bool:
    v = W.DWORD()
    C.windll.dwmapi.DwmGetWindowAttribute(W.HWND(hwnd), 14, C.byref(v), 4)
    return bool(v.value)


_EnumProc = C.WINFUNCTYPE(W.BOOL, W.HWND, W.LPARAM)


def top_windows() -> list[int]:
    """Visible top-level windows, front to back, without our own."""
    out: list[int] = []
    me = os.getpid()

    def cb(hwnd, _):
        if user32.IsWindowVisible(hwnd) and pid_of(hwnd) != me and not _cloaked(hwnd):
            out.append(hwnd)
        return True

    user32.EnumWindows(_EnumProc(cb), 0)
    return out


def app_windows() -> list[tuple[int, str]]:
    skip = {"Progman", "Shell_TrayWnd", "WorkerW", "Shell_SecondaryTrayWnd"}
    return [(h, t) for h in top_windows() if (t := title(h)) and class_name(h) not in skip]


def focus(hwnd) -> bool:
    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, 9)
    # Windows only lets the process that had the last input change the front window.
    _send([_key(0x12), _key(0x12, True)])
    user32.SetForegroundWindow(hwnd)
    for _ in range(20):
        if foreground() == hwnd:
            return True
        time.sleep(0.01)
    return False


def focus_by_title(wanted: str) -> str | None:
    wins = app_windows()
    w = wanted.lower().strip()
    best = next((x for x in wins if w and w in x[1].lower()), None)
    if best is None:
        scored = [(difflib.SequenceMatcher(None, w, t.lower()).ratio(), h, t) for h, t in wins]
        scored = [s for s in scored if s[0] > 0.6]
        if scored:
            _, h, t = max(scored)
            best = (h, t)
    if best and focus(best[0]):
        return best[1]
    return None


# ---------------------------------------------------------------- launching

FOLDERS = {"downloads": "shell:Downloads", "documents": "shell:Personal", "desktop": "shell:Desktop",
           "pictures": "shell:My Pictures", "music": "shell:My Music", "videos": "shell:My Video",
           "recycle bin": "shell:RecycleBinFolder", "this pc": "shell:MyComputerFolder"}
ALIASES = {"browser": "", "file explorer": "explorer", "explorer": "explorer", "files": "explorer",
           "settings": "ms-settings:", "vs code": "visual studio code", "vscode": "visual studio code",
           "chrome": "google chrome", "edge": "microsoft edge", "calc": "calculator"}


class Apps:
    """Every app in the Start menu, by name."""

    def __init__(self) -> None:
        self._apps: dict[str, tuple[str, str]] = {}
        self._ready = threading.Event()
        threading.Thread(target=self._load, daemon=True, name="apps").start()

    def _load(self) -> None:
        try:
            import comtypes
            import comtypes.client
            comtypes.CoInitialize()
            shell = comtypes.client.CreateObject("Shell.Application", dynamic=True)
            for item in shell.NameSpace("shell:AppsFolder").Items():
                name = str(item.Name)
                low = name.lower()
                if "uninstall" not in low and not str(item.Path).lower().startswith("http"):
                    self._apps[low] = (name, str(item.Path))
        except Exception as e:  # launching by name is a convenience; the agent can still use Start
            print("apps: could not list the Start menu:", e)
        finally:
            self._ready.set()

    def find(self, name: str, cutoff: float = 0.78) -> tuple[str, str] | None:
        self._ready.wait(5)
        q = name.lower().strip().rstrip(".!?")
        q = ALIASES.get(q, q) or q
        if q in self._apps:
            return self._apps[q]
        starts = [k for k in self._apps if k.startswith(q + " ")]
        if starts:
            return self._apps[min(starts, key=len)]
        words = [k for k in self._apps if re.search(rf"\b{re.escape(q)}\b", k)]
        if len(words) == 1:
            return self._apps[words[0]]
        close = difflib.get_close_matches(q, self._apps, 1, cutoff)
        return self._apps[close[0]] if close else None


def is_url(target: str) -> str | None:
    """The full address when target is a plain web address, otherwise None."""
    t = target.strip()
    if re.fullmatch(r"(?:[a-z0-9-]+\.)+[a-z]{2,}(?:/\S*)?", t, re.I):
        t = "https://" + t
    u = urlparse(t)
    return t if u.scheme in ("http", "https") and u.netloc and " " not in t else None


def _plain(target: str) -> str:
    low = re.sub(r"^(the|my)\s+", "", target.strip().rstrip(".!?").lower())
    return re.sub(r"\s+(folder|app)$", "", low)


def can_open(target: str, apps: Apps) -> bool:
    """True when target is certainly a known folder or app, so no AI is needed to open it."""
    low = _plain(target)
    return low in FOLDERS or low == "settings" or apps.find(low, cutoff=0.9) is not None


def open_target(target: str, apps: Apps) -> str:
    """Open a web address, a known folder, a Settings page or a Start menu app.
    Deliberately cannot run a file path or a command line."""
    t, low = target.strip(), _plain(target)
    if low in FOLDERS:
        subprocess.Popen(["explorer.exe", FOLDERS[low]])
        return low
    if low in ("file explorer", "explorer", "files"):
        subprocess.Popen(["explorer.exe"])
        return "File Explorer"
    if low == "settings" or re.fullmatch(r"ms-settings:[a-z0-9-]*", low):
        os.startfile("ms-settings:" if low == "settings" else low)
        return "Settings"
    app = apps.find(low)
    url = is_url(t)
    if url and not app:
        webbrowser.open(url)
        return url
    if app:
        subprocess.Popen(["explorer.exe", "shell:AppsFolder\\" + app[1]])
        return app[0]
    raise ValueError(f"I couldn't find an app called '{target}'")


def game_in_front() -> bool:
    """A full-screen 3D program. Synthetic input there can trip anti-cheat systems."""
    state = C.c_int()
    return C.windll.shell32.SHQueryUserNotificationState(C.byref(state)) == 0 and state.value == 3


# ---------------------------------------------------------------- starting with Windows

def ask(title: str, text: str, question: bool = True) -> bool:
    """A plain Windows message in front of everything. True when they press Yes."""
    icon, front = 0x20 if question else 0x30, 0x10000 | 0x40000
    return user32.MessageBoxW(None, text, title, (4 if question else 0) | icon | front) == 6


def _startup_link() -> str:
    return os.path.join(os.environ["APPDATA"], r"Microsoft\Windows\Start Menu\Programs\Startup\Groundsoar.lnk")


def starts_with_windows() -> bool:
    return os.path.exists(_startup_link())


def start_with_windows(on: bool) -> None:
    """Add or remove a shortcut in the Startup folder. It starts asleep, listening only for the wake phrase."""
    link = _startup_link()
    if not on:
        if os.path.exists(link):
            os.remove(link)
        return
    import comtypes.client
    from .config import ROOT
    buf = C.create_unicode_buffer(600)
    C.windll.kernel32.GetShortPathNameW(str(ROOT), buf, 600)  # long folder names don't fit in a shortcut
    root = buf.value or str(ROOT)
    s = comtypes.client.CreateObject("WScript.Shell", dynamic=True).CreateShortcut(link)
    exe = root + r"\Groundsoar.exe"
    if os.path.exists(exe):
        s.TargetPath, s.Arguments = exe, "--asleep"
    else:
        s.TargetPath, s.Arguments = root + r"\.venv\Scripts\pythonw.exe", "-m groundsoar --asleep"
    s.WorkingDirectory = root
    s.Description = "Waits for the wake phrase"
    s.Save()
