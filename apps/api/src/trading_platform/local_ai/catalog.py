"""The short list of local models the app offers. Only tags that exist in the Ollama registry.

Sizes are the registry's download sizes, checked on 2026-12-20. Nothing outside this list can be
downloaded through the app.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class CatalogModel:
    tag: str
    name: str
    download_gb: float
    summary: str


CATALOG: tuple[CatalogModel, ...] = (
    CatalogModel(
        "qwen3:1.7b", "Qwen 3 1.7B", 1.36, "Tiny and quick. Only for very weak computers."
    ),
    CatalogModel("qwen3:4b", "Qwen 3 4B", 2.5, "Light and fast. Fine for short answers."),
    CatalogModel("llama3.2:3b", "Llama 3.2 3B", 2.02, "Light alternative from another family."),
    CatalogModel(
        "qwen3:8b", "Qwen 3 8B", 5.23, "Good balance of speed and care for most computers."
    ),
    CatalogModel("gemma3:12b", "Gemma 3 12B", 8.16, "Careful writer, needs a stronger computer."),
    CatalogModel(
        "qwen3:14b", "Qwen 3 14B", 9.28, "Stronger reasoning, needs about 12 GB of graphics memory."
    ),
    CatalogModel(
        "qwen3:30b", "Qwen 3 30B", 18.56, "Large and still quick, for high-end computers."
    ),
    CatalogModel(
        "qwen3:32b", "Qwen 3 32B", 20.2, "Strongest on the list, needs a very strong computer."
    ),
)

BY_TAG: dict[str, CatalogModel] = {m.tag: m for m in CATALOG}
# The order a recommendation prefers when several models fit: one family, largest that fits.
DEFAULT_FAMILY_ORDER: tuple[str, ...] = (
    "qwen3:32b",
    "qwen3:30b",
    "qwen3:14b",
    "qwen3:8b",
    "qwen3:4b",
    "qwen3:1.7b",
)
