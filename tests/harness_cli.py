"""Run the same CLI tests against Go (check) or Python (tools/check.py)."""
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = {
    "check": "check.py",
    "conflicts": "conflicts.py",
    "validate": "validate_skills.py",
    "diff": "diff_skills.py",
    "match": "match_skills.py",
    "log": "log_run.py",
    "report": "runs_report.py",
    "brief": "revise_brief.py",
}


def cli(command, root=ROOT):
    binary = os.environ.get("SKILL_HARNESS_TEST_BIN")
    if binary:
        return [binary, command, "--root", str(root)]
    return [sys.executable, "-B", str(root / "tools" / SCRIPTS[command])]
