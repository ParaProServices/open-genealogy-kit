"""Strict-proof promotion (P0-P4) and deletion (D0-D3) adversarial gate tests.

Uses strictly invented/synthetic names and fictional registers only.
"""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from copy import deepcopy
from importlib.resources import files
from pathlib import Path

import pytest

from open_genealogy import _brick_wall
from open_genealogy import workspace as ws
from open_genealogy.epistemic import (
    apply_atomic_delta,
    evaluate_blind_verification,
    evaluate_disambiguation,
    evaluate_strict_proof_gate,
    grade_epistemic_claim,
)
from open_genealogy.ingest import import_gedcom

SYNTHETIC_GEDCOM = """0 HEAD
1 SOUR SyntheticTest
1 GEDC
2 VERS 7.0
0 @P1@ INDI
1 NAME Fenn /Vale/
1 BIRT
2 DATE 1842
1 FAMS @F2@
0 @P2@ INDI
1 NAME Orin /Vale/
1 BIRT
2 DATE 1811
1 DEAT
2 DATE 1878
0 @P3@ INDI
1 NAME Mira /Alder/
1 BIRT
2 DATE 1868
1 FAMC @F2@
0 @P4@ INDI
1 NAME Bram /Alder/
1 BIRT
2 DATE 1860
0 @P5@ INDI
1 NAME Rowan /Alder/
1 BIRT
2 DATE 1790
1 DEAT
2 DATE 1835
0 @F2@ FAM
1 HUSB @P1@
1 CHIL @P3@
0 TRLR
"""


def _load_plan() -> dict:
    return json.loads(files("open_genealogy").joinpath("data/brick_wall.json").read_text(encoding="utf8"))


def _finding(
    source_id: int,
    candidate: int,
    stance: str,
    citation: str,
    claim: str,
    kind: str = "record",
) -> dict:
    return {
        "source_id": source_id,
        "kind": kind,
        "citation": citation,
        "candidate": candidate,
        "stance": stance,
        "claim": claim,
        "confidence": "high",
    }


def _rows(db: Path, sql: str, *args: object) -> list[dict]:
    with closing(sqlite3.connect(db)) as conn:
        conn.row_factory = sqlite3.Row
        return [dict(r) for r in conn.execute(sql, args)]


# ---------------------------------------------------------------------------
# 1. Brick-wall exchange proof_assessment gates (Attacks A & G)
# ---------------------------------------------------------------------------


def test_brick_wall_paraphrased_copied_trees_stay_p0_lead_only(tmp_path: Path) -> None:
    """Attack A: Paraphrased copied trees without derived_from never exceed P0."""
    plan = _load_plan()
    del plan["facts"][2]["derived_from"]
    del plan["facts"][3]["derived_from"]
    plan["facts"][2]["claim"] = "Fenn was the son of Iven."
    plan["facts"][3]["claim"] = "Father of Fenn was listed as Iven."
    path = tmp_path / "plan.json"
    path.write_text(json.dumps(plan), encoding="utf8")

    report = _brick_wall.merge(path, [])
    by_cand = {item["candidate"]: item for item in report["proof_assessment"]}

    assert by_cand[3]["proof_level"] == "P0_lead_only"
    assert by_cand[3]["tree_only"] is True
    assert "tree_only_no_records" in by_cand[3]["promotion_blocked_reasons"]
    assert "multiple_trees_unverified_independence" in by_cand[3]["promotion_blocked_reasons"]
    assert "human_original_image_review_required" in by_cand[3]["promotion_blocked_reasons"]


def test_brick_wall_unchallenged_single_record_capped_at_p1_candidate(tmp_path: Path) -> None:
    """Attack G: A single unchallenged record cannot look corroborated or proven."""
    plan = _load_plan()
    plan["facts"] = [plan["facts"][0]]
    plan["results"] = [
        {
            "task": 1,
            "helper": 1,
            "status": "found",
            "findings": [
                _finding(21, 2, "for", "Millwick births 1842 entry 9", "Entry 9 names Orin as father."),
            ],
        }
    ]
    path = tmp_path / "plan.json"
    path.write_text(json.dumps(plan), encoding="utf8")

    report = _brick_wall.merge(path, [])
    cand2 = report["proof_assessment"][0]
    assert cand2["candidate"] == 2
    assert cand2["proof_level"] == "P1_candidate"
    assert cand2["challenge_completed"] is False
    assert "single_record_source" in cand2["promotion_blocked_reasons"]
    assert "challenge_not_completed" in cand2["promotion_blocked_reasons"]
    assert "human_original_image_review_required" in cand2["promotion_blocked_reasons"]


def test_brick_wall_two_independent_records_progression_p2_to_p3_and_disputed(tmp_path: Path) -> None:
    """Two independent records reach P2 before challenge, P3 after completed challenge, disputed on conflict."""
    plan = _load_plan()
    plan["facts"] = [plan["facts"][0]]
    plan["results"] = [
        {
            "task": 1,
            "helper": 1,
            "status": "found",
            "findings": [
                _finding(21, 2, "for", "Millwick births 1842 entry 9", "Birth entry names Orin."),
                _finding(22, 2, "for", "Millwick parish rates 1845 p. 3", "Rate book names Orin household."),
            ],
        }
    ]
    p2_path = tmp_path / "p2.json"
    p2_path.write_text(json.dumps(plan), encoding="utf8")
    p2_report = _brick_wall.merge(p2_path, [])
    assert p2_report["proof_assessment"][0]["proof_level"] == "P2_corroborated"
    assert "challenge_not_completed" in p2_report["proof_assessment"][0]["promotion_blocked_reasons"]

    # Blocked challenge (could_not_open) still does NOT satisfy challenge_completed
    blocked = deepcopy(plan)
    blocked["results"].append({"task": 2, "helper": 2, "target": 2, "status": "could_not_open", "findings": []})
    blocked_path = tmp_path / "blocked.json"
    blocked_path.write_text(json.dumps(blocked), encoding="utf8")
    assert _brick_wall.merge(blocked_path, [])["proof_assessment"][0]["proof_level"] == "P2_corroborated"

    # Completed challenge with nothing_found reaches P3 (still requires human image review for P4)
    p3 = deepcopy(plan)
    p3["results"].append({"task": 2, "helper": 2, "target": 2, "status": "nothing_found", "findings": []})
    p3_path = tmp_path / "p3.json"
    p3_path.write_text(json.dumps(p3), encoding="utf8")
    p3_entry = _brick_wall.merge(p3_path, [])["proof_assessment"][0]
    assert p3_entry["proof_level"] == "P3_challenged_corroborated"
    assert p3_entry["challenge_completed"] is True
    assert p3_entry["promotion_blocked_reasons"] == ["human_original_image_review_required"]

    # Counter-record from challenger flips candidate to disputed
    disputed = deepcopy(plan)
    disputed["results"].append(
        {
            "task": 2,
            "helper": 2,
            "target": 2,
            "status": "found",
            "findings": [_finding(31, 2, "against", "Millwick estate 8", "Orin died childless.")],
        }
    )
    disp_path = tmp_path / "disputed.json"
    disp_path.write_text(json.dumps(disputed), encoding="utf8")
    disp_entry = _brick_wall.merge(disp_path, [])["proof_assessment"][0]
    assert disp_entry["proof_level"] == "disputed"
    assert "unresolved_conflict" in disp_entry["promotion_blocked_reasons"]

    # Purely opposed candidate (0 'for', >=1 'against') gets 'opposed', never 'tree_only_no_records' or 'unresolved_conflict'
    opposed_plan = deepcopy(plan)
    opposed_plan["results"][0]["findings"].append(
        _finding(21, 4, "against", "Millwick births 1842 entry 9", "Father is not Pell.")
    )
    opp_path = tmp_path / "opposed.json"
    opp_path.write_text(json.dumps(opposed_plan), encoding="utf8")
    opp_by_cand = {item["candidate"]: item for item in _brick_wall.merge(opp_path, [])["proof_assessment"]}
    assert opp_by_cand[4]["proof_level"] == "opposed"
    assert opp_by_cand[4]["promotion_blocked_reasons"] == [
        "opposed_no_supporting_evidence",
        "human_original_image_review_required",
    ]


# ---------------------------------------------------------------------------
# 2. Epistemic gates: Attacks B, C, F, H + evaluate_strict_proof_gate
# ---------------------------------------------------------------------------


def test_duplicate_citations_blocked_for_multi_source_corroborated() -> None:
    """Attack C: Repeating the same citation text cannot satisfy multi_source_corroborated."""
    res = grade_epistemic_claim(
        {
            "claim_id": "C_DUP",
            "status": "verified",
            "basis": "multi_source_corroborated",
            "citations": ["Millwick Register p. 9", "millwick register, p. 9."],
        }
    )
    assert res["valid"] is False
    assert res["citation_count"] == 1
    assert res["effective_status"] == "likely"
    assert "insufficient_independent_citations" in {i["code"] for i in res["issues"]}


def test_blind_verification_rejects_single_token_rubber_stamp() -> None:
    """Attack H: Matching a single year token like '1842' does not prove a multi-word citation was checked."""
    res = evaluate_blind_verification(
        {
            "claim_id": "C_BLIND",
            "status": "verified",
            "basis": "primary_record",
            "citations": ["Millwick Parish Birth Register, 1842, p. 14, entry 9"],
            "author_id": "agent-alpha",
        },
        {
            "verifier_id": "agent-beta",
            "blind": True,
            "verdict": "confirm",
            "checked_citations": ["1842"],
        },
    )
    assert res["accepted"] is False
    assert "checked_citations_not_in_claim" in {i["code"] for i in res["issues"]}

    # Two trivial tokens ('p 9') also cannot rubber-stamp a 9-word citation
    res_two = evaluate_blind_verification(
        {
            "claim_id": "C_BLIND2",
            "status": "verified",
            "basis": "primary_record",
            "citations": ["Millwick Parish Birth Register, 1842, p. 14, entry 9"],
            "author_id": "agent-alpha",
        },
        {
            "verifier_id": "agent-beta",
            "blind": True,
            "verdict": "confirm",
            "checked_citations": ["p 9"],
        },
    )
    assert res_two["accepted"] is False
    assert "checked_citations_not_in_claim" in {i["code"] for i in res_two["issues"]}


def test_disambiguation_rejects_trivial_conflict_explanation() -> None:
    """Attack F: A 1-char string 'x' cannot explain away a 25-year birth gap on same_person merge."""
    res = evaluate_disambiguation(
        {
            "candidate_a": {"name": "Orin Vale", "birth_year": 1810},
            "candidate_b": {"name": "Orin Vale", "birth_year": 1835},
            "matching_facts": ["birth_place Millwick", "occupation Miller"],
            "conflicting_facts": [],
            "conflict_explanation": "x",
            "ruling": "same_person",
        }
    )
    assert res["valid"] is False
    assert res["recommended_ruling"] == "unresolved"
    assert "unexplained_conflict_on_merge" in {i["code"] for i in res["issues"]}


def test_atomic_delta_blocks_chronologically_impossible_biological_parent() -> None:
    """Attack B: Parent born after child or dead >1 year before child cannot be linked biologically."""
    snap = {
        "people": {
            "P0001": {"id": "P0001", "name": "Fenn Vale", "birth_year": 1842, "parents": []},
            "P0002": {"id": "P0002", "name": "Bram Alder", "birth_year": 1860, "parents": []},
            "P0003": {"id": "P0003", "name": "Rowan Alder", "birth_year": 1790, "death_year": 1835, "parents": []},
            "P0004": {"id": "P0004", "name": "Posthumous Father", "birth_year": 1810, "death_year": 1841, "parents": []},
        },
        "sources": {},
        "claims": {},
    }
    # Parent born 1860, child born 1842 -> blocked
    r_young = apply_atomic_delta(
        snap,
        {
            "operations": [
                {
                    "op": "link_parent",
                    "child_id": "P0001",
                    "parent_id": "P0002",
                    "parent_kind": "biological",
                    "status": "verified",
                    "basis": "primary_record",
                    "citations": ["Millwick Register p. 1"],
                }
            ]
        },
    )
    assert r_young["ok"] is False
    assert "chronologically_impossible_parent" in {i["code"] for i in r_young["issues"]}

    # Parent died 1835, child born 1842 -> blocked
    r_dead = apply_atomic_delta(
        snap,
        {
            "operations": [
                {
                    "op": "link_parent",
                    "child_id": "P0001",
                    "parent_id": "P0003",
                    "parent_kind": "biological",
                    "status": "candidate",
                    "basis": "inferred",
                    "citations": [],
                }
            ]
        },
    )
    assert r_dead["ok"] is False
    assert "chronologically_impossible_parent" in {i["code"] for i in r_dead["issues"]}

    # Parent age < 12 years (parent born 1835, child born 1842 -> 7 yrs) -> blocked
    snap_young_age = deepcopy(snap)
    snap_young_age["people"]["P0005"] = {"id": "P0005", "name": "Too Young", "birth_year": 1835, "parents": []}
    r_too_young = apply_atomic_delta(
        snap_young_age,
        {
            "operations": [
                {
                    "op": "link_parent",
                    "child_id": "P0001",
                    "parent_id": "P0005",
                    "parent_kind": "biological",
                    "status": "candidate",
                    "basis": "inferred",
                    "citations": [],
                }
            ]
        },
    )
    assert r_too_young["ok"] is False
    assert "chronologically_impossible_parent" in {i["code"] for i in r_too_young["issues"]}

    # Posthumous father (died 1841, child born 1842) -> allowed
    r_post = apply_atomic_delta(
        snap,
        {
            "operations": [
                {
                    "op": "link_parent",
                    "child_id": "P0001",
                    "parent_id": "P0004",
                    "parent_kind": "biological",
                    "status": "candidate",
                    "basis": "inferred",
                    "citations": [],
                }
            ]
        },
    )
    assert r_post["ok"] is True


def test_evaluate_strict_proof_gate_promotion_and_deletion_levels() -> None:
    """Explicit named proof tiers P0-P4 (promotion) and D0-D3 (deletion)."""
    # Promotion P0: authored/tree only
    p0 = evaluate_strict_proof_gate(
        action="promote_parent",
        independent_non_authored_sources=0,
        has_original_primary=False,
        authored_only=True,
    )
    assert p0["level"] == "P0_lead_only"
    assert p0["allowed"] is False

    # Promotion P1: single record
    p1 = evaluate_strict_proof_gate(
        action="promote_parent",
        independent_non_authored_sources=1,
        has_original_primary=True,
    )
    assert p1["level"] == "P1_candidate"
    assert p1["allowed"] is False

    # Promotion P2: 2 independent records + original/primary, no blind verification yet
    p2 = evaluate_strict_proof_gate(
        action="promote_parent",
        independent_non_authored_sources=2,
        has_original_primary=True,
        blind_verified=False,
    )
    assert p2["level"] == "P2_corroborated"
    assert p2["allowed"] is False

    # Promotion P3: blind verified, awaiting human approval
    p3 = evaluate_strict_proof_gate(
        action="promote_parent",
        independent_non_authored_sources=2,
        has_original_primary=True,
        blind_verified=True,
        human_approved=False,
    )
    assert p3["level"] == "P3_blind_verified"
    assert p3["allowed"] is False
    assert p3["human_decision_required"] is True

    # Promotion P4: all programmatic + blind + human checks satisfied
    p4 = evaluate_strict_proof_gate(
        action="promote_parent",
        independent_non_authored_sources=2,
        has_original_primary=True,
        blind_verified=True,
        human_approved=True,
    )
    assert p4["level"] == "P4_accepted"
    assert p4["allowed"] is True

    # Deletion D1: pruning candidate link
    d1 = evaluate_strict_proof_gate(
        action="delete_link",
        prior_status="candidate",
        has_refuting_evidence=True,
        human_approved=True,
    )
    assert d1["level"] == "D1_prune_candidate"
    assert d1["allowed"] is True

    # Deletion D2: refuting verified link blocked without new refuting evidence + blind + human
    d2_blocked = evaluate_strict_proof_gate(
        action="delete_link",
        prior_status="verified",
        has_refuting_evidence=False,
        blind_verified=False,
        human_approved=False,
    )
    assert d2_blocked["level"] == "D2_refute_verified"
    assert d2_blocked["allowed"] is False
    assert "missing_refuting_evidence" in d2_blocked["blockers"]

    d2_ok = evaluate_strict_proof_gate(
        action="delete_link",
        prior_status="verified",
        has_refuting_evidence=True,
        blind_verified=True,
        human_approved=True,
    )
    assert d2_ok["level"] == "D2_refute_verified"
    assert d2_ok["allowed"] is True

    # Deletion D3: unmerge/split requires distinguishing conflict + human approval
    d3_blocked = evaluate_strict_proof_gate(
        action="unmerge_entity",
        has_refuting_evidence=False,
        human_approved=False,
    )
    assert d3_blocked["level"] == "D3_unmerge_split"
    assert d3_blocked["allowed"] is False

    # Additional branch coverage: originals_extant=False, unresolved_conflicts, D0 rollback, unsupported action
    p2_destroyed = evaluate_strict_proof_gate(
        action="promote_person",
        independent_non_authored_sources=2,
        has_original_primary=False,
        originals_extant=False,
        blind_verified=True,
        human_approved=True,
    )
    assert p2_destroyed["level"] == "P4_accepted" and p2_destroyed["allowed"] is True

    p_conflict = evaluate_strict_proof_gate(
        action="merge_entity",
        independent_non_authored_sources=2,
        has_original_primary=True,
        unresolved_conflicts=1,
    )
    assert p_conflict["level"] == "P1_candidate"
    assert "unresolved_conflicts" in p_conflict["blockers"]

    p_no_orig = evaluate_strict_proof_gate(
        action="promote_event",
        independent_non_authored_sources=2,
        has_original_primary=False,
        originals_extant=True,
    )
    assert "missing_original_primary_record" in p_no_orig["blockers"]

    d0 = evaluate_strict_proof_gate(action="rollback_event", human_approved=False)
    assert d0["level"] == "D0_reversible_rollback" and d0["allowed"] is False
    assert evaluate_strict_proof_gate(action="rollback_event", human_approved=True)["allowed"] is True

    d1_missing = evaluate_strict_proof_gate(action="delete_person", prior_status="candidate", has_refuting_evidence=False)
    assert "missing_refuting_evidence" in d1_missing["blockers"]

    with pytest.raises(ValueError, match="Unsupported"):
        evaluate_strict_proof_gate(action="unknown_action")

    # Strict type/enum validation & concurrent blocker accumulation
    with pytest.raises(ValueError, match="boolean"):
        evaluate_strict_proof_gate(action="promote_parent", blind_verified="false", human_approved="false")  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="non-negative integer"):
        evaluate_strict_proof_gate(action="promote_parent", independent_non_authored_sources=-1)
    with pytest.raises(ValueError, match="non-negative integer"):
        evaluate_strict_proof_gate(action="promote_parent", independent_non_authored_sources=True)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="prior_status"):
        evaluate_strict_proof_gate(action="delete_link", prior_status="verifed")
    with pytest.raises(ValueError, match="string"):
        evaluate_strict_proof_gate(action=123)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="string"):
        evaluate_strict_proof_gate(action="delete_link", prior_status=None)  # type: ignore[arg-type]

    concurrent = evaluate_strict_proof_gate(
        action="promote_parent",
        independent_non_authored_sources=1,
        has_original_primary=False,
        unresolved_conflicts=2,
        blind_verified=False,
        human_approved=False,
    )
    assert {
        "fewer_than_two_independent_sources",
        "missing_original_primary_record",
        "unresolved_conflicts",
        "missing_blind_second_verification",
        "human_approval_required",
    } <= set(concurrent["blockers"])


# ---------------------------------------------------------------------------
# 3. Workspace promotion & deletion gates (Attacks D & E)
# ---------------------------------------------------------------------------


@pytest.fixture
def strict_db(tmp_path: Path) -> Path:
    db = tmp_path / "strict.sqlite"
    ged = tmp_path / "synthetic.ged"
    ged.write_text(SYNTHETIC_GEDCOM, encoding="utf8")
    ws.init_workspace(db)
    import_gedcom(db, ged)
    return db


def test_workspace_blocks_authored_tree_promoted_as_verified_primary_record(strict_db: Path) -> None:
    """Attack E: An authored online tree citation cannot back primary_record or verified link_parent."""
    tree_ev = ws.record_gps_assertion(
        strict_db,
        "E000001",
        claim_type="parent",
        value="Orin Vale",
        source_citation="Copied public family tree #99 (unsourced)",
        reasoning="Logged copied tree as an unverified search lead only.",
        source_type="authored",
        information_type="secondary",
        evidence_type="direct",
        status="candidate",
        basis="unverified",
        reviewer="agent-alpha",
    )
    tree_cid = tree_ev["citation_id"]

    with pytest.raises(ValueError, match="authored"):
        ws.propose_edit(
            strict_db,
            {
                "operations": [
                    {
                        "op": "link_parent",
                        "child_id": "E000001",
                        "parent_id": "E000002",
                        "parent_kind": "biological",
                        "status": "verified",
                        "basis": "primary_record",
                        "citations": [tree_cid],
                    }
                ]
            },
            reasoning="Attempting to promote copied tree as primary.",
            evidence_refs=[tree_cid],
            proposer_id="agent-alpha",
            proposer_kind="agent",
        )

    # Derivative index alone also cannot claim basis='primary_record'
    deriv_ev = ws.record_gps_assertion(
        strict_db,
        "E000001",
        claim_type="parent",
        value="Orin Vale",
        source_citation="Millwick online birth index transcript, 1842",
        reasoning="Logged derivative index entry.",
        source_type="derivative",
        information_type="secondary",
        evidence_type="direct",
        status="likely",
        basis="derivative_index",
        reviewer="agent-alpha",
    )
    with pytest.raises(ValueError, match="original"):
        ws.propose_edit(
            strict_db,
            {
                "operations": [
                    {
                        "op": "link_parent",
                        "child_id": "E000001",
                        "parent_id": "E000002",
                        "parent_kind": "biological",
                        "status": "verified",
                        "basis": "primary_record",
                        "citations": [deriv_ev["citation_id"]],
                    }
                ]
            },
            reasoning="Attempting to claim derivative index is primary_record.",
            evidence_refs=[deriv_ev["citation_id"]],
            proposer_id="agent-alpha",
            proposer_kind="agent",
        )

    # Chronologically impossible biological parent (Bram born 1860 > Fenn born 1842) blocked too
    orig_ev = ws.record_gps_assertion(
        strict_db,
        "E000001",
        claim_type="parent",
        value="Bram Alder",
        source_citation="Millwick Parish Register 1842, p. 9 (original scan)",
        reasoning="Testing impossible chronology guard.",
        source_type="original",
        information_type="primary",
        evidence_type="direct",
        status="candidate",
        basis="primary_record",
        reviewer="agent-alpha",
    )
    with pytest.raises(ValueError, match="(?i)chronolog"):
        ws.propose_edit(
            strict_db,
            {
                "operations": [
                    {
                        "op": "link_parent",
                        "child_id": "E000001",
                        "parent_id": "E000004",
                        "parent_kind": "biological",
                        "status": "verified",
                        "basis": "primary_record",
                        "citations": [orig_ev["citation_id"]],
                    }
                ]
            },
            reasoning="Impossible biological chronology.",
            evidence_refs=[orig_ev["citation_id"]],
            proposer_id="agent-alpha",
            proposer_kind="agent",
        )

    # Case/whitespace obfuscation ('VERIFIED', 'PRIMARY_RECORD') MUST NOT bypass authored-source guard
    with pytest.raises(ValueError, match="authored"):
        ws.propose_edit(
            strict_db,
            {
                "operations": [
                    {
                        "op": "link_parent",
                        "child_id": "E000001",
                        "parent_id": "E000002",
                        "parent_kind": "biological",
                        "status": "  VERIFIED ",
                        "basis": " PRIMARY_RECORD ",
                        "citations": [tree_cid],
                    }
                ]
            },
            reasoning="Trying uppercase bypass on authored tree.",
            evidence_refs=[tree_cid],
            proposer_id="agent-alpha",
            proposer_kind="agent",
        )

    # Multi-op ordering bypass: update_citation -> authored + link_parent MUST be caught at finalization
    with pytest.raises(ValueError, match="authored"):
        ws.propose_edit(
            strict_db,
            {
                "operations": [
                    {
                        "op": "update_citation",
                        "citation_id": orig_ev["citation_id"],
                        "source_citation": "Reclassified as unsourced copied family tree",
                        "source_type": "authored",
                    },
                    {
                        "op": "link_parent",
                        "child_id": "E000001",
                        "parent_id": "E000002",
                        "parent_kind": "biological",
                        "status": "verified",
                        "basis": "primary_record",
                        "citations": [orig_ev["citation_id"]],
                    },
                ]
            },
            reasoning="Trying to downgrade citation to authored in same delta.",
            evidence_refs=[orig_ev["citation_id"]],
            proposer_id="agent-alpha",
            proposer_kind="agent",
        )

    # Chronology error MUST NOT leak raw birth years, and multi-op [link_parent, update_entity] MUST be caught
    with pytest.raises(ValueError, match=r"^Chronologically impossible biological parent link\.$"):
        ws.propose_edit(
            strict_db,
            {
                "operations": [
                    {
                        "op": "link_parent",
                        "child_id": "E000001",
                        "parent_id": "E000002",
                        "parent_kind": "biological",
                        "status": "verified",
                        "basis": "primary_record",
                        "citations": [orig_ev["citation_id"]],
                    },
                    {"op": "update_entity", "entity_id": "E000002", "changes": {"birth_year": 1860}},
                ]
            },
            reasoning="Trying to break chronology via trailing update_entity.",
            evidence_refs=[orig_ev["citation_id"]],
            proposer_id="agent-alpha",
            proposer_kind="agent",
        )

    # multi_source_corroborated with only 1 non-authored citation (plus 1 authored tree) MUST be refused
    with pytest.raises(ValueError, match="2 distinct non-authored"):
        ws.propose_edit(
            strict_db,
            {
                "operations": [
                    {
                        "op": "link_parent",
                        "child_id": "E000001",
                        "parent_id": "E000002",
                        "parent_kind": "biological",
                        "status": "verified",
                        "basis": "multi_source_corroborated",
                        "citations": [orig_ev["citation_id"], tree_cid],
                    }
                ]
            },
            reasoning="Trying to pad multi_source_corroborated with a copied tree.",
            evidence_refs=[orig_ev["citation_id"], tree_cid],
            proposer_id="agent-alpha",
            proposer_kind="agent",
        )


def test_workspace_blocks_agent_self_approval_and_unfounded_verified_unlink(strict_db: Path) -> None:
    """Attack D: Agent cannot self-approve, and verified link cannot be deleted without new refuting evidence."""
    orig1 = ws.record_gps_assertion(
        strict_db,
        "E000001",
        claim_type="parent",
        value="Orin Vale",
        source_citation="Millwick Parish Baptism Register, 1842, folio 9 (original)",
        reasoning="Primary baptismal register naming Orin Vale as father.",
        source_type="original",
        information_type="primary",
        evidence_type="direct",
        status="documented",
        basis="primary_record",
        reviewer="human-reviewer",
    )["citation_id"]

    # Agent proposes valid verified link backed by original record
    prop = ws.propose_edit(
        strict_db,
        {
            "operations": [
                {
                    "op": "link_parent",
                    "child_id": "E000001",
                    "parent_id": "E000002",
                    "parent_kind": "biological",
                    "status": "verified",
                    "basis": "primary_record",
                    "citations": [orig1],
                }
            ]
        },
        reasoning="Original baptismal register names Orin Vale as father of Fenn Vale.",
        evidence_refs=[orig1],
        proposer_id="agent-alpha",
        proposer_kind="agent",
    )

    # Self-approval by same agent (even with casing/whitespace obfuscation) MUST fail
    with pytest.raises(ValueError, match="self|own proposal|independent"):
        ws.approve_proposal(
            strict_db,
            prop["proposal_id"],
            reviewer="  AGENT-ALPHA ",
            reasoning="Attempting self-approval.",
        )

    # Independent human reviewer approves promotion
    approved = ws.approve_proposal(
        strict_db,
        prop["proposal_id"],
        reviewer="human-reviewer",
        reasoning="Independently verified original register scan.",
    )
    assert approved["ok"] is True

    # Find the created relationship ID for Fenn -> Orin
    rel_row = _rows(
        strict_db,
        "SELECT rel_id, status FROM relationships WHERE child_entity_id='E000001' AND parent_entity_id='E000002' AND active=1",
    )[0]
    rel_id = rel_row["rel_id"]
    assert rel_row["status"] == "verified"

    # Attempt to unlink verified link using EV..., R..., or authored citation MUST be blocked!
    authored_refute = ws.record_gps_assertion(
        strict_db,
        "E000002",
        claim_type="estate_heirs",
        value="no issue",
        source_citation="Unsourced public tree claiming no issue",
        reasoning="Unsourced authored tree note.",
        source_type="authored",
        information_type="secondary",
        evidence_type="direct",
        status="candidate",
        basis="unverified",
        reviewer="human-reviewer",
    )["citation_id"]
    for bad_ref in (orig1, approved["event_id"], "R000001", authored_refute):
        with pytest.raises(ValueError, match="refut"):
            ws.propose_edit(
                strict_db,
                {"operations": [{"op": "unlink_parent", "rel_id": rel_id}]},
                reasoning="Trying to delete verified parent without an original/derivative refuting citation.",
                evidence_refs=[bad_ref],
                proposer_id="agent-alpha",
                proposer_kind="agent",
            )

    # Also verify editing an already-linked biological parent's birth_year into impossibility is blocked
    with pytest.raises(ValueError, match=r"^Chronologically impossible biological parent link\.$"):
        ws.propose_edit(
            strict_db,
            entity_id="E000002",
            changes={"birth_year": 1835},
            reasoning="Trying to edit linked biological father to age 7 at child's birth.",
            evidence_refs=[orig1],
            proposer_id="agent-alpha",
            proposer_kind="agent",
        )

    # Add a grandchild below Mira (E000003) to verify multi-generation BFS affected_descendants == 2
    gc_prop = ws.propose_edit(
        strict_db,
        {
            "operations": [
                {"op": "add_person", "name": "Tessa Alder", "birth_year": 1892},
                {"op": "link_parent", "child_id": "E000006", "parent_id": "E000003", "parent_kind": "biological"},
            ]
        },
        reasoning="Add fictional grandchild to verify multi-generation descendant count.",
        evidence_refs=[orig1],
        proposer_id="human-reviewer",
        proposer_kind="human",
    )
    assert ws.approve_proposal(strict_db, gc_prop["proposal_id"], reviewer="human-reviewer", reasoning="Approved")["ok"]

    # Record a NEW refuting original record (proving namesake conflation)
    refute_cid = ws.record_gps_assertion(
        strict_db,
        "E000002",
        claim_type="estate_heirs",
        value="no issue",
        source_citation="Millwick Probate Court Will Book 4, 1878, p. 22 (original)",
        reasoning="Probate affidavit proves this Orin Vale died unmarried with no children.",
        source_type="original",
        information_type="primary",
        evidence_type="direct",
        status="documented",
        basis="primary_record",
        reviewer="human-reviewer",
    )["citation_id"]

    # Now unlink WITH new refuting evidence succeeds in staging and reports descendant blast radius
    del_prop = ws.propose_edit(
        strict_db,
        {"operations": [{"op": "unlink_parent", "rel_id": rel_id}]},
        reasoning="Original 1878 probate affidavit proves namesake Orin Vale died without issue.",
        evidence_refs=[refute_cid],
        proposer_id="agent-alpha",
        proposer_kind="agent",
    )
    diff = ws.diff_proposal(strict_db, del_prop["proposal_id"])
    removed = diff["removed"][0]
    assert removed["rel_id"] == rel_id
    assert removed["affected_descendants"] == 2  # Mira Alder (E000003) + grandchild Tessa Alder (E000006)

    # Agent still cannot self-approve the deletion
    with pytest.raises(ValueError, match="self|own proposal|independent"):
        ws.approve_proposal(strict_db, del_prop["proposal_id"], reviewer="agent-alpha", reasoning="Self-deleting")

    # Independent human approves deletion -> soft-deleted only, Mira (descendant) untouched, undoable!
    del_ev = ws.approve_proposal(
        strict_db,
        del_prop["proposal_id"],
        reviewer="human-reviewer",
        reasoning="Verified 1878 probate affidavit disproves namesake father link.",
    )
    assert del_ev["ok"] is True
    # Zero cascade delete: Fenn (E000001), Orin (E000002), and child Mira (E000003) remain active
    assert (
        _rows(strict_db, "SELECT count(*) AS n FROM entities WHERE entity_id IN ('E000001','E000002','E000003') AND active=1")[
            0
        ]["n"]
        == 3
    )
    # Link soft-deactivated (not hard-deleted)
    assert _rows(strict_db, "SELECT active FROM relationships WHERE rel_id=?", rel_id)[0]["active"] == 0
    # Reversible via undo_event
    undone = ws.undo_event(
        strict_db,
        del_ev["event_id"],
        reviewer="human-reviewer",
        reasoning="Reverting detachment after discovering second probate codicil.",
    )
    assert undone["ok"] is True
    assert _rows(strict_db, "SELECT active, status FROM relationships WHERE rel_id=?", rel_id)[0] == {
        "active": 1,
        "status": "verified",
    }
