# open-genealogy-mcp

<!-- mcp-name: io.github.ParaProServices/open-genealogy-mcp -->

Offline-first Model Context Protocol (MCP) server for [`open-genealogy-kit`](https://github.com/ParaProServices/open-genealogy-kit) (listed on [Glama](https://glama.ai/mcp/servers/ParaProServices/open-genealogy-kit)). Read-only by default.

[![Indexed on TensorBlock MCP Index](https://mcp-index.tensorblock.co/v1/servers/github-paraproservices-open-genealogy-kit-20cc9171/badge.svg)](https://www.tensorblock.co/mcp/servers/github-paraproservices-open-genealogy-kit-20cc9171)

[![Three generations of the synthetic Alder family in the offline atlas, with the root person marked Living](https://raw.githubusercontent.com/ParaProServices/open-genealogy-kit/main/assets/atlas-demo.png)](https://raw.githubusercontent.com/ParaProServices/open-genealogy-kit/main/assets/atlas-demo.gif)

`gedcom_export_atlas` returns the HTML in memory. Open the image for a tour of the four views or [try the synthetic tree](https://github.com/ParaProServices/open-genealogy-kit#quickstart).

## Quickstart

For a persistent installation of both `open-genealogy-mcp` and `open-genealogy`, choose one command.

- `pipx install --include-deps open-genealogy-mcp`
- `uv tool install --with-executables-from open-genealogy-kit open-genealogy-mcp`
- `python -m pip install open-genealogy-mcp` in an active virtual environment

Run `open-genealogy doctor` to check both packages, the bundled data and an offline MCP startup. Try `open-genealogy demo` for a synthetic audit and a redacted HTML atlas. For a single run with pipx, use `pipx run --spec open-genealogy-mcp open-genealogy demo`.

```bash
# Offline default (zero network egress, 19 read-only tools + 6 Agent Skills)
uvx open-genealogy-mcp

# Opt-in allowlisted public archive queries (LoC Chronicling America, Open Archives NL, WikiTree, Wikidata)
uvx open-genealogy-mcp --online

# Restrict local .ged file reads to an explicit directory
uvx open-genealogy-mcp --allowed-dir /path/to/gedcoms

# Read the summary, proposal queue and redacted research questions over stdio
uvx open-genealogy-mcp --workspace /private/research.sqlite

# Separately opt in to saving pending proposals and their audit events
uvx open-genealogy-mcp --workspace /private/research.sqlite --enable-workspace-proposals
# Stateless Streamable HTTP transport (loopback only by default; gedcom_path disabled in HTTP mode)
uvx open-genealogy-mcp --http --host 127.0.0.1 --port 8765
```

## Security & Privacy Defaults

- **Workspace access**. `--workspace DB` adds the read-only `workspace_summary`, `workspace_list_proposals` and `workspace_questions_report` tools. The additional `--enable-workspace-proposals` flag allows `workspace_propose_edit` to save a proposal with reasoning and local evidence IDs. Reviewers approve, reject, resolve duplicates and undo through the local CLI only. Both flags respect `--allowed-dir` and are refused over HTTP. The underlying database stores living people unredacted. See the [private workspace guide](https://github.com/ParaProServices/open-genealogy-kit/blob/main/docs/WORKSPACE-AND-INGESTION.md).
- **Offline by default**: `archives_query_public` is not even registered unless `--online` is passed.
- **110-year living-person redaction**: enabled by default across all GEDCOM tools (`redact_living=True`).
- **Strict file boundary**: `gedcom_path` is disabled in `--http` mode; in `stdio` mode only regular `.ged`/`.gedcom` files with a valid `0 HEAD` header (no symlinks, bounded 10 MiB read, optional `--allowed-dir` allowlist) are accepted.
- **Streamable HTTP hardening**: validates `Host`, `Origin`, `Content-Type: application/json`, `Accept`, socket timeouts, and concurrency caps. It has no login. Behind a reverse proxy, name the public host with `--allow-host` and let the proxy do TLS and the login. `--allow-origin` admits requests that carry this `Origin`; there are no CORS answers, so a web page on another site cannot call the server.
- **No silent gaps**: inside a ledger, claim or coverage log, a field name that the tool does not know is an error that lists the names it knows. So is an unknown region or category of the archive list.
- **Errors in the server itself**: the answer says only "Internal tool execution error"; the cause goes to stderr.

## Long answers

Chat apps limit the length of an answer (Claude Desktop and claude.ai: about 150,000 characters). So `gedcom_validate`, `vault_validate_markdown` and `gedcom_diff_trees` list 25 entries of each kind and count the others; `limit` (up to 1,000) and `offset` give the rest. `gedcom_export_atlas` leaves out a page of more than 70,000 characters; `open-genealogy export-atlas TREE.ged --output atlas.html`, from the package `open-genealogy-kit`, writes it to a file.

The read-only `gedcom_export_gedcom` tool returns a GEDCOM 5.5.1 or 7.0 copy in memory. Living and restricted people are hidden by default. Give it `gedcom_text` or a local `gedcom_path` (stdio only). Use `root_xref`, `direction` and `max_generations` for a branch. For large exports, keep the input and options unchanged, pass each `next_offset` back as `offset` until it is null, and join the `gedcom` strings without adding separators. Review free text before sharing.

## Protocol versions

2026-07-28, 2025-11-25, 2025-06-18, 2025-03-26 and 2024-11-05, over stdio and HTTP.
