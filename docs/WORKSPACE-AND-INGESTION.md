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

## Record evidence and search coverage

Use the canonical person ID from `entities`. The following examples use fictional data and sequential IDs. Substitute the IDs returned by your own workspace. The first import event is a useful starting reference. A new citation can also serve as its assertion's reference.

```sh
open-genealogy workspace record-evidence research.sqlite E000001 \
  --claim-type birth_date --value "2 FEB 1872" \
  --source-citation "Imaginary Archive, Example Valley birth register, 1872, entry 12." \
  --source-type original --information-type primary --evidence-type direct \
  --reasoning "The registrar recorded the date in the birth register." --evidence-ref EV000001

open-genealogy workspace record-negative-search research.sqlite E000001 \
  --archive-id imaginary --collection "Example Valley baptisms" \
  --query "Mica Fable" --date-range 1870-1874 --status partial --hits 0 \
  --notes "The volume for 1872 is missing."
```

A structured `--source-citation` can also be an inline JSON object with `source_type` and `fields` from the `cite` command. GPS source classification is separate. The record starts as a candidate. The coverage statuses are `partial`, `blocked_access`, `blocked_paywall`, `not_searched` and `exhausted`. An exhausted search closes earlier gaps for the same normalized archive, collection, query and date range.

## Stage, review and reverse an edit

Save this fictional example as `edit.json`. The original export and canonical tables stay unchanged during staging. **The local proposal and diff commands show private field values and rationale.** Review them in a private terminal.

```json
{
  "operations": [
    {"op": "update_entity", "entity_id": "E000001", "changes": {"name": "Mika Fable"}},
    {"op": "update_event", "entity_id": "E000001", "event_type": "birth", "changes": {"date": "2 FEB 1872"}}
  ]
}
```

```sh
open-genealogy workspace propose research.sqlite edit.json \
  --reasoning "The register gives a different spelling and birth date." --evidence-ref C000001
open-genealogy workspace list-proposals research.sqlite --state pending_approval
open-genealogy workspace diff-proposal research.sqlite P000001
open-genealogy workspace approve research.sqlite P000001 \
  --reviewer "Example reviewer" --reasoning "Checked the image and the household."
```

Use `add_event` if there is no birth event yet. Replace `C000001` with the citation ID from `record-evidence`. Repeat `--evidence-ref` to cite more records, citations or audit events, or supply a JSON array via `--evidence-refs`. Reviews inherit the proposal's references unless you give new ones. An undo defaults to the event it compensates.

| Operation | Target and fields |
| --- | --- |
| `add_person`, `update_entity` | Put `name`, `given_name`, `surname`, `sex`, `birth_year`, `death_year` or `research_status` in `changes`. Updates require `entity_id`. A year replaces the preferred event date. Use a full event date to keep month and day. |
| `add_event`, `update_event` | Use `entity_id` and `event_type` with `date`, `place` or `value` in `changes`. Supported person events are birth, death, christening, burial and cremation. Family events are marriage and divorce. |
| `link_parent`, `update_relationship`, `unlink_parent` | Use `child_id` and `parent_id` for a new link, or `rel_id` for an existing link. Changes may include `parent_kind`, `status`, `basis` and `citations` (citation IDs). Unlink takes only `rel_id`. |
| `attach_citation`, `update_citation` | Attach to an `assertion_id` using an existing `citation_id` or a new `source_citation` and optional GPS `source_type`. To correct a citation, give its `citation_id` and a replacement `source_citation`. |

If another change advanced the research revision, approval fails with `occ_conflict`. Review the current facts and create a fresh proposal. Reject the stale one with its own explanation. To reverse an approved edit, use the **event ID returned by approval**, not the staging event. These are separate examples.

```sh
open-genealogy workspace reject research.sqlite P000002 \
  --reviewer "Example reviewer" --reasoning "The later register contradicts this date."
open-genealogy workspace undo research.sqlite EV000006 \
  --reviewer "Example reviewer" --reasoning "The annotation belongs to a different household."
open-genealogy workspace audit research.sqlite --include-decisions
```

The default audit omits free text. `--include-decisions` displays unredacted evidence references and reasoning. Undo keeps history and supersedes the approved proposal. If later active changes overlap, the refusal gives the exact `blocking_event_ids`.

## Ask relatives and resolve duplicate candidates

```sh
open-genealogy workspace questions research.sqlite --root E000001
open-genealogy workspace questions research.sqlite --format html --living-cutoff 120 -o questions.html
open-genealogy workspace resolve-duplicate research.sqlite D000001 \
  --ruling same_person --reviewer "Example reviewer" --evidence-ref C000001 \
  --corroborating-facts '[{"type":"birth_year","value":1872,"source_id":"register"},{"type":"residence","value":"Example Valley","source_id":"directory"}]' \
  --reasoning "The dated register and directory independently link these entries."
```

The report lists pending pair IDs and prioritizes nearby missing parents, evidence conflicts, missing primary citations and search gaps. Omit `--root` to include all active people. The default Markdown and self-contained HTML omit living names, restricted names and private free text. The cutoff must be at least 110. Only use `--no-redact` for a private local copy. Review every report before sharing.

A `same_person` decision requires two distinct non-name facts with different values. Give each fact a `type` and `value`. Supported types include `birth_date`, `birth_place`, `death_date`, `death_place`, `marriage_date`, `marriage_place`, `residence`, `occupation`, `spouse`, `parents` and `military_service`. A year and date for the same birth count once. If you provide `source_id`, supply it for both facts and use independent sources. Source labels are researcher statements. Use `--evidence-ref` for actual workspace IDs and `--conflict-explanation` to explain conflicts.

A ruling preserves both people and their original records. Other choices are `distinct_people` and `deferred`. To revisit a decision, undo the ruling event first. Apply accepted conclusions manually in Gramps or webtrees and export a fresh copy for a future comparison. There is no automatic write-back.


## Reverse an import

Use the batch ID from import or audit. For example, to reverse the second import above, run

```sh
open-genealogy workspace undo-import research.sqlite B000002 --reviewer "Example reviewer"
open-genealogy workspace audit research.sqlite
```

`--reviewer` records a **self-reported statement** in the audit log. It provides no cryptographic proof of identity. Imports default to `local`. Undo requires a reviewer.

Undo deactivates the entire batch and its new entities, retains older entities it linked to and appends an `undo_event`. Earlier events remain intact. If a later active event changed any introduced or linked entity, the command exits 1 without changing anything. Its JSON error on stderr gives `error: "undo_conflict"` and the exact `blocking_event_ids`. Review those changes first. The CLI cannot selectively undo part of a batch.

## Storage and read-only access

Schema v1 uses Python's standard `sqlite3`, WAL mode, foreign keys and one `BEGIN IMMEDIATE` transaction per write. The workspace UUID scopes sequential IDs such as `E000001` (person), `F000001` (family), `S000001` (source), `A000001` (assertion), `C000001` (citation) and `EV000001` (audit event). An entity's full ID looks like `urn:ogk:<workspace_id>:E000001`. IDs survive reopening and are never reused after undo.

Each batch keeps a SHA-256 digest of the input bytes. Ordered records keep the original XREF, decoded text, nested nodes and record digest, including vendor tags. Assertions, citations and relationships reference their origins. [ADR-0002](ADR-0002-workspace.md) explains ledger compatibility, approval transactions and undo.

`audit` verifies the entire append-only `audit_events` SHA-256 hash chain and revision links before listing events, even when showing only one page. SQLite triggers abort updates and deletes on `audit_events`. The chain detects accidental mutations or naive tampering with audit history. **Anyone with write access to the database file can rewrite the entire file and chain.** This provides no cryptographic non-repudiation or independent verification of the underlying facts.

`summary` returns counts and workspace metadata. `entities` withholds the name if any active record for that person is likely living or restricted. SQLite may create WAL sidecars when reading.

## MCP access

| Stdio startup | Workspace capabilities |
| --- | --- |
| `open-genealogy-mcp` | None. All 19 default tools remain read-only. |
| `open-genealogy-mcp --workspace research.sqlite` | Read-only `workspace_summary`, `workspace_list_proposals` and `workspace_questions_report`. The queue shows IDs, states and revision conflicts. The report always redacts living people. |
| `open-genealogy-mcp --workspace research.sqlite --enable-workspace-proposals` | Also enables `workspace_propose_edit`. It saves a pending proposal and audit event, then returns a proposal ID and a preview with values withheld. Review exact fields with the private CLI. |

The operator selects the file and can restrict its location with `--allowed-dir`. Clients cannot choose paths, change the redaction policy or call approval, rejection, duplicate resolution or undo. HTTP refuses both options. The independent `--online` flag only enables public archive queries.
