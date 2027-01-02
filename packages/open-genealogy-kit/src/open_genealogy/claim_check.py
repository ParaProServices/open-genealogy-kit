"""Check exact, single-valued claims against a separate offline record catalogue."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from typing import Any

from .archives import query_open_archive


def _text(value: object) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError("Expected a non-empty string")
    return value.strip()


def check_claim(
    subject: str,
    field: str,
    value: str,
    citations: Sequence[str],
    catalogue: Mapping[str, Mapping[str, Any]],
    *,
    record_type: str | None = None,
    quote: str | None = None,
    online: bool = False,
    _cache: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Compare one assertion with locally transcribed fields, without dereferencing URLs.

    The catalogue supplies stable subject and underlying record identifiers. The score
    measures distinct supporting records per supporting citation, not factual confidence.
    """
    subject, field, value = _text(subject), _text(field), _text(value)
    if not isinstance(online, bool):
        raise ValueError("Expected a boolean for online archive checks")
    if isinstance(citations, (str, bytes)):
        raise ValueError("Expected a list of citation identifiers")
    reasons: dict[str, list[str]] = {
        "unresolved": [],
        "wrong_subject": [],
        "missing_field": [],
        "conflicting": [],
        "supporting": [],
        "duplicates": [],
        "circular": [],
        "wrong_type": [],
        "quote_mismatch": [],
        "manual_verification": [],
    }
    cache = {} if _cache is None else _cache
    supporting_records: set[str] = set()
    seen: set[str] = set()
    for raw in citations:
        citation = _text(raw)
        record, problem = _resolve(citation, catalogue, online, cache)
        if problem:
            reasons[problem].append(citation)
            continue
        record_id = _text(record.get("record_id"))
        if record_id in seen:
            reasons["duplicates"].append(citation)
        seen.add(record_id)
        mismatch = _mismatch(record, subject, record_type, quote)
        if mismatch:
            reasons[mismatch].append(citation)
            continue
        fields = record.get("fields")
        if not isinstance(fields, Mapping):
            raise ValueError("Expected a mapping of recorded fields")
        actual = fields.get(field)
        if actual is None or (isinstance(actual, str) and not actual.strip()):
            reasons["missing_field"].append(citation)
        elif _text(actual) != value:
            reasons["conflicting"].append(citation)
        else:
            reasons["supporting"].append(citation)
            supporting_records.add(record_id)

    count = len(reasons["supporting"])
    if reasons["conflicting"]:
        verdict = "contradicted"
    elif count:
        verdict = "supported"
    elif seen:
        verdict = "unsupported"
    else:
        verdict = "unverifiable"
    return {
        "verdict": verdict,
        "independent_records": len(supporting_records),
        "independence_score": len(supporting_records) / count if count else 0.0,
        **reasons,
    }


def _mismatch(record: Mapping[str, Any], subject: str, record_type: str | None, quote: str | None) -> str:
    if _text(record.get("subject")) != subject:
        return "wrong_subject"
    if record_type and record_type != record.get("record_type"):
        return "wrong_type"
    transcript = record.get("transcript")
    if quote and (not isinstance(transcript, str) or quote not in transcript):
        return "quote_mismatch"
    return ""


def _lookup(lookup: object) -> str:
    """Only catalogue-owned queries go to the policy-enforcing archive client."""
    if not isinstance(lookup, dict) or not isinstance(lookup.get("query"), dict):
        raise ValueError("Expected an archive lookup with a query object")
    url = _text(lookup.get("url"))
    result = query_open_archive(_text(lookup.get("archive_id")), lookup["query"], allow_online=True)
    if not result["ok"]:
        return "manual_verification"
    return "" if any(item.get("url") == url for item in result["records"]) else "unresolved"


def _resolve(
    citation: str, catalogue: Mapping[str, Mapping[str, Any]], online: bool, cache: dict[str, str]
) -> tuple[Mapping[str, Any], str]:
    chain: set[str] = set()
    while citation not in chain:
        chain.add(citation)
        record = catalogue.get(citation)
        if record is None:
            return {}, "unresolved"
        if not isinstance(record, Mapping):
            raise ValueError("Expected a catalogue entry")
        if "derived_from" not in record:
            if online and "lookup" in record and citation not in cache:
                cache[citation] = _lookup(record["lookup"])
            return record, cache.get(citation, "")
        if len(record) != 1:
            raise ValueError("A derived citation must only reference its source")
        citation = _text(record["derived_from"])
    return {}, "circular"


def _unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Duplicate JSON key")
    return result


def parse_catalogue(text: str) -> dict[str, Any]:
    data = json.loads(text, object_pairs_hook=_unique)
    if not isinstance(data, dict):
        raise ValueError("Expected a catalogue keyed by citation ID")
    return data


def _claims(text: str) -> list[Any]:
    rows = json.loads(text, object_pairs_hook=_unique)
    if not isinstance(rows, list) or not rows:
        raise ValueError("Expected a non-empty list of claims")
    return rows


def parse_report(text: str) -> list[Any]:
    """Extract explicit fenced claims from a report. Never infer facts from narrative prose."""
    if text.lstrip().startswith(("[", "{")):
        return _claims(text)
    claims: list[Any] = []
    block: list[str] | None = None
    for line in text.splitlines():
        if block is None:
            if line.strip() == "```claims":
                block = []
        elif line.strip() == "```":
            claims.extend(_claims("\n".join(block)))
            block = None
        else:
            block.append(line)
    if block is not None or not claims:
        raise ValueError("Expected complete fenced claims blocks")
    return claims


def _validate_claim(row: object) -> dict[str, Any]:
    required = {"subject", "field", "value", "record_type"}
    if not isinstance(row, dict) or row.keys() - required - {"citations", "quote"}:
        raise ValueError("Expected a claim with known fields")
    refs = row.get("citations")
    if not isinstance(refs, list):
        raise ValueError("Expected a list of citation IDs")
    return {
        **{key: _text(row.get(key)) for key in required},
        "citations": [_text(ref) for ref in refs],
        "quote": _text(row["quote"]) if "quote" in row else None,
    }


def check_report(claims: list[Any], catalogue: Mapping[str, Mapping[str, Any]], *, online: bool = False) -> dict[str, Any]:
    """Preserve input order and report citation IDs without repeating personal facts."""
    if not claims:
        raise ValueError("No claims to check")
    rows = [_validate_claim(row) for row in claims]
    cache: dict[str, str] = {}
    results = [check_claim(**row, catalogue=catalogue, online=online, _cache=cache) for row in rows]
    ok = all(
        row["verdict"] == "supported" and len(row["supporting"]) == len(claim["citations"]) and not row["duplicates"]
        for row, claim in zip(results, rows, strict=True)
    )
    return {"ok": ok, "claims": results}
