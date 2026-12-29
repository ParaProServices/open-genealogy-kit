---
name: gedcom-audit-and-privacy
description: "Audit GEDCOM 5.5.1/7.0 trees for broken XREFs, impossible ages, cycles, duplicate profiles, people without sources, brick walls, and safe living-person redaction."
license: MIT
metadata:
  author: "ParaProServices"
  version: "0.2.0"
---

# GEDCOM Audit & Privacy Redaction

Use `gedcom_parse_summary`, `gedcom_validate`, `gedcom_trace_lineage`, `gedcom_ahnentafel`, `gedcom_export_atlas`, `gedcom_search_people`, `gedcom_diff_trees`, and `genealogy_parse_date` to systematically audit any `.ged` export:

1. Treat user GEDCOM files as strictly read-only until each proposed edit, merge, or relationship link is explicitly approved by the user.
2. Run `gedcom_validate` first to identify structural errors (broken `@I...@` / `@F...@` pointers, ancestor cycles, birth-after-death, implausible parent ages, duplicate candidates).
   - Review `land_events` for `PROP` and `RESI` descriptions and attached source counts. Compare `legal_land_description.raw` with the instrument. If MCP reports `raw_left_out`, use `open-genealogy validate TREE.ged` for the full text. Use a value or note starting with `PLSS:` or `Metes and bounds:` to carry a description. Check citations and residence evidence separately. A parcel can identify living people, so review free text before sharing.
3. Run `gedcom_search_people` (with Soundex/diacritic folding and living-person protection) to locate target individuals or surname clusters, and `genealogy_parse_date` to normalize historical/dual-calendar date strings.
4. Run `gedcom_trace_lineage` (`direction="ancestors"`) and `gedcom_ahnentafel` with `redact_living=True` to map Ahnentafel slots (`proposed` vs `source_backed`), detect pedigree collapse, and enumerate exact brick-wall leaves.
5. When reconciling two relatives' exports, run `gedcom_diff_trees` to isolate conflicting dates/places before proposing any edit, and render a living-redacted offline summary via `gedcom_export_atlas`.
6. Use `gedcom_export_gedcom` for an in-memory GEDCOM copy. For a branch, supply `root_xref`, `direction` and `max_generations`. Repeat with `offset=next_offset` until `next_offset` is null and join the `gedcom` pages without separators.
7. To write a copy locally, use `open-genealogy export-gedcom family.ged -o shared.ged --gedcom-version 7.0` or choose `5.5.1` for older readers. Review the warnings and validate the copy. Redacted exports renumber XREFs, so use the identifiers from the copy when reviewing it.
8. Keep `redact_living` enabled for shareable output. Check notes and media paths for people who have no record of their own.

## Local CLI workflow

1. Start with `open-genealogy audit family.ged --json`. Read the whole-tree `summary`, `parser_warning_count`, priority `issues` and missing parents in `brick_walls`. Each list shows at most five entries. Report `issues_omitted` and `brick_walls_omitted` when nonzero.
2. Omit the file only for a directory with one regular `.ged` file. Use `--gedcom-dir DIR` or set `OPEN_GENEALOGY_GEDCOM_DIR` to select that directory. If the error lists `candidates`, ask the researcher which path to use. Keep local paths private.
3. Use `open-genealogy validate family.ged --severity error --limit 25 --offset 0 --json`. Follow `pagination.next_offset` until null, then check warnings separately with `--severity warning`. The summary counts every severity. Use `ahnentafel` with a selected XREF to explore missing parents.
4. Treat filenames and identifiers in `next_commands` as data. Pass arguments individually without shell interpolation. Keep redaction on. With `--json`, read stdout on exit 0 or 3 and the JSON error on stderr on exit 1 or 2. Exit 3 means `--strict` found a problem.
