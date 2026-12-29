#!/usr/bin/env python3
"""1-command installer for open-genealogy-mcp across AI agent hosts.

Edits the settings file of Claude Desktop (claude_desktop_config.json) and Cursor (~/.cursor/mcp.json):
all other settings stay, the old file is kept as a backup, and an entry that the user has changed is
replaced only with --force. For every other client it prints the commands to run.
"""

from __future__ import annotations

import argparse
import itertools
import json
import os
import platform
import shutil
import sys
import tempfile
from pathlib import Path
from typing import Any

MCP_ENTRY: dict[str, Any] = {
    "command": "uvx",
    "args": ["open-genealogy-mcp"],
}

MCP_ENTRY_ONLINE: dict[str, Any] = {
    "command": "uvx",
    "args": ["open-genealogy-mcp", "--online"],
}

REPO_URL = "https://github.com/ParaProServices/open-genealogy-kit"
GROK_SKILL = "skills/genealogy-research-suite/SKILL.md"
CLAUDE_MARKETPLACE = "paraproservices-open-genealogy"
# The Windows app from claude.com, and the one from the Microsoft Store
CLAUDE_DESKTOP_PACKAGES = ("Claude_pzs8sxrjxfjjc", "AnthropicPBC.Claude_fnn82j28hfe8t")


def _app_data(variable: str, name: str) -> Path:
    return Path(os.environ.get(variable, "").strip() or Path.home() / "AppData" / name)


def _claude_desktop_config_path() -> Path:
    system = platform.system()
    if system == "Windows":
        # Today's app is a Windows package with a settings folder of its own. Only an app that was updated from an
        # older kind still reads the documented AppData/Roaming/Claude.
        local = _app_data("LOCALAPPDATA", "Local")
        for package in CLAUDE_DESKTOP_PACKAGES:
            own = local / "Claude-Data" / package.lower()
            if own.is_dir():
                return own / "claude_desktop_config.json"
            private_copy = local / "Packages" / package / "LocalCache/Roaming/Claude/claude_desktop_config.json"
            if private_copy.is_file():
                return private_copy
        return _app_data("APPDATA", "Roaming") / "Claude" / "claude_desktop_config.json"
    if system == "Darwin":
        return Path.home() / "Library" / "Application Support" / "Claude" / "claude_desktop_config.json"
    return Path.home() / ".config" / "Claude" / "claude_desktop_config.json"


def _cursor_mcp_path() -> Path:
    return Path.home() / ".cursor" / "mcp.json"


def _grok_instructions(entry: dict[str, Any]) -> str:
    args = [*entry["args"], "--allowed-dir", "/workspace/genealogy"]
    default = {"type": "stdio", **MCP_ENTRY}
    restricted = {**default, "args": args}
    return (
        "# Grok Build (server only)\n"
        f"grok mcp add open-genealogy-mcp -- uvx {' '.join(entry['args'])}\n"
        "Grok Bot: put the synthetic family.ged on the Bot's own computer. Use its absolute path.\n"
        "Custom MCP: Connect apps > Add a custom connector\n"
        "Name: genealogy\nType: Command\nCommand: uvx\n"
        f"Arguments: {' '.join(args)}\n"
        f"{json.dumps({'mcpServers': {'genealogy': restricted}})}\n"
        "Alternative plugin default (mcp.json, offline, no directory restriction):\n"
        f"{json.dumps({'mcpServers': {'genealogy': default}})}\n"
        "Ask: Audit /workspace/genealogy/family.ged offline. Redact living people, summarize errors and "
        "warnings, and leave the source unchanged.\n"
        f"Skill: {REPO_URL}/blob/main/{GROK_SKILL}#grok-bot\n"
        "MCP resource: skill://genealogy-research-suite/SKILL.md"
    )


def _no_repeated_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("the same key appears twice in one object, and writing the file would lose one of them")
    return result


def _is_standard_entry(entry: Any) -> bool:
    """True for an entry as this script writes it; anything else holds changes made by the user."""
    return isinstance(entry, dict) and {k: v for k, v in entry.items() if k != "type"} in (MCP_ENTRY, MCP_ENTRY_ONLINE)


def _merge_mcp_json(path: Path, entry: dict[str, Any], dry_run: bool, force: bool = False) -> dict[str, Any]:
    path = Path(os.path.realpath(path))  # write to the file behind a link, do not replace the link
    exists = path.exists()
    text = ""
    if exists:
        try:
            text = path.read_bytes().decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise ValueError("not saved as UTF-8; save it as UTF-8 and try again") from exc
    try:
        existing = json.loads(text, object_pairs_hook=_no_repeated_keys) if text.strip() else {}
    except (ValueError, RecursionError) as exc:
        raise ValueError(f"malformed JSON: {exc}") from exc
    if not isinstance(existing, dict):
        raise ValueError("expected a JSON object at the top level")

    servers = existing.setdefault("mcpServers", {})
    if not isinstance(servers, dict):
        raise ValueError("expected an object under 'mcpServers'")
    current = servers.get("open-genealogy-mcp")
    result = {"target": str(path), "backup": None, "dry_run": dry_run, "changed": current != entry, "entry": entry}
    if current == entry:
        return result
    if current is not None and not _is_standard_entry(current) and not force:
        raise ValueError("it already has an 'open-genealogy-mcp' entry with your own settings; --force replaces it")
    servers["open-genealogy-mcp"] = entry
    try:
        data = json.dumps(existing, indent=2, ensure_ascii=False, allow_nan=False).encode("utf-8")
    except UnicodeEncodeError:  # half a character, which JSON can hold only as an escape
        data = json.dumps(existing, indent=2, allow_nan=False).encode("ascii")
    if dry_run:
        return result

    path.parent.mkdir(parents=True, exist_ok=True)
    if exists:
        # The first backup is the file as it was before this script; never overwrite it.
        names = (path.with_name(f"{path.name}.bak{number or ''}") for number in itertools.count())
        backup = next(name for name in names if not os.path.lexists(name))
        shutil.copy2(path, backup)
        result["backup"] = str(backup)
    fd, tmp_name = tempfile.mkstemp(dir=str(path.parent), prefix=".tmp-", suffix=".json")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data + b"\n")
        if exists:
            shutil.copymode(path, tmp_name)
        os.replace(tmp_name, path)
    except BaseException:
        os.unlink(tmp_name)
        raise
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Install open-genealogy-mcp into supported AI clients.")
    parser.add_argument(
        "client",
        choices=[
            "claude-desktop",
            "claude-code",
            "cursor",
            "codex",
            "antigravity",
            "gemini",
            "hermes",
            "grok",
            "openclaw",
            "muse",
            "openbot",
            "all-instructions",
        ],
    )
    parser.add_argument(
        "--online",
        action="store_true",
        help="Opt in to live read-only archive lookups (--online flag). Default is strictly offline.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Preview config changes without writing files.",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Replace an existing open-genealogy-mcp entry even if it holds your own settings.",
    )
    args = parser.parse_args(argv)
    entry = MCP_ENTRY_ONLINE if args.online else MCP_ENTRY
    cli_flags = " --online" if args.online else ""

    if args.client in ("claude-desktop", "cursor"):
        target = _claude_desktop_config_path()
        if args.client == "cursor":
            target, entry = _cursor_mcp_path(), {"type": "stdio", **entry}
        try:
            res = _merge_mcp_json(target, entry, args.dry_run, args.force)
        except (OSError, ValueError, RecursionError) as exc:  # Python 3.12 reads deeper JSON than it can write
            print(f"ERROR: {target} was not changed: {exc}", file=sys.stderr)
            return 1
        print(json.dumps(res, indent=2))
        if shutil.which("uvx") is None:
            print("NOTE: 'uvx' was not found. The entry needs it: https://docs.astral.sh/uv/", file=sys.stderr)
        if res["changed"] and not args.dry_run:
            print("NOTE: quit the client completely and start it again to load the server.", file=sys.stderr)
            if args.client == "claude-desktop":
                print("If it does not appear, Settings > Developer > Edit Config shows the file to edit.", file=sys.stderr)
        return 0

    mcp_only = f"uvx open-genealogy-mcp{cli_flags}"
    offline_note = "\n# This route always starts the server offline." if args.online else ""
    muse_settings = {"mcp_servers": {"open-genealogy-mcp": {"transport": "stdio", **entry}}}
    instructions = {
        "claude-code": (
            f"claude plugin marketplace add ParaProServices/open-genealogy-kit\n"
            f"claude plugin install open-genealogy-kit@{CLAUDE_MARKETPLACE}{offline_note}\n"
            f"# Or only the MCP server, without the skills:\n"
            f"claude mcp add open-genealogy-mcp -- {mcp_only}"
        ),
        "codex": f"codex mcp add open-genealogy-mcp -- {mcp_only}",
        "antigravity": (
            f"agy plugin install {REPO_URL}{offline_note}\n"
            f"# Or only the MCP server, without the skills:\n"
            f"agy mcp add open-genealogy-mcp -- {mcp_only}"
        ),
        "gemini": f"gemini extensions install {REPO_URL}{offline_note}",
        "hermes": (
            f"hermes plugins install ParaProServices/open-genealogy-kit\n"
            f"hermes plugins enable open-genealogy-kit{offline_note}\n"
            f"# Or only the MCP server, without the skills:\n"
            f"hermes mcp add open-genealogy-mcp --command uvx --args open-genealogy-mcp{cli_flags}"
        ),
        "grok": _grok_instructions(entry),
        "openclaw": f"openclaw plugins install {REPO_URL}{offline_note}",
        "muse": (
            f"# Muse Code: add this block to its settings file.\n"
            f"{json.dumps(muse_settings, indent=2)}\n"
            f"# Muse App: not yet. For a listed connector Meta needs the endpoint of a service and a review\n"
            f"# (https://platform.muse.ai/docs); this server runs on your own computer."
        ),
        "openbot": (
            f"# openbot.run (desktop app): add an MCP server with command uvx and\n"
            f"# argument open-genealogy-mcp{cli_flags}.\n"
            f"# open.bot accepts only https addresses and refuses localhost; there is no hosted server yet."
        ),
    }

    if args.client == "all-instructions":
        for name, text in instructions.items():
            print(f"=== {name} ===\n{text}\n")
        return 0

    print(instructions[args.client])
    if args.client == "grok":
        # Print the same runbook the plugin ships. A standalone copy still has the link above.
        skill = Path(__file__).resolve().parents[1] / GROK_SKILL
        if skill.is_file():
            _, heading, body = skill.read_text(encoding="utf-8").partition("## Grok Bot\n")
            print(f"\n{heading}{body.rstrip()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
