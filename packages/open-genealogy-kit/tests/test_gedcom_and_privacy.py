"""Offline unit tests for gedcom.py and privacy.py (synthetic fixtures only)."""

from __future__ import annotations

import unittest
from pathlib import Path

from open_genealogy.gedcom import (
    diff_trees,
    parse_gedcom,
    parse_genealogy_date,
    search_people,
    soundex,
    trace_lineage,
    validate_gedcom,
)
from open_genealogy.privacy import is_likely_living, redact_person, redact_tree

FIXTURES = Path(__file__).parent / "fixtures"


class TestGenealogyDates(unittest.TestCase):
    def test_exact_day_month_year(self) -> None:
        d = parse_genealogy_date("14 MAY 1882")
        self.assertTrue(d["valid"])
        self.assertEqual(d["qualifier"], "exact")
        self.assertEqual(d["start_year"], 1882)
        self.assertEqual(d["end_year"], 1882)
        self.assertEqual(d["precision"], "day")
        self.assertEqual(d["calendar"], "gregorian")

    def test_qualifiers_and_ranges(self) -> None:
        abt = parse_genealogy_date("ABT 1890")
        self.assertEqual((abt["valid"], abt["qualifier"], abt["start_year"]), (True, "about", 1890))

        bef = parse_genealogy_date("BEF JUN 1901")
        self.assertEqual((bef["valid"], bef["qualifier"], bef["precision"], bef["start_year"]), (True, "before", "month", 1901))

        aft = parse_genealogy_date("AFT 1840")
        self.assertEqual((aft["valid"], aft["qualifier"], aft["start_year"]), (True, "after", 1840))

        bet = parse_genealogy_date("BET 1870 AND 1875")
        self.assertEqual(
            (bet["valid"], bet["qualifier"], bet["start_year"], bet["end_year"], bet["precision"]),
            (True, "between", 1870, 1875, "range"),
        )

        ft = parse_genealogy_date("FROM 1900 TO 1910")
        self.assertEqual((ft["valid"], ft["qualifier"], ft["start_year"], ft["end_year"]), (True, "from_to", 1900, 1910))

        interp = parse_genealogy_date("INT 1885 (aged 15 in 1900 census)")
        self.assertEqual((interp["valid"], interp["qualifier"], interp["start_year"]), (True, "interpreted", 1885))

    def test_dual_julian_gregorian_and_calendar_escape(self) -> None:
        dual = parse_genealogy_date("11 FEB 1731/32")
        self.assertTrue(dual["valid"])
        self.assertEqual((dual["start_year"], dual["end_year"]), (1731, 1732))
        self.assertEqual(dual["calendar"], "julian_gregorian_dual")

        jul = parse_genealogy_date("@#DJULIAN@ 4 MAR 1699")
        self.assertTrue(jul["valid"])
        self.assertEqual((jul["calendar"], jul["start_year"]), ("julian", 1699))

    def test_invalid_dates(self) -> None:
        self.assertFalse(parse_genealogy_date("")["valid"])
        self.assertFalse(parse_genealogy_date("NOT A DATE")["valid"])
        self.assertFalse(parse_genealogy_date("BET 1900 AND 1880")["valid"])
        self.assertFalse(parse_genealogy_date("42 MAY 1900")["valid"])


class TestGedcomParsingAndPrivacy(unittest.TestCase):
    def setUp(self) -> None:
        self.tree_551 = parse_gedcom((FIXTURES / "synthetic_family_551.ged").read_text(encoding="utf-8"))
        self.tree_70 = parse_gedcom((FIXTURES / "synthetic_family_70.ged").read_text(encoding="utf-8"))
        self.broken = parse_gedcom((FIXTURES / "broken_tree.ged").read_text(encoding="utf-8"))

    def test_parse_551_and_70(self) -> None:
        self.assertEqual(self.tree_551.version, "5.5.1")
        self.assertEqual(len(self.tree_551.individuals), 6)
        self.assertEqual(len(self.tree_551.families), 2)
        self.assertEqual(len(self.tree_551.sources), 1)

        sam = self.tree_551.individuals["@I4@"]
        self.assertEqual(sam["birth_year"], 1871)
        self.assertIn("continued on the same line\nand a new paragraph.", sam["notes"][0])

        self.assertEqual(self.tree_70.version, "7.0")
        tom = self.tree_70.individuals["@I10@"]
        self.assertEqual(tom["given_name"], "Thomas")
        self.assertEqual(tom["surname"], "Alder")
        self.assertEqual(tom["alt_names"], ["Tom Alder"])
        self.assertEqual(tom["external_ids"], ["https://example.org/person/alder-thomas"])
        self.assertEqual(tom["notes"][0], "@escaped leading at-sign note")

    def test_bom_handling_and_to_dict(self) -> None:
        raw = "\ufeff0 HEAD\n1 GEDC\n2 VERS 7.0\n0 @I1@ INDI\n1 NAME Ada /Oak/\n0 TRLR\n"
        t = parse_gedcom(raw)
        d = t.to_dict()
        self.assertEqual(d["version"], "7.0")
        self.assertIn("@I1@", d["individuals"])
        self.assertIn("warnings", d)

    def test_fail_closed_privacy_heuristics(self) -> None:
        # @I1@ born 1995, no death -> living in 2026
        self.assertTrue(is_likely_living(self.tree_551.individuals["@I1@"], reference_year=2026))
        # @I6@ has NO birth and NO death -> fail-closed living!
        self.assertTrue(is_likely_living(self.tree_551.individuals["@I6@"], reference_year=2026))
        # @I2@ has explicit death date -> deceased
        self.assertFalse(is_likely_living(self.tree_551.individuals["@I2@"], reference_year=2026))
        # @I3@ has explicit burial -> deceased
        self.assertFalse(is_likely_living(self.tree_551.individuals["@I3@"], reference_year=2026))
        # @I4@ has DEAT Y -> deceased
        self.assertFalse(is_likely_living(self.tree_551.individuals["@I4@"], reference_year=2026))
        # @I5@ born 1875 (151 years before 2026 >= 110) -> deceased even without DEAT
        self.assertFalse(is_likely_living(self.tree_551.individuals["@I5@"], reference_year=2026))

    def test_redact_person_and_tree(self) -> None:
        red = redact_person(self.tree_551.individuals["@I1@"], reference_year=2026)
        self.assertTrue(red["redacted"])
        self.assertEqual(red["name"], "Living")
        self.assertIsNone(red["birth"])
        self.assertEqual(red["notes"], [])
        self.assertEqual(red["famc"], ["@F2@"])

        red_tree = redact_tree(self.tree_551, reference_year=2026)
        self.assertEqual(red_tree["privacy"]["redacted_count"], 2)
        self.assertEqual(red_tree["individuals"]["@I1@"]["name"], "Living")
        self.assertEqual(red_tree["individuals"]["@I6@"]["name"], "Living")
        self.assertEqual(red_tree["individuals"]["@I2@"]["name"], "Thomas Alder")

    def test_validate_clean_and_broken_trees(self) -> None:
        clean = validate_gedcom(self.tree_551)
        self.assertTrue(clean["ok"])
        self.assertEqual(clean["summary"]["errors"], 0)

        audit = validate_gedcom(self.broken)
        self.assertFalse(audit["ok"])
        codes = {issue["code"] for issue in audit["issues"]}
        self.assertIn("ancestry_cycle", codes)
        self.assertIn("birth_after_death", codes)
        self.assertIn("implausible_lifespan", codes)
        self.assertIn("broken_source_xref", codes)
        self.assertIn("broken_child_xref", codes)
        self.assertIn("death_before_marriage", codes)
        self.assertIn("parent_too_old", codes)
        self.assertIn("child_born_after_father_death", codes)
        self.assertIn("child_born_after_mother_death", codes)
        self.assertIn("duplicate_candidate", codes)
        self.assertIn("unsourced_individual", codes)

    def test_trace_lineage_ancestors_descendants_and_brick_walls(self) -> None:
        anc = trace_lineage(self.tree_551, "@I1@", direction="ancestors", reference_year=2026)
        self.assertTrue(anc["ok"])
        # Root @I1@ is living so must be redacted by default
        self.assertEqual(anc["root"]["name"], "Living")
        self.assertTrue(anc["root"]["redacted"])
        ahn_map = {a["ahnentafel"]: a["xref"] for a in anc["ancestors"]}
        self.assertEqual(ahn_map[1], "@I1@")
        self.assertEqual(ahn_map[2], "@I2@")
        self.assertEqual(ahn_map[3], "@I3@")
        self.assertEqual(ahn_map[4], "@I4@")
        self.assertEqual(ahn_map[5], "@I5@")
        bw_xrefs = {b["xref"] for b in anc["brick_walls"]}
        self.assertIn("@I3@", bw_xrefs)
        self.assertIn("@I4@", bw_xrefs)

        desc = trace_lineage(self.tree_551, "@I4@", direction="descendants", reference_year=2026)
        self.assertTrue(desc["ok"])
        desc_xrefs = {d["xref"] for d in desc["descendants"]}
        self.assertEqual(desc_xrefs, {"@I4@", "@I2@", "@I1@", "@I6@"})
        # Living descendants must be redacted
        clara_desc = next(d for d in desc["descendants"] if d["xref"] == "@I1@")
        self.assertEqual(clara_desc["name"], "Living")

        both = trace_lineage(self.tree_551, "@I2@", direction="both", reference_year=2026)
        self.assertTrue(both["ok"])
        self.assertGreaterEqual(len(both["ancestors"]), 3)
        self.assertGreaterEqual(len(both["descendants"]), 3)

    def test_search_soundex_and_living_oracle_protection(self) -> None:
        self.assertEqual(soundex("Birch"), soundex("Byrch"))
        # Searching for living person's unique given name MUST NOT reveal her
        res_living_given = search_people(self.tree_551, "Clara", redact_living=True, reference_year=2026)
        self.assertEqual(res_living_given["total_matches"], 0)
        self.assertEqual(res_living_given["skipped_living_count"], 2)

        # Searching surname Alder returns only deceased Alders, never living @I1@ or @I6@
        res_alder = search_people(self.tree_551, "Clara Alder", redact_living=True, reference_year=2026)
        matched_xrefs = {m["xref"] for m in res_alder["matches"]}
        self.assertNotIn("@I1@", matched_xrefs)
        self.assertNotIn("@I6@", matched_xrefs)
        self.assertEqual(matched_xrefs, {"@I2@", "@I4@"})

        # Searching with Soundex surname Byrch finds deceased Martha Birch
        res_soundex = search_people(self.tree_551, "Byrch", redact_living=True, reference_year=2026)
        self.assertEqual(res_soundex["total_matches"], 1)
        self.assertEqual(res_soundex["matches"][0]["xref"], "@I3@")

        # Year range + place search
        res_yr = search_people(self.tree_551, "Riverbend 1870-1875", redact_living=True, reference_year=2026)
        self.assertEqual(res_yr["matches"][0]["xref"], "@I4@")

    def test_diff_trees_with_conflicts_and_redaction(self) -> None:
        diff = diff_trees(self.tree_551, self.tree_70, redact_living=True, reference_year=2026)
        self.assertEqual(diff["summary"]["matched_count"], 2)
        self.assertEqual(diff["summary"]["conflict_count"], 2)  # Thomas birth 1910 vs 1911; Martha birth 1912 vs 1913
        # Living people from tree_551 are redacted in unique_to_a
        unique_a_map = {u["xref"]: u for u in diff["unique_to_a"]}
        self.assertEqual(unique_a_map["@I1@"]["name"], "Living")
        self.assertTrue(unique_a_map["@I1@"]["redacted"])
        unique_b_xrefs = {u["xref"] for u in diff["unique_to_b"]}
        self.assertEqual(unique_b_xrefs, {"@I12@"})


if __name__ == "__main__":
    unittest.main()
