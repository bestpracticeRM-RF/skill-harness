import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
VALIDATOR = ROOT / "tools" / "validate_skills.py"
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
        command = [sys.executable, str(VALIDATOR), "--skills-dir", str(self.skills)]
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
            [sys.executable, str(VALIDATOR)],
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
        self.write(self.original.replace("version: 1\n", "version: 1\nowner: someone\n"))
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
        self.write(self.original.replace("version: 1", "version: 0"))
        self.assert_error(self.validate(), "поле version")

    def test_description_angle_brackets(self):
        self.write(self.original.replace("«проверь тег образа в рендере»", "«проверь <tag>»"))
        self.assert_error(self.validate(), "угловые скобки")

    def test_checks_outside_skill(self):
        self.write(self.original.replace("  - scripts/check_image_tag.py", "  - ../outside.py"))
        self.assert_error(self.validate(), "выходит за каталог скилла")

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

    def test_regress_unknown_skill(self):
        row = REGRESS_ROW.replace("example-check-image-tag", "no-such-skill")
        self.assert_error(self.validate(regress=self.write_regress(row)), "нет в каталоге скиллов")

    def test_regress_duplicate_id(self):
        second = REGRESS_ROW.replace("| Запрос |", "| Другой запрос |")
        self.assert_error(self.validate(regress=self.write_regress(REGRESS_ROW, second)), "уже есть")

    def test_regress_bad_status(self):
        row = REGRESS_ROW.replace("активен", "в работе")
        self.assert_error(self.validate(regress=self.write_regress(row)), "статус")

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


if __name__ == "__main__":
    unittest.main()
