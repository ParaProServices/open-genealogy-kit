"""Offline checks against an invented local catalogue."""

import unittest

from open_genealogy.claim_check import check_claim

CATALOGUE = {
    "index": {"record_id": "R1", "subject": "P1", "fields": {"year": "1850"}},
    "copy": {"record_id": "R1", "subject": "P1", "fields": {"year": "1850"}},
    "other": {"record_id": "R2", "subject": "P2", "fields": {"year": "1850"}},
    "conflict": {"record_id": "R3", "subject": "P1", "fields": {"year": "1851"}},
}


class TestClaimCheck(unittest.TestCase):
    def test_clean_record(self) -> None:
        result = check_claim("P1", "year", "1850", ["index"], CATALOGUE)
        self.assertEqual(result["verdict"], "supported")
        self.assertEqual(result["independent_records"], 1)

    def test_unresolved_citation(self) -> None:
        result = check_claim("P1", "year", "1850", ["missing"], CATALOGUE)
        self.assertEqual(result["verdict"], "unverifiable")
        self.assertEqual(result["unresolved"], ["missing"])

    def test_copies_are_one_record(self) -> None:
        result = check_claim("P1", "year", "1850", ["index", "copy"], CATALOGUE)
        self.assertEqual(result["duplicates"], ["copy"])
        self.assertEqual(result["independent_records"], 1)
        self.assertEqual(result["independence_score"], 0.5)

    def test_missing_parent_is_not_an_assertion(self) -> None:
        result = check_claim("P1", "parent", "P2", ["index"], CATALOGUE)
        self.assertEqual(result["verdict"], "unsupported")
        self.assertEqual(result["missing_field"], ["index"])

    def test_other_person_cannot_support_claim(self) -> None:
        result = check_claim("P1", "year", "1850", ["other"], CATALOGUE)
        self.assertEqual(result["verdict"], "unsupported")
        self.assertEqual(result["wrong_subject"], ["other"])

    def test_conflict_is_not_hidden_by_a_matching_record(self) -> None:
        result = check_claim("P1", "year", "1850", ["index", "conflict"], CATALOGUE)
        self.assertEqual(result["verdict"], "contradicted")
        self.assertEqual(result["conflicting"], ["conflict"])

    def test_blank_value_cannot_match(self) -> None:
        with self.assertRaises(ValueError):
            check_claim("P1", "year", " ", ["index"], CATALOGUE)
