#!/usr/bin/env python3
"""Сводка по журналу прогонов: пригодность скиллов.

Коды возврата:
  0 — отчёт построен;
  1 — в журнале есть недействительные записи;
  2 — сбой запуска.
"""
import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

from runlog import read_journal

ROOT = Path(__file__).resolve().parent.parent


def known_skills(skills_dir):
    if not skills_dir.is_dir():
        return set()
    return {
        item.name
        for item in skills_dir.iterdir()
        if item.is_dir() and not item.name.startswith((".", "_"))
    }


def collect(records, window, threshold):
    """Считает показатели по каждому скиллу."""
    stats = {}
    for record in records:
        item = stats.setdefault(
            record["skill"],
            {
                "runs": 0,
                "ok": 0,
                "rejected": 0,
                "needs-data": 0,
                "aborted": 0,
                "first_try": 0,
                "overrides": 0,
                "history": [],
            },
        )
        item["runs"] += 1
        item[record["verdict"]] += 1
        if record["verdict"] == "ok" and record["iterations"] == 1:
            item["first_try"] += 1
        if record["human_override"]:
            item["overrides"] += 1
        item["history"].append((datetime.fromisoformat(record["ts"]), record["verdict"] == "ok"))

    result = {}
    for name, item in stats.items():
        history = sorted(item["history"], key=lambda pair: pair[0])
        recent = history[-window:]
        recent_rate = sum(1 for _, ok in recent if ok) / len(recent)
        result[name] = {
            "runs": item["runs"],
            "ok": item["ok"],
            "rejected": item["rejected"],
            "needs-data": item["needs-data"],
            "aborted": item["aborted"],
            "first_try": item["first_try"],
            "first_try_rate": round(item["first_try"] / item["runs"], 3),
            "overrides": item["overrides"],
            "last": history[-1][0].date().isoformat(),
            "recent_ok_rate": round(recent_rate, 3),
            "degrading": len(history) >= window and recent_rate < threshold,
        }
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--journal", default=str(ROOT / "runs" / "runs.jsonl"))
    parser.add_argument("--skills-dir", default=str(ROOT / "skills"))
    parser.add_argument("--window", type=int, default=5, help="сколько последних прогонов смотреть")
    parser.add_argument("--threshold", type=float, default=0.6, help="доля успешных прогонов, ниже которой скилл считается деградирующим")
    parser.add_argument("--json", action="store_true", help="вывести отчёт в JSON")
    args = parser.parse_args(argv)

    if args.window < 1:
        print("ERROR: --window должен быть не меньше 1")
        return 2

    journal = Path(args.journal)
    if not journal.is_file():
        print(f"Журнал не найден: {journal}")
        print("Записей нет. Добавь первую запись через tools/log_run.py.")
        return 0

    try:
        rows = read_journal(journal)
    except OSError as exc:
        print(f"ERROR: журнал не читается: {exc}")
        return 2

    records = [record for _, record, error in rows if error is None]
    invalid = [(number, error) for number, _, error in rows if error is not None]
    stats = collect(records, args.window, args.threshold)
    known = known_skills(Path(args.skills_dir))
    unused = sorted(known - set(stats))
    unknown = sorted(set(stats) - known) if known else []

    if args.json:
        payload = {
            "journal": str(journal),
            "records": len(records),
            "invalid": [{"line": number, "error": error} for number, error in invalid],
            "skills": stats,
            "unused": unused,
            "unknown": unknown,
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 1 if invalid else 0

    print(f"Журнал: {journal}")
    print(f"Записей: {len(records)}, недействительных: {len(invalid)}")
    print()
    if stats:
        header = f"{'Скилл':<28}{'Прогонов':>9}{'ok':>5}{'откл':>6}{'нужны данные':>13}{'срыв':>6}{'с 1-й попытки':>14}{'переопр.':>10}{'последний':>12}"
        print(header)
        for name in sorted(stats):
            item = stats[name]
            row = (
                f"{name:<28}{item['runs']:>9}{item['ok']:>5}{item['rejected']:>6}"
                f"{item['needs-data']:>13}{item['aborted']:>6}"
                f"{round(item['first_try_rate'] * 100):>13}%{item['overrides']:>10}{item['last']:>12}"
            )
            print(row)
    else:
        print("Действительных записей нет.")

    notes = []
    for name in sorted(stats):
        item = stats[name]
        if item["degrading"]:
            notes.append(
                f"{name}: деградирует — из последних {args.window} прогонов успешных "
                f"{round(item['recent_ok_rate'] * 100)}% при пороге {round(args.threshold * 100)}%"
            )
    for name in unknown:
        notes.append(f"{name}: есть в журнале, но нет в каталоге скиллов")
    for name in unused:
        notes.append(f"{name}: ни одного прогона")
    if notes:
        print()
        print("Замечания:")
        for note in notes:
            print(f"- {note}")

    if invalid:
        print()
        print("Недействительные записи:")
        for number, error in invalid:
            print(f"- строка {number}: {error}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
