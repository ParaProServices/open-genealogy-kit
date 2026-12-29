"""Offline tests for Epistemic Schema v2, blind verifier, OCC delta, vault validator, and PII guards."""

from __future__ import annotations

import json
import os
import stat
import struct
import tempfile
import unittest
import zipfile
import zlib
from pathlib import Path

from open_genealogy.atlas import build_atlas_payload, render_atlas_html
from open_genealogy.cli import main as cli_main
from open_genealogy.epistemic import (
    _atomic_write_json,
    acquire_integration_lock,
    apply_atomic_delta,
    compute_revision,
    evaluate_blind_verification,
    evaluate_disambiguation,
    evaluate_subscription_headroom,
    grade_epistemic_claim,
    release_integration_lock,
    summarize_negative_coverage,
)
from open_genealogy.gedcom import parse_gedcom
from open_genealogy.pii_guard import (
    check_zero_name_outbound,
    scan_path_for_pii,
    strip_image_metadata_bytes,
)
from open_genealogy.privacy import redact_tree
from open_genealogy.vault_validator import validate_markdown_vault


def _build_minimal_jpeg_with_exif() -> bytes:
    exif_payload = b"Exif\x00\x00FAKE_GPS_DATA"
    app1 = b"\xff\xe1" + struct.pack(">H", len(exif_payload) + 2) + exif_payload
    com_payload = b"Private comment"
    com = b"\xff\xfe" + struct.pack(">H", len(com_payload) + 2) + com_payload
    # Minimal SOI + APP1 + COM + SOS + entropy + EOI
    return b"\xff\xd8" + app1 + com + b"\xff\xda\x00\x02\xaa\xbb\xff\xd9"


def _png_chunk(chunk_type: bytes, data: bytes) -> bytes:
    crc = zlib.crc32(chunk_type + data) & 0xFFFFFFFF
    return struct.pack(">I", len(data)) + chunk_type + data + struct.pack(">I", crc)


def _build_minimal_png_with_text() -> bytes:
    ihdr = _png_chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0))
    text_chunk = _png_chunk(b"tEXt", b"Author\x00Secret Name")
    exif_chunk = _png_chunk(b"eXIf", b"MM\x00*\x00\x00\x00\x08")
    idat = _png_chunk(b"IDAT", zlib.compress(b"\x00\xff\x00\x00"))
    iend = _png_chunk(b"IEND", b"")
    return b"\x89PNG\r\n\x1a\n" + ihdr + text_chunk + exif_chunk + idat + iend


class TestEpistemicAndResearchMemory(unittest.TestCase):
    def test_epistemic_schema_v2_blocks_inflation_and_dna_legal_parent(self) -> None:
        ok = grade_epistemic_claim(
            {
                "claim_id": "c-ok",
                "status": "verified",
                "basis": "multi_source_corroborated",
                "parent_kind": "biological",
                "citations": ["1900 U.S. Census", "1882 Birth Register"],
            }
        )
        self.assertTrue(ok["valid"])
        self.assertEqual(ok["effective_status"], "verified")

        inflated = grade_epistemic_claim(
            {
                "claim_id": "c-bad",
                "status": "verified",
                "basis": "oral_history",
                "citations": ["Family interview"],
            }
        )
        self.assertFalse(inflated["valid"])
        self.assertEqual(inflated["effective_status"], "candidate")

        dna_adopt = grade_epistemic_claim(
            {
                "claim_id": "c-dna",
                "status": "documented",
                "basis": "dna_only",
                "parent_kind": "adoptive",
                "citations": ["DNA cluster 840 cM"],
            }
        )
        self.assertFalse(dna_adopt["valid"])
        codes = {i["code"] for i in dna_adopt["issues"]}
        self.assertIn("dna_cannot_prove_legal_parent_kind", codes)

    def test_blind_second_agent_verifier_enforces_separation(self) -> None:
        claim = {
            "claim_id": "c-verify",
            "author_id": "agent_alpha",
            "status": "verified",
            "basis": "primary_record",
            "citations": ["1880 Census Sheet 4B"],
        }
        same_actor = evaluate_blind_verification(
            claim,
            {"verifier_id": "agent_alpha", "blind": True, "verdict": "confirm", "checked_citations": ["1880 Census Sheet 4B"]},
        )
        self.assertFalse(same_actor["accepted"])
        self.assertIn("self_verification_forbidden", {i["code"] for i in same_actor["issues"]})

        not_blind = evaluate_blind_verification(
            claim,
            {"verifier_id": "agent_beta", "blind": False, "verdict": "confirm", "checked_citations": ["1880 Census Sheet 4B"]},
        )
        self.assertFalse(not_blind["accepted"])

        clean = evaluate_blind_verification(
            claim,
            {"verifier_id": "agent_beta", "blind": True, "verdict": "confirm", "checked_citations": ["1880 Census Sheet 4B"]},
        )
        self.assertTrue(clean["accepted"])
        self.assertEqual(clean["effective_status"], "verified")

        disputed = evaluate_blind_verification(
            claim,
            {
                "verifier_id": "agent_beta",
                "blind": True,
                "verdict": "dispute",
                "checked_citations": ["1880 Census Sheet 4B"],
                "discrepancies": ["Spouse name differs"],
            },
        )
        self.assertFalse(disputed["accepted"])
        self.assertEqual(disputed["effective_status"], "disputed")

    def test_namesake_disambiguation_blocks_premature_merge(self) -> None:
        bad_merge = evaluate_disambiguation(
            {
                "candidate_a": {"name": "John Smith", "birth_year": 1840},
                "candidate_b": {"name": "John Smith", "birth_year": 1852},
                "ruling": "same_person",
                "matching_facts": ["same surname"],
            }
        )
        self.assertFalse(bad_merge["valid"])
        self.assertEqual(bad_merge["recommended_ruling"], "unresolved")

        good_distinct = evaluate_disambiguation(
            {
                "candidate_a": {"name": "John Smith", "birth_year": 1840},
                "candidate_b": {"name": "John Smith", "birth_year": 1852},
                "ruling": "distinct",
                "conflicting_facts": ["different spouse"],
            }
        )
        self.assertTrue(good_distinct["valid"])
        self.assertEqual(good_distinct["recommended_ruling"], "distinct")

    def test_negative_coverage_summary_deduplicates_and_tracks_gaps(self) -> None:
        report = summarize_negative_coverage(
            [
                {
                    "archive_id": "nara_catalog",
                    "collection": "1900 census",
                    "query": "Doe, Jane",
                    "date_range": "1900",
                    "status": "exhausted",
                    "hits": 0,
                },
                {
                    "archive_id": "nara_catalog",
                    "collection": "1900 census",
                    "query": "doe,   jane",
                    "date_range": "1900",
                    "status": "exhausted",
                    "hits": 0,
                },
                {
                    "archive_id": "uk_tna",
                    "collection": "probate",
                    "query": "Doe",
                    "date_range": "1850-1890",
                    "status": "not_searched",
                    "hits": 0,
                },
            ]
        )
        self.assertEqual(report["total_entries"], 3)
        self.assertEqual(report["negative_search_count"], 2)
        self.assertEqual(len(report["duplicate_searches"]), 1)
        self.assertEqual(len(report["open_gaps"]), 1)

    def test_atomic_delta_occ_and_integration_lock(self) -> None:
        snap = {"people": {}, "sources": {}, "claims": {}}
        rev0 = compute_revision(snap)

        # Wrong expected revision -> OCC conflict
        conflict = apply_atomic_delta(
            snap, {"operations": [{"op": "add_person", "name": "Alice"}]}, expected_revision="0000000000000000"
        )
        self.assertFalse(conflict["ok"])
        self.assertEqual(conflict["error"], "occ_conflict")

        # Atomic apply with ID allocation + valid parent link
        res = apply_atomic_delta(
            snap,
            {
                "operations": [
                    {"op": "add_person", "id": "P0001", "name": "Child Historical", "birth_year": 1880},
                    {"op": "add_person", "id": "P0002", "name": "Parent Historical", "birth_year": 1852},
                    {
                        "op": "link_parent",
                        "child_id": "P0001",
                        "parent_id": "P0002",
                        "status": "documented",
                        "basis": "primary_record",
                        "citations": ["1880 Census"],
                    },
                ]
            },
            expected_revision=rev0,
        )
        self.assertTrue(res["ok"])
        self.assertTrue(res["applied"])
        self.assertEqual(snap["people"], {})  # original untouched

        # Cycle attempt rolls back cleanly
        cyc = apply_atomic_delta(
            res["snapshot"],
            {
                "operations": [
                    {"op": "link_parent", "child_id": "P0002", "parent_id": "P0001", "status": "candidate", "basis": "inferred"}
                ]
            },
            expected_revision=res["new_revision"],
        )
        self.assertFalse(cyc["ok"])
        self.assertIn("parent_cycle_detected", {i["code"] for i in cyc["issues"]})

        # Integration lock acquire, block second holder, stale recovery, release
        with tempfile.TemporaryDirectory() as td:
            lp = Path(td) / "integration.lock"
            l1 = acquire_integration_lock(lp, "seat_a", ttl_seconds=60, now_epoch=1000.0)
            self.assertTrue(l1["acquired"])
            l2 = acquire_integration_lock(lp, "seat_b", ttl_seconds=60, now_epoch=1010.0)
            self.assertFalse(l2["acquired"])
            # Wrong token cannot release
            self.assertFalse(release_integration_lock(lp, "wrong")["released"])
            # Stale lock recovers after expiry
            l3 = acquire_integration_lock(lp, "seat_b", ttl_seconds=60, now_epoch=1100.0)
            self.assertTrue(l3["acquired"])
            self.assertTrue(l3.get("recovered_stale"))
            self.assertTrue(release_integration_lock(lp, l3["token"])["released"])

    def test_subscription_headroom_balancer_enforces_90pct_cap(self) -> None:
        decision = evaluate_subscription_headroom(
            [
                {"name": "tier_a", "used_pct": 91.5, "cap_pct": 90.0},
                {"name": "tier_b", "used_pct": 40.0, "cooldown_until_epoch": 2000.0},
                {"name": "tier_c", "used_pct": 55.0},
            ],
            now_epoch=1500.0,
        )
        self.assertEqual(decision["recommended_provider"], "tier_c")
        self.assertEqual(decision["action"], "use_provider")
        self.assertEqual(len(decision["blocked"]), 2)


class TestPiiGuardsAndVaultValidator(unittest.TestCase):
    def test_zero_name_outbound_exif_strip_and_pii_scan(self) -> None:
        safe = check_zero_name_outbound(
            "https://nominatim.openstreetmap.org/search",
            {"q": "Bavaria, Germany", "format": "json"},
            ["Eleanor Vance", "Marcus Sterling"],
        )
        self.assertTrue(safe["safe"])

        leaked = check_zero_name_outbound(
            "https://nominatim.openstreetmap.org/search?q=Eleanor+Vance",
            {},
            ["Eleanor Vance"],
        )
        self.assertFalse(leaked["safe"])
        self.assertIn("Eleanor Vance", leaked["leaked_names"])

        # Pure-stdlib JPEG & PNG metadata stripping
        clean_jpg, jpg_info = strip_image_metadata_bytes(_build_minimal_jpeg_with_exif())
        self.assertNotIn(b"FAKE_GPS_DATA", clean_jpg)
        self.assertNotIn(b"Private comment", clean_jpg)
        self.assertEqual(jpg_info["stripped_segments"], ["APP1", "COM"])

        clean_png, png_info = strip_image_metadata_bytes(_build_minimal_png_with_text())
        self.assertNotIn(b"Secret Name", clean_png)
        self.assertNotIn(b"eXIf", clean_png)
        self.assertEqual(png_info["stripped_segments"], ["tEXt", "eXIf"])

        # PII & archive scanner catches personal email and denylist inside zip
        with tempfile.TemporaryDirectory() as td:
            zp = Path(td) / "bundle.zip"
            with zipfile.ZipFile(zp, "w") as zf:
                zf.writestr("ok.txt", "contact: demo@example.com")
                zf.writestr("leak.txt", "real: person@private-domain.test and SecretSurname")
            scan = scan_path_for_pii(zp, denylist=["SecretSurname"])
            self.assertFalse(scan["clean"])
            kinds = {f["kind"] for f in scan["findings"]}
            self.assertIn("personal_email", kinds)
            self.assertIn("denylist_term", kinds)

    def test_privacy_scrubs_living_names_from_deceased_notes_and_atlas_cutoff(self) -> None:
        ged = (
            "0 HEAD\n1 GEDC\n2 VERS 5.5.1\n"
            "0 @I1@ INDI\n1 NAME Alice /Modern/\n1 BIRT\n2 DATE 1990\n1 FAMC @F1@\n"
            "0 @I2@ INDI\n1 NAME Ancestor /Historical/\n1 BIRT\n2 DATE 1880\n1 DEAT\n2 DATE 1955\n"
            "1 NOTE Visited granddaughter Alice Modern in family tree note.\n"
            "0 @F1@ FAM\n1 HUSB @I2@\n1 CHIL @I1@\n"
            "0 TRLR\n"
        )
        tree = parse_gedcom(ged)
        redacted = redact_tree(tree, reference_year=2026, max_lifespan=111)
        self.assertEqual(redacted["individuals"]["@I1@"]["name"], "Living")
        self.assertEqual(redacted["privacy"]["notes_scrubbed"], 1)
        self.assertNotIn("Alice Modern", redacted["individuals"]["@I2@"]["notes"][0])
        self.assertIn("[Living]", redacted["individuals"]["@I2@"]["notes"][0])

        payload = build_atlas_payload(tree, root_xref="@I1@", reference_year=2026, max_lifespan=111)
        self.assertEqual(payload["privacy_audit"]["living_cutoff_years"], 111)
        self.assertTrue(payload["privacy_audit"]["nameless_graph_bridges_preserved"])
        html_out = render_atlas_html(payload)
        self.assertIn("111-yr fail-closed", html_out)
        self.assertNotIn("Alice Modern", html_out)

    def test_markdown_vault_validator_and_cli_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            vault = Path(td) / "vault"
            vault.mkdir()
            (vault / "S001.md").write_text(
                "---\nid: S001\ntype: source\ntitle: 1880 Census\n---\nPrimary record.\n", encoding="utf-8"
            )
            (vault / "P001.md").write_text(
                "---\nid: P001\ntype: person\nname: Parent Historical\nbirth_year: 1850\ndeath_year: 1920\n"
                "sources:\n  - S001\nresearch_status: audit\nconfidence: verified\n---\nSee [[S001]].\n",
                encoding="utf-8",
            )
            (vault / "P002.md").write_text(
                "---\nid: P002\ntype: person\nname: Child Broken\nbirth_year: 1995\n"
                "parents:\n  - P001\n  - MISSING_PARENT\nresearch_status: invalid_stage\n---\nLinks [[GhostNote]].\n",
                encoding="utf-8",
            )
            report = validate_markdown_vault(vault, reference_year=2026, living_cutoff_years=111)
            self.assertFalse(report["valid"])
            codes = {i["code"] for i in report["issues"]}
            self.assertIn("broken_wikilink", codes)
            self.assertIn("broken_parent_link", codes)
            self.assertIn("invalid_research_stage", codes)
            self.assertIn("unmarked_living_person", codes)
            self.assertIn("uncited_fact", codes)

            # CLI smoke test on epistemic-check & vault-validate
            claim_file = Path(td) / "claim.json"
            claim_file.write_text(
                json.dumps({"claim_id": "c1", "status": "documented", "basis": "primary_record", "citations": ["S001"]}),
                encoding="utf-8",
            )
            self.assertEqual(cli_main(["epistemic-check", str(claim_file)]), 0)
            self.assertEqual(cli_main(["vault-validate", str(vault), "--reference-year", "2026"]), 0)

    def test_review_regressions_privacy_atlas_jpeg_png_lock_verifier_vault(self) -> None:
        # #2: build_atlas_payload threads max_lifespan=111 into ahnentafel & validate_gedcom
        ged_1916 = (
            "0 HEAD\n1 GEDC\n2 VERS 5.5.1\n"
            "0 @I1@ INDI\n1 NAME Hidden /Centenarian/\n1 NAME Secret /Alias/\n1 BIRT\n2 DATE 1916\n"
            "0 @I2@ INDI\n1 NAME Elder /Ancestor/\n1 BIRT\n2 DATE 1850\n1 DEAT\n2 DATE 1920\n"
            "1 NOTE Mentions Secret Alias in individual note.\n"
            "0 @I3@ INDI\n1 NAME Spouse /Ancestor/\n1 BIRT\n2 DATE 1852\n1 DEAT\n2 DATE 1925\n"
            "0 @F1@ FAM\n1 HUSB @I2@\n1 WIFE @I3@\n1 NOTE Family note mentions Secret Alias.\n"
            "0 TRLR\n"
        )
        tree_1916 = parse_gedcom(ged_1916)
        payload = build_atlas_payload(tree_1916, root_xref="@I1@", reference_year=2026, max_lifespan=111)
        self.assertEqual(payload["ahnentafel"]["slots"][0]["name"], "Living")
        html_out = render_atlas_html(payload)
        self.assertNotIn("Hidden Centenarian", html_out)
        self.assertNotIn("Secret Alias", html_out)

        # #10: alt_names & families[*]["notes"] scrubbed by redact_tree
        red = redact_tree(tree_1916, reference_year=2026, max_lifespan=111)
        self.assertNotIn("Secret Alias", red["individuals"]["@I2@"]["notes"][0])
        self.assertNotIn("Secret Alias", red["families"]["@F1@"]["notes"][0])
        self.assertEqual(red["privacy"]["notes_scrubbed"], 2)

        # #3: Progressive JPEG inter-scan APP1/COM + post-EOI trailer + stuffed 0xFF00 & RST0
        scan1 = b"\xff\xda\x00\x04\x01\x02\xaa\xff\x00\xff\xd0\xbb"
        inter_com = b"\xff\xfe\x00\x09SECRET!"
        scan2 = b"\xff\xda\x00\x04\x03\x04\xcc\xdd"
        prog_jpg = b"\xff\xd8" + scan1 + inter_com + scan2 + b"\xff\xd9TRAILING_LEAK"
        clean_prog, info_prog = strip_image_metadata_bytes(prog_jpg)
        self.assertNotIn(b"SECRET!", clean_prog)
        self.assertNotIn(b"TRAILING_LEAK", clean_prog)
        self.assertIn("COM", info_prog["stripped_segments"])
        self.assertIn("POST_EOI_TRAILER", info_prog["stripped_segments"])
        self.assertTrue(clean_prog.endswith(b"\xff\xd9"))
        with self.assertRaises(ValueError):
            strip_image_metadata_bytes(b"\xff\xd8")  # truncated JPEG
        with self.assertRaises(ValueError):
            strip_image_metadata_bytes(b"\x89PNG\r\n\x1a\n")  # signature-only PNG
        bad_crc_png = _build_minimal_png_with_text()[:-1] + bytes([_build_minimal_png_with_text()[-1] ^ 0xFF])
        with self.assertRaises(ValueError):
            strip_image_metadata_bytes(bad_crc_png)

        # #4: Integration lock rejects bad ttl, yields unique tokens, recovers corrupt 0-byte lock
        with tempfile.TemporaryDirectory() as td:
            lp = Path(td) / "int.lock"
            with self.assertRaises(ValueError):
                acquire_integration_lock(lp, "a", ttl_seconds=0)
            with self.assertRaises(ValueError):
                acquire_integration_lock(lp, "a", ttl_seconds=float("nan"))
            l1 = acquire_integration_lock(lp, "a", ttl_seconds=30, now_epoch=1000.0)
            release_integration_lock(lp, l1["token"])
            l2 = acquire_integration_lock(lp, "a", ttl_seconds=30, now_epoch=1000.0)
            self.assertNotEqual(l1["token"], l2["token"])
            release_integration_lock(lp, l2["token"])
            lp.write_bytes(b"")  # corrupt 0-byte lockfile
            rec = acquire_integration_lock(lp, "b", ttl_seconds=30, now_epoch=lp.stat().st_mtime + 60.0)
            self.assertTrue(rec["acquired"])
            self.assertTrue(rec.get("recovered_corrupt"))
            release_integration_lock(lp, rec["token"])

        # #5: Blind verifier strict actor/type checks & never upgrading disputed on downgrade
        none_actor = evaluate_blind_verification(
            {"claim_id": "c", "author_id": None, "status": "documented", "basis": "primary_record", "citations": ["S1"]},
            {"verifier_id": "agent_b", "blind": True, "verdict": "confirm", "checked_citations": ["S1"]},
        )
        self.assertFalse(none_actor["accepted"])
        self.assertIn("missing_actor_identity", {i["code"] for i in none_actor["issues"]})

        ws_spoof = evaluate_blind_verification(
            {
                "claim_id": "c",
                "author_id": "agent alpha",
                "status": "documented",
                "basis": "primary_record",
                "citations": ["S1"],
            },
            {"verifier_id": "agent  \u200balpha", "blind": True, "verdict": "confirm", "checked_citations": ["S1"]},
        )
        self.assertIn("self_verification_forbidden", {i["code"] for i in ws_spoof["issues"]})

        str_cits = evaluate_blind_verification(
            {"claim_id": "c", "author_id": "a", "status": "documented", "basis": "primary_record", "citations": ["S1"]},
            {"verifier_id": "b", "blind": True, "verdict": "confirm", "checked_citations": "S1"},
        )
        self.assertIn("invalid_checked_citations", {i["code"] for i in str_cits["issues"]})

        blank_cits = evaluate_blind_verification(
            {"claim_id": "c", "author_id": "a", "status": "documented", "basis": "primary_record", "citations": ["S1"]},
            {"verifier_id": "b", "blind": True, "verdict": "confirm", "checked_citations": ["   "]},
        )
        self.assertIn("citations_unchecked", {i["code"] for i in blank_cits["issues"]})

        no_upgrade = evaluate_blind_verification(
            {"claim_id": "c", "author_id": "a", "status": "disputed", "basis": "oral_history", "citations": []},
            {"verifier_id": "b", "blind": True, "verdict": "downgrade"},
        )
        self.assertEqual(no_upgrade["effective_status"], "disputed")

        # #7: Headroom rejects NaN / negative
        with self.assertRaises(ValueError):
            evaluate_subscription_headroom([{"name": "bad", "used_pct": float("nan")}])
        with self.assertRaises(ValueError):
            evaluate_subscription_headroom([{"name": "bad", "used_pct": -5.0}])
        with self.assertRaises(ValueError):
            evaluate_subscription_headroom([{"name": "bad", "used_pct": 10.0, "cooldown_until_epoch": float("nan")}])

        # #8: apply_atomic_delta rejects non-list sources/citations and None name
        snap = {"people": {}, "sources": {}, "claims": {}}
        bad_delta = apply_atomic_delta(
            snap,
            {"operations": [{"op": "add_person", "name": None}, {"op": "add_person", "name": "Valid", "sources": "1880"}]},
        )
        self.assertFalse(bad_delta["ok"])
        dcodes = {i["code"] for i in bad_delta["issues"]}
        self.assertIn("missing_person_name", dcodes)
        self.assertIn("invalid_sources_field", dcodes)

        # #6 & #1: vault_validator fail-closed AFT/BET dates, quoted deceased="false", bool ref_year, file cap, symlink escape
        with tempfile.TemporaryDirectory() as td:
            outside = Path(td) / "outside_secret.md"
            outside.write_text("---\nid: SECRET\ntype: person\nname: Secret\n---\n[[LEAKED_TOKEN_XYZ]]\n", encoding="utf-8")
            v = Path(td) / "v"
            v.mkdir()
            (v / "A.md").write_text(
                '---\nid: A\ntype: person\nname: Open Ended\nbirth_date: AFT 1910\ndeceased: "false"\n---\n', encoding="utf-8"
            )
            (v / "B.md").write_text(
                "---\nid: B\ntype: person\nname: Range Born\nbirth_date: BET 1910 AND 1930\n---\n", encoding="utf-8"
            )
            symlink_created = False
            try:
                (v / "sym.md").symlink_to(outside)
                symlink_created = True
            except OSError:
                symlink_created = False
            rep = validate_markdown_vault(v, reference_year=2026, living_cutoff_years=111)
            unmarked = [i["file"] for i in rep["issues"] if i["code"] == "unmarked_living_person"]
            self.assertEqual(sorted(unmarked), ["A.md", "B.md"])
            if symlink_created:
                self.assertIn("symlink_rejected", {i["code"] for i in rep["issues"]})
                self.assertNotIn("LEAKED_TOKEN_XYZ", json.dumps(rep))
                self.assertEqual(rep["skipped_symlinks"], 1)
            with self.assertRaises(ValueError):
                validate_markdown_vault(v, reference_year=True)  # type: ignore[arg-type]
            with self.assertRaises(ValueError):
                validate_markdown_vault(v, max_file_bytes=10)

        # #9: check_zero_name_outbound double-unquote & fragment + scan_path_for_pii skipped_oversized
        frag_leak = check_zero_name_outbound("https://example.org/geo#Eleanor%2520Vance", {}, ["Eleanor Vance"])
        self.assertFalse(frag_leak["safe"])
        param_leak = check_zero_name_outbound("https://example.org/geo", {"q": "Eleanor%2520Vance"}, ["Eleanor Vance"])
        self.assertFalse(param_leak["safe"])
        with tempfile.TemporaryDirectory() as td:
            big = Path(td) / "big.txt"
            big.write_text("x" * 200, encoding="utf-8")
            sc = scan_path_for_pii(big, max_file_bytes=50)
            self.assertEqual(sc["skipped_oversized"], 1)
            self.assertEqual(sc["files_scanned"], 0)


class TestLockTokenComparison(unittest.TestCase):
    def test_a_token_that_is_not_ascii_is_refused_and_does_not_raise(self) -> None:
        """Either side of the comparison comes from outside: the caller, or whatever wrote the file."""
        with tempfile.TemporaryDirectory() as td:
            lock = Path(td) / "integration.lock"
            held = acquire_integration_lock(lock, "seat_a")["token"]
            self.assertEqual(release_integration_lock(lock, "m\u00fcller")["reason"], "token_mismatch")
            lock.write_text(json.dumps({"holder": "seat_a", "token": "m\u00fcller", "expires_at": 9e9}), encoding="utf-8")
            self.assertEqual(release_integration_lock(lock, held)["reason"], "token_mismatch")
            self.assertTrue(release_integration_lock(lock, "m\u00fcller")["released"])

    def test_a_token_with_half_a_surrogate_pair_is_refused_and_does_not_raise(self) -> None:
        """A JSON file can hold "\\ud800", which is half of a pair and not a character any encoder takes."""
        lone = json.loads('"\\ud800"')
        with tempfile.TemporaryDirectory() as td:
            lock = Path(td) / "integration.lock"
            held = acquire_integration_lock(lock, "seat_a")["token"]
            self.assertEqual(release_integration_lock(lock, lone)["reason"], "token_mismatch")
            lock.write_text(json.dumps({"holder": "seat_a", "token": lone, "expires_at": 9e9}), encoding="utf-8")
            self.assertEqual(release_integration_lock(lock, held)["reason"], "token_mismatch")
            self.assertTrue(release_integration_lock(lock, lone)["released"])


@unittest.skipIf(os.name == "nt", "Windows has no POSIX permission bits to check")
class TestLedgerAndLockFileModes(unittest.TestCase):
    """Who may read a research ledger, a lock file and its mutex on a computer with other users on it.

    The ledger holds the family a person is researching, and the lock file holds the token that
    releases the lock, so neither is for anybody else on the machine to read.
    """

    def group_and_other(self, path: Path) -> int:
        return stat.S_IMODE(path.stat().st_mode) & 0o077

    def test_a_ledger_this_code_creates_is_readable_by_its_owner_alone(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ledger = Path(td) / "ledger.json"
            _atomic_write_json(ledger, {"persons": {}}, indent=2)
            self.assertEqual(self.group_and_other(ledger), 0, "a new ledger is open to other users")

    def test_a_lock_and_its_mutex_are_readable_by_their_owner_alone(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            lock = Path(td) / "integration.lock"
            self.assertTrue(acquire_integration_lock(lock, "seat_a")["acquired"])
            mutex = lock.with_name(lock.name + ".mutex")
            self.assertTrue(mutex.exists())
            for path in (lock, mutex):
                with self.subTest(path.name):
                    self.assertEqual(self.group_and_other(path), 0, f"{path.name} is open to other users")

    def test_control_a_mode_the_owner_chose_is_kept(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ledger = Path(td) / "ledger.json"
            ledger.write_text("{}", encoding="utf-8")
            ledger.chmod(0o644)
            _atomic_write_json(ledger, {"persons": {}}, indent=2)
            self.assertEqual(stat.S_IMODE(ledger.stat().st_mode), 0o644)

    def test_control_the_written_json_is_unchanged(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ledger = Path(td) / "ledger.json"
            _atomic_write_json(ledger, {"b": 2, "a": [1, "x"]}, indent=2, ensure_ascii=False)
            raw = ledger.read_bytes()
            self.assertNotIn(b"\r\n", raw)
            self.assertEqual(json.loads(raw.decode("utf-8")), {"b": 2, "a": [1, "x"]})
            self.assertEqual(list(ledger.parent.iterdir()), [ledger], "a temporary file was left behind")


if __name__ == "__main__":
    unittest.main()
