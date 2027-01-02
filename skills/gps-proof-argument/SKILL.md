---
name: gps-proof-argument
description: "Check genealogical assertions against the five components of the Genealogical Proof Standard (GPS), classify source/information/evidence quality, enforce strict promotion/deletion proof levels, detect conflicts, and outline a proof argument for a person to write."
license: MIT
metadata:
  author: "ParaProServices"
  version: "0.2.0"
---

# Genealogical Proof Standard (GPS) Proof Argument

The five components, as the Board for Certification of Genealogists names them (https://bcgcertification.org/ethics-standards/): reasonably exhaustive research; complete and accurate source citations; thorough analysis and correlation; resolution of conflicting evidence; soundly written conclusion based on the strongest evidence.

Call `gps_evaluate_evidence` before asserting any contested parent-child link, identity merge, or lineage conclusion. It checks a minimum for the first four components. `gps_ready` means "ready to write the conclusion". Never report it, or `score_pct`, as "proven" or "meets the GPS":

1. Give every entry in `assertions` a `claim_type` (such as `birth_date`), a `value`, a `citation` and a note on what it shows (`analysis`), and classify it in all three dimensions of evidence analysis:
   - **Source** (`source_type`): `original`, `derivative`, or `authored`
   - **Information** (`information_type`): `primary`, `secondary`, or `undetermined` (the source does not say who gave it, as in most census entries)
   - **Evidence** (`evidence_type`): `direct`, `indirect`, or `negative`
2. Log every search in `searches` with its `repository`, `collection`, and `result` (`positive` or `negative`), **negative searches** included. The log shows where you looked; it does not prove that the research is exhaustive. Not finding a record is a negative finding. It is negative evidence only when the record or the detail should be there (or when physical destruction/register gaps are documented).
3. Rest every claim on at least two independent non-authored sources that agree, one of them an `original` record with `primary` information (unless `originals_extant=False`). On an index, transcript, or abstract set `derived_from` to the `source_id` of the record it was made from. The same record seen on two websites is one source: give both entries the same `source_id`. Online trees and other authored works are `P0_lead_only` and never count as independent proof.
4. Explicitly resolve every conflicting date, age, location, or spelling variation (`resolved` and a substantive `resolution_rationale`, never a placeholder token) — never silently average or ignore contradictions, and verify biological chronology (`child_birth - parent_birth >= 12` years and `parent_death >= child_birth - 1`).
5. Grade assertions on Epistemic Schema v2 (`status` x `basis` + `parent_kind`) via `epistemic_audit_claim`, run blind second-agent verification (`author_id != verifier_id`, `blind=True`, substantively matching checked citations) for contested links, and use namesake disambiguation ledgers (`>= 2` independent non-name facts + substantive conflict rationale) before ruling `same_person`.
6. Track genetic (DNA) evidence as an independent biological evidence class — never conflate a DNA match with documentary vital/legal parentage, never treat DNA alone as `verified`, and require documentary correlation alongside biological triangulation (e.g., shared-match clustering or Y-DNA/mtDNA haplogroup splits) before `P4_accepted`.
7. Enforce strict promotion (`P0_lead_only` -> `P1_candidate` -> `P2_corroborated` -> `P3_blind_verified` -> `P4_accepted`) and deletion (`D0_reversible_rollback`, `D1_prune_candidate`, `D2_refute_verified`, `D3_unmerge_split`) gates (exposed programmatically via `open_genealogy.evaluate_strict_proof_gate` in the Python API):
   - Agents never self-approve proposals (`proposer_id != reviewer`).
   - Unlinking a `documented`, `strongly_supported`, or `verified` relationship (`D2`) requires a new `original` or `derivative` refuting citation not already supporting that link, substantive refutation rationale, zero cascade deletion of descendants, soft-deactivation with hash-chained `inverse_delta`, and independent human approval.
   - Keep conclusions marked `proposed` or `candidate` until independent human review verifies images of the original records.
