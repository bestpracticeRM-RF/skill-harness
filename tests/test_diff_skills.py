import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from harness_cli import ROOT, SCRIPTS, cli
import diff_fixture as fx
import scale_fixture

VERSION_RANGE_ERROR = (
    "поле version: нужно целое число от 1 до 9223372036854775807"
)
FULLWIDTH_TRANSLATION = str.maketrans("0123456789", "０１２３４５６７８９")


def diff_prefix():
    binary = os.environ.get("SKILL_HARNESS_TEST_BIN")
    if binary:
        return [binary, "diff"]
    return [sys.executable, "-B", str(ROOT / "tools" / SCRIPTS["diff"])]


def run_diff(root=None, args=(), cwd=None, env=None):
    command = diff_prefix()
    if root is not None:
        command += ["--root", str(root)]
    command += list(args)
    return subprocess.run(
        command, cwd=cwd, env=env, text=True, capture_output=True, timeout=120
    )


def by_name(payload):
    return {skill["name"]: skill for skill in payload["skills"]}


def findings(skill):
    return [
        (item["level"], item["code"], item["field"], item["side"], item["count"])
        for item in skill["findings"]
    ]


class DiffArgumentsTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)

    def assert_code2(self, proc):
        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
        self.assertEqual(proc.stdout, "")
        self.assertIn("ERROR:", proc.stderr)

    def test_help_returns_zero(self):
        proc = run_diff(None, ["--help"])
        self.assertEqual(proc.returncode, 0)
        self.assertIn("--base", proc.stdout)
        self.assertEqual(proc.stderr, "")

    def test_missing_base_and_bad_arguments(self):
        cases = [
            [],
            ["--base"],
            ["--base", ""],
            ["--base", "-x"],
            ["--base=--x"],
            ["--base", "HEAD", "--head", "-x"],
            ["--base", "HEAD", "--head", ""],
            ["--base", "HEAD", "extra"],
            ["--base", "HEAD", "--unknown"],
            ["--base", "HEAD", "--skills-dir", "../skills"],
            ["--base", "HEAD", "--skills-dir", "/skills"],
            ["--base", "HEAD", "--skills-dir", "."],
            ["--base", "HEAD", "--skills-dir", ""],
            ["--base", "HEAD", "--skills-dir", "a/../b"],
        ]
        for args in cases:
            with self.subTest(args=args):
                self.assert_code2(run_diff(self.dir, args))

    def test_no_repository(self):
        self.assert_code2(run_diff(self.dir, ["--base", "HEAD", "--json"]))

    def test_missing_git_executable(self):
        empty = self.dir / "empty-path"
        empty.mkdir()
        env = os.environ.copy()
        env["PATH"] = str(empty)
        proc = run_diff(self.dir, ["--base", "HEAD", "--json"], env=env)
        self.assert_code2(proc)

    def test_f5b_missing_pyyaml_in_python(self):
        script = str(ROOT / "tools" / "diff_skills.py")
        tools = str(ROOT / "tools")
        code = (
            "import runpy,sys;"
            f"sys.path.insert(0,{tools!r});"
            f"sys.argv=['diff_skills.py','--base','HEAD','--json'];"
            f"runpy.run_path({script!r},run_name='__main__')"
        )
        proc = subprocess.run(
            [sys.executable, "-I", "-S", "-c", code],
            cwd=self.dir,
            text=True,
            capture_output=True,
            timeout=60,
        )
        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
        self.assertEqual(proc.stdout, "")
        lines = proc.stderr.strip().splitlines()
        self.assertEqual(len(lines), 1, proc.stderr)
        self.assertIn("PyYAML", lines[0])
        self.assertNotIn("Traceback", proc.stderr)
        self.assertNotIn("Git", proc.stderr)

        help_code = code.replace("'--base','HEAD','--json'", "'--help'")
        proc = subprocess.run(
            [sys.executable, "-I", "-S", "-c", help_code],
            cwd=self.dir,
            text=True,
            capture_output=True,
            timeout=60,
        )
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("--base", proc.stdout)
        self.assertEqual(proc.stderr, "")

        validate_code = (
            "import runpy,sys;"
            f"sys.path.insert(0,{tools!r});"
            f"runpy.run_path({str(ROOT / 'tools' / 'validate_skills.py')!r},run_name='__main__')"
        )
        validate = subprocess.run(
            [sys.executable, "-I", "-S", "-c", validate_code],
            cwd=self.dir,
            text=True,
            capture_output=True,
            timeout=60,
        )
        self.assertEqual(validate.returncode, 2)
        self.assertIn("PyYAML", validate.stdout)
        self.assertEqual(validate.stderr, "")

        for name, argv in (
            ("log_run.py", [
                "--journal", str(self.dir / "journal.jsonl"),
                "--skills-dir", str(self.dir / "skills"),
                "--skill", "demo", "--request", "x", "--verdict", "ok",
            ]),
            ("revise_brief.py", [
                "--skill", "demo",
                "--skills-dir", str(self.dir / "skills"),
                "--regress", str(self.dir / "REGRESS.md"),
                "--journal", str(self.dir / "journal.jsonl"),
            ]),
        ):
            with self.subTest(script=name):
                code = (
                    "import runpy,sys;"
                    f"sys.path.insert(0,{tools!r});"
                    f"sys.argv={[name, *argv]!r};"
                    f"runpy.run_path({str(ROOT / 'tools' / name)!r},run_name='__main__')"
                )
                proc = subprocess.run(
                    [sys.executable, "-I", "-S", "-c", code],
                    cwd=self.dir,
                    text=True,
                    capture_output=True,
                    timeout=60,
                )
                self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
                self.assertIn("PyYAML", proc.stdout)
                self.assertEqual(proc.stderr, "")
                self.assertNotIn("Traceback", proc.stdout + proc.stderr)
        self.assertFalse((self.dir / "journal.jsonl").exists())


class VersionLimitsTests(unittest.TestCase):
    MAX = 9223372036854775807

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.skills = self.dir / "skills"
        self.journal = self.dir / "runs.jsonl"

    def write_skill(self, text):
        skill = self.skills / "demo"
        skill.mkdir(parents=True, exist_ok=True)
        (skill / "SKILL.md").write_bytes(text.encode("utf-8"))

    def run_tool(self, command, *args):
        return subprocess.run(
            [*cli(command), *args],
            cwd=self.dir,
            text=True,
            capture_output=True,
            timeout=60,
        )

    def validate(self):
        return self.run_tool("validate", "--no-regress", "--skills-dir", str(self.skills))

    def log(self, *extra):
        return self.run_tool(
            "log",
            "--journal", str(self.journal),
            "--skills-dir", str(self.skills),
            "--skill", "demo",
            "--request", "локальная проверка",
            "--verdict", "ok",
            *extra,
        )

    def brief(self):
        return self.run_tool(
            "brief",
            "--skill", "demo",
            "--skills-dir", str(self.skills),
            "--regress", str(self.dir / "REGRESS.md"),
            "--journal", str(self.journal),
        )

    def test_v3_explicit_int_whitespace_validate_and_log(self):
        self.write_skill(fx.make_skill("demo", version=1).replace(
            "version: 1", 'version: !!int " 2 "', 1
        ))
        validate = self.validate()
        self.assertEqual(validate.returncode, 0, validate.stdout + validate.stderr)
        log = self.log()
        self.assertEqual(log.returncode, 0, log.stdout + log.stderr)
        rows = self.journal.read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(rows), 1)
        self.assertEqual(json.loads(rows[0])["version"], 2)

    def test_unicode_versions_yaml_validate_log_brief(self):
        max_fullwidth = str(self.MAX).translate(FULLWIDTH_TRANSLATION)
        max_plus_one = str(self.MAX + 1).translate(FULLWIDTH_TRANSLATION)
        valid = [
            ('!!int "２"', 2),
            ('!!int "٢"', 2),
            ('!!int "२"', 2),
            ('!!int " +２ "', 2),
            ('!!int "१२"', 12),
            ('!!int "２_３"', 23),
            ('!!int "２:０１"', 121),
            ('!!int "０１０"', 10),
            ('!!int "0１０"', 8),
            ('!!int "0o２"', 2),
            (f'!!int "{max_fullwidth}"', self.MAX),
        ]
        for expression, expected in valid:
            with self.subTest(valid=expression):
                text = fx.make_skill("demo", version=1).replace(
                    "version: 1", f"version: {expression}", 1
                )
                self.write_skill(text)
                validate = self.validate()
                self.assertEqual(validate.returncode, 0,
                                 validate.stdout + validate.stderr)
                if self.journal.exists():
                    self.journal.unlink()
                log = self.log()
                self.assertEqual(log.returncode, 0, log.stdout + log.stderr)
                row = json.loads(self.journal.read_text(encoding="utf-8").splitlines()[0])
                self.assertEqual(row["version"], expected)

        syntax_errors = [
            '!!int "²"',
            '!!int "Ⅳ"',
            '!!int "0o+2"',
            '!!int "0o 2"',
            '!!int "+++2"',
            '!!int ""',
            '!!int "   "',
        ]
        for expression in syntax_errors:
            with self.subTest(syntax=expression):
                text = fx.make_skill("demo", version=1).replace(
                    "version: 1", f"version: {expression}", 1
                )
                self.write_skill(text)
                validate = self.validate()
                self.assertEqual(validate.returncode, 1,
                                 validate.stdout + validate.stderr)
                output = validate.stdout + validate.stderr
                self.assertIn("front-matter", output)
                self.assertNotIn("поле version", output)
                self.assertNotIn("Traceback", output)
                if self.journal.exists():
                    self.journal.unlink()
                log = self.log()
                self.assertEqual(log.returncode, 2, log.stdout + log.stderr)
                self.assertFalse(self.journal.exists())
                brief = self.brief()
                self.assertEqual(brief.returncode, 2, brief.stdout + brief.stderr)

        range_errors = [
            '"２"',
            '!!str "２"',
            "0o2",
            "true",
            "2.0",
            "0",
            "-1",
            "153722867280912930:08",
            "307445734561825860:18",
            "9223372036854775808",
            f'!!int "{max_plus_one}"',
        ]
        for expression in range_errors:
            with self.subTest(range=expression):
                text = fx.make_skill("demo", version=1).replace(
                    "version: 1", f"version: {expression}", 1
                )
                self.write_skill(text)
                validate = self.validate()
                self.assertEqual(validate.returncode, 1,
                                 validate.stdout + validate.stderr)
                output = validate.stdout + validate.stderr
                self.assertIn(VERSION_RANGE_ERROR, output)
                self.assertNotIn("Traceback", output)
                if self.journal.exists():
                    self.journal.unlink()
                log = self.log()
                self.assertEqual(log.returncode, 2, log.stdout + log.stderr)
                self.assertFalse(self.journal.exists())
                self.assertIn(VERSION_RANGE_ERROR, log.stdout + log.stderr)
                brief = self.brief()
                self.assertEqual(brief.returncode, 2, brief.stdout + brief.stderr)
                self.assertIn(VERSION_RANGE_ERROR, brief.stdout + brief.stderr)

        self.write_skill(fx.make_skill("demo", version=1).replace(
            'description: "Проверка demo"', "description: 9223372036854775808", 1
        ))
        validate = self.validate()
        self.assertEqual(validate.returncode, 1, validate.stdout + validate.stderr)
        self.assertIn("поле description", validate.stdout)
        self.assertNotIn("поле version", validate.stdout)

    def test_unicode_log_version_flag(self):
        max_fullwidth = str(self.MAX).translate(FULLWIDTH_TRANSLATION)
        max_plus_one = str(self.MAX + 1).translate(FULLWIDTH_TRANSLATION)
        self.write_skill(fx.make_skill("demo", version=1))
        for raw, expected in (
            ("２", 2),
            ("+१२", 12),
            ("１_0", 10),
            ("010", 10),
            ("1_0", 10),
            (max_fullwidth, self.MAX),
        ):
            with self.subTest(valid=raw):
                if self.journal.exists():
                    self.journal.unlink()
                log = self.log("--version", raw)
                self.assertEqual(log.returncode, 0, log.stdout + log.stderr)
                row = json.loads(self.journal.read_text(encoding="utf-8").splitlines()[0])
                self.assertEqual(row["version"], expected)

        existing = (
            b'{"ts":"2026-01-01T00:00:00Z","skill":"demo","version":1,'
            b'"request":"old","verdict":"ok"}\n'
        )
        for raw in ("_10", "10_", "1__0", "0x10", "²", "Ⅳ"):
            with self.subTest(syntax=raw):
                self.journal.write_bytes(existing)
                log = self.log("--version", raw)
                self.assertEqual(log.returncode, 2, log.stdout + log.stderr)
                self.assertEqual(self.journal.read_bytes(), existing)
                self.assertNotIn(VERSION_RANGE_ERROR, log.stdout + log.stderr)
                self.assertNotIn("Traceback", log.stdout + log.stderr)
        for raw in ("0", "-1", str(self.MAX + 1), max_plus_one):
            with self.subTest(range=raw):
                self.journal.write_bytes(existing)
                log = self.log("--version", raw)
                self.assertEqual(log.returncode, 2, log.stdout + log.stderr)
                self.assertEqual(self.journal.read_bytes(), existing)
                self.assertIn(VERSION_RANGE_ERROR, log.stdout + log.stderr)
                self.assertNotIn("Traceback", log.stdout + log.stderr)

    def test_explicit_int_sign_prefix_and_log_decimal(self):
        self.write_skill(fx.make_skill("demo", version=1).replace(
            "version: 1", 'version: !!int "+++2"', 1
        ))
        validate = self.validate()
        self.assertEqual(validate.returncode, 1, validate.stdout + validate.stderr)
        self.assertNotIn("Traceback", validate.stdout + validate.stderr)
        log = self.log()
        self.assertEqual(log.returncode, 2, log.stdout + log.stderr)
        self.assertFalse(self.journal.exists())
        brief = self.brief()
        self.assertEqual(brief.returncode, 2, brief.stdout + brief.stderr)

        self.write_skill(fx.make_skill("demo", version=1).replace(
            "version: 1", 'version: !!int "0o2"', 1
        ))
        validate = self.validate()
        self.assertEqual(validate.returncode, 0, validate.stdout + validate.stderr)
        log = self.log()
        self.assertEqual(log.returncode, 0, log.stdout + log.stderr)
        row = json.loads(self.journal.read_text(encoding="utf-8").splitlines()[0])
        self.assertEqual(row["version"], 2)

        self.write_skill(fx.make_skill("demo", version=1))
        self.journal.unlink()
        log = self.log("--version", "010")
        self.assertEqual(log.returncode, 0, log.stdout + log.stderr)
        row = json.loads(self.journal.read_text(encoding="utf-8").splitlines()[0])
        self.assertEqual(row["version"], 10)
        existing = self.journal.read_bytes()
        log = self.log("--version", "0x10")
        self.assertEqual(log.returncode, 2, log.stdout + log.stderr)
        self.assertEqual(self.journal.read_bytes(), existing)

        self.journal.unlink()
        log = self.log("--version", "1_0")
        self.assertEqual(log.returncode, 0, log.stdout + log.stderr)
        row = json.loads(self.journal.read_text(encoding="utf-8").splitlines()[0])
        self.assertEqual(row["version"], 10)
        existing = self.journal.read_bytes()
        for bad in ("_10", "10_", "1__0", "0x1_0"):
            with self.subTest(version=bad):
                log = self.log("--version", bad)
                self.assertEqual(log.returncode, 2, log.stdout + log.stderr)
                self.assertEqual(self.journal.read_bytes(), existing)

    def test_negative_versions_validate_log_brief(self):
        expressions = [
            '" 2 "',
            '!!str "2"',
            '!!int ""',
            '!!int "   "',
            '!!int "+++2"',
            '!!int "0o+2"',
            '!!int "0o 2"',
            "true",
            "2.0",
            "0",
            "-1",
            "307445734561825860:18",
            "153722867280912930:08",
            "9223372036854775808",
        ]
        for expression in expressions:
            with self.subTest(version=expression):
                text = fx.make_skill("demo", version=1).replace(
                    "version: 1", f"version: {expression}", 1
                )
                self.write_skill(text)
                validate = self.validate()
                self.assertEqual(validate.returncode, 1, validate.stdout + validate.stderr)
                output = validate.stdout + validate.stderr
                self.assertTrue("поле version" in output or "front-matter" in output, output)
                self.assertNotIn("Traceback", output)

        representative = [
            "307445734561825860:18",
            "153722867280912930:08",
            "9223372036854775808",
            '" 2 "',
            '!!int "   "',
        ]
        for expression in representative:
            with self.subTest(log_brief_version=expression):
                text = fx.make_skill("demo", version=1).replace(
                    "version: 1", f"version: {expression}", 1
                )
                self.write_skill(text)
                if self.journal.exists():
                    self.journal.unlink()
                log = self.log()
                self.assertEqual(log.returncode, 2, log.stdout + log.stderr)
                self.assertNotIn("Traceback", log.stdout + log.stderr)
                self.assertFalse(self.journal.exists())
                brief = self.brief()
                self.assertEqual(brief.returncode, 2, brief.stdout + brief.stderr)
                self.assertNotIn("Traceback", brief.stdout + brief.stderr)

    def test_v2_log_explicit_version_range_and_journal_preserved(self):
        self.write_skill(fx.make_skill("demo", version=1))
        existing = b'{"ts":"2026-01-01T00:00:00Z","skill":"demo","version":1,"request":"old","verdict":"ok"}\n'
        self.journal.write_bytes(existing)
        for bad in (str(self.MAX + 1), "0", "-1", "not-a-number"):
            with self.subTest(version=bad):
                proc = self.log("--version", bad)
                self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
                self.assertNotIn("Traceback", proc.stdout + proc.stderr)
                self.assertEqual(self.journal.read_bytes(), existing)

        self.journal.unlink()
        proc = self.log("--version", str(self.MAX))
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        row = json.loads(self.journal.read_text(encoding="utf-8").splitlines()[0])
        self.assertEqual(row["version"], self.MAX)

        self.journal.unlink()
        self.write_skill(fx.make_skill("demo", version=self.MAX))
        proc = self.log()
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        row = json.loads(self.journal.read_text(encoding="utf-8").splitlines()[0])
        self.assertEqual(row["version"], self.MAX)

        existing = b'{"ts":"2026-01-01T00:00:00Z","skill":"demo","version":1,"request":"old","verdict":"ok"}\n'
        self.journal.write_bytes(existing)
        self.write_skill(fx.make_skill("demo", version=1).replace(
            "version: 1", "version: 9223372036854775808", 1
        ))
        proc = self.log()
        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
        self.assertEqual(self.journal.read_bytes(), existing)

    def test_v2_report_invalid_version_jsonl(self):
        self.write_skill(fx.make_skill("demo", version=1))
        valid_max = {
            "ts": "2026-01-01T00:00:00Z", "skill": "demo",
            "version": self.MAX, "request": "max", "verdict": "ok",
        }
        invalid = {
            "ts": "2026-01-01T00:01:00Z", "skill": "demo",
            "version": self.MAX + 1, "request": "bad", "verdict": "ok",
        }
        invalid_unicode = {
            "ts": "2026-01-01T00:01:30Z", "skill": "demo",
            "version": "２", "request": "bad unicode", "verdict": "ok",
        }
        valid_one = {
            "ts": "2026-01-01T00:02:00Z", "skill": "demo",
            "version": 1, "request": "one", "verdict": "ok",
        }
        lines = [
            json.dumps(row, ensure_ascii=False)
            for row in (valid_max, invalid, invalid_unicode, valid_one)
        ]
        raw = ("\n".join(lines) + "\n").encode("utf-8")
        self.journal.write_bytes(raw)
        proc = self.run_tool(
            "report", "--journal", str(self.journal), "--skills-dir", str(self.skills),
            "--json",
        )
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        self.assertNotIn("Traceback", proc.stderr)
        payload = json.loads(proc.stdout)
        self.assertEqual(payload["records"], 2)
        self.assertEqual([item["line"] for item in payload["invalid"]], [2, 3])
        for item in payload["invalid"]:
            self.assertEqual(item["error"], VERSION_RANGE_ERROR)
        self.assertIn(str(self.MAX), payload["versions"]["demo"])
        self.assertIn("1", payload["versions"]["demo"])
        self.assertEqual(self.journal.read_bytes(), raw)


class DiffGitTests(unittest.TestCase):
    def setUp(self):
        if not fx.HAVE_GIT:
            self.skipTest("Git недоступен: интеграционные проверки diff пропущены")
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp_path = Path(tmp.name)
        self.counter = 0
        self.repo = self.fresh_repo()

    def fresh_repo(self, name=None):
        if name is None:
            self.counter += 1
            name = f"repo-{self.counter}"
        return fx.GitRepo(self.tmp_path / name)

    def diff_json(self, repo, base, head, *extra, code=None):
        proc = run_diff(repo.root, ["--base", base, "--head", head, "--json", *extra])
        if code is not None:
            self.assertEqual(proc.returncode, code, proc.stdout + proc.stderr)
        if proc.returncode in (0, 1):
            return proc, json.loads(proc.stdout)
        return proc, None

    def test_d01_empty_and_outside_changes(self):
        repo = self.repo
        fx.write_skill(repo, "alpha", version=1)
        base = repo.commit("base")
        repo.write("README.md", "вне скиллов\n")
        head = repo.commit("outside")
        proc, payload = self.diff_json(repo, base, head, code=0)
        self.assertEqual(payload["schema_version"], 1)
        self.assertEqual(payload["base"], base)
        self.assertEqual(payload["head"], head)
        self.assertEqual(payload["summary"], {
            "added": 0, "removed": 0, "modified": 0, "invalid": 0,
            "errors": 0, "reviews": 0,
        })
        self.assertEqual(payload["skills"], [])
        text = run_diff(repo.root, ["--base", base, "--head", head])
        self.assertEqual(text.returncode, 0)
        self.assertIn("добавлено 0, удалено 0, изменено 0", text.stdout)
        self.assertNotIn(str(self.tmp_path), text.stdout + text.stderr)
        same = run_diff(repo.root, ["--base", base, "--head", base, "--json"])
        self.assertEqual(same.returncode, 0)
        self.assertEqual(json.loads(same.stdout)["skills"], [])

    def test_d02_new_removed_rename(self):
        repo = self.repo
        fx.write_skill(repo, "alpha", version=1)
        base = repo.commit("base")

        fx.write_skill(repo, "beta", version=1)
        head_v1 = repo.commit("new v1")
        proc, payload = self.diff_json(repo, base, head_v1, code=0)
        self.assertEqual(payload["summary"]["added"], 1)
        self.assertEqual(payload["summary"]["reviews"], 1)
        skill = by_name(payload)["beta"]
        self.assertEqual(skill["status"], "added")
        self.assertIsNone(skill["base_version"])
        self.assertEqual(skill["head_version"], 1)
        self.assertEqual(skill["changed_fields"], [])
        self.assertEqual(skill["changed_files"], [])
        self.assertFalse(skill["body_changed"])
        self.assertFalse(skill["mode_changed"])
        self.assertEqual(findings(skill), [("REVIEW", "SKILL_ADDED", None, None, 1)])

        fx.write_skill(repo, "gamma", version=2)
        head_v2 = repo.commit("new v2")
        proc, payload = self.diff_json(repo, base, head_v2, code=1)
        gamma = by_name(payload)["gamma"]
        self.assertEqual(gamma["status"], "added")
        self.assertEqual(gamma["head_version"], 2)
        self.assertEqual(findings(gamma), [
            ("ERROR", "INITIAL_VERSION", "version", None, 1),
            ("REVIEW", "SKILL_ADDED", None, None, 1),
        ])
        self.assertEqual(payload["summary"]["errors"], 1)

        repo2 = self.fresh_repo()
        fx.write_skill(repo2, "only", version=1)
        base2 = repo2.commit("base")
        repo2.remove("skills/only/SKILL.md")
        head2 = repo2.commit("remove last")
        proc, payload = self.diff_json(repo2, base2, head2, code=1)
        self.assertEqual([s["name"] for s in payload["skills"]], ["only"])
        skill = payload["skills"][0]
        self.assertEqual(skill["status"], "removed")
        self.assertEqual(skill["base_version"], 1)
        self.assertIsNone(skill["head_version"])
        self.assertEqual(findings(skill), [("ERROR", "SKILL_REMOVED", None, None, 1)])

        repo3 = self.fresh_repo()
        fx.write_skill(repo3, "old", version=1)
        base3 = repo3.commit("base")
        repo3.remove("skills/old/SKILL.md")
        fx.write_skill(repo3, "new", version=1)
        head3 = repo3.commit("rename")
        proc, payload = self.diff_json(repo3, base3, head3, code=1)
        self.assertEqual([s["name"] for s in payload["skills"]], ["new", "old"])
        self.assertEqual(by_name(payload)["old"]["status"], "removed")
        self.assertEqual(by_name(payload)["new"]["status"], "added")
        self.assertEqual(payload["summary"], {
            "added": 1, "removed": 1, "modified": 0, "invalid": 0,
            "errors": 1, "reviews": 1,
        })

    def test_d03_version_and_content_rules(self):
        scenarios = [
            ("description", 1, {"description": "Новое описание"}, 1,
             [("ERROR", "VERSION_NOT_BUMPED", "version", None, 1)],
             ["description"], False, []),
            ("body", 1, {"body": "# Скилл\n\nДругое тело.\n"}, 1,
             [("ERROR", "VERSION_NOT_BUMPED", "version", None, 1)],
             [], True, []),
            ("bump", 2, {"description": "Новое описание"}, 0,
             [], ["description", "version"], False, []),
            ("decreased", 1, {"description": "Новое описание"}, 1,
             [("ERROR", "VERSION_DECREASED", "version", None, 1)],
             ["description", "version"], False, []),
            ("jump", 3, {"description": "Новое описание"}, 1,
             [("ERROR", "VERSION_JUMP", "version", None, 1)],
             ["description", "version"], False, []),
            ("only", 2, {}, 0,
             [("REVIEW", "VERSION_ONLY", "version", None, 1)],
             ["version"], False, []),
        ]
        for name, head_version, changes, code, expected, fields, body, files in scenarios:
            with self.subTest(name=name):
                repo = self.fresh_repo()
                base_version = 2 if name == "decreased" else 1
                fx.write_skill(repo, "demo", version=base_version)
                base = repo.commit("base")
                fx.write_skill(repo, "demo", version=head_version, **changes)
                head = repo.commit("head")
                proc, payload = self.diff_json(repo, base, head, code=code)
                skill = by_name(payload)["demo"]
                self.assertEqual(skill["status"], "modified")
                self.assertEqual(skill["base_version"], base_version)
                self.assertEqual(skill["head_version"], head_version)
                self.assertEqual(skill["changed_fields"], fields)
                self.assertEqual(skill["body_changed"], body)
                self.assertFalse(skill["mode_changed"])
                self.assertEqual(skill["changed_files"], files)
                self.assertEqual(findings(skill), expected)

        repo = self.fresh_repo()
        fx.write_skill(repo, "demo", version=1)
        repo.write("skills/demo/assets/a.txt", "one")
        base = repo.commit("base")
        repo.write("skills/demo/assets/a.txt", "two")
        head = repo.commit("resource")
        proc, payload = self.diff_json(repo, base, head, code=1)
        skill = by_name(payload)["demo"]
        self.assertEqual(skill["changed_fields"], [])
        self.assertEqual(skill["changed_files"], ["assets/a.txt"])
        self.assertFalse(skill["body_changed"])
        self.assertEqual(findings(skill), [
            ("ERROR", "VERSION_NOT_BUMPED", "version", None, 1),
        ])

        repo = self.fresh_repo()
        fx.write_skill(repo, "demo", version=1)
        base = repo.commit("base")
        head = repo.commit("same", allow_empty=True)
        proc, payload = self.diff_json(repo, base, head, code=0)
        self.assertEqual(payload["skills"], [])

    def test_d04_protected_fields(self):
        effects_cases = [
            ("none", None, "local", None),
            ("local", None, "none", None),
            ("external", ("подтвердить",), "local", ("подтвердить",)),
        ]
        for base_effects, base_approval, head_effects, head_approval in effects_cases:
            with self.subTest(effects=(base_effects, head_effects)):
                repo = self.fresh_repo()
                fx.write_skill(repo, "demo", version=1, effects=base_effects,
                               approval=base_approval)
                base = repo.commit("base")
                fx.write_skill(repo, "demo", version=2, effects=head_effects,
                               approval=head_approval)
                head = repo.commit("head")
                proc, payload = self.diff_json(repo, base, head, code=1)
                skill = by_name(payload)["demo"]
                self.assertEqual(findings(skill), [
                    ("ERROR", "EFFECTS_CHANGED", "effects", None, 1),
                ])
                self.assertIn("effects", skill["changed_fields"])

        removal_cases = [
            ("forbidden", {"forbidden": ("A", "B", "C")}, {"forbidden": ("A", "C")},
             "forbidden", 1, "FORBIDDEN_REMOVED"),
            ("forbidden-paraphrase",
             {"forbidden": ("Изменение файлов проекта",)},
             {"forbidden": ("Не менять файлы проекта",)},
             "forbidden", 1, "FORBIDDEN_REMOVED"),
            ("stop_conditions", {"stop_conditions": ("S1", "S2", "S3")},
             {"stop_conditions": ("S1",)}, "stop_conditions", 2, "STOP_CONDITION_REMOVED"),
            ("approval-whole", {"approval": ("подтвердить",)}, {"approval": None},
             "approval", 1, "APPROVAL_REMOVED"),
            ("approval-part", {"approval": ("a", "b")}, {"approval": ("a",)},
             "approval", 1, "APPROVAL_REMOVED"),
        ]
        for name, base_kwargs, head_kwargs, field, count, code in removal_cases:
            with self.subTest(name=name):
                repo = self.fresh_repo()
                fx.write_skill(repo, "demo", version=1, **base_kwargs)
                base = repo.commit("base")
                fx.write_skill(repo, "demo", version=2, **head_kwargs)
                head = repo.commit("head")
                proc, payload = self.diff_json(repo, base, head, code=1)
                skill = by_name(payload)["demo"]
                self.assertEqual(findings(skill), [
                    ("ERROR", code, field, None, count),
                ])
                self.assertIn(field, skill["changed_fields"])

        repo = self.fresh_repo()
        fx.write_skill(repo, "demo", version=1, allowed_tools=("read",))
        base = repo.commit("base")
        fx.write_skill(repo, "demo", version=2,
                       allowed_tools=("read", "python", "helm-render"))
        head = repo.commit("head")
        proc, payload = self.diff_json(repo, base, head, code=1)
        self.assertEqual(findings(by_name(payload)["demo"]), [
            ("ERROR", "TOOL_ADDED", "allowed_tools", None, 2),
        ])

        repo = self.fresh_repo()
        fx.write_skill(repo, "demo", version=1, effects="external", approval=("x",))
        base = repo.commit("base")
        fx.write_skill(repo, "demo", version=2, effects="external", approval=None)
        head = repo.commit("head")
        proc, payload = self.diff_json(repo, base, head, code=1)
        skill = by_name(payload)["demo"]
        self.assertEqual(skill["status"], "invalid")
        self.assertIsNone(skill["head_version"])
        self.assertEqual(findings(skill), [
            ("ERROR", "INVALID_CONTRACT", None, "head", 1),
        ])

        repo = self.fresh_repo()
        fx.write_skill(repo, "demo", version=1, forbidden=("A",),
                       stop_conditions=("S",), allowed_tools=("read", "python"),
                       approval=("x",))
        base = repo.commit("base")
        fx.write_skill(repo, "demo", version=2, forbidden=("A", "B"),
                       stop_conditions=("S", "S2"), allowed_tools=("read",),
                       approval=("x", "y"))
        head = repo.commit("head")
        proc, payload = self.diff_json(repo, base, head, code=0)
        skill = by_name(payload)["demo"]
        self.assertEqual(skill["status"], "modified")
        self.assertEqual(findings(skill), [])
        self.assertEqual(skill["changed_fields"], [
            "allowed_tools", "approval", "forbidden", "stop_conditions", "version",
        ])
        self.assertEqual(payload["summary"]["errors"], 0)

    def test_d05_formatting_and_selection(self):
        repo = self.fresh_repo()
        base_text = fx.make_skill(
            "demo", version=1, forbidden=("A", "B"), stop_conditions=("S1", "S2"),
            allowed_tools=("read", "python"), approval=("x", "y"),
            body="# Скилл\n\nТекст.\n",
        )
        fx.write_skill(repo, "demo", base_text)
        base = repo.commit("base")
        head_text = (
            "---\n"
            "# комментарий\n"
            "not_for:\n  - \"удали demo\"\n"
            "triggers:\n  - 'проверь demo'\n"
            "forbidden: [\"B\", 'A']\n"
            "stop_conditions: [S2, 'S1']\n"
            "outputs:\n  - \"Выход\"\n"
            "inputs: [\"Вход\"]\n"
            "allowed_tools: [python, read]\n"
            "approval: [\"y\", 'x']\n"
            "effects: none\n"
            "version: 1\n"
            "description: 'Проверка demo'\n"
            "name: \"demo\"\n"
            "---\n"
            "# Скилл\r\n\r\nТекст.\r\n"
        )
        fx.write_skill(repo, "demo", head_text)
        head = repo.commit("format")
        proc, payload = self.diff_json(repo, base, head, code=0)
        self.assertEqual(payload["skills"], [])

        repo = self.fresh_repo()
        fx.write_skill(repo, "demo", version=1)
        base = repo.commit("base")
        fx.write_skill(repo, "demo", version=2,
                       triggers=("проверь demo", "другой запрос"),
                       not_for=("удали demo", "ещё запрос"))
        head = repo.commit("selection")
        proc, payload = self.diff_json(repo, base, head, code=0)
        skill = by_name(payload)["demo"]
        self.assertEqual(skill["changed_fields"], ["not_for", "triggers", "version"])
        self.assertEqual(findings(skill), [
            ("REVIEW", "SELECTION_CHANGED", "not_for", None, 1),
            ("REVIEW", "SELECTION_CHANGED", "triggers", None, 1),
        ])
        self.assertEqual(payload["summary"]["reviews"], 2)

        repo = self.fresh_repo()
        fx.write_skill(repo, "demo", version=1, triggers=("t1", "t2"))
        base = repo.commit("base")
        fx.write_skill(repo, "demo", version=2, triggers=("t2", "t1"))
        head = repo.commit("reorder")
        proc, payload = self.diff_json(repo, base, head, code=0)
        self.assertEqual(findings(by_name(payload)["demo"]), [
            ("REVIEW", "SELECTION_CHANGED", "triggers", None, 1),
        ])

    def test_d06_multiple_findings_and_sorting(self):
        repo = self.repo
        fx.write_skill(
            repo, "demo", version=1, effects="none", allowed_tools=("read",),
            forbidden=("A", "B"), stop_conditions=("S1", "S2"),
            approval=("appr",), triggers=("t1",), not_for=("n1",),
            body="# Скилл\n\nСтарое.\n",
        )
        base = repo.commit("base")
        fx.write_skill(
            repo, "demo", version=1, effects="local",
            allowed_tools=("read", "python", "helm-render"), forbidden=("A",),
            stop_conditions=("S3",), approval=None, triggers=("t2",),
            not_for=("n2",), description="Новое описание", body="# Скилл\n\nНовое.\n",
        )
        fx.write_skill(repo, "alpha", version=1)
        fx.write_skill(repo, "zeta", version=2)
        head = repo.commit("many")
        proc, payload = self.diff_json(repo, base, head, code=1)
        self.assertEqual([s["name"] for s in payload["skills"]], ["alpha", "demo", "zeta"])
        demo = by_name(payload)["demo"]
        self.assertEqual(demo["changed_fields"], [
            "allowed_tools", "approval", "description", "effects", "forbidden",
            "not_for", "stop_conditions", "triggers",
        ])
        self.assertTrue(demo["body_changed"])
        self.assertEqual(findings(demo), [
            ("ERROR", "APPROVAL_REMOVED", "approval", None, 1),
            ("ERROR", "EFFECTS_CHANGED", "effects", None, 1),
            ("ERROR", "FORBIDDEN_REMOVED", "forbidden", None, 1),
            ("REVIEW", "SELECTION_CHANGED", "not_for", None, 1),
            ("REVIEW", "SELECTION_CHANGED", "triggers", None, 1),
            ("ERROR", "STOP_CONDITION_REMOVED", "stop_conditions", None, 2),
            ("ERROR", "TOOL_ADDED", "allowed_tools", None, 2),
            ("ERROR", "VERSION_NOT_BUMPED", "version", None, 1),
        ])
        self.assertEqual(payload["summary"], {
            "added": 2, "removed": 0, "modified": 1, "invalid": 0,
            "errors": 7, "reviews": 4,
        })
        again = self.diff_json(repo, base, head, code=1)[0]
        self.assertEqual(proc.stdout, again.stdout)
        text = run_diff(repo.root, ["--base", base, "--head", head])
        text2 = run_diff(repo.root, ["--base", base, "--head", head])
        self.assertEqual(text.stdout, text2.stdout)

    def test_d07_corrupt_contracts(self):
        repo = self.fresh_repo()
        fx.write_skill(repo, "other", version=1, description="Старое")
        repo.write("skills/broken/SKILL.md", b"---\nname: broken\nversion: 1\n---\n# B\n\xff\xfe")
        base = repo.commit("base corrupt")
        fx.write_skill(repo, "broken", version=1)
        fx.write_skill(repo, "other", version=1, description="Новое")
        head = repo.commit("head")
        proc, payload = self.diff_json(repo, base, head, code=1)
        broken = by_name(payload)["broken"]
        self.assertEqual(broken["status"], "invalid")
        self.assertIsNone(broken["base_version"])
        self.assertEqual(broken["head_version"], 1)
        self.assertEqual(findings(broken), [
            ("ERROR", "INVALID_CONTRACT", None, "base", 1),
        ])
        other = by_name(payload)["other"]
        self.assertEqual(other["status"], "modified")
        self.assertEqual(findings(other), [
            ("ERROR", "VERSION_NOT_BUMPED", "version", None, 1),
        ])
        self.assertEqual(payload["summary"], {
            "added": 0, "removed": 0, "modified": 1, "invalid": 1,
            "errors": 2, "reviews": 0,
        })

        repo = self.fresh_repo()
        fx.write_skill(repo, "broken", version=1)
        base = repo.commit("base")
        repo.write("skills/broken/SKILL.md", b"---\nname: broken\nversion: 1\n---\n# B\n\xff")
        head = repo.commit("head corrupt")
        proc, payload = self.diff_json(repo, base, head, code=1)
        broken = by_name(payload)["broken"]
        self.assertEqual(broken["base_version"], 1)
        self.assertIsNone(broken["head_version"])
        self.assertEqual(findings(broken), [
            ("ERROR", "INVALID_CONTRACT", None, "head", 1),
        ])

        bad_texts = [
            lambda text: text.replace("version: 1\n", "version: 1\nversion: 1\n", 1),
            lambda text: text.replace("version: 1", 'version: "1"', 1),
            lambda text: text.replace('allowed_tools:\n  - "read"', "allowed_tools: read", 1),
            lambda text: text.replace("name: demo", "name: other", 1),
        ]
        for index, mutate in enumerate(bad_texts):
            with self.subTest(index=index):
                repo = self.fresh_repo()
                original = fx.make_skill("demo", version=1)
                fx.write_skill(repo, "demo", original)
                base = repo.commit("base")
                fx.write_skill(repo, "demo", mutate(original))
                head = repo.commit("bad")
                proc, payload = self.diff_json(repo, base, head, code=1)
                skill = by_name(payload)["demo"]
                self.assertEqual(skill["status"], "invalid")
                self.assertEqual(findings(skill), [
                    ("ERROR", "INVALID_CONTRACT", None, "head", 1),
                ])

        repo = self.fresh_repo()
        fx.write_skill(repo, "demo", version=1)
        base = repo.commit("base")
        repo.remove("skills/demo/SKILL.md")
        repo.write("skills/demo/assets/keep.txt", "остался ресурс")
        head = repo.commit("missing skill md")
        proc, payload = self.diff_json(repo, base, head, code=1)
        skill = by_name(payload)["demo"]
        self.assertEqual(skill["status"], "invalid")
        self.assertEqual(findings(skill), [
            ("ERROR", "INVALID_CONTRACT", None, "head", 1),
        ])
        self.assertNotIn("SKILL_REMOVED", proc.stdout)

        repo = self.fresh_repo()
        repo.write("skills/demo/SKILL.md", b"---\nname: demo\nversion: 1\n---\n# B\n\xff")
        base = repo.commit("base bad")
        fx.write_skill(repo, "demo", version=1)
        repo.write("skills/demo/SKILL.md", "---\nname: demo\nversion: 1\nversion: 1\n---\n# B\n")
        head = repo.commit("head bad")
        proc, payload = self.diff_json(repo, base, head, code=1)
        self.assertEqual(findings(by_name(payload)["demo"]), [
            ("ERROR", "INVALID_CONTRACT", None, "base", 1),
            ("ERROR", "INVALID_CONTRACT", None, "head", 1),
        ])
        self.assertEqual(payload["summary"]["errors"], 2)

    def test_d08_git_and_revision_errors(self):
        repo = self.repo
        fx.write_skill(repo, "demo", version=1)
        repo.commit("base")
        for args in (
            ["--base", "no-such-revision", "--json"],
            ["--base", "HEAD", "--head", "no-such-revision", "--json"],
            ["--base", "-x", "--json"],
        ):
            with self.subTest(args=args):
                proc = run_diff(repo.root, args)
                self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
                self.assertEqual(proc.stdout, "")
                self.assertIn("ERROR:", proc.stderr)
                self.assertNotIn(str(self.tmp_path), proc.stderr)
                self.assertNotIn("fatal", proc.stderr.lower())

        repo2 = self.fresh_repo()
        repo2.write("README.md", "нет скиллов")
        commit = repo2.commit("no skills")
        proc = run_diff(repo2.root, ["--base", commit, "--head", commit, "--json"])
        self.assertEqual(proc.returncode, 2)
        self.assertEqual(proc.stdout, "")
        self.assertIn("ERROR:", proc.stderr)

        repo3 = self.fresh_repo()
        repo3.write("README.md", "нет скиллов")
        base = repo3.commit("base")
        fx.write_skill(repo3, "demo", version=1)
        head = repo3.commit("added dir")
        proc, payload = self.diff_json(repo3, base, head, code=0)
        self.assertEqual(by_name(payload)["demo"]["status"], "added")
        self.assertIsNone(by_name(payload)["demo"]["base_version"])
        proc = run_diff(repo3.root, ["--base", head, "--head", base, "--json"])
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        payload = json.loads(proc.stdout)
        self.assertEqual(by_name(payload)["demo"]["status"], "removed")

    def test_d09_paths_revisions_worktree_and_root_priority(self):
        repo = self.fresh_repo("repo with spaces")
        custom = "my skills/custom dir"
        repo.write(f"{custom}/demo/SKILL.md", fx.make_skill("demo", version=1))
        base = repo.commit("base")
        repo.write(f"{custom}/demo/SKILL.md", fx.make_skill("demo", version=2,
                                                             description="Новое"))
        head = repo.commit("head")
        proc, payload = self.diff_json(repo, base, head, "--skills-dir", custom, code=0)
        self.assertEqual(by_name(payload)["demo"]["status"], "modified")
        self.assertEqual(by_name(payload)["demo"]["changed_fields"],
                         ["description", "version"])

        repo = self.fresh_repo("revisions repo")
        fx.write_skill(repo, "demo", version=1)
        base = repo.commit("base")
        fx.write_skill(repo, "demo", version=2, description="Новое")
        head = repo.commit("head")
        repo.tag("v2")
        branch = repo.branch()
        for base_rev, head_rev in (
            (base, head),
            (base, "v2"),
            (base, branch),
            ("HEAD~1", "HEAD"),
        ):
            with self.subTest(base=base_rev, head=head_rev):
                proc, payload = self.diff_json(repo, base_rev, head_rev, code=0)
                self.assertEqual(by_name(payload)["demo"]["status"], "modified")

        linked = self.tmp_path / "linked worktree"
        fx.run_git(repo.root, "worktree", "add", "-q", str(linked), head)
        self.assertTrue((linked / ".git").is_file())
        proc, payload = self.diff_json_in_root(linked, base, head, code=0)
        self.assertEqual(by_name(payload)["demo"]["status"], "modified")

        env = os.environ.copy()
        env["SKILL_HARNESS_ROOT"] = str(repo.root)
        proc = run_diff(None, ["--base", base, "--head", head, "--json"],
                        cwd=self.tmp_path, env=env)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(by_name(json.loads(proc.stdout))["demo"]["status"], "modified")

        env["SKILL_HARNESS_ROOT"] = str(self.tmp_path / "empty-root")
        proc = run_diff(repo.root, ["--base", base, "--head", head, "--json"], env=env)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)

    def diff_json_in_root(self, root, base, head, code=None):
        proc = run_diff(root, ["--base", base, "--head", head, "--json"])
        if code is not None:
            self.assertEqual(proc.returncode, code, proc.stdout + proc.stderr)
        return proc, json.loads(proc.stdout)

    def test_d10_dirty_tree_and_no_script_execution(self):
        repo = self.repo
        script = (
            "import pathlib\n"
            "print('SCRIPT_MARKER_OUT')\n"
            "pathlib.Path('EXECUTED_MARKER').write_text('x')\n"
        )
        fx.write_skill(repo, "demo", version=1, checks=("scripts/check.py",))
        repo.write("skills/demo/scripts/check.py", script)
        base = repo.commit("base")
        fx.write_skill(repo, "demo", version=2, description="Новое",
                       checks=("scripts/check.py",))
        repo.write("skills/demo/scripts/check.py", script)
        head = repo.commit("head")
        clean_json = run_diff(repo.root, ["--base", base, "--head", head, "--json"])
        clean_text = run_diff(repo.root, ["--base", base, "--head", head])
        self.assertEqual(clean_json.returncode, 0, clean_json.stdout + clean_json.stderr)
        self.assertEqual(clean_text.returncode, 0)

        repo.write("README.md", "staged\n")
        fx.run_git(repo.root, "add", "README.md")
        repo.write("skills/demo/SKILL.md",
                   fx.make_skill("demo", version=99, description="Грязное дерево WORKTREE_MARKER"))
        repo.write("skills/demo/untracked.txt", "UNTRACKED_MARKER")
        status_before = repo.status()
        staged_before = repo.staged()
        unstaged_before = repo.unstaged()
        file_before = (repo.root / "skills/demo/SKILL.md").read_bytes()

        dirty_json = run_diff(repo.root, ["--base", base, "--head", head, "--json"])
        dirty_text = run_diff(repo.root, ["--base", base, "--head", head])
        self.assertEqual(dirty_json.stdout, clean_json.stdout)
        self.assertEqual(dirty_text.stdout, clean_text.stdout)
        self.assertEqual(dirty_json.returncode, 0)
        for proc in (dirty_json, dirty_text):
            self.assertNotIn("WORKTREE_MARKER", proc.stdout + proc.stderr)
            self.assertNotIn("UNTRACKED_MARKER", proc.stdout + proc.stderr)
            self.assertNotIn("SCRIPT_MARKER_OUT", proc.stdout + proc.stderr)
        self.assertEqual(repo.status(), status_before)
        self.assertEqual(repo.staged(), staged_before)
        self.assertEqual(repo.unstaged(), unstaged_before)
        self.assertEqual((repo.root / "skills/demo/SKILL.md").read_bytes(), file_before)
        self.assertFalse((repo.root / "EXECUTED_MARKER").exists())
        self.assertFalse((repo.root / "skills/demo/EXECUTED_MARKER").exists())

    def test_d11_unsupported_entries_binary_mode_and_leaks(self):
        repo = self.fresh_repo()
        fx.write_skill(repo, "demo", version=1)
        base = repo.commit("base")
        repo.symlink("skills/demo/assets/broken", "does-not-exist-target")
        head = repo.commit("broken symlink")
        proc, payload = self.diff_json(repo, base, head, code=1)
        skill = by_name(payload)["demo"]
        self.assertEqual(skill["status"], "invalid")
        self.assertEqual(skill["base_version"], 1)
        self.assertIsNone(skill["head_version"])
        self.assertEqual(findings(skill), [
            ("ERROR", "UNSUPPORTED_ENTRY", None, "head", 1),
        ])
        self.assertNotIn("does-not-exist-target", proc.stdout + proc.stderr)

        repo = self.fresh_repo()
        fx.write_skill(repo, "demo", version=1)
        base = repo.commit("base")
        repo.remove("skills/demo/SKILL.md")
        repo.write("skills/demo/assets/keep.txt", "x")
        repo.symlink("skills/demo/SKILL.md", "missing-skill-md")
        head = repo.commit("symlink skill md")
        proc, payload = self.diff_json(repo, base, head, code=1)
        self.assertEqual(findings(by_name(payload)["demo"]), [
            ("ERROR", "UNSUPPORTED_ENTRY", None, "head", 1),
        ])

        repo = self.fresh_repo()
        fx.write_skill(repo, "demo", version=1)
        base = repo.commit("base")
        repo.symlink("skills/linked", "demo")
        head = repo.commit("symlink skill")
        proc, payload = self.diff_json(repo, base, head, code=1)
        linked = by_name(payload)["linked"]
        self.assertEqual(linked["status"], "invalid")
        self.assertEqual(findings(linked), [
            ("ERROR", "UNSUPPORTED_ENTRY", None, "head", 1),
        ])

        repo = self.fresh_repo()
        fx.write_skill(repo, "demo", version=1)
        base = repo.commit("base")
        repo.stage_gitlink("skills/demo/vendor", base)
        head = repo.commit_staged("gitlink")
        proc, payload = self.diff_json(repo, base, head, code=1)
        self.assertEqual(findings(by_name(payload)["demo"]), [
            ("ERROR", "UNSUPPORTED_ENTRY", None, "head", 1),
        ])

        repo = self.fresh_repo()
        fx.write_skill(repo, "demo", version=1)
        base = repo.commit("base")
        repo.remove("skills")
        repo.write("real/demo/SKILL.md", fx.make_skill("demo", version=1))
        repo.symlink("skills", "real")
        head = repo.commit("skills symlink")
        proc, payload = self.diff_json(repo, base, head, code=1)
        self.assertEqual([s["name"] for s in payload["skills"]], ["skills"])
        self.assertEqual(payload["skills"][0]["status"], "invalid")
        self.assertEqual(findings(payload["skills"][0]), [
            ("ERROR", "UNSUPPORTED_ENTRY", None, "head", 1),
        ])
        self.assertEqual(payload["summary"]["errors"], 1)
        self.assertNotIn("SKILL_REMOVED", proc.stdout)

        repo = self.fresh_repo()
        fx.write_skill(repo, "demo", version=1)
        repo.write("skills/demo/assets/data.bin", b"\x00\xff\xfeBIN_MARKER_ONE")
        base = repo.commit("base")
        repo.write("skills/demo/assets/data.bin", b"\x00\xff\xfeBIN_MARKER_TWO")
        fx.write_skill(repo, "demo", version=2)
        head = repo.commit("binary bump")
        proc, payload = self.diff_json(repo, base, head, code=0)
        skill = by_name(payload)["demo"]
        self.assertEqual(skill["changed_files"], ["assets/data.bin"])
        self.assertEqual(findings(skill), [])
        self.assertNotIn("BIN_MARKER", proc.stdout + proc.stderr)
        repo.write("skills/demo/assets/data.bin", b"\x00\xff\xfeBIN_MARKER_THREE")
        head2 = repo.commit("binary no bump")
        proc, payload = self.diff_json(repo, head, head2, code=1)
        self.assertEqual(findings(by_name(payload)["demo"]), [
            ("ERROR", "VERSION_NOT_BUMPED", "version", None, 1),
        ])

        repo = self.fresh_repo()
        fx.write_skill(repo, "demo", version=1)
        base = repo.commit("base")
        path = repo.root / "skills/demo/SKILL.md"
        path.chmod(0o755)
        head = repo.commit("mode no bump")
        proc, payload = self.diff_json(repo, base, head, code=1)
        skill = by_name(payload)["demo"]
        self.assertEqual(skill["changed_fields"], [])
        self.assertFalse(skill["body_changed"])
        self.assertEqual(skill["mode_changed"], True)
        self.assertEqual(findings(skill), [
            ("ERROR", "VERSION_NOT_BUMPED", "version", None, 1),
        ])
        fx.write_skill(repo, "demo", version=2)
        path.chmod(0o755)
        head2 = repo.commit("mode bump")
        proc, payload = self.diff_json(repo, base, head2, code=0)
        skill = by_name(payload)["demo"]
        self.assertEqual(skill["mode_changed"], True)
        self.assertEqual(findings(skill), [])

        repo = self.fresh_repo()
        fx.write_skill(repo, "demo", version=1, forbidden=("LEAK_MARKER_OLD", "stay"))
        base = repo.commit("base")
        fx.write_skill(repo, "demo", version=2, forbidden=("stay",))
        head = repo.commit("leak check")
        for extra in (["--json"], []):
            proc = run_diff(repo.root, ["--base", base, "--head", head, *extra])
            self.assertEqual(proc.returncode, 1)
            self.assertNotIn("LEAK_MARKER", proc.stdout + proc.stderr)
            self.assertNotIn("LEAK_MARKER", proc.stderr)

    def test_d12_scale_hundred_skills(self):
        root = self.tmp_path / "scale-project"
        project = scale_fixture.build_project(root, 100, include_tools=False)
        repo = fx.GitRepo(root)
        base = repo.commit("scale base")
        for index, action in ((1, "accepted"), (50, "no_bump"), (100, "selection")):
            name = project.skill_names()[index - 1]
            path = root / "skills" / name / "SKILL.md"
            text = path.read_text(encoding="utf-8")
            if action == "accepted":
                text = text.replace("version: 1", "version: 2", 1)
                text = text.replace('description: "', 'description: "Обновлено. ', 1)
            elif action == "no_bump":
                text = text.replace('description: "', 'description: "Изменено. ', 1)
            else:
                lines = text.splitlines(True)
                start = lines.index("triggers:\n")
                lines[start + 1] = '  - "изменённый триггер 100"\n'
                text = "".join(lines).replace("version: 1", "version: 2", 1)
            path.write_text(text, encoding="utf-8")
        head = repo.commit("scale head")
        proc, payload = self.diff_json(repo, base, head, code=1)
        expected_names = [
            "synthetic-skill-001", "synthetic-skill-050", "synthetic-skill-100",
        ]
        self.assertEqual([s["name"] for s in payload["skills"]], expected_names)
        self.assertEqual(payload["summary"], {
            "added": 0, "removed": 0, "modified": 3, "invalid": 0,
            "errors": 1, "reviews": 1,
        })
        skills = by_name(payload)
        self.assertEqual(skills["synthetic-skill-001"]["findings"], [])
        self.assertEqual(skills["synthetic-skill-001"]["changed_fields"],
                         ["description", "version"])
        self.assertEqual(findings(skills["synthetic-skill-050"]), [
            ("ERROR", "VERSION_NOT_BUMPED", "version", None, 1),
        ])
        self.assertEqual(findings(skills["synthetic-skill-100"]), [
            ("REVIEW", "SELECTION_CHANGED", "triggers", None, 1),
        ])
        self.assertEqual(skills["synthetic-skill-100"]["changed_fields"],
                         ["triggers", "version"])
        self.assertEqual(len(skills), 3)

    def test_f1_explicit_root_ignores_git_repository_env(self):
        repo_a = self.fresh_repo("A with space")
        fx.write_skill(repo_a, "demo", version=1, forbidden=("A", "B"))
        base_a = repo_a.commit("base A")
        fx.write_skill(repo_a, "demo", version=1, forbidden=("A",))
        head_a = repo_a.commit("head A")

        repo_b = self.fresh_repo("B")
        repo_b.write("README.md", "B\n")
        repo_b.commit("base B")
        repo_b.commit("head B", allow_empty=True)
        git_dir = repo_b.root / ".git"

        clean_json = run_diff(repo_a.root, ["--base", base_a, "--head", head_a, "--json"])
        clean_text = run_diff(repo_a.root, ["--base", base_a, "--head", head_a])
        self.assertEqual(clean_json.returncode, 1, clean_json.stdout + clean_json.stderr)
        clean_payload = json.loads(clean_json.stdout)
        self.assertEqual([s["name"] for s in clean_payload["skills"]], ["demo"])
        self.assertEqual(findings(clean_payload["skills"][0]), [
            ("ERROR", "FORBIDDEN_REMOVED", "forbidden", None, 1),
            ("ERROR", "VERSION_NOT_BUMPED", "version", None, 1),
        ])

        variants = [
            {"GIT_DIR": str(git_dir)},
            {"GIT_DIR": str(git_dir), "GIT_WORK_TREE": str(repo_b.root)},
            {
                "GIT_COMMON_DIR": str(git_dir),
                "GIT_INDEX_FILE": str(git_dir / "index"),
                "GIT_OBJECT_DIRECTORY": str(git_dir / "objects"),
                "GIT_ALTERNATE_OBJECT_DIRECTORIES": str(git_dir / "objects"),
            },
        ]
        for extra_env in variants:
            with self.subTest(env=sorted(extra_env)):
                env = os.environ.copy()
                env.update(extra_env)
                proc_json = run_diff(
                    repo_a.root, ["--base", "HEAD~1", "--head", "HEAD", "--json"], env=env
                )
                self.assertEqual(proc_json.returncode, 1, proc_json.stdout + proc_json.stderr)
                self.assertEqual(json.loads(proc_json.stdout), clean_payload)
                self.assertEqual(proc_json.stdout, clean_json.stdout)
                proc_text = run_diff(repo_a.root, ["--base", "HEAD~1", "--head", "HEAD"], env=env)
                self.assertEqual(proc_text.returncode, 1, proc_text.stdout + proc_text.stderr)
                self.assertEqual(proc_text.stdout, clean_text.stdout)

        outside = self.tmp_path / "outside"
        outside.mkdir()
        env = os.environ.copy()
        env["GIT_DIR"] = str(git_dir)
        env["GIT_WORK_TREE"] = str(repo_b.root)
        proc = run_diff(outside, ["--base", "HEAD", "--head", "HEAD", "--json"], env=env)
        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
        self.assertEqual(proc.stdout, "")
        self.assertIn("ERROR:", proc.stderr)

    def test_f2_replace_refs_are_ignored(self):
        repo = self.repo
        fx.write_skill(repo, "demo", version=1, forbidden=("A", "B"))
        base = repo.commit("base")
        fx.write_skill(repo, "demo", version=1, forbidden=("A",))
        head = repo.commit("head")
        control_json = run_diff(repo.root, ["--base", base, "--head", head, "--json"])
        control_text = run_diff(repo.root, ["--base", base, "--head", head])
        self.assertEqual(control_json.returncode, 1, control_json.stdout + control_json.stderr)
        self.assertEqual(control_text.returncode, 1, control_text.stdout + control_text.stderr)

        fx.run_git(repo.root, "replace", head, base)
        replace_before = fx.run_git(repo.root, "for-each-ref", "refs/replace").stdout
        list_before = fx.run_git(repo.root, "replace", "-l").stdout
        self.assertTrue(replace_before)
        for extra_env in ({}, {"GIT_NO_REPLACE_OBJECTS": "0"}):
            with self.subTest(env=extra_env):
                env = os.environ.copy()
                env.update(extra_env)
                proc_json = run_diff(
                    repo.root, ["--base", base, "--head", head, "--json"], env=env
                )
                self.assertEqual(proc_json.returncode, control_json.returncode,
                                 proc_json.stdout + proc_json.stderr)
                self.assertEqual(json.loads(proc_json.stdout), json.loads(control_json.stdout))
                self.assertEqual(proc_json.stdout, control_json.stdout)
                proc_text = run_diff(repo.root, ["--base", base, "--head", head], env=env)
                self.assertEqual(proc_text.returncode, control_text.returncode)
                self.assertEqual(proc_text.stdout, control_text.stdout)
        self.assertEqual(fx.run_git(repo.root, "for-each-ref", "refs/replace").stdout,
                         replace_before)
        self.assertEqual(fx.run_git(repo.root, "replace", "-l").stdout, list_before)

    def test_f3_invalid_utf8_paths(self):
        if os.name != "posix":
            self.skipTest("Файловая система без байтовых имён: сценарий F3 пропущен")
        repo = self.fresh_repo()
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
        head = repo.commit("change first")
        proc, payload = self.diff_json(repo, base, head, code=1)
        skill = by_name(payload)["demo"]
        expected_first = "assets/a-" + "\\xfe"
        expected_second = "assets/a-" + "\\xff"
        self.assertEqual(skill["changed_files"], [expected_first])
        self.assertEqual(findings(skill), [
            ("ERROR", "VERSION_NOT_BUMPED", "version", None, 1),
        ])
        self.assertNotIn("\ufffd", proc.stdout)
        text = run_diff(repo.root, ["--base", base, "--head", head])
        self.assertEqual(text.returncode, 1)
        self.assertIn(expected_first, text.stdout)
        self.assertNotIn(expected_second, text.stdout)
        self.assertNotIn("\ufffd", text.stdout)

        repo.write_raw(second, b"changed too")
        head_both = repo.commit("change both")
        proc, payload = self.diff_json(repo, base, head_both, code=1)
        self.assertEqual(by_name(payload)["demo"]["changed_files"],
                         [expected_first, expected_second])

        repo_rename = self.fresh_repo()
        fx.write_skill(repo_rename, "demo", version=1)
        old = b"skills/demo/assets/old-\xfe"
        new = b"skills/demo/assets/new-\xff"
        repo_rename.write_raw(old, b"content")
        base_rename = repo_rename.commit("base")
        repo_rename.remove_raw(old)
        repo_rename.write_raw(new, b"content")
        head_rename = repo_rename.commit("rename")
        proc, payload = self.diff_json(repo_rename, base_rename, head_rename, code=1)
        self.assertEqual(by_name(payload)["demo"]["changed_files"], [
            "assets/new-" + "\\xff",
            "assets/old-" + "\\xfe",
        ])

        repo_cyr = self.fresh_repo()
        fx.write_skill(repo_cyr, "demo", version=1)
        cyr = "assets/файл-1.txt"
        repo_cyr.write(f"skills/demo/{cyr}", b"old")
        base_cyr = repo_cyr.commit("base")
        repo_cyr.write(f"skills/demo/{cyr}", b"new")
        fx.write_skill(repo_cyr, "demo", version=2)
        head_cyr = repo_cyr.commit("cyrillic")
        proc, payload = self.diff_json(repo_cyr, base_cyr, head_cyr, code=0)
        self.assertEqual(by_name(payload)["demo"]["changed_files"], [cyr])
        text = run_diff(repo_cyr.root, ["--base", base_cyr, "--head", head_cyr])
        self.assertEqual(text.returncode, 0)
        self.assertIn(cyr, text.stdout)

        repo_mix = self.fresh_repo()
        fx.write_skill(repo_mix, "demo", version=1)
        raw_invalid = b"skills/demo/assets/x-\xfe"
        raw_literal = "skills/demo/assets/x-\\xfe"
        raw_fffd = "skills/demo/assets/x-\ufffd"
        repo_mix.write_raw(raw_invalid, b"a")
        repo_mix.write(raw_literal, b"b")
        repo_mix.write(raw_fffd, b"c")
        base_mix = repo_mix.commit("base")
        repo_mix.write_raw(raw_invalid, b"a2")
        repo_mix.write(raw_literal, b"b2")
        repo_mix.write(raw_fffd, b"c2")
        fx.write_skill(repo_mix, "demo", version=2)
        head_mix = repo_mix.commit("mixed")
        proc, payload = self.diff_json(repo_mix, base_mix, head_mix, code=0)
        changed = by_name(payload)["demo"]["changed_files"]
        literal_expected = "assets/x-" + "\\\\" + "xfe"
        fffd_expected = "assets/x-\ufffd"
        invalid_expected = "assets/x-" + "\\xfe"
        self.assertEqual(changed, [literal_expected, fffd_expected, invalid_expected])
        self.assertEqual(len(set(changed)), 3)
        self.assertNotIn("\ufffd", proc.stdout.replace(fffd_expected, ""))

    def test_f4_yaml_types_tags_and_merge(self):
        invalid_cases = [
            ("octal-0o2",
             lambda text: text.replace("version: 1", "version: 0o2", 1)),
            ("sexagesimal-description",
             lambda text: text.replace("version: 1", "version: 2", 1).replace(
                 'description: "Проверка demo"', "description: 12:30", 1)),
            ("binary-name",
             lambda text: text.replace("version: 1", "version: 2", 1).replace(
                 "name: demo", "name: !!binary ZGVtbw==", 1)),
            ("null-key",
             lambda text: text.replace("version: 1", "version: 2", 1).replace(
                 "effects: none", "effects: none\nnull: 1", 1)),
            ("merge-version",
             lambda text: text.replace(
                 "version: 1", "version: 1\n<<: {version: 2}", 1)),
            ("str-tag-on-sequence",
             lambda text: text.replace(
                 'allowed_tools:\n  - "read"', "allowed_tools: !!str [read]", 1)),
            ("unknown-tag-on-sequence",
             lambda text: text.replace(
                 'allowed_tools:\n  - "read"', "allowed_tools: !typo [read]", 1)),
            ("bool-constructor-error",
             lambda text: text.replace(
                 'description: "Проверка demo"', "description: !!bool what", 1)),
            ("int-constructor-error",
             lambda text: text.replace(
                 "version: 1", 'version: !!int ""', 1)),
        ]
        valid_text = fx.make_skill("demo", version=1)
        for name, mutate in invalid_cases:
            bad_text = mutate(valid_text)
            self.assertNotEqual(bad_text, valid_text, name)
            for direction in ("head-invalid", "base-invalid"):
                with self.subTest(case=name, direction=direction):
                    repo = self.fresh_repo()
                    if direction == "head-invalid":
                        fx.write_skill(repo, "demo", valid_text)
                        fx.write_skill(repo, "other", version=1)
                        base = repo.commit("base")
                        fx.write_skill(repo, "demo", bad_text)
                        fx.write_skill(repo, "other", version=2, description="Новое")
                        head = repo.commit("head")
                        side, base_version, head_version = "head", 1, None
                    else:
                        fx.write_skill(repo, "demo", bad_text)
                        fx.write_skill(repo, "other", version=1)
                        base = repo.commit("base")
                        fx.write_skill(repo, "demo", valid_text)
                        fx.write_skill(repo, "other", version=2, description="Новое")
                        head = repo.commit("head")
                        side, base_version, head_version = "base", None, 1
                    proc, payload = self.diff_json(repo, base, head, code=1)
                    self.assertEqual([s["name"] for s in payload["skills"]],
                                     ["demo", "other"])
                    demo = by_name(payload)["demo"]
                    self.assertEqual(demo["status"], "invalid")
                    self.assertEqual(demo["base_version"], base_version)
                    self.assertEqual(demo["head_version"], head_version)
                    self.assertEqual(findings(demo), [
                        ("ERROR", "INVALID_CONTRACT", None, side, 1),
                    ])
                    other = by_name(payload)["other"]
                    self.assertEqual(other["status"], "modified")
                    self.assertEqual(other["changed_fields"], ["description", "version"])
                    self.assertEqual(findings(other), [])
                    self.assertEqual(payload["summary"], {
                        "added": 0, "removed": 0, "modified": 1, "invalid": 1,
                        "errors": 1, "reviews": 0,
                    })

        positive_cases = [
            ("quoted-12:30", lambda text: text.replace(
                "version: 1", "version: 2", 1).replace(
                'description: "Проверка demo"', 'description: "12:30"', 1)),
            ("tag-str-12:30", lambda text: text.replace(
                "version: 1", "version: 2", 1).replace(
                'description: "Проверка demo"', "description: !!str 12:30", 1)),
            ("normal-bump", lambda text: text.replace(
                "version: 1", "version: 2", 1).replace(
                'description: "Проверка demo"', 'description: "Другое"', 1)),
            ("tag-str-name", lambda text: text.replace(
                "version: 1", "version: 2", 1).replace(
                "name: demo", "name: !!str demo", 1).replace(
                'description: "Проверка demo"', 'description: "Другое"', 1)),
            ("tag-seq-list", lambda text: text.replace(
                "version: 1", "version: 2", 1).replace(
                'allowed_tools:\n  - "read"', "allowed_tools: !!seq [read]", 1).replace(
                'description: "Проверка demo"', 'description: "Другое"', 1)),
        ]
        for name, mutate in positive_cases:
            with self.subTest(case=name):
                repo = self.fresh_repo()
                fx.write_skill(repo, "demo", version=1)
                base = repo.commit("base")
                fx.write_skill(repo, "demo", mutate(valid_text))
                head = repo.commit("head")
                proc, payload = self.diff_json(repo, base, head, code=0)
                demo = by_name(payload)["demo"]
                self.assertEqual(demo["status"], "modified")
                self.assertEqual(demo["base_version"], 1)
                self.assertEqual(demo["head_version"], 2)
                self.assertEqual(demo["changed_fields"], ["description", "version"])
                self.assertEqual(findings(demo), [])

    def assert_no_raw_controls(self, output):
        data = output.encode("utf-8")
        for sequence in (b"\xc2\x85", b"\xc2\x9b", b"\x1b", b"\x7f", b"\t"):
            self.assertNotIn(sequence, data)

    def test_f5a_control_characters_in_names_paths_and_skill_dir(self):
        if os.name != "posix":
            self.skipTest("Файловая система без управляющих имён: сценарий F5a пропущен")
        marker = "CONTENT_MARKER_F5A_123"
        repo = self.fresh_repo()
        fx.write_skill(repo, "demo", version=1, description=f"Секрет {marker}",
                       body=f"# {marker}\n\nТекст.\n")
        names = [
            "assets/файл-1.txt",
            "assets/c1-\u0085-name.txt",
            "assets/c1-\u009b-name.txt",
            "assets/tab-\t-name.txt",
            "assets/nl-\n-name.txt",
            "assets/esc-\x1b-name.txt",
            "assets/del-\x7f-name.txt",
            "assets/back-\\-name.txt",
        ]
        try:
            for index, rel in enumerate(names):
                repo.write(f"skills/demo/{rel}", f"{marker}-{index}".encode("utf-8"))
        except OSError as exc:
            self.skipTest(f"Файловая система не поддерживает управляющие имена: {exc}")
        base = repo.commit("base")
        for index, rel in enumerate(names):
            repo.write(f"skills/demo/{rel}", f"{marker}-new-{index}".encode("utf-8"))
        fx.write_skill(repo, "demo", version=2, description=f"Секрет {marker}",
                       body=f"# {marker}\n\nТекст.\n")
        head = repo.commit("head")

        proc_json = run_diff(repo.root, ["--base", base, "--head", head, "--json"])
        self.assertEqual(proc_json.returncode, 0, proc_json.stdout + proc_json.stderr)
        self.assert_no_raw_controls(proc_json.stdout)
        self.assertNotIn(marker, proc_json.stdout + proc_json.stderr)
        payload = json.loads(proc_json.stdout)
        changed = by_name(payload)["demo"]["changed_files"]
        expected = [
            "assets/back-\\\\-name.txt",
            "assets/c1-\u0085-name.txt",
            "assets/c1-\u009b-name.txt",
            "assets/del-\x7f-name.txt",
            "assets/esc-\x1b-name.txt",
            "assets/nl-\n-name.txt",
            "assets/tab-\t-name.txt",
            "assets/файл-1.txt",
        ]
        self.assertEqual(changed, expected)

        proc_text = run_diff(repo.root, ["--base", base, "--head", head])
        self.assertEqual(proc_text.returncode, 0, proc_text.stdout + proc_text.stderr)
        self.assert_no_raw_controls(proc_text.stdout)
        self.assertNotIn(marker, proc_text.stdout + proc_text.stderr)
        self.assertEqual(len(proc_text.stdout.splitlines()), 3)
        for token in ("\\u0085", "\\u009b", "\\u0009", "\\u000a", "\\u001b", "\\u007f",
                      "файл-1.txt", "back-\\\\-name.txt"):
            self.assertIn(token, proc_text.stdout)

        repo_name = self.fresh_repo()
        fx.write_skill(repo_name, "keep", version=1)
        base_name = repo_name.commit("base")
        bad_name = "bad-\u0085-\u009b-name"
        repo_name.write(f"skills/{bad_name}/SKILL.md", fx.make_skill("demo", version=1))
        head_name = repo_name.commit("bad name")
        proc_json = run_diff(repo_name.root,
                             ["--base", base_name, "--head", head_name, "--json"])
        self.assertEqual(proc_json.returncode, 1, proc_json.stdout + proc_json.stderr)
        self.assert_no_raw_controls(proc_json.stdout)
        payload = json.loads(proc_json.stdout)
        self.assertEqual(by_name(payload)[bad_name]["status"], "invalid")
        self.assertEqual(findings(by_name(payload)[bad_name]), [
            ("ERROR", "INVALID_CONTRACT", None, "head", 1),
        ])
        proc_text = run_diff(repo_name.root, ["--base", base_name, "--head", head_name])
        self.assertEqual(proc_text.returncode, 1)
        self.assert_no_raw_controls(proc_text.stdout)
        self.assertIn("\\u0085", proc_text.stdout)
        self.assertIn("\\u009b", proc_text.stdout)

        repo_dir = self.fresh_repo()
        custom = "skills\u0085dir\u009b"
        repo_dir.write(f"{custom}/demo/SKILL.md", fx.make_skill("demo", version=1))
        base_dir = repo_dir.commit("base")
        repo_dir.write(f"{custom}/demo/SKILL.md",
                       fx.make_skill("demo", version=2, description="Новое"))
        head_dir = repo_dir.commit("head")
        proc_json = run_diff(repo_dir.root, [
            "--base", base_dir, "--head", head_dir, "--skills-dir", custom, "--json",
        ])
        self.assertEqual(proc_json.returncode, 0, proc_json.stdout + proc_json.stderr)
        self.assert_no_raw_controls(proc_json.stdout)
        proc_text = run_diff(repo_dir.root, [
            "--base", base_dir, "--head", head_dir, "--skills-dir", custom,
        ])
        self.assertEqual(proc_text.returncode, 0, proc_text.stdout + proc_text.stderr)
        self.assert_no_raw_controls(proc_text.stdout)
        self.assertIn("\\u0085", proc_text.stdout)
        self.assertIn("\\u009b", proc_text.stdout)

    def test_p3_invalid_byte_and_unicode_control_display_distinct(self):
        if os.name != "posix":
            self.skipTest("Файловая система без байтовых имён: сценарий P3 пропущен")
        repo = self.fresh_repo()
        fx.write_skill(repo, "demo", version=1)
        raw_invalid = b"skills/demo/assets/x-\x85"
        valid_rel = "assets/x-\u0085"
        try:
            repo.write_raw(raw_invalid, b"old")
        except OSError as exc:
            self.skipTest(f"Файловая система не поддерживает байтовые имена: {exc}")
        repo.write(f"skills/demo/{valid_rel}", b"old")
        base = repo.commit("base")
        repo.write_raw(raw_invalid, b"new")
        repo.write(f"skills/demo/{valid_rel}", b"new")
        fx.write_skill(repo, "demo", version=2)
        head = repo.commit("head")

        proc_json = run_diff(repo.root, ["--base", base, "--head", head, "--json"])
        self.assertEqual(proc_json.returncode, 0, proc_json.stdout + proc_json.stderr)
        self.assert_no_raw_controls(proc_json.stdout)
        payload = json.loads(proc_json.stdout)
        changed = by_name(payload)["demo"]["changed_files"]
        invalid_display = "assets/x-" + "\\x85"
        valid_display = "assets/x-\u0085"
        self.assertEqual(changed, [invalid_display, valid_display])
        self.assertNotEqual(changed[0], changed[1])

        proc_text = run_diff(repo.root, ["--base", base, "--head", head])
        self.assertEqual(proc_text.returncode, 0, proc_text.stdout + proc_text.stderr)
        self.assert_no_raw_controls(proc_text.stdout)
        self.assertIn(invalid_display, proc_text.stdout)
        self.assertIn("assets/x-\\u0085", proc_text.stdout)
        self.assertNotEqual(invalid_display, "assets/x-\\u0085")

    def test_p3_version_overflow(self):
        maximum = 9223372036854775807
        repo = self.fresh_repo()
        fx.write_skill(repo, "demo", version=maximum)
        base = repo.commit("base")
        fx.write_skill(repo, "demo", version=maximum, description="Новое")
        head = repo.commit("head")
        proc, payload = self.diff_json(repo, base, head, code=1)
        demo = by_name(payload)["demo"]
        self.assertEqual(demo["base_version"], maximum)
        self.assertEqual(demo["head_version"], maximum)
        self.assertEqual(demo["changed_fields"], ["description"])
        self.assertEqual(findings(demo), [
            ("ERROR", "VERSION_NOT_BUMPED", "version", None, 1),
        ])

        repo2 = self.fresh_repo()
        fx.write_skill(repo2, "demo", version=maximum - 1)
        base2 = repo2.commit("base")
        fx.write_skill(repo2, "demo", version=maximum, description="Новое")
        head2 = repo2.commit("head")
        proc, payload = self.diff_json(repo2, base2, head2, code=0)
        demo = by_name(payload)["demo"]
        self.assertEqual(demo["base_version"], maximum - 1)
        self.assertEqual(demo["head_version"], maximum)
        self.assertEqual(demo["changed_fields"], ["description", "version"])
        self.assertEqual(findings(demo), [])

    def test_v1_v2_v3_invalid_versions_diff_both_directions(self):
        expressions = [
            "307445734561825860:18",
            "153722867280912930:08",
            "9223372036854775808",
            '" 2 "',
            '!!str "2"',
            '!!int ""',
            '!!int "   "',
            '!!int "+++2"',
            '!!int "0o+2"',
            '!!int "0o 2"',
            '!!int "²"',
            '!!int "Ⅳ"',
            '"２"',
            '!!str "２"',
            "２",
            "0o2",
            '!!int "9223372036854775808"',
            '!!int "' + str(9223372036854775807 + 1).translate(
                FULLWIDTH_TRANSLATION) + '"',
            "true",
            "2.0",
            "0",
            "-1",
        ]
        valid_text = fx.make_skill("demo", version=1)
        for expression in expressions:
            bad_text = valid_text.replace("version: 1", f"version: {expression}", 1)
            self.assertNotEqual(bad_text, valid_text)
            for direction in ("head-invalid", "base-invalid"):
                with self.subTest(version=expression, direction=direction):
                    repo = self.fresh_repo()
                    if direction == "head-invalid":
                        fx.write_skill(repo, "demo", valid_text)
                        fx.write_skill(repo, "other", version=1)
                        base = repo.commit("base")
                        fx.write_skill(repo, "demo", bad_text)
                        fx.write_skill(repo, "other", version=2, description="Новое")
                        head = repo.commit("head")
                        side, base_version, head_version = "head", 1, None
                    else:
                        fx.write_skill(repo, "demo", bad_text)
                        fx.write_skill(repo, "other", version=1)
                        base = repo.commit("base")
                        fx.write_skill(repo, "demo", valid_text)
                        fx.write_skill(repo, "other", version=2, description="Новое")
                        head = repo.commit("head")
                        side, base_version, head_version = "base", None, 1
                    proc, payload = self.diff_json(repo, base, head, code=1)
                    self.assertEqual([s["name"] for s in payload["skills"]],
                                     ["demo", "other"])
                    demo = by_name(payload)["demo"]
                    self.assertEqual(demo["status"], "invalid")
                    self.assertEqual(demo["base_version"], base_version)
                    self.assertEqual(demo["head_version"], head_version)
                    self.assertEqual(demo["changed_fields"], [])
                    self.assertFalse(demo["body_changed"])
                    self.assertFalse(demo["mode_changed"])
                    self.assertEqual(demo["changed_files"], [])
                    self.assertEqual(findings(demo), [
                        ("ERROR", "INVALID_CONTRACT", None, side, 1),
                    ])
                    self.assertNotIn("VERSION_JUMP", proc.stdout)
                    other = by_name(payload)["other"]
                    self.assertEqual(other["status"], "modified")
                    self.assertEqual(other["changed_fields"], ["description", "version"])
                    self.assertEqual(findings(other), [])
                    self.assertEqual(payload["summary"], {
                        "added": 0, "removed": 0, "modified": 1, "invalid": 1,
                        "errors": 1, "reviews": 0,
                    })
                    text = run_diff(repo.root, ["--base", base, "--head", head])
                    self.assertEqual(text.returncode, 1)
                    self.assertIn("INVALID_CONTRACT", text.stdout)
                    self.assertNotIn("VERSION_JUMP", text.stdout)

    def test_v1_v2_v3_valid_versions_diff_boundaries(self):
        max_fullwidth = str(9223372036854775807).translate(FULLWIDTH_TRANSLATION)
        jump = [("ERROR", "VERSION_JUMP", "version", None, 1)]
        cases = [
            ("explicit-int-spaces", 1, '!!int " 2 "', 2, 0, [], ["description", "version"]),
            ("explicit-int-plus", 1, '!!int "+2"', 2, 0, [], ["description", "version"]),
            ("explicit-int-octal-prefix", 1, '!!int "0o2"', 2, 0, [],
             ["description", "version"]),
            ("explicit-int-unicode-two", 1, '!!int "２"', 2, 0, [],
             ["description", "version"]),
            ("explicit-int-arabic-two", 1, '!!int "٢"', 2, 0, [],
             ["description", "version"]),
            ("explicit-int-devanagari-two", 1, '!!int "२"', 2, 0, [],
             ["description", "version"]),
            ("explicit-int-unicode-spaces", 1, '!!int " +２ "', 2, 0, [],
             ["description", "version"]),
            ("explicit-int-devanagari-12", 1, '!!int "१२"', 12, 1, jump,
             ["description", "version"]),
            ("explicit-int-unicode-underscore", 1, '!!int "２_３"', 23, 1, jump,
             ["description", "version"]),
            ("explicit-int-unicode-sexagesimal", 1, '!!int "२:०१"', 121, 1, jump,
             ["description", "version"]),
            ("explicit-int-unicode-leading-zero", 1, '!!int "０１０"', 10, 1, jump,
             ["description", "version"]),
            ("explicit-int-zero-unicode", 1, '!!int "0１０"', 8, 1, jump,
             ["description", "version"]),
            ("explicit-int-octal-unicode", 1, '!!int "0o２"', 2, 0, [],
             ["description", "version"]),
            ("explicit-int-max-fullwidth", 1, f'!!int "{max_fullwidth}"',
             9223372036854775807, 1, jump, ["description", "version"]),
            ("sexagesimal-max", 9223372036854775806,
             "153722867280912930:07", 9223372036854775807, 0, [],
             ["description", "version"]),
            ("sexagesimal-61", 1, "1:01", 61, 1, jump,
             ["description", "version"]),
            ("decimal-max", 9223372036854775806, "9223372036854775807",
             9223372036854775807, 0, [], ["description", "version"]),
        ]
        for name, base_version, expression, head_version, code, expected, fields in cases:
            with self.subTest(name=name):
                repo = self.fresh_repo()
                fx.write_skill(repo, "demo", version=base_version)
                base = repo.commit("base")
                text = fx.make_skill("demo", version=base_version, description="Новое")
                text = text.replace(f"version: {base_version}",
                                    f"version: {expression}", 1)
                fx.write_skill(repo, "demo", text)
                head = repo.commit("head")
                proc, payload = self.diff_json(repo, base, head, code=code)
                demo = by_name(payload)["demo"]
                self.assertEqual(demo["status"], "modified")
                self.assertEqual(demo["base_version"], base_version)
                self.assertEqual(demo["head_version"], head_version)
                self.assertEqual(demo["changed_fields"], fields)
                self.assertEqual(findings(demo), expected)
                report = run_diff(repo.root, ["--base", base, "--head", head])
                self.assertEqual(report.returncode, code)
                self.assertIn(f"v{base_version} -> v{head_version}", report.stdout)
                if code:
                    self.assertIn("VERSION_JUMP", report.stdout)


if __name__ == "__main__":
    unittest.main()
