"""Match a device ID, name or model against FMCSA's ELD lists.

Rules the lookup follows:

1. Exact ELD identifier matches come first. FMCSA's identifiers are not
   unique: several devices can share one, and the same identifier can sit on
   the registered list for one device and the revoked list for another.
2. When more than one device matches, every match is returned side by side
   and the result says so. The lookup never picks one for the user.
3. A replacement deadline is shown only when an FMCSA revocation notice lists
   that exact device (same identifier and model) on the same date it was
   revoked.
4. If FMCSA's list can't be read, the answer is "Couldn't verify". An older
   copy of the list is never shown as a current answer.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date

from .source import Dataset, Record

REGISTERED = "Registered"
REVOKED = "Revoked"
NOT_FOUND = "Not found"
COULDNT_VERIFY = "Couldn't verify"
MULTIPLE = "Multiple matches"


@dataclass
class Match:
    record: Record
    matched_on: str  # "ELD ID", "device name" or "model number"
    copies: int = 1  # FMCSA sometimes lists the same device twice
    deadline: str | None = None  # ISO date to replace the device by
    days_left: int | None = None
    notice: dict | None = None
    note: str = ""

    @property
    def status(self) -> str:
        return REVOKED if self.record.revoked else REGISTERED


@dataclass
class Result:
    query: str
    status: str
    headline: str
    matches: list[Match] = field(default_factory=list)
    id_match_count: int = 0
    model_filter: str = ""
    checked_at: str | None = None
    mode: str | None = None  # "live" or "snapshot"
    source: str | None = None
    guidance: list[str] = field(default_factory=list)


def _norm_id(text: str) -> str:
    return re.sub(r"\s+", "", text).upper()


def _norm_text(text: str) -> str:
    """Lowercase, drop quotes and punctuation, collapse spaces."""
    text = re.sub(r"[^0-9a-z]+", " ", text.casefold())
    return re.sub(r"\s+", " ", text).strip()


def _norm_model(text: str) -> str:
    return re.sub(r"[^0-9a-z]+", "", text.casefold())


def _key(r: Record) -> tuple:
    return (r.name, r.model, r.eld_id, r.status, r.date)


def _find_notice(record: Record, notices: list[dict]) -> dict | None:
    """The notice that lists this exact device, revoked on the notice's date."""
    rid, rmodel = _norm_id(record.eld_id), _norm_model(record.model)
    for notice in notices:
        if record.revoked and record.date != notice["date"]:
            continue
        for d in notice["devices"]:
            if _norm_id(d["eld_id"]) == rid and _norm_model(d["model"]) == rmodel:
                return notice
    return None


def _annotate(match: Match, notices: list[dict], today: date) -> None:
    r = match.record
    notice = _find_notice(r, notices)
    if r.revoked:
        when = f"FMCSA lists it as revoked on {r.date}." if r.date else "FMCSA lists it as revoked."
        if notice:
            deadline = date.fromisoformat(notice["replace_before"])
            match.deadline = notice["replace_before"]
            match.days_left = (deadline - today).days
            match.notice = notice
            if match.days_left > 0:
                timing = f"{match.days_left} days from today"
            else:
                timing = "that date has passed"
            match.note = (
                f"{when} FMCSA's {notice['date']} notice says to replace it before "
                f"{notice['replace_before']} ({timing}). Its notice says drivers still using it "
                "on or after that date are in violation of 49 CFR 395.8(a)(1) and are placed "
                "out of service."
            )
        else:
            match.note = (
                f"{when} None of the FMCSA notices this tool carries gives a replacement "
                "deadline for this device, so none is shown."
            )
    elif notice:
        # Listed in an old revocation notice but on the registered list now,
        # e.g. a device FMCSA later reinstated.
        match.notice = notice
        match.note = (
            f"FMCSA's {notice['date']} notice listed this device as revoked. "
            "The list checked here shows it as registered now."
        )


def _dedupe(matches: list[Match]) -> list[Match]:
    seen: dict[tuple, Match] = {}
    for m in matches:
        k = _key(m.record)
        if k in seen:
            seen[k].copies += 1
        else:
            seen[k] = m
    return list(seen.values())


def check(
    query: str,
    dataset: Dataset,
    notices: list[dict],
    model: str = "",
    today: date | None = None,
    name: str = "",
) -> Result:
    """Look a device up.

    `model` narrows the matches to one model number, and `name` to one exact
    device name, for the case where several devices share an identifier.
    """
    today = today or date.today()
    query = (query or "").strip()
    base = dict(
        query=query,
        model_filter=model.strip(),
        checked_at=dataset.checked_at,
        mode=dataset.mode,
        source=dataset.source,
    )
    if not query:
        return Result(status=NOT_FOUND, headline="Enter an ELD identifier, device name or model.", **base)

    qid, qtext, qmodel = _norm_id(query), _norm_text(query), _norm_model(query)
    id_hits, other_hits = [], []
    for r in dataset.records:
        if _norm_id(r.eld_id) == qid:
            id_hits.append(Match(r, "ELD ID"))
        elif len(qtext) >= 3 and qtext in _norm_text(r.name):
            other_hits.append(Match(r, "device name"))
        elif qmodel and _norm_model(r.model) == qmodel:
            other_hits.append(Match(r, "model number"))

    if model.strip():
        want = _norm_model(model)
        id_hits = [m for m in id_hits if _norm_model(m.record.model) == want]
        other_hits = [m for m in other_hits if _norm_model(m.record.model) == want]
    if name.strip():
        want_name = _norm_text(name)
        id_hits = [m for m in id_hits if _norm_text(m.record.name) == want_name]
        other_hits = [m for m in other_hits if _norm_text(m.record.name) == want_name]

    id_hits, other_hits = _dedupe(id_hits), _dedupe(other_hits)
    # Revoked first within each group, then by name, so the riskier answer is seen first.
    order = lambda m: (not m.record.revoked, m.record.name.casefold())
    id_hits.sort(key=order)
    other_hits.sort(key=order)
    matches = id_hits + other_hits
    for m in matches:
        _annotate(m, notices, today)

    result = Result(status=NOT_FOUND, headline="", matches=matches, id_match_count=len(id_hits), **base)
    primary = id_hits or other_hits
    label = ", ".join(x for x in (f"model {model.strip()}" if model.strip() else "", f"name {name.strip()}" if name.strip() else "") if x)

    if not primary:
        result.status = NOT_FOUND
        scope = (
            "the bundled FMCSA sample; this is not a live status check"
            if dataset.mode == "snapshot" else "the FMCSA lists read for this check"
        )
        result.headline = f"{query}{' / ' + label if label else ''} was not found in {scope}."
        result.guidance = [
            "Check the spelling, or search by device name. The ELD identifier is the short "
            "code FMCSA lists for each device; the provider can confirm yours.",
            "Under 49 CFR 395.22(a), a carrier may only use an ELD that is on FMCSA's registered list.",
        ]
        return result

    if len(primary) == 1:
        m = primary[0]
        result.status = m.status
        how = "ELD ID" if id_hits else m.matched_on
        result.headline = f"{m.record.name} ({m.record.eld_id}) is {m.status.lower()}. Matched on {how}."
        if other_hits and id_hits:
            result.guidance.append(
                f"{len(other_hits)} other device(s) matched by name or model. They are listed after the ID match."
            )
        return result

    statuses = {m.status for m in primary}
    result.status = MULTIPLE
    if statuses == {REVOKED}:
        tail = "All of them are revoked."
    elif statuses == {REGISTERED}:
        tail = "All of them are registered."
    else:
        tail = "Some are registered and some are revoked."
    models_differ = len({_norm_model(m.record.model) for m in primary}) == len(primary)
    pick_by = "model number" if models_differ else "device name and company"
    if id_hits:
        result.headline = f"{len(primary)} devices use this ELD identifier. {tail} Pick yours by {pick_by}."
        result.guidance = [
            "FMCSA's ELD identifiers are not unique, so the identifier alone doesn't tell these "
            f"devices apart. Compare the {pick_by} with your device or its user manual.",
        ]
    else:
        result.headline = f"{len(primary)} devices match this name or model. {tail} Pick yours by ELD identifier."
        result.guidance = [
            "These are different devices. Find your device's ELD identifier (the provider can "
            "confirm it) and check that instead.",
        ]
    result.guidance.append("Run the check again with --model or --name (or pick a row on the web page) to narrow it to one device.")
    return result


def couldnt_verify(query: str, reason: str, model: str = "") -> Result:
    return Result(
        query=query.strip(),
        model_filter=model.strip(),
        status=COULDNT_VERIFY,
        headline="Couldn't verify: FMCSA's ELD list couldn't be read just now, so no answer is shown.",
        guidance=[
            reason,
            "Try again in a few minutes, or search the list by hand at https://eld.fmcsa.dot.gov/List.",
        ],
    )
