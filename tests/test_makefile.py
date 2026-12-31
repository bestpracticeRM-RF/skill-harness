import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import yaml

from harness_cli import ROOT

MAKE = shutil.which("make")
GO = shutil.which("go")
REQUIRE_MAKE = os.environ.get("SKILL_HARNESS_REQUIRE_MAKE") == "1"
GO_CHECK = bool(os.environ.get("SKILL_HARNESS_TEST_BIN"))
REQUIRED_TARGETS = (
    "help", "setup", "build", "test", "validate", "conflicts",
    "check", "compare", "vet", "report", "ci", "clean",
)
INHERITED_MAKE_VARIABLES = (
    "BIN", "BIN_ABS", "VENV", "VENV_PYTHON", "PYTHON_ABS", "VENV_STAMP",
    "JOURNAL", "REPORT_ARGS", "GO", "PYTHON",
    "MAKEFLAGS", "MAKEOVERRIDES", "MFLAGS", "GNUMAKEFLAGS", "MAKEFILES",
)


def makefile_targets():
    text = (ROOT / "Makefile").read_text(encoding="utf-8")
    return set(re.findall(r"^([A-Za-z0-9_.-]+):", text, re.MULTILINE))


def copy_project(destination):
    shutil.copytree(
        ROOT,
        destination,
        ignore=shutil.ignore_patterns(
            ".git", ".venv", "bin", "out", "local-cli", "custom-out",
            "AGENTS.md", "__pycache__", "*.pyc", "runs.jsonl", "skills",
        ),
    )


def make_fixture_skills(project):
    fixtures = {
        "fixture-alpha": ("проверь сертификаты кластера", "удали сертификат"),
        "fixture-beta": ("покажи логи пода", "удали под"),
    }
    for name, (trigger, excluded) in fixtures.items():
        directory = project / "skills" / name
        directory.mkdir(parents=True, exist_ok=True)
        (directory / "SKILL.md").write_text(
            f"---\ntriggers:\n  - \"{trigger}\"\nnot_for:\n  - \"{excluded}\"\n---\n# {name}\n",
            encoding="utf-8",
        )


def isolated_environment(extra=None):
    env = dict(os.environ)
    for name in INHERITED_MAKE_VARIABLES:
        env.pop(name, None)
    if extra:
        env.update(extra)
    return env


def run_make(directory, *args, timeout=180, env=None):
    return subprocess.run(
        [MAKE, *args],
        cwd=directory,
        text=True,
        capture_output=True,
        timeout=timeout,
        env=isolated_environment(env),
    )


class MakefileStaticTests(unittest.TestCase):
    def test_workflow_make_targets_exist(self):
        workflow = yaml.safe_load(
            (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
        )
        targets = makefile_targets()
        commands = []
        for job in workflow["jobs"].values():
            for step in job["steps"]:
                run = step.get("run")
                if run:
                    commands.extend(line.strip() for line in run.splitlines())
        make_commands = [line for line in commands if line.startswith("make ")]
        self.assertTrue(make_commands)
        for command in make_commands:
            parts = [part for part in command.split()[1:] if not part.startswith("-") and "=" not in part]
            self.assertTrue(parts, command)
            for target in parts:
                self.assertIn(target, targets, f"{command}: неизвестная цель make")


class MakefileToolTests(unittest.TestCase):
    def setUp(self):
        if not MAKE:
            if REQUIRE_MAKE:
                self.fail("GNU Make обязателен для обязательной проверки Makefile")
            self.skipTest("GNU Make недоступен")
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.directory = Path(tmp.name)

    def test_help_lists_required_targets(self):
        shutil.copyfile(ROOT / "Makefile", self.directory / "Makefile")
        for command in (("help",), ()):
            proc = run_make(self.directory, *command)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            for target in REQUIRED_TARGETS:
                self.assertRegex(proc.stdout, rf"(?m)^\s+{re.escape(target)}\s")

    def test_clean_removes_only_known_artifacts_and_ignores_overrides(self):
        shutil.copyfile(ROOT / "Makefile", self.directory / "Makefile")
        (self.directory / "bin").mkdir()
        (self.directory / "bin" / "skill-harness").write_text("binary", encoding="utf-8")
        (self.directory / "bin" / "user-file").write_text("keep", encoding="utf-8")
        (self.directory / "runs").mkdir()
        (self.directory / "runs" / "runs.jsonl").write_text("journal", encoding="utf-8")
        (self.directory / "user.txt").write_text("user", encoding="utf-8")
        (self.directory / ".venv").mkdir()
        (self.directory / ".venv" / "marker").write_text("venv", encoding="utf-8")
        victim = self.directory / "victim"
        victim.mkdir()
        (victim / "file").write_text("keep", encoding="utf-8")

        proc = run_make(
            self.directory, "clean",
            f"BIN={victim / 'file'}", f"VENV={victim}",
        )
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertFalse((self.directory / "bin" / "skill-harness").exists())
        for kept in (
            self.directory / "bin" / "user-file",
            self.directory / "runs" / "runs.jsonl",
            self.directory / "user.txt",
            self.directory / ".venv" / "marker",
            victim / "file",
        ):
            self.assertTrue(kept.exists(), kept)

    def test_clean_refuses_symlinked_bin(self):
        shutil.copyfile(ROOT / "Makefile", self.directory / "Makefile")
        victim = self.directory / "victim"
        victim.mkdir()
        (victim / "skill-harness").write_text("keep", encoding="utf-8")
        try:
            os.symlink(victim, self.directory / "bin")
        except OSError:
            self.skipTest("символические ссылки недоступны")
        proc = run_make(self.directory, "clean")
        self.assertNotEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("символической ссылкой", proc.stderr)
        self.assertTrue((victim / "skill-harness").exists())


class MakefileBuildTests(unittest.TestCase):
    def setUp(self):
        if not GO_CHECK and not REQUIRE_MAKE:
            self.skipTest("интеграционные тесты Makefile выполняются в Go CLI check")
        if not MAKE or not GO:
            if REQUIRE_MAKE:
                self.fail("Для обязательных интеграционных тестов Makefile нужны GNU Make и Go")
            self.skipTest("для интеграционных тестов Makefile нужны GNU Make и Go")
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.directory = Path(tmp.name) / "project"
        copy_project(self.directory)
        make_fixture_skills(self.directory)

    def test_bin_override_and_nested_path(self):
        for binary in ("local-cli", "out/custom/cli"):
            with self.subTest(binary=binary):
                proc = run_make(self.directory, "build", f"BIN={binary}")
                self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
                self.assertTrue((self.directory / binary).is_file())
                run = run_make(self.directory, "conflicts", f"BIN={binary}")
                self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
                self.assertIn("Скиллов: 2", run.stdout)
                self.assertIn("ошибок: 0", run.stdout)

    def test_build_observes_removed_go_source(self):
        extra = self.directory / "zz_temp.go"
        extra.write_text(
            'package main\n\nimport "fmt"\n\nfunc init() { fmt.Println("TEMP_MAKE_REBUILD_MARKER") }\n',
            encoding="utf-8",
        )
        silent_env = {"MAKEFLAGS": "-s"}
        binary = self.directory / "bin" / "skill-harness"

        first = run_make(self.directory, "build", env=silent_env)
        self.assertEqual(first.returncode, 0, first.stdout + first.stderr)
        before = subprocess.run([str(binary), "--version"], text=True, capture_output=True, timeout=60)
        self.assertEqual(before.returncode, 0, before.stdout + before.stderr)
        self.assertIn("TEMP_MAKE_REBUILD_MARKER", before.stdout)
        self.assertIn("skill-harness", before.stdout)

        extra.unlink()
        second = run_make(self.directory, "build", env=silent_env)
        self.assertEqual(second.returncode, 0, second.stdout + second.stderr)
        after = subprocess.run([str(binary), "--version"], text=True, capture_output=True, timeout=60)
        self.assertEqual(after.returncode, 0, after.stdout + after.stderr)
        self.assertNotIn("TEMP_MAKE_REBUILD_MARKER", after.stdout)
        self.assertIn("skill-harness", after.stdout)

    def test_nested_make_ignores_inherited_bin_and_makeflags(self):
        external = self.directory.parent / "external-cli"
        external.write_text("EXTERNAL BINARY MUST SURVIVE", encoding="utf-8")
        inherited = {
            "BIN": str(external),
            "BIN_ABS": str(external),
            "VENV": str(self.directory.parent / "inherited-venv"),
            "VENV_PYTHON": str(self.directory.parent / "inherited-venv" / "bin" / "python"),
            "PYTHON_ABS": str(self.directory.parent / "inherited-venv" / "bin" / "python"),
            "VENV_STAMP": str(self.directory.parent / "inherited-stamp"),
            "JOURNAL": str(self.directory.parent / "inherited.jsonl"),
            "REPORT_ARGS": "--json",
            "MAKEFLAGS": f"BIN={external}",
            "MAKEOVERRIDES": f"BIN={external}",
            "MFLAGS": f"BIN={external}",
        }
        with mock.patch.dict(os.environ, inherited):
            proc = run_make(self.directory, "build")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(external.read_text(encoding="utf-8"), "EXTERNAL BINARY MUST SURVIVE")
        self.assertTrue((self.directory / "bin" / "skill-harness").is_file())

    def test_build_refuses_symlinked_bin(self):
        victim = self.directory / "victim"
        victim.mkdir()
        try:
            os.symlink(victim, self.directory / "bin")
        except OSError:
            self.skipTest("символические ссылки недоступны")
        proc = run_make(self.directory, "build")
        self.assertNotEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("символической ссылкой", proc.stderr)
        self.assertEqual(list(victim.iterdir()), [])

    def test_build_refuses_symlinked_bin_parent(self):
        victim = self.directory / "victim"
        victim.mkdir()
        try:
            os.symlink(victim, self.directory / "custom-out")
        except OSError:
            self.skipTest("символические ссылки недоступны")
        proc = run_make(self.directory, "build", "BIN=custom-out/cli")
        self.assertNotEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("символической ссылкой", proc.stderr)
        self.assertFalse((victim / "cli").exists())
        self.assertEqual(list(victim.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
