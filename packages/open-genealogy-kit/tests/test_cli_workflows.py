"""Offline CLI contracts using only synthetic trees and ledgers."""

import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import chdir, redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from open_genealogy import __version__, _installation, cli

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
            "places": {"reference_year": 2026, "individuals": {}, "records": []},
            "log": [],
            "snapshot": {},
            "delta": {"operations": [{"op": "add_source", "title": "Sample"}]},
        }.items():
            Path(filename).write_text(json.dumps(value), encoding="utf-8")
        cases = {
            "demo": (["--output-dir", "demo"], "audit"),
            "doctor": ([], "mcp_startup"),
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
            "land": (["--surname", "Example"], "citation_stub"),
            "archives list": ([], "archives"),
            "archives urls": (["--surname", "Example"], "urls"),
            "archives query": (["wikitree_api"], "error"),
            "ahnentafel": ([TREE, "@I1@", "--format", "markdown"], "slots"),
            "export-atlas": ([TREE, "-o", "tree.html"], "output_path"),
            "export-gedcom": ([TREE, "-o", "exported.ged", "--gedcom-version", "7.0"], "output_path"),
            "export-places-bundle": (["places", "-o", "places-out"], "exported_count"),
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

    def test_dna_json_states_likelihood_caveat_and_shared_cm_v4_date(self):
        result = json.loads(self.invoke("dna", "850", "--json"))
        self.assertEqual(result["dataset_date"], "March 2020")
        self.assertIn("March 2020", result["dataset"])
        self.assertIn("not a posterior probability", result["interpretation"])
        self.assertIn("55,418", result["sample_size_caveat"])
        self.assertIn("likelihood_buckets", result)
        self.assertNotIn("probability_buckets", result)
        for candidate in result["candidates"]:
            self.assertIn("relative_likelihood_pct", candidate)
            self.assertNotIn("probability_pct", candidate)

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
            ("--json",),
            ("unknown", "--json"),
            ("--json", "trace"),
            ("archives", "--json", "unknown"),
            ("archives", "query", "--json"),
            ("dna", "invalid", "--json"),
            ("--format=json", "cite"),
            ("--format", "json", "search"),
        ):
            with self.subTest(args=args):
                self.invoke(*args, status=2)
        for args in (
            ("parse", "missing.ged"),
            ("trace", TREE, "@I0@"),
            ("dna", "0"),
            ("dna", "850", "--segments", "9" * 400),
            ("gps", "missing.json"),
        ):
            with self.subTest(args=args):
                self.invoke("--json", *args, status=1)

    def test_automatic_file_matches_an_explicit_file_and_stays_redacted(self):
        Path("one.GED").write_bytes(Path(TREE).read_bytes())
        Path("directory.ged").mkdir()
        Path("directory.ged/nested.ged").write_bytes(Path(OTHER).read_bytes())
        for command, values in (
            ("parse", []),
            ("validate", []),
            ("audit", []),
            ("trace", ["@I1@"]),
            ("search", ["Alder"]),
            ("diff", [OTHER]),
            ("ahnentafel", ["@I1@"]),
            ("export-atlas", ["-o", "atlas.html"]),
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

    def test_privacy_and_network_options_require_the_whole_word(self):
        Path("tree.ged").write_bytes(Path(TREE).read_bytes())
        self.invoke("parse", "--no", "--json", status=2)
        self.invoke("archives", "query", "wikitree_api", "--on", "--json", status=2)
        self.assertIn("Clara", self.invoke("parse", "--no-redact", "--json"))

    @unittest.skipUnless(os.name == "nt", "Windows network and device paths")
    def test_discovery_refuses_windows_network_paths_before_access(self):
        with (
            patch.object(cli, "_is_link", side_effect=AssertionError("looked at a network path")),
            patch.object(Path, "iterdir", side_effect=AssertionError("listed a network path")),
        ):
            for path in ("//files.invalid/share", r"\\?\UNC\files.invalid\share", r"\??\UNC\files.invalid\share"):
                with self.subTest(path=path):
                    os.environ["OPEN_GENEALOGY_GEDCOM_DIR"] = path
                    self.assertIn("network", self.invoke("audit", "--json", status=1)["error"])
            del os.environ["OPEN_GENEALOGY_GEDCOM_DIR"]
            with patch.object(Path, "absolute", return_value=Path("//files.invalid/share")):
                self.assertIn("network", self.invoke("parse", "--json", status=1)["error"])

    def test_discovery_skips_linked_files_and_refuses_linked_directories(self):
        Path("real").mkdir()
        Path("real/only.ged").write_bytes(Path(TREE).read_bytes())
        try:
            Path("link.ged").symlink_to("real/only.ged")
            Path("alias").symlink_to("real", target_is_directory=True)
        except OSError:
            self.skipTest("symlinks unavailable")
        self.assertEqual(self.invoke("audit", status=1)["candidates"], [])
        self.assertIn("links", self.invoke("audit", "--gedcom-dir", "alias", status=1)["error"])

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
                self.assertEqual(page["issues"], warnings[offset : offset + 2])
                self.assertEqual(
                    page["pagination"],
                    {
                        "severity": "warning",
                        "offset": offset,
                        "limit": 2,
                        "total": len(whole["issues"]),
                        "matched": len(warnings),
                        "returned": len(page["issues"]),
                        "omitted": len(warnings) - len(page["issues"]),
                        "next_offset": offset + 2 if offset + 2 < len(warnings) else None,
                    },
                )
        empty = json.loads(self.invoke("validate", TREE, "--severity", "error", "--strict"))
        self.assertEqual(empty["issues"], [])
        self.assertGreater(empty["summary"]["warnings"], 0)
        self.assertEqual(empty["pagination"]["matched"], 0)
        for option, value in (("--severity", "info"), ("--offset", "-1"), ("--limit", "0"), ("--limit", "1001")):
            with self.subTest(option=option, value=value):
                self.invoke("validate", TREE, option, value, "--json", status=2)

    def test_validate_summary_only_keeps_exit_codes_and_drops_issues(self):
        path = str(FIXTURES / "broken_tree.ged")
        whole = json.loads(self.invoke("validate", path, "--json"))
        brief = json.loads(self.invoke("validate", path, "--summary-only", "--json"))
        self.assertFalse(brief["ok"])
        self.assertEqual(brief, {"ok": whole["ok"], "summary": whole["summary"]})
        self.assertNotIn("issues", brief)
        self.assertNotIn("pagination", brief)
        self.assertEqual(json.loads(self.invoke("validate", path, "--summary-only", "--json", "--strict", status=3)), brief)
        self.assertEqual(
            json.loads(self.invoke("validate", path, "--summary-only", "--severity", "warning", "--limit", "1", "--json")),
            brief,
        )
        good = json.loads(self.invoke("validate", TREE, "--summary-only", "--json", "--strict"))
        self.assertTrue(good["ok"])
        self.assertEqual(good["summary"], json.loads(self.invoke("validate", TREE, "--json"))["summary"])
        text = self.invoke("validate", TREE, "--summary-only", "--format", "text")
        self.assertIn("Individuals: 6", text)
        self.assertIn("Summary:", text)
        self.assertNotIn("Issues:", text)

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
        self.assertEqual(
            report["summary"],
            {
                "individuals": 2001,
                "families": 0,
                "sources": 0,
                "errors": 1,
                "warnings": 2002,
                "brick_walls": 2001,
            },
        )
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

    def test_demo_only_uses_the_bundled_example_and_protects_existing_files(self):
        Path("unrelated.ged").write_text("unreadable", encoding="utf-8")
        os.environ["OPEN_GENEALOGY_GEDCOM_DIR"] = "absent"
        directory = Path("example with spaces/atlas")
        demo = json.loads(self.invoke("demo", "--output-dir", str(directory)))
        self.assertTrue(demo["ok"] and demo["redact_living"])
        self.assertEqual(Path(demo["output_dir"]), directory.absolute())
        sample = Path(demo["sample_path"])
        page = Path(demo["output_path"])
        self.assertEqual(sample, directory.absolute() / "sample.ged")
        self.assertEqual(page, directory.absolute() / "atlas.html")
        self.assertEqual(sample.read_bytes(), Path(TREE).read_bytes())
        self.assertEqual(demo["audit"], json.loads(self.invoke("audit", str(sample))))
        html = page.read_text(encoding="utf-8")
        self.assertEqual(demo["bytes_written"], page.stat().st_size)
        self.assertIn("default-src 'none'", html)
        self.assertIn("Living-Person Redaction: ON", html)
        self.assertIn("Thomas Alder", html)
        for hidden in ("Clara", "Mystery", "Confidential living person note"):
            self.assertNotIn(hidden, html)
        sample.unlink()
        page.write_text("keep this", encoding="utf-8")
        self.invoke("demo", "-o", str(directory), status=1)
        self.assertFalse(sample.exists())
        self.assertEqual(page.read_text(encoding="utf-8"), "keep this")
        self.invoke("demo", "--no-redact", "--json", status=2)

    def test_demo_default_directories_are_fresh_and_reported(self):
        first, second = (json.loads(self.invoke("demo", "--json")) for _ in range(2))
        self.assertNotEqual(first["output_dir"], second["output_dir"])
        for demo in (first, second):
            self.assertEqual(Path(demo["output_dir"]).parent, Path.cwd())
            self.assertTrue(Path(demo["output_path"]).is_file())

    def test_doctor_kit_only_checks_all_data_without_starting_any_process(self):
        versions = {"open-genealogy-kit": __version__, "open-genealogy-mcp": None}
        with (
            patch.object(_installation, "_installed_version", side_effect=versions.get),
            patch.object(subprocess, "run", side_effect=AssertionError("MCP absent")),
        ):
            doctor = json.loads(self.invoke("doctor"))
        self.assertTrue(doctor["ok"])
        self.assertTrue(doctor["python"]["supported"])
        self.assertEqual(doctor["packages"], versions)
        self.assertEqual(doctor["mcp_startup"], "not_installed")
        self.assertEqual(doctor["data"]["sample.ged"], 6)
        for name in ("open_archives.json", "shared_cm_v4.json"):
            self.assertGreater(doctor["data"][name], 0)
        self.assertEqual(list(Path.cwd().iterdir()), [])

    def test_doctor_detects_bad_data_and_mismatched_installation(self):
        Path("data").mkdir()
        Path("data/open_archives.json").write_text('{"archives":[]}', encoding="utf-8")
        Path("data/shared_cm_v4.json").write_text("invalid", encoding="utf-8")
        with (
            patch.object(_installation, "_installed_version", return_value=None),
            patch.object(_installation.resources, "files", return_value=Path.cwd()),
        ):
            doctor = self.invoke("doctor", "--json", status=1)
            self.assertIn("open-genealogy-kit", doctor["error"])
            self.assertEqual(doctor["data"], {"sample.ged": None, "open_archives.json": None, "shared_cm_v4.json": None})
            self.invoke("demo", status=1)
            Path("data/sample.ged").write_text("0 HEAD\n0 TRLR\n", encoding="utf-8")
            self.assertIn("sample.ged", self.invoke("doctor", status=1)["error"])
            self.invoke("demo", status=1)

    def test_doctor_requires_a_real_offline_mcp_handshake_with_a_timeout(self):
        self.enterContext(patch.object(_installation, "_installed_version", return_value=__version__))
        server = {"name": "open-genealogy-mcp", "version": __version__}
        reply = {"jsonrpc": "2.0", "id": 1, "result": {"protocolVersion": "2025-11-25", "serverInfo": server}}
        with patch.object(subprocess, "run", return_value=subprocess.CompletedProcess([], 0, json.dumps(reply))) as run:
            self.assertEqual(json.loads(self.invoke("doctor"))["mcp_startup"], "ok")
            self.assertEqual(run.call_args.args[0], [sys.executable, "-P", "-m", "open_genealogy_mcp.server"])
            kwargs = run.call_args.kwargs
            self.assertTrue(kwargs["check"])
            self.assertEqual(kwargs["timeout"], 10)
            self.assertEqual(json.loads(kwargs["input"])["method"], "initialize")
        for failure in (
            subprocess.TimeoutExpired("probe", 10),
            subprocess.CalledProcessError(1, "probe"),
            subprocess.CompletedProcess([], 0, "invalid"),
            subprocess.CompletedProcess([], 0, json.dumps(reply | {"id": 2})),
        ):
            with self.subTest(failure=failure), patch.object(subprocess, "run", side_effect=[failure]):
                self.assertEqual(self.invoke("doctor", "--json", status=1)["mcp_startup"], "failed")
