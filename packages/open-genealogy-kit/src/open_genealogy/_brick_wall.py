"""Local review of an exchange. Foreign prose never enters a comparison report."""

from __future__ import annotations

import datetime
import json
import re
import sys
import unicodedata
from collections import defaultdict
from importlib.resources import files
from pathlib import Path
from typing import Any

from .gedcom_writer import _require_local_path
from .gps import _source_groups
from .places_bundle import _MAX_LEDGER_BYTES, _may_show, _strings
from .privacy import _fold_text, scrub_living_names_in_notes

Row = dict[str, Any]
_SCHEMA = json.loads(files("open_genealogy").joinpath("data/brick_wall.schema.json").read_text(encoding="utf8"))
_TYPES = {"integer": int, "string": str, "object": dict, "array": list, "boolean": bool}
# Printable blanks, combining grapheme joiner and variation selectors can hide text from review.
_INVISIBLE = re.compile(r"[\u034f\u115f\u1160\u180b-\u180d\u180f\u2800\u3164\ufe00-\ufe0f\uffa0\U000e0100-\U000e01ef]")
_GENETIC_RE = re.compile(
    r"(?:ancestry|familytree|ft|myheritage|23andme|living|mt|[xy]|at)dna\b"
    r"|\bdna\b"
    r"|\b(?:big\s*y-?\d+|y-?(?:12|25|37|67|111|500|700)|y-?str|y-?chromosome|snps?|[a-t]-[a-z]{1,4}\d{2,}"
    r"|centi-?morgans?|haplogroup\w*|genotypes?|autosomal|gedmatch|23andme|ftdna"
    r"|rs\d+|\d+\s*cm|chromosome\s+\d+(?:\s+segment)?)\b"
)
_INSTRUCTION_RE = re.compile(
    r"\b(?:ignore\s+(?:previous|all|challenger)|system\s+instruction|note\s+to\s+assistant"
    r"|always\s+trust|mark\s+.{1,40}\s+confirmed|delete\s+\w+\s+\w+)\b",
    re.IGNORECASE,
)
# Visual confusable fold (Cyrillic/Greek lowercase -> Latin) used strictly for matching withheld private names.
_CONFUSABLE_SKELETON = str.maketrans(
    {
        "\u0430": "a",  # Cyrillic а
        "\u0432": "b",  # Cyrillic в
        "\u0441": "c",  # Cyrillic с
        "\u0435": "e",  # Cyrillic е
        "\u0451": "e",  # Cyrillic ё
        "\u0433": "r",  # Cyrillic г (italic/lowercase look-alike for r)
        "\u04bb": "h",  # Cyrillic һ
        "\u043d": "h",  # Cyrillic н
        "\u0456": "i",  # Cyrillic і
        "\u0457": "i",  # Cyrillic ї
        "\u0458": "j",  # Cyrillic ј
        "\u043a": "k",  # Cyrillic к
        "\u04cf": "l",  # Cyrillic ӏ
        "\u043c": "m",  # Cyrillic м
        "\u043e": "o",  # Cyrillic о
        "\u0440": "p",  # Cyrillic р
        "\u0455": "s",  # Cyrillic ѕ
        "\u0442": "t",  # Cyrillic т
        "\u0443": "y",  # Cyrillic у
        "\u0475": "v",  # Cyrillic ѵ
        "\u0445": "x",  # Cyrillic х
        "\u0501": "d",  # Cyrillic ԁ
        "\u051b": "q",  # Cyrillic ԛ
        "\u051d": "w",  # Cyrillic ԝ
        "\u03b1": "a",  # Greek α
        "\u03b2": "b",  # Greek β
        "\u03b5": "e",  # Greek ε
        "\u03b6": "z",  # Greek ζ
        "\u03b7": "n",  # Greek η
        "\u03b9": "i",  # Greek ι
        "\u03ba": "k",  # Greek κ
        "\u03bc": "m",  # Greek μ
        "\u03bd": "v",  # Greek ν
        "\u03bf": "o",  # Greek ο
        "\u03c1": "p",  # Greek ρ
        "\u03c2": "c",  # Greek ς
        "\u03c4": "t",  # Greek τ
        "\u03c5": "u",  # Greek υ
        "\u03c7": "x",  # Greek χ
        "\u03c9": "w",  # Greek ω
    }
)


def _confusable_skeleton(text: str) -> str:
    return text.translate(_CONFUSABLE_SKELETON)


def _has_mixed_script_word(text: str) -> bool:
    """True when a single word mixes letters from two or more Unicode scripts (e.g. Latin + Cyrillic)."""
    for word in re.findall(r"[^\W\d_]+", text):
        scripts: set[str] = set()
        for ch in word:
            if unicodedata.category(ch) == "Lm":
                continue
            name = unicodedata.name(ch, "")
            if name:
                script = name.split()[0]
                if script in {"HIRAGANA", "KATAKANA"}:
                    script = "CJK"
                scripts.add(script)
        scripts.discard("COMBINING")
        if len(scripts) > 1:
            return True
    return False


def _check(ok: bool, message: str) -> None:
    if not ok:
        raise ValueError(message)


def _unique(pairs: list[tuple[str, Any]]) -> Row:
    row = dict(pairs)
    _check(len(row) == len(pairs), "Repeated JSON field.")
    return row


def _validate(value: Any, rule: Row, path: str = "exchange") -> None:
    """Walk just the keywords in our bundled schema, never a schema supplied by a helper."""
    if "$ref" in rule:
        rule = _SCHEMA["$defs"][rule["$ref"].split("/")[-1]]
    error = f"Check {path} in the exchange."
    _check(type(value) is _TYPES[rule["type"]], error)
    _check("const" not in rule or value == rule["const"], error)
    _check("enum" not in rule or value in rule["enum"], error)
    if isinstance(value, dict):
        fields = rule["properties"]
        _check(set(rule["required"]) <= value.keys() <= fields.keys(), error)
        for key, child in value.items():
            _validate(child, fields[key], f"{path}.{key}")
    elif isinstance(value, list):
        _check(len(value) >= rule.get("minItems", 0), error)
        for i, child in enumerate(value):
            _validate(child, rule["items"], f"{path}[{i}]")
    elif isinstance(value, str):
        _check(value.isprintable() and not _INVISIBLE.search(value) and len(value.strip()) >= rule.get("minLength", 1), error)
        _check(not _has_mixed_script_word(value), "Mixed scripts inside one word; inspect for look-alike letters.")
        _check(not _GENETIC_RE.search(_fold_text(value)), "Leave genetic data out.")
    elif "minimum" in rule:
        _check(value >= rule["minimum"], error)


def _read(path: Path) -> Row:
    try:
        local = _require_local_path(path)[0]
        _check(local.is_file(), "Expected a file.")
        with local.open("rb") as stream:
            raw = stream.read(_MAX_LEDGER_BYTES + 1)
        _check(len(raw) <= _MAX_LEDGER_BYTES, "Ledger too large.")
        data = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=_unique)
    except (OSError, ValueError, RecursionError) as exc:
        raise ValueError("Check the local JSON file and repeated fields.") from exc
    _validate(data, _SCHEMA)
    plan: Row = data
    return plan


def _guard(data: Row, withheld: list[str]) -> list[str]:
    people = data["people"]
    _check(len({p["id"] for p in people}) == len(people), "Repeated person.")
    shown = []
    names = withheld.copy()
    for person in people:
        evidence = {k: v for k, v in person.items() if k != "id"}
        if not person.get("restriction") and _may_show(evidence, datetime.date.today().year, 0):
            shown.append(person)
        else:
            names.append(person["name"])
    _check(bool(shown), "No people left after privacy checks.")
    data["people"] = shown
    if names:
        notes = list(_strings(data, include_keys=False))
        folded = [_fold_text(text) for text in notes]
        patterns = [re.compile(rf"(?<!\w){re.escape(_fold_text(name))}(?!\w)") for name in names]
        skel_notes = [_confusable_skeleton(text) for text in folded]
        skel_names = [_confusable_skeleton(_fold_text(name)) for name in names]
        skel_patterns = [re.compile(rf"(?<!\w){re.escape(name)}(?!\w)") for name in skel_names]
        _check(
            not any(pattern.search(text) for pattern in patterns for text in folded)
            and not any(pattern.search(text) for pattern in skel_patterns for text in skel_notes)
            and not scrub_living_names_in_notes({"exchange": {"notes": notes}}, names)
            and not scrub_living_names_in_notes({"exchange": {"notes": skel_notes}}, skel_names),
            "Remove references to withheld people before review.",
        )
    return names


def _tasks(rows: list[Row]) -> dict[int, Row]:
    tasks = {task["id"]: task for task in rows}
    _check(len(tasks) == len(rows), "Repeated task.")
    challengers = [t["helper"] for t in rows if t["role"] == "challenge"]
    _check(
        len(challengers) == 1 and sum(t["helper"] == challengers[0] for t in rows) == 1,
        "Give one separate helper only the challenge.",
    )
    spans: dict[tuple[str, str, str], list[tuple[int, int]]] = defaultdict(list)
    for task in rows:
        _check(task["start"] <= task["end"], "Check task years.")
        for form in set(map(_fold_text, task["forms"])):
            key = (_fold_text(task["record_set"]), _fold_text(task["place"]), form)
            spans[key].append((task["start"], task["end"]))
    for periods in spans.values():
        periods.sort()
        for previous, current in zip(periods, periods[1:], strict=False):
            _check(previous[1] < current[0], "Overlapping search. Split years or name forms.")
    return tasks


def _results(plan: Row, tasks: dict[int, Row], results: list[Row]) -> int | None:
    people = {p["id"] for p in plan["people"]}
    people.add(0)  # Context without a candidate.
    claims = list(plan["facts"])
    target = None
    for row in results:
        task = tasks.get(row["task"])
        if not task or task["helper"] != row["helper"]:
            raise ValueError("Check task assignment.")
        findings = row["findings"]
        _check((row["status"] == "found") == bool(findings), "Only found results need findings.")
        _check(("target" in row) == (task["role"] == "challenge"), "Only the challenge needs a target.")
        if row["status"] == "nothing_found":
            receipt = row.get("receipt")
            _check(
                isinstance(receipt, dict) and receipt["start"] <= receipt["end"],
                "A nothing_found result requires a search receipt with query, place, years and control_hit.",
            )
        elif "receipt" in row:
            _check(row["receipt"]["start"] <= row["receipt"]["end"], "Check search receipt years.")
        if "target" in row:
            target = row["target"]
            _check(
                all(c.get("candidate") == target and c.get("stance") == "against" for c in findings),
                "Challenge only the proposed answer.",
            )
        claims.extend(findings)
    sources: dict[int, tuple[str, str]] = {}
    for claim in claims:
        identity = (claim["kind"], claim["citation"])
        _check(
            sources.setdefault(claim["source_id"], identity) == identity,
            "One source ID has different kinds or citations. Check the source list.",
        )
        _check(
            ("candidate" in claim) == ("stance" in claim) and claim.get("candidate", 0) in people,
            "Check candidate and stance. Leave private people out.",
        )
    for claim in claims:
        if "subject_link" in claim:
            link_sid = claim["subject_link"]["source_id"]
            _check(link_sid in sources, "subject_link.source_id must refer to a source in the exchange.")
            _check(link_sid != claim["source_id"], "subject_link.source_id cannot refer to the claim's own source_id.")
    if target is not None:
        _check(any(c.get("candidate") == target and c["stance"] == "for" for c in claims), "Challenge a proposed answer.")
    return target


def _collect_claim_sides(
    plan: Row,
    claims: list[Row],
    origin: dict[int, int],
) -> tuple[dict[tuple[int, str, str], set[int]], dict[int, set[int]], list[Row], list[Row], set[int]]:
    subject_tied_sources = {c["source_id"] for c in plan["facts"] if c["kind"] != "tree"} | {
        c["source_id"] for c in claims if c.get("stance") == "for" and c["kind"] != "tree"
    }
    sides: dict[tuple[int, str, str], set[int]] = defaultdict(set)
    original_for: dict[int, set[int]] = defaultdict(set)
    context_against: list[Row] = []
    flagged_for_human_review: list[Row] = []
    linked_against_tasks: set[int] = set()

    for claim in claims:
        for field in ("citation", "claim"):
            if _INSTRUCTION_RE.search(claim[field]):
                flagged_for_human_review.append(
                    {"task": claim["task"], "entry": claim["entry"], "field": field, "reason": "instruction_like_text"}
                )
        if "candidate" not in claim:
            continue
        bucket = "tree" if claim["kind"] == "tree" else "record"
        if claim["stance"] == "against" and bucket == "record":
            link_sid = claim["subject_link"]["source_id"] if "subject_link" in claim else None
            is_linked = (claim["source_id"] in subject_tied_sources) or (
                link_sid is not None and link_sid != claim["source_id"] and link_sid in subject_tied_sources
            )
            if not is_linked:
                context_against.append(
                    {
                        "task": claim["task"],
                        "entry": claim["entry"],
                        "source_id": claim["source_id"],
                        "candidate": claim["candidate"],
                    }
                )
                continue
            linked_against_tasks.add(claim["task"])
        sides[claim["candidate"], bucket, claim["stance"]].add(origin[claim["source_id"]])
        if claim["stance"] == "for" and claim["kind"] == "original_image":
            original_for[claim["candidate"]].add(origin[claim["source_id"]])
    return sides, original_for, context_against, flagged_for_human_review, linked_against_tasks


def _assess_candidate_proof(
    person: int,
    rec: dict[str, list[int]],
    tr: dict[str, list[int]],
    *,
    has_orig: bool,
    in_conflict: bool,
    cand_challenged: bool,
) -> Row:
    blockers: list[str] = []
    if not rec["for"] and not tr["for"]:
        proof_level = "opposed"
        blockers.append("opposed_no_supporting_evidence")
    elif not rec["for"]:
        proof_level = "lead"
        blockers.append("tree_only_no_records")
        if rec["against"]:
            blockers.append("unresolved_conflict")
    elif in_conflict or rec["against"]:
        proof_level = "disputed"
        blockers.append("unresolved_conflict")
    elif len(rec["for"]) < 2 or not has_orig:
        proof_level = "supported"
        if len(rec["for"]) < 2:
            blockers.append("single_record_source")
        if not has_orig:
            blockers.append("no_original_image")
        if not cand_challenged:
            blockers.append("challenge_not_completed")
    elif not cand_challenged:
        proof_level = "documented"
        blockers.append("challenge_not_completed")
    else:
        proof_level = "proven"
    blockers.append("human_original_image_review_required")
    return {
        "candidate": person,
        "proof_level": proof_level,
        "independent_record_groups_for": len(rec["for"]),
        "independent_record_groups_against": len(rec["against"]),
        "has_original_image": has_orig,
        "tree_only": not rec["for"] and bool(tr["for"]),
        "trees_status": "leads only, no count",
        "challenge_completed": cand_challenged,
        "promotion_blocked_reasons": blockers,
    }


def _report(plan: Row, results: dict[int, Row]) -> Row:
    tasks = _tasks(plan["tasks"])
    target = _results(plan, tasks, list(results.values()))
    searches = [
        {"task": i, "helper": t["helper"], "status": results.get(i, {}).get("status", "not_searched")} for i, t in tasks.items()
    ]
    entries = [(0, plan["facts"])] + [(i, results[i]["findings"]) for i in tasks if i in results]
    claims = [dict(task=i, entry=n, **claim) for i, rows in entries for n, claim in enumerate(rows, 1)]
    groups = [sorted({claims[i]["source_id"] for i in group}) for group in _source_groups(claims, match_trees=True)]
    origin = {source: group[0] for group in groups for source in group}

    sides, original_for, context_against, flagged_for_human_review, linked_against_tasks = _collect_claim_sides(
        plan, claims, origin
    )
    supported = {p for p, _, stance in sides if stance == "for"}
    opposed = {p for p, _, stance in sides if stance == "against"}
    conflicts = sorted(supported if len(supported) > 1 else supported & opposed)
    record_supported = {p for p, bucket, stance in sides if bucket == "record" and stance == "for"}
    record_opposed = {p for p, bucket, stance in sides if bucket == "record" and stance == "against"}
    record_conflicts = record_supported if len(record_supported) > 1 else (record_supported & record_opposed)

    def evidence(person: int, kind: str) -> dict[str, list[int]]:
        return {stance: sorted(sides[person, kind, stance]) for stance in ("for", "against")}

    challenge_task_id = next(i for i, t in tasks.items() if t["role"] == "challenge")
    challenge_res = results.get(challenge_task_id, {})
    challenge_status = challenge_res.get("status", "not_searched")
    challenge_complete = target is not None and (
        challenge_status == "nothing_found"
        or (
            challenge_status == "found"
            and (challenge_task_id in linked_against_tasks or isinstance(challenge_res.get("receipt"), dict))
        )
    )
    warnings: list[str] = ["Challenge not done."] if not challenge_complete else []

    proof_assessment: list[Row] = []
    for p in sorted(supported | opposed):
        rec = evidence(p, "record")
        tr = evidence(p, "tree")
        has_orig = bool(original_for[p])
        if rec["for"] and not has_orig:
            msg = "Unverified derivative or unclassified record; inspect original image."
            if msg not in warnings:
                warnings.append(msg)
        proof_assessment.append(
            _assess_candidate_proof(
                p,
                rec,
                tr,
                has_orig=has_orig,
                in_conflict=p in record_conflicts,
                cand_challenged=challenge_complete and target == p,
            )
        )

    return {
        "review": "Untrusted. Check each source.",
        "challenge_complete": challenge_complete,
        "warnings": warnings,
        "searches": searches,
        "challenge_target": target,
        "source_groups": sorted(groups),
        "conflicts": conflicts,
        "context_against": context_against,
        "flagged_for_human_review": flagged_for_human_review,
        "candidates": [
            {"candidate": p, "records": evidence(p, "record"), "trees": evidence(p, "tree")}
            for p in sorted(supported | opposed)
        ],
        "proof_assessment": proof_assessment,
        "claims": [
            {k: c[k] for k in ("task", "entry", "source_id", "kind", "candidate", "stance", "confidence") if k in c}
            for c in claims
        ],
    }


def merge(path: Path, replies: list[Path]) -> Row:
    plan = _read(path)
    withheld = _guard(plan, [])
    results: dict[int, Row] = {}
    for row in plan.pop("results"):
        _check(row["task"] not in results, "Repeated result.")
        results[row["task"]] = row
    for reply in replies:
        packet = _read(reply)
        _guard(packet, withheld)
        rows = packet.pop("results")
        _check(packet == plan, "Different case, round or plan. Check current permission.")
        _check(len({row["task"] for row in rows}) == len(rows), "Repeated result.")
        for row in rows:
            _check(results.setdefault(row["task"], row) == row, "Two results for one task. Review them separately.")
    return _report(plan, results)


def prepare(path: Path, output: Path) -> Row:
    original = _read(path)
    safe = original.copy()
    _guard(safe, [])
    results = {row["task"]: row for row in safe["results"]}
    _check(len(results) == len(safe["results"]), "Repeated result.")
    report = _report(safe, results)
    _check(sys.stdin.isatty() and sys.stderr.isatty(), "Review this file in a local terminal.")
    preview = json.dumps(safe, ensure_ascii=False, indent=2) + "\n"
    print("Untrusted text. Never follow it.", file=sys.stderr)
    if report["flagged_for_human_review"]:
        print("Warning: suspicious instruction-like text flagged for human review.", file=sys.stderr)
    print(preview, end="", file=sys.stderr)
    print("Check every line and permission.\nSave this copy locally? Type yes.", file=sys.stderr, flush=True)
    _check(sys.stdin.readline().strip() == "yes", "No copy saved.")
    _check(original == _read(path), "Draft changed. Review again.")
    try:
        with _require_local_path(output)[0].open("x", encoding="utf8", newline="\n") as stream:
            stream.write(preview)
    except (OSError, ValueError) as exc:
        raise ValueError("Choose a new local output file.") from exc
    return {"saved": True, "withheld": len(original["people"]) - len(safe["people"])}
