"""Compile a workspace delta without writing. Only reviewed, typed changes can be applied."""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass, field
from typing import Any

from ._workspace_research import _json, citation_values, entity, grade, references, required
from .epistemic import (
    _HIGH_STATUSES,
    RESEARCH_STAGES,
    _biological_chronology_issue,
    _biological_chronology_warning,
    _refuse_unknown_fields,
    _would_create_parent_cycle,
)
from .gedcom import _NEGATIVE_MARKERS, _split_name, parse_gedcom, parse_genealogy_date
from .privacy import _FamilyLinks, redact_person

_PERSON_FIELDS = {"name", "given_name", "surname", "sex", "birth_year", "death_year", "research_status"}
_LIFE_FIELDS = {"birth", "birth_year", "christening", "death", "death_year", "burial", "cremation", "events"}
_EVENT_TAGS = {
    "birth": "BIRT",
    "death": "DEAT",
    "christening": "CHR",
    "burial": "BURI",
    "cremation": "CREM",
    "marriage": "MARR",
    "divorce": "DIV",
}
_REL_FIELDS = {"parent_kind", "status", "basis", "citations"}
_CITATION_FIELDS = (
    "source_type",
    "fields_json",
    "formatted_footnote",
    "formatted_short_note",
    "formatted_bibliography",
    "missing_fields_json",
)


def _event(person: dict[str, Any], event_type: str, changes: dict[str, Any]) -> None:
    """Keep the preferred event, year shorthand, and event list consistent."""
    _refuse_unknown_fields("event", changes, ("date", "place", "value"))
    old = person.get(event_type)
    event = {
        **(
            old
            or {
                "tag": _EVENT_TAGS[event_type],
                "value": "",
                "place": "",
                "date": "",
                "restriction": "",
                "sources": [],
                "notes": [],
            }
        ),
        **{k: required(v, k) for k, v in changes.items()},
    }
    date = parse_genealogy_date(event["date"]) if event["date"] else None
    if "date" in changes and (date is None or not date["valid"]):
        raise ValueError("Use a valid GEDCOM event date.")
    if not event["date"] and not event["place"] and not event["value"]:
        raise ValueError("Provide an event date, place or value.")
    occurred = event["value"].upper() not in _NEGATIVE_MARKERS and bool(
        event["value"].upper() == "Y" or event["date"] or event["place"]
    )
    event.update(date_parsed=date, year=date["gregorian_start_year"] if date else None, occurred=occurred)
    person[event_type] = event
    if event_type in {"marriage", "divorce"}:
        return
    if event_type in {"birth", "death"}:
        person[event_type + "_year"] = event["year"] if event["occurred"] else None
    events = list(person.get("events", []))
    if old and old in events:
        events[events.index(old)] = event
    else:
        events.append(event)
    person["events"] = events


def _person_fields(person: dict[str, Any], changes: dict[str, Any]) -> None:
    _refuse_unknown_fields("person", changes, _PERSON_FIELDS)
    original_name = person.get("name")
    # Replaying sorted JSON at approval must build the same event order as staging.
    for key, value in sorted(changes.items()):
        if key in {"birth_year", "death_year"}:
            if type(value) is not int or not 1 <= value <= 9999:
                raise ValueError("A year must be a positive integer from 1 to 9999.")
            _event(person, key.removesuffix("_year"), {"date": f"{value:04d}"})
        else:
            value = required(value, key)
            if key == "sex" and value not in ("M", "F", "X", "U"):
                raise ValueError("Use a GEDCOM sex code M, F, X or U.")
            if key == "research_status" and value not in RESEARCH_STAGES:
                raise ValueError("Invalid research_status.")
            person[key] = value
    if "name" in changes:
        display, given, surname = _split_name(person["name"])
        if not display:
            raise ValueError("Provide a name.")
        for part, expected in (("given_name", given), ("surname", surname)):
            if part in changes and person[part] != expected:
                raise ValueError(f"{part} does not match the edited name.")
        if display != original_name:
            person["name"], person["given_name"], person["surname"] = display, given, surname
            public = person.get("public")
            if isinstance(public, dict):
                person["public"] = {**public, "name": display, "given_name": given, "surname": surname}
        else:
            # Unchanged display name: keep existing explicit parts unless changes supplied them.
            person["name"] = display


def _updates(op: dict[str, Any], keys: set[str]) -> dict[str, Any]:
    if "changes" in op:
        _refuse_unknown_fields("operation", op, keys | {"op", "changes"})
        if not isinstance(op["changes"], dict) or not op["changes"]:
            raise ValueError("changes must be a non-empty object.")
        return op["changes"]
    return {k: v for k, v in op.items() if k not in keys | {"op"}}


def _relationship_fields(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "parent_kind": row["parent_kind"],
        "status": row["status"],
        "basis": row["basis"],
        "citations": json.loads(row["citation_ids_json"]),
    }


@dataclass
class Plan:
    db: sqlite3.Connection
    changes: list[dict[str, Any]] = field(default_factory=list)
    entities: set[str] = field(default_factory=set)
    assertions: set[str] = field(default_factory=set)
    citations: set[str] = field(default_factory=set)
    grades: list[dict[str, Any]] = field(default_factory=list)
    warnings: list[dict[str, str]] = field(default_factory=list)
    allocations: list[tuple[str, str]] = field(default_factory=list)
    unlinked_high_confidence: list[tuple[str, str, list[str]]] = field(default_factory=list)
    _citation_types: dict[str, str] = field(default_factory=dict)
    _staged_rel_checks: list[tuple[str, str, str, str, str, list[str]]] = field(default_factory=list)
    _people: dict[str, dict[str, Any]] = field(default_factory=dict)
    _parents: dict[str, dict[str, Any]] | None = None
    _counters: dict[str, int] = field(default_factory=dict)
    _targets: set[tuple[str, ...]] = field(default_factory=set)

    def allocate(self, prefix: str) -> str:
        # Preview only. Allocate for real under the approval lock after checking the revision.
        if prefix not in self._counters:
            row = self.db.execute("SELECT last_number FROM id_counters WHERE prefix=?", (prefix,)).fetchone()
            self._counters[prefix] = row[0] if row else 0
        self._counters[prefix] += 1
        key = f"{prefix}{self._counters[prefix]:06d}"
        self.allocations.append((prefix, key))
        return key

    def once(self, *key: str) -> None:
        if key in self._targets:
            raise ValueError("Repeated edit of the same record in a delta.")
        self._targets.add(key)

    def person(self, key: str, kind: str = "INDI") -> dict[str, Any]:
        if not key.startswith("F" if kind == "FAM" else "E"):
            raise ValueError("An event or relationship has the wrong entity kind.")
        if key not in self._people:
            row = entity(self.db, key, kind)
            self._people[key] = {**json.loads(row["canonical_json"]), "research_status": row["research_status"]}
        return self._people[key]

    def edit_person(self, op: dict[str, Any]) -> None:
        action = op["op"]
        if action == "add_person":
            key = self.allocate("E")
            old = {}
            updated: dict[str, Any] = {
                "name": "",
                "given_name": "",
                "surname": "",
                "sex": "",
                "birth": None,
                "death": None,
                "birth_year": None,
                "death_year": None,
                "events": [],
                "research_status": "extend",
            }
            _person_fields(updated, _updates(op, set()))
            required(updated["name"], "name")
        else:
            key = required(op.get("entity_id"), "entity_id")
            if action == "update_entity":
                old = self.person(key)
                updated = old.copy()
                _person_fields(updated, _updates(op, {"entity_id"}))
            else:
                event_type = required(op.get("event_type"), "event_type")
                if event_type not in _EVENT_TAGS:
                    raise ValueError("Unsupported event_type.")
                old = self.person(key, "FAM" if event_type in {"marriage", "divorce"} else "INDI")
                if (action == "add_event") == bool(old.get(event_type)):
                    raise ValueError("Use add_event for a missing event or update_event for an existing event.")
                updated = old.copy()
                _event(updated, event_type, _updates(op, {"entity_id", "event_type"}))
        # Preserve the distinction between a missing field and a JSON null on undo.
        fields = sorted(k for k in updated if k not in old or updated[k] != old[k])
        if not fields:
            raise ValueError("The edit would not change any fields.")
        self._people[key] = updated
        self.entities.add(key)
        self.changes.append(
            {
                "kind": "entity",
                "entity_id": key,
                "before": {k: old[k] for k in fields if k in old} if old else None,
                "after": {k: updated[k] for k in fields},
            }
        )

    def edit_relationship(self, op: dict[str, Any]) -> None:
        if self._parents is None:
            self._parents = {}
            for child, parent, kind in self.db.execute(
                "SELECT child_entity_id, parent_entity_id, parent_kind FROM relationships WHERE active=1"
            ):
                self._parents.setdefault(child, {"parents": []})["parents"].append({"parent_id": parent, "parent_kind": kind})
        old = None
        if op["op"] == "link_parent":
            rel_id = self.allocate("L")
            child = required(op.get("child_id"), "child_id")
            parent = required(op.get("parent_id"), "parent_id")
            self.person(child)
            self.person(parent)
            updates = _updates(op, {"child_id", "parent_id"})
        else:
            rel_id = required(op.get("rel_id"), "rel_id")
            row = self.db.execute("SELECT * FROM relationships WHERE rel_id=? AND active=1", (rel_id,)).fetchone()
            if not row:
                raise ValueError("Expected an active relationship.")
            child, parent = row["child_entity_id"], row["parent_entity_id"]
            old = _relationship_fields(row)
            self._parents[child]["parents"].remove({"parent_id": parent, "parent_kind": old["parent_kind"]})
            updates = _updates(op, {"rel_id"})
        self.once(rel_id)
        self.entities.update((child, parent))
        updated = None
        extra: dict[str, Any] = {}
        if op["op"] == "unlink_parent":
            _refuse_unknown_fields("unlink_parent", op, ("op", "rel_id"))
            assert old is not None
            children_by_parent: dict[str, set[str]] = {}
            for c_id, info in self._parents.items():
                for link in info["parents"]:
                    children_by_parent.setdefault(link["parent_id"], set()).add(c_id)
            seen_desc: set[str] = set()
            stack = list(children_by_parent.get(child, ()))
            while stack:
                cur = stack.pop()
                if cur not in seen_desc:
                    seen_desc.add(cur)
                    stack.extend(children_by_parent.get(cur, ()))
            extra["affected_descendants"] = len(seen_desc)
            if old["status"] in _HIGH_STATUSES:
                self.unlinked_high_confidence.append((rel_id, old["status"], list(old["citations"])))
        else:
            _refuse_unknown_fields("relationship", updates, _REL_FIELDS)
            values = {
                "status": "candidate",
                "basis": "unverified",
                "parent_kind": "unknown",
                "citations": [],
                **(old or {}),
                **updates,
            }
            refs = values["citations"]
            refs = [] if refs == [] else references(self.db, refs, citations_only=True)
            audit = grade(rel_id, values["status"], values["basis"], refs, values["parent_kind"])
            self._staged_rel_checks.append(
                (child, parent, audit["parent_kind"], audit["effective_status"], audit["basis"], list(refs))
            )
            self.grades.append(audit)
            self.citations.update(refs)
            updated = {
                "status": audit["effective_status"],
                "basis": audit["basis"],
                "parent_kind": audit["parent_kind"],
                "citations": refs,
            }
            parents = self._parents.setdefault(child, {"parents": []})["parents"]
            link = {"parent_id": parent, "parent_kind": audit["parent_kind"]}
            if link in parents or _would_create_parent_cycle(self._parents, child, parent):
                raise ValueError("Duplicate parent link or ancestry cycle.")
            parents.append(link)
            if old is not None and old["status"] in _HIGH_STATUSES and updated["status"] not in _HIGH_STATUSES:
                self.unlinked_high_confidence.append((rel_id, old["status"], list(old["citations"])))
        if updated == old:
            raise ValueError("The relationship would not change.")
        self.changes.append(
            {
                "kind": "relationship",
                "rel_id": rel_id,
                "child_id": child,
                "parent_id": parent,
                "before": old,
                "after": updated,
                **extra,
            }
        )

    def edit_citation(self, op: dict[str, Any]) -> None:
        if op["op"] == "update_citation":
            key = required(op.get("citation_id"), "citation_id")
            updates = _updates(op, {"citation_id"})
            _refuse_unknown_fields("citation", updates, ("source_citation", "source_type"))
            row = self.db.execute("SELECT * FROM citations WHERE citation_id=? AND active=1", (key,)).fetchone()
            if not row:
                raise ValueError("Expected an active citation.")
            self.once(key)
            old = {field: row[field] for field in _CITATION_FIELDS}
            src_text = (
                updates["source_citation"]
                if "source_citation" in updates
                else (json.loads(row["fields_json"]).get("footnote") or row["formatted_footnote"])
            )
            updated = citation_values(
                src_text,
                updates.get("source_type", row["source_type"]),
                preserve_unknown="source_type" not in updates,
            )
            if old == updated:
                raise ValueError("The citation would not change.")
            for assertion, person in self.db.execute(
                """SELECT a.assertion_id, a.entity_id FROM assertions a WHERE a.active=1 AND
                   (a.citation_id=? OR a.assertion_id IN
                   (SELECT assertion_id FROM assertion_citations WHERE citation_id=?))""",
                (key, key),
            ):
                self.assertions.add(assertion)
                self.entities.add(person)
            self._citation_types[key] = updated["source_type"]
            self.changes.append({"kind": "citation", "citation_id": key, "before": old, "after": updated})
        else:
            _refuse_unknown_fields(
                "attach_citation", op, ("op", "assertion_id", "citation_id", "source_citation", "source_type")
            )
            assertion = required(op.get("assertion_id"), "assertion_id")
            target = self.db.execute("SELECT * FROM assertions WHERE assertion_id=? AND active=1", (assertion,)).fetchone()
            if not target:
                raise ValueError("Expected an active assertion.")
            self.once(assertion)
            self.assertions.add(assertion)
            self.entities.add(target["entity_id"])
            if "citation_id" in op:
                if "source_citation" in op or "source_type" in op:
                    raise ValueError("Choose an existing citation_id or supply a new source_citation.")
                key = references(self.db, [op["citation_id"]], citations_only=True)[0]
                if self.db.execute(
                    "SELECT 1 FROM assertion_citations WHERE assertion_id=? AND citation_id=?", (assertion, key)
                ).fetchone():
                    raise ValueError("This citation is already attached.")
            else:
                key = self.allocate("C")
                updated = citation_values(op.get("source_citation"), op.get("source_type", "derivative"))
                self._citation_types[key] = updated["source_type"]
                self.changes.append({"kind": "citation", "citation_id": key, "before": None, "after": updated})
            self.changes.append(
                {
                    "kind": "assertion_citation",
                    "assertion_id": assertion,
                    "citation_id": key,
                    "before": None,
                    "after": {"primary": target["citation_id"] is None},
                }
            )
        self.citations.add(key)

    def _validate_rel_citations(self, status: str, basis: str, refs: list[str]) -> None:
        if not refs:
            return
        placeholders = ",".join("?" for _ in refs)
        db_types = {
            r["citation_id"]: r["source_type"]
            for r in self.db.execute(
                f"SELECT citation_id, source_type FROM citations WHERE citation_id IN ({placeholders}) AND active=1",
                refs,
            )
        }
        cit_types = {r: self._citation_types.get(r, db_types.get(r)) for r in refs}
        record_refs = [r for r in refs if cit_types.get(r) in {"original", "derivative"}]
        if status in _HIGH_STATUSES and not record_refs:
            raise ValueError("High-confidence relationship status cannot rest solely on authored or unclassified sources.")
        if basis == "primary_record" and not any(cit_types.get(r) == "original" for r in refs):
            raise ValueError("Basis 'primary_record' requires at least one 'original' source citation.")
        if basis == "multi_source_corroborated" and len(record_refs) < 2:
            raise ValueError("Basis 'multi_source_corroborated' requires at least 2 distinct non-authored citations.")

    def finalize_checks(self) -> None:
        """Re-check citation source_types and biological chronology against the finalized staged state."""
        for child, parent, parent_kind, status, basis, refs in self._staged_rel_checks:
            self._validate_rel_citations(status, basis, refs)
            if parent_kind == "biological":
                if _biological_chronology_issue(self.person(child), self.person(parent)):
                    raise ValueError("Chronologically impossible biological parent link.")
                if warn_msg := _biological_chronology_warning(self.person(child), self.person(parent)):
                    self.warnings.append(
                        {"code": "young_biological_parent_conflict", "severity": "warning", "message": warn_msg}
                    )

        # Re-check active relationships referencing any citation whose source_type changed in this delta.
        if self._citation_types:
            touched_rels = {c["rel_id"] for c in self.changes if c["kind"] == "relationship"}
            for row in self.db.execute("SELECT rel_id, status, basis, citation_ids_json FROM relationships WHERE active=1"):
                if row["rel_id"] in touched_rels:
                    continue
                refs = json.loads(row["citation_ids_json"])
                if any(r in self._citation_types for r in refs):
                    self._validate_rel_citations(row["status"], row["basis"], refs)

        # Also check existing active biological relationships for any entity whose dates were edited in this delta.
        edited_people = {c["entity_id"] for c in self.changes if c["kind"] == "entity" and c["entity_id"].startswith("E")}
        if edited_people:
            unlinked = {c["rel_id"] for c in self.changes if c["kind"] == "relationship" and c["after"] is None}
            placeholders = ",".join("?" for _ in edited_people)
            params = [*edited_people, *edited_people]
            for row in self.db.execute(
                f"SELECT rel_id, child_entity_id, parent_entity_id FROM relationships WHERE active=1 "
                f"AND parent_kind='biological' AND (child_entity_id IN ({placeholders}) OR parent_entity_id IN ({placeholders}))",
                params,
            ):
                if row["rel_id"] in unlinked:
                    continue
                if _biological_chronology_issue(self.person(row["child_entity_id"]), self.person(row["parent_entity_id"])):
                    raise ValueError("Chronologically impossible biological parent link.")
                if warn_msg := _biological_chronology_warning(
                    self.person(row["child_entity_id"]), self.person(row["parent_entity_id"])
                ):
                    self.warnings.append(
                        {"code": "young_biological_parent_conflict", "severity": "warning", "message": warn_msg}
                    )

    def all_unsourced_candidate_unlinks(self) -> bool:
        """True when every staged change unlinks a non-high-confidence relationship that has zero citations."""
        return bool(self.changes) and all(
            c["kind"] == "relationship"
            and c["after"] is None
            and c["before"] is not None
            and c["before"]["status"] not in _HIGH_STATUSES
            and not c["before"]["citations"]
            for c in self.changes
        )

    def diff(self) -> dict[str, Any]:
        return {
            "added": [c for c in self.changes if c["before"] is None],
            "modified": [c for c in self.changes if c["before"] is not None and c["after"] is not None],
            "removed": [c for c in self.changes if c["after"] is None],
            "epistemic_warnings": [*(issue for audit in self.grades for issue in audit["issues"]), *self.warnings],
        }

    def inverse(self) -> list[dict[str, Any]]:
        return [{**c, "before": c["after"], "after": c["before"]} for c in reversed(self.changes)]


def plan_edits(db: sqlite3.Connection, delta: dict[str, Any] | None) -> Plan:
    if not isinstance(delta, dict):
        raise ValueError("A workspace delta must be an object.")
    _refuse_unknown_fields("delta", delta, ("operations",))
    ops = delta.get("operations")
    if not isinstance(ops, list) or not ops:
        raise ValueError("delta.operations must be a non-empty list.")
    plan = Plan(db)
    for op in ops:
        if not isinstance(op, dict):
            raise ValueError("Each operation must be an object.")
        action = required(op.get("op"), "op")
        if action != op["op"]:
            raise ValueError("Invalid operation name.")
        if action in {"update_entity", "add_person", "add_event", "update_event"}:
            plan.edit_person(op)
        elif action in {"link_parent", "unlink_parent", "update_relationship"}:
            plan.edit_relationship(op)
        elif action in {"attach_citation", "update_citation"}:
            plan.edit_citation(op)
        else:
            raise ValueError("Unsupported workspace edit operation.")
    plan.finalize_checks()
    return plan


def _linked_record_mask(raw_node: str, gedcom_version: str) -> str | None:
    """Read a linked export's own evidence when no import-time mask was retained."""
    raw_text = json.loads(raw_node).get("raw_text")
    if not isinstance(raw_text, str):
        return "Living"
    tree = parse_gedcom(f"0 HEAD\n1 GEDC\n2 VERS {gedcom_version}\n{raw_text}\n0 TRLR\n")
    if len(tree.individuals) != 1:
        return "Living"
    view = redact_person(next(iter(tree.individuals.values())))
    return view["name"] if view["redacted"] else None


def _refresh_redaction(db: sqlite3.Connection, changed: dict[str, bool]) -> None:
    """Refresh edited people against the final family snapshot, keeping linked evidence."""
    individuals = {
        person_id: json.loads(canonical)
        for person_id, canonical in db.execute("SELECT entity_id, canonical_json FROM entities WHERE kind='INDI' AND active=1")
    }
    families = {
        family_id: json.loads(canonical)
        for family_id, canonical in db.execute("SELECT entity_id, canonical_json FROM entities WHERE kind='FAM' AND active=1")
    }
    seen_alive = _FamilyLinks(individuals, families).seen_alive
    for entity_id, life_changed in changed.items():
        if entity_id not in individuals:
            continue
        view = redact_person(individuals[entity_id], seen_alive=seen_alive.get(entity_id))
        canonical_mask = view["name"] if view["redacted"] else None
        records = db.execute(
            """SELECT r.record_id, r.redaction, r.raw_node_json, b.gedcom_version,
                      r.batch_id=e.created_batch_id AND r.origin_entity_id=e.entity_id AS original
               FROM import_records r JOIN import_batches b USING(batch_id) JOIN entities e USING(entity_id)
               WHERE r.entity_id=? AND r.active=1""",
            (entity_id,),
        ).fetchall()
        for record_id, cached, raw_node, version, original in records:
            # A reviewed life correction can supersede the source of the canonical record.
            # A linked export or a restricted record still contributes independent evidence.
            if cached == "Private":
                continue
            source_mask = cached
            if original and life_changed:
                source_mask = None
            elif not original and cached is None:
                source_mask = _linked_record_mask(raw_node, version)
            fresh = canonical_mask or source_mask if original else source_mask
            if fresh != cached:
                db.execute("UPDATE import_records SET redaction=? WHERE record_id=?", (fresh, record_id))


def _apply_entity(db: sqlite3.Connection, change: dict[str, Any], revision: str) -> bool:
    key, before, after = change["entity_id"], change["before"], change["after"]
    if before is None:
        person = after.copy()
        stage = person.pop("research_status")
        db.execute(
            "INSERT INTO entities(entity_id,kind,canonical_json,research_status,updated_rev) VALUES (?,'INDI',?,?,?)",
            (key, _json(person), stage, revision),
        )
        return False  # A new person has no linked import records.
    else:
        row = db.execute("SELECT * FROM entities WHERE entity_id=? AND active=1", (key,)).fetchone()
        if not row:
            raise ValueError("Missing active entity.")
        person = json.loads(row["canonical_json"])
        person["research_status"] = row["research_status"]
        if any(k not in person or person[k] != v for k, v in before.items()):
            raise ValueError("The entity no longer matches the reviewed change.")
        if after is None:
            db.execute("UPDATE entities SET deleted=1,updated_rev=? WHERE entity_id=? AND active=1", (revision, key))
            return False
        for field_name in before.keys() - after.keys():
            person.pop(field_name)
        person.update(after)
        stage = person.pop("research_status")
        db.execute(
            "UPDATE entities SET canonical_json=?,research_status=?,updated_rev=? WHERE entity_id=?",
            (_json(person), stage, revision, key),
        )
        return str(row["kind"]) == "INDI"


def _apply_relationship(db: sqlite3.Connection, change: dict[str, Any]) -> None:
    key, before, after = change["rel_id"], change["before"], change["after"]
    row = db.execute("SELECT * FROM relationships WHERE rel_id=?", (key,)).fetchone()
    if (before is not None and row is None) or (
        row is not None
        and (
            bool(row["active"]) != (before is not None)
            or row["child_entity_id"] != change["child_id"]
            or row["parent_entity_id"] != change["parent_id"]
            or _relationship_fields(row) != (before or after)
        )
    ):
        raise ValueError("The relationship no longer matches the reviewed change.")
    if after is None:
        db.execute("UPDATE relationships SET active=0 WHERE rel_id=? AND active=1", (key,))
        return
    args = (after["parent_kind"], after["status"], after["basis"], _json(after["citations"]), key)
    if row is None:
        db.execute(
            """INSERT INTO relationships(parent_kind,status,basis,citation_ids_json,rel_id,child_entity_id,parent_entity_id)
               VALUES (?,?,?,?,?,?,?)""",
            (*args, change["child_id"], change["parent_id"]),
        )
    else:
        db.execute("UPDATE relationships SET parent_kind=?,status=?,basis=?,citation_ids_json=?,active=1 WHERE rel_id=?", args)


def _apply_citation(db: sqlite3.Connection, change: dict[str, Any], event_id: str) -> None:
    key, before, after = change["citation_id"], change["before"], change["after"]
    if before is not None:
        row = db.execute("SELECT * FROM citations WHERE citation_id=? AND active=1", (key,)).fetchone()
        if row is None or any(row[k] != before[k] for k in _CITATION_FIELDS):
            raise ValueError("The citation no longer matches the reviewed change.")
    if after is None:
        db.execute("UPDATE citations SET active=0 WHERE citation_id=? AND active=1", (key,))
    elif before is None:
        db.execute(
            """INSERT INTO citations(citation_id,source_type,fields_json,formatted_footnote,formatted_short_note,
               formatted_bibliography,missing_fields_json,created_event_id) VALUES (?,?,?,?,?,?,?,?)""",
            (key, *(after[k] for k in _CITATION_FIELDS), event_id),
        )
    else:
        db.execute(
            """UPDATE citations SET source_type=?,fields_json=?,formatted_footnote=?,formatted_short_note=?,
               formatted_bibliography=?,missing_fields_json=? WHERE citation_id=? AND active=1""",
            (*(after[k] for k in _CITATION_FIELDS), key),
        )


def apply_changes(db: sqlite3.Connection, changes: list[dict[str, Any]], event: dict[str, str]) -> None:
    """Apply only the compiler's changes or the hash-verified inverse. No client-supplied SQL."""
    edited_people: dict[str, bool] = {}
    for change in changes:
        kind = change["kind"]
        if kind == "entity":
            if _apply_entity(db, change, event["current_revision"]):
                key, before, after = change["entity_id"], change["before"], change["after"]
                life_changed = any(before.get(field) != after.get(field) for field in _LIFE_FIELDS)
                edited_people[key] = edited_people.get(key, False) or life_changed
        elif kind == "relationship":
            _apply_relationship(db, change)
        elif kind == "citation":
            _apply_citation(db, change, event["event_id"])
        elif kind == "assertion_citation":
            aid, cid = change["assertion_id"], change["citation_id"]
            if change["after"] is None:
                deleted = db.execute("DELETE FROM assertion_citations WHERE assertion_id=? AND citation_id=?", (aid, cid))
                if deleted.rowcount != 1:
                    raise ValueError("The reviewed citation link is missing.")
                if change["before"]["primary"]:
                    updated = db.execute(
                        "UPDATE assertions SET citation_id=NULL WHERE assertion_id=? AND citation_id=? AND active=1",
                        (aid, cid),
                    )
                    if updated.rowcount != 1:
                        raise ValueError("The reviewed assertion has changed.")
            else:
                db.execute("INSERT INTO assertion_citations VALUES (?,?)", (aid, cid))
                if change["after"]["primary"]:
                    db.execute("UPDATE assertions SET citation_id=? WHERE assertion_id=?", (cid, aid))
        else:
            raise ValueError("Invalid workspace change.")
    if edited_people:
        _refresh_redaction(db, edited_people)
