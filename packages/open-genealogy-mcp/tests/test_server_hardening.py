"""Hostile input over stdio, over HTTP and in file paths. Synthetic data, loopback only."""

import contextlib
import io
import json
import os
import re
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path
from unittest.mock import Mock

import pytest

from open_genealogy_mcp import server

PING = {"jsonrpc": "2.0", "id": 2, "method": "ping"}
PONG = {"jsonrpc": "2.0", "id": 2, "result": {}}
BODY = json.dumps(PING).encode()


def tool(name, arguments, req_id=1):
    return {"jsonrpc": "2.0", "id": req_id, "method": "tools/call", "params": {"name": name, "arguments": arguments}}


def tool_text(srv, name, arguments):
    """The error text of a failed tool call."""
    result = srv.handle_request(tool(name, arguments))["result"]
    assert result["isError"] is True, result
    return json.loads(result["content"][0]["text"])["error"]


# --- stdio -----------------------------------------------------------------------------------------


@pytest.fixture
def talk(monkeypatch):
    def run(raw, srv=None):
        monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(raw)))
        out = io.TextIOWrapper(io.BytesIO())
        monkeypatch.setattr(sys, "stdout", out)
        server.run_stdio(srv or server.GenealogyMCPServer())
        return [json.loads(line) for line in out.buffer.getvalue().decode("utf-8").splitlines()]

    return run


@pytest.mark.parametrize(
    ("line", "code"),
    [
        (b'{"jsonrpc":"2.0","id":1,"method":"\xff"}', -32700),
        (b'{"jsonrpc":"2.0","id":' + b"9" * 5000 + b',"method":"ping"}', -32700),
        (b"[" * 100_000, -32700),
        (b'{"jsonrpc":"2.0","id":NaN,"method":"ping"}', -32600),
        (rb'{"jsonrpc":"2.0","id":1,"method":"\ud800"}', -32601),
        (rb'{"jsonrpc":"2.0","id":1,"method":"resources/read","params":{"uri":"\udfff"}}', -32002),
    ],
    ids=["not-utf8", "huge-number", "deep-nesting", "nan-id", "half-character-method", "half-character-uri"],
)
def test_stdio_answers_a_bad_line_and_goes_on(talk, line, code):
    replies = talk(line + b"\n" + json.dumps(PING).encode() + b"\n")
    assert [r.get("error", {}).get("code") for r in replies] == [code, None]
    assert replies[1] == PONG


def test_stdio_skips_the_whole_oversized_line(monkeypatch, talk):
    monkeypatch.setattr(server, "MAX_STDIO_LINE_BYTES", 100)
    hidden = json.dumps({**PING, "id": 7}).encode()
    replies = talk(b" " * 101 + hidden + b"\n" + json.dumps(PING).encode() + b"\n")
    assert [r["id"] for r in replies] == [None, 2]
    assert replies[0]["error"]["code"] == -32600


def test_stdio_ends_quietly_when_the_client_is_gone():
    proc = subprocess.Popen(
        [sys.executable, "-c", "from open_genealogy_mcp.server import main; raise SystemExit(main())"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    proc.stdout.close()
    with contextlib.suppress(OSError):
        proc.stdin.write(json.dumps(PING).encode() + b"\n")
        proc.stdin.close()
    stderr = proc.stderr.read()
    proc.stderr.close()
    assert (proc.wait(timeout=30), stderr) == (0, b"")


def test_ctrl_c_ends_stdio_without_a_traceback(monkeypatch):
    monkeypatch.setattr(server, "run_stdio", Mock(side_effect=KeyboardInterrupt))
    try:
        assert server.main([]) == 0
    except KeyboardInterrupt:  # must not reach pytest, which would stop the whole run
        pytest.fail("Ctrl+C is not handled")


# --- messages --------------------------------------------------------------------------------------


@pytest.mark.parametrize("bad_id", [None, True, 1.5, [1], {"a": 1}, float("nan")])
def test_unusable_ids_are_not_echoed(bad_id):
    reply = server.GenealogyMCPServer().handle_request({"jsonrpc": "2.0", "id": bad_id, "method": "ping"})
    assert reply["id"] is None
    assert reply["error"]["code"] == -32600


def test_answers_of_the_client_get_no_answer():
    srv = server.GenealogyMCPServer()
    assert srv.handle_request({"jsonrpc": "2.0", "id": 5, "result": {}}) is None
    assert srv.handle_request({"jsonrpc": "2.0", "id": 5, "error": {"code": 1, "message": "no"}}) is None


def test_batches_are_capped():
    srv = server.GenealogyMCPServer()
    assert len(srv.handle_request([PING] * 50)) == 50
    reply = srv.handle_request([PING] * 51)
    assert isinstance(reply, dict) and reply["error"]["code"] == -32600


def test_gps_tool_can_be_told_that_the_originals_are_gone():
    srv = server.GenealogyMCPServer()
    ledger = {"subject": "Example", "assertions": [{"claim_type": "birth", "value": "1850", "citation": "Example book, p. 1"}]}
    for answer in (True, False):
        result = srv.handle_request(tool("gps_evaluate_evidence", {**ledger, "originals_extant": answer}))["result"]
        assert json.loads(result["content"][0]["text"])["elements"][1]["details"]["originals_extant"] is answer
    refused = srv.handle_request(tool("gps_evaluate_evidence", {**ledger, "originals_extant": "no"}))
    assert refused["error"]["message"] == "'originals_extant' must be a boolean."


CLAIM = {"claim_id": "c1", "author_id": "a", "status": "verified", "basis": "primary_record", "citations": ["Register, p. 1"]}
PACKET = {"verifier_id": "b", "blind": True, "verdict": "confirm", "checked_citations": ["Register, p. 1"]}
MERGE = {
    "candidate_a": {"birth_year": 1850},
    "candidate_b": {"birth_year": 1851},
    "matching_facts": ["same wife", "same farm"],
    "ruling": "same_person",
}
SEARCH = {"archive_id": "example", "collection": "1900 census", "query": "Example", "status": "exhausted"}
IDENTITY = {"claim_type": "identity", "value": "same person", "citation": "Letter, p. 1"}


def audit(mode, payload):
    return "epistemic_audit_claim", {"mode": mode, "payload": payload}


@pytest.mark.parametrize(
    ("call", "wrong", "right", "seen"),
    [
        (
            lambda f: audit("claim", {**CLAIM, f: "adoptive"}),
            "parent_type",
            "parent_kind",
            lambda a: a["parent_kind"] == "adoptive",
        ),
        (
            lambda f: audit("blind_verify", {"claim": CLAIM, "verifier_packet": {**PACKET, f: ["other year"]}}),
            "disagreements",
            "discrepancies",
            lambda a: a["accepted"] is False,
        ),
        (
            lambda f: audit("blind_verify", {"claim": {**CLAIM, f: "b"}, "verifier_packet": PACKET}),
            "author",
            "author_id",
            lambda a: a["accepted"] is False,
        ),
        (
            lambda f: audit("disambiguate", {**MERGE, f: ["two wives"]}),
            "conflicts",
            "conflicting_facts",
            lambda a: a["valid"] is False,
        ),
        (
            lambda f: audit("disambiguate", {**MERGE, "candidate_b": {f: 1900}}),
            "born",
            "birth_year",
            lambda a: a["valid"] is False,
        ),
        (
            lambda f: ("research_coverage_summary", {"entries": [SEARCH, {**SEARCH, "query": "Other", f: 3}]}),
            "results",
            "hits",
            lambda a: a["negative_search_count"] == 1,
        ),
        (
            lambda f: ("gps_evaluate_evidence", {"subject": "Example", "assertions": [{**IDENTITY, f: True}]}),
            "namesake_link",
            "is_namesake_link",
            lambda a: len(a["conflicts"]) == 1,
        ),
    ],
    ids=["claim", "verifier", "claim-of-verifier", "namesake", "candidate", "coverage", "gps"],
)
def test_a_wrong_field_name_is_refused_because_it_would_change_the_answer(call, wrong, right, seen):
    srv = server.GenealogyMCPServer()
    assert seen(json.loads(srv.handle_request(tool(*call(right)))["result"]["content"][0]["text"]))
    message = srv.handle_request(tool(*call(wrong)))["error"]["message"]
    assert message.startswith(f"Unexpected parameter(s): {wrong}. ")
    assert right in message.partition(" takes: ")[2].split(", ")


def gps(assertion=None, search=None):
    return "gps_evaluate_evidence", {
        "subject": "Example",
        "assertions": [{**IDENTITY, **(assertion or {})}],
        "searches": [search or {}],
    }


@pytest.mark.parametrize(
    ("call", "good", "bad", "field"),
    [
        # The library reads the text "false" as true: a conflict that is still open would count as settled.
        (lambda v: gps({"resolved": v}), False, "false", "assertions[0].resolved"),
        (lambda v: gps({"value": v}), 1850, ["1850", "1851"], "assertions[0].value"),
        (lambda v: gps(search={"result": v}), "Negative", "nothing", "searches[0].result"),
        # Without a year that it can read, it would let two people born 50 years apart become one.
        (
            lambda v: audit("disambiguate", {**MERGE, "candidate_b": {"birth_year": v}}),
            1851,
            [1900],
            "payload.candidate_b.birth_year",
        ),
        (lambda v: audit("claim", {**CLAIM, "parent_kind": v}), " Adoptive", "adopted", "payload.parent_kind"),
        (
            lambda v: audit("blind_verify", {"claim": CLAIM, "verifier_packet": {**PACKET, "discrepancies": v}}),
            None,
            "other year",
            "verifier_packet.discrepancies",
        ),
        (lambda v: ("research_coverage_summary", {"entries": [{**SEARCH, "notes": v}]}), None, {"a": 1}, "entries[0].notes"),
        # A list would stand in the citation as Python text.
        (
            lambda v: ("citation_format", {"source_type": "newspaper", "fields": {"date": v}}),
            1900,
            ["1 May", "2 May"],
            "fields.date",
        ),
    ],
    ids=["flag", "text", "word", "year", "parent", "list", "note", "citation"],
)
def test_a_wrong_value_is_refused_because_it_would_change_the_answer(call, good, bad, field):
    srv = server.GenealogyMCPServer()
    assert srv.handle_request(tool(*call(good)))["result"]["isError"] is False
    assert srv.handle_request(tool(*call(bad)))["error"]["message"].startswith(f"'{field}' must be ")


@pytest.mark.parametrize(
    "call",
    [
        lambda n: ("gedcom_search_people", {"gedcom_text": made_up_tree(9), "query": "Example", "limit": n}),
        lambda n: ("archives_build_search_urls", {"surname": "Example", "birth_year": n + 1850}),
        lambda n: ("research_coverage_summary", {"entries": [{**SEARCH, "hits": n}]}),
        # Written as 1900.0 the year was skipped, and two people born 50 years apart became one.
        lambda n: audit("disambiguate", {**MERGE, "candidate_b": {"birth_year": n + 1898}}),
        # The citation said "1900.0".
        lambda n: ("citation_format", {"source_type": "newspaper", "fields": {"date": n + 1898}}),
    ],
    ids=["list", "links", "coverage", "namesake", "citation"],
)
def test_a_whole_number_may_be_written_with_a_zero_after_the_point(call):
    # JSON Schema counts 2.0 as an integer, and some clients send every number in this form.
    srv = server.GenealogyMCPServer()
    answer, same = (srv.handle_request(tool(*call(number)))["result"] for number in (2, 2.0))
    assert answer["isError"] is False
    assert same == answer


@pytest.mark.parametrize("bad", [2.5, float("inf"), True, "2"], ids=str)
def test_other_values_are_still_no_integers(bad):
    srv = server.GenealogyMCPServer()
    for name, arguments in (
        ("gedcom_search_people", {"gedcom_text": PERSON, "query": "Example", "limit": bad}),
        ("research_coverage_summary", {"entries": [{**SEARCH, "hits": bad}]}),
    ):
        assert "integer" in srv.handle_request(tool(name, arguments))["error"]["message"]


def test_a_claim_with_the_fields_of_another_mode_is_refused():
    reply = server.GenealogyMCPServer().handle_request(tool(*audit("claim", {**CLAIM, **MERGE})))
    assert "candidate_a" in reply["error"]["message"]


def test_the_schemas_name_the_fields_of_every_object():
    def objects(schema, path):
        if schema["type"] == "object":
            yield path, schema
        for name, field in schema.get("properties", {}).items():
            yield from objects(field, f"{path}.{name}")
        if "items" in schema:
            yield from objects(schema["items"], f"{path}[]")

    nameless = {
        path
        for t in server.build_tool_definitions(True)
        for path, o in objects(t["inputSchema"], t["name"])
        if not o.get("properties")
    }
    # These two name their fields in the description.
    assert nameless == {"citation_format.fields", "epistemic_audit_claim.payload.claim"}


def test_citation_format_names_the_fields_of_each_source_type():
    srv = server.GenealogyMCPServer()
    schema = next(t for t in server.build_tool_definitions() if t["name"] == "citation_format")["inputSchema"]["properties"]
    for source_type in schema["source_type"]["enum"]:

        def cite(names, kind=source_type):
            fields = dict.fromkeys(names, "final roll")  # one of the few values that record_type takes for a Dawes roll
            result = srv.handle_request(tool("citation_format", {"source_type": kind, "fields": fields}))["result"]
            return json.loads(result["content"][0]["text"])

        needed, more = re.search(rf"\b{source_type}: ([a-z_, ]+)(?:\[([a-z_, ]+)\])?", schema["fields"]["description"]).groups(
            ""
        )
        needed, more = re.findall(r"[a-z_]+", needed), re.findall(r"[a-z_]+", more)
        others = (
            re.search(r"can also use ([a-z_, ]+)\.", schema["fields"]["description"])[1].split(", ")
            if source_type != "online_database"
            else []
        )
        assert set(cite([])["missing_fields"]) <= set(needed), source_type
        assert cite(needed)["missing_fields"] == [], source_type
        assert cite(needed + more + others).get("unused_fields", []) == [], source_type


def test_there_are_no_resource_templates():
    reply = server.GenealogyMCPServer().handle_request({**PING, "method": "resources/templates/list"})
    assert reply["result"] == {"resourceTemplates": []}


@pytest.mark.parametrize(
    ("answer", "is_error"),
    [
        ({"ok": True, "records": []}, False),
        ({"ok": False, "error": {"code": "fetch_failed", "message": "no route"}}, True),
        ({"ok": True, "records": [{"score": float("nan")}]}, True),
    ],
    ids=["answer", "failed-look-up", "not-json"],
)
def test_online_tool_reports_failures_as_failures(answer, is_error):
    core = {"archives": Mock(query_open_archive=Mock(return_value=answer))}
    srv = server.GenealogyMCPServer(allow_online=True, core_loader=lambda: core)
    reply = srv.handle_request(tool("archives_query_public", {"archive_id": "x", "query": {"q": "Fiction"}}))
    assert reply["result"]["isError"] is is_error


def test_online_tool_tells_which_query_fields_exist():
    schema = next(t for t in server.build_tool_definitions(True) if t["name"] == "archives_query_public")["inputSchema"]
    assert set(schema["properties"]["query"]["properties"]) == {"q", "surname", "given_name", "limit"}


# --- file paths ------------------------------------------------------------------------------------


@pytest.fixture
def tree(tmp_path):
    """An allowed folder with one tree in it, and one tree outside of it."""
    allowed = tmp_path / "allowed"
    allowed.mkdir()
    for folder in (allowed, tmp_path):
        (folder / "tree.ged").write_text("0 HEAD\n1 CHAR UTF-8\n0 TRLR\n", encoding="utf-8")
    return allowed


def test_allowed_dir_errors_do_not_tell_what_exists(tree):
    srv = server.GenealogyMCPServer(allowed_dirs=(tree,))
    outside = tree.parent
    answers = {
        tool_text(srv, "gedcom_parse_summary", {"gedcom_path": str(outside / name)})
        for name in ("tree.ged", "missing.ged", "missing/deeper.ged")
    }
    assert len(answers) == 1
    folders = {tool_text(srv, "vault_validate_markdown", {"vault_path": str(p)}) for p in (outside, outside / "no")}
    assert len(folders) == 1


@pytest.mark.parametrize(
    "name",
    ["missing.ged", "folder.ged", "nul\0.ged", "x" * 40_000 + ".ged"],
    ids=["missing", "folder", "nul", "too-long"],
)
def test_file_errors_are_clear_and_show_no_path(tmp_path, name):
    (tmp_path / "folder.ged").mkdir()
    text = tool_text(server.GenealogyMCPServer(), "gedcom_parse_summary", {"gedcom_path": str(tmp_path / name)})
    assert text != "Internal tool execution error"
    assert tmp_path.name not in text


def test_vault_report_shows_the_path_as_the_client_wrote_it(monkeypatch, tmp_path):
    (tmp_path / "notes").mkdir()
    monkeypatch.chdir(tmp_path)
    reply = server.GenealogyMCPServer().handle_request(tool("vault_validate_markdown", {"vault_path": "notes"}))
    assert json.loads(reply["result"]["content"][0]["text"])["vault_dir"] == "notes"
    assert tmp_path.name not in reply["result"]["content"][0]["text"]


@pytest.mark.skipif(os.name != "nt", reason="only Windows signs in to a server when it looks at a path")
@pytest.mark.parametrize(
    "raw",
    [
        r"\\files.invalid\share\t.ged",
        "//files.invalid/share/t.ged",
        r"\\?\UNC\files.invalid\share\t.ged",
        r"\\.\pipe\t.ged",
        r"\??\UNC\files.invalid\share\t.ged",
        "/??/UNC/files.invalid/share/t.ged",
    ],
)
def test_network_paths_are_refused_before_any_look(monkeypatch, raw):
    look = Mock(side_effect=AssertionError("looked at the path"))
    monkeypatch.setattr(Path, "is_symlink", look)
    monkeypatch.setattr(os.path, "realpath", look)
    srv = server.GenealogyMCPServer()
    assert "network" in tool_text(srv, "gedcom_parse_summary", {"gedcom_path": raw})
    assert "network" in tool_text(srv, "vault_validate_markdown", {"vault_path": raw})
    # A folder on a file server works when the user has named it.
    monkeypatch.setattr(os.path, "realpath", os.fspath)
    monkeypatch.setattr(Path, "is_symlink", lambda self: False)
    monkeypatch.setattr(Path, "exists", lambda self: True)
    wanted = Path(r"\\files.invalid\share\t.ged")
    assert server._resolve_client_path(str(wanted), "gedcom_path", (wanted.parent,)) == wanted


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="needs named pipes")
def test_a_named_pipe_does_not_block(tmp_path):
    pipe = tmp_path / "pipe.ged"
    os.mkfifo(pipe)
    answers = []
    reader = threading.Thread(
        target=lambda: answers.append(tool_text(server.GenealogyMCPServer(), "gedcom_validate", {"gedcom_path": str(pipe)})),
        daemon=True,
    )
    reader.start()
    reader.join(5)
    assert answers == ["GEDCOM path must refer to a regular file."]


GEDCOM = "0 HEAD\n1 CHAR {}\n0 @I1@ INDI\n1 NAME Jürgen /Müller/\n0 TRLR\n"


@pytest.mark.parametrize(
    ("declared", "codec"),
    [
        ("UTF-8", "utf-8"),
        ("UTF-8", "utf-8-sig"),
        ("ANSI", "cp1252"),
        ("Windows-1252", "cp1252"),
        ("UNICODE", "utf-16"),
        ("UNICODE", "utf-16-le"),
        ("UNICODE", "utf-16-be"),
        ("ANSEL", "utf-8"),
    ],
)
def test_names_survive_every_supported_character_set(tmp_path, declared, codec):
    path = tmp_path / "t.ged"
    path.write_bytes(GEDCOM.format(declared).encode(codec))
    assert "Jürgen /Müller/" in server._read_regular_gedcom_file(str(path))


def test_an_ansel_file_is_read_and_a_damaged_one_refused(tmp_path):
    path = tmp_path / "t.ged"
    ansel = b"0 HEAD\n1 CHAR ANSEL\n0 @I1@ INDI\n1 NAME J\xe8urgen /M\xe8uller/\n0 TRLR\n"
    path.write_bytes(ansel)
    assert "Jürgen /Müller/" in server._read_regular_gedcom_file(str(path))
    path.write_bytes(ansel.replace(b"ANSEL", b"UTF-8"))
    with pytest.raises(ValueError, match="UTF-8"):
        server._read_regular_gedcom_file(str(path))


def test_candidates_may_have_gedcom_dates():
    payload = {**MERGE, "candidate_b": {"birth_year": "BET 1899 AND 1901"}}
    result = server.GenealogyMCPServer().handle_request(tool(*audit("disambiguate", payload)))["result"]
    assert json.loads(result["content"][0]["text"])["valid"] is False


# --- HTTP ------------------------------------------------------------------------------------------


@pytest.fixture
def serve():
    """Start a server on a free loopback port; every test server is stopped at the end."""
    running = []

    def start(host="127.0.0.1", **options):
        httpd = server.make_http_server(server.GenealogyMCPServer(), host=host, port=options.pop("port", 0), **options)
        thread = threading.Thread(target=httpd.serve_forever, args=(0.02,), daemon=True)
        thread.start()
        running.append((httpd, thread))
        return httpd.server_address[:2]

    yield start
    for httpd, thread in running:
        httpd.shutdown()
        httpd.server_close()
        thread.join(5)


def exchange(address, request):
    """Send raw bytes, return (status, headers, body) or None when the server hangs up without an answer."""
    with socket.create_connection(address, timeout=10) as sock:
        sock.sendall(request)
        data = b""
        while chunk := sock.recv(65_536):
            data += chunk
    if not data:
        return None
    head, _, body = data.partition(b"\r\n\r\n")
    return int(head.split()[1]), head.decode("latin-1").lower(), body


def post(body=BODY, **headers):
    lines = {"Host": "localhost", "Content-Type": "application/json", "Content-Length": str(len(body))}
    lines.update({k.replace("_", "-"): v for k, v in headers.items()})
    head = "".join(f"{k}: {v}\r\n" for k, v in lines.items() if v is not None)
    return b"POST /mcp HTTP/1.1\r\n" + head.encode("latin-1") + b"\r\n" + body


@pytest.mark.parametrize(
    ("headers", "status"),
    [
        ({}, 200),
        ({"Host": "["}, 400),
        ({"Host": "localhost\r\nHost: evil.example"}, 400),
        ({"Host": "user@localhost"}, 400),
        ({"Host": None}, 400),
        ({"Host": "[::1]:8765"}, 200),
        ({"Origin": "http://localhost:6274"}, 200),
        ({"Origin": "http://["}, 403),
        ({"Origin": "null"}, 403),
        ({"Origin": "http://localhost.evil.example"}, 403),
        ({"Origin": "ftp://localhost"}, 403),
        ({"MCP_Protocol_Version": "1999-01-01"}, 400),
        ({"MCP_Protocol_Version": "2025-06-18"}, 200),
        ({"Content_Length": f"+{len(BODY)}"}, 400),
        ({"Content_Length": "-1"}, 400),
        ({"Content_Length": None}, 411),
        ({"Transfer_Encoding": "chunked"}, 400),
    ],
    ids=str,
)
def test_http_headers(serve, headers, status):
    answer = exchange(serve(), post(**headers))
    assert answer is not None, "the server hung up without an answer"
    assert answer[0] == status


@pytest.mark.parametrize("body", [b"\xff", b"9" * 5000, b"[" * 100_000, b"{"], ids=["not-utf8", "huge-number", "deep", "cut"])
def test_http_answers_unreadable_bodies(serve, body):
    status, _, answer = exchange(serve(), post(body))
    assert (status, json.loads(answer)["error"]["code"]) == (400, -32700)


def test_http_survives_half_characters(serve):
    body = rb'{"jsonrpc":"2.0","id":1,"method":"\ud800"}'
    status, _, answer = exchange(serve(), post(body))
    assert (status, json.loads(answer)["error"]["code"]) == (200, -32601)


@pytest.mark.parametrize(("headers", "status"), [({}, b"413"), ({"Origin": "https://evil.example"}, b"403")], ids=str)
def test_refused_uploads_still_get_their_answer(monkeypatch, serve, headers, status):
    monkeypatch.setattr(server, "HTTP_LINGER_S", 10.0, raising=False)
    size = server.MAX_HTTP_BODY_BYTES + 65_536
    with socket.create_connection(serve(), timeout=10) as sock:
        sock.sendall(post(b"", Content_Length=str(size), **headers))
        time.sleep(0.2)  # the server has refused by now, but the client is still sending
        for _ in range(size // 65_536):
            sock.sendall(b" " * 65_536)
        sock.shutdown(socket.SHUT_WR)
        assert sock.recv(65_536).split()[1] == status


def test_one_deadline_for_a_whole_request(monkeypatch, serve):
    monkeypatch.setattr(server, "HTTP_SOCKET_TIMEOUT_S", 0.5)
    started = time.monotonic()
    with socket.create_connection(serve(), timeout=0.2) as sock:
        sock.sendall(post(b"", Content_Length="60"))
        answer = b""
        while not answer and time.monotonic() - started < 10:
            with contextlib.suppress(OSError):
                sock.sendall(b" ")  # one byte now and then keeps a plain socket timeout from ever firing
            with contextlib.suppress(TimeoutError):
                answer = sock.recv(100)
    assert time.monotonic() - started < 5
    assert answer.split()[1] == b"408"


def test_connections_are_capped_for_every_method(monkeypatch, serve):
    monkeypatch.setattr(server, "HTTP_MAX_CONCURRENT", 2)
    address = serve()
    health = b"GET /health HTTP/1.1\r\nHost: localhost\r\n\r\n"
    idle = [socket.create_connection(address, timeout=5) for _ in range(2)]
    try:
        time.sleep(0.3)
        with contextlib.suppress(ConnectionError):  # a full server may reset instead of answering
            assert exchange(address, health)[0] == 503
    finally:
        for sock in idle:
            sock.close()
    limit = time.monotonic() + 5
    while time.monotonic() < limit:
        with contextlib.suppress(ConnectionError):
            if exchange(address, health)[0] == 200:
                break
        time.sleep(0.05)
    else:
        pytest.fail("the server did not recover")


def test_nobody_else_can_listen_on_the_port(serve):
    port = serve()[1]
    with pytest.raises(OSError):
        server.make_http_server(server.GenealogyMCPServer(), port=port).server_close()


def test_the_port_is_free_again_after_a_restart():
    port = 0
    for _ in range(2):
        httpd = server.make_http_server(server.GenealogyMCPServer(), port=port)
        port = httpd.server_address[1]
        thread = threading.Thread(target=httpd.serve_forever, args=(0.02,), daemon=True)
        thread.start()
        assert exchange(("127.0.0.1", port), post())[0] == 200
        httpd.shutdown()
        httpd.server_close()
        thread.join(5)


def test_start_needs_no_name_service_and_answers_do_not_name_python(monkeypatch, serve):
    monkeypatch.setattr(socket, "getfqdn", Mock(side_effect=AssertionError("name look-up")))
    _, head, _ = exchange(serve(), post())
    assert "python" not in head


def test_ipv6_loopback(serve):
    try:
        with socket.socket(socket.AF_INET6) as probe:
            probe.bind(("::1", 0))
    except OSError:
        pytest.skip("no IPv6 on this computer")
    address = serve(host="::1")
    assert exchange(address, post(Host=f"[::1]:{address[1]}"))[0] == 200


def test_named_hosts_are_accepted_when_the_user_lists_them(serve):
    address = serve(allowed_hosts=("tree.example",))
    assert exchange(address, post(Host="Tree.Example:8765"))[0] == 200
    assert exchange(address, post(Host="other.example"))[0] == 403
    with pytest.raises(ValueError):
        server.make_http_server(server.GenealogyMCPServer(), port=0, allowed_hosts=("a/b",))


# --- command line ----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("argv", "hint"),
    [
        (["--http", "--port", "99999"], "between 0 and 65535"),
        (["--http", "--port", "0"], "Cannot start --http"),
        (["--allowed-dir", ""], "must not be empty"),
    ],
)
def test_wrong_options_end_with_a_clear_message(monkeypatch, capsys, argv, hint):
    monkeypatch.setattr(sys, "stdin", io.StringIO(""))
    monkeypatch.setattr(server, "make_http_server", Mock(side_effect=OSError("port in use")))
    with pytest.raises(SystemExit) as stop:
        server.main(argv)
    assert stop.value.code == 2
    assert hint in capsys.readouterr().err


@pytest.mark.parametrize(
    "argv",
    [
        ["--on"],
        ["--o"],
        ["--ht"],
        ["--ho", "127.0.0.1"],
        ["--po", "8765"],
        ["--allow-non"],
        ["--allowed-d", "."],
        ["--ver"],
    ],
)
def test_abbreviated_flags_are_rejected(monkeypatch, capsys, argv):
    monkeypatch.setattr(sys, "stdin", io.StringIO(""))
    monkeypatch.setattr(
        server,
        "make_http_server",
        Mock(side_effect=AssertionError("HTTP server must never start on abbreviated flags")),
    )
    with pytest.raises(SystemExit) as stop:
        server.main(argv)
    assert stop.value.code == 2
    assert "unrecognized arguments" in capsys.readouterr().err


def test_a_missing_allowed_dir_is_reported(monkeypatch, capsys, tmp_path):
    monkeypatch.setattr(sys, "stdin", io.StringIO(""))
    assert server.main(["--allowed-dir", str(tmp_path / "no")]) == 0
    assert "not found" in capsys.readouterr().err


def test_descriptions_promise_no_more_than_the_tools_do():
    srv = server.GenealogyMCPServer()
    said = {tool["name"]: tool["description"] for tool in server.build_tool_definitions()}

    listed = {entry["id"] for entry in srv.dispatch_tool("archives_list_open", {})["archives"]}
    assert {
        "scotlandspeople_uk",
        "archion_de",
        "filae_fr",
        "ancestry",
        "myheritage",
    } <= listed  # these sell credits or subscriptions
    assert "paid sites" in said["archives_list_open"]

    wanted = {"surname": "Example", "birth_year": 1847}
    links = [link["url"] for link in srv.dispatch_tool("archives_build_search_urls", wanted)["urls"]]
    assert any("Example" not in link for link in links)
    assert "start page" in said["archives_build_search_urls"]
    assert any("Example" in link and "1847" not in link for link in links)
    assert "birth_year and location reach only" in said["archives_build_search_urls"]

    # The person has a source, the birth has none: that is not reported.
    text = "0 HEAD\n1 GEDC\n2 VERS 5.5.1\n0 @S1@ SOUR\n1 TITL Census\n0 @I1@ INDI\n1 NAME A /B/\n1 SOUR @S1@\n1 BIRT\n2 DATE 1850\n1 DEAT Y\n0 TRLR\n"
    issues = srv.dispatch_tool("gedcom_validate", {"gedcom_text": text})["issues"]
    assert not [issue for issue in issues if "sourc" in issue["code"] or "citation" in issue["code"]]
    assert "people without any source" in said["gedcom_validate"]


def test_a_wrong_region_or_category_is_an_error_that_names_the_right_ones():
    srv = server.GenealogyMCPServer()
    for name, arguments, right in (
        ("archives_list_open", {"region": "Germany"}, "DE, "),
        ("archives_list_open", {"category": "newspaper"}, "newspapers"),
        ("archives_build_search_urls", {"surname": "Example", "region": "Germany"}, "DE, "),
    ):
        result = srv.handle_request(tool(name, arguments))["result"]
        assert result["isError"] is True and right in result["content"][0]["text"], name
    fields = {t["name"]: t["inputSchema"]["properties"] for t in server.build_tool_definitions()}
    assert "US-OK" in fields["archives_list_open"]["region"]["description"]
    assert "US-OK" in fields["archives_build_search_urls"]["region"]["description"]
    assert "newspapers" in fields["archives_list_open"]["category"]["description"]


def test_an_unknown_person_is_a_failed_call_but_a_tree_with_errors_is_an_answer():
    srv = server.GenealogyMCPServer()
    tree = "0 HEAD\n1 GEDC\n2 VERS 5.5.1\n0 @I1@ INDI\n1 NAME A /B/\n1 BIRT\n2 DATE 1850\n1 DEAT\n2 DATE 1840\n0 TRLR\n"
    for name, field in (("gedcom_trace_lineage", "xref"), ("gedcom_ahnentafel", "xref"), ("gedcom_export_atlas", "root_xref")):
        assert "@I9@" in tool_text(srv, name, {"gedcom_text": tree, field: "@I9@"})
    result = srv.handle_request(tool("gedcom_validate", {"gedcom_text": tree}))["result"]
    assert json.loads(result["content"][0]["text"])["ok"] is False
    assert result["isError"] is False


PERSON = "0 @I1@ INDI\n1 NAME Ann /Example/\n1 BIRT\n2 DATE 1800\n1 DEAT Y\n"


@pytest.mark.parametrize(
    "text", ["C:/Trees/family.ged", "", " \n ", "<html><body>Sign in</body></html>", "Ann Example, born 1800"]
)
def test_a_text_that_is_no_tree_is_refused_and_not_taken_for_an_empty_one(text):
    srv = server.GenealogyMCPServer()
    for name, more in (
        ("gedcom_validate", {}),
        ("gedcom_parse_summary", {}),
        ("gedcom_export_atlas", {}),
        ("gedcom_export_gedcom", {}),
        ("gedcom_search_people", {"query": "Example"}),
        ("gedcom_trace_lineage", {"xref": "@I1@"}),
        ("gedcom_ahnentafel", {"xref": "@I1@"}),
    ):
        assert "holds no GEDCOM records" in (said := tool_text(srv, name, {"gedcom_text": text, **more})), name
        assert "'gedcom_path'" in said
    for good, bad in (("gedcom_text_a", "gedcom_text_b"), ("gedcom_text_b", "gedcom_text_a")):
        assert f"'{bad}' holds no" in tool_text(srv, "gedcom_diff_trees", {good: PERSON, bad: text})
    # Over HTTP there are no file paths, so there is no such advice.
    srv.allow_file_paths = False
    assert "path" not in tool_text(srv, "gedcom_validate", {"gedcom_text": text})


@pytest.mark.parametrize(
    "text", [PERSON, "\ufeff0 HEAD\r\n0 TRLR\r\n", "\n\n  0 HEAD\n0 TRLR", "0 HEAD\r" + PERSON.replace("\n", "\r")]
)
def test_a_part_of_a_tree_is_still_read(text):
    result = server.GenealogyMCPServer().handle_request(tool("gedcom_validate", {"gedcom_text": text}))["result"]
    assert result["isError"] is False


def test_every_tool_has_a_title_for_people():
    # Anthropic's directory asks for it (Software Directory Policy, 5.E), and clients show it in place of the name.
    tools = server.build_tool_definitions(True)
    titles = [tool.get("title", "") for tool in tools]
    assert all(titles) and len(set(titles)) == len(tools) == 20
    assert not any("_" in title or len(title) > 40 for title in titles)
    assert [tool["annotations"].get("title") for tool in tools] == titles


# --- long answers ----------------------------------------------------------------------------------

CHAT_APP_LIMIT = 150_000  # characters per answer in Claude Desktop and claude.ai: claude.com/docs/connectors/building


def made_up_tree(people, place="Kent"):
    """People who died long ago, each with another surname and none with a source. The last one died before the birth."""
    rows = [
        f"0 @I{i}@ INDI\n1 NAME Ann /Example{i}/\n1 BIRT\n2 DATE {1700 + i % 100}\n2 PLAC {place}\n1 DEAT Y\n"
        for i in range(people - 1)
    ]
    last = f"0 @I{people - 1}@ INDI\n1 NAME Zoe /Last/\n1 BIRT\n2 DATE 1850\n1 DEAT\n2 DATE 1840\n"
    return "0 HEAD\n1 GEDC\n2 VERS 5.5.1\n1 CHAR UTF-8\n" + "".join(rows) + last + "0 TRLR\n"


@pytest.mark.parametrize(
    "name, arguments",
    [
        ("gedcom_parse_summary", {"gedcom_text": made_up_tree(2000)}),
        ("gedcom_validate", {"gedcom_text": made_up_tree(2000)}),
        ("gedcom_export_atlas", {"gedcom_text": made_up_tree(2000)}),
        ("gedcom_export_gedcom", {"gedcom_text": made_up_tree(2000)}),
        ("gedcom_search_people", {"gedcom_text": made_up_tree(2000), "query": "Ann"}),
        ("gedcom_diff_trees", {"gedcom_text_a": made_up_tree(2000), "gedcom_text_b": made_up_tree(2000, "Sussex")}),
        ("archives_list_open", {}),
        ("vault_validate_markdown", {}),
    ],
)
def test_an_answer_about_an_ordinary_tree_fits_into_a_chat_app(name, arguments, tmp_path):
    if name == "vault_validate_markdown":
        for i in range(500):
            (tmp_path / f"n{i}.md").write_text(f"---\nid: P{i}\ntype: person\n---\nSee [[Nobody {i}]].\n", encoding="utf-8")
        arguments = {"vault_path": str(tmp_path)}
    srv = server.GenealogyMCPServer()
    srv.negotiated_protocol = "2025-11-25"
    result = srv.handle_request(tool(name, arguments))["result"]
    assert result["isError"] is False
    assert len(json.dumps(result)) < CHAT_APP_LIMIT


def test_the_catalogue_answer_summarises_when_full_and_keeps_every_id():
    srv = server.GenealogyMCPServer()
    srv.negotiated_protocol = "2025-11-25"
    short = srv.handle_request(tool("archives_list_open", {}))["result"]
    assert len(json.dumps(short)) < CHAT_APP_LIMIT
    assert short["structuredContent"] == json.loads(short["content"][0]["text"])
    brief = short["structuredContent"]
    assert brief["summary"] is True and brief["count"] == len(brief["archives"])
    full = srv.handle_request(tool("archives_list_open", {"summary": False}))["result"]
    whole = full["structuredContent"]
    assert "summary" not in whole
    assert [e["id"] for e in brief["archives"]] == [e["id"] for e in whole["archives"]]
    assert "homepage" in whole["archives"][0] and "homepage" not in brief["archives"][0]


def test_explicit_summary_on_a_filtered_slice_does_not_claim_the_list_was_too_long():
    srv = server.GenealogyMCPServer()
    srv.negotiated_protocol = "2025-11-25"
    full = srv.handle_request(tool("archives_list_open", {"region": "AR"}))["result"]["structuredContent"]
    assert "summary" not in full and full["count"] > 0
    asked = srv.handle_request(tool("archives_list_open", {"region": "AR", "summary": True}))["result"]["structuredContent"]
    assert asked["summary"] is True and asked["count"] == full["count"]
    assert "longer than many chat apps" not in asked["summary_note"]
    assert "as requested" in asked["summary_note"]
    assert "summary=false" in asked["summary_note"]
    assert "homepage" not in asked["archives"][0]


def test_a_long_land_transcription_does_not_crowd_out_the_audit():
    srv = server.GenealogyMCPServer()
    srv.negotiated_protocol = "2025-11-25"
    parcel = "1 PROP PLSS: T10N R3E Sec 7\n" + "2 CONT More text in the transcription.\n" * 2500
    tree = made_up_tree(2).replace("0 TRLR", parcel + "0 TRLR")
    result = srv.handle_request(tool("gedcom_validate", {"gedcom_text": tree}))["result"]
    assert len(json.dumps(result)) < CHAT_APP_LIMIT
    report = result["structuredContent"]
    assert report["issues"][0]["code"] == "birth_after_death"
    desc = report["land_events"][0]["legal_land_description"]
    assert desc["section"] == 7 and "raw" not in desc
    assert "open-genealogy validate" in desc["raw_left_out"]


def test_long_lists_can_be_read_part_by_part():
    srv = server.GenealogyMCPServer()
    tree, other = made_up_tree(60), made_up_tree(60, "Sussex")

    first = srv.dispatch_tool("gedcom_validate", {"gedcom_text": tree})
    assert first["issues"][0]["severity"] == "error"  # the last person's: errors come before the rest
    assert first["issue_counts"]["unsourced_individual"] == 60
    assert first["issues_not_shown"] == 60 - 25
    parts = [srv.dispatch_tool("gedcom_validate", {"gedcom_text": tree, "offset": n})["issues"] for n in (0, 25, 50)]
    without_source = [issue["xref"] for part in parts for issue in part if issue["code"] == "unsourced_individual"]
    assert len(without_source) == len(set(without_source)) == 60
    everything = srv.dispatch_tool("gedcom_validate", {"gedcom_text": tree, "limit": 1000})
    assert everything["issues_not_shown"] == 0 and len(everything["issues"]) == sum(first["issue_counts"].values())

    pair = {"gedcom_text_a": tree, "gedcom_text_b": other}
    first = srv.dispatch_tool("gedcom_diff_trees", pair)
    everything = srv.dispatch_tool("gedcom_diff_trees", {**pair, "limit": 1000})
    assert len(first["matched"]) == 25 and set(everything["not_shown"].values()) == {0}
    for name, left_out in first["not_shown"].items():
        assert len(first[name]) + left_out == len(everything[name])
    rest = srv.dispatch_tool("gedcom_diff_trees", {**pair, "offset": 25, "limit": 1000})
    assert first["matched"] + rest["matched"] == everything["matched"]


@pytest.mark.parametrize("bad", [{"limit": 0}, {"limit": 1001}, {"limit": True}, {"offset": -1}, {"offset": "5"}])
def test_a_wrong_part_of_a_list_is_refused(bad):
    srv = server.GenealogyMCPServer()
    srv.negotiated_protocol = "2025-11-25"
    text = tool_text(srv, "gedcom_validate", {"gedcom_text": made_up_tree(3), **bad})
    assert next(iter(bad)) in text and "Unexpected" not in text


def test_a_long_search_text_is_refused():
    # Every word is compared with every person: 29,000 characters and 500 people took 15 seconds.
    srv = server.GenealogyMCPServer()
    srv.negotiated_protocol = "2025-11-25"
    tree = made_up_tree(3)
    assert "200 characters" in tool_text(srv, "gedcom_search_people", {"gedcom_text": tree, "query": "x" * 201})
    assert (
        srv.handle_request(tool("gedcom_search_people", {"gedcom_text": tree, "query": "x" * 200}))["result"]["isError"]
        is False
    )


def test_a_number_that_fits_into_no_float_gets_a_clear_answer():
    srv = server.GenealogyMCPServer()
    srv.negotiated_protocol = "2025-11-25"
    assert "'shared_cm' must be <= 4000" in tool_text(srv, "dna_shared_cm_relationships", {"shared_cm": 10**400})


@pytest.mark.parametrize("broken", ["dispatch_tool", "_answer"])
def test_the_cause_of_an_unexpected_error_goes_to_the_log(monkeypatch, caplog, broken):
    srv = server.GenealogyMCPServer()
    monkeypatch.setattr(srv, broken, lambda *_: 1 / 0)
    answer = json.dumps(srv.handle_request(tool("genealogy_parse_date", {"raw_date": "1850"})))
    assert "Internal" in answer and "ZeroDivisionError" not in answer
    assert "ZeroDivisionError" in caplog.text


def test_a_long_atlas_page_is_left_out_unless_asked_for():
    srv = server.GenealogyMCPServer()
    small, large = {"gedcom_text": made_up_tree(5)}, {"gedcom_text": made_up_tree(500)}
    assert srv.dispatch_tool("gedcom_export_atlas", small)["html"].startswith("<!")
    answer = srv.dispatch_tool("gedcom_export_atlas", large)
    assert "html" not in answer and answer["html_bytes"] > server.MAX_PAGE_CHARS
    assert "open-genealogy export-atlas TREE.ged --output" in answer["html_left_out"]
    assert len(srv.dispatch_tool("gedcom_export_atlas", {**large, "include_html": True})["html"]) > server.MAX_PAGE_CHARS
    refused = srv.dispatch_tool("gedcom_export_atlas", {**small, "include_html": False})
    assert "html" not in refused and "html_left_out" not in refused


def test_remarks_go_into_notes_in_every_ledger():
    """The contract names `notes`, and the library takes it; the schemas of the server have to allow it too."""
    remark = {"notes": "asked the parish"}
    packet = {"verifier_id": "b", "blind": True, "verdict": "confirm", "checked_citations": CLAIM["citations"], **remark}
    for mode, payload in (
        ("claim", {**CLAIM, **remark}),
        ("blind_verify", {"claim": {**CLAIM, "author_id": "a", **remark}, "verifier_packet": packet}),
        ("disambiguate", {**MERGE, "candidate_a": {"birth_year": 1850, "name": "Ann Example", **remark}, **remark}),
    ):
        reply = server.GenealogyMCPServer().handle_request(tool(*audit(mode, payload)))
        assert reply.get("result", {}).get("isError") is False, (mode, reply)
