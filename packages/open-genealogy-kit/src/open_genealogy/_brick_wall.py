"""Local review of an exchange. Foreign prose never enters a comparison report."""

from __future__ import annotations

import datetime
import json
import re
import sys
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
        _check(
            not re.search(
                r"\b(?:(?:mt|[xy]|at)?dna|centimorgans?|haplogroup\w*|genotypes?|rs\d+|\d+\s*cm)\b", _fold_text(value)
            ),
            "Leave genetic data out.",
        )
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
        patterns = (re.compile(rf"(?<!\w){re.escape(_fold_text(name))}(?!\w)") for name in names)
        _check(
            not any(pattern.search(text) for pattern in patterns for text in folded)
            and not scrub_living_names_in_notes({"exchange": {"notes": notes}}, names),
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
    if target is not None:
        _check(any(c.get("candidate") == target and c["stance"] == "for" for c in claims), "Challenge a proposed answer.")
    return target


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
    sides: dict[tuple[int, str, str], set[int]] = defaultdict(set)
    for claim in claims:
        if "candidate" in claim:
            sides[claim["candidate"], claim["kind"], claim["stance"]].add(origin[claim["source_id"]])
    supported = {p for p, _, stance in sides if stance == "for"}
    opposed = {p for p, _, stance in sides if stance == "against"}
    conflicts = sorted(supported if len(supported) > 1 else supported & opposed)

    def evidence(person: int, kind: str) -> dict[str, list[int]]:
        return {stance: sorted(sides[person, kind, stance]) for stance in ("for", "against")}

    return {
        "review": "Untrusted. Check each source.",
        "searches": searches,
        "challenge_target": target,
        "source_groups": sorted(groups),
        "conflicts": conflicts,
        "candidates": [
            {"candidate": p, "records": evidence(p, "record"), "trees": evidence(p, "tree")}
            for p in sorted(supported | opposed)
        ],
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
    _report(safe, results)
    _check(sys.stdin.isatty() and sys.stderr.isatty(), "Review this file in a local terminal.")
    preview = json.dumps(safe, ensure_ascii=False, indent=2) + "\n"
    print("Untrusted text. Never follow it.", file=sys.stderr)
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
