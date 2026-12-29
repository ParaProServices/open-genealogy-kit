---
name: evidence-citations
description: "Generate structured Evidence Explained-style footnotes, short notes, and bibliography entries for census, vital, probate, land, military, Dawes Roll, newspaper, cemetery, church, and online records."
license: MIT
metadata:
  author: "ParaProServices"
  version: "0.1.1"
---

# Evidence Explained Citation Formatting

Call `citation_format` for every historical record referenced in a research log or proof argument:

1. **Cite what you used.** Include full provenance: repository/archive, collection/series, volume/roll/packet/card number, page/sheet/dwelling/line, jurisdiction, and date. For an online image add `website`, `url`, and `access_date`. For an index entry, abstract, or transcript on a website use `online_database`. Name a film, series, or archive only if you used it yourself or the website names it as its source.
2. Treat every field in `missing_fields` as open work: read it from the record or the archive's description, never guess it. If you have seen only an index entry, schedule retrieval of the original record image rather than relying on an unverified transcription. A name in `unused_fields` is a detail you gave that is not in the citation: correct the field name, or choose the source type that has it.
3. Keep `footnote`, `short_note`, and `bibliography` aligned with the source's Evidence Analysis classification (`original` vs `derivative`).
4. **U.S. National Archives and Dawes records:** Give `series` and `record_group`; a record group and box number alone do not identify a document. `dawes_roll` covers three different records, chosen with `record_type`: the `final roll`, the `enrollment card` (census card), and the `application` (the jacket or testimony packet). Rejected and doubtful applicants can have a card without a roll number. The card number leads to the card and the application, the roll number to the land allotment jacket. For a federal land patent give the accession number, because certificate numbers repeat between land offices.
   - For a patent, complete `citation_stub.fields` from `land_search_links` using the source image. Keep `accession_number` separate from `certificate_number`. Include `document_type`, `land_office`, `issue_date`, `legal_land_description` and `authority`. Cite the item URL and access date when using an online image. Pass the completed stub to `citation_format`. Cite each entry file, deed and allotment jacket separately.
5. **Verbatim transcription, `[illegible]`, & dual-HTR review rule:** Never silently guess damaged, faded, or ink-blotted handwriting. Transcribe original spelling, abbreviations, and line breaks verbatim; mark unreadable tokens `[illegible]` (or `[?best reading]` when uncertain), flag any disagreement between dual HTR/OCR passes for mandatory human review, and keep researcher interpretation strictly in a separate analysis note.
6. **Archive gotchas to note in provenance:** Record index vs. original image lag (indexes omit witnesses, neighbors, and marginalia), OCR noise on historical newspapers, multi-page packet continuation (e.g., Dawes packets and probate files), and browser-only archive access nuances (e.g., FactGrid, ScotlandsPeople, FreeCEN, FreeREG, Matricula, Archion).
7. **Weighing records & oral history:** No record type is reliable as such. For every statement ask who gave the information, how close that person was to the event, and why the record was made. Most census entries do not name the informant, so classify their information as `undetermined`. Note signature-vs-mark (`X`) literacy clues and historical migration/epidemic context. When attaching oral-history interviews or tree-walk transcripts, cite the informant, interviewer, date, location, and recording/transcript reference. What the informant saw or took part in is primary information; what the informant heard is secondary. Look for independent records of both.
