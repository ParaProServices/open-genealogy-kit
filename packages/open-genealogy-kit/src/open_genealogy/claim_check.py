"""Check exact, single-valued claims against a separate offline record catalogue."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any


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
) -> dict[str, Any]:
    """Compare one assertion with locally transcribed fields, without dereferencing URLs.

    The catalogue supplies stable subject and underlying record identifiers. The score
    measures distinct supporting records per supporting citation, not factual confidence.
    """
    subject, field, value = _text(subject), _text(field), _text(value)
    if isinstance(citations, (str, bytes)):
        raise ValueError("Expected a list of citation identifiers")
    reasons: dict[str, list[str]] = {
        "unresolved": [],
        "wrong_subject": [],
        "missing_field": [],
        "conflicting": [],
        "supporting": [],
        "duplicates": [],
    }
    supporting_records: set[str] = set()
    seen: set[str] = set()
    for raw in citations:
        citation = _text(raw)
        record = catalogue.get(citation)
        if record is None:
            reasons["unresolved"].append(citation)
            continue
        record_id = _text(record.get("record_id"))
        if record_id in seen:
            reasons["duplicates"].append(citation)
        seen.add(record_id)
        if _text(record.get("subject")) != subject:
            reasons["wrong_subject"].append(citation)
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
