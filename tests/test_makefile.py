import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

import yaml

from harness_cli import ROOT

MAKE = shutil.which("make")
GO = shutil.which("go")
REQUIRED_TARGETS = (
    "help", "setup", "build", "test", "validate", "conflicts",
    "check", "compare", "vet", "report", "ci", "clean",
)


def makefile_targets():
    text = (ROOT / "Makefile").read_text(encoding="utf-8")
    return set(re.findall(r"^([A-Za-z0-9_.-]+):", text, re.MULTILINE))


def copy_project(destination):
    shutil.copytree(
        ROOT,
        destination,
        ignore=shutil.ignore_patterns(
            ".git", ".venv", "bin", "out", "local-cli", "AGENTS.md",
            "__pycache__", "*.pyc", "runs.jsonl",
        ),
    )


def run_make(directory, *args, timeout=180):
    return subprocess.run(
        [MAKE, *args],
        cwd=directory,
        text=True,
        capture_output=True,
        timeout=timeout,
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


@unittest.skipUnless(MAKE and GO, "нужны GNU Make и Go")
class MakefileBuildTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.directory = Path(tmp.name) / "project"
        copy_project(self.directory)

    def test_bin_override_and_nested_path(self):
        for binary in ("local-cli", "out/custom/cli"):
            with self.subTest(binary=binary):
                proc = run_make(self.directory, "build", f"BIN={binary}")
                self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
                self.assertTrue((self.directory / binary).is_file())
                run = run_make(self.directory, "conflicts", f"BIN={binary}")
                self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
                self.assertIn("Скиллов: 1", run.stdout)

    def test_build_runs_after_removing_go_source(self):
        extra = self.directory / "zz_temp.go"
        extra.write_text("package main\n\nfunc init() {}\n", encoding="utf-8")
        first = run_make(self.directory, "build")
        self.assertEqual(first.returncode, 0, first.stdout + first.stderr)
        extra.unlink()
        second = run_make(self.directory, "build")
        self.assertEqual(second.returncode, 0, second.stdout + second.stderr)
        self.assertNotIn("Nothing to be done", second.stdout)
        self.assertIn("build -o", second.stdout)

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


if __name__ == "__main__":
    unittest.main()
