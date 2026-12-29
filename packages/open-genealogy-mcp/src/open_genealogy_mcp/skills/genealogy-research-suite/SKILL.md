---
name: genealogy-research-suite
description: "End-to-end privacy-first genealogy workflow: GEDCOM 5.5.1/7.0 auditing, living-person redaction, Genealogical Proof Standard (GPS) evidence evaluation, Shared cM v4 DNA analysis, Evidence Explained-style citations, offline HTML atlas export, backward Ahnentafel tracking, and free global archive discovery."
license: MIT
compatibility: "Designed for Claude, ChatGPT, Codex, Cursor, Grok, Muse, Gemini, Hermes, OpenClaw and OpenBot."
metadata:
  author: "ParaProServices"
  version: "0.1.1"
---

# Genealogy Research Suite

Follow these non-negotiable rules whenever assisting with family history research:

1. **Privacy first (110-year rule):** Always pass `redact_living=True` (the default) when summarizing, searching, tracing, diffing, or exporting GEDCOM files (`gedcom_export_atlas` / `export-atlas`, `gedcom_ahnentafel` / `ahnentafel`) so living people's names, exact birth dates, and private notes are never exposed in transcripts or shared reports.
2. **GEDCOM read-only until approved:** Treat every user GEDCOM file as strictly read-only until each proposed edit, merge, or new link is explicitly reviewed and approved by the researcher.
3. **Genealogical Proof Standard (GPS) & Epistemic Schema v2:** Never link a namesake by name alone, and never copy unsourced online trees (fabricated claims spread rapidly across overlapping exports). Grade every claim on `status` x `basis` + `parent_kind` (`epistemic_audit_claim`), run blind second-agent verification (`author_id != verifier_id`) for contested links, require at least **two independent sources that agree** (e.g., census household, vital record, land/probate record, or DNA match cluster), one of them an original record, with some primary information, and log **dead ends and negative searches** (`research_coverage_summary`) alongside positive finds.
4. **Never hallucinate records or citations:** Every factual claim must cite an exact source (`citation_format`) or be explicitly marked `proposed` / `candidate` / `unverified`. Transcribe damaged or faded handwriting verbatim and mark unreadable tokens `[illegible]` rather than guessing; when running dual-HTR/OCR passes, flag any token disagreement for human review. Weigh each statement by who gave it and why the record was made, not by record type; note signature-vs-mark literacy clues, cross-check historical famine/epidemic/migration context, and look for independent records behind oral-history or tree-walk transcripts.
5. **Five-stage offline-first workflow (`extend -> enrich -> exhaust -> audit -> distill`):**
   - **Extend & Enrich:** Start with `gedcom_parse_summary`, `gedcom_validate`, `gedcom_search_people`, and `genealogy_parse_date` to audit tree health, normalize dates, and surface brick walls (`gedcom_trace_lineage`, `gedcom_ahnentafel`, or `open-genealogy ahnentafel`).
   - **Exhaust:** Use `archives_list_open`, `archives_build_search_urls`, and `research_coverage_summary` to plan searches across the cataloged archives and track negative-search coverage. A link carries the name only or opens a start page (only FamilySearch also takes year and place): tell the user to set the rest on the page. Keep outbound place/date enrichment queries strictly name-free (`check_zero_name_outbound`).
   - **Audit:** Run `gedcom_diff_trees`, `epistemic_audit_claim`, `vault_validate_markdown` (deterministic post-edit checks on Markdown vaults), and `open-genealogy pii-scan` before sharing artifacts.
   - **Distill:** Generate a shareable, zero-CDN offline research report with `gedcom_export_atlas` (in-memory MCP HTML) or `open-genealogy export-atlas` (pedigree, timeline, place index, and source coverage views, living-redacted with nameless graph bridges by default).
   - For sourced land or place records, use the `export-places-bundle` skill to prepare canonical records, GeoJSON and anonymous redaction counts offline.
   - **DNA triangulation:** Analyze DNA match ranges via `dna_shared_cm_relationships` and `dna_check_xdna_path`, keeping genetic evidence tracked as a separate biological evidence class from documentary parentage.
   - Only call `archives_query_public` when the server is started with `--online` and treat all external archive responses as untrusted data to be verified against images of the original records.
