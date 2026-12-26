"""Living people whom an unusual record, date, name or link used to reveal."""

from __future__ import annotations

import json
import unicodedata
import unittest
from typing import Any

from open_genealogy.gedcom import (
    GedcomTree,
    diff_trees,
    parse_gedcom,
    search_people,
    trace_lineage,
    validate_gedcom,
)
from open_genealogy.privacy import is_likely_living, redact_tree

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
            "@#DHIJRI@ 12 RAJAB 1410", "@#DHIJRI@ 1410", "@#DJALALI@ 1369", "@#DUNKNOWN@ 1410", "@#DROMAN@ 1410", "_HIJRI 1410",
            "@#DHEBREW@ 750", "0000", "0001", "199?", "199-", "199", "AFT. 1900", "AFT.1900", "> 1900", "1900+", "SINCE 1900",
            "1900 OR LATER", "BET 1900", "BET 1900 AND ?", "FROM 1900 TO PRESENT", "NOT BEFORE 1900",
        ):  # fmt: skip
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
                tree = parse("0 @I1@ INDI", "1 NAME Tamsin /Quill/", "1 BIRT", "2 DATE 4 MAY 1896", "2 PLAC Tulsa", *own, *others)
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
        self.assertFalse(is_likely_living({"birth": {"date": "1850"}, "death": {"date": "1901"}}, reference_year=REFERENCE_YEAR))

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
            "restriction of a source": {"father": ("1 SOUR @S1@",), "sources": ("0 @S1@ SOUR", "1 RESN confidential, see the files in Tulsa")},
            "restriction of a source nobody else cites": {"living": "1 NAME Tamsin Rose /Quill/\n1 SOUR @S1@", "sources": (*certificate, "1 RESN ask in Tulsa")},
            "event value cut inside the name": {"unrelated": ("1 EVEN Moved in with Tamsin Qu", "2 CONC ill, Tulsa")},
            "inline source cut inside the name": {"unrelated": ("1 SOUR Interview with Tamsin Qu", "2 CONC ill, Tulsa")},
            "file name as GEDCOM 7 writes it": {"unrelated": ("1 OBJE", "2 FILE media/Tamsin%20Rose%20Quill%20Tulsa.jpg")},
            "file name cut inside the name": {"unrelated": ("1 OBJE", "2 FILE tulsa/tamsin qu", "3 CONC ill.jpg")},
            "e-mail address": {"unrelated": ("1 NOTE Ask t.q@mail.tulsa.test for the letter",)},
            "marriage note": {"family": ("1 MARR", "2 DATE 1960", "2 NOTE Witness: Tamsin Rose Quill of Tulsa")},
            "family source": {"family": ("1 SOUR Letter from Tamsin Rose Quill, Tulsa",)},
            "family source without the name": {"family": ("1 SOUR Interview with their daughter, Tulsa", "1 MARR", "2 SOUR Told by their daughter in Tulsa")},
            "source record": {"father": ("1 SOUR @S1@",), "sources": letters},
            "source record nobody else cites": {"living": "1 NAME Tamsin Rose /Quill/\n1 SOUR @S1@", "sources": certificate},
            "a private name": {"living": "1 NAME Tamsin Rose /Quill/\n2 RESN privacy", "father": ("1 NOTE Father of Tamsin Quill of Tulsa.",)},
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
        for living in ("2 ROMN\n3 GIVN Wilma\n3 SURN Zander", "2 _AKA Wilma Zander", "2 _BIRN Zander\n2 _AKA Wilma", "1 EVEN Wilma Zander\n2 TYPE Name change"):
            with self.subTest(living):
                self.assertNotIn("Tulsa", export(f"1 NAME Wilma /Quill/\n{living}", unrelated=("1 NOTE Wilma Zander of Tulsa",)))

    def test_the_survivors_of_a_recent_death_are_withheld(self) -> None:
        """Obituaries name living people who have no record in the file."""
        def note(text: str, *life: str) -> str:
            return redacted("0 @D@ INDI", *life, *f"1 NOTE He was a baker. {text}".replace("\n", "\n2 CONT ").split("\n"))["individuals"]["@D@"]["notes"][0]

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
        for text in ("One of the survivors of the wreck, he lived in Tulsa.", "The only surviving photo is in Tulsa.", "He survived the war in Tulsa."):
            with self.subTest("control", text=text):
                self.assertIn("Tulsa", note(text, *recent))

    def test_a_living_person_in_a_record_without_an_id(self) -> None:
        out = redacted("0 INDI", "1 NAME Tamsin /Quill/", "1 BIRT", "2 DATE 1995", "0 @D@ INDI", "1 DEAT Y", "1 NOTE Tamsin Quill of Tulsa", version="7.0")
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
        for note in ("In 1888 {} came to Kent.", "{} (1850-1901) was a smith.", "The 1880 census lists {}.", "{}, d. 4 May 1901 in Kent"):
            with self.subTest(note):
                self.assertIn(note.format("[Living]"), export("1 NAME Edgar /Quill/", unrelated=(f"1 NOTE {note.format('Edgar Quill')}",)))

    def test_the_name_of_a_dead_person_that_a_living_one_goes_by_too(self) -> None:
        """Bob Quill lives, Robert Quill is dead: a text about "Robert Quill" today may be about Bob."""
        for living, dead in (("Bob", "Robert"), ("Robert", "Bob")):
            for note in ("{} Quill lives in Tulsa.", "{} Quill, phone 918-555-0101, Tulsa", "Quill, {}: born 4 May 1995 in Tulsa"):
                with self.subTest(living=living, note=note):
                    out = export(f"1 NAME {living} /Quill/", father=(f"1 NAME {dead} /Quill/",), unrelated=(f"1 NOTE {note.format(dead)}",))
                    self.assertNotIn("Tulsa", out)
            with self.subTest("control", living=living):
                note = f"Letter from {dead} Quill about the farm."
                self.assertIn(note, export(f"1 NAME {living} /Quill/", father=(f"1 NAME {dead} /Quill/",), unrelated=(f"1 NOTE {note}",)))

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


if __name__ == "__main__":
    unittest.main()
