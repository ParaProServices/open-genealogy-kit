# Python CI

The [workflow](../.github/workflows/ci.yml) runs the two package suites separately on Linux, Windows and macOS with Python 3.11 and 3.14. Ubuntu with Python 3.11 also reports coverage on every pull request. Each package must meet the [PRD target](PRD.md) of **90%** for statements, branches and the combined score. The job summary shows two decimal places. The per-package checks use unrounded scores.

## Coverage baseline

These measurements are from commit `fd32bb6827ce4b174d7a19d68af7a71a4e02e890` on Ubuntu with Python 3.11.18, pytest 9.2.0, pytest-cov 7.0.0 and coverage.py 7.13.0. Each row includes only that package’s own suite.

| Package | Statements | Branches | Combined |
| --- | ---: | ---: | ---: |
| open-genealogy-kit | 4,342 / 4,455 (97.46%) | 1,947 / 2,062 (94.42%) | 96.50% |
| open-genealogy-mcp | 930 / 970 (95.88%) | 383 / 414 (92.51%) | 94.87% |

## Run locally

From the repository root, use a Python 3.11 virtual environment. The tools below are for development only.

```sh
python -m pip install ruff==0.17.8 mypy==2.1.0
python -m pip install build==1.6.1 pytest==9.2.0
python -m pip install -e packages/open-genealogy-kit
python -m pip install --no-deps -e packages/open-genealogy-mcp
python -m pip install pytest-cov==7.0.0 coverage==7.13.0
```

After installation, the following checks run offline. Strict mypy checks both `src` directories, including the [public API](INTERFACE-CONTRACT.md). The two platforms exercise the Unix and Windows file-locking paths.

```sh
ruff check packages/ scripts/
ruff format --check packages/ scripts/
mypy --platform linux
mypy --platform win32
pytest --cov=open_genealogy --cov-branch --cov-precision=2 --cov-fail-under=90 --cov-report=term-missing --cov-report=json:coverage-kit.json packages/open-genealogy-kit/tests -v
pytest --cov=open_genealogy_mcp --cov-branch --cov-precision=2 --cov-fail-under=90 --cov-report=term-missing --cov-report=json:coverage-mcp.json packages/open-genealogy-mcp/tests -v
python scripts/check_coverage.py
```

## GEDCOM checks

The [compatibility tests](../packages/open-genealogy-kit/tests/test_gedcom_exports.py) use four hand-written files for the same invented family. They model selected export conventions and contain no data from a real tree.

- [Gramps](https://github.com/gramps-project/gramps/blob/master/gramps/plugins/export/exportgedcom.py) exercises name parts, `_RUFNAME` and continued notes.
- [webtrees](https://github.com/fisharebest/webtrees/blob/main/app/GedcomRecord.php) exercises line-level `RESN` restrictions.
- [Ancestry](https://gedcompublisher.com/en/ancestryfamilytrees.htm) exercises citations and a linked media URL under `example.invalid`.
- [FamilySearch](https://www.familysearch.org/en/innovate/export) exercises [GEDCOM 7](https://gedcom.io/specifications/FamilySearchGEDCOMv7.html) external identifiers, shared notes and `@VOID@`.

The [malformed-input tests](../packages/open-genealogy-kit/tests/test_gedcom_properties.py) report the seed for each mutation so a failure can be replayed. The [growth test](../packages/open-genealogy-kit/tests/test_audit_core_growth.py) generates files with 2,500 and 10,000 people. It times `validate_gedcom` and `diff_trees` separately after parsing. For each operation the fastest of three CPU times on the large tree must stay below eight times the small-tree time plus 50 ms.
