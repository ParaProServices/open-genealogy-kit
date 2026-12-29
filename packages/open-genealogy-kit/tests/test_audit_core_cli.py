"""Audit regressions: file encodings and the command line. Synthetic data only."""

import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from open_genealogy import cli

HEAD = "0 HEAD\n1 GEDC\n2 VERS 5.5.1\n1 CHAR {}\n"
DEAD = "0 @I1@ INDI\n1 NAME {}\n1 BIRT\n2 DATE 1850\n1 DEAT\n2 DATE 1920\n"
LIVING = "0 @I2@ INDI\n1 NAME Tamsin /Quill/\n1 BIRT\n2 DATE 12 MAY 1995\n"


class CliCase(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def write(self, name, content):
        path = self.root / name
        path.write_bytes(content if isinstance(content, bytes) else content.encode("utf-8"))
        return str(path)

    def run_cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            try:
                status = cli.main(argv)
            except SystemExit as exc:  # argparse
                status = exc.code
        return status, out.getvalue(), err.getvalue()


class EncodingTests(CliCase):
    def test_the_encodings_of_gedcom_551_are_read(self):
        name = "Ren\u00e9 M\u00fcller /Dvo\u0159\u00e1k/"
        ansel = b"Ren\xe2e M\xe8uller /Dvo\xe9r\xe2ak/"
        text = (HEAD + DEAD + "0 TRLR\n").replace("\n", "\r\n")
        files = {
            "UTF-16 with a byte order mark": text.format("UNICODE", name).encode("utf-16"),
            "UTF-16 LE": text.format("UNICODE", name).encode("utf-16-le"),
            "UTF-16 BE": text.format("UNICODE", name).encode("utf-16-be"),
            "ANSEL": text.format("ANSEL", "@").encode("ascii").replace(b"@\r\n1 BIRT", ansel + b"\r\n1 BIRT"),
            "Windows-1250": text.format("WINDOWS-1250", name).encode("cp1250"),
        }
        for label, data in files.items():
            with self.subTest(label):
                status, out, err = self.run_cli("parse", self.write("a.ged", data))
                self.assertEqual(status, 0, err)
                self.assertEqual(json.loads(out)["individuals"]["@I1@"]["name"], "Ren\u00e9 M\u00fcller Dvo\u0159\u00e1k")

    def test_the_code_pages_programs_write_are_read(self):
        name = "Ren\u00e9 /M\u00fcller/"
        for label, codec in (("ANSI", "cp1252"), ("IBMPC", "cp437"), ("MACINTOSH", "mac_roman")):
            with self.subTest(label):
                path = self.write("a.ged", (HEAD + DEAD + "0 TRLR\n").format(label, name).encode(codec))
                status, out, err = self.run_cli("parse", path)
                self.assertEqual(status, 0, err)
                self.assertEqual(json.loads(out)["individuals"]["@I1@"]["name"], "Ren\u00e9 M\u00fcller")

    def test_ansel_letters_and_accents(self):
        from open_genealogy import gedcom

        data = b"0 HEAD\n1 CHAR ANSEL\n0 @I1@ INDI\n1 NAME \xa1\xe2od\xe2z Preu\xcfen \xa5gir \xb2st \xeats\xeaa \xf0co \xb8\n0 TRLR\n"
        expected = "\u0141\u00f3d\u017a Preu\u00dfen \u00c6gir \u00f8st t\u030as\u00e5 \u00e7o \u0131"
        self.assertIn(f"1 NAME {expected}\n", gedcom.decode_gedcom(data))
        # The well-known test file TGC551.ged has these.
        self.assertIn(
            "NOTE \u25a1 \u25a0 (e) (o)",
            gedcom.decode_gedcom(b"0 HEAD\n1 CHAR ANSEL\n1 NOTE \xbe \xbf (\xcd) (\xce)\n0 TRLR\n"),
        )

    def test_a_wrong_label_is_an_error_and_not_another_name(self):
        for label, name in (
            ("ANSEL", b"Ren\xe9 /Quill/"),
            ("ANSEL", b"\x93Ren\x94 /Quill/"),
            ("ANSEL", b"Eva /MART\xcdNEZ/"),
            ("ANSEL", b"Ren" + b"\xe2\xf2" * 5 + b"e /Quill/"),  # ten accents on one letter
            ("UTF-8", b"Ren\xe9 /Quill/"),
        ):
            with self.subTest(label=label, name=name):
                data = (HEAD + DEAD).format(label, "@").encode("ascii").replace(b"@\n1 BIRT", name + b"\n1 BIRT")
                status, out, err = self.run_cli("parse", self.write("a.ged", data))
                self.assertEqual((status, out), (1, ""))
                self.assertIn("Save it as UTF-8", json.loads(err)["error"])

    def test_output_does_not_depend_on_the_system_code_page(self):
        path = self.write("a.ged", (HEAD + DEAD + "0 TRLR\n").format("UTF-8", "\u0141ukasz /\u738b/"))
        for argv in (("parse", path), ("ahnentafel", path, "@I1@", "--format", "markdown")):
            with self.subTest(argv[0]):
                raw = io.BytesIO()
                with redirect_stdout(io.TextIOWrapper(raw, encoding="cp1252", write_through=True)) as stdout:
                    self.assertEqual(cli.main(argv), 0)
                    stdout.flush()
                    self.assertIn("\u0141ukasz \u738b", raw.getvalue().decode("utf-8"))


class CommandLineTests(CliCase):
    def setUp(self):
        super().setUp()
        self.ged = self.write("family.ged", HEAD.format("UTF-8") + DEAD.format("Edmund /Quill/") + LIVING + "0 TRLR\n")

    def test_the_json_flag_works_where_the_readme_puts_it(self):
        for argv in (("parse", self.ged, "--json"), ("archives", "list", "--json"), ("--json", "parse", self.ged)):
            with self.subTest(argv):
                status, out, err = self.run_cli(*argv)
                self.assertEqual(status, 0, err)
                json.loads(out)

    def test_the_living_cutoff_cannot_be_used_to_unmask_people(self):
        page = str(self.root / "atlas.html")
        for years in ("0", "11", "109"):
            with self.subTest(years):
                status, out, _ = self.run_cli("export-atlas", self.ged, "-o", page, "--living-cutoff", years)
                self.assertEqual((status, out), (2, ""))
                self.assertFalse(Path(page).exists())
                self.assertEqual(self.run_cli("vault-validate", str(self.root), "--living-cutoff", years)[0], 2)
        self.assertEqual(self.run_cli("export-atlas", self.ged, "-o", page, "--living-cutoff", "111")[0], 0)
        self.assertNotIn("Tamsin", Path(page).read_text(encoding="utf-8"))

    def test_the_atlas_never_replaces_the_file_it_is_made_from(self):
        before = Path(self.ged).read_bytes()
        status, out, err = self.run_cli("export-atlas", self.ged, "--output", str(self.root / "." / "family.ged"))
        self.assertEqual(Path(self.ged).read_bytes(), before)
        self.assertEqual((status, out), (1, ""))
        self.assertIn("--output", json.loads(err)["error"])

    def test_an_unknown_person_is_a_failure(self):
        for command in ("trace", "ahnentafel"):
            with self.subTest(command):
                status, out, err = self.run_cli(command, self.ged, "@I9@")
                self.assertEqual((status, out), (1, ""))
                self.assertIn("@I9@", json.loads(err)["error"])

    def test_a_file_without_people_is_a_failure(self):
        page = str(self.root / "atlas.html")
        for name, content in (("page.ged", "<html><body>Sign in</body></html>"), ("empty.ged", "")):
            path = self.write(name, content)
            for argv in (("search", path, "Quill"), ("diff", path, self.ged), ("export-atlas", path, "-o", page)):
                with self.subTest(name=name, command=argv[0]):
                    status, out, err = self.run_cli(*argv)
                    self.assertEqual((status, out), (1, ""))
                    self.assertIn(name, json.loads(err)["error"])
        self.assertFalse(Path(page).exists())

    def test_results_from_a_damaged_file_say_so(self):
        path = self.write("cut.ged", HEAD.format("UTF-8") + DEAD.format("Edmund /Quill/") + "0 @I2")
        page = str(self.root / "atlas.html")
        for argv in (
            ("search", path, "Quill"),
            ("trace", path, "@I1@"),
            ("diff", self.ged, path),
            ("export-atlas", path, "-o", page),
        ):
            with self.subTest(argv[0]):
                status, out, err = self.run_cli(*argv)
                self.assertEqual(status, 0, err)
                self.assertGreater(json.loads(out)["parser_warning_count"], 0)
        self.assertIn("could not be read", self.run_cli("ahnentafel", path, "@I1@", "--format", "markdown")[1])
        self.assertNotIn("parser_warning_count", self.run_cli("search", self.ged, "Quill")[1])

    def test_a_wrong_field_name_in_a_json_file_is_an_error(self):
        claim = {"author_id": "a", "status": "verified", "basis": "primary_record", "citations": ["S1"]}
        packet = {"verifier_id": "b", "blind": True, "verdict": "confirm", "checked_citations": ["S1"]}

        def run(command, data):
            return self.run_cli(command, self.write("in.json", json.dumps(data).encode()))

        for command, name, data in (
            (
                "epistemic-check",
                "disagreements",
                {"claim": claim, "verifier_packet": packet | {"disagreements": ["another father"]}},
            ),
            (
                "epistemic-check",
                "discrepancies",
                {"claim": claim, "verifier_packet": packet, "discrepancies": ["another father"]},
            ),
            ("epistemic-check", "verifier", claim | {"verifier": packet}),
            ("disambiguate-check", "born", {"candidate_a": {"born": 1850}, "candidate_b": {"birth_year": 1900}}),
            ("coverage-report", "results", {"entries": [{"status": "exhausted", "results": 3}]}),
            ("gps", "search_log", {"subject": "Who was he?", "search_log": []}),
        ):
            with self.subTest(command=command, name=name):
                status, out, err = run(command, data)
                self.assertEqual((status, out), (1, ""))
                self.assertIn(f"unknown fields ['{name}']", json.loads(err)["error"])
        for data in ({"claim": claim, "verifier_packet": packet}, claim | {"verifier_packet": packet}):
            self.assertTrue(json.loads(run("epistemic-check", data)[1])["accepted"])

    def test_strict_turns_a_reported_problem_into_exit_code_3(self):
        tree = HEAD.format("UTF-8") + DEAD.format("Ann /Example/") + "1 SOUR @S1@\n{}0 TRLR\n"
        source = "0 @S1@ SOUR\n1 TITL Register\n"
        note = "---\nid: P1\ntype: person\nname: Ann\nbirth_year: 1850\nsources: [S1]\n---\n"
        (self.root / "empty").mkdir()
        (self.root / "vault").mkdir()
        self.write("vault/P1.md", note)
        self.write("vault/S1.md", "---\nid: S1\ntype: source\n---\n")
        claim = {"status": "verified", "basis": "primary_record", "citations": ["1850 census, p. 1"], "author_id": "a"}
        packet = {"verifier_id": "b", "blind": True, "verdict": "confirm", "checked_citations": claim["citations"]}
        pair = {"candidate_a": {"birth_year": 1850}, "candidate_b": {"birth_year": 1900}, "matching_facts": ["wife", "farm"]}
        cases = {  # command: (without a problem, with one)
            "validate": [
                (self.write("good.ged", tree.format(source)),),
                (self.write("bad.ged", tree.format("").replace("1920", "1820")),),
            ],
            "vault-validate": [(str(self.root / "vault"),), (str(self.root / "empty"),)],
            "pii-scan": [
                (self.write("clean.txt", "nothing here"),),
                (self.write("mail.txt", "write to t.quill@mail.tulsa.test"),),
            ],
            "epistemic-check": [
                (self.write("c1.json", json.dumps(claim)),),
                (self.write("c2.json", json.dumps(claim | {"citations": []})),),
            ],
            "disambiguate-check": [
                (self.write("d1.json", json.dumps(pair | {"ruling": "distinct"})),),
                (self.write("d2.json", json.dumps(pair | {"ruling": "same_person"})),),
            ],
        }
        cases["pii-scan"].append((self.write("scan.pdf", b"%PDF-1.7\x00"),))  # not read, so not known to be clean
        cases["epistemic-check"].append(
            (self.write("c3.json", json.dumps(claim | {"verifier_packet": packet | {"verdict": "dispute"}})),)
        )
        for command, (good, *bad) in cases.items():
            for args, expected in ((good, 0), *((args, 3) for args in bad)):
                with self.subTest(command=command, args=args):
                    loose, strict = self.run_cli(command, *args), self.run_cli(command, *args, "--strict")
                    self.assertEqual((loose[0], strict[0]), (0, expected), strict)
                    self.assertEqual(strict[1:], loose[1:])  # the answer is the same
        confirmed = self.write("c4.json", json.dumps(claim | {"verifier_packet": packet}))
        self.assertEqual(self.run_cli("epistemic-check", confirmed, "--strict")[0], 0)
        self.assertEqual(self.run_cli("validate", str(self.root / "none.ged"), "--strict")[0], 1)  # failed, not found
        self.assertEqual(self.run_cli("date", "1850", "--strict")[0], 2)

    def test_deeply_nested_json_is_an_error_message(self):
        path = self.write("claim.json", "[" * 200_000)
        status, out, err = self.run_cli("epistemic-check", path)
        self.assertEqual((status, out), (1, ""))
        self.assertFalse(json.loads(err)["ok"])


if __name__ == "__main__":
    unittest.main()
