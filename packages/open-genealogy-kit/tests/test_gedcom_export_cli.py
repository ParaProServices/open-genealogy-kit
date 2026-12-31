"""File publication and CLI coverage with only temporary, synthetic GEDCOM inputs."""

from __future__ import annotations

import contextlib
import errno
import io
import json
import os
import stat
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from open_genealogy import export_gedcom_file, export_gedcom_text, parse_gedcom
from open_genealogy.cli import main

SYNTHETIC = """0 HEAD
1 GEDC
2 VERS 5.5.1
1 CHAR UTF-8
0 @LivingAliceSmith@ INDI
1 NAME Alice /Smith/
1 FAMC @Family@
1 _EXTRA Private
0 @Parent@ INDI
1 NAME Chloé /Fiction/
1 BIRT
2 DATE 1900
1 FAMS @Family@
0 @Family@ FAM
1 WIFE @Parent@
1 CHIL @LivingAliceSmith@
0 TRLR
"""


class FileTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.source = self.root / "input.ged"
        self.output = self.root / "output.ged"
        self.source.write_bytes(SYNTHETIC.encode("utf-8"))
        self.tree = parse_gedcom(SYNTHETIC)

    def tearDown(self):
        self.assertEqual(self.source.read_bytes(), SYNTHETIC.encode("utf-8"))
        self.assertEqual(list(self.root.glob("*.tmp")), [])

    def export(self, **options):
        return export_gedcom_file(self.tree, self.output, source_path=self.source, **options)

    def test_utf8_exact_text_mode_exclusive_open_and_sync_before_publication(self):
        with (
            patch("open_genealogy.gedcom_writer.os.open", wraps=os.open) as opened,
            patch("open_genealogy.gedcom_writer.os.fsync", wraps=os.fsync) as synced,
        ):
            report = self.export()
        path, flags, mode = opened.call_args.args
        self.assertEqual(Path(path).parent, self.root)
        self.assertEqual(mode, 0o600)
        for flag in (os.O_WRONLY, os.O_EXCL, os.O_CREAT):
            self.assertTrue(flags & flag)
        synced.assert_called_once()
        expected = export_gedcom_text(self.tree)["gedcom"].encode("utf-8")
        self.assertEqual(self.output.read_bytes(), expected)
        self.assertEqual(report["bytes_written"], len(expected))
        self.assertNotIn("gedcom", report)
        self.assertNotIn("Alice", json.dumps(report))
        if os.name == "posix":
            self.assertEqual(stat.S_IMODE(self.output.stat().st_mode), 0o600)

    def test_default_refuses_existing_destination_and_explicit_overwrite_replaces_it(self):
        self.output.write_bytes(b"original")
        with self.assertRaises(FileExistsError):
            self.export()
        self.assertEqual(self.output.read_bytes(), b"original")
        self.export(overwrite=True)
        self.assertTrue(self.output.read_bytes().startswith(b"0 HEAD\n"))
        for value in (1, "true", None):
            with self.assertRaises(TypeError):
                self.export(overwrite=value)

    def test_source_refused_even_with_overwrite_and_through_hard_links(self):
        self.output.hardlink_to(self.source)
        for target in (self.source, self.output):
            for overwrite in (True, False):
                with self.subTest(path=target, overwrite=overwrite), self.assertRaisesRegex(ValueError, "source"):
                    export_gedcom_file(self.tree, target, source_path=self.source, overwrite=overwrite)
        self.assertTrue(self.output.samefile(self.source))

    def test_symlink_to_source_refused_even_with_overwrite(self):
        try:
            self.output.symlink_to(self.source)
        except OSError as exc:
            self.skipTest(f"Symlinks unavailable on this machine ({exc})")
        with self.assertRaisesRegex(ValueError, "source"):
            self.export(overwrite=True)
        self.assertTrue(self.output.is_symlink())

    def test_failed_encoding_sync_or_replace_leaves_the_previous_output_untouched(self):
        self.output.write_bytes(b"old data")
        for fn in ("fdopen", "fsync", "replace"):
            with self.subTest(operation=fn):
                with (
                    patch("open_genealogy.gedcom_writer.os." + fn, side_effect=OSError("synthetic failure")),
                    self.assertRaisesRegex(OSError, "synthetic failure"),
                ):
                    self.export(overwrite=True)
                self.assertEqual(self.output.read_bytes(), b"old data")
                self.assertEqual(set(self.root.iterdir()), {self.source, self.output})
        self.tree.individuals["@Parent@"]["name"] = "invalid\ud800"
        with self.assertRaises(UnicodeError):
            self.export(overwrite=True, redact_living=False)
        self.assertEqual(self.output.read_bytes(), b"old data")

    def test_an_exclusive_open_collision_does_not_remove_somebody_elses_file(self):
        collision = self.root / ".ogk-fixed.tmp"
        collision.write_bytes(b"someone else's file")
        try:
            with (
                patch("open_genealogy.gedcom_writer.secrets.token_hex", return_value="fixed"),
                self.assertRaises(FileExistsError),
            ):
                self.export(overwrite=True)
            self.assertEqual(collision.read_bytes(), b"someone else's file")
            self.assertFalse(self.output.exists())
        finally:
            collision.unlink()

    def test_publication_loses_a_race_without_clobbering_the_winner(self):
        def rival(_fd):
            self.output.write_bytes(b"winner")

        with (
            patch("open_genealogy.gedcom_writer.os.fsync", side_effect=rival),
            self.assertRaises(FileExistsError),
        ):
            self.export()
        self.assertEqual(self.output.read_bytes(), b"winner")

    def test_windows_sharing_violation_is_retried_after_the_file_is_closed(self):
        self.output.write_bytes(b"old")
        replace = os.replace
        attempts = []

        def temporary_failure(src, dst):
            attempts.append(src)
            self.assertEqual(self.output.read_bytes(), b"old")
            if len(attempts) == 1:
                raise PermissionError("busy")
            replace(src, dst)

        with patch("open_genealogy.gedcom_writer.os.replace", side_effect=temporary_failure):
            self.export(overwrite=True)
        self.assertEqual(len(attempts), 2)
        self.assertEqual(self.output.read_text(encoding="utf-8"), export_gedcom_text(self.tree)["gedcom"])

    def command(self, *more, destination=None):
        stdout, stderr = io.StringIO(), io.StringIO()
        args = ["export-gedcom", str(self.source), "-o", str(destination or self.output), "--gedcom-version", "5.5.1", *more]
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            status = main(args)
        return status, stdout.getvalue(), stderr.getvalue()

    def test_cli_default_and_explicit_private_export(self):
        status, stdout, stderr = self.command("--json", "--reference-year", "2026")
        self.assertEqual((status, stderr), (0, ""))
        report = json.loads(stdout)
        self.assertTrue(report["ok"] and report["redact_living"])
        self.assertEqual(report["redacted_individuals"], 1)
        self.assertNotIn("Alice", stdout)
        self.assertNotIn("Alice", self.output.read_text(encoding="utf-8"))
        self.assertIn("Chloé", self.output.read_text(encoding="utf-8"))
        first = self.output.read_bytes()
        status, stdout, stderr = self.command("--no-redact")
        self.assertEqual((status, stdout), (1, ""))
        self.assertIn("--overwrite", stderr)
        self.assertEqual(first, self.output.read_bytes())
        status, stdout, stderr = self.command("--no-redact", "--overwrite")
        self.assertEqual((status, stderr), (0, ""))
        self.assertFalse(json.loads(stdout)["redact_living"])
        self.assertNotIn("Alice", stdout)
        text = self.output.read_text(encoding="utf-8")
        self.assertIn("0 @LivingAliceSmith@ INDI\n1 NAME Alice /Smith/", text)
        self.assertIn("1 _EXTRA Private", text)

    def test_cli_root_direction_cutoff_and_source_guard(self):
        status, stdout, _ = self.command(
            "--root",
            "@Parent@",
            "--direction",
            "ancestors",
            "--max-generations",
            "1",
            "--reference-year",
            "2026",
            "--living-cutoff",
            "130",
        )
        self.assertEqual(status, 0)
        self.assertEqual(json.loads(stdout)["counts"]["individuals"], 1)
        self.assertNotIn("Chloé", self.output.read_text(encoding="utf-8"))
        status, _, stderr = self.command("--overwrite", destination=self.source)
        self.assertEqual(status, 1)
        self.assertIn("source", stderr)
        before = self.output.read_bytes()
        status, _, stderr = self.command("--overwrite", "--root", "@PrivateMissing@")
        self.assertEqual(status, 1)
        self.assertNotIn("PrivateMissing", stderr)
        self.assertEqual(self.output.read_bytes(), before)

    def test_rejects_unc_and_nt_device_paths_before_touching_filesystem(self):
        remote_or_device = (
            r"\\server\share\out.ged",
            "//server/share/out.ged",
            r"\\?\C:\out.ged",
            r"\\.\NUL",
            r"\??\C:\out.ged",
            "bad\x00.ged",
        )
        for bad in remote_or_device:
            with self.subTest(bad=bad):
                with (
                    patch("pathlib.Path.resolve", side_effect=AssertionError("should not resolve")),
                    patch("open_genealogy.gedcom_writer.os.path.lexists", side_effect=AssertionError("should not stat")),
                    patch("open_genealogy.gedcom_writer.os.open", side_effect=AssertionError("should not open")),
                ):
                    with self.assertRaisesRegex(ValueError, "local path"):
                        export_gedcom_file(self.tree, bad)
                    with self.assertRaisesRegex(ValueError, "local path"):
                        export_gedcom_file(self.tree, self.output, source_path=bad)
                with patch("open_genealogy.cli._load_people", side_effect=AssertionError("should not load")):
                    status, _, stderr = self.command(destination=bad)
                    self.assertEqual(status, 1)
                    self.assertIn("local path", stderr)
                    stdout, err = io.StringIO(), io.StringIO()
                    args = ["export-gedcom", bad, "-o", str(self.output), "--gedcom-version", "5.5.1"]
                    with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(err):
                        status = main(args)
                    self.assertEqual(status, 1)
                    self.assertIn("local path", err.getvalue())
        with (
            patch("pathlib.Path.resolve", return_value=Path("//server/share/out.ged")),
            self.assertRaisesRegex(ValueError, "local path"),
        ):
            export_gedcom_file(self.tree, self.output)
        with (
            patch(
                "pathlib.Path.resolve",
                side_effect=[(self.root / "other.ged").resolve(), Path("//server/share/source.ged")],
            ),
            self.assertRaisesRegex(ValueError, "local path"),
        ):
            export_gedcom_file(self.tree, self.root / "other.ged", source_path=self.source)

    def test_missing_source_path_and_directory_or_nameless_output_paths(self):
        self.output.write_bytes(b"old")
        report = export_gedcom_file(self.tree, self.output, source_path=self.root / "missing.ged", overwrite=True)
        self.assertTrue(report["ok"])
        self.assertTrue(self.output.read_bytes().startswith(b"0 HEAD\n"))
        subdir = self.root / "folder"
        subdir.mkdir()
        with (
            patch("open_genealogy.gedcom_writer.export_gedcom_text", side_effect=AssertionError),
            patch("open_genealogy.gedcom_writer._when_free", side_effect=AssertionError),
        ):
            with self.assertRaises(IsADirectoryError):
                export_gedcom_file(self.tree, subdir, overwrite=True)
            for nameless in ("", ".", str(self.root / "sub" / "..")):
                with self.subTest(nameless=nameless), self.assertRaisesRegex(ValueError, "name a file"):
                    export_gedcom_file(self.tree, nameless, overwrite=True)

    def test_cli_export_gedcom_uses_gedcom_dir_discovery(self):
        folder = self.root / "trees"
        folder.mkdir()
        (folder / "only.ged").write_bytes(SYNTHETIC.encode("utf-8"))
        out = self.root / "discovered.ged"
        stdout, stderr = io.StringIO(), io.StringIO()
        args = ["export-gedcom", "--gedcom-dir", str(folder), "-o", str(out), "--gedcom-version", "7.0", "--json"]
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            status = main(args)
        self.assertEqual((status, stderr.getvalue()), (0, ""))
        self.assertTrue(json.loads(stdout.getvalue())["ok"])
        self.assertTrue(out.read_text(encoding="utf-8").startswith("0 HEAD\n"))
        self.assertNotIn("Alice", out.read_text(encoding="utf-8"))

    def test_cli_rejects_abbreviations_unsafe_cutoff_and_missing_or_invalid_version(self):
        for args in (
            ["--no-red"],
            ["--over"],
            ["--living-cutoff", "109"],
            ["--direction", "sideways"],
            ["--gedcom-version", "7"],
        ):
            with self.subTest(args=args):
                with self.assertRaises(SystemExit) as failure:
                    self.command(*args)
                self.assertEqual(failure.exception.code, 2)
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as missing:
            main(["export-gedcom", str(self.source), "-o", str(self.output)])
        self.assertEqual(missing.exception.code, 2)
        self.assertFalse(self.output.exists())


if __name__ == "__main__":
    unittest.main()


class _PosixOs:
    name = "posix"

    def __getattr__(self, item):
        return getattr(os, item)


class HardlinkFallbackTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.output = self.root / "out.ged"
        self.tree = parse_gedcom(SYNTHETIC)

    def test_unsupported_hardlink_falls_back_to_exclusive_create(self):
        fake_os = _PosixOs()
        with (
            patch("open_genealogy.gedcom_writer.os", fake_os),
            patch.object(fake_os, "link", side_effect=OSError(errno.EPERM, "links unsupported")),
        ):
            report = export_gedcom_file(self.tree, self.output)
        self.assertTrue(self.output.exists())
        self.assertTrue(report["ok"])
        self.assertEqual(list(self.root.glob("*.tmp")), [])

    def test_other_link_errors_are_not_swallowed(self):
        fake_os = _PosixOs()
        with (
            patch("open_genealogy.gedcom_writer.os", fake_os),
            patch.object(fake_os, "link", side_effect=OSError(errno.EIO, "io error")),
            self.assertRaises(OSError),
        ):
            export_gedcom_file(self.tree, self.output)
        self.assertFalse(self.output.exists())
        self.assertEqual(list(self.root.glob("*.tmp")), [])


class HardlinkFallbackCleanupTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.output = self.root / "out.ged"
        self.tree = parse_gedcom(SYNTHETIC)

    def test_enotsup_is_treated_as_unsupported_hardlink(self):
        fake_os = _PosixOs()
        with (
            patch("open_genealogy.gedcom_writer.os", fake_os),
            patch.object(fake_os, "link", side_effect=OSError(errno.ENOTSUP, "not supported")),
        ):
            report = export_gedcom_file(self.tree, self.output)
        self.assertTrue(report["ok"])
        self.assertTrue(self.output.exists())
        self.assertEqual(list(self.root.glob("*.tmp")), [])

    def test_failed_fallback_write_removes_partial_output(self):
        fake_os = _PosixOs()
        real_fsync = os.fsync
        calls = []

        def fail_second(fd):
            calls.append(fd)
            if len(calls) == 2:
                raise OSError(errno.EIO, "sync failed")
            return real_fsync(fd)

        with (
            patch("open_genealogy.gedcom_writer.os", fake_os),
            patch.object(fake_os, "link", side_effect=OSError(errno.EPERM, "no links")),
            patch.object(fake_os, "fsync", side_effect=fail_second),
            self.assertRaises(OSError),
        ):
            export_gedcom_file(self.tree, self.output)
        self.assertFalse(self.output.exists())
        self.assertEqual(list(self.root.glob("*.tmp")), [])
