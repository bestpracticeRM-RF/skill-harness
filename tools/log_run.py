#!/usr/bin/env python3
"""Добавляет одну запись о прогоне скилла в журнал.

Коды возврата:
  0 — запись добавлена;
  2 — запись отклонена или скилл не найден.
"""
import argparse
import re
import sys
from datetime import datetime
from pathlib import Path

from runlog import VERDICTS, append_record, validate_record

ROOT = Path(__file__).resolve().parent.parent
VERSION_RE = re.compile(r"^version:\s*(\d+)\s*$", re.MULTILINE)


def read_version(skill_file):
    """Берёт версию из front-matter, не разбирая YAML целиком."""
    text = skill_file.read_text(encoding="utf-8")
    if not text.startswith("---"):
        raise ValueError("front-matter не найден")
    end = text.find("\n---", 3)
    if end == -1:
        raise ValueError("front-matter не закрыт")
    match = VERSION_RE.search(text[:end])
    if not match:
        raise ValueError("в front-matter нет поля version")
    return int(match.group(1))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--journal", default=str(ROOT / "runs" / "runs.jsonl"))
    parser.add_argument("--skills-dir", default=str(ROOT / "skills"))
    parser.add_argument("--skill", required=True)
    parser.add_argument("--request", required=True)
    parser.add_argument("--version", type=int)
    parser.add_argument("--branch")
    parser.add_argument("--exit-code", type=int)
    parser.add_argument("--verdict", required=True, choices=VERDICTS)
    parser.add_argument("--reviewer")
    parser.add_argument("--iterations", type=int, default=1)
    parser.add_argument("--human-override", action="store_true")
    parser.add_argument("--notes")
    args = parser.parse_args(argv)

    skill_file = Path(args.skills_dir) / args.skill / "SKILL.md"
    if not skill_file.is_file():
        print(f"ERROR: скилла {args.skill} нет в {args.skills_dir}")
        return 2

    version = args.version
    if version is None:
        try:
            version = read_version(skill_file)
        except (OSError, UnicodeDecodeError, ValueError) as exc:
            print(f"ERROR: не удалось прочитать версию скилла: {exc}")
            return 2

    record = {
        "ts": datetime.now().astimezone().isoformat(timespec="seconds"),
        "skill": args.skill,
        "version": version,
        "request": args.request,
        "branch": args.branch,
        "exit_code": args.exit_code,
        "verdict": args.verdict,
        "reviewer": args.reviewer,
        "iterations": args.iterations,
        "human_override": args.human_override,
        "notes": args.notes,
    }
    try:
        record = validate_record(record)
    except ValueError as exc:
        print(f"ERROR: запись отклонена: {exc}")
        return 2

    journal = Path(args.journal)
    append_record(journal, record)
    print(f"Запись добавлена: {journal}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
