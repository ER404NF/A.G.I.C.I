"""Which models fit this computer, and how many chats, browsers and traders it can run at once.

The rules are deliberately simple and written down here so they can be tuned later:

* a model needs about 1.2 times its download size in memory (the model plus its working memory);
* with a graphics card the model should fit in the card's memory to run fast; Apple shared memory
  counts 60% of RAM; with no usable graphics memory it runs on the processor, slowly, and may use
  half of RAM;
* the limits below are starting values, not measurements.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from trading_platform.local_ai.catalog import CATALOG, DEFAULT_FAMILY_ORDER, CatalogModel
from trading_platform.local_ai.hardware import Hardware

OVERHEAD = 1.2
UNIFIED_SHARE = 0.6
CPU_ONLY_SHARE = 0.5

Fit = Literal["fast", "slow", "too_big", "no_disk"]


@dataclass(frozen=True, slots=True)
class Advice:
    model: CatalogModel
    fit: Fit
    recommended: bool
    reason: str


@dataclass(frozen=True, slots=True)
class Capacity:
    chats: int
    browsers: int
    traders: int
    basis: str


def fast_pool_gb(hw: Hardware) -> float | None:
    """Memory a model can use and still run at full speed, or ``None`` when there is none."""
    if hw.unified_memory and hw.ram_gb:
        return hw.ram_gb * UNIFIED_SHARE
    return hw.vram_gb


def slow_pool_gb(hw: Hardware) -> float | None:
    if hw.ram_gb is None:
        return None
    return hw.ram_gb * (UNIFIED_SHARE if hw.unified_memory else CPU_ONLY_SHARE)


def classify(model: CatalogModel, hw: Hardware) -> tuple[Fit, str]:
    need = model.download_gb * OVERHEAD
    if hw.disk_free_gb is not None and hw.disk_free_gb < model.download_gb * 1.1:
        return "no_disk", f"Needs {model.download_gb:.1f} GB of free disk space."
    fast = fast_pool_gb(hw)
    if fast is not None and need <= fast:
        return "fast", f"Fits in {fast:.0f} GB of fast memory."
    slow = slow_pool_gb(hw)
    if slow is not None and need <= slow:
        return "slow", "Fits, but runs on the processor and will be slow."
    return "too_big", "Too big for this computer."


def advise(hw: Hardware) -> list[Advice]:
    """Every catalog model with its fit; at most one is marked recommended (a fast one if any)."""
    fits = {m.tag: classify(m, hw) for m in CATALOG}
    pick = next((t for t in DEFAULT_FAMILY_ORDER if fits[t][0] == "fast"), None)
    if pick is None:
        pick = next((t for t in DEFAULT_FAMILY_ORDER if fits[t][0] == "slow"), None)
    return [Advice(m, fits[m.tag][0], m.tag == pick, fits[m.tag][1]) for m in CATALOG]


# (largest pool below this, chats, browsers, traders)
_TIERS: tuple[tuple[float, int, int, int], ...] = (
    (6, 2, 1, 1),
    (10, 3, 1, 2),
    (14, 5, 1, 3),
    (20, 8, 2, 4),
    (40, 12, 2, 6),
)
_TOP = (20, 3, 10)


def capacity(hw: Hardware) -> Capacity:
    pool = fast_pool_gb(hw)
    basis = "graphics memory" if pool is not None and not hw.unified_memory else "shared memory"
    if pool is None:
        pool = (hw.ram_gb or 0) * CPU_ONLY_SHARE
        basis = "processor memory (no graphics card found)"
    chats, browsers, traders = _TOP
    for limit, c, b, t in _TIERS:
        if pool < limit:
            chats, browsers, traders = c, b, t
            break
    if hw.ram_gb is not None:
        chats = max(1, min(chats, int(hw.ram_gb // 2)))
        browsers = max(1, min(browsers, int(hw.ram_gb // 8) or 1))
    return Capacity(chats=chats, browsers=browsers, traders=traders, basis=basis)
