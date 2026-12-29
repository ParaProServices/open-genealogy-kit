"""Validation, lineage, search, diff, Ahnentafel and atlas: wrong verdicts, wrong parents, leaked years, injected markup."""

from __future__ import annotations

import json
import unittest
from typing import Any

from open_genealogy.ahnentafel import (
    build_ahnentafel_tracker,
    render_ahnentafel_markdown,
)
from open_genealogy.atlas import build_atlas_payload, render_atlas_html
from open_genealogy.gedcom import (
    GedcomTree,
    diff_trees,
    parse_gedcom,
    search_people,
    trace_lineage,
    validate_gedcom,
)

REFERENCE_YEAR = 2026


def parse(*lines: str, version: str = "5.5.1") -> GedcomTree:
    return parse_gedcom("\n".join(["0 HEAD", "1 GEDC", f"2 VERS {version}", *lines, "0 TRLR"]))


def person(xref: str, name: str, birth: str = "", death: str = "", *more: str) -> list[str]:
    return [
        *(f"0 {xref} INDI", f"1 NAME {name}"),
        *(("1 BIRT", f"2 DATE {birth}") if birth else ()),
        *(("1 DEAT", f"2 DATE {death}") if death else ()),
        *more,
    ]


def codes(tree: GedcomTree) -> list[str]:
    return [issue["code"] for issue in validate_gedcom(tree, reference_year=REFERENCE_YEAR)["issues"]]


TIMELINE = {
    "birth_after_death",
    "implausible_lifespan",
    "death_before_marriage",
    "implausible_marriage_age",
    "parent_too_young",
    "parent_too_old",
    "child_born_after_father_death",
    "child_born_after_mother_death",
}


class ValidationTests(unittest.TestCase):
    def test_damaged_and_empty_files_do_not_pass_as_clean(self) -> None:
        for text in ("", "<!DOCTYPE html><html></html>", "0 HEAD\n0 TRLR"):
            with self.subTest(text=text):
                report = validate_gedcom(parse_gedcom(text))
                self.assertFalse(report["ok"])
                self.assertIn("no_records", [issue["code"] for issue in report["issues"]])
        tree = parse(*person("@I1@", "Edgar /Quill/", "1850", "1901"), "this line is damaged")
        self.assertIn("parse_warning", codes(tree))

    def test_open_dates_do_not_contradict_each_other(self) -> None:
        couple = ("0 @F1@ FAM", "1 HUSB @I1@", "1 CHIL @I2@")
        for label, tree in {
            "born BEF 1880, died 1875": parse(*person("@I1@", "Edgar /Quill/", "BEF 1880", "1875")),
            "died AFT 1840, married 1850": parse(
                *person("@I1@", "Edgar /Quill/", "1800", "AFT 1840"), "0 @F1@ FAM", "1 HUSB @I1@", "1 MARR", "2 DATE 1850"
            ),
            "father born BET 1830 AND 1845": parse(
                *person("@I1@", "Edgar /Quill/", "BEF 1845", "1901"), *person("@I2@", "Ada /Quill/", "1850", "1920"), *couple
            ),
            "father died AFT 1849": parse(
                *person("@I1@", "Edgar /Quill/", "1800", "AFT 1845"), *person("@I2@", "Ada /Quill/", "1850", "1920"), *couple
            ),
            "baptised as an adult": parse(
                "0 @I1@ INDI",
                "1 NAME Edgar /Quill/",
                "1 BAPM",
                "2 DATE 1845",
                "1 DEAT Y",
                "0 @F1@ FAM",
                "1 HUSB @I1@",
                "1 MARR",
                "2 DATE 1850",
            ),
        }.items():
            with self.subTest(label):
                self.assertEqual(TIMELINE.intersection(codes(tree)), set())

    def test_adoptive_parents_are_not_judged_by_their_age(self) -> None:
        tree = parse(
            *person("@I1@", "Edgar /Quill/", "1845", "1901"),
            *person("@I2@", "Ada /Marsh/", "1850", "1920", "1 FAMC @F1@", "2 PEDI adopted"),
            *("0 @F1@ FAM", "1 HUSB @I1@", "1 CHIL @I2@"),
        )
        self.assertNotIn("parent_too_young", codes(tree))

    def test_impossible_families_are_found_whatever_the_link(self) -> None:
        tree = parse(
            *person("@I1@", "Edgar /Quill/", "1845", "1901"),
            *person("@I2@", "Ada /Quill/", "BET 1848 AND 1850", "1920", "1 FAMC @F1@"),
            *("0 @F1@ FAM", "1 HUSB @I1@"),
        )
        self.assertIn("parent_too_young", codes(tree))

    def test_broken_source_links_of_events_and_families_are_found(self) -> None:
        tree = parse("0 @I1@ INDI", "1 BIRT", "2 SOUR @S8@", "0 @F1@ FAM", "1 MARR", "2 SOUR @S9@")
        found = [i["xref"] for i in validate_gedcom(tree)["issues"] if i["code"] == "broken_source_xref"]
        self.assertEqual(found, ["@I1@", "@F1@"])

    def test_a_source_cited_below_the_name_or_a_note_counts(self) -> None:
        for lines in (
            ("1 NAME Edgar /Quill/", "2 SOUR @S1@"),
            ("1 NOTE Farmer", "2 SOUR @S1@"),
            ("1 EDUC Oxford", "2 SOUR @S1@"),
        ):
            with self.subTest(lines=lines):
                tree = parse("0 @I1@ INDI", "1 DEAT Y", *lines, "0 @S1@ SOUR", "1 TITL Register")
                self.assertNotIn("unsourced_individual", codes(tree))
                self.assertEqual(build_ahnentafel_tracker(tree, "@I1@")["slots"][0]["evidence_state"], "source_backed")

    def test_no_year_of_a_hidden_person_or_marriage_is_named(self) -> None:
        wife = person("@I2@", "Tamsin /Harrow/", "1988", "", "1 FAMS @F1@")
        for label, tree in {
            "marriage of a living wife": parse(
                *person("@I1@", "Edgar /Quill/", "1930", "2001"),
                *wife,
                "0 @F1@ FAM",
                "1 HUSB @I1@",
                "1 WIFE @I2@",
                "1 MARR",
                "2 DATE 2015",
            ),
            "marriage of a wife linked only by FAMS": parse(
                *person("@I1@", "Edgar /Quill/", "1930", "2001"), *wife, "0 @F1@ FAM", "1 HUSB @I1@", "1 MARR", "2 DATE 2015"
            ),
            "private record": parse(*person("@I1@", "Edgar /Quill/", "1850", "1995", "1 RESN privacy")),
            "private birth": parse("0 @I1@ INDI", "1 BIRT", "2 RESN privacy", "2 DATE 1850", "1 DEAT", "2 DATE 1995"),
        }.items():
            with self.subTest(label):
                report = validate_gedcom(tree, reference_year=REFERENCE_YEAR)
                self.assertEqual(report["summary"]["errors"], 1)
                self.assertNotRegex(json.dumps(report), "1988|2015|1850|1995")

    def test_duplicates_in_other_scripts_are_found(self) -> None:
        twice = [person(f"@I{i}@", "Анна /Иванова/", "1850", "1901") for i in (1, 2)]
        self.assertIn("duplicate_candidate", codes(parse(*twice[0], *twice[1])))

    def messages(self, code: str, *lines: str) -> list[str]:
        issues = validate_gedcom(parse(*lines), reference_year=REFERENCE_YEAR)["issues"]
        return [issue["message"] for issue in issues if issue["code"] == code]

    def test_duplicates_are_reported_once_for_each_group(self) -> None:
        def reported(*years: str) -> list[str]:
            people = [person(f"@{xref}@", "John /Smith/", year, "1901") for xref, year in zip("ABCDE", years, strict=False)]
            return self.messages("duplicate_candidate", *(line for lines in people for line in lines))

        pair = "Possible duplicate of @B@ (similar name and birth years 1850 vs 1852)"  # as before
        self.assertEqual((reported("1850", "1852"), reported("1850", "1853")), ([pair], []))
        first = "Possible duplicate of @C@, @A@ (similar name and birth years 1850 vs 1852, 1854)"
        second = "Possible duplicate of @E@ (similar name and birth years 1860 vs 1860)"
        self.assertEqual(reported("1854", "1850", "1852", "1860", "1860"), [first, second])

    def test_a_long_circle_shows_its_first_and_last_twenty_people(self) -> None:
        def circle(n: int) -> str:
            people = [person(f"@I{i}@", "Ada /Quill/", "", "1901", f"1 FAMC @F{i}@") for i in range(n)]
            families = [[f"0 @F{i}@ FAM", f"1 HUSB @I{(i + 1) % n}@", f"1 CHIL @I{i}@"] for i in range(n)]
            [message] = self.messages("ancestry_cycle", *(line for lines in people + families for line in lines))
            return message

        self.assertEqual(circle(40).count("@I"), 41)  # as before
        self.assertIn(" -> @I19@ -> (10 more) -> @I30@ -> ", circle(50))
        self.assertTrue(circle(50).endswith(" -> @I49@ -> @I0@"))


class ParentTests(unittest.TestCase):
    """The mother is known from the birth family, the father only from the adoptive one."""

    TREE = parse(
        *("0 @C@ INDI", "1 NAME Ada /Quill/", "1 DEAT Y", "1 FAMC @F1@", "1 FAMC @F2@", "2 PEDI adopted"),
        *("0 @M@ INDI", "1 NAME Mary /Quill/", "1 DEAT Y", "0 @X@ INDI", "1 NAME Edgar /Marsh/", "1 DEAT Y"),
        *("0 @F1@ FAM", "1 WIFE @M@", "1 CHIL @C@", "0 @F2@ FAM", "1 HUSB @X@", "1 CHIL @C@"),
    )

    def test_an_adoptive_father_is_not_paired_with_the_birth_mother(self) -> None:
        self.assertEqual([slot["xref"] for slot in build_ahnentafel_tracker(self.TREE, "@C@")["slots"]], ["@C@", "@M@"])
        self.assertEqual([a["xref"] for a in trace_lineage(self.TREE, "@C@")["ancestors"]], ["@C@", "@M@"])

    def test_parents_from_two_birth_families_agree_in_trace_and_ahnentafel(self) -> None:
        tree = parse(
            *("0 @C@ INDI", "1 FAMC @F1@", "1 FAMC @F2@", "0 @M@ INDI", "0 @P@ INDI"),
            *("0 @F1@ FAM", "1 WIFE @M@", "0 @F2@ FAM", "1 HUSB @P@"),
        )
        numbers = {1: "@C@", 2: "@P@", 3: "@M@"}
        self.assertEqual({a["ahnentafel"]: a["xref"] for a in trace_lineage(tree, "@C@")["ancestors"]}, numbers)
        self.assertEqual({s["ahnentafel"]: s["xref"] for s in build_ahnentafel_tracker(tree, "@C@")["slots"]}, numbers)

    def test_disproven_parents_are_no_parents(self) -> None:
        tree = parse("0 @C@ INDI", "1 FAMC @F1@", "2 STAT disproven", "0 @P@ INDI", "0 @F1@ FAM", "1 HUSB @P@", "1 CHIL @C@")
        self.assertEqual(len(trace_lineage(tree, "@C@")["ancestors"]), 1)
        self.assertEqual(len(trace_lineage(tree, "@P@", direction="descendants")["descendants"]), 1)
        self.assertEqual(len(build_ahnentafel_tracker(tree, "@C@")["slots"]), 1)

    def test_descendants_follow_famc_links_and_report_cycles(self) -> None:
        tree = parse(
            "0 @A@ INDI", "1 FAMC @F2@", "0 @B@ INDI", "1 FAMC @F1@", "0 @F1@ FAM", "1 HUSB @A@", "0 @F2@ FAM", "1 HUSB @B@"
        )
        result = trace_lineage(tree, "@A@", direction="descendants")
        self.assertEqual([d["xref"] for d in result["descendants"]], ["@A@", "@B@"])
        self.assertTrue(result["cycle_detected"])


class SearchAndDiffTests(unittest.TestCase):
    def test_a_query_cannot_test_for_a_hidden_name_or_a_private_event(self) -> None:
        tree = parse(
            *person("@D1@", "Edgar /Quill/", "1930", "2001", "1 FAMS @F1@", "1 RESI", "2 PLAC Home of Tamsin Quill, Tulsa"),
            *("1 EVEN Clinic", "2 RESN confidential", "2 PLAC Whitfield"),
            *person("@L1@", "Tamsin /Quill/", "1995", "", "1 FAMC @F1@"),
            *("0 @F1@ FAM", "1 HUSB @D1@", "1 CHIL @L1@"),
        )
        for query in ("Tamsin", "Tulsa", "Whitfield"):
            with self.subTest(query=query):
                self.assertEqual(search_people(tree, query, reference_year=REFERENCE_YEAR)["total_matches"], 0)

    def test_private_names_and_dates_show_in_no_report(self) -> None:
        namesake = (
            "0 @I2@ INDI",
            "1 NAME Edgar /Quill/",
            "2 RESN privacy",
            "1 BIRT",
            "2 DATE 1850",
            "1 DEAT",
            "2 DATE 1995",
            "3 RESN privacy",
        )
        tree = parse(*person("@I1@", "Edgar /Quill/", "1850", "1901"), *namesake)
        issues = validate_gedcom(tree, reference_year=REFERENCE_YEAR)["issues"]
        self.assertEqual([issue["code"] for issue in issues], ["unsourced_individual"] * 2)
        self.assertEqual(search_people(tree, "Quill", reference_year=REFERENCE_YEAR)["total_matches"], 1)
        for result in (
            trace_lineage(tree, "@I2@", reference_year=REFERENCE_YEAR),
            diff_trees(tree, parse(*namesake), reference_year=REFERENCE_YEAR)["unique_to_b"],
        ):
            self.assertIn("Private", json.dumps(result))
            self.assertNotRegex(json.dumps(result), "Quill|1995")

    def test_only_false_turns_redaction_off(self) -> None:
        tree = parse(*person("@I1@", "Tamsin /Quill/", "1995"))
        for value in (None, 0, ""):
            with self.subTest(value=value):
                kwargs: dict[str, Any] = {"redact_living": value, "reference_year": REFERENCE_YEAR}
                for result in (
                    trace_lineage(tree, "@I1@", **kwargs),
                    search_people(tree, "Tamsin", **kwargs)["matches"],
                    diff_trees(tree, tree, **kwargs),
                    build_atlas_payload(tree, **kwargs),
                    build_ahnentafel_tracker(tree, "@I1@", **kwargs),
                ):
                    self.assertNotIn("Tamsin", json.dumps(result))

    def test_a_namesake_earlier_in_the_file_does_not_take_the_better_match(self) -> None:
        a = parse(*person("@A1@", "John /Quill/", "1850", "1901"), *person("@A2@", "John /Quill/", "1852", "1920"))
        b = parse(*person("@B2@", "John /Quill/", "1852", "1920"))
        result = diff_trees(a, b)
        self.assertEqual([(m["xref_a"], m["xref_b"]) for m in result["matched"]], [("@A2@", "@B2@")])
        self.assertEqual(result["conflicts"], [])

    def test_private_events_do_not_show_up_as_conflicts(self) -> None:
        a, b = (
            parse("0 @I1@ INDI", "1 NAME Edgar /Quill/", "1 DEAT", "2 DATE 1901", "1 BIRT", "2 RESN privacy", f"2 DATE {year}")
            for year in (1850, 1851)
        )
        self.assertNotRegex(json.dumps(diff_trees(a, b)), "185[01]")


class RenderingTests(unittest.TestCase):
    HOSTILE = "<img src=x onerror=alert(1)> [a](javascript:alert(1)) `b` ![c](http://x.test/c.png)"

    def test_names_cannot_add_markup_to_the_markdown_report(self) -> None:
        tree = parse(*person("@I`1@", self.HOSTILE, "1850", "1901"))
        text = render_ahnentafel_markdown(build_ahnentafel_tracker(tree, "@I`1@"))
        self.assertNotRegex(text, r"(?<!\\)<img|(?<!\\)\]\(|(?<!\\)!\[|@I`1")

    def test_the_atlas_counts_marriages_in_gregorian_years(self) -> None:
        tree = parse(
            *person("@I1@", "Edgar /Quill/", "1860", "1920"),
            "0 @F1@ FAM",
            "1 HUSB @I1@",
            "1 MARR",
            "2 DATE @#DHEBREW@ 15 TSH 5650",
        )
        years = {event["event"]: event["year"] for event in build_atlas_payload(tree)["timeline"]}
        self.assertEqual(years["Marriage"], 1889)

    def test_summary_values_are_escaped_too(self) -> None:
        payload = build_atlas_payload(parse(*person("@I1@", "Edgar /Quill/", "1850", "1901")))
        payload["summary"]["total_individuals"] = "<script>alert(1)</script>"
        self.assertNotIn("<script>alert(1)", render_atlas_html(payload))


if __name__ == "__main__":
    unittest.main()
