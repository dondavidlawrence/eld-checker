"""Command line: python -m eld_checker QUERY [--model M] [--snapshot] [--json]

Also: python -m eld_checker serve [--port 8000] [--snapshot]
"""

from __future__ import annotations

import argparse
import sys

from . import report
from .lookup import COULDNT_VERIFY, REVOKED, MULTIPLE, check, couldnt_verify
from .source import SourceUnavailable, load_live, load_notices, load_snapshot

EXAMPLES = [
    ("ABC281", "a device FMCSA revoked on Dec 15, 2026"),
    ("TT ELD", "a name that matches more than one device"),
    ("ZZZ999", "an ID that isn't on either list"),
]


def run_check(query: str, model: str = "", snapshot: bool = False, name: str = ""):
    notices = load_notices()
    if snapshot:
        return check(query, load_snapshot(), notices, model=model, name=name)
    try:
        dataset = load_live()
    except SourceUnavailable as exc:
        return couldnt_verify(query, str(exc), model=model)
    return check(query, dataset, notices, model=model, name=name)


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if argv and argv[0] == "serve":
        from .web import serve

        p = argparse.ArgumentParser(prog="eld_checker serve")
        p.add_argument("--port", type=int, default=8000)
        p.add_argument("--snapshot", action="store_true", help="use the bundled sample instead of FMCSA's live list")
        a = p.parse_args(argv[1:])
        serve(port=a.port, snapshot=a.snapshot)
        return 0

    p = argparse.ArgumentParser(
        prog="eld_checker",
        description="Check an ELD against FMCSA's registered and revoked device lists.",
    )
    p.add_argument("query", nargs="?", help="ELD identifier (best), device name, or model number")
    p.add_argument("--model", default="", help="narrow the matches to one model number")
    p.add_argument("--name", default="", help="narrow the matches to one exact device name")
    p.add_argument("--snapshot", action="store_true", help="use the small bundled sample (offline demo, not current)")
    p.add_argument("--json", action="store_true", help="print the result as JSON")
    p.add_argument("--examples", action="store_true", help="run the three example checks")
    a = p.parse_args(argv)

    if a.examples:
        for q, why in EXAMPLES:
            print(f"### Example: {why}\n")
            print(report.to_text(run_check(q, snapshot=a.snapshot)))
            print()
        return 0
    if not a.query:
        p.print_help()
        return 2

    result = run_check(a.query, a.model, a.snapshot, a.name)
    print(report.to_json(result) if a.json else report.to_text(result))
    # Exit codes for scripts: 0 registered, 1 revoked or ambiguous, 3 not found, 4 couldn't verify.
    if result.status == COULDNT_VERIFY:
        return 4
    if result.status in (REVOKED, MULTIPLE):
        return 1
    if result.status == "Not found":
        return 3
    return 0


if __name__ == "__main__":
    sys.exit(main())
