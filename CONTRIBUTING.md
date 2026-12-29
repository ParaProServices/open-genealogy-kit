# Contributing to Open Genealogy Kit

Start with [good first issues](https://github.com/ParaProServices/open-genealogy-kit/labels/good%20first%20issue), [help wanted](https://github.com/ParaProServices/open-genealogy-kit/labels/help%20wanted) or the [roadmap](docs/roadmap.md). Ask setup and research questions in [Discussions](https://github.com/ParaProServices/open-genealogy-kit/discussions/categories/q-a). Please follow the [code of conduct](CODE_OF_CONDUCT.md).

**Use invented examples.** Only submit synthetic fixtures that are safe to publish. This includes logs, screenshots, prompts, test output and commit history. Never upload a real tree, DNA results, private correspondence, credentials or identifying details. Changing the names in a real tree can still leave recognizable relationships. Report security and privacy problems privately via [SECURITY.md](SECURITY.md).

## Set up a development copy

Use Git and Python 3.11 or newer. The commands below assume `python` runs that interpreter. Use your fork's URL if you plan to submit a pull request.

```bash
git clone https://github.com/ParaProServices/open-genealogy-kit.git
cd open-genealogy-kit
python -m venv .venv
```

Activate the environment with `. .venv/bin/activate` on Linux or macOS, or `.\.venv\Scripts\Activate.ps1` in PowerShell. From the repository root, install the pinned tools for the checks below, then both packages in editable mode. Installing the kit first lets the server use this checkout with `--no-deps`.

```bash
python -m pip install build==1.6.1 pytest==9.2.0 ruff==0.17.8 mypy==2.1.0
python -m pip install -e packages/open-genealogy-kit
python -m pip install --no-deps -e packages/open-genealogy-mcp
```

## Check your changes

```bash
python scripts/validate_plugin.py
ruff check packages/ scripts/
ruff format --check packages/ scripts/
mypy
pytest packages/open-genealogy-kit/tests -v
pytest packages/open-genealogy-mcp/tests -v
```

The [CI workflow](.github/workflows/ci.yml) also checks that each package reaches 90% statement and branch coverage. See [Python CI](docs/CI.md) for the baseline and commands to run coverage locally.

The validator checks manifests and skill copies. If you edit a file under [skills](skills/), make the same edit under [the MCP package](packages/open-genealogy-mcp/src/open_genealogy_mcp/skills/). For screenshots, follow [the synthetic atlas instructions](docs/atlas-demo.md).

For packaging changes, also build the distributions and desktop bundle. The builds may download build dependencies.

```bash
python -m build packages/open-genealogy-kit --outdir dist
python -m build packages/open-genealogy-mcp --outdir dist
python scripts/build_mcpb.py
```

## Add or update an archive

1. Find the entry in [`open_archives.json`](packages/open-genealogy-kit/src/open_genealogy/data/open_archives.json). For a new archive, start with an entry that has the same access mode. Use a unique, stable `id`. Check the name, region, categories, homepage, documentation and search link against the archive's official pages.
2. Read the current terms and usage limits. Set the **entry's** `verified_date` to the date you checked the official page (`YYYY-MM-DD`). Cite the page in your pull request. If you cannot verify a change, keep the last verified date, describe the gap and leave automation off.
3. Record authentication requirements, `rate_limit_rpm`, `cache_policy`, `license_tos` and `licence_scope`. List the exact hosts of any API or search template in `allowed_hosts`. Never put keys in URLs. A working web search does not imply permission for programmatic access.
4. Match the access decision to the evidence in the table below. A catalogue entry alone does not implement a live query. Keep tests offline and use invented responses.
5. Check the archive counts, regions and blocked list in the [README](README.md#archive-catalogue). Update [archive tests](packages/open-genealogy-kit/tests/test_archives_and_cli.py) for the new behavior and run both suites above.

| `automation_decision` | What to record |
| --- | --- |
| `manual-only` | A person opens the link. Set `automation_allowed` and `automation_prohibited` to `false`. |
| `hold` | Terms need review. Use `manual_tos_review_required` for `status` and leave both flags `false`. |
| `prohibited` | Use tier `D`, `automation_prohibited: true`, `automation_allowed: false` and `search_url_template: null`. Do not scrape. |
| `allow` or `live-only` | Document explicit permission and limits. Set `automation_allowed` to `true` and `automation_prohibited` to `false`. Observe restrictions on storing or reusing results. |

## Submit a change

- Check for an existing issue, then describe the smallest useful change before starting larger work. Use the [bug report](.github/ISSUE_TEMPLATE/bug.yml) or [feature request](.github/ISSUE_TEMPLATE/feature.yml) for a new issue.
- Work on a branch in your fork. Keep unrelated changes separate. Include a regression test for a bug and update user-facing instructions when behavior changes.
- Open a pull request against `main`. Follow the [template](.github/pull_request_template.md), link the issue, describe what changed and include the commands and results, including skips. Review the diff for sensitive information before submitting.

## Maintainer triage and review

Check new reports for private data first. Remove exposed material where possible, avoid quoting it and move security reports to the private channel. Link duplicates, reproduce bugs with invented inputs and ask for missing steps. Label bugs, enhancements and documentation changes. Use `good first issue` for small, well-defined tasks with a clear check and `help wanted` when extra contributors would help.

Review each pull request against the issue. Inspect the tests, archive permissions, living-person redaction and offline behavior. Request specific changes or explain a deferral. Check CI and the documented examples before merging, then update the [changelog](CHANGELOG.md) and close the linked issue when its acceptance criteria are met.
