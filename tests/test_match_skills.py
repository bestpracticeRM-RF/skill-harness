import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

from harness_cli import ROOT, SCRIPTS
import diff_fixture as fx
import scale_fixture

ENV_NAME = "SKILL_HARNESS_ROOT"


def match_prefix():
    binary = os.environ.get("SKILL_HARNESS_TEST_BIN")
    if binary:
        return [binary, "match"]
    return [sys.executable, "-B", str(ROOT / "tools" / SCRIPTS["match"])]


def run_match(root=None, args=(), cwd=None, env=None, stdin=b"", timeout=120):
    command = match_prefix()
    if root is not None:
        command += ["--root", str(root)]
    command += [str(arg) for arg in args]
    proc = subprocess.run(
        command,
        input=stdin,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        cwd=cwd,
        env=env,
        timeout=timeout,
    )
    return (
        proc.returncode,
        proc.stdout.decode("utf-8", "replace"),
        proc.stderr.decode("utf-8", "replace"),
    )


def expected_text(payload):
    if payload["status"] == "no_match":
        return "no_match (0/0)\n"
    lines = [f"{payload['status']} ({len(payload['matches'])}/{payload['total']})"]
    for index, item in enumerate(payload["matches"], start=1):
        lines.append(
            f"{index}. {item['name']} [{item['score']}%] "
            f"{item['reason']} v{item['version']} effects={item['effects']}"
        )
    return "\n".join(lines) + "\n"


def item(name, score, reason, version=1, effects="none"):
    return {
        "name": name, "version": version, "effects": effects,
        "score": score, "reason": reason,
    }


def result(status, total, matches):
    return {
        "schema_version": 1,
        "status": status,
        "total": total,
        "matches": matches,
    }


class MatchTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.skills = self.root / "skills"
        self.skills.mkdir()

    def write_text_skill(self, name, text):
        directory = self.skills / name
        directory.mkdir(parents=True, exist_ok=True)
        (directory / "SKILL.md").write_bytes(text.encode("utf-8"))

    def write_skill(self, name, trigger, not_for=("other query",),
                    description="unrelated text", version=1, effects="none",
                    approval=None, checks=None):
        text = fx.make_skill(
            name, version=version, description=description, effects=effects,
            triggers=(trigger,), not_for=not_for, approval=approval, checks=checks,
        )
        self.write_text_skill(name, text)

    def assert_success(self, args, expected, *, root=None, stdin=b"", cwd=None, env=None):
        code, stdout, stderr = run_match(
            self.root if root is None else root, args, cwd=cwd, env=env, stdin=stdin
        )
        self.assertEqual(code, 0, stdout + stderr)
        self.assertEqual(stderr, "")
        payload = json.loads(stdout)
        self.assertEqual(payload, expected)
        text_args = [arg for arg in args if arg != "--json"]
        code, text_stdout, text_stderr = run_match(
            self.root if root is None else root, text_args,
            cwd=cwd, env=env, stdin=stdin,
        )
        self.assertEqual(code, 0, text_stdout + text_stderr)
        self.assertEqual(text_stderr, "")
        self.assertEqual(text_stdout, expected_text(expected))
        return payload

    def test_m01_m02_example(self):
        shutil.copytree(
            ROOT / "skills" / "example-check-image-tag",
            self.skills / "example-check-image-tag",
        )
        for query, score, reason in (
            ("ПРОВЕРЬ  тег образа в рендере", 100, "exact_trigger"),
            ("check image tag render", 99, "similar_trigger"),
            ("проверь тег образа", 85, "similar_trigger"),
        ):
            with self.subTest(query=query):
                self.assert_success(
                    ["--json", query],
                    result("matched", 1, [
                        item("example-check-image-tag", score, reason, version=4),
                    ]),
                )
        for query in ("какой образ запущен в кластере", "просканируй образы на уязвимости"):
            with self.subTest(exclusion=query):
                self.assert_success(["--json", query], result("no_match", 0, []))

    def test_r010_natural_queries_single_skill(self):
        shutil.copytree(
            ROOT / "skills" / "example-check-image-tag",
            self.skills / "example-check-image-tag",
        )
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
        for query, score in positives:
            reason = "exact_trigger" if score == 100 else "similar_trigger"
            expected = result(
                "matched", 1,
                [item("example-check-image-tag", score, reason, version=4)],
            )
            with self.subTest(positive=query):
                self.assert_success(["--json", query], expected)
        for query in negatives:
            with self.subTest(negative=query):
                self.assert_success(
                    ["--json", query], result("no_match", 0, [])
                )
        for query, expected in (
            (
                "В рендере demo-api у sidecar нет тега — это нарушение?",
                result("matched", 1, [
                    item("example-check-image-tag", 66, "similar_trigger", version=4),
                ]),
            ),
            (
                "Просканируй образы в рендере на уязвимости",
                result("no_match", 0, []),
            ),
            (
                "В рендере нет тега, добавь его",
                result("no_match", 0, []),
            ),
        ):
            with self.subTest(stdin=query):
                self.assert_success(
                    ["--json", "-"], expected, stdin=query.encode("utf-8")
                )

    def test_r010_mixed_collection_positions(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            scale_fixture.build_project(root, 100, include_tools=False)
            shutil.copytree(
                ROOT / "skills" / "example-check-image-tag",
                root / "skills" / "example-check-image-tag",
            )
            # Запрос R-010 дословно из kit/REGRESS.md.
            code, stdout, stderr = run_match(
                root, [
                    "--json", "--top", "100",
                    "В рендере demo-api у sidecar нет тега — это нарушение?",
                ],
            )
            self.assertEqual(code, 0, stdout + stderr)
            self.assertEqual(stderr, "")
            payload = json.loads(stdout)
            self.assertEqual(payload["status"], "matched")
            self.assertEqual(payload["matches"][0]["name"], "example-check-image-tag")
            self.assertEqual(payload["matches"][0]["version"], 4)
            self.assertEqual(payload["matches"][0]["score"], 66)
            self.assertEqual(payload["matches"][0]["reason"], "similar_trigger")
            code, stdout, stderr = run_match(
                root, [
                    "--json", "--top", "100",
                    "Просканируй образы в рендере на уязвимости",
                ],
            )
            self.assertEqual(code, 0, stdout + stderr)
            self.assertEqual(stderr, "")
            payload = json.loads(stdout)
            self.assertNotIn(
                "example-check-image-tag",
                [entry["name"] for entry in payload["matches"]],
            )

    def test_m03_m04_scores(self):
        self.write_skill("only", "show pod logs")
        self.assert_success(
            ["--json", "покажи логи пода"],
            result("matched", 1, [item("only", 99, "similar_trigger")]),
        )

        self.write_text_skill(
            "only", fx.make_skill(
                "only", description="unrelated text", triggers=("show logs container",),
                not_for=("other query",),
            )
        )
        self.assert_success(
            ["--json", "show logs pod"],
            result("matched", 1, [item("only", 75, "similar_trigger")]),
        )

        self.write_text_skill(
            "only", fx.make_skill(
                "only", description="unrelated text",
                triggers=("show logs pod prod",), not_for=("other query",),
            )
        )
        self.assert_success(
            ["--json", "show logs pod"],
            result("matched", 1, [item("only", 88, "similar_trigger")]),
        )

    def test_m05_m06_threshold_edges(self):
        self.write_skill("only", "check image tag render cluster namespace status")
        self.assert_success(
            ["--json", "check image tag"],
            result("matched", 1, [item("only", 60, "similar_trigger")]),
        )
        self.write_text_skill(
            "only", fx.make_skill(
                "only", description="unrelated text",
                triggers=("check image tag render cluster namespace status service",),
                not_for=("other query",),
            )
        )
        self.assert_success(["--json", "check image tag"], result("no_match", 0, []))

        self.write_text_skill(
            "only", fx.make_skill(
                "only", description="unrelated text",
                triggers=("show logs pod",), not_for=("other query",),
            )
        )
        self.assert_success(
            ["--json", "show logs"],
            result("matched", 1, [item("only", 66, "similar_trigger")]),
        )
        self.write_text_skill(
            "only", fx.make_skill(
                "only", description="unrelated text",
                triggers=("show logs pod prod",), not_for=("other query",),
            )
        )
        self.assert_success(["--json", "show logs"], result("no_match", 0, []))

    def test_m07_m08_m09_exclusions(self):
        def isolated(entries):
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                skills = root / "skills"
                skills.mkdir()
                for name, trigger, not_for in entries:
                    directory = skills / name
                    directory.mkdir()
                    (directory / "SKILL.md").write_text(
                        fx.make_skill(
                            name, description="unrelated text",
                            triggers=(trigger,), not_for=(not_for,),
                        ),
                        encoding="utf-8",
                    )
                code, stdout, stderr = run_match(root, ["--json", "show logs pod"])
                self.assertEqual(code, 0, stdout + stderr)
                self.assertEqual(stderr, "")
                return json.loads(stdout)

        self.assertEqual(
            isolated([("blocked", "show logs container", "show logs pod prod")]),
            result("no_match", 0, []),
        )
        self.assertEqual(
            isolated([("allowed", "show logs container", "other query")]),
            result("matched", 1, [item("allowed", 75, "similar_trigger")]),
        )
        self.assertEqual(
            isolated([
                ("blocked", "show logs container", "show logs pod prod"),
                ("allowed", "show logs container", "other query"),
            ]),
            result("matched", 1, [item("allowed", 75, "similar_trigger")]),
        )
        self.assertEqual(
            isolated([("only", "show logs pod", "show logs container")]),
            result("matched", 1, [item("only", 100, "exact_trigger")]),
        )
        self.assertEqual(
            isolated([("only", "show logs container", "show logs pod")]),
            result("no_match", 0, []),
        )
        self.assertEqual(
            isolated([("only", "get logs pod", "покажи логи пода")]),
            result("no_match", 0, []),
        )

    def test_m10_environment(self):
        self.write_skill(
            "only", "show logs pod dev", not_for=("other query",),
            description="show logs pod prod",
        )
        self.assert_success(["--json", "show logs pod prod"], result("no_match", 0, []))

        self.write_skill(
            "only", "show logs pod development", not_for=("other query",),
            description="show logs pod production",
        )
        self.assert_success(["--json", "show logs pod production"], result("no_match", 0, []))

        self.write_skill(
            "only", "show logs pod staging", not_for=("other query",),
        )
        self.assert_success(
            ["--json", "show logs pod stage"],
            result("matched", 1, [item("only", 99, "similar_trigger")]),
        )

    def test_m11_description_and_ties(self):
        self.write_skill(
            "only", "check pipeline", not_for=("other query",),
            description="check image tag",
        )
        self.assert_success(
            ["--json", "check image tag"],
            result("matched", 1, [item("only", 80, "description")]),
        )
        self.write_skill(
            "only", "check image render", not_for=("other query",),
            description="check image",
        )
        self.assert_success(
            ["--json", "check image"],
            result("matched", 1, [item("only", 80, "similar_trigger")]),
        )

    def test_m12_guards(self):
        self.write_skill("only", "show pod logs catalog")
        self.assert_success(
            ["--json", "show pod logs billing"], result("no_match", 0, [])
        )
        self.write_skill("only", "check container")
        self.assert_success(["--json", "check pod"], result("no_match", 0, []))
        self.write_skill("only", "delete logs pod")
        self.assert_success(["--json", "show logs pod"], result("no_match", 0, []))
        self.write_skill("only", "not show logs pod")
        self.assert_success(["--json", "show logs pod"], result("no_match", 0, []))

    def test_m13_ambiguous_and_unique_exact(self):
        self.write_skill("beta", "show logs pod")
        self.write_skill("alpha", "show logs pod")
        self.assert_success(
            ["--json", "--top", "1", "show logs pod"],
            result("ambiguous", 2, [item("alpha", 100, "exact_trigger")]),
        )

        self.write_skill("alpha", "show logs pod")
        self.write_skill("beta", "get logs pod")
        self.assert_success(
            ["--json", "show logs pod"],
            result("matched", 2, [
                item("alpha", 100, "exact_trigger"),
                item("beta", 99, "similar_trigger"),
            ]),
        )

    def test_m14_ties_and_stability(self):
        self.write_skill("beta", "show logs pod prod cluster namespace status")
        self.write_skill("alpha", "show logs pod prod cluster namespace status service")
        self.assert_success(
            ["--json", "show logs pod"],
            result("ambiguous", 2, [
                item("beta", 66, "similar_trigger"),
                item("alpha", 61, "similar_trigger"),
            ]),
        )

        self.write_skill("beta", "show logs pod prod cluster namespace")
        self.write_skill("alpha", "show logs pod prod cluster namespace status")
        self.assert_success(
            ["--json", "show logs pod"],
            result("matched", 2, [
                item("beta", 72, "similar_trigger"),
                item("alpha", 66, "similar_trigger"),
            ]),
        )

        # Порядок фраз и повторы в description не меняют максимум.
        expected_order = result(
            "matched", 1, [item("only", 72, "similar_trigger")]
        )
        for triggers in (
            ("show logs pod prod cluster namespace",
             "show logs pod prod cluster namespace status"),
            ("show logs pod prod cluster namespace status",
             "show logs pod prod cluster namespace"),
        ):
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                skills = root / "skills"
                skills.mkdir()
                directory = skills / "only"
                directory.mkdir()
                (directory / "SKILL.md").write_text(
                    fx.make_skill(
                        "only",
                        description="show logs pod prod cluster namespace",
                        triggers=triggers, not_for=("other query",),
                    ),
                    encoding="utf-8",
                )
                code, stdout, stderr = run_match(root, ["--json", "show logs pod"])
                self.assertEqual(code, 0, stdout + stderr)
                self.assertEqual(json.loads(stdout), expected_order)

    def test_m15_cli_and_input_edges(self):
        self.write_skill("only", "show logs pod")
        self.assert_success(
            ["show logs pod", "--json", "--top", "1"],
            result("matched", 1, [item("only", 100, "exact_trigger")]),
        )
        self.assert_success(
            ["--json", "show logs", "--top", "1"],
            result("matched", 1, [item("only", 66, "similar_trigger")]),
        )
        self.assert_success(
            ["--json", "--", "-show logs pod"],
            result("matched", 1, [item("only", 99, "similar_trigger")]),
        )
        self.assert_success(
            ["--json", "-"], result("matched", 1, [item("only", 100, "exact_trigger")]),
            stdin=b"show logs pod\n",
        )

        code, stdout, stderr = run_match(self.root, ["--help"])
        self.assertEqual(code, 0)
        self.assertIn("--top", stdout)
        self.assertEqual(stderr, "")
        missing = self.root / "missing-root"
        code, stdout, stderr = run_match(missing, ["--help"])
        self.assertEqual(code, 0)
        self.assertEqual(stderr, "")

        custom = self.root / "custom"
        custom.mkdir()
        self.write_text_skill("only", fx.make_skill(
            "only", triggers=("show logs pod",), not_for=("other query",),
        ))
        # Свой skills-dir и порядок флагов.
        custom_skills = self.root / "other-skills"
        shutil.copytree(self.skills, custom_skills)
        self.assert_success(
            ["--skills-dir", "other-skills", "--json", "show logs pod"],
            result("matched", 1, [item("only", 100, "exact_trigger")]),
        )
        self.assert_success(
            ["--json", "show logs pod", "--skills-dir", "other-skills"],
            result("matched", 1, [item("only", 100, "exact_trigger")]),
        )

        # Приоритет root: явный флаг, переменная окружения, cwd.
        env = os.environ.copy()
        env[ENV_NAME] = str(self.root)
        self.assert_success(
            ["--json", "show logs pod"],
            result("matched", 1, [item("only", 100, "exact_trigger")]),
            cwd=self.root, env=env,
        )
        env_missing = os.environ.copy()
        env_missing[ENV_NAME] = str(missing)
        self.assert_success(
            ["--json", "show logs pod"],
            result("matched", 1, [item("only", 100, "exact_trigger")]),
            env=env_missing,
        )
        env_cwd = os.environ.copy()
        env_cwd.pop(ENV_NAME, None)
        code, stdout, stderr = run_match(
            None, ["--json", "show logs pod"], cwd=self.root, env=env_cwd
        )
        self.assertEqual(code, 0, stderr)
        self.assertEqual(json.loads(stdout)["status"], "matched")

        # Однословный точный триггер и стоп-слова.
        self.write_skill("word", "latest")
        self.assert_success(
            ["--json", "latest"],
            result("matched", 1, [item("word", 100, "exact_trigger")]),
        )
        shutil.rmtree(self.skills / "word")
        self.assert_success(["--json", "и в на"], result("no_match", 0, []))

        # Ошибки аргументов, ввода и ограничения длины.
        for args in ([], [""], ["show logs pod", "extra"], ["--top", "0", "show logs"],
                     ["--top", "101", "show logs"], ["--top", "-1", "show logs"],
                     ["--top", "1.5", "show logs"], ["--top", "abc", "show logs"],
                     ["--top", "１", "show logs"], ["--top"], ["--unknown", "show logs"]):
            with self.subTest(args=args):
                code, stdout, stderr = run_match(self.root, args, stdin=b"show logs pod\n")
                self.assertEqual(code, 2, stdout + stderr)
                self.assertEqual(stdout, "")
                self.assertTrue(stderr.startswith("ERROR:"), stderr)
                self.assertEqual(len(stderr.splitlines()), 1)
                self.assertNotIn("Traceback", stderr)

        for text, expected_code in (("a" * 4096, 0), ("a" * 4097, 2),
                                    ("п" * 4096, 0), ("п" * 4097, 2)):
            with self.subTest(length=len(text)):
                code, stdout, stderr = run_match(self.root, ["--json", text])
                self.assertEqual(code, expected_code, stderr)

        for data in (b"\xff\xfe", b"show\x00logs", b"   \n", b""):
            with self.subTest(stdin=data):
                code, stdout, stderr = run_match(self.root, ["--json", "-"], stdin=data)
                self.assertEqual(code, 2)
                self.assertEqual(stdout, "")
                self.assertTrue(stderr.startswith("ERROR:"))
                self.assertEqual(len(stderr.splitlines()), 1)

        code, stdout, stderr = run_match(
            self.root, ["--json", "show logs pod UNIQUE_REQUEST_MARKER_741"]
        )
        self.assertEqual(code, 0)
        self.assertNotIn("UNIQUE_REQUEST_MARKER_741", stdout + stderr)
        code, stdout, stderr = run_match(
            self.root, ["--json", "-"], stdin=b"UNIQUE_REQUEST_MARKER_741\x00"
        )
        self.assertEqual(code, 2)
        self.assertNotIn("UNIQUE_REQUEST_MARKER_741", stdout + stderr)

    def test_m16_collection_errors_and_external_metadata(self):
        self.write_skill("good", "show logs pod")
        corruptions = [
            ("duplicate", fx.make_skill("duplicate", triggers=("show logs pod",)).replace(
                "version: 1\n", "version: 1\nversion: 1\n", 1)),
            ("bad-version", fx.make_skill("bad-version", triggers=("show logs pod",)).replace(
                "version: 1", "version: 0", 1)),
            ("missing-field", fx.make_skill("missing-field", triggers=("show logs pod",)).replace(
                'forbidden:\n  - "Обращение к кластеру"\n', "", 1)),
            ("name-mismatch", fx.make_skill("other-name", triggers=("show logs pod",))),
        ]
        for name, text in corruptions:
            with self.subTest(name=name):
                tmp = tempfile.TemporaryDirectory()
                self.addCleanup(tmp.cleanup)
                root = Path(tmp.name)
                (root / "skills").mkdir()
                shutil.copytree(self.skills / "good", root / "skills" / "good")
                bad_dir = root / "skills" / name
                bad_dir.mkdir(parents=True)
                (bad_dir / "SKILL.md").write_bytes(text.encode("utf-8"))
                code, stdout, stderr = run_match(
                    root, ["--json", "show logs pod"], cwd=root
                )
                self.assertEqual(code, 1, stdout + stderr)
                self.assertEqual(stdout, "")
                self.assertEqual(len(stderr.splitlines()), 1)
                self.assertIn("ERROR:", stderr)
                self.assertNotIn("Traceback", stderr)
                if name == "name-mismatch":
                    self.assertIn("name-mismatch", stderr)
                else:
                    self.assertIn(name, stderr)

        # Нет SKILL.md и неверный UTF-8.
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        (root / "skills" / "empty-skill").mkdir(parents=True)
        code, stdout, stderr = run_match(root, ["--json", "show logs pod"])
        self.assertEqual(code, 1)
        self.assertEqual(stdout, "")
        self.assertIn("empty-skill", stderr)

        (root / "skills" / "empty-skill" / "SKILL.md").write_bytes(b"\xff\xfe")
        code, stdout, stderr = run_match(root, ["--json", "show logs pod"])
        self.assertEqual(code, 1)
        self.assertEqual(stdout, "")
        self.assertIn("empty-skill", stderr)

        # Симлинки: каталог скилла, SKILL.md и сам skills-dir.
        if hasattr(os, "symlink"):
            tmp = tempfile.TemporaryDirectory()
            self.addCleanup(tmp.cleanup)
            root = Path(tmp.name)
            target = root / "target-skill"
            shutil.copytree(self.skills / "good", target)
            (root / "skills").mkdir()
            os.symlink(target, root / "skills" / "linked")
            code, stdout, stderr = run_match(root, ["--json", "show logs pod"])
            self.assertEqual(code, 1)
            self.assertEqual(stdout, "")
            self.assertIn("linked", stderr)

            (root / "skills" / "linked").unlink()
            real = root / "skills" / "real"
            real.mkdir()
            os.symlink(target / "SKILL.md", real / "SKILL.md")
            code, stdout, stderr = run_match(root, ["--json", "show logs pod"])
            self.assertEqual(code, 1)
            self.assertEqual(stdout, "")
            self.assertIn("real", stderr)

            tmp2 = tempfile.TemporaryDirectory()
            self.addCleanup(tmp2.cleanup)
            root2 = Path(tmp2.name)
            os.symlink(real, root2 / "skills")
            code, stdout, stderr = run_match(root2, ["--json", "show logs pod"])
            self.assertEqual(code, 1)
            self.assertEqual(stdout, "")
            self.assertIn("skills", stderr)

        # Пустой, отсутствующий и не-каталожный skills-dir.
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        empty_root = Path(tmp.name)
        (empty_root / "skills").mkdir()
        for query_args, expected in ((["--json", "show logs pod"], "пуст"),
                                     (["--json", "show logs pod"], "не найден")):
            if "не найден" in expected:
                code, stdout, stderr = run_match(self.root / "absent-root",
                                                 query_args)
            else:
                code, stdout, stderr = run_match(empty_root, query_args)
            self.assertEqual(code, 2)
            self.assertEqual(stdout, "")
            self.assertIn(expected, stderr)
        (empty_root / "skills").rmdir()
        (empty_root / "skills").write_text("not a dir", encoding="utf-8")
        code, stdout, stderr = run_match(empty_root, ["--json", "show logs pod"])
        self.assertEqual(code, 2)
        self.assertEqual(stdout, "")

        # effects: external не запускает tools/checks и журнал не создаётся.
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        project = Path(tmp.name)
        skills = project / "skills"
        external = skills / "external"
        external.mkdir(parents=True)
        marker = project / "MARKER_EXECUTED"
        text = fx.make_skill(
            "external", version=1, description="unrelated text",
            effects="external", approval=("подтвердить",),
            checks=("scripts/check.py",), triggers=("show logs pod",),
            not_for=("other query",),
        )
        (external / "SKILL.md").write_text(text, encoding="utf-8")
        (external / "scripts").mkdir()
        (external / "scripts" / "check.py").write_text(
            "from pathlib import Path\n"
            f"Path({str(marker)!r}).write_text('x')\n"
            "print('SCRIPT_MARKER_16')\n",
            encoding="utf-8",
        )
        before = sorted(path.relative_to(project).as_posix()
                        for path in project.rglob("*"))
        code, stdout, stderr = run_match(
            project, ["--json", "show logs pod"], cwd=project
        )
        self.assertEqual(code, 0, stdout + stderr)
        payload = json.loads(stdout)
        self.assertEqual(payload["matches"][0]["effects"], "external")
        self.assertNotIn("SCRIPT_MARKER_16", stdout + stderr)
        self.assertFalse(marker.exists())
        self.assertEqual(
            sorted(path.relative_to(project).as_posix()
                   for path in project.rglob("*")),
            before,
        )

        # Python без PyYAML.
        tools = str(ROOT / "tools")
        script = str(ROOT / "tools" / "match_skills.py")
        code_text = (
            "import runpy,sys;"
            f"sys.path.insert(0,{tools!r});"
            "sys.argv=['match_skills.py','--root'," + repr(str(project)) +
            ",'--json','show logs pod'];"
            f"runpy.run_path({script!r},run_name='__main__')"
        )
        proc = subprocess.run(
            [sys.executable, "-I", "-S", "-c", code_text],
            cwd=project, text=True, capture_output=True, timeout=60,
        )
        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
        self.assertEqual(proc.stdout, "")
        self.assertIn("PyYAML", proc.stderr)
        self.assertEqual(len(proc.stderr.splitlines()), 1)
        self.assertNotIn("Traceback", proc.stderr)

        help_text = code_text.replace(
            "'--json','show logs pod'", "'--help'"
        )
        proc = subprocess.run(
            [sys.executable, "-I", "-S", "-c", help_text],
            cwd=project, text=True, capture_output=True, timeout=60,
        )
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("--top", proc.stdout)
        self.assertEqual(proc.stderr, "")

    def test_f1_skill_name_trailing_lf(self):
        import yaml
        self.write_skill("alpha", "show logs pod")
        bad_dir = self.skills / "bad\n"
        bad_dir.mkdir()
        text = fx.make_skill("bad", triggers=("show logs pod",)).replace(
            "name: bad", 'name: "bad\\n"', 1
        )
        (bad_dir / "SKILL.md").write_bytes(text.encode("utf-8"))
        front = text.split("---", 2)[1]
        self.assertEqual(yaml.safe_load(front)["name"], bad_dir.name)
        for args in (["show logs pod"], ["--json", "show logs pod"]):
            code, stdout, stderr = run_match(self.root, args)
            self.assertEqual(code, 1, stdout + stderr)
            self.assertEqual(stdout, "")
            self.assertEqual(stderr, "ERROR: повреждённая коллекция скиллов\n")
            self.assertNotIn("bad\n", stderr)

    def test_f2_output_write_errors(self):
        full = Path("/dev/full")
        if not full.exists():
            self.skipTest("Нет /dev/full: системный сценарий ошибки записи пропущен")
        self.write_skill("alpha", "show logs pod")
        for args in (["show logs pod"], ["--json", "show logs pod"], ["--help"]):
            with self.subTest(args=args):
                command = [*match_prefix(), "--root", str(self.root), *args]
                with open("/dev/full", "wb") as sink:
                    proc = subprocess.run(
                        command, stdout=sink, stderr=subprocess.PIPE, timeout=120
                    )
                self.assertEqual(proc.returncode, 2, proc.stderr.decode("utf-8", "replace"))
                self.assertEqual(
                    proc.stderr.decode("utf-8", "replace"),
                    "ERROR: ошибка записи результата\n",
                )
        code, stdout, stderr = run_match(self.root, ["--json", "show logs pod"])
        self.assertEqual(code, 0, stdout + stderr)
        self.assertEqual(stderr, "")

    def test_f3_control_separators_normalization(self):
        self.write_skill("alpha", "show logs pod")
        self.write_skill("beta", "покажи логи пода")
        expected_ambiguous = result("ambiguous", 2, [
            item("alpha", 99, "similar_trigger"),
            item("beta", 99, "similar_trigger"),
        ])
        for char in ("\x1c", "\x1d", "\x1e", "\x1f"):
            with self.subTest(separator=char):
                query = f"show{char}logs pod"
                self.assert_success(["--json", query], expected_ambiguous)
                self.assert_success(
                    ["--json", "-"], expected_ambiguous,
                    stdin=query.encode("utf-8"),
                )
                self.assert_success(
                    ["--json", "--top", "1", query],
                    result("ambiguous", 2, [item("alpha", 99, "similar_trigger")]),
                )
                self.assert_success(
                    ["--json", "--top", "1", "-"],
                    result("ambiguous", 2, [item("alpha", 99, "similar_trigger")]),
                    stdin=query.encode("utf-8"),
                )
        for separator in (" ", "\t", "\u00a0"):
            with self.subTest(separator=repr(separator)):
                self.assert_success(
                    ["--json", f"show{separator}logs pod"],
                    result("matched", 2, [
                        item("alpha", 100, "exact_trigger"),
                        item("beta", 99, "similar_trigger"),
                    ]),
                )

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            skills = root / "skills"
            skills.mkdir()
            gamma = skills / "gamma"
            gamma.mkdir()
            text = fx.make_skill(
                "gamma", description="unrelated text",
                triggers=("show\x1elogs pod",), not_for=("other query",),
            )
            self.assertIn("\\u001e", text)
            (gamma / "SKILL.md").write_text(text, encoding="utf-8")
            code, stdout, stderr = run_match(
                root, ["--json", "show\x1elogs pod"]
            )
            self.assertEqual(code, 0, stdout + stderr)
            self.assertEqual(json.loads(stdout), result(
                "matched", 1, [item("gamma", 100, "exact_trigger")]
            ))
            code, stdout, stderr = run_match(root, ["--json", "show logs pod"])
            self.assertEqual(code, 0, stdout + stderr)
            self.assertEqual(json.loads(stdout), result(
                "matched", 1, [item("gamma", 99, "similar_trigger")]
            ))

    def test_f4_symlink_order_and_hidden(self):
        if not hasattr(os, "symlink"):
            self.skipTest("Нет os.symlink: сценарий симлинков пропущен")

        def project_with_links(order):
            tmp = tempfile.TemporaryDirectory()
            self.addCleanup(tmp.cleanup)
            root = Path(tmp.name)
            skills = root / "skills"
            skills.mkdir()
            shutil.copytree(self.skills / "alpha", skills / "alpha")
            for name in order:
                os.symlink(skills / "alpha", skills / name)
            return root

        self.write_skill("alpha", "show logs pod")
        for order in (("z-linked", "b-linked", "a-linked"),
                      ("b-linked", "a-linked", "z-linked")):
            with self.subTest(order=order):
                root = project_with_links(order)
                for args in (["--json", "show logs pod"], ["show logs pod"]):
                    code, stdout, stderr = run_match(root, args)
                    self.assertEqual(code, 1)
                    self.assertEqual(stdout, "")
                    self.assertEqual(
                        stderr, "ERROR: повреждённая коллекция скиллов: a-linked\n"
                    )

        # Скрытые ссылки игнорируются.
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        hidden_root = Path(tmp.name)
        hidden_skills = hidden_root / "skills"
        hidden_skills.mkdir()
        shutil.copytree(self.skills / "alpha", hidden_skills / "alpha")
        os.symlink(hidden_skills / "alpha", hidden_skills / ".hidden-link")
        os.symlink(hidden_skills / "alpha", hidden_skills / "_hidden-link")
        code, stdout, stderr = run_match(
            hidden_root, ["--json", "show logs pod"]
        )
        self.assertEqual(code, 0, stdout + stderr)
        self.assertEqual(json.loads(stdout)["matches"][0]["name"], "alpha")

        # Изолированный Python с обратным порядком os.scandir.
        reverse_root = project_with_links(("a-linked", "b-linked", "z-linked"))
        tools = str(ROOT / "tools")
        script = str(ROOT / "tools" / "match_skills.py")
        code_text = (
            "import os,runpy,sys;"
            f"sys.path.insert(0,{tools!r});"
            "orig=os.scandir;"
            "os.scandir=lambda p: iter(reversed(list(orig(p))));"
            "sys.argv=['match_skills.py','--root',"
            + repr(str(reverse_root)) +
            ",'--json','show logs pod'];"
            f"runpy.run_path({script!r},run_name='__main__')"
        )
        proc = subprocess.run(
            [sys.executable, "-B", "-c", code_text],
            text=True, capture_output=True, timeout=60,
        )
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        self.assertEqual(proc.stdout, "")
        self.assertEqual(
            proc.stderr, "ERROR: повреждённая коллекция скиллов: a-linked\n"
        )

    def test_f5_long_top_leading_zeros(self):
        self.write_skill("beta", "show logs pod")
        self.write_skill("alpha", "show logs pod")
        zeros = "0" * 4300
        expected_one = result("ambiguous", 2, [item("alpha", 100, "exact_trigger")])
        expected_both = result("ambiguous", 2, [
            item("alpha", 100, "exact_trigger"),
            item("beta", 100, "exact_trigger"),
        ])
        for value, expected in ((zeros + "1", expected_one),
                                (zeros + "100", expected_both)):
            for args in (["--json", "--top", value, "show logs pod"],
                         ["--json", f"--top={value}", "show logs pod"]):
                with self.subTest(top_length=len(value), form=args[1]):
                    code, stdout, stderr = run_match(self.root, args)
                    self.assertEqual(code, 0, stdout + stderr)
                    self.assertEqual(stderr, "")
                    self.assertEqual(json.loads(stdout), expected)

        invalid = [zeros, zeros + "101", "9" * 4300, "-1", "+1", " 1", "1 ",
                   "1_0", "１", ""]
        for value in invalid:
            for args in (["--json", "--top", value, "show logs pod"],
                         ["--json", f"--top={value}", "show logs pod"]):
                with self.subTest(invalid_len=len(value), form=args[1][:7]):
                    code, stdout, stderr = run_match(self.root, args)
                    self.assertEqual(code, 2, stdout + stderr)
                    self.assertEqual(stdout, "")
                    self.assertTrue(stderr.startswith("ERROR:"), stderr)
                    self.assertEqual(len(stderr.splitlines()), 1)
                    if len(value) < 50 and value:
                        self.assertNotIn(value, stderr)
                    if len(value) > 50:
                        self.assertNotIn("0000000000", stderr)
                        self.assertNotIn("9999999999", stderr)

    def test_final_contract_normalization_match(self):
        import yaml

        def make_root():
            tmp = tempfile.TemporaryDirectory()
            self.addCleanup(tmp.cleanup)
            root = Path(tmp.name)
            skills = root / "skills"
            skills.mkdir()
            return root, skills

        def add_skill(skills, name, trigger, not_for):
            directory = skills / name
            directory.mkdir()
            text = fx.make_skill(
                name, description="unrelated text",
                triggers=(trigger,), not_for=(not_for,),
            )
            (directory / "SKILL.md").write_text(text, encoding="utf-8")
            return text

        for char in ("\x1c", "\x1d", "\x1e", "\x1f"):
            with self.subTest(char=repr(char)):
                root, skills = make_root()
                text = add_skill(
                    skills, "alpha", f"show{char}logs pod", "show logs pod"
                )
                data = yaml.safe_load(text.split("---", 2)[1])
                self.assertEqual(data["triggers"][0], f"show{char}logs pod")
                self.assertEqual(data["not_for"][0], "show logs pod")
                self.assertIn("\\u00" + f"{ord(char):02x}", text)
                add_skill(skills, "beta", "check image tag", "other query")
                control = f"show{char}logs pod"
                expected_alpha = result(
                    "matched", 1, [item("alpha", 100, "exact_trigger")]
                )
                self.assert_success(
                    ["--json", control], expected_alpha, root=root
                )
                self.assert_success(
                    ["--json", "-"], expected_alpha, root=root,
                    stdin=control.encode("utf-8"),
                )
                self.assert_success(
                    ["--json", "show logs pod"], result("no_match", 0, []),
                    root=root,
                )
                self.assert_success(
                    ["--json", "-"], result("no_match", 0, []),
                    root=root, stdin=b"show logs pod",
                )
                self.assert_success(
                    ["--json", "check image tag"],
                    result("matched", 1, [item("beta", 100, "exact_trigger")]),
                    root=root,
                )
                self.assert_success(
                    ["--json", "-"],
                    result("matched", 1, [item("beta", 100, "exact_trigger")]),
                    root=root, stdin=b"check image tag",
                )

        for separator in ("\t", "\u00a0", "  "):
            with self.subTest(separator=repr(separator)):
                root, skills = make_root()
                add_skill(skills, "alpha", f"show{separator}logs pod",
                          "show logs pod")
                for args in (["--json", "show logs pod"], ["show logs pod"]):
                    code, stdout, stderr = run_match(root, args)
                    self.assertEqual(code, 1, stdout + stderr)
                    self.assertEqual(stdout, "")
                    self.assertEqual(
                        stderr, "ERROR: повреждённая коллекция скиллов: alpha\n"
                    )

        for char in ("\x1c", "\x1d", "\x1e", "\x1f"):
            with self.subTest(same_control=repr(char)):
                root, skills = make_root()
                add_skill(skills, "alpha", f"show{char}logs pod",
                          f"show{char}logs pod")
                for args in (["--json", "show logs pod"], ["show logs pod"]):
                    code, stdout, stderr = run_match(root, args)
                    self.assertEqual(code, 1, stdout + stderr)
                    self.assertEqual(stdout, "")
                    self.assertEqual(
                        stderr, "ERROR: повреждённая коллекция скиллов: alpha\n"
                    )

        for char in ("\x1c", "\x1d", "\x1e", "\x1f"):
            with self.subTest(reverse=repr(char)):
                root, skills = make_root()
                add_skill(skills, "alpha", "show logs pod",
                          f"show{char}logs pod")
                control = f"show{char}logs pod"
                self.assert_success(
                    ["--json", "show logs pod"],
                    result("matched", 1, [item("alpha", 100, "exact_trigger")]),
                    root=root,
                )
                self.assert_success(
                    ["--json", "-"],
                    result("matched", 1, [item("alpha", 100, "exact_trigger")]),
                    root=root, stdin=b"show logs pod",
                )
                self.assert_success(
                    ["--json", control], result("no_match", 0, []), root=root
                )
                self.assert_success(
                    ["--json", "-"], result("no_match", 0, []), root=root,
                    stdin=control.encode("utf-8"),
                )

        # Контроль с 100 синтетическими скиллами и посторонним контрактом.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            scale_fixture.build_project(root, 100, include_tools=False)
            alpha = root / "skills" / "alpha-control"
            alpha.mkdir()
            (alpha / "SKILL.md").write_text(
                fx.make_skill(
                    "alpha-control", description="unrelated text",
                    triggers=("show\x1elogs pod",), not_for=("show logs pod",),
                ),
                encoding="utf-8",
            )
            code, stdout, stderr = run_match(
                root, ["--json", "show\x1elogs pod"]
            )
            self.assertEqual(code, 0, stdout + stderr)
            self.assertEqual(stderr, "")
            payload = json.loads(stdout)
            self.assertEqual(payload["matches"][0]["name"], "alpha-control")
            self.assertEqual(payload["matches"][0]["score"], 100)
            self.assertEqual(payload["matches"][0]["reason"], "exact_trigger")
            code, text_stdout, text_stderr = run_match(
                root, ["show\x1elogs pod"]
            )
            self.assertEqual(code, 0, text_stdout + text_stderr)
            self.assertEqual(text_stderr, "")
            self.assertTrue(text_stdout.startswith("matched ("), text_stdout)
            self.assertIn("1. alpha-control [100%] exact_trigger", text_stdout)

        # Поведение валидатора по умолчанию для остальных вызовов сохранено.
        root, skills = make_root()
        add_skill(skills, "alpha", "show\x1elogs pod", "show logs pod")
        proc = subprocess.run(
            [sys.executable, "-B", str(ROOT / "tools" / "validate_skills.py"),
             "--no-regress", "--skills-dir", str(skills)],
            text=True, capture_output=True, timeout=60,
        )
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        self.assertIn("пересекаются", proc.stdout)

    def test_final_output_pipe_and_closed_fd(self):
        if os.name != "posix":
            self.skipTest("Системный сценарий pipe/stdout пропущен вне POSIX")
        self.write_skill("alpha", "show logs pod")
        expected_line = "ERROR: ошибка записи результата\n".encode("utf-8")
        modes = (["show logs pod"], ["--json", "show logs pod"], ["--help"])

        # Pipe без читателя: SIGPIPE не должен убивать процесс (Go).
        for args in modes:
            with self.subTest(pipe=args):
                read_fd, write_fd = os.pipe()
                os.close(read_fd)
                try:
                    proc = subprocess.run(
                        [*match_prefix(), "--root", str(self.root), *args],
                        stdout=write_fd, stderr=subprocess.PIPE, timeout=60,
                    )
                finally:
                    os.close(write_fd)
                self.assertEqual(proc.returncode, 2, proc.stderr)
                self.assertEqual(proc.stderr, expected_line)

        # Python без fd 1: stdout закрыт до exec.
        python_prefix = [
            sys.executable, "-B", str(ROOT / "tools" / "match_skills.py")
        ]
        for args in modes:
            with self.subTest(python_closed=args):
                proc = subprocess.run(
                    [*python_prefix, "--root", str(self.root), *args],
                    stderr=subprocess.PIPE, timeout=60,
                    preexec_fn=lambda: os.close(1),
                )
                self.assertEqual(proc.returncode, 2, proc.stderr)
                self.assertEqual(proc.stderr, expected_line)
                self.assertNotIn(b"Traceback", proc.stderr)
                self.assertNotIn(b"Exception ignored", proc.stderr)

        # Go на Linux заменяет закрытый fd 1 на /dev/null до main: код 0 допустим.
        if os.environ.get("SKILL_HARNESS_TEST_BIN"):
            for args in modes:
                with self.subTest(go_closed=args):
                    proc = subprocess.run(
                        [*match_prefix(), "--root", str(self.root), *args],
                        stderr=subprocess.PIPE, timeout=60,
                        preexec_fn=lambda: os.close(1),
                    )
                    self.assertTrue(
                        (proc.returncode == 0 and proc.stderr == b"")
                        or (proc.returncode == 2 and proc.stderr == expected_line),
                        (proc.returncode, proc.stderr),
                    )

    def test_final_output_readonly_fd(self):
        if os.name != "posix":
            self.skipTest("Системный сценарий stdout пропущен вне POSIX")
        if not Path("/dev/null").exists():
            self.skipTest("Нет /dev/null: системный сценарий stdout пропущен")
        self.write_skill("alpha", "show logs pod")
        expected_line = "ERROR: ошибка записи результата\n".encode("utf-8")
        modes = (["show logs pod"], ["--json", "show logs pod"], ["--help"])

        # fd 1 открыт только на чтение.
        for args in modes:
            with self.subTest(readonly=args):
                with open("/dev/null", "rb") as sink:
                    proc = subprocess.run(
                        [*match_prefix(), "--root", str(self.root), *args],
                        stdout=sink, stderr=subprocess.PIPE, timeout=60,
                    )
                self.assertEqual(proc.returncode, 2, proc.stderr)
                self.assertEqual(proc.stderr, expected_line)
                self.assertNotIn(b"Traceback", proc.stderr)
                self.assertNotIn(b"Exception ignored", proc.stderr)

            # Доступный /dev/null и обычный захват stdout — успех.
            with self.subTest(devnull=args):
                with open("/dev/null", "wb") as sink:
                    proc = subprocess.run(
                        [*match_prefix(), "--root", str(self.root), *args],
                        stdout=sink, stderr=subprocess.PIPE, timeout=60,
                    )
                self.assertEqual(proc.returncode, 0, proc.stderr)
                self.assertEqual(proc.stderr, b"")
            with self.subTest(captured=args):
                proc = subprocess.run(
                    [*match_prefix(), "--root", str(self.root), *args],
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60,
                )
                self.assertEqual(proc.returncode, 0, proc.stderr)
                self.assertEqual(proc.stderr, b"")

    def test_events_russian_forms_and_exact_priority(self):
        self.write_skill(
            "events", "события kubernetes", not_for=("other query",),
            description="unrelated text",
        )
        for query in ("события kubernetes", "СОБЫТИЯ  KUBERNETES"):
            with self.subTest(exact=query):
                self.assert_success(
                    ["--json", query],
                    result("matched", 1, [
                        item("events", 100, "exact_trigger"),
                    ]),
                )
        for query in (
            "событие kubernetes",
            "событию kubernetes",
            "событием kubernetes",
            "событии kubernetes",
            "событиям kubernetes",
            "событиях kubernetes",
            "событие k8s",
            "событию k8s",
            "событием k8s",
            "событии k8s",
            "событиям k8s",
            "событиях k8s",
            "СОБЫТИЯМИ K8S",
        ):
            with self.subTest(similar=query):
                self.assert_success(
                    ["--json", query],
                    result("matched", 1, [
                        item("events", 99, "similar_trigger"),
                    ]),
                )
        self.assert_success(
            ["--json", "-"],
            result("matched", 1, [
                item("events", 99, "similar_trigger"),
            ]),
            stdin="событиями kubernetes".encode("utf-8"),
        )

    def test_topic_relevance_precision(self):
        def check(entries, query, expected, *, stdin=False):
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                skills = root / "skills"
                skills.mkdir()
                for name, triggers, description, not_for in entries:
                    directory = skills / name
                    directory.mkdir()
                    (directory / "SKILL.md").write_text(
                        fx.make_skill(
                            name, description=description,
                            triggers=triggers, not_for=not_for,
                        ),
                        encoding="utf-8",
                    )
                if stdin:
                    self.assert_success(
                        ["--json", "-"], expected, root=root,
                        stdin=query.encode("utf-8"),
                    )
                else:
                    self.assert_success(["--json", query], expected, root=root)

        no_match = result("no_match", 0, [])
        cases = (
            (
                "en-secret-network",
                [("target", ("check network rivona prod",), "unrelated text", ("other query",))],
                "check secret rivona prod",
                no_match,
            ),
            (
                "ru-secret-network",
                [("target", ("проверь сеть rivona prod",), "unrelated text", ("other query",))],
                "проверь секрет rivona prod",
                no_match,
            ),
            (
                "v1-en-cert-deployment",
                [("target", ("check deployment status for brimwold in prod",),
                  "unrelated text", ("other query",))],
                "delete certificate check for brimwold in prod",
                no_match,
            ),
            (
                "v1-ru-cert-deployment",
                [("target", ("проверь статус deployment brimwold в prod",),
                  "unrelated text", ("other query",))],
                "удалить проверка сертификата brimwold в prod",
                no_match,
            ),
            (
                "description-leak-en",
                [("target", ("show logs pod",), "check network rivona prod", ("other query",))],
                "check secret rivona prod",
                no_match,
            ),
            (
                "description-leak-ru",
                [("target", ("покажи логи пода",), "проверь сеть rivona prod", ("other query",))],
                "проверь секрет rivona prod",
                no_match,
            ),
            (
                "other-service",
                [("target", ("check network tarnvik prod",), "unrelated text", ("other query",))],
                "check secret tarnvik prod",
                no_match,
            ),
            (
                "different-identifier",
                [("target", ("check secret rivona prod",), "unrelated text", ("other query",))],
                "check secret kestrix prod",
                no_match,
            ),
            (
                "different-action",
                [("target", ("check secret rivona prod",), "unrelated text", ("other query",))],
                "delete secret rivona prod",
                no_match,
            ),
            (
                "negation",
                [("target", ("check secret rivona prod",), "unrelated text", ("other query",))],
                "check secret rivona prod not",
                no_match,
            ),
            (
                "relevant-description",
                [("target", ("check network rivona prod",), "check secret rivona prod",
                  ("other query",))],
                "check secret rivona prod",
                result("matched", 1, [
                    item("target", 80, "description"),
                ]),
            ),
        )
        for label, entries, query, expected in cases:
            with self.subTest(case=label):
                check(entries, query, expected)

        multi = result("matched", 1, [
            item("multi", 99, "similar_trigger"),
        ])
        for label, triggers in (
            ("network-first", ("check network rivona prod", "check secret rivona in prod")),
            ("secret-first", ("check secret rivona in prod", "check network rivona prod")),
        ):
            with self.subTest(case=label):
                check(
                    [("multi", triggers, "unrelated text", ("other query",))],
                    "check secret rivona prod",
                    multi,
                )

        for label, entries, query in (
            (
                "query-side-empty",
                [("target", ("check secret rivona prod",), "unrelated text", ("other query",))],
                "check rivona prod",
            ),
            (
                "trigger-side-empty",
                [("target", ("check rivona prod",), "unrelated text", ("other query",))],
                "check secret rivona prod",
            ),
        ):
            with self.subTest(case=label):
                check(
                    entries, query,
                    result("matched", 1, [
                        item("target", 85, "similar_trigger"),
                    ]),
                )

        check(
            [("blocked", ("check secret rivona prod cluster namespace pod",),
              "unrelated text", ("check network rivona prod",))],
            "check secret rivona prod",
            no_match,
        )
        check(
            [("allowed", ("check secret rivona prod cluster namespace pod",),
              "unrelated text", ("other query",))],
            "check secret rivona prod",
            result("matched", 1, [
                item("allowed", 66, "similar_trigger"),
            ]),
        )

    def test_topic_relevance_preserves_ambiguous_and_top(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            skills = root / "skills"
            skills.mkdir()
            for name, env in (("precision-dev", "dev"), ("precision-prod", "prod")):
                directory = skills / name
                directory.mkdir()
                (directory / "SKILL.md").write_text(
                    fx.make_skill(
                        name, description="unrelated text",
                        triggers=(f"check secret rivona {env}",),
                        not_for=("other query",),
                    ),
                    encoding="utf-8",
                )
            expected = result("ambiguous", 2, [
                item("precision-dev", 85, "similar_trigger"),
                item("precision-prod", 85, "similar_trigger"),
            ])
            self.assert_success(
                ["--json", "-"], expected, root=root,
                stdin=b"check secret rivona",
            )
            self.assert_success(
                ["--json", "--top", "1", "check secret rivona"],
                result("ambiguous", 2, [
                    item("precision-dev", 85, "similar_trigger"),
                ]),
                root=root,
            )

    def test_topic_context_status_and_database_compatibility(self):
        def check(entries, query, expected, *, stdin=False):
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                skills = root / "skills"
                skills.mkdir()
                for name, triggers, description, not_for in entries:
                    directory = skills / name
                    directory.mkdir()
                    (directory / "SKILL.md").write_text(
                        fx.make_skill(
                            name, description=description,
                            triggers=triggers, not_for=not_for,
                        ),
                        encoding="utf-8",
                    )
                if stdin:
                    self.assert_success(
                        ["--json", "-"], expected, root=root,
                        stdin=query.encode("utf-8"),
                    )
                else:
                    self.assert_success(["--json", query], expected, root=root)

        no_match = result("no_match", 0, [])

        def single(trigger, description="unrelated text", not_for=("other query",)):
            return [("target", (trigger,), description, not_for)]

        cases = (
            (
                "en-cert-status-deployment-status",
                single("check deployment status nemora prod"),
                "check certificate status nemora prod",
                no_match,
                False,
            ),
            (
                "ru-cert-status-deployment-status",
                single("проверь статус деплоймента nemora prod"),
                "проверь статус сертификата nemora prod",
                no_match,
                False,
            ),
            (
                "en-database-postgres",
                single("check postgres nemora prod"),
                "check database nemora prod",
                result("matched", 1, [item("target", 75, "similar_trigger")]),
                False,
            ),
            (
                "ru-db-postgres-stdin",
                single("проверь постгрес nemora prod"),
                "проверь бд nemora prod",
                result("matched", 1, [item("target", 75, "similar_trigger")]),
                True,
            ),
            (
                "en-postgres-database",
                single("check db nemora prod"),
                "check postgresql nemora prod",
                result("matched", 1, [item("target", 75, "similar_trigger")]),
                False,
            ),
            (
                "en-status-prefix",
                single("check deployment status nemora prod"),
                "check state nemora prod",
                result("matched", 1, [item("target", 88, "similar_trigger")]),
                False,
            ),
            (
                "en-status-shared",
                single("check deployment status nemora prod"),
                "check status nemora prod",
                result("matched", 1, [item("target", 88, "similar_trigger")]),
                False,
            ),
            (
                "en-status-against-secret",
                single("check secret nemora prod"),
                "check status nemora prod",
                no_match,
                False,
            ),
            (
                "en-concrete-subject-with-status",
                single("check certificate status nemora prod cluster"),
                "check certificate status nemora prod",
                result("matched", 1, [item("target", 90, "similar_trigger")]),
                False,
            ),
            (
                "en-status-exact",
                single("check certificate status nemora prod"),
                "check certificate status nemora prod",
                result("matched", 1, [item("target", 100, "exact_trigger")]),
                False,
            ),
            (
                "en-other-service-status",
                single("check deployment status rivona prod"),
                "check certificate status rivona prod",
                no_match,
                False,
            ),
            (
                "description-status-mismatch",
                single(
                    "show logs pod",
                    description="check deployment status nemora prod",
                ),
                "check certificate status nemora prod",
                no_match,
                False,
            ),
            (
                "description-database-postgres",
                single(
                    "show logs pod",
                    description="check postgres nemora prod",
                ),
                "check database nemora prod",
                result("matched", 1, [item("target", 60, "description")]),
                False,
            ),
            (
                "database-status-postgres",
                single("check postgres status nemora prod"),
                "check database status nemora prod",
                result("matched", 1, [item("target", 80, "similar_trigger")]),
                False,
            ),
            (
                "database-different-env",
                single("check postgres nemora dev"),
                "check database nemora prod",
                no_match,
                False,
            ),
            (
                "database-different-identifier",
                single("check postgres rivona prod"),
                "check database nemora prod",
                no_match,
                False,
            ),
            (
                "database-negation",
                single("check postgres nemora prod"),
                "check database nemora prod not",
                no_match,
                False,
            ),
            (
                "database-incompatible-action",
                single("check postgres nemora prod"),
                "delete database nemora prod",
                no_match,
                False,
            ),
            (
                "database-below-threshold",
                single("check postgres nemora prod"),
                "check database nemora prod cluster namespace pod",
                no_match,
                False,
            ),
            (
                "blocked-not-for",
                single(
                    "check certificate status nemora prod cluster namespace pod",
                    not_for=("check deployment status nemora prod",),
                ),
                "check certificate status nemora prod",
                no_match,
                False,
            ),
            (
                "allowed-not-for",
                single(
                    "check certificate status nemora prod cluster namespace pod",
                ),
                "check certificate status nemora prod",
                result("matched", 1, [item("target", 71, "similar_trigger")]),
                False,
            ),
        )
        for label, entries, query, expected, stdin in cases:
            with self.subTest(case=label):
                check(entries, query, expected, stdin=stdin)

        multi = result("matched", 1, [
            item("multi", 90, "similar_trigger"),
        ])
        for label, triggers in (
            (
                "relevant-first",
                ("check certificate status nemora prod cluster",
                 "check deployment status nemora prod"),
            ),
            (
                "irrelevant-first",
                ("check deployment status nemora prod",
                 "check certificate status nemora prod cluster"),
            ),
        ):
            with self.subTest(case=label):
                check(
                    [("multi", triggers, "unrelated text", ("other query",))],
                    "check certificate status nemora prod",
                    multi,
                )

        check(
            [
                ("db-exact", ("check database nemora prod",), "unrelated text", ("other query",)),
                ("pg-similar", ("check postgres nemora prod",), "unrelated text", ("other query",)),
            ],
            "check database nemora prod",
            result("matched", 2, [
                item("db-exact", 100, "exact_trigger"),
                item("pg-similar", 75, "similar_trigger"),
            ]),
        )

    def test_m17_hundred_synthetic_skills(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            scale_fixture.build_project(root, 100, include_tools=False)
            started = time.monotonic()
            queries = []
            for index in (1, 50, 100):
                definition = scale_fixture._skill_definition(index)
                name = definition["name"]
                trigger = definition["triggers"][0]
                code, stdout, stderr = run_match(
                    root, ["--json", "--top", "100", trigger]
                )
                self.assertEqual(code, 0, stdout + stderr)
                payload = json.loads(stdout)
                self.assertEqual(payload["matches"][0]["name"], name)
                self.assertEqual(payload["matches"][0]["score"], 100)
                self.assertEqual(payload["matches"][0]["reason"], "exact_trigger")
                queries.append((trigger, stdout))
                code, text_stdout, text_stderr = run_match(
                    root, ["--top", "100", trigger]
                )
                self.assertEqual(code, 0, text_stdout + text_stderr)
                self.assertEqual(text_stdout, expected_text(payload))

                exclusion = definition["not_for"][0]
                code, excluded_stdout, stderr = run_match(
                    root, ["--json", "--top", "100", exclusion]
                )
                self.assertEqual(code, 0, excluded_stdout + stderr)
                excluded_payload = json.loads(excluded_stdout)
                self.assertNotIn(
                    name, [match["name"] for match in excluded_payload["matches"]]
                )
            code, stdout, stderr = run_match(
                root, ["--json", "--top", "100", "zzzz qqqq xxxx"]
            )
            self.assertEqual(code, 0, stdout + stderr)
            unknown = json.loads(stdout)
            self.assertEqual(unknown, result("no_match", 0, []))

            for trigger, previous in queries:
                code, stdout, stderr = run_match(
                    root, ["--json", "--top", "100", trigger]
                )
                self.assertEqual(code, 0, stdout + stderr)
                self.assertEqual(stdout, previous)
            elapsed = time.monotonic() - started
            print(f"match scale 100: 13 runs in {elapsed:.3f}s")
            self.assertGreater(elapsed, 0)


if __name__ == "__main__":
    unittest.main()
