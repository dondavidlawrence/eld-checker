"""Plain-text and JSON output for a lookup result."""

from __future__ import annotations

import json
import textwrap
from dataclasses import asdict

from .lookup import COULDNT_VERIFY, Result


def freshness(result: Result) -> str:
    if result.status == COULDNT_VERIFY or not result.checked_at:
        return "No data checked."
    stamp = result.checked_at.replace("T", " ").replace("+00:00", " UTC").replace("Z", " UTC")
    if result.mode == "snapshot":
        return (
            f"SNAPSHOT from {stamp[:10]}, not a live check. It is a small sample of "
            "FMCSA's list for demos and tests; run without --snapshot for a current answer."
        )
    return f"Checked live against FMCSA's ELD list at {stamp}."


def _wrap(text: str, first: str, rest: str | None = None) -> str:
    return textwrap.fill(text, width=88, initial_indent=first, subsequent_indent=first if rest is None else rest)


def to_text(result: Result) -> str:
    lines = [result.query + (f"  (model {result.model_filter})" if result.model_filter else "")]
    lines.append(f"RESULT: {result.status.upper()}")
    lines.append(_wrap(result.headline, ""))
    lines.append(_wrap(freshness(result), ""))

    if result.matches:
        lines.append("")
        rows = [("Status", "ELD ID", "Device", "Model", "Company", "Revoked on", "Matched on")]
        for m in result.matches:
            r = m.record
            name = r.name + (f" (listed {m.copies}x)" if m.copies > 1 else "")
            rows.append((m.status, r.eld_id, name, r.model, r.company, r.date or "", m.matched_on))
        widths = [min(max(len(row[i]) for row in rows), 34) for i in range(len(rows[0]))]
        for n, row in enumerate(rows):
            cells = [(c if len(c) <= widths[i] else c[: widths[i] - 1] + "…").ljust(widths[i]) for i, c in enumerate(row)]
            lines.append("  ".join(cells).rstrip())
            if n == 0:
                lines.append("  ".join("-" * w for w in widths))

        notes = [m for m in result.matches if m.note]
        if notes:
            lines.append("")
            for m in notes:
                lines.append(_wrap(f"{m.record.name} ({m.record.eld_id}, model {m.record.model}): {m.note}", ""))

    if result.guidance:
        lines.append("")
        for g in result.guidance:
            lines.append(_wrap(g, "- ", "  "))
    if result.source and result.status != COULDNT_VERIFY:
        lines.append("")
        lines.append(f"Official list: {result.source}")
    return "\n".join(lines)


def to_json(result: Result) -> str:
    data = asdict(result)
    for m, raw in zip(result.matches, data["matches"]):
        raw["status"] = m.status
    return json.dumps(data, indent=2)
