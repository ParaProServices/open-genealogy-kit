"""GEDCOM lines, dates, events, names and families that used to be misread or lost silently."""

from __future__ import annotations

import unittest
from typing import Any

from open_genealogy.gedcom import GedcomTree, parse_gedcom, parse_genealogy_date


def parse(*lines: str, version: str = "5.5.1") -> GedcomTree:
    return parse_gedcom("\n".join(["0 HEAD", "1 GEDC", f"2 VERS {version}", *lines, "0 TRLR"]))


def parse_person(*lines: str, version: str = "5.5.1") -> dict[str, Any]:
    return parse("0 @I1@ INDI", *lines, version=version).individuals["@I1@"]


class LineTests(unittest.TestCase):
    def test_a_damaged_record_line_never_merges_two_people(self) -> None:
        for line, people in (
            ("0 @I 2@ INDI", 2),  # 5.5.1 allows spaces in a pointer
            ("0 @I2@INDI", 2),
            ("\u00a00 @I2@ INDI", 2),
            ("\ufeff0 @I2@ INDI", 2),
            ("0 @I2@", 1),
            ("0 @I2@ IN-DI", 1),
            ("0 @@ INDI", 1),
        ):
            with self.subTest(line=line):
                tree = parse("0 @I1@ INDI", "1 NAME Edgar /Quill/", line, "1 NAME Tamsin /Quill/", "1 BIRT", "2 DATE 1995")
                self.assertEqual(len(tree.individuals), people)
                self.assertEqual(tree.individuals["@I1@"]["alt_names"], [])
                self.assertIsNone(tree.individuals["@I1@"]["birth"])
                self.assertEqual(len(tree.warnings), 2 - people)

    def test_a_damaged_line_takes_the_lines_below_it_along(self) -> None:
        person = parse_person("1 DEAT", "1 _BIRTH-DATE", "2 DATE 1995")
        self.assertEqual(person["death"]["date"], "")
        self.assertIsNone(person["death_year"])

    def test_only_cr_and_lf_end_a_line(self) -> None:
        for char in "\u2028\u2029\x85\x0b\x0c\x1c\x1d\x1e":
            with self.subTest(char=ascii(char)):
                person = parse_person(f"1 NOTE before{char}1 DEAT Y")
                self.assertIsNone(person["death"])
                self.assertEqual(person["notes"], [f"before{char}1 DEAT Y"])

    def test_lost_data_is_reported(self) -> None:
        cut_off = parse_gedcom("0 HEAD\n0 @I1@ INDI\n1 NAME Edgar /Qu")
        self.assertTrue(any("cut off" in warning for warning in cut_off.warnings))

    def test_records_without_an_id_are_kept(self) -> None:
        """7.0 asks for an xref only where something points to the record; its official test files have such people."""
        reported = [
            f"Line {n}: {tag} record without an xref, kept as @LINE{n}@" for n, tag in ((4, "INDI"), (6, "FAM"), (8, "SOUR"))
        ]
        for version, warnings in (("7.0", []), ("5.5.1", reported)):
            with self.subTest(version=version):
                tree = parse(
                    "0 INDI",
                    "1 NAME Edgar /Quill/",
                    "0 FAM",
                    "1 HUSB @VOID@",
                    "0 SOUR",
                    "1 TITL Parish register",
                    version=version,
                )
                self.assertEqual(tree.individuals["@LINE4@"]["name"], "Edgar Quill")
                self.assertEqual((list(tree.families), list(tree.sources), tree.warnings), (["@LINE6@"], ["@LINE8@"], warnings))

    def test_continued_values_are_complete(self) -> None:
        person = parse_person(
            "1 OCCU Nurse",
            "2 CONT and midwife",
            "1 SOUR Interview with ",
            "2 CONC the family",
            "1 OBJE",
            "2 FILE a.j",
            "3 CONC pg",
            "2 FILE b.jpg",
        )
        self.assertEqual(person["events"][0]["value"], "Nurse\nand midwife")
        self.assertEqual(person["sources"], ["Interview with the family"])
        self.assertEqual(person["media"], ["a.jpg", "b.jpg"])

    def test_text_instead_of_a_pointer_is_reported(self) -> None:
        tree = parse("0 @I1@ INDI", "1 FAMS wedding in Kent", "0 @F1@ FAM", "1 HUSB @I1@", "1 CHIL Lemuel", "1 CHIL")
        self.assertEqual((tree.individuals["@I1@"]["fams"], tree.families["@F1@"]["children"]), ([], []))
        self.assertEqual(
            tree.warnings,
            [f"Line {n}: {tag} line without a pointer, its text is left out" for n, tag in ((5, "FAMS"), (8, "CHIL"))],
        )

    def test_every_citation_is_credited_to_its_record(self) -> None:
        lines = (
            "1 SOUR @S1@",
            "2 NOTE see",
            "3 SOUR @S2@",
            "1 NAME Edgar /Quill/",
            "2 SOUR @S3@",
            "1 BURI N",
            "2 SOUR @S4@",
            "1 BIRT",
            "2 SOUR @S5@",
        )
        person = parse_person(*lines)
        self.assertEqual((person["sources"], person["birth"]["sources"]), (["@S1@", "@S2@", "@S3@", "@S4@"], ["@S5@"]))
        family = parse("0 @F1@ FAM", "1 MARR", "2 SOUR @S1@", "1 MARR", "2 SOUR @S2@", "1 CHIL @I1@", "2 SOUR @S3@").families[
            "@F1@"
        ]
        self.assertEqual((family["marriage"]["sources"], family["sources"]), (["@S1@"], ["@S2@"]))  # S3 is about the child too

    def test_doubled_at_signs_follow_the_version(self) -> None:
        for version, expected in (("5.5.1", "@home: a@b"), ("7.0", "@home: a@@b")):
            with self.subTest(version=version):
                self.assertEqual(parse_person("1 NOTE @@home: a@@b", version=version)["notes"], [expected])


class DateTests(unittest.TestCase):
    def test_other_calendars_are_never_read_as_gregorian(self) -> None:
        for raw in ("@#DHIJRI@ 1410", "@#DJALALI@ 1369", "@#DROMAN@ 1410", "@#DUNKNOWN@ 1410"):
            with self.subTest(raw=raw):
                parsed = parse_genealogy_date(raw)
                self.assertEqual((parsed["valid"], parsed["calendar"], parsed["start_year"]), (False, "unknown", None))

    def test_no_calendar_has_a_year_zero(self) -> None:
        for raw in ("0000", "1 JAN 0000", "@#DHEBREW@ 44 B.C."):
            with self.subTest(raw=raw):
                self.assertFalse(parse_genealogy_date(raw)["valid"])

    def test_hebrew_and_french_dates_carry_their_gregorian_years(self) -> None:
        for raw, years in {
            "@#DFRENCH R@ 18 BRUM 8": (1799, 1799),  # 9 November 1799
            "FRENCH_R 9 THER 2": (1794, 1794),  # 27 July 1794
            "@#DFRENCH R@ 12": (1803, 1804),
            "HEBREW 5 IYR 5708": (1948, 1948),  # 14 May 1948
            "@#DHEBREW@ 5750": (1989, 1990),
            "@#DHEBREW@ 14 TVT 5751": (1990, 1990),  # 31 December 1990
            "@#DHEBREW@ 15 TVT 5751": (1991, 1991),  # 1 January 1991
            "BET 1780 AND @#DFRENCH R@ 2": (1780, 1794),
        }.items():
            with self.subTest(raw=raw):
                parsed = parse_genealogy_date(raw)
                self.assertEqual((parsed["gregorian_start_year"], parsed["gregorian_end_year"]), years)

    def test_a_range_may_cross_calendars(self) -> None:
        self.assertTrue(parse_genealogy_date("FROM @#DHEBREW@ 5680 TO 1950")["valid"])
        self.assertFalse(parse_genealogy_date("FROM 1950 TO @#DHEBREW@ 5680")["valid"])


class EventTests(unittest.TestCase):
    def test_a_source_alone_does_not_say_that_an_event_happened(self) -> None:
        for tag, key in (("DEAT", "death"), ("BURI", "burial"), ("BIRT", "birth")):
            with self.subTest(tag=tag):
                self.assertFalse(parse_person(f"1 {tag}", "2 SOUR @S1@")[key]["occurred"])

    def test_the_first_event_of_a_kind_is_the_preferred_one(self) -> None:
        person = parse_person(
            "1 BIRT", "2 DATE 1850", "1 BIRT", "2 DATE 1862", "1 DEAT", "2 DATE 1901", "1 DEAT", "2 DATE 1911"
        )
        self.assertEqual((person["birth"]["date"], person["birth_year"]), ("1850", 1850))
        self.assertEqual((person["death"]["date"], person["death_year"]), ("1901", 1901))

    def test_the_birth_year_does_not_depend_on_the_order_of_lines(self) -> None:
        self.assertEqual(parse_person("1 CHR", "2 DATE 1850", "1 BIRT", "2 PLAC Kent")["birth_year"], 1850)

    def test_statements_that_somebody_is_alive_are_kept(self) -> None:
        for line in ("1 DEAT N", "1 _LIVING Y", "1 LVG Y", "1 LVNG"):
            with self.subTest(line=line):
                person = parse_person(line)
                self.assertIsNone(person["death"])
                self.assertEqual([(ev["tag"], ev["value"], ev["occurred"]) for ev in person["events"]], [("DEAT", "N", False)])
        events = parse_person("1 NO DEAT", "2 DATE TO 1950", version="7.0")["events"]
        self.assertEqual([(ev["tag"], ev["value"], ev["occurred"]) for ev in events], [("NO", "DEAT", False)])

    def test_contradicting_dates_are_kept_and_the_first_place_wins(self) -> None:
        birth = parse_person("1 BIRT", "2 DATE 1850", "2 DATE 1995", "2 PLAC Kent", "2 PLAC Essex")["birth"]
        self.assertEqual((birth["date"], birth["year"], birth["place"]), ("1850; 1995", None, "Kent"))

    def test_restrictions_are_kept(self) -> None:
        person = parse_person("1 RESN CONFIDENTIAL, LOCKED", "1 BIRT", "2 RESN privacy")
        self.assertEqual((person["restriction"], person["birth"]["restriction"]), ("confidential, locked", "privacy"))
        self.assertEqual(parse_person("1 _PRIVATE Y")["restriction"], "privacy")
        self.assertEqual(parse_person("1 RESI", "2 _PRIVATE Y")["events"][0]["restriction"], "privacy")
        self.assertEqual(parse("0 @F1@ FAM", "1 RESN privacy").families["@F1@"]["restriction"], "privacy")

    def test_disproven_parents_are_marked(self) -> None:
        self.assertEqual(parse_person("1 FAMC @F1@", "2 STAT disproven")["famc_pedi"], {"@F1@": "disproven"})

    def test_a_media_file_named_inside_the_record_is_kept(self) -> None:
        self.assertEqual(parse_person("1 OBJE", "2 FILE portrait.jpg", "3 FORM jpg")["media"], ["portrait.jpg"])


class NameAndFamilyTests(unittest.TestCase):
    def test_surname_first_and_names_given_only_in_pieces(self) -> None:
        for lines, expected in (
            (["1 NAME /Nagy/ Istvan"], ("Nagy Istvan", "Istvan", "Nagy")),
            (["1 NAME", "2 GIVN Tamsin", "2 SURN Quill"], ("Tamsin Quill", "Tamsin", "Quill")),
        ):
            with self.subTest(lines=lines):
                person = parse_person(*lines)
                self.assertEqual((person["name"], person["given_name"], person["surname"]), expected)

    def test_other_names_of_a_person_are_kept(self) -> None:
        person = parse_person(
            "1 NAME Tamsin /Quill/", "2 NICK Tam", "2 _MARNM Harrow", "2 ROMN Tamsyn Kwil", "1 ALIA Tammy /Quill/"
        )
        self.assertEqual(person["alt_names"], ["Tam Quill", "Tamsin Harrow", "Tamsyn Kwil", "Tammy Quill"])
        person = parse_person(
            "1 NAME Tamsin /Quill/", "2 _ADPN Harrow", "1 _AKAN Big Tam", "1 ALIA @I2@", "1 _PHOTO C:/a/b", "1 _SEEN 1/2/1995"
        )
        self.assertEqual(person["alt_names"], ["Tamsin Harrow", "Big Tam", "Big Tam Quill"])

    def test_a_second_husband_or_wife_line_is_not_lost(self) -> None:
        for tag, spouses in (("HUSB", ("@I1@", "@I2@")), ("WIFE", ("@I2@", "@I1@"))):
            with self.subTest(tag=tag):
                tree = parse("0 @F1@ FAM", f"1 {tag} @I1@", f"1 {tag} @I2@")
                family = tree.families["@F1@"]
                self.assertEqual((family["husband"], family["wife"]), spouses)
                self.assertEqual(tree.warnings, ["Line 4: FAM @F1@ has more than one HUSB or WIFE line"])


if __name__ == "__main__":
    unittest.main()
