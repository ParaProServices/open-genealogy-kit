"""Comprehensive unit, security, HTTP-spec, and script tests for open-genealogy-mcp."""

from __future__ import annotations

import http.client
import io
import json
import sys
import threading
import urllib.error
import urllib.request
import zipfile
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from open_genealogy_mcp.server import (
    GenealogyMCPServer,
    build_tool_definitions,
    make_http_server,
    run_stdio,
)

REPO_ROOT = Path(__file__).resolve().parents[3]


def _fake_core() -> dict[str, Any]:
    class FakeTree:
        def __init__(self, text: str) -> None:
            self.text = text

        def to_dict(self) -> dict[str, Any]:
            return {
                "version": "5.5.1",
                "individuals": {
                    "@I1@": {"name": "Jane Doe", "surname": "Doe", "birth_year": 1880, "death_year": 1950, "redacted": False},
                    "@I2@": {
                        "name": "Living Person",
                        "surname": "Living",
                        "birth_year": 1995,
                        "death_year": None,
                        "redacted": True,
                    },
                },
                "families": {"@F1@": {}},
                "sources": {"@S1@": {}},
                "warnings": [],
            }

    return {
        "gedcom": SimpleNamespace(
            parse_gedcom=lambda text: FakeTree(text),
            validate_gedcom=lambda tree: {"ok": True, "errors": [], "warnings": []},
            trace_lineage=lambda tree, **kw: {"root": kw["xref"], "direction": kw["direction"], "brick_walls": []},
            search_people=lambda tree, **kw: {"query": kw["query"], "reference_year": kw.get("reference_year"), "matches": []},
            diff_trees=lambda a, b, **kw: {"matched": [], "conflicts": [], "reference_year": kw.get("reference_year")},
            parse_genealogy_date=lambda raw: {"raw": raw, "year": 1850, "qualifier": "exact"},
        ),
        "gedcom_writer": SimpleNamespace(export_gedcom_text=lambda tree, **kw: {"gedcom": tree.text, "warnings": []}),
        "privacy": SimpleNamespace(redact_tree=lambda tree, reference_year=None: tree.to_dict()),
        "gps": SimpleNamespace(evaluate_gps=lambda **kw: {"subject": kw["subject"], "gps_ready": True, "score_pct": 100}),
        "dna": SimpleNamespace(
            analyze_shared_cm=lambda **kw: {"shared_cm": kw["shared_cm"], "candidates": [{"label": "1C"}]},
            check_xdna_inheritance=lambda path: {"possible": True, "path": path},
        ),
        "citations": SimpleNamespace(
            format_citation=lambda source_type, fields: {"source_type": source_type, "footnote": "1900 U.S. census"}
        ),
        "land_records": SimpleNamespace(build_land_search_links=lambda **kw: {"query": kw, "urls": []}),
        "archives": SimpleNamespace(
            list_open_archives=lambda **kw: {"archives": [{"id": "nara_catalog"}]},
            build_archive_search_urls=lambda **kw: {"surname": kw["surname"], "urls": ["https://catalog.archives.gov"]},
            query_open_archive=lambda **kw: {"content_trust": "untrusted_external_web_content", "results": []},
        ),
        "ahnentafel": SimpleNamespace(
            build_ahnentafel_tracker=lambda tree, **kw: {
                "root_xref": kw["root_xref"],
                "redact_living": kw["redact_living"],
                "known_slot_count": 1,
                "slots": [{"ahnentafel": 1, "xref": kw["root_xref"]}],
            },
            render_ahnentafel_markdown=lambda tracker: f"# Ahnentafel {tracker['root_xref']}",
        ),
        "atlas": SimpleNamespace(
            build_atlas_payload=lambda tree, **kw: {
                "root_xref": kw.get("root_xref") or "@I1@",
                "summary": {"total_individuals": 2, "redacted_living": 1},
            },
            render_atlas_html=lambda payload: "<!DOCTYPE html><html><body>Atlas</body></html>",
        ),
        "epistemic": SimpleNamespace(
            grade_epistemic_claim=lambda claim: {
                "claim_id": claim.get("claim_id", "c1"),
                "valid": True,
                "effective_status": "documented",
            },
            evaluate_blind_verification=lambda claim, vp: {
                "claim_id": claim.get("claim_id", "c1"),
                "accepted": True,
                "effective_status": "verified",
            },
            evaluate_disambiguation=lambda entry: {"valid": True, "recommended_ruling": entry.get("ruling", "distinct")},
            summarize_negative_coverage=lambda entries: {
                "total_entries": len(entries),
                "negative_search_count": 1,
                "exhausted_pct": 100.0,
            },
        ),
        "vault_validator": SimpleNamespace(
            validate_markdown_vault=lambda vpath, **kw: {
                "valid": True,
                "vault_dir": str(vpath),
                "notes_checked": 1,
                "error_count": 0,
            },
        ),
    }


def test_offline_tool_count_and_annotations() -> None:
    offline = build_tool_definitions(allow_online=False)
    online = build_tool_definitions(allow_online=True)
    assert len(offline) == 19
    assert len(online) == 20
    assert all(t["annotations"]["readOnlyHint"] is True for t in offline)
    assert all(t["annotations"]["openWorldHint"] is False for t in offline)
    assert online[-1]["name"] == "archives_query_public"
    assert online[-1]["annotations"]["openWorldHint"] is True


def test_initialize_protocol_negotiation_and_resources() -> None:
    srv = GenealogyMCPServer(allow_online=False, core_loader=_fake_core)

    # 2025-03-26 omits structuredContent
    init_326 = srv.handle_request(
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-03-26"}}
    )
    assert init_326 is not None
    assert init_326["result"]["protocolVersion"] == "2025-03-26"
    call_326 = srv.handle_request(
        {
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {"name": "genealogy_parse_date", "arguments": {"raw_date": "1850"}},
        }
    )
    assert "structuredContent" not in call_326["result"]

    # 2025-06-18 includes structuredContent
    init_618 = srv.handle_request(
        {"jsonrpc": "2.0", "id": 3, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}}
    )
    assert init_618["result"]["protocolVersion"] == "2025-06-18"
    call_618 = srv.handle_request(
        {
            "jsonrpc": "2.0",
            "id": 4,
            "method": "tools/call",
            "params": {"name": "genealogy_parse_date", "arguments": {"raw_date": "1850"}},
        }
    )
    assert call_618["result"]["structuredContent"]["year"] == 1850

    # Any request without "id" is a notification and returns None
    assert srv.handle_request({"jsonrpc": "2.0", "method": "notifications/initialized"}) is None
    assert srv.handle_request({"jsonrpc": "2.0", "method": "ping"}) is None

    # JSON-RPC batch support
    batch = srv.handle_request(
        [
            {"jsonrpc": "2.0", "id": 10, "method": "ping"},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
        ]
    )
    assert batch == [{"jsonrpc": "2.0", "id": 10, "result": {}}]

    # Bundled skill resources
    res_list = srv.handle_request({"jsonrpc": "2.0", "id": 5, "method": "resources/list"})
    uris = [r["uri"] for r in res_list["result"]["resources"]]
    assert sorted(uris) == sorted(f"skill://{p.parent.name}/SKILL.md" for p in REPO_ROOT.glob("skills/*/SKILL.md"))
    assert "skill://genealogy-research-suite/SKILL.md" in uris
    places = "skill://export-places-bundle/SKILL.md"
    assert places in uris
    resource = srv.handle_request({"jsonrpc": "2.0", "id": 51, "method": "resources/read", "params": {"uri": places}})
    assert resource["result"]["contents"][0]["text"] == (REPO_ROOT / "skills/export-places-bundle/SKILL.md").read_text(
        encoding="utf-8"
    )

    res_read = srv.handle_request(
        {"jsonrpc": "2.0", "id": 6, "method": "resources/read", "params": {"uri": "skill://genealogy-research-suite/SKILL.md"}}
    )
    assert "Genealogical Proof Standard" in res_read["result"]["contents"][0]["text"]

    # Path traversal in skill URI rejected
    bad_uri = srv.handle_request(
        {"jsonrpc": "2.0", "id": 7, "method": "resources/read", "params": {"uri": "skill://../plugin.json/SKILL.md"}}
    )
    assert bad_uri["error"]["code"] == -32002


def test_validation_and_error_codes() -> None:
    srv = GenealogyMCPServer(allow_online=False, core_loader=_fake_core)

    # Non-dict params / arguments -> -32602 (never crashes)
    r1 = srv.handle_request({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": []})
    assert r1["error"]["code"] == -32602
    r2 = srv.handle_request({"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "ping", "arguments": []}})
    assert r2["error"]["code"] == -32602

    # Unknown tool -> -32602
    r3 = srv.handle_request(
        {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "nonexistent_tool", "arguments": {}}}
    )
    assert r3["error"]["code"] == -32602

    # Missing required tool arg -> -32602 (NOT -32601)
    r4 = srv.handle_request(
        {
            "jsonrpc": "2.0",
            "id": 4,
            "method": "tools/call",
            "params": {"name": "gedcom_trace_lineage", "arguments": {"gedcom_text": "0 HEAD\n0 TRLR\n"}},
        }
    )
    assert r4["error"]["code"] == -32602

    # Out-of-range / non-finite / wrong-type args -> -32602
    r5 = srv.handle_request(
        {
            "jsonrpc": "2.0",
            "id": 5,
            "method": "tools/call",
            "params": {"name": "dna_shared_cm_relationships", "arguments": {"shared_cm": float("nan")}},
        }
    )
    assert r5["error"]["code"] == -32602
    r6 = srv.handle_request(
        {
            "jsonrpc": "2.0",
            "id": 6,
            "method": "tools/call",
            "params": {
                "name": "gedcom_parse_summary",
                "arguments": {"gedcom_text": "0 HEAD\n0 TRLR\n", "redact_living": "false"},
            },
        }
    )
    assert r6["error"]["code"] == -32602
    r7 = srv.handle_request(
        {
            "jsonrpc": "2.0",
            "id": 7,
            "method": "tools/call",
            "params": {"name": "gedcom_parse_summary", "arguments": {"gedcom_text": "0 HEAD\n0 TRLR\n", "unknown_arg": 1}},
        }
    )
    assert r7["error"]["code"] == -32602

    # Online tool blocked when offline
    r8 = srv.handle_request(
        {
            "jsonrpc": "2.0",
            "id": 8,
            "method": "tools/call",
            "params": {"name": "archives_query_public", "arguments": {"archive_id": "nara", "query": {"q": "smith"}}},
        }
    )
    assert r8["result"]["isError"] is True
    assert "disabled" in r8["result"]["content"][0]["text"]


def test_gedcom_path_security_guards(tmp_path: Path) -> None:
    good_ged = tmp_path / "family.ged"
    good_ged.write_text("0 HEAD\n1 GEDC\n2 VERS 5.5.1\n0 TRLR\n", encoding="utf-8")

    bad_ext = tmp_path / "secret.env"
    bad_ext.write_text("0 HEAD\nSECRET=1\n", encoding="utf-8")

    fake_ged = tmp_path / "not_really.ged"
    fake_ged.write_text("API_KEY=supersecret\n", encoding="utf-8")

    outside_dir = tmp_path / "allowed"
    outside_dir.mkdir()

    # Valid .ged inside allowed_dir succeeds
    srv_ok = GenealogyMCPServer(allow_online=False, allowed_dirs=(tmp_path,), core_loader=_fake_core)
    res_ok = srv_ok.handle_request(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": "gedcom_parse_summary", "arguments": {"gedcom_path": str(good_ged)}},
        }
    )
    assert res_ok["result"]["isError"] is False
    parsed = json.loads(res_ok["result"]["content"][0]["text"])
    assert parsed["top_surnames"] == [{"surname": "Doe", "count": 1}]
    assert len(parsed["sample_overview"]) == 2

    # Non-.ged extension rejected
    res_ext = srv_ok.handle_request(
        {
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {"name": "gedcom_parse_summary", "arguments": {"gedcom_path": str(bad_ext)}},
        }
    )
    assert res_ext["result"]["isError"] is True

    # .ged without 0 HEAD header rejected
    res_hdr = srv_ok.handle_request(
        {
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {"name": "gedcom_parse_summary", "arguments": {"gedcom_path": str(fake_ged)}},
        }
    )
    assert res_hdr["result"]["isError"] is True

    # Outside --allowed-dir rejected
    srv_restricted = GenealogyMCPServer(allow_online=False, allowed_dirs=(outside_dir,), core_loader=_fake_core)
    res_out = srv_restricted.handle_request(
        {
            "jsonrpc": "2.0",
            "id": 4,
            "method": "tools/call",
            "params": {"name": "gedcom_parse_summary", "arguments": {"gedcom_path": str(good_ged)}},
        }
    )
    assert res_out["result"]["isError"] is True

    # HTTP mode unconditionally disables gedcom_path
    srv_http = GenealogyMCPServer(allow_online=False, allow_file_paths=False, core_loader=_fake_core)
    res_http = srv_http.handle_request(
        {
            "jsonrpc": "2.0",
            "id": 5,
            "method": "tools/call",
            "params": {"name": "gedcom_parse_summary", "arguments": {"gedcom_path": str(good_ged)}},
        }
    )
    assert res_http["error"]["code"] == -32602


def test_all_tools_dispatch(tmp_path: Path) -> None:
    ged = tmp_path / "sample.ged"
    ged.write_text("0 HEAD\n0 TRLR\n", encoding="utf-8")
    vault = tmp_path / "vault"
    vault.mkdir()
    srv = GenealogyMCPServer(allow_online=True, core_loader=_fake_core)

    cases = [
        ("gedcom_parse_summary", {"gedcom_path": str(ged)}),
        ("gedcom_validate", {"gedcom_text": "0 HEAD\n0 TRLR\n"}),
        ("gedcom_trace_lineage", {"gedcom_text": "0 HEAD\n0 TRLR\n", "xref": "@I1@"}),
        ("gedcom_ahnentafel", {"gedcom_text": "0 HEAD\n0 TRLR\n", "xref": "@I1@", "format": "json"}),
        ("gedcom_ahnentafel", {"gedcom_text": "0 HEAD\n0 TRLR\n", "xref": "@I1@", "format": "markdown"}),
        ("gedcom_export_atlas", {"gedcom_text": "0 HEAD\n0 TRLR\n", "root_xref": "@I1@"}),
        ("gedcom_export_atlas", {"gedcom_text": "0 HEAD\n0 TRLR\n", "include_html": False}),
        ("gedcom_export_gedcom", {"gedcom_text": "0 HEAD\n0 TRLR\n"}),
        ("gedcom_search_people", {"gedcom_text": "0 HEAD\n0 TRLR\n", "query": "Doe", "reference_year": 2026}),
        (
            "gedcom_diff_trees",
            {"gedcom_text_a": "0 HEAD\n0 TRLR\n", "gedcom_text_b": "0 HEAD\n0 TRLR\n", "reference_year": 2026},
        ),
        ("genealogy_parse_date", {"raw_date": "1850"}),
        ("gps_evaluate_evidence", {"subject": "John Doe", "assertions": []}),
        ("dna_shared_cm_relationships", {"shared_cm": 850}),
        ("dna_check_xdna_path", {"path": ["F", "M", "F"]}),
        ("citation_format", {"source_type": "census", "fields": {"year": 1900}}),
        ("land_search_links", {"surname": "Doe", "state": "OK"}),
        ("archives_list_open", {"region": "US"}),
        ("archives_build_search_urls", {"surname": "Doe"}),
        (
            "epistemic_audit_claim",
            {
                "mode": "claim",
                "payload": {"claim_id": "c1", "status": "documented", "basis": "primary_record", "citations": ["1900 census"]},
            },
        ),
        (
            "epistemic_audit_claim",
            {
                "mode": "blind_verify",
                "payload": {
                    "claim": {
                        "claim_id": "c1",
                        "author_id": "agent_a",
                        "status": "verified",
                        "basis": "primary_record",
                        "citations": ["1900 census"],
                    },
                    "verifier_packet": {
                        "verifier_id": "agent_b",
                        "blind": True,
                        "verdict": "confirm",
                        "checked_citations": ["1900 census"],
                    },
                },
            },
        ),
        (
            "epistemic_audit_claim",
            {
                "mode": "disambiguate",
                "payload": {"candidate_a": {"birth_year": 1850}, "candidate_b": {"birth_year": 1870}, "ruling": "distinct"},
            },
        ),
        (
            "research_coverage_summary",
            {"entries": [{"archive_id": "nara", "collection": "1900", "query": "Doe", "status": "exhausted", "hits": 0}]},
        ),
        ("vault_validate_markdown", {"vault_path": str(vault)}),
        ("archives_query_public", {"archive_id": "nara", "query": {"q": "Doe"}, "timeout_s": 5}),
    ]
    for name, args in cases:
        resp = srv.handle_request(
            {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": args}}
        )
        assert resp is not None and resp["result"]["isError"] is False, f"{name} failed: {resp}"

    # Verify HTTP mode rejects gedcom_path & vault_path on local-path tools
    srv_http = GenealogyMCPServer(allow_online=False, allow_file_paths=False, core_loader=_fake_core)
    for name, payload in (
        ("gedcom_ahnentafel", {"gedcom_path": str(ged), "xref": "@I1@"}),
        ("gedcom_export_atlas", {"gedcom_path": str(ged)}),
        ("gedcom_export_gedcom", {"gedcom_path": str(ged)}),
        ("vault_validate_markdown", {"vault_path": str(vault)}),
    ):
        r = srv_http.handle_request(
            {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": name, "arguments": payload}}
        )
        assert r is not None and r["error"]["code"] == -32602

    # Non-existent vault_path returns clean tool error (isError=True) rather than unhandled FileNotFoundError
    missing_resp = srv.handle_request(
        {
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {"name": "vault_validate_markdown", "arguments": {"vault_path": str(tmp_path / "does_not_exist")}},
        }
    )
    assert missing_resp is not None and missing_resp["result"]["isError"] is True


def test_real_core_ahnentafel_and_export_atlas_in_memory() -> None:
    ged_text = (
        "0 HEAD\n1 GEDC\n2 VERS 5.5.1\n"
        "0 @I1@ INDI\n1 NAME Alice /Tester/\n1 SEX F\n1 BIRT\n2 DATE 1995\n1 FAMC @F1@\n"
        "0 @I2@ INDI\n1 NAME Bob /Tester/\n1 SEX M\n1 BIRT\n2 DATE 1880\n2 SOUR @S1@\n1 DEAT\n2 DATE 1950\n"
        "0 @F1@ FAM\n1 HUSB @I2@\n1 CHIL @I1@\n"
        "0 @S1@ SOUR\n1 TITL 1900 Census\n"
        "0 TRLR\n"
    )
    srv = GenealogyMCPServer(allow_online=False, allow_file_paths=False)
    r_ahn = srv.handle_request(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {
                "name": "gedcom_ahnentafel",
                "arguments": {"gedcom_text": ged_text, "xref": "@I1@", "reference_year": 2026},
            },
        }
    )
    assert r_ahn is not None and r_ahn["result"]["isError"] is False
    ahn_data = json.loads(r_ahn["result"]["content"][0]["text"])
    assert ahn_data["known_slot_count"] == 2
    assert ahn_data["slots"][0]["redacted"] is True
    assert ahn_data["slots"][1]["source_count"] == 1
    assert ahn_data["slots"][1]["evidence_state"] == "source_backed"

    r_atlas = srv.handle_request(
        {
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {
                "name": "gedcom_export_atlas",
                "arguments": {"gedcom_text": ged_text, "root_xref": "@I1@", "reference_year": 2026},
            },
        }
    )
    assert r_atlas is not None and r_atlas["result"]["isError"] is False
    atlas_data = json.loads(r_atlas["result"]["content"][0]["text"])
    assert atlas_data["ok"] is True
    assert "<!DOCTYPE html>" in atlas_data["html"]
    assert "Alice Tester" not in atlas_data["html"]
    assert "Bob Tester" in atlas_data["html"]


def test_stdio_and_hardened_streamable_http(monkeypatch: pytest.MonkeyPatch) -> None:
    srv = GenealogyMCPServer(allow_online=False, core_loader=_fake_core)
    fake_in = io.StringIO('{"jsonrpc":"2.0","id":1,"method":"ping"}\n{"jsonrpc":"2.0","method":"notifications/initialized"}\n')
    fake_out = io.StringIO()
    monkeypatch.setattr("sys.stdin", fake_in)
    monkeypatch.setattr("sys.stdout", fake_out)
    run_stdio(srv)
    lines = [json.loads(line) for line in fake_out.getvalue().splitlines() if line.strip()]
    assert lines == [{"jsonrpc": "2.0", "id": 1, "result": {}}]

    httpd = make_http_server(srv, host="127.0.0.1", port=0)
    assert srv.allow_file_paths is False  # HTTP mode forces file paths off
    port = httpd.server_address[1]
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        # GET /health -> 200
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=5) as r:
            assert json.loads(r.read())["ok"] is True

        # GET /mcp and DELETE /mcp -> 405 with Allow: POST
        for method in ("GET", "DELETE"):
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            conn.request(method, "/mcp")
            resp = conn.getresponse()
            assert resp.status == 405
            assert resp.getheader("Allow") == "POST"
            conn.close()

        # POST /mcp with wrong Content-Type -> 415
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        conn.request("POST", "/mcp", body=b"{}", headers={"Content-Type": "text/plain"})
        assert conn.getresponse().status == 415
        conn.close()

        # POST /mcp with untrusted Origin -> 403
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        conn.request("POST", "/mcp", body=b"{}", headers={"Content-Type": "application/json", "Origin": "https://evil.example"})
        assert conn.getresponse().status == 403
        conn.close()

        # POST /mcp with untrusted Host -> 403
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        conn.request("POST", "/mcp", body=b"{}", headers={"Host": "evil.example:8765", "Content-Type": "application/json"})
        assert conn.getresponse().status == 403
        conn.close()

        # POST /mcp valid tools/list -> 200
        req = urllib.request.Request(
            f"http://127.0.0.1:{port}/mcp",
            data=json.dumps({"jsonrpc": "2.0", "id": 9, "method": "tools/list"}).encode("utf-8"),
            headers={"Content-Type": "application/json", "Accept": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=5) as r:
            body = json.loads(r.read())
            assert body["id"] == 9
            assert len(body["result"]["tools"]) == 19
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_scripts_build_mcpb_and_install_client(tmp_path: Path) -> None:
    sys.path.insert(0, str(REPO_ROOT / "scripts"))
    try:
        import build_mcpb
        import install_client
        import validate_plugin

        assert validate_plugin.validate() == []

        out_mcpb = tmp_path / "test.mcpb"
        built = build_mcpb.build_mcpb(out_mcpb)
        with zipfile.ZipFile(built, "r") as zf:
            manifest = json.loads(zf.read("manifest.json"))
            assert manifest["manifest_version"] == "0.3"
            assert manifest["icon"] == "icon.png"
            assert "icon.png" in zf.namelist()

        # install_client atomic merge + backup + UTF-8 BOM handling
        cfg = tmp_path / "mcp.json"
        cfg.write_text("\ufeff" + json.dumps({"mcpServers": {"other": {"command": "echo"}}}), encoding="utf-8")
        res = install_client._merge_mcp_json(cfg, install_client.MCP_ENTRY, dry_run=False)
        assert Path(res["backup"]).is_file()
        merged = json.loads(cfg.read_text(encoding="utf-8"))
        assert "other" in merged["mcpServers"]
        assert merged["mcpServers"]["open-genealogy-mcp"] == install_client.MCP_ENTRY

        # Reject non-dict JSON cleanly
        bad_cfg = tmp_path / "bad.json"
        bad_cfg.write_text("[]", encoding="utf-8")
        with pytest.raises(ValueError):
            install_client._merge_mcp_json(bad_cfg, install_client.MCP_ENTRY, dry_run=False)
    finally:
        sys.path.remove(str(REPO_ROOT / "scripts"))
