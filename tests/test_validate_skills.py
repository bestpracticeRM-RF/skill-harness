import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from harness_cli import ROOT, cli
from regress_fixtures import write_regress_subset

EXAMPLE = ROOT / "skills" / "example-check-image-tag"

FORBIDDEN_BLOCK = (
    "forbidden:\n"
    "  - Обращение к кластеру\n"
    "  - Изменение файлов проекта\n"
    "  - Печать полного YAML и значений Secret\n"
)

REGRESS_HEADER = "| ID | Скилл | Запрос | Ожидание | Источник | Дата | Статус |"
REGRESS_SEPARATOR = "|---|---|---|---|---|---|---|"
REGRESS_ROW = "| R-001 | example-check-image-tag | Запрос | Ожидание | тест | 2026-12-27 | активен |"


class ValidatorTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.skills = self.base / "skills"
        self.skill = self.skills / EXAMPLE.name
        shutil.copytree(EXAMPLE, self.skill)
        self.skill_file = self.skill / "SKILL.md"
        self.original = self.skill_file.read_text(encoding="utf-8")

    def validate(self, *extra, regress=None):
        command = [*cli("validate"), "--skills-dir", str(self.skills)]
        if regress is None:
            command.append("--no-regress")
        else:
            command += ["--regress", str(regress)]
        command += list(extra)
        return subprocess.run(command, text=True, capture_output=True, timeout=60)

    def write(self, text):
        self.skill_file.write_text(text, encoding="utf-8")

    def assert_error(self, proc, fragment):
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        self.assertIn(fragment, proc.stdout)

    def write_regress(self, *rows):
        path = self.base / "REGRESS.md"
        path.write_text(
            "\n".join(["# Набор", "", REGRESS_HEADER, REGRESS_SEPARATOR, *rows, ""]),
            encoding="utf-8",
        )
        return path

    def test_example_is_valid(self):
        proc = self.validate()
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("ошибок: 0", proc.stdout)

    def test_project_passes_with_regress(self):
        proc = subprocess.run(
            cli("validate"),
            text=True,
            capture_output=True,
            timeout=60,
            cwd=str(ROOT),
        )
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("ошибок: 0", proc.stdout)

    def test_name_mismatch(self):
        self.write(self.original.replace("name: example-check-image-tag", "name: other-name"))
        self.assert_error(self.validate(), "не совпадает с именем каталога")

    def test_unknown_field(self):
        self.write(self.original.replace("effects: none", "effects: none\nowner: someone"))
        self.assert_error(self.validate(), "неизвестное поле контракта: owner")

    def test_missing_forbidden(self):
        self.write(self.original.replace(FORBIDDEN_BLOCK, ""))
        self.assert_error(self.validate(), "обязательного поля: forbidden")

    def test_write_tool_requires_approval(self):
        self.write(self.original.replace("  - python\n", "  - python\n  - write\n"))
        self.assert_error(self.validate(), "поле approval")

    def test_external_effects_require_approval(self):
        self.write(self.original.replace("effects: none", "effects: external"))
        self.assert_error(self.validate(), "поле approval")

    def test_unknown_tool(self):
        self.write(self.original.replace("  - python\n", "  - python\n  - teleport\n"))
        self.assert_error(self.validate(), "неизвестный инструмент")

    def test_placeholder_in_body(self):
        self.write(self.original + "\n{{поле}}\n")
        self.assert_error(self.validate(), "шаблонные метки")

    def test_broken_link(self):
        self.write(self.original.replace("(references/diagnostics.md)", "(references/missing.md)"))
        self.assert_error(self.validate(), "несуществующий файл")

    def test_bad_version(self):
        self.write(re.sub(r"^version: \d+", "version: 0", self.original, flags=re.MULTILINE))
        self.assert_error(self.validate(), "поле version")

    def test_description_angle_brackets(self):
        self.write(self.original.replace("«проверь тег образа в рендере»", "«проверь <tag>»"))
        self.assert_error(self.validate(), "угловые скобки")

    def test_checks_outside_skill(self):
        self.write(self.original.replace("  - scripts/check_image_tag.py", "  - ../outside.py"))
        self.assert_error(self.validate(), "выходит за каталог скилла")

    def test_duplicate_front_matter_key(self):
        self.write(self.original.replace("effects: none", "effects: external\neffects: none"))
        self.assert_error(self.validate(), "повтор")

    def test_kubectl_read_requires_approval(self):
        self.write(self.original.replace("  - python\n", "  - kubectl-read\n"))
        self.assert_error(self.validate(), "поле approval")

    def test_local_link_must_stay_inside_skill(self):
        outside = self.skills / "outside.md"
        outside.write_text("external", encoding="utf-8")
        for href in ("../outside.md", "%2e%2e/outside.md#part", outside.as_posix()):
            with self.subTest(href=href):
                self.write(self.original + f"\n[Справка]({href})")
                self.assert_error(self.validate(), "за каталог скилла")

    def test_same_basename_is_not_a_reference(self):
        (self.skill / "assets" / "diagnostics.md").write_text("extra", encoding="utf-8")
        self.assert_error(self.validate("--strict"), "ресурс не подключён")

    def test_symlink_outside_skill(self):
        outside = self.base / "outside.md"
        outside.write_text("external", encoding="utf-8")
        link = self.skill / "ref.md"
        try:
            link.symlink_to(outside)
        except OSError:
            self.skipTest("symlinks unavailable")
        self.write(self.original + "\n[Справка](ref.md)")
        self.assert_error(self.validate(), "за каталог скилла")

    def test_bad_optional_fields(self):
        for text in ("approval: null", "checks: []", "checks: null", "checks: [SKILL.md, SKILL.md]"):
            self.write(self.original.replace("checks:\n  - scripts/check_image_tag.py", text))
            self.assert_error(self.validate(), "поле " + text.split(":")[0])

    def test_missing_skill_file(self):
        self.skill_file.unlink()
        self.assert_error(self.validate(), "нет файла SKILL.md")

    def test_front_matter_not_closed(self):
        lines = self.original.splitlines()
        closing = next(index for index, line in enumerate(lines[1:], start=1) if line.strip() == "---")
        self.write("\n".join(lines[:closing] + lines[closing + 1:]))
        self.assert_error(self.validate(), "front-matter не закрыт")

    def test_regress_valid(self):
        proc = self.validate(regress=self.write_regress(REGRESS_ROW))
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)

    def test_old_table_warns_in_strict_mode(self):
        self.assert_error(self.validate("--strict", regress=self.write_regress(REGRESS_ROW)), "устаревшая")

    def test_missing_regression_kind(self):
        path = write_regress_subset(self.base / "REGRESS.md", [EXAMPLE.name])
        path.write_text(path.read_text(encoding="utf-8").replace("| успех |", "| отказ |"), encoding="utf-8")
        self.assert_error(self.validate(regress=path), "нет активных случаев — успех")

    def test_missing_selection_kind(self):
        path = write_regress_subset(self.base / "REGRESS.md", [EXAMPLE.name])
        path.write_text(path.read_text(encoding="utf-8").replace("| выбор |", "| отказ |"), encoding="utf-8")
        self.assert_error(self.validate(regress=path), "нет активных случаев — выбор")

    def test_missing_selection_counterexample(self):
        path = write_regress_subset(self.base / "REGRESS.md", [EXAMPLE.name])
        path.write_text(path.read_text(encoding="utf-8").replace("| контрпример |", "| выбор |"), encoding="utf-8")
        self.assert_error(self.validate(regress=path), "нет активных случаев — контрпример")

    def conflicts(self):
        return subprocess.run([*cli("conflicts"), "--skills-dir", str(self.skills)],
                              text=True, capture_output=True, timeout=60)

    def add_skill(self, name, triggers, not_for):
        directory = self.skills / name
        shutil.copytree(EXAMPLE, directory)
        text = self.original.replace(f"name: {EXAMPLE.name}", f"name: {name}")
        start, end = text.index("triggers:"), text.index("checks:")
        text = text[:start] + f"triggers: {triggers!r}\nnot_for: {not_for!r}\n" + text[end:]
        (directory / "SKILL.md").write_text(text, encoding="utf-8")

    def test_selection_fields_required_individually(self):
        for field in ("triggers", "not_for"):
            with self.subTest(field=field):
                self.write(re.sub(rf"^{field}:\n(?:  - .*\n)+", "", self.original, flags=re.MULTILINE))
                for proc in (self.validate(), self.conflicts()):
                    self.assert_error(proc, f"нет обязательного поля: {field}")

    def test_conflicts_rejects_invalid_selection_lists(self):
        for field in ("triggers", "not_for"):
            for value in ("[]", "null", "abc", "[false]", "['   ']"):
                with self.subTest(field=field, value=value):
                    self.write(re.sub(rf"^{field}:\n(?:  - .*\n)+", f"{field}: {value}\n",
                                      self.original, flags=re.MULTILINE))
                    self.assert_error(self.conflicts(), f"поле {field}")

    def test_conflicts_groups_each_phrase_once(self):
        self.add_skill("zeta", ["  ПРОВЕРЬ    тег образа в рендере ", "Straße"], ["другой запрос"])
        self.add_skill("alpha", ["проверь тег образа в рендере", "STRASSE", "strasse"], ["другой запрос"])
        for proc in (self.conflicts(), self.validate(), self.validate("--strict")):
            self.assert_error(proc, "общий триггер")
            groups = [line.split("общий триггер ")[1] for line in proc.stdout.splitlines()
                      if "общий триггер " in line]
            self.assertEqual(groups, [
                "«strasse» — alpha, zeta",
                f"«проверь тег образа в рендере» — alpha, {EXAMPLE.name}, zeta",
            ])

    def test_cross_skill_exclusions_and_substrings_are_not_conflicts(self):
        self.add_skill("cluster", ["какой образ запущен в кластере", "проверь тег"],
                       ["проверь тег образа в рендере", "просканируй образы на уязвимости"])
        for proc in (self.conflicts(), self.validate("--strict")):
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)

    def test_semantic_review_is_nonblocking_at_threshold(self):
        self.add_skill("pod-logs", ["покажи логи пода"], ["удали под"])
        self.add_skill("container-logs", ["выведи логи контейнера"], ["удали контейнер"])
        for proc in (self.conflicts(), self.validate(), self.validate("--strict")):
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertEqual(proc.stdout.count("REVIEW "), 1)
            self.assertIn("похожие триггеры (75%) — container-logs «выведи логи контейнера», "
                          "pod-logs «покажи логи пода»", proc.stdout)
            self.assertIn("на ревью: 1", proc.stdout)

    def test_semantic_review_prefers_best_pair_and_orders_results(self):
        self.add_skill("alpha", ["покажи логи пода", "проверь статус сервиса"], ["запрос"])
        self.add_skill("beta", ["выведи логи контейнера", "check service status!"], ["запрос"])
        self.add_skill("gamma", ["get logs of the pod"], ["запрос"])
        proc = self.conflicts()
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        hints = [row.split("триггеры ")[1] for row in proc.stdout.splitlines() if row.startswith("REVIEW ")]
        self.assertEqual(hints, [
            "(100%) — alpha «проверь статус сервиса», beta «check service status!»",
            "(100%) — alpha «покажи логи пода», gamma «get logs of the pod»",
            "(75%) — beta «выведи логи контейнера», gamma «get logs of the pod»",
        ])

    def test_no_review_for_explicit_boundary_or_different_intent(self):
        self.add_skill("alpha", ["покажи логи пода", "лог", "проверь кластер"], ["show pod logs"])
        self.add_skill("beta", ["show pod logs", "удали логи пода", "не покажи логи пода",
                                "logs", "проверь сервис"], ["проверь кластер"])
        proc = self.conflicts()
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertNotIn("REVIEW", proc.stdout)

    def test_distinct_identifiers_and_low_scores_do_not_prompt_review(self):
        self.add_skill("alpha", ["покажи логи пода api-1", "проверь статус сервиса billing",
                                 "show pod"], ["запрос"])
        self.add_skill("beta", ["покажи логи пода api-2", "проверь статус сервиса worker",
                                "show container"], ["запрос"])
        proc = self.conflicts()
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertNotIn("REVIEW", proc.stdout)

    def test_state_words_are_terms_not_identifiers(self):
        self.add_skill("alpha", ["check latest image tag"], ["запрос"])
        self.add_skill("beta", ["check stable image tag"], ["запрос"])
        proc = self.conflicts()
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn(
            "похожие триггеры (75%) — alpha «check latest image tag», beta «check stable image tag»",
            proc.stdout,
        )

    def test_events_forms_review_hint_without_exact_conflict(self):
        self.add_skill("events-a", ["события kubernetes"], ["запрос"])
        self.add_skill("events-b", ["событиями kubernetes"], ["запрос"])
        for proc in (self.conflicts(), self.validate("--strict")):
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertNotIn("общий триггер", proc.stdout)
            self.assertIn("REVIEW ", proc.stdout)
            self.assertIn(
                "похожие триггеры (100%) — events-a «события kubernetes», "
                "events-b «событиями kubernetes»",
                proc.stdout,
            )

    def test_exact_conflict_is_not_repeated_as_review(self):
        self.add_skill("alpha", ["покажи логи пода", "проверь статус сервиса"], ["запрос"])
        self.add_skill("beta", [" ПОКАЖИ  логи пода ", "check service status"], ["запрос"])
        proc = self.conflicts()
        self.assert_error(proc, "общий триггер")
        self.assertNotIn("REVIEW", proc.stdout)

    def test_conflicts_only_checks_selection_and_front_matter(self):
        self.write('---\ntriggers: ["проверить тег"]\nnot_for: ["изменить тег"]\n---\n')
        proc = self.conflicts()
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assert_error(self.validate(), "нет обязательного поля: name")
        self.write('---\ntriggers: ["проверить тег"]\nnot_for: ["ПРОВЕРИТЬ  тег"]\n---\n')
        self.assert_error(self.conflicts(), "пересекаются")
        self.write("---\ntriggers: [\n---\n")
        self.assert_error(self.conflicts(), "YAML")

    def test_triggers_and_not_for(self):
        self.write(re.sub(
            r"triggers:\n(?:  - [^\n]*\n)+",
            "triggers: []\n",
            self.original,
            count=1,
        ))
        self.assert_error(self.validate(), "поле triggers")
        for phrase in ('"проверь тег образа в рендере"', '"  ПРОВЕРЬ   тег образа в рендере  "'):
            with self.subTest(phrase=phrase):
                self.write(self.original.replace(
                    'not_for:\n  - "какой образ запущен в кластере"\n',
                    f"not_for:\n  - {phrase}\n",
                ))
                self.assert_error(self.validate(), "пересекаются")
        self.write(self.original.replace("triggers:", "triggers:\n  - \"\"\n", 1))
        self.assert_error(self.validate(), "поле triggers")

    def test_invalid_test_reference(self):
        path = write_regress_subset(self.base / "REGRESS.md", [EXAMPLE.name])
        path.write_text(path.read_text(encoding="utf-8").replace("| вручную |", "| invalid |"), encoding="utf-8")
        self.assert_error(self.validate(regress=path), "ID теста")

    def test_regress_unknown_skill(self):
        row = REGRESS_ROW.replace("example-check-image-tag", "no-such-skill")
        self.assert_error(self.validate(regress=self.write_regress(row)), "нет в каталоге скиллов")

    def test_regress_duplicate_id(self):
        second = REGRESS_ROW.replace("| Запрос |", "| Другой запрос |")
        self.assert_error(self.validate(regress=self.write_regress(REGRESS_ROW, second)), "уже есть")

    def test_regress_bad_status(self):
        row = REGRESS_ROW.replace("активен", "в работе")
        self.assert_error(self.validate(regress=self.write_regress(row)), "статус")

    def test_regress_calendar_date(self):
        for date in ("2026-02-29", "2026-13-99", "0000-01-01", "2024-2-29"):
            row = REGRESS_ROW.replace("2026-12-27", date)
            self.assert_error(self.validate(regress=self.write_regress(row)), "дата")
        valid = REGRESS_ROW.replace("2026-12-27", "2024-02-29")
        self.assertEqual(self.validate(regress=self.write_regress(valid)).returncode, 0)

    def test_missing_regress_file(self):
        self.assert_error(self.validate(regress=self.base / "missing.md"), "файл не найден")

    def test_strict_turns_warnings_into_errors(self):
        self.skill_file.write_text(self.original, encoding="utf-8")
        (self.skill / "assets" / "unused.md").write_text("не подключён\n", encoding="utf-8")
        proc = self.validate()
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("ресурс не подключён", proc.stdout)
        strict = self.validate("--strict")
        self.assertEqual(strict.returncode, 1, strict.stdout + strict.stderr)

    def test_invalid_yaml_collection_tags_and_constructors(self):
        tools_block = 'allowed_tools:\n  - read\n  - python'
        cases = [
            self.original.replace(tools_block, "allowed_tools: !!str [read, python]", 1),
            self.original.replace(tools_block, "allowed_tools: !typo [read, python]", 1),
            re.sub(r"^description:.*$", "description: !!bool what", self.original,
                   count=1, flags=re.MULTILINE),
            re.sub(r'^version:.*$', 'version: !!int ""', self.original,
                   count=1, flags=re.MULTILINE),
        ]
        for text in cases:
            with self.subTest(snippet=text.splitlines()[8:12]):
                self.write(text)
                self.assert_error(self.validate(), "YAML")
        self.write(self.original.replace(tools_block,
                                         "allowed_tools: !!seq [read, python]", 1))
        proc = self.validate()
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)


if __name__ == "__main__":
    unittest.main()
