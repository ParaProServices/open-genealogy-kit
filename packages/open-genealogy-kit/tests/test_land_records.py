"""Synthetic land research. All links are inspected as strings, never opened."""

import io
import json
import re
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from open_genealogy import (
    build_archive_search_urls,
    build_land_search_links,
    format_citation,
    list_open_archives,
    parse_gedcom,
    query_open_archive,
    summarize_negative_coverage,
    validate_gedcom,
)
from open_genealogy.cli import main


def filters(url):
    (route,) = parse_qs(urlsplit(url).query)["searchTerm"]
    return parse_qs(urlsplit(route).query)


class LandTests(unittest.TestCase):
    def setUp(self):
        for target in ("socket.getaddrinfo", "socket.socket", "urllib.request.urlopen"):
            self.enterContext(patch(target, side_effect=AssertionError("land must stay offline")))

    def test_acceptance_command_and_broader_search(self):
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(main(["land", "--surname", "Smith", "--state", "OK", "--county", "Pottawatomie"]), 0)
        plan = json.loads(out.getvalue())
        self.assertEqual(plan, build_land_search_links("Smith", state="ok", county="pottawatomie County"))
        specific, broad = plan["urls"]
        self.assertEqual(specific["uses"], ["surname", "state", "county"])
        self.assertEqual(broad["uses"], ["surname"])
        self.assertEqual(
            filters(specific["url"]),
            {
                "q": ["*"],
                "s-name": ["Smith"],
                "documenttype": ["Patent"],
                "geostatecodes": ["OK"],
                "counties": ["Pottawatomie"],
                "page": ["1"],
                "pageSize": ["25"],
            },
        )
        self.assertEqual([broad], build_land_search_links("Smith")["urls"])
        self.assertNotIn("counties", filters(broad["url"]))
        self.assertNotIn("geostatecodes", filters(broad["url"]))
        self.assertEqual([d["archive_id"] for d in plan["county_deeds"]], ["us_ok_pottawatomie_deeds"])
        entry = plan["land_entry_files"]
        self.assertTrue(entry["form_url"].endswith("/natf-84.pdf"))
        for term in ("RG 49", "homestead", "cash-entry", "land office", "certificate", "July 1908", "serial"):
            self.assertIn(term, entry["guidance"])

    def test_advanced_search_form(self):
        # Route emitted by GLO Advanced Search on 2026-12-29, with a synthetic name.
        expected = (
            "https://glorecords.blm.gov/s/advanced-search?searchTerm=%2Fsearch%3Fq%3D*"
            "%26s-name%3DExample%2520Smith%26fromdate%3D01%252F01%252F1890%26todate%3D12%252F31%252F1907"
            "%26meridians%3D17%26townships%3D0100N%26ranges%3D0030E%26sections%3D07"
            "%26documenttype%3DPatent%26geostatecodes%3DOK%26counties%3DPottawatomie%26page%3D1%26pageSize%3D25"
        )
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(
                main(
                    [
                        "--json",
                        "land",
                        "--surname",
                        "Smith",
                        "--given-name",
                        "Example",
                        "--state",
                        "OK",
                        "--county",
                        "Pottawatomie",
                        "--township",
                        "T 10 N",
                        "--range",
                        "r3e",
                        "--section",
                        "7",
                        "--meridian",
                        "17",
                        "--date-from",
                        "1890",
                        "--date-to",
                        "1907",
                    ]
                ),
                0,
            )
        plan = json.loads(out.getvalue())
        self.assertEqual(plan["urls"][0]["url"], expected)
        self.assertEqual(plan, build_land_search_links(**plan["query"]))
        self.assertEqual(plan["query"]["date_to"], "1907-12-31")
        self.assertCountEqual(plan["urls"][0]["uses"], plan["query"])

    def test_each_value_stays_in_its_field(self):
        name = "O'Exämple + &#%25=1"
        county = "Test&geostatecodes=FL#"
        plan = build_land_search_links(name, "Łucja", "OK", county, date_from="1904-02-29", range="0032W")
        params = filters(plan["urls"][0]["url"])
        self.assertEqual(params["s-name"], [f"Łucja {name}"])
        self.assertEqual(params["geostatecodes"], ["OK"])
        self.assertEqual(params["counties"], [county])
        self.assertEqual(params["ranges"], ["0032W"])
        self.assertEqual(params["fromdate"], ["02/29/1904"])
        self.assertNotIn("todate", params)
        self.assertFalse(plan["county_deeds"])
        self.assertEqual(parse_qs(urlsplit(plan["allotments"]["urls"][0]["url"]).query)["lname"], [name])

    def test_invalid_filters_cannot_silently_broaden_the_search(self):
        for bad in (
            {"surname": " "},
            {"surname": "Bad\nName"},
            {"given_name": "x" * 201},
            {"county": []},
            {"state": "XX"},
            {"state": "", "county": "Union"},
            {"state": "", "township": "1N"},
            {"township": "10E"},
            {"range": "R4S"},
            {"range": "0E"},
            {"meridian": "text"},
            {"section": 7},
            {"section": 0},
            {"section": True},
            {"section": 37},
            {"date_from": "1900-02-29"},
            {"date_to": "19030101"},
            {"date_from": "1907", "date_to": "1906"},
            {"state": "TX", "dawes_roll": "123"},
            {"nation": "Not a nation"},
        ):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                build_land_search_links(**{"surname": "Fiction", "state": "OK", **bad})
        err = io.StringIO()
        with redirect_stderr(err):
            self.assertEqual(main(["land", "--surname", "Fiction", "--date-to", "BadDate"]), 1)
        self.assertIn("date_to", json.loads(err.getvalue())["error"])
        for flags in (["--sur", "Test"], ["--on"], ["--online"]):
            with self.subTest(flags=flags), redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as stop:
                main(["land", "--surname", "Fiction", *flags])
            self.assertEqual(stop.exception.code, 2)

    def test_search_terms_are_not_a_record_and_certificate_is_not_an_accession(self):
        plan = build_land_search_links("Fiction", state="OK", county="Pottawatomie", date_from="1898")
        stub = plan["citation_stub"]
        self.assertEqual(format_citation(**stub), plan["citation_draft"])
        self.assertFalse(any(stub["fields"].values()))
        stub["fields"].update(
            grantor_or_patentee="Test Example",
            document_type="homestead patent",
            county_state="Example County, OK",
            issue_date="15 May 1903",
            certificate_number="0123",
            land_office="Example",
            legal_land_description="NW 1/4 Sec 7 T10N R3E",
            authority="Test Act",
            repository="Test Repository",
            website="Test Images",
            url="https://example.invalid/1",
            access_date="2026",
        )
        self.assertEqual(format_citation(**stub)["missing_fields"], ["accession_number"])
        stub["fields"]["accession_number"] = "TEST-42"
        citation = format_citation(**stub)
        self.assertEqual(citation["missing_fields"], [])
        self.assertEqual(citation["unused_fields"], [])
        self.assertIn("accession no. TEST-42", citation["short_note"])
        for value in stub["fields"].values():
            self.assertIn(value, citation["footnote"])
        self.assertNotIn("glorecords", citation["footnote"])
        self.assertEqual(
            format_citation("land", {"record_type": "deed", "document_type": "other"})["unused_fields"], ["document_type"]
        )

    def test_five_tribes_jacket_is_browsed_by_enrollment_number(self):
        plan = build_land_search_links("Fiction", state="OK", nation="Muscogee (Creek)", dawes_roll="00123")
        allotments = plan["allotments"]
        self.assertEqual(allotments["dawes_roll"], "00123")
        index, *others = allotments["urls"]
        self.assertEqual(index["archive_id"], "oklahoma_historical_society_dawes")
        self.assertEqual(
            parse_qs(urlsplit(index["url"]).query), {"lname": ["Fiction"], "tribe": ["Creek"], "rollnum": ["00123"]}
        )
        self.assertTrue(all(not link["uses"] for link in others))
        self.assertLessEqual(
            {
                "https://catalog.archives.gov/id/559520",
                "https://catalog.archives.gov/id/652462",
                "https://www.familysearch.org/en/search/collection/1390101",
            },
            {link["url"] for link in others},
        )
        self.assertNotIn("00123", plan["urls"][0]["url"])
        self.assertNotIn("allotments", build_land_search_links("Fiction", state="OH"))

    def test_county_and_nara_sources_are_discovery_only(self):
        sources = list_open_archives(category="land")["archives"]
        by_id = {source["id"]: source for source in sources}
        for state, county in (
            ("OK", "Pottawatomie"),
            ("OH", "Union"),
            ("PA", "Bucks"),
            ("CA", "San Bernardino"),
            ("TX", "Travis"),
        ):
            with self.subTest(state=state):
                entries = list_open_archives(region=f"US-{state}", category="grantor_grantee")["archives"]
                matches = [e for e in entries if e["county"] == county]
                self.assertTrue(matches)
                self.assertIn("deeds", matches[0]["categories"])
                links = build_land_search_links("Fiction", state=state, county=county.lower())["county_deeds"]
                self.assertEqual([link["archive_id"] for link in links], [e["id"] for e in matches])
                self.assertEqual(links[0]["url"], matches[0]["homepage"])
                self.assertEqual((links[0]["region"], links[0]["county"]), (f"US-{state}", county))
                self.assertEqual(links[0]["guidance"], matches[0]["license_tos"])
                if matches[0]["docs_url"] != matches[0]["homepage"]:
                    self.assertEqual(links[0]["guide_url"], matches[0]["docs_url"])
        self.assertFalse(build_land_search_links("Fiction", state="OH", county="Travis")["county_deeds"])
        for key in ("us_blm_glo", "nara_land_entry_files", *(e["id"] for e in sources if "deeds" in e["categories"])):
            entry = by_id[key]
            self.assertEqual(entry["automation_decision"], "manual-only")
            self.assertFalse(entry["automation_allowed"])
            for field in ("search_url_template", "homepage", "docs_url"):
                parsed = urlsplit(entry[field])
                self.assertEqual(parsed.scheme, "https")
                self.assertIn(parsed.netloc, entry["allowed_hosts"])
            self.assertEqual(query_open_archive(key, {"q": "Test"}, allow_online=True)["error"]["code"], "web_only_archive")
        blocked = {a["id"] for a in list_open_archives()["archives"] if a["automation_prohibited"]}
        self.assertTrue(blocked.isdisjoint(s["archive_id"] for s in build_archive_search_urls("Fiction")["urls"]))

    def test_link_policy_follows_the_catalogue(self):
        catalog = {a["id"]: a for a in list_open_archives()["archives"]}
        with patch("open_genealogy.land_records._archive_map", return_value=catalog):
            catalog["familysearch_catalog"]["automation_prohibited"] = True
            catalog["us_ok_pottawatomie_deeds"]["docs_url"] = "https://unlisted.invalid/index"
            with self.assertRaisesRegex(ValueError, "host"):
                build_land_search_links("Fiction", state="OK")
            catalog["us_ok_pottawatomie_deeds"]["automation_decision"] = "hold"
            del catalog["nara_land_entry_files"]["automation_decision"]
            plan = build_land_search_links("Fiction", state="OK")
            self.assertNotIn("familysearch.org", json.dumps(plan))
            self.assertNotIn("land_entry_files", plan)
            self.assertEqual(plan["county_deeds"], [])
            catalog["us_blm_glo"]["search_url_template"] = "https://unlisted.invalid/s/"
            with self.assertRaisesRegex(ValueError, "host"):
                build_land_search_links("Fiction")
            catalog["us_blm_glo"]["automation_prohibited"] = True
            with self.assertRaisesRegex(ValueError, "permit"):
                build_land_search_links("Fiction")

    def test_worked_example_from_stub_to_cited_property(self):
        doc = (Path(__file__).resolve().parents[3] / "docs/LAND-RECORDS.md").read_text(encoding="utf-8")
        fields, log = (json.loads(block) for block in re.findall(r"```json\n(.*?)```", doc, re.DOTALL))
        (gedcom,) = re.findall(r"```gedcom\n(.*?)```", doc, re.DOTALL)
        self.assertEqual(fields.keys(), build_land_search_links("Fiction")["citation_stub"]["fields"].keys())
        citation = format_citation("land", fields)
        self.assertFalse(citation["missing_fields"] or citation["unused_fields"])
        tree = parse_gedcom(gedcom)
        (prop,) = [e for e in tree.individuals["@I1@"]["events"] if e["tag"] == "PROP"]
        (source,) = prop["sources"]
        self.assertEqual(tree.sources[source]["notes"], [citation["footnote"]])
        self.assertEqual(prop["legal_land_description"]["raw"], fields["legal_land_description"])
        audit = validate_gedcom(tree)
        self.assertEqual(audit["issues"], [])
        self.assertEqual(audit["land_events"][0]["source_count"], 1)
        self.assertEqual(summarize_negative_coverage(log)["negative_search_count"], 1)

    def test_plss_section_bounds_aliquot_halves_and_acreage(self):
        cases = (
            ("PLSS: T10N R3E Sec 0", {"system": "PLSS", "township": "10N", "range": "3E"}),
            ("PLSS: T10N R3E Sec 99", {"system": "PLSS", "township": "10N", "range": "3E"}),
            ("PLSS: T10N R3E Sec 37", {"system": "PLSS", "township": "10N", "range": "3E"}),
            ("PLSS: T10N R3E, S 1/2", {"system": "PLSS", "township": "10N", "range": "3E"}),
            ("PLSS: S 1/2, Sec 7, T10N R3E", {"system": "PLSS", "township": "10N", "range": "3E", "section": 7}),
            ("PLSS: NW 1/4, Sec 7, 40 acres, T10N R3E", {"system": "PLSS", "township": "10N", "range": "3E", "section": 7}),
            ("PLSS: NW 1/4, Sec 7, 20 acres, T10N R3E", {"system": "PLSS", "township": "10N", "range": "3E", "section": 7}),
            ("PLSS: T10N R3E Sec 36", {"system": "PLSS", "township": "10N", "range": "3E", "section": 36}),
            ("PLSS: T10N R3E Sec 07", {"system": "PLSS", "township": "10N", "range": "3E", "section": 7}),
            ("PLSS: S 7 T10N R3E", {"system": "PLSS", "township": "10N", "range": "3E", "section": 7}),
            ("PLSS: T10N R3E, S 7", {"system": "PLSS", "township": "10N", "range": "3E", "section": 7}),
            ("PLSS: T10N R3E, S 7, SE 1/4", {"system": "PLSS", "township": "10N", "range": "3E", "section": 7}),
            ("PLSS: T10N R3E, thence S 30 E 40 chains", {"system": "PLSS", "township": "10N", "range": "3E"}),
            ("PLSS: T10N R3E, S 20.5 acres", {"system": "PLSS", "township": "10N", "range": "3E"}),
            ("PLSS: T10N R3E, S 33' of Lot 4", {"system": "PLSS", "township": "10N", "range": "3E"}),
            ("PLSS: T10N R3E, U.S. 30 frontage", {"system": "PLSS", "township": "10N", "range": "3E"}),
            ("PLSS: T10N R3E, U.S. 30", {"system": "PLSS", "township": "10N", "range": "3E"}),
            ("PLSS: T10N R3E Sec 7, 8", {"system": "PLSS"}),
            ("PLSS: T10N R3E Sections 7 thru 9", {"system": "PLSS"}),
            ("PLSS: T10N R3E Sec 7 or 8", {"system": "PLSS"}),
            ("PLSS: T10N R3E Sec 7 + 8", {"system": "PLSS"}),
            ("PLSS: T10N R3E Secs 7 8", {"system": "PLSS"}),
            ("PLSS: T10N R3E Sec 7 and the N 1/2 of 8", {"system": "PLSS"}),
        )
        for raw, expected in cases:
            with self.subTest(raw=raw):
                ged = "\n".join(
                    ["0 HEAD", "1 GEDC", "2 VERS 7.0", "0 @I1@ INDI", "1 BIRT", "2 DATE 1850", f"1 PROP {raw}", "0 TRLR"]
                )
                (event,) = validate_gedcom(parse_gedcom(ged))["land_events"]
                self.assertEqual(event["legal_land_description"], {"raw": raw, **expected})
