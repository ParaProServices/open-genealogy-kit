# Interface Contract: `open_genealogy` Core <-> `open_genealogy_mcp` & Multi-Host Plugins

Version: `0.2.0` (2026-12-29).
The [land records additions](LAND-RECORDS.md) add 6 manual sources to the catalog, which held 67 sources before #51 and 84 after it, and, with GEDCOM export, bring the server to 19 offline read-only tools.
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
  - Individual `PROP` and `RESI` and family `RESI` records retain their own citations in `events`. The first explicit legal description in the value or a labelled note adds `legal_land_description`. It has `raw` and `system` (`PLSS` or `metes_and_bounds`). A PLSS transcription can also supply `township` and `range` with directions and an integer `section`. See the [transcription conventions](LAND-RECORDS.md#record-the-event).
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
  - When there are visible legal descriptions, `land_events` lists their `xref`, `tag`, `legal_land_description` and `source_count`. This count measures attached citations. Check `issues` for broken pointers. MCP applies `limit` and `offset` to this list too and returns `land_events_not_shown`. If a transcription is too long for the page, MCP replaces `raw` with `raw_left_out`. Use `open-genealogy validate TREE.ged` for the full text.
- `trace_lineage(tree: GedcomTree, xref: str, direction: str = "ancestors", max_generations: int = 8, redact_living: bool = True, reference_year: int | None = None, *, max_nodes: int = 4096) -> dict[str, Any]`
  - Returns pedigree / descendant graph + Ahnentafel numbering (for ancestors), brick-wall leaves (ancestors with missing parents), and generation summary.
- `search_people(tree: GedcomTree, query: str, limit: int = 25, redact_living: bool = True, reference_year: int | None = None) -> dict[str, Any]`
  - Name / surname / place / year-range search with Soundex + normalized diacritic matching.
- `diff_trees(tree_a: GedcomTree, tree_b: GedcomTree, redact_living: bool = True, reference_year: int | None = None, *, max_candidates: int = 500) -> dict[str, Any]`
  - Compares two GEDCOM trees (e.g., two family members' exports) by normalized name + birth/death year + parent hints, returning matched pairs, unique-to-A, unique-to-B, and conflicting vital facts.
  - Names are indexed by sound, so a tree in which very many people sound alike puts very many of them in one entry. `max_candidates` (a positive integer) bounds how many of them one person is compared with, and `truncated` in the answer says whether that happened. Read it: a comparison that was cut may report somebody as unique to one tree who is in fact in both, so the counts of a truncated answer are a floor and not a finding.
- `soundex(word: str) -> str`
  - American Soundex code of a name (`Q400`); empty for a name without Latin letters.

### `gedcom_writer.py`
- `export_gedcom_text(tree: GedcomTree, *, gedcom_version: str = "7.0", redact_living: bool = True, reference_year: int | None = None, max_lifespan: int = 110, root_xref: str | None = None, direction: str = "both", max_generations: int = 20) -> dict[str, Any]`
  - Returns `gedcom` (text ending in `0 TRLR` and a newline), `version`, `redact_living`, `counts`, `redacted_individuals` and `warnings`. Counts cover individuals, families, sources, shared notes, media, repositories and submitters. Each warning has `code`, `xref`, `tag`, `count` and `message`. A blank XREF indicates a general warning or a withheld identifier.
  - `parse_gedcom` keeps the ordered records, the XREF index and the header in `raw_nodes`, `raw_by_xref` and `raw_header`. They contain private data and stay outside `to_dict()`, equality and the tree's representation. Pass the tree itself to the writer. Treat the retained nodes as read-only.
  - Use `redact_living=False` only for private transfers. The writer preserves unmodeled tags and citation subtrees and applies edits to normalized records. It writes logical field values, so line wrapping, encoding, invalid identifiers and version-dependent structures can change. Duplicate identifiers raise `ValueError`. Review warnings for omitted or downgraded structures.
  - The output versions are `5.5.1` and `7.0`. The writer converts headers, calendar prefixes, at-sign quoting, continuations, shared notes and external identifiers. GEDCOM 7.0 keeps existing schema definitions and supplies GitHub URIs for undeclared extension tags. Private 5.5.1 exports carry the schema as `_SCHMA` and external identifiers as `_EXID`. Redacted 5.5.1 exports use the standard `REFN` for retained `EXID` values and report the change.
  - Redaction uses the whole tree, even for a branch. It renumbers records, keeps minimal family links for living or restricted people, withholds private structures and keeps only cited supporting records. It removes fields outside an allowlist and scrubs surviving text. Review free text before sharing. Someone mentioned only in a note may have no record by which to recognize them.
  - A `root_xref` selects an individual and their direct `ancestors`, `descendants` or `both`. Each direction starts at the root. The generation limit counts steps from 0 (root alone) to 20. Without a root, the whole tree is eligible. Missing targets and any details below the corresponding pointers are omitted.
- `export_gedcom_file(tree: GedcomTree, output_path: str | Path, *, overwrite: bool = False, source_path: str | Path | None = None, gedcom_version: str = "7.0", redact_living: bool = True, reference_year: int | None = None, max_lifespan: int = 110, root_xref: str | None = None, direction: str = "both", max_generations: int = 20) -> dict[str, Any]`
  - Pass `source_path` when reading a file so the writer can reject the same file or an alias even with `overwrite=True`. A string parsed in memory has no path. An existing destination requires explicit overwrite. The writer publishes a complete UTF-8 file atomically and returns the report with `ok`, `output_path` and `bytes_written` in place of `gedcom`.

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
    1. Reasonably exhaustive research: at least 3 different searches, each with a repository and a result, in at least 2 repositories. A negative search (`result="negative"`) counts only when it also records search scope (`date_range` or `years`, plus `query` or `name_forms`/`forms`).
    2. Complete and accurate source citations: every assertion has a citation without open places and a classification (Original/Derivative/Authored x Primary/Secondary/Undetermined x Direct/Indirect/Negative). Every claim has at least one non-authored assertion that is both `original` and `primary`; `originals_extant=False` drops this last check when the originals were destroyed.
    3. Thorough analysis and correlation: every assertion has an analysis note, and every claim has one value that rests on at least 2 independent non-authored sources.
    4. Resolution of conflicting evidence: every conflict within a `claim_type` has `resolved`, a substantive `resolution_rationale`, and `resolution_source_ids` naming at least one non-authored `source_id` in the ledger; every namesake link has at least 2 independent non-authored sources.
    5. Soundly written conclusion based on the strongest evidence: never assessed (`passed` is `null`). A person writes it.
  - Assertion fields: `claim_type`, `value`, `citation`, `source_type`, `information_type`, `evidence_type`, `analysis`. Where they apply: `source_id`, `derived_from` (the `source_id` of the record that an index, transcript or abstract was made from), `repository`, `collection`, `page`, `resolved`, `resolution_rationale`, `resolution_source_ids`, `is_namesake_link`.
  - Search fields: `repository` (or `collection`, `archive`), `result` (`positive` or `negative`), and for negative searches: `date_range` or `years`, plus `query` or `name_forms`/`forms`.
  - Entries with the same `source_id`, the same citation, the same structured `(repository, collection, page)` locator, or linked by `derived_from`, are one source. The code cannot see that two differently worded citations without structured locators show the same record: whoever fills the ledger gives both entries the same `source_id` or structured locator. Authored works (such as online trees, genealogies, and compiled histories) never count as independent sources, even if labeled with primary information.
  - `gps_ready` means ready to write the conclusion, not proven. `score_pct` is the share of the checks that are met, not a measure of proof.
  - The check cannot see whether the research was exhaustive, whether a citation is accurate, whether two citations lead back to one origin, or whether two claim types contradict each other (`birth_year` and `birth_date`).
  - Returns `{"subject": str, "gps_ready": bool, "score_pct": int, "elements": list[dict], "conflicts": list[dict], "missing_requirements": list[str], "proof_argument_outline": str}`.

### `dna.py`
- `analyze_shared_cm(shared_cm: float, segments: int | None = None, endogamy_suspected: bool = False) -> dict[str, Any]`
  - Uses published Shared cM Project v4 empirical ranges (bundled static JSON data, zero network) to return ranked candidate relationships, relative-likelihood buckets, MRCA generation distance, half-relationship candidates, and endogamy/pedigree-collapse warnings. Each result names Version 4.0 (March 2020), states the 55,418 / nearly 60,000 sample-size caveat, and says the Gaussian score is not a posterior probability. No age, sex, or known-pedigree priors are applied.
  - Dataset update path: a later Shared cM Project release replaces `shared_cm_v4.json` and the matching `dataset`, `dataset_version`, and `dataset_date` strings. This kit does not fetch updates.
- `check_xdna_inheritance(path: list[str]) -> dict[str, Any]`
  - Validates whether an X-chromosome inheritance path (sequence of `"M"`/`"F"` from tester to ancestor) is biologically possible (no consecutive `"M" -> "M"` father-to-son transfers).
  - The size of the answer does not follow the size of `path`. `blocked_hops` lists at most `MAX_REPORTED_BLOCKED_HOPS` hops, earliest first, and `blocked_hops_truncated` is True when there were more; `blocked_hop_count` is always the number found in the whole path, and `possible` is read from that count. `explanation` writes the path out in full up to `MAX_PATH_STEPS_WRITTEN_OUT` entries and otherwise names how many there were. A path of ordinary length is answered exactly as before.

### `claim_check.py`
- `parse_report(text: str) -> list[Any]`
- `parse_catalogue(text: str) -> dict[str, Any]`
- `check_claim(subject: str, field: str, value: str, citations: Sequence[str], catalogue: Mapping[str, Mapping[str, Any]], *, record_type: str | None = None, quote: str | None = None, online: bool = False) -> dict[str, Any]`
- `check_report(claims: list[Any], catalogue: Mapping[str, Mapping[str, Any]], *, online: bool = False) -> dict[str, Any]`
  - Pass a JSON list or Markdown with fenced `claims` blocks to `parse_report`. Supply an independently reviewed JSON object to `parse_catalogue`. Duplicate keys are invalid.
  - Each report row requires string `subject`, `field`, `value`, `record_type` and a list of citation IDs in `citations`. An optional `quote` must occur verbatim in the transcript. The one-claim helper can also check just the subject and field when no type is supplied.
  - The catalogue maps IDs to records with `record_id`, `subject`, `record_type`, string `fields` and optional `transcript`, or to a single `derived_from` ID. Circular and missing targets contribute no evidence. Use opaque IDs. Online checks run only catalogue-supplied lookups via `query_open_archive`. See the kit README for the schema and example.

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
    | `land` | `grantor_or_patentee`, `record_type`, `county_state`, `date`, `book_page_or_patent_no`, `repository` | `grantee`, `land_office`, `certificate_number`, `legal_land_description`, `authority` |
    | `military` | `soldier`, `conflict_or_unit`, `record_type`, `series`, `repository` | `file_number` |
    | `dawes_roll` | `enrollee`, `nation`, `roll_category`, `census_card`, `repository` (or `nara_publication`); `roll_number` for the final roll | `record_type`: `final roll` (default), `enrollment card` or `application`; `series` takes the place of the film's title |
    | `newspaper` | `article_title`, `newspaper`, `city_state`, `date`, `page_column` | |
    | `cemetery` | `deceased`, `cemetery`, `place`; `observed` (who read or photographed the marker, and when) unless a digital image is cited | `marker_dates`, `memorial_id` |
    | `church` | `event_type`, `subject`, `church_name`, `place`, `date`, `repository` | `register_title`, `page_or_entry` |
    | `online_database` | `database_title`, `website`, `url`, `access_date`, `entry_detail` | `original_source` |
  - All types except `online_database` also take `series`, `record_group` and `repository`. For a digital image give `website`, `url` and `access_date` together; `repository` is then what the website cites. For an index entry or abstract use `online_database`; its `original_source` is what the website cites.
  - The land patent stub uses `document_type`, `issue_date` and `accession_number` in place of `record_type`, `date` and `book_page_or_patent_no` respectively. The original names take precedence when filled. Give the bare accession number. The formatter labels it separately from the certificate number.
  - Returns `{"source_type": str, "footnote": str, "short_note": str, "bibliography": str, "missing_fields": list[str], "unused_fields": list[str]}`.

### `ahnentafel.py` & `atlas.py`
- `build_ahnentafel_tracker(tree: GedcomTree, root_xref: str, *, max_generations: int = 6, redact_living: bool = True, reference_year: int | None = None, max_lifespan: int = 110) -> dict[str, Any]` — ancestor slots (1 = root, 2k = father, 2k+1 = mother), brick walls and pedigree collapse. `render_ahnentafel_markdown(tracker: dict[str, Any]) -> str` prints it.
- `build_atlas_payload(tree: GedcomTree, *, root_xref: str | None = None, redact_living: bool = True, reference_year: int | None = None, max_lifespan: int = 110, max_generations: int = 6, title: str = "Genealogy Research Atlas") -> dict[str, Any]` — data of the family atlas. `render_atlas_html(payload: dict[str, Any]) -> str` makes one HTML page of it. `export_atlas_html(tree, output_path, ...)` also writes the page to a file.

### `places_bundle.py`
- `build_places_bundle(ledger: dict[str, Any]) -> dict[str, Any]` returns `records` keyed by stable ID, `places` as a GeoJSON FeatureCollection and `redaction_report` with aggregate counts. The [places ledger and bundle contract](PLACES-BUNDLE.md) describes the private evidence, canonical records and official geometry.
- `export_places_bundle(ledger: dict[str, Any] | str | Path, output_dir: str | Path, *, force: bool = False, strict: bool = False) -> dict[str, Any]` accepts a dictionary or a ledger path and writes `records.json`, `places.geojson` and `redaction_report.json` together. The result contains `ok`, `written`, `exported_count`, `held_back_count` and `reasons`. Strict mode leaves the destination untouched if any record is withheld.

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

### `land_records.py`
- `build_land_search_links(surname: str, given_name: str = "", state: str = "", county: str = "", *, township: str = "", range: str = "", section: int | None = None, meridian: str = "", date_from: str = "", date_to: str = "", nation: str = "", dawes_roll: str = "") -> dict[str, Any]`
  - `open-genealogy land` and `land_search_links` share this offline planner. The CLI uses hyphens in place of underscores. The returned `query` contains the normalized GLO filters, `urls` the patent links and their `uses`, and `guidance` the next steps. `land_entry_files` links to NARA's instructions and order form. `county_deeds` contains matching county sources with `region`, `county`, `guidance` and a separate `guide_url` when available. An empty list says only that the catalog has no matching entry.
  - For Oklahoma or an explicit Five Tribes search, `allotments` gives the `nation` and `dawes_roll` inputs, index and collection links and guidance. Never infer a person's enrollment from a geographic search.
  - `citation_stub` is the argument object for `format_citation(**stub)` or `citation_format`. `citation_draft` shows the unfilled result. No terms are copied into a source citation. The [worked example](LAND-RECORDS.md) shows how to fill it.

### `epistemic.py`
Each JSON object has a fixed set of fields. Another name is refused, and the message lists the right ones: a `ValueError`, or in an operation of a delta the issue `unknown_field`, and then nothing is applied. Skipped in silence, `disagreements` for `discrepancies` let a disputed claim pass. Remarks go into `notes`, which claims, verifier packets, namesake entries, their candidates and search logs may have.
- `grade_epistemic_claim(claim: dict[str, Any]) -> dict[str, Any]` — Epistemic Schema v2 (`status` x `basis` + `parent_kind`) with anti-inflation rules. Empty citations (`{}`, `"n/a"`) do not count.
- `evaluate_blind_verification(claim: dict[str, Any], verifier_packet: dict[str, Any]) -> dict[str, Any]` — enforces strict `author_id != verifier_id` and `blind=True`. `checked_citations` must be citations of the claim.
- `evaluate_disambiguation(ledger_entry: dict[str, Any]) -> dict[str, Any]` — blocks premature namesake merges (`<2` corroborating facts or unexplained conflicts). Birth and death may be years, GEDCOM dates or ranges. A candidate has `birth_year` or `birth_date`, `death_year` or `death_date`, or is a person as `parse_gedcom` or `search_people` returns one; state all else as a fact.
- `assess_proof_checklist(*, action: str, independent_non_authored_sources: int = 0, has_original_primary: bool = False, originals_extant: bool = True, authored_only: bool = False, unresolved_conflicts: int = 0, blind_verified: bool = False, human_approved: bool = False, prior_status: str = "candidate", has_refuting_evidence: bool = False) -> dict[str, Any]` — self-reported checklist helper for unified promotion (`lead`..`confirmed`) and removal (`rollback`..`refute_confirmed`) levels; never returns `allowed`.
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
- `undo_import_batch(db_path: str | Path, batch_id: str, *, reviewer: str, reasoning: str = "Withdraw the selected GEDCOM import as a whole.", evidence_refs: list[str] | None = None) -> dict[str, Any]`
  - Deactivates one batch and appends a compensating event. A conflict returns `ok=false`, `error="undo_conflict"` and all `blocking_event_ids` in sequence order, with no changes.
- `record_gps_assertion(db_path: str | Path, entity_id: str, *, claim_type: str, value: str, source_citation: str | dict[str, Any], reasoning: str, evidence_refs: list[str] | None = None, source_type: str = "derivative", information_type: str = "undetermined", evidence_type: str = "direct", source_id: str | None = None, derived_from: str | None = None, analysis: str | None = None, status: str = "candidate", basis: str = "unverified", resolved: bool = False, resolution_rationale: str | None = None, reviewer: str = "local") -> dict[str, Any]`
  - Records cited GPS evidence and a GPS snapshot without changing canonical person fields; returns assertion, citation, evaluation and event IDs.
- `record_negative_search(db_path: str | Path, entity_id: str, *, archive_id: str, collection: str, query: str, date_range: str = "", status: str = "partial", hits: int = 0, notes: str = "", reviewer: str = "local", reasoning: str | None = None, evidence_refs: list[str] | None = None) -> dict[str, Any]`
  - Logs search coverage and negative-search gaps; returns search and event IDs.
- `propose_edit(db_path: str | Path, delta: dict[str, Any] | None = None, *, reasoning: str, evidence_refs: list[str], proposer_id: str = "local", proposer_kind: str = "human", expected_revision: str | None = None, entity_id: str | None = None, changes: dict[str, Any] | None = None, verifier_packet: dict[str, Any] | None = None, misread_correction: dict[str, Any] | None = None) -> dict[str, Any]`
  - Stages a validated delta without mutating research tables and returns a pending `proposal_id` and `dry_run_diff`. Removing a `documented`, `strongly_supported`, or `verified` relationship requires a blind `verifier_packet` and either a new `original`/`derivative` refuting citation or a `misread_correction` on the existing citation; removing an unsourced `candidate` relationship allows `evidence_refs=[]`. In the local CLI, `reviewer` on `approve_proposal` is a self-reported string (agent self-approval is blocked, while calling apps supply authenticated human confirmation—either per change or via a standing permission recorded when the signed-in person connected the assistant, paired with backups and rewind/undo via `undo_event`—never self-asserted by a model).
- `diff_proposal(db_path: str | Path, proposal_id: str) -> dict[str, Any]`
  - Returns the private preview for a staged proposal and whether its base revision is stale.
- `workspace_list_proposals(db_path: str | Path, *, state: str | None = None, limit: int = 100, offset: int = 0) -> dict[str, Any]`
  - Returns metadata-only proposal IDs, states and revision conflict flags without names or notes.
- `approve_proposal(db_path: str | Path, proposal_id: str, *, reviewer: str, reasoning: str, evidence_refs: list[str] | None = None) -> dict[str, Any]`
  - Rechecks the exact delta and OCC revision under one write lock; stale data returns `error="occ_conflict"`.
- `reject_proposal(db_path: str | Path, proposal_id: str, *, reviewer: str, reasoning: str, evidence_refs: list[str] | None = None) -> dict[str, Any]`
  - Records a human refusal for a pending proposal (including stale proposals).
- `undo_event(db_path: str | Path, event_id: str, *, reviewer: str, reasoning: str, evidence_refs: list[str] | None = None) -> dict[str, Any]`
  - Compensates an uncompensated event by ID, reporting overlapping writes as `undo_conflict` with `blocking_event_ids`.
- `resolve_duplicate(db_path: str | Path, resolution_id: str, *, ruling: str, reviewer: str, reasoning: str, evidence_refs: list[str], corroborating_facts: list[Any] | None = None, conflict_explanation: str = "") -> dict[str, Any]`
  - Records a human identity ruling for an active pending pair; refuses `same_person` without at least 2 independent non-name facts.
- `build_questions_report(db_path: str | Path, root_entity_id: str | None = None, fmt: str = "markdown", living_cutoff: int = 110, redact_living: bool = True) -> str`
  - Renders prioritized research questions in Markdown or HTML from one read-only snapshot. See [edit formats and examples](WORKSPACE-AND-INGESTION.md).
- `write_questions_report(db_path: str | Path, output: str | Path, report: str, *, force: bool = False) -> None`
  - Publishes a UTF-8 questions report atomically to a separate local file, refusing workspace, sidecar, GEDCOM, SQLite, symlink and network paths. Replacing an existing file requires `force=True`.

### `ingest.py`
- `import_gedcom(db_path: str | Path, source_path: str | Path, *, platform: str = "auto", reviewer: str = "local") -> dict[str, Any]`
  - Reads a GEDCOM export and commits one batch with its evidence and audit event. The result includes `batch_id`, `event_id`, revision, counts, `parser_warning_count` and `duplicate_candidates_truncated`. See [workspace and ingestion](WORKSPACE-AND-INGESTION.md) for linking rules.

### `cli.py` (command `open-genealogy`)
#### First run and installation checks

Run `uvx --from open-genealogy-kit open-genealogy demo` without a checkout or a GEDCOM. The installer may need to download the package. Both commands below work offline.

- `open-genealogy demo [--output-dir DIR]` audits the bundled synthetic tree. It creates a fresh `open-genealogy-demo-*` directory under the current directory by default. With `-o DIR` or `--output-dir DIR` it creates the requested directory if needed. It writes `sample.ged` for follow-up commands and a redacted, self-contained `atlas.html`. It refuses to replace either file. Open the absolute `output_path` locally.
- `open-genealogy doctor` checks Python 3.11 or newer and installed distribution versions. `data` gives the number of individuals in `sample.ged`, archives in `open_archives.json` and relationships in `shared_cm_v4.json`. With MCP installed it starts the server on stdio and checks a JSON-RPC `initialize` reply against the installed server version, with a ten-second timeout. `mcp_startup` is `ok` on success. A CLI-only install reports a null MCP version and `not_installed`, which is allowed. A failed startup (`failed`), missing or invalid data, missing or mismatched kit metadata or unsupported Python gives exit 1 with the diagnostic fields and `error` on stderr.

#### Output and status

Every command writes one UTF-8 JSON object to stdout by default. `--json` requests compact JSON and takes precedence over `--format`, even with `ahnentafel --format markdown` or `workspace questions`. Put `--json` before or after the command, including after an `archives` or `workspace` subcommand. Use `--format text` for a labelled list or `--format json` for indented JSON. `ahnentafel` also accepts `--format markdown`, `archives list` accepts `--format csv`, and `workspace questions` uses `--format markdown|html`. Help remains text. `--json --version` returns `{"version":"…"}`.

| Exit | Meaning | Where to read |
| --- | --- | --- |
| 0 | Command completed. Check the result for findings. | stdout |
| 1 | Command failed, for example an unreadable file, unknown individual, refused workspace approval/undo or failed audit chain check. | stderr, empty stdout |
| 2 | Invalid arguments. | stderr, empty stdout |
| 3 | A completed `--strict` check found a problem. | Same stdout result as without `--strict` |

With `--json` or `--format json`, exit 1 or 2 gives one object such as `{"ok":false,"error":"…"}` on stderr. `error` is a string. Some failures add details such as `candidates`, `blocking_event_ids` or delta `issues`. Without an explicit JSON request, argument errors include usage text. Runtime errors still use JSON.

`--strict` checks the entire result. `audit`, `claim-check` and `validate` fail it on `ok: false` (errors, excluding warnings alone). `vault-validate` and `disambiguate-check` use `valid`. `epistemic-check` uses `valid` or, with a verifier packet, `accepted`. `pii-scan` requires both `clean` and `complete`. `export-places-bundle LEDGER -o DIRECTORY` always redacts; use `--force` to replace an existing bundle, and with `--strict` any withheld record gives exit code 3 and an anonymous summary without writing files.

- `open-genealogy export-gedcom [FILE] -o OUTPUT --gedcom-version {5.5.1,7.0} [--root XREF] [--direction {ancestors,descendants,both}] [--max-generations N] [--living-cutoff YEARS] [--reference-year YEAR] [--no-redact] [--overwrite]`
  - The living cutoff is at least 110 years. Both `--no-redact` and `--overwrite` require their full spelling. The source is always protected. The JSON report goes to standard output.

All `workspace` commands use an explicit database path: `init`, `import`, `summary`, `entities`, `audit`, `undo-import`, `record-evidence`, `record-negative-search`, `propose`, `list-proposals`, `diff-proposal`, `approve`, `reject`, `resolve-duplicate`, `undo` and `questions`. A refused approval or undo or failed chain check returns the error object on stderr with exit code 1.

#### Selecting a GEDCOM

For `parse`, `audit`, `validate`, `trace`, `search`, `ahnentafel`, `export-atlas` and `export-gedcom`, the first file argument is optional. In `diff [file] file_b` the second file remains required. With one argument, `diff` uses the discovered file on the left and refuses to compare it to itself. Keep the XREF or query when omitting the file, for example `open-genealogy trace '@I1@' --json`.

An explicit path wins. Otherwise the command checks `--gedcom-dir DIR`, then the `OPEN_GENEALOGY_GEDCOM_DIR` environment variable, then the current directory, using the first configured directory only. It reads the sole regular `.ged` file (case insensitive, no recursion or symlinks). Discovery refuses a linked directory, a Windows junction or a Windows network or device path. Zero or multiple matches give exit 1 and a sorted `candidates` array of paths, empty for no matches. No candidate is opened on ambiguity. Local paths can be sensitive. Keep them local.

Automatic selection leaves the offline and living-person redaction defaults in place. Spell long options in full. In particular, `--no-redact`, `--overwrite` and `--online` require explicit opt-in.

#### Audits and validation pages

`open-genealogy audit family.ged --json` checks the whole file, including disconnected families. `summary` counts `individuals`, `families`, `sources`, `errors`, `warnings` and `brick_walls`. Each individual with at least one missing parent counts once, using the same parent selection as Ahnentafel. `brick_walls` lists up to five XREFs with `missing_parents` in file order.

`issues` lists up to five findings, prioritizing ancestry cycles, other errors, parser warnings, duplicate candidates and remaining warnings in that order. Ties retain validation order. A message longer than 200 characters is shortened to 200 and marked `message_truncated: true`. `issues_omitted` and `brick_walls_omitted` count unlisted entries. `parser_warning_count` counts all unreadable parts even if the parser capped its warning list.

`next_commands` contains argument arrays for validation and, when a brick wall is listed, Ahnentafel. Pass the arguments directly to the program without a shell. The `--` ends option parsing. For paths longer than 256 characters, substitute the original path for `FILE`. The suggestions use the privacy defaults.

`open-genealogy validate family.ged --severity error --limit 10 --offset 0 --json` filters findings in validation order and then returns a page. `--severity` accepts `all` (default), `error` or `warning`. `--limit` is 1–1000 (default 25) and `--offset` is the nonnegative number of matching issues to skip (default 0). `summary`, `ok` and `--strict` always reflect the entire tree, even when the page is empty.

`pagination` echoes `severity`, `limit` and `offset`. `total` counts all issues, `matched` counts those of the selected severity, `returned` counts this page, and `omitted` counts matches outside it. Continue at `next_offset` until it is `null`. The unpaged Python function `validate_gedcom` is unchanged.

#### JSON results

The following keys identify each result. See the module descriptions above for the domain fields. GEDCOM commands that derive results from damaged trees may also return `parser_warning_count`. All archive operations are offline unless `archives query` receives `--online`.

| Command | Result fields |
| --- | --- |
| `demo` | `ok`, `output_dir`, `sample_path`, `output_path`, `bytes_written`, `redact_living`, `audit` (same shape as the `audit` command) |
| `doctor` | `ok`, `python` (`version`, `supported`), `packages` (by distribution name), `data` (by filename), `mcp_startup` |
| `parse` | `version`, `individuals`, `families`, `sources`, `warnings`, `privacy` (when redacted) |
| `audit` | `ok`, `redact_living`, `summary`, `parser_warning_count`, `issues`, `issues_omitted`, `brick_walls`, `brick_walls_omitted`, `next_commands` |
| `validate` | `ok`, `summary`, `issues`, `pagination` |
| `trace` | `ok`, `root`, `ancestors`, `descendants`, `brick_walls`, `truncated` |
| `search` | `query`, `total_matches`, `matches`, `skipped_living_count` |
| `diff` | `summary`, `matched`, `unique_to_a`, `unique_to_b`, `conflicts`, `truncated` |
| `date` | `raw`, `valid`, `start_year`, `end_year`, `precision`, `calendar` |
| `gps` | `subject`, `gps_ready`, `elements`, `conflicts`, `missing_requirements` |
| `dna` | `shared_cm`, `candidate_count`, `candidates`, `likelihood_buckets`, `warnings`, `dataset`, `dataset_version`, `dataset_date`, `interpretation`, `sample_size_caveat`, `priors_applied` |
| `xdna` | `possible`, `blocked_hop_count`, `blocked_hops`, `explanation` |
| `cite` | `footnote`, `short_note`, `bibliography`, `missing_fields`, `unused_fields` |
| `land` | `query`, `urls`, `guidance`, `citation_stub`, `citation_draft`, `county_deeds`, `land_entry_files` |
| `archives list` | `count`, `archives`, `filters` |
| `archives urls` | `count`, `urls`, `query` |
| `archives query` | `ok`, `archive_id`, and `records` or a structured `error` with `code` and `message`. A refused query (including `online_disabled`) is a completed report on stdout with exit 0. |
| `ahnentafel` | `root_xref`, `slots`, `generation_summary`, `brick_walls`, `pedigree_collapse` |
| `export-atlas` | `ok`, `output_path`, `bytes_written`, `redact_living`, `root_xref`, `summary` |
| `export-gedcom` | `ok`, `output_path`, `bytes_written`, `version`, `redact_living`, `counts`, `redacted_individuals`, `warnings` |
| `export-places-bundle` | `ok`, `written`, `exported_count`, `held_back_count`, `reasons` |
| `claim-check REPORT --catalogue FILE [--online]` | `ok` and ordered `claims` with citation IDs by reason. A conflicting field wins over support (`contradicted`). Otherwise an exact match is `supported`, resolved records without support are `unsupported`, and no usable record is `unverifiable`. Duplicate or unusable citations fail strict mode even alongside support. The independence score counts distinct supporting record IDs divided by supporting citations, or zero without support. |
| `epistemic-check` | `valid` and `effective_status` for a claim, or `accepted` for blind verification |
| `disambiguate-check` | `valid`, `recommended_ruling`, `issues` |
| `brick-wall prepare` | `saved`, `withheld` after local terminal review and confirmation of a fresh output file |
| `brick-wall merge` | `review`, `searches`, `challenge_target`, `source_groups`, `conflicts`, `candidates`, `claims` in a [read-only comparison](FAMILY-BRICK-WALL.md) |
| `coverage-report` | `total_entries`, `by_status`, `duplicate_searches`, `open_gaps` |
| `vault-validate` | `valid`, `notes_checked`, `issue_count`, `issues`, `issues_truncated` |
| `pii-scan` | `clean`, `complete`, `files_scanned`, `finding_count`, `findings` |
| `delta-apply` | `ok`, `applied`, `base_revision`, `new_revision`, `issues`. Use `--dry-run` to leave the snapshot unchanged. |
| `workspace init` | `ok`, `workspace_id`, `schema_version`, `current_revision`, `privacy_notice` (and `windows_acl_note` on Windows) |
| `workspace import` | `ok`, `batch_id`, `platform`, `counts`, `event_id`, `current_revision`, `event_sha256`, `parser_warning_count`, `duplicate_candidates_truncated` |
| `workspace summary` | `ok`, `workspace_id`, `schema_version`, `current_revision`, `redact_living`, `counts` |
| `workspace entities` | `ok`, `workspace_id`, `entities` |
| `workspace audit` | `ok`, `event_count`, `head_sha256`, `events` (or `error`, `failed_seq` on stderr with exit 1) |
| `workspace undo-import` | `ok`, `batch_id`, `undo_of_event_id`, `deactivated_entities`, `event_id`, `current_revision`, `event_sha256` (or `error`, `blocking_event_ids` on stderr with exit 1) |
| `workspace record-evidence` | `ok`, `entity_id`, `assertion_id`, `citation_id`, `eval_id`, `event_id`, `current_revision`, `event_sha256` |
| `workspace record-negative-search` | `ok`, `entity_id`, `search_id`, `event_id`, `current_revision`, `event_sha256` |
| `workspace propose` | `ok`, `proposal_id`, `base_revision`, `state`, `dry_run_diff`, `event_id`, `current_revision`, `event_sha256` |
| `workspace list-proposals` | `ok`, `current_revision`, `redact_living`, `proposals` |
| `workspace diff-proposal` | `ok`, `dry_run`, `proposal_id`, `state`, `base_revision`, `current_revision`, `conflict`, `conflicts`, `added`, `modified`, `removed` |
| `workspace approve` | `ok`, `proposal_id`, `state`, `event_id`, `current_revision`, `event_sha256` (or `error="occ_conflict"` on stderr with exit 1) |
| `workspace reject` | `ok`, `proposal_id`, `state`, `event_id`, `current_revision`, `event_sha256` |
| `workspace resolve-duplicate` | `ok`, `resolution_id`, `ruling`, `event_id`, `current_revision`, `event_sha256` |
| `workspace undo` | `ok`, `undo_of_event_id`, `event_id`, `current_revision`, `event_sha256` (or `error="undo_conflict"`, `blocking_event_ids` on stderr with exit 1) |
| `workspace questions` | `ok`, `format`, `redact_living`, `report` (or `output` when `-o` is given; prints raw report unless `--json` is passed) |

## 2. MCP Tool Names (`packages/open-genealogy-mcp`)
19 offline read-only tools by default; tools 1–23 are read-only (`readOnlyHint: true`). Tool 24 (`workspace_propose_edit`) is the only write tool and requires two explicit startup flags.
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
18. `gedcom_export_gedcom` (offline, in memory, redacted by default)
19. `land_search_links` (offline)
20. `archives_query_public` (only registered/enabled when started with `--online`)
21. `workspace_summary` (only registered/enabled over stdio with `--workspace DB`; offline, no arguments, aggregate results only)
22. `workspace_list_proposals` (same gate; optional `state`, `limit`, `offset`)
23. `workspace_questions_report` (same gate; optional `root_entity_id`, `format`, `living_cutoff`, always living-redacted)
24. `workspace_propose_edit` (only registered/enabled over stdio with `--workspace DB --enable-workspace-proposals`; requires `delta.operations`, `reasoning` and `evidence_refs`, optional `expected_revision`). Saves a pending proposal only. Human decision tools are never registered.

`gedcom_export_gedcom` accepts `gedcom_text` or a local `gedcom_path` (stdio only), plus the options of `export_gedcom_text` and a character `offset` starting at 0. It never writes a file. Repeat with the same input and options, setting `offset` to `next_offset` until it is null. Concatenate the `gedcom` strings without a separator. Pages can end inside a line. `total_chars` and the report describe the entire export. Pages are capped at 70,000 characters and more than 50 warnings are grouped by code with counts preserved.

## 3. Packaging & Cross-Host Guarantees
- For the CLI, use `pipx install open-genealogy-kit` or `uv tool install open-genealogy-kit`.
- For both commands, choose `pipx install --include-deps open-genealogy-mcp`, `uv tool install --with-executables-from open-genealogy-kit open-genealogy-mcp`, or `python -m pip install open-genealogy-mcp` inside a virtual environment. The kit owns the `open-genealogy` console script and MCP owns `open-genealogy-mcp`. The MCP wheel also exposes the CLI through `pipx.run` for `pipx run --spec open-genealogy-mcp open-genealogy demo`. This keeps each executable in a single distribution's installation record.
- Core `open-genealogy-kit`: Python >= 3.11, **zero third-party runtime dependencies** (stdlib only).
- MCP `open-genealogy-mcp`: Python >= 3.11, pure-stdlib MCP JSON-RPC 2.0 (`stdio` + hardened stateless `--http`), depends only on `open-genealogy-kit>=0.2.0,<0.3.0`.
- Single version source of truth checked by `scripts/validate_plugin.py` across all host manifests.
