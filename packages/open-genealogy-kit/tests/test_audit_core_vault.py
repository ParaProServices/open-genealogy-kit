"""Audit of the core library: Markdown vault validator.

All people are invented. Every test fails with the code before the fix.
"""

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from open_genealogy.vault_validator import validate_markdown_vault

LIVING = "name: Casey Rivera\nbirth_year: 1990\nsources: S1"
DEAD = "deceased: true\nsources: S1"


class VaultTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)

    def note(self, name, metadata, body=""):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"---\n{metadata}\n---\n{body}", encoding="utf-8")

    def check(self, notes=(), **options):
        """Issue codes of a vault that holds the source S1 and these notes."""
        self.note("S1.md", "type: source")
        for name, metadata in dict(notes).items():
            self.note(name, metadata)
        return [issue["code"] for issue in validate_markdown_vault(self.root, **({"reference_year": 2026} | options))["issues"]]

    def test_nothing_hides_a_living_person(self):
        for label, metadata, expected in (
            ("other type", f"type: individual\n{LIVING}", "unknown_note_type"),
            ("comment after the type", f"type: person # main line\n{LIVING}", "unmarked_living_person"),
            ("a dead spouse", f"type: person\n{LIVING}\nspouse:\n  name: Kim\n  deceased: true", "unmarked_living_person"),
            ("text block", f"type: person\n{LIVING}\nbio: |\n  deceased: true", "unmarked_living_person"),
            ("death in the future", f"type: person\n{LIVING}\ndeath_year: 2099", "unmarked_living_person"),
            ("alive in 2015", f"type: person\n{LIVING}\ndeath_year: 2015\ndeath_date: AFT 2015", "unmarked_living_person"),
            (
                "two birth dates",
                "type: person\nname: Casey Rivera\nbirth_year: 1850\nbirth_date: 1990-05-04\nsources: S1",
                "unmarked_living_person",
            ),
        ):
            with self.subTest(label):
                self.assertEqual(self.check({"a.md": metadata}), [expected])
        with self.subTest("reference year in the future"):
            self.assertEqual(self.check({"a.md": f"type: person\n{LIVING}"}, reference_year=2126), ["unmarked_living_person"])

    def test_what_was_not_checked_is_an_error(self):
        report = validate_markdown_vault(self.root)
        self.assertEqual((report["valid"], report["issues"][0]["code"]), (False, "no_notes_found"))
        (self.root / "latin.md").write_bytes("---\ntype: person\nname: M\u00fcller\n---\n".encode("latin-1"))
        self.assertEqual(self.check(), ["unreadable_note"])
        self.note("locked/a.md", f"type: person\n{LIVING}")
        scandir = os.scandir

        def refuse(path):
            if Path(path).name == "locked":
                raise PermissionError(13, "Permission denied", str(path))
            return scandir(path)

        with patch("os.scandir", refuse):
            codes = self.check()
        self.assertEqual(codes, ["unreadable_folder", "unreadable_note"])

    @unittest.skipUnless(os.name == "nt", "junctions exist on Windows only")
    def test_a_junction_is_rejected_like_a_symlink(self):
        import _winapi

        _winapi.CreateJunction(str(self.root), str(self.root / "itself"))
        self.addCleanup(os.rmdir, self.root / "itself")
        self.assertEqual(self.check(), ["symlink_rejected"])

    def test_references_as_note_programs_write_them(self):
        parent = {"B.md": f"type: person\nname: B\nbirth_year: 1770\n{DEAD}"}
        for parents in ('["[[B]]"]', "[[B]]", "\n  - '[[people/B.md|Bernd]]'", " # known\n  - B", "[B] # known"):
            with self.subTest(parents):
                child = f"type: person\nname: A\nbirth_year: 1775\nparents: {parents}\n{DEAD}"
                self.assertEqual(self.check({"a.md": child} | parent), ["implausible_parent_age"])
        self.note("a.md", f"type: person\nname: A\nparents: ['Doe, John', B]\n{DEAD}")
        self.assertEqual(self.check({"Doe, John.md": f"type: person\nname: J\n{DEAD}"}), [])

    def test_links_to_files_that_exist(self):
        self.note("sources/1900 U.S. Census.md", "type: source")
        (self.root / "portrait.jpg").write_bytes(b"x")
        self.note(
            "a.md", f"type: person\nname: A\n{DEAD}", "![[portrait.jpg]] [[sources/1900 U.S. Census]] | [[S1\\|Source]] |"
        )
        self.assertEqual(self.check(), [])
        self.note("a.md", f"type: person\nname: A\n{DEAD}", "![[missing.jpg]]")
        self.assertEqual(self.check(), ["broken_wikilink"])

    def test_links_beside_other_brackets(self):
        for body, expected in (
            ("[[[S1]]]", []),
            ("[[ghost [1850]]]", ["broken_wikilink"]),
            ("[[never closed, [[ghost]]", ["broken_wikilink"]),
            ("[[S1]]] and [[S1#a|b]] and [[never closed", []),
        ):
            with self.subTest(body):
                self.note("a.md", f"type: person\nname: A\n{DEAD}", body)
                self.assertEqual(self.check(), expected)

    def test_one_odd_note_does_not_stop_the_validation(self):
        living = {"b.md": f"type: person\n{LIVING}"}
        for field, expected in (
            ("parents: " + "[" * 3000 + "]" * 3000, ["broken_parent_link"]),
            ("birth_year: " + "9" * 5000, []),
        ):
            with self.subTest(field[:12]):
                notes = {"a.md": f"type: person\nname: A\n{field}\n{DEAD}"} | living
                self.assertEqual(self.check(notes), [*expected, "unmarked_living_person"])

    def test_an_id_wins_over_a_file_name(self):
        notes = {
            "1.md": f"type: person\nid: X\nname: Old\nbirth_year: 1770\n{DEAD}",
            "X.md": f"type: person\nid: Y\nname: Young\nbirth_year: 1830\n{DEAD}",
            "z.md": f"type: person\nname: Child\nbirth_year: 1800\nparents: X\n{DEAD}",
        }
        self.assertEqual(self.check(notes), [])

    def test_date_ranges_are_no_contradiction(self):
        for birth, death in (
            ("BET 1850 AND 1880", "1870"),
            ("BEF 1880", "1870"),
            ("before 1880", "1870"),
            ("1850-1880", "1870"),
        ):
            with self.subTest(birth):
                self.assertEqual(
                    self.check({"a.md": f"type: person\nname: A\nbirth_date: {birth}\ndeath_date: {death}\n{DEAD}"}), []
                )
        for birth, death in (("BET 1850 AND 1880", "1840"), ("1850-05-04", "1849-01-01"), ("May 4, 1850", "BEF 1849")):
            with self.subTest(birth):
                codes = self.check({"a.md": f"type: person\nname: A\nbirth_date: {birth}\ndeath_date: {death}\n{DEAD}"})
                self.assertEqual(codes, ["death_before_birth"])

    def test_children_are_followed_like_parents(self):
        self.assertEqual(self.check({"a.md": f"type: person\nname: A\nchildren: GHOST\n{DEAD}"}), ["broken_child_link"])
        circle = {"a.md": f"type: person\nname: A\nchildren: B\n{DEAD}", "B.md": f"type: person\nname: B\nchildren: a\n{DEAD}"}
        self.assertEqual(self.check(circle), ["ancestor_cycle"])

    def test_a_person_is_not_a_source(self):
        self.assertEqual(self.check({"a.md": "type: person\nname: A\nbirth_year: 1800\nsources: a"}), ["uncited_fact"])


class BoundedIssueListTests(unittest.TestCase):
    """A vault with very many faults must not answer with one entry per fault.

    One broken wikilink made one issue, with nothing to stop it, so a note holding a hundred thousand
    broken links answered with a hundred thousand entries -- held in memory while they were gathered and
    then returned whole. What is listed is now capped. What is counted is not, because the counts are
    what tells the reader how much is wrong, and ``valid`` is read from them.

    All people are invented, and the links below name nothing that exists.
    """

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)

    def vault_with_broken_links(self, how_many):
        self.root.joinpath("S1.md").write_text("---\ntype: source\n---\n", encoding="utf-8")
        body = " ".join(f"[[nowhere-{i}]]" for i in range(how_many))
        self.root.joinpath("P1.md").write_text(f"---\ntype: person\n{DEAD}\nname: Quill\n---\n{body}", encoding="utf-8")

    def test_many_faults_are_counted_in_full_and_listed_in_part(self):
        self.vault_with_broken_links(400)
        report = validate_markdown_vault(self.root, reference_year=2026, max_issues=100)
        broken = [issue for issue in report["issues"] if issue["code"] == "broken_wikilink"]
        self.assertLessEqual(len(report["issues"]), 100, "the list is capped")
        self.assertGreaterEqual(report["issue_count"], 400, "the count is of every fault found")
        self.assertGreaterEqual(report["error_count"], 400, "and so is the count of the errors among them")
        self.assertTrue(report["issues_truncated"], "the report says that the list was cut")
        self.assertFalse(report["valid"], "a vault with 400 broken links is not valid")
        self.assertIn("nowhere-0", broken[0]["message"], "the faults listed are the first ones")

    def test_a_vault_with_a_few_faults_is_reported_exactly_as_before(self):
        self.vault_with_broken_links(3)
        report = validate_markdown_vault(self.root, reference_year=2026)
        self.assertEqual(report["issue_count"], len(report["issues"]), "nothing is held back below the cap")
        self.assertFalse(report["issues_truncated"])
        self.assertEqual(report["error_count"], 3)
        self.assertEqual([issue["code"] for issue in report["issues"]], ["broken_wikilink"] * 3)


if __name__ == "__main__":
    unittest.main()
