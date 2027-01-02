"""Offline unit tests for gps.py, dna.py, and citations.py."""

from __future__ import annotations

import re
import unittest
from unittest.mock import patch

from open_genealogy import gps as gps_module
from open_genealogy.citations import SUPPORTED_SOURCE_TYPES, UNFILLED_PLACEHOLDERS, format_citation
from open_genealogy.dna import MAX_REPORTED_BLOCKED_HOPS, analyze_shared_cm, check_xdna_inheritance
from open_genealogy.gps import evaluate_gps


class TestGpsEvaluator(unittest.TestCase):
    def test_gps_ready_case(self) -> None:
        assertions = [
            {
                "claim_type": "birth_year",
                "value": "1871",
                "source_id": "src_census_1880",
                "citation": "1880 U.S. census, Example County, Example State, p. 12, Samuel Alder household.",
                "source_type": "original",
                "information_type": "undetermined",
                "evidence_type": "direct",
                "analysis": "Contemporary census; it does not say who gave the information.",
            },
            {
                "claim_type": "birth_year",
                "value": "1871",
                "source_id": "src_parish_1871",
                "citation": "Riverbend Parish Register, Baptisms 1865-1880, p. 44, Samuel Alder.",
                "source_type": "original",
                "information_type": "primary",
                "evidence_type": "direct",
                "analysis": "Recorded within weeks of birth by officiating minister.",
            },
        ]
        searches = [
            {"repository": "Example State Archives", "collection": "1880 Census", "result": "positive"},
            {"repository": "Riverbend Parish", "collection": "Baptism Register", "result": "positive"},
            {
                "repository": "Example County Courthouse",
                "collection": "Vital Births 1870-1875",
                "date_range": "1870-1875",
                "query": "Samuel Alder",
                "result": "negative",
            },
        ]
        res = evaluate_gps("Samuel Alder birth year", assertions, searches)
        self.assertTrue(res["gps_ready"])
        self.assertEqual(res["score_pct"], 100)
        self.assertEqual(res["conflicts"], [])
        self.assertEqual(res["missing_requirements"], [])
        self.assertIn("READY", res["proof_argument_outline"])

    def test_gps_unresolved_conflict_and_namesake_guard(self) -> None:
        assertions = [
            {
                "claim_type": "birth_year",
                "value": "1871",
                "source_id": "s1",
                "citation": "1880 census, Example County, p. 12.",
                "source_type": "original",
                "information_type": "primary",
                "evidence_type": "direct",
                "analysis": "Gives age 9 in June 1880.",
            },
            {
                "claim_type": "birth_year",
                "value": "1874",
                "source_id": "s2",
                "citation": "1920 census, Example County, p. 4.",
                "source_type": "original",
                "information_type": "secondary",
                "evidence_type": "direct",
                "analysis": "Later self-reported age inconsistent by 3 years.",
            },
            {
                "claim_type": "identity_link",
                "value": "Same as Samuel Alder of Cedar Flats",
                "source_id": "s3",
                "citation": "Index entry only for Samuel Alder.",
                "source_type": "derivative",
                "information_type": "secondary",
                "evidence_type": "indirect",
                "analysis": "Name match only so far.",
                "is_namesake_link": True,
            },
        ]
        res = evaluate_gps("Samuel Alder identity", assertions, searches=[])
        self.assertFalse(res["gps_ready"])
        self.assertGreaterEqual(len(res["conflicts"]), 2)
        self.assertTrue(any("namesake" in c["reason"].lower() for c in res["conflicts"]))
        self.assertTrue(any("unresolved conflicting values" in c["reason"].lower() for c in res["conflicts"]))

    def test_gps_resolved_conflict_passes_element_4(self) -> None:
        assertions = [
            {
                "claim_type": "birth_year",
                "value": "1871",
                "source_id": "s1",
                "citation": "1880 census, Example County, p. 12.",
                "source_type": "original",
                "information_type": "primary",
                "evidence_type": "direct",
                "analysis": "Contemporaneous household report.",
                "resolved": True,
                "resolution_rationale": "1880 census is closest to event and matches 1871 baptism.",
                "resolution_source_ids": ["s1", "s3"],
            },
            {
                "claim_type": "birth_year",
                "value": "1874",
                "source_id": "s2",
                "citation": "1920 census, Example County, p. 4.",
                "source_type": "original",
                "information_type": "secondary",
                "evidence_type": "direct",
                "analysis": "Later informant rounded age.",
                "resolved": True,
                "resolution_rationale": "Later informant age rounding explains 3-year discrepancy.",
                "resolution_source_ids": ["s1", "s3"],
            },
        ]
        baptism = {
            **assertions[0],
            "source_id": "s3",
            "citation": "Riverbend Parish Register, Baptisms 1865-1880, p. 44, Samuel Alder.",
            "analysis": "Recorded within weeks of birth by officiating minister.",
        }
        searches = [
            {"repository": "Repo A", "collection": "Census", "result": "positive"},
            {"repository": "Repo B", "collection": "Church", "result": "positive"},
            {
                "repository": "Repo C",
                "collection": "Probate",
                "date_range": "1870-1885",
                "query": "Samuel Alder",
                "result": "negative",
            },
        ]
        res = evaluate_gps("Samuel Alder resolved conflict", [*assertions, baptism], searches)
        self.assertTrue(res["gps_ready"])
        self.assertTrue(res["elements"][3]["passed"])
        # One source against one: a rationale alone does not settle which value is right.
        res = evaluate_gps("Samuel Alder resolved conflict", assertions, searches)
        self.assertTrue(res["elements"][3]["passed"])
        self.assertFalse(res["gps_ready"])


class TestGpsVerdicts(unittest.TestCase):
    """Ledgers that must not be called ready, and ledgers that must."""

    SEARCHES = [
        {"repository": "County courthouse", "collection": "deeds", "result": "positive"},
        {"repository": "State archives", "collection": "census", "result": "positive"},
        {
            "repository": "Parish",
            "collection": "baptisms",
            "date_range": "1865-1880",
            "query": "Samuel Alder",
            "result": "negative",
        },
    ]

    @staticmethod
    def entry(claim: str, value: str, source: str, citation: str, **changes: object) -> dict[str, object]:
        return {
            "claim_type": claim,
            "value": value,
            "source_id": source,
            "citation": citation,
            "source_type": "original",
            "information_type": "primary",
            "evidence_type": "direct",
            "analysis": "The clerk wrote it down on the day of the event.",
            **changes,
        }

    def setUp(self) -> None:
        e = self.entry
        self.marriage = e("marriage", "4 May 1870", "m1", "Example County, Marriage Book 3, p. 12, Alder-Birch, 1870.")
        self.church = e("marriage", "4 May 1870", "m2", "Example Church, Marriages, p. 7, Alder-Birch, 1870.")
        self.census = e("father", "John Alder", "c1", "1880 U.S. census, Example County, p. 12, Alder household.")
        self.baptism = e("birth", "1871", "b1", "Example Parish, Baptisms 1865-1880, p. 4, Samuel Alder.")
        self.register = e("birth", "1871", "b2", "Example County, Birth Register 1, p. 9, Samuel Alder.")
        self.late_census = e(
            "birth", "1874", "b3", "1920 U.S. census, Example County, p. 4, Alder.", information_type="secondary"
        )
        tree = {"source_type": "authored", "information_type": "undetermined", "analysis": "The tree names no source."}
        self.trees = [e("father", "John Alder", f"t{n}", f"Online tree of user {n}, Alder family.", **tree) for n in "AB"]

    def test_weak_ledgers_are_not_ready(self) -> None:
        settled = {"resolved": True, "resolution_rationale": "I prefer the first one."}
        unsettled = {"resolved": "false", "resolution_rationale": "not decided yet"}
        index = {"source_type": "derivative", "information_type": "secondary", "evidence_type": "indirect"}
        filler = [self.entry("father", "John Alder", f"f{c}", c * 10, analysis=c * 15) for c in "xy"]
        drafts = [
            self.entry("father", "John Alder", stype, format_citation(stype, fields)["footnote"])
            for stype, fields in (
                ("vital", {"subject": "John Alder"}),
                ("census", {"year": "1880", "household": "John Alder"}),
            )
        ]
        weak: dict[str, tuple[list, list, int]] = {
            "a parent link on two online trees next to one good record": ([self.marriage, *self.trees], self.SEARCHES, 3),
            "one page entered under two source ids": (
                [self.census, {**self.census, "source_id": "c2", "citation": f" {self.census['citation'].upper()} "}],
                self.SEARCHES,
                3,
            ),
            "an index and the register it was made from": (
                [
                    self.baptism,
                    {**self.baptism, **index, "source_id": "i1", "citation": "Index to baptisms.", "derived_from": "b1"},
                ],
                self.SEARCHES,
                3,
            ),
            "a claim on one source, the second is about something else": (
                [self.marriage, self.census],
                self.SEARCHES,
                3,
            ),
            "one source against another": (
                [{**self.baptism, **settled}, {**self.late_census, **settled}],
                self.SEARCHES,
                3,
            ),
            "a namesake merge on two online trees": (
                [self.baptism, self.register, *({**t, "claim_type": "same_as"} for t in self.trees)],
                self.SEARCHES,
                4,
            ),
            "secondary information from derivative sources only, next to two good records": (
                [
                    self.marriage,
                    self.church,
                    *(
                        {**self.census, **index, "source_id": n, "citation": f"Abstracts of wills, vol. {n}, Alder."}
                        for n in "12"
                    ),
                ],
                self.SEARCHES,
                2,
            ),
            "filler text": (filler, self.SEARCHES, 2),
            "citations with open places": (drafts, self.SEARCHES, 2),
            "a conflict marked with the text 'false'": (
                [{**x, **unsettled} for x in (self.baptism, self.register, self.late_census)],
                self.SEARCHES,
                4,
            ),
            "searches without a result": (
                [self.marriage, self.church],
                [{"repository": "A", "result": ""}, {"repository": "B"}, {"repository": "C", "result": "negative"}],
                1,
            ),
            "one search logged twice": (
                [self.marriage, self.church],
                [self.SEARCHES[0], self.SEARCHES[2], dict(self.SEARCHES[2])],
                1,
            ),
        }
        for name, (assertions, searches, failing) in weak.items():
            with self.subTest(name):
                res = evaluate_gps("Weak case", assertions, searches)
                self.assertFalse(res["gps_ready"])
                self.assertLess(res["score_pct"], 100)
                self.assertIs(res["elements"][failing - 1]["passed"], False)
                self.assertGreater(len(res["missing_requirements"]), 1)
                self.assertIn("NEEDS WORK", res["proof_argument_outline"])

    def test_sound_ledgers_are_ready(self) -> None:
        settled = {
            "resolved": "yes",
            "resolution_rationale": "Two records made at the time agree.",
            "resolution_source_ids": ["b1", "b2"],
        }
        unnamed = {"analysis": "The census does not say who gave the information."}
        found = [{**s, "result": "found"} for s in self.SEARCHES]
        sound = {
            "two original records agree": ([self.marriage, self.church], self.SEARCHES),
            "a census with an unknown informant and a register": (
                [{**self.register, **unnamed, "source_id": "c", "citation": "1880 U.S. census, Example County, p. 12."}]
                + [self.register],
                self.SEARCHES,
            ),
            "a conflict settled by two sources against one": (
                [{**x, **settled} for x in (self.baptism, self.register, self.late_census)],
                self.SEARCHES,
            ),
            "every search found something": ([self.marriage, self.church], found),
        }
        sound["a census with an unknown informant and a register"][0][0]["information_type"] = "undetermined"
        for name, (assertions, searches) in sound.items():
            with self.subTest(name):
                res = evaluate_gps("Sound case", assertions, searches)
                self.assertEqual(res["missing_requirements"], [])
                self.assertTrue(res["gps_ready"])
                self.assertEqual(res["score_pct"], 100)
        self.assertIn("No search without a result is logged", res["proof_argument_outline"])

    def test_messages_name_the_fields_they_miss(self) -> None:
        """No tool schema names the fields, so a bot that guessed them must learn them from the answer."""
        guessed = [{"claim": "born 1874", "source": "original", "information": "primary", "evidence": "direct"}]
        res = evaluate_gps("Samuel Alder", guessed, [{"where": "County Clerk", "outcome": "found"}])
        self.assertFalse(res["gps_ready"])
        text = " ".join(res["missing_requirements"])
        ledger = "claim_type value citation source_type information_type evidence_type analysis repository result"
        for field in ledger.split():
            self.assertIn(f"`{field}`", text)
        with_value = evaluate_gps("Samuel Alder", [{**guessed[0], "value": "1874"}], [])
        self.assertIn("(no claim_type)", " ".join(with_value["missing_requirements"]))

    def test_points_and_verdicts_never_contradict_each_other(self) -> None:
        """One gap in a long ledger must not round up to full points."""
        many = [
            {**self.register, "source_id": f"b{n}", "citation": f"Example County, Birth Register {n}, p. 9."} for n in range(60)
        ]
        ledgers = {gap: [{**many[0], gap: ""}, *many[1:]] for gap in ("citation", "source_type", "analysis")}
        ledgers |= {"value": [{**x, "value": ""} for x in many], "none": many}
        for gap, assertions in ledgers.items():
            with self.subTest(gap=gap):
                res = evaluate_gps("Long ledger", assertions, self.SEARCHES)
                self.assertEqual(res["gps_ready"], gap == "none")
                self.assertEqual(res["score_pct"] == 100, res["gps_ready"])
                self.assertEqual(res["missing_requirements"] == [], res["gps_ready"])
                for el in res["elements"][:4]:
                    self.assertEqual(el["passed"], el["score"] == el["max_score"], el["name"])

    def test_components_are_named_as_bcg_names_them_and_the_conclusion_stays_open(self) -> None:
        res = evaluate_gps("Sound case", [self.marriage, self.church], self.SEARCHES)
        self.assertEqual(
            [el["name"] for el in res["elements"]],
            [
                "Reasonably exhaustive research",
                "Complete and accurate source citations",
                "Thorough analysis and correlation",
                "Resolution of conflicting evidence",
                "Soundly written conclusion based on the strongest evidence",
            ],
        )
        conclusion = res["elements"][4]
        self.assertTrue(res["gps_ready"])
        self.assertIsNone(conclusion["passed"])
        self.assertEqual((conclusion["score"], conclusion["max_score"]), (0, 0))
        self.assertEqual(conclusion["details"], {"assessed": False, "ready_to_write": True})
        self.assertIn("not a measure of proof", res["proof_argument_outline"])
        self.assertIn("write the conclusion", res["proof_argument_outline"])


class TestDnaAndXdna(unittest.TestCase):
    def test_parent_child_3485_cm(self) -> None:
        res = analyze_shared_cm(3485)
        self.assertEqual(res["candidates"][0]["code"], "Parent/Child")
        self.assertGreater(res["candidates"][0]["relative_likelihood_pct"], 90.0)

    def test_shared_cm_result_uses_likelihood_language_and_v4_provenance(self) -> None:
        res = analyze_shared_cm(850)
        self.assertEqual(res["dataset"], "The Shared cM Project Version 4.0 (March 2020)")
        self.assertEqual(res["dataset_version"], "4.0")
        self.assertEqual(res["dataset_date"], "March 2020")
        self.assertIn("55,418", res["sample_size_caveat"])
        self.assertIn("not a posterior probability", res["interpretation"])
        self.assertIn("March 2020", res["interpretation"])
        self.assertIsNone(res["priors_applied"]["age_difference"])
        self.assertIsNone(res["priors_applied"]["sex"])
        self.assertIsNone(res["priors_applied"]["known_pedigree"])
        self.assertIn("likelihood_buckets", res)
        self.assertNotIn("probability_buckets", res)
        for bucket in res["likelihood_buckets"]:
            self.assertIn("relative_likelihood_pct", bucket)
            self.assertNotIn("probability_pct", bucket)

    def test_half_sibling_group_1750_cm(self) -> None:
        res = analyze_shared_cm(1750)
        codes = {c["code"] for c in res["candidates"]}
        self.assertIn("Half Sibling", codes)
        self.assertIn("Grandparent/Grandchild", codes)
        self.assertIn("Aunt/Uncle/Niece/Nephew", codes)
        self.assertIn("Sibling", codes)
        self.assertTrue(any(c["code"] == "Half Sibling" for c in res["half_relationship_candidates"]))
        self.assertTrue(any("1613-2462" in w for w in res["warnings"]))

    def test_first_cousin_866_cm(self) -> None:
        res = analyze_shared_cm(866)
        top_codes = {c["code"] for c in res["candidates"][:4]}
        self.assertIn("1C", top_codes)
        self.assertIn("Half Aunt/Uncle/Niece/Nephew", top_codes)

    def test_endogamy_and_low_ascm_warnings(self) -> None:
        res = analyze_shared_cm(75.0, segments=10, endogamy_suspected=True)
        self.assertEqual(res["avg_segment_cm"], 7.5)
        self.assertTrue(any("average segment size" in w.lower() for w in res["warnings"]))
        self.assertTrue(any("endogamy" in w.lower() for w in res["warnings"]))

    def test_invalid_cm_or_segments(self) -> None:
        with self.assertRaises(ValueError):
            analyze_shared_cm(0)
        with self.assertRaises(ValueError):
            analyze_shared_cm(-10)
        with self.assertRaises(ValueError):
            analyze_shared_cm(5000)
        with self.assertRaises(ValueError):
            analyze_shared_cm(100, segments=0)

    def test_xdna_inheritance_paths(self) -> None:
        valid = check_xdna_inheritance(["M", "F", "M", "F"])
        self.assertTrue(valid["possible"])
        self.assertEqual(valid["blocked_hops"], [])
        self.assertEqual(valid["generations"], 3)

        blocked = check_xdna_inheritance(["M", "M", "F"])
        self.assertFalse(blocked["possible"])
        self.assertEqual(len(blocked["blocked_hops"]), 1)
        self.assertEqual(blocked["blocked_hops"][0]["transition"], "M -> M")

        blocked_mid = check_xdna_inheritance(["F", "M", "M", "F"])
        self.assertFalse(blocked_mid["possible"])
        self.assertEqual(blocked_mid["blocked_hops"][0]["from_index"], 1)

        with self.assertRaises(ValueError):
            check_xdna_inheritance(["F"])
        with self.assertRaises(ValueError):
            check_xdna_inheritance(["F", "X"])


class TestCitations(unittest.TestCase):
    def samples(self) -> dict[str, dict[str, str]]:
        return {
            "census": {
                "year": "1900",
                "country": "U.S.",
                "state": "Example State",
                "county": "Example County",
                "household": "Samuel Alder",
                "page_or_sheet": "sheet 4B",
                "repository": "NARA microfilm publication T623, roll 1",
            },
            "vital": {
                "record_type": "death",
                "subject": "Thomas Alder",
                "date": "22 November 1988",
                "place": "Willow Creek, Example State",
                "repository": "Example State Department of Health",
            },
            "probate": {
                "decedent": "Samuel Alder",
                "court": "County Probate Court",
                "county_state": "Example County, Example State",
                "date": "1945",
                "volume_or_packet": "Packet 412",
                "repository": "Example State Archives, Willow Creek",
            },
            "land": {
                "grantor_or_patentee": "Samuel Alder",
                "record_type": "homestead patent",
                "county_state": "Example County, Example State",
                "date": "12 April 1903",
                "book_page_or_patent_no": "Patent No. 12345",
                "repository": "Example State Archives, Willow Creek",
            },
            "military": {
                "soldier": "Thomas Alder",
                "conflict_or_unit": "1st Example Infantry",
                "record_type": "compiled military service record",
                "series": "Carded Records, Volunteer Organizations",
                "record_group": "Record Group 94: Records of the Adjutant General's Office",
                "repository": "National Archives, Washington, D.C.",
            },
            "dawes_roll": {
                "enrollee": "Example Enrollee",
                "nation": "Example Nation",
                "roll_category": "By Blood",
                "roll_number": "99999",
                "census_card": "8888",
                "repository": "NARA microfilm publication T529, roll 1",
            },
            "newspaper": {
                "article_title": "Pioneer Settler Remembered",
                "newspaper": "Willow Creek Gazette",
                "city_state": "Willow Creek, Example State",
                "date": "14 May 1945",
                "page_column": "p. 2, col. 3",
            },
            "cemetery": {
                "deceased": "Martha Birch",
                "cemetery": "Cedar Flats Cemetery",
                "place": "Cedar Flats, Example State",
                "observed": "photographed by the author, 3 May 2024",
            },
            "church": {
                "event_type": "baptism",
                "subject": "Samuel Alder",
                "church_name": "First Chapel of Riverbend",
                "place": "Riverbend, Example State",
                "date": "1 March 1872",
                "repository": "parish office, Riverbend",
            },
            "online_database": {
                "database_title": "Synthetic County Historical Index",
                "website": "ExampleArchive.org",
                "url": "https://example.org/records/123",
                "access_date": "24 December 2026",
                "entry_detail": "entry for Samuel Alder",
            },
        }

    def test_all_ten_source_types(self) -> None:
        samples = self.samples()
        self.assertEqual(set(samples.keys()), set(SUPPORTED_SOURCE_TYPES))
        for stype, fields in samples.items():
            res = format_citation(stype, fields)
            self.assertEqual(res["source_type"], stype)
            self.assertEqual(res["missing_fields"], [])
            self.assertTrue(res["footnote"].endswith("."))
            self.assertTrue(res["short_note"].endswith("."))
            self.assertTrue(res["bibliography"].endswith("."))

    def test_missing_fields_and_invalid_type(self) -> None:
        partial = format_citation("census", {"year": "1910", "state": "Example State"})
        self.assertIn("county", partial["missing_fields"])
        self.assertIn("household", partial["missing_fields"])
        with self.assertRaises(ValueError):
            format_citation("unknown_type", {})

    def test_forms_follow_the_published_models(self) -> None:
        """Record; place of access; source of the source. Each layer after a semicolon."""
        extra = {
            "census": {"township": "Cedar Township", "enumeration_district": "12", "dwelling_family": "dwelling 71, family 74"},
            "vital": {"certificate_number": "123"},
            "church": {"register_title": "Baptisms, 1865-1880", "page_or_entry": "p. 44"},
            "online_database": {"original_source": "Example County, Deed Book 3"},
        }
        expected = {
            "census": (
                "1900 U.S. census, Example County, Example State, population schedule, Cedar Township, enumeration district "
                "(ED) 12, sheet 4B, dwelling 71, family 74, Samuel Alder household; NARA microfilm publication T623, roll 1.",
                "1900 U.S. census, Example County, Example State, Cedar Township, ED 12, sheet 4B, dwelling 71, family 74, "
                "Samuel Alder household.",
                "Example State. Example County. 1900 U.S. census, population schedule. NARA microfilm publication T623, roll 1.",
            ),
            "vital": (
                "Willow Creek, Example State, death certificate no. 123 (22 November 1988), Thomas Alder; "
                "Example State Department of Health.",
                "Willow Creek, Example State, death certificate no. 123 (22 November 1988), Thomas Alder.",
                "Example State. Willow Creek. Death records. Example State Department of Health.",
            ),
            "probate": (
                "Example County, Example State, County Probate Court, Packet 412, Estate of Samuel Alder, 1945; "
                "Example State Archives, Willow Creek.",
                "Example County, Example State, County Probate Court, Packet 412, Estate of Samuel Alder.",
                "Example State. Example County. County Probate Court. Probate records. Example State Archives, Willow Creek.",
            ),
            "land": (
                "Example County, Example State, homestead patent, Patent No. 12345, Samuel Alder, 12 April 1903; "
                "Example State Archives, Willow Creek.",
                "Example County, Example State, homestead patent, Patent No. 12345, Samuel Alder.",
                "Example State. Example County. Homestead patent records. Example State Archives, Willow Creek.",
            ),
            "military": (
                "Compiled military service record, Thomas Alder, 1st Example Infantry; Carded Records, Volunteer Organizations; "
                "Record Group 94: Records of the Adjutant General's Office; National Archives, Washington, D.C.",
                "Compiled military service record, Thomas Alder, 1st Example Infantry.",
                "Carded Records, Volunteer Organizations. Record Group 94: Records of the Adjutant General's Office. "
                "National Archives, Washington, D.C.",
            ),
            "dawes_roll": (
                "Commission to the Five Civilized Tribes (Dawes Commission), Final Rolls of Citizens and Freedmen of the Five "
                "Civilized Tribes in Indian Territory, Example Nation By Blood, roll no. 99999, census card no. 8888, Example Enrollee; "
                "NARA microfilm publication T529, roll 1.",
                "Dawes final roll, Example Nation By Blood, roll no. 99999, census card no. 8888, Example Enrollee.",
                "Commission to the Five Civilized Tribes. Final Rolls of Citizens and Freedmen of the Five Civilized Tribes in "
                "Indian Territory. Example Nation. NARA microfilm publication T529, roll 1.",
            ),
            "newspaper": (
                '"Pioneer Settler Remembered," Willow Creek Gazette (Willow Creek, Example State), 14 May 1945, p. 2, col. 3.',
                '"Pioneer Settler Remembered," Willow Creek Gazette, 14 May 1945, p. 2, col. 3.',
                "Example State. Willow Creek. Willow Creek Gazette. 14 May 1945.",
            ),
            "cemetery": (
                "Cedar Flats Cemetery (Cedar Flats, Example State), Martha Birch marker, photographed by the author, 3 May 2024.",
                "Cedar Flats Cemetery (Cedar Flats, Example State), Martha Birch marker.",
                "Cedar Flats Cemetery (Cedar Flats, Example State). Grave markers.",
            ),
            "church": (
                'First Chapel of Riverbend (Riverbend, Example State), "Baptisms, 1865-1880," p. 44, Samuel Alder baptism '
                "(1 March 1872); parish office, Riverbend.",
                'First Chapel of Riverbend (Riverbend, Example State), "Baptisms, 1865-1880," p. 44, Samuel Alder baptism '
                "(1 March 1872).",
                'First Chapel of Riverbend (Riverbend, Example State). "Baptisms, 1865-1880." Parish office, Riverbend.',
            ),
            "online_database": (
                '"Synthetic County Historical Index," database, ExampleArchive.org (https://example.org/records/123 : accessed '
                "24 December 2026), entry for Samuel Alder; citing Example County, Deed Book 3.",
                '"Synthetic County Historical Index," ExampleArchive.org, entry for Samuel Alder.',
                '"Synthetic County Historical Index." Database. ExampleArchive.org. https://example.org/records/123 : 2026.',
            ),
        }
        self.assertEqual(set(expected), set(SUPPORTED_SOURCE_TYPES))
        for stype, forms in expected.items():
            with self.subTest(stype=stype):
                res = format_citation(stype, {**self.samples()[stype], **extra.get(stype, {})})
                self.assertEqual((res["footnote"], res["short_note"], res["bibliography"]), forms)

    def test_a_detail_is_used_or_named_as_unused(self) -> None:
        """A misspelt field, or a field of another type, must not get lost in silence."""
        samples = self.samples()
        self.assertEqual(
            format_citation("census", {**samples["census"], "dwelling": "71", "line": ""})["unused_fields"], ["dwelling"]
        )
        both = {**samples["census"], "provider": "Example State Archives"}
        self.assertEqual(format_citation("census", both)["unused_fields"], ["provider"])
        names = {name for fields in samples.values() for name in fields} | {
            "provider",
            "nara_publication",
            "schedule",
            "township",
            "enumeration_district",
            "dwelling_family",
            "certificate_number",
            "grantee",
            "file_number",
            "record_group",
            "marker_dates",
            "memorial_id",
            "register_title",
            "page_or_entry",
            "original_source",
        }
        for stype, fields in samples.items():
            self.assertEqual(format_citation(stype, fields)["unused_fields"], [])
            for name in sorted(names):
                if (stype, name) == ("dawes_roll", "record_type"):
                    continue  # a choice of three, not free text
                with self.subTest(stype=stype, name=name):
                    res = format_citation(stype, {**fields, name: "Zqx77"})
                    text = " ".join((res["footnote"], res["short_note"], res["bibliography"]))
                    self.assertEqual(res["unused_fields"], [] if "Zqx77" in text else [name])

    def test_online_copy_is_a_layer_of_its_own(self) -> None:
        online = {"website": "ExampleArchive", "url": "https://example.org/1", "access_date": "24 December 2026"}
        for stype, fields in self.samples().items():
            if stype == "online_database":
                continue
            with self.subTest(stype=stype):
                fields.pop("observed", None)
                offline = format_citation(stype, fields)
                res = format_citation(stype, {**fields, **online})
                self.assertEqual(res["missing_fields"], [])
                layer = "; digital image, ExampleArchive (https://example.org/1 : accessed 24 December 2026)"
                self.assertIn(layer, res["footnote"])
                holder = fields.get("repository")
                self.assertTrue(res["footnote"].endswith(f"{holder.rstrip('.')}." if holder else f"{layer}."))
                self.assertEqual("; citing " in res["footnote"], bool(holder))
                self.assertTrue(res["bibliography"].endswith("Digital images. ExampleArchive. https://example.org/1 : 2026."))
                self.assertEqual(res["short_note"], offline["short_note"])
                # half of the online details is not enough
                partly = format_citation(stype, {**fields, "url": "https://example.org/1"})
                self.assertEqual(partly["missing_fields"], ["website", "access_date"])
        marker = format_citation("cemetery", {**self.samples()["cemetery"], **online, "observed": "", "memorial_id": "77"})
        self.assertTrue(marker["footnote"].endswith("accessed 24 December 2026), memorial 77."))

    def test_the_place_where_the_record_is_kept_is_never_left_out_in_silence(self) -> None:
        for stype, fields in self.samples().items():
            key = {"cemetery": "observed", "newspaper": None, "online_database": None}.get(stype, "repository")
            if key is None:
                continue
            with self.subTest(stype=stype):
                fields.pop(key)
                res = format_citation(stype, fields)
                self.assertEqual(res["missing_fields"], [key])
                self.assertTrue(any(p in res["footnote"] for p in UNFILLED_PLACEHOLDERS), res["footnote"])

    def test_census_keeps_the_older_field_name_and_names_a_schedule_only_when_known(self) -> None:
        fields = self.samples()["census"]
        film = fields.pop("repository")
        self.assertTrue(format_citation("census", {**fields, "provider": film})["footnote"].endswith(f"; {film}."))
        online = {"website": "ExampleArchive", "url": "https://example.org/1", "access_date": "2026", "provider": film}
        res = format_citation("census", {**fields, **online})
        self.assertEqual(res["missing_fields"], [])
        self.assertTrue(
            res["footnote"].endswith(f"; digital image, ExampleArchive (https://example.org/1 : accessed 2026); citing {film}.")
        )
        for country, schedule, expected in (
            ("United States", "", "population schedule"),
            ("U.S.", "slave schedule", "slave schedule"),
            ("England", "", None),
        ):
            with self.subTest(country=country, schedule=schedule):
                res = format_citation("census", {**fields, "country": country, "schedule": schedule})
                for text in (res["footnote"], res["bibliography"]):
                    self.assertEqual(re.findall(r"\w+ schedule", text), [expected] if expected else [])

    def test_dawes_citation_names_the_record_that_was_used_and_invents_no_film(self) -> None:
        fields = self.samples()["dawes_roll"]
        del fields["repository"]
        res = format_citation("dawes_roll", fields)
        self.assertEqual(res["missing_fields"], ["repository"])
        for text in (res["footnote"], res["bibliography"]):
            for invented in ("NARA", "M1186", "T529"):
                self.assertNotIn(invented, text)
        # A refused or doubtful person has a card but no roll number.
        del fields["roll_number"]
        self.assertIn("roll_number", format_citation("dawes_roll", fields)["missing_fields"])
        for record, title, film in (
            ("enrollment card", "Enrollment Cards for the Five Civilized Tribes, 1898-1914", "M1186"),
            ("application", "Applications for Enrollment of the Commission to the Five Civilized Tribes, 1898-1914", "M1301"),
        ):
            with self.subTest(record=record):
                res = format_citation(
                    "dawes_roll",
                    {**fields, "record_type": record, "nara_publication": f"NARA microfilm publication {film}, roll 1"},
                )
                self.assertEqual(res["missing_fields"], [])
                self.assertIn(title, res["footnote"])
                self.assertNotIn("Final Rolls", res["footnote"])
                self.assertNotIn("roll no.", res["footnote"])
                self.assertTrue(res["footnote"].endswith(f"; NARA microfilm publication {film}, roll 1."))
        # An archival series takes the place of the film's title; the two are never printed together.
        archival = {
            "record_type": "enrollment card",
            "series": "Enrollment Cards, 1898-1914",
            "repository": "National Archives",
        }
        res = format_citation("dawes_roll", {**fields, **archival})
        self.assertEqual((res["missing_fields"], res["footnote"].count("Enrollment Cards")), ([], 1), res["footnote"])
        with self.assertRaises(ValueError):
            format_citation("dawes_roll", {**fields, "record_type": "allotment"})

    def test_empty_drafts_show_only_known_placeholders(self) -> None:
        drafts = [(stype, {}) for stype in SUPPORTED_SOURCE_TYPES]
        drafts += [("dawes_roll", {"record_type": "application"}), ("cemetery", {"url": "https://example.org/1"})]
        for stype, fields in drafts:
            with self.subTest(stype=stype, fields=fields):
                res = format_citation(stype, fields)
                for text in (res["footnote"], res["short_note"], res["bibliography"]):
                    shown = re.findall(r"\[[^\]]*\]", text)
                    self.assertTrue(shown, text)
                    self.assertLessEqual(set(shown), UNFILLED_PLACEHOLDERS)
                    # nothing but fixed words is left when the places are taken out: no made-up record type or series
                    self.assertNotRegex(text, r"(?i)deed|parish|service record|NARA|T529|M1186")


class TestRejectedValuesAreNotRepeated(unittest.TestCase):
    """A message that names every value it accepts does not also need to repeat the one it refused.

    The value came from the caller, so repeating it tells them nothing they did not just send, and an
    error text travels further than the call that made it -- into a reply, a log on the far side, a
    bug report. Invented text here; no such person or street exists.
    """

    SENT = "Marigold of 14 Nonesuch Lane"

    def test_an_unsupported_record_type_is_refused_without_being_quoted(self) -> None:
        with self.assertRaises(ValueError) as raised:
            format_citation("dawes_roll", {"record_type": self.SENT})
        message = str(raised.exception)
        # Case-folded: this value is lower-cased before it reaches the message, so a check against the
        # text as sent would pass whether or not the value is repeated.
        self.assertNotIn(self.SENT.lower(), message.lower())
        self.assertIn("Supported:", message, "the reply must still say what is accepted")

    def test_an_invalid_sex_marker_is_refused_without_being_quoted(self) -> None:
        with self.assertRaises(ValueError) as raised:
            check_xdna_inheritance(["M", self.SENT])
        message = str(raised.exception)
        self.assertNotIn(self.SENT, message)
        self.assertIn("index 1", message, "the reply must still say which item was wrong")


class TestALongPathIsAnsweredAtAFixedSize(unittest.TestCase):
    """A caller's list is not a budget for the reply.

    The length of the answer is set by this module, not by the length of what was sent, so one long
    path cannot be used to make the server build a reply far larger than the request. Every number the
    answer states is still the true one: capping what is listed must never change what is counted.
    """

    LONG = 5000

    def test_a_long_blocked_path_lists_some_hops_and_counts_them_all(self) -> None:
        out = check_xdna_inheritance(["M"] * self.LONG)
        self.assertFalse(out["possible"], "every hop here is father to son")
        self.assertEqual(out["blocked_hop_count"], self.LONG - 1, "the count is of every hop, not of the listed ones")
        self.assertLessEqual(len(out["blocked_hops"]), MAX_REPORTED_BLOCKED_HOPS)
        self.assertTrue(out["blocked_hops_truncated"], "the answer says that the list was cut")
        self.assertEqual(out["blocked_hops"][0]["from_index"], 0, "the hops kept are the first ones")

    def test_a_long_path_is_not_repeated_in_the_explanation(self) -> None:
        out = check_xdna_inheritance(["M"] * self.LONG)
        self.assertLess(len(out["explanation"]), 500, "the sentence does not grow with the path")
        self.assertIn(str(self.LONG - 1), out["explanation"], "it still states the true number of blocked hops")

    def test_an_ordinary_path_is_answered_exactly_as_before(self) -> None:
        out = check_xdna_inheritance(["M", "M", "F"])
        self.assertEqual(out["blocked_hop_count"], 1)
        self.assertFalse(out["blocked_hops_truncated"])
        self.assertEqual(len(out["blocked_hops"]), 1)
        self.assertIn("M -> M -> F", out["explanation"], "a real path is still written out in full")

    def test_a_long_unblocked_path_is_still_possible(self) -> None:
        # The cap must not be read as "no hops were blocked", nor the truncation marker as a block.
        out = check_xdna_inheritance(["F"] * self.LONG)
        self.assertTrue(out["possible"])
        self.assertEqual(out["blocked_hop_count"], 0)
        self.assertEqual(out["blocked_hops"], [])
        self.assertFalse(out["blocked_hops_truncated"])
        self.assertLess(len(out["explanation"]), 500)


class TestALedgerIsReadOnceNotOncePerValue(unittest.TestCase):
    """One entry of a ledger costs a fixed amount of work, whatever else the ledger holds.

    The check groups a claim's entries by value and counts the sources behind each. Done by re-reading
    the whole ledger for every distinct value, or by rescanning every group for every entry, the work
    grows as the square of the ledger's length, so a ledger is a lever on the time the check takes. The
    verdicts are pinned here as well, because the only safe version of this repair is one that changes
    nothing about what the check decides.
    """

    def _distinct(self, n: int) -> list[dict[str, object]]:
        """n entries for one claim, each a different value backed by its own source."""
        return [
            {
                "claim_type": "birth",
                "value": f"v{i}",
                "source_type": "original",
                "information_type": "primary",
                "citation": f"C{i}",
                "repository": f"R{i}",
            }
            for i in range(n)
        ]

    def _one_value(self, n: int) -> list[dict[str, object]]:
        """n entries for one claim, all agreeing on one value, each with its own source."""
        return [
            {
                "claim_type": "birth",
                "value": "1871",
                "source_type": "original",
                "information_type": "primary",
                "citation": f"C{i}",
                "repository": f"R{i}",
            }
            for i in range(n)
        ]

    def test_an_entry_is_read_a_fixed_number_of_times_however_many_values_there_are(self) -> None:
        real = gps_module._claim_value
        calls = 0

        def counting(item: dict[str, object]) -> str:
            nonlocal calls
            calls += 1
            return real(item)

        n = 200
        with patch.object(gps_module, "_claim_value", counting):
            evaluate_gps("Subject", self._distinct(n))
        # A count, not a clock: this is the same number on every machine. One pass reads each entry a
        # small fixed number of times; re-reading the ledger per value reads it about n times over.
        self.assertLessEqual(calls, 6 * n, f"{calls} reads for {n} entries is more than a fixed number each")

    def test_the_verdict_on_many_differing_values_is_unchanged(self) -> None:
        out = evaluate_gps("Subject", self._distinct(12))
        self.assertFalse(out["gps_ready"])
        self.assertEqual(out["score_pct"], 6)
        self.assertEqual(len(out["conflicts"]), 1, "twelve values for one claim is one conflict")

    def test_the_verdict_on_many_sources_for_one_value_is_unchanged(self) -> None:
        out = evaluate_gps("Subject", self._one_value(12))
        self.assertFalse(out["gps_ready"])
        self.assertEqual(out["score_pct"], 18)
        self.assertEqual(len(out["conflicts"]), 0, "twelve entries agreeing is no conflict")

    def test_sources_that_share_an_id_or_a_citation_still_count_as_one(self) -> None:
        # The count of independent sources is the number of groups that a shared source_id, a shared
        # citation text or a derived_from link join together. Three entries, one source.
        items = [
            {
                "claim_type": "birth",
                "value": "1871",
                "source_id": "census_1880",
                "citation": "A",
                "source_type": "original",
                "information_type": "primary",
            },
            {"claim_type": "birth", "value": "1871", "source_id": "index_1880", "derived_from": "census_1880", "citation": "B"},
            {"claim_type": "birth", "value": "1871", "source_id": "other", "citation": "A"},
        ]
        self.assertEqual(gps_module._independent_sources(items), 1)
        # And a genuinely separate source is a second group.
        items.append({"claim_type": "birth", "value": "1871", "source_id": "bible", "citation": "Z"})
        self.assertEqual(gps_module._independent_sources(items), 2)


if __name__ == "__main__":
    unittest.main()
