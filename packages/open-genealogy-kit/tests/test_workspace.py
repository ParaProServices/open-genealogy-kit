"""Schema, custody of synthetic evidence, append-only history and batch compensation."""

import json
import os
import sqlite3
import stat
import tempfile
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from open_genealogy import workspace as ws
from open_genealogy.ingest import import_gedcom

FIXTURES = Path(__file__).parent / "fixtures"
TREE = FIXTURES / "synthetic_familysearch_551.ged"
LATER = FIXTURES / "synthetic_familysearch_70.ged"


class WorkspaceTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.db = self.root / "private" / "research 100% #1.sqlite"
        self.created = ws.init_workspace(self.db)

    def rows(self, sql, args=()):
        with ws._connect(self.db) as db:
            return [dict(row) for row in db.execute(sql, args)]

    def edit(self, entity, name):
        # Exercise the same transaction and audit contract that an approved edit will use.
        with ws._connect(self.db, write=True) as db:
            before = db.execute("SELECT canonical_json FROM entities WHERE entity_id=?", (entity,)).fetchone()[0]
            value = json.loads(before)
            previous = value["name"]
            value["name"] = name
            event = ws._append_event(
                db,
                action="apply_proposal",
                reviewer="Example reviewer",
                entity_ids=[entity],
                delta={"op": "update_entity", "entity_id": entity, "name": name},
                inverse_delta={"op": "update_entity", "entity_id": entity, "name": previous},
            )
            db.execute(
                "UPDATE entities SET canonical_json=?, updated_rev=? WHERE entity_id=?",
                (json.dumps(value), event["current_revision"], entity),
            )
        return event["event_id"]

    def test_explicit_init_private_notice_schema_and_foreign_keys(self):
        self.assertIn("living people", self.created["privacy_notice"])
        self.assertIn("unredacted", self.created["privacy_notice"].lower())
        self.assertEqual(uuid.UUID(self.created["workspace_id"]).version, 4)
        if os.name == "nt":
            self.assertIn("NTFS", self.created["windows_acl_note"])
            self.assertIn("BitLocker", self.created["windows_acl_note"])
        else:
            self.assertNotIn("windows_acl_note", self.created)
            self.assertEqual(stat.S_IMODE(self.db.stat().st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(self.db.parent.stat().st_mode), 0o700)
        with ws._connect(self.db, write=True) as db:
            self.assertEqual(db.execute("PRAGMA journal_mode").fetchone()[0], "wal")
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 1)
            self.assertEqual(db.execute("PRAGMA foreign_keys").fetchone()[0], 1)
            tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            self.assertTrue(
                {
                    "assertions",
                    "citations",
                    "gps_evaluations",
                    "search_coverage",
                    "relationships",
                    "duplicate_resolutions",
                    "proposals",
                    "import_records",
                    "entity_external_ids",
                }
                <= tables
            )
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute(
                    "INSERT INTO assertions(assertion_id,entity_id,claim_type,value_json) VALUES ('A','E','x','{}')"
                )
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute(
                    "INSERT INTO proposals(proposal_id,created_at_utc,base_revision,state,delta_json) "
                    "VALUES ('P','now','rev','invalid','{}')"
                )
        with ws._connect(self.db) as db:
            self.assertEqual(db.execute("PRAGMA query_only").fetchone()[0], 1)
            db.execute("PRAGMA query_only=OFF")
            with self.assertRaises(sqlite3.OperationalError):
                db.execute("DELETE FROM workspace_meta")  # the connection itself is read-only
        self.assertEqual(ws.verify_audit_chain(self.db)["event_count"], 0)

    def test_no_implicit_creation_no_overwrite_no_gedcom_as_workspace(self):
        absent = self.root / "absent.sqlite"
        with self.assertRaises(ValueError):
            ws.workspace_summary(absent)
        with self.assertRaises(ValueError):
            import_gedcom(absent, TREE)
        self.assertFalse(absent.exists())
        before = self.db.read_bytes()
        with self.assertRaises(FileExistsError):
            ws.init_workspace(self.db)
        with self.assertRaises(ValueError):
            import_gedcom(self.db, self.db)
        self.assertEqual(self.db.read_bytes(), before)
        source = self.root / "source.GED"
        source.write_bytes(TREE.read_bytes())
        for fn in (ws.init_workspace, ws.workspace_summary):
            with self.assertRaises(ValueError):
                fn(source)
        self.assertEqual(source.read_bytes(), TREE.read_bytes())

    def test_failed_creation_can_be_retried_and_never_uses_existing_sidecars(self):
        path = self.root / "new.sqlite"
        with patch.object(ws, "_SCHEMA", "CREATE TABLE partial(x); bad syntax;"):
            with self.assertRaises(sqlite3.OperationalError):
                ws.init_workspace(path)
        self.assertFalse(path.exists())
        self.assertTrue(ws.init_workspace(path)["ok"])
        other = self.root / "other.sqlite"
        sidecar = Path(str(other) + "-wal")
        sidecar.write_bytes(b"unrelated content")
        with self.assertRaises(FileExistsError):
            ws.init_workspace(other)
        self.assertEqual(sidecar.read_bytes(), b"unrelated content")
        self.assertFalse(other.exists())
        with self.assertRaisesRegex(ValueError, "regular"):
            ws.workspace_summary(self.root)

    def test_symlinked_databases_and_sidecars_are_refused_while_linked_parent_dir_succeeds(self):
        link = self.root / "alternate.sqlite"
        try:
            link.symlink_to(self.db)
        except OSError:
            self.skipTest("symlink creation is unavailable")
        for fn in (ws.init_workspace, ws.workspace_summary, lambda p: import_gedcom(p, TREE)):
            with self.assertRaisesRegex(ValueError, "Symlink"):
                fn(link)
        # Existing linked ancestor/parent directories (e.g. macOS /tmp -> /private/tmp, /var -> /private/var) succeed.
        parent = self.root / "alternate"
        parent.symlink_to(self.db.parent, target_is_directory=True)
        self.assertTrue(ws.workspace_summary(parent / self.db.name)["ok"])
        created = ws.init_workspace(parent / "via_parent.sqlite")
        self.assertTrue(created["ok"])
        via_parent = self.db.parent / "via_parent.sqlite"
        self.assertTrue(via_parent.is_file())
        target = self.root / "unrelated"
        target.write_bytes(b"unrelated")
        Path(str(via_parent) + "-wal").symlink_to(target)
        with self.assertRaisesRegex(ValueError, "Symlink"):
            import_gedcom(via_parent, TREE)
        self.assertEqual(target.read_bytes(), b"unrelated")

    @unittest.skipUnless(os.name == "nt", "junctions exist on Windows only")
    def test_windows_workspace_rejects_leaf_junction_and_resolves_parent_junction(self):
        import _winapi

        junction = self.root / "junction"
        _winapi.CreateJunction(str(self.db.parent), str(junction))
        self.addCleanup(os.rmdir, junction)
        self.assertTrue(ws.workspace_summary(junction / self.db.name)["ok"])
        with self.assertRaisesRegex(ValueError, "junction"):
            ws.workspace_summary(junction)
        with self.assertRaisesRegex(ValueError, "junction"):
            ws.init_workspace(junction)

    def test_unrecognized_schema_does_not_migrate_on_open(self):
        with closing(sqlite3.connect(self.db, isolation_level=None)) as db:
            db.execute("PRAGMA user_version=2")
        with self.assertRaisesRegex(ValueError, "Unsupported"):
            import_gedcom(self.db, TREE)
        with closing(sqlite3.connect(self.db)) as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 2)
            self.assertEqual(db.execute("SELECT count(*) FROM import_batches").fetchone()[0], 0)

    def test_stored_data_is_unredacted_but_public_views_withhold_private_fields(self):
        path = self.root / "SecretFilename.ged"
        path.write_text(
            "0 HEAD\n1 GEDC\n2 VERS 7.0\n"
            "0 @SecretXref@ INDI\n1 NAME Private /Livingone/\n1 _CUSTOM SecretNote\n"
            "0 @P@ INDI\n1 NAME Secret /Restricted/\n1 DEAT Y\n1 RESN privacy\n"
            "0 @Q@ INDI\n1 NAME Reserved /Name/\n2 RESN confidential\n1 DEAT Y\n"
            "0 @R@ INDI\n1 NAME Fictional /Historical/\n1 DEAT Y\n0 TRLR\n",
            encoding="utf-8",
        )
        result = import_gedcom(self.db, path, reviewer="SecretReviewer")
        raw = self.rows("SELECT raw_node_json FROM import_records WHERE original_xref='@SecretXref@'")[0]
        self.assertIn("SecretNote", raw["raw_node_json"])
        self.assertIn(
            "Livingone", self.rows("SELECT canonical_json FROM entities WHERE entity_id='E000001'")[0]["canonical_json"]
        )
        summary = ws.workspace_summary(self.db)
        self.assertEqual(summary["counts"]["redacted_living"], 3)
        entities = ws.workspace_entities(self.db)
        self.assertEqual(
            [r["name"] for r in entities["entities"]], ["Living", "Private", "Private", "Fictional Historical"]
        )
        public = json.dumps([result, summary, entities, ws.workspace_audit(self.db)])
        for token in ("Secret", "Livingone", "Restricted", "Reserved", "canonical_json", "raw_node_json"):
            self.assertNotIn(token, public)

    def test_triggers_block_update_delete_and_replace_from_an_independent_connection(self):
        import_gedcom(self.db, TREE)
        before = self.rows("SELECT * FROM audit_events")
        with closing(sqlite3.connect(self.db, isolation_level=None)) as db:
            for sql in (
                "UPDATE audit_events SET actor_id='someone'",
                "DELETE FROM audit_events",
                "INSERT OR REPLACE INTO audit_events SELECT * FROM audit_events",
            ):
                with self.subTest(sql=sql), self.assertRaisesRegex(sqlite3.IntegrityError, "append-only"):
                    db.execute(sql)
        self.assertEqual(self.rows("SELECT * FROM audit_events"), before)
        self.assertTrue(ws.verify_audit_chain(self.db)["ok"])

    def test_living_reimport_withholds_older_name_until_that_batch_is_undone(self):
        import_gedcom(self.db, TREE)
        later = self.root / "updated.ged"
        later.write_text(
            "0 HEAD\n1 SOUR FamilySearch\n1 GEDC\n2 VERS 7.0\n0 @P@ INDI\n"
            "1 EXID ZZZZ-ZZ1\n2 TYPE https://familysearch.org/ark:/61903/4:1:*\n"
            "1 NAME Revised /Example/\n1 BIRT\n2 DATE 2004\n0 TRLR\n",
            encoding="utf-8",
        )
        result = import_gedcom(self.db, later)
        self.assertEqual(result["counts"]["linked_entities"], 1)
        self.assertEqual(ws.workspace_entities(self.db)["entities"][0]["name"], "Living")
        self.assertEqual(ws.workspace_summary(self.db)["counts"]["redacted_living"], 1)
        ws.undo_import_batch(self.db, result["batch_id"], reviewer="Test")
        self.assertEqual(ws.workspace_entities(self.db)["entities"][0]["name"], "Rune Example")

    def test_verification_detects_rewritten_contents_and_refuses_further_writes(self):
        batch = import_gedcom(self.db, TREE)
        import_gedcom(self.db, LATER)
        with closing(sqlite3.connect(self.db, isolation_level=None)) as db:
            db.execute("DROP TRIGGER audit_no_update")
            db.execute("UPDATE audit_events SET entity_ids_json='[]' WHERE seq=2")
        self.assertEqual(ws.verify_audit_chain(self.db), {"ok": False, "error": "invalid_audit_chain", "failed_seq": 2})
        with self.assertRaisesRegex(ValueError, "verification failed"):
            ws.undo_import_batch(self.db, batch["batch_id"], reviewer="Reviewer")
        with self.assertRaisesRegex(ValueError, "verification failed"):
            import_gedcom(self.db, TREE)
        self.assertEqual(ws.workspace_summary(self.db)["counts"]["import_batches"], 2)

    def test_verification_also_checks_for_truncated_tail(self):
        import_gedcom(self.db, TREE)
        with closing(sqlite3.connect(self.db, isolation_level=None)) as db:
            db.execute("PRAGMA foreign_keys=OFF")
            db.execute("DROP TRIGGER audit_no_delete")
            db.execute("DELETE FROM audit_events")
        self.assertFalse(ws.verify_audit_chain(self.db)["ok"])

    def test_failed_audit_insert_rolls_back_provenance_entities_facts_and_ids(self):
        before = ws.workspace_summary(self.db)
        with patch.object(ws, "_append_event", side_effect=RuntimeError("synthetic failure")):
            with self.assertRaisesRegex(RuntimeError, "synthetic failure"):
                import_gedcom(self.db, TREE)
        self.assertEqual(ws.workspace_summary(self.db), before)
        self.assertEqual(self.rows("SELECT * FROM id_counters"), [])
        self.assertEqual(import_gedcom(self.db, TREE)["batch_id"], "B000001")

    def test_failed_deactivation_rolls_back_undo_event_revision_and_entire_batch(self):
        batch = import_gedcom(self.db, TREE)
        before = ws.workspace_summary(self.db)
        with closing(sqlite3.connect(self.db, isolation_level=None)) as db:
            db.execute("""CREATE TRIGGER simulated_failure BEFORE UPDATE ON entities
                          BEGIN SELECT RAISE(ABORT, 'synthetic failure'); END""")
        with self.assertRaisesRegex(sqlite3.IntegrityError, "synthetic failure"):
            ws.undo_import_batch(self.db, batch["batch_id"], reviewer="Test")
        self.assertEqual(ws.workspace_summary(self.db), before)
        self.assertEqual(ws.verify_audit_chain(self.db)["event_count"], 1)

    def test_undo_refuses_an_import_pointing_at_the_wrong_audit_event(self):
        first = import_gedcom(self.db, TREE)
        with closing(sqlite3.connect(self.db, isolation_level=None)) as db:
            db.execute("PRAGMA foreign_keys=OFF")
            db.execute("UPDATE import_batches SET batch_id='wrong'")
        with self.assertRaisesRegex(ValueError, "provenance"):
            ws.undo_import_batch(self.db, "wrong", reviewer="Test")
        self.assertEqual(ws.verify_audit_chain(self.db)["head_sha256"], first["event_sha256"])

    def test_whole_batch_undo_deactivates_data_and_preserves_the_original_event(self):
        source = TREE.read_bytes()
        batch = import_gedcom(self.db, TREE)
        original = self.rows("SELECT * FROM audit_events")[0]
        records = self.rows("SELECT raw_node_json FROM import_records ORDER BY record_id")
        self.assertEqual((batch["batch_id"], original["event_id"]), ("B000001", "EV000001"))
        undo = ws.undo_import_batch(self.db, batch["batch_id"], reviewer="Synthetic reviewer")
        self.assertTrue(undo["ok"])
        self.assertEqual(undo["deactivated_entities"], 3)
        events = self.rows("SELECT * FROM audit_events ORDER BY seq")
        self.assertEqual(events[0], original)
        self.assertEqual(events[0]["action"], "import_batch")
        self.assertEqual(events[1]["action"], "undo_event")
        self.assertEqual(events[1]["approved_by"], "Synthetic reviewer")
        self.assertEqual(events[1]["undo_of_event_id"], batch["event_id"])
        self.assertEqual(events[1]["prev_event_sha256"], original["event_sha256"])
        self.assertEqual(events[1]["delta_json"], original["inverse_delta_json"])
        self.assertEqual(events[1]["base_revision"], original["new_revision"])
        self.assertEqual(
            ws.verify_audit_chain(self.db), {"ok": True, "event_count": 2, "head_sha256": events[1]["event_sha256"]}
        )
        self.assertEqual(TREE.read_bytes(), source)
        self.assertEqual(self.rows("SELECT raw_node_json FROM import_records ORDER BY record_id"), records)
        for table in (
            "entities",
            "import_batches",
            "import_records",
            "entity_external_ids",
            "relationships",
            "assertions",
        ):
            with self.subTest(table=table):
                rows = self.rows(f"SELECT active FROM {table}")
                self.assertTrue(rows)
                self.assertTrue(all(not r["active"] for r in rows))
        self.assertEqual(self.rows("PRAGMA foreign_key_check"), [])
        self.assertEqual(ws.workspace_entities(self.db)["entities"], [])
        self.assertEqual(
            ws.undo_import_batch(self.db, batch["batch_id"], reviewer="Again")["error"], "batch_already_undone"
        )
        self.assertEqual(ws.verify_audit_chain(self.db)["event_count"], 2)
        self.assertEqual(import_gedcom(self.db, TREE)["counts"]["linked_entities"], 0)
        self.assertEqual(ws.workspace_entities(self.db)["entities"][0]["entity_id"], "E000003")

    def test_undo_after_later_person_edits_names_only_exact_blocking_events_and_changes_nothing(self):
        batch = import_gedcom(self.db, TREE)
        first_edit = self.edit("E000001", "Changed Example")
        # A different export with a possible namesake creates no new assertion on E000001.
        unrelated = import_gedcom(self.db, FIXTURES / "synthetic_ancestry_551.ged")
        self.edit("E000003", "Other edit")
        last_edit = self.edit("E000001", "Edited again")
        before = ws.workspace_summary(self.db)
        result = ws.undo_import_batch(self.db, batch["batch_id"], reviewer="Test")
        self.assertEqual(result, {"ok": False, "error": "undo_conflict", "blocking_event_ids": [first_edit, last_edit]})
        self.assertNotIn(unrelated["event_id"], result["blocking_event_ids"])
        self.assertEqual(ws.workspace_summary(self.db), before)
        self.assertEqual(ws.workspace_entities(self.db)["entities"][0]["name"], "Edited again")
        self.assertEqual(ws.verify_audit_chain(self.db)["event_count"], 5)

    def test_even_a_person_only_linked_by_a_batch_blocks_its_undo_after_edit(self):
        first = import_gedcom(self.db, TREE)
        later = import_gedcom(self.db, LATER)
        edit = self.edit("E000001", "Edited linked person")
        result = ws.undo_import_batch(self.db, later["batch_id"], reviewer="Test")
        self.assertEqual(result["error"], "undo_conflict")
        self.assertEqual(result["blocking_event_ids"], [edit])
        result = ws.undo_import_batch(self.db, first["batch_id"], reviewer="Test")
        self.assertEqual(result["blocking_event_ids"], [later["event_id"], edit])
        self.assertEqual(ws.workspace_summary(self.db)["counts"]["import_batches"], 2)

    def test_undo_linked_import_keeps_older_entity_and_unblocks_first_batch(self):
        first = import_gedcom(self.db, TREE)
        before = ws.workspace_entities(self.db)
        later = import_gedcom(self.db, LATER)
        refusal = ws.undo_import_batch(self.db, first["batch_id"], reviewer="Test")
        self.assertEqual(refusal["blocking_event_ids"], [later["event_id"]])
        self.assertTrue(ws.undo_import_batch(self.db, later["batch_id"], reviewer="Test")["ok"])
        self.assertEqual(ws.workspace_entities(self.db), before)
        self.assertEqual(self.rows("SELECT active FROM citations"), [{"active": 0}])
        self.assertEqual(
            self.rows("SELECT DISTINCT origin_batch_id FROM assertions WHERE active=1"),
            [{"origin_batch_id": first["batch_id"]}],
        )
        self.assertTrue(ws.undo_import_batch(self.db, first["batch_id"], reviewer="Test")["ok"])
        self.assertEqual(ws.verify_audit_chain(self.db)["event_count"], 4)

    def test_undo_one_batch_retires_pending_suggestions_but_leaves_other_people_active(self):
        older = import_gedcom(self.db, TREE)
        import_gedcom(self.db, FIXTURES / "synthetic_ancestry_551.ged")
        self.assertEqual(ws.workspace_summary(self.db)["counts"]["pending_duplicates"], 1)
        self.assertTrue(ws.undo_import_batch(self.db, older["batch_id"], reviewer="Test")["ok"])
        counts = ws.workspace_summary(self.db)["counts"]
        self.assertEqual((counts["pending_duplicates"], counts["individuals"]), (0, 2))
        self.assertEqual(self.rows("SELECT active FROM duplicate_resolutions"), [{"active": 0}])

    def test_blank_reviewer_and_unknown_batch_leave_no_changes(self):
        batch = import_gedcom(self.db, TREE)
        with self.assertRaises(ValueError):
            ws.undo_import_batch(self.db, batch["batch_id"], reviewer="  ")
        self.assertEqual(ws.undo_import_batch(self.db, "B000000", reviewer="Test")["error"], "batch_not_found")
        self.assertEqual(ws.verify_audit_chain(self.db)["event_count"], 1)
        self.assertEqual(ws.workspace_summary(self.db)["counts"]["individuals"], 2)

    def test_concurrent_imports_serialize_identity_matching_ids_and_hashes(self):
        with ThreadPoolExecutor(max_workers=2) as workers:
            batches = list(workers.map(lambda _: import_gedcom(self.db, TREE), range(2)))
        self.assertEqual(sorted(b["event_id"] for b in batches), ["EV000001", "EV000002"])
        self.assertEqual(sorted(b["counts"]["linked_entities"] for b in batches), [0, 2])
        self.assertEqual(ws.workspace_summary(self.db)["counts"]["individuals"], 2)
        self.assertTrue(ws.verify_audit_chain(self.db)["ok"])
        self.assertEqual(self.rows("PRAGMA foreign_key_check"), [])

    def test_resolved_network_share_parent_is_rejected_on_windows(self):
        with (
            patch.object(ws, "_WINDOWS", True),
            patch.object(Path, "resolve", return_value=Path(r"\\server\share\private")),
            self.assertRaisesRegex(ValueError, "network|device"),
        ):
            ws.workspace_summary(self.db)
