"""Offline CLI contracts using only synthetic trees and ledgers."""

import io
import json
import os
import tempfile
import unittest
from contextlib import chdir, redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from open_genealogy import cli

FIXTURES = Path(__file__).resolve().parent / "fixtures"
TREE = str(FIXTURES / "synthetic_family_551.ged")
OTHER = str(FIXTURES / "synthetic_family_70.ged")
CONTRACT = Path(__file__).resolve().parents[3] / "docs" / "INTERFACE-CONTRACT.md"


class CliWorkflows(unittest.TestCase):
    def setUp(self):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(chdir(folder))
        self.enterContext(patch.dict(os.environ))
        os.environ.pop("OPEN_GENEALOGY_GEDCOM_DIR", None)
        self.enterContext(patch("socket.getaddrinfo", side_effect=AssertionError("unexpected DNS lookup")))
        self.enterContext(patch("socket.socket.connect", side_effect=AssertionError("unexpected network connection")))

    def invoke(self, *args, status=0):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            actual = cli.main(args)
        self.assertEqual(actual, status, err.getvalue())
        if status in (1, 2):
            self.assertEqual(out.getvalue(), "")
            error = json.loads(err.getvalue())
            self.assertIs(error["ok"], False)
            self.assertIsInstance(error["error"], str)
            self.assertTrue(error["error"])
            return error
        self.assertEqual(err.getvalue(), "")
        return out.getvalue()

    def test_json_results_and_argument_errors_for_each_command(self):
        for filename, value in {
            "ledger": {"subject": "Sample", "assertions": []},
            "claim": {"status": "proposed", "basis": "inference", "citations": []},
            "pair": {"candidate_a": {}, "candidate_b": {}},
            "log": [],
            "snapshot": {},
            "delta": {"operations": [{"op": "add_source", "title": "Sample"}]},
        }.items():
            Path(filename).write_text(json.dumps(value), encoding="utf-8")
        cases = {
            "parse": ([TREE], "individuals"),
            "validate": ([TREE], "issues"),
            "trace": ([TREE, "@I1@"], "ancestors"),
            "search": ([TREE, "Alder"], "matches"),
            "diff": ([TREE, OTHER], "conflicts"),
            "date": (["1850"], "start_year"),
            "gps": (["ledger"], "gps_ready"),
            "dna": (["850"], "candidates"),
            "xdna": (["M", "F"], "possible"),
            "cite": (["census", "--fields-json", "{}"], "footnote"),
            "archives list": ([], "archives"),
            "archives urls": (["--surname", "Example"], "urls"),
            "archives query": (["wikitree_api"], "error"),
            "ahnentafel": ([TREE, "@I1@", "--format", "markdown"], "slots"),
            "export-atlas": ([TREE, "-o", "tree.html"], "output_path"),
            "epistemic-check": (["claim"], "valid"),
            "disambiguate-check": (["pair"], "recommended_ruling"),
            "coverage-report": (["log"], "total_entries"),
            "vault-validate": (["."], "notes_checked"),
            "pii-scan": (["ledger"], "finding_count"),
            "delta-apply": (["snapshot", "delta", "--dry-run"], "applied"),
        }
        contract = CONTRACT.read_text(encoding="utf-8")
        for command, (values, key) in cases.items():
            with self.subTest(command=command):
                args = [*command.split(), *values]
                result = json.loads(self.invoke(*args, "--json"))
                self.assertIn(key, result)
                row = next(line for line in contract.splitlines() if line.startswith(f"| `{command}` |"))
                self.assertIn(f"`{key}`", row)
                self.invoke(*args, "--unknown-option", "--json", status=2)

    def test_format_precedence_at_all_parser_levels(self):
        for args in (
            ("--json", "ahnentafel", TREE, "@I1@", "--format", "markdown"),
            ("ahnentafel", TREE, "@I1@", "--format", "markdown", "--json"),
            ("ahnentafel", TREE, "--json", "--format", "markdown", "@I1@"),
        ):
            tracker = json.loads(self.invoke(*args))
            self.assertEqual(tracker["slots"][0]["name"], "Living")
        self.assertIn("# Ahnentafel", self.invoke("ahnentafel", TREE, "@I1@", "--format", "markdown"))
        self.assertIn("Individuals: 6", self.invoke("--format", "text", "validate", TREE))
        self.assertIn("Name: Living", self.invoke("parse", TREE, "--format", "text"))
        self.assertIn("Archives:", self.invoke("archives", "--format", "text", "list"))
        self.assertIn("archives", json.loads(self.invoke("archives", "--json", "list", "--format", "text")))
        self.assertEqual(json.loads(self.invoke("--json", "date", "--", "--json"))["raw"], "--json")

    def test_options_between_the_file_and_required_argument(self):
        for command, second in (("trace", "@I1@"), ("search", "Alder"), ("diff", OTHER)):
            with self.subTest(command=command):
                self.assertEqual(self.invoke(command, TREE, "--json", second), self.invoke(command, TREE, second, "--json"))

    def test_a_literal_filename_cannot_turn_redaction_off(self):
        Path("--no-redact").write_bytes(Path(TREE).read_bytes())
        Path("other.ged").write_bytes(Path(TREE).read_bytes())
        person = json.loads(self.invoke("parse", "--json", "--", "--no-redact"))["individuals"]["@I1@"]
        self.assertEqual(person["name"], "Living")
        answer = self.invoke("trace", "--json", "--", "--no-redact", "@I1@")
        self.assertEqual(json.loads(answer)["root"]["name"], "Living")

    def test_json_errors_before_and_after_the_bad_argument(self):
        for args in (
            ("--json",), ("unknown", "--json"), ("--json", "trace"),
            ("archives", "--json", "unknown"), ("archives", "query", "--json"),
            ("dna", "invalid", "--json"), ("--format=json", "cite"), ("--format", "json", "search"),
        ):
            with self.subTest(args=args):
                self.invoke(*args, status=2)
        for args in (("parse", "missing.ged"), ("trace", TREE, "@I0@"), ("dna", "0"), ("gps", "missing.json")):
            with self.subTest(args=args):
                self.invoke("--json", *args, status=1)

    def test_automatic_file_matches_an_explicit_file_and_stays_redacted(self):
        Path("one.GED").write_bytes(Path(TREE).read_bytes())
        Path("directory.ged").mkdir()
        Path("directory.ged/nested.ged").write_bytes(Path(OTHER).read_bytes())
        for command, values in (
            ("parse", []), ("validate", []), ("trace", ["@I1@"]), ("search", ["Alder"]),
            ("diff", [OTHER]), ("ahnentafel", ["@I1@"]), ("export-atlas", ["-o", "atlas.html"]),
        ):
            with self.subTest(command=command):
                answer = self.invoke(command, *values, "--json")
                self.assertEqual(answer, self.invoke(command, "one.GED", *values, "--json"))
                self.assertNotIn("Clara", answer)
        self.assertNotIn("Clara", Path("atlas.html").read_text(encoding="utf-8"))
        self.invoke("diff", "one.GED", status=1)
        self.invoke("export-atlas", "-o", "one.GED", status=1)
        self.assertEqual(Path("one.GED").read_bytes(), Path(TREE).read_bytes())

    def test_no_match_multiple_matches_and_explicit_file_precedence(self):
        self.assertEqual(self.invoke("parse", status=1)["candidates"], [])
        for name in ("z.ged", "a.ged"):
            Path(name).write_text("not a tree", encoding="utf-8")
        with patch.object(cli, "_load_tree", side_effect=AssertionError("opened an ambiguous file")):
            error = self.invoke("export-atlas", "-o", "unused.html", "--json", status=1)
            self.assertEqual(error["candidates"], ["a.ged", "z.ged"])
            self.assertFalse(Path("unused.html").exists())
        self.assertEqual(len(json.loads(self.invoke("parse", TREE))["individuals"]), 6)

    def test_configured_directory_overrides_current_directory(self):
        Path("current.ged").write_bytes(Path(OTHER).read_bytes())
        Path("trees").mkdir()
        Path("trees/tree.ged").write_bytes(Path(TREE).read_bytes())
        os.environ["OPEN_GENEALOGY_GEDCOM_DIR"] = "trees"
        self.assertEqual(self.invoke("parse"), self.invoke("parse", TREE))
        self.assertEqual(self.invoke("parse", "--gedcom-dir", "."), self.invoke("parse", OTHER))
        self.assertEqual(self.invoke("parse", TREE, "--gedcom-dir", "absent"), self.invoke("parse", TREE))
        self.invoke("parse", "--gedcom-dir", "absent", status=1)
