"""Tests for offline HTML atlas export, backward Ahnentafel tracker, and FactGrid archive catalog entry."""

from __future__ import annotations

import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from open_genealogy.ahnentafel import build_ahnentafel_tracker, render_ahnentafel_markdown
from open_genealogy.archives import list_open_archives, query_open_archive
from open_genealogy.atlas import build_atlas_payload, export_atlas_html, render_atlas_html
from open_genealogy.cli import main as cli_main
from open_genealogy.gedcom import parse_gedcom

FIXTURES = Path(__file__).parent / "fixtures"

PEDIGREE_COLLAPSE_GED = """0 HEAD
1 GEDC
2 VERS 5.5.1
0 @I1@ INDI
1 NAME Casey /Rivera/
1 SEX F
1 BIRT
2 DATE 1995
2 PLAC Secret Living Town, TX
1 FAMC @F1@
0 @I2@ INDI
1 NAME Morgan /Rivera/
1 SEX M
1 BIRT
2 DATE 1900
1 DEAT
2 DATE 1970
1 SOUR @S1@
1 FAMC @F2@
1 FAMS @F1@
0 @I3@ INDI
1 NAME Taylor /Ellis/
1 SEX F
1 BIRT
2 DATE 1902
1 DEAT
2 DATE 1975
1 FAMC @F3@
1 FAMS @F1@
0 @I4@ INDI
1 NAME Jordan /Alder/
1 SEX M
1 BIRT
2 DATE 1870
2 PLAC Willow Creek </script><script>alert(1)</script>, OK
1 DEAT
2 DATE 1940
1 SOUR @S1@
1 FAMS @F2@
1 FAMS @F3@
0 @F1@ FAM
1 HUSB @I2@
1 WIFE @I3@
1 CHIL @I1@
0 @F2@ FAM
1 HUSB @I4@
1 CHIL @I2@
0 @F3@ FAM
1 HUSB @I4@
1 CHIL @I3@
0 @S1@ SOUR
1 TITL 1910 Example Census
0 TRLR
"""


class TestAhnentafelTracker(unittest.TestCase):
    def test_backward_ahnentafel_and_pedigree_collapse(self) -> None:
        tree = parse_gedcom(PEDIGREE_COLLAPSE_GED)
        tracker = build_ahnentafel_tracker(tree, "@I1@", max_generations=4, redact_living=True, reference_year=2026)

        self.assertEqual(tracker["root_xref"], "@I1@")
        self.assertEqual(tracker["known_slot_count"], 5)  # #1, #2, #3, #4, #6
        self.assertEqual(tracker["unique_ancestor_count"], 4)
        self.assertEqual(tracker["pedigree_collapse_count"], 1)
        self.assertEqual(tracker["pedigree_collapse"][0]["xref"], "@I4@")
        self.assertEqual(tracker["pedigree_collapse"][0]["first_ahnentafel"], 4)
        self.assertEqual(tracker["pedigree_collapse"][0]["ahnentafel"], 6)

        # Living root #1 must be redacted
        slot1 = next(s for s in tracker["slots"] if s["ahnentafel"] == 1)
        self.assertTrue(slot1["redacted"])
        self.assertEqual(slot1["name"], "Living")
        self.assertEqual(slot1["evidence_state"], "redacted")

        # Non-living with source is source_backed (never auto-verified)
        slot2 = next(s for s in tracker["slots"] if s["ahnentafel"] == 2)
        self.assertEqual(slot2["evidence_state"], "source_backed")
        slot3 = next(s for s in tracker["slots"] if s["ahnentafel"] == 3)
        self.assertEqual(slot3["evidence_state"], "proposed")

        # Brick walls sorted closest generation first and do not leak living name
        self.assertGreaterEqual(len(tracker["brick_walls"]), 1)
        md = render_ahnentafel_markdown(tracker)
        self.assertIn("Ahnentafel Backward Tracker", md)
        self.assertNotIn("Casey", md)
        self.assertNotIn("Secret Living Town", md)
        self.assertIn("pedigree collapse -> #4", md)

    def test_invalid_root_and_generation_rejected(self) -> None:
        tree = parse_gedcom(PEDIGREE_COLLAPSE_GED)
        with self.assertRaises(ValueError):
            build_ahnentafel_tracker(tree, "@NOPE@")
        with self.assertRaises(ValueError):
            build_ahnentafel_tracker(tree, "@I1@", max_generations=0)


class TestOfflineHtmlAtlas(unittest.TestCase):
    def test_atlas_redacts_living_blocks_xss_and_has_zero_external_urls(self) -> None:
        tree = parse_gedcom(PEDIGREE_COLLAPSE_GED)
        payload = build_atlas_payload(tree, root_xref="@I1@", redact_living=True, reference_year=2026, title="Test <Atlas>")
        html_out = render_atlas_html(payload)

        # Living PII never leaks into HTML
        self.assertNotIn("Casey", html_out)
        self.assertNotIn("Secret Living Town", html_out)
        # Script breakout is escaped
        self.assertNotIn("</script><script>alert(1)</script>", html_out)
        self.assertIn("\\u003c/script\\u003e", html_out)
        # Strict offline CSP & zero external CDN links
        self.assertIn("Content-Security-Policy", html_out)
        self.assertIn("default-src 'none'", html_out)
        self.assertNotIn("https://", html_out)
        self.assertNotIn("http://", html_out)
        # Title escaped
        self.assertIn("<title>Test &lt;Atlas&gt;</title>", html_out)

    def test_export_atlas_and_cli_commands(self) -> None:
        ged_file = FIXTURES / "synthetic_family_551.ged"
        with tempfile.TemporaryDirectory() as tmp:
            out_html = Path(tmp) / "atlas.html"
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = cli_main(["export-atlas", str(ged_file), "--output", str(out_html), "--reference-year", "2026"])
            self.assertEqual(rc, 0)
            res = json.loads(buf.getvalue())
            self.assertTrue(res["ok"])
            self.assertTrue(out_html.is_file())
            self.assertGreater(res["bytes_written"], 3000)

            buf2 = io.StringIO()
            with redirect_stdout(buf2):
                rc2 = cli_main(["ahnentafel", str(ged_file), "@I1@", "--format", "markdown", "--reference-year", "2026"])
            self.assertEqual(rc2, 0)
            self.assertIn("# Ahnentafel Backward Tracker", buf2.getvalue())

            # Direct Python API write also works
            out_html2 = Path(tmp) / "atlas2.html"
            res2 = export_atlas_html(parse_gedcom(ged_file.read_text(encoding="utf-8")), out_html2, reference_year=2026)
            self.assertTrue(res2["ok"])
            self.assertTrue(out_html2.is_file())


class TestFactGridCatalogEntry(unittest.TestCase):
    def test_factgrid_listed_and_manual_only(self) -> None:
        listing = list_open_archives(region="GLOBAL")
        by_id = {a["id"]: a for a in listing["archives"]}
        self.assertIn("factgrid_wikibase", by_id)
        fg = by_id["factgrid_wikibase"]
        self.assertEqual(fg["access_mode"], "web_search_url")
        self.assertFalse(fg["automation_allowed"])
        self.assertEqual(fg["automation_decision"], "manual-only")
        res = query_open_archive("factgrid_wikibase", {"q": "Gotha"}, allow_online=True)
        self.assertFalse(res["ok"])
        self.assertEqual(res["error"]["code"], "web_only_archive")

    def test_verified_free_directories_present_and_manual_only(self) -> None:
        listing = list_open_archives()
        by_id = {a["id"]: a for a in listing["archives"]}
        for aid in ("accessgenealogy", "ukbmd_uk", "linkpendium", "genealogy_trails"):
            self.assertIn(aid, by_id)
            entry = by_id[aid]
            self.assertEqual(entry["access_mode"], "web_search_url")
            self.assertFalse(entry["automation_allowed"])
            self.assertEqual(entry["automation_decision"], "manual-only")
            self.assertTrue(entry.get("gotchas"), f"{aid} should document verified gotchas")


class TestV020PolishAndCrossReviewFixes(unittest.TestCase):
    def test_atlas_reports_real_validation_errors_and_warnings(self) -> None:
        broken_ged = (
            "0 HEAD\n1 GEDC\n2 VERS 5.5.1\n"
            "0 @I1@ INDI\n1 NAME Broken /Person/\n1 SEX M\n"
            "1 BIRT\n2 DATE 1920\n1 DEAT\n2 DATE 1900\n"
            "1 FAMC @F_MISSING@\n"
            "0 TRLR\n"
        )
        payload = build_atlas_payload(parse_gedcom(broken_ged), reference_year=2026)
        self.assertGreater(payload["summary"]["validation_errors"], 0)
        self.assertGreater(len(payload["validation"]["errors"]), 0)

    def test_ahnentafel_blocks_two_node_cycle_and_respects_pedi_and_event_sources(self) -> None:
        cycle_ged = (
            "0 HEAD\n1 GEDC\n2 VERS 5.5.1\n"
            "0 @I1@ INDI\n1 NAME Alpha /Loop/\n1 BIRT\n2 DATE 1850\n1 DEAT\n2 DATE 1910\n1 FAMC @F1@\n"
            "0 @I2@ INDI\n1 NAME Beta /Loop/\n1 BIRT\n2 DATE 1825\n1 DEAT\n2 DATE 1890\n1 FAMC @F2@\n"
            "0 @F1@ FAM\n1 HUSB @I2@\n1 CHIL @I1@\n"
            "0 @F2@ FAM\n1 HUSB @I1@\n1 CHIL @I2@\n"
            "0 TRLR\n"
        )
        tracker = build_ahnentafel_tracker(parse_gedcom(cycle_ged), "@I1@", max_generations=10, reference_year=2026)
        self.assertTrue(tracker["cycle_detected"])
        self.assertEqual(tracker["known_slot_count"], 2)
        self.assertEqual(tracker["pedigree_collapse_count"], 0)
        slot2 = next(s for s in tracker["slots"] if s["ahnentafel"] == 2)
        self.assertIsNone(slot2["father_slot"])

        pedi_ged = (
            "0 HEAD\n1 GEDC\n2 VERS 5.5.1\n"
            "0 @I1@ INDI\n1 NAME Child /Test/\n1 BIRT\n2 DATE 1880\n2 SOUR @S1@\n1 DEAT\n2 DATE 1950\n"
            "1 FAMC @F_ADOPT@\n2 PEDI adopted\n"
            "1 FAMC @F_BIRTH@\n2 PEDI birth\n"
            "0 @I2@ INDI\n1 NAME Adoptive /Dad/\n1 BIRT\n2 DATE 1850\n1 DEAT\n2 DATE 1910\n"
            "0 @I3@ INDI\n1 NAME Birth /Dad/\n1 BIRT\n2 DATE 1852\n1 DEAT\n2 DATE 1912\n"
            "0 @F_ADOPT@ FAM\n1 HUSB @I2@\n1 CHIL @I1@\n"
            "0 @F_BIRTH@ FAM\n1 HUSB @I3@\n1 CHIL @I1@\n"
            "0 @S1@ SOUR\n1 TITL Birth Cert\n"
            "0 TRLR\n"
        )
        t2 = build_ahnentafel_tracker(parse_gedcom(pedi_ged), "@I1@", max_generations=3, reference_year=2026)
        by_ahn = {s["ahnentafel"]: s for s in t2["slots"]}
        self.assertEqual(by_ahn[2]["xref"], "@I3@")
        self.assertEqual(by_ahn[1]["source_count"], 1)
        self.assertEqual(by_ahn[1]["evidence_state"], "source_backed")

    def test_privacy_after_string_fails_closed(self) -> None:
        from open_genealogy.privacy import is_likely_living

        self.assertTrue(is_likely_living({"birth": "AFTER 1900"}, reference_year=2026))
        self.assertTrue(is_likely_living({"birth": "after 1890"}, reference_year=2026))

    def test_diff_trees_linear_on_same_surname_soundex(self) -> None:
        """All these people have the same Soundex codes. Twice as many may need twice the comparisons, not four times."""
        from unittest import mock

        from open_genealogy import gedcom

        def comparisons(people: int) -> int:
            records = [
                f"0 @I{i}@ INDI\n1 NAME Given{i} /Smith{i}/\n1 SEX M\n"
                f"1 BIRT\n2 DATE {1700 + (i % 150)}\n1 DEAT\n2 DATE {1760 + (i % 150)}\n"
                for i in range(1, people + 1)
            ]
            t_a, t_b = (
                parse_gedcom("0 HEAD\n1 GEDC\n2 VERS 5.5.1\n" + "".join(order) + "0 TRLR\n")
                for order in (records, reversed(records))
            )
            with mock.patch.object(gedcom, "_match_score", wraps=gedcom._match_score) as score:
                res = gedcom.diff_trees(t_a, t_b, reference_year=2026)
            self.assertEqual(res["summary"]["matched_count"], people)
            return score.call_count

        self.assertLess(comparisons(1500), 3 * comparisons(750))

    def test_pinned_https_closes_socket_on_tls_wrap_failure(self) -> None:
        import socket
        import urllib.request
        from unittest import mock

        from open_genealogy.archives import _make_pinned_https_handler

        fake_sock = mock.MagicMock()
        fake_ctx = mock.MagicMock()
        fake_ctx.wrap_socket.side_effect = OSError("TLS handshake failed")
        fake_info = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))]

        with (
            mock.patch("open_genealogy.archives.ssl.create_default_context", return_value=fake_ctx),
            mock.patch("open_genealogy.archives.socket.socket", return_value=fake_sock),
        ):
            handler = _make_pinned_https_handler({"www.loc.gov"}, resolver=lambda h, p: fake_info)
            req = urllib.request.Request("https://www.loc.gov/test")
            req.timeout = 5.0
            with self.assertRaises(OSError):
                handler.https_open(req)
        fake_sock.close.assert_called_once()


if __name__ == "__main__":
    unittest.main()
