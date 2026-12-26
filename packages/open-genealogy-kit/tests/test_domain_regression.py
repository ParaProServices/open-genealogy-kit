"""Synthetic checks for proof evaluation, citations and inheritance paths."""

import unittest

from open_genealogy.citations import format_citation
from open_genealogy.dna import check_xdna_inheritance
from open_genealogy.gps import evaluate_gps


class DomainRegressionTests(unittest.TestCase):
    def test_zero_is_a_claim_value(self):
        assertions = [
            {
                "claim_type": "count",
                "value": value,
                "citation": f"SYNTHETIC CITATION {value}",
                "source_type": "original",
                "information_type": "primary",
                "evidence_type": "direct",
                "analysis": "SYNTHETIC ANALYSIS",
            }
            for value in (0, 1)
        ]
        searches = [
            {"repository": f"R{i}", "result": result} for i, result in enumerate(("hit", "hit", "miss"))
        ]
        result = evaluate_gps("CASE", assertions, searches)
        self.assertFalse(result["gps_ready"])
        self.assertEqual(result["conflicts"][0]["values"], ["0", "1"])

    def test_null_claim_is_not_a_literal_value(self):
        result = evaluate_gps("CASE", [{"value": None}])
        self.assertIn("(no value)", result["proof_argument_outline"])
        self.assertTrue(any("claim value" in req for req in result["missing_requirements"]))

    def test_blank_source_ids_fall_back_to_citations(self):
        assertions = [
            {"claim_type": "same_as", "value": "TOKEN", "source_id": " ", "citation": ref}
            for ref in ("SYNTHETIC A", "SYNTHETIC B")
        ]
        result = evaluate_gps("CASE", assertions)
        self.assertEqual(result["elements"][2]["details"]["distinct_sources"], 2)
        self.assertEqual(result["conflicts"], [])

    def test_invalid_ledger_shapes(self):
        for assertions, searches in (({}, []), ([], {}), ([], [None]), ([None], [])):
            with self.subTest(assertions=assertions, searches=searches), self.assertRaises(TypeError):
                evaluate_gps("CASE", assertions, searches)

    def test_partial_database_access_details(self):
        for fields, expected, missing in (
            ({"url": "URL"}, "(URL)", "access_date"),
            ({"access_date": "DATE"}, "(accessed DATE)", "url"),
        ):
            with self.subTest(fields=fields):
                result = format_citation("online_database", fields)
                self.assertIn(expected, result["footnote"])
                self.assertIn(missing, result["missing_fields"])

    def test_maternal_steps_count_parents_not_tester(self):
        path = check_xdna_inheritance([" female ", "M", "F", "male"])
        self.assertEqual(path["path"], ["F", "M", "F", "M"])
        self.assertEqual(path["maternal_recombination_steps"], 1)
