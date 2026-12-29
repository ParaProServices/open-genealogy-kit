"""Offline GEDCOM export through the public MCP schema, dispatcher and RPC transport."""

import json
from unittest.mock import Mock, patch

import pytest

from open_genealogy import export_gedcom_text, parse_gedcom
from open_genealogy_mcp import server

TOOL = "gedcom_export_gedcom"
SYNTHETIC = """0 HEAD
1 GEDC
2 VERS 5.5.1
0 @LivingAliceSmith@ INDI
1 NAME Alice /Smith/
1 FAMC @F@
1 _ADDRESS Private
0 @P@ INDI
1 NAME Vera /Fiction/
1 BIRT
2 DATE 1890
1 FAMS @F@
1 ASSO @LivingAliceSmith@
2 NOTE AssociationSentinel
1 NOTE From Alice Smith
1 _UNKNOWN Private
0 @F@ FAM
1 WIFE @P@
1 CHIL @LivingAliceSmith@
0 TRLR
"""


def call(srv, **args):
    return srv.handle_request(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": TOOL, "arguments": args},
        }
    )["result"]


def test_export_is_offline_read_only_and_redacted_by_default(tmp_path, monkeypatch):
    srv = server.GenealogyMCPServer()
    srv.negotiated_protocol = "2025-11-25"
    definition = next(t for t in server.build_tool_definitions() if t["name"] == TOOL)
    annotations = definition["annotations"]
    assert annotations["readOnlyHint"] and annotations["idempotentHint"]
    assert not annotations["openWorldHint"] and not annotations["destructiveHint"]
    fields = definition["inputSchema"]["properties"]
    assert fields["redact_living"]["default"] is True
    assert fields["gedcom_version"]["enum"] == ["5.5.1", "7.0"]
    assert fields["max_lifespan"]["minimum"] == 110
    assert not {"output", "output_path", "overwrite"} & fields.keys()
    monkeypatch.chdir(tmp_path)
    with (
        patch("open_genealogy.gedcom_writer.export_gedcom_file", side_effect=AssertionError) as writer,
        patch("open_genealogy.gedcom_writer.os.open", side_effect=AssertionError) as opened,
        patch("socket.create_connection", side_effect=AssertionError) as connection,
    ):
        result = call(srv, gedcom_text=SYNTHETIC)
    assert result["isError"] is False
    writer.assert_not_called()
    opened.assert_not_called()
    connection.assert_not_called()
    assert list(tmp_path.iterdir()) == []
    report = result["structuredContent"]
    assert report == json.loads(result["content"][0]["text"])
    assert report["gedcom"] == export_gedcom_text(parse_gedcom(SYNTHETIC))["gedcom"]
    assert report["version"] == "7.0" and report["redact_living"] is True
    assert report["redacted_individuals"] == 1
    assert report["next_offset"] is None and report["total_chars"] == len(report["gedcom"])
    assert "1 NAME Living" in report["gedcom"] and "1 ASSO @I1@" in report["gedcom"]
    for item in ("Alice", "Smith", "Private", "AssociationSentinel", "_UNKNOWN"):
        assert item not in json.dumps(result)


def test_explicit_opt_out_and_branch_parameters(tmp_path):
    path = tmp_path / "synthetic.ged"
    path.write_bytes(SYNTHETIC.encode())
    srv = server.GenealogyMCPServer(allowed_dirs=(tmp_path,))
    data = srv.dispatch_tool(
        TOOL,
        {
            "gedcom_path": str(path),
            "gedcom_version": "5.5.1",
            "redact_living": False,
            "root_xref": "@P@",
            "direction": "descendants",
            "max_generations": 1,
        },
    )
    assert "2 VERS 5.5.1" in data["gedcom"]
    assert "1 _ADDRESS Private" in data["gedcom"] and "0 @LivingAliceSmith@ INDI" in data["gedcom"]
    assert data["redacted_individuals"] == 0
    branch = srv.dispatch_tool(
        TOOL,
        {
            "gedcom_path": str(path),
            "root_xref": "@P@",
            "direction": "ancestors",
            "reference_year": 2026,
            "max_lifespan": 150,
        },
    )
    assert branch["redacted_individuals"] == branch["counts"]["individuals"] == 1
    assert branch["counts"]["families"] == 0 and "Vera" not in branch["gedcom"]
    assert list(tmp_path.iterdir()) == [path] and path.read_bytes() == SYNTHETIC.encode()
    http = server.GenealogyMCPServer(allow_file_paths=False)
    with pytest.raises(server.InvalidToolParamsError, match="HTTP"):
        http.dispatch_tool(TOOL, {"gedcom_path": str(path)})
    assert http.dispatch_tool(TOOL, {"gedcom_text": SYNTHETIC})["redact_living"]


@pytest.mark.parametrize(
    "field,value",
    [
        ("output_path", "stolen.ged"),
        ("overwrite", True),
        ("gedcom_version", "7"),
        ("max_generations", -1),
        ("max_generations", True),
        ("max_generations", 21),
        ("direction", "all"),
        ("root_xref", " "),
        ("redact_living", "false"),
        ("redact_living", 0),
        ("reference_year", 5000),
        ("max_lifespan", 80),
        ("offset", -2),
        ("offset", False),
        ("gedcom_path", "and-a-second-input.ged"),
    ],
)
def test_bad_parameters_rejected_before_loading_core(field, value):
    loader = Mock(side_effect=AssertionError)
    with pytest.raises(server.InvalidToolParamsError, match=field):
        server.GenealogyMCPServer(core_loader=loader).dispatch_tool(TOOL, {"gedcom_text": SYNTHETIC, field: value})
    loader.assert_not_called()


def test_null_root_xref_matches_omitted_root_xref():
    srv = server.GenealogyMCPServer()
    omitted = srv.dispatch_tool(TOOL, {"gedcom_text": SYNTHETIC})
    explicit_null = srv.dispatch_tool(TOOL, {"gedcom_text": SYNTHETIC, "root_xref": None})
    assert explicit_null == omitted


@pytest.mark.parametrize("version", ["5.5.1", "7.0"])
def test_kin_names_and_nicknames_scrubbed_via_mcp(version):
    srv = server.GenealogyMCPServer()
    input_a = (
        "0 HEAD\n1 GEDC\n2 VERS 5.5.1\n"
        "0 @I1@ INDI\n1 NAME Edgar /Quill/\n1 BIRT\n2 DATE 1900\n1 DEAT Y\n1 FAMS @F1@\n"
        "1 NOTE His daughter Alice lives at 12 Elm Street, Tulsa.\n"
        "0 @I2@ INDI\n1 NAME Alice /Quill/\n1 BIRT\n2 DATE 1995\n1 FAMC @F1@\n"
        "0 @I3@ INDI\n1 NAME Alice /Marsh/\n1 BIRT\n2 DATE 1880\n1 DEAT Y\n"
        "0 @F1@ FAM\n1 HUSB @I1@\n1 CHIL @I2@\n0 TRLR\n"
    )
    input_b = (
        "0 HEAD\n1 GEDC\n2 VERS 5.5.1\n"
        "0 @I1@ INDI\n1 NAME Edgar /Quill/\n1 BIRT\n2 DATE 1900\n1 DEAT Y\n1 FAMS @F1@\n"
        "1 NOTE His son Bill lives at 12 Elm Street, Tulsa.\n"
        "0 @I2@ INDI\n1 NAME William /Quill/\n1 BIRT\n2 DATE 1995\n1 FAMC @F1@\n"
        "0 @F1@ FAM\n1 HUSB @I1@\n1 CHIL @I2@\n0 TRLR\n"
    )
    out_a = srv.dispatch_tool(TOOL, {"gedcom_text": input_a, "gedcom_version": version})["gedcom"]
    assert "12 Elm Street" not in out_a and "Tulsa" not in out_a and "His daughter Alice" not in out_a
    assert "1 NAME Edgar /Quill/" in out_a and "1 NAME Alice /Marsh/" in out_a
    out_b = srv.dispatch_tool(TOOL, {"gedcom_text": input_b, "gedcom_version": version})["gedcom"]
    assert "12 Elm Street" not in out_b and "Tulsa" not in out_b and "Bill" not in out_b and "William" not in out_b
    assert "1 NAME Edgar /Quill/" in out_b


def test_unknown_root_is_a_generic_error_and_never_echoes_an_identifier():
    result = call(server.GenealogyMCPServer(), gedcom_text=SYNTHETIC, root_xref="@PrivateUnknown@")
    assert result["isError"] is True and "root_xref" in json.dumps(result)
    assert "PrivateUnknown" not in json.dumps(result)


@pytest.mark.parametrize("unit", ['β"🦉\\', '"\\', "\t", "a"], ids=["unicode", "escapes", "tabs", "letters"])
def test_pages_bound_escaped_unicode_and_reassemble_exactly(unit):
    text = SYNTHETIC.replace("1 _UNKNOWN Private", "1 NOTE " + unit * (80000 // len(unit)))
    expected = export_gedcom_text(parse_gedcom(text), redact_living=False)["gedcom"]
    srv = server.GenealogyMCPServer()
    srv.negotiated_protocol = "2025-11-25"
    offset = 0
    chunks = []
    while offset is not None:
        result = call(srv, gedcom_text=text, redact_living=False, offset=offset)
        assert result["isError"] is False
        assert len(json.dumps(result)) < 150000
        assert len(json.dumps(result["content"][0]["text"])) <= server.MAX_PAGE_CHARS
        assert len(json.dumps(result["structuredContent"])) <= server.MAX_PAGE_CHARS
        chunk = result["structuredContent"]
        assert chunk["offset"] == offset and chunk["total_chars"] == len(expected)
        assert 0 < len(chunk["gedcom"]) <= server.MAX_PAGE_CHARS
        assert chunk["next_offset"] in (None, offset + len(chunk["gedcom"]))
        chunks.append(chunk["gedcom"])
        offset = chunk["next_offset"]
    assert len(chunks) > 1 and "".join(chunks) == expected
    assert call(srv, gedcom_text=SYNTHETIC, offset=10000)["isError"]


def test_large_warning_counts_remain_exact_and_bounded():
    text = (
        "0 HEAD\n"
        + "".join(f"0 @Name{i}@ INDI\n1 DEAT Y\n1 _UNLISTED secret\n1 UNLISTED secret\n" for i in range(1500))
        + "0 TRLR\n"
    )
    result = server.GenealogyMCPServer().dispatch_tool(TOOL, {"gedcom_text": text})
    stripped = [w for w in result["warnings"] if w["code"] == "stripped_tags"]
    assert sum(w["count"] for w in stripped) == 3000
    assert len(json.dumps(result, indent=2)) <= server.MAX_PAGE_CHARS
    assert "secret" not in json.dumps(result) and "@Name" not in json.dumps(result)
