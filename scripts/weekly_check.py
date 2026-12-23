"""Record a dated, fail-closed health check of both live FMCSA ELD lists."""
from __future__ import annotations

import argparse
import json
import os
import re
import traceback
from datetime import datetime, timezone
from pathlib import Path

RESULT_PATH = Path("results/latest.json")
DATASET_PATH = Path("results/eld-list.json")
README_PATH = Path("README.md")
MARKER = "<!-- weekly-live-check -->"
END_MARKER = "<!-- /weekly-live-check -->"
QUERY = "ABC281"


def utc_now():
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def collect(preflight_failed=False):
    result = {
        "attempted_at": utc_now(),
        "status": "Couldn't verify",
        "data_checked_at": None,
        "counts": None,
        "example_lookup": None,
        "records": [],
        "note": "This is a point-in-time check, not a compliance certification.",
        "source": "https://eld.fmcsa.dot.gov/List",
        "run_url": None,
    }
    repo = os.getenv("GITHUB_REPOSITORY", "")
    run_id = os.getenv("GITHUB_RUN_ID", "")
    if re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repo) and run_id.isdigit():
        result["run_url"] = f"https://github.com/{repo}/actions/runs/{run_id}"
    if preflight_failed:
        result["failure"] = "Package setup or tests did not pass."
        return result
    try:
        from eld_checker.lookup import check, COULDNT_VERIFY
        from eld_checker.source import load_live, load_notices, SourceUnavailable

        # No snapshot fallback; both official sources must be read successfully.
        dataset = load_live(timeout=25)
        counts = {key: dataset.counts.get(key, 0) for key in ("registered", "revoked")}
        if dataset.mode != "live" or any(n <= 0 for n in counts.values()):
            raise SourceUnavailable("Both lists must contain parsed records.")
        # Export only the public fields needed for lookup, never contact details.
        rows = []
        for record in dataset.records:
            raw_status = record.status.strip()
            if record.revoked:
                status = "Revoked"
            elif raw_status.casefold() == "registered":
                status = "Registered"
            else:
                raise SourceUnavailable("Unexpected ELD list status.")
            rows.append({"id": record.eld_id, "name": record.name,
                         "model": record.model, "company": record.company,
                         "status": status, "listed_status": raw_status,
                         "date": record.date})
        if any(sum(r["status"] == key.title() for r in rows) != n
               for key, n in counts.items()):
            raise SourceUnavailable("Parsed status counts do not agree with list counts.")
        lookup = check(QUERY, dataset, load_notices())
        if lookup.mode != "live" or lookup.status == COULDNT_VERIFY:
            raise SourceUnavailable("Example lookup could not be verified.")
        result.update(
            status="Verified",
            data_checked_at=dataset.checked_at,
            counts=counts,
            records=rows,
            example_lookup={"query": QUERY, "status": lookup.status,
                            "matches": len(lookup.matches)},
        )
    except Exception as exc:
        # Never retain previous counts or device results after a failed attempt.
        # Log diagnostic details in Actions, but keep the public result concise.
        traceback.print_exc()
        result["failure"] = f"Live check could not complete ({type(exc).__name__})."
    return result


def publish(result, readme=README_PATH, output=RESULT_PATH, dataset_output=DATASET_PATH):
    timestamp = result["attempted_at"].replace("T", " ").replace("+00:00", " UTC")
    if result["status"] == "Verified":
        counts = result["counts"]
        line = (f"**Last checked:** {timestamp} — Verified both live FMCSA lists "
                f"({counts['registered']:,} registered rows; {counts['revoked']:,} revoked rows).")
    else:
        line = f"**Last checked:** {timestamp} — Couldn't verify; no current result."
    line += " [Latest report](results/latest.json)."
    if result["run_url"]:
        line += f" [Actions run]({result['run_url']})."
    body = readme.read_text(encoding="utf-8")
    pattern = re.escape(MARKER) + r"\n.*?\n" + re.escape(END_MARKER)
    if len(re.findall(pattern, body, flags=re.S)) != 1:
        raise ValueError("Expected exactly one weekly check marker in README.")
    body = re.sub(pattern, lambda _: f"{MARKER}\n{line}\n{END_MARKER}", body, flags=re.S)
    output.parent.mkdir(parents=True, exist_ok=True)
    report = {k: v for k, v in result.items() if k != "records"}
    output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    dataset_output.parent.mkdir(parents=True, exist_ok=True)
    export = {k: result[k] for k in ("attempted_at", "status", "data_checked_at", "counts", "source", "records")}
    export["schema_version"] = 1
    # Failure publishes an empty dataset; never reuse a successful prior export.
    dataset_output.write_text(json.dumps(export, separators=(",", ":")) + "\n", encoding="utf-8")
    readme.write_text(body, encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--preflight-failed", action="store_true")
    args = parser.parse_args()
    result = collect(args.preflight_failed)
    publish(result)
    print(json.dumps({k: v for k, v in result.items() if k != "records"}, indent=2))
    # The workflow commits this report even if the check returned 1.
    return 0 if result["status"] == "Verified" else 1


if __name__ == "__main__":
    raise SystemExit(main())
