# Interface Contract: `open_genealogy` Core <-> `open_genealogy_mcp` & Multi-Host Plugins

Version: `0.1.0` (2026-12-24).
Every function of `open_genealogy` that builds a result returns JSON-serializable `dict[str, Any]` (or a dataclass providing `.to_dict()`) so both CLI (`--json`) and MCP tools share one deterministic contract with zero duplicate business logic. Small helpers return a plain value, as printed below.

Section 1 prints every public function with its real signature; arguments after `*` must be named. `test_audit_core_contract.py` compares them with the code.

## 1. Module Surface (`packages/open-genealogy-kit/src/open_genealogy/`)

### `gedcom.py`
- `decode_gedcom(data: bytes) -> str`
  - Decodes a file: UTF-8, UTF-16, ANSEL, and the Windows, DOS and Macintosh code pages the `CHAR` line can name. Raises `ValueError` when the bytes do not fit that line, because a wrong guess would change names.
- `parse_gedcom(text: str, *, max_bytes: int = 52428800) -> GedcomTree`
  - Supports GEDCOM 5.5.1 and 7.0 (`CONT`/`CONC`, UTF-8 BOM, every line ending of 5.5.1, `INDI`, `FAM`, `SOUR`, `NOTE`, `OBJE`).
  - A text larger than `max_bytes` (50 MiB) raises `ValueError`.
  - A line that cannot be read is dropped with the lines below it and listed in `warnings`.
  - A person, family or source record without an xref, which 7.0 allows, is kept under the made-up id `@LINE<n>@` (`n` is its line).
  - An event has `occurred: true` only when it has a `Y` value, a date or a place. The first event of a kind is the preferred one.
  - `restriction` holds the `RESN` value of a person, family, source or event. When other lines are marked private (a name, a note, a picture, the place of an event), the record also has a copy without them under `public`; that copy is what redaction shows.
  - A `FAMC`, `FAMS`, `HUSB`, `WIFE` or `CHIL` line with a text instead of a pointer is left out and listed in `warnings`.
  - `GedcomTree.to_dict()` returns `{"version": str, "individuals": dict, "families": dict, "sources": dict, "warnings": list[str]}`.
- `parse_genealogy_date(raw: str) -> dict[str, Any]`
  - Parses exact dates, `ABT`, `BEF`, `AFT`, `BET ... AND ...`, `EST`, `CAL`, `FROM ... TO ...`, dual Julian/Gregorian years (`1731/32`), returning `{"raw", "qualifier", "start_year", "end_year", "gregorian_start_year", "gregorian_end_year", "precision", "calendar", "valid"}`.
  - `start_year` and `end_year` are the years as written. The `gregorian_*` years make Hebrew and French Republican dates comparable. Any other calendar (Hijri, Jalali) is `valid: false`.
- `validate_gedcom(tree: GedcomTree, *, redact_living: bool = True, reference_year: int | None = None, max_lifespan: int = 110) -> dict[str, Any]`
  - Checks: broken `XREF` pointers, parent/child cycles (a path of more than 40 people shows the first and last 20 and says how many are left out), impossible ages (birth after death, parent younger than 12 or older than 70/90 at child birth, death before marriage, age > 120), duplicate `INDI` candidates (one issue for each group with the same surname, a similar given name and birth years that follow each other by at most 2), people without any source (single facts are not checked), and missing vital dates (living-redacted by default).
  - An open date (`BEF`, `AFT`) is an error only when no reading of it is possible. Parser warnings are repeated as `parse_warning`, and a file without any record is an error (`no_records`).
  - Returns `{"ok": bool, "summary": {"individuals": int, "families": int, "sources": int, "errors": int, "warnings": int}, "issues": list[{"severity", "code", "xref", "message"}]}`.
- `trace_lineage(tree: GedcomTree, xref: str, direction: str = "ancestors", max_generations: int = 8, redact_living: bool = True, reference_year: int | None = None, *, max_nodes: int = 4096) -> dict[str, Any]`
  - Returns pedigree / descendant graph + Ahnentafel numbering (for ancestors), brick-wall leaves (ancestors with missing parents), and generation summary.
- `search_people(tree: GedcomTree, query: str, limit: int = 25, redact_living: bool = True, reference_year: int | None = None) -> dict[str, Any]`
  - Name / surname / place / year-range search with Soundex + normalized diacritic matching.
- `diff_trees(tree_a: GedcomTree, tree_b: GedcomTree, redact_living: bool = True, reference_year: int | None = None) -> dict[str, Any]`
  - Compares two GEDCOM trees (e.g., two family members' exports) by normalized name + birth/death year + parent hints, returning matched pairs, unique-to-A, unique-to-B, and conflicting vital facts.
- `soundex(word: str) -> str`
  - American Soundex code of a name (`Q400`); empty for a name without Latin letters.

### `ahnentafel.py`
- `build_ahnentafel_tracker(tree: GedcomTree, root_xref: str, *, max_generations: int = 6, redact_living: bool = True, reference_year: int | None = None, max_lifespan: int = 110) -> dict[str, Any]`
  - Ancestors of one person by Ahnentafel number (1 = root, 2k = father, 2k+1 = mother; at most 12 generations), with pedigree collapse, completeness per generation and the ancestors whose parents are missing. An unknown `root_xref` raises `ValueError`.
- `render_ahnentafel_markdown(tracker: dict[str, Any]) -> str`
  - The tracker as a Markdown checklist. Names are escaped, so they cannot add links, images or tags.

### `atlas.py`
- `build_atlas_payload(tree: GedcomTree, *, root_xref: str | None = None, redact_living: bool = True, reference_year: int | None = None, max_lifespan: int = 110, max_generations: int = 6, title: str = "Genealogy Research Atlas") -> dict[str, Any]`
  - The data of the atlas page: summary, Ahnentafel, timeline, places, people, validation and privacy audit.
- `render_atlas_html(payload: dict[str, Any]) -> str`
  - One HTML page without network access. It shows what the payload holds, so redact there.
- `export_atlas_html(tree: GedcomTree, output_path: str | Path, *, root_xref: str | None = None, redact_living: bool = True, reference_year: int | None = None, max_lifespan: int = 110, max_generations: int = 6, title: str = "Genealogy Research Atlas") -> dict[str, Any]`
  - Builds the page and writes it to `output_path`.

### `privacy.py`
- `is_likely_living(person: dict[str, Any], reference_year: int | None = None, max_lifespan: int = 110, *, seen_alive: int | None = None) -> bool`
  - Fail-closed default: returns `True` unless a death, burial or cremation is asserted OR the latest possible birth year <= `reference_year - max_lifespan`.
  - No evidence of death: an event that has only a source or a note, `DEAT` with `AFT 2015`, a death year in the future, a date in an unknown calendar, a placeholder year such as `0000`.
  - A year proves nothing when the file contradicts it: a death before the birth or before a later sign of life, or a birth more than `max_lifespan` years before one. `seen_alive` is the latest year of a marriage or of the birth of a child; a child born after a recorded death does not count (a step-child or a wrong link).
  - A person marked private (`RESN privacy` or `confidential`) counts as living. A `reference_year` in the future counts as the current year.
- `redact_person(person: dict[str, Any], reference_year: int | None = None, max_lifespan: int = 110, *, seen_alive: int | None = None) -> dict[str, Any]`
  - Replaces the name with `"Living"` (`"Private"` for a dead person marked private) and strips dates, places, events, notes, sources, media and IDs while keeping `xref`, sex (optional), and structural family links.
- `redact_tree(tree: GedcomTree, reference_year: int | None = None, max_lifespan: int = 110) -> dict[str, Any]`
  - Also withholds what names a living person in any text of the tree (notes, event values, places, inline sources, media names, source records): from the sentence with the name to the end of its paragraph. Short forms (Bob for Robert), initials, other spellings, names run together, and names in links, file names (`Casey%20Rivera.jpg`) and forms (`Surname: Rivera`) count too. E-mail addresses are removed everywhere.
  - When a dead person of the tree has the same name, a text loses only the name if a date older than `max_lifespan` years stands directly beside it ("[Living] (1850-1901) was a smith.", "In 1888 [Living] bought the farm.") and nothing recent follows in the paragraph. A dead person's name that a living one may go by ("Robert Quill" when Bob Quill lives) stays unless something recent follows.
  - Texts end where they list survivors ("survived by ...", English, German, French, Spanish), unless the person died more than `max_lifespan` years ago.
  - Also withholds marriages of living spouses, everything the file marks private (`RESN privacy` or `confidential`, `_PRIVATE`) and every source record that no visible person or family cites.
  - Limit: a living person who is named in a text but has no record in the file cannot be recognised, nor can a nickname that is neither common nor recorded. Review free text before sharing.
- `scrub_living_names_in_notes(individuals: dict[str, dict[str, Any]], living_names: list[str]) -> int`
  - The text part of `redact_tree` alone: withholds, in the given records themselves, the free text that names one of `living_names`, and returns the number of texts changed.

### `gps.py`
- `evaluate_gps(subject: str, assertions: list[dict[str, Any]], searches: list[dict[str, Any]] | None = None, *, originals_extant: bool = True) -> dict[str, Any]`
  - Checks a research ledger against this kit's minimum for the Genealogical Proof Standard. The five components are named as the Board for Certification of Genealogists names them (https://bcgcertification.org/ethics-standards/):
    1. Reasonably exhaustive research: at least 3 different searches, each with a repository and a result, in at least 2 repositories.
    2. Complete and accurate source citations: every assertion has a citation without open places and a classification (Original/Derivative/Authored x Primary/Secondary/Undetermined x Direct/Indirect/Negative). Every claim has an original record and some primary information; `originals_extant=False` drops this last check when the originals were destroyed.
    3. Thorough analysis and correlation: every assertion has an analysis note, and every claim has one value that rests on at least 2 independent sources.
    4. Resolution of conflicting evidence: every conflict within a `claim_type` has `resolved` and a `resolution_rationale`, and every namesake link has at least 2 independent sources.
    5. Soundly written conclusion based on the strongest evidence: never assessed (`passed` is `null`). A person writes it.
  - Assertion fields: `claim_type`, `value`, `citation`, `source_type`, `information_type`, `evidence_type`, `analysis`. Where they apply: `source_id`, `derived_from` (the `source_id` of the record that an index, transcript or abstract was made from), `resolved`, `resolution_rationale`, `is_namesake_link`.
  - Search fields: `repository` (or `collection`, `archive`) and `result` (`positive` or `negative`).
  - Entries with the same `source_id` or the same citation, or linked by `derived_from`, are one source. The code cannot see that two websites show the same record: whoever fills the ledger gives both entries the same `source_id`. Authored works, such as online trees, count only with primary information.
  - `gps_ready` means ready to write the conclusion, not proven. `score_pct` is the share of the checks that are met, not a measure of proof.
  - The check cannot see whether the research was exhaustive, whether a citation is accurate, whether two citations lead back to one origin, or whether two claim types contradict each other (`birth_year` and `birth_date`).
  - Returns `{"subject": str, "gps_ready": bool, "score_pct": int, "elements": list[dict], "conflicts": list[dict], "missing_requirements": list[str], "proof_argument_outline": str}`.

### `dna.py`
- `analyze_shared_cm(shared_cm: float, segments: int | None = None, endogamy_suspected: bool = False) -> dict[str, Any]`
  - Uses published Shared cM Project v4 empirical ranges/probabilities (bundled static JSON data, zero network) to return ranked candidate relationships, probability buckets, MRCA generation distance, half-relationship candidates, and endogamy/pedigree-collapse warnings.
- `check_xdna_inheritance(path: list[str]) -> dict[str, Any]`
  - Validates whether an X-chromosome inheritance path (sequence of `"M"`/`"F"` from tester to ancestor) is biologically possible (no consecutive `"M" -> "M"` father-to-son transfers).

### `citations.py`
- `format_citation(source_type: str, fields: dict[str, Any]) -> dict[str, Any]`
  - Evidence Explained-style formatter. A footnote has up to three layers, separated by semicolons: the record; the place where it was used; the source that a website names for it ("citing ...").
  - Nothing is invented. A missing required field is listed in `missing_fields` and stands in the draft as a `[placeholder]` (a missing `url` or `access_date` is only listed). Nothing is dropped in silence: a detail that the type does not use, for example because its name is misspelt, is listed in `unused_fields`.
  - Fields by `source_type`:

    | `source_type` | Required | Optional |
    | --- | --- | --- |
    | `census` | `year`, `country`, `state`, `county`, `household`, `page_or_sheet`, `repository` (older name: `provider`) | `schedule`, `township`, `enumeration_district`, `dwelling_family` |
    | `vital` | `record_type`, `subject`, `date`, `place`, `repository` | `certificate_number` |
    | `probate` | `decedent`, `court`, `county_state`, `date`, `volume_or_packet`, `repository` | |
    | `land` | `grantor_or_patentee`, `record_type`, `county_state`, `date`, `book_page_or_patent_no`, `repository` | `grantee` |
    | `military` | `soldier`, `conflict_or_unit`, `record_type`, `series`, `repository` | `file_number` |
    | `dawes_roll` | `enrollee`, `nation`, `roll_category`, `census_card`, `repository` (or `nara_publication`); `roll_number` for the final roll | `record_type`: `final roll` (default), `enrollment card` or `application`; `series` takes the place of the film's title |
    | `newspaper` | `article_title`, `newspaper`, `city_state`, `date`, `page_column` | |
    | `cemetery` | `deceased`, `cemetery`, `place`; `observed` (who read or photographed the marker, and when) unless a digital image is cited | `marker_dates`, `memorial_id` |
    | `church` | `event_type`, `subject`, `church_name`, `place`, `date`, `repository` | `register_title`, `page_or_entry` |
    | `online_database` | `database_title`, `website`, `url`, `access_date`, `entry_detail` | `original_source` |
  - All types except `online_database` also take `series`, `record_group` and `repository`. For a digital image give `website`, `url` and `access_date` together; `repository` is then what the website cites. For an index entry or abstract use `online_database`; its `original_source` is what the website cites.
  - Returns `{"source_type": str, "footnote": str, "short_note": str, "bibliography": str, "missing_fields": list[str], "unused_fields": list[str]}`.

### `ahnentafel.py` & `atlas.py`
- `build_ahnentafel_tracker(tree: GedcomTree, root_xref: str, *, max_generations: int = 6, redact_living: bool = True, reference_year: int | None = None, max_lifespan: int = 110) -> dict[str, Any]` — ancestor slots (1 = root, 2k = father, 2k+1 = mother), brick walls and pedigree collapse. `render_ahnentafel_markdown(tracker: dict[str, Any]) -> str` prints it.
- `build_atlas_payload(tree: GedcomTree, *, root_xref: str | None = None, redact_living: bool = True, reference_year: int | None = None, max_lifespan: int = 110, max_generations: int = 6, title: str = "Genealogy Research Atlas") -> dict[str, Any]` — data of the family atlas. `render_atlas_html(payload: dict[str, Any]) -> str` makes one HTML page of it. `export_atlas_html(tree, output_path, ...)` also writes the page to a file.

### `archives.py`
- `list_open_archives(region: str | None = None, category: str | None = None, api_only: bool = False) -> dict[str, Any]`
  - Offline registry of genealogy archives and directories: address, access mode, terms and licence, date last read, auth, rate limit. Three entries are paid sites (tier D, never queried).
  - `automation_decision` says what the owner's terms allow: `allow` (programs may use the source within the stated limits), `live-only` (programs may ask; the owner's published terms limit storing the answers or ask not to, in the words of `license_tos`), `manual-only` (a person opens the link), `prohibited` (programs are forbidden or refused: `automation_prohibited` is `true` and no link is built), `hold` (a maintainer must decide first). The terms are between each user, with the user's own key, and the owner; the kit quotes them and stores no answers itself.
- `build_archive_search_urls(surname: str, given_name: str = "", birth_year: int | None = None, location: str = "", region: str | None = None) -> dict[str, Any]`
  - Builds links for a person to open, without a network call. Prohibited archives get none.
  - A link carries the name only, or opens a start page where the site has no linkable search: a year or a place among the search words made the tested sites find few records or none. Exceptions: `birth_year` (as three years before and after) and `location` go into the FamilySearch link, `location` into the three gazetteers. `uses` lists the details that a link contains. A person sets the rest on the page.
- `query_open_archive(archive_id: str, query: dict[str, Any], allow_online: bool = False, timeout_s: float = 10.0) -> dict[str, Any]`
  - Opt-in (`allow_online=True` required; otherwise returns deterministic error without network I/O).
  - SSRF-hardened: HTTPS-only, allowlisted archive hostnames only, DNS resolution check rejecting loopback/private/link-local/RFC1918/IPv6-ULA, per-host rate limiter, response byte cap (<=2 MiB), wraps returned text with untrusted-external-content metadata.
- `region` and `category` are words of the catalogue. An unknown one is a `ValueError` that names the known ones. A country brings the archives of its states, a state those of its country; `GLOBAL` archives always come along.

### `epistemic.py`
Each JSON object has a fixed set of fields. Another name is refused, and the message lists the right ones: a `ValueError`, or in an operation of a delta the issue `unknown_field`, and then nothing is applied. Skipped in silence, `disagreements` for `discrepancies` let a disputed claim pass. Remarks go into `notes`, which claims, verifier packets, namesake entries, their candidates and search logs may have.
- `grade_epistemic_claim(claim: dict[str, Any]) -> dict[str, Any]` — Epistemic Schema v2 (`status` x `basis` + `parent_kind`) with anti-inflation rules. Empty citations (`{}`, `"n/a"`) do not count.
- `evaluate_blind_verification(claim: dict[str, Any], verifier_packet: dict[str, Any]) -> dict[str, Any]` — enforces strict `author_id != verifier_id` and `blind=True`. `checked_citations` must be citations of the claim.
- `evaluate_disambiguation(ledger_entry: dict[str, Any]) -> dict[str, Any]` — blocks premature namesake merges (`<2` corroborating facts or unexplained conflicts). Birth and death may be years, GEDCOM dates or ranges. A candidate has `birth_year` or `birth_date`, `death_year` or `death_date`, or is a person as `parse_gedcom` or `search_people` returns one; state all else as a fact.
- `summarize_negative_coverage(entries: list[dict[str, Any]]) -> dict[str, Any]` — negative-search log coverage, duplicate detection, and gap tracking.
- `compute_revision(snapshot: dict[str, Any]) -> str` — SHA-256 revision of a ledger (16 hex digits) for optimistic concurrency control.
- `apply_atomic_delta(snapshot: dict[str, Any], delta: dict[str, Any], *, expected_revision: str | None = None, dry_run: bool = False) -> dict[str, Any]` — checks and applies a change to a ledger in memory, all or nothing. A wrong `expected_revision` gives `ok: false` and `error: "occ_conflict"`.
- `apply_delta_file(snapshot_path: str | Path, delta: dict[str, Any], *, expected_revision: str | None = None) -> dict[str, Any]` — reads, checks and rewrites a ledger file under one lock. `open-genealogy delta-apply` uses it unless `--dry-run` is given. Windows does not replace a file that another program is reading; this call and the two for locks then try for 1.5 seconds.
- `acquire_integration_lock(lock_path: str | Path, holder: str, *, ttl_seconds: float = 600.0, now_epoch: float | None = None) -> dict[str, Any]` — exclusive lock file between processes. `acquired` says whether you got it; keep the `token` for the release.
- `release_integration_lock(lock_path: str | Path, token: str) -> dict[str, Any]` — removes the lock only for the holder of `token`.
- `evaluate_subscription_headroom(providers: list[dict[str, Any]], *, default_cap_pct: float = 90.0, now_epoch: float | None = None) -> dict[str, Any]` — 90% headroom cap and cooldown balancer.

### `pii_guard.py`
- `check_zero_name_outbound(url: str, params: dict[str, Any] | None, known_names: Iterable[str]) -> dict[str, Any]` — verifies outbound place/date enrichment requests transmit zero personal names. A name counts as sent when two of its words occur anywhere in the request; `names_checked` says how many names could be looked for.
- `strip_image_metadata_bytes(data: bytes) -> tuple[bytes, dict[str, Any]]` — pure-stdlib JPEG/PNG EXIF, GPS, XMP, IPTC, thumbnail, and text-chunk stripper. Returns the clean picture and a report of what was removed.
- `scan_text_for_pii(text: str, *, source_name: str = "<memory>", denylist: str | Iterable[str] = ()) -> list[dict[str, Any]]` — finds personal emails, SSNs, secrets and denylisted names in a text. A finding has `source`, `kind` and a masked `match_preview`.
- `scan_path_for_pii(target: str | Path, *, denylist: str | Iterable[str] = (), max_file_bytes: int = 2000000) -> dict[str, Any]` — scans files, directories, zip-based files (`.zip`, `.whl`, `.gdz`, `.docx`), and tar archives, with their file names, for personal emails, SSNs, secrets, and custom denylists. `clean` speaks only for what was read; `complete` is `false` when something was skipped (binary, too large, a symlink or Windows junction).

### `vault_validator.py`
- `validate_markdown_vault(vault_dir: str | Path, *, reference_year: int | None = None, living_cutoff_years: int = 111, max_file_bytes: int = 524288, max_total_bytes: int = 20971520, max_files: int = 5000) -> dict[str, Any]` — deterministic post-edit Markdown genealogy vault checks (frontmatter, unique IDs, broken wikilinks/refs, uncited claims, chronology, parent ages, ancestor cycles, 5-stage `research_status` rubric, living-person guard). A folder without notes, an unreadable folder or note, and a note of unknown type with person fields are errors.

### `cli.py` (command `open-genealogy`)
- Exit codes: 0 the command did its work; 1 it could not (error text on stderr); 2 wrong options.
- `validate`, `vault-validate`, `pii-scan`, `epistemic-check` and `disambiguate-check` report problems in their JSON answer and still end with 0. With `--strict` they end with 3 when the answer reports a problem, so that a script or a CI step stops. The answer itself is the same.
  - `validate`: `ok` is false (an error, not a mere warning). `vault-validate` and `disambiguate-check`: `valid` is false. `epistemic-check`: `valid` is false, or with a verifier packet `accepted`.
  - `pii-scan`: `clean` is false, or `complete` is false, because a file that was not read may hold anything.

## 2. MCP Tool Names (`packages/open-genealogy-mcp`)
Every tool is read-only (`readOnlyHint: true`):
1. `gedcom_parse_summary` (offline; default `redact_living=True`)
2. `gedcom_validate` (offline; default `redact_living=True`)
3. `gedcom_trace_lineage` (offline; default `redact_living=True`)
4. `gedcom_ahnentafel` (offline; default `redact_living=True`)
5. `gedcom_export_atlas` (offline, in-memory HTML/JSON only — zero filesystem writes; default `redact_living=True`)
6. `gedcom_search_people` (offline; default `redact_living=True`)
7. `gedcom_diff_trees` (offline; default `redact_living=True`)
8. `genealogy_parse_date` (offline)
9. `gps_evaluate_evidence` (offline)
10. `dna_shared_cm_relationships` (offline)
11. `dna_check_xdna_path` (offline)
12. `citation_format` (offline)
13. `archives_list_open` (offline)
14. `archives_build_search_urls` (offline)
15. `epistemic_audit_claim` (offline; claim, blind_verify, disambiguate)
16. `research_coverage_summary` (offline; negative-search coverage & duplicate/gap check)
17. `vault_validate_markdown` (offline, `stdio` only; deterministic post-edit Markdown vault validator)
18. `archives_query_public` (only registered/enabled when started with `--online`)

## 3. Packaging & Cross-Host Guarantees
- Core `open-genealogy-kit`: Python >= 3.11, **zero third-party runtime dependencies** (stdlib only).
- MCP `open-genealogy-mcp`: Python >= 3.11, pure-stdlib MCP JSON-RPC 2.0 (`stdio` + hardened stateless `--http`), depends only on `open-genealogy-kit>=0.1.0,<0.2.0`.
- Single version source of truth checked by `scripts/validate_plugin.py` across all host manifests.
