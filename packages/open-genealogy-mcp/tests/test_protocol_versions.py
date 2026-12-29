"""Protocol versions: the handshake up to 2025-11-25, and 2026-07-28, where every request stands alone."""

import base64
import http.client
import json
import threading

import pytest

from open_genealogy_mcp import __version__, server

NEW = "2026-07-28"
OLD = ["2024-11-05", "2025-03-26", "2025-06-18", "2025-11-25"]
VERSION = "io.modelcontextprotocol/protocolVersion"
ABILITIES = "io.modelcontextprotocol/clientCapabilities"
SERVER_INFO = {"io.modelcontextprotocol/serverInfo": {"name": "open-genealogy-mcp", "version": __version__}}
DATE_CALL = {"name": "genealogy_parse_date", "arguments": {"raw_date": "1840"}}


def rpc(method, params=None, meta=None, req_id=1):
    params = dict(params or {})
    if meta is not None:
        params["_meta"] = meta
    return {"jsonrpc": "2.0", "id": req_id, "method": method, "params": params}


def modern(method, params=None, version=NEW):
    return rpc(method, params, {VERSION: version, ABILITIES: {}})


SKILL_URI = server.GenealogyMCPServer().handle_request(rpc("resources/list"))["result"]["resources"][0]["uri"]


def legacy_server(version):
    srv = server.GenealogyMCPServer()
    srv.handle_request(rpc("initialize", {"protocolVersion": version}))
    return srv


@pytest.mark.parametrize(("wanted", "agreed"), [*zip(OLD, OLD, strict=True), ("2099-01-01", OLD[-1]), (NEW, OLD[-1])])
def test_handshake_agrees_on_a_version(wanted, agreed):
    reply = server.GenealogyMCPServer().handle_request(rpc("initialize", {"protocolVersion": wanted}))
    assert reply["result"]["protocolVersion"] == agreed


@pytest.mark.parametrize("version", [*OLD, NEW])
def test_wrong_arguments_reach_the_model_in_newer_versions(version):
    srv, make = (server.GenealogyMCPServer(), modern) if version == NEW else (legacy_server(version), rpc)
    reply = srv.handle_request(make("tools/call", {"name": "genealogy_parse_date", "arguments": {"raw_date": 1840}}))
    if version < "2025-11-25":
        assert reply["error"]["code"] == -32602
    else:
        assert reply["result"]["isError"] is True
        assert "raw_date" in reply["result"]["content"][0]["text"]
    for params in ({"name": "no_such_tool", "arguments": {}}, {"name": "genealogy_parse_date", "arguments": []}):
        assert srv.handle_request(make("tools/call", params))["error"]["code"] == -32602


@pytest.mark.parametrize("method", ["tools/list", "resources/list", "resources/templates/list"])
def test_a_page_that_was_never_offered_is_an_error(method):
    srv = server.GenealogyMCPServer()
    for cursor in ("abc", ""):  # an empty text is a cursor too
        assert srv.handle_request(rpc(method, {"cursor": cursor}))["error"]["code"] == -32602
    assert "result" in srv.handle_request(rpc(method, {"cursor": None}))
    assert srv.handle_request(rpc("prompts/list", {"cursor": "abc"}))["error"]["code"] == -32601


def test_discover():
    reply = server.GenealogyMCPServer().handle_request(modern("server/discover"))
    assert reply["result"] == {
        "resultType": "complete",
        "supportedVersions": [NEW, *reversed(OLD)],
        "capabilities": {"tools": {"listChanged": False}, "resources": {"subscribe": False, "listChanged": False}},
        "ttlMs": 300_000,
        "cacheScope": "public",
        "_meta": SERVER_INFO,
    }


@pytest.mark.parametrize(
    ("message", "code"),
    [
        (rpc("server/discover"), -32602),
        (rpc("server/discover", meta={ABILITIES: {}}), -32602),
        (rpc("tools/list", meta={VERSION: 20260728, ABILITIES: {}}), -32602),
        (rpc("tools/list", meta={VERSION: NEW}), -32602),
        (rpc("tools/list", meta={VERSION: NEW, ABILITIES: []}), -32602),
        (modern("initialize", {"protocolVersion": NEW}), -32601),
        (modern("ping"), -32601),
        (modern("prompts/list"), -32601),
        (modern("resources/read"), -32602),
    ],
    ids=["no-meta", "no-version", "number", "no-abilities", "list", "initialize", "ping", "prompts", "no-uri"],
)
def test_stateless_errors(message, code):
    assert server.GenealogyMCPServer().handle_request(message)["error"]["code"] == code


@pytest.mark.parametrize("method", ["server/discover", "tools/list"])
def test_unsupported_version_names_the_supported_ones(method):
    reply = server.GenealogyMCPServer().handle_request(modern(method, version="1900-01-01"))
    assert reply["error"]["code"] == -32022
    assert reply["error"]["data"] == {"supported": [NEW, *reversed(OLD)], "requested": "1900-01-01"}


def test_missing_resource():
    uri = "skill://no-such-skill/SKILL.md"
    stateless = server.GenealogyMCPServer().handle_request(modern("resources/read", {"uri": uri}))
    assert (stateless["error"]["code"], stateless["error"]["data"]) == (-32602, {"uri": uri})
    assert legacy_server("2025-11-25").handle_request(rpc("resources/read", {"uri": uri}))["error"]["code"] == -32002


def test_both_kinds_of_client_share_one_process():
    srv = legacy_server("2024-11-05")
    for method, params in (
        ("tools/list", {}),
        ("resources/list", {}),
        ("resources/templates/list", {}),
        ("resources/read", {"uri": SKILL_URI}),
        ("tools/call", DATE_CALL),
    ):
        plain = srv.handle_request(rpc(method, params))["result"]
        assert not {"resultType", "ttlMs", "structuredContent"} & plain.keys()
        stateless = srv.handle_request(modern(method, params))["result"]
        extra = {"resultType": "complete", "_meta": SERVER_INFO}
        if method == "tools/call":
            extra["structuredContent"] = json.loads(plain["content"][0]["text"])
        else:
            extra |= {"ttlMs": 300_000, "cacheScope": "public"}
        assert stateless == plain | extra


@pytest.fixture(scope="module")
def post():
    httpd = server.make_http_server(server.GenealogyMCPServer(), port=0)
    thread = threading.Thread(target=httpd.serve_forever, args=(0.02,), daemon=True)
    thread.start()

    def send(message, headers):
        conn = http.client.HTTPConnection(*httpd.server_address[:2], timeout=10)
        conn.request("POST", "/mcp", json.dumps(message), {"Content-Type": "application/json", **headers})
        resp = conn.getresponse()
        body = resp.read()
        conn.close()
        return resp.status, json.loads(body) if body else None

    yield send
    httpd.shutdown()
    httpd.server_close()
    thread.join(5)


def heads(method=None, name=None, version=NEW):
    pairs = {"MCP-Protocol-Version": version, "Mcp-Method": method, "Mcp-Name": name}
    return {k: v for k, v in pairs.items() if v is not None}


def encoded(text):
    return f"=?base64?{base64.b64encode(text.encode()).decode()}?="


LIST, CALL, READ = modern("tools/list"), modern("tools/call", DATE_CALL), modern("resources/read", {"uri": SKILL_URI})
TOOL = DATE_CALL["name"]


@pytest.mark.parametrize(
    ("message", "headers", "status", "code"),
    [
        (modern("server/discover"), heads("server/discover"), 200, None),
        (LIST, heads("tools/list"), 200, None),
        (LIST, {"mcp-protocol-version": NEW, "MCP-METHOD": "  tools/list "}, 200, None),
        (LIST, heads("tools/list", version=None), 400, -32020),
        (LIST, heads("tools/list", version="2025-11-25"), 400, -32020),
        (LIST, heads(), 400, -32020),
        (LIST, heads("Tools/List"), 400, -32020),
        (CALL, heads("tools/call", TOOL), 200, None),
        (CALL, heads("tools/call", f"  {TOOL} "), 200, None),
        (CALL, heads("tools/call", encoded(TOOL)), 200, None),
        (CALL, heads("tools/call", encoded("gedcom_validate")), 400, -32020),
        (CALL, heads("tools/call", "=?base64?%%%?="), 400, -32020),
        (CALL, heads("tools/call"), 400, -32020),
        (CALL, heads("tools/call", "gedcom_validate"), 400, -32020),
        (READ, heads("resources/read", SKILL_URI), 200, None),
        (READ, heads("resources/read"), 400, -32020),
        (rpc("tools/list"), heads("tools/list"), 400, -32602),
        (modern("tools/list", version="1900-01-01"), heads("tools/list"), 400, -32020),
        (modern("tools/list", version="1900-01-01"), heads("tools/list", version="1900-01-01"), 400, -32022),
        (modern("ping"), heads("ping"), 404, -32601),
        (modern("no/such"), heads("no/such"), 404, -32601),
        (rpc("no/such"), heads(version="2025-11-25"), 200, -32601),
        (rpc("tools/list"), heads(version="1900-01-01"), 400, -32022),
    ],
)
def test_http_headers_repeat_the_body(post, message, headers, status, code):
    got, reply = post(message, headers)
    assert (got, reply["id"], reply.get("error", {}).get("code")) == (status, 1, code)


def stateless(method, req_id, version=NEW):
    """One request that names its protocol version in its own body, as a stateless request does."""
    return rpc(method, None, {VERSION: version, ABILITIES: {}}, req_id=req_id)


@pytest.mark.parametrize(
    ("message", "headers"),
    [
        ([stateless("tools/list", 1), stateless("ping", 2)], {}),
        ([stateless("tools/list", 1), stateless("ping", 2)], heads(version="2025-06-18")),
        ([rpc("ping", req_id=1), stateless("tools/list", 2)], {}),
        ([stateless("tools/list", 1)], heads(version=None)),
    ],
)
def test_a_batch_that_names_the_version_without_batches_is_refused(post, message, headers):
    """The version read was the one in the headers, so a batch whose own items named the version that
    has no batches was served. Every item is read now, and naming it anywhere refuses the batch."""
    status, reply = post(message, headers)
    assert status == 400, f"served with {status}: {reply}"
    assert reply["error"]["code"] == -32600, reply


def test_control_a_batch_under_a_version_that_has_batches_is_still_served(post):
    """The refusal is of the one version that forbids batches, not of batches."""
    assert post([rpc("ping", req_id=1)], heads(version="2025-03-26")) == (
        200,
        [{"jsonrpc": "2.0", "id": 1, "result": {}}],
    )
    status, reply = post([rpc("ping", req_id=1), rpc("ping", req_id=2)], heads(version="2025-11-25"))
    assert (status, [item["id"] for item in reply]) == (200, [1, 2])


def test_control_a_lone_request_under_the_version_without_batches_still_works(post):
    """It is the batch that is refused, not the version."""
    status, reply = post(modern("tools/list"), heads("tools/list"))
    assert (status, "error" in reply) == (200, False)


def test_http_batches_and_notifications(post):
    note = {"jsonrpc": "2.0", "method": "notifications/cancelled", "params": {"requestId": 1}}
    assert post(note, heads()) == (202, None)
    status, reply = post([LIST], heads("tools/list"))
    assert (status, reply["error"]["code"]) == (400, -32600)
    assert post([rpc("ping")], heads(version="2025-03-26")) == (200, [{"jsonrpc": "2.0", "id": 1, "result": {}}])
