import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "skills" / "example-check-image-tag" / "scripts" / "check_image_tag.py"
DIGEST = "sha256:" + "a" * 64
WEB = "registry.example.invalid/team/web:1.2.3"
SIDECAR = "registry.example.invalid/team/sidecar:2.0.0"

BASE = """apiVersion: apps/v1
kind: Deployment
metadata:
  name: demo-api
  namespace: training
spec:
  template:
    spec:
      containers:
        - name: web
          image: registry.example.invalid/team/web:1.2.3
        - name: sidecar
          image: registry.example.invalid/team/sidecar:2.0.0
"""


def run(raw, *extra, namespace="training"):
    command = [
        sys.executable,
        "-I",
        str(SCRIPT),
        "--namespace",
        namespace,
        "--workload",
        "demo-api",
        *extra,
    ]
    return subprocess.run(command, input=raw, text=True, capture_output=True, timeout=60)


class CheckImageTagTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            import yaml  # noqa: F401
        except ImportError:
            raise unittest.SkipTest("нужен PyYAML")

    def assert_result(self, proc, code, text):
        self.assertEqual(proc.returncode, code, proc.stdout + proc.stderr)
        self.assertEqual(proc.stderr, "")
        self.assertEqual(len(proc.stdout.splitlines()), 1, proc.stdout)
        self.assertIn(text, proc.stdout)
        self.assertNotIn("FAKE_MARKER", proc.stdout)
        self.assertNotIn("registry.example.invalid", proc.stdout)

    def test_explicit_tags_ok(self):
        self.assert_result(run(BASE), 0, "OK")

    def test_missing_tag_is_violation(self):
        raw = BASE.replace(WEB, "registry.example.invalid/team/web")
        self.assert_result(run(raw), 1, "web: тег не задан")

    def test_sidecar_missing_tag(self):
        raw = BASE.replace(SIDECAR, "registry.example.invalid/team/sidecar")
        self.assert_result(run(raw), 1, "sidecar: тег не задан")

    def test_latest_is_violation(self):
        raw = BASE.replace(WEB, "registry.example.invalid/team/web:latest")
        self.assert_result(run(raw), 1, "web: тег latest")

    def test_digest_without_tag_ok(self):
        raw = BASE.replace(WEB, "registry.example.invalid/team/web@" + DIGEST)
        self.assert_result(run(raw), 0, "OK")

    def test_tag_and_digest_ok(self):
        raw = BASE.replace(WEB, "registry.example.invalid/team/web:1.2.3@" + DIGEST)
        self.assert_result(run(raw), 0, "OK")

    def test_registry_port_without_tag(self):
        raw = BASE.replace(WEB, "registry.example.invalid:5000/team/web")
        self.assert_result(run(raw), 1, "web: тег не задан")

    def test_registry_port_with_tag_ok(self):
        raw = BASE.replace(WEB, "registry.example.invalid:5000/team/web:1.2.3")
        self.assert_result(run(raw), 0, "OK")

    def test_init_container_is_checked(self):
        raw = BASE.replace(
            "      containers:\n",
            "      initContainers:\n"
            "        - name: setup\n"
            "          image: registry.example.invalid/team/setup:latest\n"
            "      containers:\n",
        )
        self.assert_result(run(raw), 1, "setup: тег latest")

    def test_container_filter(self):
        raw = BASE.replace(SIDECAR, "registry.example.invalid/team/sidecar:latest")
        self.assert_result(run(raw, "--container", "web"), 0, "OK")

    def test_container_not_found(self):
        self.assert_result(run(BASE, "--container", "db"), 2, "контейнер не найден")

    def test_wrong_namespace(self):
        self.assert_result(run(BASE, namespace="other"), 2, "объект не найден")

    def test_namespace_from_argument_when_absent(self):
        raw = BASE.replace("  namespace: training\n", "")
        self.assert_result(run(raw), 0, "OK")

    def test_duplicate_workload(self):
        self.assert_result(run(BASE + "\n---\n" + BASE), 2, "несколько раз")

    def test_list_kind(self):
        raw = "apiVersion: v1\nkind: List\nitems: []\n"
        self.assert_result(run(raw), 2, "List is not supported")

    def test_broken_yaml(self):
        self.assert_result(run("kind: [FAKE_MARKER\n"), 2, "invalid or ambiguous YAML")

    def test_duplicate_key(self):
        raw = BASE.replace("  name: demo-api\n", "  name: demo-api\n  name: demo-api-2\n")
        self.assert_result(run(raw), 2, "invalid or ambiguous YAML")

    def test_secret_is_not_printed(self):
        raw = BASE + (
            "\n---\napiVersion: v1\nkind: Secret\nmetadata:\n"
            "  name: creds\n  namespace: training\nstringData:\n  key: FAKE_MARKER\n"
        )
        self.assert_result(run(raw), 0, "OK")

    def test_empty_input(self):
        self.assert_result(run(""), 2, "объект не найден")

    def test_unsupported_kind(self):
        raw = BASE.replace("kind: Deployment", "kind: Job")
        self.assert_result(run(raw), 2, "объект не найден")

    def test_invalid_digest(self):
        raw = BASE.replace(WEB, "registry.example.invalid/team/web@sha256:zz")
        self.assert_result(run(raw), 2, "некорректный дайджест")

    def test_truncated_digest(self):
        self.assert_result(run(BASE.replace(WEB, WEB + "@" + DIGEST[:-1])), 2, "дайджест")

    def test_duplicate_container(self):
        self.assert_result(run(BASE.replace("name: sidecar", "name: web"), "--container", "web"), 2, "UNKNOWN")

    def test_invalid_arguments_are_one_line(self):
        proc = subprocess.run([sys.executable, "-I", str(SCRIPT), "--workload", "demo-api"],
                              input=BASE, text=True, capture_output=True, timeout=60)
        self.assert_result(proc, 2, "UNKNOWN")

    def test_multiline_name_cannot_change_output(self):
        raw = BASE.replace("name: web", 'name: "web\\nFAKE_MARKER"').replace(WEB, "web:latest")
        self.assert_result(run(raw), 2, "UNKNOWN")

    def test_missing_image_field(self):
        raw = BASE.replace("          image: " + WEB + "\n", "")
        self.assert_result(run(raw), 2, "нет строки image")

    def test_custom_forbidden_tag(self):
        raw = BASE.replace(WEB, "registry.example.invalid/team/web:dev")
        self.assert_result(run(raw), 0, "OK")
        self.assert_result(run(raw, "--forbidden", "dev"), 1, "web: тег dev")


if __name__ == "__main__":
    unittest.main()
