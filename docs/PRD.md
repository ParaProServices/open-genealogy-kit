# PRD: `open-genealogy-kit` — Open-Source Genealogy Research Toolkit, MCP Server & Universal Multi-Bot Plugin

- **Status:** v0.1.0
- **Maintainers:** ParaProServices Open Source Engineering
- **License:** MIT (strictly zero private family data, zero customer data, zero secrets)

## 1. Problem & Goal

Genealogists and everyday families increasingly ask AI assistants (Grok Bot, Muse Bot, Claude, ChatGPT, Gemini, Hermes, OpenClaw, OpenBot) to help trace ancestors, audit family trees, interpret DNA centiMorgan matches, and locate historical records. Today, raw LLMs fail in four predictable ways:

1. **Hallucinated lineages & conflated namesakes** (linking ancestors by name alone without Genealogical Proof Standard rigor).
2. **Broken or corrupted GEDCOM trees** (LLMs cannot reliably parse, cross-check, or diff large GEDCOM 5.5.1/7.0 exports in plain context).
3. **Living-person PII leaks** (users paste raw GEDCOMs containing living relatives into cloud chats without redaction).
4. **Fragmented paywalled lock-in & plugin friction** (users lack a single, one-click open-source toolkit that connects them to free global public archives across every major AI assistant).

**Goal** — Build a privacy-first Python standard-library toolkit (`open-genealogy-kit`), a thin MCP server that is read-only by default (`open-genealogy-mcp`), and a universal multi-host plugin layer.

## 2. Target Platforms & Packaging Strategy

| Platform | Transport (v0.1.0) | Manifest / Packaging | Directory / Distribution |
| --- | --- | --- | --- |
| **Grok Bot / Grok Build** | Local `stdio` (`uvx`) | `.grok-plugin/plugin.json` + root `mcp.json` | PR to `xai-org/plugin-marketplace` (40-hex commit SHA) |
| **Cursor** | Local `stdio` (`uvx`) | `.cursor-plugin/plugin.json` (strict `author: {name}`) + `mcp.json` | Cursor Plugin Marketplace |
| **Claude (Code + Desktop)** | Local `stdio` (`uvx`) | `.claude-plugin/plugin.json` + `skills/` (+ `.mcpb` release asset) | `claude.ai/directory/manage` (Plugin bundle) |
| **ChatGPT & Codex** | Local `stdio` (`Desktop only`) / v0.2.0 HTTPS `/mcp` | Root Agent Plugins v1.0.0 `plugin.json` + `mcp.json` + `skills/` | `platform.openai.com/plugins` |
| **Gemini CLI** | Local `stdio` (`uvx`) | Root `gemini-extension.json` + GitHub topic `gemini-cli-extension` | Auto-crawled by `geminicli.com/extensions` |
| **Hermes Agent** | Local `stdio` (`uvx`) | `plugin.json` + `mcp.json` + `skills/` | PR to `NousResearch/hermes-agent` (`plugin-catalog/`) |
| **OpenClaw & ClawHub** | Local `stdio` (`uvx`) | `openclaw.plugin.json` + Agent Plugins v1.0.0 bundle | `clawhub.ai/plugins/publish` |
| **Meta Muse Bot / Muse Code** | Muse Code `stdio` (v0.1.0); Consumer Muse HTTPS `/mcp` (v0.2.0) | `~/.config/muse/settings.json` / `platform.muse.ai` | `platform.muse.ai` (needs the endpoint of a hosted service and a review: [guidelines](https://platform.muse.ai/docs)) |
| **OpenBot** | `openbot.run` local `stdio` (v0.1.0); `open.bot` HTTPS `/mcp` (v0.2.0) | Plugin card / AG-UI MCP | `openbot.run` / `open.bot` |
| **Official MCP Registry** | `pypi` / `uvx` `stdio` | Root `server.json` (`io.github.ParaProServices/open-genealogy-mcp`) | GitHub OIDC `mcp-publisher` |

## 3. Architecture & Data Flow

```mermaid
flowchart LR
    U[User / Family Researcher] --> B["AI Host: Grok / Muse / Claude / ChatGPT / Gemini / Hermes / OpenClaw / OpenBot / Cursor"]
    B -->|stdio or opt-in Streamable HTTP| M["open-genealogy-mcp (read-only by default)"]
    M --> C["open-genealogy-kit (Pure Python Stdlib Core)"]
    C --> G["gedcom.py + gedcom_writer.py + privacy.py (5.5.1/7.0 Parser, Writer, Validator, Diff, 110yr Living Redaction)"]
    C --> P["gps.py + citations.py (Ledger Check for GPS Components 1-4, Conflict Check, Evidence Explained-Style Citations)"]
    C --> D["dna.py (Shared cM v4 relative likelihoods + X-DNA Inheritance Check)"]
    C --> A["archives.py (Offline Global Archive Registry + Opt-In SSRF-Hardened Public Queries)"]
    C --> V["ahnentafel.py + atlas.py + epistemic.py + vault_validator.py + pii_guard.py (Ancestor Slots, HTML Atlas, Claim Grading, Vault and Privacy Checks)"]
    U -->|local CLI review| W["Optional private SQLite workspace"]
    M -.->|stdio with workspace flag| W
    A -. "--online opt-in + HTTPS allowlist + private-IP block" .-> PUB["Verified Free Global Public Archives (LoC, Open Archives NL, WikiTree, Wikidata)"]
```

## 4. State Flow: Evidence & Proof Lifecycle

```mermaid
stateDiagram-v2
    [*] --> RawSource: Export GEDCOM or cite public archive
    RawSource --> RedactedView: Default living-person redaction (110yr rule)
    RedactedView --> ProposedAssertion: Extract claim + Evidence Explained citation
    ProposedAssertion --> ConflictCheck: Compare the values of each claim (kit), cross-check ages, DNA cM, FAN club (researcher)
    ConflictCheck --> NeedsReview: Contradiction or single-fact namesake risk
    ConflictCheck --> GPSReady: >=2 independent sources per claim (one original, some primary information) + search log
    NeedsReview --> ProposedAssertion: Additional archive search (positive + negative log)
    GPSReady --> HumanVerified: Genealogist writes or approves the conclusion (GPS component 5)
    HumanVerified --> [*]
```

### Optional persistent research workflow

Researchers keep Gramps or webtrees as their tree editor. They import GEDCOM copies and accumulate GPS assertions, complete citations, negative searches and review decisions under stable workspace IDs. Original GEDCOMs are always read-only. Reviewed changes apply to the local database. Researchers can enter the conclusions in their editor manually. GEDCOM export and synchronization are separate work.

- A proposal for a person, event, relationship or citation shows an exact dry-run diff. Staging and rejection leave canonical records unchanged. Human approval rechecks the research revision and commits the whole change with its inverse. Undo lists any later active blockers or appends a compensating event.
- Every proposal and human decision records a rationale and evidence IDs in a hash-chained audit log. Identity rulings require a reviewer. A same-person ruling needs at least two independent facts beyond the name and an explanation for any conflicts.
- The offline questions report prioritizes missing parents by generation, GPS conflicts, missing primary citations, coverage gaps and pending duplicates. Markdown and HTML redact living people by default.
- Only stdio with `--workspace DB` enables redacted workspace reads. Adding `--enable-workspace-proposals` enables staging alone. Approval, rejection, duplicate decisions and undo stay outside MCP. See [ADR-0002](ADR-0002-workspace.md) and the [workflow](WORKSPACE-AND-INGESTION.md).

## 5. Non-Negotiable Security & Privacy Controls

1. **Zero Private Family Data in OSS Repo:** Only synthetic/historical fixtures (`tests/fixtures/*.ged`) ever enter tests.
2. **Offline & Read-Only by Default** — All 19 core MCP tools perform zero network calls and zero writes to user GEDCOM files.
3. **Fail-Closed Living-Person Privacy** — `redact_living=True` is the default on summaries, searches, traces, diffs and exports.
4. **Opt-In `--online` Public Archives Only:** Public archive queries are disabled unless the MCP server is explicitly started with `--online`, enforce HTTPS-only allowlisted hostnames, block loopback/private/link-local/RFC1918/ULA IPs (DNS-rebinding safe), cap response size (`<= 2 MiB`), rate-limit per host, and tag all returned data as untrusted external content.

## 6. Acceptance Criteria (v0.1.0 Prototype -> Release Gate)

- `open-genealogy-kit` implements all core modules + `open-genealogy` CLI with `>= 90%` unit test coverage (100% offline/mocked tests, zero live network calls in CI).
- `open-genealogy-mcp` passes full MCP `stdio` JSON-RPC round-trip tests (and `--http` Streamable HTTP smoke test) for all 19 offline tools + `--online` opt-in guard (20 total).
- `scripts/validate_plugin.py` passes strict schema validation across all host manifests + `server.json` + `skills/` with zero version/ID drift.
- Independent adversarial code, security, and full-history PII audits completed, with all correctness and security findings folded before public release.
