"""Only the local operator can enable staging. Decisions remain outside MCP."""

import io
import json
import sqlite3
import sys
from contextlib import closing

import pytest

from open_genealogy import workspace as ws
from open_genealogy.ingest import import_gedcom
from open_genealogy_mcp import server

READS = {"workspace_summary", "workspace_questions_report", "workspace_list_proposals"}
STAGE = "workspace_propose_edit"
FORBIDDEN = {
    "workspace_approve",
    "workspace_approve_proposal",
    "workspace_reject",
    "workspace_reject_proposal",
    "workspace_undo",
    "workspace_undo_event",
    "workspace_undo_import",
    "workspace_resolve_duplicate",
    "workspace_merge_entities",
    "workspace_record_evidence",
    "workspace_record_negative_search",
    "approve_proposal",
    "reject_proposal",
    "resolve_duplicate",
    "undo_event",
}
REQUEST = {
    "delta": {"operations": [{"op": "update_entity", "entity_id": "E000001", "changes": {"name": "PrivateNewName"}}]},
    "reasoning": "SecretReason from a fictional record.",
    "evidence_refs": ["R000002"],
}


@pytest.fixture
def db(tmp_path):
    path = tmp_path / "PrivateWorkspace.sqlite"
    ws.init_workspace(path)
    ged = tmp_path / "SecretFilename.ged"
    ged.write_text(
        "0 HEAD\n1 GEDC\n2 VERS 7.0\n0 @SecretXref@ INDI\n1 NAME Hidden /Livetest/\n"
        "1 BIRT\n2 DATE 2005\n1 NOTE PrivateNote\n0 TRLR\n",
        encoding="utf-8",
    )
    import_gedcom(path, ged, reviewer="PrivateReviewer")
    ws.record_negative_search(path, "E000001", archive_id="SecretArchive", collection="SecretBooks", query="Hidden")
    return path


def rpc(method, **params):
    return {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}


def tools(srv):
    return {t["name"]: t for t in srv.handle_request(rpc("tools/list"))["result"]["tools"]}


def assert_redacted(answer):
    for secret in (
        "PrivateWorkspace",
        "Secret",
        "Livetest",
        "Hidden",
        "PrivateNote",
        "PrivateNewName",
        "PrivateReviewer",
        "canonical_json",
        "raw_node_json",
    ):
        assert secret not in json.dumps(answer)


def test_no_writes_by_default_or_with_only_one_flag(db):
    for online in (False, True):
        plain = tools(server.GenealogyMCPServer(allow_online=online))
        assert len(plain) == 19 + int(online)
        assert not (set(plain) & (READS | {STAGE}))
        for path, enabled in ((None, False), (db, False), (None, True)):
            srv = server.GenealogyMCPServer(allow_online=online, workspace_path=path, enable_workspace_proposals=enabled)
            definitions = tools(srv)
            assert definitions.keys() - plain.keys() == (READS if path else set())
            assert all(t["annotations"]["readOnlyHint"] is True for t in definitions.values())
            with pytest.raises(server.UnknownToolError):
                srv.dispatch_tool(STAGE, REQUEST)
    assert ws.workspace_list_proposals(db)["proposals"] == []


def test_only_staging_ever_exposed_even_for_direct_dispatch(db):
    srv = server.GenealogyMCPServer(workspace_path=db, enable_workspace_proposals=True)
    definitions = tools(srv)
    assert {name for name, t in definitions.items() if not t["annotations"]["readOnlyHint"]} == {STAGE}
    assert definitions.keys().isdisjoint(FORBIDDEN)
    annotations = definitions[STAGE]["annotations"]
    for key in ("readOnlyHint", "destructiveHint", "openWorldHint", "idempotentHint"):
        assert annotations[key] is False
    schema = definitions[STAGE]["inputSchema"]
    assert set(schema["required"]) == {"delta", "reasoning", "evidence_refs"}
    assert schema["additionalProperties"] is False
    for name in FORBIDDEN:
        with pytest.raises(server.UnknownToolError):
            srv.dispatch_tool(name, {"reviewer": "Not permitted"})
    for name in READS:
        assert definitions[name]["annotations"]["openWorldHint"] is False
    assert ws.verify_audit_chain(db)["event_count"] == 2


def test_stdio_startup_stages_only_and_never_echoes_living_data(db, monkeypatch):
    requests = [
        rpc("initialize", protocolVersion="2025-11-25"),
        rpc("tools/list"),
        rpc("tools/call", name=STAGE, arguments=REQUEST),
        rpc("tools/call", name="workspace_list_proposals", arguments={"state": "pending_approval", "limit": 1}),
        rpc("tools/call", name="workspace_questions_report", arguments={"root_entity_id": "E000001", "format": "html"}),
        rpc("tools/call", name="workspace_approve", arguments={"proposal_id": "P000001"}),
    ]
    output = io.StringIO()
    monkeypatch.setattr(sys, "stdin", io.StringIO("".join(json.dumps(item) + "\n" for item in requests)))
    monkeypatch.setattr(sys, "stdout", output)
    assert server.main(["--workspace", str(db), "--allowed-dir", str(db.parent), "--enable-workspace-proposals"]) == 0
    _, listing, staged, queue, questions, denied = map(json.loads, output.getvalue().splitlines())
    assert STAGE in {t["name"] for t in listing["result"]["tools"]}
    assert denied["error"]["code"] == -32602
    for reply in (staged, queue, questions):
        assert not reply["result"]["isError"]
        assert reply["result"]["structuredContent"] == json.loads(reply["result"]["content"][0]["text"])
        assert_redacted(reply)
    saved = staged["result"]["structuredContent"]
    assert saved["proposal_id"] == "P000001" and saved["state"] == "pending_approval"
    diff = saved["dry_run_diff"]
    assert diff["living_redacted_preview"] and diff["modified"][0]["before"]["name"] == "[withheld]"
    assert queue["result"]["structuredContent"]["proposals"][0]["proposal_id"] == saved["proposal_id"]
    assert "<html" in questions["result"]["structuredContent"]["report"]
    with closing(sqlite3.connect(db)) as conn:
        assert json.loads(conn.execute("SELECT canonical_json FROM entities").fetchone()[0])["name"] == "Hidden Livetest"
        assert conn.execute("SELECT proposer_kind,state FROM proposals").fetchone() == ("agent", "pending_approval")
        actor, approved_by, payload = conn.execute(
            "SELECT actor_kind,approved_by,payload_json FROM audit_events ORDER BY seq DESC"
        ).fetchone()
        assert actor == "agent" and not approved_by
        assert json.loads(payload)["reasoning"] == REQUEST["reasoning"]
    assert ws.verify_audit_chain(db)["event_count"] == 3
    assert ws.diff_proposal(db, "P000001")["modified"][0]["after"]["name"] == "PrivateNewName"


def test_reads_use_only_read_only_connections_and_protect_reviewer_text(db, monkeypatch):
    staged = ws.propose_edit(db, **REQUEST)
    ws.reject_proposal(db, staged["proposal_id"], reviewer="PrivateReviewer", reasoning="SecretRefusal")
    connect = sqlite3.connect
    modes = []

    def read_only(path, **kwargs):
        assert kwargs["uri"] is True and path.endswith("?mode=ro")
        modes.append(path)
        return connect(path, **kwargs)

    monkeypatch.setattr(sqlite3, "connect", read_only)
    srv = server.GenealogyMCPServer(workspace_path=db, enable_workspace_proposals=True)
    for name in READS:
        answer = srv.dispatch_tool(name, {})
        assert_redacted(answer)
        assert answer["ok"] and answer["redact_living"]
        for arg in ({"redact_living": False}, {"output": "anything"}, {"workspace_path": "other.db"}):
            with pytest.raises(server.InvalidToolParamsError):
                srv.dispatch_tool(name, arg)
    assert len(modes) == 3
    with pytest.raises(server.InvalidToolParamsError):
        srv.dispatch_tool("workspace_questions_report", {"living_cutoff": 50})


@pytest.mark.parametrize(
    "override",
    [
        {"reasoning": ""},
        {"evidence_refs": []},
        {"evidence_refs": "R000002"},
        {"evidence_refs": ["C999999"]},
        {"reviewer": "PrivateReviewer"},
        {"proposer_kind": "human"},
        {"approved": True},
        {"workspace_path": "other.db"},
        {"delta": {"operations": [{"op": "resolve_duplicate", "ruling": "same_person"}]}},
        {"delta": {"operations": [{"op": "approve_proposal"}]}},
        {"delta": {"operations": [{"op": "update_entity", "entity_id": "E000001", "changes": {"deleted": True}}]}},
        {"expected_revision": "0" * 16},
    ],
)
def test_invalid_or_stale_requests_never_stage(db, override):
    srv = server.GenealogyMCPServer(workspace_path=db, enable_workspace_proposals=True)
    srv.handle_request(rpc("initialize", protocolVersion="2025-11-25"))
    before = ws.workspace_summary(db)
    response = srv.handle_request(rpc("tools/call", name=STAGE, arguments={**REQUEST, **override}))
    assert response["result"]["isError"]
    assert_redacted(response)
    assert ws.workspace_summary(db) == before


def test_allowed_directory_checked_on_every_tool(db, tmp_path):
    other = tmp_path / "other"
    other.mkdir()
    srv = server.GenealogyMCPServer(workspace_path=db, enable_workspace_proposals=True, allowed_dirs=(other,))
    for name in READS | {STAGE}:
        answer = srv.handle_request(rpc("tools/call", name=name, arguments=REQUEST if name == STAGE else {}))
        assert answer["result"]["isError"]
        assert_redacted(answer)
    assert ws.workspace_list_proposals(db)["proposals"] == []


def test_http_disables_both_registration_and_calls_even_after_construction(db):
    stdio = server.GenealogyMCPServer(workspace_path=db, enable_workspace_proposals=True)
    disabled = server.GenealogyMCPServer(workspace_path=db, enable_workspace_proposals=True, allow_file_paths=False)
    with server.make_http_server(stdio, port=0):
        for srv in (stdio, disabled):
            assert tools(srv).keys().isdisjoint(READS | {STAGE})
            for name in READS | {STAGE}:
                with pytest.raises(server.UnknownToolError):
                    srv.dispatch_tool(name, REQUEST)
    for args in ([], ["--http"], ["--http", "--workspace", str(db)], ["--workspace", " "]):
        with pytest.raises(SystemExit) as exc:
            server.main([*args, "--enable-workspace-proposals"])
        assert exc.value.code == 2


def test_optional_null_arguments_are_accepted(db):
    srv = server.GenealogyMCPServer(workspace_path=db, enable_workspace_proposals=True)
    report = srv.dispatch_tool("workspace_questions_report", {"root_entity_id": None, "format": "markdown"})
    assert report["ok"] and report["redact_living"]
    staged = srv.dispatch_tool("workspace_propose_edit", {**REQUEST, "expected_revision": None})
    assert staged["ok"] and staged["proposal_id"] == "P000001"
