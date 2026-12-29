# ADR-0001: Architecture for `open-genealogy-kit` & Universal Multi-Host Plugin Packaging

- **Date:** 2026-12-24
- **Status:** Accepted (v0.1.0)
- **Authors:** ParaProServices Engineering

## Context

We need an open-source genealogy toolkit that is:
1. Easy to install across 9+ AI hosts (Grok Bot, Muse Bot, Claude, ChatGPT, Gemini CLI, Hermes, OpenClaw, OpenBot, Cursor) and standard MCP clients.
2. Safe for sensitive family history (living-person redaction, zero accidental writes, zero SSRF, zero credential exposure).
3. Strictly isolated from private family research repositories and local family data.
4. Fast to test and verify locally with minimal dependency surface.

## Decisions

### 1. Monorepo with Two Cleanly Separated PyPI Packages
- `packages/open-genealogy-kit` (`open-genealogy-kit`): Pure Python 3.11+ **stdlib only** (zero third-party runtime dependencies). Contains all domain logic (`gedcom`, `privacy`, `gps`, `dna`, `citations`, `archives`, `ahnentafel`, `atlas`, `epistemic`, `pii_guard`, `vault_validator`, `cli`).
- `packages/open-genealogy-mcp` (`open-genealogy-mcp`): Thin MCP adapter exposing read-only tools over `stdio` (default, zero hosting cost) and optional stateless `--http` Streamable HTTP (for v0.2.0 cloud directories: ChatGPT Web/Mobile, Meta Muse `platform.muse.ai`, `open.bot`, and paired Claude remote connectors).

### 2. Portable Agent Plugins v1.0.0 Core + Thin Host Overlays
- Root `plugin.json` + `mcp.json` + `skills/` conform to Agent Plugins v1.0.0 (`https://agent-plugins.org`), natively ingested by ChatGPT/Codex, OpenClaw/ClawHub, and Hermes.
- Thin host overlays:
  - `.claude-plugin/plugin.json` & `.claude-plugin/marketplace.json` (plus `.mcpb` GitHub Release packager for offline Claude Desktop installs; Claude hooks never named `hooks/hooks.json` so Gemini/Grok don't auto-load them)
  - `.cursor-plugin/plugin.json` (strict schema: `author` allows only `name` + optional `email`, no `url`)
  - `.grok-plugin/plugin.json` (paired with `xai-org/plugin-marketplace` catalog entry at publish time)
  - `.codex-plugin/plugin.json` & `.codex-plugin/mcp.json`
  - `gemini-extension.json` (auto-discovered by `geminicli.com/extensions` via topic `gemini-cli-extension`)
  - `openclaw.plugin.json` (with explicit `configSchema`)
  - `server.json` (Official MCP Registry `io.github.ParaProServices/open-genealogy-mcp`)
- Single CI validator (`scripts/validate_plugin.py`) verifies version parity, JSON schema compliance, skill frontmatter, and zero cross-host manifest collisions.

### 3. Read-Only & Offline by Default
- All 19 core MCP tools are marked `readOnlyHint: true` and make zero network calls. The GEDCOM writer returns text in memory through MCP. Only the CLI and Python file API publish a copy on disk.
- [ADR-0002](ADR-0002-workspace.md) extends the local CLI with an optional private SQLite workspace. Stdio can read one operator-selected workspace. A second startup flag enables staging proposals only. The human decision commands have no MCP bindings.
- Public archive queries (`archives_query_public`) are registered only when `--online` is passed at server startup and enforce strict HTTPS hostname allowlists + DNS-level private-IP blocking + response size/rate caps.

### 4. Strict Private-vs-Public Separation
- Private family exports (GEDCOMs, DNA data, and media) stay strictly in user-owned local storage or private repositories, never inside this toolkit.
- `open-genealogy-kit` contains only synthetic/public-domain test fixtures and public open-archive metadata.

```mermaid
sequenceDiagram
    participant User
    participant Host as AI Bot / IDE Host
    participant MCP as open-genealogy-mcp (stdio / --http)
    participant Core as open-genealogy-kit (stdlib)
    participant Pub as Allowlisted Open Archive

    User->>Host: Audit tree + find missing parents
    Host->>MCP: tools/call gedcom_validate (read-only)
    MCP->>Core: validate_gedcom(tree)
    Core-->>MCP: JSON issues + summary (living redacted)
    MCP-->>Host: Structured audit result
    Host->>MCP: tools/call gps_evaluate_evidence
    MCP->>Core: evaluate_gps(assertions, searches)
    Core-->>MCP: Open points + conflict report + proof outline
    opt Started with --online
        Host->>MCP: tools/call archives_query_public
        MCP->>Core: SSRF-checked HTTPS GET (allowlist + rate limit)
        Core->>Pub: Public API query
        Pub-->>Core: Public records
        Core-->>MCP: Untrusted-content wrapped results
    end
    MCP-->>Host: Research plan with the open points
    Host-->>User: Cited next steps
```

## Consequences

- **Pros:** Zero runtime bloat in core; deterministic offline testing; one-command `uvx open-genealogy-mcp` across all local hosts; clean upgrade path to stateless HTTPS Streamable HTTP in v0.2.0 for cloud-only bot directories.
- **Trade-offs:** ChatGPT Web/Mobile Directory and `open.bot` require a hosted HTTPS `/mcp` deployment, and a listed connector of the Muse App the endpoint of a service ([guidelines](https://platform.muse.ai/docs)) (deferred to v0.2.0 after operator spend/hosting GO).
