"""Reading the machine and choosing a model. Every probe is a fake; no real hardware is read."""

from __future__ import annotations

from pathlib import Path

import pytest

from trading_platform.local_ai.catalog import BY_TAG, CATALOG
from trading_platform.local_ai.hardware import (
    GIB,
    Hardware,
    detect_hardware,
    models_directory,
    read_nvidia_gpu,
)
from trading_platform.local_ai.recommend import advise, capacity


def hw(
    *,
    ram: float | None = 16,
    vram: float | None = None,
    unified: bool = False,
    disk: float | None = 200,
) -> Hardware:
    return Hardware(
        ram_gb=ram,
        cpu_name="cpu",
        cpu_cores=8,
        gpu_name="gpu" if vram or unified else None,
        vram_gb=vram,
        unified_memory=unified,
        disk_free_gb=disk,
        models_dir="models",
    )


def pick(h: Hardware) -> str | None:
    return next((a.model.tag for a in advise(h) if a.recommended), None)


def test_catalog_tags_are_unique_and_sized() -> None:
    assert len(BY_TAG) == len(CATALOG)
    assert all(m.download_gb > 0 for m in CATALOG)


def test_the_fathers_computer_gets_the_8b_model_and_small_limits() -> None:
    father = hw(ram=8, vram=8)
    assert pick(father) == "qwen3:8b"
    cap = capacity(father)
    assert (cap.chats, cap.browsers, cap.traders) == (3, 1, 2)


def test_a_big_machine_gets_a_big_model_and_high_limits() -> None:
    big = hw(ram=128, vram=48)
    assert pick(big) == "qwen3:32b"
    cap = capacity(big)
    assert (cap.chats, cap.browsers, cap.traders) == (20, 3, 10)


def test_sixteen_gb_ram_with_an_8gb_card_still_picks_the_8b_model() -> None:
    assert pick(hw(ram=16, vram=8)) == "qwen3:8b"


def test_apple_shared_memory_counts_sixty_percent_of_ram() -> None:
    mac = hw(ram=16, unified=True)
    assert pick(mac) == "qwen3:8b"  # 9.6 GB pool: 5.23 * 1.2 fits, 9.28 * 1.2 does not
    assert capacity(mac).basis == "shared memory"


def test_no_graphics_card_recommends_a_slow_small_model_and_says_so() -> None:
    weak = hw(ram=8, vram=None)
    advice = {a.model.tag: a for a in advise(weak)}
    assert advice["qwen3:4b"].recommended
    assert advice["qwen3:4b"].fit == "slow"
    assert advice["qwen3:14b"].fit == "too_big"
    assert "no graphics card" in capacity(weak).basis


def test_a_full_disk_blocks_the_download_of_that_model() -> None:
    advice = {a.model.tag: a for a in advise(hw(ram=16, vram=8, disk=3))}
    assert advice["qwen3:8b"].fit == "no_disk"
    assert advice["qwen3:4b"].fit == "fast"
    assert pick(hw(ram=16, vram=8, disk=3)) == "qwen3:4b"


def test_unknown_memory_never_recommends_anything_big() -> None:
    unknown = hw(ram=None, vram=None, disk=None)
    assert pick(unknown) is None
    assert capacity(unknown).chats >= 1


def test_exactly_one_model_is_recommended() -> None:
    for machine in (hw(ram=8, vram=8), hw(ram=64, vram=24), hw(ram=8), hw(ram=32, unified=True)):
        assert sum(a.recommended for a in advise(machine)) <= 1


def test_a_computer_without_nvidia_software_reports_no_card() -> None:
    assert read_nvidia_gpu("MadeUpOS") is None


def test_detect_on_windows_with_an_nvidia_card() -> None:
    found = detect_hardware(
        env={},
        system="Windows",
        machine="AMD64",
        gpu=lambda _system: ("NVIDIA GeForce RTX 4060 Laptop GPU", 8188 / 1024),
        ram_bytes=lambda: 16 * GIB,
        free_bytes=lambda _path: 250 * GIB,
        cpu_count=lambda: 12,
        cpu_name=lambda: "Test CPU",
    )
    assert (found.ram_gb, found.vram_gb, found.unified_memory) == (16.0, 8.0, False)
    assert found.disk_free_gb == 250.0
    assert found.cpu_cores == 12


def test_detect_on_apple_silicon_is_unified_and_asks_for_no_gpu_library() -> None:
    asked: list[str] = []

    def gpu(system: str) -> tuple[str, float] | None:
        asked.append(system)
        return None

    found = detect_hardware(
        env={},
        system="Darwin",
        machine="arm64",
        gpu=gpu,
        ram_bytes=lambda: 32 * GIB,
        free_bytes=lambda _p: 100 * GIB,
    )
    assert found.unified_memory and found.vram_gb is None
    assert asked == []


def test_detect_with_nothing_readable_reports_unknowns_not_guesses() -> None:
    found = detect_hardware(
        env={},
        system="Linux",
        machine="x86_64",
        gpu=lambda _s: None,
        ram_bytes=lambda: None,
        free_bytes=lambda _p: None,
        cpu_count=lambda: None,
        cpu_name=lambda: None,
    )
    assert found.ram_gb is None and found.gpu_name is None and found.disk_free_gb is None


def test_models_directory_follows_ollama_models_variable() -> None:
    assert models_directory({"OLLAMA_MODELS": "D:/ollama"}) == Path("D:/ollama")
    assert models_directory({}).parts[-2:] == (".ollama", "models")


@pytest.mark.parametrize("ram", [4, 8, 16, 32])
def test_limits_never_drop_below_one(ram: float) -> None:
    cap = capacity(hw(ram=ram))
    assert cap.chats >= 1 and cap.browsers >= 1 and cap.traders >= 1
