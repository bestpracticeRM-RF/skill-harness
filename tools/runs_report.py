#!/usr/bin/env python3
"""Отчёт по версиям скиллов. Коды 0 — успех, 1 — неверные записи, 2 — ошибка запуска."""
import argparse
from collections import Counter, defaultdict
from datetime import datetime
import json
from pathlib import Path
import sys

from runlog import RUN_KINDS, read_journal

ROOT = Path(__file__).resolve().parent.parent


def known_skills(skills_dir):
    if not skills_dir.is_dir():
        return set()
    return {
        item.name for item in skills_dir.iterdir()
        if not item.name.startswith((".", "_")) and (item / "SKILL.md").is_file()
    }


def summarize(records, window, threshold):
    ordered = sorted(records, key=lambda row: datetime.fromisoformat(row["ts"]))
    outcomes = Counter(row["verdict"] for row in ordered)
    evaluated = [row for row in ordered if row["verdict"] in ("ok", "rejected")]
    first = sum(row["verdict"] == "ok" and row["iterations"] == 1 for row in evaluated)
    recent = evaluated[-window:]
    rate = sum(row["verdict"] == "ok" for row in recent) / len(recent) if recent else None
    return {
        "version": ordered[0]["version"],
        "runs": len(ordered),
        "evaluated": len(evaluated),
        "ok": outcomes["ok"],
        "rejected": outcomes["rejected"],
        "needs-data": outcomes["needs-data"],
        "aborted": outcomes["aborted"],
        "first_try": first,
        "first_try_rate": round(first / len(evaluated), 3) if evaluated else None,
        "overrides": sum(row["human_override"] for row in ordered),
        "last": datetime.fromisoformat(ordered[-1]["ts"]).date().isoformat(),
        "recent_ok_rate": round(rate, 3) if recent else None,
        "degrading": len(recent) == window and rate < threshold,
        "failure_classes": dict(Counter(row["failure_class"] for row in ordered
                                        if row["verdict"] == "rejected")),
    }


def collect(records, window, threshold):
    """Вызывающий код выбирает один вид прогона. Каждая версия имеет своё окно."""
    groups = defaultdict(list)
    for row in records:
        groups[row["skill"], row["version"]].append(row)
    result = {}
    for (skill, version), rows in sorted(groups.items()):
        result.setdefault(skill, {})[version] = summarize(rows, window, threshold)
    return result


def print_report(payload, window):
    print(f"Журнал: {payload['journal']}")
    print(f"Тип: {payload['run_kind']}. Записей: {payload['records']}, "
          f"недействительных: {len(payload['invalid'])}")
    if not payload["versions"]:
        print("Записей для выбранного типа нет.")
    for name, versions in payload["versions"].items():
        for version, item in versions.items():
            first = item["first_try_rate"]
            percent = f"{first:.0%}" if first is not None else "—"
            print(f"{name} v{version} | прогонов {item['runs']} | ok {item['ok']} | "
                  f"отклонено {item['rejected']} | нужны данные {item['needs-data']} | "
                  f"прервано {item['aborted']} | с первой попытки {percent} | "
                  f"решений человека {item['overrides']} | {item['last']}")
            if item["evaluated"] < window:
                print(f"  недостаточно данных для оценки ({item['evaluated']}/{window})")
            elif item["degrading"]:
                print(f"  деградирует — за последние {window} оценок успех {item['recent_ok_rate']:.0%}")
            if item["failure_classes"]:
                print("  причины отклонений — " + ", ".join(
                    f"{code} × {count}" for code, count in sorted(item["failure_classes"].items())))
    for name in payload["unknown"]:
        print(f"- {name}: есть в журнале, но нет в каталоге скиллов")
    for name in payload["unused"]:
        print(f"- {name}: ни одного прогона выбранного типа")
    for issue in payload["invalid"]:
        print(f"- строка {issue['line']}: {issue['error']}")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--journal", default=str(ROOT / "runs" / "runs.jsonl"))
    parser.add_argument("--skills-dir", default=str(ROOT / "skills"))
    parser.add_argument("--run-kind", choices=RUN_KINDS, default="real")
    parser.add_argument("--window", type=int, default=5, help="сколько последних оценок смотреть")
    parser.add_argument("--threshold", type=float, default=0.6, help="минимальная доля успешных оценок")
    parser.add_argument("--json", action="store_true", help="вывести отчёт в JSON")
    args = parser.parse_args(argv)
    if args.window < 1 or not 0 <= args.threshold <= 1:
        parser.error("--window должен быть от 1, --threshold от 0 до 1")

    journal = Path(args.journal)
    try:
        known = known_skills(Path(args.skills_dir))
        if not journal.exists() and not args.json:
            print(f"Журнал не найден: {journal}")
        rows = read_journal(journal) if journal.exists() else []
    except (OSError, UnicodeError) as exc:
        print(f"ERROR: журнал или каталог скиллов не читается ({type(exc).__name__})", file=sys.stderr)
        return 2

    records = [row for _, row, err in rows if not err and row["run_kind"] == args.run_kind]
    invalid = [{"line": n, "error": err} for n, _, err in rows if err]
    versions = collect(records, args.window, args.threshold)
    payload = {
        "journal": str(journal),
        "run_kind": args.run_kind,
        "records": len(records),
        "invalid": invalid,
        "versions": versions,
        # Keep the original single-version lookup for existing JSON consumers.
        "skills": {name: items[max(items)] for name, items in versions.items()},
        "unused": sorted(known - set(versions)),
        "unknown": sorted(set(versions) - known),
    }
    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print_report(payload, args.window)
    return 1 if invalid else 0


if __name__ == "__main__":
    sys.exit(main())
