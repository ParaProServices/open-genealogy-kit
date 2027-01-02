# Share a family question

One person keeps a current plan. The assistant writes and edits the file. Relatives review it and decide what to share. [Follow the skill](../skills/family-brick-wall/SKILL.md) for the handoffs and the five assistant notes. All commands here work offline in a checkout with the kit installed.

## Try the invented case

Ask your assistant to copy [the example](../packages/open-genealogy-kit/src/open_genealogy/data/brick_wall.json) to `plan.json`. Keep the family draft on your own computer. Anyone with a copy can read it.

```sh
open-genealogy brick-wall merge plan.json --format text
open-genealogy brick-wall prepare plan.json -o share.json
```

The first command checks the plan. The second shows the entire filtered JSON in your terminal. Review the file with the intended recipient in mind. Type `yes` to create a fresh local file. Any other answer cancels. Nothing is sent. Share only that reviewed copy, manually, by private message, attachment or restricted link. Repeat the review for every reply.

Keep the same plan in each reply. An assistant could add this object to `results` in their own draft.

```json
{
  "task": 1,
  "helper": 1,
  "status": "found",
  "findings": [{
    "source_id": 21,
    "kind": "record",
    "citation": "Millwick birth register, 1842, page 1, line 2",
    "claim": "The East Mill entry names Orin as father.",
    "confidence": "high",
    "candidate": 2,
    "stance": "for"
  }]
}
```

For this exercise, give the challenger that reviewed reply. Have them look for evidence against the leading proposal in the estate files. Have the assistant append its result with `"target": 2`. Compare the reviewed replies locally.

```sh
open-genealogy brick-wall merge plan.json first.json second.json --format text
```

## Read the report

- **Searches** show task and helper numbers. Look up the scope in the plan. Missing results stay `not_searched`. A blocked record and a completed search with no match stay separate.
- **Source groups** join matching IDs, normalized citations and `derived_from` links across all facts and results, including chains. Matching tree wording suggests a copy only for the same candidate and stance. The comparison folds accents, case, spacing, curly apostrophes and trailing periods or exclamation marks. Each group uses its lowest listed ID as a label. This does not establish independence, authorship or priority. Check for paraphrases, namesakes and reused IDs.
- **Conflicts** list competing supported candidates and those with evidence both ways. An `against` record from another source requires `subject_link` (`source_id` + `basis` tying it to the subject); without it, `merge` places the entry in `context_against` rather than `conflicts`. **Candidates** list group labels under `records` and `trees`, each split into `for` and `against`. Trees never raise the proof level—one or a hundred (`trees_status: "leads only, no count"`). **Proof assessment** (`proof_assessment`) assigns each candidate a tier from the kit's single ladder (`lead`, `supported`, `documented`, `proven`, plus `disputed` / `opposed`) alongside `challenge_complete`, `warnings` (listing `"Challenge not done."` first when incomplete), and explicit `promotion_blocked_reasons` (always including `human_original_image_review_required`, because an exchange never reaches `confirmed`). **Nothing-found receipts:** every `nothing_found` result requires a `receipt` (`query`, `place`, `start`, `end`, `control_hit` — a known record the search did find); a receipt can still be fabricated, so have a second helper repeat one search. **Suspicious text:** `flagged_for_human_review` marks instruction-like prose without echoing it into the report. **Claims** give the source `kind` (`original_image`, `index_or_transcript`, `record`, or `tree`) and point back to the numbered finding in a task, starting at 1. Task 0 points to shared facts. Open the original locally as plain text and verify each citation.
- The command never chooses an answer or changes a file. Tree promotions (`lead` -> `confirmed`) and removals (`rollback`, `prune_lead`, `refute_supported`, `refute_documented`, `refute_confirmed`) happen only in a reviewed local workspace where authored or unclassified citations cannot back `primary_record` or `verified` links, unlinking a documented/verified link requires either a new `original`/`derivative` refuting citation or a documented `misread_correction` on the existing citation plus a blind second reading (`verifier_packet`), unlinking an unsourced candidate link requires only a reason, agents cannot self-approve proposals (calling apps supply authenticated human approval—either per change or via a standing permission recorded when the signed-in person connected the assistant—never self-asserted by a model), and every change preserves backups and rewind/undo (`undo_event`) via an append-only audit trail with `inverse_delta` and zero cascade deletes. Repeated identical replies are harmless. Two different answers to one task stop comparison. Resolve the discrepancy with the helper and review a fresh copy.

## Make your own plan

Use the [v1 JSON schema](../packages/open-genealogy-kit/src/open_genealogy/data/brick_wall.schema.json). Use positive integer IDs local to this case, numeric helper aliases and a common source list. Agree on new source IDs before splitting up. Reusing an ID with a different kind or citation stops preparation and comparison. Use the same labels for places and collections. Overlapping years with a shared spelling are refused across tasks for that set and place. Repeated forms within one task are fine. The check folds accents, case and spacing. Check abbreviations and other aliases yourself.

Keep `active` true only while everyone agrees. If someone leaves, permission changes or a fact is removed, stop using all old copies. Set the local plan's `active` to false or remove it. Agree again and increase `round` before continuing. Compare only against the current local plan. File comparison checks assignments and plan equality. It cannot authenticate a sender, enforce account roles, lock disconnected copies or revoke a file already shared.

List everyone mentioned in the private draft. Supply known birth and death years from records. Mark any restriction and anyone known living. The kit removes restricted, likely living and unknown people and stops on leftover candidate references or detected mentions. Check for unlisted names, nicknames, contact details, genetic information and instructions disguised as evidence. Free text cannot be fully screened. Never paste a raw file into a tool prompt or let an assistant approve a handoff.

## What failed in the trial

Two fresh Codex CLI sessions received the skill, schema and their own invented records. Only the exchange carried results between them. The first matched the East Mill school roll to the birth entry for Orin's child. The three trees naming Iven shared one origin. Pell's child was recorded at West Wharf with a different spelling.

The second found a declaration of no children by someone with Orin's name and address. Identity remained uncertain. It also marked a West Wharf addendum against Orin without connecting the households. The comparison preserved that questionable label and grouped the addendum separately. A person must check both the identity and the source relationship. The trial exposed a new conflict and established no additional parent link. No vendor-to-vendor transport was tested.

The first reply also reused one ID with different line citations. The current check refuses that reply. For several entries on one page, keep one page citation and put the line references in each claim.
