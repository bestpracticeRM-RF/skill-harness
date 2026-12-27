import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LOG_RUN = ROOT / "tools" / "log_run.py"
REPORT = ROOT / "tools" / "runs_report.py"
EXAMPLE = ROOT / "skills" / "example-check-image-tag"
SAMPLE = ROOT / "runs" / "runs.sample.jsonl"


class ToolsTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.skills = self.base / "skills"
        shutil.copytree(EXAMPLE, self.skills / EXAMPLE.name)
        self.journal = self.base / "runs" / "runs.jsonl"

    def log(self, *args):
        command = [
            sys.executable,
            str(LOG_RUN),
            "--journal",
            str(self.journal),
            "--skills-dir",
            str(self.skills),
            *args,
        ]
        return subprocess.run(command, text=True, capture_output=True, timeout=60)

    def report(self, *args, journal=None):
        command = [
            sys.executable,
            str(REPORT),
            "--journal",
            str(journal or self.journal),
            "--skills-dir",
            str(self.skills),
            *args,
        ]
        return subprocess.run(command, text=True, capture_output=True, timeout=60)

    def test_log_and_report(self):
        proc = self.log(
            "--skill", EXAMPLE.name,
            "--request", "проверь тег образа у demo-api",
            "--exit-code", "1",
            "--verdict", "ok",
            "--reviewer", "сильная модель",
        )
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        lines = self.journal.read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(lines), 1)
        record = json.loads(lines[0])
        self.assertEqual(record["version"], 1)
        self.assertEqual(record["verdict"], "ok")
        self.assertEqual(record["iterations"], 1)
        self.assertIs(record["human_override"], False)

        report = self.report("--json")
        self.assertEqual(report.returncode, 0, report.stdout + report.stderr)
        payload = json.loads(report.stdout)
        self.assertEqual(payload["records"], 1)
        self.assertEqual(payload["skills"][EXAMPLE.name]["ok"], 1)
        self.assertEqual(payload["skills"][EXAMPLE.name]["first_try"], 1)

    def test_log_appends_without_changing_previous(self):
        self.log("--skill", EXAMPLE.name, "--request", "первый", "--verdict", "ok")
        first = self.journal.read_text(encoding="utf-8")
        self.log("--skill", EXAMPLE.name, "--request", "второй", "--verdict", "rejected")
        lines = self.journal.read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(lines), 2)
        self.assertTrue(first.startswith(lines[0]))

    def test_reject_unknown_verdict(self):
        proc = self.log("--skill", EXAMPLE.name, "--request", "запрос", "--verdict", "maybe")
        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
        self.assertFalse(self.journal.exists())

    def test_reject_unknown_skill(self):
        proc = self.log("--skill", "no-such-skill", "--request", "запрос", "--verdict", "ok")
        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
        self.assertIn("нет в", proc.stdout)

    def test_reject_secret_like_notes(self):
        proc = self.log(
            "--skill", EXAMPLE.name,
            "--request", "запрос",
            "--verdict", "ok",
            "--notes", "token=abc123",
        )
        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
        self.assertIn("секрет", proc.stdout)
        self.assertFalse(self.journal.exists())

    def test_reject_long_request(self):
        proc = self.log("--skill", EXAMPLE.name, "--request", "x" * 301, "--verdict", "ok")
        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
        self.assertIn("длиннее", proc.stdout)

    def test_report_missing_journal(self):
        proc = self.report()
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("Журнал не найден", proc.stdout)

    def test_report_flags_invalid_line(self):
        self.journal.parent.mkdir(parents=True, exist_ok=True)
        self.journal.write_text('{"ts": "нет"}\n', encoding="utf-8")
        proc = self.report()
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        self.assertIn("строка 1", proc.stdout)

    def test_report_marks_degrading_skill(self):
        self.log("--skill", EXAMPLE.name, "--request", "удачный", "--verdict", "ok")
        for _ in range(5):
            self.log("--skill", EXAMPLE.name, "--request", "неудачный", "--verdict", "rejected")
        proc = self.report()
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("деградирует", proc.stdout)

    def test_sample_journal_is_valid(self):
        proc = self.report("--json", journal=SAMPLE)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        payload = json.loads(proc.stdout)
        self.assertGreater(payload["records"], 0)
        self.assertEqual(payload["invalid"], [])


if __name__ == "__main__":
    unittest.main()
