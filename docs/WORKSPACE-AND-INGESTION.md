# Local workspaces and GEDCOM ingestion

**The SQLite database stores living people unredacted.** Names, dates, notes, platform IDs and private material can appear in `import_records.raw_node_json`, canonical entity fields and evidence. Undo retains that data. Keep the database, SQLite sidecars (`-wal`, `-shm`) and backups in a private local folder outside shared or synced storage.

- On POSIX, initialization creates the file with mode `0600` and new directories with `0700`.
- On Windows, `os.chmod(0o600)` cannot make the file owner-only. Use your private NTFS profile ACLs and BitLocker. Check who has access to the folder.
- `init` returns a `privacy_notice` and, on Windows, a `windows_acl_note`. It refuses existing files. Existing linked parent directories (such as `/tmp` on macOS) are allowed and resolved before confirming the target stays local (outside Windows UNC/device paths), while linked workspace leaf files, newly created subdirectories and SQLite sidecars (`-wal`, `-shm`, `-journal`) are refused.

## Work alongside Gramps and webtrees

Keep editing your trees in their original programs. Export a GEDCOM 5.5.1 or 7.0 copy from each. In a private directory, run these commands with your own filenames.

```sh
open-genealogy workspace init research.sqlite
open-genealogy workspace import research.sqlite gramps.ged --platform gramps
open-genealogy workspace import research.sqlite webtrees.ged --platform webtrees
open-genealogy workspace summary research.sqlite
open-genealogy workspace entities research.sqlite --kind INDI --limit 25 --offset 0
open-genealogy workspace audit research.sqlite
```

Only `init` creates a workspace. Imports open the original GEDCOM read-only, never fetch URLs or media and never write back to either tree. Each import returns a `batch_id`, `event_id`, counts and a parser warning count. Inspect warnings with `open-genealogy validate FILE.ged`. Duplicate XREF declarations within one file prevent import because their pointers are ambiguous.

## What links and what stays separate

`--platform auto` uses `HEAD.SOUR` and falls back to `gedcom`. Specify the exporter explicitly when that header is inconclusive. XREFs such as `@I1@` apply only within one file.

| Platform | Evidence retained |
| --- | --- |
| `ancestry` | `_APID`, `SOUR.PAGE`, `_UID`, `RIN`, place hierarchy and URL metadata |
| `familysearch` | `_FSFTID`, GEDCOM 7 `EXID` with a FamilySearch `ark:/61903/4:1:` identifier in the value or `TYPE`, and `FAMC.PEDI` |
| `myheritage` | `_UID`, `_UPD`, `RIN` and `NAME._MARNM`. Smart Match and Record Match sources and citations have `source_type="derivative"`. |
| `gramps`, `webtrees`, `gedcom` | `EXID`, `_UID`, `REFN`, sources, repositories, notes (`NOTE`/`SNOTE`) and media references |

A verified external ID here means an offline check of a recognized identifier format and namespace. The importer accepts a FamilySearch person ID or a nonzero UUID-shaped `_UID` from Ancestry, MyHeritage, Gramps or webtrees. Only a single unambiguous, exact match in the **same platform and entity kind** can link a record from a later batch. A shared page, local number, arbitrary `EXID`, name or date never merges people.

A linked record adds assertions to the same entity and keeps its own citations. The original canonical fields stay unchanged. Imported assertions start as candidates. `assertion_citations` links only direct evidence. An assertion without a direct citation points to the first record-level citation if one exists. The full set stays with the import record. No source is invented.

Matching names or similar-sounding names with birth or death years within two years create `pending_review` pairs in `duplicate_resolutions`. Common placeholders such as `Living` (including complete given-name placeholders like `Living /Smith/`, while preserving multi-word given names like `Private John /Smith/`) are excluded. If `duplicate_candidates_truncated` is true, the comparison reached either its 500-distinct-candidate limit for a record or the 5,000-pair per-import cap. The pending count may be incomplete.

To protect against pathological parent-child explosions, a single import allows at most `max(50,000, 8 * individuals)` parent-child relationship edges and fails closed without committing if a file exceeds that cap.

## Review and undo

Use the batch ID from import or audit. For example, to reverse the second import above, run

```sh
open-genealogy workspace undo-import research.sqlite B000002 --reviewer "Example reviewer"
open-genealogy workspace audit research.sqlite
```

`--reviewer` records a **self-reported statement** in the audit log. It provides no cryptographic proof of identity. Imports default to `local`. Undo requires a reviewer.

Undo deactivates the entire batch and its new entities, retains older entities it linked to and appends an `undo_event`. Earlier events remain intact. If a later active event changed any introduced or linked entity, the command exits 1 without changing anything. Its JSON error on stderr gives `error: "undo_conflict"` and the exact `blocking_event_ids`. Review those changes first. The CLI cannot selectively undo part of a batch.

## Storage and read-only access

Schema v1 uses Python's standard `sqlite3`, WAL mode, foreign keys and one `BEGIN IMMEDIATE` transaction per write. The workspace UUID scopes sequential IDs such as `E000001` (person), `F000001` (family), `S000001` (source), `A000001` (assertion), `C000001` (citation) and `EV000001` (audit event). An entity's full ID looks like `urn:ogk:<workspace_id>:E000001`. IDs survive reopening and are never reused after undo.

Each batch keeps a SHA-256 digest of the input bytes. Ordered records keep the original XREF, decoded text, nested nodes and record digest, including vendor tags. Assertions, citations and relationships reference their origins. The schema also reserves GPS evaluations, search coverage and proposals for follow-up review work.

`audit` verifies the entire append-only `audit_events` SHA-256 hash chain and revision links before listing events, even when showing only one page. SQLite triggers abort updates and deletes on `audit_events`. The chain detects accidental mutations or naive tampering with audit history. **Anyone with write access to the database file can rewrite the entire file and chain.** This provides no cryptographic non-repudiation or independent verification of the underlying facts.

`summary` returns counts and workspace metadata. `entities` withholds the name if any active record for that person is likely living or restricted. For an MCP client, start `open-genealogy-mcp --workspace research.sqlite` over stdio. The only workspace tool, `workspace_summary`, takes no arguments and reads that database in read-only mode. SQLite may create WAL sidecars when reading. `--allowed-dir` applies, and `--http` refuses `--workspace`.
