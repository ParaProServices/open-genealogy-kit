---
name: gps-proof-argument
description: "Check genealogical assertions against the five components of the Genealogical Proof Standard (GPS), classify source/information/evidence quality, detect conflicts, and outline a proof argument for a person to write."
license: MIT
metadata:
  author: "ParaProServices"
  version: "0.1.1"
---

# Genealogical Proof Standard (GPS) Proof Argument

The five components, as the Board for Certification of Genealogists names them (https://bcgcertification.org/ethics-standards/): reasonably exhaustive research; complete and accurate source citations; thorough analysis and correlation; resolution of conflicting evidence; soundly written conclusion based on the strongest evidence.

Call `gps_evaluate_evidence` before asserting any contested parent-child link, identity merge, or lineage conclusion. It checks a minimum for the first four components. `gps_ready` means "ready to write the conclusion". Never report it, or `score_pct`, as "proven" or "meets the GPS":

1. Give every entry in `assertions` a `claim_type` (such as `birth_date`), a `value`, a `citation` and a note on what it shows (`analysis`), and classify it in all three dimensions of evidence analysis:
   - **Source** (`source_type`): `original`, `derivative`, or `authored`
   - **Information** (`information_type`): `primary`, `secondary`, or `undetermined` (the source does not say who gave it, as in most census entries)
   - **Evidence** (`evidence_type`): `direct`, `indirect`, or `negative`
2. Log every search in `searches` with its `repository`, `collection`, and `result` (`positive` or `negative`), **negative searches** included. The log shows where you looked; it does not prove that the research is exhaustive. Not finding a record is a negative finding. It is negative evidence only when the record or the detail should be there.
3. Rest every claim on at least two independent sources that agree, one of them an original record, with some primary information. On an index, transcript, or abstract set `derived_from` to the `source_id` of the record it was made from. The same record seen on two websites is one source: give both entries the same `source_id`. Online trees and other authored works do not count as independent sources.
4. Explicitly resolve every conflicting date, age, location, or spelling variation (`resolved` and `resolution_rationale`) — never silently average or ignore contradictions.
5. Grade assertions on Epistemic Schema v2 (`status` x `basis` + `parent_kind`) via `epistemic_audit_claim`, run blind second-agent verification (`author_id != verifier_id`) for contested links, and use namesake disambiguation ledgers before merging same-name candidates.
6. Track genetic (DNA) evidence as an independent biological evidence class — never conflate a DNA match with documentary vital/legal parentage.
7. Keep conclusions marked `proposed` or `candidate` until human review verifies images of the original records.
