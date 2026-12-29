"""Summarize pytest-cov reports and enforce the PRD target for each package."""

import json
from pathlib import Path

MINIMUM = 90


def main() -> int:
    print(f"## Test coverage (minimum {MINIMUM}% per column)")
    print()
    print("| Package | Statements | Branches | Combined |")
    print("| --- | ---: | ---: | ---: |")
    failures = []
    for package in ("kit", "mcp"):
        # pytest-cov erases .coverage.* when the next suite starts.
        path = Path(f"coverage-{package}.json")
        if not path.is_file():
            failures.append(f"Missing coverage report for open-genealogy-{package}.")
            continue
        totals = json.loads(path.read_text(encoding="utf-8"))["totals"]
        if not totals.get("num_branches"):
            failures.append(f"Missing branch data for open-genealogy-{package}.")
            continue
        scores = {
            "Statements": totals["percent_statements_covered"],
            "Branches": totals["percent_branches_covered"],
            "Combined": totals["percent_covered"],
        }
        row = " | ".join(f"{value:.2f}%" for value in scores.values())
        print(f"| open-genealogy-{package} | {row} |")
        # Compare before rounding. A high statement count can mask untested branches in the combined score.
        for column, value in scores.items():
            if value < MINIMUM:
                failures.append(f"open-genealogy-{package} {column} fell below {MINIMUM}% ({value}%).")
    for failure in failures:
        print(f"\n**{failure}**")
    return int(bool(failures))


if __name__ == "__main__":
    raise SystemExit(main())
