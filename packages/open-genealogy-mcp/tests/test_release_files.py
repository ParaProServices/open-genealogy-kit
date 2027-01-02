"""Installer, bundle, manifests and workflows of this repository. Writes only into temporary folders."""

import importlib.util
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tomllib
import zipfile
from pathlib import Path

import pytest

from open_genealogy import cli
from open_genealogy_mcp.server import GenealogyMCPServer, build_tool_definitions

ROOT = Path(__file__).resolve().parents[3]
NAME = "open-genealogy-mcp"
PRIVATE_COPY = "Local/Packages/Claude_pzs8sxrjxfjjc/LocalCache/Roaming/Claude"


def load_script(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# --- installer -------------------------------------------------------------------------------------


@pytest.fixture
def cursor(tmp_path, monkeypatch):
    """(run the installer, its settings file); the file is in a temporary folder, never the real one."""
    installer = load_script("install_client")
    path = tmp_path / "mcp.json"
    monkeypatch.setattr(installer, "_cursor_mcp_path", lambda: path)
    return (lambda *options: installer.main(["cursor", *options])), path


def server_entry(path):
    return json.loads(path.read_text(encoding="utf-8"))["mcpServers"][NAME]


def test_installer_keeps_an_entry_that_the_user_changed(cursor, capsys):
    install, path = cursor
    tuned = json.dumps({"mcpServers": {NAME: {"command": "uvx", "args": [NAME, "--allowed-dir", "D:/Trees"]}}})
    path.write_text(tuned, encoding="utf-8")
    assert install() == 1
    assert "--force" in capsys.readouterr().err
    assert path.read_text(encoding="utf-8") == tuned
    assert install("--force") == 0
    assert server_entry(path) == {"type": "stdio", "command": "uvx", "args": [NAME]}
    assert path.with_name("mcp.json.bak").read_text(encoding="utf-8") == tuned


def test_installer_keeps_the_first_backup(cursor):
    install, path = cursor
    original = b'{ "mcpServers": {"other": {"command": "echo"}}}'
    path.write_bytes(original)
    for options in ((), ("--online",), ("--online",), ()):
        assert install(*options) == 0
    assert sorted(p.name for p in path.parent.iterdir()) == ["mcp.json", "mcp.json.bak", "mcp.json.bak1", "mcp.json.bak2"]
    assert path.with_name("mcp.json.bak").read_bytes() == original


@pytest.mark.parametrize(
    "content",
    [
        json.dumps({"mcpServers": {}}).encode("utf-16"),
        json.dumps({"name": "Jürgen"}, ensure_ascii=False).encode("cp1252"),
        b"[" * 100_000,
        b'{"mcpServers": {"a": {"command": "a"}}, "mcpServers": {"b": {"command": "b"}}}',
        b'{"number": NaN}',
        b'{"mcpServers": []}',
        None,
    ],
    ids=["utf-16", "ansi", "deep", "same-key-twice", "nan", "servers-is-a-list", "folder"],
)
def test_installer_refuses_what_it_cannot_keep(cursor, capsys, content):
    install, path = cursor
    if content is None:
        path.mkdir()
    else:
        path.write_bytes(content)
    assert install() == 1
    assert capsys.readouterr().err.startswith("ERROR: ")
    assert path.is_dir() if content is None else path.read_bytes() == content
    assert list(path.parent.iterdir()) == [path]


def test_installer_keeps_a_file_that_is_deeper_than_python_can_write(cursor, capsys):
    install, path = cursor
    deep = b"[" * 1500 + b"]" * 1500
    path.write_bytes(content := b'{"mine": ' + deep + b"}")
    if install():  # Python 3.12; newer versions can write it
        assert capsys.readouterr().err.startswith("ERROR: ")
        assert path.read_bytes() == content
    else:
        assert deep in b"".join(path.read_bytes().split())


def test_installer_starts_an_empty_file(cursor):
    install, path = cursor
    path.write_bytes(b"\n")
    assert install() == 0
    assert server_entry(path)["command"] == "uvx"


def test_installer_does_not_rewrite_text(cursor):
    install, path = cursor
    path.write_text('{"note": "Jürgen 日本"}', encoding="utf-8")
    assert install() == 0
    assert "Jürgen 日本" in path.read_text(encoding="utf-8")
    path.write_text(r'{"note": "Jürgen \ud83d"}', encoding="utf-8")  # half an emoji exists only as an escape
    assert install() == 0
    assert json.loads(path.read_text(encoding="utf-8"))["note"] == "Jürgen \ud83d"


@pytest.mark.skipif(os.name == "nt", reason="needs links and file modes")
def test_installer_keeps_links_and_file_modes(cursor, tmp_path):
    install, path = cursor
    real = tmp_path / "dotfiles.json"
    real.write_text("{}", encoding="utf-8")
    real.chmod(0o640)
    path.symlink_to(real)
    assert install() == 0
    assert path.is_symlink()
    assert server_entry(real)["command"] == "uvx"
    assert real.stat().st_mode & 0o777 == 0o640


@pytest.mark.parametrize(
    ("there", "expected"),
    [
        ([], "Roaming/Claude"),
        (["Roaming/Claude"], "Roaming/Claude"),
        (["Roaming/Claude", "Local/Claude-Data/claude_pzs8sxrjxfjjc"], "Local/Claude-Data/claude_pzs8sxrjxfjjc"),
        (["Local/Claude-Data/anthropicpbc.claude_fnn82j28hfe8t"], "Local/Claude-Data/anthropicpbc.claude_fnn82j28hfe8t"),
        (["Roaming/Claude", PRIVATE_COPY], PRIVATE_COPY),
    ],
    ids=["never-started", "updated-app", "new-app", "store-app", "app-of-spring-2026"],
)
def test_installer_finds_the_file_that_claude_desktop_reads(tmp_path, monkeypatch, there, expected):
    installer = load_script("install_client")
    monkeypatch.setattr(installer.platform, "system", lambda: "Windows")
    monkeypatch.setenv("APPDATA", str(tmp_path / "Roaming"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "Local"))
    for folder in there:
        (tmp_path / folder).mkdir(parents=True)
        (tmp_path / folder / "claude_desktop_config.json").write_text('{"preferences": {}}', encoding="utf-8")
    assert installer.main(["claude-desktop"]) == 0
    changed = [p.parent for p in tmp_path.rglob("claude_desktop_config.json") if "mcpServers" in p.read_text(encoding="utf-8")]
    assert changed == [tmp_path / expected]


def test_installer_says_about_the_muse_app_what_meta_says(capsys):
    assert load_script("install_client").main(["muse"]) == 0
    said = capsys.readouterr().out
    assert "https://platform.muse.ai/docs" in said and "public https address" not in said


def test_grok_installer_matches_readme_and_plugin(capsys):
    installer = load_script("install_client")
    assert installer.main(["grok"]) == 0
    text = capsys.readouterr().out
    section = (ROOT / "README.md").read_text(encoding="utf-8").split("## Use with Grok Bot\n")[1].split("\n## ")[0]
    configs = [json.loads(block) for block in re.findall(r"```json\n(.*?)```", section, re.S)]
    assert configs == [json.loads(line) for line in text.splitlines() if line.startswith("{")]
    restricted, default = configs
    assert default["mcpServers"] == json.loads((ROOT / "mcp.json").read_text(encoding="utf-8"))["mcpServers"]
    assert restricted["mcpServers"]["genealogy"]["args"] == [NAME, "--allowed-dir", "/workspace/genealogy"]
    assert f"Arguments: {NAME} --allowed-dir /workspace/genealogy\n" in text
    assert "gedcom_validate" in text and "html_left_out" in text

    assert installer.main(["grok", "--online"]) == 0
    online, original = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line.startswith("{")]
    assert online["mcpServers"]["genealogy"]["args"] == [NAME, "--online", "--allowed-dir", "/workspace/genealogy"]
    assert original == default


def test_grok_skill_maps_offline_tools_and_repeats_the_audit(tmp_path, capsys):
    skill = (ROOT / "skills/genealogy-research-suite/SKILL.md").read_text(encoding="utf-8").split("## Grok Bot\n")[1]
    rows = re.findall(r"^\| `(\w+)` \| `([^`]+)`", skill, re.M)
    assert {name for name, _ in rows} == {tool["name"] for tool in build_tool_definitions()}
    parser = cli.build_parser()
    for _, command in rows:
        parser.parse_args(shlex.split(command))

    tree = tmp_path / "family.ged"
    shutil.copyfile(ROOT / "packages/open-genealogy-kit/tests/fixtures/synthetic_family_551.ged", tree)
    args = json.loads(re.search(r'`(\{"gedcom_path":.*?\})`', skill)[1])
    assert args["redact_living"] is True
    args["gedcom_path"] = str(tree)
    audit = GenealogyMCPServer(allowed_dirs=(tmp_path,)).dispatch_tool("gedcom_validate", args)
    assert cli.main(["validate", str(tree)]) == 0
    result = json.loads(capsys.readouterr().out)
    assert audit["summary"] == result["summary"]
    assert audit["issues"] == result["issues"]


def test_installer_dry_run_writes_nothing(cursor, tmp_path):
    install, path = cursor
    assert install("--dry-run") == 0
    assert list(tmp_path.iterdir()) == []


# --- bundle ----------------------------------------------------------------------------------------


def test_bundle_runs_alone_and_says_what_it_needs(tmp_path):
    with zipfile.ZipFile(load_script("build_mcpb").build_mcpb(tmp_path / "kit.mcpb")) as bundle:
        bundle.extractall(tmp_path)
    manifest = json.loads((tmp_path / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["compatibility"]["runtimes"] == {"python": ">=3.11"}
    assert manifest["server"]["mcp_config"]["platform_overrides"]["win32"]["command"] == "python"
    for name in ("LICENSE", "THIRD_PARTY_NOTICES.md"):
        assert (tmp_path / name).read_bytes() == (ROOT / name).read_bytes()

    main = tmp_path / "server" / "main.py"
    alone = [sys.executable, "-I", "-S"]  # no installed packages, only the bundle and Python itself
    done = subprocess.run([*alone, main, "--version"], capture_output=True, text=True, cwd=tmp_path, timeout=60)
    assert done.stdout.strip() == f"{NAME} {manifest['version']}"
    old = f"import runpy, sys; sys.version_info = (3, 9, 6); runpy.run_path({str(main)!r}, run_name='__main__')"
    done = subprocess.run([*alone, "-c", old], capture_output=True, text=True, cwd=tmp_path, timeout=60)
    assert done.returncode == 1
    assert "needs Python 3.11 or newer" in done.stderr


def test_bundle_is_not_built_without_the_sources(tmp_path, monkeypatch):
    builder = load_script("build_mcpb")
    monkeypatch.setattr(builder, "ROOT", tmp_path)
    shutil.copy(ROOT / "plugin.json", tmp_path)
    with pytest.raises(FileNotFoundError):
        builder.build_mcpb(tmp_path / "kit.mcpb")


# --- manifests -------------------------------------------------------------------------------------


@pytest.fixture
def copy(tmp_path, monkeypatch):
    """(a copy of everything that the validator reads, the validator for this copy)"""
    for folder in ("packages", "skills", "assets", ".claude-plugin", ".codex-plugin", ".cursor-plugin", ".grok-plugin"):
        shutil.copytree(ROOT / folder, tmp_path / folder, ignore=shutil.ignore_patterns("__pycache__", "tests", "build"))
    for top_file in (*ROOT.glob("*.json"), ROOT / "LICENSE", ROOT / "THIRD_PARTY_NOTICES.md"):
        shutil.copy(top_file, tmp_path)
    validator = load_script("validate_plugin")
    monkeypatch.setattr(validator, "ROOT", tmp_path)
    return tmp_path, validator.validate


def entry(manifest):
    return next(iter(manifest["mcpServers"].values()))


@pytest.mark.parametrize(
    ("file", "change"),
    [
        (None, None),
        ("plugin.json", lambda data: data.update(displayName="Open Genealogy Kit")),
        ("mcp.json", lambda data: entry(data).update(transport="stdio")),
        ("mcp.json", lambda data: entry(data).pop("type")),
        ("mcp.json", lambda data: entry(data).update(command="npx")),
        ("mcp.json", lambda data: data["mcpServers"].update(second=entry(data))),
        (".codex-plugin/mcp.json", lambda data: entry(data).update(args=["another-package"])),
        ("gemini-extension.json", lambda data: entry(data).update(command="npx")),
        ("openclaw.plugin.json", lambda data: data.update(mcp={"servers": data.pop("mcpServers")})),
        ("openclaw.plugin.json", lambda data: data["skills"].pop()),
        ("plugin.yaml", None),
        ("packages/open-genealogy-mcp/LICENSE", None),
    ],
    ids=[
        "as-it-is",
        "extra-key",
        "transport",
        "no-type",
        "other-program",
        "second-server",
        "codex-program",
        "gemini-program",
        "openclaw-servers",
        "openclaw-skills",
        "hermes-yaml",
        "licence",
    ],
)
def test_validator_finds_what_a_host_would_skip(copy, file, change):
    root, validate = copy
    if file is None:
        assert validate() == []
        return
    path = root / file
    if change is None:
        path.write_text("name: open-genealogy-kit\nversion: 0.1.0\n", encoding="utf-8")
    else:
        data = json.loads(path.read_text(encoding="utf-8"))
        change(data)
        path.write_text(json.dumps(data), encoding="utf-8")
    assert [error for error in validate() if file in error]


def test_tool_names_are_short_enough_for_every_host():
    """Antigravity calls a tool mcp_<plugin>_<server>_<tool> and does not load it if that is over 64 characters."""
    plugin = json.loads((ROOT / "plugin.json").read_text(encoding="utf-8"))["name"]
    (server,) = json.loads((ROOT / "mcp.json").read_text(encoding="utf-8"))["mcpServers"]
    assert [t["name"] for t in build_tool_definitions(True) if len(f"mcp_{plugin}_{server}_{t['name']}") > 64] == []


@pytest.mark.parametrize("skill", sorted(path.parent.name for path in ROOT.glob("skills/*/SKILL.md")))
def test_every_skill_meets_the_specification(skill):
    """Hermes dropped a skill whose `compatibility` was a list; the specification wants a text."""
    validator = load_script("validate_plugin")
    for folder in ("skills", "packages/open-genealogy-mcp/src/open_genealogy_mcp/skills"):
        fields = validator._parse_frontmatter((ROOT / folder / skill / "SKILL.md").read_text(encoding="utf-8"))
        assert validator._check_skill_fields(f"{folder}/{skill}", fields) == []


@pytest.mark.parametrize(
    ("line", "new"),
    [
        ("compatibility", "compatibility:\n  - claude\n  - codex"),
        ("compatibility", "compatibility: [claude, codex]"),
        ("compatibility", f'compatibility: "{"x" * 501}"'),
        ("compatibility", "compatible-with: claude"),
        ("description", "about: genealogy"),
        ("name", "name: genealogy"),
    ],
    ids=["list", "list-in-one-line", "too-long", "unknown-field", "no-description", "other-name"],
)
def test_validator_refuses_a_skill_that_a_host_may_drop(copy, line, new):
    root, validate = copy
    path = root / "skills" / "genealogy-research-suite" / "SKILL.md"
    text, count = re.subn(rf"^{line}: .*$", lambda _: new, path.read_text(encoding="utf-8"), count=1, flags=re.M)
    assert count == 1
    path.write_text(text, encoding="utf-8")
    assert [error for error in validate() if error.startswith("skills/genealogy-research-suite/SKILL.md: ")]


def test_claude_can_show_a_description_and_an_icon():
    listing, plugin = (
        json.loads((ROOT / ".claude-plugin" / name).read_text(encoding="utf-8")) for name in ("marketplace.json", "plugin.json")
    )
    assert listing["description"]
    assert (ROOT / plugin["icon"]).read_bytes().startswith(b"\x89PNG")


# --- packages, workflows, documents ----------------------------------------------------------------


@pytest.mark.parametrize("package", ["open-genealogy-kit", "open-genealogy-mcp"])
def test_packages_name_and_carry_their_licence(package):
    folder = ROOT / "packages" / package
    project = tomllib.loads((folder / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    assert project["license"] == "MIT"
    assert "LICENSE" in project["license-files"]
    for name in project["license-files"]:
        assert (folder / name).read_bytes() == (ROOT / name).read_bytes()
    assert project["urls"]["Issues"].startswith("https://")


def workflow(name):
    return (ROOT / ".github" / "workflows" / f"{name}.yml").read_text(encoding="utf-8")


@pytest.mark.parametrize("name", ["ci", "publish", "publish-mcp-registry"])
def test_workflows_run_only_pinned_code(name):
    top, jobs = workflow(name).split("\njobs:\n")
    assert "write" not in top  # a job that needs more rights asks for them itself
    for action in re.findall(r"uses: (\S+)", jobs):
        assert action.startswith("./") or re.fullmatch(r"[\w./-]+@[0-9a-f]{40}", action), action
    for arguments in re.findall(r"pip install (.+)", jobs):
        for word in arguments.split():
            assert "==" in word or word.startswith(("-", "packages/", "dist", "open-genealogy")), word


def test_publishing_jobs_run_nothing_else():
    jobs = re.split(r"\n  (?=[\w-]+:\n)", workflow("publish").split("\njobs:\n")[1])
    assert len(jobs) > 3
    for job in jobs:
        assert "id-token: write" not in job or "run:" not in job, job
        assert "gh release upload" not in job or "GH_REPO:" in job, job  # there is no checkout to tell the repository


def test_a_missing_package_stops_the_release():
    text = workflow("publish")
    assert "hashFiles(" not in text and "always()" not in text  # they skipped the kit and still published the server
    assert "if-no-files-found: error" in text


def test_a_release_never_has_a_single_file():
    """Gemini CLI tries to unpack a release file that is alone, and it cannot unpack .mcpb."""
    (upload,) = re.findall(r"gh release upload (.+)", workflow("publish"))
    files = [word for word in re.sub(r'"[^"]*"', "", upload).split() if not word.startswith("-")]
    assert len(files) > 1, files


def test_a_downloaded_program_is_checked_before_it_signs_in_as_us():
    assert "releases/download/" not in workflow("publish")
    text = workflow("publish-mcp-registry")
    steps = [
        text.find(part)
        for part in ("https://pypi.org/pypi/", "releases/download/", "cosign verify-blob", "tar -xzf", "mcp-publisher login")
    ]
    assert -1 not in steps and steps == sorted(steps)


@pytest.mark.parametrize(
    ("package", "changed", "expected"),
    [
        ("kit", {}, 0),
        ("mcp", {"percent_branches_covered": 90.001}, 0),
        ("kit", {"percent_branches_covered": 89.999}, 1),
        ("mcp", {"percent_statements_covered": 89}, 1),
        ("kit", {"num_branches": 0}, 1),
        ("mcp", None, 1),
    ],
)
def test_coverage_requires_both_reports_and_checks_each_score_before_rounding(
    tmp_path, monkeypatch, capsys, package, changed, expected
):
    monkeypatch.chdir(tmp_path)
    for name in ("kit", "mcp"):
        totals = {"num_branches": 100, "percent_branches_covered": 90, "percent_statements_covered": 100, "percent_covered": 95}
        if name == package:
            if changed is None:
                continue
            totals.update(changed)
        Path(f"coverage-{name}.json").write_text(json.dumps({"totals": totals}), encoding="utf-8")
    assert load_script("check_coverage").main() == expected
    summary = capsys.readouterr().out
    assert "open-genealogy-kit" in summary and "open-genealogy-mcp" in summary


def test_ci_runs_the_packages_that_it_built():
    text = workflow("ci")
    for package in ("open-genealogy-kit", NAME):
        assert f"python -m build packages/{package} " in text
    after_install = text.split(f"--no-index --find-links dist {NAME}")[1]
    assert "open-genealogy archives list" in after_install and f"| {NAME} |" in after_install


@pytest.mark.parametrize(
    ("words", "expected"),
    [("&&", False), ("plugin.yaml", False), ("127.0.0.1", False), ("docs.astral.sh/uv", True), ("Python 3.11", True)],
    ids=["powershell-5-refuses-it", "hermes-misreads-it", "open.bot-refuses-it", "uvx-needs-uv", "needs-python"],
)
def test_install_table_names_only_what_works_and_what_it_needs(words, expected):
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    install = readme.split("\n## Client setup\n")[1].split("\n## ")[0]
    assert (words in install) is expected


def test_client_setup_keeps_the_supported_clients():
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    names = (
        "Claude Code",
        "Claude Desktop",
        "Grok Build",
        "Grok Bot",
        "ChatGPT",
        "Codex",
        "Cursor",
        "Antigravity",
        "Gemini CLI",
        "Hermes",
        "OpenClaw",
        "Muse Code",
        "openbot.run",
        "Standalone CLI",
    )
    works = [line.split("|")[1].lower() for line in readme.splitlines() if line.startswith("| **") and "| Not yet" not in line]
    assert [name for name in names if not any(name.lower() in client for client in works)] == []


def test_readme_quickstart_runs_on_the_linked_example(tmp_path, monkeypatch, capsys):
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    quickstart = readme.split("\n## ")[1]
    assert "#client-setup" in quickstart
    fixture = ROOT / "packages/open-genealogy-kit/tests/fixtures/synthetic_family_551.ged"
    assert fixture.relative_to(ROOT).as_posix() in quickstart
    shutil.copyfile(fixture, tmp_path / "family.ged")
    monkeypatch.chdir(tmp_path)
    commands = re.findall(r"^uvx --from open-genealogy-kit open-genealogy (.+)$", quickstart, re.M)
    assert [command.split()[0] for command in commands] == ["validate", "search", "export-atlas"]
    answers = []
    for command in commands:
        assert cli.main(command.split()) == 0
        answers.append(json.loads(capsys.readouterr().out))
    assert answers[0]["summary"]["warnings"] == 2
    assert answers[1]["total_matches"] == 2
    assert answers[2]["summary"]["redacted_living"] == 2
    assert (tmp_path / "atlas.html").is_file()


def test_readme_validation_messages_match_the_cli(capsys):
    fixture = ROOT / "packages/open-genealogy-kit/tests/fixtures/broken_tree.ged"
    assert cli.main(["validate", str(fixture)]) == 0
    report = capsys.readouterr().out
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    excerpt = readme.split("broken_tree.ged", 1)[1].split("```text\n")[1].split("```")[0]
    lines = excerpt.splitlines()
    assert len(lines) == 3
    issues = json.loads(report)["issues"]
    for line, code in zip(lines, ("broken_source_xref", "birth_after_death", "unsourced_individual"), strict=True):
        assert line in report.splitlines()
        assert json.loads("{" + line + "}")["message"] == next(i["message"] for i in issues if i["code"] == code)


def test_atlas_preview_is_above_setup_and_uses_public_urls_in_packages():
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    for name in ("atlas-demo.png", "atlas-demo.gif"):
        path = f"assets/{name}"
        assert (ROOT / path).is_file()
        assert readme.index(path) < readme.index("| Bot / Client |")
        for package in ("open-genealogy-kit", NAME):
            description = (ROOT / "packages" / package / "README.md").read_text(encoding="utf-8")
            assert f"https://raw.githubusercontent.com/ParaProServices/open-genealogy-kit/main/{path}" in description


def test_documents_name_files_that_exist():
    readme, checklist = ((ROOT / name).read_text(encoding="utf-8") for name in ("README.md", "docs/PUBLISHING-CHECKLIST.md"))
    version = json.loads((ROOT / "plugin.json").read_text(encoding="utf-8"))["version"]
    assert set(re.findall(r"[\w.-]+\.mcpb", readme + checklist)) - {".mcpb"} == {f"{NAME}-{version}.mcpb"}
    assert "`SECURITY.md`" in readme and (ROOT / "SECURITY.md").is_file()


def test_every_command_of_the_kit_quickstart_runs(tmp_path, monkeypatch):
    readme = (ROOT / "packages/open-genealogy-kit/README.md").read_text(encoding="utf-8")
    commands = re.findall(r"^open-genealogy (.+)$", readme, re.M)
    section = readme.split("## Check an agent report", 1)[1].split("## License", 1)[0]
    sources, claims = re.findall(r"```json\n(.*?)\n```", section, re.S)
    (tmp_path / "sources.json").write_text(sources, encoding="utf-8")
    (tmp_path / "claims.json").write_text(claims, encoding="utf-8")
    assert len(commands) > 2
    (tmp_path / "family.ged").write_text("0 HEAD\n0 @I1@ INDI\n1 NAME Ann /Example/\n1 DEAT Y\n0 TRLR\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    assert [command for command in commands if cli.main(command.split()) != 0] == []
    (check,) = [command for command in commands if command.startswith("claim-check ")]
    assert cli.main([*check.split(), "--strict"]) == 3
    (tmp_path / "claims.json").write_text(json.dumps(json.loads(claims)[:1]), encoding="utf-8")
    assert cli.main([*check.split(), "--strict"]) == 0


def test_places_skill_example_exports_its_unlocated_record(tmp_path, monkeypatch):
    text = (ROOT / "skills/export-places-bundle/SKILL.md").read_text(encoding="utf-8")
    ledger = re.search(r"```json\n(.*?)\n```", text, re.S)[1]
    command = re.search(r"^open-genealogy (export-places-bundle .+)$", text, re.M)[1]
    monkeypatch.chdir(tmp_path)
    (tmp_path / "ledger.json").write_text(ledger, encoding="utf-8")
    assert cli.main(command.split()) == 0
    bundle = tmp_path / "places-bundle"
    (feature,) = json.loads((bundle / "places.geojson").read_bytes())["features"]
    assert feature["geometry"] is None and feature["properties"]["geometry_origin"] is None
    original = json.loads(ledger)["records"][0]
    assert feature["properties"]["record_id"] == original["record_id"]
    assert json.loads((bundle / "records.json").read_bytes()) == {original["record_id"]: original["record"]}
    assert json.loads((bundle / "redaction_report.json").read_bytes())["held_back_count"] == 0


def test_documents_give_the_real_numbers():
    listing = GenealogyMCPServer().handle_request({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    tools = [tool["name"] for tool in listing["result"]["tools"]]
    contract = (ROOT / "docs/INTERFACE-CONTRACT.md").read_text(encoding="utf-8")
    assert f"{len(tools)} offline read-only tools" in contract
    assert sorted(re.findall(r"^\d+\. `(\w+)` \(offline", contract, re.M)) == sorted(tools)
    # Check the released tool table and both of its counts separately from unreleased tools.
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    released = re.findall(r"^\| `(\w+)` \| Yes \|", readme, re.M)
    additions = re.findall(r"^\d+\. `(\w+)` \(offline, new since 0\.1\.1\)", contract, re.M)
    assert sorted(released + additions) == sorted(tools)
    assert f"({len(released)} Offline Read-Only + 1 Opt-In" in readme
    assert f"{len(released)} read-only tools" in (ROOT / "packages" / NAME / "README.md").read_text(encoding="utf-8")
