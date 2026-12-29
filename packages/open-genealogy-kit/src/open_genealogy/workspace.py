"""Explicit local SQLite workspaces. The database contains unredacted family data.

Write transactions use BEGIN IMMEDIATE. Every change to research data and its
compensating operation belong to the same transaction as their audit event.
"""

from __future__ import annotations

import hashlib
import json
import ntpath
import os
import re
import sqlite3
import stat
import uuid
from collections.abc import Iterable, Iterator
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from pathlib import Path, PureWindowsPath
from typing import Any

from .epistemic import compute_revision
from .pii_guard import _is_link
from .privacy import redact_person

SCHEMA_VERSION = 1
PRIVACY_NOTICE = (
    "This SQLite database stores living people UNREDACTED, including raw GEDCOM nodes "
    "and canonical entity fields. Keep the database, its sidecar files and backups "
    "private, outside shared or synced folders."
)
WINDOWS_ACL_NOTE = (
    "On Windows, chmod does not restrict access to the owner. Use your private NTFS "
    "profile ACLs and BitLocker. Keep the workspace outside shared or synced folders."
)
_GENESIS = "0" * 64
_WINDOWS = os.name == "nt"

# Records and facts belong to the batch that supplied them. A later import
# can refer to an older entity without taking ownership of its canonical data.
_SCHEMA = """
CREATE TABLE workspace_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE id_counters (prefix TEXT PRIMARY KEY, last_number INTEGER NOT NULL);

CREATE TABLE import_batches (
    batch_id TEXT PRIMARY KEY, platform TEXT NOT NULL, source_filename TEXT NOT NULL,
    source_sha256 TEXT NOT NULL, gedcom_version TEXT NOT NULL, imported_at_utc TEXT NOT NULL,
    warning_count INTEGER NOT NULL, warnings_json TEXT NOT NULL,
    event_id TEXT NOT NULL UNIQUE REFERENCES audit_events(event_id) DEFERRABLE INITIALLY DEFERRED,
    active INTEGER NOT NULL DEFAULT 1 CHECK (active IN (0,1))
);
CREATE TABLE entities (
    entity_id TEXT PRIMARY KEY,
    kind TEXT NOT NULL CHECK (kind IN ('INDI','FAM','SOUR','REPO','NOTE','OBJE')),
    canonical_json TEXT NOT NULL, research_status TEXT NOT NULL DEFAULT 'extend',
    source_type TEXT, merged_into TEXT REFERENCES entities(entity_id),
    deleted INTEGER NOT NULL DEFAULT 0 CHECK (deleted IN (0,1)),
    active INTEGER GENERATED ALWAYS AS (deleted = 0 AND merged_into IS NULL) VIRTUAL,
    created_batch_id TEXT REFERENCES import_batches(batch_id), updated_rev TEXT
);
CREATE INDEX entities_batch ON entities(created_batch_id);
CREATE TABLE import_records (
    record_id TEXT PRIMARY KEY, batch_id TEXT NOT NULL REFERENCES import_batches(batch_id),
    platform TEXT NOT NULL, ordinal INTEGER NOT NULL, record_type TEXT NOT NULL,
    original_xref TEXT NOT NULL, platform_external_id TEXT,
    entity_id TEXT REFERENCES entities(entity_id), origin_entity_id TEXT REFERENCES entities(entity_id),
    raw_node_json TEXT NOT NULL, record_sha256 TEXT NOT NULL,
    name_key TEXT, phonetic_key TEXT, birth_year INTEGER, death_year INTEGER,
    redaction TEXT CHECK (redaction IN ('Living', 'Private')), active INTEGER NOT NULL DEFAULT 1,
    UNIQUE(batch_id, ordinal)
);
CREATE INDEX record_entity ON import_records(entity_id, active);
CREATE INDEX record_names ON import_records(name_key) WHERE active = 1 AND name_key IS NOT NULL;
CREATE INDEX record_sounds ON import_records(phonetic_key, birth_year) WHERE active = 1 AND phonetic_key IS NOT NULL;
CREATE INDEX record_deaths ON import_records(phonetic_key, death_year) WHERE active = 1 AND death_year IS NOT NULL;

CREATE TABLE entity_external_ids (
    entity_id TEXT NOT NULL REFERENCES entities(entity_id),
    origin_entity_id TEXT NOT NULL REFERENCES entities(entity_id),
    platform TEXT NOT NULL, id_type TEXT NOT NULL, external_id TEXT NOT NULL,
    batch_id TEXT NOT NULL REFERENCES import_batches(batch_id),
    record_id TEXT NOT NULL REFERENCES import_records(record_id),
    identity_key TEXT, verified INTEGER NOT NULL CHECK (verified = (identity_key IS NOT NULL)),
    active INTEGER NOT NULL DEFAULT 1,
    PRIMARY KEY(record_id, id_type, external_id)
);
CREATE INDEX external_match ON entity_external_ids(platform, identity_key, entity_id)
    WHERE verified = 1 AND active = 1;
CREATE INDEX external_batch ON entity_external_ids(batch_id);

CREATE TABLE citations (
    citation_id TEXT PRIMARY KEY, source_entity_id TEXT REFERENCES entities(entity_id),
    source_type TEXT NOT NULL, fields_json TEXT NOT NULL,
    formatted_footnote TEXT, formatted_short_note TEXT, formatted_bibliography TEXT,
    missing_fields_json TEXT NOT NULL DEFAULT '[]',
    created_event_id TEXT REFERENCES audit_events(event_id) DEFERRABLE INITIALLY DEFERRED,
    origin_batch_id TEXT REFERENCES import_batches(batch_id),
    origin_record_id TEXT REFERENCES import_records(record_id), active INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX citations_batch ON citations(origin_batch_id);
CREATE TABLE assertions (
    assertion_id TEXT PRIMARY KEY, entity_id TEXT NOT NULL REFERENCES entities(entity_id),
    origin_entity_id TEXT REFERENCES entities(entity_id),
    claim_type TEXT NOT NULL, value_json TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'candidate', basis TEXT NOT NULL DEFAULT 'unverified',
    parent_kind TEXT, source_id TEXT, citation_id TEXT REFERENCES citations(citation_id),
    information_type TEXT, evidence_type TEXT, derived_from TEXT, analysis TEXT,
    resolved INTEGER NOT NULL DEFAULT 0, resolution_rationale TEXT,
    origin_batch_id TEXT REFERENCES import_batches(batch_id),
    origin_record_id TEXT REFERENCES import_records(record_id),
    origin_event_id TEXT REFERENCES audit_events(event_id) DEFERRABLE INITIALLY DEFERRED,
    active INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX assertions_entity ON assertions(entity_id, active);
CREATE INDEX assertions_batch ON assertions(origin_batch_id);
CREATE TABLE assertion_citations (
    assertion_id TEXT NOT NULL REFERENCES assertions(assertion_id),
    citation_id TEXT NOT NULL REFERENCES citations(citation_id),
    PRIMARY KEY(assertion_id, citation_id)
);
CREATE TABLE relationships (
    rel_id TEXT PRIMARY KEY, child_entity_id TEXT NOT NULL REFERENCES entities(entity_id),
    parent_entity_id TEXT NOT NULL REFERENCES entities(entity_id),
    family_entity_id TEXT REFERENCES entities(entity_id), parent_kind TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'candidate', basis TEXT NOT NULL DEFAULT 'unverified',
    citation_ids_json TEXT NOT NULL DEFAULT '[]', origin_batch_id TEXT REFERENCES import_batches(batch_id),
    active INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX relationships_batch ON relationships(origin_batch_id);
CREATE TABLE gps_evaluations (
    eval_id TEXT PRIMARY KEY, subject_entity_id TEXT NOT NULL REFERENCES entities(entity_id),
    originals_extant INTEGER, gps_ready INTEGER, score_pct INTEGER, result_json TEXT NOT NULL,
    evaluated_at_utc TEXT NOT NULL
);
CREATE TABLE search_coverage (
    search_id TEXT PRIMARY KEY, subject_entity_id TEXT NOT NULL REFERENCES entities(entity_id),
    archive_id TEXT, collection TEXT, query TEXT, date_range TEXT, status TEXT, hits INTEGER,
    notes TEXT, logged_at_utc TEXT NOT NULL
);
CREATE TABLE duplicate_resolutions (
    res_id TEXT PRIMARY KEY, entity_a TEXT NOT NULL REFERENCES entities(entity_id),
    entity_b TEXT NOT NULL REFERENCES entities(entity_id), source_detector TEXT NOT NULL,
    ruling TEXT NOT NULL CHECK (ruling IN ('pending_review','distinct','same_person','unresolved')),
    matching_facts_json TEXT, conflicting_facts_json TEXT, conflict_explanation TEXT,
    disambiguation_audit_json TEXT, decided_by TEXT, decided_at_utc TEXT,
    event_id TEXT REFERENCES audit_events(event_id) DEFERRABLE INITIALLY DEFERRED,
    origin_batch_id TEXT REFERENCES import_batches(batch_id), active INTEGER NOT NULL DEFAULT 1,
    CHECK (entity_a <> entity_b)
);
CREATE UNIQUE INDEX duplicate_pair ON duplicate_resolutions(entity_a, entity_b) WHERE active = 1;
CREATE INDEX duplicates_batch ON duplicate_resolutions(origin_batch_id);
CREATE TABLE proposals (
    proposal_id TEXT PRIMARY KEY, created_at_utc TEXT NOT NULL, proposer_id TEXT,
    proposer_kind TEXT, base_revision TEXT NOT NULL,
    state TEXT NOT NULL CHECK (state IN ('draft','pending_approval','approved','rejected','superseded')),
    delta_json TEXT NOT NULL, dry_run_diff_json TEXT, validation_issues_json TEXT,
    reviewed_by TEXT, reviewed_at_utc TEXT, review_notes TEXT
);

CREATE TABLE audit_events (
    seq INTEGER PRIMARY KEY AUTOINCREMENT, event_id TEXT UNIQUE NOT NULL,
    created_at_utc TEXT NOT NULL, actor_id TEXT NOT NULL,
    actor_kind TEXT NOT NULL CHECK (actor_kind IN ('human','agent')),
    approved_by TEXT NOT NULL, action TEXT NOT NULL, proposal_id TEXT REFERENCES proposals(proposal_id),
    base_revision TEXT NOT NULL, new_revision TEXT NOT NULL, delta_json TEXT NOT NULL,
    inverse_delta_json TEXT NOT NULL, citation_ids_json TEXT NOT NULL, epistemic_audit_json TEXT NOT NULL,
    entity_ids_json TEXT NOT NULL, undo_of_event_id TEXT UNIQUE REFERENCES audit_events(event_id),
    prev_event_sha256 TEXT NOT NULL, event_sha256 TEXT NOT NULL,
    CHECK ((action = 'undo_event') = (undo_of_event_id IS NOT NULL))
);
CREATE TRIGGER audit_no_update BEFORE UPDATE ON audit_events
BEGIN SELECT RAISE(ABORT, 'audit_events is append-only'); END;
CREATE TRIGGER audit_no_delete BEFORE DELETE ON audit_events
BEGIN SELECT RAISE(ABORT, 'audit_events is append-only'); END;
-- REPLACE can otherwise remove a row without running a DELETE trigger.
CREATE TRIGGER audit_no_replace BEFORE INSERT ON audit_events
WHEN EXISTS (SELECT 1 FROM audit_events WHERE seq = NEW.seq OR event_id = NEW.event_id
             OR undo_of_event_id = NEW.undo_of_event_id)
BEGIN SELECT RAISE(ABORT, 'audit_events is append-only'); END;
"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _check_windows_path(raw: str, error_message: str) -> None:
    """Reject Windows network/device paths and NTFS streams before Path() touches the OS."""
    if not _WINDOWS:
        return
    norm = ntpath.normpath(raw)
    if norm.startswith(("\\\\", "\\??\\")) or ":" in PureWindowsPath(raw).name:
        raise ValueError(error_message)


def _workspace_path(db_path: str | Path, *, create: bool = False) -> Path:
    raw = str(db_path)
    if "\0" in raw:
        raise ValueError("Choose a local workspace file outside network and device paths.")
    _check_windows_path(raw, "Choose a local workspace file outside network and device paths.")
    candidate_input = Path(db_path).expanduser()
    if candidate_input.suffix.lower() in (".ged", ".gedcom") or candidate_input.name == ":memory:":
        raise ValueError("Choose a separate SQLite workspace file.")
    if _is_link(candidate_input):
        raise ValueError("Symlinks and junctions are not permitted for the workspace or its sidecars.")
    # Resolve the deepest existing parent directory (so macOS /tmp -> /private/tmp and
    # /var -> /private/var succeed) while guarding any newly created subdirectories below it.
    cur = candidate_input.parent
    missing: list[str] = []
    while not cur.exists() and cur != cur.parent:
        missing.append(cur.name)
        cur = cur.parent
    if not cur.exists():
        raise ValueError("Workspace not found. Run workspace init first.")
    if missing and not create:
        raise ValueError("Workspace not found. Run workspace init first.")
    resolved_parent = cur.resolve(strict=True)
    _check_windows_path(
        str(resolved_parent),
        "Choose a local workspace file outside network and device paths.",
    )
    if not resolved_parent.is_dir():
        raise ValueError("The workspace and its sidecars must be regular files with a single link.")
    for segment in reversed(missing):
        resolved_parent = resolved_parent / segment
        if _is_link(resolved_parent):
            raise ValueError("Symlinks and junctions are not permitted in a workspace path.")
        if create:
            resolved_parent.mkdir(mode=0o700, exist_ok=True)
    path = resolved_parent / candidate_input.name
    _check_windows_path(
        str(path),
        "Choose a local workspace file outside network and device paths.",
    )
    for suffix in ("", "-wal", "-shm", "-journal"):
        candidate = Path(str(path) + suffix)
        if _is_link(candidate):
            raise ValueError("Symlinks and junctions are not permitted for the workspace or its sidecars.")
        try:
            info = candidate.lstat()
        except FileNotFoundError:
            if not suffix and not create:
                raise ValueError("Workspace not found. Run workspace init first.") from None
            continue
        if stat.S_ISLNK(info.st_mode):
            raise ValueError("Symlinks are not permitted for the workspace or its sidecars.")
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise ValueError("The workspace and its sidecars must be regular files with a single link.")
        if create:
            raise FileExistsError("The workspace or a sidecar already exists.")
    return path


@contextmanager
def _open(path: Path, *, write: bool) -> Iterator[sqlite3.Connection]:
    # URI modes disallow implicit database creation. as_uri quotes '?' and '#'.
    mode = "rw" if write else "ro"
    with closing(sqlite3.connect(f"{path.as_uri()}?mode={mode}", uri=True, isolation_level=None)) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA trusted_schema=OFF")
        if not write:
            db.execute("PRAGMA query_only=ON")
        yield db


def init_workspace(db_path: str | Path) -> dict[str, Any]:
    """Exclusively create a local workspace and report its privacy implications."""
    path = _workspace_path(db_path, create=True)
    workspace_id = str(uuid.uuid4())
    revision = compute_revision({"workspace_id": workspace_id})
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        try:
            if os.name == "posix" and hasattr(os, "fchmod"):
                os.fchmod(fd, 0o600)
        finally:
            os.close(fd)
        with _open(path, write=True) as db:
            if db.execute("PRAGMA journal_mode=WAL").fetchone()[0] != "wal":
                raise ValueError("Workspace requires SQLite WAL mode.")
            db.executescript("BEGIN IMMEDIATE;\n" + _SCHEMA)
            db.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
            db.executemany(
                "INSERT INTO workspace_meta VALUES (?, ?)",
                {
                    "workspace_id": workspace_id,
                    "created_at_utc": _now(),
                    "schema_version": str(SCHEMA_VERSION),
                    "current_revision": revision,
                    "last_event_sha256": _GENESIS,
                }.items(),
            )
            db.commit()
    except BaseException:
        path.unlink(missing_ok=True)
        raise
    result: dict[str, Any] = {
        "ok": True,
        "workspace_id": workspace_id,
        "schema_version": SCHEMA_VERSION,
        "current_revision": revision,
        "privacy_notice": PRIVACY_NOTICE,
    }
    if os.name == "nt":
        result["windows_acl_note"] = WINDOWS_ACL_NOTE
    return result


def _meta(db: sqlite3.Connection) -> dict[str, str]:
    meta = dict(db.execute("SELECT key, value FROM workspace_meta"))
    # The summary exposes these two fields even over stdio. They must never
    # turn into arbitrary text from a damaged or unrelated SQLite file.
    if (
        not re.fullmatch(r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}", str(meta.get("workspace_id")))
        or not re.fullmatch(r"[a-f0-9]{16}", str(meta.get("current_revision")))
        or "last_event_sha256" not in meta
    ):
        raise ValueError("Invalid workspace metadata.")
    return meta


@contextmanager
def _connect(db_path: str | Path, *, write: bool = False) -> Iterator[sqlite3.Connection]:
    """Hold one consistent snapshot or one serialized write, rolling back on failure."""
    with _open(_workspace_path(db_path), write=write) as db:
        db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        if (
            db.execute("PRAGMA user_version").fetchone()[0] != SCHEMA_VERSION
            or db.execute("PRAGMA journal_mode").fetchone()[0] != "wal"
            or _meta(db).get("schema_version") != str(SCHEMA_VERSION)
        ):
            raise ValueError("Unsupported workspace schema or journal mode.")
        if write and not _verify(db)["ok"]:
            raise ValueError("Audit chain verification failed. Workspace left unchanged.")
        yield db
        db.commit()


def _new_id(db: sqlite3.Connection, prefix: str) -> str:
    """Allocate within the caller's write transaction. Undo never recycles IDs."""
    db.execute(
        "INSERT INTO id_counters VALUES (?, 1) ON CONFLICT(prefix) DO UPDATE SET last_number = last_number + 1",
        (prefix,),
    )
    number = db.execute("SELECT last_number FROM id_counters WHERE prefix = ?", (prefix,)).fetchone()[0]
    return f"{prefix}{number:06d}"


def _next_seq(db: sqlite3.Connection) -> int:
    return db.execute("SELECT coalesce(max(seq), 0) + 1 FROM audit_events").fetchone()[0]


def _append_event(
    db: sqlite3.Connection,
    *,
    action: str,
    reviewer: str,
    entity_ids: Iterable[str],
    delta: dict[str, Any],
    inverse_delta: dict[str, Any],
    citation_ids: Iterable[str] = (),
    epistemic_audit: dict[str, Any] | None = None,
    proposal_id: str | None = None,
    actor_id: str | None = None,
    actor_kind: str = "human",
    undo_of_event_id: str | None = None,
) -> dict[str, str]:
    """Append one accepted change. Include *all* affected entities, also on edits to related facts."""
    if not db.in_transaction:
        raise ValueError("Audit events require a write transaction.")
    if not isinstance(reviewer, str) or not reviewer.strip():
        raise ValueError("A reviewer is required.")
    if isinstance(entity_ids, str) or isinstance(citation_ids, str):
        raise TypeError("Pass entity and citation IDs as collections.")
    meta = _meta(db)
    seq = _next_seq(db)
    event_id = f"EV{seq:06d}"
    revision = compute_revision({"base_revision": meta["current_revision"], "event_id": event_id, "delta": delta})
    event = {
        "seq": seq,
        "event_id": event_id,
        "created_at_utc": _now(),
        "actor_id": actor_id or reviewer,
        "actor_kind": actor_kind,
        "approved_by": reviewer,
        "action": action,
        "proposal_id": proposal_id,
        "undo_of_event_id": undo_of_event_id,
        "base_revision": meta["current_revision"],
        "new_revision": revision,
        "delta_json": _json(delta),
        "inverse_delta_json": _json(inverse_delta),
        "citation_ids_json": _json(list(citation_ids)),
        "epistemic_audit_json": _json(epistemic_audit or {}),
        "entity_ids_json": _json(sorted(set(entity_ids))),
        "prev_event_sha256": meta["last_event_sha256"],
    }
    digest = _sha256(_json(event))
    event["event_sha256"] = digest
    db.execute(
        f"INSERT INTO audit_events ({','.join(event)}) VALUES ({','.join('?' for _ in event)})",
        tuple(event.values()),
    )
    db.executemany(
        "UPDATE workspace_meta SET value = ? WHERE key = ?",
        [(revision, "current_revision"), (digest, "last_event_sha256")],
    )
    return {"event_id": event_id, "current_revision": revision, "event_sha256": digest}


def _verify(db: sqlite3.Connection) -> dict[str, Any]:
    meta = _meta(db)
    previous = _GENESIS
    revision = compute_revision({"workspace_id": meta["workspace_id"]})
    count = 0
    for count, row in enumerate(db.execute("SELECT * FROM audit_events ORDER BY seq"), 1):
        event = dict(row)
        digest = event.pop("event_sha256")
        if (
            event["seq"] != count
            or event["event_id"] != f"EV{count:06d}"
            or event["prev_event_sha256"] != previous
            or event["base_revision"] != revision
            or _sha256(_json(event)) != digest
        ):
            return {"ok": False, "error": "invalid_audit_chain", "failed_seq": count}
        previous = digest
        revision = event["new_revision"]
    if previous != meta["last_event_sha256"] or revision != meta["current_revision"]:
        return {"ok": False, "error": "invalid_audit_chain", "failed_seq": count + 1}
    return {"ok": True, "event_count": count, "head_sha256": previous}


def verify_audit_chain(db_path: str | Path) -> dict[str, Any]:
    """Check the event contents, ordering, links, revisions and recorded head."""
    with _connect(db_path) as db:
        return _verify(db)


def _page(limit: int, offset: int) -> tuple[int, int]:
    if type(limit) is not int or not 1 <= limit <= 1000 or type(offset) is not int or not 0 <= offset < 2**63:
        raise ValueError("Use a limit from 1 to 1000 and a non-negative offset.")
    return limit, offset


def workspace_audit(db_path: str | Path, *, limit: int = 100, offset: int = 0) -> dict[str, Any]:
    """Verify the entire chain and list events without reviewer text, deltas or filenames."""
    with _connect(db_path) as db:
        result = _verify(db)
        if result["ok"]:
            rows = db.execute(
                """SELECT e.event_id, e.created_at_utc, e.action, b.batch_id, e.undo_of_event_id,
                          e.base_revision, e.new_revision, e.prev_event_sha256, e.event_sha256
                   FROM audit_events e LEFT JOIN import_batches b ON b.event_id = coalesce(e.undo_of_event_id, e.event_id)
                   ORDER BY e.seq LIMIT ? OFFSET ?""",
                _page(limit, offset),
            )
            result["events"] = [dict(row) for row in rows]
        return result


def workspace_summary(db_path: str | Path) -> dict[str, Any]:
    """Counts only. Never return imported strings, reviewer names, paths or raw records."""
    with _connect(db_path) as db:
        meta = _meta(db)
        counts = dict(
            db.execute(
                """SELECT count(*) AS entities, count(*) FILTER (WHERE kind='INDI') AS individuals,
                      count(*) FILTER (WHERE kind='FAM') AS families,
                      count(*) FILTER (WHERE kind='SOUR') AS sources,
                      count(*) FILTER (WHERE kind='INDI' AND EXISTS (
                          SELECT 1 FROM import_records r WHERE r.entity_id=e.entity_id
                          AND r.active=1 AND r.redaction IS NOT NULL)) AS redacted_living
               FROM entities e WHERE active=1"""
            ).fetchone()
        )
        for table in ("import_batches", "import_records", "assertions", "citations", "relationships"):
            counts[table] = db.execute(f"SELECT count(*) FROM {table} WHERE active=1").fetchone()[0]
        counts["pending_duplicates"] = db.execute(
            "SELECT count(*) FROM duplicate_resolutions WHERE active=1 AND ruling='pending_review'"
        ).fetchone()[0]
        counts["audit_events"] = db.execute("SELECT count(*) FROM audit_events").fetchone()[0]
        return {
            "ok": True,
            "workspace_id": meta["workspace_id"],
            "schema_version": SCHEMA_VERSION,
            "current_revision": meta["current_revision"],
            "redact_living": True,
            "counts": counts,
        }


def workspace_entities(
    db_path: str | Path, *, kind: str | None = None, limit: int = 100, offset: int = 0
) -> dict[str, Any]:
    """List active IDs, withholding names if any contributing record requires it."""
    with _connect(db_path) as db:
        workspace_id = _meta(db)["workspace_id"]
        rows = db.execute(
            """SELECT e.entity_id, e.kind, e.canonical_json, count(r.record_id) AS records,
                      min(r.redaction) AS redaction
               FROM entities e LEFT JOIN import_records r ON r.entity_id=e.entity_id AND r.active=1
               WHERE e.active=1 AND (? IS NULL OR e.kind=?) GROUP BY e.entity_id
               ORDER BY e.entity_id LIMIT ? OFFSET ?""",
            (kind, kind, *_page(limit, offset)),
        )
        entities = []
        for row in rows:
            entity_id = row["entity_id"]
            item = {
                "entity_id": entity_id,
                "urn": f"urn:ogk:{workspace_id}:{entity_id}",
                "kind": row["kind"],
                "records": row["records"],
            }
            if row["kind"] == "INDI":
                # A later record may be more restrictive than the first one.
                # Re-evaluate canonical fields too, in case a reviewer has edited them.
                view = redact_person(json.loads(row["canonical_json"]))
                item["redacted"] = bool(row["redaction"]) or view["redacted"]
                item["name"] = row["redaction"] or view["name"]
            entities.append(item)
        return {"ok": True, "workspace_id": workspace_id, "entities": entities}


def undo_import_batch(db_path: str | Path, batch_id: str, *, reviewer: str) -> dict[str, Any]:
    """Retire one whole batch unless a later, uncompensated change depends on it."""
    with _connect(db_path, write=True) as db:
        original = db.execute(
            """SELECT e.*, b.active FROM import_batches b JOIN audit_events e ON e.event_id=b.event_id
               WHERE b.batch_id=? AND e.action='import_batch'""",
            (batch_id,),
        ).fetchone()
        if not original or not original["active"]:
            return {"ok": False, "error": "batch_not_found" if not original else "batch_already_undone"}
        inverse = json.loads(original["inverse_delta_json"])
        if inverse != {"op": "deactivate_batch", "batch_id": batch_id}:
            raise ValueError("Import provenance does not match its audit event.")
        affected = set(json.loads(original["entity_ids_json"]))
        later = db.execute(
            """SELECT e.event_id, e.entity_ids_json FROM audit_events e
               WHERE e.seq > ? AND e.action <> 'undo_event'
                 AND NOT EXISTS (SELECT 1 FROM audit_events u WHERE u.undo_of_event_id=e.event_id)
               ORDER BY e.seq""",
            (original["seq"],),
        )
        blockers = [row["event_id"] for row in later if not affected.isdisjoint(json.loads(row["entity_ids_json"]))]
        if blockers:
            return {"ok": False, "error": "undo_conflict", "blocking_event_ids": blockers}

        event = _append_event(
            db,
            action="undo_event",
            reviewer=reviewer,
            entity_ids=affected,
            delta=inverse,
            inverse_delta={"op": "reactivate_batch", "batch_id": batch_id},
            undo_of_event_id=original["event_id"],
            citation_ids=json.loads(original["citation_ids_json"]),
        )
        for table in ("import_batches", "import_records", "entity_external_ids"):
            db.execute(f"UPDATE {table} SET active=0 WHERE batch_id=?", (batch_id,))
        for table in ("assertions", "citations", "relationships", "duplicate_resolutions"):
            db.execute(f"UPDATE {table} SET active=0 WHERE origin_batch_id=?", (batch_id,))
        # Another batch may have suggested a namesake without modifying this person.
        db.execute(
            """UPDATE duplicate_resolutions SET active=0 WHERE active=1 AND ruling='pending_review'
               AND (entity_a IN (SELECT entity_id FROM entities WHERE created_batch_id=?)
                 OR entity_b IN (SELECT entity_id FROM entities WHERE created_batch_id=?))""",
            (batch_id, batch_id),
        )
        retired = db.execute(
            "UPDATE entities SET deleted=1, updated_rev=? WHERE created_batch_id=?",
            (event["current_revision"], batch_id),
        ).rowcount
        return {
            "ok": True,
            "batch_id": batch_id,
            "undo_of_event_id": original["event_id"],
            "deactivated_entities": retired,
            **event,
        }
