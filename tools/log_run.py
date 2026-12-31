#!/usr/bin/env python3
"""Добавляет одну запись о прогоне скилла в журнал.

Коды возврата:
  0 — запись добавлена;
  2 — запись отклонена или скилл не найден.
"""
import argparse
import sys
from datetime import datetime
from pathlib import Path

from runlog import FAILURE_CLASSES, RUN_KINDS, SKILL_RE, VERDICTS, append_record
from version_limit import valid_version
import validate_skills
from validate_skills import parse_front_matter

ROOT = Path(__file__).resolve().parent.parent


def read_version(skill_file):
    data, _, error = parse_front_matter(skill_file.read_text(encoding="utf-8"))
    if error:
        raise ValueError(error)
    if data.get("name") != skill_file.parent.name:
        raise ValueError("поле name не совпадает с каталогом")
    version = data.get("version")
    if not valid_version(version):
        raise ValueError("нужна целочисленная версия от 1")
    return version


def find_skill(directory, name):
    if not SKILL_RE.fullmatch(name) or len(name) > 64:
        raise ValueError("нужно имя скилла без пути")
    path = Path(directory) / name / "SKILL.md"
    if path.parent.is_symlink() or path.is_symlink() or not path.is_file():
        raise ValueError("скилла нет в выбранном каталоге или указан симлинк")
    return path


def main(argv=None):
    if validate_skills.yaml is None:
        print("ERROR: нужен PyYAML (pip install -r requirements.txt)")
        return 2
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--journal", default=str(ROOT / "runs" / "runs.jsonl"))
    parser.add_argument("--skills-dir", default=str(ROOT / "skills"))
    parser.add_argument("--skill", required=True)
    parser.add_argument("--request", required=True)
    parser.add_argument("--version", type=int)
    parser.add_argument("--branch")
    parser.add_argument("--exit-code", type=int)
    parser.add_argument("--verdict", required=True, choices=VERDICTS)
    parser.add_argument("--run-kind", choices=RUN_KINDS, default="real")
    parser.add_argument("--failure-class", choices=FAILURE_CLASSES)
    parser.add_argument("--reviewer")
    parser.add_argument("--iterations", type=int, default=1)
    parser.add_argument("--human-override", action="store_true")
    parser.add_argument("--notes")
    args = parser.parse_args(argv)

    try:
        skill_file = find_skill(args.skills_dir, args.skill)
        version = read_version(skill_file) if args.version is None else args.version
    except (OSError, ValueError) as exc:
        print(f"ERROR: {exc}")
        return 2

    record = {
        "ts": datetime.now().astimezone().isoformat(timespec="seconds"),
        "skill": args.skill,
        "version": version,
        "request": args.request,
        "branch": args.branch,
        "exit_code": args.exit_code,
        "verdict": args.verdict,
        "run_kind": args.run_kind,
        "failure_class": args.failure_class,
        "reviewer": args.reviewer,
        "iterations": args.iterations,
        "human_override": args.human_override,
        "notes": args.notes,
    }
    journal = Path(args.journal)
    try:
        append_record(journal, record)
    except (OSError, ValueError) as exc:
        print(f"ERROR: запись отклонена: {exc}")
        return 2

    print(f"Запись добавлена: {journal}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
