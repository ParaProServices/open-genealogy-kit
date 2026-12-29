"""Synthetic place claims only. No network, real people or real survey evidence."""

import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from copy import deepcopy
from pathlib import Path
from unittest.mock import Mock, patch

from open_genealogy import build_places_bundle, cli, export_places_bundle
from open_genealogy.places_bundle import PLACE_TYPES, PRECISIONS

EXAMPLE = Path(__file__).resolve().parents[3] / "docs/examples/places-ledger.json"
PRIVATE = (
    "p02",
    "p03",
    "private-8",
    "private-9",
    "Nyla",
    "Cedarfable",
    "Sol",
    "Nightweave",
    "Secret Lantern",
    "Whisperloom",
    "Private entry",
    "Invented directory",
    "Invented payroll",
)
POINT = {"type": "Point", "coordinates": [-104.125, 35.625]}
ORIGIN = {"official": True, "verified": True, "authority": "Fictional Survey Office", "locator": "Test layer, point 1"}
SOURCE = {
    "title": "Invented deed book",
    "locator": "Volume 3, p. 8",
    "url": "https://example.invalid/volume-3",
    "retrieved_at": "2024-02-29",
    "sha256": "ab" * 32,
}


def example():
    return json.loads(EXAMPLE.read_text(encoding="utf-8"))


def entry(rid="place-1", **fields):
    return {
        "record_id": rid,
        "person_ids": ["subject"],
        "record": {"survey": {"line": 8, "notes": ["S½", "not legible"], "lot": None}},
        "place_type": "deed",
        "precision": "section",
        "raw_description": "S½, section 9, Invented Survey",
        "source": SOURCE.copy(),
        **fields,
    }


def ledger(*entries):
    return {"reference_year": 2025, "individuals": {"subject": {"death_year": 1908}}, "records": list(entries)}


def feature(**fields):
    return build_places_bundle(ledger(entry(**fields)))["places"]["features"][0]


class BundleTests(unittest.TestCase):
    def test_example_joins_unchanged_records_and_uses_no_private_metadata(self):
        data = example()
        original = deepcopy(data)
        with (
            patch("socket.getaddrinfo", side_effect=AssertionError("network")),
            patch("socket.socket", side_effect=AssertionError("network")),
        ):
            result = build_places_bundle(data)
        self.assertEqual(data, original)
        survey, home = data["records"][:2]
        self.assertEqual(result["records"], {"survey-7": survey["plss"], "home-4": home["record"]})
        self.assertEqual(result["places"]["type"], "FeatureCollection")
        residence, parcel = result["places"]["features"]
        self.assertIsNone(residence["geometry"])
        self.assertIsNone(residence["properties"]["geometry_origin"])
        self.assertEqual(parcel["geometry"], survey["geometry"])
        self.assertEqual(parcel["properties"]["geometry_origin"], survey["geometry_origin"])
        self.assertEqual(parcel["properties"]["date_text"], "3 MAY 1891")
        self.assertEqual(
            residence["properties"]["source"], {**home["source"], "url": None, "retrieved_at": None, "sha256": None}
        )
        self.assertEqual(
            result["redaction_report"],
            {
                "exported_count": 2,
                "held_back_count": 2,
                "reasons": {"living_or_unknown": 2},
            },
        )
        for part in PRIVATE:
            self.assertNotIn(part, json.dumps(result))
        data["records"].reverse()
        self.assertEqual(build_places_bundle(data), result)
        result["records"]["home-4"]["transcription"].clear()
        parcel["geometry"]["coordinates"].clear()
        data["records"].reverse()
        self.assertEqual(data, original)

    def test_canonical_to_dict_is_called_once_and_only_for_visible_people(self):
        survey = Mock()
        survey.to_dict.return_value = {"meridian": "Training", "lots": [3, 5], "area": "10.00"}
        land = Mock()
        land.to_dict.return_value = {"record_id": "home-4", "detail": {"proof": [None, True, 42]}}
        private = Mock()
        private.to_dict.side_effect = AssertionError("withheld data was accessed")
        data = example()
        data["records"][0]["plss"] = survey
        data["records"][1]["record"] = land
        data["records"][2]["record"] = private
        result = build_places_bundle(data)
        self.assertEqual(result["records"], {"survey-7": survey.to_dict.return_value, "home-4": land.to_dict.return_value})
        survey.to_dict.assert_called_once_with()
        land.to_dict.assert_called_once_with()
        private.to_dict.assert_not_called()

    def test_all_six_types_and_fifteen_tiers_and_exact_properties(self):
        types = ["allotment", "deed", "residence", "workplace", "church", "cemetery"]
        tiers = [
            "exact_parcel",
            "aliquot_parcel",
            "street_address",
            "village_house",
            "townland",
            "parish",
            "section",
            "township",
            "municipality",
            "county",
            "region",
            "approximate",
            "unknown",
            "building",
            "neighborhood",
        ]
        self.assertEqual(set(types), PLACE_TYPES)
        self.assertEqual(set(tiers), PRECISIONS)
        for index, precision in enumerate(tiers):
            place_type = types[index % len(types)]
            with self.subTest(precision=precision):
                self.assertEqual(
                    feature(precision=precision, place_type=place_type),
                    {
                        "type": "Feature",
                        "id": "place-1",
                        "geometry": None,
                        "properties": {
                            "schema": "open-genealogy-kit.places/1",
                            "record_id": "place-1",
                            "place_type": place_type,
                            "precision": precision,
                            "date_text": None,
                            "source": SOURCE,
                            "review_state": "unreviewed",
                            "geometry_origin": None,
                            "raw_description": "S½, section 9, Invented Survey",
                        },
                    },
                )

    def test_refuse_invalid_fields_and_lossy_canonical_values(self):
        for changes in (
            {"precision": "lot"},
            {"precision": []},
            {"place_type": "birth"},
            {"review_state": "yes"},
            {"raw_description": None},
            {"raw_description": "  "},
            {"date_text": 1890},
            {"date_text": ""},
            {"source": None},
            {"source": {}},
            {"source": SOURCE | {"title": ""}},
            {"source": SOURCE | {"locator": None}},
            {"source": SOURCE | {"sha256": "1234"}},
            {"source": SOURCE | {"url": []}},
            {"source": SOURCE | {"person": "extra"}},
            {"record": {}},
            {"record": None},
            {"record": {"record_id": "other"}},
            {"record": {"lot": (1, 2)}},
            {"record": {42: "a"}},
            {"record": {"area": float("nan")}},
            {"record": {"area": float("inf")}},
            {"record": {"notes": ["\ud800"]}},
            {"plss": {"section": 9}},
            {"precsion": "county"},
        ):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                feature(**changes)
        for data in (
            [],
            {},
            ledger() | {"records": {}},
            ledger() | {"extra": "x"},
            ledger(entry("bad id")),
            ledger(entry(), entry(person_ids=["hidden"])),
            ledger() | {"reference_year": True},
            ledger() | {"reference_year": 9999},
        ):
            with self.subTest(data=data), self.assertRaises(ValueError):
                build_places_bundle(data)

    def test_plss_or_verified_shape_can_stand_without_description(self):
        data = example()
        survey = data["records"][0]
        del survey["raw_description"], survey["geometry"]
        self.assertIsNone(build_places_bundle(data)["places"]["features"][1]["properties"]["raw_description"])
        point = feature(raw_description=None, review_state="verified", geometry_origin=ORIGIN, geometry=POINT)
        self.assertIsNone(point["properties"]["raw_description"])
        self.assertEqual(point["geometry"]["coordinates"], [-104.125, 35.625])


class GeometryTests(unittest.TestCase):
    def test_no_pin_without_a_verified_official_shape_and_provenance(self):
        for state, origin in (
            ("unreviewed", ORIGIN),
            ("disputed", ORIGIN),
            ("verified", None),
            ("verified", "centroid"),
            ("verified", ORIGIN | {"official": False}),
            ("verified", ORIGIN | {"verified": "true"}),
            ("verified", ORIGIN | {"official": 1}),
            ("verified", ORIGIN | {"authority": " "}),
            ("verified", ORIGIN | {"locator": None}),
        ):
            with self.subTest(state=state, origin=origin):
                item = feature(precision="county", review_state=state, geometry=POINT, geometry_origin=origin)
                self.assertIsNone(item["geometry"])
                self.assertIsNone(item["properties"]["geometry_origin"])
                self.assertEqual(item["properties"]["review_state"], state)
        self.assertIsNone(feature(precision="township", review_state="verified", geometry_origin=ORIGIN)["geometry"])

    def test_shapes_and_rings_are_preserved_without_swapping_axes(self):
        line = [[-180, -90], [-179, -89]]
        outer = [[0, 0], [4, 0], [4, 4], [0, 4], [0, 0]]
        hole = [[1, 1], [1, 2], [2, 2], [1, 1]]
        for kind, coords in (
            ("Point", [180, 90]),
            ("MultiPoint", line),
            ("LineString", line),
            ("MultiLineString", [line]),
            ("Polygon", [outer, hole]),
            ("MultiPolygon", [[outer]]),
        ):
            geometry = {"type": kind, "coordinates": coords}
            with self.subTest(kind=kind):
                actual = feature(geometry=geometry, geometry_origin=ORIGIN, review_state="verified")
                self.assertEqual(actual["geometry"], geometry)
        collection = {"type": "GeometryCollection", "geometries": [POINT, {"type": "Polygon", "coordinates": [outer]}]}
        self.assertEqual(feature(geometry=collection, geometry_origin=ORIGIN, review_state="verified")["geometry"], collection)

    def test_invalid_verified_geometry_fails_closed(self):
        invalid = [
            [],
            {},
            POINT | {"crs": "EPSG:3857"},
            POINT | {"properties": {}},
            {"type": "GeometryCollection", "geometries": [None]},
            {"type": "Feature", "coordinates": [1, 2]},
        ]
        invalid.extend(
            {"type": "Point", "coordinates": coords}
            for coords in (
                None,
                [],
                [-104],
                [-104, 35, 0],
                [True, 20],
                ["-104", 35],
                [35, -104],
                [181, 0],
                [-181, 90],
                [0, 91],
                [0, float("nan")],
                [float("inf"), 0],
                [10**400, 0],
            )
        )
        invalid.extend(
            {"type": "Polygon", "coordinates": [ring]}
            for ring in (
                [],
                [[0, 0], [1, 1], [0, 0]],
                [[0, 0], [1, 0], [1, 1], [0, 1]],
                [[0, 0], [1, 1], [2, 2], [0, 0]],
                [[0, 0], [0, 1], [1, 1], [0, 0]],
            )
        )
        for shape in invalid:
            with self.subTest(shape=shape), self.assertRaises(ValueError):
                feature(geometry=shape, geometry_origin=ORIGIN, review_state="verified")


class PrivacyTests(unittest.TestCase):
    def test_evidence_exactly_at_the_cutoff_and_documented_deaths(self):
        for evidence in (
            {"birth_year": 1915},
            {"death_year": 2024},
            {"death": True},
            {"deceased": True},
            {"burial": True},
            {"cremation": True},
        ):
            data = ledger(entry())
            data["individuals"]["subject"] = evidence
            with self.subTest(evidence=evidence):
                self.assertEqual(build_places_bundle(data)["records"], {"place-1": entry()["record"]})

    def test_absent_unreadable_future_contradictory_and_restricted_evidence_is_not_proof(self):
        for evidence in (
            None,
            "deceased",
            {},
            {"birth_year": 1916},
            {"birth_year": -1},
            {"death_year": 0},
            {"death_year": True},
            {"death_year": 2026},
            {"death_year": "1901"},
            {"death": {"date": "unknown"}},
            {"death": "unknown"},
            {"death": 1},
            {"deceased": "false"},
            {"deceased": False, "birth_year": 1800},
            {"birth_year": 2001, "death_year": 1990},
            {"death_year": 1901, "seen_alive": 1990},
            {"living": True, "death_year": 1901},
            {"deceased": True, "is_living": True},
            {"birth_year": 1801, "redacted": True},
            {"death": True, "restriction": "confidential"},
            {"death": True, "private": True},
            {"death": True, "unknown_status": "living"},
        ):
            data = ledger(entry())
            data["individuals"]["subject"] = evidence
            with self.subTest(evidence=evidence):
                self.assertEqual(
                    build_places_bundle(data),
                    {
                        "records": {},
                        "places": {"type": "FeatureCollection", "features": []},
                        "redaction_report": {"exported_count": 0, "held_back_count": 1, "reasons": {"living_or_unknown": 1}},
                    },
                )

    def test_every_subject_must_be_known_and_safe(self):
        data = ledger(
            entry("missing", person_ids=[]),
            entry("broken", person_ids="subject"),
            entry("both", person_ids=["subject", "living"]),
            entry("absent", person_ids=["unknown"]),
            entry("joint", person_ids=["subject", "other"]),
        )
        data["individuals"].update({"living": {"birth_year": 1999}, "other": {"death": True}})
        result = build_places_bundle(data)
        self.assertEqual(set(result["records"]), {"joint"})
        self.assertEqual(
            result["redaction_report"],
            {
                "exported_count": 1,
                "held_back_count": 4,
                "reasons": {"living_or_unknown": 2, "missing_subject": 2},
            },
        )
        del data["individuals"]
        self.assertEqual(build_places_bundle(data)["redaction_report"]["held_back_count"], 5)

    def test_evidence_of_life_in_another_row_applies_in_both_orders(self):
        for kind, when in (
            ("residence", "4 MAY 2021"),
            ("workplace", "2021-05-04"),
            ("residence", "TO 2020"),
            ("residence", "FROM 1900 TO 2020"),
            ("residence", "BET 1900 AND 2020"),
            ("residence", "2021 city directory"),
            ("workplace", "2021 city directory"),
            ("residence", "2026 city directory"),
            ("workplace", "2026 city directory"),
            ("residence", "BET 2019 AND present"),
            ("workplace", "BET 2019 AND present"),
            ("residence", "FROM 2020 TO 1900"),
            ("workplace", "FROM 2020 TO 1900"),
        ):
            data = ledger(entry(), entry("newer", place_type=kind, date_text=when))
            for proof in ({"death_year": 1908}, {"birth_year": 1890}):
                data["individuals"]["subject"] = proof
                with self.subTest(kind=kind, when=when, proof=proof):
                    self.assertEqual(build_places_bundle(data)["records"], {})
                    data["records"].reverse()
                    self.assertEqual(build_places_bundle(data)["records"], {})

    def test_unparseable_yearless_life_date_fails_closed_without_death_proof(self):
        for kind in ("residence", "workplace"):
            data = ledger(entry(), entry("newer", place_type=kind, date_text="presently living"))
            data["individuals"]["subject"] = {"birth_year": 1912}
            with self.subTest(kind=kind):
                self.assertEqual(build_places_bundle(data)["records"], {})

    def test_withhold_instead_of_rewriting_cross_references_in_canonical_fields_and_sources(self):
        data = ledger(
            entry("x1", record={"notes": [{"caption": "From Nyla Cedarfable"}]}),
            entry("x2", record={"Sol Nightweave": "also hidden"}),
            entry("x3", source=SOURCE | {"url": "https://example.invalid/Nyla%20Cedarfable"}),
            entry("x4", record={"references": ["hidden-place"]}),
            entry("x5", raw_description="Office of Sol Nightweave"),
            entry("x6", record={"other_person": "hidden-person"}),
            entry("hidden-place", person_ids=["hidden-person"]),
            entry("safe"),
        )
        data["individuals"]["hidden-person"] = {"name": "Nyla Cedarfable", "alt_names": ["Sol Nightweave"]}
        result = build_places_bundle(data)
        self.assertEqual(set(result["records"]), {"safe"})
        self.assertEqual(result["redaction_report"]["reasons"], {"living_or_unknown": 1, "private_reference": 6})

    def test_nested_unlisted_people_and_indirect_links_cannot_bypass_redaction(self):
        data = ledger(
            entry("a", record={"see": "z"}),
            entry("b", record={"person_id": "missing-person"}),
            entry("c", record={"parties": [{"person_ids": ["subject", "unproved"]}]}),
            entry("d", record={"owner": {"name": "Nyla Cedarfable", "living": True}}),
            entry("z", record={"see": "hidden-place"}),
            entry("hidden-place", person_ids=["hidden-person"]),
        )
        result = build_places_bundle(data)
        self.assertEqual(result["records"], {})
        self.assertEqual(result["redaction_report"]["held_back_count"], 6)

    def test_do_not_publish_a_withheld_address_copied_into_another_record(self):
        data = example()
        data["records"][1]["record"]["forwarding_address"] = "8 Secret Lantern Way"
        result = build_places_bundle(data)
        self.assertEqual(set(result["records"]), {"survey-7"})
        self.assertNotIn("Secret Lantern", json.dumps(result))
        self.assertEqual(result["redaction_report"]["reasons"], {"living_or_unknown": 2, "private_reference": 1})

    def test_a_hidden_numeric_id_does_not_match_the_schema_version(self):
        data = example()
        data["records"][2]["record_id"] = "1"
        result = build_places_bundle(data)
        self.assertEqual(set(result["records"]), {"survey-7", "home-4"})
        self.assertEqual(result["redaction_report"]["held_back_count"], 2)

    def test_canonical_evidence_cannot_be_overridden_with_a_verified_point(self):
        for canonical in (
            {"review_state": "disputed"},
            {"precision": "region"},
            {"place_type": "church"},
            {"source": {"locator": "different page"}},
            {"geometry_origin": ORIGIN | {"official": False}},
            {"geometry": {"type": "Point", "coordinates": [1, 2]}},
        ):
            with self.subTest(canonical=canonical), self.assertRaises(ValueError):
                feature(record=canonical, review_state="verified", geometry=POINT, geometry_origin=ORIGIN)


class ExportTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.output = self.root / "bundle"
        self.path = self.root / "ledger.json"
        self.path.write_bytes(EXAMPLE.read_bytes())

    def run_cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            try:
                status = cli.main(["export-places-bundle", str(self.path), "-o", str(self.output), *args])
            except SystemExit as error:
                status = error.code
        return status, out.getvalue(), err.getvalue()

    def snapshot(self):
        return {path.name: path.read_bytes() for path in self.output.iterdir()}

    def test_cli_end_to_end_deterministic_files_and_no_private_output(self):
        status, out, err = self.run_cli("--json")
        self.assertEqual((status, err), (0, ""))
        files = self.snapshot()
        self.assertEqual(set(files), {"records.json", "places.geojson", "redaction_report.json"})
        report = json.loads(files["redaction_report.json"])
        self.assertEqual(json.loads(out), {"ok": True, "written": True, **report})
        data = example()
        expected = {"survey-7": data["records"][0]["plss"], "home-4": data["records"][1]["record"]}
        self.assertEqual(json.loads(files["records.json"]), expected)
        items = json.loads(files["places.geojson"])["features"]
        self.assertEqual([item["properties"]["record_id"] for item in items], sorted(expected))
        self.assertEqual(len(items), report["exported_count"])
        self.assertEqual(report["held_back_count"], 2)
        self.assertEqual(self.path.read_bytes(), EXAMPLE.read_bytes())
        for part in PRIVATE:
            self.assertNotIn(part, out + err + b"".join(files.values()).decode("utf-8"))
        data["records"].reverse()
        self.path.write_text(json.dumps(data, sort_keys=True), encoding="utf-8-sig")
        self.assertEqual(self.run_cli("--force", "--json"), (status, out, err))
        self.assertEqual(files, self.snapshot())
        self.assertEqual(set(self.root.iterdir()), {self.path, self.output})

    def test_strict_is_anonymous_and_leaves_a_previous_bundle_untouched(self):
        status, out, err = self.run_cli("--strict")
        self.assertEqual((status, err), (3, ""))
        self.assertEqual(
            json.loads(out),
            {
                "ok": False,
                "written": False,
                "exported_count": 0,
                "held_back_count": 2,
                "reasons": {"living_or_unknown": 2},
            },
        )
        self.assertFalse(self.output.exists())
        export_places_bundle(ledger(entry()), self.output)
        before = self.snapshot()
        self.assertEqual(self.run_cli("--strict", "--force"), (status, out, err))
        self.assertEqual(before, self.snapshot())
        self.path.write_text(json.dumps(ledger(entry("replacement"))), encoding="utf-8")
        self.assertEqual(self.run_cli("--strict", "--force")[0], 0)
        self.assertEqual(set(json.loads(self.snapshot()["records.json"])), {"replacement"})

    def test_all_held_writes_empty_layers_and_a_report(self):
        data = example()
        data["individuals"] = {}
        report = export_places_bundle(data, self.output)
        files = self.snapshot()
        self.assertEqual(json.loads(files["records.json"]), {})
        self.assertEqual(json.loads(files["places.geojson"]), {"type": "FeatureCollection", "features": []})
        self.assertEqual(json.loads(files["redaction_report.json"])["held_back_count"], 4)
        self.assertEqual((report["exported_count"], report["held_back_count"]), (0, 4))

    def test_replacement_is_explicit_and_never_deletes_unrelated_data(self):
        self.assertEqual(self.run_cli()[0], 0)
        before = self.snapshot()
        status, out, err = self.run_cli()
        self.assertEqual((status, out), (1, ""))
        self.assertIn("--force", json.loads(err)["error"])
        for arg in ("--no-redact", "--for", "--living-cutoff"):
            self.assertEqual(self.run_cli(arg)[0], 2)
        self.assertEqual(before, self.snapshot())
        (self.output / "keep.json").write_bytes(b"unrelated")
        self.assertEqual(self.run_cli("--force")[0], 1)
        self.assertEqual(self.snapshot(), before | {"keep.json": b"unrelated"})
        self.assertEqual(set(self.root.iterdir()), {self.path, self.output})

    def test_even_force_cannot_replace_the_ledger(self):
        self.output.mkdir()
        self.path = self.path.rename(self.output / "records.json")
        self.assertEqual(self.run_cli("--force")[0], 1)
        self.assertEqual(self.snapshot(), {"records.json": EXAMPLE.read_bytes()})

    def test_force_refuses_directory_links(self):
        other = self.root / "real"
        export_places_bundle(ledger(), other)
        if os.name == "nt":
            import _winapi

            _winapi.CreateJunction(str(other), str(self.output))
            self.addCleanup(os.rmdir, self.output)
        else:
            self.output.symlink_to(other, target_is_directory=True)
        self.assertEqual(self.run_cli("--force")[0], 1)
        self.assertEqual(json.loads((other / "records.json").read_bytes()), {})
        self.assertTrue(self.output.samefile(other))

    def test_duplicate_keys_and_bad_input_do_not_disclose_values_or_create_files(self):
        for raw in (
            b'{"records":[],"records":[],"reference_year":2025}',
            b'{"individuals":{"p02":{"death":false,"death":true}},"records":[],"reference_year":2025}',
            b'{"records":[],"reference_year":2025,"Nyla":NaN}',
            b'{"Nyla":',
            b"\xff\xff",
            b'{"records":[],"reference_year":2025,"individuals":{"p02":{"birth_year":1e999}}}',
            b"[" * 20000,
            json.dumps(ledger(entry(precision="Secret Lantern"))).encode(),
            json.dumps(ledger(entry("private-8"), entry("private-8"))).encode(),
        ):
            with self.subTest(raw=raw[:30]):
                self.path.write_bytes(raw)
                status, out, err = self.run_cli()
                self.assertEqual((status, out), (1, ""))
                self.assertFalse(json.loads(err)["ok"])
                for part in PRIVATE:
                    self.assertNotIn(part, err)
                self.assertFalse(self.output.exists())

    def test_reject_network_paths_before_checking_the_filesystem(self):
        with patch.object(Path, "is_file", side_effect=AssertionError("unexpected file lookup")):
            for path in ("//files.invalid/share/ledger.json", "/??/UNC/files.invalid/share/ledger.json"):
                with self.subTest(path=path), self.assertRaisesRegex(ValueError, "local path"):
                    export_places_bundle(path, self.output)
                with self.subTest(path=path), self.assertRaisesRegex(ValueError, "local path"):
                    export_places_bundle(self.path, path)

    def test_input_limit_and_private_paths_in_errors(self):
        with patch("open_genealogy.places_bundle._MAX_LEDGER_BYTES", 32):
            self.assertEqual(self.run_cli()[0], 1)
        with patch.object(Path, "open", side_effect=PermissionError(13, "permission denied", "Nyla-Cedarfable.json")):
            status, out, err = self.run_cli()
        self.assertEqual((status, out), (1, ""))
        self.assertNotIn("Nyla", err)
        self.assertFalse(self.output.exists())

    def test_failure_during_staging_never_publishes_a_partial_bundle(self):
        for exists in (False, True):
            if exists:
                export_places_bundle(ledger(), self.output)
                before = self.snapshot()
            with self.subTest(exists=exists), patch("os.fsync", side_effect=[None, OSError("full")]):
                self.assertEqual(self.run_cli("--force")[0], 1)
                self.assertEqual(self.output.exists(), exists)
                if exists:
                    self.assertEqual(self.snapshot(), before)
                self.assertEqual(set(self.root.iterdir()) - {self.output}, {self.path})

    def test_failure_publishing_a_replacement_restores_the_complete_previous_bundle(self):
        export_places_bundle(ledger(), self.output)
        before = self.snapshot()
        rename = Path.rename

        def fail_once(path, target):
            if path.name == "ready":
                raise PermissionError("in use")
            return rename(path, target)

        with patch.object(Path, "rename", fail_once):
            self.assertEqual(self.run_cli("--force")[0], 1)
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(set(self.root.iterdir()), {self.path, self.output})


if __name__ == "__main__":
    unittest.main()
