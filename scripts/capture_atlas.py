"""Regenerate the README images from the synthetic example. See docs/atlas-demo.md."""

from io import BytesIO
from pathlib import Path
from subprocess import run
from tempfile import TemporaryDirectory

from PIL import Image
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "packages/open-genealogy-kit/tests/fixtures/synthetic_family_551.ged"
ASSETS = ROOT / "assets"


def main() -> None:
    # Never pick up an existing atlas.html, which could contain a private tree.
    with TemporaryDirectory() as folder, sync_playwright() as playwright:
        atlas = Path(folder) / "atlas.html"
        run(["open-genealogy", "export-atlas", FIXTURE, "-o", atlas, "--root", "@I1@"], check=True)
        browser = playwright.chromium.launch()
        page = browser.new_page(viewport={"width": 1024, "height": 770}, device_scale_factor=2, offline=True)
        page.goto(atlas.as_uri())
        frames = []
        for tab in ("pedigree", "timeline", "places", "directory"):
            page.locator(f'button[data-tab="{tab}"]').click()
            page.locator(f"#panel-{tab}.active h2").wait_for()
            with Image.open(BytesIO(page.screenshot())) as screenshot:
                if tab == "pedigree":
                    screenshot.save(ASSETS / "atlas-demo.png", optimize=True)
                frames.append(screenshot.resize((1024, 770), Image.Resampling.LANCZOS))
        browser.close()

    frames[0].save(ASSETS / "atlas-demo.gif", save_all=True, append_images=frames[1:], duration=2600, loop=0)


if __name__ == "__main__":
    main()
