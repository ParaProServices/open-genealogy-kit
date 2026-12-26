# Multi-Agent Verifier, Privacy & Research Workflow Contract

This contract defines the verification, privacy, and orchestration invariants implemented in `open-genealogy-kit` (`epistemic.py`, `pii_guard.py`, `vault_validator.py`, `privacy.py`, and `atlas.py`).

## 1. Epistemic Schema v2 (`status` x `basis` + `parent_kind`)

Every genealogical assertion is graded on two independent axes plus relationship type:

- **`status`:** `verified` | `documented` | `strongly_supported` | `likely` | `candidate` | `disputed`
- **`basis`:** `primary_record` | `multi_source_corroborated` | `dna_plus_documentary` | `dna_only` | `derivative_index` | `oral_history` | `inferred` | `unverified`
- **`parent_kind`:** `biological` | `adoptive` | `step` | `foster` | `guardianship` | `unknown`

Anti-inflation rules enforced by `grade_epistemic_claim`:
1. `verified`, `documented`, and `strongly_supported` require at least one explicit source citation. An empty placeholder (`{}`, `"n/a"`) is no citation.
2. `verified` cannot rest solely on `derivative_index`, `oral_history`, `inferred`, or `unverified`.
3. `dna_only` is tracked as an independent biological evidence class — it cannot prove legal/social parentage (`adoptive`, `step`, `foster`, `guardianship`) and warns if marked `verified` without documentary corroboration. Its `effective_status` is then `strongly_supported`.

## 2. Blind Second-Agent Verifier Protocol

`evaluate_blind_verification(claim, verifier_packet)` enforces:
- Strict actor separation (`claim.author_id != verifier_packet.verifier_id`).
- Mandatory blind evaluation (`blind=True`): the second agent inspects the underlying citations independently without inheriting the author's confirmation bias.
- At least one checked citation must be a citation the claim rests on.
- Any reported discrepancy blocks `confirm` and downgrades the claim to `disputed` or `candidate`.
- A `confirm` that recommends a lower status is an error; the verdict for that is `downgrade`.

## 3. Five-Stage Research Pipeline

Structured research progress follows five deterministic stages (validated in `vault_validator.py`):
1. **`extend`** — Map direct ancestors, descendants, and FAN-club candidates from the base tree.
2. **`enrich`** — Attach vital, census, probate, land, military, and DNA evidence with verbatim citations (`[illegible]` for unreadable handwriting; flag dual-HTR disagreements for human review).
3. **`exhaust`** — Log searched collections, date windows, and **negative searches** (`summarize_negative_coverage`) to prove a reasonably exhaustive search and avoid duplicate queries.
4. **`audit`** — Run deterministic structural, chronology, cycle, privacy, and blind-verifier checks (`gedcom_validate`, `vault_validate_markdown`, `epistemic_audit_claim`, `pii-scan`).
5. **`distill`** — Export a living-redacted, zero-CDN offline HTML research atlas (`gedcom_export_atlas` / `open-genealogy export-atlas`) or written GPS proof summary.

## 4. Zero-Name Outbound Privacy & Headroom Guard

- **Zero-name outbound enrichment (`check_zero_name_outbound`):** Outbound place, coordinate, border, or historical-context lookups must transmit zero personal names from the family tree.
- **Nameless graph bridges (`scrub_living_names_in_notes`):** Living people (110-year default or configurable 111-year cutoff) stay in the family graph as nameless `"Living"` bridge nodes while the text that names them is withheld from every record in the tree. The command line accepts no cutoff below 110 years.
- **Media metadata stripping (`strip_image_metadata_bytes`):** Strip EXIF, GPS, XMP, IPTC, embedded thumbnails, and text chunks from JPEG/PNG images before publication.
- **Subscription headroom balancer (`evaluate_subscription_headroom`):** Enforces a configurable utilization cap (default `90.0%`) and active cooldown checks across research model providers to avoid quota exhaustion.
