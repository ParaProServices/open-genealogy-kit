"""Additional edge-case tests covering privacy, GEDCOM edge syntax, GPS gaps, DNA bounds, archives, and CLI errors."""

from __future__ import annotations

import io
import json
import socket
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from open_genealogy import (
    analyze_shared_cm,
    build_archive_search_urls,
    check_xdna_inheritance,
    diff_trees,
    evaluate_gps,
    format_citation,
    is_likely_living,
    list_open_archives,
    parse_gedcom,
    parse_genealogy_date,
    query_open_archive,
    redact_tree,
    search_people,
    soundex,
    trace_lineage,
    validate_gedcom,
)
from open_genealogy.archives import _load_archive_catalog, _reset_rate_limits, _validate_target_url
from open_genealogy.cli import main as cli_main
from open_genealogy.dna import _load_shared_cm_dataset


class TestEdgeCases(unittest.TestCase):
    def test_bundled_catalogs_require_json_objects(self) -> None:
        for load in (_load_archive_catalog, _load_shared_cm_dataset):
            with self.subTest(load.__name__), patch("importlib.resources.files") as files:
                files.return_value.joinpath.return_value.read_text.return_value = "[]"
                with self.assertRaisesRegex(ValueError, "JSON object"):
                    load.__wrapped__()  # Bypass the cache without changing it for other tests.

    def test_privacy_edge_formats(self) -> None:
        self.assertTrue(is_likely_living("not-a-dict"))  # type: ignore[arg-type]  # Malformed records must stay hidden.
        with self.assertRaises(ValueError):
            is_likely_living({}, max_lifespan=-1)
        self.assertFalse(is_likely_living({"is_deceased": True}))
        self.assertFalse(is_likely_living({"death_year": 1950}))
        self.assertFalse(is_likely_living({"DEAT": "Y"}))
        self.assertTrue(is_likely_living({"DEAT": "N", "birth": {"date": "1990"}}, reference_year=2026))
        self.assertFalse(is_likely_living({"events": [{"tag": "CREM", "value": "Y"}]}))
        self.assertFalse(is_likely_living({"events": [{"tag": "BAPM", "date": "14 MAY 1880"}]}, reference_year=2026))
        self.assertFalse(is_likely_living({"christening": {"year": 1890}}, reference_year=2026))
        self.assertFalse(is_likely_living({"birth": 1850}, reference_year=2026))

        # Redact tree also redacts family marriage info when a spouse is living
        ged = (
            "0 HEAD\n1 GEDC\n2 VERS 5.5.1\n"
            "0 @I1@ INDI\n1 NAME Live /Spouse/\n1 BIRT\n2 DATE 1980\n1 FAMS @F1@\n"
            "0 @I2@ INDI\n1 NAME Dead /Spouse/\n1 BIRT\n2 DATE 1978\n1 DEAT\n2 DATE 2020\n1 FAMS @F1@\n"
            "0 @F1@ FAM\n1 HUSB @I1@\n1 WIFE @I2@\n1 MARR\n2 DATE 2005\n2 PLAC Secret Town\n0 TRLR\n"
        )
        red = redact_tree(parse_gedcom(ged), reference_year=2026)
        self.assertTrue(red["families"]["@F1@"]["redacted"])
        self.assertIsNone(red["families"]["@F1@"]["marriage"])

    def test_gedcom_calendars_orphans_and_edge_branches(self) -> None:
        fr = parse_genealogy_date("@#DFRENCH R@ 1794")
        self.assertEqual((fr["valid"], fr["calendar"]), (True, "french_republican"))
        heb = parse_genealogy_date("@#DHEBREW@ 5650")
        self.assertEqual((heb["valid"], heb["calendar"]), (True, "hebrew"))
        greg = parse_genealogy_date("@#DGREGORIAN@ 1850")
        self.assertEqual((greg["valid"], greg["calendar"]), (True, "gregorian"))
        est = parse_genealogy_date("EST 1830")
        self.assertEqual(est["qualifier"], "estimated")
        cal = parse_genealogy_date("CAL 1831")
        self.assertEqual(cal["qualifier"], "calculated")
        bc = parse_genealogy_date("44 BC")
        self.assertEqual((bc["valid"], bc["start_year"]), (True, -44))
        bad_dual = parse_genealogy_date("1731/35")
        self.assertFalse(bad_dual["valid"])

        self.assertEqual(soundex(""), "")
        self.assertEqual(soundex("Ashcraft"), "A261")

        with self.assertRaises(TypeError):
            parse_gedcom(123)  # type: ignore[arg-type]  # Exercise rejection of non-text input.

        weird = (
            "BAD LINE WITHOUT LEVEL\n"
            "1 ORPHAN_TAG value\n"
            "0 @N1@ NOTE Shared note\n1 CONT line two\n"
            "0 @O1@ OBJE\n1 FILE scan.jpg\n1 TITL Headstone\n"
            "0 @I1@ INDI\n1 NAME SingleName\n1 CHR\n2 DATE 1890\n1 CREM\n2 DATE 1950\n1 DEAT N\n"
            "1 RESI\n2 DATE 1920\n2 PLAC Harbor\n1 OBJE @O1@\n1 FAMC @F99@\n1 FAMS @F98@\n"
            "0 @I1@ INDI\n1 NAME SingleName\n1 CHR\n2 DATE 1890\n1 CREM\n2 DATE 1950\n1 FAMC @F99@\n1 FAMS @F98@\n"
            "0 @F1@ FAM\n1 HUSB @I999@\n1 WIFE @I998@\n1 DIV\n2 DATE 1930\n1 SOUR @S1@\n1 NOTE fam note\n"
            "0 @F1@ FAM\n1 HUSB @I999@\n1 WIFE @I998@\n"
            "0 TRLR\n"
        )
        t = parse_gedcom(weird)
        self.assertTrue(len(t.warnings) >= 3)
        self.assertIn("@N1@", t.notes)
        self.assertIn("@O1@", t.media)
        val = validate_gedcom(t)
        codes = {i["code"] for i in val["issues"]}
        self.assertIn("broken_famc_xref", codes)
        self.assertIn("broken_fams_xref", codes)
        self.assertIn("broken_spouse_xref", codes)

        # Trace error paths & invalid args
        self.assertFalse(trace_lineage(t, "@MISSING@")["ok"])
        self.assertFalse(trace_lineage(t, "@I1@", direction="sideways")["ok"])
        with self.assertRaises(ValueError):
            trace_lineage(t, "@I1@", max_generations=0)

        # Search empty query and invalid limit
        self.assertEqual(search_people(t, "")["total_matches"], 0)
        with self.assertRaises(ValueError):
            search_people(t, "SingleName", limit=0)

        # Diff with empty trees
        d = diff_trees(parse_gedcom("0 HEAD\n0 TRLR\n"), parse_gedcom("0 HEAD\n0 TRLR\n"))
        self.assertEqual(d["summary"]["matched_count"], 0)

    def test_gps_empty_and_partial(self) -> None:
        empty = evaluate_gps("", [], [])
        self.assertFalse(empty["gps_ready"])
        self.assertEqual(empty["score_pct"], 0)
        self.assertEqual(empty["subject"], "Unnamed subject")

        partial = evaluate_gps(
            "Partial case",
            [
                {
                    "claim_type": "birth",
                    "value": "1880",
                    "citation": "short",
                    "source_type": "bad",
                    "information_type": "bad",
                    "evidence_type": "bad",
                }
            ],
            [{"repository": "OnlyOne", "result": "positive"}],
        )
        self.assertFalse(partial["gps_ready"])
        self.assertGreater(len(partial["missing_requirements"]), 3)

    def test_dna_ibs_warning_and_type_errors(self) -> None:
        low = analyze_shared_cm(12.5)
        self.assertTrue(any("below 20 cM" in w for w in low["warnings"]))
        with self.assertRaises(TypeError):
            analyze_shared_cm("100")  # type: ignore[arg-type]  # Reject numeric strings.
        with self.assertRaises(TypeError):
            analyze_shared_cm(True)
        res_words = check_xdna_inheritance(["female", "male", "female"])
        self.assertTrue(res_words["possible"])

    def test_citation_type_error(self) -> None:
        with self.assertRaises(TypeError):
            format_citation("census", "not-a-dict")  # type: ignore[arg-type]  # Reject malformed fields.

    def test_archive_error_branches_and_category_filter(self) -> None:
        _reset_rate_limits()
        cat = list_open_archives(category="dawes_roll")
        self.assertGreaterEqual(cat["count"], 2)
        self.assertEqual(build_archive_search_urls("Alder", region="NO")["count"] >= 2, True)

        # Invalid timeout
        t_err = query_open_archive("loc_chronicling_america", {"q": "Alder"}, allow_online=True, timeout_s=0)
        self.assertEqual(t_err["error"]["code"], "invalid_timeout")

        # Missing query text
        q_err = query_open_archive("loc_chronicling_america", {}, allow_online=True)
        self.assertEqual(q_err["error"]["code"], "validation_or_policy_error")

        # DNS failure
        def bad_dns(h, p):
            raise OSError("NXDOMAIN")

        with self.assertRaises(ValueError):
            _validate_target_url("https://www.loc.gov/", {"www.loc.gov"}, resolver=bad_dns)

        # Empty DNS result
        with self.assertRaises(ValueError):
            _validate_target_url("https://www.loc.gov/", {"www.loc.gov"}, resolver=lambda h, p: [])

        # Invalid JSON body from fetcher
        def bad_json(url, timeout_s, allowed_hosts, resolver):
            return 200, b"not-json", url

        res = query_open_archive(
            "loc_chronicling_america",
            {"q": "Alder"},
            allow_online=True,
            _http_get=bad_json,
            _resolver=lambda h, p: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", p))],
        )
        self.assertFalse(res["ok"])
        self.assertEqual(res["error"]["code"], "fetch_failed")

    def test_cli_gps_and_error_return_code(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            ledger = Path(tmpdir) / "ledger.json"
            ledger.write_text(
                json.dumps(
                    {
                        "subject": "Test Subject",
                        "assertions": [],
                        "searches": [],
                    }
                ),
                encoding="utf-8",
            )
            out, err = io.StringIO(), io.StringIO()
            with redirect_stdout(out), redirect_stderr(err):
                rc = cli_main(["--json", "gps", str(ledger)])
            self.assertEqual(rc, 0)
            self.assertFalse(json.loads(out.getvalue())["gps_ready"])

            # Error path returns exit code 1 with JSON error on stderr
            out2, err2 = io.StringIO(), io.StringIO()
            with redirect_stdout(out2), redirect_stderr(err2):
                rc2 = cli_main(["--json", "dna", "-5"])
            self.assertEqual(rc2, 1)
            self.assertFalse(json.loads(err2.getvalue())["ok"])


if __name__ == "__main__":
    unittest.main()
