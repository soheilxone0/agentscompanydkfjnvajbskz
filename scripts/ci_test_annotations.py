"""Expose failed pytest case names as GitHub annotations, without test output.

Pytest's full output remains in the CI log. Only identifiers and exception
class names from a JUnit report are surfaced here, not assertion values or
provider/test data, which could contain sensitive text.
"""
from __future__ import annotations

import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path


def escape(value: str) -> str:
    return value.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")


def annotate(path: Path) -> None:
    try:
        root = ET.parse(path).getroot()
    except (OSError, ET.ParseError):
        print("::error title=Pytest report unavailable::The failed test run did not produce a readable JUnit report.")
        return
    failures = []
    for case in root.iter("testcase"):
        problem = case.find("failure")
        if problem is None:
            problem = case.find("error")
        if problem is not None:
            identifier = f"{case.get('classname', 'tests')}::{case.get('name', 'unknown')}"
            kind = problem.get("type", "failure")
            # Pytest's JUnit traceback normally ends with a file:line marker.
            # Only extract a simple relative path and digits, never values or
            # messages from the failure body.
            locations = re.findall(r"(?m)^(tests/[A-Za-z0-9_./-]+\.py):(\d+)(?::|$)", problem.text or "")
            location = locations[-1] if locations else None
            failures.append((identifier[:300], kind[:100], location))
    for identifier, kind, location in failures[:20]:
        position = f"file={location[0]},line={location[1]}," if location else ""
        print(f"::error {position}title=Pytest failure::{escape(identifier)} ({escape(kind)})")
    if not failures:
        print("::error title=Pytest failed::No individual failures were present in the JUnit report.")
    elif len(failures) > 20:
        print(f"::error title=Pytest failures::{len(failures) - 20} additional failures are in the CI log.")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("Usage: ci_test_annotations.py path/to/report.xml")
    annotate(Path(sys.argv[1]))
