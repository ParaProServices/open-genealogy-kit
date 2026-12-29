"""Reproducible GEDCOM mutations. Each subtest can be replayed from its seed."""

from __future__ import annotations

import json
import random
import unittest

from open_genealogy.gedcom import MAX_PARSE_WARNINGS, decode_gedcom, parse_gedcom, validate_gedcom


def damaged_lines(seed: int) -> list[str]:
    rng = random.Random(seed)
    lines = ["0 HEAD", "1 GEDC", f"2 VERS {rng.choice(('7.0', '5.5.1'))}", "0 @I1@ INDI", "1 FAMC not-a-pointer"]
    templates = (
        "0 @I1@ INDI",
        "1 NAME Béta /Testleaf/",
        "1 BIRT",
        "2 DATE BET 1800 AND 1801",
        "1 FAMC @F1@",
        "0 @F1@ FAM",
        "1 CHIL @I1@",
        "1 HUSB @I2@",
        "1 NOTE @@label",
        "2 CONT continued",
        "2 RESN privacy",
        "1 SOUR @S1@",
    )
    # Delete, replace or insert a span. Keep some intact lines so the parser has to recover.
    for _ in range(rng.randint(10, 60)):
        line = rng.choice(templates)
        if rng.choice((True, False)):
            start = rng.randrange(len(line) + 1)
            end = rng.randint(start, len(line))
            fragment = rng.choice(("", "@", " ", "\x00", "99 ", "\t", "\u2028", "☃", "@odd id@", "9" * 256))
            line = line[:start] + fragment + line[end:]
        lines.append(line)
    return [*lines, "0 @LAST@ INDI", "1 NAME Final /Fixture/", "0 TRLR"]


class MalformedInputTests(unittest.TestCase):
    def test_recovery_is_independent_of_line_endings_and_bom(self) -> None:
        for seed in range(100):
            with self.subTest(seed=seed):
                lines = damaged_lines(seed)
                tree = parse_gedcom("\n".join(lines))
                self.assertGreater(tree.warning_count, 0)
                self.assertEqual(tree.individuals["@LAST@"]["name"], "Final Fixture")
                self.assertEqual(len(tree.warnings), min(tree.warning_count, MAX_PARSE_WARNINGS))
                for ending in ("\r", "\r\n", "\n\r"):
                    data = ending.join(lines).encode("utf-8-sig")
                    self.assertEqual(parse_gedcom(decode_gedcom(data)), tree)
                report = validate_gedcom(tree, reference_year=2026)
                self.assertEqual(report["summary"]["individuals"], len(tree.individuals))
                self.assertEqual(report["summary"]["families"], len(tree.families))
                self.assertEqual(report["ok"], report["summary"]["errors"] == 0)
                json.dumps([tree.to_dict(), report], allow_nan=False)

    def test_unreadable_records_never_merge_into_their_neighbor_even_after_the_warning_cap(self) -> None:
        cap = MAX_PARSE_WARNINGS
        for count in (1, cap - 1, cap, cap + 1, 3 * cap):
            with self.subTest(count=count):
                rng = random.Random(count)
                lines = ["0 HEAD", "0 @FIRST@ INDI", "1 NAME First /Fixture/"]
                for i in range(count):
                    separator = rng.choice(("!", "-", ":", "\x00", "?"))
                    lines.extend([f"0 @R{i}@ IN{separator}DI", "1 NAME Lost /Fixture/", "1 DEAT", "2 DATE 1870"])
                lines.extend(["0 @LAST@ INDI", "1 NAME Final /Fixture/", "0 TRLR"])
                tree = parse_gedcom("\n".join(lines))
                self.assertEqual(list(tree.individuals), ["@FIRST@", "@LAST@"])
                self.assertEqual(tree.individuals["@FIRST@"]["alt_names"], [])
                self.assertIsNone(tree.individuals["@FIRST@"]["death"])
                self.assertEqual(tree.warning_count, count)
                self.assertEqual(len(tree.warnings), min(count, cap))
                report = validate_gedcom(tree, reference_year=2026)
                messages = [issue["message"] for issue in report["issues"] if issue["code"] == "parse_warning"]
                self.assertEqual(messages[:cap], tree.warnings)
                if count > cap:
                    self.assertEqual(len(messages), cap + 1)
                    self.assertIn(str(count), messages[-1])
