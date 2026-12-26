"""Offline adapter and CLI regressions using only synthetic input."""

import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import MagicMock, patch

from open_genealogy import archives, cli


class ArchiveTests(unittest.TestCase):
    def test_list_results_are_independent(self):
        self.addCleanup(archives._load_archive_catalog.cache_clear)
        first = archives.list_open_archives()["archives"][0]
        first["categories"].append("synthetic-only")
        with self.assertRaisesRegex(ValueError, "no category"):  # still unknown to the catalogue
            archives.list_open_archives(category="synthetic-only")

    def test_out_of_range_numbers_return_structured_errors(self):
        for value in (10**400, float("inf"), float("nan"), 0, True, 61):
            with self.subTest(timeout=value):
                result = archives.query_open_archive("fixture", {}, True, timeout_s=value)
                self.assertEqual(result["error"]["code"], "invalid_timeout")
        for limit in (float("inf"), None, True, "bogus"):
            with self.subTest(limit=limit):
                result = archives.query_open_archive(
                    "loc_chronicling_america",
                    {"q": "sample", "limit": limit},
                    True,
                    _resolver=lambda *_: self.fail("Invalid limit reached DNS"),
                )
                self.assertEqual(result["error"]["code"], "validation_or_policy_error")

    def test_rate_bucket_expires_at_sixty_seconds(self):
        self.addCleanup(archives._reset_rate_limits)
        archives._enforce_rate_limit("fixture.invalid", 1, now=1.0)
        with self.assertRaises(ValueError):
            archives._enforce_rate_limit("fixture.invalid", 1, now=60.99)
        archives._enforce_rate_limit("fixture.invalid", 1, now=61.0)

    def test_stream_joins_chunks_and_closes_response_on_errors(self):
        url = "https://fixture.invalid/data"
        response = MagicMock(status=200)
        response.geturl.return_value = url
        response.__enter__.return_value = response
        with (
            patch.object(archives.urllib.request.OpenerDirector, "open", return_value=response),
            patch.object(archives, "MAX_RESPONSE_BYTES", 4),
            patch.object(archives.time, "monotonic", return_value=0) as clock,
        ):
            response.read.side_effect = [b"ab", b"cd", b""]
            self.assertEqual(archives._default_http_get(url, 5, set(), None), (200, b"abcd", url))
            response.read.side_effect = [b"ab", b"cde"]
            with self.assertRaisesRegex(ValueError, "size cap"):
                archives._default_http_get(url, 5, set(), None)
            clock.side_effect = [0, 6]
            with self.assertRaises(TimeoutError):
                archives._default_http_get(url, 5, set(), None)
            self.assertEqual(response.__exit__.call_count, 3)


class CliTests(unittest.TestCase):
    def invoke(self, *args, status=0):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            self.assertEqual(cli.main(args), status, err.getvalue())
        self.assertEqual((out if status else err).getvalue(), "")
        return json.loads((err if status else out).getvalue())

    def test_long_inline_citation_matches_file(self):
        raw = json.dumps({"deceased": "SYN", "cemetery": "TEST", "place": "X" * 300})
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory, "fields.json")
            path.write_text(raw, encoding="utf-8-sig")
            args = ("cite", "cemetery", "--fields-json")
            self.assertEqual(self.invoke(*args, raw), self.invoke(*args, str(path)))

    def test_unreadable_archive_reports_json_on_stderr(self):
        with tempfile.TemporaryDirectory() as directory:
            for name, blob in (("a.zip", b"PK\x03\x04"), ("a.tgz", b"\x1f\x8b\x08"), ("b.tgz", b"partial")):
                with self.subTest(name=name):
                    path = Path(directory, name)
                    path.write_bytes(blob)
                    result = self.invoke("pii-scan", str(path), status=1)
                    self.assertFalse(result["ok"])
                    self.assertTrue(result["error"])

    def test_ledger_routing_and_dry_run(self):
        with tempfile.TemporaryDirectory() as directory:
            data = Path(directory, "input.json")
            data.write_text('{"entries": []}', encoding="utf-8")
            self.assertEqual(self.invoke("coverage-report", str(data))["total_entries"], 0)
            data.write_text('{"candidate_a": {}, "candidate_b": {}}', encoding="utf-8")
            self.assertEqual(self.invoke("disambiguate-check", str(data))["recommended_ruling"], "unresolved")
            delta = Path(directory, "delta.json")
            delta.write_text('{"operations": [{"op": "add_source", "title": "Fixture"}]}', encoding="utf-8")
            result = self.invoke("delta-apply", str(data), str(delta), "--dry-run")
            self.assertTrue(result["ok"])
            self.assertFalse(result["applied"])
            self.assertIsNone(result["snapshot"])
            self.assertNotIn("sources", json.loads(data.read_text(encoding="utf-8")))
