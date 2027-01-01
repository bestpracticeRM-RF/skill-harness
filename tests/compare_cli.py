"""Compare both implementations on local fixtures; no real journal or model calls."""
import argparse
import json
import os
import re
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

import diff_fixture as fx
import scale_fixture
from version_corpus import build_cases, expected_outcome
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

    def diff_both(self, repo, *args, expected=None, env=None):
        root = repo.root if hasattr(repo, "root") else repo
        commands = (
            [sys.executable, "-B", str(ROOT / "tools" / SCRIPTS["diff"])],
            [str(self.binary), "diff"],
        )
        results = []
        for prefix in commands:
            proc = subprocess.run(
                [*prefix, "--root", str(root), *args],
                text=True,
                capture_output=True,
                timeout=120,
                env=env,
            )
            if expected is not None:
                self.assertEqual(proc.returncode, expected, proc.stdout + proc.stderr)
            results.append(proc)
        self.assertEqual(results[0].returncode, results[1].returncode, results[0].stderr + results[1].stderr)
        self.assertEqual(results[0].stderr, results[1].stderr)
        return results

    def test_diff_compatibility(self):
        if not fx.HAVE_GIT:
            self.skipTest("Git недоступен: проверка совместимости diff пропущена")
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        repo = fx.GitRepo(Path(tmp.name) / "repo with space")
        fx.write_skill(repo, "demo", version=1, forbidden=("A", "B"), triggers=("t1",))
        fx.write_skill(repo, "other", version=1)
        base = repo.commit("base")
        fx.write_skill(repo, "demo", version=1, forbidden=("A",),
                       triggers=("t2",), description="Новое")
        fx.write_skill(repo, "other", version=2, description="Обновлено")
        fx.write_skill(repo, "new", version=2)
        head = repo.commit("head")
        for extra in ((), ("--json",)):
            py, go = self.diff_both(repo, "--base", base, "--head", head, *extra, expected=1)
            self.assertEqual(py.stdout, go.stdout)
            if extra:
                self.assertEqual(json.loads(py.stdout), json.loads(go.stdout))
            else:
                self.assertIn("FORBIDDEN_REMOVED", go.stdout)
                self.assertIn("SELECTION_CHANGED", go.stdout)

        for args in (
            ([], 2),
            (["--base", "-x"], 2),
            (["--base", "missing-rev"], 2),
            (["--base", base, "--head", head, "--skills-dir", "../x"], 2),
        ):
            py, go = self.diff_both(repo, *args[0], expected=args[1])
            self.assertEqual(py.stdout, "")
            self.assertEqual(go.stdout, "")
            self.assertEqual(py.stderr, go.stderr)

    def test_diff_scale_compatibility(self):
        if not fx.HAVE_GIT:
            self.skipTest("Git недоступен: масштабная проверка diff пропущена")
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name) / "scale"
        project = scale_fixture.build_project(root, 100, include_tools=False)
        repo = fx.GitRepo(root)
        base = repo.commit("base")
        for index, mode in ((1, "accepted"), (50, "no_bump"), (100, "selection")):
            name = project.skill_names()[index - 1]
            path = root / "skills" / name / "SKILL.md"
            text = path.read_text(encoding="utf-8")
            if mode == "accepted":
                text = text.replace("version: 1", "version: 2", 1)
                text = text.replace('description: "', 'description: "Обновлено. ', 1)
            elif mode == "no_bump":
                text = text.replace('description: "', 'description: "Изменено. ', 1)
            else:
                lines = text.splitlines(True)
                start = lines.index("triggers:\n")
                lines[start + 1] = '  - "изменённый триггер 100"\n'
                text = "".join(lines).replace("version: 1", "version: 2", 1)
            path.write_text(text, encoding="utf-8")
        head = repo.commit("head")
        py, go = self.diff_both(repo, "--base", base, "--head", head, "--json", expected=1)
        self.assertEqual(json.loads(py.stdout), json.loads(go.stdout))
        self.assertEqual([s["name"] for s in json.loads(go.stdout)["skills"]],
                         ["synthetic-skill-001", "synthetic-skill-050", "synthetic-skill-100"])
        py, go = self.diff_both(repo, "--base", base, "--head", head, expected=1)
        self.assertEqual(py.stdout, go.stdout)

    def test_diff_git_isolation_and_replace_compatibility(self):
        if not fx.HAVE_GIT:
            self.skipTest("Git недоступен: проверка изоляции Git пропущена")
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        repo_a = fx.GitRepo(Path(tmp.name) / "A")
        fx.write_skill(repo_a, "demo", version=1, forbidden=("A", "B"))
        base_a = repo_a.commit("base")
        fx.write_skill(repo_a, "demo", version=1, forbidden=("A",))
        head_a = repo_a.commit("head")
        repo_b = fx.GitRepo(Path(tmp.name) / "B")
        repo_b.write("README.md", "B\n")
        repo_b.commit("base")
        repo_b.commit("head", allow_empty=True)
        clean = self.diff_both(repo_a, "--base", base_a, "--head", head_a, "--json", expected=1)
        self.assertEqual(json.loads(clean[0].stdout), json.loads(clean[1].stdout))
        env = os.environ.copy()
        env["GIT_DIR"] = str(repo_b.root / ".git")
        env["GIT_WORK_TREE"] = str(repo_b.root)
        isolated = self.diff_both(
            repo_a, "--base", "HEAD~1", "--head", "HEAD", "--json", expected=1, env=env
        )
        self.assertEqual(json.loads(isolated[0].stdout), json.loads(isolated[1].stdout))
        self.assertEqual(json.loads(isolated[1].stdout), json.loads(clean[1].stdout))
        text_clean = self.diff_both(repo_a, "--base", base_a, "--head", head_a, expected=1)
        text_iso = self.diff_both(
            repo_a, "--base", "HEAD~1", "--head", "HEAD", expected=1, env=env
        )
        self.assertEqual(text_iso[0].stdout, text_iso[1].stdout)
        self.assertEqual(text_iso[1].stdout, text_clean[1].stdout)

        repo_c = fx.GitRepo(Path(tmp.name) / "C")
        fx.write_skill(repo_c, "demo", version=1, forbidden=("A", "B"))
        base_c = repo_c.commit("base")
        fx.write_skill(repo_c, "demo", version=1, forbidden=("A",))
        head_c = repo_c.commit("head")
        control_json = self.diff_both(
            repo_c, "--base", base_c, "--head", head_c, "--json", expected=1
        )
        fx.run_git(repo_c.root, "replace", head_c, base_c)
        env = os.environ.copy()
        env["GIT_NO_REPLACE_OBJECTS"] = "0"
        replaced = self.diff_both(
            repo_c, "--base", base_c, "--head", head_c, "--json", expected=1, env=env
        )
        self.assertEqual(json.loads(replaced[0].stdout), json.loads(replaced[1].stdout))
        self.assertEqual(json.loads(replaced[1].stdout), json.loads(control_json[1].stdout))
        control_text = self.diff_both(repo_c, "--base", base_c, "--head", head_c, expected=1)
        replaced_text = self.diff_both(
            repo_c, "--base", base_c, "--head", head_c, expected=1, env=env
        )
        self.assertEqual(replaced_text[0].stdout, replaced_text[1].stdout)
        self.assertEqual(replaced_text[1].stdout, control_text[1].stdout)

    def test_diff_paths_and_control_chars_compatibility(self):
        if not fx.HAVE_GIT:
            self.skipTest("Git недоступен: проверка путей diff пропущена")
        if os.name != "posix":
            self.skipTest("Файловая система без байтовых/управляющих имён: проверка пропущена")
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        repo = fx.GitRepo(Path(tmp.name) / "bytes")
        fx.write_skill(repo, "demo", version=1)
        first = b"skills/demo/assets/a-\xfe"
        second = b"skills/demo/assets/a-\xff"
        try:
            repo.write_raw(first, b"one")
            repo.write_raw(second, b"two")
        except OSError as exc:
            self.skipTest(f"Файловая система не поддерживает байтовые имена: {exc}")
        base = repo.commit("base")
        repo.write_raw(first, b"changed")
        head = repo.commit("head")
        py_json, go_json = self.diff_both(
            repo, "--base", base, "--head", head, "--json", expected=1
        )
        self.assertEqual(json.loads(py_json.stdout), json.loads(go_json.stdout))
        py_text, go_text = self.diff_both(repo, "--base", base, "--head", head, expected=1)
        self.assertEqual(py_text.stdout, go_text.stdout)
        self.assertEqual(json.loads(go_json.stdout)["skills"][0]["changed_files"],
                         ["assets/a-\\xfe"])

        repo2 = fx.GitRepo(Path(tmp.name) / "controls")
        fx.write_skill(repo2, "demo", version=1)
        names = [
            "assets/c1-\u0085-name.txt",
            "assets/c1-\u009b-name.txt",
            "assets/back-\\-name.txt",
            "assets/файл-1.txt",
            "assets/same-\u0085",
        ]
        for index, rel in enumerate(names):
            repo2.write(f"skills/demo/{rel}", f"v{index}".encode("utf-8"))
        raw_invalid = b"skills/demo/assets/same-\x85"
        try:
            repo2.write_raw(raw_invalid, b"v")
        except OSError as exc:
            self.skipTest(f"Файловая система не поддерживает байтовые имена: {exc}")
        base2 = repo2.commit("base")
        for index, rel in enumerate(names):
            repo2.write(f"skills/demo/{rel}", f"n{index}".encode("utf-8"))
        repo2.write_raw(raw_invalid, b"n")
        fx.write_skill(repo2, "demo", version=2)
        head2 = repo2.commit("head")
        py_json, go_json = self.diff_both(
            repo2, "--base", base2, "--head", head2, "--json", expected=0
        )
        self.assertEqual(json.loads(py_json.stdout), json.loads(go_json.stdout))
        py_text, go_text = self.diff_both(repo2, "--base", base2, "--head", head2, expected=0)
        self.assertEqual(py_text.stdout, go_text.stdout)
        for output in (py_json.stdout, go_json.stdout, py_text.stdout, go_text.stdout):
            data = output.encode("utf-8")
            self.assertNotIn(b"\xc2\x85", data)
            self.assertNotIn(b"\xc2\x9b", data)
        changed = json.loads(go_json.stdout)["skills"][0]["changed_files"]
        self.assertIn("assets/same-\u0085", changed)
        self.assertIn("assets/same-" + "\\x85", changed)
        self.assertNotEqual("assets/same-\u0085", "assets/same-" + "\\x85")

    def test_diff_yaml_types_compatibility(self):
        if not fx.HAVE_GIT:
            self.skipTest("Git недоступен: проверка YAML diff пропущена")
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        valid = fx.make_skill("demo", version=1)
        invalid_cases = [
            lambda text: text.replace("version: 1", "version: 0o2", 1),
            lambda text: text.replace("version: 1", "version: 2", 1).replace(
                'description: "Проверка demo"', "description: 12:30", 1),
            lambda text: text.replace("version: 1", "version: 2", 1).replace(
                "name: demo", "name: !!binary ZGVtbw==", 1),
            lambda text: text.replace("version: 1", "version: 2", 1).replace(
                "effects: none", "effects: none\nnull: 1", 1),
            lambda text: text.replace("version: 1", "version: 1\n<<: {version: 2}", 1),
            lambda text: text.replace(
                'allowed_tools:\n  - "read"', "allowed_tools: !!str [read]", 1),
            lambda text: text.replace(
                'allowed_tools:\n  - "read"', "allowed_tools: !typo [read]", 1),
            lambda text: text.replace(
                'description: "Проверка demo"', "description: !!bool what", 1),
            lambda text: text.replace("version: 1", 'version: !!int ""', 1),
            lambda text: text.replace("version: 1", "version: 307445734561825860:18", 1),
            lambda text: text.replace("version: 1", "version: 153722867280912930:08", 1),
            lambda text: text.replace("version: 1", "version: 9223372036854775808", 1),
            lambda text: text.replace("version: 1", 'version: " 2 "', 1),
            lambda text: text.replace("version: 1", 'version: !!str "2"', 1),
            lambda text: text.replace("version: 1", 'version: !!int "   "', 1),
            lambda text: text.replace("version: 1", 'version: !!int "+++2"', 1),
            lambda text: text.replace("version: 1", 'version: !!int "0o+2"', 1),
            lambda text: text.replace("version: 1", 'version: !!int "0o 2"', 1),
            lambda text: text.replace("version: 1", "version: true", 1),
            lambda text: text.replace("version: 1", "version: 2.0", 1),
            lambda text: text.replace("version: 1", "version: 0", 1),
            lambda text: text.replace("version: 1", "version: -1", 1),
        ]
        for index, mutate in enumerate(invalid_cases):
            with self.subTest(case=index):
                repo = fx.GitRepo(Path(tmp.name) / f"invalid-{index}")
                fx.write_skill(repo, "demo", valid)
                base = repo.commit("base")
                fx.write_skill(repo, "demo", mutate(valid))
                head = repo.commit("head")
                py, go = self.diff_both(
                    repo, "--base", base, "--head", head, "--json", expected=1
                )
                self.assertEqual(json.loads(py.stdout), json.loads(go.stdout))
                py_text, go_text = self.diff_both(
                    repo, "--base", base, "--head", head, expected=1
                )
                self.assertEqual(py_text.stdout, go_text.stdout)
        positive_cases = [
            lambda text: text.replace("version: 1", "version: 2", 1).replace(
                'description: "Проверка demo"', 'description: "12:30"', 1),
            lambda text: text.replace("version: 1", "version: 2", 1).replace(
                'description: "Проверка demo"', "description: !!str 12:30", 1),
            lambda text: text.replace("version: 1", "version: 2", 1).replace(
                'allowed_tools:\n  - "read"', "allowed_tools: !!seq [read]", 1).replace(
                'description: "Проверка demo"', 'description: "Другое"', 1),
            lambda text: text.replace("version: 1", 'version: !!int " 2 "', 1).replace(
                'description: "Проверка demo"', 'description: "Другое"', 1),
            lambda text: text.replace("version: 1", 'version: !!int "+2"', 1).replace(
                'description: "Проверка demo"', 'description: "Другое"', 1),
            lambda text: text.replace("version: 1", 'version: !!int "0o2"', 1).replace(
                'description: "Проверка demo"', 'description: "Другое"', 1),
        ]
        for index, mutate in enumerate(positive_cases):
            with self.subTest(positive=index):
                repo = fx.GitRepo(Path(tmp.name) / f"positive-{index}")
                fx.write_skill(repo, "demo", valid)
                base = repo.commit("base")
                fx.write_skill(repo, "demo", mutate(valid))
                head = repo.commit("head")
                py, go = self.diff_both(
                    repo, "--base", base, "--head", head, "--json", expected=0
                )
                self.assertEqual(json.loads(py.stdout), json.loads(go.stdout))
                py_text, go_text = self.diff_both(
                    repo, "--base", base, "--head", head, expected=0
                )
                self.assertEqual(py_text.stdout, go_text.stdout)

    def test_diff_version_overflow_compatibility(self):
        if not fx.HAVE_GIT:
            self.skipTest("Git недоступен: проверка переполнения версии пропущена")
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        maximum = 9223372036854775807
        repo = fx.GitRepo(Path(tmp.name) / "overflow")
        fx.write_skill(repo, "demo", version=maximum)
        base = repo.commit("base")
        fx.write_skill(repo, "demo", version=maximum, description="Новое")
        head = repo.commit("head")
        py, go = self.diff_both(
            repo, "--base", base, "--head", head, "--json", expected=1
        )
        self.assertEqual(json.loads(py.stdout), json.loads(go.stdout))
        py_text, go_text = self.diff_both(
            repo, "--base", base, "--head", head, expected=1
        )
        self.assertEqual(py_text.stdout, go_text.stdout)

        repo = fx.GitRepo(Path(tmp.name) / "sexagesimal-max")
        fx.write_skill(repo, "demo", version=maximum - 1)
        base = repo.commit("base")
        text = fx.make_skill("demo", version=maximum - 1, description="Новое")
        text = text.replace(f"version: {maximum - 1}",
                            "version: 153722867280912930:07", 1)
        fx.write_skill(repo, "demo", text)
        head = repo.commit("head")
        py, go = self.diff_both(
            repo, "--base", base, "--head", head, "--json", expected=0
        )
        self.assertEqual(json.loads(py.stdout), json.loads(go.stdout))
        self.assertEqual(json.loads(go.stdout)["skills"][0]["head_version"], maximum)
        py_text, go_text = self.diff_both(
            repo, "--base", base, "--head", head, expected=0
        )
        self.assertEqual(py_text.stdout, go_text.stdout)

    def test_version_limits_commands_compatibility(self):
        if not fx.HAVE_GIT:
            self.skipTest("Git недоступен: проверка команд version пропущена")
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        skills = root / "skills"
        skills.mkdir()
        (skills / "demo").mkdir()
        valid_text = fx.make_skill("demo", version=1)
        invalid_text = valid_text.replace("version: 1", "version: 9223372036854775808", 1)
        maximum = 9223372036854775807
        prefixes = {
            "py": lambda command: [sys.executable, "-B", str(ROOT / "tools" / SCRIPTS[command])],
            "go": lambda command: [str(self.binary), command],
        }

        def run(prefix, command, *args):
            return subprocess.run(
                [*prefixes[prefix](command), *args],
                text=True, capture_output=True, timeout=60,
            )

        (skills / "demo" / "SKILL.md").write_text(invalid_text, encoding="utf-8")
        results = [
            run(prefix, "validate", "--no-regress", "--skills-dir", str(skills))
            for prefix in ("py", "go")
        ]
        self.assertEqual([proc.returncode for proc in results], [1, 1])

        for label, prefix in (("py", "py"), ("go", "go")):
            (skills / "demo" / "SKILL.md").write_text(valid_text, encoding="utf-8")
            journal = root / f"{label}.jsonl"
            proc = run(
                prefix, "log", "--skills-dir", str(skills), "--journal", str(journal),
                "--skill", "demo", "--request", "x", "--verdict", "ok",
                "--version", str(maximum),
            )
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            row = json.loads(journal.read_text(encoding="utf-8").splitlines()[0])
            self.assertEqual(row["version"], maximum)

        for label, prefix in (("py", "py"), ("go", "go")):
            for raw_version in ("010", "1_0"):
                (skills / "demo" / "SKILL.md").write_text(valid_text, encoding="utf-8")
                journal = root / f"{label}-{raw_version}.jsonl"
                proc = run(
                    prefix, "log", "--skills-dir", str(skills), "--journal", str(journal),
                    "--skill", "demo", "--request", "x", "--verdict", "ok",
                    "--version", raw_version,
                )
                self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
                row = json.loads(journal.read_text(encoding="utf-8").splitlines()[0])
                self.assertEqual(row["version"], 10)

        (skills / "demo" / "SKILL.md").write_text(invalid_text, encoding="utf-8")
        results = [
            run(prefix, "brief", "--skill", "demo", "--skills-dir", str(skills),
                "--regress", str(root / "REGRESS.md"),
                "--journal", str(root / "brief.jsonl"))
            for prefix in ("py", "go")
        ]
        self.assertEqual([proc.returncode for proc in results], [2, 2])
        self.assertNotIn("Traceback", results[0].stderr)

        journal = root / "report.jsonl"
        rows = [
            {"ts": "2026-01-01T00:00:00Z", "skill": "demo", "version": maximum,
             "request": "max", "verdict": "ok"},
            {"ts": "2026-01-01T00:01:00Z", "skill": "demo", "version": maximum + 1,
             "request": "bad", "verdict": "ok"},
            {"ts": "2026-01-01T00:02:00Z", "skill": "demo", "version": 1,
             "request": "one", "verdict": "ok"},
        ]
        journal.write_text("\n".join(json.dumps(row) for row in rows) + "\n", encoding="utf-8")
        results = [
            run(prefix, "report", "--journal", str(journal), "--skills-dir", str(skills),
                "--json")
            for prefix in ("py", "go")
        ]
        self.assertEqual([proc.returncode for proc in results], [1, 1])
        self.assertEqual(json.loads(results[0].stdout), json.loads(results[1].stdout))

    def test_version_yaml_corpus_compatibility(self):
        if not fx.HAVE_GIT:
            self.skipTest("Git недоступен: сравнительный корпус YAML пропущен")
        cases = build_cases()
        self.assertGreaterEqual(len(cases), 2000)
        self.assertEqual(len({case["literal"] for case in cases}), len(cases))
        started = time.monotonic()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        batch_size = 500
        batch_count = 0
        for batch_start in range(0, len(cases), batch_size):
            batch_count += 1
            batch = cases[batch_start:batch_start + batch_size]
            repo = fx.GitRepo(Path(tmp.name) / f"corpus-{batch_count}")
            entries = []
            for offset, case in enumerate(batch):
                name = f"version-case-{batch_start + offset:04d}"
                entries.append((name, case))
                fx.write_skill(repo, name, fx.make_skill(
                    name, version=1, description="База"
                ))
            base = repo.commit("base")
            for name, case in entries:
                head_text = fx.make_skill(name, version=1, description="Новое")
                head_text = head_text.replace(
                    "version: 1", f"version: {case['literal']}", 1
                )
                fx.write_skill(repo, name, head_text)
            head = repo.commit("head")
            expected_errors = any(
                expected_outcome(case["expected_version"])["findings"]
                for _name, case in entries
            )
            expected_code = 1 if expected_errors else 0
            py, go = self.diff_both(
                repo, "--base", base, "--head", head, "--json",
                expected=expected_code,
            )
            py_payload = json.loads(py.stdout)
            go_payload = json.loads(go.stdout)
            literal_by_name = {name: case["literal"] for name, case in entries}
            expected_by_name = {
                name: expected_outcome(case["expected_version"])
                for name, case in entries
            }
            if py_payload != go_payload:
                py_skills = {s["name"]: s for s in py_payload["skills"]}
                go_skills = {s["name"]: s for s in go_payload["skills"]}
                for name, _case in entries:
                    if py_skills.get(name) != go_skills.get(name):
                        self.fail(
                            "version corpus mismatch: "
                            f"literal={literal_by_name[name]!r} "
                            f"expected={expected_by_name[name]} "
                            f"python={py_skills.get(name)} go={go_skills.get(name)}"
                        )
                self.fail(
                    f"version corpus mismatch outside skills: "
                    f"python={py_payload} go={go_payload}"
                )
            payloads = (("python", py_payload), ("go", go_payload))
            for label, payload in payloads:
                skills = {s["name"]: s for s in payload["skills"]}
                for name, _case in entries:
                    expected = expected_by_name[name]
                    actual = skills.get(name)
                    actual_findings = [
                        (f["level"], f["code"], f["field"], f["side"], f["count"])
                        for f in (actual or {}).get("findings", [])
                    ]
                    if actual is None or (
                        actual["status"], actual["head_version"], actual_findings
                    ) != (
                        expected["status"], expected["head_version"], expected["findings"]
                    ):
                        self.fail(
                            "version corpus mismatch: "
                            f"literal={literal_by_name[name]!r} "
                            f"expected={expected} actual({label})={actual} "
                            f"findings={actual_findings}"
                        )
        elapsed = time.monotonic() - started
        print(
            f"version corpus: {len(cases)} unique YAML records, "
            f"{batch_count} batches, {elapsed:.2f}s"
        )

    def match_both(self, root, *args, expected=0, stdin=None):
        commands = (
            [sys.executable, "-B", str(ROOT / "tools" / SCRIPTS["match"])],
            [str(self.binary), "match"],
        )
        results = []
        for prefix in commands:
            proc = subprocess.run(
                [*prefix, "--root", str(root), *args],
                input=stdin,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                timeout=120,
            )
            self.assertEqual(proc.returncode, expected,
                             proc.stdout.decode("utf-8", "replace")
                             + proc.stderr.decode("utf-8", "replace"))
            results.append(proc)
        self.assertEqual(results[0].returncode, results[1].returncode)
        self.assertEqual(results[0].stdout, results[1].stdout)
        self.assertEqual(results[0].stderr, results[1].stderr)
        return results

    def test_match_compatibility(self):
        py, go = self.match_both(
            self.root, "--json", "проверь тег образа в рендере", expected=0
        )
        self.assertEqual(json.loads(py.stdout), json.loads(go.stdout))
        self.match_both(self.root, "проверь тег образа в рендере", expected=0)
        self.match_both(
            self.root, "--json", "просканируй образы на уязвимости", expected=0
        )
        self.match_both(self.root, "--json", "-", expected=0,
                        stdin=b"check image tag render\n")

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        skills = root / "skills"
        skills.mkdir()
        for name, trigger, not_for in (
            ("blocked", "show logs container", "show logs pod prod"),
            ("allowed", "show logs container", "other query"),
        ):
            directory = skills / name
            directory.mkdir()
            (directory / "SKILL.md").write_text(
                fx.make_skill(name, description="unrelated text",
                              triggers=(trigger,), not_for=(not_for,)),
                encoding="utf-8",
            )
        py, go = self.match_both(root, "--json", "show logs pod", expected=0)
        self.assertEqual(json.loads(py.stdout), json.loads(go.stdout))
        self.match_both(root, "show logs pod", expected=0)
        self.match_both(root, "--json", "--top", "1", "show logs pod", expected=0)

        for args in (("--top", "0", "show logs"),
                     ("--unknown", "show logs"),
                     ("show logs", "extra")):
            py, go = self.match_both(root, *args, expected=2)
            self.assertEqual(py.stdout, b"")
            self.assertEqual(py.stderr, go.stderr)
        py, go = self.match_both(root, "--help", expected=0)
        self.assertEqual(py.stdout, go.stdout)
        self.assertEqual(py.stderr, b"")

        missing = root / "missing"
        py, go = self.match_both(missing, "--json", "show logs pod", expected=2)
        self.assertEqual(py.stdout, b"")
        self.assertEqual(py.stderr, go.stderr)

        broken = skills / "broken"
        broken.mkdir()
        (broken / "SKILL.md").write_text(
            fx.make_skill("broken", triggers=("show logs pod",)).replace(
                "version: 1\n", "version: 1\nversion: 1\n", 1
            ),
            encoding="utf-8",
        )
        py, go = self.match_both(root, "--json", "show logs pod", expected=1)
        self.assertEqual(py.stdout, b"")
        self.assertEqual(py.stderr, go.stderr)

    def test_match_r010_queries_compatibility(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        (root / "skills").mkdir()
        shutil.copytree(ROOT / "skills" / SKILL, root / "skills" / SKILL)
        positives = (
            ("В рендере demo-api у sidecar нет тега — это нарушение?", 66),
            ("В рендере billing у web нет тега — это нарушение?", 72),
            ("У web в рендере нет тега", 75),
            ("Нет тега у контейнера в рендере", 66),
            ("проверь тег образа в рендере", 100),
            ("check image tag render", 99),
            ("проверь тег образа", 85),
            ("в рендере остался latest", 100),
        )
        negatives = (
            "Просканируй образы в рендере на уязвимости",
            "Проверь, какой тег в кластере",
            "В кластере у sidecar нет тега — это нарушение?",
            "Поправь values, чтобы тег стал явным",
            "В рендере нет тега, добавь его",
        )
        no_match = {
            "schema_version": 1,
            "status": "no_match",
            "total": 0,
            "matches": [],
        }
        for query, score in positives:
            expected = {
                "schema_version": 1,
                "status": "matched",
                "total": 1,
                "matches": [{
                    "name": SKILL,
                    "version": 4,
                    "effects": "none",
                    "score": score,
                    "reason": "exact_trigger" if score == 100 else "similar_trigger",
                }],
            }
            py, go = self.match_both(root, "--json", query, expected=0)
            self.assertEqual(json.loads(py.stdout), expected)
            self.assertEqual(json.loads(go.stdout), expected)
            self.match_both(root, query, expected=0)
        for query in negatives:
            py, go = self.match_both(root, "--json", query, expected=0)
            self.assertEqual(json.loads(py.stdout), no_match)
            self.assertEqual(json.loads(go.stdout), no_match)
            self.match_both(root, query, expected=0)
        for query, expected in (
            ("В рендере demo-api у sidecar нет тега — это нарушение?", {
                "schema_version": 1,
                "status": "matched",
                "total": 1,
                "matches": [{
                    "name": SKILL, "version": 4, "effects": "none",
                    "score": 66, "reason": "similar_trigger",
                }],
            }),
            ("Просканируй образы в рендере на уязвимости", no_match),
            ("В рендере нет тега, добавь его", no_match),
        ):
            py, go = self.match_both(
                root, "--json", "-", expected=0, stdin=query.encode("utf-8")
            )
            self.assertEqual(json.loads(py.stdout), expected)
            self.assertEqual(json.loads(go.stdout), expected)

    def test_match_precision_compatibility(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name)

        def payload(status, entries=()):
            matches = [
                {
                    "name": name, "version": version, "effects": "none",
                    "score": score, "reason": reason,
                }
                for name, version, score, reason in entries
            ]
            return {
                "schema_version": 1,
                "status": status,
                "total": len(matches),
                "matches": matches,
            }

        no_match = payload("no_match")

        def root_for(label, entries):
            root = base / label
            skills = root / "skills"
            skills.mkdir(parents=True)
            for name, triggers, description, not_for in entries:
                directory = skills / name
                directory.mkdir()
                (directory / "SKILL.md").write_bytes(
                    fx.make_skill(
                        name, description=description,
                        triggers=triggers, not_for=not_for,
                    ).encode("utf-8")
                )
            return root

        cases = (
            (
                "events",
                [("events", ("события kubernetes",), "unrelated text", ("other query",))],
                "--json", "события kubernetes",
                payload("matched", [("events", 1, 100, "exact_trigger")]),
                None,
            ),
            (
                "events-similar",
                [("events", ("события kubernetes",), "unrelated text", ("other query",))],
                "--json", "СОБЫТИЯМИ K8S",
                payload("matched", [("events", 1, 99, "similar_trigger")]),
                None,
            ),
            (
                "events-stdin",
                [("events", ("события kubernetes",), "unrelated text", ("other query",))],
                "--json", "-",
                payload("matched", [("events", 1, 99, "similar_trigger")]),
                "событиями kubernetes".encode("utf-8"),
            ),
            (
                "secret-network",
                [("target", ("check network rivona prod",), "unrelated text", ("other query",))],
                "--json", "check secret rivona prod", no_match, None,
            ),
            (
                "secret-network-ru",
                [("target", ("проверь сеть rivona prod",), "unrelated text", ("other query",))],
                "--json", "проверь секрет rivona prod", no_match, None,
            ),
            (
                "v1-en",
                [("target", ("check deployment status for brimwold in prod",),
                  "unrelated text", ("other query",))],
                "--json", "delete certificate check for brimwold in prod",
                no_match, None,
            ),
            (
                "v1-ru",
                [("target", ("проверь статус deployment brimwold в prod",),
                  "unrelated text", ("other query",))],
                "--json", "удалить проверка сертификата brimwold в prod",
                no_match, None,
            ),
            (
                "description-leak",
                [("target", ("show logs pod",), "check network rivona prod", ("other query",))],
                "--json", "check secret rivona prod", no_match, None,
            ),
            (
                "description-relevant",
                [("target", ("check network rivona prod",), "check secret rivona prod",
                  ("other query",))],
                "--json", "check secret rivona prod",
                payload("matched", [("target", 1, 80, "description")]), None,
            ),
            (
                "multi-order",
                [("multi", ("check secret rivona in prod", "check network rivona prod"),
                  "unrelated text", ("other query",))],
                "--json", "check secret rivona prod",
                payload("matched", [("multi", 1, 99, "similar_trigger")]), None,
            ),
            (
                "multi-reverse",
                [("multi", ("check network rivona prod", "check secret rivona in prod"),
                  "unrelated text", ("other query",))],
                "--json", "check secret rivona prod",
                payload("matched", [("multi", 1, 99, "similar_trigger")]), None,
            ),
            (
                "query-side-empty",
                [("target", ("check secret rivona prod",), "unrelated text", ("other query",))],
                "--json", "check rivona prod",
                payload("matched", [("target", 1, 85, "similar_trigger")]), None,
            ),
            (
                "trigger-side-empty",
                [("target", ("check rivona prod",), "unrelated text", ("other query",))],
                "--json", "check secret rivona prod",
                payload("matched", [("target", 1, 85, "similar_trigger")]), None,
            ),
            (
                "blocked-not-for",
                [("blocked", ("check secret rivona prod cluster namespace pod",),
                  "unrelated text", ("check network rivona prod",))],
                "--json", "check secret rivona prod", no_match, None,
            ),
            (
                "allowed-not-for",
                [("allowed", ("check secret rivona prod cluster namespace pod",),
                  "unrelated text", ("other query",))],
                "--json", "check secret rivona prod",
                payload("matched", [("allowed", 1, 66, "similar_trigger")]), None,
            ),
            (
                "events-ambiguous",
                [
                    ("precision-dev", ("check secret rivona dev",), "unrelated text", ("other query",)),
                    ("precision-prod", ("check secret rivona prod",), "unrelated text", ("other query",)),
                ],
                "--json", "check secret rivona",
                payload("ambiguous", [
                    ("precision-dev", 1, 85, "similar_trigger"),
                    ("precision-prod", 1, 85, "similar_trigger"),
                ]),
                None,
            ),
        )
        for label, entries, flag, query, expected, stdin in cases:
            with self.subTest(case=label):
                root = root_for(label, entries)
                py, go = self.match_both(
                    root, flag, query, expected=0, stdin=stdin
                )
                self.assertEqual(json.loads(py.stdout), expected)
                self.assertEqual(json.loads(go.stdout), expected)
                text_query = "-" if query == "-" else query
                if query == "-":
                    self.match_both(root, "-", expected=0, stdin=stdin)
                else:
                    self.match_both(root, text_query, expected=0)

        events_root = root_for(
            "events-top1",
            [("events", ("события kubernetes",), "unrelated text", ("other query",))],
        )
        py, go = self.match_both(
            events_root, "--json", "--top", "1", "СОБЫТИЯМИ K8S", expected=0
        )
        expected = payload("matched", [("events", 1, 99, "similar_trigger")])
        self.assertEqual(json.loads(py.stdout), expected)
        self.assertEqual(json.loads(go.stdout), expected)

    def test_match_precision_review_compatibility(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name)

        def payload(status, entries=()):
            matches = [
                {
                    "name": name, "version": version, "effects": "none",
                    "score": score, "reason": reason,
                }
                for name, version, score, reason in entries
            ]
            return {
                "schema_version": 1,
                "status": status,
                "total": len(matches),
                "matches": matches,
            }

        no_match = payload("no_match")

        def root_for(label, entries):
            root = base / label
            skills = root / "skills"
            skills.mkdir(parents=True)
            for name, triggers, description, not_for in entries:
                directory = skills / name
                directory.mkdir()
                (directory / "SKILL.md").write_bytes(
                    fx.make_skill(
                        name, description=description,
                        triggers=triggers, not_for=not_for,
                    ).encode("utf-8")
                )
            return root

        def single(trigger, description="unrelated text", not_for=("other query",)):
            return [("target", (trigger,), description, not_for)]

        cases = (
            (
                "cert-status-en",
                single("check deployment status nemora prod"),
                "check certificate status nemora prod", no_match, None,
            ),
            (
                "cert-status-ru",
                single("проверь статус деплоймента nemora prod"),
                "проверь статус сертификата nemora prod", no_match, None,
            ),
            (
                "database-postgres-en",
                single("check postgres nemora prod"),
                "check database nemora prod",
                payload("matched", [("target", 1, 75, "similar_trigger")]), None,
            ),
            (
                "database-postgres-ru-stdin",
                single("проверь постгрес nemora prod"),
                "-",
                payload("matched", [("target", 1, 75, "similar_trigger")]),
                "проверь бд nemora prod".encode("utf-8"),
            ),
            (
                "postgresql-db",
                single("check db nemora prod"),
                "check postgresql nemora prod",
                payload("matched", [("target", 1, 75, "similar_trigger")]), None,
            ),
            (
                "status-deployment",
                single("check deployment status nemora prod"),
                "check status nemora prod",
                payload("matched", [("target", 1, 88, "similar_trigger")]), None,
            ),
            (
                "state-deployment",
                single("check deployment status nemora prod"),
                "check state nemora prod",
                payload("matched", [("target", 1, 88, "similar_trigger")]), None,
            ),
            (
                "status-secret",
                single("check secret nemora prod"),
                "check status nemora prod", no_match, None,
            ),
            (
                "concrete-certificate-status",
                single("check certificate status nemora prod cluster"),
                "check certificate status nemora prod",
                payload("matched", [("target", 1, 90, "similar_trigger")]), None,
            ),
            (
                "description-status-mismatch",
                single("show logs pod", "check deployment status nemora prod"),
                "check certificate status nemora prod", no_match, None,
            ),
            (
                "description-database-postgres",
                single("show logs pod", "check postgres nemora prod"),
                "check database nemora prod",
                payload("matched", [("target", 1, 60, "description")]), None,
            ),
            (
                "not-for-blocks",
                single(
                    "check certificate status nemora prod cluster namespace pod",
                    not_for=("check deployment status nemora prod",),
                ),
                "check certificate status nemora prod", no_match, None,
            ),
            (
                "not-for-neutral",
                single("check certificate status nemora prod cluster namespace pod"),
                "check certificate status nemora prod",
                payload("matched", [("target", 1, 71, "similar_trigger")]), None,
            ),
            (
                "database-different-env",
                single("check postgres nemora dev"),
                "check database nemora prod", no_match, None,
            ),
            (
                "database-different-id",
                single("check postgres rivona prod"),
                "check database nemora prod", no_match, None,
            ),
            (
                "database-negation",
                single("check postgres nemora prod"),
                "check database nemora prod not", no_match, None,
            ),
            (
                "database-action",
                single("check postgres nemora prod"),
                "delete database nemora prod", no_match, None,
            ),
            (
                "database-below-threshold",
                single("check postgres nemora prod"),
                "check database nemora prod cluster namespace pod",
                no_match, None,
            ),
        )
        for label, entries, query, expected, stdin in cases:
            with self.subTest(case=label):
                root = root_for(label, entries)
                py, go = self.match_both(
                    root, "--json", query, expected=0, stdin=stdin
                )
                self.assertEqual(json.loads(py.stdout), expected)
                self.assertEqual(json.loads(go.stdout), expected)
                if query == "-":
                    self.match_both(root, "-", expected=0, stdin=stdin)
                else:
                    self.match_both(root, query, expected=0)

        multi_root = root_for(
            "mixed-triggers",
            [("multi", (
                "check deployment status nemora prod",
                "check certificate status nemora prod cluster",
            ), "unrelated text", ("other query",))],
        )
        expected = payload("matched", [("multi", 1, 90, "similar_trigger")])
        py, go = self.match_both(
            multi_root, "--json", "check certificate status nemora prod", expected=0
        )
        self.assertEqual(json.loads(py.stdout), expected)
        self.assertEqual(json.loads(go.stdout), expected)

        exact_root = root_for(
            "database-exact",
            [
                ("db-exact", ("check database nemora prod",), "unrelated text", ("other query",)),
                ("pg-similar", ("check postgres nemora prod",), "unrelated text", ("other query",)),
            ],
        )
        expected = payload("matched", [
            ("db-exact", 1, 100, "exact_trigger"),
            ("pg-similar", 1, 75, "similar_trigger"),
        ])
        py, go = self.match_both(
            exact_root, "--json", "check database nemora prod", expected=0
        )
        self.assertEqual(json.loads(py.stdout), expected)
        self.assertEqual(json.loads(go.stdout), expected)

    def test_match_scale_compatibility(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        scale_fixture.build_project(root, 100, include_tools=False)
        started = time.monotonic()
        runs = 0
        for index in (1, 50, 100):
            definition = scale_fixture._skill_definition(index)
            name = definition["name"]
            trigger = definition["triggers"][0]
            py, go = self.match_both(
                root, "--json", "--top", "100", trigger, expected=0
            )
            runs += 1
            payload = json.loads(go.stdout)
            self.assertEqual(json.loads(py.stdout), payload)
            self.assertEqual(payload["matches"][0]["name"], name)
            self.assertEqual(payload["matches"][0]["score"], 100)
            py, go = self.match_both(root, "--top", "100", trigger, expected=0)
            runs += 1
            self.assertEqual(py.stdout, go.stdout)
            exclusion = definition["not_for"][0]
            py, go = self.match_both(
                root, "--json", "--top", "100", exclusion, expected=0
            )
            runs += 1
            excluded = json.loads(go.stdout)
            self.assertNotIn(name, [m["name"] for m in excluded["matches"]])
        self.match_both(root, "--json", "--top", "100", "zzzz qqqq xxxx", expected=0)
        runs += 1
        elapsed = time.monotonic() - started
        print(f"match scale 100 compatibility: {runs} paired queries in {elapsed:.3f}s")

    def test_match_review_fixes_compatibility(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)

        def make_root(name):
            base = root / name
            (base / "skills").mkdir(parents=True)
            return base

        def add_skill(base, name, text=None, **kwargs):
            directory = base / "skills" / name
            directory.mkdir(parents=True, exist_ok=True)
            content = text if text is not None else fx.make_skill(name, **kwargs)
            (directory / "SKILL.md").write_bytes(content.encode("utf-8"))

        f1_root = make_root("f1")
        add_skill(f1_root, "alpha", triggers=("show logs pod",),
                  description="unrelated text", not_for=("other query",))
        add_skill(
            f1_root, "bad\n",
            fx.make_skill("bad", triggers=("show logs pod",),
                          description="unrelated text", not_for=("other query",)
                          ).replace("name: bad", 'name: "bad\\n"', 1),
        )
        for args in (("--json", "show logs pod"), ("show logs pod",)):
            py, go = self.match_both(f1_root, *args, expected=1)
            self.assertEqual(py.stdout, b"")
            self.assertEqual(py.stderr, b"ERROR: \xd0\xbf\xd0\xbe\xd0\xb2\xd1\x80\xd0\xb5\xd0\xb6\xd0\xb4\xd1\x91\xd0\xbd\xd0\xbd\xd0\xb0\xd1\x8f \xd0\xba\xd0\xbe\xd0\xbb\xd0\xbb\xd0\xb5\xd0\xba\xd1\x86\xd0\xb8\xd1\x8f \xd1\x81\xd0\xba\xd0\xb8\xd0\xbb\xd0\xbb\xd0\xbe\xd0\xb2\n")
            self.assertEqual(py.stderr, go.stderr)

        if Path("/dev/full").exists():
            f2_root = make_root("f2")
            add_skill(f2_root, "alpha", triggers=("show logs pod",),
                      description="unrelated text", not_for=("other query",))
            commands = (
                [sys.executable, "-B", str(ROOT / "tools" / SCRIPTS["match"])],
                [str(self.binary), "match"],
            )
            for args in (("show logs pod",), ("--json", "show logs pod"), ("--help",)):
                stderr_results = []
                for prefix in commands:
                    with open("/dev/full", "wb") as sink:
                        proc = subprocess.run(
                            [*prefix, "--root", str(f2_root), *args],
                            stdout=sink, stderr=subprocess.PIPE, timeout=120,
                        )
                    self.assertEqual(proc.returncode, 2)
                    stderr_results.append(proc.stderr)
                self.assertEqual(stderr_results[0], stderr_results[1])
                self.assertEqual(
                    stderr_results[1],
                    "ERROR: ошибка записи результата\n".encode("utf-8"),
                )

        f3_root = make_root("f3")
        add_skill(f3_root, "alpha", triggers=("show logs pod",),
                  description="unrelated text", not_for=("other query",))
        add_skill(f3_root, "beta", triggers=("покажи логи пода",),
                  description="unrelated text", not_for=("other query",))
        for char in ("\x1c", "\x1d", "\x1e", "\x1f"):
            py, go = self.match_both(
                f3_root, "--json", f"show{char}logs pod", expected=0
            )
            payload = json.loads(go.stdout)
            self.assertEqual(json.loads(py.stdout), payload)
            self.assertEqual(payload["status"], "ambiguous")
            self.assertEqual(payload["total"], 2)
        py, go = self.match_both(
            f3_root, "--json", "-", expected=0,
            stdin=b"show\x1elogs pod",
        )
        self.assertEqual(json.loads(py.stdout), json.loads(go.stdout))

        if hasattr(os, "symlink"):
            f4_root = make_root("f4")
            add_skill(f4_root, "alpha", triggers=("show logs pod",),
                      description="unrelated text", not_for=("other query",))
            for name in ("z-linked", "b-linked", "a-linked"):
                os.symlink(f4_root / "skills" / "alpha", f4_root / "skills" / name)
            py, go = self.match_both(f4_root, "--json", "show logs pod", expected=1)
            self.assertEqual(py.stdout, b"")
            self.assertEqual(
                py.stderr,
                "ERROR: повреждённая коллекция скиллов: a-linked\n".encode("utf-8"),
            )
            self.assertEqual(py.stderr, go.stderr)

        f5_root = make_root("f5")
        add_skill(f5_root, "beta", triggers=("show logs pod",),
                  description="unrelated text", not_for=("other query",))
        add_skill(f5_root, "alpha", triggers=("show logs pod",),
                  description="unrelated text", not_for=("other query",))
        zeros = "0" * 4300
        py, go = self.match_both(
            f5_root, "--json", "--top", zeros + "1", "show logs pod", expected=0
        )
        self.assertEqual(json.loads(py.stdout), json.loads(go.stdout))
        self.assertEqual(len(json.loads(go.stdout)["matches"]), 1)
        self.assertEqual(json.loads(go.stdout)["total"], 2)
        py, go = self.match_both(
            f5_root, "--json", f"--top={zeros + '101'}", "show logs pod", expected=2
        )
        self.assertEqual(py.stdout, b"")
        self.assertEqual(py.stderr, go.stderr)

    def test_match_final_contract_compatibility(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        no_match = {
            "schema_version": 1,
            "status": "no_match",
            "total": 0,
            "matches": [],
        }

        def make_root(name):
            base = root / name
            (base / "skills").mkdir(parents=True)
            return base

        def add_skill(base, name, trigger, not_for):
            directory = base / "skills" / name
            directory.mkdir(parents=True, exist_ok=True)
            (directory / "SKILL.md").write_bytes(
                fx.make_skill(
                    name, description="unrelated text",
                    triggers=(trigger,), not_for=(not_for,),
                ).encode("utf-8")
            )

        for char in ("\x1c", "\x1d", "\x1e", "\x1f"):
            base = make_root(f"final-{ord(char):02x}")
            add_skill(base, "alpha", f"show{char}logs pod", "show logs pod")
            add_skill(base, "beta", "check image tag", "other query")
            control = f"show{char}logs pod"
            expected = {
                "schema_version": 1,
                "status": "matched",
                "total": 1,
                "matches": [{
                    "name": "alpha", "version": 1, "effects": "none",
                    "score": 100, "reason": "exact_trigger",
                }],
            }
            py, go = self.match_both(base, "--json", control, expected=0)
            self.assertEqual(py.stdout, go.stdout)
            self.assertEqual(py.stderr, b"")
            self.assertEqual(json.loads(go.stdout), expected)
            py, go = self.match_both(base, control, expected=0)
            self.assertEqual(py.stdout, go.stdout)
            py, go = self.match_both(
                base, "--json", "-", expected=0, stdin=control.encode("utf-8")
            )
            self.assertEqual(py.stdout, go.stdout)
            self.assertEqual(json.loads(go.stdout), expected)
            py, go = self.match_both(base, "--json", "show logs pod", expected=0)
            self.assertEqual(py.stdout, go.stdout)
            self.assertEqual(json.loads(go.stdout), no_match)
            py, go = self.match_both(base, "show logs pod", expected=0)
            self.assertEqual(py.stdout, go.stdout)
            self.assertEqual(go.stdout, b"no_match (0/0)\n")
            py, go = self.match_both(
                base, "--json", "-", expected=0, stdin=b"show logs pod"
            )
            self.assertEqual(py.stdout, go.stdout)
            self.assertEqual(json.loads(go.stdout), no_match)
            py, go = self.match_both(
                base, "--json", "check image tag", expected=0
            )
            self.assertEqual(py.stdout, go.stdout)
            beta = json.loads(go.stdout)
            self.assertEqual(beta["total"], 1)
            self.assertEqual(beta["matches"][0]["name"], "beta")
            self.assertEqual(beta["matches"][0]["score"], 100)
            self.assertEqual(beta["matches"][0]["reason"], "exact_trigger")

        reverse = make_root("final-reverse")
        add_skill(reverse, "alpha", "show logs pod", "show\x1elogs pod")
        py, go = self.match_both(reverse, "--json", "show logs pod", expected=0)
        self.assertEqual(py.stdout, go.stdout)
        self.assertEqual(json.loads(go.stdout)["matches"][0]["name"], "alpha")
        self.assertEqual(json.loads(go.stdout)["matches"][0]["score"], 100)
        py, go = self.match_both(reverse, "show\x1elogs pod", expected=0)
        self.assertEqual(py.stdout, go.stdout)
        self.assertEqual(go.stdout, b"no_match (0/0)\n")
        for args, stdin in (
            (("--json", "show\x1elogs pod"), None),
            (("--json", "-"), b"show\x1elogs pod"),
        ):
            py, go = self.match_both(reverse, *args, expected=0, stdin=stdin)
            self.assertEqual(py.stdout, go.stdout)
            self.assertEqual(json.loads(go.stdout), no_match)

        for label, trigger, not_for in (
            ("tab", "show\tlogs pod", "show logs pod"),
            ("nbsp", "show\u00a0logs pod", "show logs pod"),
            ("spaces", "show  logs pod", "show logs pod"),
            ("same-control", "show\x1elogs pod", "show\x1elogs pod"),
        ):
            base = make_root(f"final-overlap-{label}")
            add_skill(base, "alpha", trigger, not_for)
            for args in (("--json", "show logs pod"), ("show logs pod",)):
                py, go = self.match_both(base, *args, expected=1)
                self.assertEqual(py.stdout, b"")
                self.assertEqual(
                    py.stderr,
                    "ERROR: повреждённая коллекция скиллов: alpha\n".encode("utf-8"),
                )
                self.assertEqual(py.stderr, go.stderr)

        scale_root = root / "final-scale"
        scale_root.mkdir()
        scale_fixture.build_project(scale_root, 100, include_tools=False)
        add_skill(scale_root, "alpha-control", "show\x1elogs pod", "show logs pod")
        py, go = self.match_both(
            scale_root, "--json", "show\x1elogs pod", expected=0
        )
        self.assertEqual(py.stdout, go.stdout)
        self.assertEqual(py.stderr, b"")
        payload = json.loads(go.stdout)
        self.assertEqual(payload["matches"][0]["name"], "alpha-control")
        self.assertEqual(payload["matches"][0]["score"], 100)
        self.assertEqual(payload["matches"][0]["reason"], "exact_trigger")

    def test_match_final_output_pipeline_compatibility(self):
        if os.name != "posix":
            self.skipTest("Системный сценарий pipe/stdout пропущен вне POSIX")
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        skills = root / "skills"
        skills.mkdir()
        alpha = skills / "alpha"
        alpha.mkdir()
        (alpha / "SKILL.md").write_bytes(
            fx.make_skill(
                "alpha", description="unrelated text",
                triggers=("show logs pod",), not_for=("other query",),
            ).encode("utf-8")
        )
        commands = (
            [sys.executable, "-B", str(ROOT / "tools" / SCRIPTS["match"])],
            [str(self.binary), "match"],
        )
        expected_line = "ERROR: ошибка записи результата\n".encode("utf-8")
        modes = (
            ("show logs pod",),
            ("--json", "show logs pod"),
            ("--help",),
        )
        for args in modes:
            results = []
            for prefix in commands:
                with self.subTest(pipe=args, language=prefix[0]):
                    read_fd, write_fd = os.pipe()
                    os.close(read_fd)
                    try:
                        proc = subprocess.run(
                            [*prefix, "--root", str(root), *args],
                            stdout=write_fd, stderr=subprocess.PIPE, timeout=60,
                        )
                    finally:
                        os.close(write_fd)
                self.assertEqual(proc.returncode, 2, proc.stderr)
                self.assertEqual(proc.stderr, expected_line)
                results.append(proc.stderr)
            self.assertEqual(results[0], results[1])

            with self.subTest(python_closed=args):
                proc = subprocess.run(
                    [*commands[0], "--root", str(root), *args],
                    stderr=subprocess.PIPE, timeout=60,
                    preexec_fn=lambda: os.close(1),
                )
                self.assertEqual(proc.returncode, 2, proc.stderr)
                self.assertEqual(proc.stderr, expected_line)
                self.assertNotIn(b"Traceback", proc.stderr)
                self.assertNotIn(b"Exception ignored", proc.stderr)

            with self.subTest(go_closed=args):
                proc = subprocess.run(
                    [*commands[1], "--root", str(root), *args],
                    stderr=subprocess.PIPE, timeout=60,
                    preexec_fn=lambda: os.close(1),
                )
                self.assertTrue(
                    (proc.returncode == 0 and proc.stderr == b"")
                    or (proc.returncode == 2 and proc.stderr == expected_line),
                    (proc.returncode, proc.stderr),
                )

    def test_match_final_output_fd_compatibility(self):
        if os.name != "posix":
            self.skipTest("Системный сценарий stdout пропущен вне POSIX")
        if not Path("/dev/null").exists():
            self.skipTest("Нет /dev/null: системный сценарий stdout пропущен")
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        skills = root / "skills"
        skills.mkdir()
        alpha = skills / "alpha"
        alpha.mkdir()
        (alpha / "SKILL.md").write_bytes(
            fx.make_skill(
                "alpha", description="unrelated text",
                triggers=("show logs pod",), not_for=("other query",),
            ).encode("utf-8")
        )
        commands = (
            [sys.executable, "-B", str(ROOT / "tools" / SCRIPTS["match"])],
            [str(self.binary), "match"],
        )
        expected_line = "ERROR: ошибка записи результата\n".encode("utf-8")
        modes = (
            ("show logs pod",),
            ("--json", "show logs pod"),
            ("--help",),
        )
        for args in modes:
            captured = []
            for prefix in commands:
                with self.subTest(readonly=args, language=prefix[0]):
                    with open("/dev/null", "rb") as sink:
                        proc = subprocess.run(
                            [*prefix, "--root", str(root), *args],
                            stdout=sink, stderr=subprocess.PIPE, timeout=60,
                        )
                self.assertEqual(proc.returncode, 2, proc.stderr)
                self.assertEqual(proc.stderr, expected_line)
                self.assertNotIn(b"Traceback", proc.stderr)
                self.assertNotIn(b"Exception ignored", proc.stderr)

                with self.subTest(devnull=args, language=prefix[0]):
                    with open("/dev/null", "wb") as sink:
                        proc = subprocess.run(
                            [*prefix, "--root", str(root), *args],
                            stdout=sink, stderr=subprocess.PIPE, timeout=60,
                        )
                self.assertEqual(proc.returncode, 0, proc.stderr)
                self.assertEqual(proc.stderr, b"")

                with self.subTest(captured=args, language=prefix[0]):
                    proc = subprocess.run(
                        [*prefix, "--root", str(root), *args],
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60,
                    )
                self.assertEqual(proc.returncode, 0, proc.stderr)
                self.assertEqual(proc.stderr, b"")
                captured.append(proc.stdout)
            self.assertEqual(captured[0], captured[1])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    Compatibility.binary = parser.parse_args().binary.resolve(strict=True)
    unittest.main(argv=[sys.argv[0]])
