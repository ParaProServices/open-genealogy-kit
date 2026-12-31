---
name: dna-cm-analysis
description: "Interpret shared centiMorgans (cM) using Shared cM v4 empirical ranges, evaluate half-relationships and endogamy caveats, and validate X-DNA inheritance paths."
license: MIT
metadata:
  author: "ParaProServices"
  version: "0.2.0"
---

# DNA Shared cM & X-DNA Analysis

Use `dna_shared_cm_relationships` and `dna_check_xdna_path` to triangulate genetic evidence alongside documentary records:

1. Always evaluate **all** statistically plausible relationship buckets for a given shared cM value — never assume the top-ranked relationship is the only valid hypothesis. The ranked scores are relative likelihoods from Shared cM Project v4 (March 2020), not posterior probabilities of a relationship.
2. Flag `endogamy_suspected=True` whenever populations exhibit pedigree collapse or multi-line intermarriage (inflates apparent shared cM).
3. Use `dna_check_xdna_path` to immediately eliminate biologically impossible X-chromosome paths (fathers cannot pass an X chromosome to sons: no consecutive `"M" -> "M"` step).
4. Treat genetic evidence as an **independent biological evidence class** separate from documentary/legal parentage (adoptive, step, foster, and guardianship relationships are established by records, not DNA alone). Combine DNA clusters / Leeds Method / FAN Club analysis with documentary records before marking a link GPS-ready.
