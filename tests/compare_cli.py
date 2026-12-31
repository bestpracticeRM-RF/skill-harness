"""Compare both implementations on local fixtures; no real journal or model calls."""
import argparse
import json
import re
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from harness_cli import ROOT, SCRIPTS
from regress_fixtures import write_regress_subset

SKILL = "example-check-image-tag"


class Compatibility(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "test project"
        for directory in ("kit", "tools"):
            shutil.copytree(ROOT / directory, self.root / directory)
        shutil.copytree(ROOT / "skills" / SKILL, self.root / "skills" / SKILL)
        write_regress_subset(self.root / "kit" / "REGRESS.md", [SKILL])
        self.journal = self.root / "sample.jsonl"

    def both(self, cmd, *args, status=0):
        commands = (
            [sys.executable, "-B", str(self.root / "tools" / SCRIPTS[cmd])],
            [str(self.binary), cmd, "--root", self.root.name],
        )
        output = []
        for prefix in commands:
            proc = subprocess.run([*prefix, *args], cwd=self.root.parent, text=True,
                                  capture_output=True, timeout=60)
            self.assertEqual(proc.returncode, status, proc.stdout + proc.stderr)
            output.append(proc.stdout)
        return output

    def test_compare_reports(self):
        shutil.copyfile(ROOT / "runs/runs.sample.jsonl", self.journal)
        for args in ([], ["--json"], ["--json", "--run-kind", "consistency"]):
            py, go = self.both("report", "--journal", self.journal, *args)
            if "--json" in args:
                self.assertEqual(json.loads(py), json.loads(go))
            else:
                self.assertEqual(py, go)

    def test_each_reads_the_other_journal(self):
        for extra in ([], ["--version", "12"], ["--run-kind", "regression"]):
            self.both("log", "--journal", self.journal, "--skill", SKILL, "--request",
                      "локальная проверка", "--verdict", "rejected", "--failure-class",
                      "spec", "--notes", "PRIVATE_NOTE", "--iterations", "2", *extra)
        records = [json.loads(line) for line in self.journal.read_text(encoding="utf-8").splitlines()]
        self.assertEqual(len(records), 6)
        for row in records:
            del row["ts"]
        self.assertEqual(records[::2], records[1::2])
        for kind in ("real", "regression"):
            py, go = self.both("report", "--journal", self.journal, "--json", "--run-kind", kind)
            self.assertEqual(json.loads(py), json.loads(go))
        py, go = self.both("brief", "--journal", self.journal, "--skill", SKILL)
        self.assertEqual(py, go)
        self.assertNotIn("PRIVATE_NOTE", go)

    def test_invalid_records_and_rounding(self):
        rows = [json.dumps(dict(skill=SKILL, version=1, ts="2026-01-01T10:00:00Z",
                                request="тест", verdict="ok" if i == 0 else "rejected"))
                for i in range(16)]
        rows += ['{"ts": "first", "ts": "duplicate"}', '{"PRIVATE": 123}']
        self.journal.write_text("\n".join(rows), encoding="utf-8")
        py, go = self.both("report", "--journal", self.journal, "--json", "--window", "16", status=1)
        self.assertEqual(json.loads(py), json.loads(go))
        self.assertEqual(json.loads(go)["skills"][SKILL]["first_try_rate"], 0.062)

    def test_check_from_parent_directory(self):
        table = self.root / "kit" / "REGRESS.md"
        text = re.sub(r"test_\w+\.\w+\.test_\w+", "test_stub.Stub.test_ok", table.read_text(encoding="utf-8"))
        table.write_text(text, encoding="utf-8")
        tests = self.root / "tests"
        tests.mkdir()
        (tests / "test_stub.py").write_text(
            "import unittest\nclass Stub(unittest.TestCase):\n    def test_ok(self): pass\n",
            encoding="utf-8",
        )
        for output in self.both("check"):
            self.assertIn("Проверить вручную — R-003, R-004, R-010, R-011", output)
        (tests / "test_stub.py").unlink()
        self.both("check", status=1)

    def test_approval_is_a_list_of_strings(self):
        file = self.root / "skills" / SKILL / "SKILL.md"
        original = file.read_text(encoding="utf-8")
        for value, code in [('no', 1), ('YES', 1), ('Off', 1), ('"no"', 0)]:
            text = original.replace("effects: none", f"effects: external\napproval: [{value}]")
            file.write_text(text, encoding="utf-8")
            py, go = self.both("validate", "--strict", status=code)
            self.assertEqual(py, go)

    def test_review_does_not_block_strict_checks(self):
        other = "render-tag"
        directory = self.root / "skills" / other
        shutil.copytree(self.root / "skills" / SKILL, directory)
        file = directory / "SKILL.md"
        data = file.read_text(encoding="utf-8").replace(SKILL, other)
        start, end = data.index("triggers:"), data.index("not_for:")
        file.write_text(data[:start] + 'triggers: ["check image tag in render"]\n' + data[end:],
                        encoding="utf-8")
        table = self.root / "kit" / "REGRESS.md"
        text = re.sub(r"test_\w+\.\w+\.test_\w+", "test_stub.Stub.test_ok", table.read_text(encoding="utf-8"))
        extra = [line.replace(SKILL, other).replace("R-0", "R-1")
                 for line in text.splitlines() if line.startswith("| R-")]
        table.write_text(text + "\n" + "\n".join(extra) + "\n", encoding="utf-8")
        tests = self.root / "tests"
        tests.mkdir()
        (tests / "test_stub.py").write_text(
            "import unittest\nclass Stub(unittest.TestCase):\n    def test_ok(self): pass\n",
            encoding="utf-8",
        )
        for args in (("conflicts",), ("validate", "--strict"), ("check",)):
            py, go = self.both(*args)
            self.assertEqual(py, go)
            self.assertIn("REVIEW skills: похожие триггеры (100%)", go)
            self.assertIn("на ревью: 1", go)
        self.assertIn("Проверить вручную", go)

    def test_trigger_conflicts_and_missing_fields(self):
        py, go = self.both("conflicts")
        self.assertEqual(py, go)
        directory = self.root / "skills" / "another-skill"
        shutil.copytree(self.root / "skills" / SKILL, directory)
        file = directory / "SKILL.md"
        text = file.read_text(encoding="utf-8").replace(SKILL, directory.name)
        file.write_text(text.replace("проверь тег", "ПРОВЕРЬ   тег"), encoding="utf-8")
        for cmd in ("conflicts", "validate", "check"):
            py, go = self.both(cmd, status=1)
            self.assertEqual(py, go)
            self.assertIn(f"общий триггер «проверь тег образа в рендере» — another-skill, {SKILL}", go)
        start, end = text.index("triggers:"), text.index("checks:")
        file.write_text(text[:start] + text[end:], encoding="utf-8")
        for cmd in ("conflicts", "validate"):
            py, go = self.both(cmd, status=1)
            self.assertEqual(py, go)
            for field in ("triggers", "not_for"):
                self.assertIn(f"нет обязательного поля: {field}", go)

    def test_validate_contract(self):
        file = self.root / "skills" / SKILL / "SKILL.md"
        original = file.read_text(encoding="utf-8")
        for text, code in [(original, 0), (original.replace("effects: none", "effects: external"), 1)]:
            file.write_text(text, encoding="utf-8")
            py, go = self.both("validate", "--strict", status=code)
            self.assertEqual(py, go)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    Compatibility.binary = parser.parse_args().binary.resolve(strict=True)
    unittest.main(argv=[sys.argv[0]])
