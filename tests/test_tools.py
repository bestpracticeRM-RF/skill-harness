import json
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from harness_cli import ROOT, cli
from regress_fixtures import write_regress_subset

EXAMPLE = ROOT / "skills" / "example-check-image-tag"
SAMPLE = ROOT / "runs" / "runs.sample.jsonl"


class ToolsTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.skills = self.base / "skills"
        shutil.copytree(EXAMPLE, self.skills / EXAMPLE.name)
        self.skill_file = self.skills / EXAMPLE.name / "SKILL.md"
        self.original = self.skill_file.read_text(encoding="utf-8")
        self.version = re.search(r"^version: [0-9]+$", self.original, flags=re.MULTILINE).group()
        self.journal = self.base / "runs" / "runs.jsonl"
        self.regress = write_regress_subset(self.base / "kit" / "REGRESS.md", [EXAMPLE.name])

    def log(self, *args):
        command = [
            *cli("log"),
            "--journal",
            str(self.journal),
            "--skills-dir",
            str(self.skills),
            *args,
        ]
        return subprocess.run(command, text=True, capture_output=True, timeout=60)

    def report(self, *args, journal=None):
        command = [
            *cli("report"),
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
        self.assertEqual(f"version: {record['version']}", self.version)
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

    def test_safe_mentions_of_credentials(self):
        for text in ("проверь, нет ли секрета в рендере", "проверь тег у Secret-манифеста",
                     "проверь токен доступа", "проверь API key", "проверь пароль",
                     "проверь секрет: есть ли утечка", "проверь токен: действителен ли",
                     "secret: check", "token: check in render"):
            proc = self.log("--skill", EXAMPLE.name, "--request", text, "--verdict", "ok")
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)

    def test_reject_values_without_echo(self):
        for text in ('{"token": "FAKE_MARKER"}', "пароль: FAKE_MARKER", "Bearer FAKE_MARKER",
                     "--api-key FAKE_MARKER", "access_token=FAKE_MARKER", "secret FAKE_MARKER",
                     "-----BEGIN RSA PRIVATE KEY-----", "https://user:FAKE_MARKER@host.invalid",
                     "secret: hunter2", 'token: "abc"', "пароль: abc12345",
                     "token=abc", "token: abc", "пароль: abc", "secret: abc", "password: qwerty",
                     "пароль: вася", "секрет: абв", "token: вася", "пароль=секрет",
                     "token=FAKE_MARKER для теста", "пароль=пример на стенде",
                     "password=demo, проверь", "secret: abc в тесте", "token=ok"):
            with self.subTest(text=text):
                proc = self.log("--skill", EXAMPLE.name, "--request", text, "--verdict", "ok")
                self.assertEqual(proc.returncode, 2)
                self.assertNotIn("FAKE_MARKER", proc.stdout + proc.stderr)
                self.assertFalse(self.journal.exists())

    def test_reject_path_as_skill(self):
        proc = self.log("--skill", "../skills/" + EXAMPLE.name, "--request", "test", "--verdict", "ok")
        self.assertEqual(proc.returncode, 2)
        self.assertFalse(self.journal.exists())

    def test_separate_versions_and_neutral_outcomes(self):
        for v, verdict in [(1, "rejected"), (1, "rejected"), (2, "ok"), (2, "needs-data"), (2, "aborted")]:
            proc = self.log("--skill", EXAMPLE.name, "--request", "test", "--version", str(v),
                            "--verdict", verdict)
            self.assertEqual(proc.returncode, 0, proc.stdout)
        payload = json.loads(self.report("--window", "2", "--json").stdout)
        current = payload["skills"][EXAMPLE.name]
        self.assertFalse(current["degrading"])
        self.assertEqual((current["version"], current["runs"], current["evaluated"]), (2, 3, 1))
        self.assertEqual((current["first_try_rate"], current["recent_ok_rate"]), (1, 1))
        self.assertTrue(payload["versions"][EXAMPLE.name]["1"]["degrading"])

    def test_no_evaluated_runs(self):
        self.log("--skill", EXAMPLE.name, "--request", "test", "--verdict", "needs-data")
        item = json.loads(self.report("--json", "--window", "1").stdout)["skills"][EXAMPLE.name]
        self.assertFalse(item["degrading"])
        self.assertIsNone(item["first_try_rate"])
        self.assertIsNone(item["recent_ok_rate"])
        self.assertIn("недостаточно данных", self.report().stdout)

    def test_empty_json_and_invalid_threshold(self):
        self.assertEqual(json.loads(self.report("--json").stdout)["records"], 0)
        for threshold in ("-1", "1.1", "nan"):
            self.assertEqual(self.report("--threshold", threshold).returncode, 2)

    def test_journal_without_final_newline(self):
        self.log("--skill", EXAMPLE.name, "--request", "test", "--verdict", "ok")
        original = self.journal.read_bytes().rstrip()
        self.journal.write_bytes(original)
        proc = self.log("--skill", EXAMPLE.name, "--request", "test", "--verdict", "ok")
        self.assertEqual(proc.returncode, 0, proc.stdout)
        self.assertTrue(self.journal.read_bytes().startswith(original + b"\n"))
        self.assertEqual(json.loads(self.report("--json").stdout)["records"], 2)

    def test_isolate_practice_and_classify_real_rejections(self):
        args = ["--skill", EXAMPLE.name, "--request", "test"]
        self.assertEqual(self.log(*args, "--verdict", "rejected", "--failure-class", "spec").returncode, 0)
        self.assertEqual(self.log(*args, "--verdict", "ok", "--run-kind", "regression").returncode, 0)
        self.assertEqual(self.log(*args, "--verdict", "ok", "--failure-class", "spec").returncode, 2)
        live = json.loads(self.report("--json").stdout)
        self.assertEqual(live["records"], 1)
        self.assertEqual(live["skills"][EXAMPLE.name]["failure_classes"], {"spec": 1})
        tests = json.loads(self.report("--json", "--run-kind", "regression").stdout)
        self.assertEqual(tests["skills"][EXAMPLE.name]["ok"], 1)

    def test_brief_filters_old_and_practice_and_omits_free_text(self):
        command = [*cli("brief"), "--skill", EXAMPLE.name,
                   "--journal", str(self.journal), "--skills-dir", str(self.skills),
                   "--regress", str(self.regress)]

        def brief():
            return subprocess.check_output(command, text=True, timeout=60)

        self.assertIn("Данных для изменения инструкции недостаточно", brief())
        self.assertFalse(self.journal.exists())
        for extra in (["--version", "1"], ["--run-kind", "regression"], ["--failure-class", "skill"]):
            result = self.log("--skill", EXAMPLE.name, "--request", "PRIVATE_REQUEST", "--notes",
                              "PRIVATE_NOTE", "--verdict", "rejected", *extra)
            self.assertEqual(result.returncode, 0, result.stdout)
        text = brief()
        self.assertIn("Строка 3, причина skill", text)
        self.assertNotIn("Строка 1", text)
        self.assertNotIn("Строка 2", text)
        self.assertIn("R-001", text)
        self.assertNotIn("PRIVATE_", text)

    def test_brief_isolated_from_other_skills(self):
        other_name = "second-check-image-tag"
        other = self.skills / other_name
        shutil.copytree(EXAMPLE, other)
        other_skill = other / "SKILL.md"
        other_skill.write_text(
            other_skill.read_text(encoding="utf-8").replace(
                f"name: {EXAMPLE.name}", f"name: {other_name}"
            ),
            encoding="utf-8",
        )
        extra = "\n".join([
            f"| R-101 | {other_name} | Запрос 1 | Ожидание 1 | фикстура | 2026-12-31 | активен | успех | вручную |",
            f"| R-102 | {other_name} | Запрос 2 | Ожидание 2 | фикстура | 2026-12-31 | активен | отказ | вручную |",
            f"| R-103 | {other_name} | Запрос 3 | Ожидание 3 | фикстура | 2026-12-31 | активен | нет данных | вручную |",
            f"| R-104 | {other_name} | Запрос 4 | Ожидание 4 | фикстура | 2026-12-31 | активен | выбор | вручную |",
            f"| R-105 | {other_name} | Запрос 5 | Ожидание 5 | фикстура | 2026-12-31 | активен | контрпример | вручную |",
        ])
        self.regress.write_text(self.regress.read_text(encoding="utf-8").rstrip() + "\n" + extra + "\n",
                                encoding="utf-8")
        proc = subprocess.run(
            [*cli("brief"), "--skill", EXAMPLE.name, "--journal", str(self.journal),
             "--skills-dir", str(self.skills), "--regress", str(self.regress)],
            text=True, capture_output=True, timeout=60,
        )
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("R-001", proc.stdout)
        self.assertNotIn("R-101", proc.stdout)
        self.assertNotIn(other_name, proc.stdout)
        self.assertIn("Рабочих прогонов этой версии — 0.", proc.stdout)

    def test_brief_tolerates_legacy_table_warning(self):
        legacy = self.base / "REGRESS.md"
        legacy.write_text(
            "\n".join([
                "# Набор", "",
                "| ID | Скилл | Запрос | Ожидание | Источник | Дата | Статус |",
                "|---|---|---|---|---|---|---|",
                f"| R-001 | {EXAMPLE.name} | Запрос | Ожидание | тест | 2026-12-30 | активен |",
                "",
            ]),
            encoding="utf-8",
        )
        command = [*cli("brief"), "--skill", EXAMPLE.name,
                   "--journal", str(self.journal), "--skills-dir", str(self.skills),
                   "--regress", str(legacy)]
        proc = subprocess.run(command, text=True, capture_output=True, timeout=60)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("R-001 (вид не указан, вручную)", proc.stdout)

    def test_brief_rejects_broken_table(self):
        broken = self.base / "REGRESS.md"
        broken.write_text("broken", encoding="utf-8")
        command = [*cli("brief"), "--skill", EXAMPLE.name,
                   "--journal", str(self.journal), "--skills-dir", str(self.skills),
                   "--regress", str(broken)]
        proc = subprocess.run(command, text=True, capture_output=True, timeout=60)
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)

    def test_invalid_line_does_not_echo_input(self):
        self.journal.parent.mkdir(parents=True)
        self.journal.write_text('{"PRIVATE_FIELD": 1}\n{"ts": "first", "ts": "second"}\n', encoding="utf-8")
        result = self.report("--json")
        self.assertEqual(result.returncode, 1)
        self.assertNotIn("PRIVATE_FIELD", result.stdout)
        self.assertEqual(len(json.loads(result.stdout)["invalid"]), 2)

    def test_front_matter_version_is_yaml(self):
        args = ["--skill", EXAMPLE.name, "--request", "test", "--verdict", "ok"]
        self.skill_file.write_text(self.original.replace(self.version, "version: 17  # revision"), encoding="utf-8")
        self.assertEqual(self.log(*args).returncode, 0)
        self.assertEqual(json.loads(self.journal.read_text(encoding="utf-8"))["version"], 17)
        self.skill_file.write_text(self.original.replace(self.version, "version: 1\nversion: 2"), encoding="utf-8")
        self.assertEqual(self.log(*args).returncode, 2)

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
