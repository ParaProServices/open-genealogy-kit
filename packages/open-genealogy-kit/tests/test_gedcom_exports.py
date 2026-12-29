"""Four hand-written export styles for the same synthetic two-person family."""

from __future__ import annotations

import json
import unittest
from pathlib import Path

from open_genealogy import GedcomTree, decode_gedcom, diff_trees, parse_gedcom, redact_tree, trace_lineage, validate_gedcom

FIXTURES = Path(__file__).with_name("fixtures")


def load_export(style: str) -> GedcomTree:
    data = (FIXTURES / f"synthetic_{style}.ged").read_bytes()
    return parse_gedcom(decode_gedcom(data))


class ExportTests(unittest.TestCase):
    def test_rekeyed_exports_preserve_the_same_people_and_parent_link(self) -> None:
        gramps = load_export("gramps")
        for style, version, parent, child in (
            ("gramps", "5.5.1", "@I0000@", "@I0001@"),
            ("webtrees", "5.5.1", "@X1@", "@X2@"),
            ("ancestry", "5.5.1", "@I100000000001@", "@I100000000002@"),
            ("familysearch", "7.0", "@P1@", "@P2@"),
        ):
            with self.subTest(style=style):
                tree = load_export(style)
                self.assertEqual((tree.version, tree.warning_count), (version, 0))
                audit = validate_gedcom(tree, reference_year=2026)
                self.assertEqual(audit["issues"], [])
                self.assertEqual(audit["summary"], {"individuals": 2, "families": 1, "sources": 1, "errors": 0, "warnings": 0})
                lineage = trace_lineage(tree, child, reference_year=2026)
                self.assertEqual([p["xref"] for p in lineage["ancestors"]], [child, parent])
                self.assertEqual(tree.individuals[parent]["name"], "Álpha Testleaf")
                self.assertEqual(tree.individuals[child]["name"], "Béta Testleaf")
                diff = diff_trees(gramps, tree, reference_year=2026)
                self.assertFalse(diff["truncated"])
                self.assertEqual(diff["conflicts"], [])
                pairs = {(pair["xref_a"], pair["xref_b"]) for pair in diff["matched"]}
                self.assertEqual(pairs, {("@I0000@", parent), ("@I0001@", child)})

    def test_gramps_name_parts_and_continued_note(self) -> None:
        tree = load_export("gramps")
        parent = tree.individuals["@I0000@"]
        self.assertEqual((parent["given_name"], parent["surname"]), ("Álpha", "Testleaf"))
        self.assertEqual(parent["alt_names"], ["Al Testleaf"])
        self.assertEqual(tree.notes[parent["notes"][0]], "First fragment\nSecond line")

    def test_webtrees_line_restrictions_keep_the_rest_of_the_event(self) -> None:
        tree = load_export("webtrees")
        parent = tree.individuals["@X1@"]
        self.assertEqual(parent["birth"]["place"], "Example Vale")
        self.assertIn("Restricted fixture text", parent["notes"])
        public = redact_tree(tree, reference_year=2026)
        self.assertNotIn("Example Vale", json.dumps(public))
        self.assertNotIn("Restricted fixture text", json.dumps(public))
        visible = public["individuals"]["@X1@"]
        self.assertEqual(visible["birth"]["date"], "1 JAN 1800")
        self.assertEqual(visible["notes"], ["Public fixture text"])

    def test_ancestry_citation_and_media_links_are_data_only(self) -> None:
        tree = load_export("ancestry")
        parent = tree.individuals["@I100000000001@"]
        self.assertEqual(parent["birth"]["sources"], ["@S100@"])
        self.assertEqual(tree.media[parent["media"][0]]["file"], "https://example.invalid/media/fixture.jpg")
        self.assertEqual(tree.individuals["@I100000000002@"]["alt_names"], ["Béta Testbud"])

    def test_familysearch_external_ids_shared_notes_and_void_links(self) -> None:
        tree = load_export("familysearch")
        child = tree.individuals["@P2@"]
        self.assertEqual(child["external_ids"], ["SYNTHETIC-002"])
        self.assertEqual(tree.notes[child["notes"][0]], "@Example @@ label\nSecond line")
        self.assertEqual(tree.families["@F7@"]["children"], ["@P2@"])
        self.assertEqual(child["famc_pedi"], {"@F7@": "birth"})
