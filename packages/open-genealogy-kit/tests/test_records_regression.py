"""Synthetic record and cutoff regressions."""

import unittest

from open_genealogy.gedcom import (
    parse_gedcom,
    parse_genealogy_date,
    trace_lineage,
    validate_gedcom,
)
from open_genealogy.privacy import is_likely_living, redact_tree


class RecordRegressionTests(unittest.TestCase):
    def test_short_dual_year_is_invalid_without_losing_next_record(self):
        for raw in ("999/00", "BET 999/00 AND 1100", "FROM 900 TO 999/00"):
            with self.subTest(raw=raw):
                self.assertFalse(parse_genealogy_date(raw)["valid"])
        tree = parse_gedcom("0 @A@ INDI\n1 BIRT\n2 DATE 999/00\n0 @B@ INDI")
        self.assertIsNone(tree.individuals["@A@"]["birth_year"])
        self.assertIn("@B@", tree.individuals)

    def test_calendar_and_interval_boundaries(self):
        for raw in ("JULIAN 29 FEB 1900", "FRENCH_R 6 COMP 3", "1699/1700", "1699/00"):
            with self.subTest(raw=raw):
                self.assertTrue(parse_genealogy_date(raw)["valid"])
        for raw in (
            "29 FEB 1900",
            "FRENCH_R 7 COMP 3",
            "FROM MAR 1880 TO FEB 1880",
            "BET 2 JAN 1800 AND 1 JAN 1800",
            "12 XYZ 1999",
            "99",
        ):
            with self.subTest(raw=raw):
                self.assertFalse(parse_genealogy_date(raw)["valid"])

    def test_media_title_under_file_and_legacy_sibling(self):
        tree = parse_gedcom(
            "0 @M@ OBJE\n1 FILE marker.png\n2 TITL MARKER\n3 CONT NEXT\n"
            "0 @N@ OBJE\n1 FILE second.png\n1 TITL SIBLING"
        )
        self.assertEqual(tree.media["@M@"]["title"], "MARKER\nNEXT")
        self.assertEqual(tree.media["@N@"]["title"], "SIBLING")

    def test_void_event_source_is_not_a_citation(self):
        tree = parse_gedcom(
            "0 HEAD\n1 GEDC\n2 VERS 7.0\n0 @A@ INDI\n1 BIRT\n2 SOUR @VOID@\n2 NOTE MARKER\n0 TRLR"
        )
        event = tree.individuals["@A@"]["birth"]
        self.assertEqual(event["notes"], ["MARKER"])
        self.assertEqual(event["sources"], [])
        self.assertIn("unsourced_individual", {i["code"] for i in validate_gedcom(tree)["issues"]})

    def test_recovery_and_utf8_byte_limit(self):
        raw = "\ufeff0 @A@ INDI\r\n\r\ninvalid\r\n2 NAME TÉST MARKER\r\n0 TRLR"
        size = len(raw.encode("utf-8"))
        with self.assertRaises(ValueError):
            parse_gedcom(raw, max_bytes=size - 1)
        tree = parse_gedcom(raw, max_bytes=size)
        self.assertEqual(tree.individuals["@A@"]["surname"], "MARKER")
        self.assertEqual(len(tree.warnings), 2)
        self.assertIn("Line 3:", tree.warnings[0])
        self.assertIn("Line 4: level jump", tree.warnings[1])

    def test_relationship_deduplication_and_maternal_numbering(self):
        tree = parse_gedcom(
            "0 @P@ INDI\n1 FAMS @F@\n0 @C@ INDI\n1 FAMC @F@\n0 @F@ FAM\n1 WIFE @P@\n1 CHIL @C@\n1 CHIL @C@"
        )
        result = trace_lineage(tree, "@C@")
        self.assertEqual([a["ahnentafel"] for a in result["ancestors"]], [1, 3])
        self.assertEqual(result["brick_walls"][0]["missing_parents"], ["father"])
        descendants = trace_lineage(tree, "@P@", direction="descendants")
        self.assertEqual(descendants["descendants"][0]["children_xrefs"], ["@C@"])
        self.assertTrue(trace_lineage(tree, "@P@", direction="descendants", max_nodes=1)["truncated"])
        self.assertTrue(trace_lineage(tree, "@C@", max_nodes=1)["truncated"])

    def test_year_cutoff_and_graph_continuity(self):
        tree = parse_gedcom("0 @A@ INDI\n1 BIRT\n2 DATE BET 1900 AND 1916\n1 FAMS @F@\n0 @F@ FAM\n1 HUSB @A@")
        default = redact_tree(tree, reference_year=2026)
        stricter = redact_tree(tree, reference_year=2026, max_lifespan=111)
        self.assertEqual(default["privacy"]["redacted_count"], 0)
        self.assertEqual(stricter["privacy"]["redacted_count"], 1)
        self.assertEqual(stricter["individuals"]["@A@"]["fams"], ["@F@"])
        self.assertEqual(stricter["families"]["@F@"]["husband"], "@A@")
        self.assertEqual(tree.individuals["@A@"]["birth"]["date"], "BET 1900 AND 1916")

    def test_latest_year_and_open_end(self):
        for birth, expected in (
            (1915, False),
            (1916, False),
            (1917, True),
            (None, True),
            ("FROM 1900 TO 1917", True),
            ("AFT 1800", True),
        ):
            with self.subTest(birth=birth):
                self.assertEqual(is_likely_living({"birth": birth}, reference_year=2026), expected)
        self.assertTrue(
            is_likely_living(
                {"birth_year": 1800, "events": [{"tag": "BAPM", "date": "FROM 1800"}]},
                reference_year=2026,
            )
        )
