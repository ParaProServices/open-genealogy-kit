"""All records here and in the two input fixtures are synthetic."""

from __future__ import annotations

import copy
import json
import re
import unittest
from pathlib import Path

from open_genealogy import GedcomTree, export_gedcom_text, parse_gedcom
from open_genealogy.gedcom import resolve_xref

FIXTURES = Path(__file__).parent / "fixtures"


def document(body: str, version: str = "5.5.1") -> str:
    return f"0 HEAD\n1 GEDC\n2 VERS {version}\n{body.rstrip(chr(10))}\n0 TRLR\n"


def unredacted(text: str, version: str = "7.0", **options) -> str:
    return export_gedcom_text(parse_gedcom(text), gedcom_version=version, redact_living=False, **options)["gedcom"]


class RetentionTests(unittest.TestCase):
    def test_raw_nodes_are_shared_ordered_and_private(self):
        tree = parse_gedcom(
            document(
                "1 NOTE HeaderSentinel\n0 @I 1@ INDI\n1 _X VendorSentinel@@home\n2 _Y Nest\n"
                "1 NAME Iris /Fable/\n0 @F 2@ FAM\n1 CHIL @I 1@\n0 @A@ REPO\n1 NAME RepoSentinel"
            )
        )
        self.assertEqual([n.tag for n in tree.raw_nodes], ["HEAD", "INDI", "FAM", "REPO", "TRLR"])
        self.assertIs(tree.raw_header, tree.raw_nodes[0])
        person = tree.raw_by_xref[resolve_xref(tree, "@I 1@")]
        self.assertIs(person, tree.raw_nodes[1])
        self.assertEqual([c.tag for c in person.children], ["_X", "NAME"])
        self.assertEqual(person.children[0].value, "VendorSentinel@home")
        self.assertEqual(person.children[0].children[0].value, "Nest")
        self.assertEqual(tree.raw_nodes[2].children[0].value, person.xref)
        self.assertIs(tree.raw_by_xref["@A@"], tree.raw_nodes[3])
        data = tree.to_dict()
        self.assertEqual(set(data), {"version", "individuals", "families", "sources", "warnings", "warning_count"})
        for rendered in (json.dumps(data), repr(tree)):
            self.assertNotIn("Sentinel", rendered)
            self.assertNotIn("raw_", rendered)
        other = copy.copy(tree)
        other.raw_nodes, other.raw_by_xref, other.raw_header = [], {}, None
        self.assertEqual(tree, other)

    def test_both_fixture_round_trips_without_mutation(self):
        for name, version in (("synthetic_family_551.ged", "5.5.1"), ("synthetic_family_70.ged", "7.0")):
            with self.subTest(name=name):
                original = parse_gedcom((FIXTURES / name).read_text(encoding="utf-8"))
                before = copy.deepcopy(original)
                for target in (version, "7.0" if version == "5.5.1" else "5.5.1"):
                    report = export_gedcom_text(original, gedcom_version=target, redact_living=False)
                    text = report["gedcom"]
                    self.assertTrue(text.startswith("0 HEAD\n"))
                    self.assertTrue(text.endswith("0 TRLR\n"))
                    self.assertNotIn("\r", text)
                    self.assertEqual(text.count("0 TRLR\n"), 1)
                    self.assertEqual("2 FORM LINEAGE-LINKED\n" in text, target == "5.5.1")
                    self.assertEqual("1 CHAR UTF-8\n" in text, target == "5.5.1")
                    self.assertIn("1 GEDC\n2 VERS " + target + "\n", text)
                    parsed = parse_gedcom(text)
                    self.assertEqual(parsed.version, target)
                    if name == "synthetic_family_551.ged" and target == "7.0":
                        self.assertIn("2 DATE 11 FEB 1872\n3 PHRASE 11 FEB 1871/72\n", text)
                        self.assertIn("date_converted_to_phrase", {w["code"] for w in report["warnings"]})
                        for xref, person in original.individuals.items():
                            if xref != "@I4@":
                                self.assertEqual(parsed.individuals[xref], person)
                    else:
                        self.assertEqual(parsed.individuals, original.individuals)
                        again = unredacted(text, version)
                        self.assertEqual(parse_gedcom(again), original)
                    self.assertEqual(parsed.families, original.families)
                    self.assertEqual(parsed.sources, original.sources)
                    self.assertEqual(parsed.warnings, [])
                    self.assertEqual(report["redacted_individuals"], 0)
                    self.assertEqual(report["counts"]["individuals"], len(original.individuals))
                    self.assertEqual(report["counts"]["families"], len(original.families))
                    self.assertEqual(export_gedcom_text(original, gedcom_version=target, redact_living=False), report)
                export_gedcom_text(original)
                self.assertEqual(original, before)
                self.assertEqual(original.raw_nodes, before.raw_nodes)

    def test_citations_custom_fields_and_schema_survive_conversion(self):
        body = (
            "1 SOUR Synthetic\n2 VERS 4\n1 SUBM @U@\n1 LANG en\n1 SCHMA\n2 TAG _UID https://example.test/ids\n"
            "0 @U@ SUBM\n1 NAME A /Submitter/\n1 EMAIL anyone@example.test\n"
            "0 @I@ INDI\n1 NAME Ada /Flint/\n1 NAME A. /Flint/\n2 TYPE AKA\n1 _UID 1\n"
            "1 BIRT\n2 DATE 1800\n2 PLAC A\n2 SOUR @S@\n3 PAGE folio 5\n3 DATA\n4 TEXT A citation\n"
            "3 QUAY 3\n3 OBJE @O@\n1 FACT Other\n2 TYPE Special\n2 _TEST Test\n1 ASSO @J@\n2 RELA Friend\n"
            "1 EXID nearby\n2 TYPE https://example.test/code\n1 SNOTE @N@\n1 NOTE Literal\n"
            "0 @J@ INDI\n1 NAME B /Friend/\n0 @N@ SNOTE Shared\n1 CONT note\n"
            "0 @O@ OBJE\n1 FILE image.jpg\n2 FORM image/jpeg\n3 MEDI PHOTO\n2 TITL Title\n"
            "0 @S@ SOUR\n1 TITL Record\n1 REPO @R@\n2 CALN X\n0 @R@ REPO\n1 NAME Library\n"
            "0 @A@ _CUSTOM\n1 _FANCY test"
        )
        original = document(body, "7.0")
        parsed = parse_gedcom(original)
        result = export_gedcom_text(parsed, redact_living=False, gedcom_version="5.5.1")
        converted = result["gedcom"]
        self.assertIn("0 @N@ NOTE Shared\n1 CONT note", converted)
        self.assertIn("1 NOTE @N@\n1 NOTE Literal", converted)
        self.assertIn("1 _EXID nearby\n2 TYPE https://example.test/code", converted)
        self.assertIn("exid_downgrade", {w["code"] for w in result["warnings"]})
        self.assertNotIn("1 SCHMA", converted)
        restored = export_gedcom_text(parse_gedcom(converted), redact_living=False)
        text = restored["gedcom"]
        self.assertEqual(parse_gedcom(text), parsed)
        self.assertEqual(text.count("1 SCHMA\n"), 1)
        self.assertEqual(text.count("2 TAG _UID "), 1)
        self.assertIn("2 TAG _UID https://example.test/ids\n", text)
        for tag in ("_TEST", "_CUSTOM", "_FANCY"):
            self.assertIn(f"2 TAG {tag} https://github.com/ParaProServices/open-genealogy-kit", text)
        self.assertEqual([w["count"] for w in restored["warnings"] if w["code"] == "schema"], [3])
        self.assertIn("1 SOUR Synthetic\n2 VERS 4", text)
        self.assertIn("1 LANG en", text)
        self.assertEqual(text[text.index("0 @U@") :], original[original.index("0 @U@") :])

    def test_synthesized_ids_cannot_steal_a_valid_pointer_or_an_escaped_literal(self):
        text = document(
            "0 @short@ INDI\n1 NAME Person\n1 _A @X1@\n1 NOTE @@short@@\n1 NOTE @my-note@\n1 FAMS @fam@\n"
            "0 @X1@ INDI\n1 NAME Other\n0 @fam@ FAM\n1 HUSB @short@\n0 @my-note@ NOTE Text"
        )
        report = export_gedcom_text(parse_gedcom(text), redact_living=False)
        converted = report["gedcom"]
        self.assertIn("0 @X2@ INDI", converted)
        self.assertIn("1 _A @X1@", converted)
        self.assertIn("1 NOTE @@short@\n1 SNOTE @X4@", converted)
        self.assertIn("0 @X3@ FAM\n1 HUSB @X2@", converted)
        self.assertIn("0 @X4@ SNOTE Text", converted)
        self.assertNotIn("short", json.dumps(report["warnings"]))
        self.assertEqual(converted, unredacted(text))
        original7 = document("0 @_ID@ INDI\n1 FAMC @F_2@\n0 @F_2@ FAM\n1 CHIL @_ID@", "7.0")
        legacy = unredacted(original7, "5.5.1")
        self.assertIn("0 @X1@ INDI\n1 FAMC @X2@\n0 @X2@ FAM\n1 CHIL @X1@", legacy)

    def test_escaped_odd_reference_remains_literal(self):
        original = document("0 @I@ INDI\n1 NOTE @@Secret Id@@\n1 NOTE @Secret Id@\n0 @Secret Id@ NOTE Shared")
        converted = unredacted(original)
        self.assertIn("1 NOTE @@Secret Id@\n1 SNOTE @X1@", converted)
        self.assertIn("0 @X1@ SNOTE Shared", converted)

    def test_complete_headers_preserve_qualifiers_and_order_without_spurious_warnings(self):
        legacy = (
            "0 HEAD\n1 SOUR Example\n1 SUBM @U@\n1 GEDC\n2 VERS 5.5.1\n3 _QUAL yes\n"
            "2 FORM LINEAGE-LINKED\n1 CHAR UTF-8\n2 VERS 1\n1 LANG English\n1 NOTE Introduction\n"
            "0 @U@ SUBM\n1 NAME Submitter\n0 @I@ INDI\n1 NAME Example\n0 TRLR\n"
        )
        modern = document(
            "1 SOUR Example\n1 SCHMA\n2 TAG _QUAL https://example.test/qual\n1 LANG en\n0 @I@ INDI\n1 _QUAL yes", "7.0"
        )
        for text, version in ((legacy, "5.5.1"), (modern, "7.0")):
            with self.subTest(version=version):
                report = export_gedcom_text(parse_gedcom(text), gedcom_version=version, redact_living=False)
                self.assertEqual(report["warnings"], [])
                self.assertEqual(report["gedcom"], text)
        converted = unredacted(legacy)
        self.assertIn("2 VERS 7.0\n3 _QUAL yes", converted)
        self.assertNotIn("1 CHAR ", converted)
        self.assertNotIn("2 FORM ", converted)

    def test_schema_like_vendor_tag_remains_an_extension(self):
        text = unredacted(document("1 _SCHMA Vendor metadata\n0 @I@ INDI"))
        self.assertIn("1 _SCHMA Vendor metadata\n", text)
        self.assertIn("2 TAG _SCHMA https://github.com/ParaProServices/open-genealogy-kit#gedcom7-ext-_SCHMA", text)

    def test_generated_submitter_cannot_capture_an_existing_record_or_a_dangling_link(self):
        tree = parse_gedcom(
            document(
                "0 @SUBM1@ INDI\n1 SUBM @SUBM2@\n2 NOTE Bad link\n0 @SECOND@ INDI",
                "7.0",
            )
        )
        output = export_gedcom_text(tree, gedcom_version="5.5.1", redact_living=False)
        self.assertIn("1 SUBM @SUBM3@", output["gedcom"])
        self.assertIn("0 @SUBM3@ SUBM\n1 NAME Unknown", output["gedcom"])
        self.assertNotIn("Bad link", output["gedcom"])
        self.assertNotIn("@SUBM2@", output["gedcom"])

    def test_malformed_child_and_unsupported_calendar_warnings_are_generic(self):
        tree = parse_gedcom(
            document(
                "0 @P@ INDI\n1 BIRT\n2 DATE @#DROMAN@ 1700\n1 NOTE Start\n2 CONT End\n"
                "3 _MISPLACED DetailSentinel\n1 ? DamagedSentinel\n2 NOTE LostSentinel"
            )
        )
        result = export_gedcom_text(tree, redact_living=False)
        warnings = {w["code"]: w["count"] for w in result["warnings"]}
        self.assertEqual(warnings["calendar"], 1)
        self.assertEqual(warnings["invalid_structure"], 2)
        self.assertNotIn("Sentinel", json.dumps(result))
        self.assertIn("2 DATE\n3 PHRASE @@#DROMAN@ 1700\n", result["gedcom"])
        self.assertIn("2 DATE (@#DROMAN@ 1700)", unredacted(result["gedcom"], "5.5.1"))


class CalendarAndPayloadTests(unittest.TestCase):
    CALENDARS = (
        ("@#DJULIAN@", "JULIAN", "29 FEB 1700"),
        ("@#DFRENCH R@", "FRENCH_R", "3 VEND 4"),
        ("@#DHEBREW@", "HEBREW", "1 TSH 5650"),
        ("@#DGREGORIAN@", "GREGORIAN", "7 JAN 1818"),
    )

    def test_551_to_70_to_551(self):
        for escape, calendar, date in self.CALENDARS:
            with self.subTest(calendar=calendar):
                text = document(f"0 @I@ INDI\n1 BIRT\n2 DATE {escape} {date}\n1 NOTE {calendar} and @#DROMAN@")
                new = unredacted(text)
                self.assertIn(f"2 DATE {calendar} {date}\n", new)
                self.assertIn(f"1 NOTE {calendar} and @#DROMAN@", new)
                self.assertTrue(parse_gedcom(new).individuals["@I@"]["birth"]["date_parsed"]["valid"])
                old = unredacted(new, "5.5.1")
                self.assertIn(f"2 DATE {escape} {date}\n", old)
                self.assertNotIn("@@#", old)
                self.assertEqual(parse_gedcom(old), parse_gedcom(text))

    def test_70_to_551_to_70(self):
        for escape, calendar, date in self.CALENDARS:
            with self.subTest(calendar=calendar):
                text = document(f"0 @I@ INDI\n1 BIRT\n2 DATE ABT {calendar} {date}", "7.0")
                old = unredacted(text, "5.5.1")
                self.assertIn(f"2 DATE ABT {escape} {date}\n", old)
                self.assertTrue(parse_gedcom(old).individuals["@I@"]["birth"]["date_parsed"]["valid"])
                new = unredacted(old)
                self.assertIn(f"2 DATE ABT {calendar} {date}\n", new)
                self.assertEqual(parse_gedcom(new), parse_gedcom(text))

    def test_both_calendar_endpoints_and_all_six_legacy_escapes(self):
        text = document(
            "0 @I@ INDI\n1 BIRT\n2 DATE BET @#DJULIAN@ 1700 AND @#DGREGORIAN@ 1750\n"
            "1 NOTE @@mail@@home @#DJULIAN@ @#DFRENCH R@ @#DHEBREW@ @#DGREGORIAN@ @#DROMAN@ @#DUNKNOWN@"
        )
        legacy = unredacted(text, "5.5.1")
        self.assertIn(text[text.index("0 @I@") : text.index("0 TRLR")], legacy)
        new = unredacted(text)
        self.assertIn("DATE BET JULIAN 1700 AND GREGORIAN 1750", new)
        self.assertIn("NOTE @@mail@home @#DJULIAN@", new)
        self.assertIn("DATE BET @#DJULIAN@ 1700 AND @#DGREGORIAN@ 1750", unredacted(new, "5.5.1"))

    def test_calendar_keywords_in_phrases_are_text(self):
        text = document(
            "0 @P@ INDI\n1 BIRT\n2 DATE INT JULIAN 1700 (according to Julian Fable)\n"
            "1 RESI\n2 DATE FROM HEBREW 5650 TO GREGORIAN 1910\n1 NOTE Julian and Hebrew",
            "7.0",
        )
        legacy = unredacted(text, "5.5.1")
        self.assertIn("2 DATE INT @#DJULIAN@ 1700 (according to Julian Fable)", legacy)
        self.assertIn("2 DATE FROM @#DHEBREW@ 5650 TO @#DGREGORIAN@ 1910", legacy)
        self.assertIn("1 NOTE Julian and Hebrew", legacy)
        modern = unredacted(legacy, "7.0")
        self.assertIn("2 DATE JULIAN 1700\n3 PHRASE according to Julian Fable\n", modern)
        self.assertIn("2 DATE FROM HEBREW 5650 TO GREGORIAN 1910\n", modern)
        self.assertEqual(unredacted(modern, "5.5.1"), legacy)

    def test_551_and_70_date_conversions_bc_int_phrase_and_dual_year(self):
        source_551 = document(
            "0 @P@ INDI\n1 NAME Seneca /Example/\n1 DEAT Y\n"
            "1 BIRT\n2 DATE 15 MAR 44 B.C.\n"
            "1 RESI\n2 DATE BET 100 B.C. AND 50 B.C.\n"
            "1 BURI\n2 DATE INT 1880 (from family bible)\n"
            "1 EVEN\n2 TYPE Flood\n2 DATE (about the time of the flood)\n"
            "1 CENS\n2 DATE 11 FEB 1731/32\n"
            "1 CENS\n2 DATE 11 FEB 1799/00\n"
            "1 CENS\n2 DATE 11 FEB 1731/1732\n"
            "1 CENS\n2 DATE SEPT 1850\n"
            "1 CENS\n2 DATE 5 may 1850\n"
            "1 CENS\n2 DATE 44 B.C\n"
            "1 CENS\n2 DATE 44BC\n"
            "1 CENS\n2 DATE 44 B.C.E."
        )
        res70 = export_gedcom_text(parse_gedcom(source_551), gedcom_version="7.0", redact_living=False)
        text70 = res70["gedcom"]
        self.assertIn("2 DATE 15 MAR 44 BCE\n", text70)
        self.assertIn("2 DATE BET 100 BCE AND 50 BCE\n", text70)
        self.assertIn("2 DATE 1880\n3 PHRASE from family bible\n", text70)
        self.assertIn("2 DATE\n3 PHRASE about the time of the flood\n", text70)
        self.assertIn("2 DATE 11 FEB 1732\n3 PHRASE 11 FEB 1731/32\n", text70)
        self.assertIn("2 DATE 11 FEB 1800\n3 PHRASE 11 FEB 1799/00\n", text70)
        self.assertIn("2 DATE 11 FEB 1732\n3 PHRASE 11 FEB 1731/1732\n", text70)
        self.assertIn("2 DATE SEP 1850\n", text70)
        self.assertIn("2 DATE 5 MAY 1850\n", text70)
        self.assertEqual(text70.count("2 DATE 44 BCE\n"), 3)
        warnings = {w["code"]: w["count"] for w in res70["warnings"]}
        self.assertEqual(warnings["date_converted_to_phrase"], 3)

        text551 = unredacted(text70, "5.5.1")
        self.assertIn("2 DATE 15 MAR 44 B.C.\n", text551)
        self.assertIn("2 DATE BET 100 B.C. AND 50 B.C.\n", text551)
        self.assertIn("2 DATE INT 1880 (from family bible)\n", text551)
        self.assertIn("2 DATE (about the time of the flood)\n", text551)
        self.assertIn("2 DATE INT 11 FEB 1732 (11 FEB 1731/32)\n", text551)

        # In 5.5.1, INT only accepts a plain single date; range/qualified dates put PHRASE into event NOTE.
        qualified_70 = document(
            "0 @P@ INDI\n1 NAME Seneca /Example/\n1 DEAT Y\n"
            "1 BIRT\n2 DATE BET 1903 AND 1904\n3 PHRASE 1903/4\n"
            "1 RESI\n2 DATE ABT 1910\n3 PHRASE around 1910",
            "7.0",
        )
        qualified_551 = unredacted(qualified_70, "5.5.1")
        self.assertIn("1 BIRT\n2 DATE BET 1903 AND 1904\n2 NOTE 1903/4\n", qualified_551)
        self.assertIn("1 RESI\n2 DATE ABT 1910\n2 NOTE around 1910\n", qualified_551)
        self.assertNotIn("INT BET", qualified_551)
        self.assertNotIn("INT ABT", qualified_551)

    def test_551_conc_never_splits_at_leading_or_trailing_spaces(self):
        for offset in range(1, 13):
            prose = "x" * offset + " " + " ".join(f"word{i:03d}" for i in range(90))
            wrapped = unredacted(document(f"0 @I@ INDI\n1 NOTE {prose}", "7.0"), "5.5.1")
            lines = wrapped.splitlines()
            self.assertTrue(all(len(line.encode("utf-8")) <= 248 for line in lines))
            conc_indices = [i for i, line in enumerate(lines) if line.startswith("2 CONC ")]
            self.assertGreater(len(conc_indices), 1)
            for idx in conc_indices:
                self.assertFalse(lines[idx][len("2 CONC ") :].startswith(" "), lines[idx])
                self.assertFalse(lines[idx - 1].endswith(" "), lines[idx - 1])
            self.assertEqual(parse_gedcom(wrapped).individuals["@I@"]["notes"], [prose])
        # Fallback when a run has no non-space boundary (all spaces): still respects byte limit.
        spaces = "a" + " " * 300 + "b"
        wrapped_spaces = unredacted(document(f"0 @I@ INDI\n1 NOTE {spaces}", "7.0"), "5.5.1")
        self.assertTrue(all(len(line.encode("utf-8")) <= 248 for line in wrapped_spaces.splitlines()))
        self.assertEqual(parse_gedcom(wrapped_spaces).individuals["@I@"]["notes"], [spaces])

    def test_impossible_legacy_lines_fail_instead_of_splitting_pointers_or_creating_level_100(self):
        for detail in (
            "1 _" + "X" * 243 + " @P@",
            "1 _" + "X" * 248,
            "".join(f"{level} _X\n" for level in range(1, 99)) + "99 NOTE " + "é" * 300,
        ):
            with self.subTest(length=len(detail)), self.assertRaisesRegex(ValueError, "limit"):
                unredacted(document("0 @P@ INDI\n" + detail, "7.0"), "5.5.1")

    def test_multibyte_wrapping_doubled_ats_blank_lines_and_spaces(self):
        first = "é🦉漢" * 100 + "@home@@odd  "
        last = "@" + "x" * 238 + " @#DFRENCH R@  @post.test "
        original = document(f"0 @I@ INDI\n1 NOTE {first}\n2 CONT\n2 CONT @{last}\n2 SOUR @S@\n0 @S@ SOUR", "7.0")
        wrapped = unredacted(original, "5.5.1")
        self.assertTrue(all(len(line.encode("utf-8")) <= 248 for line in wrapped.split("\n")))
        self.assertGreater(wrapped.count("\n2 CONC "), 3)
        self.assertIn("@#DFRENCH R@", wrapped)
        self.assertIn("@@home@@@@odd  \n2 CONT\n2 CONT @@", wrapped)
        self.assertEqual(parse_gedcom(wrapped).individuals, parse_gedcom(original).individuals)
        unfolded = unredacted(wrapped)
        self.assertNotIn(" CONC ", unfolded)
        self.assertIn(f"1 NOTE {first}\n2 CONT\n2 CONT @{last}\n2 SOUR @S@", unfolded)

    def test_at_signs_at_every_wrap_boundary(self):
        for width in range(235, 251):
            with self.subTest(width=width):
                value = "x" * width + "@@@Á@🦉"
                text = document("0 @I@ INDI\n1 NOTE " + value, "7.0")
                legacy = unredacted(text, "5.5.1")
                self.assertTrue(all(len(line.encode("utf-8")) <= 248 for line in legacy.split("\n")))
                self.assertEqual(parse_gedcom(legacy).individuals["@I@"]["notes"], [value])
                self.assertIn("1 NOTE " + value + "\n", unredacted(legacy))

    def test_adjacent_calendar_escapes_do_not_collapse_into_a_single_at_sign(self):
        value = "@#DJULIAN@@#DFRENCH R@@#DHEBREW@@#DGREGORIAN@@#DROMAN@@#DUNKNOWN@"
        original = document(f"0 @P@ INDI\n1 NOTE {value}\n2 CONT @@plain@@")
        for version in ("5.5.1", "7.0"):
            with self.subTest(version=version):
                text = unredacted(original, version)
                self.assertEqual(parse_gedcom(text).individuals["@P@"]["notes"], [value + "\n@plain@"])
                self.assertIn(f"1 NOTE {value}\n2 CONT @@plain@@", unredacted(text, "5.5.1"))

    def test_leading_at_literal_matching_a_pointer_and_multiple_continuations(self):
        original = document(
            "0 @I@ INDI\n1 NOTE @@N@@\n1 NOTE @N@\n1 NOTE first  \n2 CONC second\n2 CONT @@abc@@\n0 @N@ NOTE Text"
        )
        new = unredacted(original)
        self.assertIn("1 NOTE @@N@\n1 SNOTE @N@\n1 NOTE first  second\n2 CONT @@abc@\n", new)
        restored = unredacted(new, "5.5.1")
        self.assertIn("1 NOTE @@N@@\n1 NOTE @N@\n1 NOTE first  second\n2 CONT @@abc@@\n", restored)


MIXED = document("""1 NOTE ResearcherSentinel
1 SUBM @AuthorSmith@
1 SCHMA
2 TAG _AliceSmith https://example.test/ResearcherSentinel
0 @AuthorSmith@ SUBM
1 NAME ResearcherSentinel
1 EMAIL author@@example.test
1 ADDR HomeSentinel
0 @LivingAliceSmith@ INDI
1 NAME Alice /Smith/
2 NICK Zippy
1 BIRT
2 DATE 7 FEB 1998
2 PLAC NurserySentinel
1 SEX F
1 FAMC @FamilySmith@
2 PEDI adopted
2 NOTE PedigreeSentinel
1 _EMAIL HiddenSentinel
1 SOUR @AliceSource@
1 NOTE @OnlyAlice@
1 OBJE @AlicePhoto@
0 @OldAda@ INDI
1 NAME Ada /Flint/
1 BIRT
2 DATE 1880
2 PLAC Oldtown
1 DEAT Y
1 _AliceSmith CustomSentinel
1 RIN SerialSentinel
1 PHONE TelephoneSentinel
1 CHAN
2 DATE 1 JAN 2000
2 _SECRET ChangedSentinel
1 FAMS @FamilySmith@
2 NOTE FamilySentinel
1 ASSO @LivingAliceSmith@
2 RELA AssociationSentinel
2 NOTE LinkSentinel
2 SNOTE @OnlyAlice@
2 SOUR @AliceSource@
1 ALIA @RestrictedBert@
2 RELA AliasSentinel
2 NOTE KeptAwaySentinel
1 NOTE Saw Ali
2 CONC ce
2 CONT Smith in NurserySentinel
1 EVEN
2 TYPE Visit of Alice Smith
2 DATE 2016
2 PLAC NurserySentinel
1 NOTE Contact archivist@@example.test
1 NOTE Survived by children, UnrecordedSentinel
1 NOTE @NoteSmith@
1 SOUR @HistorySmith@
2 PAGE 44
2 DATA
3 TEXT Alice Smith and TextSentinel
2 QUAY 3
1 OBJE @PhotoSmith@
1 NOTE @PrivateNote@
1 SOUR @PrivateSource@
2 PAGE PageSentinel
1 OBJE @PrivatePhoto@
1 NOTE @MissingNote@
1 ASSO @Nobody@
2 NOTE MissingSentinel
0 @RestrictedBert@ INDI
1 NAME Bert /Bramble/
1 RESN confidential
1 DEAT Y
1 SEX DetailedSentinel
1 FAMC @FamilySmith@
0 @FamilySmith@ FAM
1 WIFE @OldAda@
1 CHIL @LivingAliceSmith@
2 NOTE ChildSentinel
1 CHIL @RestrictedBert@
1 MARR
2 DATE 1901
2 PLAC Oldtown
2 NOTE WeddingSentinel
2 SOUR MarriageSentinel
1 NOTE FamilySentinel
1 SOUR @HistorySmith@
2 PAGE FamilyPageSentinel
1 CHIL @Missing@
0 @NoteSmith@ NOTE Safe narrative
1 SOUR @HistorySmith@
1 _SECRET NoteSentinel
0 @HistorySmith@ SOUR
1 TITL History
1 AUTH Alice Smith
1 PUBL Zippy Smith
1 REPO @ArchiveSmith@
2 CALN Shelf
1 REPO @PrivateRepository@
1 OBJE @PhotoSmith@
1 NOTE @NoteSmith@
0 @ArchiveSmith@ REPO
1 NAME Fictional Library
1 PHON RepoSentinel
0 @PhotoSmith@ OBJE
1 FILE path/Alice%20Smith.jpg
2 TITL Site of Bert Bramble
0 @PrivateNote@ NOTE RestrictedSentinel
1 RESN privacy
0 @PrivateSource@ SOUR
1 _PRIVATE Y
1 TITL PrivateSourceSentinel
0 @PrivatePhoto@ OBJE
1 FILE PhotoSentinel
1 RESN confidential
0 @PrivateRepository@ REPO
1 RESN privacy
1 NAME ArchiveSentinel
0 @OnlyAlice@ NOTE InterviewSentinel
0 @AlicePhoto@ OBJE
1 FILE ScanSentinel
0 @AliceSource@ SOUR
1 TITL CertificateSentinel
0 @Lost@ SOUR
1 TITL UnusedSentinel
0 @Unknown@ _PRIVATE_STORE
1 NAME UnknownSentinel""")


class RedactionTests(unittest.TestCase):
    def assert_linked(self, text: str):
        declared = re.findall(r"^0 (@[^@\n]+@) ", text, re.M)
        self.assertEqual(len(declared), len(set(declared)))
        references = re.findall(r"^[1-9]\d* [A-Z_0-9]+ (@[^@\n]+@)$", text, re.M)
        self.assertEqual(set(references) - set(declared), set(), text)

    def test_all_xrefs_are_renumbered_and_diagnostics_are_safe(self):
        for version in ("5.5.1", "7.0"):
            with self.subTest(version=version):
                tree = parse_gedcom(MIXED)
                result = export_gedcom_text(tree, gedcom_version=version)
                text = result["gedcom"]
                self.assertEqual(result["redacted_individuals"], 2)
                self.assertEqual(result, export_gedcom_text(tree, gedcom_version=version))
                self.assertEqual(
                    re.findall(r"^0 (@[^@\n]+@)", text, re.M),
                    ["@SUBM1@", "@I1@", "@I2@", "@I3@", "@F1@", "@N1@", "@S1@", "@R1@", "@O1@"],
                )
                for rendered in (text, json.dumps(result["warnings"])):
                    self.assertEqual(rendered.count("@LivingAliceSmith@"), 0)
                    for forbidden in (
                        "Alice",
                        "Smith",
                        "Zippy",
                        "Bert",
                        "Bramble",
                        "Sentinel",
                        "example.test",
                        "1998",
                        "2016",
                        "@OldAda@",
                        "@Nobody@",
                        "Missing",
                        "_SECRET",
                    ):
                        self.assertNotIn(forbidden.casefold(), rendered.casefold(), rendered)
                warnings = result["warnings"]
                for warning in warnings:
                    self.assertEqual(set(warning), {"code", "xref", "tag", "message", "count"})
                    self.assertRegex(warning["xref"], r"^(?:|@(?:[IFSNOR]|SUBM)\d+@)$")
                    self.assertGreater(warning["count"], 0)
                stripped = {w["xref"]: w["count"] for w in warnings if w["code"] == "stripped_tags"}
                self.assertEqual(stripped, {"@I2@": 4, "@N1@": 1, "@R1@": 1})
                self.assert_linked(text)
                self.assertIn("1 SUBM @SUBM1@", text)
                self.assertIn("0 @SUBM1@ SUBM\n1 NAME Redacted\n", text)
                self.assertIn("0 @I1@ INDI\n1 NAME Living\n1 SEX F\n1 FAMC @F1@\n0 ", text)
                self.assertIn("0 @I3@ INDI\n1 NAME Private\n1 FAMC @F1@\n0 ", text)
                self.assertIn("1 ASSO @I1@\n1 ALIA @I3@\n1 NOTE", text)
                self.assertIn("1 MARR\n2 DATE 1901\n2 PLAC Oldtown\n1 SOUR @S1@\n0 ", text)
                self.assertIn("1 SOUR @S1@\n2 PAGE 44\n2 DATA\n3 TEXT [Living]\n2 QUAY 3", text)
                self.assertIn("1 REPO @R1@\n2 CALN Shelf", text)
                self.assertIn("1 NAME Fictional Library", text)
                self.assertIn("1 OBJE @O1@", text)
                self.assertIn("1 NAME Ada /Flint/\n1 BIRT\n2 DATE 1880\n2 PLAC Oldtown", text)
                note = "SNOTE" if version == "7.0" else "NOTE"
                self.assertIn(f"1 {note} @N1@", text)
                self.assertIn(f"0 @N1@ {note} Safe narrative", text)

    def test_conforming_but_identifying_xrefs_also_change(self):
        raw = document(
            "0 @LIVINGALICESMITH@ INDI\n1 NAME Alice /Smith/\n1 FAMS @NAMEDFAMILY@\n"
            "0 @NAMEDFAMILY@ FAM\n1 WIFE @LIVINGALICESMITH@\n0 @HISTORY@ INDI\n1 DEAT Y\n"
            "1 NOTE See @LIVINGALICESMITH@ for context\n1 NOTE @@LIVINGALICESMITH@\n1 ASSO @LIVINGALICESMITH@",
            "7.0",
        )
        result = export_gedcom_text(parse_gedcom(raw))
        self.assertNotIn("ALICE", json.dumps(result).upper())
        self.assertNotIn("@NAMEDFAMILY@", json.dumps(result))
        self.assertNotIn("@HISTORY@", json.dumps(result))
        self.assertIn("1 WIFE @I1@", result["gedcom"])
        self.assertIn("1 ASSO @I1@", result["gedcom"])
        self.assert_linked(result["gedcom"])

    def test_private_substructures_and_all_unknown_tags_are_removed(self):
        raw = document(
            "0 @P@ INDI\n1 NAME Safe /Visible/\n1 BIRT\n2 DATE 1766\n2 _PRIVATE Y\n"
            "1 DEAT\n2 PLAC SecretSite\n2 RESN privacy\n1 NOTE PrivateText\n2 _PRIVATE Y\n"
            "1 FACT Allowed\n2 TYPE Family fact\n2 UID PrivatePayload\n2 _PrivateVendorTag tag value\n"
            "1 SOMETHING text\n2 NOTE buried\n1 ADDR street\n1 SSN 12345\n1 _PHONE contact\n"
            "1 NOTE PublicText\n1 SOUR @S@\n2 DATA\n3 TEXT SecretText\n4 RESN confidential\n"
            "0 @S@ SOUR\n1 TITL PublicSource\n1 AUTH PrivateAuthor\n2 RESN privacy"
        )
        result = export_gedcom_text(parse_gedcom(raw))
        self.assertEqual([w["count"] for w in result["warnings"] if w["code"] == "stripped_tags"], [8])
        text = result["gedcom"]
        self.assertIn("1 BIRT Y\n1 DEAT Y\n1 FACT Allowed\n2 TYPE Family fact\n1 NOTE PublicText", text)
        self.assertIn("1 TITL PublicSource", text)
        for item in ("Private", "Secret", "buried", "1766", "street", "12345", "contact", "UID", "SOMETHING"):
            self.assertNotIn(item, text)

    def test_redacted_downgrade_cannot_reintroduce_vendor_fields(self):
        tree = parse_gedcom(
            document(
                "0 @P@ INDI\n1 DEAT Y\n1 BURI N  \n2 RESN privacy\n2 PLAC Secret\n"
                "1 EXID registry-77\n2 TYPE https://example.test/id\n1 _EXID PrivateSentinel",
                "7.0",
            )
        )
        result = export_gedcom_text(tree, gedcom_version="5.5.1")
        self.assertIn("1 BURI N\n1 REFN registry-77\n2 TYPE https://example.test/id", result["gedcom"])
        self.assertNotRegex(result["gedcom"], r"(?m)^\d+ _")
        for item in ("PrivateSentinel", "Secret"):
            self.assertNotIn(item, json.dumps(result))
        self.assertIn("exid_reference", {w["code"] for w in result["warnings"]})
        private = export_gedcom_text(tree, gedcom_version="5.5.1", redact_living=False)
        self.assertIn("1 _EXID registry-77", private["gedcom"])

    def test_family_privacy_uses_both_sides_of_the_links_before_branch_selection(self):
        text = document(
            "0 @I1@ INDI\n1 NAME Known /Fable/\n1 DEAT Y\n1 FAMS @F@\n"
            "0 @I2@ INDI\n1 NAME Unknown /Visitor/\n1 FAMS @F@\n"
            "0 @I3@ INDI\n1 NAME Child /Fable/\n1 DEAT Y\n1 FAMC @F@\n1 NOTE Told by Unknown Visitor\n"
            "0 @F@ FAM\n1 HUSB @I1@\n1 CHIL @I3@\n1 MARR\n2 DATE 1984\n1 NOTE Secret\n1 SOUR @S@\n"
            "0 @S@ SOUR\n1 TITL Wedding"
        )
        result = export_gedcom_text(parse_gedcom(text), root_xref="@I1@", direction="descendants")
        self.assertEqual(result["counts"]["individuals"], 2)
        self.assertEqual(result["counts"]["sources"], 0)
        self.assertIn("0 @F1@ FAM\n1 HUSB @I1@\n1 CHIL @I2@\n0 ", result["gedcom"])
        for item in ("Unknown", "Visitor", "1984", "Secret", "Wedding"):
            self.assertNotIn(item, result["gedcom"])
        self.assert_linked(result["gedcom"])

    def test_family_evidence_prevents_releasing_ancient_birth_with_recent_family(self):
        text = document(
            "0 @A@ INDI\n1 BIRT\n2 DATE 1800\n1 NAME Recent /Parent/\n1 FAMS @F@\n"
            "0 @B@ INDI\n1 BIRT\n2 DATE 2010\n0 @F@ FAM\n1 HUSB @A@\n1 CHIL @B@"
        )
        result = export_gedcom_text(parse_gedcom(text), root_xref="@A@", max_generations=0)
        self.assertEqual(result["redacted_individuals"], 1)
        self.assertIn("1 NAME Living", result["gedcom"])
        self.assertNotIn("Recent", result["gedcom"])

    def test_private_family_or_living_spouse_retains_only_bare_links(self):
        for marker, spouse in (("1 RESN confidential\n", "1 DEAT Y\n"), ("", "")):
            with self.subTest(marker=marker):
                raw = document(
                    "0 @A@ INDI\n1 DEAT Y\n0 @B@ INDI\n"
                    + spouse
                    + "0 @F@ FAM\n"
                    + marker
                    + "1 HUSB @A@\n2 NOTE Secret\n1 WIFE @B@\n2 RELA Secret\n1 DIV\n2 DATE 1901\n1 NOTE Secret"
                )
                result = export_gedcom_text(parse_gedcom(raw))
                self.assertIn("0 @F1@ FAM\n1 HUSB @I1@\n1 WIFE @I2@\n0 ", result["gedcom"])
                self.assertNotIn("Secret", result["gedcom"])
                self.assertNotIn("1901", result["gedcom"])

    def test_missing_and_mistyped_pointers_drop_their_qualifiers_even_unredacted(self):
        tags = ["HUSB", "WIFE", "CHIL", "FAMC", "FAMS", "ASSO", "ALIA", "SOUR", "NOTE", "SNOTE", "OBJE", "REPO", "SUBM"]
        text = document(
            "0 @A@ INDI\n1 DEAT Y\n"
            + "".join(f"1 {tag} @ABSENT@\n2 NOTE PrivateDetails\n" for tag in tags)
            + "1 SOUR @A@\n2 PAGE PrivateDetails\n1 FAMC @S@\n0 @S@ SOUR\n1 TITL Example"
        )
        for redact in (False, True):
            result = export_gedcom_text(parse_gedcom(text), redact_living=redact)
            self.assert_linked(result["gedcom"])
            self.assertNotIn("ABSENT", json.dumps(result))
            self.assertNotIn("PrivateDetails", result["gedcom"])
            self.assertIn("dropped_pointer", {w["code"] for w in result["warnings"]})

    def test_parser_diagnostics_are_never_copied(self):
        tree = parse_gedcom(document("0 @SecretLabel@ INDI\n1 NAME Secret /Name/\n1 _SecretTag Private"))
        tree.warn("Raw parser text @SecretLabel@ Private Secret Name")
        result = export_gedcom_text(tree)
        self.assertNotIn("Secret", json.dumps(result))
        self.assertEqual([w["count"] for w in result["warnings"] if w["code"] == "parse_warnings"], [1])

    def test_every_spouse_in_the_raw_family_counts(self):
        tree = parse_gedcom(
            document(
                "0 @A@ INDI\n1 DEAT Y\n0 @B@ INDI\n1 DEAT Y\n0 @L@ INDI\n1 NAME Laurie /Fable/\n"
                "0 @F@ FAM\n1 HUSB @A@\n1 WIFE @B@\n1 WIFE @L@\n2 NOTE Secret\n1 MARR\n2 DATE 2008\n1 NOTE PrivateMeeting"
            )
        )
        result = export_gedcom_text(tree)
        self.assertIn("0 @F1@ FAM\n1 HUSB @I1@\n1 WIFE @I2@\n1 WIFE @I3@\n0 ", result["gedcom"])
        for item in ("Secret", "2008", "PrivateMeeting", "Laurie"):
            self.assertNotIn(item, json.dumps(result))

    def test_living_child_family_retains_only_public_event_details_and_bare_source_links(self):
        tree = parse_gedcom(
            document(
                "0 @A@ INDI\n1 DEAT Y\n0 @L@ INDI\n1 NAME Laurie /Fable/\n"
                "0 @F@ FAM\n1 HUSB @A@\n2 DATE SecretDetail\n1 CHIL @L@\n1 MARR SecretValue\n"
                "2 DATE 1899\n2 PLAC SecretPlace\n3 RESN privacy\n2 SOUR @S@\n3 PAGE SecretPage\n"
                "1 DIV\n2 RESN privacy\n2 DATE SecretYear\n0 @S@ SOUR\n1 TITL Register"
            )
        )
        result = export_gedcom_text(tree)
        self.assertIn("1 MARR\n2 DATE 1899\n2 SOUR @S1@\n0 @S1@ SOUR", result["gedcom"])
        self.assertNotIn("Secret", json.dumps(result))

    def test_mixed_case_text_bad_links_and_legacy_email_in_a_modern_file(self):
        tree = parse_gedcom(
            document(
                "0 @P@ INDI\n1 NAME Ada /Flint/\n1 DEAT Y\n1 RESN locked\n1 FAMS @F@\n"
                "1 NOTE The book of Alice\n1 ASSO private text\n2 NOTE private text\n"
                "1 ALIA @@LivingAlias@\n2 RELA private text\n1 FACT @L@\n2 TYPE private text\n"
                "1 NOTE Address ordinary@@example.test\n1 NOTE Public\n2 CONT private text\n3 RESN privacy\n"
                "0 @L@ INDI\n1 NAME Alice /Smith/\n1 FAMC @F@\n0 @F@ FAM\n1 WIFE @P@\n1 CHIL @L@",
                "7.0",
            )
        )
        result = export_gedcom_text(tree)
        text = result["gedcom"]
        for item in ("alice", "private text", "LivingAlias", "example.test", "1 FACT"):
            self.assertNotIn(item.casefold(), text.casefold())
        self.assertIn("1 RESN locked", text)
        self.assertIn("1 NOTE Public", text)

    def test_free_text_in_dates_and_paths_is_scrubbed_but_a_calendar_is_not_a_name(self):
        tree = parse_gedcom(
            document(
                "0 @P@ INDI\n1 NAME Clara /Fable/\n1 DEAT Y\n1 FAMS @F@\n1 BIRT\n2 DATE JULIAN 5 MAY 1700\n"
                "1 RESI\n2 DATE INT 1880 (from Alice)\n1 NOTE Asked %41lice\n1 NOTE Asked mail%40example.test\n"
                "1 EXID https://example.test/FamilyOfAlice\n1 OBJE @O@\n0 @O@ OBJE\n1 FILE Photos/ALBUMAlice.jpg\n"
                "0 @L@ INDI\n1 NAME Alice /Flint/\n1 FAMC @F@\n0 @F@ FAM\n1 WIFE @P@\n1 CHIL @L@\n"
                "0 @J@ INDI\n1 NAME Julian /May/",
                "7.0",
            )
        )
        for version, calendar in (("7.0", "JULIAN"), ("5.5.1", "@#DJULIAN@")):
            with self.subTest(version=version):
                result = export_gedcom_text(tree, gedcom_version=version)
                self.assertIn(f"2 DATE {calendar} 5 MAY 1700", result["gedcom"])
                for item in ("alice", "%41lice", "example.test", "photos/"):
                    self.assertNotIn(item, json.dumps(result).casefold())

    def test_input_a_and_b_kin_names_and_nicknames_scrubbed_across_versions_and_shared_records(self):
        input_a = document(
            "0 @I1@ INDI\n1 NAME Edgar /Quill/\n1 BIRT\n2 DATE 1900\n1 DEAT Y\n1 FAMS @F1@\n"
            "1 NOTE His daughter Alice lives at 12 Elm Street, Tulsa.\n1 SOUR @S1@\n"
            "0 @I2@ INDI\n1 NAME Alice /Quill/\n1 BIRT\n2 DATE 1995\n1 FAMC @F1@\n"
            "0 @I3@ INDI\n1 NAME Alice /Marsh/\n1 BIRT\n2 DATE 1880\n1 DEAT Y\n"
            "0 @F1@ FAM\n1 HUSB @I1@\n1 CHIL @I2@\n"
            "0 @S1@ SOUR\n1 TITL Letters\n1 NOTE His daughter Alice lives at 12 Elm Street, Tulsa."
        )
        input_b = document(
            "0 @I1@ INDI\n1 NAME Edgar /Quill/\n1 BIRT\n2 DATE 1900\n1 DEAT Y\n1 FAMS @F1@\n"
            "1 NOTE His son Bill lives at 12 Elm Street, Tulsa.\n1 SOUR @S1@\n"
            "0 @I2@ INDI\n1 NAME William /Quill/\n1 BIRT\n2 DATE 1995\n1 FAMC @F1@\n"
            "0 @F1@ FAM\n1 HUSB @I1@\n1 CHIL @I2@\n"
            "0 @S1@ SOUR\n1 TITL Letters\n1 NOTE His son Bill lives at 12 Elm Street, Tulsa."
        )
        for label, raw, forbidden in (
            ("input_a", input_a, ("12 Elm Street", "Tulsa", "His daughter Alice")),
            ("input_b", input_b, ("12 Elm Street", "Tulsa", "Bill", "William")),
        ):
            for version in ("5.5.1", "7.0"):
                with self.subTest(case=label, version=version):
                    text = export_gedcom_text(parse_gedcom(raw), gedcom_version=version)["gedcom"]
                    for token in forbidden:
                        self.assertNotIn(token.casefold(), text.casefold(), text)
                    self.assertIn("1 NAME Edgar /Quill/", text)
                    if label == "input_a":
                        self.assertIn("1 NAME Alice /Marsh/", text)

    def test_visible_ancestor_own_name_and_parts_preserved_when_living_namesake_exists(self):
        raw = document(
            "0 @D@ INDI\n1 NAME Mr. John /Smith/ Sr.\n2 NPFX Mr.\n2 GIVN John\n2 SURN Smith\n2 NSFX Sr.\n2 NICK Johnny\n"
            "2 NOTE Visited living John Smith in 2020\n"
            "1 BIRT\n2 DATE 1850\n1 DEAT\n2 DATE 1901\n"
            "0 @L@ INDI\n1 NAME John /Smith/\n1 BIRT\n2 DATE 1995"
        )
        for version in ("5.5.1", "7.0"):
            with self.subTest(version=version):
                text = export_gedcom_text(parse_gedcom(raw), gedcom_version=version)["gedcom"]
                self.assertIn("1 NAME Mr. John /Smith/ Sr.\n", text)
                self.assertIn("2 GIVN John\n2 SURN Smith\n2 NSFX Sr.\n2 NICK Johnny\n", text)
                self.assertNotIn("2020", text)
                self.assertIn("2 NOTE [Living]\n", text)

    def test_living_virginia_baker_does_not_wipe_places_occupations_or_lowercase_prose(self):
        raw = document(
            "0 @D@ INDI\n1 NAME Arthur /Pendleton/\n1 BIRT\n2 DATE 1850\n2 PLAC Richmond, Virginia, USA\n1 DEAT Y\n"
            "1 OCCU baker\n1 NOTE He worked as a baker.\n1 NOTE worked as a baker\n"
            "1 PROP PLSS: NE 1/4 Sec 12 T10N R3E in Virginia\n2 DATE 1885\n"
            "1 SOUR @S@\n1 EXID https://example.test/VirginiaBaker\n1 OBJE @O@\n"
            "0 @S@ SOUR\n1 TITL Virginia Marriages, 1785-1940\n1 REPO @R@\n"
            "0 @R@ REPO\n1 NAME Library of Virginia\n"
            "0 @O@ OBJE\n1 FILE Photos/VirginiaBaker.jpg\n"
            "0 @L@ INDI\n1 NAME Virginia /Baker/\n1 BIRT\n2 DATE 1995"
        )
        for version in ("5.5.1", "7.0"):
            with self.subTest(version=version):
                text = export_gedcom_text(parse_gedcom(raw), gedcom_version=version)["gedcom"]
                self.assertIn("2 PLAC Richmond, Virginia, USA\n", text)
                self.assertIn("1 OCCU baker\n", text)
                self.assertIn("1 NOTE He worked as a baker.\n", text)
                self.assertIn("1 NOTE worked as a baker\n", text)
                self.assertIn("1 PROP PLSS: NE 1/4 Sec 12 T10N R3E in Virginia\n", text)
                self.assertIn("1 TITL Virginia Marriages, 1785-1940\n", text)
                self.assertIn("1 NAME Library of Virginia\n", text)
                self.assertNotIn("VirginiaBaker", text)

    def test_shared_note_uses_citing_person_for_living_relative_scrubbing(self):
        raw = document(
            "0 @I1@ INDI\n1 NAME Edgar /Quill/\n1 BIRT\n2 DATE 1900\n1 DEAT Y\n1 FAMS @F1@\n1 NOTE @N1@\n"
            "1 RESI\n2 DATE 1920\n2 PLAC Home of Alice, 12 Elm Street, Tulsa\n"
            "0 @I2@ INDI\n1 NAME Alice /Quill/\n1 BIRT\n2 DATE 1995\n1 FAMC @F1@\n"
            "0 @I3@ INDI\n1 NAME Alice /Marsh/\n1 BIRT\n2 DATE 1880\n1 DEAT Y\n"
            "0 @F1@ FAM\n1 HUSB @I1@\n1 CHIL @I2@\n1 MARR\n2 PLAC Home of Alice, 12 Elm Street, Tulsa\n"
            "0 @N1@ NOTE Alice lives at 12 Elm Street, Tulsa."
        )
        for version in ("5.5.1", "7.0"):
            with self.subTest(version=version):
                text = export_gedcom_text(parse_gedcom(raw), gedcom_version=version)["gedcom"]
                self.assertNotIn("12 Elm Street", text)
                self.assertNotIn("Tulsa", text)
                self.assertNotIn("Home of Alice", text)
                self.assertIn("1 NAME Edgar /Quill/", text)
                self.assertIn("1 NAME Alice /Marsh/", text)

    def test_one_word_surname_correction_does_not_wipe_places_or_notes(self):
        tree = parse_gedcom(
            document(
                "0 @I1@ INDI\n1 NAME /Smith/\n1 DEAT Y\n"
                "0 @I2@ INDI\n1 NAME Mary /Smith/\n1 BIRT\n2 DATE 1880\n2 PLAC Fort Smith, Arkansas\n1 DEAT Y\n"
                "1 NOTE Mary Smith kept the Smith farm."
            )
        )
        tree.individuals["@I1@"]["name"] = "John /Smith/"
        text = export_gedcom_text(tree)["gedcom"]
        self.assertIn("2 PLAC Fort Smith, Arkansas\n", text)
        self.assertIn("1 NOTE Mary Smith kept the Smith farm.\n", text)

    def test_confidential_surname_keeps_open_given_name_and_renamed_given_matching_surname_redacts(self):
        # A: Dead Mary /Jones/ with confidential alternate surname Mary /Smith/ keeps Mary open elsewhere.
        raw_a = document(
            "0 @I1@ INDI\n1 NAME Mary /Jones/\n1 NAME Mary /Smith/\n2 RESN confidential\n1 DEAT Y\n"
            "0 @I2@ INDI\n1 NAME Arthur /Pendleton/\n1 DEAT Y\n"
            "1 NOTE His wife Mary died in 1890.\n1 NOTE His daughter Mary married in 1880."
        )
        for version in ("5.5.1", "7.0"):
            with self.subTest(case="A", version=version):
                text = export_gedcom_text(parse_gedcom(raw_a), gedcom_version=version)["gedcom"]
                self.assertIn("1 NOTE His wife Mary died in 1890.\n", text)
                self.assertIn("1 NOTE His daughter Mary married in 1880.\n", text)
                self.assertNotIn("Smith", text)

        # B: Living son Thomas renamed to Tomasz /Quill/ with dead John /Thomas/ elsewhere still redacts after kin word.
        tree_b = parse_gedcom(
            document(
                "0 @I1@ INDI\n1 NAME Edgar /Quill/\n1 BIRT\n2 DATE 1900\n1 DEAT Y\n1 FAMS @F1@\n"
                "1 NOTE His son Thomas lives at 12 Elm Street, Tulsa.\n"
                "0 @I2@ INDI\n1 NAME Thomas /Quill/\n1 BIRT\n2 DATE 1995\n1 FAMC @F1@\n"
                "0 @I3@ INDI\n1 NAME John /Thomas/\n1 BIRT\n2 DATE 1870\n1 DEAT Y\n"
                "0 @F1@ FAM\n1 HUSB @I1@\n1 CHIL @I2@"
            )
        )
        tree_b.individuals["@I2@"]["name"] = "Tomasz /Quill/"
        for version in ("5.5.1", "7.0"):
            with self.subTest(case="B", version=version):
                text = export_gedcom_text(tree_b, gedcom_version=version)["gedcom"]
                self.assertNotIn("12 Elm Street", text)
                self.assertNotIn("Tulsa", text)
                self.assertNotIn("His son Thomas", text)
                self.assertIn("1 NAME John /Thomas/", text)

    def test_withheld_alias_and_renamed_or_deleted_living_names_scrubbed_when_used_alone(self):
        raw_alias = document(
            "0 @D@ INDI\n1 NAME Public /Fable/\n1 NAME Willow /Fable/\n2 RESN confidential\n1 DEAT Y\n"
            "1 NOTE Known as Willow at home"
        )
        for version in ("5.5.1", "7.0"):
            text = export_gedcom_text(parse_gedcom(raw_alias), gedcom_version=version)["gedcom"]
            self.assertNotIn("Willow", text)
            self.assertIn("1 NAME Public /Fable/", text)

        raw_edit = document(
            "0 @I1@ INDI\n1 NAME Edgar /Quill/\n1 BIRT\n2 DATE 1900\n1 DEAT Y\n1 FAMS @F1@\n"
            "1 NOTE His daughter Alice lives at 12 Elm Street, Tulsa.\n"
            "0 @I2@ INDI\n1 NAME Alice /Quill/\n1 BIRT\n2 DATE 1995\n1 FAMC @F1@\n"
            "0 @F1@ FAM\n1 HUSB @I1@\n1 CHIL @I2@"
        )
        renamed = parse_gedcom(raw_edit)
        renamed.individuals["@I2@"]["name"] = "Alyce /Quill/"
        deleted = parse_gedcom(raw_edit)
        del deleted.individuals["@I2@"]
        for label, tree in (("renamed", renamed), ("deleted", deleted)):
            for version in ("5.5.1", "7.0"):
                with self.subTest(case=label, version=version):
                    text = export_gedcom_text(tree, gedcom_version=version)["gedcom"]
                    self.assertNotIn("12 Elm Street", text)
                    self.assertNotIn("Alice", text)

    def test_famc_pedi_and_stat_disproven_preserved_for_visible_and_omitted_for_hidden(self):
        raw = document(
            "0 @P@ INDI\n1 NAME Ada /Flint/\n1 DEAT Y\n1 FAMS @F1@\n"
            "0 @D@ INDI\n1 NAME Dead /Child/\n1 DEAT Y\n1 FAMC @F1@\n2 PEDI adopted\n2 STAT disproven\n2 NOTE PrivateNote\n"
            "1 FAMC @F2@\n2 STAT disproven\n2 NOTE SecretParentNote\n"
            "0 @LP@ INDI\n1 NAME Living /Parent/\n1 BIRT\n2 DATE 1990\n1 FAMS @F2@\n"
            "0 @L1@ INDI\n1 NAME Hidden /Disproven/\n1 BIRT\n2 DATE 2000\n1 FAMC @F1@\n2 STAT disproven\n"
            "0 @L2@ INDI\n1 NAME Hidden /Real/\n1 BIRT\n2 DATE 2002\n1 FAMC @F1@\n"
            "0 @F1@ FAM\n1 WIFE @P@\n1 CHIL @D@\n1 CHIL @L1@\n1 CHIL @L2@\n"
            "0 @F2@ FAM\n1 RESN confidential\n1 HUSB @LP@\n1 CHIL @D@"
        )
        result = export_gedcom_text(parse_gedcom(raw))
        text = result["gedcom"]
        self.assertIn("1 FAMC @F1@\n2 PEDI ADOPTED\n2 STAT DISPROVEN\n", text)
        self.assertIn("1 FAMC @F2@\n2 STAT DISPROVEN\n", text)
        self.assertNotIn("PrivateNote", text)
        self.assertNotIn("SecretParentNote", text)
        # Disproven hidden child @I4@ (@L1@) has no FAMC @F1@ and no CHIL @I4@ in @F1@.
        self.assertIn("0 @I4@ INDI\n1 NAME Living\n0 @I5@ INDI\n1 NAME Living\n1 FAMC @F1@\n", text)
        self.assertIn("0 @F1@ FAM\n1 WIFE @I1@\n1 CHIL @I2@\n1 CHIL @I5@\n", text)
        self.assert_linked(text)

    def test_old_names_and_private_aliases_are_scrubbed_from_other_records_after_edits(self):
        tree = parse_gedcom(
            document(
                "0 @D@ INDI\n1 NAME Public /Fable/\n1 NAME Willow /Fable/\n2 RESN confidential\n1 DEAT Y\n"
                "1 NOTE Alias Willow Fable\n1 NOTE Artist Alice Smith\n1 NOTE From Revised Example\n"
                "1 SOUR @S@\n2 DATA\n3 TEXT Typed by Nora Branch\n0 @S@ SOUR\n1 TITL Notes by Willow\n"
                "0 @L@ INDI\n1 NAME Alice /Smith/\n0 @N@ INDI\n1 NAME Nora /Branch/"
            )
        )
        tree.individuals["@L@"]["name"] = "Revised Example"
        del tree.individuals["@N@"]
        for version in ("7.0", "5.5.1"):
            with self.subTest(version=version):
                result = export_gedcom_text(tree, gedcom_version=version)
                self.assertIn("1 NAME Public /Fable/", result["gedcom"])
                self.assertIn("3 TEXT [Living]", result["gedcom"])
                self.assertEqual(result["counts"]["individuals"], 2)
                for word in ("Willow", "Alice", "Smith", "Revised", "Nora", "Branch"):
                    self.assertNotIn(word, json.dumps(result))
        private = export_gedcom_text(tree, redact_living=False)["gedcom"]
        self.assertIn("1 NAME Willow /Fable/\n2 RESN confidential", private)
        self.assertIn("1 NAME Revised /Example/", private)
        self.assertIn("1 NOTE Artist Alice Smith", private)
        self.assertNotIn("0 @N@ INDI", private)


class BranchAndEditTests(unittest.TestCase):
    def test_generations_are_directed_and_citations_follow_the_branch(self):
        tree = parse_gedcom((FIXTURES / "synthetic_family_551.ged").read_text(encoding="utf-8"))
        cases = [
            ("@I1@", "ancestors", 0, {1}, set()),
            ("@I1@", "ancestors", 1, {1, 2, 3}, {2}),
            ("@I1@", "ancestors", 2, {1, 2, 3, 4, 5}, {1, 2}),
            ("@I4@", "descendants", 2, {1, 2, 4, 6}, {1, 2}),
            ("@I2@", "both", 1, {1, 2, 4, 5, 6}, {1, 2}),
            ("@I6@", "descendants", 20, {6}, set()),
        ]
        for root, way, generations, people, families in cases:
            with self.subTest(root=root, way=way, generations=generations):
                report = export_gedcom_text(
                    tree, root_xref=root, direction=way, max_generations=generations, redact_living=False
                )
                text = report["gedcom"]
                part = parse_gedcom(text)
                self.assertEqual(set(part.individuals), {f"@I{i}@" for i in people})
                self.assertEqual(set(part.families), {f"@F{i}@" for i in families})
                self.assertEqual(set(part.sources), {"@S1@"} if people & {2, 3, 4, 5} else set())
                self.assertFalse(set(re.findall(r"^1 [A-Z]+ (@[^@\n]+@)$", text, re.M)) - part.raw_by_xref.keys())

    def test_one_sided_links_disproven_links_cycles_and_renamed_root(self):
        tree = parse_gedcom(
            document(
                "0 @Odd Root@ INDI\n1 FAMS @F@\n1 FAMC @G@\n0 @B@ INDI\n1 FAMC @F@\n1 FAMS @G@\n"
                "0 @C@ INDI\n1 FAMC @F@\n2 STAT disproven\n0 @F@ FAM\n1 CHIL @C@\n0 @G@ FAM"
            )
        )
        for direction in ("ancestors", "descendants", "both"):
            exported = export_gedcom_text(tree, root_xref="@Odd Root@", direction=direction, redact_living=False)
            self.assertEqual(exported["counts"]["individuals"], 2)
            self.assertNotIn("@C@", exported["gedcom"])
            self.assertIn("@B@", exported["gedcom"])

    def test_subtree_keeps_transitive_citations_and_stops_at_associations(self):
        raw = document(
            "0 @A@ INDI\n1 NAME Branch\n1 BIRT\n2 SOUR @S@\n3 PAGE 4\n1 ASSO @Z@\n2 NOTE Outside\n"
            "0 @Z@ INDI\n1 NAME Outside\n1 SOUR @OTHER@\n0 @S@ SOUR\n1 REPO @R@\n1 NOTE @N@\n"
            "0 @R@ REPO\n1 NAME Indexed\n0 @N@ NOTE Summary\n1 SOUR @S@\n1 OBJE @O@\n0 @O@ OBJE\n1 FILE scan.jpg\n"
            "0 @OTHER@ SOUR\n1 TITL Outside"
        )
        text = unredacted(raw, root_xref="@A@")
        self.assertEqual(set(parse_gedcom(text).raw_by_xref), {"@A@", "@S@", "@R@", "@N@", "@O@"})
        self.assertIn("2 SOUR @S@\n3 PAGE 4", text)
        self.assertNotIn("Outside", text)

    def test_invalid_options_and_ambiguous_records_fail_closed(self):
        tree = parse_gedcom(MIXED)
        for keywords in (
            {"direction": "sideways"},
            {"gedcom_version": "5.5"},
            {"max_lifespan": 109},
            {"redact_living": 0},
            {"redact_living": None},
            {"redact_living": "false"},
            {"max_generations": -1},
            {"max_generations": True},
            {"max_generations": 21},
            {"root_xref": ""},
            {"root_xref": "@PrivateUnknown@"},
        ):
            with self.subTest(keywords=keywords):
                with self.assertRaises((TypeError, ValueError)) as error:
                    export_gedcom_text(tree, **keywords)
                self.assertNotIn("PrivateUnknown", str(error.exception))
        duplicate = parse_gedcom(document("0 @Sensitive@ INDI\n1 NAME Hidden\n0 @Sensitive@ INDI\n1 DEAT Y"))
        with self.assertRaisesRegex(ValueError, "Duplicate") as error:
            export_gedcom_text(duplicate)
        self.assertNotIn("Sensitive", str(error.exception))

    def test_edits_preserve_unknown_fields_and_the_preferred_event_qualifiers(self):
        tree = parse_gedcom(
            document(
                "0 @I@ INDI\n1 NAME Ori /Example/\n2 GIVN Ori\n2 SURN Example\n2 _META tag\n1 NAME Alt /Name/\n"
                "1 BIRT\n2 NOTE first stub\n1 BIRT\n2 DATE 1870\n2 PLAC Field\n2 _VENDOR untouched\n"
                "2 SOUR @S@\n3 PAGE Sheet\n3 DATA\n4 TEXT detail\n3 QUAY 2\n1 DEAT Y\n1 _ORIGINAL yes\n"
                "1 FAMS @F@\n1 NOTE @N@\n1 _EXID old-id\n1 SOUR @S@\n2 PAGE 1\n"
                "0 @F@ FAM\n1 HUSB @I@\n1 MARR\n2 DATE 1890\n0 @S@ SOUR\n1 TITL Old\n1 _EXTRA more\n"
                "0 @N@ NOTE Old note\n1 CONT continuation\n0 @O@ OBJE\n1 FILE photo.jpg\n2 FORM jpg"
            )
        )
        before = copy.deepcopy(tree.raw_nodes)
        person = tree.individuals["@I@"]
        person["name"] = "Edited Sample"
        person["birth"]["date"] = "1871"
        person["death"] = {"date": "1940"}
        person["external_ids"] = ["new-id"]
        person["famc"] = ["@F2@"]
        person["fams"] = []
        person["sources"].append("@T@")
        tree.families["@F@"]["marriage"]["date"] = "1891"
        tree.families["@F2@"] = {"children": ["@I@"]}
        tree.notes["@N@"] = "Replacement\nLine"
        tree.media["@O@"]["file"] = "new.jpg"
        tree.sources["@S@"]["title"] = "Corrected"
        tree.sources["@T@"] = {"title": "Added"}
        text = export_gedcom_text(tree, redact_living=False)["gedcom"]
        self.assertEqual(before, tree.raw_nodes)
        self.assertIn("1 NAME Edited /Sample/\n2 GIVN Edited\n2 SURN Sample\n2 _META tag\n1 NAME Alt /Name/", text)
        self.assertIn("1 BIRT\n2 NOTE first stub\n1 BIRT\n2 DATE 1871\n2 PLAC Field\n2 _VENDOR untouched", text)
        self.assertIn("2 SOUR @S@\n3 PAGE Sheet\n3 DATA\n4 TEXT detail\n3 QUAY 2", text)
        self.assertIn("1 DEAT\n2 DATE 1940\n1 _ORIGINAL yes", text)
        self.assertIn("1 MARR\n2 DATE 1891", text)
        self.assertIn("1 TITL Corrected\n1 _EXTRA more", text)
        self.assertIn("1 FILE new.jpg\n2 FORM jpg", text)
        self.assertIn("1 SOUR @S@\n2 PAGE 1", text)
        parsed = parse_gedcom(text)
        edited = parsed.individuals["@I@"]
        self.assertEqual(edited["external_ids"], ["new-id"])
        self.assertEqual(edited["famc"], ["@F2@"])
        self.assertEqual(edited["fams"], [])
        self.assertEqual(edited["sources"], ["@S@", "@T@"])
        self.assertEqual(parsed.notes["@N@"], "Replacement\nLine")
        self.assertIn("@T@", parsed.sources)
        self.assertIn("@F2@", parsed.families)
        del tree.sources["@S@"]
        updated = export_gedcom_text(tree, redact_living=False)["gedcom"]
        self.assertNotIn("@S@", updated)
        self.assertNotIn("3 PAGE Sheet", updated)

    def test_new_normalized_tree_with_event_citation_and_external_id(self):
        tree = GedcomTree(
            individuals={
                "@P@": {
                    "given_name": "Vera",
                    "surname": "Fiction",
                    "sex": "F",
                    "birth": {
                        "date": "1850",
                        "place": "Sample",
                        "sources": [
                            {"xref": "@S@", "page": "folio 8", "data": {"text": "Line one\nLine two"}, "quay": 0},
                        ],
                    },
                    "death_year": 1900,
                    "external_ids": ["https://example.test/ABC"],
                    "notes": ["@N@"],
                }
            },
            sources={"@S@": {"title": "Civil register", "author": "Archivist", "publication": "Example press"}},
            notes={"@N@": "A line\nAnother"},
        )
        text = export_gedcom_text(tree, redact_living=False)["gedcom"]
        self.assertIn("1 NAME Vera /Fiction/", text)
        self.assertIn("2 SOUR @S@\n3 PAGE folio 8\n3 DATA\n4 TEXT Line one\n5 CONT Line two\n3 QUAY 0", text)
        self.assertIn("1 EXID https://example.test/ABC", text)
        self.assertIn("0 @S@ SOUR\n1 TITL Civil register\n1 AUTH Archivist\n1 PUBL Example press", text)
        self.assertIn("0 @N@ SNOTE A line\n1 CONT Another", text)
        person = parse_gedcom(text).individuals["@P@"]
        self.assertEqual((person["birth_year"], person["death_year"]), (1850, 1900))
        self.assertEqual(person["birth"]["sources"], ["@S@"])
        self.assertEqual(person["notes"], ["@N@"])

    def test_date_edits_refresh_privacy_evidence(self):
        tree = parse_gedcom(document("0 @One@ INDI\n1 NAME Recent /Infant/\n1 BIRT\n2 DATE 1800"))
        tree.individuals["@One@"]["birth"]["date"] = "2020"
        result = export_gedcom_text(tree)
        self.assertEqual(result["redacted_individuals"], 1)
        self.assertNotIn("Recent", result["gedcom"])
        self.assertNotIn("2020", result["gedcom"])

    def test_removing_an_event_does_not_transfer_its_qualifiers(self):
        tree = parse_gedcom(
            document(
                "0 @P@ INDI\n1 BIRT\n2 DATE 1800\n1 BURI N\n1 CENS\n2 DATE 1840\n2 _FORM discarded\n"
                "1 CENS\n2 DATE 1850\n2 _FORM kept\n2 SOUR @S@\n3 PAGE 5\n1 _LIVING Y\n"
                "1 DEAT\n2 DATE 1899\n2 _VERIFY checked\n0 @S@ SOUR\n1 TITL Return"
            )
        )
        person = tree.individuals["@P@"]
        person["events"].pop(1)
        person["death"]["date"] = "1898"
        text = export_gedcom_text(tree, redact_living=False)["gedcom"]
        self.assertNotIn("discarded", text)
        self.assertIn("1 BURI N\n1 CENS\n2 DATE 1850\n2 _FORM kept\n2 SOUR @S@\n3 PAGE 5", text)
        self.assertIn("1 _LIVING Y\n1 DEAT\n2 DATE 1898\n2 _VERIFY checked", text)
        self.assertEqual(text.count("1 CENS\n"), 1)

    def test_family_edits_use_the_preferred_occurrence_even_when_adding_an_event(self):
        tree = parse_gedcom(document("0 @F@ FAM\n1 DIV N\n1 DIV\n2 _DRAFT yes\n1 DIV\n2 DATE 1812\n2 _PROOF yes"))
        family = tree.families["@F@"]
        family["marriage"] = {"date": "1800"}
        family["divorce"]["date"] = "1813"
        text = export_gedcom_text(tree, redact_living=False)["gedcom"]
        self.assertIn("1 DIV N\n1 DIV\n2 _DRAFT yes\n1 DIV\n2 DATE 1813\n2 _PROOF yes\n1 MARR\n2 DATE 1800", text)

    def test_edited_qualifiers_and_deleted_names_do_not_retain_stale_values(self):
        tree = parse_gedcom(
            document(
                "0 @P@ INDI\n1 NAME Before /Edit/\n2 GIVN Before\n1 FAMC @F@\n2 PEDI birth\n2 _META parent\n"
                "1 EXID old\n2 TYPE https://example.test/code\n0 @F@ FAM\n1 CHIL @P@\n"
                "0 @O@ OBJE\n1 FILE old.jpg\n2 TITL Former\n2 FORM jpg",
                "7.0",
            )
        )
        person = tree.individuals["@P@"]
        person["name"] = ""
        person["external_ids"] = ["corrected"]
        person["famc_pedi"]["@F@"] = "adopted"
        tree.media["@O@"].update(file="photo.jpg", title="Archive")
        text = export_gedcom_text(tree, redact_living=False)["gedcom"]
        self.assertNotIn("Before", text)
        self.assertNotIn("Former", text)
        self.assertIn("1 EXID corrected\n2 TYPE https://example.test/code", text)
        self.assertIn("1 FAMC @F@\n2 PEDI ADOPTED\n2 _META parent", text)
        self.assertIn("1 FILE photo.jpg\n2 TITL Archive\n2 FORM jpg", text)
        person["famc_pedi"]["@F@"] = "disproven"
        text = export_gedcom_text(tree, redact_living=False)["gedcom"]
        self.assertEqual(parse_gedcom(text).individuals["@P@"]["famc_pedi"], {"@F@": "disproven"})

    def test_synthetic_key_cannot_shadow_an_unmodeled_or_new_record(self):
        for existing in ("0 @P@ REPO", "0 @P@ INDI"):
            with self.subTest(existing=existing):
                tree = parse_gedcom(document(existing))
                tree.notes["@P@"] = "Collision"
                with self.assertRaisesRegex(ValueError, "[Dd]uplicate"):
                    export_gedcom_text(tree)

    def test_additions_and_removals_preserve_inline_file_groups_and_other_name_variants(self):
        tree = parse_gedcom(
            document(
                "0 @P@ INDI\n1 NAME Casey /Fable/\n2 NICK Kit\n1 NAME Cora /Fable/\n2 TYPE aka\n"
                "1 OBJE\n2 FILE first.jpg\n3 FORM jpg\n2 FILE second.jpg\n3 _DETAIL original\n2 NOTE Album\n"
                "1 OBJE @O@\n2 _COMMENT other\n0 @O@ OBJE\n1 FILE linked.jpg"
            )
        )
        before = copy.deepcopy(tree.raw_nodes)
        person = tree.individuals["@P@"]
        person["alt_names"].append("Cass Fable")
        person["media"].append("third.jpg")
        text = export_gedcom_text(tree, gedcom_version="5.5.1", redact_living=False)["gedcom"]
        self.assertIn("1 NAME Casey /Fable/\n2 NICK Kit\n1 NAME Cora /Fable/\n2 TYPE aka", text)
        self.assertNotIn("1 NAME Kit", text)
        self.assertIn("1 OBJE\n2 FILE first.jpg\n3 FORM jpg\n2 FILE second.jpg\n3 _DETAIL original\n2 NOTE Album", text)
        self.assertIn("1 OBJE @O@\n2 _COMMENT other", text)
        self.assertIn("1 OBJE\n2 FILE third.jpg", text)
        for key in ("media", "alt_names"):
            self.assertEqual(parse_gedcom(text).individuals["@P@"][key], person[key])
        person["alt_names"].remove("Cora Fable")
        person["media"] = ["second.jpg"]
        text = export_gedcom_text(tree, gedcom_version="5.5.1", redact_living=False)["gedcom"]
        self.assertNotIn("Cora", text)
        self.assertNotIn("first.jpg", text)
        self.assertNotIn("1 OBJE @O@", text)
        self.assertIn("1 OBJE\n2 FILE second.jpg\n3 _DETAIL original\n2 NOTE Album", text)
        self.assertEqual(before, tree.raw_nodes)

    def test_repeated_single_value_tags_edit_last_and_remove_all_duplicates(self):
        tree = parse_gedcom(
            document(
                "0 @A@ INDI\n1 NAME Partner /A/\n0 @B@ INDI\n1 NAME Partner /B/\n0 @C@ INDI\n1 NAME Partner /C/\n"
                "0 @F1@ FAM\n1 HUSB @A@\n1 HUSB @B@\n"
                "0 @R1@ REPO\n1 NAME Repo One\n0 @R2@ REPO\n1 NAME Repo Two\n0 @R3@ REPO\n1 NAME Repo Three\n"
                "0 @S1@ SOUR\n1 TITL A\n1 TITL B\n1 AUTH First\n1 AUTH Second\n1 REPO @R1@\n1 REPO @R2@\n"
                "0 @O1@ OBJE\n1 FILE front.jpg\n2 TITL PicA\n1 FILE back.jpg\n2 TITL PicB"
            )
        )
        tree.families["@F1@"]["husband"] = "@C@"
        tree.sources["@S1@"]["title"] = "C"
        tree.sources["@S1@"]["author"] = ""
        tree.sources["@S1@"]["repository"] = "@R3@"
        tree.media["@O1@"]["file"] = "back2.jpg"
        tree.media["@O1@"]["title"] = "PicC"
        edited = export_gedcom_text(tree, redact_living=False)["gedcom"]
        self.assertIn("0 @F1@ FAM\n1 HUSB @C@\n1 HUSB @B@\n", edited)
        self.assertIn("1 TITL C\n", edited)
        self.assertNotIn("1 TITL A", edited)
        self.assertNotIn("1 TITL B", edited)
        self.assertNotIn("1 AUTH ", edited)
        self.assertIn("1 REPO @R1@\n1 REPO @R3@\n", edited)
        self.assertNotIn("1 REPO @R2@", edited)
        self.assertIn("1 FILE front.jpg\n2 TITL PicA\n1 FILE back2.jpg\n2 TITL PicC\n", edited)
        self.assertNotIn("back.jpg", edited)
        self.assertNotIn("PicB", edited)
        parsed = parse_gedcom(edited)
        self.assertEqual(parsed.sources["@S1@"]["title"], "C")
        self.assertEqual(parsed.sources["@S1@"]["author"], "")
        self.assertEqual(parsed.sources["@S1@"]["repository"], "@R3@")
        self.assertEqual(parsed.media["@O1@"]["file"], "back2.jpg")
        self.assertEqual(parsed.media["@O1@"]["title"], "PicC")

        tree.sources["@S1@"]["title"] = ""
        tree.media["@O1@"]["title"] = ""
        removed = export_gedcom_text(tree, redact_living=False)["gedcom"]
        self.assertNotIn("1 TITL", removed)
        self.assertIn("1 FILE front.jpg\n2 TITL PicA\n1 FILE back2.jpg\n", removed)
        self.assertNotIn("PicC", removed)
        self.assertEqual(parse_gedcom(removed).sources["@S1@"]["title"], "")


class Issue32DateAndVoidTests(unittest.TestCase):
    def test_7_0_existing_phrase_keeps_unparsed_date_text(self):
        raw = document(
            "0 @P@ INDI\n1 NAME Ada /Flint/\n1 DEAT Y\n1 BIRT\n2 DATE Spring 1850\n3 PHRASE Old Style",
            version="7.0",
        )
        result = export_gedcom_text(parse_gedcom(raw), gedcom_version="7.0", redact_living=False)
        self.assertIn("3 PHRASE Spring 1850 (Old Style)\n", result["gedcom"])
        self.assertNotIn("2 DATE Spring 1850", result["gedcom"])

    def test_7_0_multiline_phrase_becomes_note_on_5_5_1_downgrade(self):
        raw = document(
            "0 @P@ INDI\n1 NAME Ada /Flint/\n1 DEAT Y\n1 BIRT\n2 DATE 1850\n3 PHRASE Old Style\n4 CONT second line",
            version="7.0",
        )
        text = export_gedcom_text(parse_gedcom(raw), gedcom_version="5.5.1", redact_living=False)["gedcom"]
        self.assertIn("2 DATE 1850\n2 NOTE Old Style\n3 CONT second line\n", text)
        self.assertNotIn("PHRASE", text)

    def test_void_placeholder_link_survives_7_0_export_and_not_5_5_1(self):
        raw = document("0 @F@ FAM\n1 CHIL @VOID@", version="7.0")
        text7 = export_gedcom_text(parse_gedcom(raw), gedcom_version="7.0", redact_living=False)["gedcom"]
        self.assertIn("0 @F@ FAM\n1 CHIL @VOID@\n", text7)
        text551 = export_gedcom_text(parse_gedcom(raw), gedcom_version="5.5.1", redact_living=False)["gedcom"]
        self.assertNotIn("@VOID@", text551)


class Issue32EmbeddedNameTests(unittest.TestCase):
    def test_living_relative_named_inside_visible_persons_name_is_scrubbed(self):
        raw = document(
            "0 @D@ INDI\n1 NAME Mary /Jones/ mother of Alice Quill\n1 DEAT Y\n"
            "0 @L@ INDI\n1 NAME Alice /Quill/\n1 BIRT\n2 DATE 2000",
            version="7.0",
        )
        for version in ("5.5.1", "7.0"):
            with self.subTest(version=version):
                text = export_gedcom_text(parse_gedcom(raw), gedcom_version=version)["gedcom"]
                self.assertIn("1 NAME Mary /Jones/", text)
                self.assertNotIn("Alice Quill", text)
                self.assertNotIn("Quill", text)


class Issue32PlaceTextWithheldGivenTests(unittest.TestCase):
    def test_place_text_naming_renamed_or_deleted_living_person_is_hidden(self):
        raw = document(
            "0 @D@ INDI\n1 NAME Edgar /Quill/\n1 BIRT\n2 DATE 1900\n1 DEAT Y\n1 FAMS @F@\n"
            "0 @L@ INDI\n1 NAME Thomas /Quill/\n1 BIRT\n2 DATE 1995\n1 FAMC @F@\n"
            "0 @J@ INDI\n1 NAME John /Thomas/\n1 BIRT\n2 DATE 1870\n1 DEAT Y\n"
            "0 @F@ FAM\n1 HUSB @D@\n1 CHIL @L@\n1 MARR\n2 PLAC Home of Thomas, 12 Elm Street, Tulsa"
        )
        for label in ("renamed", "deleted"):
            tree = parse_gedcom(raw)
            if label == "renamed":
                tree.individuals["@L@"]["name"] = "Tomasz /Quill/"
            else:
                del tree.individuals["@L@"]
            for version in ("5.5.1", "7.0"):
                with self.subTest(case=label, version=version):
                    text = export_gedcom_text(tree, gedcom_version=version)["gedcom"]
                    self.assertNotIn("12 Elm Street", text)
                    self.assertNotIn("Home of Thomas", text)
                    self.assertIn("1 NAME John /Thomas/", text)

    def test_place_text_naming_dead_person_sharing_surname_stays(self):
        raw = document(
            "0 @D@ INDI\n1 NAME Edgar /Quill/\n1 BIRT\n2 DATE 1900\n1 DEAT Y\n1 FAMS @F@\n"
            "0 @J@ INDI\n1 NAME John /Thomas/\n1 BIRT\n2 DATE 1870\n1 DEAT Y\n"
            "0 @F@ FAM\n1 HUSB @D@\n1 MARR\n2 PLAC Home of Thomas, 12 Elm Street, Tulsa"
        )
        for version in ("5.5.1", "7.0"):
            with self.subTest(version=version):
                text = export_gedcom_text(parse_gedcom(raw), gedcom_version=version)["gedcom"]
                self.assertIn("Home of Thomas, 12 Elm Street, Tulsa", text)


class Issue32SharedPriorNameAndSourceDataTests(unittest.TestCase):
    def test_renamed_living_prior_name_shared_with_dead_person_scopes_kin_refs(self):
        raw = document(
            "0 @D@ INDI\n1 NAME Edgar /Quill/\n1 BIRT\n2 DATE 1900\n1 DEAT Y\n1 FAMS @F@\n"
            "1 NOTE His son John Thomas lives at 12 Elm Street, Tulsa.\n"
            "0 @L@ INDI\n1 NAME John /Thomas/\n1 BIRT\n2 DATE 1995\n1 FAMC @F@\n"
            "0 @J@ INDI\n1 NAME John /Thomas/\n1 BIRT\n2 DATE 1850\n1 DEAT\n2 DATE 1901\n"
            "1 NOTE John Thomas (1850-1901) farmed at 5 Oak Road, Tulsa.\n"
            "0 @F@ FAM\n1 HUSB @D@\n1 CHIL @L@",
            version="7.0",
        )
        tree = parse_gedcom(raw)
        tree.individuals["@L@"]["name"] = "Tomasz /Quill/"
        for version in ("5.5.1", "7.0"):
            with self.subTest(version=version):
                text = export_gedcom_text(tree, gedcom_version=version)["gedcom"]
                self.assertNotIn("12 Elm Street", text)
                self.assertIn("1 NAME John /Thomas/", text)
                self.assertIn("(1850-1901) farmed at 5 Oak Road, Tulsa.", text)
                self.assertNotIn("1 NOTE John Thomas", text)

    def test_note_under_source_data_is_preserved_in_both_versions(self):
        raw = document(
            "0 @I@ INDI\n1 NAME Edgar /Quill/\n1 DEAT Y\n1 SOUR @S@\n2 PAGE p1\n2 DATA\n3 TEXT A citation\n"
            "0 @S@ SOUR\n1 TITL Letters\n1 DATA\n2 NOTE Top note\n3 CONT second line"
        )
        for version in ("5.5.1", "7.0"):
            with self.subTest(version=version):
                text = export_gedcom_text(parse_gedcom(raw), gedcom_version=version)["gedcom"]
                self.assertIn("1 DATA\n2 NOTE Top note\n3 CONT second line", text)
                self.assertIn("2 DATA\n3 TEXT A citation", text)


class Issue32BugbotFoldTests(unittest.TestCase):
    def test_name_tail_is_scrubbed_past_a_later_slash(self):
        raw = document(
            "0 @D@ INDI\n1 NAME Mary /Jones/ mother of Alice Quill / 1900\n1 DEAT Y\n"
            "0 @L@ INDI\n1 NAME Alice /Quill/\n1 BIRT\n2 DATE 2000",
            version="7.0",
        )
        for version in ("5.5.1", "7.0"):
            with self.subTest(version=version):
                text = export_gedcom_text(parse_gedcom(raw), gedcom_version=version)["gedcom"]
                self.assertIn("1 NAME Mary /Jones/", text)
                self.assertNotIn("Alice Quill", text)
                self.assertNotIn("Quill / 1900", text)
