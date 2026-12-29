"""Command contracts for local, synthetic workspaces."""

import io
import json
import os
import sqlite3
import tempfile
import unittest
from contextlib import closing, redirect_stderr, redirect_stdout
from pathlib import Path

from open_genealogy.cli import main

FIXTURES = Path(__file__).parent / "fixtures"
TREE = str(FIXTURES / "synthetic_familysearch_551.ged")


class WorkspaceCLITests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.db = str(Path(temp.name).resolve() / "workspace.sqlite")

    def cli(self, *args, expected=0):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            try:
                status = main(args)
            except SystemExit as exc:
                status = exc.code
        self.assertEqual(status, expected, err.getvalue())
        if expected:
            self.assertEqual(out.getvalue(), "")
            return json.loads(err.getvalue()) if expected == 1 else err.getvalue()
        self.assertEqual(err.getvalue(), "")
        return json.loads(out.getvalue())

    def test_all_six_commands_and_json_positions(self):
        init = self.cli("--json", "workspace", "init", self.db)
        self.assertIn("unredacted", init["privacy_notice"].lower())
        self.assertEqual("windows_acl_note" in init, os.name == "nt")
        batch = self.cli(
            "workspace",
            "--json",
            "import",
            self.db,
            TREE,
            "--platform",
            "familysearch",
            "--reviewer",
            "Import researcher",
        )
        self.assertEqual(batch["batch_id"], "B000001")
        self.assertEqual(batch["event_id"], "EV000001")
        self.assertEqual(self.cli("workspace", "summary", self.db, "--json")["counts"]["individuals"], 2)
        result = self.cli("workspace", "entities", self.db, "--kind", "indi", "--limit", "1", "--offset", "1")
        self.assertEqual(len(result["entities"]), 1)
        self.assertEqual(result["entities"][0]["urn"], f"urn:ogk:{init['workspace_id']}:E000002")
        undo = self.cli("workspace", "undo-import", self.db, batch["batch_id"], "--reviewer", "Review researcher")
        self.assertEqual(undo["event_id"], "EV000002")
        self.assertEqual(self.cli("workspace", "entities", self.db)["entities"], [])
        audit = self.cli("workspace", "audit", self.db, "--limit", "1", "--offset", "1")
        self.assertEqual(audit["event_count"], 2)
        self.assertEqual(audit["events"][0]["action"], "undo_event")
        self.assertEqual(audit["events"][0]["undo_of_event_id"], batch["event_id"])
        with closing(sqlite3.connect(self.db)) as db:
            self.assertEqual(
                db.execute("SELECT approved_by FROM audit_events ORDER BY seq").fetchall(),
                [("Import researcher",), ("Review researcher",)],
            )

    def test_conflict_is_structured_stderr_with_exact_later_event_id(self):
        self.cli("workspace", "init", self.db)
        first = self.cli("workspace", "import", self.db, TREE)
        second = self.cli("workspace", "import", self.db, TREE)
        refusal = self.cli("workspace", "undo-import", self.db, first["batch_id"], "--reviewer", "Test", expected=1)
        self.assertEqual(refusal, {"ok": False, "error": "undo_conflict", "blocking_event_ids": [second["event_id"]]})
        self.assertEqual(self.cli("workspace", "audit", self.db)["event_count"], 2)

    def test_rejects_abbreviations_and_missing_reviewer(self):
        for args in (
            ("import", self.db, TREE, "--plat", "ancestry"),
            ("undo-import", self.db, "B000001", "--rev", "Reviewer"),
            ("undo-import", self.db, "B000001"),
            ("entities", self.db, "--lim", "1"),
            ("audit", self.db, "--off", "0"),
            ("init", self.db, "--js"),
            ("--js", "summary", self.db),
        ):
            with self.subTest(args=args):
                self.cli("workspace", *args, expected=2)
        self.assertFalse(Path(self.db).exists())

    def test_failed_open_invalid_paging_and_damaged_chain_return_errors(self):
        self.cli("workspace", "summary", self.db, expected=1)
        self.assertFalse(Path(self.db).exists())
        self.cli("workspace", "init", self.db)
        self.cli("workspace", "init", self.db, expected=1)
        self.cli("workspace", "entities", self.db, "--limit", "0", expected=1)
        self.cli("workspace", "audit", self.db, "--offset", "-1", expected=1)
        self.cli("workspace", "import", self.db, TREE)
        with closing(sqlite3.connect(self.db, isolation_level=None)) as db:
            db.execute("DROP TRIGGER audit_no_update")
            db.execute("UPDATE audit_events SET actor_kind='agent'")
        self.assertEqual(self.cli("workspace", "audit", self.db, expected=1)["error"], "invalid_audit_chain")

    def test_default_cli_outputs_exclude_private_text(self):
        self.cli("workspace", "init", self.db)
        batch = self.cli("workspace", "import", self.db, str(FIXTURES / "synthetic_ancestry_551.ged"))
        reports = [self.cli("workspace", command, self.db) for command in ("summary", "entities", "audit")]
        for value in ("Delta", "Invented", "private note", "1,9999", "Synthetic page", "synthetic_ancestry"):
            self.assertNotIn(value, json.dumps([batch, *reports]))
        self.assertEqual(reports[1]["entities"][1]["name"], "Living")
