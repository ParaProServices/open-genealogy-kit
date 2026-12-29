"""Synthetic legal descriptions, citations and redaction in GEDCOM 5.5.1 and 7.0."""

import json
import unittest

from open_genealogy import parse_gedcom, redact_person, redact_tree, validate_gedcom


def parse(*lines, version="7.0"):
    return parse_gedcom("\n".join(["0 HEAD", "1 GEDC", f"2 VERS {version}", *lines, "0 TRLR"]))


HISTORICAL = ("0 @I1@ INDI", "1 NAME Test /Fiction/", "1 BIRT", "2 DATE 1850")


class LandEventTests(unittest.TestCase):
    def test_property_and_residence_keep_their_own_sources(self):
        for version in ("5.5.1", "7.0"):
            with self.subTest(version=version):
                tree = parse(
                    *HISTORICAL,
                    "1 PROP NW 1/4, Sec. 7, T10N, R3E, Indian Meridian",
                    "2 PLAC Example County",
                    "2 DATE 8 MAR 1903",
                    "2 SOUR @S1@",
                    "3 PAGE accession no. TEST-7",
                    "1 RESI",
                    "2 DATE 1906",
                    "2 NOTE Metes and bounds: Beginning at the oak",
                    "3 CONT thence west to the brook.",
                    "2 SOUR @S2@",
                    "0 @S1@ SOUR",
                    "1 TITL Test patent",
                    "0 @S2@ SOUR",
                    "1 TITL Test survey",
                    version=version,
                )
                person = tree.individuals["@I1@"]
                _, prop, resi = person["events"]
                self.assertEqual((prop["tag"], prop["year"], prop["place"]), ("PROP", 1903, "Example County"))
                self.assertEqual((person["sources"], prop["sources"], resi["sources"]), ([], ["@S1@"], ["@S2@"]))
                self.assertEqual(
                    prop["legal_land_description"],
                    {
                        "system": "PLSS",
                        "raw": prop["value"],
                        "township": "10N",
                        "range": "3E",
                        "section": 7,
                    },
                )
                self.assertEqual(
                    resi["legal_land_description"],
                    {
                        "system": "metes_and_bounds",
                        "raw": "Metes and bounds: Beginning at the oak\nthence west to the brook.",
                    },
                )
                report = validate_gedcom(tree)
                self.assertEqual(report["issues"], [])
                self.assertEqual(
                    report["land_events"],
                    [
                        {
                            "xref": "@I1@",
                            "tag": e["tag"],
                            "source_count": 1,
                            "legal_land_description": e["legal_land_description"],
                        }
                        for e in (prop, resi)
                    ],
                )

    def test_read_only_explicit_components_and_keep_ambiguous_text(self):
        tree = parse(
            *HISTORICAL,
            "1 RESI",
            "2 NOTE PLSS: Township 3 South, Range ",
            "3 CONC 7 West, Section 12",
            "1 PROP",
            "2 NOTE PLSS: T10N, section illegible",
            "1 PROP PLSS: T10N R3E Sections 7 and 8, also T11N R3E Sec 1",
            "1 RESI 123 Main Street",
            "2 NOTE A neighbor held T10N R3E Sec 7.",
            "1 EVEN",
            "2 NOTE PLSS: T10N R3E Sec 7",
            version="5.5.1",
        )
        _, full, partial, multiple, address, other = tree.individuals["@I1@"]["events"]
        self.assertEqual(
            full["legal_land_description"],
            {
                "system": "PLSS",
                "raw": "PLSS: Township 3 South, Range 7 West, Section 12",
                "township": "3S",
                "range": "7W",
                "section": 12,
            },
        )
        self.assertEqual(
            partial["legal_land_description"],
            {
                "system": "PLSS",
                "raw": "PLSS: T10N, section illegible",
                "township": "10N",
            },
        )
        self.assertEqual(multiple["legal_land_description"], {"system": "PLSS", "raw": multiple["value"]})
        self.assertNotIn("legal_land_description", address)
        self.assertNotIn("legal_land_description", other)
        self.assertFalse(partial["occurred"])

    def test_property_citation_is_audited(self):
        report = validate_gedcom(parse(*HISTORICAL, "1 PROP T1N R1E Sec 1", "2 SOUR @MISSING@"))
        self.assertEqual([issue["code"] for issue in report["issues"]], ["broken_source_xref"])
        self.assertFalse(report["ok"])

    def test_do_not_pick_one_section_from_a_range_or_list(self):
        for sections in ("Sec 7–9", "Sections 7 and 8", "Sec 7, 8", "S7; S8", "Sec 7/8", "Sec 7 through 9"):
            with self.subTest(sections=sections):
                raw = f"T10N R3E {sections}"
                report = validate_gedcom(parse(*HISTORICAL, f"1 PROP {raw}"))
                self.assertEqual(report["land_events"][0]["legal_land_description"], {"system": "PLSS", "raw": raw})
        report = validate_gedcom(parse(*HISTORICAL, "1 PROP Twp. 10 N Rge. 3 E Sec 7, 640 acres"))
        self.assertEqual(report["land_events"][0]["legal_land_description"]["section"], 7)

    def test_free_text_property_cannot_be_mistaken_for_a_source_pointer(self):
        tree = parse(
            *HISTORICAL,
            "1 PROP @Tamsin Quill T10N R3E Sec 7@",
            "2 SOUR @S1@",
            "0 @I2@ INDI",
            "1 NAME Tamsin /Quill/",
            "0 @S1@ SOUR",
            "1 TITL Test survey",
            version="5.5.1",
        )
        redacted = redact_tree(tree)
        for result in (redacted, validate_gedcom(tree)):
            for private in ("Tamsin", "Quill", "10N", "3E"):
                self.assertNotIn(private, json.dumps(result))
        self.assertEqual(redacted["individuals"]["@I1@"]["events"][-1]["sources"], ["@S1@"])

    def test_living_people_and_private_descriptions_stay_hidden(self):
        tree = parse(
            *HISTORICAL,
            "1 PROP PLSS: Secret field T10N R3E Sec 7",
            "2 RESN privacy",
            "2 SOUR @S1@",
            "1 PROP",
            "2 NOTE Metes and bounds: Private note",
            "3 _PRIVATE Y",
            "1 RESI",
            "2 NOTE Metes and bounds: the orchard of Tamsin Quill",
            "0 @I2@ INDI",
            "1 NAME Tamsin /Quill/",
            "1 BIRT",
            "2 DATE 2000",
            "1 PROP PLSS: Modern field T9N R5E Sec 3",
            "2 SOUR @S1@",
            "0 @S1@ SOUR",
            "1 TITL Hidden survey",
        )
        for result in (redact_tree(tree), validate_gedcom(tree)):
            for secret in ("Secret field", "Private note", "Modern field", "Tamsin", "Quill", "Hidden survey"):
                self.assertNotIn(secret, json.dumps(result))
        self.assertEqual(len(validate_gedcom(tree)["land_events"]), 1)
        self.assertEqual(len(validate_gedcom(tree, redact_living=False)["land_events"]), 4)
        self.assertIn("Secret field", json.dumps(tree.to_dict()))
        # A caller may supply an event directly, without the parser's public copy.
        person = {
            "death": True,
            "events": [{"tag": "PROP", "restriction": "privacy", "legal_land_description": {"raw": "Secret"}}],
        }
        self.assertNotIn("Secret", json.dumps(redact_person(person)))

    def test_family_residence_is_withheld_for_a_living_child(self):
        lines = (
            *HISTORICAL,
            "1 FAMS @F1@",
            "0 @F1@ FAM",
            "1 HUSB @I1@",
            "1 RESI",
            "2 NOTE PLSS: T2N R5E Sec 29",
            "2 SOUR @S1@",
        )
        source = ("0 @S1@ SOUR", "1 TITL Family parcel")
        visible = parse(*lines, *source)
        (event,) = validate_gedcom(visible)["land_events"]
        self.assertEqual((event["xref"], event["tag"], event["source_count"]), ("@F1@", "RESI", 1))
        private = parse(*lines, "1 CHIL @I2@", "0 @I2@ INDI", "1 NAME Living /Example/", *source)
        self.assertNotIn("land_events", validate_gedcom(private))
        self.assertNotIn("Family parcel", json.dumps(redact_tree(private)))
        self.assertNotIn("T2N", json.dumps(redact_tree(private)))

    def test_recent_family_residence_marks_old_spouse_seen_alive(self):
        tree = parse(
            "0 @I1@ INDI",
            "1 NAME Example /Spouse/",
            "1 BIRT",
            "2 DATE 1900",
            "1 FAMS @F1@",
            "0 @F1@ FAM",
            "1 HUSB @I1@",
            "1 RESI",
            "2 DATE 2015",
            "2 PLAC 12 Oak Street",
        )
        redacted = redact_tree(tree, reference_year=2026)
        self.assertTrue(redacted["individuals"]["@I1@"]["redacted"])
        self.assertEqual(redacted["individuals"]["@I1@"]["name"], "Living")
        self.assertTrue(redacted["families"]["@F1@"]["redacted"])
        self.assertNotIn("12 Oak Street", json.dumps(redacted))
        self.assertNotIn("2015", json.dumps(redacted))
        self.assertNotIn("12 Oak Street", json.dumps(validate_gedcom(tree, reference_year=2026)))

    def test_derived_coordinates_do_not_survive_a_scrubbed_description(self):
        def reports(parcel):
            tree = parse(
                *HISTORICAL,
                f"1 PROP PLSS: {parcel} at the home of Tamsin Quill",
                "0 @I2@ INDI",
                "1 NAME Tamsin /Quill/",
            )
            return redact_tree(tree), validate_gedcom(tree)

        first = reports("T3N R20E Sec 15")
        self.assertEqual(first, reports("T11S R2W Sec 7"))
        self.assertNotIn("Tamsin", json.dumps(first))
        self.assertNotIn("township", json.dumps(first))
