"""Offline import tests. All exports, record IDs, citations and people are invented."""

import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from open_genealogy import ingest
from open_genealogy import workspace as ws
from open_genealogy.ingest import import_gedcom

FIXTURES = Path(__file__).parent / "fixtures"
ANCESTRY = FIXTURES / "synthetic_ancestry_551.ged"
FAMILYSEARCH = FIXTURES / "synthetic_familysearch_551.ged"
FAMILYSEARCH_7 = FIXTURES / "synthetic_familysearch_70.ged"
MYHERITAGE = FIXTURES / "synthetic_myheritage_551.ged"
STANDARD = FIXTURES / "synthetic_standard_70.ged"
HEADER = "0 HEAD\n1 GEDC\n2 VERS 7.0\n"


class IngestTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.db = self.root / "research.sqlite"
        self.workspace_id = ws.init_workspace(self.db)["workspace_id"]

    def rows(self, sql, args=()):
        with ws._connect(self.db) as db:
            return [dict(row) for row in db.execute(sql, args)]

    def read_text(self, body, **kwargs):
        path = self.root / "example.ged"
        path.write_bytes((HEADER + body + "0 TRLR\n").encode())
        return import_gedcom(self.db, path, **kwargs)

    def test_ancestry_preserves_citation_details_without_linking_people_on_one_page(self):
        before = ANCESTRY.read_bytes()
        result = import_gedcom(self.db, ANCESTRY)
        self.assertEqual(result["platform"], "ancestry")
        self.assertEqual(ANCESTRY.read_bytes(), before)
        self.assertEqual(result["counts"]["citations"], 3)
        self.assertEqual(result["counts"]["new_entities"], 3)
        self.assertEqual(
            self.rows("SELECT source_sha256 FROM import_batches")[0]["source_sha256"],
            hashlib.sha256(before).hexdigest(),
        )
        ids = self.rows("SELECT * FROM entity_external_ids WHERE entity_id='E000001'")
        self.assertEqual({row["id_type"] for row in ids}, {"_APID", "_UID", "RIN", "SOUR.PAGE"})
        self.assertEqual([r["id_type"] for r in ids if r["verified"]], ["_UID"])
        self.assertEqual(
            self.rows("SELECT external_id FROM entity_external_ids WHERE entity_id='S000001'"),
            [{"external_id": "1,9999::0"}],
        )
        birth = self.rows("SELECT * FROM assertions WHERE entity_id='E000001' AND claim_type='birth'")[0]
        self.assertEqual(json.loads(birth["value_json"])["place_parts"], ["Fiction", "Imaginary County", "Example"])
        self.assertEqual((birth["source_id"], birth["citation_id"]), ("S000001", "C000001"))
        citations = self.rows(
            """SELECT * FROM assertion_citations JOIN citations USING(citation_id)
               WHERE assertion_id=? ORDER BY citation_id""",
            (birth["assertion_id"],),
        )
        self.assertEqual(len(citations), 2)
        self.assertEqual(citations[0]["origin_record_id"], birth["origin_record_id"])
        self.assertEqual(citations[0]["created_event_id"], birth["origin_event_id"])
        fields = json.loads(citations[0]["fields_json"])
        self.assertEqual(fields["page"], "Synthetic page 12")
        self.assertEqual(fields["_APID"], "1,9999::1001")
        self.assertEqual(fields["text"], ["Synthetic transcription"])
        self.assertEqual(fields["quality"], "2")
        audit_ids = json.loads(self.rows("SELECT citation_ids_json FROM audit_events")[0]["citation_ids_json"])
        self.assertEqual(audit_ids, ["C000001", "C000002", "C000003"])

    def test_familysearch_pid_and_both_ark_forms_keep_competing_facts(self):
        first = import_gedcom(self.db, FAMILYSEARCH)
        before = self.rows("SELECT * FROM entities WHERE entity_id='E000001'")[0]
        second = import_gedcom(self.db, FAMILYSEARCH_7)
        self.assertEqual(second["counts"]["linked_entities"], 2)
        self.assertEqual(second["counts"]["new_entities"], 1)
        self.assertEqual(self.rows("SELECT * FROM entities WHERE entity_id='E000001'")[0], before)
        self.assertEqual(json.loads(before["canonical_json"])["name"], "Rune Example")
        records = self.rows("SELECT * FROM import_records WHERE entity_id='E000001' ORDER BY record_id")
        self.assertEqual([r["original_xref"] for r in records], ["@I1@", "@I90@"])
        self.assertEqual([r["origin_entity_id"] for r in records], ["E000001", "E000001"])
        facts = self.rows("SELECT * FROM assertions WHERE entity_id='E000001' AND claim_type='birth' ORDER BY assertion_id")
        self.assertEqual([json.loads(f["value_json"])["year"] for f in facts], [1880, 1882])
        self.assertEqual([f["origin_batch_id"] for f in facts], [first["batch_id"], second["batch_id"]])
        self.assertEqual([f["citation_id"] for f in facts], [None, "C000001"])
        self.assertTrue(all(f["status"] == "candidate" for f in facts))
        self.assertEqual(ws.workspace_entities(self.db, kind="INDI")["entities"][0]["records"], 2)
        self.assertEqual(
            self.rows("SELECT child_entity_id, parent_entity_id, family_entity_id, parent_kind FROM relationships"),
            [
                {
                    "child_entity_id": "E000001",
                    "parent_entity_id": "E000002",
                    "family_entity_id": "F000001",
                    "parent_kind": "adoptive",
                }
            ],
        )

    def test_pedigree_preserves_sealing_and_skips_disproven_links(self):
        self.read_text(
            "0 @P@ INDI\n0 @C@ INDI\n"
            "1 FAMC @F1@\n2 PEDI birth\n1 FAMC @F2@\n2 PEDI foster\n"
            "1 FAMC @F3@\n2 PEDI sealing\n1 FAMC @F4@\n2 PEDI birth\n2 STAT disproven\n"
            + "".join(f"0 @F{n}@ FAM\n1 CHIL @C@\n1 WIFE @P@\n" for n in range(1, 5)),
            platform="familysearch",
        )
        self.assertEqual(
            [r["parent_kind"] for r in self.rows("SELECT * FROM relationships ORDER BY rel_id")],
            ["biological", "foster", "unknown"],
        )
        facts = self.rows("SELECT * FROM assertions WHERE claim_type='child_of' ORDER BY assertion_id")
        self.assertEqual([json.loads(f["value_json"])["pedigree"] for f in facts], ["birth", "foster", "sealing", "disproven"])

    def test_myheritage_matches_always_remain_derivative_candidates(self):
        result = import_gedcom(self.db, MYHERITAGE)
        self.assertEqual(result["platform"], "myheritage")
        person = json.loads(self.rows("SELECT canonical_json FROM entities WHERE kind='INDI'")[0]["canonical_json"])
        self.assertEqual(person["married_names"], ["Fable"])
        self.assertEqual(person["updated"], "2 JAN 2020")
        self.assertEqual({r["id_type"] for r in self.rows("SELECT * FROM entity_external_ids")}, {"RIN", "_UID"})
        sources = self.rows("SELECT source_type FROM entities WHERE kind='SOUR'")
        self.assertEqual([s["source_type"] for s in sources], ["derivative", "derivative"])
        claims = self.rows("SELECT * FROM assertions JOIN citations USING(citation_id)")
        self.assertEqual(len(claims), 2)
        for row in claims:
            self.assertEqual((row["status"], row["basis"], row["source_type"]), ("candidate", "derivative_index", "derivative"))
        self.assertEqual(import_gedcom(self.db, MYHERITAGE)["counts"]["linked_entities"], 1)

    def test_cited_family_links_keep_both_citation_ids_on_the_relationship(self):
        self.read_text(
            "0 @C@ INDI\n1 FAMC @F@\n2 PEDI birth\n2 SOUR @S@\n3 PAGE A\n"
            "0 @P@ INDI\n0 @F@ FAM\n1 WIFE @P@\n1 CHIL @C@\n2 SOUR @S@\n3 PAGE B\n"
            "0 @S@ SOUR\n1 TITL Imaginary birth register\n"
        )
        relation = self.rows("SELECT * FROM relationships")[0]
        self.assertEqual(json.loads(relation["citation_ids_json"]), ["C000001", "C000002"])
        pointers = self.rows("SELECT * FROM assertions WHERE citation_id IS NOT NULL ORDER BY citation_id")
        self.assertEqual([p["claim_type"] for p in pointers], ["child_of", "child"])
        self.assertEqual([json.loads(p["value_json"])["entity_id"] for p in pointers], ["F000001", "E000001"])

    def test_record_level_provenance_is_distinct_from_direct_evidence_for_a_fact(self):
        self.read_text(
            "0 @I@ INDI\n1 NAME Rune /Example/\n1 SOUR @S@\n1 SOUR @T@\n"
            "1 BIRT\n2 DATE 1900\n2 SOUR @T@\n3 PAGE 12\n0 @S@ SOUR\n0 @T@ SOUR\n"
        )
        claims = self.rows("SELECT * FROM assertions ORDER BY assertion_id")
        self.assertEqual([r["citation_id"] for r in claims], ["C000001", "C000003"])
        self.assertEqual(
            self.rows("SELECT * FROM assertion_citations"),
            [{"assertion_id": claims[1]["assertion_id"], "citation_id": "C000003"}],
        )
        evidence = self.rows(
            "SELECT * FROM citations WHERE origin_record_id=? ORDER BY citation_id", (claims[0]["origin_record_id"],)
        )
        self.assertEqual([json.loads(c["fields_json"])["scope"] for c in evidence], ["record", "record", "BIRT"])

    def test_gramps_and_webtrees_keep_repositories_notes_media_and_typed_exids_offline(self):
        gramps = self.root / "gramps.ged"
        gramps.write_text(
            STANDARD.read_text(encoding="utf-8").replace("webtrees", "Gramps").replace("7.0", "5.5.1").replace("SNOTE", "NOTE"),
            encoding="utf-8",
        )
        with patch("socket.socket", side_effect=AssertionError("offline")):
            first = import_gedcom(self.db, gramps)
            second = import_gedcom(self.db, STANDARD)
        self.assertEqual((first["platform"], second["platform"]), ("gramps", "webtrees"))
        self.assertEqual(second["counts"]["linked_entities"], 0)
        self.assertEqual(second["counts"]["pending_duplicates"], 1)
        self.assertEqual(
            {r["id_type"] for r in self.rows("SELECT * FROM entity_external_ids")},
            {"EXID", "REFN", "_UID", "SOUR.PAGE"},
        )
        self.assertEqual({r["kind"] for r in self.rows("SELECT * FROM entities")}, {"INDI", "SOUR", "REPO", "NOTE", "OBJE"})
        self.assertEqual(
            {r["record_type"] for r in self.rows("SELECT * FROM import_records WHERE original_xref='@N1@'")},
            {"NOTE", "SNOTE"},
        )
        self.assertEqual(
            [r["source_entity_id"] for r in self.rows("SELECT * FROM citations ORDER BY citation_id")],
            ["S000001", "S000002"],
        )
        media = self.rows("SELECT canonical_json FROM entities WHERE kind='OBJE'")
        self.assertEqual(json.loads(media[0]["canonical_json"])["file"], "https://example.invalid/test.jpg")

    def test_same_uid_across_platforms_and_names_alone_never_merge(self):
        import_gedcom(self.db, ANCESTRY)
        import_gedcom(self.db, MYHERITAGE)
        self.read_text("0 @I1@ INDI\n1 NAME Rúne /Example/\n", platform="ancestry")
        people = ws.workspace_entities(self.db, kind="INDI")["entities"]
        self.assertEqual(len(people), 4)
        self.assertEqual(people[0]["urn"], f"urn:ogk:{self.workspace_id}:E000001")
        pairs = self.rows("SELECT * FROM duplicate_resolutions")
        self.assertEqual(len(pairs), 3)
        self.assertEqual({p["ruling"] for p in pairs}, {"pending_review"})
        self.assertTrue(any(p["matching_facts_json"] == "[]" for p in pairs))
        self.assertEqual(ws.workspace_summary(self.db)["counts"]["pending_duplicates"], 3)

    def test_standard_exports_route_phonetic_with_near_date_to_review(self):
        for version in ("551", "70"):
            import_gedcom(self.db, FIXTURES / f"synthetic_family_{version}.ged")
        self.assertEqual(ws.workspace_summary(self.db)["counts"]["individuals"], 9)
        self.assertEqual(
            {r["source_detector"] for r in self.rows("SELECT * FROM duplicate_resolutions")},
            {"name", "soundex_and_date"},
        )

    def test_similar_name_and_near_death_without_a_birth_only_suggest_review(self):
        self.read_text("0 @P@ INDI\n1 NAME Rune /Birch/\n1 DEAT\n2 DATE 1920\n")
        result = self.read_text("0 @Q@ INDI\n1 NAME Rune /Byrch/\n1 DEAT\n2 DATE 1921\n")
        self.assertEqual(result["counts"]["new_entities"], 1)
        self.assertEqual(result["counts"]["pending_duplicates"], 1)

    def test_validate_gedcom_duplicate_groups_seed_pending_candidates(self):
        # Soundex-equal given names a year apart pair through the namesake matcher, but the
        # 1880 vs 1884 endpoints of the validate_gedcom group are only reachable through it.
        result = self.read_text(
            "0 @P@ INDI\n1 NAME John /Smith/\n1 BIRT\n2 DATE 1880\n0 @Q@ INDI\n1 NAME Jon /Smith/\n1 BIRT\n2 DATE 1882\n"
            "0 @R@ INDI\n1 NAME Jean /Smith/\n1 BIRT\n2 DATE 1884\n"
        )
        pairs = self.rows("SELECT source_detector, ruling FROM duplicate_resolutions")
        self.assertEqual(result["counts"]["pending_duplicates"], 3)
        self.assertEqual({p["ruling"] for p in pairs}, {"pending_review"})
        self.assertEqual(
            {p["source_detector"] for p in pairs},
            {"soundex_and_date", "validate_gedcom"},
        )

    def test_diff_trees_matches_seed_pending_candidates(self):
        self.read_text("0 @P@ INDI\n1 NAME John /Smith/\n1 BIRT\n2 DATE 1880\n")
        result = self.read_text("0 @P@ INDI\n1 NAME Jon /Smith/\n1 BIRT\n2 DATE 1883\n")
        pairs = self.rows("SELECT source_detector, ruling FROM duplicate_resolutions")
        self.assertEqual(result["counts"]["pending_duplicates"], 1)
        self.assertEqual(pairs, [{"source_detector": "diff_trees", "ruling": "pending_review"}])

    def test_export_privacy_stubs_and_numbered_labels_do_not_create_spurious_soundex_pairs(self):
        names = (
            "Living",
            "Living",
            "Living /Smith/",
            "Living /Smith/",
            "Private",
            "Private",
            "Private /Jones/",
            "Private /Jones/",
            "Unknown /Doe/",
            "Unknown /Doe/",
            "Anonymous /Roe/",
            "Anonymous /Roe/",
            "Anon1 /Example/",
            "Anon2 /Example/",
        )
        result = self.read_text("".join(f"0 @P{i}@ INDI\n1 NAME {name}\n1 BIRT\n2 DATE 1990\n" for i, name in enumerate(names)))
        self.assertEqual(result["counts"]["new_entities"], len(names))
        self.assertEqual(result["counts"]["pending_duplicates"], 0)
        # Multi-word given names that merely start with a placeholder word (e.g. a
        # military rank like "Private John /Smith/") must still participate in review.
        ranked = self.read_text(
            "0 @R1@ INDI\n1 NAME Private John /Smith/\n1 BIRT\n2 DATE 1840\n"
            "0 @R2@ INDI\n1 NAME Private John /Smith/\n1 BIRT\n2 DATE 1840\n"
        )
        self.assertEqual(ranked["counts"]["new_entities"], 2)
        self.assertEqual(ranked["counts"]["pending_duplicates"], 1)

    def test_large_namesake_group_reports_truncation_without_any_merge(self):
        with patch("open_genealogy.ingest.MAX_MATCH_CANDIDATES", 2):
            result = self.read_text("".join(f"0 @P{i}@ INDI\n1 NAME Rune /Example/\n" for i in range(4)))
        self.assertTrue(result["duplicate_candidates_truncated"])
        self.assertEqual(result["counts"]["new_entities"], 4)
        self.assertEqual(result["counts"]["pending_duplicates"], 5)

    def test_namesakes_counts_distinct_entities_not_repeated_linked_records(self):
        # Link one entity three times so it has 3 active import_records, plus 1 second distinct entity.
        for _ in range(3):
            self.read_text(
                "0 @P1@ INDI\n1 _FSFTID ZZZZ-ZZ1\n1 NAME Rune /Example/\n",
                platform="familysearch",
            )
        self.read_text(
            "0 @P2@ INDI\n1 _FSFTID ZZZZ-ZZ2\n1 NAME Rune /Example/\n",
            platform="familysearch",
        )
        # With MAX_MATCH_CANDIDATES=2, importing a 3rd distinct person must compare BOTH
        # existing distinct entities without truncating on the repeated linked records of E1.
        with patch.object(ingest, "MAX_MATCH_CANDIDATES", 2):
            result = self.read_text(
                "0 @P3@ INDI\n1 _FSFTID ZZZZ-ZZ3\n1 NAME Rune /Example/\n",
                platform="familysearch",
            )
        self.assertFalse(result["duplicate_candidates_truncated"])
        self.assertEqual(result["counts"]["pending_duplicates"], 2)

    def test_relationship_cap_and_pending_duplicate_per_import_cap(self):
        # 5 individuals, 2 parents * 3 children = 6 edges.
        family_body = (
            "0 @H@ INDI\n0 @W@ INDI\n0 @C1@ INDI\n0 @C2@ INDI\n0 @C3@ INDI\n"
            "0 @F@ FAM\n1 HUSB @H@\n1 WIFE @W@\n1 CHIL @C1@\n1 CHIL @C2@\n1 CHIL @C3@\n"
        )
        # Cap scales as max(MAX_IMPORT_RELATIONSHIPS, MAX_RELATIONSHIPS_PER_INDIVIDUAL * individuals).
        # With floor=5 and per_individual=1 (5 * 1 = 5 < 6), fail closed before inserting any row.
        with (
            patch.object(ingest, "MAX_IMPORT_RELATIONSHIPS", 5),
            patch.object(ingest, "MAX_RELATIONSHIPS_PER_INDIVIDUAL", 1),
            self.assertRaisesRegex(ValueError, "parent-child relationships"),
        ):
            self.read_text(family_body)
        self.assertEqual(ws.workspace_summary(self.db)["counts"]["import_batches"], 0)

        # With floor=4 and per_individual=2 (max(4, 2 * 5) = 10 >= 6), the scaled cap permits import.
        with (
            patch.object(ingest, "MAX_IMPORT_RELATIONSHIPS", 4),
            patch.object(ingest, "MAX_RELATIONSHIPS_PER_INDIVIDUAL", 2),
        ):
            scaled = self.read_text(family_body)
        self.assertEqual(scaled["counts"]["relationships"], 6)

        # Total pending duplicate pairs per import cap sets duplicate_candidates_truncated
        # and short-circuits _namesakes() before executing any SQL once reached.
        with patch.object(ingest, "MAX_PENDING_DUPLICATES_PER_IMPORT", 2):
            result = self.read_text("".join(f"0 @P{i}@ INDI\n1 NAME Rune /Example/\n" for i in range(5)))
        self.assertTrue(result["duplicate_candidates_truncated"])
        self.assertEqual(result["counts"]["pending_duplicates"], 2)

        batch = ingest._Batch(db=None, platform="gedcom", batch_id="B000099", event_id="EV000099")  # type: ignore[arg-type]
        batch.counts["pending_duplicates"] = ingest.MAX_PENDING_DUPLICATES_PER_IMPORT
        batch._namesakes(ingest._Record(ingest._Node(0, "", "INDI", "", 1), "", "INDI", {}, {}), "rune example", None)
        self.assertTrue(batch.truncated)

    def test_unknown_namespaces_collection_pointers_and_local_ids_are_never_identity(self):
        for platform, tag in (
            ("familysearch", "EXID ZZZZ-ZZ1\n2 TYPE https://example.invalid/ark:/61903/4:1:ZZZZ-ZZ1"),
            ("familysearch", "EXID https://familysearch.org.example.invalid/ark:/61903/4:1:ZZZZ-ZZ1"),
            (
                "familysearch",
                "EXID https://familysearch.org/ark:/61903/4:1:ZZZZ-ZZ1\n2 TYPE https://familysearch.org/ark:/61903/4:1:ZZZZ-ZZ2",
            ),
            ("familysearch", "_FSFTID missing"),
            ("ancestry", "SOUR @S@\n2 _APID 1,999::6\n2 PAGE 7"),
            ("myheritage", "RIN 1234\n1 _UID 00000000000000000000000000000000"),
            ("gramps", "REFN 789\n1 EXID local"),
        ):
            with self.subTest(platform=platform, tag=tag):
                for _ in range(2):
                    result = self.read_text(f"0 @P@ INDI\n1 {tag}\n", platform=platform)
                    self.assertEqual(result["counts"]["linked_entities"], 0)

    def test_identity_ambiguity_within_or_across_batches_fails_closed(self):
        one = "0 @P@ INDI\n1 _FSFTID ZZZZ-ZZ1\n"
        two = one + "0 @Q@ INDI\n1 _FSFTID ZZZZ-ZZ1\n"
        self.read_text(one, platform="familysearch")
        for contents in (two, one, one + "1 _FSFTID ZZZZ-ZZ2\n"):
            result = self.read_text(contents, platform="familysearch")
            self.assertEqual(result["counts"]["linked_entities"], 0)
        self.assertEqual(ws.workspace_summary(self.db)["counts"]["individuals"], 5)

    def test_linking_again_does_not_repeat_an_existing_pending_pair(self):
        import_gedcom(self.db, ANCESTRY)
        import_gedcom(self.db, FAMILYSEARCH)
        self.assertEqual(ws.workspace_summary(self.db)["counts"]["pending_duplicates"], 1)
        self.assertEqual(import_gedcom(self.db, FAMILYSEARCH)["counts"]["pending_duplicates"], 0)
        self.assertEqual(ws.workspace_summary(self.db)["counts"]["pending_duplicates"], 1)

    def test_inline_match_classification_does_not_depend_on_the_source_title(self):
        self.read_text(
            "0 @I@ INDI\n1 _UID\n1 FACT synthetic\n2 TYPE synthetic-label\n"
            "2 SOUR @S@\n3 PAGE Smart Match with Example\n"
            "0 @S@ SOUR\n1 TITL Other record\n0 SNOTE Shared example\n",
            platform="myheritage",
        )
        self.assertEqual(self.rows("SELECT source_type FROM citations"), [{"source_type": "derivative"}])
        fact = self.rows("SELECT value_json FROM assertions WHERE claim_type='fact'")[0]
        self.assertEqual(json.loads(fact["value_json"])["type"], "synthetic-label")
        self.assertEqual(
            self.rows("SELECT id_type, verified FROM entity_external_ids"), [{"id_type": "SOUR.PAGE", "verified": 0}]
        )

    def test_raw_capture_is_ordered_and_lossless_including_unknown_and_escaped_nodes(self):
        path = self.root / "raw.ged"
        text = (
            HEADER + "0 @Odd Name@ INDI\n1 NAME Delta /Invented/\n"
            "1 _CUSTOM @@test  \n2 CONC test\n2 _VENDOR abc\n"
            "0 INDI\n1 NAME Unknown\n0 @U1@ _EXTRA\n1 _X test\n0 TRLR\n"
        ).replace("\n", "\r\n")
        path.write_bytes(text.encode("utf-16"))
        before = path.read_bytes()
        import_gedcom(self.db, path)
        self.assertEqual(path.read_bytes(), before)
        records = self.rows("SELECT * FROM import_records ORDER BY ordinal")
        self.assertEqual([r["record_type"] for r in records], ["HEAD", "INDI", "INDI", "_EXTRA", "TRLR"])
        self.assertEqual([r["original_xref"] for r in records[1:3]], ["@Odd Name@", ""])
        for row in records:
            self.assertEqual(row["record_sha256"], hashlib.sha256(row["raw_node_json"].encode()).hexdigest())
        raw = [json.loads(r["raw_node_json"]) for r in records]
        self.assertEqual("".join(n["raw_text"] for n in raw), text)
        vendor = raw[1]["children"][1]
        self.assertEqual((vendor["value"], vendor["escaped_at"]), ("@test  ", True))
        self.assertEqual([n["tag"] for n in vendor["children"]], ["CONC", "_VENDOR"])
        self.assertNotIn("Invented", json.dumps(ws.workspace_summary(self.db)))

    def test_bad_files_and_duplicate_pointers_do_not_partially_import(self):
        for data in (
            b"",
            b"<html>bad",
            b"0 HEAD\n0 TRLR",
            b"0 HEAD\n0 @D@ INDI\n0 @D@ SOUR\n0 TRLR",
            b"0 HEAD\n1 GEDC\n2 VERS 8.0\n0 @I@ INDI\n0 TRLR",
        ):
            path = self.root / "bad.ged"
            path.write_bytes(data)
            with self.assertRaises(ValueError):
                import_gedcom(self.db, path)
            self.assertEqual(path.read_bytes(), data)
        with patch("open_genealogy.ingest.MAX_GEDCOM_BYTES", 20), self.assertRaisesRegex(ValueError, "size"):
            import_gedcom(self.db, ANCESTRY)
        with self.assertRaisesRegex(ValueError, "regular"):
            import_gedcom(self.db, self.root)
        with self.assertRaisesRegex(ValueError, "platform"):
            import_gedcom(self.db, ANCESTRY, platform="invented")
        path.write_bytes(b"0 HEAD\n1 CHAR PrivateHeader\n0 @I@ INDI\n1 NAME \xff\n0 TRLR")
        with self.assertRaisesRegex(ValueError, "decode") as error:
            import_gedcom(self.db, path)
        self.assertNotIn("PrivateHeader", str(error.exception))
        self.assertEqual(ws.workspace_summary(self.db)["counts"]["import_records"], 0)
        self.assertEqual(ws.verify_audit_chain(self.db)["event_count"], 0)

    def test_import_rejects_windows_network_device_paths_and_leaf_symlinks(self):
        with patch.object(ws, "_WINDOWS", True):
            for bad in (r"\\server\share\family.ged", r"\??\UNC\server\share\family.ged", "family.ged:stream"):
                with self.subTest(bad=bad), self.assertRaisesRegex(ValueError, "network|device"):
                    import_gedcom(self.db, bad)
            with (
                patch.object(Path, "resolve", return_value=Path(r"\\server\share\family.ged")),
                self.assertRaisesRegex(ValueError, "network|device"),
            ):
                import_gedcom(self.db, ANCESTRY)
        with (
            patch.object(ws, "_is_link", side_effect=lambda p: Path(p) == ANCESTRY),
            self.assertRaisesRegex(ValueError, "Symlink"),
        ):
            import_gedcom(self.db, ANCESTRY)
        self.assertEqual(ws.workspace_summary(self.db)["counts"]["import_records"], 0)
