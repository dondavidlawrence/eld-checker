"""Load FMCSA's registered and revoked ELD lists, live or from a dated snapshot.

Live data comes from the two plain-table pages on FMCSA's ELD site:

    https://eld.fmcsa.dot.gov/list/GetListOfELDs?listType=Registered
    https://eld.fmcsa.dot.gov/list/GetListOfELDs?listType=Revoked

Both are ordinary HTML tables with one header row ("Device Name", "Model
Number", "Software Version", "ELD Identifier", "Company", ... and, on the
revoked list, "Status" and "Date"). Columns are matched by header name, so a
new or reordered column doesn't break the parser.

If either page can't be read, `load_live` raises `SourceUnavailable`. It never
falls back to the snapshot: an old answer must not be shown as a current one.
"""

from __future__ import annotations

import json
import re
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, timezone
from html.parser import HTMLParser
from importlib import resources

BASE = "https://eld.fmcsa.dot.gov/list/GetListOfELDs?listType="
REGISTERED_URL = BASE + "Registered"
REVOKED_URL = BASE + "Revoked"
LIST_PAGE = "https://eld.fmcsa.dot.gov/List"
SNAPSHOT_FILE = "snapshot_2026-12-21.json"
USER_AGENT = "eld-checker/0.1"

# Header text on FMCSA's pages -> field name used here.
COLUMNS = {
    "device name": "name",
    "model number": "model",
    "software version": "software_version",
    "eld identifier": "eld_id",
    "company": "company",
    "status": "status",
    "date": "date",
}


class SourceUnavailable(Exception):
    """FMCSA's list could not be read or didn't look like the expected table."""


@dataclass
class Record:
    name: str
    model: str
    software_version: str
    eld_id: str
    company: str
    status: str  # "Registered" or "Revoked" (FMCSA also uses "Self Revoked")
    date: str | None = None  # ISO date FMCSA lists with a revocation, if any

    @property
    def revoked(self) -> bool:
        return "revoked" in self.status.lower()


@dataclass
class Dataset:
    records: list[Record]
    checked_at: str  # ISO 8601, UTC
    mode: str  # "live" or "snapshot"
    source: str = LIST_PAGE
    note: str = ""
    counts: dict = field(default_factory=dict)


# --------------------------------------------------------------------------- #
# HTML table parsing


class _TableParser(HTMLParser):
    """Collect every table on a page as a list of rows of cell text."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.tables: list[list[list[str]]] = []
        self._depth = 0
        self._row: list[str] | None = None
        self._cell: list[str] | None = None

    def handle_starttag(self, tag, attrs):
        if tag == "table":
            self._depth += 1
            self.tables.append([])
        elif tag == "tr" and self._depth:
            self._row = []
        elif tag in ("td", "th") and self._row is not None:
            self._cell = []
        elif tag == "br" and self._cell is not None:
            self._cell.append(" ")

    def handle_endtag(self, tag):
        if tag in ("td", "th") and self._cell is not None and self._row is not None:
            self._row.append(_clean("".join(self._cell)))
            self._cell = None
        elif tag == "tr" and self._row is not None:
            if self._row and self.tables:
                self.tables[-1].append(self._row)
            self._row = None
        elif tag == "table" and self._depth:
            self._depth -= 1

    def handle_data(self, data):
        if self._cell is not None:
            self._cell.append(data)


def _clean(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def _iso_date(value: str | None) -> str | None:
    """FMCSA lists dates as MM-DD-YYYY. Return YYYY-MM-DD, or None if blank."""
    if not value:
        return None
    # FMCSA may place a numeric sort timestamp in the same cell as the date.
    # Use the displayed date, not the timestamp, to match the official notice.
    value = value.strip()
    prefixed = re.fullmatch(r"[0-9]{9,11}\s+([0-9]{2}-[0-9]{2}-[0-9]{4})", value)
    if prefixed:
        value = prefixed.group(1)
    for fmt in ("%m-%d-%Y", "%m/%d/%Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(value.strip(), fmt).date().isoformat()
        except ValueError:
            continue
    return None


def parse_list_html(html: str, default_status: str) -> list[Record]:
    """Turn one of FMCSA's list pages into records.

    `default_status` fills in the status where the page has no Status column
    (the registered list doesn't have one).
    """
    parser = _TableParser()
    parser.feed(html)
    for table in parser.tables:
        if not table:
            continue
        header = [h.lower() for h in table[0]]
        if "eld identifier" not in header or "device name" not in header:
            continue
        index = {COLUMNS[h]: i for i, h in enumerate(header) if h in COLUMNS}
        records = []
        for row in table[1:]:
            if len(row) < len(header):
                continue  # detail or spacer rows

            def get(key: str) -> str:
                i = index.get(key)
                return row[i] if i is not None else ""

            if not get("eld_id") and not get("name"):
                continue
            records.append(
                Record(
                    name=get("name"),
                    model=get("model"),
                    software_version=get("software_version"),
                    eld_id=get("eld_id"),
                    company=get("company"),
                    status=get("status") or default_status,
                    date=_iso_date(get("date")),
                )
            )
        if records:
            return records
    raise SourceUnavailable(
        "FMCSA's page didn't contain the expected ELD table. "
        "The site may be down or its layout may have changed."
    )


# --------------------------------------------------------------------------- #
# Loading


def _fetch(url: str, timeout: float) -> str:
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.read().decode("utf-8", errors="replace")
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise SourceUnavailable(f"Couldn't reach FMCSA's ELD list ({exc}).") from exc


def load_live(timeout: float = 60.0, fetch=_fetch) -> Dataset:
    """Read both lists from FMCSA now. Raises SourceUnavailable on any failure."""
    checked_at = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    registered = parse_list_html(fetch(REGISTERED_URL, timeout), "Registered")
    revoked = parse_list_html(fetch(REVOKED_URL, timeout), "Revoked")
    return Dataset(
        records=registered + revoked,
        checked_at=checked_at,
        mode="live",
        counts={"registered": len(registered), "revoked": len(revoked)},
    )


def load_snapshot() -> Dataset:
    """The small bundled sample. Labeled as a snapshot everywhere it is shown."""
    raw = json.loads(resources.files("eld_checker.data").joinpath(SNAPSHOT_FILE).read_text("utf-8"))
    records = [Record(**r) for r in raw["records"]]
    return Dataset(
        records=records,
        checked_at=raw["checked_at"],
        mode="snapshot",
        source=raw["source"],
        note=raw["about"],
        counts={
            "registered": sum(not r.revoked for r in records),
            "revoked": sum(r.revoked for r in records),
        },
    )


def load_notices() -> list[dict]:
    raw = json.loads(resources.files("eld_checker.data").joinpath("notices.json").read_text("utf-8"))
    return raw["notices"]
