"""Command-line interface for open-genealogy-kit (``open-genealogy``).

All commands default to offline execution and living-person privacy redaction.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
import tarfile
import zipfile
import zlib
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from . import __version__, workspace as ws
from .ahnentafel import build_ahnentafel_tracker, render_ahnentafel_markdown
from .archives import build_archive_search_urls, list_open_archives, query_open_archive
from .atlas import export_atlas_html
from .citations import SUPPORTED_SOURCE_TYPES, format_citation
from .dna import analyze_shared_cm, check_xdna_inheritance
from .epistemic import (
    _refuse_unknown_fields,
    apply_atomic_delta,
    apply_delta_file,
    evaluate_blind_verification,
    evaluate_disambiguation,
    grade_epistemic_claim,
    summarize_negative_coverage,
)
from .gedcom import (
    MAX_GEDCOM_BYTES,
    GedcomTree,
    decode_gedcom,
    diff_trees,
    parse_gedcom,
    parse_genealogy_date,
    search_people,
    trace_lineage,
    validate_gedcom,
)
from .gps import evaluate_gps
from .ingest import PLATFORMS, import_gedcom
from .pii_guard import scan_path_for_pii
from .privacy import redact_tree
from .vault_validator import validate_markdown_vault

EXIT_PROBLEM_FOUND = 3  # with --strict; 1 is a command that failed, 2 a wrong option


def _read_text(path_str: str) -> str:
    return Path(path_str).read_text(encoding="utf-8-sig")


def _load_tree(path_str: str) -> GedcomTree:
    with open(path_str, "rb") as fh:
        data = fh.read(MAX_GEDCOM_BYTES + 1)
    if len(data) > MAX_GEDCOM_BYTES:
        raise ValueError(f"{path_str} exceeds the maximum size of {MAX_GEDCOM_BYTES} bytes")
    return parse_gedcom(decode_gedcom(data))


def _load_people(path_str: str) -> GedcomTree:
    """Like :func:`_load_tree`, but an HTML page or an empty file is an error, not a tree without people."""
    tree = _load_tree(path_str)
    if not tree.individuals:
        raise ValueError(f"No individual record found in {path_str}; this may not be a GEDCOM file")
    return tree


def _living_cutoff(raw: str) -> int:
    years = int(raw)
    if years < 110:
        raise argparse.ArgumentTypeError("must be at least 110; use --no-redact to show living people on purpose")
    return years


def _found_a_problem(command: str, result: dict[str, Any]) -> bool:
    """What ``--strict`` turns into exit code 3."""
    if command == "pii-scan":
        return not (result["clean"] and result["complete"])  # a file that was not read may hold anything
    return not next(result[key] for key in ("accepted", "valid", "ok") if key in result)


def _print_output(data: Any) -> None:
    print(json.dumps(data, indent=2, ensure_ascii=False))


def _json_argument(raw: str) -> Any:
    """Workspace options accept inline JSON or a path to a local JSON document."""
    return json.loads(raw if raw.lstrip().startswith(("{", "[")) else _read_text(raw))


def _workspace_command(args: argparse.Namespace) -> dict[str, Any]:
    cmd = args.workspace_cmd
    if cmd == "init":
        return ws.init_workspace(args.db)
    if cmd == "import":
        return import_gedcom(args.db, args.file, platform=args.platform, reviewer=args.reviewer)
    if cmd == "summary":
        return ws.workspace_summary(args.db)
    if cmd == "entities":
        return ws.workspace_entities(args.db, kind=args.kind, limit=args.limit, offset=args.offset)
    if cmd == "audit":
        return ws.workspace_audit(args.db, limit=args.limit, offset=args.offset, include_decisions=args.include_decisions)
    if cmd == "list-proposals":
        return ws.workspace_list_proposals(args.db, state=args.state, limit=args.limit, offset=args.offset)
    if cmd == "diff-proposal":
        return ws.diff_proposal(args.db, args.proposal_id)
    if cmd == "questions":
        report = ws.build_questions_report(args.db, args.root, args.format, args.living_cutoff, not args.no_redact)
        if args.output is not None:
            ws.write_questions_report(args.db, args.output, report)
        return {"ok": True, "format": args.format, "redact_living": not args.no_redact,
                **({"report": report} if args.output is None else {"output": args.output})}
    refs = _json_argument(args.evidence_refs) if args.evidence_refs is not None else args.evidence_ref
    decision = {"reasoning": args.reasoning, "evidence_refs": refs}
    if cmd == "undo-import":
        return ws.undo_import_batch(args.db, args.batch_id, reviewer=args.reviewer, **decision)
    if cmd == "record-evidence":
        citation = args.source_citation
        if citation.lstrip().startswith("{"):
            citation = _json_argument(citation)
        return ws.record_gps_assertion(
            args.db, args.entity_id, claim_type=args.claim_type, value=args.value, source_citation=citation,
            source_type=args.source_type, information_type=args.information_type, evidence_type=args.evidence_type,
            source_id=args.source_id, derived_from=args.derived_from, analysis=args.analysis,
            status=args.status, basis=args.basis, resolved=args.resolved, resolution_rationale=args.resolution_rationale,
            reviewer=args.reviewer, **decision,
        )
    if cmd == "record-negative-search":
        return ws.record_negative_search(
            args.db, args.entity_id, archive_id=args.archive_id, collection=args.collection, query=args.query,
            date_range=args.date_range, status=args.status, hits=args.hits, notes=args.notes,
            reviewer=args.reviewer, **decision,
        )
    if cmd == "propose":
        if (args.delta is None) == (args.delta_json is None):
            raise ValueError("Supply one delta file or --delta-json.")
        return ws.propose_edit(
            args.db, _json_argument(args.delta or args.delta_json), proposer_id=args.proposer,
            expected_revision=args.expected_revision, **decision,
        )
    if cmd in {"approve", "reject"}:
        review = ws.approve_proposal if cmd == "approve" else ws.reject_proposal
        return review(args.db, args.proposal_id, reviewer=args.reviewer, **decision)
    if cmd == "resolve-duplicate":
        return ws.resolve_duplicate(
            args.db, args.resolution_id, ruling=args.ruling, reviewer=args.reviewer,
            corroborating_facts=_json_argument(args.corroborating_facts), conflict_explanation=args.conflict_explanation,
            **decision,
        )
    if cmd == "undo":
        return ws.undo_event(args.db, args.event_id, reviewer=args.reviewer, **decision)
    raise ValueError("Unknown workspace command")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="open-genealogy",
        description="Zero-dependency genealogy toolkit: GEDCOM, GPS evidence, DNA cM, citations, and open archives.",
        allow_abbrev=False,
    )
    parser.add_argument("--version", action="version", version=f"open-genealogy {__version__}")
    parser.add_argument("--json", action="store_true", dest="as_json", help="Emit machine-readable JSON output")

    sub = parser.add_subparsers(dest="command", required=True)

    # parse
    p_parse = sub.add_parser("parse", help="Parse a GEDCOM 5.5.1/7.0 file", allow_abbrev=False)
    p_parse.add_argument("file", help="Path to .ged file")
    p_parse.add_argument("--no-redact", action="store_true", help="Disable living-person redaction (unsafe for sharing)")
    p_parse.add_argument("--reference-year", type=int, default=None, help="Reference year for 110-year living heuristic")

    # validate
    p_val = sub.add_parser("validate", help="Audit a GEDCOM file for errors, cycles, and timeline conflicts", allow_abbrev=False)
    p_val.add_argument("file", help="Path to .ged file")
    p_val.add_argument("--no-redact", action="store_true", help="Include living-person dates in validation messages")
    p_val.add_argument("--reference-year", type=int, default=None)

    # trace
    p_trace = sub.add_parser("trace", help="Trace ancestors, descendants, or both from an individual XREF", allow_abbrev=False)
    p_trace.add_argument("file", help="Path to .ged file")
    p_trace.add_argument("xref", help="Individual XREF, e.g. @I1@")
    p_trace.add_argument("--direction", choices=("ancestors", "descendants", "both"), default="ancestors")
    p_trace.add_argument("--max-generations", type=int, default=8)
    p_trace.add_argument("--no-redact", action="store_true")
    p_trace.add_argument("--reference-year", type=int, default=None)

    # search
    p_search = sub.add_parser("search", help="Search individuals in a GEDCOM file", allow_abbrev=False)
    p_search.add_argument("file", help="Path to .ged file")
    p_search.add_argument("query", help="Name, Soundex token, place, or year/range")
    p_search.add_argument("--limit", type=int, default=25)
    p_search.add_argument("--no-redact", action="store_true")
    p_search.add_argument("--reference-year", type=int, default=None)

    # diff
    p_diff = sub.add_parser("diff", help="Compare two GEDCOM files", allow_abbrev=False)
    p_diff.add_argument("file_a", help="First .ged file")
    p_diff.add_argument("file_b", help="Second .ged file")
    p_diff.add_argument("--no-redact", action="store_true")
    p_diff.add_argument("--reference-year", type=int, default=None)

    # date
    p_date = sub.add_parser("date", help="Parse and normalize a genealogy date string", allow_abbrev=False)
    p_date.add_argument("raw_date", help="GEDCOM date string, e.g. 'BET 1870 AND 1875'")

    # gps
    p_gps = sub.add_parser("gps", help="Evaluate a JSON GPS evidence ledger file", allow_abbrev=False)
    p_gps.add_argument("ledger_json", help="Path to JSON file with subject, assertions, and searches")

    # dna
    p_dna = sub.add_parser("dna", help="Analyze shared autosomal centiMorgans (Shared cM v4)", allow_abbrev=False)
    p_dna.add_argument("shared_cm", type=float, help="Shared cM value (>0 to 3750)")
    p_dna.add_argument("--segments", type=int, default=None, help="Optional number of shared segments")
    p_dna.add_argument("--endogamy", action="store_true", help="Flag suspected endogamy / pedigree collapse")

    # xdna
    p_xdna = sub.add_parser("xdna", help="Validate an X-DNA inheritance path (e.g. M F M F)", allow_abbrev=False)
    p_xdna.add_argument("path", nargs="+", help="Sequence of M/F biological sexes from tester to ancestor")

    # cite
    p_cite = sub.add_parser("cite", help="Format an Evidence Explained-style genealogy citation", allow_abbrev=False)
    p_cite.add_argument("source_type", choices=SUPPORTED_SOURCE_TYPES)
    p_cite.add_argument("--fields-json", required=True, help="JSON object string or path to JSON file of citation fields")

    # archives
    p_arch = sub.add_parser("archives", help="Browse the archive catalog, build search links, or opt-in query", allow_abbrev=False)
    arch_sub = p_arch.add_subparsers(dest="archives_cmd", required=True)

    p_al = arch_sub.add_parser("list", help="List the archives of the catalog", allow_abbrev=False)
    p_al.add_argument("--region", default=None)
    p_al.add_argument("--category", default=None)
    p_al.add_argument("--api-only", action="store_true")

    p_au = arch_sub.add_parser("urls", help="Build search links offline", allow_abbrev=False)
    p_au.add_argument("--surname", default="")
    p_au.add_argument("--given-name", default="")
    p_au.add_argument("--birth-year", type=int, default=None)
    p_au.add_argument("--location", default="")
    p_au.add_argument("--region", default=None)

    p_aq = arch_sub.add_parser("query", help="Opt-in online query against an allowlisted API archive", allow_abbrev=False)
    p_aq.add_argument("archive_id", help="Archive ID from `archives list --api-only`")
    p_aq.add_argument("--query", default="")
    p_aq.add_argument("--surname", default="")
    p_aq.add_argument("--given-name", default="")
    p_aq.add_argument("--limit", type=int, default=10)
    p_aq.add_argument("--online", action="store_true", help="Explicitly opt in to HTTPS query")
    p_aq.add_argument("--timeout", type=float, default=10.0)

    # ahnentafel
    p_ahn = sub.add_parser("ahnentafel", help="Build a backward-only Ahnentafel ancestor & brick-wall tracker", allow_abbrev=False)
    p_ahn.add_argument("file", help="Path to .ged file")
    p_ahn.add_argument("xref", help="Root individual XREF, e.g. @I1@")
    p_ahn.add_argument("--max-generations", type=int, default=6)
    p_ahn.add_argument("--format", choices=("json", "markdown"), default="json", dest="out_format")
    p_ahn.add_argument("--no-redact", action="store_true")
    p_ahn.add_argument("--reference-year", type=int, default=None)

    # export-atlas
    p_atl = sub.add_parser("export-atlas", help="Export a self-contained offline zero-CDN HTML genealogy atlas", allow_abbrev=False)
    p_atl.add_argument("file", help="Path to .ged file")
    p_atl.add_argument("--output", "-o", required=True, help="Output .html file path")
    p_atl.add_argument("--root", default=None, help="Optional root individual XREF for pedigree tab")
    p_atl.add_argument("--title", default="Genealogy Research Atlas", help="HTML document title")
    p_atl.add_argument("--max-generations", type=int, default=6)
    p_atl.add_argument("--living-cutoff", type=_living_cutoff, default=110, help="Years after a birth until which a person counts as living (110 or more)")
    p_atl.add_argument("--no-redact", action="store_true")
    p_atl.add_argument("--reference-year", type=int, default=None)

    # epistemic-check
    p_epi = sub.add_parser("epistemic-check", help="Audit an Epistemic Schema v2 claim or blind verifier JSON file", allow_abbrev=False)
    p_epi.add_argument("claim_json", help="Path to JSON file containing a claim (and optional verifier_packet)")

    # disambiguate-check
    p_dis = sub.add_parser("disambiguate-check", help="Audit a namesake disambiguation ledger JSON file", allow_abbrev=False)
    p_dis.add_argument("ledger_json", help="Path to JSON file with candidate_a, candidate_b, ruling, and facts")

    # coverage-report
    p_cov = sub.add_parser("coverage-report", help="Summarize negative-search coverage log JSON file", allow_abbrev=False)
    p_cov.add_argument("coverage_json", help="Path to JSON file containing a list of search coverage entries")

    # vault-validate
    p_vault = sub.add_parser("vault-validate", help="Run deterministic post-edit checks on a Markdown genealogy vault", allow_abbrev=False)
    p_vault.add_argument("vault_dir", help="Path to Markdown vault directory")
    p_vault.add_argument("--reference-year", type=int, default=None)
    p_vault.add_argument("--living-cutoff", type=_living_cutoff, default=111)

    # pii-scan
    p_pii = sub.add_parser("pii-scan", help="Scan a file, directory, .zip/.whl, or .tar.gz for PII and secrets", allow_abbrev=False)
    p_pii.add_argument("target", help="File, directory, or archive path to scan")
    p_pii.add_argument("--denylist", action="append", default=[], help="Optional denylisted name/term (repeatable)")

    # delta-apply
    p_del = sub.add_parser("delta-apply", help="Apply an atomic JSON delta patch to a snapshot file with SHA-256 OCC", allow_abbrev=False)
    p_del.add_argument("snapshot_json", help="Path to the snapshot JSON file; it is updated unless --dry-run is given")
    p_del.add_argument("delta_json", help="Path to delta operations JSON file")
    p_del.add_argument("--expected-revision", default=None)
    p_del.add_argument("--dry-run", action="store_true")

    p_ws = sub.add_parser("workspace", allow_abbrev=False, help="Manage a private local SQLite research workspace")
    ws_sub = p_ws.add_subparsers(dest="workspace_cmd", required=True)
    ws_sub.add_parser("init", allow_abbrev=False, help="Create a database that stores living people unredacted")
    p_import = ws_sub.add_parser("import", allow_abbrev=False, help="Read one GEDCOM export as an evidence batch")
    ws_sub.add_parser("summary", allow_abbrev=False, help="Count active data and pending duplicate reviews")
    p_entities = ws_sub.add_parser("entities", allow_abbrev=False, help="List canonical IDs and redact living people")
    p_audit = ws_sub.add_parser("audit", allow_abbrev=False, help="Verify the full audit chain and list events")
    p_undo = ws_sub.add_parser("undo-import", allow_abbrev=False, help="Reverse one whole import batch")
    evidence = ws_sub.add_parser("record-evidence", allow_abbrev=False, help="Log a GPS assertion and citation")
    search = ws_sub.add_parser("record-negative-search", allow_abbrev=False, help="Record search coverage and gaps")
    propose = ws_sub.add_parser("propose", allow_abbrev=False, help="Stage a delta for private review")
    queue = ws_sub.add_parser("list-proposals", allow_abbrev=False, help="List proposal IDs and review states")
    diff = ws_sub.add_parser("diff-proposal", allow_abbrev=False, help="Inspect a private, unredacted dry-run diff")
    approve = ws_sub.add_parser("approve", allow_abbrev=False, help="Approve and apply an unchanged proposal")
    reject = ws_sub.add_parser("reject", allow_abbrev=False, help="Reject a pending proposal")
    undo = ws_sub.add_parser("undo", allow_abbrev=False, help="Compensate a research event by ID")
    resolve = ws_sub.add_parser("resolve-duplicate", allow_abbrev=False, help="Decide a pending duplicate candidate")
    questions = ws_sub.add_parser("questions", allow_abbrev=False, help="Build a prioritized offline interview checklist")
    for command in ws_sub.choices.values():
        command.add_argument("db", help="Local SQLite workspace path")
    p_import.add_argument("file", help="GEDCOM export to read")
    p_import.add_argument("--platform", choices=PLATFORMS, default="auto")
    p_import.add_argument("--reviewer", default="local", help="Self-reported reviewer (default: local)")
    p_undo.add_argument("batch_id", help="Import batch ID, e.g. B000001")
    p_audit.add_argument("--include-decisions", action="store_true", help="Show private unredacted decision payloads")
    p_entities.add_argument("--kind", type=str.upper, choices=("INDI", "FAM", "SOUR", "REPO", "NOTE", "OBJE"))
    for command in (p_entities, p_audit, queue):
        command.add_argument("--limit", type=int, default=100)
        command.add_argument("--offset", type=int, default=0)
    queue.add_argument("--state", choices=("pending_approval", "approved", "rejected", "superseded"))
    for command in (evidence, search):
        command.add_argument("entity_id", help="Canonical person ID, e.g. E000001")
        command.add_argument("--reviewer", default="local")
    evidence.add_argument("--claim-type", required=True)
    evidence.add_argument("--value", required=True)
    evidence.add_argument("--source-citation", required=True, help="Full citation text or inline JSON with source_type and fields")
    evidence.add_argument("--source-type", default="derivative", choices=("original", "derivative", "authored"))
    evidence.add_argument("--information-type", default="undetermined")
    evidence.add_argument("--evidence-type", default="direct")
    evidence.add_argument("--analysis")
    evidence.add_argument("--source-id")
    evidence.add_argument("--derived-from")
    evidence.add_argument("--basis", default="unverified")
    evidence.add_argument("--status", default="candidate")
    evidence.add_argument("--resolved", action="store_true")
    evidence.add_argument("--resolution-rationale")
    search.add_argument("--archive-id", required=True)
    search.add_argument("--collection", required=True)
    search.add_argument("--query", required=True)
    search.add_argument("--date-range", default="")
    search.add_argument("--status", default="partial")
    search.add_argument("--hits", type=int, default=0)
    search.add_argument("--notes", default="")
    propose.add_argument("delta", nargs="?", help="Delta JSON file")
    propose.add_argument("--delta-json", help="Inline JSON or a path to a delta file")
    propose.add_argument("--proposer", default="local")
    propose.add_argument("--expected-revision")
    for command in (diff, approve, reject):
        command.add_argument("proposal_id")
    undo.add_argument("event_id", help="Approved edit, import, ruling or research event ID")
    resolve.add_argument("resolution_id")
    resolve.add_argument("--ruling", required=True, choices=("same_person", "distinct_people", "deferred"))
    resolve.add_argument("--corroborating-facts", default="[]", help="JSON list or path to a list of typed facts")
    resolve.add_argument("--conflict-explanation", default="")
    for command in (approve, reject, undo, resolve, p_undo):
        command.add_argument("--reviewer", required=True, help="Self-reported human reviewer")
    for command in (evidence, search, propose, approve, reject, undo, resolve, p_undo):
        command.add_argument("--reasoning", required=command not in (search, p_undo), help="Rationale for the audit ledger")
        refs = command.add_mutually_exclusive_group(required=command in (propose, resolve))
        refs.add_argument("--evidence-ref", action="append", help="Citation, record or event ID (repeatable)")
        refs.add_argument("--evidence-refs", help="JSON list of evidence IDs or a path to a list")
    p_undo.set_defaults(reasoning="Withdraw the selected GEDCOM import as a whole.")
    questions.add_argument("--root", help="Limit to this canonical person and their ancestors")
    questions.add_argument("--format", choices=("markdown", "html"), default="markdown")
    questions.add_argument("--output", "-o", help="Write a local report atomically")
    questions.add_argument("--living-cutoff", type=_living_cutoff, default=110)
    questions.add_argument("--no-redact", action="store_true", help="Show living people and private search text")

    for command in (p_val, p_vault, p_pii, p_epi, p_dis):
        command.add_argument("--strict", action="store_true", help="End with exit code 3 when the answer reports a problem (default: 0)")
    for command in (*sub.choices.values(), *arch_sub.choices.values(), *ws_sub.choices.values()):
        command.add_argument("--json", action="store_true", dest="as_json", default=argparse.SUPPRESS, help=argparse.SUPPRESS)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        # Windows writes redirected output in the system code page, which lacks most letters outside Western Europe.
        sys.stdout.reconfigure(encoding="utf-8", errors="backslashreplace")

    trees: list[GedcomTree] = []
    try:
        if args.command == "parse":
            tree = _load_tree(args.file)
            result = tree.to_dict() if args.no_redact else redact_tree(tree, reference_year=args.reference_year)
        elif args.command == "validate":
            tree = _load_tree(args.file)
            result = validate_gedcom(tree, redact_living=not args.no_redact, reference_year=args.reference_year)
        elif args.command == "trace":
            trees = [tree := _load_people(args.file)]
            result = trace_lineage(
                tree,
                args.xref,
                direction=args.direction,
                max_generations=args.max_generations,
                redact_living=not args.no_redact,
                reference_year=args.reference_year,
            )
        elif args.command == "search":
            trees = [tree := _load_people(args.file)]
            result = search_people(
                tree,
                args.query,
                limit=args.limit,
                redact_living=not args.no_redact,
                reference_year=args.reference_year,
            )
        elif args.command == "diff":
            trees = [_load_people(args.file_a), _load_people(args.file_b)]
            result = diff_trees(
                *trees,
                redact_living=not args.no_redact,
                reference_year=args.reference_year,
            )
        elif args.command == "date":
            result = parse_genealogy_date(args.raw_date)
        elif args.command == "gps":
            payload = json.loads(_read_text(args.ledger_json))
            if not isinstance(payload, dict):
                raise ValueError("GPS ledger JSON must be a top-level object")
            _refuse_unknown_fields("GPS ledger", payload, ("subject", "assertions", "searches", "originals_extant", "notes"))
            result = evaluate_gps(
                subject=payload.get("subject", ""),
                assertions=payload.get("assertions", []),
                searches=payload.get("searches"),
                originals_extant=bool(payload.get("originals_extant", True)),
            )
        elif args.command == "dna":
            result = analyze_shared_cm(
                args.shared_cm,
                segments=args.segments,
                endogamy_suspected=args.endogamy,
            )
        elif args.command == "xdna":
            result = check_xdna_inheritance(args.path)
        elif args.command == "cite":
            raw_fields = args.fields_json
            # Preserve file precedence, including filenames beginning with "{".
            try:
                is_file = Path(raw_fields).is_file()
            except OSError:
                # Inline objects can exceed the filesystem's filename length limit.
                if not raw_fields.lstrip().startswith("{"):
                    raise
                is_file = False
            if is_file:
                raw_fields = _read_text(raw_fields)
            fields_obj = json.loads(raw_fields)
            result = format_citation(args.source_type, fields_obj)
        elif args.command == "archives":
            if args.archives_cmd == "list":
                result = list_open_archives(region=args.region, category=args.category, api_only=args.api_only)
            elif args.archives_cmd == "urls":
                result = build_archive_search_urls(
                    surname=args.surname,
                    given_name=args.given_name,
                    birth_year=args.birth_year,
                    location=args.location,
                    region=args.region,
                )
            else:
                result = query_open_archive(
                    args.archive_id,
                    {
                        "q": args.query,
                        "surname": args.surname,
                        "given_name": args.given_name,
                        "limit": args.limit,
                    },
                    allow_online=args.online,
                    timeout_s=args.timeout,
                )
        elif args.command == "ahnentafel":
            trees = [tree := _load_people(args.file)]
            tracker = build_ahnentafel_tracker(
                tree,
                args.xref,
                max_generations=args.max_generations,
                redact_living=not args.no_redact,
                reference_year=args.reference_year,
            )
            if args.out_format == "markdown":
                print(render_ahnentafel_markdown(tracker), end="")
                if tree.warning_count:
                    print(f"\n> {tree.warning_count} parts of the GEDCOM file could not be read. Run `open-genealogy validate`.")
                return 0
            result = tracker
        elif args.command == "export-atlas":
            if Path(args.output).exists() and Path(args.output).samefile(args.file):
                raise ValueError("--output is the GEDCOM file itself; choose another path")
            trees = [tree := _load_people(args.file)]
            result = export_atlas_html(
                tree,
                args.output,
                root_xref=args.root,
                redact_living=not args.no_redact,
                reference_year=args.reference_year,
                max_lifespan=args.living_cutoff,
                max_generations=args.max_generations,
                title=args.title,
            )
        elif args.command == "epistemic-check":
            payload = json.loads(_read_text(args.claim_json))
            if isinstance(payload, dict) and "verifier_packet" in payload:
                claim = {key: value for key, value in payload.items() if key != "verifier_packet"}
                if "claim" in claim:
                    _refuse_unknown_fields("the file", claim, ("claim", "verifier_packet"))
                    claim = claim["claim"]
                result = evaluate_blind_verification(claim, payload["verifier_packet"])
            else:
                result = grade_epistemic_claim(payload)
        elif args.command == "disambiguate-check":
            payload = json.loads(_read_text(args.ledger_json))
            result = evaluate_disambiguation(payload)
        elif args.command == "coverage-report":
            payload = json.loads(_read_text(args.coverage_json))
            if isinstance(payload, dict) and "entries" in payload:
                _refuse_unknown_fields("the file", payload, ("entries", "notes"))
                payload = payload["entries"]
            result = summarize_negative_coverage(payload)
        elif args.command == "vault-validate":
            result = validate_markdown_vault(
                args.vault_dir,
                reference_year=args.reference_year,
                living_cutoff_years=args.living_cutoff,
            )
        elif args.command == "pii-scan":
            result = scan_path_for_pii(args.target, denylist=args.denylist, max_file_bytes=MAX_GEDCOM_BYTES)
        elif args.command == "workspace":
            result = _workspace_command(args)
            if args.workspace_cmd == "questions" and args.output is None and not args.as_json:
                print(result["report"], end="")
                return 0
        elif args.command == "delta-apply":
            delta = json.loads(_read_text(args.delta_json))
            if args.dry_run:
                snap = json.loads(_read_text(args.snapshot_json))
                result = apply_atomic_delta(snap, delta, expected_revision=args.expected_revision, dry_run=True)
            else:
                result = apply_delta_file(args.snapshot_json, delta, expected_revision=args.expected_revision)
        else:
            parser.error(f"Unknown command: {args.command}")
            return 2
    # RuntimeError: encrypted archives, JSON nested too deeply.
    except (OSError, ValueError, TypeError, EOFError, RuntimeError, sqlite3.Error, zipfile.BadZipFile, tarfile.TarError, zlib.error) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}), file=sys.stderr)
        return 1

    if args.command in ("trace", "delta-apply", "workspace") and result.get("ok") is False:
        print(json.dumps(result), file=sys.stderr)
        return 1
    if any(tree.warning_count for tree in trees):  # the count, never len(warnings), which is capped
        result["parser_warning_count"] = sum(tree.warning_count for tree in trees)
    _print_output(result)
    return EXIT_PROBLEM_FOUND if getattr(args, "strict", False) and _found_a_problem(args.command, result) else 0


if __name__ == "__main__":
    raise SystemExit(main())
