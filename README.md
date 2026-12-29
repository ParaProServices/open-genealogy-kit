# open-genealogy-kit

Open-source, privacy-first genealogy research toolkit, read-only MCP server, and universal multi-agent plugin for **Grok Bot, Muse Code, Claude, ChatGPT / Codex, Antigravity, Gemini CLI, Hermes, OpenClaw, OpenBot, and Cursor**.

- **Zero third-party runtime dependencies** (100% Python 3.11+ standard library across both `open-genealogy-kit` and `open-genealogy-mcp`).
- **Offline & fail-closed by default**: GEDCOM parsing, validation, 110-year living-person redaction, Genealogical Proof Standard (GPS) evidence checks, Shared cM v4 DNA math, X-DNA inheritance checks, Evidence Explained-style citations, and a catalogue of 61 archives and directories work with **zero network calls**.
- **Opt-in public archives only**: Live HTTPS queries (`archives_query_public`) are not even registered unless `--online` is explicitly passed, enforce SSRF/private-IP guards & rate limits, and hard-block sites whose verified Terms of Service prohibit automation.

## 1-Minute Install Across Every Bot & Client

`uvx` comes with [uv](https://docs.astral.sh/uv/), which also downloads Python if there is none. Everything else needs Python 3.11 or newer. Commands with `python scripts/` run in a clone of this repository.

| Bot / Client | Install Command / Setup |
| --- | --- |
| **Claude Code** | `claude plugin marketplace add ParaProServices/open-genealogy-kit`<br>`claude plugin install open-genealogy-kit@paraproservices-open-genealogy` |
| **Claude Desktop (1-Click Offline)** | Download `open-genealogy-mcp-0.1.1.mcpb` from Releases and open it (self-contained MCPB v0.3 bundle; it starts the Python 3.11 or newer on your computer) **or** run `python scripts/install_client.py claude-desktop` |
| **Grok Build** | `grok mcp add open-genealogy-mcp -- uvx open-genealogy-mcp` (or `.grok-plugin/plugin.json`) |
| **Grok Bot** | Custom MCP (`Type: Command`, Command `uvx`, Args `open-genealogy-mcp`). It runs on the Bot's cloud computer, so it cannot read files on yours |
| **ChatGPT Desktop / Codex** | `codex plugin marketplace add ParaProServices/open-genealogy-kit`<br>`codex plugin add open-genealogy-kit@paraproservices-open-genealogy`<br>Server only: `codex mcp add open-genealogy-mcp -- uvx open-genealogy-mcp` |
| **Cursor** | `python scripts/install_client.py cursor` (or Cursor Plugin Marketplace via `.cursor-plugin/plugin.json`) |
| **Antigravity** | `agy plugin install https://github.com/ParaProServices/open-genealogy-kit`<br>Server only: `agy mcp add open-genealogy-mcp -- uvx open-genealogy-mcp` |
| **Gemini CLI** | `gemini extensions install https://github.com/ParaProServices/open-genealogy-kit`. Since June 2026 Gemini CLI is only for Gemini Code Assist licences and paid API keys; other users have Antigravity |
| **Hermes Agent** | `hermes plugins install ParaProServices/open-genealogy-kit`<br>`hermes plugins enable open-genealogy-kit`<br>Server only: `hermes mcp add open-genealogy-mcp --command uvx --args open-genealogy-mcp` |
| **OpenClaw / ClawHub** | `openclaw plugins install https://github.com/ParaProServices/open-genealogy-kit` (`openclaw.plugin.json`) |
| **Muse Code** | `python scripts/install_client.py muse` prints the block for its settings file |
| **`openbot.run`** | Add an MCP server with command `uvx` and argument `open-genealogy-mcp` |
| **Muse App** | Not yet: for a listed connector Meta needs the endpoint of a service and a review ([guidelines](https://platform.muse.ai/docs)); this server runs on your own computer |
| **`open.bot`** | Not yet: it takes only servers with an https address and refuses `localhost` ([integrations](https://open.bot/integrations)) |
| **Standalone CLI & Python** | `pip install open-genealogy-kit`<br>`open-genealogy --help` |

Preview any client setup without modifying files:

```bash
python scripts/install_client.py all-instructions
python scripts/install_client.py claude-desktop --dry-run
```

## MCP Tools (17 Offline Read-Only + 1 Opt-In `--online`)

| Tool | Offline? | Purpose |
| --- | :---: | --- |
| `gedcom_parse_summary` | Yes | Parse GEDCOM 5.5.1 / 7.0, top surnames, counts, living-redacted overview |
| `gedcom_validate` | Yes | Detect broken XREFs, ancestry cycles, impossible ages, duplicates, people without any source |
| `gedcom_trace_lineage` | Yes | Trace ancestors (Ahnentafel + brick-wall leaves) or descendants |
| `gedcom_ahnentafel` | Yes | Backward-only Ahnentafel tracker (`proposed` or `source_backed`; only a person can call a slot verified), pedigree collapse & brick walls |
| `gedcom_export_atlas` | Yes | Render an offline zero-CDN single-file HTML family atlas in memory (pedigree, timeline, places, source coverage) |
| `gedcom_search_people` | Yes | Soundex + diacritic-folding search with living-person oracle protection |
| `gedcom_diff_trees` | Yes | Compare two GEDCOM exports to find matches, unique branches, and date conflicts |
| `genealogy_parse_date` | Yes | Parse `ABT`/`BEF`/`AFT`/`BET..AND`/`FROM..TO` and dual Julian/Gregorian dates |
| `gps_evaluate_evidence` | Yes | Check assertions & search logs against a minimum for the first four components of the BCG Genealogical Proof Standard. The fifth, the written conclusion, is for a person |
| `dna_shared_cm_relationships` | Yes | Offline Shared cM Project v4 relationship ranges, half-relationships, and endogamy warnings |
| `dna_check_xdna_path` | Yes | Verify biological validity of X-chromosome inheritance paths (no `M -> M` hops) |
| `citation_format` | Yes | Evidence Explained-style footnotes, short notes, and source list entries, with a list of the details still missing (10 source types incl. `dawes_roll`) |
| `archives_list_open` | Yes | Browse 61 archives and directories in 19 countries with terms, automation verdict, gotchas & rate limits (five are paid sites, listed so that nobody automates them) |
| `archives_build_search_urls` | Yes | Generate search links for a name (or the start page where a site has no linkable search), without a network call |
| `epistemic_audit_claim` | Yes | Grade Epistemic Schema v2 (`status` x `basis` + `parent_kind`), blind second-agent verification, and namesake disambiguation |
| `research_coverage_summary` | Yes | Summarize negative-search coverage logs across archives and detect duplicate queries or unsearched gaps |
| `vault_validate_markdown` | Yes | Run deterministic post-edit validation checks on a local Markdown genealogy vault (`stdio` only) |
| `archives_query_public` | `--online` only | Opt-in allowlisted HTTPS queries (LoC Chronicling America, Open Archives NL, WikiTree, Wikidata) |

All 5 Agent Skills (`genealogy-research-suite`, `gedcom-audit-and-privacy`, `gps-proof-argument`, `dna-cm-analysis`, `evidence-citations`) are bundled both in `skills/` and as MCP `skill://<name>/SKILL.md` resources.

## Archive Catalogue (61 Sources, 19 Countries)

Every entry has a tier (A+ to D; D means that automated access is forbidden or refused), an automation verdict and the date on which its official page was last read (`verified_date`). Trove and FactGrid could not be opened live in the review of 2026-12-25; they keep the date of the check before it and were compared with archived copies of their pages.
- **US & Five Tribes / Oklahoma**: NARA Catalog AWS S3 bulk + API v2, NARA 1950 Census S3, **Dawes / Five Civilized Tribes NAIDs** (`608958`, `251747`, `617283`, `649436`, `652462`, `650814`, `559520`), **Guion Miller Eastern Cherokee NAIDs** (`301643`, `300330`, `300329`), Library of Congress / Chronicling America, Oklahoma Historical Society Indian Pioneer Histories, Oklahoma Digital Prairie, BLM GLO, WikiTree.
- **UK, Ireland, Canada & Australia**: UK National Archives Discovery API, Trove (NLA), National Archives of Ireland 1926 Census (CC BY 4.0), Library & Archives Canada Census Exports (CSV files, downloaded by a person), IrishGenealogy.ie (link-out only).
- **Continental Europe, Global Gazetteers, Latin America, Asia & Africa**: Open Archives / Open Archieven (NL), Riksarkivet (Sweden), Wikidata (CC0), GeoNames (CC BY), Getty Vocabularies TGN/ULAN/AAT (CC0), Who's On First, DBpedia, National Archives of Korea OpenAPI, plus curated discovery links for Mexico AGN, Brazil DIBRARQ, Chile, Japan, India, Singapore, and South Africa.
- **Strict ToS Compliance**: Sites that forbid or refuse automated access (`FreeBMD`, `FreeCEN`, `FreeREG`, `ScotlandsPeople`, `Portale Antenati`, `Matricula Online`, `Archion`, `Geneanet`, `Filae`, `Ancestry`, `MyHeritage`, `Find a Grave`, `Ellis Island`) are hard-blocked (`automation_prohibited: true`) and never scraped. FamilySearch and Linkpendium allow links but forbid scraping and bulk copying: the kit only builds links for a person to open.

## Packages & Docs

- `packages/open-genealogy-kit/` — Pure Python stdlib core library & `open-genealogy` CLI.
- `packages/open-genealogy-mcp/` — Pure Python stdlib MCP server (`stdio` + hardened stateless `--http`).
- `docs/PRD.md`, `docs/ADR-0001-architecture.md`, `docs/INTERFACE-CONTRACT.md`, `docs/VERIFIER-AND-WORKFLOW-CONTRACT.md`, `docs/PUBLISHING-CHECKLIST.md`, `SECURITY.md`, `THIRD_PARTY_NOTICES.md`.

## License

MIT — see [LICENSE](LICENSE) and [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
