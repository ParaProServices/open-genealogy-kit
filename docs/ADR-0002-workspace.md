# ADR-0002 — Private research workspace and human review

## Context

A researcher can receive several GEDCOM exports from Gramps, webtrees or other tree editors. Local record numbers can collide between exports. Research needs to outlive a chat, and a suggestion must remain distinguishable from an accepted correction. [The workflow guide](WORKSPACE-AND-INGESTION.md) gives the commands.

## Decisions

**One private database.** Reuse the importer's workspace UUID, sequential IDs, SQLite tables and SHA-256 chain. Preserve raw records, external IDs and checksums. A later export can add competing assertions. A decision never edits the original file or writes to the tree editor. Keep private backups and manually transfer accepted conclusions into Gramps or webtrees.

**Research evidence.** Store evidence in `assertions` and `citations`, with explicit links in `assertion_citations`. A citation can be a complete reference note or structured metadata for `format_citation`. The formatter template (such as `vital`) and GPS source classification (such as `original`) describe different things. `gps_evaluations` stores a point-in-time assessment when evidence is recorded. `search_coverage` uses the fields accepted by `summarize_negative_coverage`. Reports recompute the current questions from active rows.

**Review and concurrency.** Validate a typed operation list against an in-memory view of affected records. Refuse unknown fields, missing IDs, cycles and invalid epistemic grades. Store the proposed delta and exact preview in `proposals`. Bind the preview digest, delta, actor and revision to a `propose_edit` event. Staging and rejection advance the audit head only. Multiple pending suggestions can share a research revision.

Approval uses the same `BEGIN IMMEDIATE` transaction to verify the chain, check `base_revision`, revalidate the edit, compare the preview, allocate IDs, record forward and inverse changes, apply the edit and close the review. An error rolls back all these steps. A stale proposal can be rejected or restaged after reviewing the current record. The flat-file delta command continues to operate on its own JSON snapshot.

**Decision ledger.** The staging rationale and references live in `dry_run_diff_json`. Human decisions stay in the JSON sequence in `review_notes` or the duplicate's `disambiguation_audit_json`. Each has a corresponding immutable `audit_events.payload_json` with `reasoning` and `evidence_refs`. The local reviewer identifies themselves. A proposal from MCP has an agent actor and an empty `approved_by`. The audit chain detects changes to recorded bytes but cannot authenticate a reviewer or defend against replacement of the entire database.

**Compensation.** Each accepted review has at most one compensating `undo_event`. Check later uncompensated changes to the affected entities, assertions and citation dependencies in sequence order. Staging and rejection change no research records. An identity ruling depends on the two people continuing to exist and changes only the decision record. Reverse multi-operation edits in reverse order and retain the original proposal as `superseded`. Never recycle allocated IDs. Historical GPS evaluations and raw imports remain available.

**Identity.** Map `distinct_people` and `deferred` to the v1 rulings `distinct` and `unresolved`. Run `evaluate_disambiguation` on both canonical candidates, count independent non-name facts and require an explanation for conflicting evidence. A `same_person` ruling records a conclusion while leaving both records intact. No operation silently consolidates entities. Any future physical merge needs a separate reversible, explicitly approved change backed by primary or corroborated citations.

**Reports and tools.** Traverse active canonical links from the requested person, with the root at generation one. Use the shortest path to a repeated ancestor so conflicting XREFs across exports and pedigree collapse do not duplicate questions. Redacted output excludes free-text logs, citations and reasoning. HTML uses escaped text and contains no remote assets. Only stdio with `--workspace DB` can read the summary, proposal queue and questions. Adding `--enable-workspace-proposals` allows staging only. Both listing and dispatch enforce these gates. HTTP has no workspace access. Human decisions have no tool bindings.

## Compatibility and recovery

The original v1 database has `assertions` and `search_coverage`. The first write adds nullable `audit_events.payload_json` and `search_coverage.active` (default 1) if absent, plus lookup indexes. This happens in the existing write transaction after chain verification. Readers never migrate a file. Old events have SQL NULL payloads and verify against their original bytes. New hashes include the serialized payload. An older writer cannot verify the extended history, so keep the kit and server together when upgrading. Schema versions other than 1 remain unsupported.

Close all connections before taking a private backup of the database and its sidecars. If a write fails, SQLite rolls the transaction back. To return to an older application version, restore the matching pre-upgrade backup. Do not drop columns or rewrite the event chain.
