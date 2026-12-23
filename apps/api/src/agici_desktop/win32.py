"""The few Windows calls the launcher needs, with their types written down."""

from __future__ import annotations

import ctypes
import sys
import threading
from ctypes import wintypes
from pathlib import Path
from typing import Any

assert sys.platform == "win32"  # noqa: S101 - tells mypy the rest is Windows only

_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_user32 = ctypes.WinDLL("user32", use_last_error=True)
_iphlpapi = ctypes.WinDLL("iphlpapi")
_gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)

_WAIT_OBJECT_0 = 0
_WAIT_ABANDONED = 0x80
_SYNCHRONIZE = 0x00100000
_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_JOB_EXTENDED_LIMITS = 9
_JOB_KILL_ON_CLOSE = 0x2000
_JOB_BREAKAWAY_OK = 0x0800
_CTRL_BREAK = 1
# FILETIME counts 100 ns steps from 1601; Unix time starts this many seconds later
_FILETIME_TO_UNIX_SECONDS = 11_644_473_600

_WindowCallback = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

_SIGNATURES: tuple[tuple[Any, Any, list[Any]], ...] = (
    (_kernel32.CreateMutexW, wintypes.HANDLE, [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]),
    (
        _kernel32.CreateEventW,
        wintypes.HANDLE,
        [ctypes.c_void_p, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR],
    ),
    (_kernel32.SetEvent, wintypes.BOOL, [wintypes.HANDLE]),
    (_kernel32.ResetEvent, wintypes.BOOL, [wintypes.HANDLE]),
    (_kernel32.ReleaseMutex, wintypes.BOOL, [wintypes.HANDLE]),
    (_kernel32.WaitForSingleObject, wintypes.DWORD, [wintypes.HANDLE, wintypes.DWORD]),
    (_kernel32.CloseHandle, wintypes.BOOL, [wintypes.HANDLE]),
    (_kernel32.OpenProcess, wintypes.HANDLE, [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]),
    (_kernel32.GetCurrentProcess, wintypes.HANDLE, []),
    (_kernel32.CreateJobObjectW, wintypes.HANDLE, [ctypes.c_void_p, wintypes.LPCWSTR]),
    (
        _kernel32.SetInformationJobObject,
        wintypes.BOOL,
        [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD],
    ),
    (_kernel32.AssignProcessToJobObject, wintypes.BOOL, [wintypes.HANDLE, wintypes.HANDLE]),
    (
        _kernel32.QueryFullProcessImageNameW,
        wintypes.BOOL,
        [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)],
    ),
    (
        _kernel32.GetProcessTimes,
        wintypes.BOOL,
        [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 4,
    ),
    (
        _kernel32.GetShortPathNameW,
        wintypes.DWORD,
        [wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD],
    ),
    (
        _iphlpapi.GetExtendedTcpTable,
        wintypes.DWORD,
        [
            ctypes.c_void_p,
            ctypes.POINTER(wintypes.DWORD),
            wintypes.BOOL,
            wintypes.ULONG,
            ctypes.c_int,
            wintypes.ULONG,
        ],
    ),
    (_kernel32.FreeConsole, wintypes.BOOL, []),
    (_kernel32.AttachConsole, wintypes.BOOL, [wintypes.DWORD]),
    (_kernel32.GenerateConsoleCtrlEvent, wintypes.BOOL, [wintypes.DWORD, wintypes.DWORD]),
    (
        _user32.MessageBoxW,
        ctypes.c_int,
        [wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.UINT],
    ),
    (
        _user32.CreateWindowExW,
        wintypes.HWND,
        [wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD]
        + [ctypes.c_int] * 4
        + [wintypes.HWND, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p],
    ),
    (_user32.DestroyWindow, wintypes.BOOL, [wintypes.HWND]),
    (_user32.GetSystemMetrics, ctypes.c_int, [ctypes.c_int]),
    (
        _user32.SendMessageW,
        ctypes.c_ssize_t,
        [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM],
    ),
    (
        _user32.PeekMessageW,
        wintypes.BOOL,
        [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT, wintypes.UINT],
    ),
    (_user32.DispatchMessageW, ctypes.c_ssize_t, [ctypes.POINTER(wintypes.MSG)]),
    (_gdi32.GetStockObject, wintypes.HANDLE, [ctypes.c_int]),
    (_user32.EnumWindows, wintypes.BOOL, [_WindowCallback, wintypes.LPARAM]),
    (_user32.IsWindowVisible, wintypes.BOOL, [wintypes.HWND]),
    (_user32.IsIconic, wintypes.BOOL, [wintypes.HWND]),
    (_user32.ShowWindow, wintypes.BOOL, [wintypes.HWND, ctypes.c_int]),
    (_user32.SetForegroundWindow, wintypes.BOOL, [wintypes.HWND]),
    (_user32.AllowSetForegroundWindow, wintypes.BOOL, [wintypes.DWORD]),
    (
        _user32.GetWindowThreadProcessId,
        wintypes.DWORD,
        [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)],
    ),
    (
        _user32.PostMessageW,
        wintypes.BOOL,
        [wintypes.HWND, wintypes.UINT, ctypes.c_void_p, ctypes.c_void_p],
    ),
)
for _function, _result, _arguments in _SIGNATURES:
    _function.restype = _result
    _function.argtypes = _arguments


def _error() -> OSError:
    return ctypes.WinError(ctypes.get_last_error())


# -- messages ------------------------------------------------------------------------------------
_MB_ICONERROR = 0x10
_MB_ICONINFORMATION = 0x40
_MB_SETFOREGROUND = 0x10000


def show_error(title: str, text: str) -> None:
    _user32.MessageBoxW(None, text, title, _MB_ICONERROR | _MB_SETFOREGROUND)


def show_information(title: str, text: str) -> None:
    """Returns when the user presses OK or closes the box."""

    _user32.MessageBoxW(None, text, title, _MB_ICONINFORMATION | _MB_SETFOREGROUND)


_WS_CAPTION_VISIBLE = 0x00C00000 | 0x10000000
_WS_EX_TOPMOST = 0x8
_LABEL = 0x40000000 | 0x10000000 | 0x1 | 0x200  # child, visible, centred both ways
_WM_SETFONT = 0x30
_DEFAULT_GUI_FONT = 17
_PM_REMOVE = 1


class Notice:
    """A small "please wait" window, shown while there is nothing else to see. It lives on its own
    thread, because a window that nobody pumps messages for looks frozen."""

    def __init__(self, title: str, text: str) -> None:
        self._done = threading.Event()
        self._thread = threading.Thread(target=self._show, args=(title, text), daemon=True)
        self._thread.start()

    def _show(self, title: str, text: str) -> None:
        width, height = 420, 130
        left = (_user32.GetSystemMetrics(0) - width) // 2
        top = (_user32.GetSystemMetrics(1) - height) // 2
        window = _user32.CreateWindowExW(
            _WS_EX_TOPMOST,
            "STATIC",
            title,
            _WS_CAPTION_VISIBLE,
            left,
            top,
            width,
            height,
            None,
            None,
            None,
            None,
        )
        if not window:
            return  # only a courtesy: the app starts without it
        # the outer window's own text is its title, so the message is a label that covers the inside
        label = _user32.CreateWindowExW(
            0, "STATIC", text, _LABEL, 0, 0, width, height - 40, window, None, None, None
        )
        font = _gdi32.GetStockObject(_DEFAULT_GUI_FONT)
        _user32.SendMessageW(label, _WM_SETFONT, font, 1)
        message = wintypes.MSG()
        while not self._done.wait(0.05):
            while _user32.PeekMessageW(ctypes.byref(message), None, 0, 0, _PM_REMOVE):
                _user32.DispatchMessageW(ctypes.byref(message))
        _user32.DestroyWindow(window)

    def close(self) -> None:
        self._done.set()
        self._thread.join(timeout=2)


# -- one copy at a time --------------------------------------------------------------------------
class NamedMutex:
    """Owned by the thread that acquired it. Windows releases it if that process dies."""

    def __init__(self, name: str) -> None:
        self._handle = _kernel32.CreateMutexW(None, False, name)
        if not self._handle:
            raise _error()

    def acquire(self, timeout_seconds: float = 0) -> bool:
        result = _kernel32.WaitForSingleObject(self._handle, int(timeout_seconds * 1000))
        return result in (_WAIT_OBJECT_0, _WAIT_ABANDONED)

    def release(self) -> None:
        _kernel32.ReleaseMutex(self._handle)

    def close(self) -> None:
        _kernel32.CloseHandle(self._handle)


class NamedEvent:
    """A flag two processes share. It stays set until ``take`` (or for good, if ``sticky``)."""

    def __init__(self, name: str, *, sticky: bool = False) -> None:
        self._handle = _kernel32.CreateEventW(None, sticky, False, name)
        if not self._handle:
            raise _error()

    def set(self) -> None:
        _kernel32.SetEvent(self._handle)

    def clear(self) -> None:
        _kernel32.ResetEvent(self._handle)

    def take(self) -> bool:
        return _kernel32.WaitForSingleObject(self._handle, 0) == _WAIT_OBJECT_0

    def close(self) -> None:
        _kernel32.CloseHandle(self._handle)


# -- no orphans ----------------------------------------------------------------------------------
class _BasicLimits(ctypes.Structure):
    _fields_ = [
        ("PerProcessUserTimeLimit", ctypes.c_int64),
        ("PerJobUserTimeLimit", ctypes.c_int64),
        ("LimitFlags", wintypes.DWORD),
        ("MinimumWorkingSetSize", ctypes.c_size_t),
        ("MaximumWorkingSetSize", ctypes.c_size_t),
        ("ActiveProcessLimit", wintypes.DWORD),
        ("Affinity", ctypes.c_size_t),
        ("PriorityClass", wintypes.DWORD),
        ("SchedulingClass", wintypes.DWORD),
    ]


class _ExtendedLimits(ctypes.Structure):
    _fields_ = [
        ("BasicLimitInformation", _BasicLimits),
        ("IoInfo", ctypes.c_uint64 * 6),
        ("ProcessMemoryLimit", ctypes.c_size_t),
        ("JobMemoryLimit", ctypes.c_size_t),
        ("PeakProcessMemoryUsed", ctypes.c_size_t),
        ("PeakJobMemoryUsed", ctypes.c_size_t),
    ]


def die_together() -> int:
    """Put this process in a job that ends every member when its last handle closes. This process
    holds the only one, so however it ends, everything it started ends too. Keep the result."""

    job = _kernel32.CreateJobObjectW(None, None)
    if not job:
        raise _error()
    limits = _ExtendedLimits()
    limits.BasicLimitInformation.LimitFlags = _JOB_KILL_ON_CLOSE | _JOB_BREAKAWAY_OK
    if not _kernel32.SetInformationJobObject(
        job, _JOB_EXTENDED_LIMITS, ctypes.byref(limits), ctypes.sizeof(limits)
    ) or not _kernel32.AssignProcessToJobObject(job, _kernel32.GetCurrentProcess()):
        raise _error()
    return int(job)


# -- processes -----------------------------------------------------------------------------------
class ProcessHandle:
    """A running process somebody else started (PostgreSQL's server, started by pg_ctl)."""

    def __init__(self, handle: int, image: Path, started_at: float) -> None:
        self._handle = handle
        self.image = image
        self.started_at = started_at

    @classmethod
    def open(cls, pid: int) -> ProcessHandle | None:
        access = _SYNCHRONIZE | _PROCESS_QUERY_LIMITED_INFORMATION
        handle = _kernel32.OpenProcess(access, False, pid)
        if not handle:
            return None
        size = wintypes.DWORD(32768)
        name = ctypes.create_unicode_buffer(size.value)
        created, *others = (wintypes.FILETIME() for _ in range(4))
        known = _kernel32.QueryFullProcessImageNameW(
            handle, 0, name, ctypes.byref(size)
        ) and _kernel32.GetProcessTimes(
            handle, ctypes.byref(created), *(ctypes.byref(other) for other in others)
        )
        if not known:
            _kernel32.CloseHandle(handle)
            return None
        ticks = (created.dwHighDateTime << 32) | created.dwLowDateTime
        process = cls(handle, Path(name.value), ticks / 1e7 - _FILETIME_TO_UNIX_SECONDS)
        if not process.is_running():
            process.close()
            return None
        return process

    def is_running(self) -> bool:
        return not self.wait(0)

    def wait(self, seconds: float) -> bool:
        """True when the process has ended."""

        result = _kernel32.WaitForSingleObject(self._handle, int(seconds * 1000))
        return bool(result == _WAIT_OBJECT_0)

    def close(self) -> None:
        _kernel32.CloseHandle(self._handle)


def send_ctrl_break(pid: int) -> bool:
    """Ask the process group ``pid`` to stop, through its own hidden console. This process gives up
    its console, so only the ``stop_signal`` helper calls it."""

    _kernel32.FreeConsole()
    if not _kernel32.AttachConsole(pid):
        return False
    sent = bool(_kernel32.GenerateConsoleCtrlEvent(_CTRL_BREAK, pid))
    _kernel32.FreeConsole()
    return sent


_AF_INET = 2
_TCP_TABLE_OWNER_PID_LISTENER = 3
_ERROR_INSUFFICIENT_BUFFER = 122


class _TcpRow(ctypes.Structure):
    _fields_ = [
        ("state", wintypes.DWORD),
        ("local_address", ctypes.c_ubyte * 4),
        ("local_port", ctypes.c_ubyte * 4),
        ("remote_address", wintypes.DWORD),
        ("remote_port", wintypes.DWORD),
        ("pid", wintypes.DWORD),
    ]


def is_only_listener(pid: int, address: str, port: int) -> bool:
    """True when the process ``pid``, and no other, listens on this address and port."""

    size = wintypes.DWORD(0)
    table = ctypes.create_string_buffer(0)
    for _ in range(5):  # the table can grow between the two calls
        table = ctypes.create_string_buffer(size.value)
        result = _iphlpapi.GetExtendedTcpTable(
            table, ctypes.byref(size), False, _AF_INET, _TCP_TABLE_OWNER_PID_LISTENER, 0
        )
        if result != _ERROR_INSUFFICIENT_BUFFER:
            break
    else:
        return False
    if result != 0:
        return False
    count = wintypes.DWORD.from_buffer(table).value
    rows = (_TcpRow * count).from_buffer(table, ctypes.sizeof(wintypes.DWORD))
    wanted = tuple(int(part) for part in address.split("."))
    owners = {
        row.pid
        for row in rows
        if tuple(row.local_address) == wanted
        and row.local_port[0] * 256 + row.local_port[1] == port
    }
    return owners == {pid}


# -- paths ---------------------------------------------------------------------------------------
def short_path(path: Path) -> str | None:
    """The 8.3 form of an existing path, or None where the drive keeps none."""

    size = _kernel32.GetShortPathNameW(str(path), None, 0)
    if not size:
        return None
    buffer = ctypes.create_unicode_buffer(size)
    return buffer.value if _kernel32.GetShortPathNameW(str(path), buffer, size) else None


# -- windows -------------------------------------------------------------------------------------
_SW_RESTORE = 9
_WM_CLOSE = 0x10
_ANY_PROCESS = 0xFFFFFFFF


def visible_windows(pid: int) -> list[int]:
    found: list[int] = []

    def visit(window: int, _: int) -> bool:
        owner = wintypes.DWORD()
        _user32.GetWindowThreadProcessId(window, ctypes.byref(owner))
        if owner.value == pid and _user32.IsWindowVisible(window):
            found.append(window)
        return True

    _user32.EnumWindows(_WindowCallback(visit), 0)
    return found


def bring_to_front(window: int) -> None:
    if _user32.IsIconic(window):
        _user32.ShowWindow(window, _SW_RESTORE)
    _user32.SetForegroundWindow(window)


def close_window(window: int) -> None:
    _user32.PostMessageW(window, _WM_CLOSE, None, None)


def let_others_come_forward() -> None:
    """The copy the user just started may pass its right to the front to the copy that runs."""

    _user32.AllowSetForegroundWindow(_ANY_PROCESS)
