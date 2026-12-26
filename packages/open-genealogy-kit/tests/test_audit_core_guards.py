"""Audit of the core library: outbound names, PII scans and image metadata.

All names, addresses and numbers are invented. Every test fails with the code before the fix, except the two control classes.
"""

import io
import json
import os
import struct
import tarfile
import tempfile
import unittest
import zipfile
import zlib
from contextlib import redirect_stdout
from pathlib import Path

from open_genealogy.cli import main as cli_main
from open_genealogy.pii_guard import (
    check_zero_name_outbound,
    scan_path_for_pii,
    scan_text_for_pii,
    strip_image_metadata_bytes,
)

GEO = "https://geo.example/search"


class OutboundNameTests(unittest.TestCase):
    def test_names_are_found_in_any_order_field_and_spelling(self):
        requests = {
            "surname first": (GEO, {"q": "Vance, Eleanor"}),
            "two fields": (GEO + "?a=Eleanor&b=Vance", None),
            "surname field alone": (GEO, {"surname": "Vance"}),
            "given name field alone": (GEO + "?firstName=Eleanor", {}),
            "middle name": (GEO, {"q": "Eleanor Ann Vance"}),
            "underscore": (GEO + "/eleanor_vance.json", {}),
            "run together": (GEO, {"tag": "EleanorVance1850"}),
            "encoded three times": (GEO + "?q=Eleanor%25252520Vance", {}),
            "host name": ("https://eleanor-vance.example/", {}),
            "user name": ("https://eleanor.vance@geo.example/", {}),
        }
        for label, (url, params) in requests.items():
            with self.subTest(label):
                result = check_zero_name_outbound(url, params, ["Eleanor Vance"])
                self.assertEqual((result["safe"], result["leaked_names"]), (False, ["Eleanor Vance"]))
        spellings = {
            "Zoë Müller": "Zoe Muller",
            "Zoe Muller": "Zo%EB%20M%FCller",  # percent-encoded Latin-1
            "Eleanor /Vance/": "Eleanor Vance",
            "Dr. Eleanor M. Vance Jr.": "Eleanor Vance",
            "Juan García Márquez": "Juan García",
            "Bo": "Bo",
            "太郎 /山田/": "山田太郎の家",
        }
        for known, sent in spellings.items():
            with self.subTest(known):
                self.assertFalse(check_zero_name_outbound(f"{GEO}?q={sent}", None, [known])["safe"])

    def test_the_result_says_how_many_names_were_checked(self):
        result = check_zero_name_outbound(GEO, {"q": "Bavaria, Germany"}, ["Eleanor Vance", "Living", "", "Eleanor  Vance"])
        self.assertEqual((result["safe"], result["names_checked"]), (True, 1))

    def test_a_single_name_given_as_text_is_one_name(self):
        result = check_zero_name_outbound(GEO, {"q": "Eleanor Vance"}, "Eleanor Vance")
        self.assertEqual(result["leaked_names"], ["Eleanor Vance"])


class PlacesStaySafe(unittest.TestCase):
    """Controls that also pass with the code before the fix: one word of a name in a place is no leak."""

    def test_places_that_share_a_word_with_a_name(self):
        for query in ("Vance County, North Carolina", "Eleanor, West Virginia", "Bavaria, Germany"):
            with self.subTest(query):
                self.assertTrue(check_zero_name_outbound(GEO, {"q": query, "name": query}, ["Eleanor Vance"])["safe"])
        self.assertTrue(check_zero_name_outbound(GEO, {"q": "Wallawalla, Washington"}, ["Walla Smith"])["safe"])


def kinds(text, **options):
    return [finding["kind"] for finding in scan_text_for_pii(text, **options)]


class TextScanTests(unittest.TestCase):
    def test_disguised_and_unicode_addresses(self):
        for text in (
            "1 EMAIL jane.roe@@mail.test",
            "1 NOTE Write to jane.r\n2 CONC oe@@mail.test",
            "jane.roe&#64;mail.test",
            "mailto:jane.roe%40mail.test",
            "jane.roe [at] mail.test",
            "jos\u00e9@mail.test",
            "kontakt@m\u00fcller.test",
        ):
            with self.subTest(text):
                self.assertEqual(kinds(text), ["personal_email"])
        self.assertEqual(scan_text_for_pii("jane.roe@@mail.test")[0]["match_preview"], "***@mail.test")

    def test_a_denylisted_name_in_every_written_form(self):
        for text in (
            "1 NAME Casey /Rivera/",
            "2 SURN Rivera\n2 GIVN Casey",
            '{"given": "Casey", "surname": "Rivera"}',
            "Rivera, Casey",
            "Casey Ann Rivera",
            "photos/casey_rivera_1990.jpg",
            "CaseyRivera1990",
            "1 NOTE Casey Riv\n2 CONC era",
            "<given>Casey</given><surname>Rivera</surname>",
            "C\u00e1sey Rivera",
            "2 FILE media/Casey%20Rivera.jpg",
            "C a s e y  R i v e r a",
            "Cas-\ney Rivera",
        ):
            with self.subTest(text):
                self.assertEqual(kinds(text, denylist=["Casey Rivera"]), ["denylist_term"])
        for text in ('{"name": "Ren\\u00e9e Roux"}', "Ren&eacute;e Roux", "Renee Roux", "Rene\u0301e Roux"):
            with self.subTest(text):
                self.assertEqual(kinds(text, denylist=["Ren\u00e9e Roux"]), ["denylist_term"])
        self.assertEqual(kinds("Sent to Al.", denylist=["Al"]), ["denylist_term"])
        self.assertEqual(kinds("Casey Rivera", denylist="Casey Rivera"), ["denylist_term"])
        with self.assertRaisesRegex(ValueError, "letters or digits"):
            scan_text_for_pii("text", denylist=["--"])

    def test_social_security_numbers_as_gedcom_writes_them(self):
        for number in ("123456789", "123 45 6789"):
            with self.subTest(number):
                self.assertEqual(kinds(f"0 @I1@ INDI\n1 SSN {number}\n"), ["ssn_pattern"])

    def test_current_github_tokens(self):
        for token in ("github_pat_" + "a1B2" * 6 + "_" + "c3D4" * 14, "ghs_" + "123456_eyJ" + "hbGci" * 8 + ".eyJ" + "x" * 30):
            with self.subTest(token[:12]):
                self.assertEqual(kinds(f"token={token}"), ["github_pat"])



class DenylistStaysPrecise(unittest.TestCase):
    """Controls that also pass with the code before the fix."""

    def test_other_words_are_no_match(self):
        for text in ("Casey Riverado", "Casey said that the river Rivera", "Mr. Rivera", "McCasey Rivera"):
            with self.subTest(text):
                self.assertEqual(kinds(text, denylist=["Casey Rivera"]), [])
        self.assertEqual(kinds("the whole family, the old family", denylist=["The Smith Family"]), [])


class PathScanTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)

    def scan(self, target=None, **options):
        return scan_path_for_pii(target or self.root, denylist=["Casey Rivera"], **options)

    def test_file_names_are_scanned(self):
        (self.root / "Casey Rivera").mkdir()
        (self.root / "Casey Rivera" / "letter.txt").write_text("nothing", encoding="utf-8")
        (self.root / "casey-rivera.jpg").write_bytes(b"\xff\xd8\0")
        with zipfile.ZipFile(self.root / "photos.zip", "w") as archive:
            archive.writestr("casey_rivera.png", b"\x89PNG\0")
        result = self.scan()
        self.assertFalse(result["clean"])
        self.assertEqual(
            sorted(Path(f["source"]).name for f in result["findings"]),
            ["casey-rivera.jpg (file name)", "letter.txt (file name)", "photos.zip!casey_rivera.png (file name)"],
        )

    def test_what_was_not_read_is_reported(self):
        (self.root / "notes.txt").write_text("nothing", encoding="utf-8")
        self.assertEqual((self.scan()["clean"], self.scan()["complete"]), (True, True))
        (self.root / "scan.pdf").write_bytes(b"%PDF-1.7\n")
        (self.root / "photo.jpg").write_bytes(b"\xff\xd8\0")
        result = self.scan()
        self.assertEqual((result["clean"], result["complete"], result["skipped_binary"]), (True, False, 2))
        result = self.scan(max_file_bytes=3)
        self.assertEqual((result["complete"], result["skipped_oversized"], result["skipped_binary"]), (False, 2, 1))

    @unittest.skipUnless(os.name == "nt", "junctions exist on Windows only")
    def test_a_junction_is_not_followed_out_of_the_folder(self):
        import _winapi

        (self.root / "outside").mkdir()
        (self.root / "outside" / "letter.txt").write_text("Casey Rivera", encoding="utf-8")
        folder = self.root / "folder"
        folder.mkdir()
        (folder / "notes.txt").write_text("nothing", encoding="utf-8")
        _winapi.CreateJunction(str(self.root / "outside"), str(folder / "elsewhere"))
        _winapi.CreateJunction(str(folder), str(folder / "itself"))
        self.addCleanup(os.rmdir, folder / "elsewhere")
        self.addCleanup(os.rmdir, folder / "itself")
        result = self.scan(folder)
        self.assertEqual((result["finding_count"], result["files_scanned"], result["skipped_symlinks"]), (0, 1, 2))
        self.assertFalse(result["complete"])

    def test_every_text_encoding_is_read(self):
        text = "0 HEAD\r\n1 CHAR UNICODE\r\n0 @I1@ INDI\r\n1 NAME Casey /Rivera/\r\n0 TRLR\r\n"
        blobs = {
            "utf-16 with a mark": b"\xff\xfe" + text.encode("utf-16-le"),
            "utf-16 without a mark": text.encode("utf-16-be"),
            "windows-1252": "C\u00e1sey Rivera".encode("cp1252"),
            "mixed": "\u0141\u00f3d\u017a ".encode() + "C\u00e1sey Rivera".encode("cp1252"),
        }
        for label, blob in blobs.items():
            with self.subTest(label):
                (self.root / "file.txt").write_bytes(blob)
                result = self.scan()
                self.assertEqual((result["files_scanned"], result["finding_count"]), (1, 1))

    def test_zip_based_files_and_tar_archives(self):
        for name in ("family.gdz", "letter.docx", "book.epub"):
            with self.subTest(name):
                with zipfile.ZipFile(self.root / name, "w", zipfile.ZIP_DEFLATED) as archive:
                    archive.writestr("gedcom.ged", "1 NAME Casey /Rivera/")
                self.assertEqual(self.scan(self.root / name)["finding_count"], 1)
        for name, mode in (("a.tar", "w"), ("a.tar.bz2", "w:bz2"), ("a.tar.xz", "w:xz")):
            with self.subTest(name):
                data = b"1 NAME Casey /Rivera/"
                with tarfile.open(self.root / name, mode) as archive:
                    member = tarfile.TarInfo("family.ged")
                    member.size = len(data)
                    archive.addfile(member, io.BytesIO(data))
                self.assertEqual(self.scan(self.root / name)["finding_count"], 1)

    def test_the_command_reads_ordinary_large_files(self):
        path = self.root / "family.ged"
        path.write_text("0 HEAD\n" + "1 NOTE x\n" * 250_000 + "1 NAME Casey /Rivera/\n", encoding="utf-8")
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(cli_main(["--json", "pii-scan", str(path), "--denylist", "Casey Rivera"]), 0)
        result = json.loads(out.getvalue())
        self.assertEqual((result["clean"], result["files_scanned"], result["skipped_oversized"]), (False, 1, 0))


def segment(marker, body):
    return bytes([0xFF, marker]) + struct.pack(">H", len(body) + 2) + body


def png_chunk(kind, data=b""):
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))


SCAN = b"\xff\xda\x00\x08\x01\x01\x00\x00\x3f\x00\x20\xff\xd9"


class ImageMetadataTests(unittest.TestCase):
    def test_the_jfif_thumbnail_is_dropped(self):
        header = b"JFIF\0\x01\x02\x00\x00\x48\x00\x48"
        raw = b"\xff\xd8" + segment(0xE0, header + b"\x02\x01" + b"UNCROP") + segment(0xE0, b"JFXX\0\x13PREVIEW") + SCAN
        clean, report = strip_image_metadata_bytes(raw)
        self.assertEqual(clean, b"\xff\xd8" + segment(0xE0, header + b"\0\0") + SCAN)
        self.assertEqual(report["stripped_segments"], ["APP0_THUMBNAIL", "APP0"])

    def test_the_colour_coding_of_ycck_pictures_is_kept(self):
        adobe = segment(0xEE, b"Adobe\0\x64\0\0\0\0\x02")
        raw = b"\xff\xd8" + segment(0xEE, b"Adobe\0\x64\0\0\0\0\x02" + b"Jane Roe") + SCAN
        self.assertEqual(strip_image_metadata_bytes(raw)[0], b"\xff\xd8" + adobe + SCAN)

    def test_an_unknown_jpeg_segment_is_an_error(self):
        with self.assertRaisesRegex(ValueError, "Unsupported JPEG segment 0xFFF7"):
            strip_image_metadata_bytes(b"\xff\xd8" + segment(0xF7, b"\x08\0\x01\0\x01\x01\x01\x11\0") + SCAN)

    def test_private_png_chunks_are_dropped(self):
        signature = b"\x89PNG\r\n\x1a\n"
        header = png_chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 0, 0, 0, 0))
        pixels = png_chunk(b"gAMA", b"\0\0\xb1\x8f") + png_chunk(b"IDAT", zlib.compress(b"\0\x80"))
        private = png_chunk(b"caBX", b"signed by Jane Roe") + png_chunk(b"mkTS", b"layer: Jane Roe") + png_chunk(b"prVW", b"preview")
        clean, report = strip_image_metadata_bytes(signature + header + private + pixels + png_chunk(b"IEND"))
        self.assertEqual(clean, signature + header + pixels + png_chunk(b"IEND"))
        self.assertEqual(report["stripped_segments"], ["caBX", "mkTS", "prVW"])


if __name__ == "__main__":
    unittest.main()
