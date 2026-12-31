#!/usr/bin/env python3
"""Собирает локальное задание на ревью текущей версии без текста из журнала."""
import argparse
from collections import Counter
from pathlib import Path
import sys

from log_run import find_skill, read_version
from runlog import read_journal
from runs_report import known_skills
import validate_skills
from validate_skills import ROOT, Problems, validate_regress


def main(argv=None):
    if validate_skills.yaml is None:
        print("ERROR: нужен PyYAML (pip install -r requirements.txt)")
        return 2
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--skill", required=True)
    parser.add_argument("--skills-dir", type=Path, default=ROOT / "skills")
    parser.add_argument("--regress", type=Path, default=ROOT / "kit" / "REGRESS.md")
    parser.add_argument("--journal", type=Path, default=ROOT / "runs" / "runs.jsonl")
    args = parser.parse_args(argv)
    try:
        version = read_version(find_skill(args.skills_dir, args.skill))
        cases = []
        problems = Problems()
        validate_regress(args.regress, known_skills(args.skills_dir), problems, cases)
        if any(level == "ERROR" for level, _, _ in problems.items):
            print("ERROR: проверь таблицу случаев через validate_skills.py --strict", file=sys.stderr)
            return 1
        rows = read_journal(args.journal) if args.journal.exists() else []
    except ValueError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    except OSError as exc:
        print(f"ERROR: не удалось прочитать данные ({type(exc).__name__})", file=sys.stderr)
        return 2

    selected = []
    for line, row, error in rows:
        if error:
            print(f"ERROR: строка журнала {line} недействительна", file=sys.stderr)
            return 1
        if row["skill"] == args.skill and row["version"] == version and row["run_kind"] == "real":
            selected.append((line, row))

    print(f"# Пересмотр {args.skill} v{version}")
    print(f"Открой skills/{args.skill}/SKILL.md и kit/REVISE.md.")
    outcomes = Counter(row["verdict"] for _, row in selected)
    print(f"Рабочих прогонов этой версии — {len(selected)}.")
    for verdict, count in sorted(outcomes.items()):
        print(f"- {verdict} x {count}")
    for line, row in selected:
        if row["verdict"] == "rejected":
            print(f"- Строка {line}, причина {row['failure_class']}, попыток {row['iterations']}.")
    print("## Активные случаи в таблице регрессий")
    for case in cases:
        if case["skill"] == args.skill:
            kind = case["kind"] or "вид не указан"
            print(f"- {case['id']} ({kind}, {case['test']})")
    if not outcomes["rejected"]:
        print("Отклонений нет. Данных для изменения инструкции недостаточно.")
    else:
        print("Сверь замечания с результатами ревью. Отдели дефект инструкции от ошибок исполнения.")
        print("Для подтверждённого дефекта предложи минимальный патч и тест, который воспроизводит сбой.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
