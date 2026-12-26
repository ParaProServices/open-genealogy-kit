#!/usr/bin/env python3
"""Build a standalone offline-capable .mcpb Desktop Extension bundle (MCPB v0.3)."""

from __future__ import annotations

import argparse
import json
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# The first lines must also run on an old Python 3, such as the 3.9 that comes with macOS tools.
BUNDLE_ENTRYPOINT = """#!/usr/bin/env python3
\"\"\"Self-contained MCPB entrypoint for open-genealogy-mcp.\"\"\"
import sys

if sys.version_info < (3, 11):
    sys.exit("open-genealogy-mcp needs Python 3.11 or newer; this is Python " + sys.version.split()[0])

from pathlib import Path

_SERVER_DIR = Path(__file__).resolve().parent
if str(_SERVER_DIR) not in sys.path:
    sys.path.insert(0, str(_SERVER_DIR))

from open_genealogy_mcp.server import main

if __name__ == "__main__":
    raise SystemExit(main())
"""


def build_mcpb(out_path: Path | None = None) -> Path:
    plugin = json.loads((ROOT / "plugin.json").read_text(encoding="utf-8"))
    version = plugin["version"]
    kit_src = ROOT / "packages" / "open-genealogy-kit" / "src" / "open_genealogy"
    mcp_src = ROOT / "packages" / "open-genealogy-mcp" / "src" / "open_genealogy_mcp"
    for required in (kit_src, mcp_src):
        if not required.is_dir():
            raise FileNotFoundError(f"Package source not found: {required}")

    manifest = {
        "manifest_version": "0.3",
        "name": "open-genealogy-mcp",
        "display_name": "Open Genealogy Kit",
        "version": version,
        "description": plugin["description"],
        "author": plugin["author"],
        "license": plugin["license"],
        "icon": "icon.png",
        "repository": {"type": "git", "url": plugin["repository"]},
        "compatibility": {
            "platforms": ["darwin", "win32", "linux"],
            "runtimes": {"python": ">=3.11"},
        },
        "server": {
            "type": "python",
            "entry_point": "server/main.py",
            "mcp_config": {
                "command": "python3",
                "args": ["${__dirname}/server/main.py"],
                "platform_overrides": {"win32": {"command": "python"}},
            },
        },
    }
    target = out_path or (ROOT / "dist" / f"open-genealogy-mcp-{version}.mcpb")
    target.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(target, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("manifest.json", json.dumps(manifest, indent=2) + "\n")
        for asset_name, arc_name in (("icon-512.svg", "icon.svg"), ("icon-512.png", "icon.png")):
            asset = ROOT / "assets" / asset_name
            if asset.is_file():
                zf.write(asset, arc_name)
        for legal in ("LICENSE", "THIRD_PARTY_NOTICES.md"):
            zf.write(ROOT / legal, legal)
        for skill_md in sorted((ROOT / "skills").glob("*/SKILL.md")):
            zf.write(skill_md, skill_md.relative_to(ROOT).as_posix())
        zf.writestr("server/main.py", BUNDLE_ENTRYPOINT)
        for pkg_root in (kit_src, mcp_src):
            for f in sorted(pkg_root.rglob("*")):
                if f.is_file() and "__pycache__" not in f.parts and f.suffix != ".pyc":
                    rel = f.relative_to(pkg_root.parent).as_posix()
                    zf.write(f, f"server/{rel}")
    return target


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build .mcpb Desktop Extension bundle.")
    parser.add_argument(
        "--output",
        "-o",
        type=Path,
        default=None,
        help="Output .mcpb file path (default: dist/open-genealogy-mcp-<version>.mcpb)",
    )
    args = parser.parse_args(argv)
    out = build_mcpb(args.output)
    print(f"Built {out} ({out.stat().st_size} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
