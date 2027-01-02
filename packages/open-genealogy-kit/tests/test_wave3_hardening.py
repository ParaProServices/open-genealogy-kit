"""Wave 3 adversarial hardening regression tests (C1-C3, H1-H4, M1-M8, L1)."""

from __future__ import annotations

import json
import math
import time
import unittest
from unittest.mock import patch

from open_genealogy.archives import (
    _extract_records,
    _validate_target_url,
    query_open_archive,
)
from open_genealogy.citations import format_citation
from open_genealogy.cli import main as cli_main
from open_genealogy.dna import analyze_shared_cm, check_xdna_inheritance
from open_genealogy.gedcom import (
    diff_trees,
    parse_gedcom,
    parse_genealogy_date,
    search_people,
    trace_lineage,
    validate_gedcom,
)
from open_genealogy.gps import evaluate_gps
from open_genealogy.privacy import is_likely_living, redact_person, redact_tree


class TestWave3CoreHardening(unittest.TestCase):
    # --- C1: ReDoS fix on date range parsing ---
    def test_c1_date_range_no_redos(self) -> None:
        # Overlong input rejected in O(1)
        adversarial = "FROM " + (" " * 10000) + "1850"
        t0 = time.perf_counter()
        parsed_long = parse_genealogy_date(adversarial)
        self.assertLess((time.perf_counter() - t0) * 1000.0, 200.0)
        self.assertFalse(parsed_long["valid"])
        # Within MAX_DATE_LEN with heavy whitespace still parses O(N) without ReDoS
        padded = "FROM " + (" " * 120) + "1850"
        t1 = time.perf_counter()
        parsed = parse_genealogy_date(padded)
        self.assertLess((time.perf_counter() - t1) * 1000.0, 200.0)
        self.assertTrue(parsed["valid"])
        self.assertEqual(parsed["start_year"], 1850)

    # --- C2: trace_lineage bounded + cycle_detected ---
    def test_c2_trace_lineage_self_cycle_bounded(self) -> None:
        ged = "\n".join(
            [
                "0 HEAD",
                "1 GEDC",
                "2 VERS 5.5.1",
                "0 @I1@ INDI",
                "1 NAME Cycle /Person/",
                "1 BIRT",
                "2 DATE 1850",
                "1 DEAT",
                "2 DATE 1920",
                "1 FAMC @F1@",
                "1 FAMS @F1@",
                "0 @F1@ FAM",
                "1 HUSB @I1@",
                "1 CHIL @I1@",
                "0 TRLR",
            ]
        )
        tree = parse_gedcom(ged)
        res = trace_lineage(tree, "@I1@", direction="both", max_generations=6, redact_living=False)
        self.assertTrue(res["cycle_detected"])
        self.assertFalse(res["truncated"])
        self.assertLessEqual(len(res["ancestors"]), 1)
        self.assertLessEqual(len(res["descendants"]), 1)

        with self.assertRaises(ValueError):
            trace_lineage(tree, "@I1@", max_generations=25)

    # --- C3: Fail-closed privacy edge cases ---
    def test_c3_privacy_fail_closed_hardening(self) -> None:
        # AFT 1910 has unbounded upper year -> likely living
        self.assertTrue(is_likely_living({"birth_date": "AFT 1910"}, reference_year=2026))
        # BET 1910 AND 1980 uses upper bound 1980 (age 46) -> likely living
        self.assertTrue(is_likely_living({"birth_date": "BET 1910 AND 1980"}, reference_year=2026))
        # Bare 1 DEAT stub (death_recorded=True, empty date/place) does NOT prove deceased
        self.assertTrue(is_likely_living({"birth_year": 1980, "death_recorded": True, "death_date": ""}, reference_year=2026))
        # Confirmed death year proves deceased
        self.assertFalse(
            is_likely_living({"birth_year": 1980, "death_date": "12 MAR 2020", "death_year": 2020}, reference_year=2026)
        )
        # BURI N / CREM N does not prove deceased
        ged = "\n".join(
            [
                "0 HEAD",
                "0 @I1@ INDI",
                "1 NAME Living /Stub/",
                "1 BIRT",
                "2 DATE 1990",
                "1 DEAT",
                "1 BURI N",
                "1 CREM NO",
                "0 TRLR",
            ]
        )
        tree = parse_gedcom(ged)
        self.assertTrue(is_likely_living(tree.individuals["@I1@"], reference_year=2026))
        # bool birth_year must not be coerced as year 0/1
        self.assertTrue(is_likely_living({"birth_year": False}, reference_year=2026))
        self.assertTrue(is_likely_living({"birth_year": True}, reference_year=2026))

        # redact_person schema parity & living-family note scrubbing
        redacted = redact_person(tree.individuals["@I1@"], reference_year=2026)
        for key in ("alt_names", "birth", "death", "events", "notes", "sources", "media", "external_ids"):
            self.assertIn(key, redacted)
        self.assertEqual(redacted["events"], [])
        self.assertEqual(redacted["notes"], [])

        ged_fam = "\n".join(
            [
                "0 HEAD",
                "0 @I1@ INDI",
                "1 NAME Living /Parent/",
                "1 BIRT",
                "2 DATE 1985",
                "1 FAMS @F1@",
                "0 @F1@ FAM",
                "1 HUSB @I1@",
                "1 MARR",
                "2 DATE 2010",
                "2 PLAC Private Town, OK",
                "1 NOTE Secret medical note",
                "1 SOUR @S1@",
                "0 TRLR",
            ]
        )
        red_tree = redact_tree(parse_gedcom(ged_fam), reference_year=2026)
        self.assertEqual(red_tree["families"]["@F1@"]["notes"], [])
        self.assertEqual(red_tree["families"]["@F1@"]["sources"], [])
        self.assertIsNone(red_tree["families"]["@F1@"]["marriage"])

    # --- H1 & H4: SSRF URL / port / userinfo & null JSON resilience ---
    def test_h1_h4_ssrf_and_json_resilience(self) -> None:
        with self.assertRaises(ValueError):
            _validate_target_url("https://user:pass@www.loc.gov/search/", {"www.loc.gov"})
        with self.assertRaises(ValueError):
            _validate_target_url("https://www.loc.gov:8443/search/", {"www.loc.gov"})
        bad_nan = query_open_archive("loc_chronicling_america", {"surname": "Smith"}, allow_online=True, timeout_s=math.nan)
        self.assertFalse(bad_nan["ok"])
        self.assertEqual(bad_nan["error"]["code"], "invalid_timeout")
        bad_bool = query_open_archive("loc_chronicling_america", {"surname": "Smith"}, allow_online=True, timeout_s=True)
        self.assertFalse(bad_bool["ok"])
        self.assertEqual(bad_bool["error"]["code"], "invalid_timeout")

        # Null values inside JSON payload must not raise AttributeError
        self.assertEqual(_extract_records("loc_chronicling_america", {"results": None}), [])
        self.assertEqual(_extract_records("nara_catalog", {"body": None}), [])
        self.assertEqual(_extract_records("nara_catalog", {"body": {"hits": None}}), [])
        self.assertEqual(_extract_records("uk_national_archives", {"records": None}), [])
        self.assertEqual(_extract_records("trove_nla", {"category": [None, {"records": None}]}), [])
        self.assertEqual(_extract_records("europeana", {"items": None}), [])

    # --- H2 & H3: validate_gedcom redaction + deep iterative cycle DFS ---
    def test_h2_h3_validate_redaction_and_deep_cycle(self) -> None:
        ged = "\n".join(
            [
                "0 HEAD",
                "0 @I1@ INDI",
                "1 NAME Secret /Living/",
                "1 BIRT",
                "2 DATE 1995",
                "1 FAMS @F1@",
                "0 @I2@ INDI",
                "1 NAME Secret /Living/",
                "1 BIRT",
                "2 DATE 1995",
                "0 @I3@ INDI",
                "1 NAME Young /Child/",
                "1 BIRT",
                "2 DATE 2000",
                "1 FAMC @F1@",
                "0 @F1@ FAM",
                "1 HUSB @I1@",
                "1 CHIL @I3@",
                "0 TRLR",
            ]
        )
        tree = parse_gedcom(ged)
        redacted_report = validate_gedcom(tree, redact_living=True, reference_year=2026)
        self.assertFalse(any(i["code"] == "duplicate_candidate" for i in redacted_report["issues"]))
        self.assertTrue(any(i["code"] == "parent_too_young" for i in redacted_report["issues"]))
        self.assertFalse(any("1995" in str(issue) or "2000" in str(issue) for issue in redacted_report["issues"]))

        # Deep 1,200-generation linear chain + cycle must not hit RecursionError
        lines = ["0 HEAD"]
        n = 1200
        for i in range(1, n + 1):
            lines.append(f"0 @I{i}@ INDI")
            lines.append(f"1 NAME Ancestor{i} /Chain/")
            lines.append("1 BIRT")
            lines.append("2 DATE 1800")
            lines.append("1 DEAT")
            lines.append("2 DATE 1850")
            if i < n:
                lines.append(f"1 FAMC @F{i}@")
            else:
                lines.append("1 FAMC @F_CYCLE@")
        for i in range(1, n):
            lines.append(f"0 @F{i}@ FAM")
            lines.append(f"1 HUSB @I{i + 1}@")
            lines.append(f"1 CHIL @I{i}@")
        lines.extend(["0 @F_CYCLE@ FAM", "1 HUSB @I1@", f"1 CHIL @I{n}@", "0 TRLR"])
        deep_tree = parse_gedcom("\n".join(lines))
        report = validate_gedcom(deep_tree, redact_living=False)
        self.assertTrue(any(i["code"] == "ancestry_cycle" for i in report["issues"]))

    # --- M1, M3, M4, L1: GEDCOM parsing, calendars, PEDI, alt_names ---
    def test_m1_m3_m4_l1_gedcom_and_dates(self) -> None:
        # Invalid calendar day (Feb 30) and dual date y2 != y1+1
        self.assertFalse(parse_genealogy_date("30 FEB 1850")["valid"])
        self.assertFalse(parse_genealogy_date("12 FEB 1731/35")["valid"])
        valid_dual = parse_genealogy_date("12 FEB 1731/32")
        self.assertTrue(valid_dual["valid"])
        self.assertEqual(valid_dual["start_year"], 1731)
        self.assertEqual(valid_dual["end_year"], 1732)
        # GEDCOM 7.0 calendar escapes without @#...@
        heb = parse_genealogy_date("HEBREW 15 TSH 5650")
        self.assertTrue(heb["valid"])
        self.assertEqual(heb["calendar"], "hebrew")
        self.assertEqual(heb["start_year"], 5650)

        # CONC preserves trailing space, @VOID@ ignored, SNOTE parsed, MARR N ignored, PEDI birth preferred
        ged = "\n".join(
            [
                "0 HEAD",
                "1 GEDC",
                "2 VERS 7.0",
                "0 @N1@ SNOTE Shared note text",
                "0 @I1@ INDI",
                "1 NAME Jane /Smith/",
                "1 NAME Jennie /Smythe/",
                "1 BIRT",
                "2 DATE 1860",
                "1 DEAT",
                "2 DATE 1925",
                "1 NOTE Hello ",
                "2 CONC world",
                "1 SNOTE @N1@",
                "1 FAMC @F_ADOPT@",
                "2 PEDI adopted",
                "1 FAMC @F_BIRTH@",
                "2 PEDI birth",
                "0 @I2@ INDI",
                "1 NAME Bio /Father/",
                "1 BIRT",
                "2 DATE 1830",
                "1 DEAT",
                "2 DATE 1890",
                "0 @I3@ INDI",
                "1 NAME Adopt /Father/",
                "1 BIRT",
                "2 DATE 1835",
                "1 DEAT",
                "2 DATE 1895",
                "0 @F_ADOPT@ FAM",
                "1 HUSB @I3@",
                "1 WIFE @VOID@",
                "1 CHIL @I1@",
                "1 MARR N",
                "0 @F_BIRTH@ FAM",
                "1 HUSB @I2@",
                "1 CHIL @I1@",
                "0 TRLR",
            ]
        )
        tree = parse_gedcom(ged)
        jane = tree.individuals["@I1@"]
        self.assertIn("Hello world", jane["notes"])
        self.assertIn("@N1@", jane["notes"])
        self.assertEqual(tree.notes.get("@N1@"), "Shared note text")
        self.assertIsNone(tree.families["@F_ADOPT@"]["wife"])
        self.assertIsNone(tree.families["@F_ADOPT@"]["marriage"])
        # Preferred birth family wins over adopted family in trace_lineage
        lineage = trace_lineage(tree, "@I1@", direction="ancestors", max_generations=2, redact_living=False)
        gen1 = [a for a in lineage["ancestors"] if a["generation"] == 1]
        self.assertEqual([a["xref"] for a in gen1], ["@I2@"])
        # alt_names searchable
        hits = search_people(tree, "Smythe", redact_living=False)
        self.assertEqual([h["xref"] for h in hits["matches"]], ["@I1@"])

    # --- M2 & L1: diff_trees redacts living parents ---
    def test_m2_l1_diff_trees_redacts_living(self) -> None:
        ged_a = "\n".join(
            [
                "0 HEAD",
                "0 @I1@ INDI",
                "1 NAME Living /Person/",
                "1 BIRT",
                "2 DATE 1990",
                "0 TRLR",
            ]
        )
        diff = diff_trees(parse_gedcom(ged_a), parse_gedcom(ged_a), redact_living=True, reference_year=2026)
        self.assertEqual(diff["summary"]["matched_count"], 0)
        self.assertEqual(diff["summary"]["redacted_a_count"], 1)
        self.assertEqual(diff["summary"]["redacted_b_count"], 1)
        self.assertTrue(diff["unique_to_a"][0]["redacted"])

    # --- M5: DNA edge warnings & X-DNA direction ---
    def test_m5_dna_warnings_and_xdna_direction(self) -> None:
        high = analyze_shared_cm(3740)
        self.assertTrue(any("3720" in w for w in high["warnings"]))
        overlap_pc = analyze_shared_cm(2900)
        self.assertTrue(any("2376-3488" in w for w in overlap_pc["warnings"]))
        # Bucket sum does not exceed 100.05%
        res = analyze_shared_cm(220)
        self.assertLessEqual(sum(b["relative_likelihood_pct"] for b in res["likelihood_buckets"]), 100.05)
        xdna = check_xdna_inheritance(["M", "F"])
        self.assertEqual(xdna["direction"], "tester_to_ancestor")

    # --- M6: GPS strict checks ---
    def test_m6_gps_hardening(self) -> None:
        with self.assertRaises(TypeError):
            evaluate_gps("Subject", ["not-a-dict"], [])  # type: ignore[list-item]  # Exercise malformed assertions.
        res = evaluate_gps(
            "Subject",
            [
                {
                    "fact_type": "birth",
                    "value": "1850",
                    "evidence_class": "direct",
                    "source_type": "original",
                    "information_type": "primary",
                },
                {
                    "fact_type": "birth",
                    "value": "1850",
                    "evidence_class": "direct",
                    "source_type": "original",
                    "information_type": "primary",
                },
            ],
            [{"repository": "Repo A", "collection": "Census", "result": "positive"}],
        )
        # Missing source_id must NOT be inflated as distinct independent sources
        self.assertFalse(res["elements"][1]["passed"])
        self.assertTrue(any("3" in m for m in res["missing_requirements"]))
        # Burned-county flag allows derivative/authored sources when originals_extant=False
        burned = evaluate_gps(
            "Subject",
            [
                {
                    "claim_type": "birth",
                    "value": "1850",
                    "evidence_type": "indirect",
                    "source_type": "derivative",
                    "information_type": "secondary",
                    "source_id": "S1",
                    "citation": "Published county history, p. 44.",
                },
                {
                    "claim_type": "birth",
                    "value": "1850",
                    "evidence_type": "indirect",
                    "source_type": "derivative",
                    "information_type": "secondary",
                    "source_id": "S2",
                    "citation": "Family Bible transcription, 1902.",
                },
            ],
            [
                {"repository": "R1", "collection": "C1", "result": "positive"},
                {"repository": "R2", "collection": "C2", "result": "positive"},
                {"repository": "R3", "collection": "C3", "date_range": "1845-1855", "query": "Subject", "result": "negative"},
            ],
            originals_extant=False,
        )
        self.assertTrue(burned["elements"][1]["passed"])

    # --- M7: Citation anti-fabrication & punctuation ---
    def test_m7_citation_placeholders_and_punctuation(self) -> None:
        dawes = format_citation("dawes_roll", {"enrollee_name": "Jane Doe", "tribe": "Choctaw"})
        self.assertNotIn("By Blood", dawes["footnote"])
        self.assertIn("[Roll Category]", dawes["footnote"])
        self.assertNotIn(",,", dawes["footnote"])
        self.assertNotIn("..", dawes["footnote"])

        census = format_citation("census", {"year": "1900", "state": "Oklahoma", "county": "Creek"})
        self.assertIn("[Country]", census["footnote"])
        self.assertIn("[Repository]", census["footnote"])

        db = format_citation("online_database", {"database_title": "Test DB", "entry_detail": "Entry 1"})
        self.assertNotIn("accessed )", db["footnote"])
        self.assertNotIn("()", db["footnote"])

    # --- M8: CLI flags ---
    def test_m8_cli_optional_surname_and_validate_flags(self) -> None:
        with patch("sys.stdout") as mock_stdout:
            rc = cli_main(["archives", "urls", "--given-name", "John", "--location", "Oklahoma"])
            self.assertEqual(rc, 0)
            out = "".join(call.args[0] for call in mock_stdout.write.call_args_list)
            payload = json.loads(out)
            self.assertIn("urls", payload)


if __name__ == "__main__":
    unittest.main()
