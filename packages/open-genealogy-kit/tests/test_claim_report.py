"""Synthetic agent reports, with no live archive requests."""

import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from open_genealogy.claim_check import check_claim, check_report, parse_catalogue, parse_report
from open_genealogy.cli import main

CLAIM = {"subject": "P1", "field": "year", "value": "1850", "record_type": "birth", "citations": ["a"]}
SOURCE = {"record_id": "R1", "subject": "P1", "record_type": "birth", "fields": {"year": "1850"}, "transcript": "Year: 1850"}
LOOKUP = {"archive_id": "loc_chronicling_america", "query": {"q": "fixture"}, "url": "https://example.org/record"}


class TestClaimReport(unittest.TestCase):
    def test_planted_errors_and_clean_control(self) -> None:
        claims = [
            CLAIM,
            dict(CLAIM, citations=["invented"]),
            dict(CLAIM, citations=["a", "index", "mirror"]),
            dict(CLAIM, field="parent", value="P2"),
        ]
        sources = {"a": SOURCE, "index": {"derived_from": "a"}, "mirror": {"derived_from": "index"}}
        result = check_report(claims, sources)
        self.assertFalse(result["ok"])
        self.assertEqual(
            [row["verdict"] for row in result["claims"]], ["supported", "unverifiable", "supported", "unsupported"]
        )
        self.assertEqual(result["claims"][2]["duplicates"], ["index", "mirror"])
        self.assertTrue(check_report([CLAIM], sources)["ok"])
        self.assertFalse(check_report([claims[2]], sources)["ok"])

    def test_cycles_do_not_count_as_evidence(self) -> None:
        row = check_report([CLAIM], {"a": {"derived_from": "b"}, "b": {"derived_from": "a"}})["claims"][0]
        self.assertEqual(row["circular"], ["a"])
        self.assertEqual(row["verdict"], "unverifiable")

    def test_type_and_quote_must_match(self) -> None:
        for change, key in [({"record_type": "marriage"}, "wrong_type"), ({"quote": "Year: 1900"}, "quote_mismatch")]:
            row = check_report([{**CLAIM, **change}], {"a": SOURCE})["claims"][0]
            self.assertEqual(row[key], ["a"])
            self.assertEqual(row["verdict"], "unsupported")
        self.assertTrue(check_report([dict(CLAIM, quote="Year: 1850")], {"a": SOURCE})["ok"])

    def test_rejects_empty_or_ambiguous_input(self) -> None:
        for bad in [[], [{}], [dict(CLAIM, citations="a")], [dict(CLAIM, quote=False)], [dict(CLAIM, query={})]]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                check_report(bad, {"a": SOURCE})
        for text in ["# No data", "```claims\n[]", '{"claims":[],"claims":[]}']:
            with self.assertRaises(ValueError):
                parse_report(text)

    def test_json_and_markdown_cli(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            report, catalogue = Path(temp) / "report.md", Path(temp) / "catalogue.json"
            catalogue.write_text(json.dumps({"a": SOURCE}), encoding="utf8")
            block = "```claims\n" + json.dumps([CLAIM]) + "\n```"
            for content, code in [
                (json.dumps([CLAIM]), 0),
                ("# Report\n" + block + "\n" + block, 0),
                (json.dumps([dict(CLAIM, citations=[])]), 3),
            ]:
                report.write_text(content, encoding="utf8")
                with redirect_stdout(io.StringIO()) as output:
                    self.assertEqual(
                        main(["claim-check", str(report), "--catalogue", str(catalogue), "--strict", "--json"]), code
                    )
                result = json.loads(output.getvalue())
                self.assertEqual(len(result["claims"]), 2 if content.startswith("#") else 1)
                self.assertNotIn("1850", output.getvalue())

    @patch("open_genealogy.claim_check.query_open_archive")
    def test_only_explicit_online_looks_up_catalogue_urls_once(self, query) -> None:
        sources = {"a": dict(SOURCE, lookup=LOOKUP)}
        self.assertTrue(check_report([CLAIM], sources)["ok"])
        query.assert_not_called()
        query.return_value = {"ok": True, "records": [{"url": LOOKUP["url"]}]}
        self.assertTrue(check_report([CLAIM, CLAIM], sources, online=True)["ok"])
        query.assert_called_once_with(LOOKUP["archive_id"], LOOKUP["query"], allow_online=True)
        query.return_value = {"ok": True, "records": [{"url": "https://example.org/unrelated"}]}
        self.assertFalse(check_report([CLAIM], sources, online=True)["ok"])

    @patch("open_genealogy.archives._default_http_get")
    def test_prohibited_site_requires_manual_check(self, fetch) -> None:
        sources = {"a": dict(SOURCE, lookup=dict(LOOKUP, archive_id="ancestry"))}
        row = check_report([CLAIM], sources, online=True)["claims"][0]
        fetch.assert_not_called()
        self.assertEqual(row["manual_verification"], ["a"])
        self.assertEqual(row["verdict"], "unverifiable")

    def test_invalid_catalogue_cannot_supply_evidence(self) -> None:
        for source in [[], dict(SOURCE, fields=[]), dict(SOURCE, derived_from="other"), dict(SOURCE, lookup={})]:
            with self.subTest(source=source), self.assertRaises(ValueError):
                check_report([CLAIM], {"a": source}, online=True)
        with self.assertRaises(ValueError):
            parse_catalogue("[]")
        with self.assertRaises(ValueError):
            parse_report("[]")
        with self.assertRaises(ValueError):
            check_claim("P1", "year", "1850", "a", {"a": SOURCE})

    @patch("open_genealogy.claim_check.query_open_archive")
    def test_online_requires_explicit_boolean_and_valid_report(self, query) -> None:
        sources = {"a": dict(SOURCE, lookup=LOOKUP)}
        with self.assertRaises(ValueError):
            check_report([CLAIM, {}], sources, online=True)
        with self.assertRaises(ValueError):
            check_report([CLAIM], sources, online="false")
        query.assert_not_called()

    def test_one_disputed_transcription_does_not_disappear_when_collapsing_duplicates(self) -> None:
        sources = {"a": SOURCE, "b": dict(SOURCE, fields={"year": "1851"})}
        result = check_report([dict(CLAIM, citations=["a", "b"])], sources)
        self.assertEqual(result["claims"][0]["verdict"], "contradicted")
        self.assertEqual(result["claims"][0]["duplicates"], ["b"])
        self.assertFalse(result["ok"])
