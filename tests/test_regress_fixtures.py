import tempfile
import unittest
from pathlib import Path

from harness_cli import ROOT
from regress_fixtures import write_regress_subset


class RegressSubsetFormatTests(unittest.TestCase):
    HEADER = "| ID | Скилл | Запрос | Ожидание | Источник | Дата | Статус | Вид | Тест |"
    SEPARATOR = "|---|---|---|---|---|---|---|---|---|"

    def test_preserves_rows_without_space_after_pipe(self):
        rows = [
            "| R-001 | alpha | Запрос 1 | Ожидание 1 | фикстура | 2026-12-31 | активен | успех | вручную |",
            "|R-002 | alpha | Запрос 2 | Ожидание 2 | фикстура | 2026-12-31 | активен | отказ | вручную |",
            "|R-003 | beta | Запрос 3 | Ожидание 3 | фикстура | 2026-12-31 | активен | успех | вручную |",
        ]
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            source = base / "source.md"
            source.write_text("\n".join([self.HEADER, self.SEPARATOR, *rows]) + "\n", encoding="utf-8")
            target = write_regress_subset(base / "out" / "REGRESS.md", ["alpha"], source=source)
            text = target.read_text(encoding="utf-8")
            self.assertIn("| R-001 | alpha |", text)
            self.assertIn("|R-002 | alpha |", text)
            self.assertNotIn("R-003", text)
            self.assertNotIn("beta", text)

    def test_default_source_keeps_example_skill_rows(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = write_regress_subset(Path(tmp) / "REGRESS.md", ["example-check-image-tag"])
            text = target.read_text(encoding="utf-8")
            self.assertIn("R-001", text)
            self.assertIn("example-check-image-tag", text)
            self.assertTrue((ROOT / "kit" / "REGRESS.md").is_file())
