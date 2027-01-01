"""Synthetic workspace lifecycle, decision integrity, privacy, and rollback contracts."""

import hashlib
import json
import os
import sqlite3
from contextlib import closing
from datetime import date
from pathlib import Path

import pytest

from open_genealogy import workspace as ws
from open_genealogy.cli import main
from open_genealogy.epistemic import summarize_negative_coverage
from open_genealogy.gedcom import parse_gedcom
from open_genealogy.ingest import import_gedcom

TREE = """0 HEAD
1 SOUR Gramps
1 GEDC
2 VERS 7.0
0 @P1@ INDI
1 NAME Mica /Fable/
1 BIRT
2 DATE 1871
1 FAMC @F1@
0 @P2@ INDI
1 NAME Fern <script> /Imaginary/
1 DEAT Y
1 FAMS @F1@
0 @P3@ INDI
1 NAME Mica /Fable/
1 BIRT
2 DATE 1871
0 @P4@ INDI
1 NAME Secret /Livetest/
1 BIRT
2 DATE 2011
1 NOTE HiddenPrivateText
0 @P5@ INDI
1 NAME Withheld /Privacytest/
1 RESN privacy
1 DEAT Y
0 @F1@ FAM
1 WIFE @P2@
1 CHIL @P1@
0 TRLR
"""
SUBJECT = "E000001"
PARENT = "E000002"
LIVING = "E000004"
REFS = ["R000002"]
REVIEW = {"reviewer": "Synthetic reviewer", "reasoning": "Checked the fictional register."}
FACTS = [
    {"type": "birth_year", "value": "1871", "source_id": "register"},
    {"type": "residence", "value": "Example Valley", "source_id": "directory"},
]
CITATION = {
    "source_type": "vital",
    "fields": {
        "record_type": "birth",
        "subject": "Mica Fable",
        "date": "1872",
        "place": "Example Valley",
        "repository": "Imaginary Archive",
        "certificate_number": "12",
    },
}
SEARCH = {
    "archive_id": "ImaginaryArchive",
    "collection": "Synthetic books",
    "query": "HiddenPrivateText",
    "date_range": "1860-1880",
    "notes": "PrivateNotes",
    "status": "partial",
    "hits": 0,
}


@pytest.fixture
def db(tmp_path):
    path = tmp_path / "research #1.sqlite"
    source = tmp_path / "fiction.ged"
    source.write_bytes(TREE.encode())
    ws.init_workspace(path)
    assert import_gedcom(path, source)["counts"]["pending_duplicates"] == 1
    return path


def rows(db, sql, *args):
    with closing(sqlite3.connect(db)) as conn:
        conn.row_factory = sqlite3.Row
        return [dict(row) for row in conn.execute(sql, args)]


def canonical(db):
    return {
        table: rows(db, f"SELECT * FROM {table} ORDER BY rowid")
        for table in (
            "entities",
            "assertions",
            "relationships",
            "citations",
            "assertion_citations",
            "import_records",
            "entity_external_ids",
            "duplicate_resolutions",
            "search_coverage",
        )
    }


def person(db, key=SUBJECT):
    return json.loads(rows(db, "SELECT canonical_json FROM entities WHERE entity_id=?", key)[0]["canonical_json"])


def stage(db, name, key=SUBJECT):
    return ws.propose_edit(
        db, entity_id=key, changes={"name": name}, reasoning="Transcribed the fictional register.", evidence_refs=REFS
    )


def approve(db, name, key=SUBJECT):
    return ws.approve_proposal(db, stage(db, name, key)["proposal_id"], **REVIEW)


def test_import_research_review_resolve_undo_reopen(db):
    evidence = ws.record_gps_assertion(
        db,
        SUBJECT,
        claim_type="birth_date",
        value="1872",
        source_citation=CITATION,
        source_type="original",
        information_type="primary",
        evidence_type="direct",
        source_id="register",
        evidence_refs=REFS,
        **REVIEW,
    )
    search = ws.record_negative_search(db, SUBJECT, **SEARCH)
    refs = [evidence["citation_id"], search["event_id"], *REFS]
    old = canonical(db)
    revision = ws.workspace_summary(db)["current_revision"]
    proposed = ws.propose_edit(
        db,
        {"operations": [{"op": "update_entity", "entity_id": SUBJECT, "changes": {"name": "Mika Fable"}}]},
        expected_revision=revision,
        reasoning="Compare spelling on the original.",
        evidence_refs=refs,
    )
    pid = proposed["proposal_id"]
    assert proposed["state"] == "pending_approval"
    assert proposed["current_revision"] == revision
    assert ws.diff_proposal(db, pid) == proposed["dry_run_diff"] == ws.diff_proposal(db, pid)
    diff = proposed["dry_run_diff"]
    assert not diff["conflict"] and not diff["conflicts"]
    assert diff["modified"] == [
        {
            "kind": "entity",
            "entity_id": SUBJECT,
            "before": {"name": "Mica Fable", "given_name": "Mica"},
            "after": {"name": "Mika Fable", "given_name": "Mika"},
        }
    ]
    assert diff["evidence_refs"] == refs and diff["reasoning"] == "Compare spelling on the original."
    assert canonical(db) == old
    assert (db.parent / "fiction.ged").read_bytes() == TREE.encode()
    approved = ws.approve_proposal(db, pid, **REVIEW)
    assert person(db)["name"] == "Mika Fable"
    assert approved["state"] == "approved"
    with pytest.raises(ValueError, match="pending"):
        ws.approve_proposal(db, pid, **REVIEW)
    resolved = ws.resolve_duplicate(
        db,
        "D000001",
        ruling="same_person",
        corroborating_facts=FACTS,
        evidence_refs=refs,
        **REVIEW,
    )
    assert resolved["ok"] and ws.workspace_summary(db)["counts"]["pending_duplicates"] == 0
    assert ws.workspace_summary(db)["counts"]["individuals"] == 5
    undo = ws.undo_event(
        db, approved["event_id"], reviewer="Synthetic reviewer", reasoning="Reconsider the handwriting.", evidence_refs=refs
    )
    assert undo["ok"] and person(db)["name"] == "Mica Fable"
    assert ws.undo_event(db, approved["event_id"], **REVIEW)["error"] == "event_already_undone"
    assert canonical(db)["import_records"] == old["import_records"]
    assert (db.parent / "fiction.ged").read_bytes() == TREE.encode()

    # Independent connections after all writes have closed.
    assert rows(db, "PRAGMA foreign_key_check") == []
    assertion = rows(db, "SELECT * FROM assertions WHERE assertion_id=?", evidence["assertion_id"])[0]
    assert assertion["entity_id"] == SUBJECT and assertion["citation_id"] == evidence["citation_id"]
    assert assertion["analysis"] == REVIEW["reasoning"] and assertion["status"] == "candidate"
    citation = rows(db, "SELECT * FROM citations WHERE citation_id=?", evidence["citation_id"])[0]
    assert json.loads(citation["fields_json"])["source_citation"] == CITATION
    assert "Example Valley" in citation["formatted_footnote"]
    assert citation["formatted_short_note"] and citation["formatted_bibliography"]
    gps = json.loads(rows(db, "SELECT result_json FROM gps_evaluations")[0]["result_json"])
    assert gps["conflicts"][0]["claim_type"] == "birth_date"
    recorded = rows(db, "SELECT archive_id,collection,query,date_range,status,hits,notes FROM search_coverage")
    assert recorded == [SEARCH] and summarize_negative_coverage(recorded)["negative_search_count"] == 1
    ruling = rows(db, "SELECT * FROM duplicate_resolutions")[0]
    assert ruling["ruling"] == "same_person" and ruling["decided_by"] == REVIEW["reviewer"]
    assert json.loads(ruling["disambiguation_audit_json"])["evidence_refs"] == refs
    proposal = rows(db, "SELECT * FROM proposals")[0]
    assert proposal["state"] == "superseded" and proposal["reviewed_by"] == REVIEW["reviewer"]
    assert [n["evidence_refs"] for n in json.loads(proposal["review_notes"])] == [refs, refs]
    events = rows(db, "SELECT * FROM audit_events ORDER BY seq")
    assert [e["action"] for e in events] == [
        "import_batch",
        "record_gps_assertion",
        "record_negative_search",
        "propose_edit",
        "apply_proposal",
        "resolve_duplicate",
        "undo_event",
    ]
    assert events[-1]["delta_json"] == events[4]["inverse_delta_json"]
    assert events[-1]["undo_of_event_id"] == approved["event_id"]
    assert json.loads(events[1]["payload_json"])["source_citation"] == CITATION
    for entry in events[3:]:
        payload = json.loads(entry["payload_json"])
        assert payload["reasoning"].strip() and payload["evidence_refs"] == refs
    assert all(a["event_sha256"] == b["prev_event_sha256"] for a, b in zip(events, events[1:], strict=False))
    assert ws.verify_audit_chain(db) == {"ok": True, "event_count": len(events), "head_sha256": undo["event_sha256"]}
    assert "handwriting" not in json.dumps(ws.workspace_audit(db))
    assert "handwriting" in json.dumps(ws.workspace_audit(db, include_decisions=True))


def test_stale_edits_refused_but_rejection_retains_reasons(db):
    first, second = stage(db, "New spelling"), stage(db, "Other spelling")
    assert first["base_revision"] == second["base_revision"]
    ws.approve_proposal(db, second["proposal_id"], **REVIEW)
    before = canonical(db)
    head = ws.verify_audit_chain(db)
    assert ws.diff_proposal(db, first["proposal_id"])["conflict"]
    refused = ws.approve_proposal(db, first["proposal_id"], **REVIEW)
    assert refused["error"] == "occ_conflict" and refused["base_revision"] != refused["current_revision"]
    assert (
        ws.propose_edit(
            db,
            entity_id=SUBJECT,
            changes={"name": "Late"},
            reasoning="Stale",
            evidence_refs=REFS,
            expected_revision=first["base_revision"],
        )
        == refused
    )
    assert head == ws.verify_audit_chain(db)
    rejection = ws.reject_proposal(db, first["proposal_id"], **REVIEW)
    assert rejection["state"] == "rejected"
    assert canonical(db) == before
    row = rows(db, "SELECT * FROM proposals WHERE proposal_id=?", first["proposal_id"])[0]
    assert json.loads(row["review_notes"])[0]["reasoning"] == REVIEW["reasoning"]
    payload = json.loads(rows(db, "SELECT payload_json FROM audit_events ORDER BY seq DESC")[0]["payload_json"])
    assert payload == {"reasoning": REVIEW["reasoning"], "evidence_refs": REFS}
    with pytest.raises(ValueError, match="pending"):
        ws.approve_proposal(db, first["proposal_id"], **REVIEW)


def test_undo_names_exact_active_blockers_and_allows_unrelated_edits(db):
    initial = approve(db, "First")
    approve(db, "Another subject", PARENT)
    second = approve(db, "Second")
    ws.reject_proposal(db, stage(db, "Refused")["proposal_id"], **REVIEW)
    third = approve(db, "Third")
    stage(db, "Only staged")
    before = ws.workspace_summary(db)
    assert ws.undo_event(db, initial["event_id"], **REVIEW) == {
        "ok": False,
        "error": "undo_conflict",
        "blocking_event_ids": [second["event_id"], third["event_id"]],
    }
    assert ws.workspace_summary(db) == before and person(db)["name"] == "Third"
    assert ws.undo_event(db, third["event_id"], **REVIEW)["ok"]
    assert ws.undo_event(db, initial["event_id"], **REVIEW)["blocking_event_ids"] == [second["event_id"]]
    assert ws.undo_event(db, second["event_id"], **REVIEW)["ok"]
    assert ws.undo_event(db, initial["event_id"], **REVIEW)["ok"]
    assert person(db)["name"] == "Mica Fable" and person(db, PARENT)["name"] == "Another subject"
    assert ws.verify_audit_chain(db)["ok"]


@pytest.mark.parametrize(
    "facts",
    [
        [],
        ["name: Mica", "surname: Fable"],
        [{"type": "name", "value": "Mica"}, FACTS[0]],
        ["birth_year 1871", "Birth_Date: 1871"],
        ["residence: Valley", "address: Example"],
        ["birth: 1871", "residence:  "],
        ["birth: 1871", "residence: n/a"],
        [FACTS[0], {**FACTS[1], "source_id": " REGISTER "}],
    ],
)
def test_same_person_never_accepts_name_only_missing_or_repeated_facts(db, facts):
    before = ws.workspace_summary(db)
    with pytest.raises(ValueError, match="independent"):
        ws.resolve_duplicate(db, "D000001", ruling="same_person", corroborating_facts=facts, evidence_refs=REFS, **REVIEW)
    assert ws.workspace_summary(db) == before


@pytest.mark.parametrize(("requested", "stored"), [("distinct_people", "distinct"), ("deferred", "unresolved")])
def test_duplicate_ruling_reopens_only_through_compensation(db, requested, stored):
    event = ws.resolve_duplicate(db, "D000001", ruling=requested, evidence_refs=REFS, **REVIEW)
    assert rows(db, "SELECT ruling FROM duplicate_resolutions")[0]["ruling"] == stored
    with pytest.raises(ValueError, match="pending"):
        ws.resolve_duplicate(db, "D000001", ruling=requested, evidence_refs=REFS, **REVIEW)
    assert ws.undo_event(db, event["event_id"], **REVIEW)["ok"]
    row = rows(db, "SELECT * FROM duplicate_resolutions")[0]
    assert row["ruling"] == "pending_review"
    assert json.loads(row["disambiguation_audit_json"])["undo"]["reasoning"] == REVIEW["reasoning"]
    assert ws.verify_audit_chain(db)["ok"]


@pytest.mark.parametrize(
    "op",
    [
        {"op": "update_entity", "entity_id": SUBJECT, "changes": {"deleted": True}},
        {"op": "update_entity", "entity_id": SUBJECT, "changes": {"birth_year": True}},
        {"op": "update_entity", "entity_id": SUBJECT, "changes": {"research_status": "published"}},
        {"op": "update_entity", "entity_id": "E999999", "changes": {"name": "No one"}},
        {"op": "add_event", "entity_id": SUBJECT, "event_type": "birth", "date": "1870"},
        {"op": "update_event", "entity_id": SUBJECT, "event_type": "birth", "date": "not a date"},
        {"op": "link_parent", "child_id": PARENT, "parent_id": SUBJECT},
        {"op": "link_parent", "child_id": SUBJECT, "parent_id": SUBJECT},
        {"op": "link_parent", "child_id": SUBJECT, "parent_id": LIVING, "status": "verified"},
        {"op": "link_parent", "child_id": SUBJECT, "parent_id": LIVING, "citations": ["C999999"]},
        {"op": "attach_citation", "assertion_id": "A000001", "citation_id": "R000002"},
        {"op": "resolve_duplicate", "resolution_id": "D000001"},
        {"op": "merge_entities", "entity_id": SUBJECT},
        {"op": "undo_event", "event_id": "EV000001"},
    ],
)
def test_invalid_operations_never_stage(db, op):
    before = ws.workspace_summary(db)
    with pytest.raises(ValueError):
        ws.propose_edit(db, {"operations": [op]}, reasoning="Synthetic reason", evidence_refs=REFS)
    assert ws.workspace_summary(db) == before
    assert ws.workspace_list_proposals(db)["proposals"] == []


@pytest.mark.parametrize(
    ("reasoning", "refs"),
    [
        ("   ", REFS),
        (None, REFS),
        ("Check", []),
        ("Check", "R000002"),
        ("Check", [""]),
        ("Check", ["C999999"]),
        ("Check", [12]),
        ("Check", ["E000001"]),
    ],
)
def test_decisions_require_a_rationale_and_real_local_references(db, reasoning, refs):
    with pytest.raises(ValueError):
        ws.propose_edit(db, entity_id=SUBJECT, changes={"name": "Other"}, reasoning=reasoning, evidence_refs=refs)
    pid = stage(db, "Replacement")["proposal_id"]
    before = ws.workspace_summary(db)
    for fn in (ws.approve_proposal, ws.reject_proposal):
        with pytest.raises(ValueError):
            fn(db, pid, reviewer="Example", reasoning=reasoning, evidence_refs=refs)
    assert ws.workspace_summary(db) == before


def test_all_edit_targets_preview_then_atomic_application_and_inverse(db):
    old = canonical(db)
    operations = [
        {"op": "add_person", "name": "Added Fiction", "birth_year": 1805},
        {"op": "update_event", "entity_id": SUBJECT, "event_type": "birth", "changes": {"date": "2 FEB 1872"}},
        {"op": "add_event", "entity_id": SUBJECT, "event_type": "death", "place": "Valley", "date": "1937"},
        {"op": "link_parent", "child_id": SUBJECT, "parent_id": "E000006", "parent_kind": "biological"},
        {"op": "update_relationship", "rel_id": "L000001", "changes": {"parent_kind": "adoptive"}},
        {"op": "attach_citation", "assertion_id": "A000001", "source_citation": CITATION, "source_type": "original"},
    ]
    pending = ws.propose_edit(db, {"operations": operations}, reasoning="Review the new evidence.", evidence_refs=REFS)
    assert canonical(db) == old
    assert len(pending["dry_run_diff"]["added"]) == 4
    assert len(pending["dry_run_diff"]["modified"]) == 3
    event = ws.approve_proposal(db, pending["proposal_id"], **REVIEW)
    edited = person(db)
    assert edited["birth_year"] == 1872 and edited["death_year"] == 1937
    assert edited["birth"] in edited["events"] and edited["death"] in edited["events"]
    assert person(db, "E000006")["birth_year"] == 1805
    assert rows(db, "SELECT parent_kind FROM relationships ORDER BY rel_id") == [
        {"parent_kind": "adoptive"},
        {"parent_kind": "biological"},
    ]
    assert rows(db, "SELECT * FROM assertion_citations") == [{"assertion_id": "A000001", "citation_id": "C000001"}]
    follow = ws.propose_edit(
        db,
        {
            "operations": [
                {"op": "unlink_parent", "rel_id": "L000002"},
                {"op": "update_citation", "citation_id": "C000001", "source_citation": "Synthetic revised reference."},
            ]
        },
        reasoning="Check linkage",
        evidence_refs=["C000001"],
    )
    assert follow["dry_run_diff"]["removed"][0]["rel_id"] == "L000002"
    follow_event = ws.approve_proposal(db, follow["proposal_id"], **REVIEW)
    assert ws.workspace_summary(db)["counts"]["relationships"] == 1
    assert rows(db, "SELECT formatted_footnote FROM citations")[0]["formatted_footnote"] == "Synthetic revised reference."
    assert ws.undo_event(db, event["event_id"], **REVIEW)["blocking_event_ids"] == [follow_event["event_id"]]
    assert ws.undo_event(db, follow_event["event_id"], **REVIEW)["ok"]
    assert ws.undo_event(db, event["event_id"], **REVIEW)["ok"]
    assert ws.workspace_summary(db)["counts"]["individuals"] == 5
    assert ws.workspace_summary(db)["counts"]["citations"] == 0
    assert canonical(db)["assertions"] == old["assertions"]
    assert rows(db, "SELECT * FROM assertion_citations") == []
    assert rows(db, "SELECT * FROM relationships WHERE active=1") == old["relationships"]
    assert person(db)["birth_year"] == 1871 and not person(db)["death"]
    assert rows(db, "PRAGMA foreign_key_check") == []


def test_cycles_across_proposed_links_are_refused(db):
    with pytest.raises(ValueError, match="cycle"):
        ws.propose_edit(
            db,
            {
                "operations": [
                    {"op": "link_parent", "child_id": PARENT, "parent_id": LIVING},
                    {"op": "link_parent", "child_id": LIVING, "parent_id": SUBJECT},
                ]
            },
            reasoning="Check links",
            evidence_refs=REFS,
        )
    assert ws.workspace_summary(db)["counts"]["relationships"] == 1


def test_unexplained_date_conflict_prevents_same_person_ruling(db):
    pending = ws.propose_edit(
        db, entity_id="E000003", changes={"birth_year": 1895}, reasoning="Check an alternative date.", evidence_refs=REFS
    )
    ws.approve_proposal(db, pending["proposal_id"], **REVIEW)
    with pytest.raises(ValueError, match="unexplained"):
        ws.resolve_duplicate(db, "D000001", ruling="same_person", corroborating_facts=FACTS, evidence_refs=REFS, **REVIEW)
    assert ws.resolve_duplicate(
        db,
        "D000001",
        ruling="same_person",
        corroborating_facts=FACTS,
        evidence_refs=REFS,
        **REVIEW,
        conflict_explanation="The later date is a registration date in the fictional transcript.",
    )["ok"]


def test_year_fields_replay_in_the_same_order_after_canonical_serialization(db):
    pending = ws.propose_edit(
        db,
        {"op": "add_person", "death_year": 1903, "birth_year": 1827, "name": "Order Example"},
        reasoning="Read two certificates",
        evidence_refs=REFS,
    )
    key = pending["dry_run_diff"]["added"][0]["entity_id"]
    assert ws.approve_proposal(db, pending["proposal_id"], **REVIEW)["ok"]
    assert [e["year"] for e in person(db, key)["events"]] == [1827, 1903]


def test_mixed_add_and_edit_does_not_retire_an_existing_duplicate_candidate(db):
    proposal = ws.propose_edit(
        db,
        {
            "operations": [
                {"op": "add_person", "name": "Unrelated Example"},
                {"op": "update_entity", "entity_id": SUBJECT, "changes": {"research_status": "audit"}},
            ]
        },
        reasoning="Set the research stage",
        evidence_refs=REFS,
    )
    approved = ws.approve_proposal(db, proposal["proposal_id"], **REVIEW)
    ruling = ws.resolve_duplicate(db, "D000001", ruling="deferred", evidence_refs=REFS, **REVIEW)
    assert ws.undo_event(db, approved["event_id"], **REVIEW)["ok"]
    assert ws.workspace_summary(db)["counts"]["individuals"] == 5
    assert rows(db, "SELECT event_id FROM duplicate_resolutions") == [{"event_id": ruling["event_id"]}]
    assert ws.undo_import_batch(db, "B000001", **REVIEW)["blocking_event_ids"] == [ruling["event_id"]]


def test_recheck_stored_fields_and_conflict_after_a_new_search(db):
    pid = stage(db, "New spelling")["proposal_id"]
    with closing(sqlite3.connect(db, isolation_level=None)) as conn:
        altered = {**person(db), "name": "Untracked change"}
        conn.execute("UPDATE entities SET canonical_json=? WHERE entity_id=?", (json.dumps(altered), SUBJECT))
    with pytest.raises(ValueError, match="staged preview"):
        ws.approve_proposal(db, pid, **REVIEW)
    ws.record_negative_search(db, SUBJECT, **SEARCH)
    assert ws.diff_proposal(db, pid)["conflict"]
    assert ws.approve_proposal(db, pid, **REVIEW)["error"] == "occ_conflict"
    assert person(db)["name"] == "Untracked change"


def test_failed_apply_rolls_back_all_rows_counters_and_audit(db):
    pending = ws.propose_edit(
        db,
        {
            "operations": [
                {"op": "update_entity", "entity_id": SUBJECT, "changes": {"name": "Changed Fiction"}},
                {"op": "link_parent", "child_id": SUBJECT, "parent_id": "E000003"},
            ]
        },
        reasoning="Inspect rollback",
        evidence_refs=REFS,
    )
    before = canonical(db)
    counters = rows(db, "SELECT * FROM id_counters")
    with closing(sqlite3.connect(db, isolation_level=None)) as conn:
        conn.execute("""CREATE TRIGGER synthetic_failure BEFORE INSERT ON relationships
                        BEGIN SELECT RAISE(ABORT,'synthetic failure'); END""")
    with pytest.raises(sqlite3.IntegrityError, match="synthetic failure"):
        ws.approve_proposal(db, pending["proposal_id"], **REVIEW)
    assert canonical(db) == before
    assert rows(db, "SELECT * FROM id_counters") == counters
    assert ws.verify_audit_chain(db)["event_count"] == 2
    assert ws.diff_proposal(db, pending["proposal_id"]) == pending["dry_run_diff"]


def test_tampering_with_pending_delta_or_payload_fails_closed(db):
    pending = stage(db, "Edited")
    with closing(sqlite3.connect(db, isolation_level=None)) as conn:
        conn.execute("UPDATE proposals SET delta_json='{}'")
        with pytest.raises(ValueError, match="audit event"):
            ws.approve_proposal(db, pending["proposal_id"], **REVIEW)
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            conn.execute("UPDATE audit_events SET payload_json='{}' WHERE seq=2")
        conn.execute("DROP TRIGGER audit_no_update")
        conn.execute("UPDATE audit_events SET payload_json='{}' WHERE seq=2")
    assert ws.verify_audit_chain(db) == {"ok": False, "error": "invalid_audit_chain", "failed_seq": 2}
    with pytest.raises(ValueError, match="verification failed"):
        stage(db, "Other")
    assert person(db)["name"] == "Mica Fable"


def test_old_v1_ledger_keeps_its_exact_digest_and_readers_do_not_migrate(tmp_path, monkeypatch):
    path = tmp_path / "older.sqlite"
    with monkeypatch.context() as patch:
        patch.setattr(ws, "_research_schema", lambda conn: None)
        original = ws.init_workspace(path)
    # An original-format event, computed without payload_json.
    legacy = {
        "seq": 1,
        "event_id": "EV000001",
        "created_at_utc": "2025-01-01T00:00:00+00:00",
        "actor_id": "fixture",
        "actor_kind": "human",
        "approved_by": "fixture",
        "action": "import_batch",
        "proposal_id": None,
        "base_revision": original["current_revision"],
        "new_revision": "a" * 16,
        "delta_json": "{}",
        "inverse_delta_json": "{}",
        "citation_ids_json": "[]",
        "epistemic_audit_json": "{}",
        "entity_ids_json": "[]",
        "undo_of_event_id": None,
        "prev_event_sha256": "0" * 64,
    }
    digest = hashlib.sha256(json.dumps(legacy, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    legacy["event_sha256"] = digest
    with closing(sqlite3.connect(path, isolation_level=None)) as conn:
        conn.execute(
            f"INSERT INTO audit_events ({','.join(legacy)}) VALUES ({','.join('?' for _ in legacy)})", tuple(legacy.values())
        )
        conn.execute("UPDATE workspace_meta SET value=? WHERE key='last_event_sha256'", (digest,))
        conn.execute("UPDATE workspace_meta SET value=? WHERE key='current_revision'", ("a" * 16,))
    assert ws.verify_audit_chain(path)["head_sha256"] == digest
    assert "None open" in ws.build_questions_report(path)
    assert "payload_json" not in {r["name"] for r in rows(path, "PRAGMA table_info(audit_events)")}
    source = tmp_path / "sample.ged"
    source.write_bytes(TREE.encode())
    import_gedcom(path, source)
    stage(path, "Later")
    assert ws.verify_audit_chain(path)["event_count"] == 3
    assert rows(path, "SELECT * FROM audit_events WHERE seq=1") == [{**legacy, "payload_json": None}]


def test_research_retirement_and_batch_dependencies(db):
    ev = ws.record_gps_assertion(
        db,
        SUBJECT,
        claim_type="residence",
        value="Fableton",
        source_citation="Synthetic directory, volume 3, page 7.",
        **REVIEW,
    )
    search = ws.record_negative_search(db, SUBJECT, **SEARCH)
    assert ws.undo_import_batch(db, "B000001", **REVIEW)["blocking_event_ids"] == [ev["event_id"], search["event_id"]]
    assert ws.undo_event(db, search["event_id"], **REVIEW)["ok"]
    assert search["search_id"] not in ws.build_questions_report(db)
    assert ws.undo_event(db, ev["event_id"], **REVIEW)["ok"]
    assert not rows(db, "SELECT * FROM citations WHERE active=1")
    assert ws.undo_event(db, "EV000001", **REVIEW)["ok"]
    assert ws.workspace_summary(db)["counts"]["entities"] == 0
    assert ws.verify_audit_chain(db)["ok"]


def test_invalid_coverage_or_evidence_is_atomic(db):
    before = canonical(db)
    for patch in ({"hits": -1}, {"hits": True}, {"status": "closed"}, {"query": " "}):
        with pytest.raises(ValueError):
            ws.record_negative_search(db, SUBJECT, **{**SEARCH, **patch})
    for patch in (
        {"source_type": "fictional"},
        {"information_type": "unknown"},
        {"status": "verified"},
        {"evidence_type": "maybe"},
        {"resolved": True},
        {"source_citation": ""},
    ):
        with pytest.raises(ValueError):
            ws.record_gps_assertion(
                db, SUBJECT, claim_type="residence", value="Test", **{"source_citation": CITATION, **REVIEW, **patch}
            )
    assert canonical(db) == before and ws.verify_audit_chain(db)["event_count"] == 1


def test_approved_name_edit_syncs_name_parts_and_public_view(tmp_path):
    path = tmp_path / "private-note.sqlite"
    source = tmp_path / "private-note.ged"
    source_text = (
        "0 HEAD\n1 SOUR Gramps\n1 GEDC\n2 VERS 7.0\n"
        "0 @P1@ INDI\n1 NAME Holden /Quarterly/\n1 DEAT Y\n"
        "1 NOTE HiddenPrivateText\n2 RESN privacy\n"
        "0 @P2@ INDI\n1 NAME Mica /Fable/\n1 DEAT Y\n0 TRLR\n"
    )
    source.write_text(source_text, encoding="utf-8")
    ws.init_workspace(path)
    import_gedcom(path, source)
    # A parsed tree caches the public view of restricted lines; keep it on the entity to exercise the sync.
    parsed = parse_gedcom(source_text)
    with closing(sqlite3.connect(path)) as conn:
        stored = json.loads(conn.execute("SELECT canonical_json FROM entities WHERE entity_id='E000001'").fetchone()[0])
        stored["public"] = parsed.individuals["@P1@"]["public"]
        conn.execute("UPDATE entities SET canonical_json=? WHERE entity_id='E000001'", (json.dumps(stored),))
        conn.commit()
    before = person(path, "E000001")
    assert before["notes"] == ["HiddenPrivateText"] and before["public"]["notes"] == []
    assert before["public"]["name"] == "Holden Quarterly"
    with pytest.raises(ValueError):
        ws.propose_edit(
            path,
            entity_id="E000001",
            changes={"name": "Holden /Quarterly-Reed/", "given_name": "Wrong"},
            reasoning="The parts disagree with the name.",
            evidence_refs=REFS,
        )
    approve(path, "Holden /Quarterly-Reed/", key="E000001")
    after = person(path, "E000001")
    assert (after["name"], after["given_name"], after["surname"]) == (
        "Holden Quarterly-Reed",
        "Holden",
        "Quarterly-Reed",
    )
    assert (after["public"]["name"], after["public"]["given_name"], after["public"]["surname"]) == (
        "Holden Quarterly-Reed",
        "Holden",
        "Quarterly-Reed",
    )
    assert ws.workspace_entities(path)["entities"][0]["name"] == "Holden Quarterly-Reed"
    approve(path, "Mica /Fable-Stone/", key="E000002")
    edited = person(path, "E000002")
    assert (edited["name"], edited["given_name"], edited["surname"]) == (
        "Mica Fable-Stone",
        "Mica",
        "Fable-Stone",
    )


def test_unchanged_name_keeps_explicit_name_parts(tmp_path):
    path = tmp_path / "explicit-parts.sqlite"
    source = tmp_path / "explicit-parts.ged"
    source.write_text(
        "0 HEAD\n1 SOUR Gramps\n1 GEDC\n2 VERS 7.0\n"
        "0 @P1@ INDI\n1 NAME John /Smythe/\n2 GIVN Johnny\n2 SURN Smythe\n1 DEAT Y\n0 TRLR\n",
        encoding="utf-8",
    )
    ws.init_workspace(path)
    import_gedcom(path, source)
    before = person(path, "E000001")
    assert (before["name"], before["given_name"], before["surname"]) == ("John Smythe", "Johnny", "Smythe")
    staged = ws.propose_edit(
        path,
        entity_id="E000001",
        changes={"name": "John /Smythe/", "sex": "M"},
        reasoning="The marker gives the sex and repeats the name.",
        evidence_refs=REFS,
    )
    ws.approve_proposal(path, staged["proposal_id"], **REVIEW)
    after = person(path, "E000001")
    assert (after["name"], after["given_name"], after["surname"]) == ("John Smythe", "Johnny", "Smythe")
    assert after["sex"] == "M"


def test_unchanged_name_still_rejects_mismatched_explicit_parts(tmp_path):
    path = tmp_path / "mismatch.sqlite"
    source = tmp_path / "mismatch.ged"
    source.write_text(
        "0 HEAD\n1 SOUR Gramps\n1 GEDC\n2 VERS 7.0\n"
        "0 @P1@ INDI\n1 NAME John /Smythe/\n2 GIVN Johnny\n2 SURN Smythe\n1 DEAT Y\n0 TRLR\n",
        encoding="utf-8",
    )
    ws.init_workspace(path)
    import_gedcom(path, source)
    with pytest.raises(ValueError, match="given_name does not match the edited name"):
        ws.propose_edit(
            path,
            entity_id="E000001",
            changes={"name": "John /Smythe/", "given_name": "Jane"},
            reasoning="The marker gives a conflicting given name.",
            evidence_refs=REFS,
        )
    assert person(path, "E000001")["given_name"] == "Johnny"


def test_parent_slots_follow_chained_duplicate_rulings():
    from open_genealogy._workspace_questions import _parent_slots

    assert _parent_slots({"A", "B"}, [("A", "X"), ("X", "B")]) == 1
    assert _parent_slots({"A", "B"}, [("A", "X")]) == 2


def test_missing_parent_question_collapses_duplicate_parent_pair(tmp_path):
    path = tmp_path / "parents.sqlite"
    source = tmp_path / "parents.ged"
    source.write_text(
        "0 HEAD\n1 SOUR Gramps\n1 GEDC\n2 VERS 7.0\n"
        "0 @P1@ INDI\n1 NAME Ash /Rowan/\n1 BIRT\n2 DATE 1750\n1 FAMS @F1@\n"
        "0 @P2@ INDI\n1 NAME Ash /Rowan/\n1 BIRT\n2 DATE 1750\n1 FAMS @F1@\n"
        "0 @P3@ INDI\n1 NAME Wren /Rowan/\n1 BIRT\n2 DATE 1780\n1 FAMC @F1@\n"
        "0 @F1@ FAM\n1 HUSB @P1@\n1 WIFE @P2@\n1 CHIL @P3@\n0 TRLR\n",
        encoding="utf-8",
    )
    ws.init_workspace(path)
    assert import_gedcom(path, source)["counts"]["pending_duplicates"] == 1
    assert rows(path, "SELECT res_id,ruling FROM duplicate_resolutions WHERE active=1") == [
        {"res_id": "D000001", "ruling": "pending_review"}
    ]

    def wren_walls():
        return [
            line for line in ws.build_questions_report(path).splitlines() if "Wren Rowan" in line and "Who can identify" in line
        ]

    assert len(wren_walls()) == 1 and "Who can identify the missing parent?" in wren_walls()[0]
    ruled = ws.resolve_duplicate(path, "D000001", ruling="same_person", corroborating_facts=FACTS, evidence_refs=REFS, **REVIEW)
    assert len(wren_walls()) == 1 and "Who can identify the missing parent?" in wren_walls()[0]
    assert ws.undo_event(path, ruled["event_id"], **REVIEW)["ok"]
    ws.resolve_duplicate(path, "D000001", ruling="distinct_people", evidence_refs=REFS, **REVIEW)
    assert wren_walls() == []


def test_questions_prioritize_nearby_walls_hide_private_text_and_close_gaps(db, monkeypatch):
    monkeypatch.setattr("socket.socket", lambda *a, **k: pytest.fail("Reports must be offline"))
    ws.record_gps_assertion(db, SUBJECT, claim_type="birth_date", value="1873", source_citation="PrivateCitation", **REVIEW)
    search = ws.record_negative_search(db, SUBJECT, **SEARCH)
    head = ws.verify_audit_chain(db)
    md = ws.build_questions_report(db)
    page = ws.build_questions_report(db, fmt="html")
    assert md == ws.build_questions_report(db)
    assert md.index("Generation 1") < md.index("Generation 2")
    assert md.index("Brick walls") < md.index("GPS conflicts") < md.index("Missing primary") < md.index("Negative-search")
    assert "conflicting evidence for date of birth" in md
    for report in (md, page):
        assert "Mica Fable" in report and "D000001" in report and search["search_id"] in report
        assert "Living" in report and "Private (E000005)" in report
        for secret in (
            "Livetest",
            "2011",
            "HiddenPrivateText",
            "PrivateNotes",
            "Privacytest",
            "PrivateCitation",
            "src=",
            "<script>",
            "https://",
            "http://",
            "@P1@",
        ):
            assert secret not in report
    assert "&lt;script&gt;" in page and "<html" in page
    scoped = ws.build_questions_report(db, root_entity_id=SUBJECT)
    assert "E000004" not in scoped and "E000002" in scoped
    assert "Livetest" in ws.build_questions_report(db, redact_living=False)
    assert "HiddenPrivateText" in ws.build_questions_report(db, fmt="html", redact_living=False)
    assert "Livetest" not in ws.build_questions_report(db, redact_living=None)
    assert ws.verify_audit_chain(db) == head
    for invalid in ({"living_cutoff": 109}, {"living_cutoff": True}, {"root_entity_id": "F000001"}, {"fmt": "pdf"}):
        with pytest.raises(ValueError):
            ws.build_questions_report(db, **invalid)
    ws.record_negative_search(db, SUBJECT, **{**SEARCH, "status": "exhausted"})
    assert search["search_id"] not in ws.build_questions_report(db)


def test_living_cutoff_and_later_restricted_export_win(db, tmp_path):
    source = tmp_path / "fiction2.ged"
    record = (
        "0 HEAD\n1 SOUR FamilySearch\n1 GEDC\n2 VERS 7.0\n0 @P@ INDI\n1 _FSFTID ZZZZ-ZZ1\n"
        "1 NAME Cinder /Synthetic/\n1 BIRT\n2 DATE "
    )
    source.write_text(record + str(date.today().year - 115) + "\n0 TRLR\n", encoding="utf-8")
    import_gedcom(db, source)
    assert "Cinder" in ws.build_questions_report(db)
    assert "Cinder" not in ws.build_questions_report(db, living_cutoff=120)
    source.write_text(record + "2010\n0 TRLR\n", encoding="utf-8")
    import_gedcom(db, source)
    assert "Cinder" not in ws.build_questions_report(db)


def test_atomic_report_output_guards_db_sidecars_input_and_network(db, tmp_path, monkeypatch):
    output = tmp_path / "questions.md"
    ws.write_questions_report(db, output, "complete")
    assert output.read_text() == "complete"
    for path in (
        db,
        str(db) + "-wal",
        str(db) + "-shm",
        str(db) + "-journal",
        tmp_path / "fiction.ged",
        tmp_path / "new.GEDCOM",
        r"\\server\example\report.md",
        "//server/share/report.md",
    ):
        with pytest.raises(ValueError):
            ws.write_questions_report(db, path, "rejected")
    assert (tmp_path / "fiction.ged").read_bytes() == TREE.encode()
    files = set(tmp_path.iterdir())

    def failed_replace(*args):
        raise OSError("synthetic failure")

    monkeypatch.setattr(os, "replace", failed_replace)
    with pytest.raises(OSError):
        ws.write_questions_report(db, output, "incomplete")
    assert output.read_text() == "complete" and set(tmp_path.iterdir()) == files


def test_report_allows_symlinked_ancestors_but_refuses_leaf_links(db, tmp_path):
    folder = tmp_path / "actual"
    folder.mkdir()
    alias, leaf = tmp_path / "alias", tmp_path / "linked.md"
    target = folder / "questions.md"
    try:
        alias.symlink_to(folder, target_is_directory=True)
        leaf.symlink_to(target)
    except OSError:
        pytest.skip("Symlinks unavailable")
    ws.write_questions_report(db, alias / target.name, "complete")
    with pytest.raises(ValueError):
        ws.write_questions_report(db, leaf, "rejected")
    assert target.read_text() == "complete"


def test_entire_cli_review_flow_and_exit_codes(db, tmp_path, capsys):
    def run(cmd, *args, status=0, raw=False):
        assert main(["workspace", cmd, str(db), *args]) == status
        output = capsys.readouterr()
        assert not (output.out if status else output.err)
        text = output.err if status else output.out
        return text if raw else json.loads(text)

    ev = run(
        "record-evidence",
        SUBJECT,
        "--claim-type",
        "birth_date",
        "--value",
        "1872",
        "--source-citation",
        json.dumps(CITATION),
        "--reasoning",
        "Evidence",
        "--source-type",
        "original",
    )
    run("record-negative-search", SUBJECT, "--archive-id", "Fiction", "--collection", "Vol. 1", "--query", "Fable")
    source = tmp_path / "edit.json"
    source.write_text(json.dumps({"op": "update_entity", "entity_id": SUBJECT, "changes": {"name": "Fable Two"}}))
    draft = run("propose", str(source), "--reasoning", "Check name", "--evidence-ref", ev["citation_id"])
    other = run("propose", "--delta-json", source.read_text(), "--reasoning", "Check again", "--evidence-refs", '["R000002"]')
    assert run("diff-proposal", draft["proposal_id"]) == draft["dry_run_diff"]
    assert len(run("list-proposals")["proposals"]) == 2
    human = ("--reviewer", "Synthetic", "--reasoning", "Checked the image")
    edit = run("approve", draft["proposal_id"], *human)
    assert run("approve", other["proposal_id"], *human, status=1)["error"] == "occ_conflict"
    assert run("reject", other["proposal_id"], *human)["state"] == "rejected"
    assert run(
        "resolve-duplicate",
        "D000001",
        "--ruling",
        "same_person",
        "--corroborating-facts",
        json.dumps(FACTS),
        "--evidence-ref",
        ev["citation_id"],
        *human,
    )["ok"]
    assert run("undo", edit["event_id"], *human)["ok"]
    assert run("audit", "--include-decisions")["events"][-1]["payload"]["reasoning"] == "Checked the image"
    assert run("questions", "--root", SUBJECT, raw=True) == ws.build_questions_report(db, SUBJECT)
    output = tmp_path / "questions.html"
    assert run("questions", "--format", "html", "-o", str(output))["ok"]
    assert output.read_text(encoding="utf-8") == ws.build_questions_report(db, fmt="html")
    assert "Livetest" in run("questions", "--no-redact", raw=True)
    for bad in (
        ["approve", str(db), draft["proposal_id"], "--reviewer", "X"],
        ["questions", str(db), "--living-cutoff", "109"],
        ["questions", str(db), "--no-red"],
    ):
        with pytest.raises(SystemExit) as exc:
            main(["workspace", *bad])
        assert exc.value.code == 2


def test_write_questions_report_rejects_resolved_windows_unc_parent(db, tmp_path, monkeypatch):
    monkeypatch.setattr(ws, "_WINDOWS", True)
    report_dir = tmp_path / "reports"
    report_dir.mkdir()
    output = report_dir / "questions.md"
    real_resolve = Path.resolve

    def resolve_to_unc(self, strict=False):
        if self == report_dir:
            return Path(r"\\server\share\dir")
        return real_resolve(self, strict=strict)

    monkeypatch.setattr(Path, "resolve", resolve_to_unc)
    with pytest.raises(ValueError, match="local report"):
        ws.write_questions_report(db, output, "rejected")
    assert not output.exists()


def test_undo_add_person_deactivates_pending_duplicates_referencing_retired_entity(db):
    before_dupes = ws.workspace_summary(db)["counts"]["pending_duplicates"]
    added = ws.propose_edit(
        db,
        {"operations": [{"op": "add_person", "changes": {"name": "Corwin /Quarry/", "birth_year": 1860, "death_year": 1920}}]},
        reasoning="Add synthetic ancestor",
        evidence_refs=["R000002"],
    )
    approved = ws.approve_proposal(db, added["proposal_id"], reviewer="Synthetic", reasoning="Verified source")
    new_entity_id = added["dry_run_diff"]["added"][0]["entity_id"]
    pair = tuple(sorted((SUBJECT, new_entity_id)))
    with closing(sqlite3.connect(db)) as conn:
        conn.execute(
            """INSERT INTO duplicate_resolutions
               (res_id, entity_a, entity_b, source_detector, ruling, matching_facts_json,
                conflicting_facts_json, event_id, active)
               VALUES ('D900001', ?, ?, 'name', 'pending_review', '[]', '[]', ?, 1)""",
            (pair[0], pair[1], approved["event_id"]),
        )
        conn.commit()
    assert ws.workspace_summary(db)["counts"]["pending_duplicates"] == before_dupes + 1
    undone = ws.undo_event(db, approved["event_id"], reviewer="Synthetic", reasoning="Withdraw premature person")
    assert undone["ok"]
    assert ws.workspace_summary(db)["counts"]["pending_duplicates"] == before_dupes
    with closing(sqlite3.connect(db)) as conn:
        active_for_retired = conn.execute(
            "SELECT count(*) FROM duplicate_resolutions WHERE active=1 AND (entity_a=? OR entity_b=?)",
            (new_entity_id, new_entity_id),
        ).fetchone()[0]
    assert active_for_retired == 0


def test_undo_unlink_refuses_to_restore_link_that_would_create_ancestry_cycle(db):
    links = rows(db, "SELECT rel_id, child_entity_id, parent_entity_id FROM relationships WHERE active=1")
    assert [(link["child_entity_id"], link["parent_entity_id"]) for link in links] == [(SUBJECT, PARENT)]
    staged = ws.propose_edit(
        db,
        {"operations": [{"op": "unlink_parent", "rel_id": links[0]["rel_id"]}]},
        reasoning="Withdraw the parent link pending review.",
        evidence_refs=REFS,
    )
    approved = ws.approve_proposal(db, staged["proposal_id"], **REVIEW)
    assert rows(db, "SELECT rel_id FROM relationships WHERE active=1") == []
    with closing(sqlite3.connect(db)) as conn:
        conn.execute(
            """INSERT INTO relationships
               (rel_id, child_entity_id, parent_entity_id, parent_kind, status, basis, citation_ids_json, active)
               VALUES ('L900001', ?, ?, 'unknown', 'candidate', 'unverified', '[]', 1)""",
            (PARENT, SUBJECT),
        )
        conn.commit()
    before_head = ws.verify_audit_chain(db)
    refused = ws.undo_event(db, approved["event_id"], **REVIEW)
    assert refused["ok"] is False and refused["error"] == "undo_conflict"
    assert rows(db, "SELECT rel_id FROM relationships WHERE active=1") == [{"rel_id": "L900001"}]
    assert ws.verify_audit_chain(db) == before_head


def test_undo_unlink_names_undo_event_that_restored_a_blocking_link(db):
    links = rows(db, "SELECT rel_id FROM relationships WHERE active=1")
    staged = ws.propose_edit(
        db,
        {"operations": [{"op": "unlink_parent", "rel_id": links[0]["rel_id"]}]},
        reasoning="Withdraw the parent link pending review.",
        evidence_refs=REFS,
    )
    approved = ws.approve_proposal(db, staged["proposal_id"], **REVIEW)
    with closing(sqlite3.connect(db)) as conn:
        conn.execute(
            """INSERT INTO relationships
               (rel_id, child_entity_id, parent_entity_id, parent_kind, status, basis, citation_ids_json, active)
               VALUES ('L900001', ?, ?, 'unknown', 'candidate', 'unverified', '[]', 1)""",
            (PARENT, SUBJECT),
        )
        conn.commit()
    reverse_unlink = ws.approve_proposal(
        db,
        ws.propose_edit(
            db,
            {"operations": [{"op": "unlink_parent", "rel_id": "L900001"}]},
            reasoning="Remove the reversed link while its evidence is checked.",
            evidence_refs=REFS,
        )["proposal_id"],
        **REVIEW,
    )
    restored = ws.undo_event(db, reverse_unlink["event_id"], **REVIEW)
    assert restored["ok"]
    before_head = ws.verify_audit_chain(db)
    refused = ws.undo_event(db, approved["event_id"], **REVIEW)
    assert refused["ok"] is False and refused["error"] == "undo_conflict"
    assert refused["blocking_event_ids"] == [restored["event_id"]]
    assert rows(db, "SELECT child_entity_id, parent_entity_id FROM relationships WHERE active=1") == [
        {"child_entity_id": PARENT, "parent_entity_id": SUBJECT}
    ]
    assert ws.verify_audit_chain(db) == before_head


def test_undo_unlink_detects_self_parent_loop(db):
    with closing(sqlite3.connect(db)) as conn:
        conn.execute(
            """INSERT INTO relationships
               (rel_id, child_entity_id, parent_entity_id, parent_kind, status, basis, citation_ids_json, active)
               VALUES ('L900002', ?, ?, 'unknown', 'candidate', 'unverified', '[]', 1)""",
            (SUBJECT, SUBJECT),
        )
        conn.commit()
    staged = ws.propose_edit(
        db,
        {"operations": [{"op": "unlink_parent", "rel_id": "L900002"}]},
        reasoning="Withdraw the impossible self link.",
        evidence_refs=REFS,
    )
    approved = ws.approve_proposal(db, staged["proposal_id"], **REVIEW)
    before_head = ws.verify_audit_chain(db)
    refused = ws.undo_event(db, approved["event_id"], **REVIEW)
    assert refused["ok"] is False and refused["error"] == "undo_conflict"
    assert refused["blocking_event_ids"] == ["L900002"]
    assert rows(db, "SELECT rel_id FROM relationships WHERE active=1 AND rel_id='L900002'") == []
    assert ws.verify_audit_chain(db) == before_head


def test_undo_refuses_two_restored_links_that_together_close_a_cycle(tmp_path):
    path = tmp_path / "joint-cycle.sqlite"
    source = tmp_path / "joint-cycle.ged"
    source.write_text(
        "0 HEAD\n1 SOUR Gramps\n1 GEDC\n2 VERS 7.0\n"
        "0 @P1@ INDI\n1 NAME Alder /Trunk/\n1 DEAT Y\n"
        "0 @P2@ INDI\n1 NAME Birch /Trunk/\n1 DEAT Y\n"
        "0 @P3@ INDI\n1 NAME Cedar /Trunk/\n1 DEAT Y\n"
        "0 @F1@ FAM\n1 HUSB @P3@\n1 CHIL @P2@\n"
        "0 @F2@ FAM\n1 HUSB @P1@\n1 CHIL @P3@\n0 TRLR\n",
        encoding="utf-8",
    )
    ws.init_workspace(path)
    import_gedcom(path, source)
    links = rows(path, "SELECT rel_id FROM relationships WHERE active=1 ORDER BY rel_id")
    assert len(links) == 2
    staged = ws.propose_edit(
        path,
        {"operations": [{"op": "unlink_parent", "rel_id": link["rel_id"]} for link in links]},
        reasoning="Withdraw both links pending review.",
        evidence_refs=REFS,
    )
    unlinked = ws.approve_proposal(path, staged["proposal_id"], **REVIEW)
    assert rows(path, "SELECT rel_id FROM relationships WHERE active=1") == []
    staged_link = ws.propose_edit(
        path,
        {"operations": [{"op": "link_parent", "child_id": "E000001", "parent_id": "E000002"}]},
        reasoning="The later record names Birch as Alder's parent.",
        evidence_refs=REFS,
    )
    linked = ws.approve_proposal(path, staged_link["proposal_id"], **REVIEW)
    before_head = ws.verify_audit_chain(path)
    refused = ws.undo_event(path, unlinked["event_id"], **REVIEW)
    assert refused["ok"] is False and refused["error"] == "undo_conflict"
    assert refused["blocking_event_ids"] == [linked["event_id"]]
    assert rows(path, "SELECT child_entity_id, parent_entity_id FROM relationships WHERE active=1") == [
        {"child_entity_id": "E000001", "parent_entity_id": "E000002"}
    ]
    assert ws.verify_audit_chain(path) == before_head


def test_undo_import_blocks_when_a_later_edit_cites_a_record_from_the_batch(db, tmp_path):
    source = tmp_path / "second.ged"
    source.write_text(
        "0 HEAD\n1 SOUR Gramps\n1 GEDC\n2 VERS 7.0\n0 @Q1@ INDI\n1 NAME Wren /Ash/\n1 DEAT Y\n0 TRLR\n",
        encoding="utf-8",
    )
    second = import_gedcom(db, source)
    new_entity = rows(db, "SELECT entity_id FROM entities WHERE created_batch_id=?", second["batch_id"])[0]["entity_id"]
    staged = ws.propose_edit(
        db,
        entity_id=new_entity,
        changes={"name": "Wren /Ashby/"},
        reasoning="Surname spelled out in the first batch record.",
        evidence_refs=["R000002"],
    )
    edit = ws.approve_proposal(db, staged["proposal_id"], **REVIEW)
    first_batch = rows(db, "SELECT batch_id FROM import_batches ORDER BY batch_id")[0]["batch_id"]
    refused = ws.undo_import_batch(db, first_batch, **REVIEW)
    assert refused["ok"] is False and refused["error"] == "undo_conflict"
    assert refused["blocking_event_ids"] == [edit["event_id"]]
    assert rows(db, "SELECT active FROM import_batches WHERE batch_id=?", first_batch) == [{"active": 1}]


def test_resolved_gps_conflict_closes_prior_entries_and_reopens_on_later_conflict(db):
    def latest_birth_conflict(entity_id: str) -> dict:
        result = json.loads(
            rows(
                db,
                "SELECT result_json FROM gps_evaluations WHERE subject_entity_id=? ORDER BY eval_id DESC LIMIT 1",
                entity_id,
            )[0]["result_json"]
        )
        return next(c for c in result["conflicts"] if c["claim_type"] == "birth_date")

    # Imported SUBJECT (E000001) has birth_date 1871; adding 1872 opens a conflict question.
    ws.record_gps_assertion(
        db,
        SUBJECT,
        claim_type="birth_date",
        value="1872",
        source_citation=CITATION,
        source_type="original",
        information_type="primary",
        evidence_type="direct",
        source_id="register",
        evidence_refs=REFS,
        **REVIEW,
    )
    assert not latest_birth_conflict(SUBJECT)["resolved"]
    assert "conflicting evidence for date of birth" in ws.build_questions_report(db, root_entity_id=SUBJECT)

    # Resolving the conflict carries resolution over to older entries (imported + prior recorded) and clears the question.
    ws.record_gps_assertion(
        db,
        SUBJECT,
        claim_type="birth_date",
        value="1872",
        source_citation="Synthetic parish birth register, folio 14, confirming 1872.",
        source_type="original",
        information_type="primary",
        evidence_type="direct",
        source_id="parish-register",
        resolved=True,
        resolution_rationale="The 1871 entry is a copying error.",
        evidence_refs=REFS,
        **REVIEW,
    )
    assert latest_birth_conflict(SUBJECT)["resolved"] is True
    assert "conflicting evidence for date of birth" not in ws.build_questions_report(db, root_entity_id=SUBJECT)

    # A new conflicting entry arriving AFTER the resolution re-opens the question.
    ws.record_gps_assertion(
        db,
        SUBJECT,
        claim_type="birth_date",
        value="1873",
        source_citation="Synthetic later directory, page 9, listing birth as 1873.",
        source_type="derivative",
        information_type="secondary",
        evidence_type="direct",
        source_id="later-directory",
        evidence_refs=REFS,
        **REVIEW,
    )
    assert latest_birth_conflict(SUBJECT)["resolved"] is False
    assert latest_birth_conflict(SUBJECT)["values"] == ["1871", "1872", "1873"]
    assert "conflicting evidence for date of birth" in ws.build_questions_report(db, root_entity_id=SUBJECT)

    # Single-step resolution directly against an imported 1871 date also closes the conflict immediately.
    ws.record_gps_assertion(
        db,
        "E000003",
        claim_type="birth_date",
        value="1872",
        source_citation=CITATION,
        source_type="original",
        information_type="primary",
        evidence_type="direct",
        source_id="register-2",
        resolved=True,
        resolution_rationale="The 1871 entry is a copying error.",
        evidence_refs=REFS,
        **REVIEW,
    )
    assert latest_birth_conflict("E000003")["resolved"] is True
    assert "conflicting evidence for date of birth" not in ws.build_questions_report(db, root_entity_id="E000003")
