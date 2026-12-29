# Interface Contract: `open_genealogy` Core <-> `open_genealogy_mcp` & Multi-Host Plugins

Version: `0.1.1` (2026-12-28).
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
  - A record identifier that is not shaped like an xref -- one holding a space, or longer than 40 characters, or not starting with a letter, a digit or an underscore -- is filed under a made-up name `@X<n>@`, and every pointer to it is renamed with it, so no join is lost and no record is dropped. Whatever stood there would otherwise be the key of that record in every output, the redacted view included, and in a pointer slot it may be free text about a living person. An identifier is a label local to one file, which 5.5.1 states is "not retained in the receiving system", so the rename is not a claim that the file is damaged and a conformant identifier is renamed in silence. Only one the file's own version forbids is also listed in `warnings`, by line number, never by repeating it. Pass an identifier read out of the file itself through `resolve_xref` before using it.
  - "Every pointer to it" covers two kinds of line. Under `FAMC`, `FAMS`, `HUSB`, `WIFE`, `CHIL` and `SOUR`, whose values this parser always reads as pointers, a renamed value needs no matching record and one leading nowhere is renamed too. Under any other tag -- `NOTE`, `SNOTE`, `OBJE`, `REPO`, `ALIA`, `ASSO` -- a value is read as text, and is renamed only when it is exactly an identifier the same file declares, because such a value names that record whatever the tag is. A value matching no declared identifier stays the text it looks like, and so does one carrying `CONT` or `CONC` lines, since a pointer has none and a note that merely opens with an identifier is prose.
  - `GedcomTree.to_dict()` returns `{"version": str, "individuals": dict, "families": dict, "sources": dict, "warnings": list[str], "warning_count": int}`. The table behind `resolve_xref` is deliberately not in it.
  - `warnings` lists at most `MAX_PARSE_WARNINGS` of the parts that could not be read, earliest first; `warning_count` counts every one of them. Read the count, never `len(warnings)`, for how much of a file was lost -- a file can carry a warning on every line. `validate_gedcom` lists the same warnings and, where there were more, adds one issue stating the true number.
- `resolve_xref(tree: GedcomTree, xref: str) -> str`
  - The name `tree` files a record under, given a name a caller holds: a name in use now comes back unchanged, a name `parse_gedcom` replaced resolves to its replacement, and anything else comes back as it came. `trace_lineage`, `build_ahnentafel_tracker` and `build_atlas_payload` call it on the identifier they are given, so a caller may pass either name.
  - Two identifiers are compared only within one file. `@X1@` in one file is not `@X1@` in another, so `diff_trees` matches people by name, dates and parents and never by identifier.
  - Whatever a caller passes, the answer carries the name the record is filed under, never the name the caller used. Where no record answers, the error names the identifier only when it is shaped like an xref, and otherwise says `(withheld)`: a caller may send free text, and an error text travels further than the call.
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
- `diff_trees(tree_a: GedcomTree, tree_b: GedcomTree, redact_living: bool = True, reference_year: int | None = None, *, max_candidates: int = 500) -> dict[str, Any]`
  - Compares two GEDCOM trees (e.g., two family members' exports) by normalized name + birth/death year + parent hints, returning matched pairs, unique-to-A, unique-to-B, and conflicting vital facts.
  - Names are indexed by sound, so a tree in which very many people sound alike puts very many of them in one entry. `max_candidates` (a positive integer) bounds how many of them one person is compared with, and `truncated` in the answer says whether that happened. Read it: a comparison that was cut may report somebody as unique to one tree who is in fact in both, so the counts of a truncated answer are a floor and not a finding.
- `soundex(word: str) -> str`
  - American Soundex code of a name (`Q400`); empty for a name without Latin letters.

### `ahnentafel.py`
- `build_ahnentafel_tracker(tree: GedcomTree, root_xref: str, *, max_generations: int = 6, redact_living: bool = True, reference_year: int | None = None, max_lifespan: int = 110) -> dict[str, Any]`
  - Ancestors of one person by Ahnentafel number (1 = root, 2k = father, 2k+1 = mother; at most 12 generations), with pedigree collapse, completeness per generation and the ancestors whose parents are missing. An unknown `root_xref` raises `ValueError`, which names the identifier only when it is shaped like an xref.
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
  - Limit: in a script written without spaces (Chinese, Japanese, Korean, Thai, Khmer, Lao, Burmese) a name has to be looked for at every position of a text. A text so long that this cannot be finished is withheld whole, unread, rather than passed on. The ceiling is far above any note of a real size, so it withholds nothing in ordinary use; where it does apply, it errs towards withholding.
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
  - The size of the answer does not follow the size of `path`. `blocked_hops` lists at most `MAX_REPORTED_BLOCKED_HOPS` hops, earliest first, and `blocked_hops_truncated` is True when there were more; `blocked_hop_count` is always the number found in the whole path, and `possible` is read from that count. `explanation` writes the path out in full up to `MAX_PATH_STEPS_WRITTEN_OUT` entries and otherwise names how many there were. A path of ordinary length is answered exactly as before.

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
  - Offline registry of genealogy archives and directories: address, access mode, terms and licence, date last read, auth, rate limit. Five entries are paid sites (tier D, never queried).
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
- `scan_path_for_pii(target: str | Path, *, denylist: str | Iterable[str] = (), max_file_bytes: int = 2000000, max_members: int = 10000, max_total_bytes: int = 209715200, max_files: int = 5000, max_findings: int = 1000) -> dict[str, Any]` — scans files, directories, zip-based files (`.zip`, `.whl`, `.gdz`, `.docx`), and tar archives, with their file names, for personal emails, SSNs, secrets, and custom denylists. `clean` speaks only for what was read; `complete` is `false` when something was skipped (binary, too large, a symlink or Windows junction, or past a ceiling). `finding_count` counts every finding and `findings_truncated` says whether the list of them was cut at `max_findings`.
  - A file that is not a regular file -- a named pipe, a device, a socket -- is not read and is counted into `skipped_not_a_file`. Opening a named pipe for reading otherwise waits until somebody writes into it, for as long as its owner likes.
  - `max_file_bytes` bounds one file and so bounds nothing by itself: a thousand bounded archive members, or a folder of a million files, are not bounded by it. `max_members` bounds what is read from one archive, `max_files` what is read from one folder tree, and `max_total_bytes` what is read altogether, which is what an archive that unpacks to far more than it holds runs into. In a compressed tar everything unpacked counts, also what is passed over, and unpacking stops at most one `max_file_bytes` beyond the ceiling. Reaching any of them makes `complete` `false` and counts the rest into `skipped_over_limit`, where the part of a tar that was not unpacked counts as one. Each ceiling must be a positive integer.

### `vault_validator.py`
- `validate_markdown_vault(vault_dir: str | Path, *, reference_year: int | None = None, living_cutoff_years: int = 111, max_file_bytes: int = 524288, max_total_bytes: int = 20971520, max_files: int = 5000, max_issues: int = 1000) -> dict[str, Any]` — deterministic post-edit Markdown genealogy vault checks (frontmatter, unique IDs, broken wikilinks/refs, uncited claims, chronology, parent ages, ancestor cycles, 5-stage `research_status` rubric, living-person guard). A folder without notes, an unreadable folder or note, and a note of unknown type with person fields are errors.
  - `issues` lists at most `max_issues` of them, earliest first, and `issues_truncated` says when it was cut. `issue_count`, `error_count`, `warning_count` and `valid` are of every issue found, not of the listed ones, so read those and never `len(issues)`.

### `workspace.py`
- `init_workspace(db_path: str | Path) -> dict[str, Any]`
  - Creates a new schema v1 SQLite file and returns its UUID, revision, `privacy_notice` and, on Windows, `windows_acl_note`. The database stores living people unredacted.
- `workspace_summary(db_path: str | Path) -> dict[str, Any]`
  - Returns aggregate counts, workspace ID, schema version and current revision. No names, paths, record text or reviewer statements.
- `workspace_entities(db_path: str | Path, *, kind: str | None = None, limit: int = 100, offset: int = 0) -> dict[str, Any]`
  - Lists active canonical IDs with workspace URNs, kinds and record counts. One withheld record hides the person's name.
- `verify_audit_chain(db_path: str | Path) -> dict[str, Any]`
  - Checks all events through the stored head. Returns `ok` and either `event_count` and `head_sha256`, or `error` and `failed_seq`.
- `workspace_audit(db_path: str | Path, *, limit: int = 100, offset: int = 0, include_decisions: bool = False) -> dict[str, Any]`
  - Verifies the whole chain before returning a page of event metadata. Only `include_decisions=True` returns the private actor and decision payload. Paged calls take a limit of 1–1000.
- `undo_import_batch(db_path, batch_id, *, reviewer, reasoning=..., evidence_refs=None)`
  - Deactivates one batch and appends a compensating event. A conflict returns `ok=false`, `error="undo_conflict"` and all `blocking_event_ids` in sequence order, with no changes.
- `record_gps_assertion(db_path, entity_id, *, claim_type, value, source_citation, reasoning, evidence_refs=None, ...)` returns assertion, citation, evaluation and event IDs. `record_negative_search(db_path, entity_id, *, archive_id, collection, query, date_range="", status="partial", hits=0, notes="", ...)` returns search and event IDs.
- `propose_edit(db_path, delta, *, reasoning, evidence_refs, proposer_id="local", proposer_kind="human", expected_revision=None)` returns a pending `proposal_id` and `dry_run_diff`. `diff_proposal(db_path, proposal_id)` shows the private preview and whether its base revision is stale. `workspace_list_proposals(db_path, *, state=None, limit=100, offset=0)` returns redacted metadata.
- `approve_proposal` and `reject_proposal` take `(db_path, proposal_id, *, reviewer, reasoning, evidence_refs=None)`. An approval based on stale data returns `error="occ_conflict"`. `undo_event` takes an event ID in place of the proposal ID and reports overlapping writes as `undo_conflict`.
- `resolve_duplicate(db_path, resolution_id, *, ruling, reviewer, reasoning, evidence_refs, corroborating_facts=None, conflict_explanation="")` records a decision for an active pending pair.
- `build_questions_report(db_path, root_entity_id=None, fmt="markdown", living_cutoff=110, redact_living=True) -> str` renders Markdown or HTML. See [edit formats and examples](WORKSPACE-AND-INGESTION.md).

### `ingest.py`
- `import_gedcom(db_path: str | Path, source_path: str | Path, *, platform: str = "auto", reviewer: str = "local") -> dict[str, Any]`
  - Reads a GEDCOM export and commits one batch with its evidence and audit event. The result includes `batch_id`, `event_id`, revision, counts, `parser_warning_count` and `duplicate_candidates_truncated`. See [workspace and ingestion](WORKSPACE-AND-INGESTION.md) for linking rules.

### `cli.py` (command `open-genealogy`)
- All `workspace` commands use an explicit database path. `record-evidence`, `record-negative-search`, `propose`, `list-proposals`, `diff-proposal`, `approve`, `reject`, `resolve-duplicate`, `undo` and `questions` extend `init`, `import`, `summary`, `entities`, `audit` and `undo-import`. A refused approval or undo or failed chain check returns the error object on stderr with exit code 1.
- Exit codes: 0 the command did its work; 1 it could not (error text on stderr); 2 wrong options.
- `validate`, `vault-validate`, `pii-scan`, `epistemic-check` and `disambiguate-check` report problems in their JSON answer and still end with 0. With `--strict` they end with 3 when the answer reports a problem, so that a script or a CI step stops. The answer itself is the same.
  - `validate`: `ok` is false (an error, not a mere warning). `vault-validate` and `disambiguate-check`: `valid` is false. `epistemic-check`: `valid` is false, or with a verifier packet `accepted`.
  - `pii-scan`: `clean` is false, or `complete` is false, because a file that was not read may hold anything.

## 2. MCP Tool Names (`packages/open-genealogy-mcp`)
Tools 1–21 are read-only (`readOnlyHint: true`). The only write tool requires two explicit startup flags.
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
19. `workspace_summary` (offline, stdio only with `--workspace DB`, no arguments, aggregate results only)
20. `workspace_list_proposals` (same gate, optional `state`, `limit`, `offset`)
21. `workspace_questions_report` (same gate, optional `root_entity_id`, `format`, `living_cutoff`, always living-redacted)
22. `workspace_propose_edit` (stdio only with `--workspace DB --enable-workspace-proposals`, requires `delta.operations`, `reasoning` and `evidence_refs`, optional `expected_revision`). Saves a pending proposal only. Human decision tools are never registered.

## 3. Packaging & Cross-Host Guarantees
- Core `open-genealogy-kit`: Python >= 3.11, **zero third-party runtime dependencies** (stdlib only).
- MCP `open-genealogy-mcp`: Python >= 3.11, pure-stdlib MCP JSON-RPC 2.0 (`stdio` + hardened stateless `--http`), depends only on `open-genealogy-kit>=0.1.1,<0.2.0`.
- Single version source of truth checked by `scripts/validate_plugin.py` across all host manifests.
