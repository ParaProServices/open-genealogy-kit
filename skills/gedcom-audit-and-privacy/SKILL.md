---
name: gedcom-audit-and-privacy
description: "Audit GEDCOM 5.5.1/7.0 trees for broken XREFs, impossible ages, cycles, duplicate profiles, people without sources, brick walls, and safe living-person redaction."
license: MIT
metadata:
  author: "ParaProServices"
  version: "0.1.1"
---

# GEDCOM Audit & Privacy Redaction

Use `gedcom_parse_summary`, `gedcom_validate`, `gedcom_trace_lineage`, `gedcom_ahnentafel`, `gedcom_export_atlas`, `gedcom_search_people`, `gedcom_diff_trees`, and `genealogy_parse_date` to systematically audit any `.ged` export:

1. Treat user GEDCOM files as strictly read-only until each proposed edit, merge, or relationship link is explicitly approved by the user.
2. Run `gedcom_validate` first to identify structural errors (broken `@I...@` / `@F...@` pointers, ancestor cycles, birth-after-death, implausible parent ages, duplicate candidates).
3. Run `gedcom_search_people` (with Soundex/diacritic folding and living-person protection) to locate target individuals or surname clusters, and `genealogy_parse_date` to normalize historical/dual-calendar date strings.
4. Run `gedcom_trace_lineage` (`direction="ancestors"`) and `gedcom_ahnentafel` with `redact_living=True` to map Ahnentafel slots (`proposed` vs `source_backed`), detect pedigree collapse, and enumerate exact brick-wall leaves.
5. When reconciling two relatives' exports, run `gedcom_diff_trees` to isolate conflicting dates/places before proposing any edit, and render a living-redacted offline summary via `gedcom_export_atlas`.
6. Use `gedcom_export_gedcom` for an in-memory GEDCOM copy. For a branch, supply `root_xref`, `direction` and `max_generations`. Repeat with `offset=next_offset` until `next_offset` is null and join the `gedcom` pages without separators.
7. To write a copy locally, use `open-genealogy export-gedcom family.ged -o shared.ged --gedcom-version 7.0` or choose `5.5.1` for older readers. Review the warnings and validate the copy. Redacted exports renumber XREFs, so use the identifiers from the copy when reviewing it.
8. Keep `redact_living` enabled for shareable output. Check notes and media paths for people who have no record of their own.
