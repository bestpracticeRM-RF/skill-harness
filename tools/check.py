#!/usr/bin/env python3
"""Локальная приёмка. Проверяет контракт, запускает тесты и сверяет REGRESS.md."""
import argparse
import sys
import unittest

import validate_skills


class Results(unittest.TextTestResult):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.passed = set()

    def addSuccess(self, test):
        super().addSuccess(test)
        self.passed.add(test.id())


def check_cases(cases, passed):
    failed = []
    manual = []
    for case in cases:
        if case["test"] == "вручную":
            manual.append(case["id"])
        elif case["test"] not in passed:
            failed.append(case["id"])
            print(f"ERROR {case['id']}: нет успешно выполненного теста {case['test']}")
    if manual:
        print("Проверить вручную — " + ", ".join(manual))
    return not failed


def main():
    argparse.ArgumentParser(description=__doc__).parse_args()
    cases = []
    status = validate_skills.main(["--strict"], cases=cases)
    if status:
        return status
    directory = validate_skills.ROOT / "tests"
    if not directory.is_dir():
        print("ERROR: нет каталога tests")
        return 2
    suite = unittest.TestLoader().discover(str(directory))
    if not suite.countTestCases():
        print("ERROR: тесты не найдены")
        return 1
    result = unittest.TextTestRunner(resultclass=Results, stream=sys.stdout).run(suite)
    covered = check_cases(cases, result.passed)
    return 0 if result.wasSuccessful() and covered else 1


if __name__ == "__main__":
    sys.exit(main())
