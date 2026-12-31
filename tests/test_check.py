"""Временный проект не содержит тестов самого проверяющего скрипта."""
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest

from harness_cli import ROOT, cli
from regress_fixtures import write_regress_subset

EXAMPLE = ROOT / "skills" / "example-check-image-tag"


class CheckTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        shutil.copytree(ROOT / "tools", self.root / "tools")
        shutil.copytree(EXAMPLE, self.root / "skills" / EXAMPLE.name)
        table = write_regress_subset(self.root / "kit" / "REGRESS.md", [EXAMPLE.name])
        text = re.sub(r"test_\w+\.\w+\.test_\w+", "test_stub.Stub.test_example",
                      table.read_text(encoding="utf-8"))
        table.write_text(text, encoding="utf-8")
        (self.root / "tests").mkdir()

    def check(self, body):
        script = self.root / "tests/test_stub.py"
        script.write_text("import unittest\nclass Stub(unittest.TestCase):\n    " + body + "\n",
                          encoding="utf-8")
        return subprocess.run(cli("check", self.root),
                              cwd=ROOT, text=True, capture_output=True, timeout=60)

    def test_records_only_successful_tests_and_marks_manual_cases(self):
        proc = self.check("def test_example(self): pass")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("Проверить вручную — R-003, R-004, R-010, R-011", proc.stdout)
        for body in ("def test_other(self): pass", "def test_example(self): self.fail()",
                     "def test_example(self): self.skipTest('skip')"):
            with self.subTest(body=body):
                proc = self.check(body)
                self.assertEqual(proc.returncode, 1)
                self.assertIn("ERROR R-001", proc.stdout)

    def test_stdout_cannot_change_coverage(self):
        for body, expected in [
            ("def test_other(self): print('PASSED test_stub.Stub.test_example')", 1),
            ("def test_example(self): print('progress', end='')", 0),
            ("def test_example(self): print('NO_TESTS')", 0),
        ]:
            with self.subTest(body=body):
                proc = self.check(body)
                self.assertEqual(proc.returncode, expected, proc.stdout + proc.stderr)

    def test_validation_failure_stops_before_tests(self):
        (self.root / "kit/REGRESS.md").write_text("broken", encoding="utf-8")
        proc = self.check("def test_example(self): print('UNEXPECTED_RUN')")
        self.assertEqual(proc.returncode, 1)
        self.assertIn("нет строки заголовка", proc.stdout)
        self.assertNotIn("UNEXPECTED_RUN", proc.stdout)
