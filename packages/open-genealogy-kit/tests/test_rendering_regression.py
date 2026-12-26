"""Synthetic regression cases for genealogy exports and local file handling."""

import io
import struct
import tarfile
import tempfile
import unittest
import zipfile
import zlib
from pathlib import Path

from open_genealogy.ahnentafel import (
    build_ahnentafel_tracker,
    render_ahnentafel_markdown,
)
from open_genealogy.atlas import build_atlas_payload, export_atlas_html
from open_genealogy.gedcom import parse_gedcom
from open_genealogy.pii_guard import (
    check_zero_name_outbound,
    scan_path_for_pii,
    scan_text_for_pii,
    strip_image_metadata_bytes,
)

FAMILY = """0 HEAD
1 GEDC
2 VERS 5.5.1
0 @A@ INDI
1 NAME First | Alternate /Fixture/
1 BIRT
2 DATE 1810
2 PLAC Sampleville
2 SOUR
1 DEAT
2 DATE 1870
2 PLAC Sampleville
0 @B@ INDI
1 NAME Child /Fixture/
1 BIRT
2 DATE 1840
2 SOUR @S@
1 SOUR @S@
0 @C@ INDI
1 NAME Second /Fixture/
1 BIRT
2 DATE 1812
0 @F@ FAM
1 HUSB @A@
1 WIFE @C@
1 MARR
2 DATE 1839
1 CHIL @B@
0 @S@ SOUR
1 TITL Synthetic record
0 TRLR
"""


class TestReports(unittest.TestCase):
    def test_child_only_link_and_explicit_override(self):
        tree = parse_gedcom(FAMILY)
        atlas = build_atlas_payload(tree, reference_year=2026)
        self.assertEqual(atlas["root_xref"], "@B@")
        self.assertEqual([s["xref"] for s in atlas["ahnentafel"]["slots"]], ["@B@", "@A@", "@C@"])
        self.assertEqual([e["year"] for e in atlas["timeline"]], [1810, 1812, 1839, 1840, 1870])
        self.assertEqual(
            atlas["places"],
            [{"place": "Sampleville", "count": 2, "people": ["@A@"], "min_year": 1810, "max_year": 1870}],
        )
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "nested" / "atlas.html"
            result = export_atlas_html(tree, out, root_xref="@A@", title="A & B", redact_living=False)
            self.assertEqual(result["root_xref"], "@A@")
            self.assertEqual(result["bytes_written"], len(out.read_bytes()))
            self.assertIn("<title>A &amp; B</title>", out.read_text(encoding="utf-8"))

    def test_root_fallback_is_stable_and_empty_tree_has_no_tracker(self):
        tree = parse_gedcom("0 HEAD\n0 @Z@ INDI\n0 @D@ INDI\n0 TRLR\n")
        self.assertEqual(build_atlas_payload(tree)["root_xref"], "@D@")
        empty = build_atlas_payload(parse_gedcom("0 HEAD\n0 TRLR\n"))
        self.assertIsNone(empty["root_xref"])
        self.assertIsNone(empty["ahnentafel"])

    def test_empty_and_repeated_citations_agree_in_both_views(self):
        atlas = build_atlas_payload(parse_gedcom(FAMILY), root_xref="@B@", redact_living=False)
        for rows in (atlas["people"], atlas["ahnentafel"]["slots"]):
            by_id = {r["xref"]: (r["source_count"], r["evidence_state"]) for r in rows}
            self.assertEqual(by_id["@A@"], (0, "proposed"))
            self.assertEqual(by_id["@B@"], (1, "source_backed"))
        self.assertEqual(atlas["summary"]["sourced_individuals"], 1)

    def test_markdown_cells_and_single_generation(self):
        tree = parse_gedcom(FAMILY)
        tracker = build_ahnentafel_tracker(tree, "@B@", redact_living=False)
        self.assertEqual(render_ahnentafel_markdown(tracker).count(r"First \| Alternate Fixture"), 2)
        root = build_ahnentafel_tracker(tree, "@B@", max_generations=1)
        self.assertIn("No missing parents", render_ahnentafel_markdown(root))
        self.assertEqual(root["known_slot_count"], 1)

    def test_maternal_cycle_is_not_pedigree_collapse(self):
        tree = parse_gedcom(FAMILY.replace("1 WIFE @C@", "1 WIFE @B@"))
        tracker = build_ahnentafel_tracker(tree, "@B@", max_generations=99)
        self.assertTrue(tracker["cycle_detected"])
        self.assertIsNone(tracker["slots"][0]["mother_slot"])
        self.assertEqual(tracker["pedigree_collapse_count"], 0)
        self.assertEqual(tracker["max_generations"], 12)


def png_chunk(kind, data=b""):
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))


class TestImageFormats(unittest.TestCase):
    def test_png_preserves_pixel_data(self):
        signature = b"\x89PNG\r\n\x1a\n"
        header = signature + png_chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 0, 0, 0, 0))
        pixels = png_chunk(b"IDAT", zlib.compress(b"\0\x80"))
        end = png_chunk(b"IEND")
        text = png_chunk(b"tEXt", b"Comment\0fixture")
        raw = header + text + pixels + end + b"tail"
        clean, report = strip_image_metadata_bytes(raw)
        self.assertEqual(clean, header + pixels + end)
        self.assertEqual(report["stripped_segments"], ["tEXt", "POST_IEND_TRAILER"])
        self.assertEqual(report["bytes_removed"], len(text) + 4)
        self.assertEqual(strip_image_metadata_bytes(clean)[1]["bytes_removed"], 0)
        for fragment in (signature, header + pixels, header + pixels[:-1], clean[:-1]):
            with self.subTest(length=len(fragment)), self.assertRaises(ValueError):
                strip_image_metadata_bytes(fragment)

    def test_jpeg_preserves_scan_and_restart_markers(self):
        header = b"\xff\xd8\xff\xe0\x00\x07JFIF\0"
        scan = b"\xff\xda\x00\x08\x01\x01\x00\x00\x3f\x00\x20\xff\x00\xff\xd0\x30"
        end = b"\xff\xd9"
        raw = header + b"\xff\xe1\x00\x08Exif\0\0" + scan + b"\xff\xfe\x00\x04hi" + end + b"tail"
        clean, report = strip_image_metadata_bytes(bytearray(raw))
        self.assertEqual(clean, header + scan + end)
        self.assertEqual(report["stripped_segments"], ["APP1", "COM", "POST_EOI_TRAILER"])
        self.assertEqual(report["bytes_removed"], len(raw) - len(clean))
        for cut in (2, 4, 8, len(header), len(clean) - 2, len(clean) - 1):
            with self.subTest(cut=cut), self.assertRaises(ValueError):
                strip_image_metadata_bytes(clean[:cut])

    def test_unsupported_format(self):
        with self.assertRaisesRegex(ValueError, "Unsupported"):
            strip_image_metadata_bytes(b"GIF89a")


class TestLocalScans(unittest.TestCase):
    def test_outbound_and_text_previews(self):
        result = check_zero_name_outbound(
            "https://geo.example/map", {"q": "Alpha Fixture"}, ["Alpha Fixture", "xy"]
        )
        self.assertFalse(result["safe"])
        self.assertEqual(result["host"], "geo.example")
        self.assertEqual(result["leaked_names"], ["Alpha Fixture"])
        findings = scan_text_for_pii("demo@example.com sample@fixture.test", denylist=["xy"])
        self.assertEqual([f["match_preview"] for f in findings], ["***@fixture.test"])

    def test_member_labels_and_truncated_archives(self):
        with tempfile.TemporaryDirectory() as tmp:
            data = b"FixtureLabel"
            for ext in ("zip", "whl", "mcpb", "tar.gz", "tgz"):
                with self.subTest(ext=ext):
                    path = Path(tmp) / ("bundle." + ext)
                    if ext in ("tar.gz", "tgz"):
                        with tarfile.open(path, "w:gz") as archive:
                            folder = tarfile.TarInfo("docs")
                            folder.type = tarfile.DIRTYPE
                            archive.addfile(folder)
                            item = tarfile.TarInfo("docs/file.txt")
                            item.size = len(data)
                            archive.addfile(item, io.BytesIO(data))
                        errors = (tarfile.ReadError, EOFError)
                    else:
                        with zipfile.ZipFile(path, "w") as archive:
                            archive.writestr("docs/", b"")
                            archive.writestr("docs/file.txt", data)
                        errors = (zipfile.BadZipFile,)
                    result = scan_path_for_pii(path, denylist=["fixturelabel"], max_file_bytes=len(data))
                    self.assertEqual(result["files_scanned"], 1)
                    self.assertEqual(result["finding_count"], 1)
                    self.assertEqual(result["findings"][0]["source"], path.name + "!docs/file.txt")
                    path.write_bytes(path.read_bytes()[:12])
                    with self.assertRaises(errors):
                        scan_path_for_pii(path)

    def test_directory_totals_and_input_errors(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "nested").mkdir()
            (root / "nested" / "small").write_bytes(b"abc")
            (root / "binary").write_bytes(b"\0")
            (root / "big").write_bytes(b"abcd")
            (root / "__pycache__").mkdir()
            (root / "__pycache__" / "ignored").write_bytes(b"abc")
            result = scan_path_for_pii(root, max_file_bytes=3)
            self.assertTrue(result["clean"])
            self.assertEqual(result["files_scanned"], 1)
            self.assertEqual(result["skipped_oversized"], 1)
            with self.assertRaises(ValueError):
                scan_path_for_pii(root, max_file_bytes=True)
            with self.assertRaises(FileNotFoundError):
                scan_path_for_pii(root / "absent")
