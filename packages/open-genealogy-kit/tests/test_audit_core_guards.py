"""Audit of the core library: outbound names, PII scans and image metadata.

All names, addresses and numbers are invented. Every test fails with the code before the fix, except the two control classes.
"""

import io
import json
import os
import random
import struct
import tarfile
import tempfile
import threading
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
from open_genealogy.vault_validator import validate_markdown_vault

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


class DisguisedSecretTests(unittest.TestCase):
    """A pattern reads the text as written; a reader reads it as it looks on the page.

    Markup and percent escapes cut a value in two without a reader noticing, and the scan used to
    undo them only when it had a name list to search for. All tokens below are invented.
    """

    FAKE_AWS = "AKIA" + "Z" * 16
    FAKE_OPENAI = "sk-" + "Z" * 24

    def test_what_markup_or_an_escape_cuts_in_two_is_still_found(self) -> None:
        for kind, text in (
            ("personal_email", "2 FILE media/jane.roe%40mail%2Etest.jpg"),
            ("personal_email", "<td>jane.roe@</td><td>mail.test</td>"),
            ("ssn_pattern", "1 NOTE ssn=123%2D45%2D6789"),
            ("ssn_pattern", "<b>123-45-</b>6789"),
            ("aws_access_key", "AKIA<!-- -->" + "Z" * 16),
            ("private_key_block", "-----BEGIN%20RSA%20PRIVATE%20KEY-----"),
            ("openai_like_key", "sk-<i></i>" + "Z" * 24),
        ):
            with self.subTest(text):
                self.assertEqual(kinds(text), [kind], "found only when a name list is given")
                self.assertEqual(kinds(text, denylist=["Casey Rivera"]), [kind])

    def test_control_a_value_written_plainly_is_reported_once(self) -> None:
        for kind, text in (
            ("personal_email", "jane.roe@mail.test"),
            ("ssn_pattern", "1 SSN 123-45-6789"),
            ("aws_access_key", self.FAKE_AWS),
            ("openai_like_key", self.FAKE_OPENAI),
            ("private_key_block", "-----BEGIN RSA PRIVATE KEY-----"),
        ):
            with self.subTest(text):
                self.assertEqual(kinds(text), [kind])
                self.assertEqual(kinds(f"<i>{text}</i> media/%41.jpg"), [kind])

    def test_control_a_safe_placeholder_beside_other_text_is_no_finding(self) -> None:
        """Ordinary pages put a placeholder address next to a word or a tag; published finds nothing in these."""
        for text in (
            "<p>Email</p><p>noreply@github.com</p>",
            "<li>support@example.com</li><li>next</li>",
            "<li>user@example.com</li>and",
        ):
            with self.subTest(text):
                self.assertEqual(kinds(text), [])

    def test_a_real_address_beside_or_inside_a_safe_one_is_still_found(self) -> None:
        """The reading as written is never filtered, so an address a reader can see is still reported."""
        for text, previews in (
            ("<li>support@example.com</li><li>jane.roe@mail.test</li>", ["***@mail.test"]),
            ("<p>Email</p>anoreply@github.com", ["***@github.com"]),
            ("<p>Email</p><p>user@example.com.attacker.test</p>", ["***@example.com.attacker.test"]),
            ("anoreply@github.com", ["***@github.com"]),
            ("user@example.com.attacker.test", ["***@example.com.attacker.test"]),
        ):
            with self.subTest(text):
                self.assertEqual([f["match_preview"] for f in scan_text_for_pii(text)], previews)

    def test_control_two_addresses_are_two_findings_once_each(self) -> None:
        findings = scan_text_for_pii("<i>jane.roe@mail.test and john.doe@other.test</i>")
        self.assertEqual([f["match_preview"] for f in findings], ["***@mail.test", "***@other.test"])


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

    def test_an_archive_of_very_many_members_stops_and_says_so(self):
        """An archive may hold more members than anyone would read: what is not read is not called clean."""
        with zipfile.ZipFile(self.root / "many.zip", "w") as archive:
            for i in range(60):
                archive.writestr(f"note{i:03d}.txt", b"nothing of interest")
            archive.writestr("zzz-last.txt", b"Casey Rivera")  # last, so a stopped scan never reaches it
        result = self.scan(max_members=20)
        self.assertFalse(result["complete"], "a scan that stopped early does not claim to be complete")
        self.assertGreater(result["skipped_over_limit"], 0, "and it says how many members it left")
        self.assertTrue(result["clean"], "it found nothing -- which is exactly why complete must be False")

    def test_an_archive_that_unpacks_to_far_more_than_it_holds_stops_and_says_so(self):
        """Each member was bounded on its own, so a thousand bounded members were not bounded at all."""
        with zipfile.ZipFile(self.root / "big.zip", "w", zipfile.ZIP_DEFLATED) as archive:
            for i in range(40):
                archive.writestr(f"note{i:03d}.txt", b"a" * 50_000)  # compresses to almost nothing
        result = self.scan(max_total_bytes=100_000)
        self.assertFalse(result["complete"])
        self.assertGreater(result["skipped_over_limit"], 0)

    def cut_tar(self, name, mode, size, cut, **header):
        """An archive with one small member, one large one, and its last part missing: reading on to the end fails."""
        path = self.root / name
        with tarfile.open(path, mode) as archive:
            for label, data in (("letter.txt", b"Casey Rivera"), ("large.bin", random.Random(7).randbytes(size))):
                member = tarfile.TarInfo(label)
                member.size = len(data)
                if label == "large.bin":
                    member.pax_headers = dict(header)
                archive.addfile(member, io.BytesIO(data))
        blob = path.read_bytes()
        path.write_bytes(blob[: len(blob) * cut // 100])
        return path

    def test_a_compressed_tar_is_not_unpacked_past_the_ceiling(self):
        """Listing the members used to unpack all of it first, so the ceiling was looked at after the cost was paid."""
        for name, mode in (("a.tar.gz", "w:gz"), ("a.tar.bz2", "w:bz2"), ("a.tar.xz", "w:xz")):
            with self.subTest(name):
                path = self.cut_tar(name, mode, 6_000_000, 75)
                with self.assertRaises((tarfile.ReadError, EOFError)):  # the control: the end really is missing
                    self.scan(path)
                result = self.scan(path, max_total_bytes=100_000, max_file_bytes=10_000)
                self.assertFalse(result["complete"])
                self.assertEqual((result["skipped_over_limit"], result["skipped_oversized"]), (1, 1))
                self.assertEqual(result["finding_count"], 1, "what came before the ceiling was still read")
                path.unlink()

    def test_a_tar_header_does_not_unpack_past_the_ceiling_either(self):
        """A member may carry a header of any size, and it is read before the member is known at all."""
        path = self.cut_tar("a.tar.gz", "w:gz", 10, 60, comment="a" * 6_000_000)
        with self.assertRaises((tarfile.ReadError, EOFError)):
            self.scan(path)
        result = self.scan(path, max_total_bytes=100_000, max_file_bytes=10_000)
        self.assertEqual((result["complete"], result["skipped_over_limit"], result["finding_count"]), (False, 1, 1))

    def test_what_a_compressed_tar_unpacked_to_counts_for_the_whole_folder(self):
        """Otherwise a folder of such archives would cost the ceiling once for each of them."""
        with tarfile.open(self.root / "a.tar.gz", "w:gz") as archive:
            for i in range(3):  # each is passed over as too large, but only after it was unpacked
                member = tarfile.TarInfo(f"large{i}.bin")
                member.size = 50_000
                archive.addfile(member, io.BytesIO(b"a" * member.size))
        (self.root / "zzz-last.txt").write_text("Casey Rivera", encoding="utf-8")
        result = self.scan(max_total_bytes=100_000, max_file_bytes=10_000)
        self.assertEqual((result["skipped_oversized"], result["skipped_over_limit"], result["finding_count"]), (2, 2, 0))

    def test_a_tar_of_very_many_members_says_how_many_it_left(self):
        for name, mode in (("many.tar", "w"), ("many.tar.gz", "w:gz")):
            with self.subTest(name):
                with tarfile.open(self.root / name, mode) as archive:
                    for i in range(60):
                        member = tarfile.TarInfo(f"note{i:03d}.txt")
                        member.size = 7
                        archive.addfile(member, io.BytesIO(b"nothing"))
                whole = self.scan(self.root / name)
                self.assertEqual((whole["complete"], whole["files_scanned"]), (True, 60))
                part = self.scan(self.root / name, max_members=20)
                self.assertEqual((part["complete"], part["files_scanned"], part["skipped_over_limit"]), (False, 20, 40))

    def test_a_folder_of_very_many_files_stops_and_says_so(self):
        for i in range(60):
            (self.root / f"note{i:03d}.txt").write_text("nothing of interest", encoding="utf-8")
        (self.root / "zzz-last.txt").write_text("Casey Rivera", encoding="utf-8")
        result = self.scan(max_files=20)
        self.assertFalse(result["complete"])
        self.assertGreater(result["skipped_over_limit"], 0)

    def test_an_ordinary_archive_and_folder_are_read_whole(self):
        # The control for the three above: the ceilings must not reach into anything of a real size.
        with zipfile.ZipFile(self.root / "small.zip", "w") as archive:
            archive.writestr("notes.txt", b"nothing of interest")
            archive.writestr("letter.txt", b"Casey Rivera")
        result = self.scan()
        self.assertTrue(result["complete"], "nothing was skipped")
        self.assertEqual(result["skipped_over_limit"], 0)
        self.assertFalse(result["clean"], "and the name in the last member was still found")

    def test_a_scan_with_very_many_findings_is_counted_in_full_and_listed_in_part(self):
        """All invented. The list of findings was the one thing in the answer with no ceiling at all.

        It matters which number the answer is built from: ``clean`` and ``finding_count`` were read off
        the list, so bounding the list alone would have made a scan of very many findings answer with a
        small count, and a scan bounded to nothing answer clean -- wrong in the direction that looks safe.
        """
        for i in range(60):
            (self.root / f"letter{i:03d}.txt").write_text("From Casey Rivera", encoding="utf-8")
        whole = self.scan()
        self.assertEqual((whole["clean"], whole["finding_count"]), (False, 60))
        self.assertIs(whole["findings_truncated"], False, "nothing was left out when nothing was over the ceiling")

        part = self.scan(max_findings=10)
        self.assertEqual(part["finding_count"], 60, "every finding is counted")
        self.assertEqual(len(part["findings"]), 10, "and the first ten are listed")
        self.assertIs(part["findings_truncated"], True, "and it says the list was cut")
        self.assertFalse(part["clean"], "a scan that found something is never clean, however little it lists")

    def test_a_findings_ceiling_of_one_still_does_not_report_a_clean_scan(self):
        """The narrowest form of the same trap: one listed finding, and the count still whole."""
        for i in range(30):
            (self.root / f"letter{i:03d}.txt").write_text("From Casey Rivera", encoding="utf-8")
        result = self.scan(max_findings=1)
        self.assertEqual((result["clean"], result["finding_count"], len(result["findings"])), (False, 30, 1))
        self.assertIs(result["findings_truncated"], True)

    def test_control_a_scan_that_finds_nothing_still_answers_clean(self):
        """The ceiling must not turn an honestly clean scan into a cut one."""
        (self.root / "notes.txt").write_text("nothing of interest", encoding="utf-8")
        result = self.scan(max_findings=1)
        self.assertEqual((result["clean"], result["finding_count"], result["findings"]), (True, 0, []))
        self.assertIs(result["findings_truncated"], False)

    def test_a_ceiling_of_nought_is_refused_rather_than_silently_scanning_nothing(self):
        for name in ("max_members", "max_total_bytes", "max_files"):
            with self.subTest(name):
                with self.assertRaises(ValueError) as raised:
                    self.scan(**{name: 0})
                self.assertIn(name, str(raised.exception))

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
        private = (
            png_chunk(b"caBX", b"signed by Jane Roe") + png_chunk(b"mkTS", b"layer: Jane Roe") + png_chunk(b"prVW", b"preview")
        )
        clean, report = strip_image_metadata_bytes(signature + header + private + pixels + png_chunk(b"IEND"))
        self.assertEqual(clean, signature + header + pixels + png_chunk(b"IEND"))
        self.assertEqual(report["stripped_segments"], ["caBX", "mkTS", "prVW"])


@unittest.skipIf(os.name == "nt", "named pipes behave differently on Windows and os.mkfifo does not exist there")
class NamedPipeTests(unittest.TestCase):
    """A reader must not be made to wait for somebody who never writes.

    Opening a named pipe for reading waits until a writer opens the other end. A scan that walks a
    folder and opens what it finds therefore stops for as long as the pipe's owner likes -- and the
    check for a regular file cannot help, because it runs after the open that is already waiting. So the
    open has to say up front that it will not wait, which is what the MCP server's GEDCOM reader does.
    """

    TIMEOUT = 15  # a real call here takes milliseconds; this is only to tell "slow" from "stopped"

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)

    def finishes(self, work):
        """Run ``work`` and return its result, or fail the test if it never comes back."""
        done = {}

        def run():
            try:
                done["result"] = work()
            except BaseException as exc:  # noqa: BLE001 -- reported below, in the calling thread
                done["raised"] = exc

        thread = threading.Thread(target=run, daemon=True)
        thread.start()
        thread.join(self.TIMEOUT)
        self.assertFalse(thread.is_alive(), f"the call was still waiting after {self.TIMEOUT} seconds")
        if "raised" in done:
            raise done["raised"]
        return done["result"]

    def test_a_pii_scan_does_not_wait_for_a_named_pipe(self):
        (self.root / "notes.txt").write_text("nothing of interest", encoding="utf-8")
        os.mkfifo(self.root / "pipe.txt")
        result = self.finishes(lambda: scan_path_for_pii(self.root, denylist=["Casey Rivera"]))
        self.assertEqual(result["files_scanned"], 1, "the ordinary file is read and the pipe is not")
        self.assertFalse(result["complete"], "and what was not read is reported")

    def test_a_vault_check_does_not_wait_for_a_named_pipe(self):
        (self.root / "S1.md").write_text("---\ntype: source\n---\n", encoding="utf-8")
        os.mkfifo(self.root / "P1.md")
        with self.assertRaises(ValueError) as raised:
            self.finishes(lambda: validate_markdown_vault(self.root, reference_year=2026))
        self.assertIn("regular file", str(raised.exception))

    def test_a_named_pipe_given_as_the_scan_target_is_refused(self):
        pipe = self.root / "pipe.txt"
        os.mkfifo(pipe)
        result = self.finishes(lambda: scan_path_for_pii(pipe))
        self.assertEqual(result["files_scanned"], 0)
        self.assertFalse(result["complete"])


if __name__ == "__main__":
    unittest.main()
