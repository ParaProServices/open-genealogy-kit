"""No answer of the server may tell anything about a living person that the library withholds.

Each case is a pair of family trees. They differ only in the details of living people and in what the file marks
private. With redaction on (the default), every tool must give the same answer for both, byte for byte: a name, a
year, a count, an order or a length that differs would be a way to learn something. All people are invented.
"""

import json
import random
import re

import pytest

from open_genealogy_mcp import server

ONE = {
    "given": "Zelphinia",
    "nick": "Quorry",
    "surname": "Vandertroop",
    "married": "Oxlemire",
    "place": "Brimblewick",
    "job": "falconer",
    "year": "1991",
    "day": "4 MAY",
    "late": "2014",
    "mail": "zq@brimble.test",
    "word": "Xanthopy",
}
TWO = {
    "given": "Hob",
    "nick": "Tilly",
    "surname": "Mc Fennimoor",
    "married": "Pruddle",
    "place": "Upper Glenshallow",
    "job": "night watchman",
    "year": "1987",
    "day": "17 NOV",
    "late": "2019",
    "mail": "hob.f@glen.test",
    "word": "Wurzelgate",
}

# A living woman, @L@, as programs and people write her down.
LIVING = {
    "plain": "1 BIRT\n2 DATE {day} {year}\n2 PLAC {place}\n",
    "no dates at all": "",
    "weak death record": "1 BIRT\n2 DATE {year}\n1 DEAT\n2 DATE AFT 2015\n",
    "death record with a note only": "1 BIRT\n2 DATE {year}\n1 DEAT\n2 NOTE asked in {place}\n",
    "other calendar": "1 BIRT\n2 DATE @#DHIJRI@ 1410\n2 PLAC {place}\n",
    "placeholder year": "1 BIRT\n2 DATE 0000\n1 RESI\n2 DATE {late}\n2 PLAC {place}\n",
    "marked private, long dead": "1 RESN privacy\n1 BIRT\n2 DATE 1850\n2 PLAC {place}\n1 DEAT\n2 DATE 1901\n",
    "born a century too early": "1 BIRT\n2 DATE 1896\n1 RESI\n2 DATE {late}\n2 PLAC {place}\n",
    "death that the file contradicts": "1 BIRT\n2 DATE {year}\n1 DEAT\n2 DATE 1901\n",
}
DETAILS = (
    "1 OCCU {job}\n1 EMAIL {mail}\n1 NOTE Private: {word}, {place}\n2 CONT and more about {word}\n1 OBJE\n2 FILE {given}_{surname}.jpg\n"
    "1 NAME {nick} /{married}/\n2 TYPE married\n1 SOUR @S1@\n2 PAGE {word}\n{word} is a line without a level\n1 BAPM\n2 DATE {day} {year}\n2 PLAC {place}\n"
)
# What the records of dead people say about her.
MENTIONS = (
    "1 NOTE {given} {surname}, born {day} {year} in {place}.",
    "1 NOTE Told by {surname}, {given} ({mail}), {place}",
    "1 NOTE Letter to {nick} {married}, {job} of {place}",
    "1 NOTE See https://x.test/?q.givenName={given}&q.surname={surname}&q.place={place}",
    "1 OBJE\n2 FILE media/{given}%20{surname}.jpg",
    "1 OCCU baker, shop now run by {given} {surname} in {place}",
    "1 EVEN\n2 TYPE visit of {given} {surname}\n2 DATE {late}\n2 PLAC house of {given} {surname}, {place}",
    "1 SOUR Letter of {given} {surname}, {place}, {late}",
    "1 NOTE A note on her childhood\n2 RESN confidential\n2 CONT {word}",
    "1 BURI\n2 PLAC {place}\n2 RESN privacy",
    "1 OCCU {job}\n2 _PRIVATE Y",
)
DEAD = (
    "0 @D1@ INDI\n1 NAME Arno /Kettle/\n1 SEX M\n1 BIRT\n2 DATE 1901\n1 DEAT\n2 DATE 2001\n1 FAMS @F1@\n",
    "0 @D2@ INDI\n1 NAME Berta /Lamb/\n1 SEX F\n1 BIRT\n2 DATE 1870\n2 PLAC Oldtown\n1 DEAT\n2 DATE 1940\n1 FAMS @F2@\n",
    "0 @D3@ INDI\n1 NAME Carl /Kettle/\n1 SEX M\n1 BIRT\n2 DATE 1866\n1 DEAT\n2 DATE 1931\n1 FAMS @F2@\n1 SOUR @S2@\n",
)
FAMILIES = (
    "0 @F1@ FAM\n1 HUSB @D1@\n1 WIFE @L@\n1 CHIL @K@\n1 MARR\n2 DATE {day} {late}\n2 PLAC {place}\n1 NOTE Wedding of {given}, {word}\n"
    "0 @F2@ FAM\n1 HUSB @D3@\n1 WIFE @D2@\n1 CHIL @D1@\n1 MARR\n2 DATE 1895\n2 PLAC Oldtown\n"
)
SOURCES = "0 @S1@ SOUR\n1 TITL Birth certificate, {day} {year}, {place}\n1 NOTE {word}\n0 @S2@ SOUR\n1 TITL Parish register of Oldtown\n"


def tree(words, kind, mentions, version="5.5.1"):
    """One file; ``mentions`` says which dead person (0 to 2) gets which of the texts above."""
    dead = [record + "".join(f"{MENTIONS[text]}\n" for text, who in mentions if who == n) for n, record in enumerate(DEAD)]
    living = "0 @L@ INDI\n1 NAME {given} /{surname}/\n2 NICK {nick}\n1 SEX F\n" + LIVING[kind] + DETAILS + "1 FAMS @F1@\n"
    child = "0 @K@ INDI\n1 NAME {word} /{surname}/\n1 BIRT\n2 DATE {late}\n2 PLAC {place}\n1 FAMC @F1@\n"
    # Braces occur in the templates only, so the words of ONE and TWO fill the whole file at once.
    body = "".join(dead) + living + child + FAMILIES + SOURCES
    return f"0 HEAD\n1 GEDC\n2 VERS {version}\n1 CHAR UTF-8\n" + body.format(**words) + "0 TRLR\n"


OTHER = (
    "0 HEAD\n"
    + DEAD[1].replace("1870", "1871")
    + "0 @X@ INDI\n1 NAME Arno /Kettle/\n1 BIRT\n2 DATE 1901\n1 DEAT\n2 DATE 2002\n0 TRLR\n"
)


def calls(text, **options):
    """Every tool that reads a family tree, in all its forms."""
    one = {"gedcom_text": text, **options}
    yield "gedcom_parse_summary", one
    yield "gedcom_validate", {**one, "limit": 1000}
    yield "gedcom_validate", {**one, "limit": 1, "offset": 1}
    for xref in ("@D1@", "@D3@", "@L@", "@K@", "@NOBODY@"):
        yield "gedcom_trace_lineage", {**one, "xref": xref, "direction": "both"}
        yield "gedcom_ahnentafel", {**one, "xref": xref}
        yield "gedcom_ahnentafel", {**one, "xref": xref, "format": "markdown"}
        yield "gedcom_export_atlas", {**one, "root_xref": xref, "include_html": True}
    yield "gedcom_export_atlas", {**one, "include_html": False}
    for version in ("5.5.1", "7.0"):
        yield "gedcom_export_gedcom", {**one, "gedcom_version": version}
    for words in (ONE, TWO):
        for query in words.values():
            yield "gedcom_search_people", {**one, "query": query}
    for query in ("Kettle", "Living", "Private", "Oldtown", "1980-2020", "1901"):
        yield "gedcom_search_people", {**one, "query": query}
    yield "gedcom_diff_trees", {"gedcom_text_a": text, "gedcom_text_b": OTHER, **options}
    yield "gedcom_diff_trees", {"gedcom_text_a": OTHER, "gedcom_text_b": text, **options}


def answers(text, **options):
    srv = server.GenealogyMCPServer()
    out = []
    for name, arguments in calls(text, **options):
        request = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": arguments}}
        asked = {key: value for key, value in arguments.items() if not key.startswith("gedcom_text")}
        out.append((name, asked, json.dumps(srv.handle_request(request), ensure_ascii=False)))
    return out


def compare(kind, mentions, **options):
    """Names of the tools whose answers differ between the two files."""
    first, second = (answers(tree(words, kind, mentions), **options) for words in (ONE, TWO))
    return [(name, asked, a, b) for (name, asked, a), (_, _, b) in zip(first, second, strict=True) if a != b]


def everything(seed):
    rng = random.Random(seed)
    return [(text, rng.randrange(len(DEAD))) for text in rng.sample(range(len(MENTIONS)), len(MENTIONS))]


@pytest.mark.parametrize("kind", LIVING)
def test_the_answers_are_the_same_whatever_the_living_are_called(kind):
    for seed in range(2):
        assert compare(kind, everything(seed), reference_year=2026) == []


@pytest.mark.parametrize("year", [1800, 2026, 2200])
def test_no_reference_year_brings_a_living_person_out(year):
    assert compare("plain", everything(5), reference_year=year) == []


def words_shown(**options):
    words = [word for key, word in ONE.items() if key not in ("day", "late", "year")]
    for name, asked, answer in answers(tree(ONE, "plain", everything(9)), **options):
        # the search repeats the question
        yield name, asked, {word for word in words if word != asked.get("query") and word.lower() in answer.lower()}


def test_no_word_about_the_living_is_in_any_answer():
    for name, asked, shown in words_shown():
        assert shown == set(), (name, asked)
    # Control: with redaction off they are there.
    assert set().union(*(shown for *_, shown in words_shown(redact_living=False))) >= {
        ONE[key] for key in ("given", "surname", "place", "word")
    }


def test_control_without_redaction_the_same_comparison_finds_the_living():
    found = {name for name, *_ in compare("plain", everything(0), reference_year=2026, redact_living=False)}
    assert found >= {
        "gedcom_parse_summary",
        "gedcom_trace_lineage",
        "gedcom_ahnentafel",
        "gedcom_export_atlas",
        "gedcom_export_gedcom",
        "gedcom_search_people",
    }


def test_errors_about_a_file_do_not_quote_it(tmp_path):
    """A file that cannot be decoded, has no header or is no tree: the message must be the same for both files."""
    srv = server.GenealogyMCPServer()
    replies = []
    for words in (ONE, TWO):
        text = tree(words, "plain", everything(1))
        files = {
            "wrong label": text.encode("utf-8") + b"0 @Z@ INDI\n1 NAME \xff\xfe\xe9\n",
            "ansel label": text.replace("CHAR UTF-8", "CHAR ANSEL").encode("utf-8")
            + "0 @Z@ INDI\n1 NAME Zo\u00eb \u017bak\n".encode(),
            "unknown label": text.replace("CHAR UTF-8", "CHAR KLINGON").encode("utf-8") + b"\xff",
            "no header": text.removeprefix("0 HEAD\n").encode("utf-8"),
            "half a UTF-16 file": text.encode("utf-16")[:-1],
        }
        for label, data in files.items():
            path = tmp_path / "t.ged"
            path.write_bytes(data)
            request = {"name": "gedcom_parse_summary", "arguments": {"gedcom_path": str(path)}}
            reply = srv.handle_request({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": request})
            # The place of the bad byte helps the user and moves with the length of the file.
            replies.append((label, re.sub(r"\b(byte|position) \d+\b", r"\1 N", json.dumps(reply, ensure_ascii=False))))
    half = len(replies) // 2
    assert replies[:half] == replies[half:]
    assert sum('"isError": true' in reply for _, reply in replies[:half]) >= 3


def test_the_vault_check_takes_nobody_under_110_for_dead(tmp_path):
    """The command line refuses a lower limit; with 80 years the server passed a person born in 1940."""
    (tmp_path / "p.md").write_text("---\nid: P1\ntype: person\nname: Zelphinia\nbirth_year: 1940\n---\n", encoding="utf-8")
    srv = server.GenealogyMCPServer()

    def check(**options):
        request = {
            "name": "vault_validate_markdown",
            "arguments": {"vault_path": str(tmp_path), "reference_year": 2026, **options},
        }
        return srv.handle_request({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": request})

    assert "'living_cutoff_years' must be >= 110" in json.dumps(check(living_cutoff_years=80))
    codes = [issue["code"] for issue in json.loads(check()["result"]["content"][0]["text"])["issues"]]
    assert "unmarked_living_person" in codes
