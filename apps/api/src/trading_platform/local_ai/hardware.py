"""Read this computer's memory, graphics memory, processor and free disk, without new packages.

No program is started and no shell is used: memory comes from the operating system, a graphics
card's memory from NVIDIA's own library (NVML) when it is installed. Every probe is a plain
function passed in, so tests never touch the real machine. A value that cannot be read is
``None`` and the report says so; it is never guessed.
"""

from __future__ import annotations

import ctypes
import os
import platform
import shutil
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path

GIB = 1024**3


@dataclass(frozen=True, slots=True)
class Hardware:
    ram_gb: float | None
    cpu_name: str | None
    cpu_cores: int | None
    gpu_name: str | None
    vram_gb: float | None  # a separate graphics card's own memory; None when there is none
    unified_memory: bool  # graphics and processor share one pool (Apple silicon)
    disk_free_gb: float | None
    models_dir: str


def _windows_ram_bytes() -> int | None:
    class _Status(ctypes.Structure):
        _fields_ = [  # noqa: RUF012 - ctypes layout
            ("dwLength", ctypes.c_ulong),
            ("dwMemoryLoad", ctypes.c_ulong),
            ("ullTotalPhys", ctypes.c_ulonglong),
            ("ullAvailPhys", ctypes.c_ulonglong),
            ("ullTotalPageFile", ctypes.c_ulonglong),
            ("ullAvailPageFile", ctypes.c_ulonglong),
            ("ullTotalVirtual", ctypes.c_ulonglong),
            ("ullAvailVirtual", ctypes.c_ulonglong),
            ("sullAvailExtendedVirtual", ctypes.c_ulonglong),
        ]

    status = _Status()
    status.dwLength = ctypes.sizeof(_Status)
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):  # type: ignore[attr-defined,unused-ignore]
        return None
    return int(status.ullTotalPhys)


def read_ram_bytes(system: str) -> int | None:
    """Installed memory in bytes, or ``None`` when the system will not say."""
    if system == "Windows":
        return _windows_ram_bytes()
    try:
        return int(os.sysconf("SC_PAGE_SIZE")) * int(os.sysconf("SC_PHYS_PAGES"))  # type: ignore[attr-defined,unused-ignore]
    except (AttributeError, OSError, ValueError):
        return None


class _NvmlMemory(ctypes.Structure):
    _fields_ = [  # noqa: RUF012 - ctypes layout
        ("total", ctypes.c_ulonglong),
        ("free", ctypes.c_ulonglong),
        ("used", ctypes.c_ulonglong),
    ]


def _load_nvml(system: str) -> ctypes.CDLL | None:
    names = {"Windows": ["nvml.dll"], "Linux": ["libnvidia-ml.so.1"]}.get(system, [])
    for name in names:
        try:
            return ctypes.CDLL(name)
        except OSError:
            continue
    return None


def read_nvidia_gpu(system: str) -> tuple[str, float] | None:
    """The NVIDIA card with the most memory as ``(name, GB)``, or ``None`` when there is none."""
    lib = _load_nvml(system)
    if lib is None:
        return None
    try:
        if lib.nvmlInit_v2() != 0:
            return None
        try:
            count = ctypes.c_uint(0)
            if lib.nvmlDeviceGetCount_v2(ctypes.byref(count)) != 0:
                return None
            best: tuple[str, float] | None = None
            for index in range(count.value):
                handle = ctypes.c_void_p()
                if lib.nvmlDeviceGetHandleByIndex_v2(index, ctypes.byref(handle)) != 0:
                    continue
                name = ctypes.create_string_buffer(96)
                memory = _NvmlMemory()
                if lib.nvmlDeviceGetName(handle, name, 96) != 0:
                    continue
                if lib.nvmlDeviceGetMemoryInfo(handle, ctypes.byref(memory)) != 0:
                    continue
                size = memory.total / GIB
                if best is None or size > best[1]:
                    best = (name.value.decode("utf-8", "replace"), size)
            return best
        finally:
            lib.nvmlShutdown()
    except (AttributeError, OSError):
        return None


def models_directory(env: Mapping[str, str]) -> Path:
    """Where Ollama keeps its models (its own variable, else its default folder)."""
    custom = env.get("OLLAMA_MODELS", "").strip()
    return Path(custom) if custom else Path.home() / ".ollama" / "models"


def _free_bytes(path: Path) -> int | None:
    probe = path
    while not probe.exists() and probe != probe.parent:
        probe = probe.parent
    try:
        return shutil.disk_usage(probe).free
    except OSError:
        return None


def detect_hardware(
    *,
    env: Mapping[str, str] | None = None,
    system: str | None = None,
    machine: str | None = None,
    gpu: Callable[[str], tuple[str, float] | None] = read_nvidia_gpu,
    ram_bytes: Callable[[], int | None] | None = None,
    free_bytes: Callable[[Path], int | None] = _free_bytes,
    cpu_count: Callable[[], int | None] = os.cpu_count,
    cpu_name: Callable[[], str | None] = lambda: platform.processor() or None,
) -> Hardware:
    env = os.environ if env is None else env
    system = system or platform.system()
    machine = (machine or platform.machine()).lower()

    ram = (ram_bytes or (lambda: read_ram_bytes(system)))()
    unified = system == "Darwin" and machine in {"arm64", "aarch64"}
    gpu_name: str | None = None
    vram_gb: float | None = None
    if unified:
        gpu_name = "Apple silicon (shared memory)"
    else:
        card = gpu(system)
        if card is not None:
            gpu_name, vram_gb = card[0], round(card[1], 1)

    models_dir = models_directory(env)
    free = free_bytes(models_dir)
    return Hardware(
        ram_gb=round(ram / GIB, 1) if ram else None,
        cpu_name=cpu_name(),
        cpu_cores=cpu_count(),
        gpu_name=gpu_name,
        vram_gb=vram_gb,
        unified_memory=unified,
        disk_free_gb=round(free / GIB, 1) if free is not None else None,
        models_dir=str(models_dir),
    )


__all__ = ["Hardware", "detect_hardware", "read_nvidia_gpu", "read_ram_bytes"]
