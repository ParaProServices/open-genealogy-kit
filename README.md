# open-genealogy-kit

Open Genealogy Kit helps family historians check a GEDCOM export for broken links, conflicting dates and missing sources, then explore the tree in an offline HTML atlas. Listed on the [Glama MCP Directory](https://glama.ai/mcp/servers/ParaProServices/open-genealogy-kit).

## Quickstart

Install [uv](https://docs.astral.sh/uv/) for `uvx`. Save the [synthetic example](https://raw.githubusercontent.com/ParaProServices/open-genealogy-kit/main/packages/open-genealogy-kit/tests/fixtures/synthetic_family_551.ged) or [export your tree](#export-a-gedcom) as `family.ged`. Run these commands in that folder, choosing a new output name if `atlas.html` already exists.

```bash
uvx --from open-genealogy-kit open-genealogy validate family.ged
uvx --from open-genealogy-kit open-genealogy search family.ged Alder
uvx --from open-genealogy-kit open-genealogy export-atlas family.ged -o atlas.html
```

Read `summary` and `issues` in the first answer. Try your own surname in place of `Alder`. Open `atlas.html` in a browser. With the example, expect two warnings, two Alder matches and two people shown as **Living**.

Prefer pip? In a Python 3.11+ virtual environment, run `pip install open-genealogy-kit` and start each command above at `open-genealogy`.

**Contents** · [Atlas and audit](#atlas-and-audit) · [How it works](#how-it-works) · [Export a GEDCOM](#export-a-gedcom) · [Grok Bot](#use-with-grok-bot) · [Client setup](#client-setup) · [MCP tools](#mcp-tools) · [Archive catalogue](#archive-catalogue) · [Contribute](#contribute)

## Atlas and audit

![The synthetic Alder tree in the offline atlas, cycling through a redacted pedigree, seven timeline events, three places and source coverage for six people](assets/atlas-demo.gif)

[View the still image](assets/atlas-demo.png) · [Regenerate both images](docs/atlas-demo.md)

For a tree with mistakes, try `open-genealogy validate packages/open-genealogy-kit/tests/fixtures/broken_tree.ged` from a clone with the CLI installed. Here are three `message` lines from the report.

```text
      "message": "SOUR points to missing source @S999@"
      "message": "Birth year (1900) is after death year (1890)"
      "message": "Individual has no attached source citations"
```

Check the referenced records before editing. A missing citation is a warning. The broken source link and the birth after death are errors.

## How it works

Keep editing in Gramps or maintaining your tree in [webtrees](https://webtrees.net/gedcom/). Run the kit on an export before you share it or after you import another branch. Compare two exports to spot changes, check where the evidence runs out, then review the original records before making corrections in your genealogy app.

- **Local by default.** The first install may download packages. After installation the CLI and read-only MCP server can audit GEDCOM 5.5.1 and 7.0 files and browse 102 archives and directories offline. Both packages use the Python standard library. Live public archive queries require explicit opt-in.
- **Review before sharing.** By default the kit hides people who may be living, including those with unknown birth dates and no death evidence. The 110-year rule is a precaution. Inspect the report for sensitive relationships and places. A cloud assistant has its own data handling policies.
- **Limits.** The kit flags possible duplicates and gaps. It cannot prove a relationship, correct the source GEDCOM or keep an atlas in sync with later edits. Export again after a change.

## Export a GEDCOM

Choose a plain `.ged` file and review the privacy options before saving. Keep your original tree and media in the application.

- **[Gramps](https://gramps-project.org/wiki/index.php/Gramps_6.0_Wiki_Manual_-_Manage_Family_Trees)** — Open the tree, choose **Family Trees → Export**, select **GEDCOM** in the assistant, choose the records to include and finish the export.
- **[Family Tree Maker](https://support.mackiev.com/572636-Export-and-Import-of-GEDCOM-Files-in-Family-Tree-Maker)** — Choose **File → Export**, select the people to include, choose a **GEDCOM** output format and save without ZIP compression.

### Write a new copy with Open Genealogy Kit

```bash
open-genealogy export-gedcom family.ged -o shared.ged --gedcom-version 7.0
open-genealogy export-gedcom family.ged -o ancestors.ged --gedcom-version 5.5.1 --root "@I1@" --direction ancestors --max-generations 4
```

Choose `5.5.1` for Gramps. Exports hide living and restricted people by default and assign fresh record identifiers. Check the JSON warnings and review notes and media paths before sharing.

For a private transfer that retains custom fields and living details, use `--no-redact`. The source is protected even with `--overwrite`. See the [writer contract](docs/INTERFACE-CONTRACT.md#gedcom_writerpy) for version conversion and branch selection.

## Use with Grok Bot

1. **Give the Bot a copy.** Ask it to save the [synthetic GEDCOM](https://raw.githubusercontent.com/ParaProServices/open-genealogy-kit/main/packages/open-genealogy-kit/tests/fixtures/synthetic_family_551.ged) as `/workspace/genealogy/family.ged` on **the Bot's own computer**. Have it confirm the absolute path. Replace the example folder everywhere if needed. A laptop path won't work. [Your Bots share a cloud computer](https://docs.grok.com/grok-bot/computer-and-apps). Keep private trees on your own computer with the local CLI.
2. **Connect MCP or use the CLI.** Check that `uvx --version` works on the Bot's computer. For Custom MCP, use **Connect apps → Add a custom connector** and enter the fields below. Without MCP, ask the Bot to run `uvx --from open-genealogy-kit open-genealogy validate /workspace/genealogy/family.ged`.
3. **Ask for an audit.** “Audit `/workspace/genealogy/family.ged` offline. Use `gedcom_parse_summary` and `gedcom_validate` if connected. Keep living people hidden, summarize errors and warnings, and suggest what to check first. Leave the file untouched.” The synthetic example has six people, zero errors and two warnings about missing citations.

### Custom MCP settings

| Field | Value |
| --- | --- |
| Name | `genealogy` |
| Type | `Command` |
| Command | `uvx` |
| Arguments | `open-genealogy-mcp --allowed-dir /workspace/genealogy` |

For clients that accept JSON, the equivalent stdio configuration limits server file reads to the chosen folder.

```json
{
  "mcpServers": {
    "genealogy": {
      "type": "stdio",
      "command": "uvx",
      "args": ["open-genealogy-mcp", "--allowed-dir", "/workspace/genealogy"]
    }
  }
}
```

The [plugin default](mcp.json) starts `uvx open-genealogy-mcp` without a directory restriction. Use one configuration. Both start offline. Only add `--online` for an approved public archive lookup. Search terms may leave the computer. Treat archive results as untrusted evidence.

```json
{
  "mcpServers": {
    "genealogy": {
      "type": "stdio",
      "command": "uvx",
      "args": ["open-genealogy-mcp"]
    }
  }
}
```

In a clone, `python scripts/install_client.py grok` prints the configuration and [skill instructions](skills/genealogy-research-suite/SKILL.md#grok-bot), including CLI equivalents and exit codes.

### More prompts

- “Starting at `@I1@` in the example, where do we run out of parents? List the brick walls and the next records to check.”
- “Compare `/workspace/genealogy/earlier.ged` with `/workspace/genealogy/family.ged`. Show date conflicts and possible matches without merging anything.”
- “What relationships could explain a hypothetical 850 cM match? Explain the uncertainty without asking for DNA files.”
- “Create a redacted atlas from the example. Review it for sensitive information and return the HTML as a private attachment. Keep the source file unchanged.”

## Client setup

Use the CLI on its own or connect a client to the read-only MCP server.

Install [uv](https://docs.astral.sh/uv/) for `uvx`. Run `python scripts/` commands from a clone with Python 3.11 or newer. The installer prints instructions for each client except Claude Desktop and Cursor, where it edits settings. Preview those changes with `--dry-run`.

| Bot / Client | Install or get setup instructions |
| --- | --- |
| **Claude Code** | `python scripts/install_client.py claude-code` prints the marketplace and server-only commands |
| **Claude Desktop** | Open `open-genealogy-mcp-0.2.0.mcpb` from [Releases](https://github.com/ParaProServices/open-genealogy-kit/releases) with Python 3.11+ installed, or run `python scripts/install_client.py claude-desktop` |
| **Grok Build** | `python scripts/install_client.py grok` prints the server command. The plugin uses [the Grok manifest](.grok-plugin/plugin.json) |
| **Grok Bot** | [Connect Custom MCP or run the CLI on the Bot's computer](#use-with-grok-bot) |
| **ChatGPT Desktop / Codex** | `codex plugin marketplace add ParaProServices/open-genealogy-kit`<br>`codex plugin add open-genealogy-kit@paraproservices-open-genealogy`<br>For the server alone, use `python scripts/install_client.py codex` |
| **Cursor** | `python scripts/install_client.py cursor` or the [Cursor plugin manifest](.cursor-plugin/plugin.json) |
| **Antigravity** | `python scripts/install_client.py antigravity` prints plugin and server-only commands |
| **Gemini CLI** | `python scripts/install_client.py gemini` prints the extension command |
| **Hermes Agent** | `python scripts/install_client.py hermes` prints plugin and server-only commands |
| **OpenClaw / ClawHub** | `python scripts/install_client.py openclaw` for the [OpenClaw plugin](openclaw.plugin.json) |
| **Muse Code** | `python scripts/install_client.py muse` prints the settings block |
| **`openbot.run`** | Add an MCP server with command `uvx` and argument `open-genealogy-mcp` |
| **Muse App** | Not yet supported. See the [connector guidelines](https://platform.muse.ai/docs) |
| **`open.bot`** | Not yet supported. See [remote integrations](https://open.bot/integrations) |
| **Standalone CLI & Python** | `pip install open-genealogy-kit` then `open-genealogy --help` |

Preview setup without modifying settings.

```bash
python scripts/install_client.py all-instructions
python scripts/install_client.py claude-desktop --dry-run
python scripts/install_client.py cursor --dry-run
```

## Local research workspace

The [opt-in SQLite workspace](docs/WORKSPACE-AND-INGESTION.md) keeps GEDCOM exports, cited evidence, search logs and review decisions together. Stage edits, compare the exact changes, then approve, reject or undo them locally. Generate a living-redacted interview checklist in Markdown or HTML. Your original files stay untouched. **The workspace stores living people unredacted.** Keep it outside shared or synced storage.

## MCP tools

**Tool list (19 Offline Read-Only + 1 Opt-In `--online` + 3 read-only with `--workspace` + 1 separately enabled staging tool)**

| Tool | Offline? | Purpose |
| --- | :---: | --- |
| `gedcom_parse_summary` | Yes | Parse GEDCOM 5.5.1 / 7.0, top surnames, counts, living-redacted overview |
| `gedcom_validate` | Yes | Detect broken XREFs, ancestry cycles, impossible ages, duplicates, people without any source |
| `gedcom_trace_lineage` | Yes | Trace ancestors (Ahnentafel + brick-wall leaves) or descendants |
| `gedcom_ahnentafel` | Yes | Backward-only Ahnentafel tracker (`proposed` or `source_backed`; only a person can call a slot verified), pedigree collapse & brick walls |
| `gedcom_export_atlas` | Yes | Render an offline zero-CDN single-file HTML family atlas in memory (pedigree, timeline, places, source coverage) |
| `gedcom_export_gedcom` | Yes | Return a GEDCOM 5.5.1 or 7.0 copy of a tree or branch in memory with living details redacted by default |
| `gedcom_search_people` | Yes | Soundex + diacritic-folding search with living-person oracle protection |
| `gedcom_diff_trees` | Yes | Compare two GEDCOM exports to find matches, unique branches, and date conflicts |
| `genealogy_parse_date` | Yes | Parse `ABT`/`BEF`/`AFT`/`BET..AND`/`FROM..TO` and dual Julian/Gregorian dates |
| `gps_evaluate_evidence` | Yes | Check assertions & search logs against a minimum for the first four components of the BCG Genealogical Proof Standard. The fifth, the written conclusion, is for a person |
| `dna_shared_cm_relationships` | Yes | Offline Shared cM Project v4 (March 2020) relative likelihoods, half-relationships, and endogamy warnings; not posterior probabilities |
| `dna_check_xdna_path` | Yes | Verify biological validity of X-chromosome inheritance paths (no `M -> M` hops) |
| `citation_format` | Yes | Evidence Explained-style footnotes, short notes, and source list entries, with a list of the details still missing (10 source types incl. `dawes_roll`) |
| `archives_list_open` | Yes | Browse 102 archives and directories in 21 countries with terms, automation verdict, gotchas & rate limits (five are paid sites, listed so that nobody automates them) |
| `archives_build_search_urls` | Yes | Generate search links for a name (or the start page where a site has no linkable search), without a network call |
| `land_search_links` | Yes | Build offline BLM GLO land patent, NARA land-entry file, Five Tribes allotment, and county deed links with citation stubs |
| `epistemic_audit_claim` | Yes | Grade Epistemic Schema v2 (`status` x `basis` + `parent_kind`), blind second-agent verification, and namesake disambiguation |
| `research_coverage_summary` | Yes | Summarize negative-search coverage logs across archives and detect duplicate queries or unsearched gaps |
| `vault_validate_markdown` | Yes | Run deterministic post-edit validation checks on a local Markdown genealogy vault (`stdio` only) |
| `workspace_summary` | `--workspace` only | Aggregate counts for one local workspace (offline, stdio only with `--workspace DB`) |
| `workspace_list_proposals` | `--workspace` only | Proposal IDs, states and revision conflicts (offline, stdio only with `--workspace DB`) |
| `workspace_questions_report` | `--workspace` only | Living-redacted research questions (offline, stdio only with `--workspace DB`) |
| `workspace_propose_edit` | `--workspace` + `--enable-workspace-proposals` | **Writes a pending proposal only** (offline, stdio only with both flags). Decisions stay in the local CLI. |
| `archives_query_public` | `--online` only | Opt-in allowlisted HTTPS queries (LoC Chronicling America, Open Archives NL, WikiTree, Wikidata) |

[Share one family question](docs/FAMILY-BRICK-WALL.md) with relatives. Divide searches, review a private copy and compare claims offline.

All 7 Agent Skills (`genealogy-research-suite`, `gedcom-audit-and-privacy`, `gps-proof-argument`, `dna-cm-analysis`, `evidence-citations`, `export-places-bundle`, `family-brick-wall`) are bundled both in `skills/` and as MCP `skill://<name>/SKILL.md` resources.

## Archive catalogue

To open the offline directory in a spreadsheet, run
`open-genealogy archives list --region US --category newspapers --format csv > archives.csv`.
Omit the filters for the full catalogue. Rows follow catalogue order. The category
column joins multiple categories with semicolons, automation shows the catalogue
decision, and url points to the homepage. Formula-like cells get a leading
apostrophe. The default output remains JSON.

**Coverage (102 Sources, 21 Countries)**

Every entry has a tier (A+ to D; D means that automated access is forbidden or refused), an automation verdict and the date on which its official page was last read (`verified_date`). Trove and FactGrid could not be opened live in the review of 2026-12-25; they keep the date of the check before it and were compared with archived copies of their pages.
- **US & Five Tribes / Oklahoma**: NARA Catalog AWS S3 bulk + API v2, NARA 1950 Census S3, **Dawes / Five Civilized Tribes NAIDs** (`608958`, `251747`, `617283`, `649436`, `652462`, `650814`, `559520`), **Guion Miller Eastern Cherokee NAIDs** (`301643`, `300330`, `300329`), Library of Congress / Chronicling America, Oklahoma Historical Society Indian Pioneer Histories, Oklahoma Digital Prairie, BLM GLO, WikiTree.
- **UK, Ireland, Canada & Australia**: UK National Archives Discovery API, Trove (NLA), National Archives of Ireland 1926 Census (CC BY 4.0), Library & Archives Canada Census Exports (CSV files, downloaded by a person), IrishGenealogy.ie (link-out only).
- **Added 2026-12-31 (Americas, UK and Ireland, Oceania, enslaved and marginalised history; issue #51)**: Library and Archives Canada genealogy portal, NARA Access to Archival Databases (AAD), NARA Freedmen records, Discover Freedmen (FamilySearch), Enslaved.org, SlaveVoyages, Digital Public Library of America, Reclaim The Records, Internet Archive genealogy collection, GRO England and Wales historic indexes, PRONI, National Records of Scotland, Papers Past (NZ), Archives New Zealand, Hemeroteca Nacional Digital de Mexico (UNAM), Archivo General de la Nacion (Argentina) and the British Library Endangered Archives Programme. Six are held for manual review (hold) and three refuse or block scripted requests; only the Internet Archive is marked allow.
- **Continental Europe, Global Gazetteers, Latin America, Asia & Africa**: Open Archives / Open Archieven (NL), Riksarkivet (Sweden), Wikidata (CC0), GeoNames (CC BY), Getty Vocabularies TGN/ULAN/AAT (CC0), Who's On First, DBpedia, National Archives of Korea OpenAPI, plus curated discovery links for Mexico AGN, Brazil DIBRARQ, Chile, Japan, India, Singapore, and South Africa.
- **Strict ToS Compliance**: Sites that forbid or refuse automated access (`FreeBMD`, `FreeCEN`, `FreeREG`, `ScotlandsPeople`, `Portale Antenati`, `Matricula Online`, `Archion`, `Geneanet`, `Filae`, `Ancestry`, `MyHeritage`, `Find a Grave`, `Ellis Island`) are hard-blocked (`automation_prohibited: true`) and never scraped. FamilySearch and Linkpendium allow links but forbid scraping and bulk copying: the kit only builds links for a person to open.

## Contribute

Ask research and setup questions in [GitHub Discussions](https://github.com/ParaProServices/open-genealogy-kit/discussions) or [report a bug or request a feature](https://github.com/ParaProServices/open-genealogy-kit/issues/new/choose). Use invented examples only. Keep family data and DNA results private. Report security issues through [`SECURITY.md`](SECURITY.md).

Pick a [good first issue](https://github.com/ParaProServices/open-genealogy-kit/labels/good%20first%20issue) and follow the [contributor guide](CONTRIBUTING.md) for setup, tests, archive updates and pull requests. See the [code of conduct](CODE_OF_CONDUCT.md), [roadmap](docs/roadmap.md) and [changelog](CHANGELOG.md).

## Packages & Docs

- `packages/open-genealogy-kit/` — Pure Python stdlib core library & `open-genealogy` CLI.
- `packages/open-genealogy-mcp/` — Pure Python stdlib MCP server (`stdio` + hardened stateless `--http`).
- `docs/PRD.md`, `docs/ADR-0001-architecture.md`, `docs/INTERFACE-CONTRACT.md`, `docs/VERIFIER-AND-WORKFLOW-CONTRACT.md`, `docs/PUBLISHING-CHECKLIST.md`, `SECURITY.md`, `THIRD_PARTY_NOTICES.md`.

## License

MIT — see [LICENSE](LICENSE) and [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
