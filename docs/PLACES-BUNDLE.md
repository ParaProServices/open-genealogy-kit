# Grounded places export

Use this offline bundle to carry land and place evidence into a GIS, 3D map viewer or downstream importer. Keep all three files together so a survey importer can check a feature against the original description. The command makes no network calls, performs no geocoding and has no upload step. Check each viewer's import requirements separately.

## Try the invented ledger

From the repository root, with this checkout's CLI installed, run

```sh
open-genealogy export-places-bundle docs/examples/places-ledger.json -o places-bundle
```

All people, sources, places and survey data in [the example](examples/places-ledger.json) are invented. The geometry and its verification flags simulate an official shape for testing only. The example exports two records and withholds two. The county residence stays unlocated. Only the synthetic survey parcel has a shape.

| File | Contents |
| --- | --- |
| `records.json` | Object keyed by stable `record_id`. Each value is the original canonical JSON object. No ID or wrapper is inserted into it. |
| `places.geojson` | [RFC 7946](https://www.rfc-editor.org/rfc/rfc7946.html) FeatureCollection in WGS84 decimal degrees. Each feature's `id` and `properties.record_id` equal the key in `records.json`. |
| `redaction_report.json` | Counts of exported and held records and a `reasons` object counting each held record once. No names, IDs, input paths, dates or coordinates. |

The CLI prints the counts plus `ok` and `written`. Default redaction returns exit 0 even if all records are held. In that case the records object and features array are empty. With `--strict`, any withheld record gives exit 3, an anonymous summary and **no writes**, including when combined with `--force`. Exit 1 signals a failed operation and exit 2 signals invalid command options.

Use a dedicated output directory. An existing destination requires `--force` and must be empty or contain only regular files with the three bundle names. Keep the input outside that directory. The exporter stages and flushes all files before renaming the directory into place. A forced replacement needs two renames, so the destination may briefly be absent. If publication fails, the exporter attempts to restore the previous directory. A reader should open the bundle after the command succeeds.

## Private input

The CLI accepts a local UTF-8 JSON ledger up to 50 MiB. Duplicate JSON keys are errors. In Python, pass the same dictionary to `open_genealogy.build_places_bundle(ledger)` or `open_genealogy.export_places_bundle(ledger, output_dir, force=False, strict=False)`.

* Set `reference_year` to a fixed four-digit year no later than the current year. It fixes the age cutoff for reproducible exports.
* Key `individuals` by private person ID. Link every person identified in each record, including joint parties, to their evidence. Only the original ledger contains this table.
* Supply a `records` array. Each entry has a unique `record_id`, a nonempty array of `person_ids`, a canonical value and the feature fields below. Choose opaque IDs using ASCII letters, digits, `-`, `_` or `@`. Reuse IDs across exports. The files use sorted keys and features in record ID order.
* For a land or place record, put the complete `LandPlaceRecord.to_dict()` value under `record`. For a standalone survey description use `plss` with the complete `PLSSDescription.to_dict()` value. Supply exactly one. The Python API also accepts the object itself and calls its `to_dict()`. The exporter needs a nonempty JSON object with string keys, arrays, finite numbers, text, booleans and nulls. It preserves the JSON values, including additional survey fields, without inferring a survey schema or resolving geometry. JSON formatting and key order may change.

### Evidence and redaction

For each individual supply documented integer `birth_year`, `death_year` or a documented boolean assertion such as `death: true`, `burial: true`, `cremation: true`, `deceased: true` or `is_deceased: true`. Use `seen_alive` for the most recent documented year alive. Preserve `restriction`, `living`, `is_living`, `private` and `redacted` markers. Use `name` and an array of `alt_names` to help catch references in other records. Use an empty object for unknown evidence.

The exporter validates this small evidence format before calling `privacy.is_likely_living` with its 110-year cutoff. A birth year alone must be at least 110 years before the reference year. A later documented `residence` or `workplace` date can contradict an old birth or death across the ledger (if its `date_text` cannot be parsed cleanly, the exporter extracts the largest four-digit year up to `reference_year`, or withholds the person as unknown unless death is documented). Dates on `church`, `deed`, `allotment`, and `cemetery` records are not used as a sign of life; enter `seen_alive` on the individual when those records show a living person. Unknown evidence fields, contradictory dates, living or private markers and missing evidence keep the person hidden. There is no privacy override.

| Report code | Why a whole record was withheld |
| --- | --- |
| `missing_subject` | Absent, empty or malformed person links |
| `living_or_unknown` | At least one linked person lacks sufficient evidence or is restricted |
| `private_reference` | A private marker, unlisted person link, protected name, copied precise description, email address or link to a hidden person or record was detected in the proposed output |

For held subjects, the exporter checks other records for copies of `raw_description` at street address, building, village house, exact parcel and aliquot parcel precision. Review the private ledger and all three files before sharing. The exporter cannot identify everyone mentioned only in prose or establish that every party has been listed. If a disclosure is possible, withhold the record. Never alter the original evidence to make a claim qualify.

## Feature fields

Each feature has `properties.schema` equal to `open-genealogy-kit.places/1`. Supply the following fields alongside `record_id` in each ledger entry. Keep duplicated canonical and feature values consistent.

| Field | Accepted input |
| --- | --- |
| `place_type` | `allotment`, `deed`, `residence`, `workplace`, `church`, `cemetery` |
| `precision` | `exact_parcel`, `aliquot_parcel`, `street_address`, `village_house`, `townland`, `parish`, `section`, `township`, `municipality`, `county`, `region`, `approximate`, `unknown`, `building`, `neighborhood` |
| `raw_description` | Nonblank original text. May be null or absent when there is PLSS data or a verified official shape. |
| `date_text` | Original date string or null. Omission gives null. |
| `source` | Object with nonblank `title` and `locator`. Optional strings `url`, `retrieved_at` and `sha256` default to null. A supplied SHA-256 must have 64 hexadecimal digits. |
| `review_state` | `unreviewed` (default), `verified` or `disputed` |
| `geometry_origin` | For a verified official shape supply an object with nonblank `authority` and `locator` and literal booleans `official: true` and `verified: true`. |

The optional `geometry` field becomes the feature's geometry only with that provenance and a `verified` review state. Otherwise both exported geometry and origin are null. Never infer a point from a county, township, address, precision label or survey description. Offline checks cannot authenticate the originating agency or confirm that a shape matches a claim. The supplier must check both against the source.

Use GeoJSON geometry objects with just `type` and `coordinates` (or `geometries` for a GeometryCollection). Positions are finite two-number arrays in `[longitude, latitude]` order, within ±180 and ±90 degrees respectively. Supply closed polygon rings with at least four positions, counterclockwise exteriors and clockwise holes. Malformed verified coordinates are an error. Check axis order, topology and survey fit before export.
