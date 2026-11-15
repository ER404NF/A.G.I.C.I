"""Generates ``docs/generated/instrument-sources.md`` from ``config/instrument_master.yaml``
(M3.27) so a future coding agent never has to rediscover source URLs from the research
document. Deterministic: the same config always renders the same text (a contract test
compares the committed file with this output)."""

from __future__ import annotations

from trading_platform.instruments.config import InstrumentMasterConfig

HEADER = (
    "Source",
    "Asset scope",
    "Official URL",
    "Auth",
    "Cost",
    "Refresh cadence",
    "Parser",
    "Rights/access note",
    "Last verified",
    "Last successful snapshot",
)
SNAPSHOT_CELL = "run `trading-platform instrument-master status`"


def _cell(value: str) -> str:
    return value.replace("|", "\\|").replace("\n", " ")


def render_sources_doc(config: InstrumentMasterConfig) -> str:
    rows: list[tuple[str, ...]] = []
    for source_id, source in config.sources.items():
        rows.append(
            (
                f"`{source_id}`",
                source.asset_scope,
                source.default_url,
                source.auth,
                source.cost,
                source.refresh_cadence,
                f"`{source.parser_id}`",
                source.rights_note,
                source.last_verified,
                SNAPSHOT_CELL,
            )
        )
    for source_id, manual in config.manual_sources.items():
        rows.append(
            (
                f"`{source_id}` (manual)",
                manual.asset_scope,
                manual.official_url,
                manual.auth,
                manual.cost,
                manual.refresh_cadence,
                f"`{manual.parser_id}`",
                manual.rights_note,
                manual.last_verified,
                SNAPSHOT_CELL,
            )
        )

    lines = [
        "# Instrument-master sources",
        "",
        "<!-- GENERATED from config/instrument_master.yaml by "
        "scripts/generate_instrument_sources.py. Do not edit by hand. -->",
        "",
        "Automated sources are fetched by `trading-platform instrument-master refresh`; manual "
        'sources are imported from a file a person saved. "Last verified" is when a person '
        "last checked the URL/format against the official documentation; `not verified` means "
        "nobody has, and none of these URLs was fetched while building the code.",
        "",
        "| " + " | ".join(HEADER) + " |",
        "|" + "|".join("---" for _ in HEADER) + "|",
    ]
    lines += ["| " + " | ".join(_cell(c) for c in row) + " |" for row in rows]

    lines += ["", "## Anomaly gates (project defaults, not external standards)", ""]
    gates = config.anomaly_gates
    lines += [
        f"- record count drop versus the last accepted snapshot: more than "
        f"{gates.max_record_count_drop:.0%} aborts reconciliation",
        f"- unparsable rows: more than {gates.max_unparsable_ratio:.0%} aborts reconciliation",
        "- an HTML/binary body, a missing header, all-corrupt symbols or an empty file also abort",
        "",
        "## Nasdaq `otherlisted` exchange code to MIC (project mapping; verify before extending)",
        "",
    ]
    for code, mic in sorted(config.nasdaq_trader.other_listed_exchange_to_mic.items()):
        lines.append(f"- `{code}` -> `{mic}`")
    lines += ["", "## Manual import commands", ""]
    for source_id, manual in config.manual_sources.items():
        lines.append(f"### `{source_id}`")
        lines += [f"- `{command}`" for command in manual.import_commands]
        lines.append("")
    return "\n".join(lines).rstrip("\n") + "\n"
