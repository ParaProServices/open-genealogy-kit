"""Audit of the core library: evidence grading, namesakes, coverage log and the delta ledger.

All people and records are invented. Every test fails with the code before the fix.
"""

import io
import json
import os
import stat
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from open_genealogy import epistemic as ep
from open_genealogy.cli import main as cli_main
from open_genealogy.gedcom import parse_gedcom, search_people


def codes(result):
    return [issue["code"] for issue in result["issues"]]


class ClaimTests(unittest.TestCase):
    def test_empty_citations_are_no_citations(self):
        for citation in ({}, [], False, "n/a", "None", "-", {"source": "", "page": None}):
            with self.subTest(repr(citation)):
                result = ep.grade_epistemic_claim({"status": "verified", "basis": "primary_record", "citations": [citation]})
                self.assertEqual(
                    (result["valid"], result["effective_status"], result["citation_count"]), (False, "candidate", 0)
                )
        named = {"status": "verified", "basis": "primary_record", "citations": [{"source": "1880 census"}, 42, "S1", None]}
        self.assertEqual(ep.grade_epistemic_claim(named)["citation_count"], 3)

    def test_dna_alone_is_never_verified(self):
        claim = {"author_id": "a", "status": "verified", "basis": "dna_only", "citations": ["match list"]}
        self.assertEqual(ep.grade_epistemic_claim(claim)["effective_status"], "strongly_supported")
        packet = {"verifier_id": "b", "blind": True, "verdict": "confirm", "checked_citations": ["match list"]}
        self.assertEqual(ep.evaluate_blind_verification(claim, packet)["effective_status"], "strongly_supported")
        link = {
            "op": "link_parent",
            "child_id": "P1",
            "parent_id": "P2",
            "status": "verified",
            "basis": "dna_only",
            "citations": ["match list"],
        }
        result = ep.apply_atomic_delta({"people": {"P1": {}, "P2": {}}}, {"operations": [link]})
        self.assertEqual(codes(result), ["dna_only_requires_documentary_corroboration"])
        self.assertEqual(result["snapshot"]["people"]["P1"]["parents"][0]["effective_status"], "strongly_supported")

    def test_the_verifier_must_check_what_the_claim_cites(self):
        claim = {"author_id": "a", "status": "verified", "basis": "primary_record"}
        packet = {"verifier_id": "b", "blind": True, "verdict": "confirm"}
        result = ep.evaluate_blind_verification(
            claim | {"citations": ["1880 Census Sheet 4B"]}, packet | {"checked_citations": ["A shopping list"]}
        )
        self.assertEqual((result["accepted"], codes(result)), (False, ["checked_citations_not_in_claim"]))
        for cited, checked in (
            ("1880 Census Sheet 4B", "1880 U.S. Census, sheet 4B"),
            ({"id": "S1", "title": "Birth register"}, "s1"),
            ("Kirchenbuch M\u00fcnchen", "kirchenbuch munchen, 1712"),
        ):
            with self.subTest(checked):
                accepted = ep.evaluate_blind_verification(
                    claim | {"citations": [cited, "S9"]}, packet | {"checked_citations": [checked]}
                )
                self.assertTrue(accepted["accepted"])

    def test_confirming_with_a_lower_status_is_a_contradiction(self):
        claim = {"author_id": "a", "status": "verified", "basis": "primary_record", "citations": ["S1"]}
        packet = {
            "verifier_id": "b",
            "blind": True,
            "verdict": "confirm",
            "checked_citations": ["S1"],
            "recommended_status": "likely",
        }
        result = ep.evaluate_blind_verification(claim, packet)
        self.assertEqual((result["accepted"], result["effective_status"]), (False, "likely"))
        self.assertEqual(codes(result), ["confirm_with_lower_status"])
        self.assertTrue(ep.evaluate_blind_verification(claim, packet | {"recommended_status": "verified"})["accepted"])


class VerifierCitationReadingTests(unittest.TestCase):
    """The citations a verifier checked are read once, not once for every citation the claim rests on.

    The check asks whether any checked citation repeats the wording of one the claim cites. Written as
    a single comprehension over both lists, the inner list is rebuilt for every entry of the outer one,
    so a claim that rests on many citations reads the verifier's list that many times over. All records
    here are invented. The verdicts are pinned as well, because the only safe version of this repair is
    one that changes nothing about what the check decides.
    """

    def _case(self, n):
        """A claim resting on n citations, and a verifier who checked n others, none of them its own."""
        claim = {
            "author_id": "a",
            "status": "verified",
            "basis": "primary_record",
            "citations": [f"Parish register, volume {i}, entry {i}." for i in range(n)],
        }
        packet = {
            "verifier_id": "b",
            "blind": True,
            "verdict": "confirm",
            "checked_citations": [f"Land patent, certificate {i}, page {i}." for i in range(n)],
        }
        return claim, packet

    def _list_readings(self, n):
        """How many whole lists of citations were read, for a claim and a packet of n citations each."""
        real = ep._word_sets
        calls = 0

        def counting(value):
            nonlocal calls
            if isinstance(value, (list, tuple, dict)):
                calls += 1
            return real(value)

        ep._word_sets = counting
        try:
            ep.evaluate_blind_verification(*self._case(n))
        finally:
            ep._word_sets = real
        return calls

    def test_the_checked_citations_are_not_reread_for_every_citation_the_claim_rests_on(self):
        # A count, not a clock: the same number on every machine. Reading each list once does not
        # depend on how long the other one is; rebuilding the inner list per entry does.
        few, many = self._list_readings(50), self._list_readings(200)
        self.assertEqual(many, few, f"{many} whole-list readings at 200 citations against {few} at 50")

    def test_the_verdict_on_citations_that_do_not_overlap_is_unchanged(self):
        result = ep.evaluate_blind_verification(*self._case(12))
        self.assertEqual((result["accepted"], codes(result)), (False, ["checked_citations_not_in_claim"]))

    def test_the_verdict_when_one_checked_citation_is_the_claims_own_is_unchanged(self):
        claim, packet = self._case(12)
        packet["checked_citations"].append(claim["citations"][7])
        self.assertTrue(ep.evaluate_blind_verification(claim, packet)["accepted"])


class NamesakeTests(unittest.TestCase):
    def rule(self, a, b, **entry):
        entry = {"candidate_a": a, "candidate_b": b, "ruling": "same_person", "matching_facts": ["F1", "F2"]} | entry
        return ep.evaluate_disambiguation(entry)

    def test_dates_written_as_text_are_compared(self):
        for a, b in (
            ({"birth_year": "1800"}, {"birth_year": "1850"}),
            ({"birth_date": "4 MAY 1800"}, {"birth_year": 1850}),
            ({"birth": {"date": "BEF 1800"}}, {"birth_date": "1850-05-04"}),
            ({"death_date": "1845"}, {"death_date": "AFT 1850"}),
        ):
            with self.subTest(f"{a} {b}"):
                self.assertEqual(codes(self.rule(a, b)), ["unexplained_conflict_on_merge"])

    def test_nobody_is_born_after_his_own_death(self):
        result = self.rule({"death_year": 1845}, {"birth_year": 1850})
        self.assertEqual(result["recommended_ruling"], "unresolved")
        self.assertEqual(result["conflicting_facts"], ["death_before_birth: a died 1845, b was born 1850"])

    def test_an_unreadable_date_is_reported(self):
        result = self.rule({"birth_year": "eighteen hundred"}, {"birth_year": 1850})
        self.assertEqual((result["valid"], codes(result)), (True, ["unreadable_date"]))

    def test_one_fact_written_twice_counts_once(self):
        for facts in (["Same spouse", "same spouse."], ["same spouse", "n/a"]):
            with self.subTest(facts):
                result = self.rule({}, {}, matching_facts=facts)
                self.assertEqual((result["matching_fact_count"], result["valid"]), (1, False))


CLAIM = {"author_id": "a", "status": "verified", "basis": "primary_record", "citations": ["S1"]}
PACKET = {"verifier_id": "b", "blind": True, "verdict": "confirm", "checked_citations": ["S1"]}


class FieldNameTests(unittest.TestCase):
    """A name that is skipped without a word changes the answer."""

    def test_a_wrong_name_is_refused(self):
        self.assertTrue(ep.evaluate_blind_verification(CLAIM, PACKET)["accepted"])
        same_person = {"ruling": "same_person", "matching_facts": ["one farm", "one wife"]}
        for name, call in (
            ("disagreements", lambda: ep.evaluate_blind_verification(CLAIM, PACKET | {"disagreements": ["another father"]})),
            ("parent_type", lambda: ep.grade_epistemic_claim(CLAIM | {"parent_type": "adoptive"})),
            (
                "born",
                lambda: ep.evaluate_disambiguation(
                    {"candidate_a": {"born": 1850}, "candidate_b": {"birth_year": 1900}} | same_person
                ),
            ),
            (
                "conflicts",
                lambda: ep.evaluate_disambiguation(
                    {"candidate_a": {}, "candidate_b": {}, "conflicts": ["two wives"]} | same_person
                ),
            ),
            ("results", lambda: ep.summarize_negative_coverage([{"status": "exhausted", "results": 3}])),
            (
                "cooldown_until",
                lambda: ep.evaluate_subscription_headroom([{"name": "x", "used_pct": 5, "cooldown_until": 9e9}], now_epoch=1),
            ),
            (
                "expected_revision",
                lambda: ep.apply_atomic_delta(
                    {}, {"expected_revision": "0" * 16, "operations": [{"op": "add_person", "name": "Ann"}]}
                ),
            ),
        ):
            with self.subTest(name), self.assertRaisesRegex(ValueError, rf"has unknown fields \['{name}'\]; expected only"):
                call()

    def test_a_delta_with_a_wrong_name_changes_nothing(self):
        base = {"people": {"P1": {}, "P2": {}}}
        for operation in (
            {"op": "link_parent", "child_id": "P1", "parent_id": "P2", "parent_type": "adoptive"},  # was stored as biological
            {"op": "add_person", "name": "Ann", "born": 1850},
            {"op": "add_source", "title": "Will", "cite": "Book 3"},
            {"op": "add_claim", "status": "likely", "basis": "dna_only", "parent_type": "adoptive"},
        ):
            with self.subTest(operation["op"]):
                result = ep.apply_atomic_delta(base, {"operations": [operation]})
                self.assertEqual((result["applied"], codes(result)), (False, ["unknown_field"]))

    def test_people_from_a_file_claims_from_a_ledger_and_remarks_are_accepted(self):
        tree = parse_gedcom(
            "0 @I1@ INDI\n1 NAME Ann /Ode/\n1 BIRT\n2 DATE 1850\n1 NOTE x\n2 RESN privacy\n0 @I2@ INDI\n1 NAME Ann /Ode/\n1 BIRT\n2 DATE 1900"
        )
        for one, other in (tree.individuals.values(), search_people(tree, "Ode", redact_living=False)["matches"]):
            result = ep.evaluate_disambiguation({"candidate_a": one, "candidate_b": other, "notes": "two graves"})
            self.assertIn("birth_year_gap:50y", result["conflicting_facts"][0])
        ledger = ep.apply_atomic_delta({}, {"operations": [{"op": "add_claim", "notes": "Ann was born here.", **CLAIM}]})[
            "snapshot"
        ]
        self.assertTrue(ep.evaluate_blind_verification(ledger["claims"]["C0001"], PACKET)["accepted"])


class LogTests(unittest.TestCase):
    def test_a_finished_search_closes_its_gap_and_counts_once(self):
        search = {"archive_id": "a", "query": "doe"}
        report = ep.summarize_negative_coverage(
            [
                search | {"status": "blocked_paywall"},
                search | {"status": "exhausted"},
                search | {"status": "exhausted"},
                {"archive_id": "b", "query": "doe", "status": "not_searched"},
                {"archive_id": "c", "query": "doe", "status": "partial"},
            ]
        )
        self.assertEqual([gap["index"] for gap in report["open_gaps"]], [3, 4])
        self.assertEqual(report["exhausted_pct"], 33.3)

    def test_a_provider_of_unknown_usage_is_not_recommended(self):
        with self.assertRaisesRegex(ValueError, r"providers\[0\].used_pct"):
            ep.evaluate_subscription_headroom([{"name": "new"}, {"name": "old", "used_pct": 5}])


class DeltaTests(unittest.TestCase):
    def test_a_parent_is_linked_once(self):
        base = {"people": {"P1": {}, "P2": {}}}
        link = {"op": "link_parent", "child_id": "P1", "parent_id": "P2"}
        result = ep.apply_atomic_delta(base, {"operations": [link, link]})
        self.assertEqual((result["ok"], codes(result)), (False, ["duplicate_parent_link"]))
        both = ep.apply_atomic_delta(base, {"operations": [link, link | {"parent_kind": "adoptive"}]})
        self.assertEqual(len(both["snapshot"]["people"]["P1"]["parents"]), 2)

    def test_unknown_research_stage(self):
        result = ep.apply_atomic_delta({}, {"operations": [{"op": "add_person", "name": "A", "research_status": "done"}]})
        self.assertEqual((result["ok"], codes(result)), (False, ["invalid_research_stage"]))

    def test_an_id_with_odd_digits_does_not_stop_a_delta(self):
        """``isdigit`` is true for a superscript two, but int() refuses it, as it refuses more than 4,300 digits."""
        for key in ("P\u00b2", "P" + "9" * 5000):
            with self.subTest(key[:4]):
                result = ep.apply_atomic_delta({"people": {key: {}}}, {"operations": [{"op": "add_person", "name": "A"}]})
                self.assertEqual(result["allocated_ids"], ["P0001"])

    def test_malformed_snapshots_are_reported_as_such(self):
        link = {"op": "link_parent", "child_id": "P1", "parent_id": "P2"}
        for people in ([], None, {"P1": "x", "P2": "y"}, {"P1": {"parents": "P2"}, "P2": {}}):
            with self.subTest(repr(people)), self.assertRaisesRegex(ValueError, "snapshot.people"):
                ep.apply_atomic_delta({"people": people}, {"operations": [link]})
        result = ep.apply_atomic_delta({"people": {"P1": {"parents": None}, "P2": {}}}, {"operations": [link]})
        self.assertEqual(len(result["snapshot"]["people"]["P1"]["parents"]), 1)


class LedgerFileTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.ledger = self.root / "ledger.json"
        self.ledger.write_text('{"people": {}, "note": "M\u00fcller"}', encoding="utf-8")

    def people(self):
        return {person["name"] for person in json.loads(self.ledger.read_text(encoding="utf-8"))["people"].values()}

    def delta(self, name, **fields):
        path = self.root / f"{name}.json"
        path.write_text(json.dumps({"operations": [{"op": "add_person", "name": name, **fields}]}), encoding="utf-8")
        return str(path)

    def run_cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            status = cli_main(["delta-apply", str(self.ledger), *args])
        return status, json.loads(out.getvalue() or err.getvalue())

    def test_the_command_updates_the_file_and_refuses_the_second_writer(self):
        revision = ep.compute_revision(json.loads(self.ledger.read_text(encoding="utf-8")))
        status, first = self.run_cli(self.delta("First"), "--expected-revision", revision)
        self.assertEqual((status, first["applied"], self.people()), (0, True, {"First"}))
        self.assertIn("M\u00fcller", self.ledger.read_text(encoding="utf-8"))
        self.assertEqual(first["new_revision"], ep.compute_revision(json.loads(self.ledger.read_text(encoding="utf-8"))))
        status, second = self.run_cli(self.delta("Second"), "--expected-revision", revision)
        self.assertEqual((status, second["applied"], second["error"]), (1, False, "occ_conflict"))
        self.assertEqual(self.people(), {"First"})

    def test_an_invalid_delta_is_a_failure_and_changes_nothing(self):
        before = self.ledger.read_bytes()
        status, result = self.run_cli(self.delta("A", research_status="done"))
        self.assertEqual((status, result["ok"], self.ledger.read_bytes()), (1, False, before))

    def test_concurrent_writers_lose_nothing(self):
        names = ["A", "B", "C", "D"]
        deltas = [self.delta(name) for name in names]
        start = threading.Barrier(len(names))

        def write(delta):
            start.wait(timeout=10)
            return cli_main(["delta-apply", str(self.ledger), delta])

        with redirect_stdout(io.StringIO()), ThreadPoolExecutor(len(names)) as pool:
            self.assertEqual(list(pool.map(write, deltas)), [0] * len(names))
        self.assertEqual(self.people(), set(names))
        self.assertEqual(list(self.root.glob("*.tmp")), [])

    def test_a_program_that_reads_the_file_only_delays_a_change(self):
        """Windows neither replaces nor removes a file that somebody has open: a virus scanner, or another agent."""
        lock = self.root / "x.lock"
        token = ep.acquire_integration_lock(lock, "A")["token"]
        for file, change in (
            (self.ledger, lambda: self.run_cli(self.delta("A"))[1]["ok"]),
            (lock, lambda: ep.release_integration_lock(lock, token)["released"]),
        ):
            with self.subTest(file.name):
                timer = threading.Timer(0.3, file.open("rb").close)
                timer.start()
                self.addCleanup(timer.join)
                self.assertTrue(change())
        self.assertEqual(self.people(), {"A"})

    def test_a_read_only_ledger_is_not_replaced(self):
        self.ledger.chmod(stat.S_IREAD)
        self.addCleanup(self.ledger.chmod, stat.S_IREAD | stat.S_IWRITE)
        if os.access(self.ledger, os.W_OK):
            self.skipTest("this user may write read-only files")
        status, result = self.run_cli(self.delta("A"))
        self.assertEqual((status, result["ok"], self.people()), (1, False, set()))

    @unittest.skipIf(os.name == "nt", "POSIX file modes")
    def test_the_file_mode_is_kept(self):
        self.ledger.chmod(0o600)
        self.run_cli(self.delta("A"))
        self.assertEqual((self.people(), stat.S_IMODE(self.ledger.stat().st_mode)), ({"A"}, 0o600))

    def test_the_file_behind_a_symlink_is_updated(self):
        link = self.root / "link.json"
        try:
            link.symlink_to(self.ledger)
        except OSError:
            self.skipTest("symlinks are not available")
        with redirect_stdout(io.StringIO()):
            cli_main(["delta-apply", str(link), self.delta("A")])
        self.assertTrue(link.is_symlink())
        self.assertEqual(self.people(), {"A"})

    @unittest.skipUnless(os.name == "nt", "Windows file locks")
    def test_a_lock_another_process_has_just_created_is_waited_for(self):
        import msvcrt

        fd = os.open(self.root / "x.lock.mutex", os.O_CREAT | os.O_RDWR)
        msvcrt.locking(fd, msvcrt.LK_LOCK, 1)

        def release():
            msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
            os.close(fd)

        timer = threading.Timer(0.3, release)
        timer.start()
        self.addCleanup(timer.join)
        self.assertTrue(ep.acquire_integration_lock(self.root / "x.lock", "A")["acquired"])


if __name__ == "__main__":
    unittest.main()
