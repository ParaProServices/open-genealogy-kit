---
name: gps-proof-argument
description: "Check genealogical assertions against the five components of the Genealogical Proof Standard (GPS), classify source/information/evidence quality, apply unified promotion/removal proof levels, detect conflicts, and outline a proof argument for a person to write."
license: MIT
metadata:
  author: "ParaProServices"
  version: "0.2.0"
---

# Genealogical Proof Standard (GPS) Proof Argument

The five components, as the Board for Certification of Genealogists names them (https://bcgcertification.org/ethics-standards/): reasonably exhaustive research; complete and accurate source citations; thorough analysis and correlation; resolution of conflicting evidence; soundly written conclusion based on the strongest evidence.

Call `gps_evaluate_evidence` before asserting any contested parent-child link, identity merge, or lineage conclusion. It checks a minimum for the first four components. `gps_ready` means "ready to write the conclusion". Never report it, or `score_pct`, as "proven" or "meets the GPS":

1. Give every entry in `assertions` a `claim_type` (such as `birth_date`), a `value`, a `citation` (plus structured `repository`, `collection`, and `page` when available so the same page cited via two websites groups as one source) and a note on what it shows (`analysis`), and classify it in all three dimensions of evidence analysis:
   - **Source** (`source_type`): `original`, `derivative`, or `authored`
   - **Information** (`information_type`): `primary`, `secondary`, or `undetermined` (the source does not say who gave it, as in most census entries)
   - **Evidence** (`evidence_type`): `direct`, `indirect`, or `negative`
2. Log every search in `searches` with its `repository`, `collection`, and `result` (`positive` or `negative`), **negative searches** included. Every negative search must include scope (`date_range`/`years` and `query`/`name_forms`) to count. Not finding a record is a negative finding; it is negative evidence only when the record or detail should be there (or when physical destruction/register gaps are documented).
3. Rest every claim on at least two independent non-authored sources that agree, with at least one single non-authored entry that is both `original` and `primary` (unless `originals_extant=False`). On an index, transcript, or abstract set `derived_from` to the `source_id` of the record it was made from. Online trees and other `authored` works never count as independent sources—even if tagged `primary`.
4. Explicitly resolve every conflicting date, age, location, or spelling variation with `resolved`, a substantive `resolution_rationale`, and `resolution_source_ids` naming the ledger sources the resolution rests on (a person judges whether the reasoning is sound). Biological chronology blocks strictly impossible dates (`parent_birth >= child_birth` or `parent_death < child_birth - 1`) and warns on parent ages under 12 years (kit heuristic conflict requiring human explanation).
5. Grade assertions on Epistemic Schema v2 (`status` x `basis` + `parent_kind`) via `epistemic_audit_claim`, run blind second-agent verification (`author_id != verifier_id`, `blind=True`, substantively matching checked citations; recording `model_family` is recommended when available), and use namesake disambiguation ledgers (`>= 2` independent non-name facts + substantive conflict rationale) before ruling `same_person`.
6. Track genetic (DNA) evidence as an independent biological evidence class — never conflate a DNA match with documentary vital/legal parentage, never treat DNA alone as `verified`, and require documentary correlation alongside biological triangulation before `confirmed`.

## Unified Proof Levels (Single Reference for All Skills)

Both `family-brick-wall` and `gps-proof-argument` use this single ladder (`open_genealogy.PROMOTION_PROOF_LEVELS` / `DELETION_PROOF_LEVELS`; self-reported checklist helper `open_genealogy.assess_proof_checklist` in the Python API never returns `allowed`):

| Promotion level | Requirement | Removal level (must match or exceed what is removed) |
|---|---|---|
| **`lead`** | Authored tree or unsourced hint only (`trees: leads only, no count`). | **`rollback`** — mechanical `undo_event` / `undo_import_batch` with zero downstream blockers. |
| **`supported`** | One non-authored record, derivative/index-only records (when originals exist), or unresolved conflicts. | **`prune_lead`** — detach an unsourced `candidate` link with a documented reason (`evidence_refs=[]` allowed when zero citations back the link). |
| **`documented`** | `>= 2` independent non-authored records (`>= 1` single `original` + `primary` entry unless `originals_extant=False`), valid chronology, `0` unresolved conflicts. | **`refute_supported`** — detach a `likely` / single-source link with contradicting record + reason. |
| **`proven`** | Meets `documented` + completed blind second check (`author_id != verifier_id`) or completed adversarial challenge with `receipt`. | **`refute_documented`** / **`refute_confirmed`** — detach a `documented`, `strongly_supported`, or `verified` link: enforced in `workspace.propose_edit` with **either** a new `original`/`derivative` refuting citation **or** a `misread_correction` re-reading of the existing citation, **plus** a blind second reading (`verifier_packet`), descendant blast-radius preview (zero cascade delete), soft-deactivation (`inverse_delta` preserved), and independent human confirmation. |
| **`confirmed`** | Meets `proven` + independent human approval (either an explicit confirmation per change or a standing permission recorded by the host app when the signed-in person connected the assistant, paired with backups and rewind/undo). | Note: in the local CLI, `reviewer` is a self-reported string (the kit blocks `proposer_id == reviewer` for agent proposals, but cannot cryptographically authenticate a human—calling apps supply real human approval via a per-change action or a standing permission recorded for the signed-in person, backed by backups and rewind/undo; a model can never assert approval in its own text or arguments). |
