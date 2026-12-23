"""M1.32 Security boundary rules for future AI coding — "non-negotiable
project constraints." Several of the 12 rules have nothing to violate
yet (no frontend, no AI layer, no broker execution) and are correctly
out of scope here. This file makes the ones that ARE checkable today
into permanent, automated gates instead of one-off manual audits:

5.  No arbitrary shell execution from API request fields.
6.  No arbitrary Python execution from strategy definitions.
7.  All state-changing endpoints enforce authentication + authorization + CSRF.
11. Provider calls must go through M0 registry/adapters.

Source: spec/milestones/M01.md, M1.32.
"""

import ast
from pathlib import Path

from trading_platform.main import create_app

SRC_ROOT = Path(__file__).resolve().parents[2] / "src" / "trading_platform"

# Rule 5/6: a dangerous-execution primitive appearing anywhere in the
# backend source would mean request/strategy data could reach a shell
# or the Python interpreter directly.
_DANGEROUS_NAMES = {"eval", "exec", "compile", "__import__"}
_DANGEROUS_ATTR_PATHS = {
    ("os", "system"),
    ("os", "popen"),
    ("subprocess", "run"),
    ("subprocess", "Popen"),
    ("subprocess", "call"),
    ("subprocess", "check_call"),
    ("subprocess", "check_output"),
    ("pickle", "loads"),
    ("pickle", "load"),
}

# Rule 11: only these modules may talk HTTP directly to the outside
# world. Anything else in the backend must go through the M0 provider
# registry instead of importing an HTTP client itself.
# M4 adapters that own their own async client live beside the provider contracts; each is listed by
# exact path so a new one is a conscious decision. Alpaca's two (ADR-0081): the bars adapter and
# the calendar client (the Trading API host). Each sends the owner's key pair to ONE fixed https
# host named in its module, never a configurable or caller-supplied URL.
# M10: the AI provider is an adapter too. Its one module that talks HTTP (and the factory that types
# the client it is given) are listed by exact path; it talks only to the configured, https-validated
# AI_BASE_URL, with a credential that never leaves its own requests (ADR-0051).
# The local model client (local_ai/ollama.py) talks only to an Ollama server on THIS computer: its
# address is validated as plain http on a loopback host, so it can never reach another machine.
_ALLOWED_HTTP_CLIENT_IMPORTERS = {
    "local_ai/ollama.py",
    "data_sources",
    "core/http_client.py",
    "marketdata/providers/coinbase_exchange.py",
    "marketdata/providers/alpaca_rest.py",
    "marketdata/providers/alpaca_calendar.py",
    "marketdata/providers/alpaca_corporate_actions.py",
    "marketdata/providers/alpaca_assets.py",
    "assistant/providers/nvidia_nim.py",
    "assistant/providers/factory.py",
}

# Rule 7: state-changing routes reviewed and explicitly allow-listed
# here. Adding a new POST/PUT/PATCH/DELETE route anywhere in the app
# must also update this set — forcing a conscious decision about its
# auth/authz/CSRF story instead of it slipping in silently.
_REVIEWED_STATE_CHANGING_ROUTES: set[tuple[str, str]] = set()


def _iter_python_files():
    yield from SRC_ROOT.rglob("*.py")


def test_no_dangerous_execution_primitives_anywhere_in_the_backend() -> None:
    violations: list[str] = []
    for path in _iter_python_files():
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Name) and node.id in _DANGEROUS_NAMES:
                violations.append(f"{path}:{node.lineno}: bare name '{node.id}'")
            if (
                isinstance(node, ast.Attribute)
                and isinstance(node.value, ast.Name)
                and (node.value.id, node.attr) in _DANGEROUS_ATTR_PATHS
            ):
                violations.append(f"{path}:{node.lineno}: {node.value.id}.{node.attr}(...)")
    assert not violations, (
        "M1.32 rule 5/6 violation — dangerous execution primitive found:\n" + "\n".join(violations)
    )


def test_http_client_libraries_are_only_imported_by_provider_adapters() -> None:
    violations: list[str] = []
    for path in _iter_python_files():
        relative = path.relative_to(SRC_ROOT)
        if any(
            str(relative).replace("\\", "/").startswith(allowed)
            for allowed in _ALLOWED_HTTP_CLIENT_IMPORTERS
        ):
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names = {alias.name.split(".")[0] for alias in node.names}
            elif isinstance(node, ast.ImportFrom) and node.module:
                names = {node.module.split(".")[0]}
            else:
                continue
            if names & {"httpx", "requests"}:
                violations.append(f"{relative}:{node.lineno}")
    assert not violations, (
        "M1.32 rule 11 violation — feature code importing an HTTP client "
        "directly instead of going through the M0 provider registry:\n" + "\n".join(violations)
    )


def test_every_registered_route_is_get_or_explicitly_reviewed() -> None:
    import tempfile

    from trading_platform.core.config import Settings

    with tempfile.TemporaryDirectory() as tmp_dir:
        tmp_path = Path(tmp_dir)
        password_file = tmp_path / "postgres_password"
        password_file.write_text("x", encoding="utf-8")
        repo_root = Path(__file__).resolve().parents[4]
        settings = Settings(
            _env_file=None,
            postgres_password_file=password_file,
            data_root=tmp_path,
            data_source_config=repo_root / "config" / "data_sources.yaml",
            app_env="test",
        )
        app = create_app(settings)

    unreviewed: list[tuple[str, str]] = []
    for route in app.routes:
        methods = getattr(route, "methods", None) or set()
        path = getattr(route, "path", "")
        state_changing = methods & {"POST", "PUT", "PATCH", "DELETE"}
        for method in state_changing:
            if (method, path) not in _REVIEWED_STATE_CHANGING_ROUTES:
                unreviewed.append((method, path))

    assert not unreviewed, (
        "M1.32 rule 7 — a state-changing route was added without adding it "
        "to _REVIEWED_STATE_CHANGING_ROUTES (and confirming it enforces "
        f"auth + authorization + CSRF): {unreviewed}"
    )
