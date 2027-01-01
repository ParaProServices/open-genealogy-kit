"""Offline unit tests for archives.py (including SSRF defense) and cli.py."""

from __future__ import annotations

import argparse
import csv
import io
import json
import re
import socket
import tempfile
import unittest
import urllib.request
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from urllib.parse import urlsplit

from open_genealogy.archives import (
    MAX_RESPONSE_BYTES,
    _enforce_rate_limit,
    _is_forbidden_ip,
    _load_archive_catalog,
    _reset_rate_limits,
    _SafeRedirectHandler,
    _validate_target_url,
    build_archive_search_urls,
    list_open_archives,
    query_open_archive,
)
from open_genealogy.cli import build_parser
from open_genealogy.cli import main as cli_main

FIXTURES = Path(__file__).parent / "fixtures"


def _fake_public_resolver(host: str, port: int) -> list[tuple]:
    return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port))]


def _fake_private_resolver(host: str, port: int) -> list[tuple]:
    return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("169.254.169.254", port))]


class TestArchivesOfflineAndSsrf(unittest.TestCase):
    def setUp(self) -> None:
        _reset_rate_limits()

    def test_list_archives_filters(self) -> None:
        all_a = list_open_archives()
        self.assertGreaterEqual(all_a["count"], 10)
        apis = list_open_archives(api_only=True)
        self.assertTrue(all(a["access_mode"] == "api" for a in apis["archives"]))
        self.assertGreaterEqual(apis["count"], 4)
        uk = list_open_archives(region="UK")
        uk_ids = {a["id"] for a in uk["archives"]}
        self.assertIn("freebmd_uk", uk_ids)
        self.assertIn("familysearch_catalog", uk_ids)  # GLOBAL included

    def test_build_archive_search_urls_offline(self) -> None:
        res = build_archive_search_urls(
            surname="Alder", given_name="Samuel", birth_year=1871, location="Example State", region="US"
        )
        self.assertGreaterEqual(res["count"], 6)
        parameterized = [item for item in res["urls"] if "Alder" in item["url"]]
        self.assertGreaterEqual(len(parameterized), 6)
        for item in res["urls"]:
            self.assertTrue(item["url"].startswith("https://"))
        returned_ids = {item["archive_id"] for item in res["urls"]}
        self.assertNotIn("freecen_uk", returned_ids)
        self.assertNotIn("matricula_online_eu", returned_ids)
        with self.assertRaises(ValueError):
            build_archive_search_urls(surname="")

    def test_online_disabled_by_default(self) -> None:
        called = False

        def fail_http(*args, **kwargs):
            nonlocal called
            called = True
            raise AssertionError("HTTP must never run when allow_online=False")

        res = query_open_archive("loc_chronicling_america", {"q": "Alder"}, allow_online=False, _http_get=fail_http)
        self.assertFalse(res["ok"])
        self.assertEqual(res["error"]["code"], "online_disabled")
        self.assertFalse(called)

    def test_unknown_web_only_and_tos_blocked_archives_rejected(self) -> None:
        res1 = query_open_archive("nonexistent_archive", {"q": "Alder"}, allow_online=True)
        self.assertEqual(res1["error"]["code"], "unknown_archive")
        for web_only_id in ("irishgenealogy_ie", "lac_canada_census_export"):
            res2 = query_open_archive(web_only_id, {"q": "Alder"}, allow_online=True)
            self.assertEqual(res2["error"]["code"], "web_only_archive")
        for banned_id in (
            "freebmd_uk",
            "ellis_island_passengers",
            "freecen_uk",
            "freereg_uk",
            "scotlandspeople_uk",
            "matricula_online_eu",
            "archion_de",
            "ancestry",
            "myheritage",
            "findagrave",
        ):
            res_ban = query_open_archive(banned_id, {"q": "Alder"}, allow_online=True)
            self.assertEqual(res_ban["error"]["code"], "automation_prohibited", f"{banned_id} must be blocked")
        res_rev = query_open_archive("compgen_gov_germany", {"q": "Alder"}, allow_online=True)
        self.assertEqual(res_rev["error"]["code"], "manual_tos_review_required")

    def test_ssrf_url_and_ip_defenses(self) -> None:
        for ip in (
            "127.0.0.1",
            "10.0.0.5",
            "172.16.0.1",
            "192.168.1.1",
            "169.254.169.254",
            "100.64.0.1",
            "::1",
            "::ffff:127.0.0.1",
        ):
            self.assertTrue(_is_forbidden_ip(ip), f"Expected {ip} to be forbidden")
        self.assertFalse(_is_forbidden_ip("93.184.216.34"))

        allow = {"www.loc.gov"}
        with self.assertRaises(ValueError):
            _validate_target_url("http://www.loc.gov/", allow, resolver=_fake_public_resolver)
        with self.assertRaises(ValueError):
            _validate_target_url("https://user:pass@www.loc.gov/", allow, resolver=_fake_public_resolver)
        with self.assertRaises(ValueError):
            _validate_target_url("https://evil.example/", allow, resolver=_fake_public_resolver)
        with self.assertRaises(ValueError):
            _validate_target_url("https://93.184.216.34/", {"93.184.216.34"}, resolver=_fake_public_resolver)
        # DNS rebinding to AWS IMDS 169.254.169.254 blocked
        with self.assertRaises(ValueError):
            _validate_target_url("https://www.loc.gov/", allow, resolver=_fake_private_resolver)

    def test_redirect_smuggling_blocked(self) -> None:
        handler = _SafeRedirectHandler({"www.loc.gov"}, resolver=_fake_public_resolver)
        req = urllib.request.Request("https://www.loc.gov/collections/chronicling-america/?q=test")
        with self.assertRaises(ValueError):
            handler.redirect_request(req, None, 302, "Found", {}, "https://evil.example/steal")
        with self.assertRaises(ValueError):
            handler.redirect_request(req, None, 302, "Found", {}, "http://www.loc.gov/downgrade")

    def test_rate_limit_and_response_size_cap(self) -> None:
        _enforce_rate_limit("www.loc.gov", rpm=2, now=100.0)
        _enforce_rate_limit("www.loc.gov", rpm=2, now=101.0)
        with self.assertRaises(ValueError):
            _enforce_rate_limit("www.loc.gov", rpm=2, now=102.0)

        def oversized_http(url, timeout_s, allowed_hosts, resolver):
            return 200, b"x" * (MAX_RESPONSE_BYTES + 1), url

        _reset_rate_limits()
        res = query_open_archive(
            "loc_chronicling_america",
            {"q": "Alder"},
            allow_online=True,
            _http_get=oversized_http,
            _resolver=_fake_public_resolver,
        )
        self.assertFalse(res["ok"])
        self.assertEqual(res["error"]["code"], "fetch_failed")
        self.assertIn("maximum size cap", res["error"]["message"])

    def test_mocked_online_queries_for_all_five_api_archives(self) -> None:
        payloads = {
            "loc_chronicling_america": {
                "results": [
                    {
                        "title": "Willow Creek Gazette",
                        "date": "1899",
                        "url": "https://www.loc.gov/item/1",
                        "location": ["example"],
                    }
                ]
            },
            "open_archives_nl": {
                "response": {
                    "docs": [
                        {
                            "identifier": "oa-1",
                            "personname": "Jan Bakker",
                            "eventtype": "Geboorte",
                            "eventplace": "Utrecht",
                            "eventdate": "1871",
                            "archive": "Het Utrechts Archief",
                            "url": "https://www.openarchieven.nl/hua:oa-1",
                        }
                    ]
                }
            },
            "nara_catalog": {
                "body": {
                    "hits": {
                        "hits": [
                            {
                                "_source": {
                                    "record": {
                                        "naId": "1001",
                                        "title": "Synthetic Census Roll",
                                        "levelOfDescription": "fileUnit",
                                    }
                                }
                            }
                        ]
                    }
                }
            },
            "wikitree_api": [
                {
                    "matches": [
                        {"Name": "Alder-1", "LongName": "Samuel Alder", "BirthDate": "1871-02-11", "DeathDate": "1945-01-01"}
                    ]
                }
            ],
            "wikidata_entities": {
                "search": [
                    {
                        "id": "Q999999",
                        "label": "Willow Creek",
                        "description": "synthetic place",
                        "concepturi": "https://www.wikidata.org/entity/Q999999",
                    }
                ]
            },
        }
        for aid, body in payloads.items():
            raw = json.dumps(body).encode("utf-8")

            def fake_get(url, timeout_s, allowed_hosts, resolver, _raw=raw):
                return 200, _raw, url

            res = query_open_archive(
                aid,
                {"surname": "Alder", "given_name": "Samuel"},
                allow_online=True,
                _http_get=fake_get,
                _resolver=_fake_public_resolver,
            )
            self.assertTrue(res["ok"], f"{aid} failed: {res}")
            self.assertEqual(res["content_trust"], "untrusted_external_web_content")
            self.assertEqual(res["record_count"], 1)


class TestCatalogueFacts(unittest.TestCase):
    """Facts read on the official pages on 2026-12-25. Change one only after a new look at the source."""

    def setUp(self) -> None:
        self.by_id = {entry["id"]: entry for entry in list_open_archives()["archives"]}

    def test_sites_whose_terms_forbid_programs_get_no_search_link(self) -> None:
        linked = {item["archive_id"] for item in build_archive_search_urls(surname="Alder", given_name="Samuel")["urls"]}
        # FreeBMD: "The use of front end programs or sites to enter search parameters is strictly forbidden".
        for archive_id in (
            "freebmd_uk",
            "freecen_uk",
            "freereg_uk",
            "ellis_island_passengers",
            "ancestry",
            "myheritage",
            "findagrave",
        ):
            self.assertEqual(self.by_id[archive_id]["automation_decision"], "prohibited", archive_id)
            self.assertNotIn(archive_id, linked)

    def test_no_entry_uses_an_address_that_is_dead_or_loses_the_search(self) -> None:
        dead = {
            "archives.gov/research/native-americans/cherokee": "HTTP 404",
            "familysearch.org/developers/docs": "HTTP 404",
            "api.geonames.org": "certificate does not match the host",
            "vocab.getty.edu/sparql": "HTTP 400 for every query, moved to data.getty.edu",
            "glorecords.blm.gov/results": "redirects to the start page, the name is lost",
            "digitalarchives.wa.gov/Record/Search": "HTTP 404",
            "%20229630476": "the Catalog text search finds no passenger",
        }
        for entry in self.by_id.values():
            for key in ("homepage", "api_base_url", "docs_url", "search_url_template"):
                for address, reason in dead.items():
                    self.assertNotIn(address, entry[key] or "", f"{entry['id']} {key}: {reason}")

    def test_link_and_api_hosts_are_on_the_allow_list(self) -> None:
        for entry in self.by_id.values():
            for key in ("api_base_url", "search_url_template"):
                if entry[key]:
                    self.assertIn(urlsplit(entry[key]).hostname, entry["allowed_hosts"], f"{entry['id']} {key}")

    def test_name_links_leave_birth_year_and_place_out_of_the_search_words(self) -> None:
        # Hits on 2026-12-25: Wikidata 1,984 for a name and 0 with year and place, Open Archives 65,089 and 0.
        urls = build_archive_search_urls(surname="Alder", given_name="Samuel", birth_year=1871, location="Springfield")["urls"]
        name_links = {item["archive_id"]: item["url"] for item in urls if "Alder" in item["url"]}
        self.assertGreaterEqual(len(name_links), 20)
        familysearch = name_links.pop("familysearch_catalog")  # has separate fields for year and place
        self.assertIn("q.anyPlace=Springfield", familysearch)
        for archive_id, url in name_links.items():
            self.assertNotIn("1871", url, archive_id)
            self.assertNotIn("Springfield", url, archive_id)
        # The contract names the links that do take the year (three years each way) and the place.
        self.assertEqual(
            {item["archive_id"] for item in urls if "1868" in item["url"] and "1874" in item["url"]}, {"familysearch_catalog"}
        )
        with_place = {item["archive_id"] for item in urls if "Springfield" in item["url"]}
        self.assertEqual(with_place, {"familysearch_catalog", "geonames_gazetteer", "whos_on_first", "osm_nominatim"})

    def test_paid_sites_are_named_as_such(self) -> None:
        paid = [entry for entry in self.by_id.values() if entry["auth"] in {"subscription", "account_credits"}]
        self.assertEqual({entry["automation_decision"] for entry in paid}, {"prohibited"})
        self.assertEqual({entry["tier"] for entry in paid}, {"D"})
        self.assertEqual(len(paid), 5)
        self.assertIn("Five are paid sites", _load_archive_catalog()["description"])

    def test_each_link_says_which_details_it_contains(self) -> None:
        given = {"surname": "Alder", "given_name": "Samuel", "birth_year": 1871, "location": "Springfield"}
        marks = {"surname": "Alder", "given_name": "Samuel", "birth_year": "1868", "location": "Springfield"}
        links = {item["archive_id"]: item for item in build_archive_search_urls(**given)["urls"]}
        for archive_id, item in links.items():
            self.assertEqual(item["uses"], [name for name, mark in marks.items() if mark in item["url"]], archive_id)
        self.assertEqual(links["wikidata_entities"]["uses"], ["surname", "given_name"])
        self.assertEqual(links["familysearch_catalog"]["uses"], list(given))
        self.assertEqual(links["linkpendium"]["uses"], [])  # a start page
        surname_only = build_archive_search_urls(surname="Alder")["urls"]
        self.assertEqual({tuple(item["uses"]) for item in surname_only}, {(), ("surname",)})

    def test_five_tribes_links_search_the_series_that_holds_names(self) -> None:
        urls = {
            item["archive_id"]: item["url"] for item in build_archive_search_urls(surname="Alder", given_name="Samuel")["urls"]
        }
        # 608958 (Final Rolls) holds 5 catalog records, 251747 (enrollment cards) 71,556, 301643 (Guion Miller) 45,961.
        self.assertEqual(urls["nara_dawes_five_tribes"], "https://catalog.archives.gov/search?q=Samuel%20Alder%20251747")
        self.assertEqual(
            urls["nara_guion_miller_eastern_cherokee"], "https://catalog.archives.gov/search?q=Samuel%20Alder%20301643"
        )
        for archive_id in ("nara_dawes_five_tribes", "nara_guion_miller_eastern_cherokee"):
            self.assertIn("see the terms in the entry nara_catalog", self.by_id[archive_id]["license_tos"])

    def test_the_terms_of_the_nara_api_are_quoted_and_not_turned_into_a_rule_of_the_kit(self) -> None:
        terms = self.by_id["nara_catalog"]["license_tos"]
        self.assertIn('say: "Please do not cache or store any content returned by the API."', terms)
        self.assertIn("between each holder of an API key and NARA", terms)
        for archive_id in ("nara_catalog", "nara_dawes_five_tribes", "nara_guion_miller_eastern_cherokee"):
            entry = self.by_id[archive_id]
            words = " ".join(str(entry[key]) for key in ("license_tos", "cache_policy", "licence_scope")).lower()
            for ban in ("must not", "no_cache", "no_api_cache", "no scraping", "permission"):
                self.assertNotIn(ban, words, archive_id)

    def test_licence_texts_say_what_the_owner_says(self) -> None:
        self.assertNotIn("US Government", self.by_id["loc_chronicling_america"]["license_tos"])
        castle_garden = self.by_id["nara_castle_garden_passengers"]
        self.assertIn("Donated collection", castle_garden["license_tos"])
        self.assertNotIn("us_gov", castle_garden["cache_policy"] + castle_garden["licence_scope"])
        self.assertIn("CC BY-SA", self.by_id["dbpedia_sparql"]["license_tos"])

    def test_limits_follow_the_owner(self) -> None:
        # loc.gov/legal: "no more than 10 requests per minute to our applications".
        self.assertLessEqual(self.by_id["loc_chronicling_america"]["rate_limit_rpm"], 10)
        # Trove API terms, clause 8: "real-time calls directly to the Trove API on each occasion".
        self.assertEqual(self.by_id["trove_australia"]["automation_decision"], "live-only")

    def test_nominatim_result_points_to_its_usage_policy(self) -> None:
        # The policy lets a language model suggest the service only together with a pointer to the policy.
        urls = build_archive_search_urls(surname="Alder", location="Springfield")["urls"]
        nominatim = next(item for item in urls if item["archive_id"] == "osm_nominatim")
        self.assertIn("operations.osmfoundation.org/policies/nominatim", nominatim["name"])
        self.assertIn("results must be cached", self.by_id["osm_nominatim"]["license_tos"])

    def test_documented_counts_and_blocked_list_match_the_catalogue(self) -> None:
        readme = Path(__file__).resolve().parents[3] / "README.md"
        if not readme.is_file():
            self.skipTest("the repository README is not part of the package")
        text = readme.read_text(encoding="utf-8")
        countries = {entry["region"].split("-")[0] for entry in self.by_id.values()} - {"GLOBAL"}
        # The release README and the new collection table together document the working catalog.
        docs = readme.parent / "docs"
        contract = (docs / "INTERFACE-CONTRACT.md").read_text(encoding="utf-8")
        land = (docs / "LAND-RECORDS.md").read_text(encoding="utf-8")
        additions = dict(re.findall(r"^\| `(\w+)` \| \[.*?\]\((https://[^)]+)\) \|$", land, re.M))
        self.assertTrue(additions)
        self.assertIn(f"add {len(additions)} manual sources to the catalog", contract)
        for key, url in additions.items():
            self.assertEqual(self.by_id[key]["homepage"], url)
            self.assertEqual(self.by_id[key]["automation_decision"], "manual-only")
        self.assertIn(f"({len(self.by_id)} Sources, {len(countries)} Countries)", text)
        counts = re.findall(r"(\d+) archives and directories", text)
        self.assertGreaterEqual(len(counts), 2)
        self.assertEqual(set(counts), {str(len(self.by_id))})
        blocked = {
            entry["name"].split(" — ")[0].split(" (")[0].split(" / ")[0]
            for entry in self.by_id.values()
            if entry["automation_prohibited"]
        }
        line = next(line for line in text.splitlines() if "Strict ToS Compliance" in line)
        self.assertEqual(set(re.findall(r"`([^`:]+)`", line)), blocked)

    def test_part6_free_newspaper_and_regional_portals_verified(self) -> None:
        part6_manual = (
            "the_ancestor_hunt_newspapers",
            "dan_munz_global_sources_directory",
            "gateway_oklahoma_history",
            "ok2explore_vital",
            "carlisle_indian_school_drc",
            "kshs_digital_newspapers",
            "ohio_memory_newspapers",
            "ny_state_military_museum_cw",
            "shsmo_missouri_newspapers",
            "mo_digital_heritage_deaths",
            "portal_to_texas_history",
            "the_gazette_uk_ie",
            "tailte_eireann_archives",
            "irish_military_archives_mspc",
        )
        part6_hold = (
            "nyc_municipal_archives_vital",
            "nys_historic_newspapers",
            "ohio_history_death_index",
            "villanova_digital_library_irish",
        )
        for aid in part6_manual:
            self.assertEqual(self.by_id[aid]["automation_decision"], "manual-only", aid)
            self.assertFalse(self.by_id[aid]["automation_prohibited"], aid)
        for aid in part6_hold:
            self.assertEqual(self.by_id[aid]["automation_decision"], "hold", aid)
            self.assertEqual(self.by_id[aid]["status"], "manual_tos_review_required", aid)
        part6_all = set(part6_manual) | set(part6_hold)
        other_homepages = {entry["homepage"] for aid, entry in self.by_id.items() if aid not in part6_all}
        part6_homepages = [self.by_id[aid]["homepage"] for aid in part6_all]
        self.assertEqual(len(part6_homepages), len(set(part6_homepages)), "duplicate homepage among Part 6 entries")
        self.assertTrue(set(part6_homepages).isdisjoint(other_homepages), "Part 6 homepage duplicates an existing entry")
        ok_ids = {entry["id"] for entry in list_open_archives(region="US-OK")["archives"]}
        self.assertIn("gateway_oklahoma_history", ok_ids)
        self.assertIn("oklahoma_historical_society_iph", ok_ids)
        self.assertIn("the_ancestor_hunt_newspapers", ok_ids)
        ie_ids = {entry["id"] for entry in list_open_archives(region="IE")["archives"]}
        self.assertIn("tailte_eireann_archives", ie_ids)
        self.assertIn("irish_military_archives_mspc", ie_ids)
        self.assertIsNone(self.by_id["tailte_eireann_archives"]["search_url_template"])
        self.assertEqual(self.by_id["tailte_eireann_archives"]["access_mode"], "manual_only")
        pa_ids = {entry["id"] for entry in list_open_archives(region="US-PA")["archives"]}
        self.assertIn("villanova_digital_library_irish", pa_ids)


class TestArchiveCsv(unittest.TestCase):
    def test_filtered_csv_follows_catalogue_order(self):
        output = io.StringIO(newline="")
        with redirect_stdout(output):
            code = cli_main(["archives", "list", "--region", "US", "--category", "newspapers", "--format", "csv"])
        self.assertEqual(code, 0)
        self.assertTrue(output.getvalue().startswith("id,name,region,category,automation,url\r\n"))
        rows = list(csv.reader(io.StringIO(output.getvalue())))[1:]
        expected = list_open_archives(region="US", category="newspapers")["archives"]
        self.assertTrue(expected)
        self.assertEqual([row[0] for row in rows], [entry["id"] for entry in expected])
        self.assertEqual(
            rows[0][3:], ["; ".join(expected[0]["categories"]), expected[0]["automation_decision"], expected[0]["homepage"]]
        )

    def test_json_wins_over_csv_and_other_commands_refuse_csv(self):
        output = io.StringIO()
        with redirect_stdout(output):
            self.assertEqual(cli_main(["archives", "list", "--region", "US", "--format", "csv", "--json"]), 0)
        self.assertEqual(json.loads(output.getvalue()), list_open_archives(region="US"))
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as refused:
            cli_main(["archives", "urls", "--surname", "Alder", "--format", "csv"])
        self.assertEqual(refused.exception.code, 2)

    def test_csv_quotes_fields_and_neutralizes_formula_prefixes(self):
        from unittest.mock import patch

        values = ["=1", '+a, "b"', "\n=1", "@name", "\tvalue", "\rvalue"]
        entry = dict(zip(("id", "name", "region", "automation_decision", "homepage"), values[:3] + values[4:], strict=True))
        entry["categories"] = [values[3]]
        output = io.StringIO(newline="")
        with patch("open_genealogy.cli.list_open_archives", return_value={"archives": [entry]}), redirect_stdout(output):
            self.assertEqual(cli_main(["archives", "list", "--format", "csv"]), 0)
        self.assertEqual(list(csv.reader(io.StringIO(output.getvalue())))[1:], [["'" + value for value in values]])


class TestArchiveSummary(unittest.TestCase):
    def _summary(self, argv: list[str]) -> dict:
        output = io.StringIO()
        with redirect_stdout(output):
            self.assertEqual(cli_main(argv), 0)
        return json.loads(output.getvalue())

    def test_summary_json_matches_catalogue_counts(self) -> None:
        listing = list_open_archives()
        data = self._summary(["archives", "list", "--summary", "--json"])
        self.assertEqual(data["total"], listing["count"])
        self.assertNotIn("archives", data)
        expected_region: dict[str, int] = {}
        expected_auto: dict[str, int] = {}
        expected_category: dict[str, int] = {}
        for entry in listing["archives"]:
            expected_region[entry["region"]] = expected_region.get(entry["region"], 0) + 1
            expected_auto[entry["automation_decision"]] = expected_auto.get(entry["automation_decision"], 0) + 1
            for category in set(entry["categories"]):
                expected_category[category] = expected_category.get(category, 0) + 1
        self.assertEqual(data["by_region"], dict(sorted(expected_region.items())))
        self.assertEqual(data["by_automation"], dict(sorted(expected_auto.items())))
        self.assertEqual(data["by_category"], dict(sorted(expected_category.items())))
        self.assertEqual(list(data["by_region"]), sorted(data["by_region"]))
        self.assertEqual(list(data["by_category"]), sorted(data["by_category"]))
        self.assertEqual(list(data["by_automation"]), sorted(data["by_automation"]))

    def test_filtered_summary_honours_existing_filters(self) -> None:
        listing = list_open_archives(region="US", category="newspapers")
        data = self._summary(["archives", "list", "--region", "US", "--category", "newspapers", "--summary", "--json"])
        self.assertEqual(data["total"], listing["count"])
        self.assertEqual(data["filters"], {"region": "US", "category": "newspapers", "api_only": False})
        expected_category: dict[str, int] = {}
        for entry in listing["archives"]:
            for category in set(entry["categories"]):
                expected_category[category] = expected_category.get(category, 0) + 1
        self.assertEqual(data["by_category"], dict(sorted(expected_category.items())))
        self.assertGreaterEqual(sum(data["by_category"].values()), data["total"])

    def test_summary_text_is_deterministic(self) -> None:
        runs: list[str] = []
        for _ in range(2):
            output = io.StringIO()
            with redirect_stdout(output):
                self.assertEqual(cli_main(["archives", "list", "--summary", "--format", "text"]), 0)
            runs.append(output.getvalue())
        self.assertEqual(runs[0], runs[1])
        text = runs[0]
        self.assertIn("Total: ", text)
        self.assertIn("By region:", text)
        self.assertLess(text.index("Total: "), text.index("By region:"))

    def test_summary_refuses_csv_format(self) -> None:
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as refused:
            cli_main(["archives", "list", "--summary", "--format", "csv"])
        self.assertEqual(refused.exception.code, 2)

    def test_summary_refuses_csv_with_json_error_payload(self) -> None:
        output, stderr = io.StringIO(), io.StringIO()
        with redirect_stdout(output), redirect_stderr(stderr):
            code = cli_main(["archives", "list", "--format", "json", "--format", "csv", "--summary"])
        self.assertEqual(code, 2)
        self.assertEqual(output.getvalue(), "")
        error = json.loads(stderr.getvalue())
        self.assertIs(error["ok"], False)
        self.assertIn("cannot be combined", error["error"])


class TestCliEndToEnd(unittest.TestCase):
    def _run_cli(self, argv: list[str]) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = cli_main(argv)
        return rc, out.getvalue(), err.getvalue()

    def test_catalog_schema_governance_and_five_tribes_naids(self) -> None:
        all_archives = list_open_archives()["archives"]
        self.assertGreaterEqual(len(all_archives), 45)
        valid_decisions = {"allow", "live-only", "manual-only", "prohibited", "hold"}
        by_id = {}
        for entry in all_archives:
            by_id[entry["id"]] = entry
            self.assertIn("tier", entry)
            self.assertEqual(entry["tier"] == "D", entry["automation_prohibited"], entry["id"])
            self.assertIn("verified_date", entry)
            self.assertIn("licence_scope", entry)
            self.assertIn(entry["automation_decision"], valid_decisions)
            if entry["automation_prohibited"]:
                self.assertEqual(entry["automation_decision"], "prohibited")
                self.assertIsNone(entry["search_url_template"])
        dawes = by_id["nara_dawes_five_tribes"]
        self.assertEqual(dawes["join_keys"]["final_rolls_naid"], "608958")
        self.assertEqual(dawes["join_keys"]["enrollment_cards_naid"], "251747")
        guion = by_id["nara_guion_miller_eastern_cherokee"]
        self.assertEqual(guion["join_keys"]["m1104_applications_naid"], "301643")
        self.assertIn("geonames_gazetteer", by_id)
        self.assertIn("getty_vocabularies_tgn", by_id)
        self.assertIn("national_archives_korea", by_id)

    def test_cli_gedcom_dna_xdna_cite_archives(self) -> None:
        ged = str(FIXTURES / "synthetic_family_551.ged")
        rc, out, _ = self._run_cli(["--json", "parse", ged, "--reference-year", "2026"])
        self.assertEqual(rc, 0)
        parsed = json.loads(out)
        self.assertEqual(parsed["individuals"]["@I1@"]["name"], "Living")

        rc, out, _ = self._run_cli(["--json", "validate", ged])
        self.assertEqual(rc, 0)
        self.assertTrue(json.loads(out)["ok"])

        rc, out, _ = self._run_cli(["--json", "trace", ged, "@I1@", "--reference-year", "2026"])
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(out)["root"]["name"], "Living")

        rc, out, _ = self._run_cli(["--json", "search", ged, "Byrch", "--reference-year", "2026"])
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(out)["total_matches"], 1)

        rc, out, _ = self._run_cli(
            ["--json", "diff", ged, str(FIXTURES / "synthetic_family_70.ged"), "--reference-year", "2026"]
        )
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(out)["summary"]["matched_count"], 2)

        rc, out, _ = self._run_cli(["--json", "date", "11 FEB 1731/32"])
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(out)["end_year"], 1732)

        rc, out, _ = self._run_cli(["--json", "dna", "1750", "--segments", "28"])
        self.assertEqual(rc, 0)
        self.assertGreater(json.loads(out)["candidate_count"], 2)

        rc, out, _ = self._run_cli(["--json", "xdna", "M", "M", "F"])
        self.assertEqual(rc, 0)
        self.assertFalse(json.loads(out)["possible"])

        rc, out, _ = self._run_cli(
            [
                "--json",
                "cite",
                "cemetery",
                "--fields-json",
                json.dumps(
                    {
                        "deceased": "Martha Birch",
                        "cemetery": "Cedar Flats",
                        "place": "Example State",
                        "observed": "photographed by the author, 3 May 2024",
                    }
                ),
            ]
        )
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(out)["missing_fields"], [])

        rc, out, _ = self._run_cli(["--json", "archives", "list", "--api-only"])
        self.assertEqual(rc, 0)
        self.assertGreaterEqual(json.loads(out)["count"], 4)

        rc, out, _ = self._run_cli(["--json", "archives", "urls", "--surname", "Alder"])
        self.assertEqual(rc, 0)
        self.assertGreaterEqual(json.loads(out)["count"], 4)

        rc, out, _ = self._run_cli(["--json", "archives", "query", "loc_chronicling_america", "--query", "Alder"])
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(out)["error"]["code"], "online_disabled")

    def test_argparse_disables_flag_abbreviation_on_root_and_every_subparser(self) -> None:
        def walk_parsers(p: argparse.ArgumentParser) -> list[argparse.ArgumentParser]:
            found = [p]
            for action in p._actions:
                if isinstance(action, argparse._SubParsersAction):
                    for child in action.choices.values():
                        found.extend(walk_parsers(child))
            return found

        all_parsers = walk_parsers(build_parser())
        self.assertGreaterEqual(len(all_parsers), 20)
        for p in all_parsers:
            self.assertFalse(p.allow_abbrev, f"allow_abbrev must be False on {p.prog}")

    def test_cli_rejects_abbreviated_flags_with_exit_code_2(self) -> None:
        ged = str(FIXTURES / "synthetic_family_551.ged")
        ged70 = str(FIXTURES / "synthetic_family_70.ged")
        parser = build_parser()
        with tempfile.TemporaryDirectory() as td:
            atlas_out = str(Path(td) / "out.html")
            abbreviated_invocations = [
                ["parse", ged, "--no"],
                ["parse", ged, "--n"],
                ["validate", ged, "--no"],
                ["trace", ged, "@I1@", "--no"],
                ["search", ged, "Byrch", "--no"],
                ["diff", ged, ged70, "--no"],
                ["ahnentafel", ged, "@I1@", "--no"],
                ["export-atlas", ged, "-o", atlas_out, "--no"],
                ["archives", "query", "loc_chronicling_america", "--query", "Alder", "--on"],
                ["archives", "query", "loc_chronicling_america", "--query", "Alder", "--o"],
                ["--ver", "date", "1850"],
                ["--js", "date", "1850"],
            ]
            for argv in abbreviated_invocations:
                with self.subTest(argv=argv):
                    err = io.StringIO()
                    with redirect_stderr(err), self.assertRaises(SystemExit) as stop:
                        parser.parse_args(argv)
                    self.assertEqual(stop.exception.code, 2, f"{argv} exited with {stop.exception.code}")
                    self.assertIn("unrecognized arguments", err.getvalue())


if __name__ == "__main__":
    unittest.main()
