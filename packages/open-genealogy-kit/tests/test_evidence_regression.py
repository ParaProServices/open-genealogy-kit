"""Synthetic evidence, integration lock and Markdown vault regression tests."""

import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier
from unittest.mock import patch

from open_genealogy import epistemic as ep
from open_genealogy.vault_validator import validate_markdown_vault


def codes(result):
    return [issue["code"] for issue in result["issues"]]


class EvidenceTests(unittest.TestCase):
    def test_compound_downgrade_keeps_missing_citation_penalty(self):
        claim = {"status": "verified", "basis": "derivative_index"}
        cited = ep.grade_epistemic_claim(dict(claim, citations=["S1"]))
        self.assertEqual(cited["effective_status"], "likely")
        uncited = ep.grade_epistemic_claim(dict(claim, citations=[None, " "]))
        self.assertCountEqual(codes(uncited), ["missing_citations_for_high_status", "status_basis_inflation"])
        self.assertEqual(uncited["effective_status"], "candidate")

    def test_grading_errors_and_warning(self):
        for claim in ([], {"citations": "S1"}):
            with self.assertRaises(ValueError):
                ep.grade_epistemic_claim(claim)
        self.assertCountEqual(
            codes(ep.grade_epistemic_claim({"parent_kind": "other"})),
            ["invalid_status", "invalid_basis", "invalid_parent_kind"],
        )
        weak = ep.grade_epistemic_claim({"status": "documented", "basis": "inferred", "citations": ["S1"]})
        self.assertEqual(weak["effective_status"], "candidate")
        dna = ep.grade_epistemic_claim({"status": "verified", "basis": "dna_only", "citations": ["S1"]})
        self.assertTrue(dna["valid"])
        self.assertEqual(codes(dna), ["dna_only_requires_documentary_corroboration"])

    def test_verifier_disagreement_and_downgrades(self):
        claim = {"author_id": "A", "status": "documented", "basis": "primary_record", "citations": ["S1"]}
        packet = {"verifier_id": "B", "blind": True, "checked_citations": ["S1"]}
        with self.assertRaises(ValueError):
            ep.evaluate_blind_verification(claim, [])
        for extra, expected in [
            ({"verdict": "confirm", "discrepancies": ["D1"]}, "disputed"),
            ({"verdict": "downgrade", "recommended_status": "likely"}, "likely"),
            ({"verdict": "downgrade", "recommended_status": "verified"}, "candidate"),
        ]:
            result = ep.evaluate_blind_verification(claim, packet | extra)
            self.assertFalse(result["accepted"])
            self.assertEqual(result["effective_status"], expected)
        invalid = ep.evaluate_blind_verification(claim, dict(packet, discrepancies=[{}]))
        self.assertCountEqual(codes(invalid), ["invalid_verdict", "invalid_discrepancies"])

    def test_merge_needs_independent_facts(self):
        entry = {"candidate_a": {}, "candidate_b": {}, "ruling": "same_person"}
        for facts in (["F1", " F1 "], ["F1", None], "F1"):
            with self.subTest(facts=facts):
                result = ep.evaluate_disambiguation(dict(entry, matching_facts=facts))
                self.assertEqual(result["recommended_ruling"], "unresolved")
                self.assertEqual(result["matching_fact_count"], 1)
        matched = dict(entry, matching_facts=["F1", "F2"])
        self.assertTrue(ep.evaluate_disambiguation(matched)["valid"])
        matched.update(candidate_a={"death_year": 1700}, candidate_b={"death_year": 1703})
        self.assertIn("unexplained_conflict_on_merge", codes(ep.evaluate_disambiguation(matched)))
        distinct = ep.evaluate_disambiguation(dict(entry, ruling="distinct"))
        self.assertEqual(codes(distinct), ["no_distinguishing_evidence"])

    def test_empty_and_invalid_search_entries(self):
        self.assertEqual(ep.summarize_negative_coverage([])["exhausted_pct"], 0)
        for entries in ({}, [None], [{"status": "unknown"}], [{"hits": True}], [{"hits": -1}]):
            with self.assertRaises(ValueError):
                ep.summarize_negative_coverage(entries)

    def test_null_explanation_is_not_a_resolution(self):
        case = {
            "candidate_a": {},
            "candidate_b": {},
            "ruling": "same_person",
            "matching_facts": ["F1", "F2"],
            "conflicting_facts": "G1",
            "conflict_explanation": None,
        }
        result = ep.evaluate_disambiguation(case)
        self.assertEqual(result["recommended_ruling"], "unresolved")
        self.assertEqual(result["conflicting_facts"], ["G1"])
        self.assertTrue(ep.evaluate_disambiguation(dict(case, conflicting_facts=[None]))["valid"])

    def test_delta_preview_matches_commit(self):
        base = {"people": {"P0002": {}}, "sources": {"S0007": {}}}
        delta = {
            "operations": [
                {"op": "add_person", "name": "MARKER"},
                {"op": "add_source", "title": "INDEX"},
                {
                    "op": "add_claim",
                    "status": "documented",
                    "basis": "primary_record",
                    "citations": ["S0008"],
                },
                {"op": "link_parent", "child_id": "P0003", "parent_id": "P0002"},
            ]
        }
        preview = ep.apply_atomic_delta(base, delta, dry_run=True)
        self.assertIsNone(preview["snapshot"])
        result = ep.apply_atomic_delta(base, delta, expected_revision=preview["base_revision"])
        self.assertTrue(result["applied"])
        self.assertEqual(result["allocated_ids"], ["P0003", "S0008", "C0001"])
        self.assertEqual(preview["new_revision"], ep.compute_revision(result["snapshot"]))
        self.assertNotIn("P0003", base["people"])

    def test_invalid_claim_citations_roll_back_prior_operations(self):
        ops = [
            {"op": "add_source", "title": "INDEX"},
            {"op": "add_claim", "status": "verified", "basis": "primary_record", "citations": "S0001"},
        ]
        result = ep.apply_atomic_delta({}, {"operations": ops})
        self.assertFalse(result["applied"])
        self.assertEqual(codes(result), ["invalid_citations_field"])
        self.assertEqual(result["new_revision"], ep.compute_revision({}))
        self.assertEqual(result["allocated_ids"], [])

    def test_invalid_batch_accumulates_errors(self):
        base = {"people": {"P1": {}, "P2": {}}, "sources": {"S1": {}}, "claims": {"C1": {}}}
        link = {"op": "link_parent", "child_id": "P1", "parent_id": "P2"}
        ops = [
            None,
            {},
            {"op": "add_person", "id": "P1"},
            {"op": "add_source", "id": "S1"},
            {"op": "add_source"},
            {"op": "add_claim", "claim_id": "C1"},
            {"op": "add_claim"},
            dict(link, citations="S1"),
            dict(link, parent_id="P3"),
            dict(link, parent_id="P1"),
            dict(link, status="documented", basis="primary_record"),
        ]
        result = ep.apply_atomic_delta(base, {"operations": ops})
        self.assertFalse(result["applied"])
        self.assertCountEqual(
            codes(result),
            [
                "invalid_op",
                "unsupported_op",
                "duplicate_person_id",
                "duplicate_source_id",
                "missing_source_title",
                "duplicate_claim_id",
                "invalid_status",
                "invalid_basis",
                "invalid_citations_field",
                "broken_link_reference",
                "parent_cycle_detected",
                "missing_citations_for_high_status",
            ],
        )
        for snapshot, delta in (([], {}), ({}, {"operations": []})):
            with self.assertRaises(ValueError):
                ep.apply_atomic_delta(snapshot, delta)

    def test_priority_breaks_utilization_ties_and_cooldown_expires(self):
        providers = [
            {"name": "A", "used_pct": 20},
            {"name": "B", "used_pct": 20, "priority": 1, "cooldown_until_epoch": 10},
        ]
        for now, name in [(9, "A"), (10, "B")]:
            self.assertEqual(
                ep.evaluate_subscription_headroom(providers, now_epoch=now)["recommended_provider"], name
            )
        for invalid in (
            {},
            [None],
            [{"used_pct": False}],
            [{"cap_pct": 0}],
            [{"cooldown_until_epoch": -1}],
            [{"priority": True}],
        ):
            with self.assertRaises(ValueError):
                ep.evaluate_subscription_headroom(invalid)
        with self.assertRaises(ValueError):
            ep.evaluate_subscription_headroom([], default_cap_pct=101)


class IntegrationTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.lock = self.root / "integration.lock"

    def test_concurrent_holders_observe_one_winner(self):
        start = Barrier(4)

        def acquire(marker):
            start.wait(timeout=10)
            return ep.acquire_integration_lock(self.lock, marker, now_epoch=100)

        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(acquire, "ABCD"))
        winners = [item for item in results if item["acquired"]]
        self.assertEqual(len(winners), 1)
        self.assertEqual({item["holder"] for item in results}, {winners[0]["holder"]})
        self.assertTrue(ep.release_integration_lock(self.lock, winners[0]["token"])["released"])
        self.assertEqual(
            ep.release_integration_lock(self.lock, winners[0]["token"])["reason"], "lock_not_found"
        )

    def test_corrupt_lock_waits_for_ttl_before_recovery(self):
        for data in (b'{"expires_at":null}', b"", b"\xff"):
            with self.subTest(data=data):
                self.lock.write_bytes(data)
                now = self.lock.stat().st_mtime
                result = ep.acquire_integration_lock(self.lock, "A", ttl_seconds=5, now_epoch=now)
                self.assertTrue(result["corrupt_lock"])
                self.assertFalse(result["acquired"])
                self.assertEqual(self.lock.read_bytes(), data)
                if data != b'{"expires_at":null}':
                    self.assertEqual(ep.release_integration_lock(self.lock, "T")["reason"], "corrupt_lock")
                recovered = ep.acquire_integration_lock(self.lock, "A", ttl_seconds=5, now_epoch=now + 6)
                self.assertTrue(recovered["recovered_corrupt"])
                self.assertTrue(ep.release_integration_lock(self.lock, recovered["token"])["released"])

    def test_lock_expiry_must_be_representable(self):
        for now, ttl in ((1e308, 1e308), (1, 10**400), (1e20, 0.01)):
            with self.subTest(now=now), self.assertRaises(ValueError):
                ep.acquire_integration_lock(self.lock, "A", ttl_seconds=ttl, now_epoch=now)
            self.assertFalse(self.lock.exists())
        self.lock.write_text('{"expires_at":' + str(10**400) + "}", encoding="utf-8")
        result = ep.acquire_integration_lock(self.lock, "A", now_epoch=self.lock.stat().st_mtime)
        self.assertTrue(result["corrupt_lock"])
        self.assertFalse(result["acquired"])

    def test_failed_lock_publish_cleans_up(self):
        with (
            patch.object(ep.os, "replace", side_effect=OSError("publish failed")),
            self.assertRaisesRegex(OSError, "publish failed"),
        ):
            ep.acquire_integration_lock(self.lock, "A")
        self.assertFalse(self.lock.exists())
        self.assertEqual(list(self.root.glob("*.tmp")), [])
        with self.assertRaises(ValueError):
            ep.acquire_integration_lock(self.lock, " ")

    def note(self, filename, metadata, body=""):
        path = self.root / filename
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"---\n{metadata}\n---\n{body}", encoding="utf-8")

    def test_vault_nested_cross_references(self):
        self.note("sources/index.md", "type: source\nid: 42")
        self.note("A.md", "type: person\nid: P1\nname: 'A'\nbirth_date: 1700\nsources: 42")
        self.note(
            "B.md",
            "type: person\nname: B\n# comment\nparents: [A]\nbirth_year: 1724\n"
            "sources:\n  - 42\nchildren: []\nliving: false",
            "[[sources/index.md|INDEX]] [[P1#note]]",
        )
        self.note(".hidden/ignored.md", "")
        (self.root / "ignored.txt").touch()
        result = validate_markdown_vault(self.root, reference_year=2000)
        self.assertEqual(result["issues"], [])
        self.assertEqual((result["notes_checked"], result["people_count"]), (3, 2))

    def test_self_parent_by_filename_matches_id(self):
        self.note("A.md", "type: person\nid: P1\nname: A\ndeceased: true\nparents: A")
        self.assertIn("self_parent", codes(validate_markdown_vault(self.root)))

    def test_vault_cycle_chronology_and_duplicates(self):
        self.note("A.md", "type: person\nname: A\nparents: B\nbirth_year: 1700\ndeath_year: 1699")
        self.note(
            "B.md",
            "type: person\nname: B\nparents: A\nbirth_year: 1705\ndeath_year: 1821\n"
            "confidence: other\nsources: [missing]\nchildren: [A, A]",
        )
        self.note("C.md", "type: person\nname: null\ndeceased: true\nparents: C")
        self.note("D.md", "type: context\nid: B")
        self.note("E.md", "id: E")
        (self.root / "F.md").write_text("---\nid: F", encoding="utf-8")
        (self.root / "G.md").touch()
        result = validate_markdown_vault(self.root)
        self.assertEqual(codes(result).count("missing_frontmatter"), 2)
        self.assertEqual(codes(result).count("ancestor_cycle"), 2)
        for code in (
            "death_before_birth",
            "implausible_lifespan",
            "invalid_confidence",
            "broken_source_link",
            "duplicate_child_link",
            "missing_person_name",
            "self_parent",
            "duplicate_note_id",
            "missing_note_type",
            "implausible_parent_age",
        ):
            self.assertIn(code, codes(result))

    def test_vault_limits_and_directory_errors(self):
        self.note("A.md", "type: context")
        for option in ("max_files", "max_file_bytes", "max_total_bytes", "living_cutoff_years"):
            with self.assertRaisesRegex(ValueError, option):
                validate_markdown_vault(self.root, **{option: 0})
        for name in ("A.md", "missing"):
            with self.assertRaises(FileNotFoundError):
                validate_markdown_vault(self.root / name)
