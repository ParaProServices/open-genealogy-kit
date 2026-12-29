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
            "audit": ([TREE], "brick_walls"),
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
            ("parse", []), ("validate", []), ("audit", []), ("trace", ["@I1@"]), ("search", ["Alder"]),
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

    def test_validate_filters_before_paging_and_strict_checks_the_whole_tree(self):
        path = str(FIXTURES / "broken_tree.ged")
        whole = json.loads(self.invoke("validate", path, "--limit", "1000"))
        warnings = [issue for issue in whole["issues"] if issue["severity"] == "warning"]
        self.assertGreater(len(warnings), 4)
        self.assertGreater(whole["summary"]["errors"], 0)
        for offset in (0, 2, len(warnings) - 1, len(warnings), 999):
            with self.subTest(offset=offset):
                args = ["validate", path, "--severity", "warning", "--offset", str(offset), "--limit", "2", "--json"]
                page = json.loads(self.invoke(*args, "--strict", status=3))
                self.assertEqual(page, json.loads(self.invoke(*args)))
                self.assertFalse(page["ok"])
                self.assertEqual(page["summary"], whole["summary"])
                self.assertEqual(page["issues"], warnings[offset:offset + 2])
                self.assertEqual(page["pagination"], {
                    "severity": "warning", "offset": offset, "limit": 2,
                    "total": len(whole["issues"]), "matched": len(warnings),
                    "returned": len(page["issues"]), "omitted": len(warnings) - len(page["issues"]),
                    "next_offset": offset + 2 if offset + 2 < len(warnings) else None,
                })
        empty = json.loads(self.invoke("validate", TREE, "--severity", "error", "--strict"))
        self.assertEqual(empty["issues"], [])
        self.assertGreater(empty["summary"]["warnings"], 0)
        self.assertEqual(empty["pagination"]["matched"], 0)
        for option, value in (("--severity", "info"), ("--offset", "-1"), ("--limit", "0"), ("--limit", "1001")):
            with self.subTest(option=option, value=value):
                self.invoke("validate", TREE, option, value, "--json", status=2)

    def test_audit_counts_the_whole_tree_and_bounds_even_a_single_large_finding(self):
        rows = (f"0 @I{i}@ INDI\n1 NAME Test /Duplicate/\n1 BIRT\n2 DATE 1840\n1 DEAT Y\n" for i in range(2000))
        tree = "0 HEAD\n1 GEDC\n2 VERS 7.0\n" + "".join(rows)
        tree += "0 @L@ INDI\n1 NAME Hidden /Example/\n1 BIRT\n2 DATE 2016\n1 FAMC @F0@\n0 TRLR\n"
        Path("-sample tree.ged").write_text(tree, encoding="utf-8")
        output = self.invoke("audit", "--json", "--strict", status=3)
        self.assertLess(len(output.encode()), 3000)
        for private in ("Hidden", "2016", "@F0@"):
            self.assertNotIn(private, output)
        report = json.loads(output)
        self.assertEqual(report["summary"], {
            "individuals": 2001, "families": 0, "sources": 0, "errors": 1, "warnings": 2002, "brick_walls": 2001,
        })
        self.assertEqual(report["issues"][0]["code"], "broken_famc_xref")  # error after 2,000 warnings
        duplicate = report["issues"][1]
        self.assertEqual(duplicate["code"], "duplicate_candidate")
        self.assertTrue(duplicate["message_truncated"])
        self.assertLessEqual(len(duplicate["message"]), 200)
        self.assertEqual((len(report["issues"]), report["issues_omitted"]), (5, 1998))
        self.assertEqual((len(report["brick_walls"]), report["brick_walls_omitted"]), (5, 1996))
        self.assertEqual([argv[1] for argv in report["next_commands"]], ["validate", "ahnentafel"])
        for program, *args in report["next_commands"]:
            self.assertEqual(program, "open-genealogy")
            self.assertNotIn("--no-redact", args)
            json.loads(self.invoke(*args))
        page = json.loads(self.invoke("validate", "--json"))
        self.assertEqual(len(page["issues"]), 25)
        self.assertEqual(page["pagination"]["total"], 2003)

    def test_audit_prioritizes_cycles_and_distinguishes_one_missing_parent(self):
        answer = json.loads(self.invoke("audit", str(FIXTURES / "broken_tree.ged")))
        self.assertFalse(answer["ok"])
        self.assertEqual(answer["issues"][0]["code"], "ancestry_cycle")
        self.assertEqual(answer["brick_walls"][0], {"xref": "@I1@", "missing_parents": ["father"]})
        self.assertEqual(answer["brick_walls"][1], {"xref": "@I2@", "missing_parents": ["mother"]})
        self.assertEqual(answer["summary"]["brick_walls"], 6)
        good = json.loads(self.invoke("audit", TREE, "--strict"))
        self.assertTrue(good["ok"])
        self.assertEqual(good["issues_omitted"], 0)
        self.assertEqual(good["brick_walls_omitted"], 0)

    def test_reports_preserve_parser_warning_counts_when_the_list_is_capped(self):
        Path("cut.ged").write_text("0 HEAD\n" + "invalid\n" * 250 + "0 TRLR\n", encoding="utf-8")
        for command in ("audit", "validate"):
            with self.subTest(command=command):
                result = json.loads(self.invoke(command, "--json", "--strict", status=3))
                self.assertEqual(result["parser_warning_count"], 250)
                self.assertEqual(result["summary"]["errors"], 1)
