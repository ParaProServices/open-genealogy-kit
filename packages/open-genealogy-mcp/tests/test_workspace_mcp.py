"""Only an operator's explicit stdio workspace enables redacted, read-only access."""

import io
import json
import sqlite3
import sys
from contextlib import closing

import pytest

from open_genealogy.ingest import import_gedcom
from open_genealogy.workspace import init_workspace, verify_audit_chain, workspace_summary
from open_genealogy_mcp import server


@pytest.fixture
def workspace(tmp_path):
    db = tmp_path.resolve() / "PrivateWorkspace.sqlite"
    init_workspace(db)
    source = db.parent / "HiddenFilename.ged"
    source.write_text(
        "0 HEAD\n1 GEDC\n2 VERS 7.0\n0 @SecretXref@ INDI\n1 NAME Private /Livingone/\n"
        "1 BIRT\n2 DATE 15 MAY 2001\n1 NOTE SyntheticSecret\n1 _UID HiddenId\n0 TRLR\n",
        encoding="utf-8",
    )
    import_gedcom(db, source, reviewer="HiddenReviewer")
    return db


def rpc(method, **params):
    return {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}


def names(srv):
    return {t["name"] for t in srv.handle_request(rpc("tools/list"))["result"]["tools"]}


def test_summary_needs_explicit_workspace_and_offers_no_mutations(workspace):
    default = server.GenealogyMCPServer()
    enabled = server.GenealogyMCPServer(workspace_path=workspace)
    reads = {"workspace_summary", "workspace_list_proposals", "workspace_questions_report"}
    assert names(enabled) - names(default) == reads
    assert {n for n in names(enabled) if n.startswith("workspace_")} == reads
    assert "workspace_summary" not in names(server.GenealogyMCPServer(allow_online=True))
    with pytest.raises(server.UnknownToolError):
        default.dispatch_tool("workspace_summary", {})
    for name in ("workspace_import", "workspace_undo_import", "workspace_approve", "workspace_propose_edit"):
        with pytest.raises(server.UnknownToolError):
            enabled.dispatch_tool(name, {})


def test_stdio_main_schema_and_counts_never_disclose_people_or_paths(workspace, monkeypatch):
    messages = [
        rpc("initialize", protocolVersion="2025-11-25"),
        rpc("tools/list"),
        rpc("tools/call", name="workspace_summary", arguments={}),
    ]
    data = "\n".join(map(json.dumps, messages)) + "\n"
    stdout = io.TextIOWrapper(io.BytesIO())
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(data.encode())))
    monkeypatch.setattr(sys, "stdout", stdout)
    before = workspace.read_bytes()
    assert server.main(["--workspace", str(workspace), "--allowed-dir", str(workspace.parent)]) == 0
    _, tools, result = map(json.loads, stdout.buffer.getvalue().decode().splitlines())
    tool = next(t for t in tools["result"]["tools"] if t["name"] == "workspace_summary")
    assert tool["annotations"]["readOnlyHint"] is True
    assert tool["annotations"]["openWorldHint"] is False
    assert tool["annotations"]["destructiveHint"] is False
    assert tool["inputSchema"] == {"type": "object", "properties": {}, "additionalProperties": False}
    payload = result["result"]
    assert not payload["isError"]
    assert payload["structuredContent"] == json.loads(payload["content"][0]["text"]) == workspace_summary(workspace)
    assert payload["structuredContent"]["counts"]["redacted_living"] == 1
    for private in (
        "PrivateWorkspace",
        "Hidden",
        "Livingone",
        "Secret",
        "15 MAY 2001",
        "raw_node_json",
        "canonical_json",
    ):
        assert private not in json.dumps([tool, payload])
    assert workspace.read_bytes() == before
    assert verify_audit_chain(workspace)["event_count"] == 1


def test_summary_sees_uncheckpointed_commits_and_never_uses_a_writable_connection(workspace, monkeypatch):
    srv = server.GenealogyMCPServer(workspace_path=workspace)
    # Hold another connection open so that the latest import can still be in the WAL.
    with closing(sqlite3.connect(workspace)) as other:
        other.execute("BEGIN")
        other.execute("SELECT * FROM import_batches").fetchall()
        import_gedcom(workspace, workspace.parent / "HiddenFilename.ged")
        original = sqlite3.connect
        connections = []

        def check_mode(database, **kwargs):
            connections.append(database)
            assert kwargs["uri"] is True and database.endswith("?mode=ro")
            return original(database, **kwargs)

        monkeypatch.setattr(sqlite3, "connect", check_mode)
        assert srv.dispatch_tool("workspace_summary", {})["counts"]["import_batches"] == 2
        assert len(connections) == 1


@pytest.mark.parametrize(
    "arguments",
    [
        {"db_path": "somewhere.sqlite"},
        {"workspace_path": "elsewhere.db"},
        {"redact_living": False},
        {"reference_year": 2199},
    ],
)
def test_client_cannot_change_the_database_or_the_privacy_policy(workspace, arguments):
    srv = server.GenealogyMCPServer(workspace_path=workspace)
    with pytest.raises(server.InvalidToolParamsError):
        srv.dispatch_tool("workspace_summary", arguments)


def test_http_suppresses_listing_and_dispatch_even_with_an_already_configured_server(workspace):
    disabled = server.GenealogyMCPServer(allow_file_paths=False, workspace_path=workspace)
    enabled = server.GenealogyMCPServer(workspace_path=workspace)
    with server.make_http_server(enabled, port=0):
        for srv in (disabled, enabled):
            assert "workspace_summary" not in names(srv)
            assert srv.handle_request(rpc("tools/call", name="workspace_summary"))["error"]["code"] == -32602
    with pytest.raises(SystemExit) as exc:
        server.main(["--workspace", str(workspace), "--http"])
    assert exc.value.code == 2


def test_allowed_dirs_missing_files_and_bad_database_do_not_leak_local_paths(workspace):
    outside = workspace.parent / "allowed"
    outside.mkdir()
    missing = workspace.parent / "PrivateMissing.db"
    invalid = workspace.parent / "PrivateInvalid.db"
    invalid.write_bytes(b"synthetic invalid database")
    for srv in (
        server.GenealogyMCPServer(workspace_path=workspace, allowed_dirs=(outside,)),
        server.GenealogyMCPServer(workspace_path=missing),
        server.GenealogyMCPServer(workspace_path=invalid),
    ):
        result = srv.handle_request(rpc("tools/call", name="workspace_summary"))["result"]
        assert result["isError"]
        assert "Private" not in json.dumps(result)
        assert str(workspace.parent) not in result["content"][0]["text"]
    assert not missing.exists()


def test_invalid_summary_metadata_cannot_be_used_as_a_free_text_channel(workspace):
    with closing(sqlite3.connect(workspace, isolation_level=None)) as db:
        db.execute("UPDATE workspace_meta SET value='SyntheticSecret' WHERE key='workspace_id'")
    srv = server.GenealogyMCPServer(workspace_path=workspace)
    response = srv.handle_request(rpc("tools/call", name="workspace_summary"))
    assert response["result"]["isError"]
    assert "SyntheticSecret" not in json.dumps(response)
