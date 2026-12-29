# Official Plugin, MCP & Connector Publishing Checklist

All packages are MIT-licensed and default to **strict offline mode** (local GEDCOM, Markdown vault and evidence-ledger analysis with zero network egress unless `--online` is explicitly passed).

## Release Prerequisites (Before Any Directory Submission)

1. Operator approves creation of public repository `ParaProServices/open-genealogy-kit`.
2. `python scripts/validate_plugin.py` passes (all host manifests, `server.json`, and 6 `SKILL.md` files).
3. `pytest packages/open-genealogy-kit/tests packages/open-genealogy-mcp/tests` passes on Linux, Windows, and macOS CI runners.
4. PyPI OIDC Trusted Publishers configured for the workflow `publish.yml`. A pending publisher does not reserve the name on PyPI: until the first upload anybody can register it. Recommended: make the first upload at the latest when the repository becomes public, and before any directory or announcement names `uvx open-genealogy-mcp`.
   - `open-genealogy-kit` (GitHub environment `pypi-kit`)
   - `open-genealogy-mcp` (GitHub environment `pypi-mcp`)
5. Recommended: both GitHub environments ask for a reviewer, and only maintainers can create `v*` tags.
6. Private vulnerability reporting is on in the repository settings (`SECURITY.md` sends people there).
7. Tag `v<version>` published -> `.github/workflows/publish.yml` publishes both PyPI packages, attaches `open-genealogy-mcp-<version>.mcpb` and `SHA256SUMS` to the GitHub Release, and publishes `server.json`. Keep at least two files on a release: Gemini CLI tries to unpack a file that is alone, and cannot unpack `.mcpb`.

## Directory Submission Matrix

| # | Platform / Directory | Manifest / Artifact | Transport (v0.1.0 vs v0.2.0) | Submission Path |
| - | -------------------- | ------------------- | ---------------------------- | --------------- |
| 1 | **PyPI** (`open-genealogy-kit`, `open-genealogy-mcp`) | `packages/*/pyproject.toml` | CLI + `uvx` stdio + `--http` | Automated via `.github/workflows/publish.yml` (OIDC) |
| 2 | **Official MCP Registry** | `server.json` (`io.github.ParaProServices/open-genealogy-mcp`) | `stdio` (`uvx`) | Automated via `.github/workflows/publish.yml`, which calls `publish-mcp-registry.yml`; start that one by hand to try again |
| 3 | **Claude Code / Claude Desktop Plugin & `.mcpb`** | `.claude-plugin/{plugin,marketplace}.json` + `.mcpb` release asset | `stdio` | Works from the GitHub address (`claude plugin marketplace add ParaProServices/open-genealogy-kit`); the `.mcpb` is opened by hand in Claude Desktop. Anthropic's directory: see the notes below |
| 4 | **Cursor Plugin Marketplace** | `.cursor-plugin/plugin.json` + `assets/icon-512.png` | `stdio` | Submit the repo at `cursor.com/marketplace/publish`; every plugin is reviewed by hand |
| 5 | **Grok Bot & Grok Build (`xai-org/plugin-marketplace`)** | `.grok-plugin/plugin.json` + `mcp.json` | `stdio` (`Type: Command`) | PR to `xai-org/plugin-marketplace` + Grok Bot Custom MCP docs |
| 6 | **OpenAI ChatGPT Desktop / Codex Plugin Directory** | `.codex-plugin/{plugin,mcp}.json` | `stdio` (Desktop only in v0.1.0; Web/Mobile in v0.2.0 HTTPS `/mcp`) | `platform.openai.com/plugins`, after identity verification; a local server only as an approved partner: see the notes below |
| 7 | **Gemini CLI Extensions Gallery** | `gemini-extension.json` | `stdio` | Add GitHub repo topic `gemini-cli-extension` (auto-crawled by `geminicli.com/extensions/`) |
| 7a | **Antigravity App & CLI** | `plugin.json` + `mcp.json` + `skills/` (Agent Plugins 1.0.0) | `stdio` | Works from the GitHub address (`agy plugin install`). For the Marketplace: the form named in `antigravity.google/docs/build-plugins` |
| 8 | **Hermes Agent (`NousResearch/hermes-agent`)** | `plugin.json` + `mcp.json` + `skills/` (no `plugin.yaml`: Hermes would then expect a Python plugin) | `stdio` | Submit PR / entry to Hermes Agent plugins registry |
| 9 | **OpenClaw / ClawHub** | `openclaw.plugin.json` | `stdio` | Publish via ClawHub CLI / registry |
| 10 | **Muse Code & Meta Muse Consumer App** | `mcp.json` + `--http` | `stdio` (Muse Code v0.1.0); Hosted HTTPS `/mcp` (Muse App v0.2.0) | `platform.muse.ai` once v0.2.0 has a hosted read-only endpoint. The [guidelines](https://platform.muse.ai/docs) also ask for business verification, a data processing questionnaire and a test account, and "a wrapper around public pages or a list of links alone is not enough" |
| 11 | **OpenBot (`openbot.run` & `open.bot`)** | `mcp.json` + `--http` | `stdio` (`openbot.run`); HTTPS `/mcp` (`open.bot` v0.2.0) | Verify target OpenBot ecosystem and submit connector |

### What stands in the way of two directories (pages read on 2026-12-25)

- **Anthropic** (`claude.ai/directory/manage`, paid plan). It no longer accepts `.mcpb` files ([Publish to the directory](https://claude.com/docs/directory/publish)). It blocks a plugin whose server starts with `uvx`: the code has to lie in the plugin folder or come from a committed lockfile ([Plugin pre-submission checklist](https://claude.com/docs/plugins/pre-submission-checklist)). It asks for three example prompts and a support contact, for a privacy policy if the software connects to a remote service, as `--online` does, and for control over the endpoints that it connects to ([Software Directory Policy](https://support.claude.com/en/articles/13145358-anthropic-software-directory-policy), 3.A, B, E and F).
- **OpenAI**. Plugins with a local server are limited to approved partners, and the package must contain the server ([Submit desktop-only plugins](https://developers.openai.com/plugins/deploy/desktop-only)).
