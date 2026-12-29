# open-genealogy-kit

Pure-Python (zero third-party runtime dependencies) genealogy research toolkit implementing GEDCOM 5.5.1 / 7.0 parsing, fail-closed living-person privacy redaction, evidence checks based on the BCG Genealogical Proof Standard (GPS), Shared cM Project v4.0 DNA relationship analysis, X-DNA inheritance verification, Evidence Explained-style citation formatting, and a curated global open-archive catalog.

[![Three generations of the synthetic Alder family in the offline atlas, with the root person marked Living](https://raw.githubusercontent.com/ParaProServices/open-genealogy-kit/main/assets/atlas-demo.png)](https://raw.githubusercontent.com/ParaProServices/open-genealogy-kit/main/assets/atlas-demo.gif)

Open the image for a tour of the pedigree, timeline, places and source coverage. [Try the synthetic tree](https://github.com/ParaProServices/open-genealogy-kit#quickstart).

## Privacy & Safety Defaults

- **Optional SQLite workspace**. `open-genealogy workspace init research.sqlite` creates a local research database for GEDCOM imports, GPS evidence, negative searches, reviewed edits and interview questions. It stores living people **unredacted**. Keep it outside shared and synced folders. See the [research and approval guide](https://github.com/ParaProServices/open-genealogy-kit/blob/main/docs/WORKSPACE-AND-INGESTION.md).
- **Offline by default**: No outbound network calls are made unless `allow_online=True` is explicitly passed to `query_open_archive()`.
- **Fail-closed living-person redaction**: Anyone without a death/burial/cremation marker and born fewer than 110 years ago (or with an unknown birth date) is treated as living and redacted by default across parsing, lineage tracing, search, and tree diffing.
- **ToS & SSRF guards**: Online lookups allow only HTTPS requests to allowlisted archive hosts, block private/loopback/link-local/CGNAT IPs across DNS resolution and redirects, enforce per-host rate limits and a 2 MiB response cap, and refuse archives whose Terms of Service prohibit automated queries.

## Quickstart

Run the bundled synthetic example with [uv](https://docs.astral.sh/uv/). You need no checkout or family file.

```bash
uvx --from open-genealogy-kit open-genealogy demo
```

Open the HTML file at `output_path` in a browser. The demo creates a new `open-genealogy-demo-*` folder in the current directory, writes `sample.ged` and a redacted `atlas.html`, and prints an audit. Look at `audit.summary` for counts and `audit.brick_walls` for missing parents. After installation the demo runs offline.

For a persistent CLI, choose `pipx install open-genealogy-kit` or `uv tool install open-genealogy-kit`. To install both `open-genealogy` and `open-genealogy-mcp` together, use `pipx install --include-deps open-genealogy-mcp` or `uv tool install --with-executables-from open-genealogy-kit open-genealogy-mcp`.

Try these commands with a persistent installation. Choose a fresh output directory for the demo.

```bash
open-genealogy doctor
open-genealogy demo --output-dir example
open-genealogy audit example/sample.ged --json
open-genealogy validate --gedcom-dir example --severity warning --limit 10 --format text
open-genealogy export-gedcom example/sample.ged -o shared.ged --gedcom-version 7.0
open-genealogy dna 850
open-genealogy xdna M F F M
open-genealogy archives list --region US
```

The export command writes a separate UTF-8 file and prints a JSON report. Choose `5.5.1` for older readers. Add `--root "@I1@" --direction ancestors --max-generations 4` to limit it to four generations above one person. Living and restricted people are hidden by default, and record identifiers change. Review notes and media paths before sharing. Only use `--no-redact` for private transfers. Replacing an existing output requires `--overwrite`. The source file is always protected.

In Python, pass the tree from `parse_gedcom` to `export_gedcom_text` for a report with a `gedcom` string, or to `export_gedcom_file` with a destination and the original `source_path` for an atomic write.

For your own tree, supply the path or run `open-genealogy audit` in a directory with exactly one `.ged` file. Use `--json` for compact machine-readable output and JSON argument errors. `validate` returns up to 25 issues by default. Continue with `--offset` using `pagination.next_offset`.

In scripts, `--strict` makes `audit`, `validate`, `vault-validate`, `pii-scan`, `epistemic-check` and `disambiguate-check` end with exit code 3 when they report a problem. Without it they end with 0 on a completed check.

```bash
open-genealogy validate family.ged --strict
open-genealogy pii-scan family.ged --strict
```

## License

MIT — see repository `LICENSE`. Bundled Shared cM Project v4.0 empirical ranges by Blaine T. Bettinger (March 2020) are used under CC BY 4.0.
