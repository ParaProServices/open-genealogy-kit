# Changelog

## Unreleased

- Added the [family-brick-wall skill](docs/FAMILY-BRICK-WALL.md), a reviewed JSON handoff and an offline comparison of relatives' findings.

## [0.2.0](https://github.com/ParaProServices/open-genealogy-kit/releases/tag/v0.2.0) — 2026-12-29

- Added [GEDCOM export](https://github.com/ParaProServices/open-genealogy-kit/issues/5) for full trees and directional ancestor/descendant branches in GEDCOM 5.5.1 and 7.0 via Python (`export_gedcom_text`, `export_gedcom_file`), CLI (`open-genealogy export-gedcom`) and the read-only MCP tool (`gedcom_export_gedcom`). Living and restricted people are redacted by default with fresh record identifiers; `--no-redact` retains vendor fields and citation details for private transfers.
- Added an opt-in local [SQLite research workspace](docs/WORKSPACE-AND-INGESTION.md) (`open-genealogy workspace ...`) supporting multi-platform GEDCOM ingestion, canonical entity IDs, an append-only SHA-256 audit chain, GPS evidence and negative-search logging, staged edit proposals with optimistic concurrency checks, human approval/rejection/undo, duplicate-candidate disambiguation and living-redacted Markdown/HTML research-questions reports. Added opt-in stdio MCP workspace tools (`workspace_summary`, `workspace_list_proposals`, `workspace_questions_report` with `--workspace`, plus staging-only `workspace_propose_edit` with `--enable-workspace-proposals`).
- Added offline [land records search planning](docs/LAND-RECORDS.md) (`open-genealogy land` / `land_search_links`) covering BLM GLO land patents, NARA land-entry files, Five Tribes allotments and county deeds with Evidence Explained citation stubs, plus `PROP`/`RESI` legal land description extraction during GEDCOM validation and 6 new manual-only catalog sources (67 sources across 19 countries; since expanded to 84 sources across 21 countries in #51).
- Added offline [places bundle export](docs/PLACES-BUNDLE.md) (`open-genealogy export-places-bundle`) and the `export-places-bundle` Agent Skill (6 bundled skills total).
- Added CSV output for `open-genealogy archives list --format csv` with formula-injection neutralization, plus `open-genealogy demo`, `open-genealogy doctor`, `open-genealogy audit`, paged `validate` and automatic single-file GEDCOM discovery.
- Added a three-command quickstart, synthetic atlas tour, Grok Bot walkthrough, contributor guidance, issue forms, pull request checklist and [roadmap](docs/roadmap.md).
- Expanded [Python CI](docs/CI.md) with strict `mypy` + `py.typed` markers for both packages, Ruff lint and format checks, 90% per-package statement and branch coverage enforcement (>95% combined), malformed-GEDCOM property tests, multi-platform export fixtures and 10,000-person validation/diff performance guards.

## [0.1.1](https://github.com/ParaProServices/open-genealogy-kit/releases/tag/v0.1.1) — 2026-12-28

- Protected sensitive text in GEDCOM identifiers and limited the number of parser warnings displayed while retaining the total count.
- Bounded candidate comparisons in tree diffs and added a `truncated` flag when the comparison reaches the limit.

## [0.1.0](https://github.com/ParaProServices/open-genealogy-kit/releases/tag/v0.1.0) — 2026-12-26

- Released the offline genealogy library, command line, read-only MCP server and agent skills, including GEDCOM validation, living-person redaction and HTML atlas export.
