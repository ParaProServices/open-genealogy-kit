"""Online archive queries against slow, oversized, broken and unhelpful answers. Loopback only, no Internet."""

import contextlib
import json
import socket
import threading
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import open_genealogy
from open_genealogy import archives

MIB = 1024 * 1024
EMPTY = b'{"search": []}'
PUBLIC = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))]


def slowly(chunks):
    for chunk in chunks:
        time.sleep(0.1)
        yield chunk


class DownloadTests(unittest.TestCase):
    """The real download code; only TLS, the address check and DNS are replaced."""

    def setUp(self):
        archives._reset_rate_limits()
        self.addCleanup(archives._reset_rate_limits)
        no_tls = SimpleNamespace(wrap_socket=lambda sock, server_hostname: sock)
        for target, name, value in (
            (archives, "_is_forbidden_ip", lambda ip: False),
            (archives.ssl, "create_default_context", lambda: no_tls),
        ):
            patcher = patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def query(self, *answers, timeout_s=10.0):
        """Ask a loopback server that plays one scripted answer per connection."""
        listener = socket.create_server(("127.0.0.1", 0))
        address = [(socket.AF_INET, socket.SOCK_STREAM, 0, "", listener.getsockname())]
        self.sent = 0

        def play():
            for answer in answers:
                conn, _ = listener.accept()
                with conn, contextlib.suppress(OSError):
                    conn.recv(65_536)
                    for chunk in answer:
                        conn.sendall(chunk)
                        self.sent += len(chunk)

        thread = threading.Thread(target=play, daemon=True)
        thread.start()
        try:
            return archives.query_open_archive(
                "wikidata_entities", {"q": "Example"}, allow_online=True, timeout_s=timeout_s, _resolver=lambda *_: address
            )
        finally:
            thread.join(10)
            listener.close()

    def test_one_deadline_for_slow_headers_and_bodies(self):
        body = b" " * 30 + EMPTY
        length = b"Content-Length: %d\r\n\r\n" % len(body)
        answers = {
            "headers": [b"HTTP/1.1 200 OK\r\n", *[b"X-Slow: 1\r\n"] * 30, length + body],
            "body": [b"HTTP/1.1 200 OK\r\n" + length, *[b" "] * 30, EMPTY],
        }
        for name, chunks in answers.items():
            with self.subTest(name):
                self.assertTrue(self.query(chunks)["ok"])  # the same answer is fine when it comes at once
                start = time.monotonic()
                result = self.query(slowly(chunks), timeout_s=1.0)
                self.assertLess(time.monotonic() - start, 2.5)
                self.assertEqual(result["error"]["code"], "fetch_failed")
                self.assertIn("within 1 seconds", result["error"]["message"])

    def test_the_body_of_a_redirect_is_not_downloaded(self):
        head = b"HTTP/1.1 302 Found\r\nLocation: https://www.wikidata.org/next\r\nContent-Length: %d\r\n\r\n" % (32 * MIB)
        final = [b"HTTP/1.1 200 OK\r\nContent-Length: %d\r\n\r\n" % len(EMPTY) + EMPTY]
        result = self.query([head, *[bytes(65_536)] * 512], final)
        self.assertEqual((result["ok"], result["url"]), (True, "https://www.wikidata.org/next"))
        self.assertLess(self.sent, 16 * MIB)

    def test_broken_answers_are_failed_queries_and_are_not_quoted(self):
        for answer, hint in (
            (b"SSH-2.0-quoted\r\n\r\n", "BadStatusLine"),
            (b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n10\r\nquoted", "IncompleteRead"),
            (b"HTTP/1.1 200 OK\r\nX: " + b"quoted" * 20_000 + b"\r\n\r\n", "LineTooLong"),
            (b"HTTP/1.1 429 quoted\r\nContent-Length: 0\r\n\r\n", "HTTP status 429"),
            (b"HTTP/1.1 302 Found\r\nLocation: https://quoted.example/\r\nContent-Length: 0\r\n\r\n", "redirect"),
            (b"HTTP/1.1 200 OK\r\nContent-Length: 14\r\n\r\n<html>quoted</", "JSON"),
        ):
            with self.subTest(hint):
                result = self.query([answer])
                self.assertEqual(result["error"]["code"], "fetch_failed")
                self.assertIn(hint, result["error"]["message"])
                self.assertNotIn("quoted", result["error"]["message"])


class AnswerTests(unittest.TestCase):
    def setUp(self):
        archives._reset_rate_limits()
        self.addCleanup(archives._reset_rate_limits)

    def ask(self, archive_id, query, payload=None):
        """Query with a canned answer; without one, any network look-up fails the test."""
        body = json.dumps(payload).encode()
        return archives.query_open_archive(
            archive_id,
            query,
            allow_online=True,
            _http_get=None if payload is None else lambda url, *_: (200, body, url),
            _resolver=lambda *_: self.fail("reached DNS") if payload is None else PUBLIC,
        )

    def test_error_answers_are_not_empty_results(self):
        # The shapes that the five services sent on 2026-12-25; NARA's is the documented one.
        nothing_found = {
            "loc_chronicling_america": {"results": [], "pagination": {"of": 0, "total": 1}},
            "nara_catalog": {"body": {"hits": {"hits": []}}},
            "wikitree_api": [{"status": 0, "matches": [], "total": 0, "start": 0, "limit": 2}],
            "open_archives_nl": {"query": {"name": "x"}, "response": {"number_found": 0}},
            "wikidata_entities": {"searchinfo": {"search": "x"}, "search": [], "success": 1},
        }
        errors = [
            {"error": {"code": "maxlag", "info": "Waiting"}},
            {"error_code": 21, "error_description": "Missing required name"},
            {"status": 429},
            [{"status": "Invalid appId"}],
            {"results": []},
            {"results": [], "pagination": {"of": 87_987, "total": 3_520}},  # loc.gov under load
            [],
            "maintenance",
        ]
        for archive_id, payload in nothing_found.items():
            with self.subTest(archive_id):
                self.assertEqual(self.ask(archive_id, {"q": "Example"}, payload)["record_count"], 0)
            for error in errors:
                with self.subTest(archive_id, error=error):
                    result = self.ask(archive_id, {"q": "Example"}, error)
                    self.assertIs(result["ok"], False)
                    self.assertEqual(result["error"]["code"], "fetch_failed")
                archives._reset_rate_limits()

    def test_unusable_queries_stop_before_the_network(self):
        for archive_id, query, hint in (
            ("wikidata_entities", {"q": "Example", "birth_year": 1840}, "birth_year"),
            ("wikidata_entities", {"q": "x" * 201}, "200 characters"),
            ("wikidata_entities", {"surname": ["Example"]}, "surname"),
            ("wikidata_entities", {"q": "Example", "surname": "Other"}, "not both"),
            ("wikidata_entities", {"q": "Example", "query": "Other"}, "not both"),
            ("wikitree_api", {"q": "Ann Example"}, "surname"),
        ):
            with self.subTest(query=str(query)[:60]):
                result = self.ask(archive_id, query)
                self.assertEqual(result["error"]["code"], "validation_or_policy_error")
                self.assertIn(hint, result["error"]["message"])

    def test_unused_query_fields_may_be_empty(self):
        for archive_id in ("wikidata_entities", "wikitree_api"):
            result = self.ask(
                archive_id,
                {"q": "", "query": None, "surname": " Example ", "given_name": "", "limit": 5},
                {"search": []} if archive_id == "wikidata_entities" else [{"matches": []}],
            )
            self.assertIs(result["ok"], True)
            self.assertRegex(result["url"], r"=Example(&|$)")

    def test_nara_says_that_it_needs_a_key(self):
        self.assertEqual(self.ask("nara_catalog", {"q": "Example"})["error"]["code"], "api_key_required")

    def test_loc_is_asked_for_the_hits_only(self):
        result = self.ask("loc_chronicling_america", {"q": "Example"}, {"results": [], "pagination": {"of": 0}})
        self.assertIn("at=results%2Cpagination", result["url"])

    def test_records_are_small_and_valid_json(self):
        deep = "end"
        for _ in range(50):
            deep = [deep]
        hits = [
            {"title": "x" * MIB, "date": float("nan"), "url": "\ud800", "location": ["y" * 1000] * 1000},
            {"title": {f"key {i}": i for i in range(1000)}, "date": float("inf"), "url": 7, "location": deep},
        ]
        result = self.ask("loc_chronicling_america", {"q": "Example"}, {"results": hits})
        text = json.dumps(result, ensure_ascii=False, allow_nan=False).encode("utf-8")
        self.assertEqual(result["record_count"], 2)
        self.assertLess(len(text), 20_000)
        self.assertEqual(result["records"][0]["title"], "x" * 500 + "...")
        self.assertEqual(result["records"][1]["url"], 7)

    def test_links_are_built_for_names_and_not_for_long_texts(self):
        # Every link repeats the text: 60,000 letters once gave an answer of 18 million characters.
        for field in ("surname", "given_name", "location"):
            with self.subTest(field), self.assertRaisesRegex(ValueError, f"{field} .* 200 characters"):
                archives.build_archive_search_urls(**{"surname": "Example", field: "\u00e9" * 201})
        self.assertGreater(archives.build_archive_search_urls("\u00e9" * 200)["count"], 0)

    def test_private_profiles_are_counted_but_not_listed(self):
        payload = [{"status": 0, "matches": [{"Id": 1, "index": 0}, {"Id": 2, "Name": "Example-1"}]}]
        result = self.ask("wikitree_api", {"q": "Example"}, payload)
        self.assertEqual([record["wikitree_id"] for record in result["records"]], ["Example-1"])
        self.assertEqual(result["hits_without_data"], 1)
        # Nothing but private profiles is not a search without hits.
        result = self.ask("wikitree_api", {"q": "Example"}, [{"matches": [{"Id": 1}]}])
        self.assertEqual((result["record_count"], result["hits_without_data"]), (0, 1))

    def test_old_private_ranges_are_not_public(self):
        for address, forbidden in (("fec0::1", True), ("192.88.99.1", True), ("2606:4700::1111", False)):
            with self.subTest(address):
                self.assertIs(archives._is_forbidden_ip(address), forbidden)

    def test_user_agent_names_this_version(self):
        self.assertIn(f"open-genealogy-kit/{open_genealogy.__version__} ", archives.USER_AGENT)


if __name__ == "__main__":
    unittest.main()


class CatalogueTests(unittest.TestCase):
    """A wrong word must not look like an answer: "there is no archive for this"."""

    def test_an_unknown_region_is_refused_with_the_known_ones(self):
        for region in ("Germany", "USA", "GB", "Oklahoma", "XX"):
            with self.subTest(region=region):
                with self.assertRaisesRegex(ValueError, "no region '" + region + "', only: .*DE, .*UK, US, .*US-OK"):
                    archives.list_open_archives(region=region)
                with self.assertRaisesRegex(ValueError, "no region"):
                    archives.build_archive_search_urls("Example", region=region)

    def test_an_unknown_category_is_refused_with_the_known_ones(self):
        for category in ("newspaper", "census records"):
            with self.subTest(category=category), self.assertRaisesRegex(ValueError, "no category .*census, .*newspapers"):
                archives.list_open_archives(category=category)

    def test_a_state_gets_the_archives_of_its_country(self):
        def regions(asked):
            return {entry["region"] for entry in archives.list_open_archives(region=asked)["archives"]}

        self.assertEqual(regions("US-OK"), {"GLOBAL", "US", "US-OK"})
        self.assertEqual(regions("us-ny"), {"GLOBAL", "US", "US-NY"})
        self.assertEqual(regions("us-wy"), {"GLOBAL", "US"})  # a state without an archive of its own in the catalogue
        self.assertLessEqual({"GLOBAL", "US", "US-OK", "US-TX"}, regions("US"))
        self.assertEqual(regions("global"), {"GLOBAL"})
