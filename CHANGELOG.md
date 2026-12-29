# Changelog

## Unreleased

- Added [GEDCOM export](https://github.com/ParaProServices/open-genealogy-kit/issues/5) for a tree or branch in 5.5.1 and 7.0. The Python API, CLI and read-only MCP tool hide living and restricted people by default. Private transfers can retain vendor fields and citation details.
- Added a three-command quickstart, a synthetic atlas tour and validation examples.
- Added contributor guidance, issue forms, a pull request checklist and a [roadmap](docs/roadmap.md).
- Added a Grok Bot walkthrough and CLI alternatives to the research skill and client installer.

## [0.1.1](https://github.com/ParaProServices/open-genealogy-kit/releases/tag/v0.1.1) — 2026-12-28

- Protected sensitive text in GEDCOM identifiers and limited the number of parser warnings displayed while retaining the total count.
- Bounded candidate comparisons in tree diffs and added a `truncated` flag when the comparison reaches the limit.

## [0.1.0](https://github.com/ParaProServices/open-genealogy-kit/releases/tag/v0.1.0) — 2026-12-26

- Released the offline genealogy library, command line, read-only MCP server and agent skills, including GEDCOM validation, living-person redaction and HTML atlas export.
