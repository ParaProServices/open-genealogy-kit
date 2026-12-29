#!/usr/bin/env python3
"""Cross-manifest plugin & skill validator for open-genealogy-kit (stdlib only)."""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EXPECTED_PLUGIN_ID = "open-genealogy-kit"
EXPECTED_MCP_PKG = "open-genealogy-mcp"
EXPECTED_REGISTRY_NAME = "io.github.ParaProServices/open-genealogy-mcp"
MAX_SERVER_JSON_DESC = 100
# The Agent Plugins 1.0.0 schemas allow only these keys; hosts skip a file that has others.
AGENT_PLUGIN_KEYS = {
    "$schema",
    "name",
    "version",
    "description",
    "author",
    "homepage",
    "repository",
    "license",
    "keywords",
    "extensions",
}
# Every host starts this program and no other; two of the files also name the transport.
START = {"command": "uvx", "args": [EXPECTED_MCP_PKG]}
SERVERS = {
    # A short name: Antigravity calls a tool mcp_<plugin>_<server>_<tool> and drops it if that is over 64 characters.
    "mcp.json": {"genealogy": {"type": "stdio", **START}},
    ".codex-plugin/mcp.json": {EXPECTED_MCP_PKG: START},
    "gemini-extension.json": {EXPECTED_MCP_PKG: START},
    "openclaw.plugin.json": {EXPECTED_MCP_PKG: {"transport": "stdio", **START}},
}
# https://agentskills.io/specification: the fields of a skill, and how long a text may be. Hosts drop a skill that breaks it.
SKILL_FIELDS = {"name": 64, "description": 1024, "license": None, "compatibility": 500, "metadata": None, "allowed-tools": None}


def _load_json(rel: str) -> dict:
    p = ROOT / rel
    if not p.is_file():
        raise FileNotFoundError(f"Missing manifest: {rel}")
    return json.loads(p.read_text(encoding="utf-8"))


def _read_pyproject_version(rel: str) -> str:
    txt = (ROOT / rel).read_text(encoding="utf-8")
    m = re.search(r'^version\s*=\s*"([^"]+)"', txt, re.M)
    if not m:
        raise ValueError(f"No version found in {rel}")
    return m.group(1)


def _read_init_version(rel: str) -> str:
    txt = (ROOT / rel).read_text(encoding="utf-8")
    m = re.search(r'^__version__\s*=\s*"([^"]+)"', txt, re.M)
    if not m:
        raise ValueError(f"No __version__ found in {rel}")
    return m.group(1)


def _check_safe_rel_path(manifest: str, field: str, rel_val: str, expect_dir: bool = False) -> list[str]:
    errs: list[str] = []
    if not isinstance(rel_val, str) or not rel_val.strip():
        return [f"{manifest}: missing path for '{field}'"]
    parts = Path(rel_val).parts
    if ".." in parts or Path(rel_val).is_absolute():
        return [f"{manifest}: forbidden traversal or absolute path in '{field}': {rel_val}"]
    target = (ROOT / rel_val).resolve()
    if not target.is_relative_to(ROOT.resolve()):
        return [f"{manifest}: '{field}' escapes repo root: {rel_val}"]
    if expect_dir:
        if not target.is_dir():
            errs.append(f"{manifest}: '{field}' directory does not exist: {rel_val}")
    else:
        if not target.is_file():
            errs.append(f"{manifest}: '{field}' file does not exist: {rel_val}")
    return errs


def _parse_frontmatter(content: str) -> dict[str, str] | None:
    lines = content.splitlines()
    if not lines or lines[0].strip() != "---":
        return None
    end_idx = None
    for idx in range(1, len(lines)):
        if lines[idx].strip() == "---":
            end_idx = idx
            break
    if end_idx is None:
        return None
    fm: dict[str, str] = {}
    for line in lines[1:end_idx]:
        key, colon, value = line.partition(":")
        if colon and not line.startswith("-"):
            fm[f"metadata.{key.strip()}" if key[:1].isspace() else key.strip()] = _text(value.strip())
    return fm


def _text(raw: str) -> str:
    """A YAML value that is one line of text, quoted or plain; empty for a list, a map or anything else."""
    if raw.startswith('"'):
        try:
            return json.loads(raw)
        except ValueError:
            return ""
    return raw if re.fullmatch(r"\w[^\[\]{}#:]*", raw) else ""


def _check_skill_fields(skill_rel: str, fm: dict[str, str]) -> list[str]:
    errs: list[str] = []
    for field, text in {"description": "", **fm}.items():
        longest = SKILL_FIELDS.get(field) or len(text)
        if field != "metadata" and not 1 <= len(text) <= longest:
            errs.append(
                f"{skill_rel}/SKILL.md: '{field}' must be one line of text"
                + (f", at most {longest} characters" if longest else "")
            )
        if field not in SKILL_FIELDS and not field.startswith("metadata."):
            errs.append(f"{skill_rel}/SKILL.md: the specification has no field '{field}'")
    if fm.get("name") != Path(skill_rel).name or not re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", fm["name"]):
        errs.append(f"{skill_rel}/SKILL.md: name must be the folder name, in lowercase letters, digits and single hyphens")
    return errs


def validate() -> list[str]:  # noqa: C901 - Check all host manifests against one plugin version.
    errors: list[str] = []

    mcp_ver = _read_pyproject_version("packages/open-genealogy-mcp/pyproject.toml")
    versions: dict[str, str] = {
        "packages/open-genealogy-mcp/pyproject.toml": mcp_ver,
        "packages/open-genealogy-mcp/src/open_genealogy_mcp/__init__.py": _read_init_version(
            "packages/open-genealogy-mcp/src/open_genealogy_mcp/__init__.py"
        ),
    }

    # Check package README & MCP Registry ownership marker
    mcp_readme = ROOT / "packages/open-genealogy-mcp/README.md"
    if not mcp_readme.is_file():
        errors.append("Missing packages/open-genealogy-mcp/README.md (required by setuptools & PyPI)")
    elif f"mcp-name: {EXPECTED_REGISTRY_NAME}" not in mcp_readme.read_text(encoding="utf-8"):
        errors.append(f"packages/open-genealogy-mcp/README.md missing 'mcp-name: {EXPECTED_REGISTRY_NAME}'")

    core_pyproject = ROOT / "packages/open-genealogy-kit/pyproject.toml"
    if core_pyproject.is_file():
        versions["packages/open-genealogy-kit/pyproject.toml"] = _read_pyproject_version(
            "packages/open-genealogy-kit/pyproject.toml"
        )
        core_init = ROOT / "packages/open-genealogy-kit/src/open_genealogy/__init__.py"
        if core_init.is_file():
            versions["packages/open-genealogy-kit/src/open_genealogy/__init__.py"] = _read_init_version(
                "packages/open-genealogy-kit/src/open_genealogy/__init__.py"
            )

    # 1. Root Agent Plugins v1.0.0
    root_plugin = _load_json("plugin.json")
    versions["plugin.json"] = str(root_plugin.get("version", ""))
    if root_plugin.get("name") != EXPECTED_PLUGIN_ID:
        errors.append("plugin.json name mismatch")
    if extra := sorted(root_plugin.keys() - AGENT_PLUGIN_KEYS):
        errors.append(f"plugin.json has keys that its schema forbids: {extra}")

    root_mcp = _load_json("mcp.json")
    if extra := sorted(root_mcp.keys() - {"$schema", "mcpServers"}):
        errors.append(f"mcp.json has keys that its schema forbids: {extra}")
    for rel, servers in SERVERS.items():
        if _load_json(rel).get("mcpServers") != servers:
            errors.append(f"{rel}: mcpServers must be exactly {json.dumps(servers)}")

    # 2. Official MCP Registry server.json
    srv = _load_json("server.json")
    versions["server.json"] = str(srv.get("version", ""))
    if srv.get("name") != EXPECTED_REGISTRY_NAME:
        errors.append(f"server.json name mismatch: {srv.get('name')}")
    srv_desc = str(srv.get("description", ""))
    if not srv_desc or len(srv_desc) > MAX_SERVER_JSON_DESC:
        errors.append(f"server.json description length {len(srv_desc)} exceeds {MAX_SERVER_JSON_DESC} chars")
    pkgs = srv.get("packages", [])
    if not pkgs or pkgs[0].get("identifier") != EXPECTED_MCP_PKG or pkgs[0].get("version") != mcp_ver:
        errors.append("server.json packages[0] identifier/version mismatch")

    # 3. Claude plugin & marketplace
    claude = _load_json(".claude-plugin/plugin.json")
    versions[".claude-plugin/plugin.json"] = str(claude.get("version", ""))
    if claude.get("name") != EXPECTED_PLUGIN_ID:
        errors.append(".claude-plugin/plugin.json name mismatch")
    errors.extend(
        _check_safe_rel_path(".claude-plugin/plugin.json", "mcpServers", claude.get("mcpServers", ""), expect_dir=False)
    )
    errors.extend(_check_safe_rel_path(".claude-plugin/plugin.json", "skills", claude.get("skills", ""), expect_dir=True))
    mkt = _load_json(".claude-plugin/marketplace.json")
    if not mkt.get("plugins") or mkt["plugins"][0].get("version") != mcp_ver:
        errors.append(".claude-plugin/marketplace.json version mismatch")
    if (ROOT / "hooks" / "hooks.json").exists():
        errors.append("Forbidden hooks/hooks.json present (conflicts with Gemini/Grok auto-load)")

    # 4. Cursor plugin (strict author schema: only name & optional email; NO author.url!)
    cursor = _load_json(".cursor-plugin/plugin.json")
    versions[".cursor-plugin/plugin.json"] = str(cursor.get("version", ""))
    if cursor.get("name") != EXPECTED_PLUGIN_ID:
        errors.append(".cursor-plugin/plugin.json name mismatch")
    cursor_author = cursor.get("author", {})
    if not isinstance(cursor_author, dict) or "name" not in cursor_author:
        errors.append(".cursor-plugin/plugin.json missing author.name")
    elif set(cursor_author.keys()) - {"name", "email"}:
        errors.append(f".cursor-plugin/plugin.json author has disallowed keys: {sorted(cursor_author.keys())}")
    errors.extend(_check_safe_rel_path(".cursor-plugin/plugin.json", "logo", cursor.get("logo", ""), expect_dir=False))
    errors.extend(_check_safe_rel_path(".cursor-plugin/plugin.json", "skills", cursor.get("skills", ""), expect_dir=True))
    errors.extend(
        _check_safe_rel_path(".cursor-plugin/plugin.json", "mcpServers", cursor.get("mcpServers", ""), expect_dir=False)
    )

    # 5. Grok plugin
    grok = _load_json(".grok-plugin/plugin.json")
    versions[".grok-plugin/plugin.json"] = str(grok.get("version", ""))
    if grok.get("name") != EXPECTED_PLUGIN_ID:
        errors.append(".grok-plugin/plugin.json name mismatch")
    errors.extend(_check_safe_rel_path(".grok-plugin/plugin.json", "logo", grok.get("logo", ""), expect_dir=False))
    errors.extend(_check_safe_rel_path(".grok-plugin/plugin.json", "skills", grok.get("skills", ""), expect_dir=True))
    errors.extend(_check_safe_rel_path(".grok-plugin/plugin.json", "mcpServers", grok.get("mcpServers", ""), expect_dir=False))

    # 6. Codex plugin
    codex = _load_json(".codex-plugin/plugin.json")
    versions[".codex-plugin/plugin.json"] = str(codex.get("version", ""))
    if codex.get("name") != EXPECTED_PLUGIN_ID:
        errors.append(".codex-plugin/plugin.json name mismatch")
    errors.extend(_check_safe_rel_path(".codex-plugin/plugin.json", "skills", codex.get("skills", ""), expect_dir=True))
    errors.extend(
        _check_safe_rel_path(".codex-plugin/plugin.json", "mcpServers", codex.get("mcpServers", ""), expect_dir=False)
    )

    # 7. Gemini CLI extension
    gemini = _load_json("gemini-extension.json")
    versions["gemini-extension.json"] = str(gemini.get("version", ""))
    if gemini.get("name") != EXPECTED_PLUGIN_ID:
        errors.append("gemini-extension.json name mismatch")
    errors.extend(
        _check_safe_rel_path("gemini-extension.json", "contextFileName", gemini.get("contextFileName", ""), expect_dir=False)
    )

    # 8. Hermes reads plugin.json, unless there is a plugin.yaml; then it wants a Python plugin with __init__.py
    if (ROOT / "plugin.yaml").exists():
        errors.append("Forbidden plugin.yaml present (Hermes would load neither the skills nor the server)")

    # 9. OpenClaw openclaw.plugin.json
    oc = _load_json("openclaw.plugin.json")
    versions["openclaw.plugin.json"] = str(oc.get("version", ""))
    if oc.get("id") != EXPECTED_PLUGIN_ID:
        errors.append("openclaw.plugin.json id mismatch")
    if not isinstance(oc.get("configSchema"), dict):
        errors.append("openclaw.plugin.json missing mandatory configSchema object")

    # 10. Version parity across all manifests
    unique_versions = set(versions.values())
    if len(unique_versions) != 1:
        errors.append(f"Version drift across manifests: {versions}")

    # A wheel takes no files from outside its package folder, so each package has its own copy of these
    for rel in ("open-genealogy-kit/LICENSE", "open-genealogy-kit/THIRD_PARTY_NOTICES.md", "open-genealogy-mcp/LICENSE"):
        copy = ROOT / "packages" / rel
        if not copy.is_file() or copy.read_bytes() != (ROOT / copy.name).read_bytes():
            errors.append(f"packages/{rel} is not a copy of the root {copy.name}")

    # 11. Skills YAML frontmatter + bundled package-data parity
    pkg_skills_dir = ROOT / "packages/open-genealogy-mcp/src/open_genealogy_mcp/skills"
    skill_rels = sorted(f"skills/{d.name}" for d in (ROOT / "skills").iterdir() if d.is_dir())
    if sorted(oc.get("skills", [])) != [f"./{rel}" for rel in skill_rels]:
        errors.append("openclaw.plugin.json does not list exactly the folders in skills/")
    for skill_rel in skill_rels:
        skill_md = ROOT / skill_rel / "SKILL.md"
        if not skill_md.is_file():
            errors.append(f"Missing SKILL.md: {skill_rel}")
            continue
        content = skill_md.read_text(encoding="utf-8")
        fm = _parse_frontmatter(content)
        if fm is None:
            errors.append(f"{skill_rel}/SKILL.md missing valid YAML frontmatter")
        else:
            errors.extend(_check_skill_fields(skill_rel, fm))
            skill_version = fm.get("metadata.version")
            if skill_version != mcp_ver:
                errors.append(f"{skill_rel}/SKILL.md frontmatter version={skill_version!r} != {mcp_ver!r}")
        slug = Path(skill_rel).name
        bundled = pkg_skills_dir / slug / "SKILL.md"
        if not bundled.is_file():
            errors.append(f"Missing bundled wheel skill copy: {bundled.relative_to(ROOT).as_posix()}")
        elif bundled.read_text(encoding="utf-8") != content:
            errors.append(f"Bundled skill copy drifted from root skills/{slug}/SKILL.md")

    return errors


def main() -> int:
    errs = validate()
    if errs:
        for e in errs:
            print(f"FAIL: {e}", file=sys.stderr)
        return 1
    print("PASS: all host manifests, server.json, package README, and bundled SKILL.md files verified.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
