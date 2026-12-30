"""Запуск unittest для обеих версий CLI. Вывод тестов не служит отчётом."""
import json
from pathlib import Path
import sys
import unittest


class Results(unittest.TextTestResult):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.passed = set()

    def addSuccess(self, test):
        super().addSuccess(test)
        self.passed.add(test.id())


def run_tests(directory):
    suite = unittest.TestLoader().discover(str(directory))
    if not suite.countTestCases():
        print("ERROR: тесты не найдены")
        return {"ok": False, "passed": []}
    result = unittest.TextTestRunner(resultclass=Results, stream=sys.stdout).run(suite)
    return {"ok": result.wasSuccessful(), "passed": sorted(result.passed)}


if __name__ == "__main__":
    report = run_tests(sys.argv[1])
    Path(sys.argv[2]).write_text(json.dumps(report), encoding="utf-8")
