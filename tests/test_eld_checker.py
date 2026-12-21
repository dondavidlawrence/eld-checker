import io
import unittest
from contextlib import redirect_stdout
from datetime import date
from pathlib import Path
from unittest import mock

from eld_checker import __main__ as cli
from eld_checker import report
from eld_checker.lookup import (
    COULDNT_VERIFY,
    MULTIPLE,
    NOT_FOUND,
    REGISTERED,
    REVOKED,
    check,
    couldnt_verify,
)
from eld_checker.source import (
    REGISTERED_URL,
    REVOKED_URL,
    Dataset,
    Record,
    SourceUnavailable,
    load_live,
    load_notices,
    load_snapshot,
    parse_list_html,
)
from eld_checker.web import render_page

FIXTURES = Path(__file__).parent / "fixtures"
TODAY = date(2026, 12, 21)


def snap():
    return load_snapshot()


class ParseTests(unittest.TestCase):
    def test_live_revocation_date_cell_keeps_notice_deadline(self):
        fixture = (FIXTURES / "revoked_sample.html").read_text()
        self.assertIn("12-15-2026", fixture)
        records = parse_list_html(fixture.replace("12-15-2026", "<span>1797361713</span> 12-15-2026"), "Revoked")
        data = Dataset(records, "2026-12-21T12:00:00Z", "live")
        result = check("ABC281", data, load_notices(), today=TODAY)
        self.assertEqual(result.matches[0].record.date, "2026-12-15")
        self.assertEqual(result.matches[0].deadline, "2027-02-14")

    def test_unknown_snapshot_does_not_imply_missing_from_live_lists(self):
        result = check("ZZZ999", snap(), load_notices(), today=TODAY)
        self.assertIn("bundled FMCSA sample", result.headline)
        self.assertIn("not a live status check", result.headline)

    def test_registered_page(self):
        records = parse_list_html((FIXTURES / "registered_sample.html").read_text(), "Registered")
        self.assertEqual(len(records), 3)
        first = records[0]
        self.assertEqual(first.name, '"DataTrack247 ELD"')
        self.assertEqual(first.eld_id, "WLI001")
        self.assertEqual(first.model, "DT247-BT-ELD")
        self.assertEqual(first.status, "Registered")
        self.assertIsNone(first.date)
        self.assertEqual(records[2].company, "Cartrack USA")  # whitespace collapsed

    def test_revoked_page_reads_status_and_date(self):
        records = parse_list_html((FIXTURES / "revoked_sample.html").read_text(), "Revoked")
        self.assertEqual([r.eld_id for r in records], ["ABC281", "WLI001", "ELDFLT"])
        self.assertEqual(records[0].date, "2026-12-15")
        self.assertEqual(records[2].status, "Self Revoked")
        self.assertTrue(records[2].revoked)
        self.assertEqual(records[2].software_version, "2116.210920 & up")

    def test_page_without_the_table_is_unavailable(self):
        with self.assertRaises(SourceUnavailable):
            parse_list_html("<html><body>Service Unavailable</body></html>", "Registered")

    def test_load_live_reads_both_pages(self):
        pages = {
            REGISTERED_URL: (FIXTURES / "registered_sample.html").read_text(),
            REVOKED_URL: (FIXTURES / "revoked_sample.html").read_text(),
        }
        ds = load_live(fetch=lambda url, timeout: pages[url])
        self.assertEqual(ds.mode, "live")
        self.assertEqual(ds.counts, {"registered": 3, "revoked": 3})

    def test_load_live_failure_raises_and_never_falls_back(self):
        def down(url, timeout):
            raise SourceUnavailable("Couldn't reach FMCSA's ELD list (timed out).")

        with self.assertRaises(SourceUnavailable):
            load_live(fetch=down)


class LookupTests(unittest.TestCase):
    def setUp(self):
        self.notices = load_notices()

    def run_check(self, q, **kw):
        return check(q, snap(), self.notices, today=TODAY, **kw)

    def test_revoked_device_gets_notice_deadline(self):
        r = self.run_check("ABC281")
        self.assertEqual(r.status, REVOKED)
        self.assertEqual(len(r.matches), 1)
        m = r.matches[0]
        self.assertEqual(m.deadline, "2027-02-14")
        self.assertEqual(m.days_left, 55)
        self.assertIn("2026-12-15 notice", m.note)

    def test_id_is_case_insensitive(self):
        self.assertEqual(self.run_check("abc281").status, REVOKED)

    def test_shared_id_across_lists_is_never_picked_silently(self):
        r = self.run_check("WLI001")
        self.assertEqual(r.status, MULTIPLE)
        self.assertEqual(r.id_match_count, 2)
        self.assertEqual([m.status for m in r.matches], [REVOKED, REGISTERED])  # revoked first
        self.assertIn("Some are registered and some are revoked", r.headline)
        self.assertIn("model number", r.headline)

    def test_model_narrows_to_one(self):
        r = self.run_check("WLI001", model="dt247-bt-eld")
        self.assertEqual(r.status, REGISTERED)
        self.assertEqual(r.matches[0].record.name, '"DataTrack247 ELD"')

    def test_same_id_and_model_needs_name(self):
        r = self.run_check("CZGS10")
        self.assertEqual(r.status, MULTIPLE)
        self.assertIn("All of them are revoked", r.headline)
        self.assertIn("device name and company", r.headline)
        one = self.run_check("CZGS10", name="SUN ELD")
        self.assertEqual(one.status, REVOKED)
        self.assertEqual(one.matches[0].deadline, "2027-02-14")

    def test_name_matching_several_devices_lists_ids_side_by_side(self):
        r = self.run_check("TT ELD")
        self.assertEqual(r.status, MULTIPLE)
        self.assertEqual(r.id_match_count, 0)
        self.assertEqual({m.record.eld_id for m in r.matches}, {"CZGS10", "TTELD5"})
        self.assertIn("Pick yours by ELD identifier", r.headline)

    def test_exact_id_matches_come_before_name_matches(self):
        ds = Dataset(
            records=[
                Record("GS0001 Helper", "X1", "1", "AAA111", "Co A", "Registered"),
                Record('"Prime8" ELD by Gorilla Safety', "GS0001", "5.12", "GS0001", "Gorilla", "Registered"),
            ],
            checked_at="2026-12-21T15:00:00+00:00",
            mode="live",
        )
        r = check("GS0001", ds, self.notices, today=TODAY)
        self.assertEqual(r.status, REGISTERED)
        self.assertEqual(r.matches[0].record.eld_id, "GS0001")
        self.assertEqual(r.matches[0].matched_on, "ELD ID")
        self.assertEqual(r.matches[1].matched_on, "device name")

    def test_unknown_id_is_not_found(self):
        r = self.run_check("ZZZ999")
        self.assertEqual(r.status, NOT_FOUND)
        self.assertEqual(r.matches, [])

    def test_revoked_without_a_notice_shows_no_deadline(self):
        r = self.run_check("CZGS10", name="TT ELD PT30")
        m = r.matches[0]
        self.assertEqual(m.record.date, "2025-09-04")
        self.assertIsNone(m.deadline)
        self.assertIn("none is shown", m.note)

    def test_deadline_needs_the_same_revocation_date(self):
        # Same ID and model as a Dec 15 notice device, but revoked on another day.
        ds = Dataset(
            records=[Record("ABC ELD", "ABCD", "2.21", "ABC281", "ABC ELD LLC", "Revoked", "2025-01-01")],
            checked_at="2026-12-21T15:00:00+00:00",
            mode="live",
        )
        self.assertIsNone(check("ABC281", ds, self.notices, today=TODAY).matches[0].deadline)

    def test_reinstated_device_is_registered_with_history_note(self):
        # FORZA ELD was in the Nov 12 notice and reinstated on Nov 18, 2026.
        ds = Dataset(
            records=[Record("FORZA ELD", "4ZALD", "1.0", "FRZ616", "10th Street LLC", "Registered")],
            checked_at="2026-12-21T15:00:00+00:00",
            mode="live",
        )
        r = check("FRZ616", ds, self.notices, today=TODAY)
        self.assertEqual(r.status, REGISTERED)
        self.assertIsNone(r.matches[0].deadline)
        self.assertIn("registered now", r.matches[0].note)

    def test_passed_deadline_is_said_plainly(self):
        r = check("ABC281", snap(), self.notices, today=date(2027, 3, 1))
        self.assertIn("that date has passed", r.matches[0].note)

    def test_duplicate_rows_are_merged(self):
        rec = Record("ELD Fleet", "R3002", "1", "RAV002", "Raven", "Revoked", "2026-11-12")
        ds = Dataset(records=[rec, Record(**rec.__dict__)], checked_at="2026-12-21T15:00:00+00:00", mode="live")
        r = check("RAV002", ds, self.notices, today=TODAY)
        self.assertEqual(r.status, REVOKED)
        self.assertEqual(r.matches[0].copies, 2)
        self.assertEqual(r.matches[0].deadline, "2027-01-12")


class DataTests(unittest.TestCase):
    def test_notices_are_complete(self):
        notices = {n["id"]: n for n in load_notices()}
        self.assertEqual(len(notices["2026-12-15"]["devices"]), 10)
        self.assertEqual(len(notices["2026-11-12"]["devices"]), 121)
        self.assertEqual(notices["2026-12-15"]["replace_before"], "2027-02-14")
        self.assertEqual(notices["2026-11-12"]["replace_before"], "2027-01-12")

    def test_snapshot_has_every_dec_15_device_as_revoked(self):
        dec = load_notices()[0]
        records = {(r.eld_id, r.model, r.name): r for r in snap().records if r.revoked}
        for d in dec["devices"]:
            r = records[(d["eld_id"], d["model"], d["name"])]
            self.assertEqual(r.date, "2026-12-15", d["name"])


class OutputTests(unittest.TestCase):
    def test_snapshot_is_labeled_not_current(self):
        r = check("ABC281", snap(), load_notices(), today=TODAY)
        text = report.to_text(r)
        self.assertIn("SNAPSHOT from 2026-12-21, not a live check", text)

    def test_live_result_shows_check_time(self):
        ds = Dataset(records=snap().records, checked_at="2026-12-21T15:02:09+00:00", mode="live")
        text = report.to_text(check("ABC281", ds, load_notices(), today=TODAY))
        self.assertIn("Checked live against FMCSA's ELD list at 2026-12-21 15:02:09 UTC", text)

    def test_couldnt_verify_shows_no_old_answer(self):
        with mock.patch.object(cli, "load_live", side_effect=SourceUnavailable("timed out")):
            out = io.StringIO()
            with redirect_stdout(out):
                code = cli.main(["ABC281"])
        self.assertEqual(code, 4)
        text = out.getvalue()
        self.assertIn("COULDN'T VERIFY", text)
        self.assertNotIn("Revoked", text)
        self.assertNotIn("2027-02-14", text)

    def test_exit_codes(self):
        cases = {"ABC281": 1, "WLI001": 1, "ZZZ999": 3, "GS0001": 0}
        for q, code in cases.items():
            with redirect_stdout(io.StringIO()):
                self.assertEqual(cli.main([q, "--snapshot"]), code, q)

    def test_json_output(self):
        out = io.StringIO()
        with redirect_stdout(out):
            cli.main(["WLI001", "--snapshot", "--json"])
        self.assertIn('"status": "Multiple matches"', out.getvalue())

    def test_web_page_escapes_input_and_has_examples(self):
        page = render_page("<script>x</script>", "", couldnt_verify("<script>x</script>", "down"), False)
        self.assertNotIn("<script>x", page)
        self.assertIn("&lt;script&gt;", page)
        self.assertIn("q=ABC281", page)
        self.assertIn("q=TT+ELD", page)
        self.assertIn("q=ZZZ999", page)
        self.assertNotIn("<table>", page)

    def test_web_rows_offer_a_pick_link(self):
        r = check("WLI001", snap(), load_notices(), today=TODAY)
        page = render_page("WLI001", "", r, True)
        self.assertIn("This one", page)
        self.assertIn("Demo mode", page)


if __name__ == "__main__":
    unittest.main()
