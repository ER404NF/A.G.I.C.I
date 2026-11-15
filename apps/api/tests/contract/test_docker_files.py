"""
M1.24 container files: static checks that need no Docker.

Docker is not installed on the development host, so `docker compose config` / `up --build` cannot
run here (OWNER-ACTIONS 4). These tests pin what can be checked from the files alone, so the first
real run is not the first time anyone reads them: the stack is the one M1.24 lists, every port is
published on loopback only, startup waits for PostgreSQL's health, every reference resolves, base
images are pinned, the final stage does not run as root, no secret or local state can enter an
image, and the dependency install keeps the extra that M1.35 needs.
"""

from __future__ import annotations

import re
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[4]
COMPOSE = REPO_ROOT / "compose.yaml"
API_DOCKERFILE = REPO_ROOT / "apps" / "api" / "Dockerfile"
WEB_DOCKERFILE = REPO_ROOT / "apps" / "web" / "Dockerfile"
DOCKERIGNORE = REPO_ROOT / ".dockerignore"


def _compose() -> dict:  # type: ignore[type-arg]
    return yaml.safe_load(COMPOSE.read_text(encoding="utf-8"))  # type: ignore[no-any-return]


def _lines(path: Path) -> list[str]:
    return [
        line.strip()
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.strip().startswith("#")
    ]


def test_the_stack_is_the_one_m1_24_lists() -> None:
    services = _compose()["services"]
    assert set(services) == {"postgres", "migrate", "api", "worker", "web"}
    assert services["web"]["profiles"] == ["web"]  # optional, as M1.24 says
    for name in ("postgres", "migrate", "api", "worker"):
        assert "profiles" not in services[name], name


def test_every_published_port_is_bound_to_loopback_only() -> None:
    published = []
    for name, service in _compose()["services"].items():
        for port in service.get("ports", []):
            published.append((name, port))
            assert str(port).startswith("127.0.0.1:"), (name, port)
    assert {n for n, _ in published} == {"postgres", "api", "web"}


def test_ports_follow_m1_24_2() -> None:
    services = _compose()["services"]
    assert services["web"]["ports"] == ["127.0.0.1:5173:5173"]
    assert services["api"]["ports"] == ["127.0.0.1:8000:8000"]
    assert services["postgres"]["ports"] == ["127.0.0.1:5432:5432"]


def test_startup_waits_for_postgres_health_and_for_the_migrations() -> None:
    services = _compose()["services"]
    for name in ("migrate", "api", "worker"):
        assert services[name]["depends_on"]["postgres"]["condition"] == "service_healthy", name
    for name in ("api", "worker"):
        assert services[name]["depends_on"]["migrate"]["condition"] == (
            "service_completed_successfully"
        ), name
    assert services["web"]["depends_on"]["api"]["condition"] == "service_healthy"
    assert "healthcheck" in services["postgres"]


def test_every_reference_resolves() -> None:
    doc = _compose()
    services = doc["services"]
    for name, service in services.items():
        for dependency in service.get("depends_on", {}):
            assert dependency in services, (name, dependency)
        for secret in service.get("secrets", []):
            assert secret in doc["secrets"], (name, secret)
        for mount in service.get("volumes", []):
            source = str(mount).split(":", 1)[0]
            assert source in doc["volumes"], (name, mount)
    for secret in doc["secrets"].values():
        assert (REPO_ROOT / secret["file"]).parent.is_dir()


def test_the_database_password_is_a_secret_file_never_a_value() -> None:
    text = COMPOSE.read_text(encoding="utf-8")
    assert not re.search(r"^\s*POSTGRES_PASSWORD:", text, re.MULTILINE)
    environment = _compose()["x-api-environment"]
    assert environment["POSTGRES_PASSWORD_FILE"] == "/run/secrets/postgres_password"
    assert environment["POSTGRES_HOST"] == "postgres"


def test_the_application_containers_drop_privileges() -> None:
    services = _compose()["services"]
    for name in ("migrate", "api", "worker"):
        assert services[name]["cap_drop"] == ["ALL"], name
        assert "no-new-privileges:true" in services[name]["security_opt"], name
        assert not services[name].get("privileged"), name


def test_data_volumes_are_named_so_down_does_not_delete_them() -> None:
    volumes = _compose()["volumes"]
    assert volumes["postgres_data"]["name"] == "trading_platform_postgres_data"
    assert "app_data" in volumes


def _from_lines(path: Path) -> list[str]:
    return [line for line in _lines(path) if line.upper().startswith("FROM ")]


def test_every_base_image_is_pinned_to_a_tag() -> None:
    for path in (API_DOCKERFILE, WEB_DOCKERFILE):
        for line in _from_lines(path):
            image = line.split()[1]
            if image in {"build", "runtime", "uv"}:  # a later stage named by an earlier FROM
                continue
            assert ":" in image, (path.name, line)
            assert not image.endswith((":latest", ":stable")), (path.name, line)


def test_a_pulled_image_in_compose_is_pinned_to_a_tag_too() -> None:
    pulled = {
        name: service["image"]
        for name, service in _compose()["services"].items()
        if "build" not in service
    }
    assert pulled == {"postgres": "postgres:18"}  # M1.24.1 names PostgreSQL 18
    for name, image in pulled.items():
        assert ":" in image and not image.endswith((":latest", ":stable")), (name, image)


def test_the_final_stage_of_each_image_is_not_root() -> None:
    for path in (API_DOCKERFILE, WEB_DOCKERFILE):
        user_lines = [line for line in _lines(path) if line.upper().startswith("USER ")]
        assert user_lines, path.name
        assert user_lines[-1].split()[1] not in {"root", "0"}, path.name


def test_no_image_copies_the_whole_context_or_a_secret() -> None:
    forbidden = re.compile(r"COPY\s+(--\S+\s+)*(\.|\./)\s+\S+|secrets|\.env(?!\.example)")
    for path in (API_DOCKERFILE, WEB_DOCKERFILE):
        for line in _lines(path):
            if line.upper().startswith("COPY "):
                assert not forbidden.search(line), (path.name, line)


def test_the_api_image_installs_exactly_the_locked_dependencies_with_the_analytics_extra() -> None:
    syncs = [line for line in _lines(API_DOCKERFILE) if "uv sync" in line]
    assert syncs
    for line in syncs:
        assert "--frozen" in line, line
        assert "--no-default-groups" in line, line  # neither `dev` nor `parity`
        assert "--extra analytics-foundation" in line, line


def test_the_web_image_installs_from_the_lock_file_with_the_pinned_package_manager() -> None:
    text = WEB_DOCKERFILE.read_text(encoding="utf-8")
    assert "--frozen-lockfile" in text
    package = (REPO_ROOT / "package.json").read_text(encoding="utf-8")
    version = re.search(r'"packageManager":\s*"pnpm@([^"]+)"', package)
    assert version is not None
    assert f"pnpm@{version.group(1)}" in text


def test_the_build_context_excludes_secrets_local_state_and_dependency_folders() -> None:
    ignored = set(_lines(DOCKERIGNORE))
    for entry in (".git", ".env", "secrets", "data", "**/node_modules", "**/.venv"):
        assert entry in ignored, entry
    assert "!.env.example" in ignored


def test_the_api_container_command_matches_the_cli() -> None:
    # the last CMD line is the container command; an earlier one belongs to the HEALTHCHECK
    # instruction
    commands = [line for line in _lines(API_DOCKERFILE) if line.startswith("CMD ")]
    assert commands[-1] == 'CMD ["trading-platform", "api", "--host", "0.0.0.0", "--port", "8000"]'
    worker = _compose()["services"]["worker"]["command"]
    assert worker == ["trading-platform", "worker"]


def test_the_healthcheck_asks_the_liveness_route_the_api_serves() -> None:
    text = API_DOCKERFILE.read_text(encoding="utf-8")
    assert "HEALTHCHECK" in text
    assert "http://127.0.0.1:8000/health/live" in text
