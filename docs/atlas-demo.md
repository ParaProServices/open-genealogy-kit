# Regenerate the atlas demo

From the repository root, activate a Python 3.11+ virtual environment. Only the capture script needs Playwright, Chromium and Pillow.

```bash
python -m pip install -e packages/open-genealogy-kit
python -m pip install playwright pillow
python -m playwright install chromium
python scripts/capture_atlas.py
```

The script exports [the invented Alder family](../packages/open-genealogy-kit/tests/fixtures/synthetic_family_551.ged) to a fresh temporary directory. It opens that HTML offline in Chromium with living-person redaction enabled. It writes [the pedigree PNG](../assets/atlas-demo.png) at double resolution and [a looping GIF](../assets/atlas-demo.gif) with the pedigree, timeline, place index and source coverage. Check all four frames and confirm that the two living entries in the directory read **Living**. Use only this fixture for the images.

To explore the same export, choose an unused output filename and run the following command. Quotes around the root ID also work in PowerShell.

```bash
open-genealogy export-atlas packages/open-genealogy-kit/tests/fixtures/synthetic_family_551.ged -o atlas.html --root '@I1@'
```

Open `atlas.html` locally. Keep the HTML out of commits. To refresh the README excerpt, use the separate [broken synthetic tree](../packages/open-genealogy-kit/tests/fixtures/broken_tree.ged) and copy the `message` lines for `broken_source_xref`, `birth_after_death` and the first `unsourced_individual`.

```bash
open-genealogy validate packages/open-genealogy-kit/tests/fixtures/broken_tree.ged
```
