#!/usr/bin/env python3
"""Prints a Markdown summary of the JUnit XML reports that match a glob (argument 1)."""
import glob
import sys
import xml.etree.ElementTree as ET

totals = {"tests": 0, "failures": 0, "skipped": 0}
failed = []
for path in glob.glob(sys.argv[1], recursive=True):
    for case in ET.parse(path).getroot().iter("testcase"):
        totals["tests"] += 1
        if case.find("failure") is not None or case.find("error") is not None:
            totals["failures"] += 1
            failed.append(f'{case.get("classname", "")} {case.get("name", "")}'.strip())
        elif case.find("skipped") is not None:
            totals["skipped"] += 1
print("## Test summary")
print(f'{totals["tests"]} tests, {totals["failures"]} failed, {totals["skipped"]} skipped')
for name in failed:
    print(f"- :x: {name}")
