"""Read-only by default MCP server for open-genealogy-kit (stdio default + optional stateless --http).

Pure Python 3.11+ stdlib implementation of MCP JSON-RPC 2.0. Protocol versions 2025-11-25, 2025-06-18,
2025-03-26 and 2024-11-05 (with an `initialize` handshake) and 2026-07-28 (without one):
- 19 offline read-only tools (zero network I/O, living-person redaction enabled by default).
- Three read tools for one operator-selected database with `--workspace` over stdio.
- Proposal staging only with the additional `--enable-workspace-proposals` flag. No review tools.
- 1 opt-in public-archive query tool (`archives_query_public`) registered ONLY when `--online`
  is explicitly passed at server startup.
- Exposes bundled Agent Skills over MCP resources (`skill://<name>/SKILL.md`).
- Hardened file boundary: `gedcom_path` and `vault_path` disabled in `--http` mode; `stdio` mode
  enforces regular files, no symlinks, no Windows network paths, bounded reads, `0 HEAD` GEDCOM
  header check, and optional `--allowed-dir` allowlist.
- Hardened Streamable HTTP: validates `Host`, `Origin`, `Content-Type`, `Accept`, and body size;
  one deadline per request, and a cap on open connections.
"""

from __future__ import annotations

import argparse
import base64
import collections
import contextlib
import copy
import importlib.resources as importlib_resources
import inspect
import io
import json
import logging
import math
import os
import re
import socket
import socketserver
import stat
import sys
import threading
import time
from collections.abc import Callable, Iterable, Mapping
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import TYPE_CHECKING, Any, TypedDict

from open_genealogy_mcp import __version__

LOG = logging.getLogger(__name__)  # goes to stderr

# Versions that begin with "initialize"; the first one is offered to a client that asks for an unknown one.
SUPPORTED_PROTOCOL_VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
# Versions without a handshake: every request states its version and the client's abilities in params._meta.
STATELESS_PROTOCOL_VERSIONS = ("2026-07-28",)
ALL_PROTOCOL_VERSIONS = STATELESS_PROTOCOL_VERSIONS + SUPPORTED_PROTOCOL_VERSIONS
META_VERSION = "io.modelcontextprotocol/protocolVersion"
META_CAPABILITIES = "io.modelcontextprotocol/clientCapabilities"
SERVER_INFO = {"name": "open-genealogy-mcp", "version": __version__}
CAPABILITIES = {"tools": {"listChanged": False}, "resources": {"subscribe": False, "listChanged": False}}
CACHE_HINTS = {"ttlMs": 300_000, "cacheScope": "public"}  # tools and skills are the same for every user
MAX_HTTP_BODY_BYTES = 1_048_576  # 1 MiB
MAX_GEDCOM_BYTES = 10_485_760  # 10 MiB
MAX_STDIO_LINE_BYTES = MAX_GEDCOM_BYTES + 1_048_576
MAX_BATCH_ITEMS = 50
MAX_QUERY_CHARS = 200  # the search compares every word with every person
# Claude Desktop and claude.ai take about 150,000 characters per answer (claude.com/docs/connectors/building),
# and newer protocol versions carry each answer twice, as text and as structuredContent.
MAX_PAGE_CHARS = 70_000
HTTP_SOCKET_TIMEOUT_S = 15.0  # for reading one whole request, and again for sending the answer
HTTP_LINGER_S = 1.0
HTTP_MAX_CONCURRENT = 32
ALLOWED_GEDCOM_SUFFIXES = frozenset({".ged", ".gedcom"})
LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
WILDCARD_HOSTS = frozenset({"", "0.0.0.0", "::"})
_GEDCOM_RECORD_RE = re.compile(r"^[\ufeff \t]*0[ \t]+(?:@[^@\r\n]+@[ \t]+)?[A-Z_]", re.IGNORECASE | re.MULTILINE)
_HOST_PORT_RE = re.compile(r"(\[[0-9a-f:.]+\]|[^\s/@:\[\]?#\\]+)(?::[0-9]{1,5})?", re.IGNORECASE)


def _one_of(*values: str, **more: Any) -> dict[str, Any]:
    return {"type": "string", "enum": list(values), **more}


def _object(fields: dict[str, Any], **more: Any) -> dict[str, Any]:
    return {"type": "object", "properties": fields, "additionalProperties": False, **more}


def _list_part(entries: str) -> dict[str, Any]:
    return {
        "limit": {
            "type": "integer",
            "minimum": 1,
            "maximum": 1000,
            "default": 25,
            "description": f"List at most this many {entries}.",
        },
        "offset": {"type": "integer", "minimum": 0, "default": 0, "description": f"Skip this many {entries} first."},
    }


# The fields inside ledgers, claims and logs. A name that was skipped would change the answer: with "disagreements" for
# "discrepancies", a claim that the verifier doubts would be accepted. The library reads the text "false" as true. So the input schemas name the fields, and _check_value refuses other names and wrong values.
_TEXT: dict[str, Any] = {"type": "string"}
_TEXTS: dict[str, Any] = {"type": "array", "items": _TEXT}
_STATUS = _one_of("verified", "documented", "strongly_supported", "likely", "candidate", "disputed")
ASSERTION_FIELDS: dict[str, Any] = {
    "claim_type": {
        "type": "string",
        "description": "Kind of fact, such as birth_date. Values are compared within one claim_type.",
    },
    "value": {"type": "string", "description": "The stated fact, such as 12 MAY 1850."},
    "citation": _TEXT,
    "source_type": _one_of("original", "derivative", "authored"),
    "information_type": _one_of("primary", "secondary", "undetermined"),
    "evidence_type": _one_of("direct", "indirect", "negative"),
    "analysis": {"type": "string", "description": "The researcher's notes on this statement."},
    "source_id": {"type": "string", "description": "The same id for all statements from one source."},
    "repository": {"type": "string", "description": "Archive, library or website holding the record."},
    "collection": {"type": "string", "description": "Record group, series or collection name."},
    "page": {"type": "string", "description": "Page, folio, sheet, film or entry locator."},
    "derived_from": {
        "type": "string",
        "description": "source_id of the record that this index, transcript or abstract was made from.",
    },
    "resolved": {
        "type": "boolean",
        "description": "True if a conflict with another value is settled; needs resolution_rationale and resolution_source_ids.",
    },
    "resolution_rationale": _TEXT,
    "resolution_source_ids": {
        **_TEXTS,
        "description": "Non-authored ledger source_ids supporting the conflict resolution.",
    },
    "is_namesake_link": {
        "type": "boolean",
        "description": "True if the statement joins two records of one name to one person.",
    },
}
SEARCH_FIELDS: dict[str, Any] = {
    "repository": {"type": "string", "description": "Archive, library or website."},
    "collection": _TEXT,
    "query": {"type": "string", "description": "What was searched for, so that two searches can be told apart."},
    "date_range": {"type": "string", "description": "Years or date span searched (required for negative searches)."},
    "years": {"type": "string", "description": "Alternate year span field for negative search scope."},
    "name_forms": {**_TEXTS, "description": "Name spelling variants searched."},
    "forms": {**_TEXTS, "description": "Alternate name-variants list."},
    "result": _one_of("positive", "negative"),
}
CLAIM_FIELDS: dict[str, Any] = {
    "claim_id": _TEXT,
    "status": _STATUS,
    "basis": _one_of(
        "primary_record",
        "multi_source_corroborated",
        "dna_plus_documentary",
        "dna_only",
        "derivative_index",
        "oral_history",
        "inferred",
        "unverified",
    ),
    "parent_kind": _one_of(
        "biological",
        "adoptive",
        "step",
        "foster",
        "guardianship",
        "unknown",
        description="For a parent-child claim. Left out, it counts as biological.",
    ),
    "citations": _TEXTS,
    "author_id": {"type": "string", "description": "Who made the claim. Needed for blind_verify."},
    "notes": _TEXT,
}
VERIFIER_FIELDS: dict[str, Any] = {
    "verifier_id": {"type": "string", "description": "Who checked the claim. Must not be its author."},
    "blind": {
        "type": "boolean",
        "description": "True if the verifier read the citations without knowing the author's conclusion.",
    },
    "verdict": _one_of("confirm", "downgrade", "dispute"),
    "recommended_status": _STATUS,
    "checked_citations": {**_TEXTS, "description": "Citations of the claim that the verifier has read."},
    "discrepancies": {**_TEXTS, "description": "What does not agree with the claim."},
    "model_family": {
        "type": "string",
        "description": "Optional verifier model family recorded for cross-family audit trail.",
    },
    "notes": _TEXT,
}
_WHEN = {"type": "string", "description": "A year or a GEDCOM date, such as 1850 or BET 1849 AND 1851."}
CANDIDATE_FIELDS: dict[str, Any] = {"birth_year": _WHEN, "death_year": _WHEN, "name": _TEXT, "notes": _TEXT}
_CANDIDATE = _object(
    CANDIDATE_FIELDS, description="The tool compares these dates. State all else as a matching or conflicting fact."
)
NAMESAKE_FIELDS: dict[str, Any] = {
    "candidate_a": _CANDIDATE,
    "candidate_b": _CANDIDATE,
    "matching_facts": {**_TEXTS, "description": "Facts that agree, besides the name. same_person needs at least 2."},
    "conflicting_facts": _TEXTS,
    "conflict_explanation": {"type": "string", "description": "Why the two can be one person in spite of the conflicts."},
    "ruling": _one_of("same_person", "distinct", "unresolved", default="unresolved"),
    "notes": _TEXT,
}
COVERAGE_FIELDS: dict[str, Any] = {
    "archive_id": _TEXT,
    "collection": _TEXT,
    "query": {"type": "string", "description": "What was searched for."},
    "date_range": _TEXT,
    "status": _one_of("exhausted", "partial", "not_searched", "blocked_access", "blocked_paywall", default="not_searched"),
    "hits": {
        "type": "integer",
        "minimum": 0,
        "default": 0,
        "description": "Records found. Left out, the search counts as one without hits.",
    },
    "notes": _TEXT,
}
_REGION: dict[str, Any] = {
    "type": "string",
    "description": "Code in the catalogue: a country such as US, UK or DE, or a state such as US-OK. Worldwide archives always come along.",
}
LAND_FIELDS = {
    "surname": "Surname to look for in the GLO name field.",
    "given_name": "Given name to include with the surname.",
    "state": "Two-letter US state code, e.g. OK. Required for county and PLSS filters.",
    "county": "County name as listed in GLO.",
    "township": "PLSS township with direction, e.g. 10N or 0100N.",
    "range": "PLSS range with direction, e.g. 3E or 0030E.",
    "meridian": "Two-digit GLO meridian code.",
    "date_from": "First date, YYYY or YYYY-MM-DD.",
    "date_to": "Last date, YYYY or YYYY-MM-DD.",
    "nation": "For the Oklahoma Dawes index, Cherokee, Chickasaw, Choctaw, Creek or Seminole.",
    "dawes_roll": "Approved Dawes enrollment number for a Five Tribes land allotment jacket.",
}
# source_type: the fields a citation needs [and further ones it can use]
CITATION_FIELDS = {
    "census": "year, country, state, county, household, page_or_sheet, repository [schedule, township, enumeration_district, dwelling_family]",
    "vital": "record_type, subject, date, place, repository [certificate_number]",
    "probate": "decedent, court, county_state, date, volume_or_packet, repository",
    "land": "grantor_or_patentee, record_type, county_state, date, book_page_or_patent_no, repository "
    "[grantee, land_office, certificate_number, legal_land_description, authority]",
    "military": "soldier, conflict_or_unit, record_type, series, repository [file_number]",
    "dawes_roll": "enrollee, nation, roll_category, roll_number, census_card, repository [record_type]",
    "newspaper": "article_title, newspaper, city_state, date, page_column",
    "cemetery": "deceased, cemetery, place, observed [marker_dates, memorial_id]",
    "church": "event_type, subject, church_name, place, date, repository [register_title, page_or_entry]",
    "online_database": "database_title, website, url, access_date, entry_detail [original_source]",
}


class UnknownToolError(Exception):
    """Raised when an MCP client invokes an unregistered tool name."""


class InvalidToolParamsError(Exception):
    """Raised when tool arguments violate required fields, types, or bounds."""


class _RpcError(Exception):
    """A request that gets a JSON-RPC error as its answer, and over HTTP this status."""

    def __init__(self, code: int, message: str, data: Any = None, status: int = HTTPStatus.OK) -> None:
        super().__init__(message)
        self.code, self.data, self.status = code, data, status


def _unsupported_version(requested: str) -> _RpcError:
    data = {"supported": list(ALL_PROTOCOL_VERSIONS), "requested": requested[:100]}
    return _RpcError(-32022, "Unsupported protocol version", data, HTTPStatus.BAD_REQUEST)


def _error_reply(req_id: Any, code: int, message: str, data: Any = None) -> dict[str, Any]:
    error = {"code": code, "message": message}
    return {"jsonrpc": "2.0", "id": req_id, "error": error if data is None else {**error, "data": data}}


def _is_request_id(value: Any) -> bool:
    """MCP ids are strings or integers; null, true, 1.5, lists and objects are not."""
    if isinstance(value, float):
        return value.is_integer()
    return isinstance(value, (str, int)) and not isinstance(value, bool)


def _parse_json(text: str) -> Any:
    """json.loads for untrusted text: whatever is wrong with it, the caller gets a ValueError."""
    text.encode("utf-8")  # fails for input bytes that were not UTF-8
    try:
        return json.loads(text)
    except RecursionError as exc:
        raise ValueError("JSON is nested too deeply") from exc


def _decode_header(value: str | None) -> str | None:
    """Undo the =?base64?...?= form that clients use for text that does not fit into an HTTP header."""
    if value is None or not (value.startswith("=?base64?") and value.endswith("?=")):
        return value
    try:
        return base64.b64decode(value[9:-2], validate=True).decode("utf-8")
    except ValueError:
        return None


def _object_or_empty(value: object) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _versions_named_in(payload: Any) -> list[str]:
    """Every protocol version the body itself names: of a lone message, or of each entry of a batch.

    A batch has no single request to read, so reading one left every entry of a batch unexamined. The
    caller compares each of these with the header and so has to see them all, not the first.
    """
    named: list[str] = []
    for item in payload if isinstance(payload, list) else [payload]:
        if not isinstance(item, dict):
            continue
        params = _object_or_empty(item.get("params"))
        meta = _object_or_empty(params.get("_meta"))
        stated = meta.get(META_VERSION)
        if isinstance(stated, str):
            named.append(stated)
    return named


def _to_wire(message: Any) -> bytes:
    """One line of UTF-8 JSON. Half characters (lone surrogates) have no UTF-8 form and become '?'."""
    return json.dumps(message, ensure_ascii=False, allow_nan=False).encode("utf-8", errors="replace")


def _load_core() -> dict[str, Any]:
    """Import open_genealogy core modules lazily so schema inspection works cleanly."""
    import open_genealogy
    from open_genealogy import (
        ahnentafel,
        archives,
        atlas,
        citations,
        dna,
        epistemic,
        gedcom,
        gedcom_writer,
        gps,
        privacy,
        vault_validator,
    )

    return {
        "gedcom": gedcom,
        "gedcom_writer": gedcom_writer,
        "privacy": privacy,
        "gps": gps,
        "dna": dna,
        "citations": citations,
        # A previously installed 0.1.1 kit still supports the other tools.
        "land_records": getattr(open_genealogy, "land_records", None),
        "archives": archives,
        "ahnentafel": ahnentafel,
        "atlas": atlas,
        "epistemic": epistemic,
        "vault_validator": vault_validator,
    }


def _require_bool(val: Any, field: str) -> bool:
    if not isinstance(val, bool):
        raise InvalidToolParamsError(f"'{field}' must be a boolean.")
    return val


def _whole(val: Any) -> Any:
    """JSON Schema counts 5.0 as an integer, and some clients send every number in this form."""
    return int(val) if isinstance(val, float) and val.is_integer() else val


def _require_int(val: Any, field: str, minimum: int | None = None, maximum: int | None = None) -> int:
    val = _whole(val)
    if isinstance(val, bool) or not isinstance(val, int):
        raise InvalidToolParamsError(f"'{field}' must be an integer.")
    if minimum is not None and val < minimum:
        raise InvalidToolParamsError(f"'{field}' must be >= {minimum}.")
    if maximum is not None and val > maximum:
        raise InvalidToolParamsError(f"'{field}' must be <= {maximum}.")
    return val


def _part_of_lists(args: dict[str, Any]) -> slice:
    offset = _require_int(args.get("offset", 0), "offset", 0)
    return slice(offset, offset + _require_int(args.get("limit", 25), "limit", 1, 1000))


def _shorten_issues(report: dict[str, Any], part: slice) -> dict[str, Any]:
    """Keep a part of the issues of each code, errors first, and count what is there and what is left out."""
    found = report.get("issues", [])
    by_code: dict[str, list[Any]] = {}
    for issue in sorted(found, key=lambda issue: issue["severity"] != "error"):
        by_code.setdefault(issue["code"], []).append(issue)
    shown = [issue for issues in by_code.values() for issue in issues[part]]
    if events := report.get("land_events"):
        page = events[part]
        remaining = MAX_PAGE_CHARS - len(json.dumps(shown, indent=2))
        for i, event in enumerate(page):
            # A single continued note can be longer than a chat app's entire reply.
            size = len(json.dumps(event, indent=2))
            if size > remaining:
                desc = dict(event["legal_land_description"])
                desc.pop("raw")
                desc["raw_left_out"] = "For the full transcription use open-genealogy validate TREE.ged."
                page[i] = {**event, "legal_land_description": desc}
                size = len(json.dumps(page[i], indent=2))
            remaining -= size
        report = {**report, "land_events": page, "land_events_not_shown": len(events) - len(page)}
    return {
        **report,
        "issue_counts": {code: len(issues) for code, issues in by_code.items()},
        "issues": shown,
        "issues_not_shown": len(found) - len(shown),
    }


def _reference_year(args: dict[str, Any]) -> int | None:
    year = args.get("reference_year")
    return None if year is None else _require_int(year, "reference_year", 1800, 2200)


def _export_page(report: dict[str, Any], offset: int) -> dict[str, Any]:
    """Keep JSON escaping and warnings inside the page budget. Offsets always count Unicode characters."""
    text = report.pop("gedcom")
    if offset > len(text):
        raise ValueError("offset is beyond the end of the export.")
    if len(report["warnings"]) > 50:
        # A file can have a separate warning for each individual. Preserve every count.
        grouped: dict[str, dict[str, Any]] = {}
        for warning in report["warnings"]:
            total = grouped.setdefault(warning["code"], {**warning, "xref": "", "count": 0})
            total["count"] += warning["count"]
        report["warnings"] = list(grouped.values())
    # MCP embeds the pretty-printed JSON as a string, escaping quotes and
    # backslashes a second time. Bound that copy, which is larger than the
    # structured one. Reserve space for the longest possible offset.
    report.update(offset=offset, total_chars=len(text), next_offset=None, gedcom="")
    budget = MAX_PAGE_CHARS - len(json.dumps(json.dumps(report, indent=2))) - len(str(len(text)))

    def fits(end: int) -> bool:
        return len(json.dumps(json.dumps(text[offset:end]))) <= budget

    end = min(len(text), offset + budget)
    if not fits(end):
        low, high = offset, end - 1
        while low < high:
            mid = (low + high + 1) // 2
            if fits(mid):
                low = mid
            else:
                high = mid - 1
        end = low
    if end <= offset and offset < len(text):
        raise ValueError("The export report exceeds the page limit.")
    return {**report, "gedcom": text[offset:end], "next_offset": end if end < len(text) else None}


def _require_number(val: Any, field: str, minimum: float | None = None, maximum: float | None = None) -> float:
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        raise InvalidToolParamsError(f"'{field}' must be a number.")
    if isinstance(val, float) and not math.isfinite(val):
        raise InvalidToolParamsError(f"'{field}' must be a finite number.")
    if minimum is not None and val < minimum:
        raise InvalidToolParamsError(f"'{field}' must be >= {minimum}.")
    if maximum is not None and val > maximum:
        raise InvalidToolParamsError(f"'{field}' must be <= {maximum}.")
    return float(val)  # last, because a whole number of 400 digits does not fit into a float


def _require_str(val: Any, field: str, allow_empty: bool = False) -> str:
    if not isinstance(val, str):
        raise InvalidToolParamsError(f"'{field}' must be a string.")
    if not allow_empty and not val.strip():
        raise InvalidToolParamsError(f"'{field}' must be a non-empty string.")
    return val


def _check_allowed_keys(args: dict[str, Any], allowed: Iterable[str], inside: str = "") -> None:
    extra = sorted(set(args) - set(allowed))
    if extra:
        hint = f". '{inside}' takes: {', '.join(allowed)}" if inside else ""
        raise InvalidToolParamsError(f"Unexpected parameter(s): {', '.join(extra)}{hint}")


_JSON_TYPES: dict[str, Any] = {"string": (str, int, float), "integer": int, "boolean": bool, "array": list, "object": dict}


def _check_value(value: Any, schema: dict[str, Any], where: str) -> Any:
    """Refuse what the schema of a ledger, claim or log does not allow, and return the value for the library. As there,
    a number may stand for text, fixed words may have capitals, and null is the same as a field left out."""
    kind = schema["type"]
    if value is None:
        return None
    value = _whole(value)
    if not isinstance(value, _JSON_TYPES[kind]) or (isinstance(value, bool) and kind != "boolean"):
        raise InvalidToolParamsError(f"'{where}' must be of type {kind}.")
    if "enum" in schema and str(value).strip().lower() not in schema["enum"]:
        raise InvalidToolParamsError(f"'{where}' must be one of: {', '.join(schema['enum'])}.")
    if kind == "array":
        return [_check_value(item, schema["items"], f"{where}[{n}]") for n, item in enumerate(value)]
    if kind == "object":
        fields = schema["properties"]
        if schema.get("additionalProperties") is False:
            _check_allowed_keys(value, fields, where)
        return {
            name: _check_value(item, fields[name], f"{where}.{name}") if name in fields else item
            for name, item in value.items()
        }
    return value


def _resolve_client_path(raw_path: str, field: str, allowed_dirs: tuple[Path, ...]) -> Path:
    """Find the real file or folder behind a path that the client sent.

    The error texts never show a path of this computer, and with --allowed-dir they are the same for a
    missing target and for one outside, so a client cannot use them to look around on the disk.
    """
    if "\0" in raw_path:
        raise ValueError(f"'{field}' is not a valid path.")
    try:
        path = Path(raw_path).expanduser()
    except RuntimeError as exc:
        raise ValueError(f"'{field}' names a home folder that does not exist.") from exc
    # Windows signs in to a server as soon as a \\server\share path is looked at, so decide before looking.
    # Such a path can also be written as \??\UNC\server\share.
    written = Path(os.path.normpath(path))
    elsewhere = os.name == "nt" and str(written).startswith(("\\\\", "\\??\\"))
    if elsewhere and not any(written.is_relative_to(d) for d in allowed_dirs):
        raise ValueError(f"'{field}' is a network or device path; only one inside an --allowed-dir folder is permitted.")
    real = Path(os.path.realpath(path))
    if allowed_dirs and not any(real.is_relative_to(d) for d in allowed_dirs):
        raise ValueError(f"'{field}' was not found inside the configured --allowed-dir folders.")
    if path.is_symlink():
        raise ValueError(f"Symlinks are not permitted for '{field}'.")
    if not real.exists():
        raise ValueError(f"'{field}' was not found.")
    return real


def _read_regular_gedcom_file(raw_path: str, allowed_dirs: tuple[Path, ...] = (), field: str = "gedcom_path") -> str:
    """Safely read a regular .ged/.gedcom file without symlink/pseudo-file bypasses."""
    resolved = _resolve_client_path(raw_path, field, allowed_dirs)
    if resolved.suffix.lower() not in ALLOWED_GEDCOM_SUFFIXES:
        raise ValueError("GEDCOM file must have a .ged or .gedcom extension.")

    # O_NONBLOCK: opening a named pipe must not wait for somebody to write into it.
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0)
    fd = os.open(str(resolved), flags)
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise ValueError("GEDCOM path must refer to a regular file.")
        chunks: list[bytes] = []
        total = 0
        while True:
            chunk = os.read(fd, 65536)
            if not chunk:
                break
            total += len(chunk)
            if total > MAX_GEDCOM_BYTES:
                raise ValueError(f"GEDCOM file exceeds maximum size of {MAX_GEDCOM_BYTES} bytes.")
            chunks.append(chunk)
    finally:
        os.close(fd)

    from open_genealogy.gedcom import decode_gedcom

    text = decode_gedcom(b"".join(chunks))
    first_nonempty = next((ln.strip() for ln in text.splitlines() if ln.strip()), "")
    if not re.match(r"^0\s+HEAD\b", first_nonempty):
        raise ValueError("File does not begin with a valid GEDCOM '0 HEAD' header.")
    return text


def _read_gedcom_input(
    arguments: dict[str, Any],
    *,
    text_key: str = "gedcom_text",
    path_key: str = "gedcom_path",
    allow_file_paths: bool = True,
    allowed_dirs: tuple[Path, ...] = (),
) -> str:
    """Read GEDCOM text from inline string or local file path (read-only, size-capped)."""
    raw_text = arguments.get(text_key)
    raw_path = arguments.get(path_key)
    if raw_text is not None and raw_path is not None:
        raise InvalidToolParamsError(f"Provide either '{text_key}' or '{path_key}', not both.")
    if raw_text is not None:
        if not isinstance(raw_text, str):
            raise InvalidToolParamsError(f"'{text_key}' must be a string.")
        if len(raw_text.encode("utf-8")) > MAX_GEDCOM_BYTES:
            raise ValueError(f"'{text_key}' exceeds maximum size of {MAX_GEDCOM_BYTES} bytes.")
        if not _GEDCOM_RECORD_RE.search(raw_text):
            # A path or a web page would pass for an empty tree: no errors in it, and nobody found.
            hint = f" For a file, give its path in '{path_key}'." if allow_file_paths else ""
            raise ValueError(f"'{text_key}' holds no GEDCOM records, such as '0 HEAD' or '0 @I1@ INDI'.{hint}")
        return raw_text
    if raw_path is not None:
        if not allow_file_paths:
            raise InvalidToolParamsError(f"'{path_key}' is disabled in HTTP mode; supply '{text_key}' instead.")
        if not isinstance(raw_path, str) or not raw_path.strip():
            raise InvalidToolParamsError(f"'{path_key}' must be a non-empty file path.")
        return _read_regular_gedcom_file(raw_path, allowed_dirs=allowed_dirs, field=path_key)
    raise InvalidToolParamsError(f"Either '{text_key}' or '{path_key}' is required.")


def _find_dev_skills_dir() -> Path | None:
    """Bounded monorepo fallback for editable/dev installs (never walks above repo root)."""
    here = Path(__file__).resolve()
    # Expected layout: <repo>/packages/open-genealogy-mcp/src/open_genealogy_mcp/server.py
    if len(here.parents) >= 5:
        repo_root = here.parents[4]
        if (repo_root / "plugin.json").is_file():
            cand = repo_root / "skills"
            if cand.is_dir() and any(cand.glob("*/SKILL.md")):
                return cand
    return None


def _list_skill_resources() -> list[dict[str, Any]]:
    slugs: set[str] = set()
    try:
        pkg_skills = importlib_resources.files("open_genealogy_mcp").joinpath("skills")
        if pkg_skills.is_dir():
            for entry in pkg_skills.iterdir():
                if entry.is_dir() and entry.joinpath("SKILL.md").is_file():
                    slugs.add(entry.name)
    except Exception:
        pass

    if not slugs:
        dev_dir = _find_dev_skills_dir()
        if dev_dir is not None:
            for skill_md in dev_dir.glob("*/SKILL.md"):
                slugs.add(skill_md.parent.name)

    return [
        {
            "uri": f"skill://{slug}/SKILL.md",
            "name": slug,
            "description": f"Genealogy agent skill instructions for {slug}",
            "mimeType": "text/markdown",
        }
        for slug in sorted(slugs)
    ]


def _read_skill_resource(uri: str) -> dict[str, Any] | None:
    if not uri.startswith("skill://") or not uri.endswith("/SKILL.md"):
        return None
    slug = uri[len("skill://") : -len("/SKILL.md")]
    if not slug or not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,63}", slug):
        return None

    try:
        pkg_file = importlib_resources.files("open_genealogy_mcp").joinpath("skills", slug, "SKILL.md")
        if pkg_file.is_file():
            return {
                "uri": uri,
                "mimeType": "text/markdown",
                "text": pkg_file.read_text(encoding="utf-8"),
            }
    except Exception:
        pass

    dev_dir = _find_dev_skills_dir()
    if dev_dir is None:
        return None
    target = (dev_dir / slug / "SKILL.md").resolve()
    if not target.is_relative_to(dev_dir.resolve()) or not target.is_file():
        return None
    return {
        "uri": uri,
        "mimeType": "text/markdown",
        "text": target.read_text(encoding="utf-8"),
    }


def _offline_annotations() -> dict[str, Any]:
    return {
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": False,
    }


def _online_annotations() -> dict[str, Any]:
    return {
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": True,
    }


def build_tool_definitions(
    allow_online: bool = False,
    *,
    include_workspace: bool = False,
    enable_workspace_proposals: bool = False,
) -> list[dict[str, Any]]:
    """Return default tools and just the optional capabilities enabled for this transport."""
    tools: list[dict[str, Any]] = [
        {
            "name": "gedcom_parse_summary",
            "title": "Summarize a family tree",
            "description": "Parse a GEDCOM 5.5.1 or 7.0 file/text and return counts, version, top surnames (non-living), and privacy-redacted sample overview (offline, read-only).",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "gedcom_text": {"type": "string", "description": "Raw GEDCOM content."},
                    "gedcom_path": {"type": "string", "description": "Local path to a .ged file (stdio mode only)."},
                    "redact_living": {
                        "type": "boolean",
                        "default": True,
                        "description": "Redact likely living individuals (default true).",
                    },
                    "reference_year": {
                        "type": "integer",
                        "minimum": 1800,
                        "maximum": 2200,
                        "description": "Reference year for 110-year living-person rule.",
                    },
                },
                "additionalProperties": False,
            },
            "annotations": _offline_annotations(),
        },
        {
            "name": "gedcom_validate",
            "title": "Check a family tree for errors",
            "description": "Validate GEDCOM structure, XREFs, parent/child cycles, impossible ages/dates, duplicate candidates, and people without any source. Includes land_events for legal descriptions on PROP and RESI (offline, read-only, living-redacted by default).",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "gedcom_text": {"type": "string"},
                    "gedcom_path": {"type": "string"},
                    "redact_living": {"type": "boolean", "default": True},
                    "reference_year": {"type": "integer", "minimum": 1800, "maximum": 2200},
                    **_list_part("issues of each code and land events"),
                },
                "additionalProperties": False,
            },
            "annotations": _offline_annotations(),
        },
        {
            "name": "gedcom_trace_lineage",
            "title": "Trace ancestors or descendants",
            "description": "Trace ancestors (with Ahnentafel numbers & brick-wall leaves) or descendants from an individual XREF (offline, living-redacted by default).",
            "inputSchema": {
                "type": "object",
                "required": ["xref"],
                "properties": {
                    "gedcom_text": {"type": "string"},
                    "gedcom_path": {"type": "string"},
                    "xref": {"type": "string", "description": "Individual XREF id, e.g. @I1@."},
                    "direction": {"type": "string", "enum": ["ancestors", "descendants", "both"], "default": "ancestors"},
                    "max_generations": {"type": "integer", "minimum": 1, "maximum": 20, "default": 8},
                    "redact_living": {"type": "boolean", "default": True},
                    "reference_year": {"type": "integer", "minimum": 1800, "maximum": 2200},
                },
                "additionalProperties": False,
            },
            "annotations": _offline_annotations(),
        },
        {
            "name": "gedcom_ahnentafel",
            "title": "Number the ancestors of a person",
            "description": "Build a backward-only Ahnentafel ancestor tracker with pedigree-collapse detection, brick-wall priority queue, and conservative evidence status (proposed / source_backed; never auto-verified) (offline, living-redacted by default).",
            "inputSchema": {
                "type": "object",
                "required": ["xref"],
                "properties": {
                    "gedcom_text": {"type": "string"},
                    "gedcom_path": {"type": "string"},
                    "xref": {"type": "string", "description": "Root individual XREF id, e.g. @I1@."},
                    "max_generations": {"type": "integer", "minimum": 1, "maximum": 12, "default": 6},
                    "redact_living": {"type": "boolean", "default": True},
                    "reference_year": {"type": "integer", "minimum": 1800, "maximum": 2200},
                    "format": {"type": "string", "enum": ["json", "markdown"], "default": "json"},
                },
                "additionalProperties": False,
            },
            "annotations": _offline_annotations(),
        },
        {
            "name": "gedcom_export_atlas",
            "title": "Make a web page of a family tree",
            "description": "Render an offline zero-CDN single-file HTML family research atlas strictly in memory (pedigree, timeline, place index, source coverage; zero filesystem writes; living-redacted by default).",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "gedcom_text": {"type": "string"},
                    "gedcom_path": {"type": "string"},
                    "root_xref": {
                        "type": "string",
                        "description": "Optional root individual XREF for Ahnentafel pedigree tab.",
                    },
                    "title": {"type": "string", "default": "Family Research Atlas"},
                    "max_generations": {"type": "integer", "minimum": 1, "maximum": 12, "default": 6},
                    "redact_living": {"type": "boolean", "default": True},
                    "reference_year": {"type": "integer", "minimum": 1800, "maximum": 2200},
                    "include_html": {
                        "type": "boolean",
                        "description": f"true: always put the page into the answer; false: never. Not given: only a page of at most {MAX_PAGE_CHARS:,} characters, because chat apps limit the length of an answer.",
                    },
                },
                "additionalProperties": False,
            },
            "annotations": _offline_annotations(),
        },
        {
            "name": "gedcom_export_gedcom",
            "title": "Export a family tree as GEDCOM",
            "description": (
                "Return GEDCOM 5.5.1 or 7.0 text offline, redacted by default. No files are written. "
                "For larger exports repeat with offset=next_offset and concatenate the gedcom strings until next_offset is null."
            ),
            "inputSchema": _object(
                {
                    "gedcom_text": {"type": "string", "description": "Raw GEDCOM content."},
                    "gedcom_path": {"type": "string", "description": "Local GEDCOM input file (stdio only)."},
                    "gedcom_version": _one_of("5.5.1", "7.0", default="7.0"),
                    "root_xref": {"type": "string", "description": "Optional individual XREF at the root of the branch."},
                    "direction": _one_of("ancestors", "descendants", "both", default="both"),
                    "max_generations": {"type": "integer", "minimum": 0, "maximum": 20, "default": 20},
                    "redact_living": {"type": "boolean", "default": True, "description": "False includes private data."},
                    "reference_year": {"type": "integer", "minimum": 1800, "maximum": 2200},
                    "max_lifespan": {"type": "integer", "minimum": 110, "default": 110},
                    "offset": {"type": "integer", "minimum": 0, "default": 0, "description": "Characters already received."},
                }
            ),
            "annotations": _offline_annotations(),
        },
        {
            "name": "gedcom_search_people",
            "title": "Search people in a family tree",
            "description": "Search individuals in a GEDCOM tree by name, surname, Soundex, place, or year (offline, living-redacted by default).",
            "inputSchema": {
                "type": "object",
                "required": ["query"],
                "properties": {
                    "gedcom_text": {"type": "string"},
                    "gedcom_path": {"type": "string"},
                    "query": {"type": "string", "maxLength": MAX_QUERY_CHARS},
                    "limit": {"type": "integer", "minimum": 1, "maximum": 100, "default": 25},
                    "redact_living": {"type": "boolean", "default": True},
                    "reference_year": {"type": "integer", "minimum": 1800, "maximum": 2200},
                },
                "additionalProperties": False,
            },
            "annotations": _offline_annotations(),
        },
        {
            "name": "gedcom_diff_trees",
            "title": "Compare two family trees",
            "description": "Compare two GEDCOM trees (e.g., two family members' exports) to find matched people, unique branches, and conflicting vital dates (offline, living-redacted by default).",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "gedcom_text_a": {"type": "string"},
                    "gedcom_path_a": {"type": "string"},
                    "gedcom_text_b": {"type": "string"},
                    "gedcom_path_b": {"type": "string"},
                    "redact_living": {"type": "boolean", "default": True},
                    "reference_year": {"type": "integer", "minimum": 1800, "maximum": 2200},
                    **_list_part("entries of each list (matched, unique, conflicts)"),
                },
                "additionalProperties": False,
            },
            "annotations": _offline_annotations(),
        },
        {
            "name": "genealogy_parse_date",
            "title": "Read a historical date",
            "description": "Parse GEDCOM/historical dates including ABT/BEF/AFT/BET..AND/EST/CAL/FROM..TO and dual Julian/Gregorian years (offline).",
            "inputSchema": {
                "type": "object",
                "required": ["raw_date"],
                "properties": {
                    "raw_date": {
                        "type": "string",
                        "description": "Historical date string, e.g. 'BET 1848 AND 1850' or '12 Feb 1731/32'.",
                    },
                },
                "additionalProperties": False,
            },
            "annotations": _offline_annotations(),
        },
        {
            "name": "gps_evaluate_evidence",
            "title": "Check an evidence ledger",
            "description": "Check an evidence ledger (assertions and a search log) against the parts of the Genealogical Proof Standard (GPS) that software can check, find conflicts, and outline a proof argument for a person to write (offline).",
            "inputSchema": {
                "type": "object",
                "required": ["subject", "assertions"],
                "properties": {
                    "subject": {"type": "string", "description": "Research question or person under study."},
                    "assertions": {
                        "type": "array",
                        "items": _object(ASSERTION_FIELDS),
                        "description": "List of evidence assertions with source/information/evidence classification and claims.",
                    },
                    "searches": {
                        "type": "array",
                        "items": {"type": "object", "properties": SEARCH_FIELDS},
                        "description": "Optional research log entries (positive and negative searches). Further details are allowed.",
                    },
                    "originals_extant": {
                        "type": "boolean",
                        "default": True,
                        "description": "False only if the original records were destroyed: then no original source is asked for (default true).",
                    },
                },
                "additionalProperties": False,
            },
            "annotations": _offline_annotations(),
        },
        {
            "name": "dna_shared_cm_relationships",
            "title": "List relationships for shared DNA",
            "description": "Analyze shared centiMorgans (cM) using Shared cM Project v4 (March 2020) empirical ranges, returning candidate relationships as relative likelihoods, not posterior probabilities, plus MRCA distance, half-relationships, and endogamy warnings (offline).",
            "inputSchema": {
                "type": "object",
                "required": ["shared_cm"],
                "properties": {
                    "shared_cm": {"type": "number", "minimum": 1, "maximum": 4000},
                    "segments": {"type": "integer", "minimum": 1, "maximum": 1000},
                    "endogamy_suspected": {"type": "boolean", "default": False},
                },
                "additionalProperties": False,
            },
            "annotations": _offline_annotations(),
        },
        {
            "name": "dna_check_xdna_path",
            "title": "Check a path of X-DNA inheritance",
            "description": "Check whether an X-chromosome inheritance path (list of 'M'/'F' steps from tester to ancestor) is biologically possible (offline).",
            "inputSchema": {
                "type": "object",
                "required": ["path"],
                "properties": {
                    "path": {
                        "type": "array",
                        "items": {"type": "string", "enum": ["M", "F"]},
                        "minItems": 2,
                    },
                },
                "additionalProperties": False,
            },
            "annotations": _offline_annotations(),
        },
        {
            "name": "citation_format",
            "title": "Format a source citation",
            "description": "Format an Evidence Explained-style genealogical citation (footnote, short note, bibliography) for census, vital, probate, land, military, dawes_roll, newspaper, cemetery, church, or online_database sources (offline).",
            "inputSchema": {
                "type": "object",
                "required": ["source_type", "fields"],
                "properties": {
                    "source_type": _one_of(*CITATION_FIELDS),
                    "fields": {
                        "type": "object",
                        "additionalProperties": _TEXT,
                        "description": "Details of the source; those in brackets are optional. "
                        + "; ".join(f"{kind}: {fields}" for kind, fields in CITATION_FIELDS.items())
                        + ". Every type but online_database can also use series, record_group, repository, website, url, access_date. "
                        "For a patent use document_type, issue_date and accession_number in place of record_type, date and book_page_or_patent_no. "
                        "For a digital image give website, url and access_date together. observed: who read the marker, and when. "
                        "record_type of a dawes_roll: final roll, enrollment card or application.",
                    },
                },
                "additionalProperties": False,
            },
            "annotations": _offline_annotations(),
        },
        {
            "name": "land_search_links",
            "title": "Find US land records",
            "description": "Build offline links to BLM GLO patents and county deeds, with NARA entry file guidance and Oklahoma allotment leads. Fill the blank citation_stub from the record before calling citation_format. No records are fetched.",
            "inputSchema": _object(
                {
                    **{
                        key: {"type": "string", "maxLength": MAX_QUERY_CHARS, "description": desc}
                        for key, desc in LAND_FIELDS.items()
                    },
                    "section": {
                        "type": "integer",
                        "minimum": 1,
                        "maximum": 36,
                        "description": "PLSS section. Requires township and range.",
                    },
                },
                required=["surname"],
            ),
            "annotations": _offline_annotations(),
        },
        {
            "name": "archives_list_open",
            "title": "List genealogy archives",
            "description": "List genealogy archives, APIs and directories with access mode, terms, automation verdict and rate limits (offline catalogue). Most are free; the entries that forbid automation include a few paid sites.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "region": _REGION,
                    "category": {
                        "type": "string",
                        "description": "A category of the catalogue, such as census, vital, church, newspapers, land, military or immigration.",
                    },
                    "api_only": {"type": "boolean", "default": False},
                    "summary": {
                        "type": "boolean",
                        "description": "One short record per archive instead of the full entry. When left out, short records are used automatically once the full list is longer than many chat apps take.",
                    },
                },
                "additionalProperties": False,
            },
            "annotations": _offline_annotations(),
        },
        {
            "name": "archives_build_search_urls",
            "title": "Build links to archive searches",
            "description": "Build links for a person to open (offline, zero network calls). A link searches for the name, or opens the start page of an archive without linkable search. birth_year and location reach only the links of archives that take them. `uses` lists the details that each link contains.",
            "inputSchema": {
                "type": "object",
                "required": ["surname"],
                "properties": {
                    "surname": {"type": "string", "maxLength": 200},
                    "given_name": {"type": "string", "maxLength": 200, "default": ""},
                    "birth_year": {"type": "integer", "minimum": 1000, "maximum": 2100},
                    "location": {"type": "string", "maxLength": 200, "default": ""},
                    "region": _REGION,
                },
                "additionalProperties": False,
            },
            "annotations": _offline_annotations(),
        },
        {
            "name": "epistemic_audit_claim",
            "title": "Audit a claim about a person",
            "description": "Audit an Epistemic Schema v2 claim (status x basis + parent_kind), blind second-agent verification packet, or namesake disambiguation entry (offline, read-only).",
            "inputSchema": {
                "type": "object",
                "required": ["mode", "payload"],
                "properties": {
                    "mode": {
                        "type": "string",
                        "enum": ["claim", "blind_verify", "disambiguate"],
                        "description": "Audit mode: 'claim', 'blind_verify', or 'disambiguate'.",
                    },
                    "payload": _object(
                        {
                            **CLAIM_FIELDS,
                            "claim": {"type": "object", "description": "The same fields as for 'claim', author_id included."},
                            "verifier_packet": _object(VERIFIER_FIELDS),
                            **NAMESAKE_FIELDS,
                        },
                        description=f"For 'claim': {', '.join(CLAIM_FIELDS)}. For 'blind_verify': claim, verifier_packet. "
                        f"For 'disambiguate': {', '.join(NAMESAKE_FIELDS)}.",
                    ),
                },
                "additionalProperties": False,
            },
            "annotations": _offline_annotations(),
        },
        {
            "name": "research_coverage_summary",
            "title": "Summarize a search log",
            "description": "Summarize negative-search coverage logs across archives/collections, flagging duplicate queries and unsearched gaps (offline, read-only).",
            "inputSchema": {
                "type": "object",
                "required": ["entries"],
                "properties": {
                    "entries": {
                        "type": "array",
                        "items": _object(COVERAGE_FIELDS),
                        "description": "List of search coverage log entries.",
                    },
                },
                "additionalProperties": False,
            },
            "annotations": _offline_annotations(),
        },
        {
            "name": "vault_validate_markdown",
            "title": "Check a folder of research notes",
            "description": "Run deterministic post-edit validation checks over a local Markdown genealogy vault directory (stdio mode only, read-only).",
            "inputSchema": {
                "type": "object",
                "required": ["vault_path"],
                "properties": {
                    "vault_path": {
                        "type": "string",
                        "description": "Local path to Markdown genealogy vault directory (stdio mode only).",
                    },
                    "reference_year": {"type": "integer", "minimum": 1800, "maximum": 2200},
                    "living_cutoff_years": {"type": "integer", "minimum": 110, "maximum": 130, "default": 111},
                    **_list_part("issues of each code"),
                },
                "additionalProperties": False,
            },
            "annotations": _offline_annotations(),
        },
    ]

    if include_workspace:
        tools.append(
            {
                "name": "workspace_summary",
                "title": "Summarize the local research workspace",
                "description": "Count active records, entities, evidence and pending duplicate reviews. No names or raw data.",
                "inputSchema": _object({}),
                "annotations": _offline_annotations(),
            }
        )
        tools.append(
            {
                "name": "workspace_list_proposals",
                "title": "List workspace proposals",
                "description": "List proposal IDs, review states and stale revision flags without names or notes.",
                "inputSchema": _object(
                    {
                        **_list_part("proposals"),
                        "state": _one_of("pending_approval", "approved", "rejected", "superseded"),
                    }
                ),
                "annotations": _offline_annotations(),
            }
        )
        tools.append(
            {
                "name": "workspace_questions_report",
                "title": "Prepare research questions",
                "description": "Prioritize missing parents, evidence conflicts, search gaps and duplicate candidates. Always living-redacted. Returns the report in memory.",
                "inputSchema": _object(
                    {
                        "root_entity_id": {"type": "string", "description": "Optional canonical person ID, e.g. E000001."},
                        "format": _one_of("markdown", "html", default="markdown"),
                        "living_cutoff": {"type": "integer", "minimum": 110, "default": 110},
                    }
                ),
                "annotations": _offline_annotations(),
            }
        )
        if enable_workspace_proposals:
            tools.append(
                {
                    "name": "workspace_propose_edit",
                    "title": "Stage a workspace edit for human review",
                    "description": "Save a proposal and return its ID and redacted dry-run diff. Never applies edits. For example, update_entity takes entity_id and changes containing name or birth_year.",
                    "inputSchema": _object(
                        {
                            "delta": _object(
                                {
                                    "operations": {
                                        "type": "array",
                                        "minItems": 1,
                                        "items": _object(
                                            {
                                                "op": _one_of(
                                                    "add_person",
                                                    "update_entity",
                                                    "add_event",
                                                    "update_event",
                                                    "link_parent",
                                                    "unlink_parent",
                                                    "update_relationship",
                                                    "attach_citation",
                                                    "update_citation",
                                                ),
                                                "entity_id": _TEXT,
                                                "event_type": _TEXT,
                                                "child_id": _TEXT,
                                                "parent_id": _TEXT,
                                                "rel_id": _TEXT,
                                                "assertion_id": _TEXT,
                                                "citation_id": _TEXT,
                                                "source_citation": _TEXT,
                                                "source_type": ASSERTION_FIELDS["source_type"],
                                                "changes": _object(
                                                    {
                                                        "name": _TEXT,
                                                        "given_name": _TEXT,
                                                        "surname": _TEXT,
                                                        "sex": _TEXT,
                                                        "birth_year": {"type": "integer"},
                                                        "death_year": {"type": "integer"},
                                                        "research_status": _TEXT,
                                                        "date": _TEXT,
                                                        "place": _TEXT,
                                                        "value": _TEXT,
                                                        **{
                                                            k: CLAIM_FIELDS[k]
                                                            for k in ("parent_kind", "status", "basis", "citations")
                                                        },
                                                    }
                                                ),
                                            },
                                            required=["op"],
                                        ),
                                    },
                                },
                                required=["operations"],
                            ),
                            "reasoning": {"type": "string", "minLength": 1},
                            "evidence_refs": {
                                **_TEXTS,
                                "description": "Local citation, record or event IDs (may be empty only when unlinking unsourced candidate links).",
                            },
                            "expected_revision": _TEXT,
                            "verifier_packet": _object(VERIFIER_FIELDS),
                            "misread_correction": _object(
                                {"citation_id": _TEXT, "corrected_reading": _TEXT},
                                required=["citation_id", "corrected_reading"],
                            ),
                        },
                        required=["delta", "reasoning", "evidence_refs"],
                    ),
                    "annotations": {**_offline_annotations(), "readOnlyHint": False, "idempotentHint": False},
                }
            )
    if allow_online:
        tools.append(
            {
                "name": "archives_query_public",
                "title": "Search a public archive online",
                "description": "Query an allowlisted public genealogy archive API over HTTPS with SSRF protection, rate limiting, and untrusted-content tagging (requires --online server flag).",
                "inputSchema": {
                    "type": "object",
                    "required": ["archive_id", "query"],
                    "properties": {
                        "archive_id": {
                            "type": "string",
                            "description": "loc_chronicling_america, open_archives_nl, wikidata_entities or wikitree_api. nara_catalog answers only with an API key, which this server does not support.",
                        },
                        "query": {
                            "type": "object",
                            "description": "Either 'q' (free text) or 'surname' and/or 'given_name', not both.",
                            "properties": {
                                "q": {"type": "string", "maxLength": 200},
                                "surname": {"type": "string", "maxLength": 200},
                                "given_name": {"type": "string", "maxLength": 200},
                                "limit": {"type": "integer", "minimum": 1, "maximum": 25, "default": 10},
                            },
                            "additionalProperties": False,
                        },
                        "timeout_s": {
                            "type": "number",
                            "description": "Seconds to wait. The Library of Congress can need 40 or more.",
                            "minimum": 1,
                            "maximum": 60,
                            "default": 10.0,
                        },
                    },
                    "additionalProperties": False,
                },
                "annotations": _online_annotations(),
            }
        )
    for tool in tools:
        tool["annotations"]["title"] = tool["title"]  # the only place for it before version 2025-06-18
    return tools


class _PrivacyOptions(TypedDict, total=False):
    redact_living: bool
    reference_year: int


class _CoreModules:
    """Resolve injected modules only after a tool has validated its arguments."""

    def __init__(self, server: GenealogyMCPServer) -> None:
        self._server = server

    def __getattr__(self, name: str) -> object:
        return self._server.core[name]


class GenealogyMCPServer:
    """Transport-agnostic JSON-RPC 2.0 MCP server wrapping open_genealogy."""

    def __init__(
        self,
        allow_online: bool = False,
        *,
        allow_file_paths: bool = True,
        allowed_dirs: tuple[Path, ...] = (),
        workspace_path: str | Path | None = None,
        enable_workspace_proposals: bool = False,
        core_loader: Callable[[], dict[str, Any]] = _load_core,
    ) -> None:
        self.allow_online = allow_online
        self.allow_file_paths = allow_file_paths
        self.workspace_path = workspace_path
        self.enable_workspace_proposals = enable_workspace_proposals is True
        self.allowed_dirs = tuple(Path(d).expanduser().resolve() for d in allowed_dirs)
        self._core_loader = core_loader
        self._core: dict[str, Any] | None = None
        self.negotiated_protocol: str = "2025-03-26"
        self.http_status: int = HTTPStatus.OK  # read by the HTTP transport, which works on a copy per request

    @property
    def core(self) -> dict[str, Any]:
        if self._core is None:
            self._core = self._core_loader()
        return self._core

    def _workspace_tool(self, name: str, args: dict[str, Any]) -> dict[str, Any]:  # noqa: C901 - Validate and dispatch workspace MCP tools.
        import sqlite3

        from open_genealogy import workspace

        if not self.allow_file_paths or self.workspace_path is None:
            raise UnknownToolError(f"Unknown tool: {name}")
        if name == "workspace_summary":
            _check_allowed_keys(args, ())
        elif name == "workspace_list_proposals":
            _check_allowed_keys(args, ("limit", "offset", "state"))
            part = _part_of_lists(args)
        elif name == "workspace_questions_report":
            _check_allowed_keys(args, ("root_entity_id", "format", "living_cutoff"))
            if args.get("root_entity_id") is not None:
                _require_str(args["root_entity_id"], "root_entity_id")
            cutoff = _require_int(args.get("living_cutoff", 110), "living_cutoff", 110)
            fmt = args.get("format", "markdown")
            if fmt not in ("markdown", "html"):
                raise InvalidToolParamsError("Choose markdown or html.")
        elif name == "workspace_propose_edit" and self.enable_workspace_proposals:
            _check_allowed_keys(
                args, ("delta", "reasoning", "evidence_refs", "expected_revision", "verifier_packet", "misread_correction")
            )
            if not isinstance(args.get("delta"), dict) or "operations" not in args["delta"]:
                raise InvalidToolParamsError("Provide a delta with operations.")
            _require_str(args.get("reasoning"), "reasoning")
            if not isinstance(args.get("evidence_refs"), list):
                raise InvalidToolParamsError("Provide a list of evidence_refs.")
            if args.get("expected_revision") is not None and not re.fullmatch(
                r"[a-f0-9]{16}", _require_str(args["expected_revision"], "expected_revision")
            ):
                raise InvalidToolParamsError("Use a workspace revision from workspace_summary.")
            if args.get("verifier_packet") is not None and not isinstance(args["verifier_packet"], dict):
                raise InvalidToolParamsError("verifier_packet must be an object.")
            if args.get("misread_correction") is not None and not isinstance(args["misread_correction"], dict):
                raise InvalidToolParamsError("misread_correction must be an object.")
        else:
            raise UnknownToolError(f"Unknown tool: {name}")

        try:
            # Recheck the operator's file, its SQLite sidecars, and the allowlist on every call.
            path = workspace._workspace_path(self.workspace_path)
            if self.allowed_dirs and not any(path.is_relative_to(folder) for folder in self.allowed_dirs):
                raise ValueError("Outside --allowed-dir.")
            if name == "workspace_summary":
                return workspace.workspace_summary(path)
            if name == "workspace_list_proposals":
                return workspace.workspace_list_proposals(
                    path, limit=part.stop - part.start, offset=part.start, state=args.get("state")
                )
            if name == "workspace_questions_report":
                report = workspace.build_questions_report(path, args.get("root_entity_id"), fmt, cutoff)
                return {"ok": True, "format": fmt, "redact_living": True, "report": report}
            return workspace.propose_edit(
                path,
                args["delta"],
                proposer_id="mcp",
                proposer_kind="agent",
                reasoning=args["reasoning"],
                evidence_refs=args["evidence_refs"],
                expected_revision=args.get("expected_revision"),
                verifier_packet=args.get("verifier_packet"),
                misread_correction=args.get("misread_correction"),
            )
        except (sqlite3.Error, ValueError, OSError, TypeError, RuntimeError) as exc:
            # A parser or SQLite error could contain a path, a stored value or arbitrary input.
            if name == "workspace_propose_edit":
                raise ValueError("Cannot stage this proposal. Check the workspace, evidence IDs and edit fields.") from exc
            raise ValueError("Cannot read the configured workspace.") from exc

    def dispatch_tool(  # noqa: C901 - Each tool has its own argument checks.
        self,
        name: str,
        arguments: dict[str, Any],
    ) -> dict[str, Any]:
        if not isinstance(arguments, dict):
            raise InvalidToolParamsError("'arguments' must be a JSON object.")
        args = arguments
        # Check the calls below against the installed kit's signatures. At runtime the
        # same module names come from the lazy loader, which callers can substitute.
        if TYPE_CHECKING:
            import open_genealogy as kit
        else:
            kit = _CoreModules(self)

        if name.startswith("workspace_"):
            return self._workspace_tool(name, args)

        if name == "gedcom_parse_summary":
            _check_allowed_keys(args, {"gedcom_text", "gedcom_path", "redact_living", "reference_year"})
            text = _read_gedcom_input(args, allow_file_paths=self.allow_file_paths, allowed_dirs=self.allowed_dirs)
            redact = _require_bool(args.get("redact_living", True), "redact_living")
            ref_year = _reference_year(args)
            tree = kit.gedcom.parse_gedcom(text)
            if redact:
                data = kit.privacy.redact_tree(tree, reference_year=ref_year)
            else:
                data = dict(tree) if isinstance(tree, Mapping) else tree.to_dict()
            indis = data.get("individuals", {})
            fams = data.get("families", {})
            sours = data.get("sources", {})
            living_count = sum(1 for p in indis.values() if isinstance(p, dict) and p.get("redacted"))
            surnames: collections.Counter[str] = collections.Counter()
            sample: list[dict[str, Any]] = []
            for xref, p in indis.items():
                if not isinstance(p, dict):
                    continue
                if not p.get("redacted"):
                    sn = (p.get("surname") or "").strip()
                    if sn:
                        surnames[sn] += 1
                if len(sample) < 10:
                    sample.append(
                        {
                            "xref": xref,
                            "name": p.get("name"),
                            "birth_year": p.get("birth_year"),
                            "death_year": p.get("death_year"),
                            "redacted": bool(p.get("redacted", False)),
                        }
                    )
            return {
                "version": data.get("version"),
                "counts": {
                    "individuals": len(indis),
                    "families": len(fams),
                    "sources": len(sours),
                    "redacted_living": living_count,
                },
                "top_surnames": [{"surname": s, "count": c} for s, c in surnames.most_common(15)],
                "sample_overview": sample,
                "warnings": data.get("warnings", [])[:50],
            }

        if name == "gedcom_validate":
            _check_allowed_keys(args, {"gedcom_text", "gedcom_path", "redact_living", "reference_year", "limit", "offset"})
            redact = _require_bool(args.get("redact_living", True), "redact_living")
            ref_year = _reference_year(args)
            part = _part_of_lists(args)
            text = _read_gedcom_input(args, allow_file_paths=self.allow_file_paths, allowed_dirs=self.allowed_dirs)
            tree = kit.gedcom.parse_gedcom(text)
            fn = kit.gedcom.validate_gedcom
            params = inspect.signature(fn).parameters
            kwargs: _PrivacyOptions = {}
            if "redact_living" in params:
                kwargs["redact_living"] = redact
            if "reference_year" in params and ref_year is not None:
                kwargs["reference_year"] = ref_year
            return _shorten_issues(fn(tree, **kwargs), part)

        if name == "gedcom_trace_lineage":
            _check_allowed_keys(
                args,
                {"gedcom_text", "gedcom_path", "xref", "direction", "max_generations", "redact_living", "reference_year"},
            )
            if "xref" not in args:
                raise InvalidToolParamsError("Missing required parameter: 'xref'.")
            xref = _require_str(args["xref"], "xref")
            direction = _require_str(args.get("direction", "ancestors"), "direction")
            if direction not in {"ancestors", "descendants", "both"}:
                raise InvalidToolParamsError("'direction' must be 'ancestors', 'descendants', or 'both'.")
            max_gen = _require_int(args.get("max_generations", 8), "max_generations", 1, 20)
            redact = _require_bool(args.get("redact_living", True), "redact_living")
            ref_year = _reference_year(args)
            text = _read_gedcom_input(args, allow_file_paths=self.allow_file_paths, allowed_dirs=self.allowed_dirs)
            tree = kit.gedcom.parse_gedcom(text)
            return kit.gedcom.trace_lineage(
                tree,
                xref=xref,
                direction=direction,
                max_generations=max_gen,
                redact_living=redact,
                reference_year=ref_year,
            )

        if name == "gedcom_ahnentafel":
            _check_allowed_keys(
                args,
                {"gedcom_text", "gedcom_path", "xref", "max_generations", "redact_living", "reference_year", "format"},
            )
            if "xref" not in args:
                raise InvalidToolParamsError("Missing required parameter: 'xref'.")
            xref = _require_str(args["xref"], "xref")
            max_gen = _require_int(args.get("max_generations", 6), "max_generations", 1, 12)
            redact = _require_bool(args.get("redact_living", True), "redact_living")
            ref_year = _reference_year(args)
            fmt = _require_str(args.get("format", "json"), "format")
            if fmt not in {"json", "markdown"}:
                raise InvalidToolParamsError("'format' must be 'json' or 'markdown'.")
            text = _read_gedcom_input(args, allow_file_paths=self.allow_file_paths, allowed_dirs=self.allowed_dirs)
            tree = kit.gedcom.parse_gedcom(text)
            tracker = kit.ahnentafel.build_ahnentafel_tracker(
                tree,
                root_xref=xref,
                max_generations=max_gen,
                redact_living=redact,
                reference_year=ref_year,
            )
            if fmt == "markdown":
                return {
                    "format": "markdown",
                    "root_xref": tracker.get("root_xref", xref),
                    "redact_living": tracker.get("redact_living", redact),
                    "known_slot_count": tracker.get("known_slot_count", 0),
                    "markdown": kit.ahnentafel.render_ahnentafel_markdown(tracker),
                }
            return tracker

        if name == "gedcom_export_atlas":
            _check_allowed_keys(
                args,
                {
                    "gedcom_text",
                    "gedcom_path",
                    "root_xref",
                    "title",
                    "max_generations",
                    "redact_living",
                    "reference_year",
                    "include_html",
                },
            )
            root_xref = _require_str(args["root_xref"], "root_xref") if args.get("root_xref") is not None else None
            title = _require_str(args.get("title", "Family Research Atlas"), "title")
            max_gen = _require_int(args.get("max_generations", 6), "max_generations", 1, 12)
            redact = _require_bool(args.get("redact_living", True), "redact_living")
            ref_year = _reference_year(args)
            include_html = _require_bool(args["include_html"], "include_html") if args.get("include_html") is not None else None
            text = _read_gedcom_input(args, allow_file_paths=self.allow_file_paths, allowed_dirs=self.allowed_dirs)
            tree = kit.gedcom.parse_gedcom(text)
            payload = kit.atlas.build_atlas_payload(
                tree,
                root_xref=root_xref,
                title=title,
                max_generations=max_gen,
                redact_living=redact,
                reference_year=ref_year,
            )
            html_text = kit.atlas.render_atlas_html(payload)
            result: dict[str, Any] = {
                "ok": True,
                "redact_living": redact,
                "root_xref": payload.get("root_xref"),
                "html_bytes": len(html_text.encode("utf-8")),
                "summary": payload.get("summary", {}),
            }
            if include_html or (include_html is None and len(json.dumps(html_text, ensure_ascii=False)) <= MAX_PAGE_CHARS):
                result["html"] = html_text
            elif include_html is None:
                result["html_left_out"] = (
                    "The page is longer than many chat apps take. This command writes it to a file: "
                    "open-genealogy export-atlas TREE.ged --output atlas.html (from the package open-genealogy-kit). "
                    "include_html=true puts it into the answer all the same."
                )
            return result

        if name == "gedcom_export_gedcom":
            _check_allowed_keys(
                args,
                {
                    "gedcom_text",
                    "gedcom_path",
                    "gedcom_version",
                    "root_xref",
                    "direction",
                    "max_generations",
                    "redact_living",
                    "reference_year",
                    "max_lifespan",
                    "offset",
                },
            )
            version = _require_str(args.get("gedcom_version", "7.0"), "gedcom_version")
            if version not in ("5.5.1", "7.0"):
                raise InvalidToolParamsError("'gedcom_version' must be '5.5.1' or '7.0'.")
            direction = _require_str(args.get("direction", "both"), "direction")
            if direction not in ("ancestors", "descendants", "both"):
                raise InvalidToolParamsError("'direction' must be 'ancestors', 'descendants', or 'both'.")
            root = _require_str(args["root_xref"], "root_xref") if args.get("root_xref") is not None else None
            max_gen = _require_int(args.get("max_generations", 20), "max_generations", 0, 20)
            redact = _require_bool(args.get("redact_living", True), "redact_living")
            lifespan = _require_int(args.get("max_lifespan", 110), "max_lifespan", 110)
            ref_year = _reference_year(args)
            offset = _require_int(args.get("offset", 0), "offset", 0)
            text = _read_gedcom_input(args, allow_file_paths=self.allow_file_paths, allowed_dirs=self.allowed_dirs)
            tree = self.core["gedcom"].parse_gedcom(text)
            report = self.core["gedcom_writer"].export_gedcom_text(
                tree,
                gedcom_version=version,
                root_xref=root,
                direction=direction,
                max_generations=max_gen,
                redact_living=redact,
                max_lifespan=lifespan,
                reference_year=ref_year,
            )
            return _export_page(report, offset)

        if name == "gedcom_search_people":
            _check_allowed_keys(args, {"gedcom_text", "gedcom_path", "query", "limit", "redact_living", "reference_year"})
            if "query" not in args:
                raise InvalidToolParamsError("Missing required parameter: 'query'.")
            query = _require_str(args["query"], "query")
            if len(query) > MAX_QUERY_CHARS:
                raise InvalidToolParamsError(f"'query' must be at most {MAX_QUERY_CHARS} characters.")
            limit = _require_int(args.get("limit", 25), "limit", 1, 100)
            redact = _require_bool(args.get("redact_living", True), "redact_living")
            ref_year = _reference_year(args)
            text = _read_gedcom_input(args, allow_file_paths=self.allow_file_paths, allowed_dirs=self.allowed_dirs)
            tree = kit.gedcom.parse_gedcom(text)
            search_options: _PrivacyOptions = {"redact_living": redact}
            if ref_year is not None:
                search_options["reference_year"] = ref_year
            return kit.gedcom.search_people(tree, query=query, limit=limit, **search_options)

        if name == "gedcom_diff_trees":
            _check_allowed_keys(
                args,
                {
                    "gedcom_text_a",
                    "gedcom_path_a",
                    "gedcom_text_b",
                    "gedcom_path_b",
                    "redact_living",
                    "reference_year",
                    "limit",
                    "offset",
                },
            )
            redact = _require_bool(args.get("redact_living", True), "redact_living")
            ref_year = _reference_year(args)
            part = _part_of_lists(args)
            text_a = _read_gedcom_input(
                args,
                text_key="gedcom_text_a",
                path_key="gedcom_path_a",
                allow_file_paths=self.allow_file_paths,
                allowed_dirs=self.allowed_dirs,
            )
            text_b = _read_gedcom_input(
                args,
                text_key="gedcom_text_b",
                path_key="gedcom_path_b",
                allow_file_paths=self.allow_file_paths,
                allowed_dirs=self.allowed_dirs,
            )
            tree_a = kit.gedcom.parse_gedcom(text_a)
            tree_b = kit.gedcom.parse_gedcom(text_b)
            diff_options: _PrivacyOptions = {"redact_living": redact}
            if ref_year is not None:
                diff_options["reference_year"] = ref_year
            found = kit.gedcom.diff_trees(tree_a, tree_b, **diff_options)
            lists = {key: value for key, value in found.items() if isinstance(value, list)}
            return {
                **found,
                **{key: value[part] for key, value in lists.items()},
                "not_shown": {key: len(value) - len(value[part]) for key, value in lists.items()},
            }

        if name == "genealogy_parse_date":
            _check_allowed_keys(args, {"raw_date"})
            if "raw_date" not in args:
                raise InvalidToolParamsError("Missing required parameter: 'raw_date'.")
            return kit.gedcom.parse_genealogy_date(_require_str(args["raw_date"], "raw_date", allow_empty=True))

        if name == "gps_evaluate_evidence":
            _check_allowed_keys(args, {"subject", "assertions", "searches", "originals_extant"})
            if "subject" not in args or "assertions" not in args:
                raise InvalidToolParamsError("Missing required parameters: 'subject' and 'assertions'.")
            subject = _require_str(args["subject"], "subject")
            assertions = args["assertions"]
            if not isinstance(assertions, list) or not all(isinstance(x, dict) for x in assertions):
                raise InvalidToolParamsError("'assertions' must be a list of objects.")
            assertions = [_check_value(x, _object(ASSERTION_FIELDS), f"assertions[{n}]") for n, x in enumerate(assertions)]
            searches = args.get("searches")
            if searches is not None and (not isinstance(searches, list) or not all(isinstance(x, dict) for x in searches)):
                raise InvalidToolParamsError("'searches' must be a list of objects.")
            if searches is not None:
                open_object = {"type": "object", "properties": SEARCH_FIELDS}
                searches = [_check_value(x, open_object, f"searches[{n}]") for n, x in enumerate(searches)]
            originals_extant = _require_bool(args.get("originals_extant", True), "originals_extant")
            return kit.gps.evaluate_gps(
                subject=subject, assertions=assertions, searches=searches, originals_extant=originals_extant
            )

        if name == "dna_shared_cm_relationships":
            _check_allowed_keys(args, {"shared_cm", "segments", "endogamy_suspected"})
            if "shared_cm" not in args:
                raise InvalidToolParamsError("Missing required parameter: 'shared_cm'.")
            shared_cm = _require_number(args["shared_cm"], "shared_cm", 1.0, 4000.0)
            segments = _require_int(args["segments"], "segments", 1, 1000) if args.get("segments") is not None else None
            endogamy = _require_bool(args.get("endogamy_suspected", False), "endogamy_suspected")
            return kit.dna.analyze_shared_cm(
                shared_cm=shared_cm,
                segments=segments,
                endogamy_suspected=endogamy,
            )

        if name == "dna_check_xdna_path":
            _check_allowed_keys(args, {"path"})
            if "path" not in args:
                raise InvalidToolParamsError("Missing required parameter: 'path'.")
            path = args["path"]
            if not isinstance(path, list) or len(path) < 2 or not all(x in ("M", "F") for x in path):
                raise InvalidToolParamsError("'path' must be a list of at least 2 'M'/'F' strings.")
            return kit.dna.check_xdna_inheritance(path)

        if name == "citation_format":
            _check_allowed_keys(args, {"source_type", "fields"})
            if "source_type" not in args or "fields" not in args:
                raise InvalidToolParamsError("Missing required parameters: 'source_type' and 'fields'.")
            source_type = _require_str(args["source_type"], "source_type")
            fields = args["fields"]
            if not isinstance(fields, dict):
                raise InvalidToolParamsError("'fields' must be a JSON object.")
            fields = {key: _check_value(value, _TEXT, f"fields.{key}") for key, value in fields.items()}
            return kit.citations.format_citation(source_type=source_type, fields=fields)

        if name == "land_search_links":
            _check_allowed_keys(args, {*LAND_FIELDS, "section"})
            if "surname" not in args:
                raise InvalidToolParamsError("Missing required parameter: 'surname'.")
            filters: dict[str, Any] = {}
            for key in LAND_FIELDS:
                if key in args:
                    value = _require_str(args[key], key, allow_empty=key != "surname")
                    if len(value) > MAX_QUERY_CHARS:
                        raise InvalidToolParamsError(f"'{key}' must be at most {MAX_QUERY_CHARS} characters.")
                    filters[key] = value
            if "section" in args:
                filters["section"] = _require_int(args["section"], "section", 1, 36)
            if self.core["land_records"] is None:
                raise ValueError("land_search_links requires an open-genealogy-kit build with land records support.")
            return kit.land_records.build_land_search_links(**filters)

        if name == "archives_list_open":
            _check_allowed_keys(args, {"region", "category", "api_only", "summary"})
            region = _require_str(args["region"], "region") if args.get("region") is not None else None
            category = _require_str(args["category"], "category") if args.get("category") is not None else None
            api_only = _require_bool(args.get("api_only", False), "api_only")
            summary = _require_bool(args["summary"], "summary") if args.get("summary") is not None else None
            listed = kit.archives.list_open_archives(region=region, category=category, api_only=api_only)
            full_size = len(json.dumps(listed, ensure_ascii=False, separators=(",", ":")))
            if summary is True or (summary is None and full_size > MAX_PAGE_CHARS):
                keep = ("id", "name", "region", "categories", "tier", "access_mode", "automation_allowed")
                listed["archives"] = [{key: entry[key] for key in keep if key in entry} for entry in listed["archives"]]
                listed["summary"] = True
                if summary is True and full_size <= MAX_PAGE_CHARS:
                    listed["summary_note"] = (
                        "Each archive shows its main facts only, as requested (summary=true). "
                        "For full records, pass summary=false, filter by region or category so the slice fits, "
                        "or run: open-genealogy archives list (package open-genealogy-kit)."
                    )
                else:
                    listed["summary_note"] = (
                        "The full list is longer than many chat apps take, so each archive shows its main facts only. "
                        "Filter by region or category for full records, pass summary=false when your client accepts the full answer, "
                        "or run: open-genealogy archives list (package open-genealogy-kit)."
                    )
            return listed

        if name == "archives_build_search_urls":
            _check_allowed_keys(args, {"surname", "given_name", "birth_year", "location", "region"})
            if "surname" not in args:
                raise InvalidToolParamsError("Missing required parameter: 'surname'.")
            surname = _require_str(args["surname"], "surname")
            given_name = _require_str(args.get("given_name", ""), "given_name", allow_empty=True)
            birth_year = (
                _require_int(args["birth_year"], "birth_year", 1000, 2100) if args.get("birth_year") is not None else None
            )
            location = _require_str(args.get("location", ""), "location", allow_empty=True)
            region = _require_str(args["region"], "region") if args.get("region") is not None else None
            return kit.archives.build_archive_search_urls(
                surname=surname,
                given_name=given_name,
                birth_year=birth_year,
                location=location,
                region=region,
            )

        if name == "epistemic_audit_claim":
            _check_allowed_keys(args, {"mode", "payload"})
            if "mode" not in args or "payload" not in args:
                raise InvalidToolParamsError("Missing required parameters: 'mode' and 'payload'.")
            mode = _require_str(args["mode"], "mode")
            payload = args["payload"]
            if not isinstance(payload, dict):
                raise InvalidToolParamsError("'payload' must be a JSON object.")
            if mode == "claim":
                payload = _check_value(payload, _object(CLAIM_FIELDS), "payload")
                return kit.epistemic.grade_epistemic_claim(payload)
            if mode == "blind_verify":
                _check_allowed_keys(payload, ("claim", "verifier_packet"), "payload")
                claim = payload.get("claim")
                verifier_packet = payload.get("verifier_packet")
                if not isinstance(claim, dict) or not isinstance(verifier_packet, dict):
                    raise InvalidToolParamsError("blind_verify payload requires object fields 'claim' and 'verifier_packet'.")
                claim = _check_value(claim, _object(CLAIM_FIELDS), "claim")
                verifier_packet = _check_value(verifier_packet, _object(VERIFIER_FIELDS), "verifier_packet")
                return kit.epistemic.evaluate_blind_verification(claim, verifier_packet)
            if mode == "disambiguate":
                payload = _check_value(payload, _object(NAMESAKE_FIELDS), "payload")
                return kit.epistemic.evaluate_disambiguation(payload)
            raise InvalidToolParamsError("'mode' must be 'claim', 'blind_verify', or 'disambiguate'.")

        if name == "research_coverage_summary":
            _check_allowed_keys(args, {"entries"})
            if "entries" not in args:
                raise InvalidToolParamsError("Missing required parameter: 'entries'.")
            entries = args["entries"]
            if not isinstance(entries, list) or not all(isinstance(x, dict) for x in entries):
                raise InvalidToolParamsError("'entries' must be a list of objects.")
            entries = [_check_value(x, _object(COVERAGE_FIELDS), f"entries[{n}]") for n, x in enumerate(entries)]
            return kit.epistemic.summarize_negative_coverage(entries)

        if name == "vault_validate_markdown":
            _check_allowed_keys(args, {"vault_path", "reference_year", "living_cutoff_years", "limit", "offset"})
            if not self.allow_file_paths:
                raise InvalidToolParamsError(
                    "'vault_path' is disabled in HTTP mode; run vault validation locally via stdio/CLI."
                )
            if "vault_path" not in args:
                raise InvalidToolParamsError("Missing required parameter: 'vault_path'.")
            raw_vpath = _require_str(args["vault_path"], "vault_path")
            vault = _resolve_client_path(raw_vpath, "vault_path", self.allowed_dirs)
            if not vault.is_dir():
                raise ValueError("vault_path must refer to a directory.")
            ref_year = _reference_year(args)
            cutoff = _require_int(
                args.get("living_cutoff_years", 111), "living_cutoff_years", 110, 130
            )  # as on the command line
            part = _part_of_lists(args)
            report = kit.vault_validator.validate_markdown_vault(
                vault,
                reference_year=ref_year,
                living_cutoff_years=cutoff,
            )
            # The report carries the full path of the folder; give back the path as the client wrote it.
            return _shorten_issues({**report, "vault_dir": raw_vpath}, part)

        if name == "archives_query_public":
            _check_allowed_keys(args, {"archive_id", "query", "timeout_s"})
            if not self.allow_online:
                raise PermissionError("Online public archive queries are disabled. Restart server with --online.")
            if "archive_id" not in args or "query" not in args:
                raise InvalidToolParamsError("Missing required parameters: 'archive_id' and 'query'.")
            archive_id = _require_str(args["archive_id"], "archive_id")
            query = args["query"]
            if not isinstance(query, dict):
                raise InvalidToolParamsError("'query' must be a JSON object.")
            timeout_s = _require_number(args.get("timeout_s", 10.0), "timeout_s", 1.0, 60.0)
            return kit.archives.query_open_archive(
                archive_id=archive_id,
                query=query,
                allow_online=True,
                timeout_s=timeout_s,
            )

        raise UnknownToolError(f"Unknown tool: {name}")

    def _handle_single(self, request: Any) -> dict[str, Any] | None:
        """Answer one JSON-RPC message; None means that there is nothing to send back."""
        if not isinstance(request, dict):
            return _error_reply(None, -32600, "Invalid JSON-RPC 2.0 request")
        raw_id = request.get("id")
        req_id = raw_id if _is_request_id(raw_id) else None
        method = request.get("method")
        if request.get("jsonrpc") != "2.0":
            return _error_reply(req_id, -32600, "Invalid JSON-RPC 2.0 request")
        if method is None and ("result" in request or "error" in request):
            return None  # the client's answer to a request that this server never sends
        # Per JSON-RPC 2.0, any request without an "id" member is a notification.
        if "id" not in request:
            return None
        if req_id is None:
            return _error_reply(None, -32600, "'id' must be a string or an integer")
        if not isinstance(method, str) or not method:
            return _error_reply(req_id, -32600, "Missing or invalid 'method'")
        params = request.get("params")
        if params is None:
            params = {}
        if not isinstance(params, dict):
            return _error_reply(req_id, -32602, "'params' must be a JSON object")
        try:
            result = self._answer(method, params)
        except _RpcError as exc:
            self.http_status = exc.status
            return _error_reply(req_id, exc.code, str(exc), exc.data)
        except Exception:
            LOG.exception("Unexpected error in a request")
            return _error_reply(req_id, -32603, "Internal error")
        return {"jsonrpc": "2.0", "id": req_id, "result": result}

    def _answer(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        """Run one request by the rules of its protocol version."""
        meta = params.get("_meta")
        if not isinstance(meta, dict):
            meta = {}
        version = meta.get(META_VERSION)
        if version is None and method != "server/discover" and self.negotiated_protocol not in STATELESS_PROTOCOL_VERSIONS:
            return self._call_method(method, params, self.negotiated_protocol)
        if not isinstance(version, str):
            raise _RpcError(-32602, f"params._meta must state '{META_VERSION}'", status=HTTPStatus.BAD_REQUEST)
        if version not in ALL_PROTOCOL_VERSIONS:
            raise _unsupported_version(version)
        if version not in STATELESS_PROTOCOL_VERSIONS:
            return self._call_method(method, params, version)
        if not isinstance(meta.get(META_CAPABILITIES), dict):
            raise _RpcError(-32602, f"params._meta must state '{META_CAPABILITIES}'", status=HTTPStatus.BAD_REQUEST)
        if method == "server/discover":
            result: dict[str, Any] = {"supportedVersions": list(ALL_PROTOCOL_VERSIONS), "capabilities": CAPABILITIES}
        else:
            result = self._call_method(method, params, version)
        hints = {} if method == "tools/call" else CACHE_HINTS
        return {"resultType": "complete", **result, **hints, "_meta": {"io.modelcontextprotocol/serverInfo": SERVER_INFO}}

    def _call_method(self, method: str, params: dict[str, Any], version: str) -> dict[str, Any]:
        stateless = version in STATELESS_PROTOCOL_VERSIONS
        if method == "initialize" and not stateless:
            wanted = params.get("protocolVersion")
            self.negotiated_protocol = wanted if wanted in SUPPORTED_PROTOCOL_VERSIONS else SUPPORTED_PROTOCOL_VERSIONS[0]
            return {"protocolVersion": self.negotiated_protocol, "capabilities": CAPABILITIES, "serverInfo": SERVER_INFO}
        if method == "ping" and not stateless:
            return {}
        if method in ("tools/list", "resources/list", "resources/templates/list") and params.get("cursor") is not None:
            raise _RpcError(-32602, "Invalid cursor")  # every list fits on one page, so no cursor was ever given out
        if method == "tools/list":
            return {
                "tools": build_tool_definitions(
                    allow_online=self.allow_online,
                    include_workspace=self.allow_file_paths and self.workspace_path is not None,
                    enable_workspace_proposals=self.enable_workspace_proposals,
                )
            }
        if method == "tools/call":
            return self._call_tool(params, version)
        if method == "resources/list":
            return {"resources": _list_skill_resources()}
        if method == "resources/templates/list":
            return {"resourceTemplates": []}
        if method == "resources/read":
            uri = params.get("uri")
            if not isinstance(uri, str) or not uri:
                raise _RpcError(-32602, "Missing or invalid resource 'uri'")
            res = _read_skill_resource(uri)
            if res is None:
                code, data = (-32602, {"uri": uri[:200]}) if stateless else (-32002, None)
                raise _RpcError(code, f"Resource not found: {uri[:200]}", data)
            return {"contents": [res]}
        raise _RpcError(
            -32601, f"Method not found: {method[:200]}", status=HTTPStatus.NOT_FOUND if stateless else HTTPStatus.OK
        )

    def _call_tool(self, params: dict[str, Any], version: str) -> dict[str, Any]:
        name = params.get("name")
        arguments = params.get("arguments")
        if arguments is None:
            arguments = {}
        if not isinstance(name, str) or not name:
            raise _RpcError(-32602, "Missing or invalid tool name")
        if not isinstance(arguments, dict):
            raise _RpcError(-32602, "Tool 'arguments' must be a JSON object")
        try:
            payload = self.dispatch_tool(name, arguments)
            text = json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False)
            # Clients that receive both text and structuredContent get the entire catalog twice.
            if name == "archives_list_open" and len(text) > MAX_PAGE_CHARS:
                text = json.dumps(payload, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
        except UnknownToolError as exc:
            raise _RpcError(-32602, str(exc)) from exc
        except InvalidToolParamsError as exc:
            if version < "2025-11-25":
                raise _RpcError(-32602, str(exc)) from exc
            # Newer versions want this in the tool's answer, where the model sees it and can correct itself.
            return self._tool_error(str(exc))
        except OSError as exc:
            # str() of a system error shows the full path; strerror is the reason alone.
            return self._tool_error(exc.strerror or str(exc))
        except ValueError as exc:
            return self._tool_error(str(exc))
        except Exception:
            LOG.exception("Unexpected error in the tool %s", name)
            return self._tool_error("Internal tool execution error")
        result: dict[str, Any] = {
            "content": [{"type": "text", "text": text}],
            # A look-up that failed is a failed call, not an answer without hits. (gedcom_validate says ok=false about
            # a tree with errors, and that is an answer.)
            "isError": name in ("archives_query_public", "gedcom_trace_lineage", "workspace_propose_edit")
            and payload.get("ok") is False,
        }
        if version >= "2025-06-18":
            result["structuredContent"] = payload
        return result

    @staticmethod
    def _tool_error(message: str) -> dict[str, Any]:
        return {"content": [{"type": "text", "text": json.dumps({"error": message}, ensure_ascii=False)}], "isError": True}

    def handle_request(self, request: Any) -> dict[str, Any] | list[dict[str, Any]] | None:
        if isinstance(request, list):
            if not request:
                return _error_reply(None, -32600, "Empty batch")
            if len(request) > MAX_BATCH_ITEMS:
                return _error_reply(None, -32600, f"A batch may hold at most {MAX_BATCH_ITEMS} messages")
            responses = [r for item in request if (r := self._handle_single(item)) is not None]
            return responses or None
        return self._handle_single(request)


def _reconfigure_utf8_stdio() -> None:
    # "surrogateescape" lets a line with broken bytes reach the loop, which answers it like any other bad line.
    for stream, errors in ((sys.stdin, "surrogateescape"), (sys.stdout, "strict")):
        reconf = getattr(stream, "reconfigure", None)
        if callable(reconf):
            with contextlib.suppress(Exception):
                reconf(encoding="utf-8", errors=errors, newline="\n")


def run_stdio(server: GenealogyMCPServer) -> None:
    """Serve newline-delimited JSON-RPC 2.0 MCP messages on stdin/stdout."""
    _reconfigure_utf8_stdio()
    while raw_line := sys.stdin.readline(MAX_STDIO_LINE_BYTES + 1):
        resp: dict[str, Any] | list[dict[str, Any]] | None
        if len(raw_line.encode("utf-8", errors="replace")) > MAX_STDIO_LINE_BYTES:
            # Skip the rest of the line as well, or its tail would be taken for messages of their own.
            while raw_line and not raw_line.endswith("\n"):
                raw_line = sys.stdin.readline(65_536)
            resp = _error_reply(None, -32600, "Message exceeds maximum allowed size")
        elif not (line := raw_line.strip()):
            continue
        else:
            try:
                message = _parse_json(line)
            except ValueError:
                resp = _error_reply(None, -32700, "Parse error")
            else:
                resp = server.handle_request(message)
        if resp is not None:
            sys.stdout.write(_to_wire(resp).decode("utf-8") + "\n")
            sys.stdout.flush()


class _DeadlineReader(io.RawIOBase):
    """Reads a socket with one deadline for the whole request, however slowly the bytes arrive."""

    def __init__(self, sock: socket.socket, seconds: float) -> None:
        super().__init__()
        self._sock = sock
        self._deadline = time.monotonic() + seconds

    def readable(self) -> bool:
        return True

    def readinto(self, buffer: Any) -> int:
        remaining = self._deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("Request took too long")
        self._sock.settimeout(remaining)
        return self._sock.recv_into(buffer)


class _BoundedThreadingHTTPServer(ThreadingHTTPServer):
    """One thread per connection, a fixed number of connections, and a port of its own."""

    daemon_threads = True
    request_queue_size = 32
    # On Windows SO_REUSEADDR would let a second program take over the same port.
    allow_reuse_address = os.name != "nt"
    allow_reuse_port = False

    def __init__(self, address: tuple[str, int], handler: type[BaseHTTPRequestHandler]) -> None:
        if ":" in address[0]:
            self.address_family = socket.AF_INET6
        self._slots = threading.BoundedSemaphore(HTTP_MAX_CONCURRENT)
        super().__init__(address, handler)

    def server_bind(self) -> None:
        exclusive = getattr(socket, "SO_EXCLUSIVEADDRUSE", None)  # exists on Windows only
        if exclusive is not None:
            self.socket.setsockopt(socket.SOL_SOCKET, exclusive, 1)
        # Not HTTPServer.server_bind: that one looks up this computer's name in the network.
        socketserver.TCPServer.server_bind(self)
        self.server_name = str(self.server_address[0])
        self.server_port = self.server_address[1]

    def process_request(self, request: Any, client_address: Any) -> None:
        if not self._slots.acquire(blocking=False):
            with contextlib.suppress(OSError):
                request.sendall(b"HTTP/1.0 503 Service Unavailable\r\nRetry-After: 1\r\nContent-Length: 0\r\n\r\n")
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            self._slots.release()
            raise

    def process_request_thread(self, request: Any, client_address: Any) -> None:
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._slots.release()

    def handle_error(self, request: Any, client_address: Any) -> None:
        if not isinstance(sys.exc_info()[1], OSError):  # a client that hangs up needs no traceback
            super().handle_error(request, client_address)


def make_http_server(  # noqa: C901 - The request handler closes over the server's transport settings.
    server: GenealogyMCPServer,
    host: str = "127.0.0.1",
    port: int = 8765,
    *,
    allowed_origins: tuple[str, ...] = (),
    allowed_hosts: tuple[str, ...] = (),
) -> ThreadingHTTPServer:
    """Create a hardened stateless Streamable HTTP MCP server (POST /mcp, GET /health)."""
    # Never allow local filesystem access over HTTP transport.
    server.allow_file_paths = False
    server.enable_workspace_proposals = False
    allowed_hostnames = set(LOOPBACK_HOSTS)
    if host not in WILDCARD_HOSTS:
        allowed_hostnames.add(host.lower())
    for name in allowed_hosts:
        parsed_name = _HOST_PORT_RE.fullmatch(name.strip())
        if parsed_name is None:
            raise ValueError(f"not a host name: {name!r}")
        allowed_hostnames.add(parsed_name.group(1).strip("[]").lower())
    allowed_origin_set = {o.rstrip("/").lower() for o in allowed_origins if o}

    class Handler(BaseHTTPRequestHandler):
        def setup(self) -> None:
            super().setup()
            self.rfile.close()
            self.rfile = io.BufferedReader(_DeadlineReader(self.connection, HTTP_SOCKET_TIMEOUT_S))

        def finish(self) -> None:
            super().finish()
            # Say "done", then take in what the client still sends. Closing with unread input would reset the
            # connection: the client could lose the answer, and Windows could keep the port busy.
            deadline = time.monotonic() + HTTP_LINGER_S
            left = 8 * MAX_HTTP_BODY_BYTES
            try:
                self.connection.shutdown(socket.SHUT_WR)
                while left > 0 and (remaining := deadline - time.monotonic()) > 0:
                    self.connection.settimeout(remaining)
                    chunk = self.connection.recv(65_536)
                    if not chunk:
                        break
                    left -= len(chunk)
            except OSError:
                pass

        def version_string(self) -> str:
            return "open-genealogy-mcp"

        def log_message(self, fmt: str, *args: Any) -> None:
            return

        def _send_json(
            self,
            status: int,
            body: dict[str, Any] | list[dict[str, Any]] | None = None,
            extra_headers: dict[str, str] | None = None,
        ) -> None:
            raw = b"" if body is None else _to_wire(body)
            self.connection.settimeout(HTTP_SOCKET_TIMEOUT_S)
            self.send_response(status)
            if body is not None:
                self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("X-Content-Type-Options", "nosniff")
            if extra_headers:
                for k, v in extra_headers.items():
                    self.send_header(k, v)
            self.end_headers()
            self.wfile.write(raw)

        def _check_host_and_origin(self) -> bool:
            hosts = self.headers.get_all("Host") or []
            parsed_host = _HOST_PORT_RE.fullmatch(hosts[0].strip()) if len(hosts) == 1 else None
            if parsed_host is None:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Missing or invalid Host header"})
                return False
            if parsed_host.group(1).strip("[]").lower() not in allowed_hostnames:
                self._send_json(HTTPStatus.FORBIDDEN, {"error": "Untrusted Host header"})
                return False
            for origin in self.headers.get_all("Origin") or []:
                scheme, _, authority = origin.strip().rstrip("/").lower().partition("://")
                parsed_origin = _HOST_PORT_RE.fullmatch(authority) if scheme in {"http", "https"} else None
                loopback = parsed_origin is not None and parsed_origin.group(1).strip("[]") in LOOPBACK_HOSTS
                if not loopback and origin.strip().rstrip("/").lower() not in allowed_origin_set:
                    self._send_json(HTTPStatus.FORBIDDEN, {"error": "Untrusted Origin header"})
                    return False
            return True

        def do_GET(self) -> None:
            if not self._check_host_and_origin():
                return
            if self.path == "/health":
                self._send_json(
                    HTTPStatus.OK,
                    {"ok": True, "server": "open-genealogy-mcp", "version": __version__, "online": server.allow_online},
                )
                return
            if self.path == "/mcp":
                self._send_json(
                    HTTPStatus.METHOD_NOT_ALLOWED,
                    {"error": "GET /mcp SSE stream is not enabled on stateless transport; use POST /mcp"},
                    extra_headers={"Allow": "POST"},
                )
                return
            self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not found"})

        def do_DELETE(self) -> None:
            if not self._check_host_and_origin():
                return
            if self.path == "/mcp":
                self._send_json(
                    HTTPStatus.METHOD_NOT_ALLOWED,
                    {"error": "DELETE /mcp session termination is not applicable on stateless transport"},
                    extra_headers={"Allow": "POST"},
                )
                return
            self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not found"})

        def _body_length(self) -> int | None:
            """The declared body size, or None after an error answer has been sent."""
            declared = self.headers.get_all("Content-Length") or []
            if not declared:
                self._send_json(HTTPStatus.LENGTH_REQUIRED, {"error": "Content-Length header required"})
                return None
            if (
                len(declared) > 1
                or "Transfer-Encoding" in self.headers
                or not re.fullmatch(r"[0-9]{1,18}", declared[0].strip())
            ):
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Invalid Content-Length"})
                return None
            length = int(declared[0])
            if length == 0:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Empty request body"})
                return None
            if length > MAX_HTTP_BODY_BYTES:
                self._send_json(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, {"error": "Body size exceeds limit"})
                return None
            return length

        def _stated_version(self, message: Any) -> str | None:
            """The version in the headers. Stateless versions repeat parts of the body there; both must agree."""

            def header(name: str) -> str | None:
                values = self.headers.get_all(name)
                return ", ".join(values).strip(" \t") if values else None

            version = header("MCP-Protocol-Version")
            body_versions = _versions_named_in(message)
            # Named in the header or in the body, it is the same version and it has no batches. The
            # header alone was read here, so a batch that named it in its own entries was answered.
            if isinstance(message, list) and (
                version in STATELESS_PROTOCOL_VERSIONS or any(named in STATELESS_PROTOCOL_VERSIONS for named in body_versions)
            ):
                raise _RpcError(-32600, "This protocol version has no batches", status=HTTPStatus.BAD_REQUEST)
            request = message if isinstance(message, dict) and "id" in message else {}
            method = request.get("method")
            params = _object_or_empty(request.get("params"))
            # One pair per version the body names, so that every entry of a batch is compared, not one.
            pairs: list[tuple[str, str | None, object]] = [("MCP-Protocol-Version", version, named) for named in body_versions]
            if version in STATELESS_PROTOCOL_VERSIONS:
                pairs.append(("Mcp-Method", header("Mcp-Method"), method))
                if method in ("tools/call", "resources/read"):
                    target = params.get("name" if method == "tools/call" else "uri")
                    pairs.append(("Mcp-Name", _decode_header(header("Mcp-Name")), target))
            for name, in_header, in_body in pairs:
                if isinstance(in_body, str) and in_header != in_body:
                    raise _RpcError(
                        -32020, f"Header mismatch: {name} is not the value in the body", status=HTTPStatus.BAD_REQUEST
                    )
            if version is not None and version not in ALL_PROTOCOL_VERSIONS:
                raise _unsupported_version(version)
            return version

        def do_POST(self) -> None:
            if not self._check_host_and_origin():
                return
            if self.path != "/mcp":
                self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not found"})
                return
            ctype = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
            if ctype != "application/json":
                self._send_json(HTTPStatus.UNSUPPORTED_MEDIA_TYPE, {"error": "Content-Type must be application/json"})
                return
            accept = (self.headers.get("Accept") or "*/*").lower()
            if "*/*" not in accept and "application/json" not in accept and "application/*" not in accept:
                self._send_json(HTTPStatus.NOT_ACCEPTABLE, {"error": "Accept must allow application/json"})
                return
            length = self._body_length()
            if length is None:
                return
            try:
                raw = self.rfile.read(length)
            except TimeoutError:
                self._send_json(HTTPStatus.REQUEST_TIMEOUT, {"error": "Request body did not arrive in time"})
                return
            try:
                message = _parse_json(raw.decode("utf-8"))
            except ValueError:
                self._send_json(HTTPStatus.BAD_REQUEST, _error_reply(None, -32700, "Parse error"))
                return
            # Stateless HTTP has no shared negotiation: initialize affects only
            # this request, while later calls carry their own protocol header.
            request_server = copy.copy(server)
            request_server._core_loader = lambda: server.core
            try:
                version = self._stated_version(message)
            except _RpcError as exc:
                raw_id = message.get("id") if isinstance(message, dict) else None
                req_id = raw_id if _is_request_id(raw_id) else None
                self._send_json(exc.status, _error_reply(req_id, exc.code, str(exc), exc.data))
                return
            if version is not None:
                request_server.negotiated_protocol = version
            resp = request_server.handle_request(message)
            status = request_server.http_status if isinstance(resp, dict) else HTTPStatus.OK
            self._send_json(HTTPStatus.ACCEPTED if resp is None else status, resp)

    return _BoundedThreadingHTTPServer((host, port), Handler)


def _port_number(text: str) -> int:
    port = int(text)
    if not 0 <= port <= 65_535:
        raise argparse.ArgumentTypeError("must be between 0 and 65535")
    return port


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="open-genealogy-mcp",
        description="Privacy-first MCP server for open-genealogy-kit. Read-only by default.",
        allow_abbrev=False,
    )
    parser.add_argument("--online", action="store_true", help="Enable allowlisted HTTPS public archive queries.")
    parser.add_argument("--workspace", metavar="DB", help="Enable redacted workspace reads for this database (stdio only).")
    parser.add_argument(
        "--enable-workspace-proposals",
        action="store_true",
        help="Allow staging only for --workspace DB (stdio only). Human review stays in the local CLI.",
    )
    parser.add_argument(
        "--allowed-dir",
        action="append",
        default=[],
        help="Restrict local GEDCOM, vault and workspace access (stdio mode) to this directory (repeatable).",
    )
    parser.add_argument("--http", action="store_true", help="Run stateless Streamable HTTP transport instead of stdio.")
    parser.add_argument("--host", default="127.0.0.1", help="Bind host for --http mode (default 127.0.0.1).")
    parser.add_argument("--port", type=_port_number, default=8765, help="Bind port for --http mode (default 8765).")
    parser.add_argument(
        "--allow-non-loopback",
        action="store_true",
        help="Explicitly allow binding --http to a non-loopback address (place behind TLS/auth reverse proxy).",
    )
    parser.add_argument(
        "--allow-origin",
        action="append",
        default=[],
        help="Additional trusted Origin for --http mode (repeatable).",
    )
    parser.add_argument(
        "--allow-host",
        action="append",
        default=[],
        help="Additional host name that clients use to reach --http mode (repeatable; needed with 0.0.0.0 or ::).",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parsed = parser.parse_args(argv)

    if parsed.workspace is not None and (parsed.http or not parsed.workspace.strip()):
        parser.error("--workspace requires a local database path and is available only over stdio.")
    if parsed.enable_workspace_proposals and (parsed.workspace is None or parsed.http):
        parser.error("--enable-workspace-proposals requires --workspace DB over stdio.")
    if parsed.http and parsed.host.lower() not in LOOPBACK_HOSTS and not parsed.allow_non_loopback:
        parser.error("Refusing to bind --http to non-loopback host without --allow-non-loopback.")

    if any(not d.strip() for d in parsed.allowed_dir):
        parser.error("--allowed-dir must not be empty.")
    try:
        srv = GenealogyMCPServer(
            allow_online=parsed.online,
            allow_file_paths=not parsed.http,
            workspace_path=parsed.workspace,
            enable_workspace_proposals=parsed.enable_workspace_proposals,
            allowed_dirs=tuple(Path(d) for d in parsed.allowed_dir),
        )
    except (OSError, RuntimeError, ValueError) as exc:
        parser.error(f"Cannot use --allowed-dir: {exc}")
    for folder in srv.allowed_dirs:
        if not folder.is_dir():
            print(f"{parser.prog}: warning: --allowed-dir folder not found: {folder}", file=sys.stderr)
    if parsed.http:
        if parsed.host in WILDCARD_HOSTS and not parsed.allow_host:
            print(f"{parser.prog}: note: only 'localhost' requests are answered; add --allow-host NAME.", file=sys.stderr)
        try:
            httpd = make_http_server(
                srv,
                host=parsed.host,
                port=parsed.port,
                allowed_origins=tuple(parsed.allow_origin),
                allowed_hosts=tuple(parsed.allow_host),
            )
        except (OSError, ValueError) as exc:
            parser.error(f"Cannot start --http on {parsed.host!r} port {parsed.port}: {exc}")
        try:
            httpd.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            httpd.server_close()
        return 0
    try:
        run_stdio(srv)
    except KeyboardInterrupt:
        pass
    except OSError:
        # The client closed the pipe. Python flushes stdout once more at exit; let that go nowhere.
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
