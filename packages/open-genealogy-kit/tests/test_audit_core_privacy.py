"""Living people whom an unusual record, date, name or link used to reveal."""

from __future__ import annotations

import json
import unicodedata
import unittest
from typing import Any

from open_genealogy.ahnentafel import build_ahnentafel_tracker
from open_genealogy.atlas import build_atlas_payload
from open_genealogy.gedcom import (
    MAX_PARSE_WARNINGS,
    GedcomTree,
    diff_trees,
    parse_gedcom,
    resolve_xref,
    search_people,
    trace_lineage,
    validate_gedcom,
)
from open_genealogy import privacy as privacy_module
from open_genealogy.privacy import _LivingNameScrubber, is_likely_living, redact_tree

REFERENCE_YEAR = 2026


def parse(*lines: str, version: str = "5.5.1") -> GedcomTree:
    return parse_gedcom("\n".join(["0 HEAD", "1 GEDC", f"2 VERS {version}", *lines, "0 TRLR"]))


def redacted(*lines: str, version: str = "5.5.1") -> dict[str, Any]:
    return redact_tree(parse(*lines, version=version), reference_year=REFERENCE_YEAR)


class EvidenceTests(unittest.TestCase):
    """Records of people who may be alive, although the file looks as if it said otherwise."""

    def assert_hidden(self, *events: str, version: str = "5.5.1") -> None:
        with self.subTest(events=events):
            out = redacted("0 @I1@ INDI", "1 NAME Tamsin /Quill/", *events, version=version)
            self.assertTrue(out["individuals"]["@I1@"]["redacted"])
            self.assertNotIn("Quill", json.dumps(out))

    def test_death_records_that_assert_no_death(self) -> None:
        self.assert_hidden("1 DEAT", "2 SOUR @S1@")
        self.assert_hidden("1 BURI", "2 SOUR @S1@")
        for date in ("AFT 2015", "(living)", "LIVING", "2075"):
            self.assert_hidden("1 BIRT", "2 DATE 1960", "1 DEAT", f"2 DATE {date}")
        self.assert_hidden("1 BIRT", "2 DATE 1960", "1 DEAT", "2 PLAC Living")

    def test_birth_dates_that_only_look_old(self) -> None:
        for date in (
            "@#DHIJRI@ 12 RAJAB 1410",
            "@#DHIJRI@ 1410",
            "@#DJALALI@ 1369",
            "@#DUNKNOWN@ 1410",
            "@#DROMAN@ 1410",
            "_HIJRI 1410",
            "@#DHEBREW@ 750",
            "0000",
            "0001",
            "199?",
            "199-",
            "199",
            "AFT. 1900",
            "AFT.1900",
            "> 1900",
            "1900+",
            "SINCE 1900",
            "1900 OR LATER",
            "BET 1900",
            "BET 1900 AND ?",
            "FROM 1900 TO PRESENT",
            "NOT BEFORE 1900",
        ):
            self.assert_hidden("1 BIRT", f"2 DATE {date}")

    def test_statements_that_somebody_is_alive_or_private(self) -> None:
        for line in ("1 RESN privacy", "1 RESN confidential", "1 RESN private", "1 DEAT N", "1 _LIVING Y"):
            self.assert_hidden(line, "1 BIRT", "2 DATE 1914")
        self.assert_hidden("1 NO DEAT", "1 BIRT", "2 DATE 1914", version="7.0")
        self.assert_hidden("1 RESN privacy", "1 BIRT", "2 DATE 1850", "1 DEAT Y")

    def test_contradicting_dates_count_as_no_evidence(self) -> None:
        self.assert_hidden("1 BIRT", "2 DATE AFT 1900", "1 DEAT", "2 DATE AFT 1850")
        self.assert_hidden("1 BIRT", "2 DATE 1995", "2 DATE 1850")
        self.assertTrue(is_likely_living({"death_year": 2075}, reference_year=REFERENCE_YEAR))

    def test_a_death_that_the_file_contradicts_proves_nothing(self) -> None:
        """Two namesakes merged into one record, or a death filed under the wrong person."""
        self.assert_hidden("1 BIRT", "2 DATE 1995", "1 DEAT", "2 DATE 1901", "2 PLAC Kent")
        self.assert_hidden("1 BIRT", "2 DATE 1850", "1 BIRT", "2 DATE 1995", "1 DEAT", "2 DATE 1901")
        self.assert_hidden("1 BIRT", "2 DATE 1960", "1 DEAT", "2 DATE 2001", "1 RESI", "2 DATE 2020")
        self.assert_hidden("1 DEAT", "2 DATE 2001", "0 @F1@ FAM", "1 WIFE @I1@", "1 MARR", "2 DATE 2019")
        self.assertTrue(is_likely_living({"birth_year": 1995, "death_year": 1901}, reference_year=REFERENCE_YEAR))

    def test_control_deaths_that_small_errors_do_not_make_doubtful(self) -> None:
        child = ("0 @F1@ FAM", "1 HUSB @I1@", "1 CHIL @I2@", "0 @I2@ INDI", "1 BIRT")
        for lines in (
            ("1 DEAT", "2 DATE 1950", *child, "2 DATE 1995"),  # a step-child or a wrong link
            ("1 DEAT", "2 DATE 1850", "1 RESI", "2 DATE 1855"),  # wrong, but nobody of that time is alive
            ("1 DEAT", "2 DATE 1950", "1 RESI", "2 DATE 1951"),
            ("1 BIRT", "2 DATE BET 1890 AND 1995", "1 DEAT", "2 DATE 1901"),
            ("1 BIRT", "2 DATE BEF 1995", "1 DEAT", "2 DATE 1901"),
            ("1 BIRT", "2 DATE 1995", "1 DEAT Y"),
        ):
            with self.subTest(lines=lines):
                out = redacted("0 @I1@ INDI", "1 NAME Edgar /Quill/", *lines)
                self.assertEqual(out["individuals"]["@I1@"]["name"], "Edgar Quill")

    def test_a_birth_year_that_the_file_contradicts_proves_nothing(self) -> None:
        """Born "1896", but seen alive long after 2006: a typing error for 1996."""
        family = ("0 @F1@ FAM", "1 WIFE @I1@", "1 CHIL @I2@")
        for label, own, others in (
            ("residence", ("1 RESI", "2 DATE 2024"), ()),
            ("still alive in 2015", ("1 DEAT", "2 DATE AFT 2015"), ()),
            ("marriage", (), (*family, "1 MARR", "2 DATE 2019")),
            ("child", (), (*family, "0 @I2@ INDI", "1 BIRT", "2 DATE 2020")),
        ):
            with self.subTest(label):
                tree = parse(
                    "0 @I1@ INDI", "1 NAME Tamsin /Quill/", "1 BIRT", "2 DATE 4 MAY 1896", "2 PLAC Tulsa", *own, *others
                )
                reports = [
                    redact_tree(tree, reference_year=REFERENCE_YEAR),
                    validate_gedcom(tree, reference_year=REFERENCE_YEAR),
                    trace_lineage(tree, "@I1@", direction="both", reference_year=REFERENCE_YEAR),
                    search_people(tree, "Quill", reference_year=REFERENCE_YEAR)["matches"],
                    diff_trees(tree, tree, reference_year=REFERENCE_YEAR),
                ]
                self.assertNotRegex(json.dumps(reports), "Tamsin|1896|Tulsa")

    def test_the_same_checks_work_on_records_made_by_hand(self) -> None:
        """A plain dict has no ``date_parsed``, which the parser adds to every date."""
        for person in (
            {"birth": {"date": "1995"}, "death": {"date": "1901"}},
            {"birth": {"year": 1995}, "death": {"year": 1901}},
            {"birth": {"date": "1896"}, "events": [{"tag": "RESI", "date": "2020"}]},
        ):
            with self.subTest(person=person):
                self.assertTrue(is_likely_living(person, reference_year=REFERENCE_YEAR))
        self.assertFalse(
            is_likely_living({"birth": {"date": "1850"}, "death": {"date": "1901"}}, reference_year=REFERENCE_YEAR)
        )

    def test_control_an_old_birth_year_that_fits_the_file_still_counts(self) -> None:
        out = redacted(
            *("0 @I1@ INDI", "1 NAME Edgar /Quill/", "1 BIRT", "2 DATE 1850", "1 RESI", "2 DATE 1920", "1 WILL", "2 DATE 1985"),
            *("0 @F1@ FAM", "1 HUSB @I1@", "1 CHIL @I2@", "1 MARR", "2 DATE 1875", "0 @I2@ INDI", "1 BIRT", "2 DATE 1880"),
        )
        self.assertEqual(out["individuals"]["@I1@"]["name"], "Edgar Quill")

    def test_a_reference_year_in_the_future_reveals_nobody(self) -> None:
        self.assertTrue(is_likely_living({"birth_year": 1995}, reference_year=20226))

    def test_an_old_hebrew_birth_year_is_recognised(self) -> None:
        out = redacted("0 @I1@ INDI", "1 NAME Edgar /Quill/", "1 BIRT", "2 DATE @#DHEBREW@ 5600")  # 1839/40
        self.assertFalse(out["individuals"]["@I1@"]["redacted"])


def export(
    living: str = "1 NAME Tamsin Rose /Quill/",
    father: tuple[str, ...] = (),
    unrelated: tuple[str, ...] = (),
    family: tuple[str, ...] = (),
    sources: tuple[str, ...] = (),
) -> str:
    """JSON of a redacted tree: Edgar Quill and Ada Stroud (dead), their living child, and the unrelated dead Zed Faraway."""
    out = redacted(
        *("0 @D1@ INDI", "1 NAME Edgar /Quill/", "1 BIRT", "2 DATE 1930", "1 DEAT", "2 DATE 2001", "1 FAMS @F1@", *father),
        *("0 @D2@ INDI", "1 NAME Ada /Stroud/", "1 DEAT Y", "1 FAMS @F1@"),
        *("0 @D3@ INDI", "1 NAME Zed /Faraway/", "1 DEAT Y", *unrelated),
        *("0 @L1@ INDI", living, "1 BIRT", "2 DATE 12 MAY 1995", "1 FAMC @F1@"),
        *("0 @F1@ FAM", "1 HUSB @D1@", "1 WIFE @D2@", "1 CHIL @L1@", *family),
        *sources,
    )
    return unicodedata.normalize("NFC", json.dumps(out, ensure_ascii=False))


class FreeTextTests(unittest.TestCase):
    def test_every_text_field_that_names_a_living_person_is_withheld(self) -> None:
        letters = ("0 @S1@ SOUR", "1 TITL Letters of Tamsin Rose Quill, Tulsa", "1 AUTH Tamsin Rose Quill, Tulsa")
        certificate = ("0 @S1@ SOUR", "1 TITL Birth certificate, 12 May 1995, Tulsa")
        for label, case in {
            "short name": {"father": ("1 NOTE Father of Tamsin Quill of Tulsa.",)},
            "surname first": {"father": ("1 NOTE Children: Quill, Tamsin Rose, Tulsa.",)},
            "wrapped over lines": {"father": ("1 NOTE Father of Tamsin", "2 CONT Rose Quill of Tulsa.")},
            "given name of a child": {"father": ("1 NOTE Survived by his daughter Tamsin of Tulsa.",)},
            "details beside the name": {"father": ("1 NOTE Tamsin Rose Quill, b. 12 May 1995. She lives in Tulsa.",)},
            "event note": {"father": ("1 BURI", "2 PLAC Oak Cemetery", "2 NOTE Plot bought by Tamsin Rose Quill, Tulsa")},
            "place": {"father": ("1 RESI", "2 PLAC Home of Tamsin Rose Quill, Tulsa")},
            "event value": {"father": ("1 EVEN Moved in with Tamsin Rose Quill, Tulsa",)},
            "inline source": {"father": ("1 SOUR Interview with Tamsin Rose Quill, Tulsa",)},
            "file name": {"father": ("1 OBJE tamsin rose quill tulsa.jpg",)},
            "kind of parents": {"unrelated": ("1 FAMC @F9@", "2 PEDI adopted by Tamsin Rose Quill, Tulsa")},
            "text instead of a child": {"family": ("1 CHIL Tamsin Rose Quill, Tulsa",)},
            "text instead of parents": {"unrelated": ("1 FAMC parents of Tamsin Rose Quill, Tulsa", "2 PEDI adopted")},
            "sex": {"unrelated": ("1 SEX F, sister of Tamsin Rose Quill, Tulsa",)},
            "restriction": {"unrelated": ("1 RESN ask Tamsin Rose Quill, Tulsa",)},
            "restriction of an event": {"father": ("1 EVEN Trial", "2 RESN confidential, see the files in Tulsa")},
            "restriction of a family": {"family": ("1 RESN privacy: adopted in Tulsa",)},
            "restriction of a source": {
                "father": ("1 SOUR @S1@",),
                "sources": ("0 @S1@ SOUR", "1 RESN confidential, see the files in Tulsa"),
            },
            "restriction of a source nobody else cites": {
                "living": "1 NAME Tamsin Rose /Quill/\n1 SOUR @S1@",
                "sources": (*certificate, "1 RESN ask in Tulsa"),
            },
            "event value cut inside the name": {"unrelated": ("1 EVEN Moved in with Tamsin Qu", "2 CONC ill, Tulsa")},
            "inline source cut inside the name": {"unrelated": ("1 SOUR Interview with Tamsin Qu", "2 CONC ill, Tulsa")},
            "file name as GEDCOM 7 writes it": {"unrelated": ("1 OBJE", "2 FILE media/Tamsin%20Rose%20Quill%20Tulsa.jpg")},
            "file name cut inside the name": {"unrelated": ("1 OBJE", "2 FILE tulsa/tamsin qu", "3 CONC ill.jpg")},
            "e-mail address": {"unrelated": ("1 NOTE Ask t.q@mail.tulsa.test for the letter",)},
            "marriage note": {"family": ("1 MARR", "2 DATE 1960", "2 NOTE Witness: Tamsin Rose Quill of Tulsa")},
            "family source": {"family": ("1 SOUR Letter from Tamsin Rose Quill, Tulsa",)},
            "family source without the name": {
                "family": ("1 SOUR Interview with their daughter, Tulsa", "1 MARR", "2 SOUR Told by their daughter in Tulsa")
            },
            "source record": {"father": ("1 SOUR @S1@",), "sources": letters},
            "source record nobody else cites": {"living": "1 NAME Tamsin Rose /Quill/\n1 SOUR @S1@", "sources": certificate},
            "a private name": {
                "living": "1 NAME Tamsin Rose /Quill/\n2 RESN privacy",
                "father": ("1 NOTE Father of Tamsin Quill of Tulsa.",),
            },
        }.items():
            with self.subTest(label):
                self.assertNotRegex(export(**case), r"(?i)tamsin|tulsa|1995")

    def test_a_source_is_shown_only_when_a_visible_record_cites_it(self) -> None:
        certificate = ("0 @S1@ SOUR", "1 TITL Certificate, 12 May 1995, Tulsa")
        living = "1 NAME Tamsin Rose /Quill/"
        weddings = ("0 @F2@ FAM", "1 WIFE @L1@", "1 MARR", "2 DATE 1 JUN 2015", "1 MARR", "2 DATE 3 JUN 2015", "2 SOUR @S1@")
        for label, case in {
            "a second wedding": {"living": f"{living}\n1 FAMS @F2@", "sources": weddings},
            "the note of a citation": {"living": f"{living}\n1 SOUR @S2@\n2 NOTE see also\n3 SOUR @S1@"},
            "a burial that did not happen": {"living": f"{living}\n1 BURI N\n2 SOUR @S1@"},
            "a shared note": {"living": f"{living}\n1 NOTE @N1@", "sources": ("0 @N1@ NOTE An interview", "1 SOUR @S1@")},
            "the line of the living child": {"family": ("2 SOUR @S1@",)},
            "a vendor line below it": {"family": ("2 _FREL Natural", "3 SOUR @S1@")},
            "a child without a pointer": {"family": ("1 CHIL a girl", "2 SOUR @S1@")},
            "the line of a living godchild": {"father": ("1 ASSO @L1@", "2 RELA godfather", "2 SOUR @S1@")},
            "the line of a living witness": {"father": ("1 RESI", "2 PLAC Kent", "2 _SHAR @L1@ Y", "3 SOUR @S1@")},
            "a private fact": {"father": ("1 EDUC Law", "2 RESN confidential", "2 SOUR @S1@")},
            "a private event": {"father": ("1 RESI", "2 PLAC Kent", "2 _PRIVATE Y", "2 SOUR @S1@")},
            "a private second wedding": {"family": ("1 MARR", "2 DATE 1950", "1 MARR", "2 RESN privacy", "2 SOUR @S1@")},
            "nothing that we can see": {},
        }.items():
            with self.subTest(cited_by=label):
                self.assertNotIn("Tulsa", export(**{**case, "sources": (*case.get("sources", ()), *certificate)}))
        for label, case in {
            "a second wedding of the dead": {"family": ("1 MARR", "2 DATE 1950", "1 MARR", "2 DATE 1951", "2 SOUR @S1@")},
            "the note of a citation": {"father": ("1 SOUR @S2@", "2 NOTE see also", "3 SOUR @S1@")},
            "a fact": {"father": ("1 EDUC Law", "2 SOUR @S1@")},
            "the family": {"family": ("1 SOUR @S1@",)},
        }.items():
            with self.subTest(control=label):
                self.assertIn("Tulsa", export(**case, sources=certificate))

    def test_lines_marked_private_are_withheld(self) -> None:
        """GEDCOM has ``RESN`` for records and events only, but webtrees offers it for every line."""
        family, source = ("0 @F1@ FAM", "1 HUSB @I1@"), ("1 SOUR @S1@", "0 @S1@ SOUR")
        for label, lines in {
            "note": ("1 NOTE Zebulon", "2 {}"),
            "picture": ("1 OBJE", "2 FILE Zebulon.jpg", "2 {}"),
            "id": ("1 EXID Zebulon", "2 {}"),
            "name": ("1 NAME Zebulon /Quill/", "2 {}"),
            "nickname": ("1 NAME Edgar /Quill/", "2 NICK Zebulon", "3 {}"),
            "text as a source": ("1 SOUR Zebulon", "2 {}"),
            "place of an event": ("1 RESI Y", "2 PLAC Zebulon", "3 {}"),
            "note of a family": (*family, "1 NOTE Zebulon", "2 {}"),
            "marriage": (*family, "1 MARR", "2 PLAC Zebulon", "2 {}"),
            "source record": (*source, "1 TITL Zebulon", "1 {}"),
            "title of a source record": (*source, "1 TITL Zebulon", "2 {}"),
        }.items():
            for mark, is_private in (("RESN confidential", True), ("_PRIVATE Y", True), ("RESN locked", False)):
                with self.subTest(label, mark=mark):
                    tree = parse("0 @I1@ INDI", "1 DEAT Y", *(line.format(mark) for line in lines))
                    self.assertIn("Zebulon", json.dumps(tree.to_dict()))
                    self.assertEqual("Zebulon" in json.dumps(redact_tree(tree, reference_year=REFERENCE_YEAR)), not is_private)

    def test_a_dead_person_whose_only_name_is_private_has_none(self) -> None:
        name = ("0 @I1@ INDI", "1 DEAT Y", "1 NAME Edgar /Quill/", "2 RESN confidential")
        self.assertEqual(redacted(*name)["individuals"]["@I1@"]["name"], "Private")
        self.assertEqual(redacted(*name, "1 NAME Edgar /Marlow/")["individuals"]["@I1@"]["name"], "Edgar Marlow")

    def test_a_living_name_is_found_however_it_is_written(self) -> None:
        for living, note in (
            ("Tamsin Rose /Quill/", "Tamsin Quill of Tulsa"),
            ("Tamsin /Quill/", "T. Quill of Tulsa"),
            ("Eva /Quill/", "Quill, E., Tulsa"),  # an initial that also fits the dead father Edgar
            ("Tamsin /Quill/", "see TamsinQuill Tulsa.jpg"),
            ("Tamsin /Quill/", "see tamsinquill Tulsa.jpg"),
            ("Tamsin /Quill/", "see EdgarAndTamsinQuillWedding Tulsa.jpg"),
            ("Tamsin /van der Berg/", "see TamsinVanDerBerg Tulsa.jpg"),
            ("Tamsin /van der Berg/", "Tamsin Vanderberg of Tulsa"),
            ("Tamsin /McDonald/", "Tamsin Mc Donald of Tulsa"),
            ("Tamsin /O'Dell/", "Tamsin ODell of Tulsa"),
            ("Tamsin /ODell/", "O'Dell, Tamsin: Tulsa"),
            ("Tamsin /Quill/", "<b>Tamsin</b>&nbsp;<i>Quill</i> of Tulsa"),
            ("Tamsin /O'Dell/", "Tamsin O\u2019Dell of Tulsa"),
            ("Dr. Tamsin /Quill/ PhD", "Tamsin Quill of Tulsa"),
            ("Al /Ko/", "Al Ko of Tulsa"),
            ("Zo\u00eb /Quill/", unicodedata.normalize("NFD", "Zo\u00eb Quill of Tulsa")),
            ("\u5c0f\u660e /\u738b/", "\u738b\u5c0f\u660e Tulsa"),
            ("Katherine /Quill/", "Kate Quill of Tulsa"),
            ("Katherine /Quill/", "Quill, Katie: Tulsa"),
            ("Robert /Quill/", "Photo: Bob Quill, Tulsa"),
            ("Robert /Quill/", "see BobQuill2019 Tulsa.jpg"),
            ("Tamsin /Quill/", "see TQuill Tulsa.jpg"),
            ("Robert /Le Roux/", "see BobLeRoux Tulsa.jpg"),
            ("Mike /Quill/", "Michael Quill of Tulsa"),
            ("Edward /Quill/", "Ed Quill of Tulsa"),
            ("Tamsin /M\u00fcller/", "Tamsin Mueller of Tulsa"),
            ("Tamsin /Mueller/", "Tamsin M\u00fcller of Tulsa"),
            ("Tamsin /GRO\u1e9eMANN/", "Tamsin Gro\u00dfmann of Tulsa"),
            ("Tamsin /Bj\u01ffrnsen/", "Tamsin Bjornsen of Tulsa"),
            ("Tamsin /O'Dell/", "Tamsin O\u02bcDell of Tulsa"),
            ("Leilani /Ka\u02bbahumanu/", "Leilani Kaahumanu of Tulsa"),
            ("K\u0254fi /T\u028bshka/", "Kofi Tvshka of Tulsa"),
            ("Tamsin /Quill/", "Tamsin Quills Tochter wohnt in Tulsa."),
            ("Anna /Kowalska/", "Matka Anny Kowalskiej, Tulsa."),
            ("Tamsin /Quill/", "Tamsin Quil of Tulsa"),  # misspelled
            ("Tamsin /Smith/", "Tamsin Smyth of Tulsa"),
            ("Tamsin /Harrow/", "Tamsin Quill of Tulsa"),  # father's surname
            ("Tamsin /Harrow/", "Tamsin Stroud of Tulsa"),  # mother's surname
            ("Tamsin //", "Tamsin Quill of Tulsa"),
            ("Margaret /Harrow/\n2 NICK Tam", "Tam Harrow of Tulsa"),
            ("Margaret /Harrow/\n2 _MARNM Dell", "Margaret Dell of Tulsa"),
            ("J\u00f6rg /M\u00fcller/", "https://x.test/J%C3%B6rg%20M%C3%BCller/Tulsa"),
            ("J\u00f6rg /M\u00fcller/", "https://x.test/J%F6rg%20M%FCller/Tulsa"),
            ("Tamsin /Quill/", "https://x.test/?q.givenName=Tamsin&q.surname=Quill&q.place=Tulsa"),
            ("Tamsin /Quill/", "https://x.test/index.php?Tamsin+Quill&Tulsa"),
            ("Tamsin /Quill/", "First name(s): Tamsin\n2 CONT Last name: Quill\n2 CONT Place: Tulsa"),
            ("Tamsin /Quill/", "Surname: Quill\n2 CONT Given names: Tamsin Rose\n2 CONT Place: Tulsa"),
            ("J\u00f6rg /M\u00fcller/", "Vorname: J\u00f6rg, Nachname: M\u00fcller, Tulsa"),
            ("Tamsin /Quill/", "Tamsin;Quill;1995;Tulsa"),
            ("Tamsin /Quill/", '"Quill","Tamsin","Tulsa"'),
            ("Tamsin /Quill/", "Tamsin (b. 1995) Quill, Tulsa"),
            ("Tamsin /Quill/", "QUILL T, 5 Elm Street, Tulsa"),
            ("Tamsin /Quill/", "Quill T. in Tulsa"),
            ("Tamsin /Quill/", "Quill, Miss Tamsin, Tulsa"),
            ("Bob /Quill/", "Quill, B., Tulsa"),
            ("Tamsin /Quill/", "Tamsin\u00b7Quill, Tulsa"),
            ("Tamsin /Quill/", "T a m s i n  Q u i l l, Tulsa"),
            ("Tamsin /Quill/", "the house of Tam-\n2 CONT sin Quill in Tulsa"),
            ("Tamsin /Quill/", "<b>T</b>amsin <b>Q</b>uill, Tulsa"),
            ("J\u00f6rg /M\u00fcller/", "J\u00c3\u00b6rg M\u00c3\u00bcller, Tulsa"),  # UTF-8 read as Windows-1252
            ("J\u00c3\u00b6rg /M\u00c3\u00bcller/", "J\u00f6rg M\u00fcller, Tulsa"),
            ("J?rg /M?ller/", "M?ller, J?rg, Tulsa"),
        ):
            with self.subTest(living=living, note=note):
                self.assertNotIn("Tulsa", export(f"1 NAME {living}", unrelated=(f"1 NOTE {note}",)))

    def test_a_living_name_filed_under_another_tag(self) -> None:
        tags = "ALIA NICK _ADPN _AKA _AKAN _BIRN _CENN _FARN _GERN _HEBN _INDN _MARN _MARNM _OTHN _RELN _SHON _SLDN _SOMENAME"
        for tag in tags.split():
            for level in (1, 2):
                with self.subTest(tag=tag, level=level):
                    living = f"1 NAME Tamsin /Quill/\n{level} {tag} Wilma /Zander/"
                    self.assertNotIn("Tulsa", export(living, unrelated=("1 NOTE Wilma Zander of Tulsa",)))
        for living in (
            "2 ROMN\n3 GIVN Wilma\n3 SURN Zander",
            "2 _AKA Wilma Zander",
            "2 _BIRN Zander\n2 _AKA Wilma",
            "1 EVEN Wilma Zander\n2 TYPE Name change",
        ):
            with self.subTest(living):
                self.assertNotIn(
                    "Tulsa", export(f"1 NAME Wilma /Quill/\n{living}", unrelated=("1 NOTE Wilma Zander of Tulsa",))
                )

    def test_the_survivors_of_a_recent_death_are_withheld(self) -> None:
        """Obituaries name living people who have no record in the file."""

        def note(text: str, *life: str) -> str:
            return redacted("0 @D@ INDI", *life, *f"1 NOTE He was a baker. {text}".replace("\n", "\n2 CONT ").split("\n"))[
                "individuals"
            ]["@D@"]["notes"][0]

        recent = ("1 BIRT", "2 DATE 1930", "1 DEAT", "2 DATE 2015")
        for text in (
            "He is survived by his daughter Casey Rivera of Tulsa.",
            "Survivors include Casey Rivera, Tulsa.",
            "Survived by:\n- Casey Rivera\n- Drew Stone, Tulsa",
            "Casey Rivera of Tulsa survives him.",
            "He leaves a wife, Casey, in Tulsa.",
            "Er hinterl\u00e4sst seine Tochter Casey Rivera in Tulsa.",
            "In stiller Trauer: Casey Rivera, Tulsa",
        ):
            with self.subTest(text):
                self.assertNotRegex(note(text, *recent), "Casey|Drew|Tulsa")
        self.assertEqual(note("He is survived by Casey.", *recent), "He was a baker. [Living]")
        self.assertIn("Tulsa", note("He is survived by his wife Ann of Tulsa.", "1 DEAT", "2 DATE 1901"))
        for text in (
            "One of the survivors of the wreck, he lived in Tulsa.",
            "The only surviving photo is in Tulsa.",
            "He survived the war in Tulsa.",
        ):
            with self.subTest("control", text=text):
                self.assertIn("Tulsa", note(text, *recent))

    def test_a_living_person_in_a_record_without_an_id(self) -> None:
        out = redacted(
            "0 INDI",
            "1 NAME Tamsin /Quill/",
            "1 BIRT",
            "2 DATE 1995",
            "0 @D@ INDI",
            "1 DEAT Y",
            "1 NOTE Tamsin Quill of Tulsa",
            version="7.0",
        )
        self.assertEqual(out["privacy"]["redacted_count"], 1)
        self.assertEqual(out["individuals"]["@D@"]["notes"], ["[Living]"])

    def test_relatives_by_their_short_name_alone(self) -> None:
        for father in ("Edgar", "William"):
            with self.subTest(father=father):
                note = "1 NOTE Survived by his son Bill of Tulsa."
                self.assertNotIn("Tulsa", export("1 NAME William /Quill/", father=(f"1 NAME {father} /Quill/", note)))
        for note in ("Will proved in Tulsa.", "Eddie lived in Tulsa."):  # a testament, and the dead father Edward himself
            with self.subTest(note):
                self.assertIn(note, export("1 NAME William Edward /Quill/", father=("1 NAME Edward /Quill/", f"1 NOTE {note}")))

    def test_a_dead_namesake_is_no_excuse_for_an_address(self) -> None:
        """The father is a dead Edgar Quill. A text is about him when an old date stands beside the name and nothing recent follows."""
        for note in (
            "Edgar Quill, 1850 Elm Street, Tulsa",
            "Edgar Quill, Tulsa, 918-555-1850",
            "Edgar Quill, Marion, 1850 Tulsa Avenue",
            "Farm sold in 1888. <b>Edgar Quill</b>. Lives in Tulsa.",
            "In 1888 they sold it. Edgar Quill lives in Tulsa.",
            "Farm sold in 1888; Edgar Quill, Tulsa",
            "Farm sold in 1888\n2 CONT Edgar Quill, Tulsa",
            "Edgar Quill owns the farm built in 1888. He lives in Tulsa.",
            "Edgar Quill has the bible printed in 1888. He was born 4 May 1995 in Tulsa.",
            "Edgar Quill has the bible printed in 1888. Tulsa, OK 74103",
            "Edgar Quill (1850-1901) was the grandfather of Edgar Quill of Tulsa.",
            "In 1888 Edgar Quill bought the farm that Edgar Quill runs in Tulsa.",
            "Zora Stone (1850-1901), Edgar Quill, Tulsa",
            "Edgar Quill has the farm in Tulsa that was built in 1888.",
            "House of Edgar Quill in 1888, 12 Elm Street, Tulsa",
            "In 1888 Edgar Quill's house was built, 12 Elm Street, Tulsa",
            "In the 1880 census Edgar Quill of Tulsa found him.",
            "Edgar Quill, b. 1850 Elm Street, Tulsa",
        ):
            with self.subTest(note):
                self.assertNotIn("Tulsa", export("1 NAME Edgar /Quill/", unrelated=(f"1 NOTE {note}",)))
        for note in (
            "In 1888 {} came to Kent.",
            "{} (1850-1901) was a smith.",
            "The 1880 census lists {}.",
            "{}, d. 4 May 1901 in Kent",
        ):
            with self.subTest(note):
                self.assertIn(
                    note.format("[Living]"), export("1 NAME Edgar /Quill/", unrelated=(f"1 NOTE {note.format('Edgar Quill')}",))
                )

    def test_the_name_of_a_dead_person_that_a_living_one_goes_by_too(self) -> None:
        """Bob Quill lives, Robert Quill is dead: a text about "Robert Quill" today may be about Bob."""
        for living, dead in (("Bob", "Robert"), ("Robert", "Bob")):
            for note in (
                "{} Quill lives in Tulsa.",
                "{} Quill, phone 918-555-0101, Tulsa",
                "Quill, {}: born 4 May 1995 in Tulsa",
            ):
                with self.subTest(living=living, note=note):
                    out = export(
                        f"1 NAME {living} /Quill/",
                        father=(f"1 NAME {dead} /Quill/",),
                        unrelated=(f"1 NOTE {note.format(dead)}",),
                    )
                    self.assertNotIn("Tulsa", out)
            with self.subTest("control", living=living):
                note = f"Letter from {dead} Quill about the farm."
                self.assertIn(
                    note, export(f"1 NAME {living} /Quill/", father=(f"1 NAME {dead} /Quill/",), unrelated=(f"1 NOTE {note}",))
                )

    def test_control_text_about_the_dead_stays_readable(self) -> None:
        for living, note, kept in (
            ("Katherine /Quill/", "Margaret Quill died in 1890.", "Margaret Quill died in 1890."),
            ("Theodore /Quill/", "The Quill family came from Kent.", "The Quill family came from Kent."),
            ("Katherine /Quill/", "Kate Marsh was the midwife.", "Kate Marsh was the midwife."),
            ("April /Quill/", "Buried 12 April 1890.", "Buried 12 April 1890."),
            ("Mark /Quill/", "Married in the parish church.", "Married in the parish church."),
            ("Jo /Lie/", "Born in Joliet, Illinois.", "Born in Joliet, Illinois."),
            ("Alfred /Ways/", "He always lived in Kent.", "He always lived in Kent."),
            ("Joan /Doe/", "What did Joan do in Kent?", "What did Joan do in Kent?"),
            ("Edgar /Quill/", "Edgar Quill, born 4 May 1850, was a smith.", "[Living], born 4 May 1850, was a smith."),
            ("Eva /Quill/", "E. Quill in 1888 bought the farm.", "[Living] in 1888 bought the farm."),
            ("Anna /Quill/", "The farm of Quill. A mill stood there.", "The farm of Quill. A mill stood there."),
            ("Anna /Quill/", "See https://x.test/old%20farm in Kent.", "See https://x.test/old%20farm in Kent."),
        ):
            with self.subTest(living=living, note=note):
                self.assertIn(kept, export(f"1 NAME {living}", unrelated=(f"1 NOTE {note}",)))


class RecordAndFamilyTests(unittest.TestCase):
    DEAD_HUSBAND = ("0 @D1@ INDI", "1 NAME Edgar /Quill/", "1 DEAT", "2 DATE 2020", "1 FAMS @F1@")
    LIVING_WIFE = ("0 @L1@ INDI", "1 NAME Tamsin /Harrow/", "1 BIRT", "2 DATE 1995")

    def test_a_marriage_is_withheld_however_the_living_spouse_is_linked(self) -> None:
        marriage = ("1 MARR", "2 DATE 7 JUN 2015", "2 PLAC Tulsa")
        for label, wife, spouses in (
            ("only by her own FAMS", (*self.LIVING_WIFE, "1 FAMS @F1@"), ("1 HUSB @D1@",)),
            ("by the first of two HUSB lines", self.LIVING_WIFE, ("1 HUSB @L1@", "1 HUSB @D1@")),
        ):
            with self.subTest(label):
                family = redacted(*self.DEAD_HUSBAND, *wife, "0 @F1@ FAM", *spouses, *marriage)["families"]["@F1@"]
                self.assertIsNone(family["marriage"])
                self.assertTrue(family["redacted"])

    def test_family_notes_are_withheld_for_a_child_linked_only_by_famc(self) -> None:
        child = ("0 @L1@ INDI", "1 NAME Tamsin /Quill/", "1 FAMC @F1@")
        out = redacted(*self.DEAD_HUSBAND, *child, "0 @F1@ FAM", "1 HUSB @D1@", "1 NOTE Baby born 12 May 1995")
        self.assertEqual(out["families"]["@F1@"]["notes"], [])

    def test_a_hidden_record_tells_neither_adoption_nor_free_text(self) -> None:
        out = redacted("0 @L1@ INDI", "1 NAME Tamsin /Quill/", "1 SEX F (Tamsin)", "1 FAMC @F1@", "2 PEDI adopted")
        self.assertEqual((out["individuals"]["@L1@"]["famc_pedi"], out["individuals"]["@L1@"]["sex"]), ({}, ""))

    def test_private_events_and_families_of_dead_people_are_emptied(self) -> None:
        out = redacted(
            *("0 @D1@ INDI", "1 NAME Edgar /Quill/", "1 DEAT", "2 DATE 2020", "1 FAMS @F1@"),
            *("1 BIRT", "2 RESN confidential", "2 DATE 1931"),
            *("1 EVEN Diagnosis", "2 RESN privacy", "2 NOTE private medical text"),
            *("0 @F1@ FAM", "1 HUSB @D1@", "1 RESN privacy", "1 MARR", "2 DATE 1960"),
        )
        self.assertNotRegex(json.dumps(out), "1931|1960|medical|Diagnosis")
        self.assertIn("Edgar Quill", json.dumps(out))
        self.assertIsNone(out["individuals"]["@D1@"]["birth_year"])


class AuditMessageTests(unittest.TestCase):
    """What :func:`validate_gedcom` may repeat out of a file into an issue message.

    A ``SOUR`` line and every link line may carry free text where a pointer belongs. The audit says
    that the link leads nowhere, and whoever runs the audit reads that message, so the text must not
    travel with it: a line in the record of a living person is about a living person.
    """

    # Invented for this test; no such person, street or source exists.
    SECRET = "Marigold Quillfeather-Testcase of 14 Nonesuch Lane"
    LIVING = ("0 @L1@ INDI", "1 NAME Marigold /Quillfeather-Testcase/", "1 BIRT", "2 DATE 4 MAY 2004")
    DEAD = ("0 @D1@ INDI", "1 NAME Edgar /Quill/", "1 BIRT", "2 DATE 1901", "1 DEAT", "2 DATE 1970")

    def audit(self, *lines: str) -> dict[str, Any]:
        return validate_gedcom(parse(*lines), reference_year=REFERENCE_YEAR)

    def test_free_text_where_a_pointer_belongs_is_never_repeated(self) -> None:
        family = ("0 @F1@ FAM", "1 CHIL @L1@")
        for tag, lines in (
            ("SOUR", (*self.LIVING, f"1 SOUR @ SOUR {self.SECRET} @")),
            ("FAMC", (*self.LIVING, f"1 FAMC @ FAMC {self.SECRET} @")),
            ("FAMS", (*self.LIVING, f"1 FAMS @ FAMS {self.SECRET} @")),
            ("HUSB", (*self.LIVING, *family, f"1 HUSB @ HUSB {self.SECRET} @")),
            ("WIFE", (*self.LIVING, *family, f"1 WIFE @ WIFE {self.SECRET} @")),
            ("CHIL", (*self.LIVING, *family, f"1 CHIL @ CHIL {self.SECRET} @")),
            ("SOUR of a family", (*self.LIVING, *family, f"1 SOUR @ FAMSOUR {self.SECRET} @")),
        ):
            with self.subTest(tag=tag):
                result = self.audit(*lines)
                messages = [issue["message"] for issue in result["issues"]]
                self.assertNotIn(self.SECRET, json.dumps(result), f"{tag} repeated the text of the line")
                codes = [issue["code"] for issue in result["issues"]]
                self.assertTrue(
                    any(code.startswith("broken_") and code.endswith("_xref") for code in codes),
                    f"{tag} said nothing about a line that leads nowhere: {messages}",
                )

    def test_a_pointer_this_audit_will_not_repeat_is_not_called_invalid(self) -> None:
        """5.5.1 admits a space and a "#" inside a pointer, so an audit cannot read one as proof of damage.

        Each value here is a conformant 5.5.1 pointer: first character alphanumeric, the rest drawn from
        ``non_at``, under the 22-character limit. The audit still reports that the link leads nowhere and
        still keeps the value out of the message, because it cannot tell such a value from free text.
        """
        for value in ("@I 2@", "@SMITH #3@", "@F 1@"):
            with self.subTest(value=value):
                result = self.audit(*self.DEAD, f"1 FAMC {value}")
                blob = json.dumps(result)
                self.assertIn("broken_famc_xref", [issue["code"] for issue in result["issues"]])
                self.assertNotIn("is not a valid pointer", blob)
                self.assertNotIn(value, blob)

    def test_a_withheld_person_does_not_have_a_missing_pointer_named(self) -> None:
        for tag in ("SOUR", "FAMC", "FAMS"):
            with self.subTest(tag=tag):
                result = self.audit(*self.LIVING, f"1 {tag} @X_NOPE@")
                self.assertNotIn("@X_NOPE@", json.dumps(result))
                self.assertIn("(xref redacted)", json.dumps(result))

    def test_a_private_family_does_not_have_a_missing_pointer_named(self) -> None:
        for line in ("1 HUSB @X_NOPE@", "1 CHIL @X_NOPE@", "1 SOUR @X_NOPE@"):
            with self.subTest(line=line):
                result = self.audit(*self.DEAD, "0 @F1@ FAM", "1 RESN privacy", "1 WIFE @D1@", line)
                self.assertNotIn("@X_NOPE@", json.dumps(result))
                self.assertIn("(xref redacted)", json.dumps(result))

    def test_control_a_dead_person_still_has_the_missing_pointer_named(self) -> None:
        for tag in ("SOUR", "FAMC", "FAMS"):
            with self.subTest(tag=tag):
                self.assertIn("@X_NOPE@", json.dumps(self.audit(*self.DEAD, f"1 {tag} @X_NOPE@")))

    def test_control_an_ordinary_citation_text_is_not_called_a_broken_pointer(self) -> None:
        citation = "Quill Family Bible (1880), held by the Nonesuch County Library"
        result = self.audit(*self.DEAD, f"1 SOUR {citation}")
        self.assertNotIn("broken_source_xref", [issue["code"] for issue in result["issues"]])
        self.assertNotIn(citation, json.dumps(result))

    def test_control_a_pointer_the_file_does_define_is_no_error(self) -> None:
        result = self.audit(*self.DEAD, "1 SOUR @S9@", "0 @S9@ SOUR", "1 TITL Quill Family Bible")
        self.assertNotIn("broken_source_xref", [issue["code"] for issue in result["issues"]])


class OddIdentifierTests(unittest.TestCase):
    """A record identifier that is not shaped like an xref becomes the key of that record everywhere.

    Whatever stands in that slot is the key of the record in every output, the redacted view included,
    so free text written there is read back out about a person the privacy layer withholds. The parser
    gives such an identifier a neutral name once, declarations and pointers together.

    An identifier is a label local to one file. 5.5.1 says so outright: it "is not retained in the
    receiving system", and "no meaning is attributed by the receiver to any part of the xref_ID, other
    than its unique association with the associated record" (ch. 1, "xref_ID"). Renaming one is
    therefore not a claim that the file is damaged, and these tests hold the two apart: every odd
    identifier is renamed, and only one malformed for the file's own version is also reported.
    """

    # Invented: no such person, street or register exists.
    CHILD = "Marigold of 14 Nonesuch Lane"
    MOTHER = "Tamsin of 9 Nowhere Road"
    FAMILY = "the Quillfeather household"
    SOURCE = "a register nobody should read about"
    SECRETS = (CHILD, MOTHER, FAMILY, SOURCE)

    def tree(self) -> GedcomTree:
        return parse(
            *(f"0 @ {self.CHILD} @ INDI", "1 NAME Marigold /Quillfeather-Testcase/", "1 BIRT", "2 DATE 4 MAY 2004"),
            *(f"1 FAMC @ {self.FAMILY} @", f"1 SOUR @ {self.SOURCE} @"),
            *("0 @D1@ INDI", "1 NAME Edgar /Quill/", "1 DEAT", "2 DATE 1970", f"1 FAMS @ {self.FAMILY} @"),
            *(f"0 @ {self.MOTHER} @ INDI", "1 NAME Tamsin /Harrow/", "1 DEAT", "2 DATE 1980", f"1 FAMS @ {self.FAMILY} @"),
            *(f"0 @ {self.FAMILY} @ FAM", "1 HUSB @D1@", f"1 WIFE @ {self.MOTHER} @", f"1 CHIL @ {self.CHILD} @"),
            *(f"0 @ {self.SOURCE} @ SOUR", "1 TITL Parish register"),
        )

    def assert_no_secret(self, blob: str, where: str) -> None:
        for secret in self.SECRETS:
            self.assertNotIn(secret, blob, f"{where} still holds an identifier written as free text")

    def test_nobody_is_dropped_and_every_join_still_holds(self) -> None:
        tree = self.tree()
        self.assertEqual(len(tree.individuals), 3)
        self.assertEqual((len(tree.families), len(tree.sources)), (1, 1))
        self.assertEqual(
            sorted(p["name"] for p in tree.individuals.values()),
            ["Edgar Quill", "Marigold Quillfeather-Testcase", "Tamsin Harrow"],
        )
        ((fxref, family),) = tree.families.items()
        self.assertIn(family["husband"], tree.individuals)
        self.assertIn(family["wife"], tree.individuals)
        self.assertEqual(tree.individuals[family["wife"]]["name"], "Tamsin Harrow")
        self.assertEqual([c for c in family["children"] if c in tree.individuals], family["children"])
        child = tree.individuals[family["children"][0]]
        self.assertEqual(child["famc"], [fxref])
        self.assertEqual([s for s in child["sources"] if s in tree.sources], child["sources"])
        for person in tree.individuals.values():
            self.assertEqual([f for f in person["fams"] if f in tree.families], person["fams"])

    def test_one_identifier_maps_to_one_name_and_two_never_share(self) -> None:
        tree = self.tree()
        keys = [*tree.individuals, *tree.families, *tree.sources]
        self.assertEqual(len(set(keys)), len(keys))
        # One map for the file: four originals here, four entries, four distinct new names.
        self.assertEqual(len(tree.renamed_xrefs), 4, tree.renamed_xrefs)
        new_names = list(tree.renamed_xrefs.values())
        self.assertEqual(len(set(new_names)), len(new_names), "two originals were given one name")
        self.assertEqual(set(new_names), {*tree.individuals, *tree.families, *tree.sources} - {"@D1@"})
        # The family identifier stands in four places; all four met the one record.
        users = [x for x, p in tree.individuals.items() if p["fams"] or p["famc"]]
        self.assertEqual(len({f for x in users for f in tree.individuals[x]["fams"] + tree.individuals[x]["famc"]}), 1)

    def test_the_identifier_is_gone_from_every_output(self) -> None:
        tree = self.tree()
        self.assert_no_secret(json.dumps(tree.to_dict()), "to_dict")
        self.assert_no_secret(json.dumps([tree.notes, tree.media]), "notes and media keys")
        self.assert_no_secret(json.dumps(validate_gedcom(tree, reference_year=REFERENCE_YEAR)), "validate_gedcom")
        self.assert_no_secret(json.dumps(redact_tree(self.tree(), reference_year=REFERENCE_YEAR)), "redact_tree")
        self.assert_no_secret(json.dumps(tree.warnings), "warnings")

    def test_a_warning_names_the_line_and_never_the_old_identifier(self) -> None:
        tree = self.tree()
        replaced = [w for w in tree.warnings if "identifier" in w]
        self.assertEqual(len(replaced), 4, f"one per replaced identifier, got {tree.warnings}")
        for warning in replaced:
            with self.subTest(warning):
                self.assertRegex(warning, r"^Line \d+: ")
                self.assert_no_secret(warning, "a warning")

    def test_a_name_the_file_already_uses_is_not_handed_out_again(self) -> None:
        tree = parse(
            *("0 @X1@ INDI", "1 NAME Edgar /Quill/", "1 DEAT", "2 DATE 1970"),
            *("0 @X2@ FAM", "1 HUSB @X1@"),
            *(f"0 @ {self.CHILD} @ INDI", "1 NAME Marigold /Quillfeather-Testcase/"),
        )
        self.assertEqual(tree.individuals["@X1@"]["name"], "Edgar Quill")
        self.assertEqual(list(tree.families), ["@X2@"])
        self.assertEqual(len(tree.individuals), 2)
        self.assert_no_secret(json.dumps(tree.to_dict()), "to_dict")

    def test_void_is_left_alone(self) -> None:
        tree = parse(
            *("0 @D1@ INDI", "1 NAME Edgar /Quill/", "1 DEAT", "2 DATE 1970", "1 SOUR @VOID@"),
            *("0 @F1@ FAM", "1 HUSB @D1@", "1 CHIL @VOID@"),
        )
        self.assertEqual([w for w in tree.warnings if "identifier" in w], [])
        codes = [i["code"] for i in validate_gedcom(tree, reference_year=REFERENCE_YEAR)["issues"]]
        self.assertNotIn("broken_child_xref", codes)
        self.assertNotIn("broken_source_xref", codes)

    def test_text_under_note_is_text_and_becomes_no_new_broken_link(self) -> None:
        note = "@ he told me so himself @"
        tree = parse(*("0 @D1@ INDI", "1 NAME Edgar /Quill/", "1 DEAT", "2 DATE 1970", f"1 NOTE {note}"))
        self.assertEqual(tree.individuals["@D1@"]["notes"], [note])
        self.assertEqual([w for w in tree.warnings if "identifier" in w], [])
        codes = [i["code"] for i in validate_gedcom(tree, reference_year=REFERENCE_YEAR)["issues"]]
        self.assertEqual([c for c in codes if c.startswith("broken_")], [])

    def test_a_source_citation_that_leads_nowhere_is_one_error_and_no_more(self) -> None:
        tree = parse(*("0 @D1@ INDI", "1 NAME Edgar /Quill/", "1 DEAT", "2 DATE 1970", "1 SOUR @ no such register @"))
        codes = [i["code"] for i in validate_gedcom(tree, reference_year=REFERENCE_YEAR)["issues"]]
        self.assertEqual([c for c in codes if c.startswith("broken_")], ["broken_source_xref"])
        self.assert_no_secret(json.dumps(validate_gedcom(tree, reference_year=REFERENCE_YEAR)), "validate_gedcom")

    def test_a_conformant_identifier_is_renamed_and_never_reported(self) -> None:
        """``@I 2@`` is a conformant 5.5.1 identifier: alphanumeric first, space allowed after, under 22."""
        tree = parse(
            *("0 @I 2@ INDI", "1 NAME Edgar /Quill/", "1 DEAT", "2 DATE 1970"),
            *("0 @F 1@ FAM", "1 HUSB @I 2@"),
        )
        self.assertEqual(len(tree.individuals), 1)
        self.assertEqual(len(tree.families), 1)
        ((xref, person),) = tree.individuals.items()
        ((fxref, family),) = tree.families.items()
        self.assertEqual(person["name"], "Edgar Quill")
        self.assertEqual(family["husband"], xref, "the join must survive the rename")
        self.assertNotIn("@I 2@", json.dumps(tree.to_dict()))
        self.assertNotIn("@F 1@", json.dumps(tree.to_dict()))
        self.assertEqual(tree.warnings, [], "a conformant identifier is renamed in silence")
        self.assertEqual(resolve_xref(tree, "@I 2@"), xref)
        self.assertEqual(resolve_xref(tree, "@F 1@"), fxref)

    def test_the_same_identifier_is_reported_when_its_own_version_forbids_it(self) -> None:
        """7.0 allows only an upper-case letter, a digit or an underscore, so there the space is damage."""
        tree = parse(*("0 @I 2@ INDI", "1 NAME Edgar /Quill/", "1 DEAT", "2 DATE 1970"), version="7.0")
        self.assertEqual(len(tree.individuals), 1)
        replaced = [w for w in tree.warnings if "identifier" in w]
        self.assertEqual(len(replaced), 1, f"got {tree.warnings}")
        self.assertRegex(replaced[0], r"^Line \d+: ")
        self.assertNotIn("@I 2@", replaced[0])

    def test_a_caller_may_still_use_the_name_the_file_had(self) -> None:
        tree = self.tree()
        mother = resolve_xref(tree, f"@ {self.MOTHER} @")
        self.assertIn(mother, tree.individuals)
        self.assertEqual(tree.individuals[mother]["name"], "Tamsin Harrow")
        traced = trace_lineage(tree, f"@ {self.MOTHER} @", reference_year=REFERENCE_YEAR)
        self.assertTrue(traced["ok"], traced)
        self.assertEqual(traced["root"]["name"], "Tamsin Harrow")
        tracker = build_ahnentafel_tracker(tree, f"@ {self.MOTHER} @", reference_year=REFERENCE_YEAR)
        self.assertEqual(tracker["root_xref"], mother)
        atlas = build_atlas_payload(tree, root_xref=f"@ {self.MOTHER} @", reference_year=REFERENCE_YEAR)
        self.assertEqual(atlas["root_xref"], mother)
        for where, blob in (("trace", traced), ("ahnentafel", tracker), ("atlas", atlas)):
            with self.subTest(where):
                self.assert_no_secret(json.dumps(blob), where)

    def test_a_reply_never_echoes_the_name_the_file_had(self) -> None:
        """The child is withheld, so nothing a caller gets back may carry the text that named her."""
        tree = self.tree()
        child = resolve_xref(tree, f"@ {self.CHILD} @")
        self.assertIn(child, tree.individuals)
        traced = trace_lineage(tree, f"@ {self.CHILD} @", reference_year=REFERENCE_YEAR)
        self.assertTrue(traced["ok"], traced)
        self.assertTrue(traced["root"].get("redacted"), traced["root"])
        self.assert_no_secret(json.dumps(traced), "a trace of a withheld person")
        unknown = trace_lineage(tree, "@ no such person @", reference_year=REFERENCE_YEAR)
        self.assertFalse(unknown["ok"])

    def test_the_table_of_old_names_is_never_in_any_output(self) -> None:
        tree = self.tree()
        self.assertTrue(tree.renamed_xrefs, "the table is what lets a caller use the old name")
        self.assert_no_secret(json.dumps(tree.renamed_xrefs), "the table itself")
        self.assert_no_secret(repr(tree), "repr")
        self.assert_no_secret(json.dumps(tree.to_dict()), "to_dict")
        self.assertNotIn("renamed_xrefs", json.dumps(tree.to_dict()))
        self.assertNotIn("renamed_xrefs", repr(tree))

    def test_two_files_are_not_matched_on_a_name_this_parser_made_up(self) -> None:
        """``@X1@`` in one file is not ``@X1@`` in another; a diff must match people, not labels."""
        a = parse(*(f"0 @ {self.CHILD} @ INDI", "1 NAME Edgar /Quill/", "1 BIRT", "2 DATE 1901", "1 DEAT", "2 DATE 1970"))
        b = parse(*(f"0 @ {self.MOTHER} @ INDI", "1 NAME Tamsin /Harrow/", "1 BIRT", "2 DATE 1850", "1 DEAT", "2 DATE 1910"))
        self.assertEqual(list(a.individuals), list(b.individuals), "the premise: both were given the same name")
        found = diff_trees(a, b, reference_year=REFERENCE_YEAR)
        self.assertEqual(found["matched"], [], f"two different people were matched: {found['matched']}")
        self.assertEqual(found["summary"]["matched_count"], 0)
        self.assertEqual((len(found["unique_to_a"]), len(found["unique_to_b"])), (1, 1), "each file keeps its own person")
        self.assert_no_secret(json.dumps(found), "diff_trees")

    def test_an_ordinary_identifier_is_left_exactly_as_it_is(self) -> None:
        """Nothing about an ordinary file changes: not a key, not a join, not a warning."""
        lines = (
            *("0 @I1@ INDI", "1 NAME Edgar /Quill/", "1 DEAT", "2 DATE 1970", "1 FAMS @F1@", "1 SOUR @S1@"),
            *("0 @I2@ INDI", "1 NAME Tamsin /Harrow/", "1 DEAT", "2 DATE 1980", "1 FAMS @F1@"),
            *("0 @F1@ FAM", "1 HUSB @I1@", "1 WIFE @I2@"),
            *("0 @S1@ SOUR", "1 TITL Parish register"),
        )
        for version in ("5.5.1", "7.0"):
            with self.subTest(version=version):
                tree = parse(*lines, version=version)
                self.assertEqual(list(tree.individuals), ["@I1@", "@I2@"])
                self.assertEqual((list(tree.families), list(tree.sources)), (["@F1@"], ["@S1@"]))
                self.assertEqual(tree.renamed_xrefs, {}, "an ordinary file needs no map at all")
                self.assertEqual(tree.warnings, [])
                family = tree.families["@F1@"]
                self.assertEqual((family["husband"], family["wife"]), ("@I1@", "@I2@"))
                self.assertEqual(tree.individuals["@I1@"]["fams"], ["@F1@"])
                self.assertEqual(tree.individuals["@I1@"]["sources"], ["@S1@"])
                self.assertEqual(resolve_xref(tree, "@I1@"), "@I1@")

    def test_the_answer_always_uses_the_new_name(self) -> None:
        """Not only for a withheld person: whoever is asked for, the reply carries the new name."""
        tree = self.tree()
        for who, expected_name in ((self.MOTHER, "Tamsin Harrow"), (self.CHILD, "Marigold Quillfeather-Testcase")):
            asked = f"@ {who} @"
            new_name = resolve_xref(tree, asked)
            with self.subTest(who=expected_name):
                self.assertNotEqual(new_name, asked, "the premise: this identifier was renamed")
                traced = trace_lineage(tree, asked, reference_year=REFERENCE_YEAR)
                self.assertTrue(traced["ok"], traced)
                self.assertEqual(traced["root"]["xref"], new_name)
                tracker = build_ahnentafel_tracker(tree, asked, reference_year=REFERENCE_YEAR)
                self.assertEqual(tracker["root_xref"], new_name)
                atlas = build_atlas_payload(tree, root_xref=asked, reference_year=REFERENCE_YEAR)
                self.assertEqual(atlas["root_xref"], new_name)
                for where, blob in (("trace", traced), ("ahnentafel", tracker), ("atlas", atlas)):
                    self.assert_no_secret(json.dumps(blob), f"{where} for {expected_name}")

    def test_an_error_never_repeats_an_identifier_it_cannot_use(self) -> None:
        """A caller may send anything. What comes back must not carry it, found or not found."""
        tree = parse(*("0 @D1@ INDI", "1 NAME Edgar /Quill/", "1 DEAT", "2 DATE 1970"))
        nowhere = f"@ {self.CHILD} @"
        answer = trace_lineage(tree, nowhere, reference_year=REFERENCE_YEAR)
        self.assertFalse(answer["ok"])
        self.assertNotIn(self.CHILD, json.dumps(answer), "the error repeated what the caller sent")
        with self.assertRaises(ValueError) as raised:
            build_ahnentafel_tracker(tree, nowhere, reference_year=REFERENCE_YEAR)
        self.assertNotIn(self.CHILD, str(raised.exception), "the exception repeated what the caller sent")
        # And the identifier a file did use, handed to a command that cannot answer for it.
        full = self.tree()
        family = resolve_xref(full, f"@ {self.FAMILY} @")
        wrong_kind = trace_lineage(full, f"@ {self.FAMILY} @", reference_year=REFERENCE_YEAR)
        self.assertFalse(wrong_kind["ok"])
        self.assertIn(family, wrong_kind["error"], "it should name the record under the name it is filed by")
        self.assert_no_secret(json.dumps(wrong_kind), "an error about the wrong kind of record")

    def test_control_an_ordinary_unknown_identifier_is_still_named(self) -> None:
        """The rule above withholds free text, not diagnostics: an xref-shaped name is still reported."""
        tree = parse(*("0 @D1@ INDI", "1 NAME Edgar /Quill/", "1 DEAT", "2 DATE 1970"))
        answer = trace_lineage(tree, "@NOPE@", reference_year=REFERENCE_YEAR)
        self.assertFalse(answer["ok"])
        self.assertIn("@NOPE@", answer["error"])
        with self.assertRaises(ValueError) as raised:
            build_ahnentafel_tracker(tree, "@NOPE@", reference_year=REFERENCE_YEAR)
        self.assertIn("@NOPE@", str(raised.exception))

    def test_a_rejected_choice_is_not_repeated_either(self) -> None:
        """``direction`` is a caller's string too, and naming the three valid words says all it needs."""
        tree = parse(*("0 @D1@ INDI", "1 NAME Edgar /Quill/", "1 DEAT", "2 DATE 1970"))
        answer = trace_lineage(tree, "@D1@", direction=f"@ {self.CHILD} @", reference_year=REFERENCE_YEAR)
        self.assertFalse(answer["ok"])
        self.assertNotIn(self.CHILD, json.dumps(answer), "the error repeated what the caller sent")
        for word in ("ancestors", "descendants", "both"):
            self.assertIn(word, answer["error"], "the reply must still say what is accepted")


class PointerUnderATextTagTests(unittest.TestCase):
    """A value that is exactly an identifier the same file declares names that record, whatever the tag.

    5.5.1 lets a ``NOTE``, ``OBJE`` or ``REPO`` line hold either a pointer or text, and this parser
    reads those values as text. Where the text is exactly an identifier the file declares, it is a
    pointer, and leaving it alone costs twice: the join to the renamed record is lost, and the old name
    stays in the notes of a person who is *shown*, so it reaches the redacted view -- which is written
    for a reader who must not learn about a living person. A value matching no declared identifier is
    the text it looks like and stays exactly as it is.
    """

    # Invented: no such person or street exists.
    SECRET = "Marigold of 14 Nonesuch Lane"
    SHOWN = ("0 @D1@ INDI", "1 NAME Edgar /Quill/", "1 DEAT", "2 DATE 1970")

    def pointer(self) -> str:
        return f"@ {self.SECRET} @"

    def assert_absent(self, tree: GedcomTree) -> None:
        for where, blob in (
            ("to_dict", json.dumps(tree.to_dict())),
            ("the redacted view", json.dumps(redact_tree(tree, reference_year=REFERENCE_YEAR))),
            ("the audit", json.dumps(validate_gedcom(tree, reference_year=REFERENCE_YEAR))),
            ("notes and media keys", json.dumps([tree.notes, tree.media])),
            ("warnings", json.dumps(tree.warnings)),
        ):
            self.assertNotIn(self.SECRET, blob, f"{where} still holds the old identifier")

    def test_a_note_that_names_a_record_keeps_its_join(self) -> None:
        for tag in ("NOTE", "SNOTE"):
            with self.subTest(tag=tag):
                tree = parse(
                    *self.SHOWN,
                    f"1 {tag} {self.pointer()}",
                    f"0 {self.pointer()} {tag} The parish register entry",
                )
                ((key, text),) = tree.notes.items()
                self.assertEqual(text, "The parish register entry")
                self.assertEqual(tree.individuals["@D1@"]["notes"], [key], "the note no longer reaches its record")
                self.assertFalse(tree.individuals["@D1@"]["redacted"] if "redacted" in tree.individuals["@D1@"] else False)
                self.assert_absent(tree)

    def test_an_object_that_names_a_record_keeps_its_join(self) -> None:
        tree = parse(
            *self.SHOWN,
            f"1 OBJE {self.pointer()}",
            f"0 {self.pointer()} OBJE",
            "1 FILE register.jpg",
            "2 TITL The parish register",
        )
        ((key, obje),) = tree.media.items()
        self.assertEqual(obje["file"], "register.jpg")
        self.assertEqual(tree.individuals["@D1@"]["media"], [key], "the picture no longer reaches its record")
        self.assert_absent(tree)

    def test_a_repository_that_names_a_record_is_renamed_too(self) -> None:
        tree = parse(
            "0 @S1@ SOUR",
            "1 TITL Parish register",
            f"1 REPO {self.pointer()}",
            f"0 {self.pointer()} REPO",
            "1 NAME The county archive",
        )
        repository = tree.sources["@S1@"]["repository"]
        self.assertNotEqual(repository, self.pointer())
        self.assertRegex(repository, r"^@X\d+@$")
        self.assert_absent(tree)

    def test_a_name_or_link_variant_that_names_a_record_is_renamed_too(self) -> None:
        """``ALIA`` and ``ASSO`` keep no value of their own today, so this holds the rename honest.

        Neither tag puts its value into the tree, so there is no join to lose and nothing leaked
        before this change. What the rename must not do is invent a second identifier: the declaration
        and the value are one original, so one warning and no more.
        """
        for tag in ("ALIA", "ASSO"):
            with self.subTest(tag=tag):
                tree = parse(
                    *self.SHOWN,
                    f"1 {tag} {self.pointer()}",
                    f"0 {self.pointer()} INDI",
                    "1 NAME Someone /Else/",
                    "1 DEAT",
                    "2 DATE 1960",
                )
                self.assertEqual(len(tree.individuals), 2)
                self.assertEqual(len([w for w in tree.warnings if "identifier" in w]), 1, tree.warnings)
                self.assert_absent(tree)

    def test_a_caller_may_use_the_old_name_of_a_note_or_a_picture_too(self) -> None:
        picture = "@ a picture of the house @"
        tree = parse(
            *self.SHOWN,
            f"1 NOTE {self.pointer()}",
            f"1 OBJE {picture}",
            f"0 {self.pointer()} NOTE The parish register entry",
            f"0 {picture} OBJE",
            "1 FILE register.jpg",
        )
        note_key = resolve_xref(tree, self.pointer())
        media_key = resolve_xref(tree, picture)
        self.assertIn(note_key, tree.notes)
        self.assertIn(media_key, tree.media)
        self.assertEqual(tree.individuals["@D1@"]["notes"], [note_key])
        self.assertEqual(tree.individuals["@D1@"]["media"], [media_key])
        self.assert_absent(tree)

    def test_control_text_that_names_no_record_is_left_as_the_text_it_is(self) -> None:
        note = "@ he told me so himself @"
        tree = parse(*self.SHOWN, f"1 NOTE {note}")
        self.assertEqual(tree.individuals["@D1@"]["notes"], [note], "ordinary text was rewritten")
        self.assertEqual([w for w in tree.warnings if "identifier" in w], [])
        self.assertEqual(tree.renamed_xrefs, {})

    def test_control_a_note_that_only_begins_with_an_identifier_is_prose(self) -> None:
        """A pointer has no continuation. A note that carries on in CONT lines is text, not a link."""
        tree = parse(
            *self.SHOWN,
            f"1 NOTE {self.pointer()}",
            "2 CONT was the address on the envelope",
            f"0 {self.pointer()} NOTE The parish register entry",
        )
        self.assertEqual(
            tree.individuals["@D1@"]["notes"],
            [f"{self.pointer()}\nwas the address on the envelope"],
            "prose under NOTE was rewritten as though it were a pointer",
        )


class _CountingNames(set):  # type: ignore[type-arg]
    """A name set that records how many places a text was examined at."""

    def __init__(self, members: set[str]) -> None:
        super().__init__(members)
        self.checks = 0

    def __contains__(self, item: object) -> bool:
        self.checks += 1
        return super().__contains__(item)


class UnspacedNameScanTests(unittest.TestCase):
    """A name written without spaces is sought at every position, and that must not cost every length.

    Chinese, Japanese, Korean, Thai, Khmer, Lao and Burmese are written without word boundaries, so the
    scrubber looks for a name at every character of the text. Tried once for every different name length
    the tree holds, the work is the text's length multiplied by that number of lengths, and a tree with
    many names of many lengths turns one long note into a stall in the middle of the redaction pass.

    The characters here are ideographs chosen by number, not anyone's name, and no person in these trees
    is real.
    """

    NOTE = chr(0x9FA0)  # written without spaces, and outside the range the names below are drawn from

    @staticmethod
    def glyph(i: int) -> str:
        return chr(0x4E00 + i % 2000)

    def scrubber(self, lengths: int, *, same_first: bool = False) -> _LivingNameScrubber:
        """One living person per surname length, so the tree holds ``lengths`` different joined lengths."""
        living = []
        for k in range(1, lengths + 1):
            given = self.glyph(3 * k) + self.glyph(3 * k + 1)
            surname = "".join(self.glyph(0 if same_first and j == 0 else 7 * k + j) for j in range(k))
            living.append(((given,), (surname,)))
        return _LivingNameScrubber(living)

    def test_a_text_is_examined_at_a_number_of_places_that_follows_its_own_length(self) -> None:
        scrubber = self.scrubber(60)
        self.assertGreater(len(scrubber._unspaced), 60, "the tree must really hold names of many lengths")
        scrubber._unspaced = _CountingNames(scrubber._unspaced)  # same members, counted
        text = self.NOTE * 4000
        self.assertEqual(scrubber._hits(text, None), [], "no name of a living person is in this text")
        # A count, not a clock, so it reads the same on every machine. Sought at every length at every
        # position this is 60 * 4000; only the lengths that could begin at a position need trying.
        self.assertLessEqual(
            scrubber._unspaced.checks,
            2 * len(text),
            f"{scrubber._unspaced.checks} places examined in a text of {len(text)} characters",
        )

    def test_a_name_written_without_spaces_is_still_found(self) -> None:
        # The control for the test above: narrowing the search must not narrow what it finds.
        scrubber = self.scrubber(60)
        given, surname = self.glyph(3 * 9) + self.glyph(3 * 9 + 1), "".join(self.glyph(7 * 9 + j) for j in range(9))
        for label, text in (
            ("given then surname", self.NOTE * 20 + given + surname + self.NOTE * 20),
            ("surname then given", self.NOTE * 20 + surname + given + self.NOTE * 20),
            ("at the very start", given + surname + self.NOTE * 40),
            ("at the very end", self.NOTE * 40 + given + surname),
        ):
            with self.subTest(label):
                self.assertEqual(scrubber._hits(text, None), [(0, len(text), None)], "the whole text goes")

    def test_a_text_too_long_to_finish_examining_is_hidden_rather_than_passed(self) -> None:
        """The direction a limit has to fail in: what is not read is hidden, never published."""
        scrubber = self.scrubber(60, same_first=True)
        text = self.glyph(0) * 20_000  # every position opens a name, so every length must be tried
        self.assertEqual(
            scrubber._hits(text, None),
            [(0, len(text), None)],
            "a text that exhausts the budget is withheld, although no name of a living person is in it",
        )

    def test_an_ordinary_note_is_well_inside_the_budget(self) -> None:
        # The control for the test above: the limit must not reach into anything of a real size.
        scrubber = self.scrubber(8)
        self.assertGreater(privacy_module._UNSPACED_SCAN_BUDGET, 8 * 20_000, "the budget is above a note of this size")
        self.assertEqual(scrubber._hits(self.NOTE * 20_000, None), [], "nothing here names a living person")


class DamagedFileWarningTests(unittest.TestCase):
    """A file the parser cannot read must not answer with one line of complaint per line of file.

    Every unreadable line added a warning, every warning became an issue of the audit, and the number
    of both followed the file. A damaged or hostile file of a million such lines therefore answered with
    a million warnings, which is a reply far larger than anything a reader can use. What is listed is
    now capped; what is counted is not, because the count is what tells a reader how much of their file
    was lost, and it is printed by the command line.
    """

    def damaged(self, bad_lines: int) -> GedcomTree:
        # "x" is not a level, so no line of this parses. No personal data: there is no name in the file.
        return parse(*(f"x bad line {i}" for i in range(bad_lines)))

    def test_many_unreadable_lines_are_counted_in_full_and_listed_in_part(self) -> None:
        bad = 4 * MAX_PARSE_WARNINGS
        tree = self.damaged(bad)
        self.assertEqual(tree.warning_count, bad, "the count is of every line that could not be read")
        self.assertLessEqual(len(tree.warnings), MAX_PARSE_WARNINGS, "the list is capped")
        self.assertIn("Line 4:", tree.warnings[0], "the lines kept are the first ones")
        self.assertIn(str(bad), json.dumps(tree.to_dict()), "the full count travels with the tree")

    def test_the_audit_of_a_damaged_file_says_how_much_was_not_read(self) -> None:
        bad = 4 * MAX_PARSE_WARNINGS
        report = validate_gedcom(self.damaged(bad), reference_year=REFERENCE_YEAR)
        parse_issues = [issue for issue in report["issues"] if issue["code"] == "parse_warning"]
        self.assertLessEqual(len(parse_issues), MAX_PARSE_WARNINGS + 1, "one summary line at most on top of the cap")
        self.assertTrue(
            any(str(bad) in issue["message"] for issue in parse_issues),
            "the audit states the true number of unreadable lines, not the number it chose to list",
        )

    def test_a_file_with_a_few_bad_lines_is_reported_exactly_as_before(self) -> None:
        tree = self.damaged(3)
        self.assertEqual(tree.warning_count, 3)
        self.assertEqual(len(tree.warnings), 3, "nothing is held back below the cap")
        self.assertEqual(
            [
                issue["message"]
                for issue in validate_gedcom(tree, reference_year=REFERENCE_YEAR)["issues"]
                if issue["code"] == "parse_warning"
            ],
            tree.warnings,
            "and the audit still lists each of them, with no summary line added",
        )


if __name__ == "__main__":
    unittest.main()
