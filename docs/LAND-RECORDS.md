# From a land patent to a cited GEDCOM event

The `land` command and the read-only MCP tool `land_search_links` build the same search plan offline. They never open a link, submit an order or edit a tree. Opening a link in a browser sends the search terms to that site. Keep living people's details out of shared links and logs.

## Search the General Land Office records

```sh
open-genealogy land --surname Smith --state OK --county Pottawatomie
```

Open the first link in `urls` for the filtered patent search. Its `uses` list shows the filters sent to [BLM General Land Office Records](https://glorecords.blm.gov/s/advanced-search). If the search is too narrow, the second link keeps only the surname and the patent category. Try spelling variants and historical jurisdictions. [BLM describes its coverage and search options](https://www.blm.gov/services/land-records/glo). A missing patent cannot rule out an entry, a private sale or a state grant.

For the rest of this example, **Ada Fiction, the records, identifiers, image site and research log are synthetic**. The example does not report a match at BLM.

```sh
open-genealogy land --surname Fiction --given-name Ada --state OK --county Pottawatomie --township 10N --range 3E --section 7 --meridian 17 --date-from 1890 --date-to 1907
```

- GLO has one name field. The helper combines given name and surname. Use a two-letter state code for a county or Public Land Survey System (PLSS) search. Match GLO's county capitalization. The helper recognizes a trailing `County` and uses the catalog spelling for known counties.
- Enter a township with N or S and a range with E or W. The helper translates whole numbers to GLO codes (`10N` becomes `0100N`). To preserve a fractional township or range, copy the full four-digit code and direction from GLO. A section (1–36) needs both township and range. The optional meridian is the two-digit GLO code, here `17` for Indian. Check the meridian on the record.
- Either date bound may be a year or `YYYY-MM-DD`. A year starts on January 1 or ends on December 31. Compare the issue date with the entry and settlement dates separately.

## Cite the patent

Read the patent image, check its accession number and copy the legal description, including any subdivision and the meridian. Record the issuing land office and certificate separately. If you have only an online index, cite that as `online_database` and seek the image.

Fill `citation_stub.fields` with the transcription. For an online image use the item's URL and access date. Give the repository the image provider credits. Here is the example `fields.json`.

```json
{
  "grantor_or_patentee": "Ada Fiction",
  "county_state": "Pottawatomie County, Oklahoma Territory",
  "accession_number": "TEST-427",
  "document_type": "homestead patent",
  "land_office": "Exampleville",
  "issue_date": "8 March 1903",
  "certificate_number": "0089",
  "legal_land_description": "NW 1/4, Sec 7, T10N R3E, Indian Meridian",
  "authority": "Example Act",
  "repository": "Example Land Archive",
  "website": "Example Image Library",
  "url": "https://example.invalid/patent/TEST-427",
  "access_date": "29 December 2026"
}
```

```sh
open-genealogy cite land --fields-json fields.json
```

For MCP pass the completed `citation_stub`, including `source_type` and `fields`, as the arguments to `citation_format`. Check both `missing_fields` and `unused_fields`. Both are empty for this example. The source note below uses the resulting `footnote`.

## Record the event

After verifying identity independently and obtaining approval for an edit, attach the patent to a `PROP` event. Ownership alone does not establish residence. Use `RESI` only when supported by separate evidence. In this synthetic `patent.ged` the birth year was already in the tree.

```gedcom
0 HEAD
1 GEDC
2 VERS 7.0
0 @I1@ INDI
1 NAME Ada /Fiction/
1 BIRT
2 DATE 1865
1 PROP NW 1/4, Sec 7, T10N R3E, Indian Meridian
2 DATE 8 MAR 1903
2 PLAC Pottawatomie County, Oklahoma Territory
2 SOUR @S1@
3 PAGE accession no. TEST-427
0 @S1@ SOUR
1 TITL Example Land Archive, homestead patent TEST-427
1 NOTE Pottawatomie County, Oklahoma Territory, homestead patent, accession no. TEST-427, Ada Fiction, 8 March 1903, land office Exampleville, certificate no. 0089, NW 1/4, Sec 7, T10N R3E, Indian Meridian, authority Example Act; digital image, Example Image Library (https://example.invalid/patent/TEST-427 : accessed 29 December 2026); citing Example Land Archive.
0 TRLR
```

```sh
open-genealogy parse patent.ged
open-genealogy validate patent.ged --strict
```

The parsed property event has `sources` equal to `["@S1@"]`. The audit's `land_events` entry has `source_count` equal to 1. Its `legal_land_description` preserves the transcription in `raw` and identifies `system` as `PLSS`, `township` as `10N`, `range` as `3E` and `section` as 7. Validation can check a source pointer but cannot establish that the image supports the claim.

The reader accepts a complete township, range and section in a `PROP` or `RESI` value. For partial PLSS information or metes and bounds, start the value or a direct `NOTE` with a label, as in `2 NOTE PLSS: T10N R3E` or `2 NOTE Metes and bounds: Beginning at the oak, thence west to the brook.` These labels are kit conventions using ordinary [GEDCOM structures](https://gedcom.io/specifications/FamilySearchGEDCOMv7.html).

The first description supplies the structured field. Use one event per parcel to keep each description with its citation. Repeated components and section ranges such as `Sec 7–9` leave only the original transcription and system. No bearings are calculated. If MCP reports `raw_left_out` for a long transcription, use the CLI to read the complete description.

## Follow the parcel

1. **Request the land entry case file.** Follow [NARA's RG 49 guide](https://www.archives.gov/research/land/accessing-land-entry-files) to order online or use [NATF Form 84](https://www.archives.gov/files/dc-metro/washington/natf-84.pdf). For this pre-July 1908 homestead, supply Ada Fiction, Oklahoma, Exampleville land office, homestead, final certificate 0089 and the legal description. For a cash entry, specify cash and its entry number. Verify the number against the patent or tract book. For serial patents beginning in July 1908, use the serial patent number, usually the accession number. Check tract books for cancelled entries.
2. **Check county deeds.** Search the grantee index for purchases and the grantor index for transfers out. Retrieve each instrument by book and page or document number. Compare legal descriptions, neighbors and dates across the chain. Use the county that kept the records at the time. In the example, the clerk's pre-1985 link leads to the [1892–1952 deed index](https://kofilequicklinks.com/PottawatomieOK/Default.aspx), also returned as `guide_url`.
3. **Compare plat maps and tax lists.** Locate the parcel and adjoining owners on dated plats. Track the same description through annual assessments. Record gaps and changes in name, acreage and jurisdiction. Verify the underlying documents before linking namesakes.

### Oklahoma and Indian Territory allotments

For a Five Tribes lead, try `--state OK --nation Choctaw --dawes-roll 00123` with the person's surname. This synthetic number illustrates how to pass a roll number. Verify the nation, category and approval in the [Dawes index](https://www.okhistory.org/research/dawes). The census card number leads to the enrollment application. The approved roll number leads to the land allotment jacket. A rejected applicant may still have a card and an application.

Use the [NARA guide](https://www.archives.gov/research/native-americans/dawes) and browse [Applications for Allotment](https://www.familysearch.org/en/search/collection/1390101) by nation, category and enrollment number. The NARA series description is [559520](https://catalog.archives.gov/id/559520). Compare the jacket's legal description with [allotment maps](https://catalog.archives.gov/id/652462) and later deeds. Keep the citations separate. A location in Oklahoma alone establishes no enrollment.

### Catalog additions since 0.1.1

`open-genealogy archives list --region US-OK --category land` includes national sources and Oklahoma entries. Filter by `deeds` or `grantor_grantee` for county sources. These are manual discovery links. Coverage and access vary, and some offices require a visit or charge for copies.

| Archive ID | Starting point |
| --- | --- |
| `nara_land_entry_files` | [National Archives, land entry files](https://www.archives.gov/research/land/accessing-land-entry-files) |
| `us_ok_pottawatomie_deeds` | [Pottawatomie County Clerk, Oklahoma](https://www.pottawatomiecountyok.gov/175/County-Clerks-Office) |
| `us_oh_union_deeds` | [Union County Recorder, Ohio](https://www.unioncountyohio.gov/Recorder-Disclaimer/) |
| `us_pa_bucks_deeds` | [Bucks County Recorder of Deeds, Pennsylvania](https://buckscounty.gov/601/Property-Records) |
| `us_ca_san_bernardino_deeds` | [San Bernardino County Recorder-Clerk, California](https://arc.sbcounty.gov/property-research/) |
| `us_tx_travis_deeds` | [Travis County Clerk, Texas](https://countyclerk.traviscountytx.gov/departments/recording/real-property/) |

## Log a negative search

Leave a planned search as `not_searched` until someone checks the records. Use `partial` for gaps and `blocked_access` or `blocked_paywall` when the source cannot be read. A zero-hit search describes only the coverage checked. This invented `coverage.json` records one spelling variant in one index.

```json
[
  {
    "archive_id": "us_ok_pottawatomie_deeds",
    "collection": "Grantor deed index",
    "query": "Ada Fiktion, Pottawatomie County",
    "date_range": "1903-1907",
    "status": "exhausted",
    "hits": 0,
    "notes": "Checked the F entries for this spelling on 29 December 2026. Check Fiction and the grantee index separately."
  }
]
```

```sh
open-genealogy coverage-report coverage.json
```

The report counts one negative search. MCP accepts the same array as `entries` in `research_coverage_summary`.
