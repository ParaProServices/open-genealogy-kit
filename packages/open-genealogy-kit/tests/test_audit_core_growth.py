"""Audit of the core library: the work grows with the input, not with its square.

All people are invented. A limit in seconds fails on a busy machine and passes on a fast one. So these tests compare
an input with four times as much of the same kind: sound code needs about four times as much time or memory, and code
that looks at every pair needs sixteen times as much. The large export case also checks that both operations process the
whole file.
"""

from __future__ import annotations

import json
import tempfile
import time
import timeit
import tracemalloc
import unittest
from collections.abc import Callable
from functools import cache
from pathlib import Path
from typing import Any
from unittest.mock import patch

from open_genealogy import gedcom as gedcom_module
from open_genealogy.atlas import build_atlas_payload
from open_genealogy.epistemic import apply_atomic_delta
from open_genealogy.gedcom import GedcomTree, decode_gedcom, diff_trees, parse_gedcom, validate_gedcom
from open_genealogy.pii_guard import check_zero_name_outbound, scan_text_for_pii
from open_genealogy.privacy import redact_tree
from open_genealogy.vault_validator import validate_markdown_vault

Work = Callable[[], Any]


RUNS = 5  # of every measurement, so that both halves of a comparison are filtered alike
RUN_BUDGET = 5.0  # seconds, a guard against a case far slower than any here -- not a per-case setting


def seconds(work: Work) -> float:
    """The fastest of RUNS runs: other programs can only slow a run down, so the fastest is the truest.

    Both halves of a comparison get the same number of runs. The budget was one second, and the large
    half reaches a budget first because its runs are the longer ones: on a busy machine it was measured
    from fewer runs than the small half, so the small number was the better filtered of the two and the
    ratio between them rose even where the code was linear. The guard that remains is far above any
    case here, so it bounds a pathological one without deciding an ordinary one. This costs more runs
    on a busy machine, which is the trade: a suite that reds at random costs every later reader more.
    """
    runs: list[float] = []
    while len(runs) < RUNS and sum(runs) < RUN_BUDGET:
        start = time.perf_counter()
        work()
        runs.append(time.perf_counter() - start)
    return min(runs)


def cpu_seconds(work: Work) -> float:
    """Large exports take long enough to measure CPU time. Exclude scheduling delays and cyclic GC pauses."""
    return min(timeit.repeat(work, timer=time.process_time, repeat=3, number=1))


def memory(work: Work) -> int:
    """The most memory that ``work`` held at one time, in bytes."""
    tracemalloc.start()
    try:
        work()
        return tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()


def answer(work: Work) -> int:
    """The length of the answer."""
    return len(json.dumps(work()))


NOISE = {seconds: 0.05, cpu_seconds: 0.05, memory: 100_000, answer: 0}  # what a busy machine or a cache may add


def word(i: int) -> str:
    return "".join(chr(97 + i // 26**k % 26) for k in range(3)).capitalize()


def person(i: int, name: str, *lines: str, born: int | None = 1850, died: int | None = 1910) -> list[str]:
    birth = ["1 BIRT", f"2 DATE {born}"] if born else []
    return [f"0 @I{i}@ INDI", f"1 NAME {name}", *birth, *(["1 DEAT", f"2 DATE {died}"] if died else []), *lines]


def tree(records: list[list[str]]) -> GedcomTree:
    return parse_gedcom(
        "\n".join(["0 HEAD", "1 GEDC", "2 VERS 5.5.1", *(line for record in records for line in record), "0 TRLR"])
    )


def redaction(records: list[list[str]]) -> Work:
    people = tree(records)
    return lambda: redact_tree(people, reference_year=2026)


def validation(records: list[list[str]]) -> Work:
    people = tree(records)
    return lambda: validate_gedcom(people, reference_year=2026)


def comparison(records: list[list[str]], other_records: list[list[str]]) -> Work:
    people, others = tree(records), tree(other_records)
    return lambda: diff_trees(people, others, reference_year=2026)


class MeasurementTests(unittest.TestCase):
    """The harness itself, because a comparison is only as sound as the two numbers it compares."""

    def test_a_quick_and_a_slow_measurement_get_the_same_number_of_runs(self):
        """The budget in seconds was reached by the large half of a comparison first, its runs being the
        longer ones: on a busy machine it was measured from fewer runs than the small half, so the small
        number was the better filtered of the two and the ratio between them rose where the code was
        linear. Two of the tests below then failed at random rather than on a regression.
        """
        counted = {}
        for label, pause in (("quick", 0.0), ("slow", 0.34)):
            runs = []

            def work(runs=runs, pause=pause):
                runs.append(1)
                time.sleep(pause)

            seconds(work)
            counted[label] = len(runs)
        self.assertEqual(
            counted["quick"],
            counted["slow"],
            f"a quick measurement ran {counted['quick']} times and a slow one {counted['slow']}",
        )
        self.assertGreaterEqual(counted["slow"], 3, "and a slow measurement is still the fastest of several runs")


class GrowthTests(unittest.TestCase):
    def assert_linear(self, measure: Callable[[Work], float], work_for: Callable[[int], Work], size: int) -> None:
        small, large = measure(work_for(size)), measure(work_for(4 * size))
        limit = 8 * small + NOISE[measure]
        self.assertLess(large, limit, f"{measure.__name__}: {small} for {size}, {large} for {4 * size}")

    def test_large_linked_exports(self) -> None:
        """Measure validation and comparison separately, with file I/O and parsing outside both timers."""

        @cache
        def exports(size: int) -> tuple[GedcomTree, GedcomTree]:
            lines = ["0 HEAD", "1 GEDC", "2 VERS 5.5.1", "0 @S1@ SOUR", "1 TITL Synthetic register"]
            for i in range(size // 2):
                surname = f"/{word(i)}branch/"
                lines.extend(person(2 * i, f"First {surname}", f"1 FAMS @F{i}@", "1 SOUR @S1@", born=1800, died=1860))
                lines.extend(person(2 * i + 1, f"Second {surname}", f"1 FAMC @F{i}@", "1 SOUR @S1@", born=1830, died=1890))
                lines.extend([f"0 @F{i}@ FAM", f"1 HUSB @I{2 * i}@", f"1 CHIL @I{2 * i + 1}@"])
            with tempfile.TemporaryDirectory() as folder:
                path = Path(folder, "synthetic.ged")
                path.write_text("\n".join([*lines, "0 TRLR"]), encoding="utf-8", newline="\n")
                text = decode_gedcom(path.read_bytes())
            # Identifiers belong to one export. Match the people even when every family and person is rekeyed.
            return parse_gedcom(text), parse_gedcom(text.replace("@I", "@P").replace("@F", "@G"))

        def validate(size: int) -> Work:
            left, _ = exports(size)

            def run() -> None:
                report = validate_gedcom(left, reference_year=2026)
                self.assertEqual(report["summary"]["individuals"], size)
                self.assertEqual(report["summary"]["families"], size // 2)
                self.assertFalse(report["issues"], report["summary"])

            return run

        def compare(size: int) -> Work:
            left, right = exports(size)

            def run() -> None:
                result = diff_trees(left, right, reference_year=2026)
                self.assertFalse(result["truncated"])
                self.assertEqual(result["summary"]["matched_count"], size)

            return run

        for operation in (validate, compare):
            with self.subTest(operation=operation.__name__):
                self.assert_linear(cpu_seconds, operation, 2_500)  # 2,500 and 10,000 people

    def test_validation_of_namesakes(self) -> None:
        """1,000 people called John Smith made 499,500 issues."""

        def namesakes(n: int) -> Work:
            return validation([person(i, "John /Smith/") for i in range(n)])

        self.assert_linear(answer, namesakes, 100)
        self.assert_linear(memory, namesakes, 100)

    def test_validation_of_many_circles_in_one_line(self) -> None:
        """Every circle was written out with all its people."""

        def circles(n: int) -> Work:
            line = [person(i, f"{word(i)} /Quill/", f"1 FAMC @F{i}@", born=None) for i in range(n)]
            families = [[f"0 @F{i}@ FAM", f"1 HUSB @I{(i + 1) % n}@", f"1 CHIL @I{i}@"] for i in range(n)]
            shortcuts = [[f"0 @S{i}@ FAM", f"1 HUSB @I{i}@", f"1 CHIL @I{n - 1}@"] for i in range(1, n // 2)]
            return validation(line + families + shortcuts)

        self.assert_linear(answer, circles, 100)

    def test_redaction_of_unusual_families_and_names(self) -> None:
        def living_spouses(n: int) -> Work:
            return redaction([person(i, f"{word(i)} /{word(7 * i)}zz/", "1 FAMS @F1@", born=1990, died=None) for i in range(n)])

        def long_name(n: int) -> Work:
            name = " ".join(map(word, range(n))) + " /" + " ".join(word(9999 - i) for i in range(n)) + "/"
            return redaction([person(1, name, born=1990, died=None), person(2, "Edgar /Quill/", "1 NOTE A smith.")])

        def half_living_children(n: int) -> Work:
            return redaction(
                [
                    person(
                        i,
                        f"{word(i)} /Quill/",
                        "1 FAMC @F1@",
                        "1 NOTE A smith.",
                        **({"born": 1990, "died": None} if i % 2 else {}),
                    )
                    for i in range(n)
                ]
            )

        def one_man_in_many_families(n: int) -> Work:
            families = [[f"0 @F{i}@ FAM", "1 HUSB @I0@"] for i in range(n)]
            words = " farm ".join(map(word, range(n)))
            return redaction(
                [person(0, "Edgar /Quill/", f"1 NOTE {words}"), person(1, "Tamsin /Quill/", born=1990, died=None), *families]
            )

        def many_partners_with_survivors(n: int) -> Work:
            family = ["0 @F1@ FAM", *["1 NOTE He was survived by three sons."] * n]
            return redaction(
                [person(i, f"{word(i)} /Quill/", "1 FAMS @F1@", born=1800, died=1860) for i in range(n)] + [family]
            )

        def names_without_spaces(n: int) -> Work:
            living = [person(i, f"\u5c0f{chr(0x4E00 + i)} /\u738b/", born=1990, died=None) for i in range(1, n)]
            return redaction([*living, person(0, "Edgar /Quill/", "1 NOTE " + "\u738b\u5c0f, " * 40 * n)])

        for work_for, measure, size in (
            (living_spouses, memory, 50),
            (long_name, memory, 50),
            (half_living_children, seconds, 300),
            (one_man_in_many_families, memory, 100),
            (many_partners_with_survivors, seconds, 40),
            (names_without_spaces, seconds, 150),
        ):
            with self.subTest(work_for.__name__):
                self.assert_linear(measure, work_for, size)

    def test_redaction_of_many_living_people_and_notes(self) -> None:
        """Each living name was looked for in each note: 10 seconds for 2,000 people and 100 notes."""

        def notes_beside_living(n: int) -> Work:
            note = "1 NOTE " + "the farm in the valley was sold to a neighbour " * 40
            living = [person(i, f"{word(i)} /{word(i)}quill/", born=1990, died=None) for i in range(n)]
            return redaction([*living, person(n, "Edgar /Quill/", *[note] * (n // 20))])

        self.assert_linear(seconds, notes_beside_living, 250)

    def test_long_runs_of_accents(self) -> None:
        """Python sorts the accents on one letter, and needs quadratic time for a long run."""

        def accents(n: int) -> Work:
            note = "1 NOTE Ze" + "\u0301\u0323" * n
            return redaction([person(0, "Edgar /Quill/", note), person(1, "Tamsin /Quill/", born=1990, died=None)])

        self.assert_linear(seconds, accents, 8000)

    def test_one_person_with_very_many_lines(self) -> None:
        def names_and_notes(n: int) -> Work:
            lines = [
                line for i in range(n) for line in (f"1 NAME {word(i)} /{word(7 * i)}/", f"1 NOTE Note {i}", f"2 SOUR @S{i}@")
            ]
            text = "\n".join(["0 HEAD", *person(0, "Edgar /Quill/", *lines), "0 TRLR"])
            return lambda: parse_gedcom(text)

        def families_of_one_man(n: int) -> Work:
            families = [[f"0 @F{i}@ FAM", "1 HUSB @I0@"] for i in range(n)]
            return redaction([person(0, "Edgar /Quill/"), *families])

        for work_for, size in ((names_and_notes, 2000), (families_of_one_man, 3000)):
            with self.subTest(work_for.__name__):
                self.assert_linear(seconds, work_for, size)

    def test_comparison_of_many_namesakes(self) -> None:
        def nameless(n: int) -> Work:
            records = [person(i, "//", "1 DEAT Y", born=None, died=None) for i in range(n)]
            return comparison(records, records)

        def without_dates(n: int) -> Work:
            records = [person(i, "Unknown //", "1 DEAT Y", born=None, died=None) for i in range(n)]
            return comparison(records, records)

        def with_other_dates(n: int) -> Work:
            ours, theirs = (
                [person(i, "John /Smith/", born=1000 + years + i % 800, died=1060 + 3 * years + i % 700) for i in range(n)]
                for years in (0, 3)
            )
            return comparison(ours, theirs)

        for work_for in (nameless, without_dates, with_other_dates):
            with self.subTest(work_for.__name__):
                self.assert_linear(seconds, work_for, 400)

    def test_a_person_is_not_compared_with_every_namesake_in_the_other_tree(self) -> None:
        """Names are indexed by sound, so a tree of people who sound alike put them all in one entry.

        Each person of the other tree was then compared with all of them. Counted rather than timed: at
        the published code this was 2,500 comparisons for 50 people against 50, 10,000 for 100 and
        33,400 for 200 -- the square of the tree, exactly.
        """

        def alike(n: int, year_base: int, parent: str, surname: str, given: str) -> list[list[str]]:
            # Smith and Smyth share a Soundex code and so do Jon and John, so every pair is a candidate;
            # the years are far enough apart and the parents different enough that none is ever a match,
            # which is the case that makes the whole index entry be read for every person.
            return [
                record
                for i in range(n)
                for record in (
                    person(i, f"{given} /{surname}/", f"1 FAMC @F{i}@", born=year_base + i, died=year_base + 60 + i),
                    [f"0 @F{i}@ FAM", f"1 HUSB @P{i}@", f"1 CHIL @I{i}@"],
                    person(1000 + i, f"Pa /{parent}{i}/", born=800, died=860),
                )
            ]

        def comparisons(n: int, **options: Any) -> int:
            counted = 0
            real = gedcom_module._match_score

            def counting(a: Any, b: Any) -> int:
                nonlocal counted
                counted += 1
                return real(a, b)

            ours = tree(alike(n, 1000, "Quill", "Smith", "Jon"))
            theirs = tree(alike(n, 1400, "Rook", "Smyth", "John"))
            with patch.object(gedcom_module, "_match_score", counting):
                diff_trees(ours, theirs, reference_year=2026, **options)
            return counted

        small, large = comparisons(50, max_candidates=20), comparisons(200, max_candidates=20)
        self.assertLess(large, 8 * small, f"{small} comparisons for 50 people, {large} for 200")
        self.assertLessEqual(large, 200 * 20, "nobody is compared with more candidates than the ceiling allows")

    def test_a_comparison_that_was_cut_short_says_so(self) -> None:
        def pair(n: int) -> tuple[GedcomTree, GedcomTree]:
            return (
                tree([person(i, "Jon /Smith/", born=1000 + i, died=1060 + i) for i in range(n)]),
                tree([person(i, "John /Smyth/", born=1400 + i, died=1460 + i) for i in range(n)]),
            )

        ours, theirs = pair(40)
        self.assertTrue(diff_trees(ours, theirs, reference_year=2026, max_candidates=5)["truncated"])
        # The control: below the ceiling nothing is cut, and the answer says that too.
        full = diff_trees(ours, theirs, reference_year=2026)
        self.assertFalse(full["truncated"])
        self.assertEqual(full["summary"], diff_trees(ours, theirs, reference_year=2026, max_candidates=1000)["summary"])

    def test_a_ceiling_of_nought_is_refused(self) -> None:
        ours = tree([person(1, "Jon /Smith/")])
        with self.assertRaises(ValueError) as raised:
            diff_trees(ours, ours, reference_year=2026, max_candidates=0)
        self.assertIn("max_candidates", str(raised.exception))

    def test_atlas_of_people_from_one_place(self) -> None:
        """Each person was looked for among all the others who were born at the same place."""

        class Xref(str):
            compared = 0
            __hash__ = str.__hash__

            def __eq__(self, other: object) -> bool:
                Xref.compared += 1
                return str.__eq__(self, other)

        def comparisons(n: int) -> int:
            people = tree([person(i, f"{word(i)} /Quill/", "1 BIRT", "2 PLAC Tulsa", born=None) for i in range(n)])
            people.individuals = {Xref(xref): record for xref, record in people.individuals.items()}
            Xref.compared = 0
            build_atlas_payload(people, redact_living=False, reference_year=2026)
            return Xref.compared

        self.assertLess(comparisons(400), 8 * comparisons(100))

    def test_new_people_without_ids(self) -> None:
        """All ids were read again for each new one."""

        def additions(n: int) -> Work:
            operations = [{"op": "add_person", "name": "Casey"}] * n
            return lambda: apply_atomic_delta({"people": {}}, {"operations": operations})

        self.assert_linear(seconds, additions, 500)

    def test_outbound_check_with_a_long_name(self) -> None:
        def long_name(n: int) -> Work:
            name = " ".join(map(word, range(n)))
            return lambda: check_zero_name_outbound("https://example.org/", {"place": "Tulsa"}, [name])

        self.assert_linear(memory, long_name, 100)

    def test_scan_of_long_runs(self) -> None:
        for unit in ("a.", "\n", "a@"):

            def runs(n: int, unit: str = unit) -> Work:
                return lambda: scan_text_for_pii(unit * n, denylist=["Casey Rivera"])

            with self.subTest(unit):
                self.assert_linear(seconds, runs, 2500)

    def test_scan_of_many_addresses_beside_placeholders(self) -> None:
        """Each address was compared with each placeholder: 600 KB of them, with one tag, took 17 seconds."""

        def one_domain(i: int) -> str:
            return f"{word(i)}{i}@example.com {word(i)}{i}@family.test"

        def many_domains(i: int) -> str:
            return f"noreply@{word(i)}{i}.test {word(i)}@{word(i)}{i}.test"

        for pair in (one_domain, many_domains):

            def text(n: int, pair: Callable[[int], str] = pair) -> Work:
                page = "<br>" + "\n".join(map(pair, range(n)))
                return lambda: scan_text_for_pii(page)

            with self.subTest(pair.__name__):
                self.assert_linear(seconds, text, 2_500)

        def long_domain(n: int) -> Work:
            page = "<br>support@example.com jane@" + "a." * n + "test"
            return lambda: scan_text_for_pii(page)

        self.assert_linear(seconds, long_domain, 20_000)

    def test_links_that_are_never_closed(self) -> None:
        """8,000 characters of "[[" kept the validator busy for 0.7 seconds, 60,000 for more than 20."""
        for before, unit, size in (("", "[[", 1000), ("", "[[a|", 1000), ("", "[[a\n", 1000), ("aliases: [", "[[,", 5000)):
            with self.subTest(before + unit), tempfile.TemporaryDirectory() as folder:

                def note(n: int, before: str = before, unit: str = unit, folder: str = folder) -> Work:
                    text = (
                        f"---\ntype: context\n{before}{unit * n}]\n---\n" if before else f"---\ntype: context\n---\n{unit * n}"
                    )
                    Path(folder, "note.md").write_text(text, encoding="utf-8")
                    return lambda: validate_markdown_vault(folder)

                self.assert_linear(seconds, note, size)


if __name__ == "__main__":
    unittest.main()
