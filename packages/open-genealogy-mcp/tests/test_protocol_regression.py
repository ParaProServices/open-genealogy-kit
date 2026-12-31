"""MCP regression checks using synthetic historical records and loopback only."""

import http.client
import io
import json
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import Mock

import pytest

from open_genealogy import citations
from open_genealogy_mcp import server

GED = "0 HEAD\n1 GEDC\n2 VERS 5.5.1\n0 @I1@ INDI\n1 NAME Écho /Fiction/\n1 BIRT\n2 DATE 1840\n1 DEAT\n2 DATE 1900\n0 TRLR\n"
STRUCTURED = "2025-06-18"  # the first version with structuredContent
DATE_CALL = {"name": "genealogy_parse_date", "arguments": {"raw_date": "1840"}}
INITIALIZED = {"jsonrpc": "2.0", "method": "notifications/initialized"}


def rpc(method, params=None, req_id=1):
    return {"jsonrpc": "2.0", "method": method, "params": params or {}, "id": req_id}


def test_offline_schema_defaults_and_real_core(tmp_path):
    srv = server.GenealogyMCPServer()
    srv.handle_request(rpc("initialize", {"protocolVersion": STRUCTURED}))
    definitions = srv.handle_request(rpc("tools/list"))["result"]["tools"]
    tree = {"gedcom_text": GED, "reference_year": 2025}
    cases = {
        "gedcom_parse_summary": (tree, "top_surnames", [{"surname": "Fiction", "count": 1}]),
        "gedcom_validate": (tree, "ok", True),
        "gedcom_trace_lineage": (dict(tree, xref="@I1@"), "direction", "ancestors"),
        "gedcom_ahnentafel": (dict(tree, xref="@I1@"), "known_slot_count", 1),
        "gedcom_export_atlas": (dict(tree, root_xref="@I1@"), "root_xref", "@I1@"),
        "gedcom_export_gedcom": (tree, "version", "7.0"),
        "gedcom_search_people": (dict(tree, query="Fiction"), "total_matches", 1),
        "gedcom_diff_trees": ({"gedcom_text_a": GED, "gedcom_text_b": GED}, "conflicts", []),
        "genealogy_parse_date": (DATE_CALL["arguments"], "start_year", 1840),
        "gps_evaluate_evidence": ({"subject": "Fiction", "assertions": []}, "gps_ready", False),
        "dna_shared_cm_relationships": ({"shared_cm": 200, "segments": 4}, "avg_segment_cm", 50),
        "dna_check_xdna_path": ({"path": ["F", "M"]}, "possible", True),
        "citation_format": ({"source_type": "census", "fields": {}}, "source_type", "census"),
        "land_search_links": ({"surname": "Fiction", "state": "OK", "county": "Example"}, "county_deeds", []),
        "archives_list_open": (
            {"region": "US"},
            "filters",
            {"region": "US", "category": None, "api_only": False},
        ),
        "archives_build_search_urls": (
            {"surname": "Fiction", "birth_year": 1840},
            "query",
            {"surname": "Fiction", "birth_year": 1840, "given_name": "", "location": "", "region": None},
        ),
        "epistemic_audit_claim": ({"mode": "claim", "payload": {"claim_id": "test"}}, "claim_id", "test"),
        "research_coverage_summary": ({"entries": []}, "total_entries", 0),
        "vault_validate_markdown": (
            {"vault_path": str(tmp_path), "reference_year": 2025},
            "notes_checked",
            0,
        ),
    }
    assert {d["name"] for d in definitions} == cases.keys()
    for definition in definitions:
        name = definition["name"]
        args, key, expected = cases[name]
        schema = definition["inputSchema"]
        props = schema["properties"]
        assert set(schema.get("required", [])) <= args.keys() <= props.keys()
        defaults = {k: v["default"] for k, v in props.items() if "default" in v}
        if name == "citation_format":
            assert set(props["source_type"]["enum"]) == set(citations.SUPPORTED_SOURCE_TYPES)
        for values in (args, defaults | args):
            response = srv.handle_request(rpc("tools/call", {"name": name, "arguments": values}))
            result = response["result"]
            assert result["isError"] is False, (name, result)
            data = json.loads(result["content"][0]["text"])
            assert result["structuredContent"] == data, name
            assert data[key] == expected, name


def test_dna_tool_states_likelihood_caveat_and_shared_cm_v4_date():
    srv = server.GenealogyMCPServer()
    srv.handle_request(rpc("initialize", {"protocolVersion": STRUCTURED}))
    response = srv.handle_request(rpc("tools/call", {"name": "dna_shared_cm_relationships", "arguments": {"shared_cm": 850}}))
    result = response["result"]
    assert result["isError"] is False, result
    data = json.loads(result["content"][0]["text"])
    assert data["dataset_date"] == "March 2020"
    assert "March 2020" in data["dataset"]
    assert "not a posterior probability" in data["interpretation"]
    assert "55,418" in data["sample_size_caveat"]
    assert "likelihood_buckets" in data
    assert "probability_buckets" not in data
    for candidate in data["candidates"]:
        assert "relative_likelihood_pct" in candidate
        assert "probability_pct" not in candidate


def test_injected_modules_are_loaded_once_and_only_for_valid_calls():
    tree = {"version": "7.0", "individuals": {"@I1@": {"name": "Fixture /One/"}}}
    loader = Mock(return_value={"gedcom": Mock(parse_gedcom=Mock(return_value=tree))})
    srv = server.GenealogyMCPServer(core_loader=loader)
    srv.handle_request(rpc("tools/list"))
    loader.assert_not_called()
    for _ in range(2):
        result = srv.dispatch_tool("gedcom_parse_summary", {"gedcom_text": GED, "redact_living": False})
        assert result["counts"]["individuals"] == 1
        assert result["sample_overview"][0]["name"] == "Fixture /One/"
    loader.assert_called_once_with()


@pytest.mark.parametrize("online", [False, True])
def test_land_search_links_use_the_offline_core_and_feed_citation_format(online, monkeypatch):
    from open_genealogy import build_land_search_links

    monkeypatch.setattr("socket.getaddrinfo", Mock(side_effect=AssertionError("reached DNS")))
    monkeypatch.setattr("socket.socket", Mock(side_effect=AssertionError("opened a socket")))
    srv = server.GenealogyMCPServer(allow_online=online, allow_file_paths=False)
    srv.handle_request(rpc("initialize", {"protocolVersion": STRUCTURED}))
    tools = srv.handle_request(rpc("tools/list"))["result"]["tools"]
    tool = next(item for item in tools if item["name"] == "land_search_links")
    assert tool["annotations"]["readOnlyHint"] and not tool["annotations"]["openWorldHint"]
    assert tool["inputSchema"]["additionalProperties"] is False
    args = {
        "surname": "Fiction",
        "given_name": "Test",
        "state": "OK",
        "county": "Pottawatomie",
        "township": "10N",
        "range": "3E",
        "section": 7,
        "meridian": "17",
        "date_from": "1890",
        "date_to": "1907-12-31",
        "nation": "Choctaw",
        "dawes_roll": "00000",
    }
    assert set(args) == tool["inputSchema"]["properties"].keys()
    response = srv.handle_request(rpc("tools/call", {"name": tool["name"], "arguments": dict(args, section=7.0)}))
    result = response["result"]["structuredContent"]
    assert result == build_land_search_links(**args)
    assert result["county_deeds"][0]["archive_id"] == "us_ok_pottawatomie_deeds"
    stub = result["citation_stub"]
    stub["fields"].update(
        grantor_or_patentee="Test Fiction",
        document_type="Patent",
        county_state="Example County, OK",
        accession_number="TEST-17",
        issue_date="1901",
        repository="Example Archive",
        legal_land_description="T10N R3E Sec 7",
        authority="Test Act",
        land_office="Example",
    )
    cited = srv.handle_request(rpc("tools/call", {"name": "citation_format", "arguments": stub}))
    citation = cited["result"]["structuredContent"]
    assert not citation["unused_fields"] and not citation["missing_fields"]
    assert "accession no. TEST-17" in citation["footnote"]


def test_land_audit_uses_redaction_and_pagination():
    srv = server.GenealogyMCPServer()
    text = GED.replace(
        "0 TRLR",
        (
            "1 PROP PLSS: Sec 7 T10N R3E\n1 RESI\n2 NOTE Metes and bounds: along the brook\n"
            "0 @I2@ INDI\n1 NAME Living /Example/\n1 PROP PLSS: Secret parcel\n0 TRLR"
        ),
    )
    for offset, system in enumerate(("PLSS", "metes_and_bounds")):
        reply = srv.dispatch_tool("gedcom_validate", {"gedcom_text": text, "offset": offset, "limit": 1})
        (event,) = reply["land_events"]
        assert event["legal_land_description"]["system"] == system
        assert reply["land_events_not_shown"] == 1
        assert "Secret parcel" not in json.dumps(reply)


def test_an_older_kit_can_still_run_the_existing_tools(monkeypatch):
    import open_genealogy

    monkeypatch.delattr(open_genealogy, "land_records")
    srv = server.GenealogyMCPServer()
    assert srv.dispatch_tool("genealogy_parse_date", {"raw_date": "1901"})["valid"]
    with pytest.raises(ValueError, match="open-genealogy-kit"):
        srv.dispatch_tool("land_search_links", {"surname": "Fiction"})


def test_schema_required_fields():
    loader = Mock(side_effect=AssertionError)
    srv = server.GenealogyMCPServer(allow_online=True, core_loader=loader)
    for definition in server.build_tool_definitions(allow_online=True):
        required = definition["inputSchema"].get("required", [])
        for omitted in required:
            args = {key: "example" for key in required if key != omitted}
            with pytest.raises(server.InvalidToolParamsError, match=omitted):
                srv.dispatch_tool(definition["name"], args)
    loader.assert_not_called()


@pytest.mark.parametrize(
    ("name", "args"),
    [
        ("gedcom_parse_summary", {}),
        ("gedcom_parse_summary", {"gedcom_text": 42}),
        ("gedcom_parse_summary", {"gedcom_path": "", "gedcom_text": GED}),
        ("gedcom_parse_summary", {"gedcom_path": ""}),
        ("gedcom_trace_lineage", {"xref": "@I1@", "direction": "up"}),
        ("gedcom_ahnentafel", {"xref": "@I1@", "format": "txt"}),
        ("gedcom_search_people", {"query": "Test", "limit": True}),
        ("gedcom_search_people", {"query": "Test", "limit": 0}),
        ("gedcom_search_people", {"query": "Test", "limit": 101}),
        ("gedcom_search_people", {"query": 1840}),
        ("gps_evaluate_evidence", {"subject": "Fiction", "assertions": ["note"]}),
        ("gps_evaluate_evidence", {"subject": "Fiction", "assertions": [], "searches": {}}),
        ("dna_shared_cm_relationships", {"shared_cm": "200"}),
        ("dna_shared_cm_relationships", {"shared_cm": 0}),
        ("dna_shared_cm_relationships", {"shared_cm": 4001}),
        ("dna_check_xdna_path", {"path": ["F"]}),
        ("citation_format", {"source_type": "census", "fields": []}),
        ("land_search_links", {"surname": " "}),
        ("land_search_links", {"surname": "Fiction", "section": True}),
        ("land_search_links", {"surname": "Fiction", "section": 37}),
        ("land_search_links", {"surname": "Fiction", "county": ["Union"]}),
        ("land_search_links", {"surname": "Fiction", "date_to": 1900}),
        ("land_search_links", {"surname": "Fiction", "given_name": "x" * 201}),
        ("land_search_links", {"surname": "Fiction", "online": True}),
        ("archives_build_search_urls", {"surname": " "}),
        ("epistemic_audit_claim", {"mode": "claim", "payload": []}),
        ("epistemic_audit_claim", {"mode": "blind_verify", "payload": {}}),
        ("epistemic_audit_claim", {"mode": "draft", "payload": {}}),
        ("research_coverage_summary", {"entries": ["note"]}),
        ("archives_query_public", {"archive_id": "fixture", "query": "Fiction"}),
    ],
)
def test_invalid_arguments_are_protocol_errors(name, args):
    loader = Mock(side_effect=AssertionError)
    srv = server.GenealogyMCPServer(allow_online=True, core_loader=loader)
    response = srv.handle_request(rpc("tools/call", {"name": name, "arguments": args}))
    assert response["error"]["code"] == -32602
    loader.assert_not_called()


def test_json_rpc_envelopes():
    srv = server.GenealogyMCPServer()
    assert srv.handle_request([])["error"]["code"] == -32600
    assert srv.handle_request([INITIALIZED, {"jsonrpc": "2.0"}]) is None
    responses = srv.handle_request(
        [
            {"id": 1},
            {"jsonrpc": "2.0", "id": 2},
            rpc("resources/read", req_id=3),
            rpc("tools/call", req_id=4),
            rpc("unknown", req_id=5),
            {"jsonrpc": "2.0", "method": "ping", "params": []},
        ]
    )
    assert [r["id"] for r in responses] == [1, 2, 3, 4, 5]
    assert [r["error"]["code"] for r in responses] == [-32600, -32600, -32602, -32602, -32601]
    response = srv.handle_request(rpc("tools/call", {"name": "archives_list_open"}))
    assert response["result"]["isError"] is False


def test_resource_fallback_in_editable_and_standalone_installs(monkeypatch, tmp_path):
    module = tmp_path / "packages" / "mcp" / "src" / "open_genealogy_mcp" / "server.py"
    monkeypatch.setattr(server, "__file__", str(module))
    monkeypatch.setattr(server.importlib_resources, "files", Mock(side_effect=FileNotFoundError))
    srv = server.GenealogyMCPServer()
    uri = "skill://fixture/SKILL.md"
    read = rpc("resources/read", {"uri": uri})
    assert srv.handle_request(read)["error"]["code"] == -32002
    assert srv.handle_request(rpc("resources/list"))["result"]["resources"] == []
    (tmp_path / "plugin.json").write_text("{}", encoding="utf-8")
    skill = tmp_path / "skills" / "fixture" / "SKILL.md"
    skill.parent.mkdir(parents=True)
    skill.write_text("Fixture", encoding="utf-8")
    resources = srv.handle_request(rpc("resources/list"))["result"]["resources"]
    assert [r["uri"] for r in resources] == [uri]
    assert srv.handle_request(read)["result"]["contents"][0]["text"] == "Fixture"
    missing = rpc("resources/read", {"uri": "skill://missing/SKILL.md"})
    assert srv.handle_request(missing)["error"]["code"] == -32002


def test_stdio_lifecycle(monkeypatch, tmp_path):
    path = tmp_path / "fixture.ged"
    path.write_text(GED, encoding="utf-8-sig")
    summary = {
        "name": "gedcom_parse_summary",
        "arguments": {"gedcom_path": str(path), "redact_living": False},
    }
    requests = [rpc("initialize", {"protocolVersion": STRUCTURED}), INITIALIZED, rpc("tools/call", summary, 2)]
    stream = "\n{\n" + "\n".join(map(json.dumps, requests)) + "\n"
    stdin = io.TextIOWrapper(io.BytesIO(stream.encode()))
    stdout = io.TextIOWrapper(io.BytesIO())
    monkeypatch.setattr(sys, "stdin", stdin)
    monkeypatch.setattr(sys, "stdout", stdout)
    assert server.main(["--allowed-dir", str(tmp_path)]) == 0
    error, init, tool = map(json.loads, stdout.buffer.getvalue().decode().splitlines())
    assert error["error"]["code"] == -32700
    assert init["result"]["protocolVersion"] == STRUCTURED
    assert tool["id"] == 2
    assert tool["result"]["structuredContent"]["sample_overview"][0]["name"] == "Écho Fiction"


def test_http_shutdown(monkeypatch):
    httpd = Mock()
    httpd.serve_forever.side_effect = KeyboardInterrupt
    factory = Mock(return_value=httpd)
    monkeypatch.setattr(server, "make_http_server", factory)
    assert server.main(["--http", "--port", "0"]) == 0
    assert factory.call_args.kwargs["port"] == 0
    httpd.server_close.assert_called_once_with()


def test_http_protocol_per_request():
    srv = server.GenealogyMCPServer()
    with server.make_http_server(srv, port=0) as httpd:
        thread = threading.Thread(target=httpd.serve_forever, args=(0.02,), daemon=True)
        thread.start()

        def post(message, version=None):
            headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}
            if version:
                headers["MCP-Protocol-Version"] = version
            conn = http.client.HTTPConnection(*httpd.server_address, timeout=5)
            try:
                conn.request("POST", "/mcp", json.dumps(message), headers)
                response = conn.getresponse()
                body = response.read()
                if response.status == 202:
                    assert body == b""
                    return None
                assert response.status == 200
                return json.loads(body)
            finally:
                conn.close()

        try:
            for version in server.SUPPORTED_PROTOCOL_VERSIONS:
                assert post(rpc("initialize", {"protocolVersion": version}))["result"]["protocolVersion"] == version
                assert post(INITIALIZED, version) is None
            versions = [*server.SUPPORTED_PROTOCOL_VERSIONS, None]
            with ThreadPoolExecutor(max_workers=4) as pool:
                futures = [pool.submit(post, rpc("tools/call", DATE_CALL, i), v) for i, v in enumerate(versions)]
                for i, future in enumerate(futures):
                    response = future.result()
                    assert response["id"] == i
                    result = response["result"]
                    assert json.loads(result["content"][0]["text"])["start_year"] == 1840
                    assert ("structuredContent" in result) == ((versions[i] or "") >= STRUCTURED)
        finally:
            httpd.shutdown()
            thread.join(timeout=5)
            assert not thread.is_alive()
