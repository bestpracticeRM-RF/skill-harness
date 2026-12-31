import tempfile
import unittest
from pathlib import Path

from scale_fixture import build_project


class BuildProjectSafetyTests(unittest.TestCase):
    def test_refuses_non_empty_directory_without_changes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "kit").mkdir()
            (root / "runs").mkdir()
            regress = root / "kit" / "REGRESS.md"
            regress.write_text("оригинальная таблица\n", encoding="utf-8")
            journal = root / "runs" / "runs.jsonl"
            journal.write_text('{"id": "keep"}\n', encoding="utf-8")
            extra = root / "notes.txt"
            extra.write_text("не трогать\n", encoding="utf-8")
            before = sorted(str(path.relative_to(root)) for path in root.rglob("*"))

            with self.assertRaises(ValueError):
                build_project(root, 1, journal=True)

            self.assertEqual(regress.read_text(encoding="utf-8"), "оригинальная таблица\n")
            self.assertEqual(journal.read_text(encoding="utf-8"), '{"id": "keep"}\n')
            self.assertEqual(extra.read_text(encoding="utf-8"), "не трогать\n")
            after = sorted(str(path.relative_to(root)) for path in root.rglob("*"))
            self.assertEqual(after, before)

    def test_refuses_symlink_root(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            target = base / "target"
            target.mkdir()
            link = base / "link"
            try:
                link.symlink_to(target, target_is_directory=True)
            except (OSError, NotImplementedError):
                self.skipTest("символические ссылки недоступны")
            with self.assertRaises(ValueError):
                build_project(link, 1)
            self.assertEqual(list(target.iterdir()), [])

    def test_uses_empty_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "project"
            root.mkdir()
            project = build_project(root, 1)
            self.assertTrue((root / "skills" / "synthetic-skill-001" / "SKILL.md").is_file())
            self.assertEqual(project.skill_count, 1)
