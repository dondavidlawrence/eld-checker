# ELD Checker

<!-- weekly-live-check -->
**Last checked:** 2026-12-30 19:44:22 UTC — Verified both live FMCSA lists (808 registered rows; 515 revoked rows). [Latest report](results/latest.json). [Actions run](https://github.com/dondavidlawrence/eld-checker/actions/runs/52826271097).
<!-- /weekly-live-check -->

The daily GitHub Actions health check reads both official FMCSA lists and runs a sample device lookup. It also publishes a [machine-readable data export](results/eld-list.json) for the portfolio lookup. This is a dated copy, not an on-demand live check or a certification. If either list cannot be verified, both the latest report and dataset are replaced with "Couldn't verify" and no device rows. The browser refuses data older than 36 hours and never falls back to the practice sample. Revocation-notice deadlines in the CLI still depend on the bundled notices file.

**[Open the ELD Checker](https://donalddlawrence.com/eld-checker-demo.html)** — Search the daily-verified FMCSA data or switch to a dated practice sample; verify current status on FMCSA’s official lists.

![ELD Checker screenshot: example identifier ABC281 in a dated, partial FMCSA list snapshot with notice deadline.](docs/live-demo-screenshot-2026-12-22.jpg)

*Historical practice-mode screenshot (Dec. 22); the daily-verified lookup is now available above.*

Type an ELD identifier, device name or model, and it tells you whether that electronic logging device is on FMCSA's **registered** list, its **revoked** list, or **neither**. When FMCSA's revocation notice gives a replace-by date for that exact device, it shows the date and how many days are left.

```
$ python -m eld_checker ABC281 --snapshot
ABC281
RESULT: REVOKED
ABC ELD (ABC281) is revoked. Matched on ELD ID.
SNAPSHOT from 2026-12-21, not a live check. It is a small sample of FMCSA's list for
demos and tests; run without --snapshot for a current answer.

Status   ELD ID  Device   Model  Company      Revoked on  Matched on
-------  ------  -------  -----  -----------  ----------  ----------
Revoked  ABC281  ABC ELD  ABCD   ABC ELD LLC  2026-12-15  ELD ID

ABC ELD (ABC281, model ABCD): FMCSA lists it as revoked on 2026-12-15. FMCSA's
2026-12-15 notice says to replace it before 2027-02-14 (55 days from today). Its notice
says drivers still using it on or after that date are in violation of 49 CFR 395.8(a)(1)
and are placed out of service.

Official list: https://eld.fmcsa.dot.gov/List
```

> The output above comes from the bundled snapshot (`--snapshot`), so it says so. Without `--snapshot`, the first lines say when the tool read FMCSA's live list instead.

## Why I built it

FMCSA revoked **121 ELDs on November 12, 2026** (replace before **January 12, 2027**) and **10 more on December 15, 2026** (replace before **February 14, 2027**). A carrier still running one of those devices after the deadline has no valid record of duty status, and its drivers can be put out of service at roadside.

Checking a device sounds simple, but FMCSA's lists have a trap: **the ELD identifier is not unique.** On December 21, 2026:

- `WLI001` appears on both the registered and revoked lists, under different device names and providers.
- `CZGS10` with model `ARN752` belongs to two different revoked devices from two different companies, revoked 15 months apart.
- FORZA ELD was in the November 12 revocation notice and was reinstated on November 18, so an old notice is not the same as today's list.

A quick search on the ID alone can give the wrong answer. This tool is built around that problem. I ran a motor carrier for seven years and now train new drivers, and I built this to help small carriers narrow down which official records to review.

## How it answers

| Result | What it means |
|---|---|
| **Registered** | One device matched, and it's on FMCSA's registered list. |
| **Revoked** | One device matched, and it's on the revoked list. The replace-by date is shown only if an FMCSA notice lists that exact device. |
| **Multiple matches** | More than one device matched. All of them are shown side by side, each with its own status, and you pick yours by model number (or by name and company when the model is shared too). It never picks one for you. |
| **Not found** | No match in the lists read for the check, or in the bundled sample in snapshot mode. |
| **Couldn't verify** | FMCSA's site couldn't be read. No answer is shown, not even an older one. |

Rules it follows:

1. **Exact ID matches come first**, then devices that match by name or model.
2. **Ambiguity is shown, not hidden.** Revoked rows are listed before registered ones so the riskier answer is seen first.
3. **A deadline needs a notice.** The replace-by date appears only when an FMCSA notice lists the same identifier and model, on the same date the list shows it was revoked. Otherwise it says no deadline is known.
4. **No stale answers.** Every result says when the data was read. If the live read fails, the answer is "Couldn't verify." The small bundled snapshot is used only when you ask for it with `--snapshot`, and every snapshot result is labeled as not current.

## Try it

Python 3.10 or later. No packages to install: it uses only the standard library.

```bash
python -m eld_checker ABC281                       # one device, checked live against FMCSA
python -m eld_checker WLI001                       # an ID several devices share
python -m eld_checker WLI001 --model PCP4G         # narrow to your model
python -m eld_checker CZGS10 --name "SUN ELD"      # narrow by name when the model is shared too
python -m eld_checker "TT ELD"                     # search by name
python -m eld_checker ABC281 --json                # JSON for other tools
python -m eld_checker --examples                   # the three examples below
python -m eld_checker serve                        # web page at http://localhost:8000
python -m eld_checker serve --snapshot             # same page with the offline sample
```

The web page has three one-click examples:

- **ABC281:** a device FMCSA revoked on December 15, 2026.
- **TT ELD:** a name that matches a registered device and a revoked one.
- **ZZZ999:** an identifier that isn't on either list.

Exit codes for scripts: `0` registered, `1` revoked or multiple matches, `3` not found, `4` couldn't verify.

## Data sources

| Source | Used for | Read |
|---|---|---|
| [Registered ELDs](https://eld.fmcsa.dot.gov/list/GetListOfELDs?listType=Registered) | Current registered devices | Live, on every check (the web page reuses a read for 15 minutes and shows its time) |
| [Revoked ELDs](https://eld.fmcsa.dot.gov/list/GetListOfELDs?listType=Revoked) | Revoked devices and revocation dates | Live, same as above |
| [ELD News and Events](https://eld.fmcsa.dot.gov/support/newsandevents) | Replace-by dates in FMCSA's revocation notices | Copied into `eld_checker/data/notices.json` on December 21, 2026 |

`notices.json` holds the two notices with a deadline still ahead as of December 21, 2026: November 12, 2026 (121 devices, replace before January 12, 2027) and December 15, 2026 (10 devices, replace before February 14, 2027). The device tables were copied from FMCSA's page and checked by count. When FMCSA posts a new notice, add it to that file.

`eld_checker/data/snapshot_2026-12-21.json` is a **small, partial** copy of both lists (10 registered and 12 revoked devices, including all 10 from December 15), copied by hand from FMCSA's site on December 21, 2026. It exists so the tests and the demo run offline. It is not the full list and it will go out of date.

## Tests

```bash
python -m unittest -v
```

The tests cover reading FMCSA's list pages, exact-ID-first ordering, shared IDs across both lists, a shared ID and model, name matches, model and name narrowing, notice deadlines (including a revocation on a different date and a reinstated device), duplicate rows, the "Couldn't verify" path, snapshot labels, exit codes, JSON, and HTML escaping on the web page. The parsing tests use HTML fixtures in `tests/fixtures/` shaped like FMCSA's pages, with rows copied from them.

## Limits

- **A screening aid, not legal advice.** Confirm on [FMCSA's ELD list](https://eld.fmcsa.dot.gov/List) before acting, and talk to your provider about replacements.
- **Matching depends on what you type.** Device names on FMCSA's list are written by each provider and are inconsistent. The ELD identifier plus the model number is the most reliable way to find your device.
- **Notices are copied, not read live.** New FMCSA notices need to be added to `notices.json`. A revoked device with no notice in that file shows no deadline rather than a guessed one.
- **FMCSA's page layout can change.** If the list pages change shape, the tool says "Couldn't verify" instead of giving a wrong answer, and the parser needs an update.

## Project layout

```
eld_checker/
  source.py     reads FMCSA's two list pages (or the bundled snapshot) and the notices file
  lookup.py     matching, disambiguation and notice deadlines
  report.py     text and JSON output
  web.py        one-page local web UI
  data/         notices.json and the dated snapshot
tests/          unit tests and HTML fixtures
```

## License

MIT. See [LICENSE](LICENSE).

### Project attribution and permissions

Project by Donald Lawrence. The [MIT license](LICENSE) remains unchanged, including its permissions to use, modify, redistribute and sell copies subject to the license notice requirement. Third-party data and materials have their own terms. The separate portfolio site and its branding are not automatically covered by this repository's license. See [portfolio ownership and permissions](https://donalddlawrence.com/permissions.html).
