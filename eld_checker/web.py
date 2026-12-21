"""A one-page web view: python -m eld_checker serve, then open http://localhost:8000

Standard library only. FMCSA's site doesn't allow browser pages on other
sites to read it directly, so the lookup runs here, on the server side.
"""

from __future__ import annotations

import html
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlencode, urlparse

from . import report
from .__main__ import EXAMPLES
from .lookup import COULDNT_VERIFY, MULTIPLE, NOT_FOUND, REVOKED, check, couldnt_verify
from .source import SourceUnavailable, load_live, load_notices, load_snapshot

CACHE_SECONDS = 15 * 60  # reuse a live read for 15 minutes, with its check time shown


class _Data:
    def __init__(self, snapshot: bool):
        self.snapshot = snapshot
        self.notices = load_notices()
        self._lock = threading.Lock()
        self._dataset = load_snapshot() if snapshot else None
        self._loaded = 0.0

    def get(self):
        if self.snapshot:
            return self._dataset
        with self._lock:
            if self._dataset is None or time.time() - self._loaded > CACHE_SECONDS:
                self._dataset = None  # never fall back to an expired copy
                self._dataset = load_live()
                self._loaded = time.time()
            return self._dataset


COLORS = {REVOKED: "#b42318", "Registered": "#067647", MULTIPLE: "#b54708", NOT_FOUND: "#475467", COULDNT_VERIFY: "#475467"}

PAGE = """<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>ELD Checker</title>
<style>
body{{font-family:system-ui,-apple-system,Segoe UI,Roboto,sans-serif;max-width:960px;margin:2rem auto;padding:0 1rem;color:#101828}}
h1{{font-size:1.6rem;margin-bottom:.2rem}} .sub{{color:#475467;margin-top:0}}
form{{display:flex;gap:.5rem;flex-wrap:wrap;margin:1rem 0}} input{{padding:.55rem;font-size:1rem;border:1px solid #98a2b3;border-radius:6px}}
input[name=q]{{flex:2;min-width:220px}} input[name=model]{{flex:1;min-width:140px}}
button{{padding:.55rem 1rem;font-size:1rem;border:0;border-radius:6px;background:#1d2939;color:#fff;cursor:pointer}}
.ex a{{display:inline-block;margin:.2rem .4rem .2rem 0;padding:.35rem .7rem;border:1px solid #d0d5dd;border-radius:999px;text-decoration:none;color:#1d2939;font-size:.9rem}}
.badge{{display:inline-block;padding:.25rem .6rem;border-radius:6px;color:#fff;font-weight:600}}
.fresh{{color:#475467;font-size:.9rem}} .snap{{background:#fffaeb;border:1px solid #fedf89;padding:.5rem .75rem;border-radius:6px}}
table{{border-collapse:collapse;width:100%;margin:1rem 0;font-size:.92rem}} th,td{{text-align:left;padding:.45rem;border-bottom:1px solid #eaecf0;vertical-align:top}}
th{{background:#f9fafb}} td.st{{font-weight:600}} .note{{color:#344054;font-size:.9rem}} footer{{margin-top:2rem;color:#667085;font-size:.85rem}}
</style></head><body>
<h1>ELD Checker</h1>
<p class="sub">Is this electronic logging device on FMCSA's registered list, or has it been revoked?</p>
{banner}
<form method="get" action="/">
<input name="q" value="{q}" placeholder="ELD identifier (best), device name or model" aria-label="ELD identifier, device name or model" autofocus>
<input name="model" value="{model}" placeholder="Model number (optional)" aria-label="Model number">
<button type="submit">Check</button>
</form>
<div class="ex">Try: {examples}</div>
{result}
<footer>Data: FMCSA's <a href="https://eld.fmcsa.dot.gov/List">registered and revoked ELD lists</a> and
<a href="https://eld.fmcsa.dot.gov/support/newsandevents">revocation notices</a>. A screening aid, not legal advice:
confirm on FMCSA's site before acting.</footer>
</body></html>"""


def _e(text) -> str:
    return html.escape(str(text or ""), quote=True)


def render_result(result) -> str:
    color = COLORS.get(result.status, "#475467")
    parts = [
        f'<p><span class="badge" style="background:{color}">{_e(result.status)}</span> {_e(result.headline)}</p>',
        f'<p class="fresh">{_e(report.freshness(result))}</p>',
    ]
    if result.matches:
        rows = []
        for m in result.matches:
            r = m.record
            pick = ""
            if len(result.matches) > 1:
                link = "/?" + urlencode({"q": r.eld_id, "model": r.model, "name": r.name})
                pick = f'<a href="{_e(link)}">This one</a>'
            copies = f" (listed {m.copies}x)" if m.copies > 1 else ""
            deadline = _e(m.deadline) if m.deadline else ""
            rows.append(
                f'<tr><td class="st" style="color:{COLORS[m.status]}">{_e(m.status)}</td><td>{_e(r.eld_id)}</td>'
                f"<td>{_e(r.name)}{_e(copies)}</td><td>{_e(r.model)}</td><td>{_e(r.software_version)}</td>"
                f"<td>{_e(r.company)}</td><td>{_e(r.date)}</td><td>{deadline}</td><td>{_e(m.matched_on)}</td><td>{pick}</td></tr>"
            )
        parts.append(
            "<table><tr><th>Status</th><th>ELD ID</th><th>Device</th><th>Model</th><th>Software</th>"
            "<th>Company</th><th>Revoked on</th><th>Replace by</th><th>Matched on</th><th></th></tr>"
            + "".join(rows)
            + "</table>"
        )
        for m in result.matches:
            if m.note:
                parts.append(f'<p class="note"><b>{_e(m.record.name)} ({_e(m.record.eld_id)}):</b> {_e(m.note)}</p>')
    for g in result.guidance:
        parts.append(f'<p class="note">{_e(g)}</p>')
    return "\n".join(parts)


def render_page(q: str, model: str, result, snapshot: bool) -> str:
    banner = (
        '<p class="snap">Demo mode: answers come from a small sample of FMCSA\'s list saved on '
        "2026-12-21, not a live check.</p>"
        if snapshot
        else ""
    )
    examples = " ".join(
        f'<a href="/?{_e(urlencode({"q": ex}))}" title="{_e(why)}">{_e(ex)}</a>' for ex, why in EXAMPLES
    )
    return PAGE.format(
        banner=banner,
        q=_e(q),
        model=_e(model),
        examples=examples,
        result=render_result(result) if result else "",
    )


def make_handler(data: _Data):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            url = urlparse(self.path)
            if url.path != "/":
                self.send_error(404)
                return
            params = parse_qs(url.query)
            q = params.get("q", [""])[0][:100]
            model = params.get("model", [""])[0][:60]
            name = params.get("name", [""])[0][:120]
            result = None
            if q.strip():
                try:
                    result = check(q, data.get(), data.notices, model=model, name=name)
                except SourceUnavailable as exc:
                    result = couldnt_verify(q, str(exc), model=model)
            body = render_page(q, model, result, data.snapshot).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    return Handler


def serve(port: int = 8000, snapshot: bool = False) -> None:
    data = _Data(snapshot)
    server = ThreadingHTTPServer(("127.0.0.1", port), make_handler(data))
    mode = "demo snapshot" if snapshot else "live FMCSA data"
    print(f"ELD Checker on http://localhost:{port} ({mode}). Ctrl+C to stop.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
