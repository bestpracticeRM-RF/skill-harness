#!/usr/bin/env python3
"""Масштабные функциональные проверки и замеры производительности.

Запускается явно из Makefile (make test-scale, make benchmark) и не входит в
обычное unittest discovery. Синтетические данные создаются только во временных
каталогах; рабочие skills/, kit/REGRESS.md и runs/runs.jsonl не изменяются.
"""
import argparse
from collections import Counter
from datetime import datetime
import json
import os
from pathlib import Path
import re
import shutil
import statistics
import subprocess
import sys
import time

import yaml

from scale_fixture import (
    SUPPORTED_SIZES,
    synthetic_project,
    skill_name,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
COMMAND_SCRIPTS = {
    "validate": "validate_skills.py",
    "conflicts": "conflicts.py",
    "check": "check.py",
    "brief": "revise_brief.py",
    "report": "runs_report.py",
}
TEST_COUNTS = {"go": "Go", "python": "Python"}
NO_TIMING_RE = re.compile(r"in \d+(?:\.\d+)?s")


class Implementation:
    def __init__(self, name, project, go_binary):
        self.name = name
        self.project = project
        self.go_binary = Path(go_binary)
        self.env = dict(os.environ)
        self.env["PYTHON"] = sys.executable
        self.env["PYTHONDONTWRITEBYTECODE"] = "1"
        self.env["PYTHONIOENCODING"] = "utf-8"
        self.env["PYTHONUTF8"] = "1"

    def command(self, command, *args):
        if self.name == "go":
            return [str(self.go_binary), command, "--root", str(self.project.root), *args]
        script = self.project.python_tools / COMMAND_SCRIPTS[command]
        return [sys.executable, "-B", str(script), *args]

    def run(self, command, *args, timeout=180):
        return subprocess.run(
            self.command(command, *args),
            cwd=self.project.root,
            text=True,
            encoding="utf-8",
            errors="replace",
            capture_output=True,
            timeout=timeout,
            env=self.env,
        )


def both_impls(project, go_binary):
    return {
        "go": Implementation("go", project, go_binary),
        "python": Implementation("python", project, go_binary),
    }


def require(condition, message):
    if not condition:
        raise AssertionError(message)


def run_ok(impl, command, *args):
    proc = impl.run(command, *args)
    require(proc.returncode == 0,
            f"{impl.name} {command} {args}: код {proc.returncode}\n{proc.stdout}\n{proc.stderr}")
    return proc


def run_rc(impl, command, expected, *args):
    proc = impl.run(command, *args)
    require(proc.returncode == expected,
            f"{impl.name} {command} {args}: ожидался код {expected}, получен {proc.returncode}\n"
            f"{proc.stdout}\n{proc.stderr}")
    return proc


def normalized_output(text):
    return NO_TIMING_RE.sub("in Xs", text)


def load_frontmatter(path):
    lines = path.read_text(encoding="utf-8").splitlines()
    require(lines and lines[0].strip() == "---", f"нет front-matter: {path}")
    for index in range(1, len(lines)):
        if lines[index].strip() == "---":
            data = yaml.safe_load("\n".join(lines[1:index]))
            require(isinstance(data, dict), f"front-matter не словарь: {path}")
            return data, "\n".join(lines[index + 1:])
    raise AssertionError(f"front-matter не закрыт: {path}")


def set_list_field(project, name, field, values):
    path = project.skills_dir / name / "SKILL.md"
    text = path.read_text(encoding="utf-8")
    pattern = rf"(?m)^{re.escape(field)}:\n(?:  - [^\n]*\n)+"
    if values:
        replacement = f"{field}:\n" + "".join(
            f"  - {json.dumps(value, ensure_ascii=False)}\n" for value in values
        )
    else:
        replacement = f"{field}: []\n"
    new_text, count = re.subn(pattern, lambda _match: replacement, text, count=1)
    require(count == 1, f"не найдено поле {field} у {name}")
    path.write_text(new_text, encoding="utf-8")


def remove_field(project, name, field):
    path = project.skills_dir / name / "SKILL.md"
    text = path.read_text(encoding="utf-8")
    new_text, count = re.subn(
        rf"(?m)^{re.escape(field)}:\n(?:  - [^\n]*\n)+", "", text, count=1
    )
    require(count == 1, f"не найдено поле {field} у {name}")
    path.write_text(new_text, encoding="utf-8")


def regress_lines(project):
    return project.regress_path.read_text(encoding="utf-8").splitlines()


def regress_cells(line):
    return [cell.strip() for cell in line.strip()[1:].removesuffix("|").split("|")]


def regress_rows(project):
    return [regress_cells(line) for line in regress_lines(project) if line.strip().startswith("| R-")]


def active_cases_for(project, skill):
    result = []
    for cells in regress_rows(project):
        if cells[1] == skill and cells[6] == "активен":
            result.append((cells[0], cells[7], cells[8]))
    return result


def skill_trigger_count(project):
    total = 0
    for directory in sorted(project.skills_dir.iterdir()):
        if directory.is_dir():
            data, _ = load_frontmatter(directory / "SKILL.md")
            total += len(data["triggers"])
    return total


# ---------------------------------------------------------------------------
# S01-S12


def scenario_s01(go_binary):
    details = []
    for count in SUPPORTED_SIZES:
        with synthetic_project(count) as project:
            dirs = sorted(p for p in project.skills_dir.iterdir() if p.is_dir())
            require(len(dirs) == count, f"S01: скиллов {len(dirs)}, ожидалось {count}")
            triggers = 0
            not_for = 0
            seen_triggers = set()
            names = []
            for directory in dirs:
                data, body = load_frontmatter(directory / "SKILL.md")
                name = directory.name
                names.append(name)
                require(data["name"] == name, f"S01: name не совпадает с каталогом {name}")
                for field in ("description", "version", "effects", "allowed_tools", "inputs",
                              "outputs", "stop_conditions", "forbidden", "triggers", "not_for"):
                    require(field in data, f"S01: у {name} нет поля {field}")
                require(data["version"] == 1 and data["effects"] == "none", f"S01: контракт {name}")
                require(data["allowed_tools"] == ["read"], f"S01: инструменты {name}")
                require(len(data["triggers"]) >= 3, f"S01: мало triggers у {name}")
                require(len(data["not_for"]) >= 2, f"S01: мало not_for у {name}")
                require("# " in body, f"S01: нет заголовка в теле {name}")
                normalized = {" ".join(x.split()).casefold() for x in data["triggers"]}
                require(len(normalized) == len(data["triggers"]), f"S01: повторы triggers у {name}")
                require(not (normalized & {" ".join(x.split()).casefold() for x in data["not_for"]}),
                        f"S01: triggers пересекает not_for у {name}")
                require(not (seen_triggers & normalized), f"S01: общий trigger у {name}")
                seen_triggers |= normalized
                triggers += len(data["triggers"])
                not_for += len(data["not_for"])
            rows = regress_rows(project)
            require(len(rows) == count * 5,
                    f"S01: регрессий {len(rows)}, ожидалось {count * 5}")
            ids = [row[0] for row in rows]
            require(len(set(ids)) == len(ids), "S01: повторы ID регрессий")
            by_skill = {}
            for row in rows:
                require(row[6] == "активен", f"S01: не активен {row[0]}")
                require(row[1] in names, f"S01: неизвестный скилл в {row[0]}")
                require(all(row[i] for i in (0, 1, 2, 3, 4, 5, 6, 7, 8)), f"S01: пустая ячейка {row[0]}")
                by_skill.setdefault(row[1], []).append(row[7])
                if row[7] in ("выбор", "контрпример"):
                    require(row[8] == "вручную", f"S01: {row[0]} должен быть ручным")
                else:
                    require(row[8] != "вручную", f"S01: {row[0]} должен ссылаться на unittest")
            require(len(by_skill) == count, "S01: в регрессиях не все скиллы")
            for name in names:
                require(set(by_skill[name]) == {"успех", "отказ", "нет данных", "выбор", "контрпример"},
                        f"S01: не все виды случаев у {name}")
            impls = both_impls(project, go_binary)
            results = {}
            for label, impl in impls.items():
                val = run_ok(impl, "validate", "--strict")
                conf = run_ok(impl, "conflicts")
                check = run_ok(impl, "check")
                require("ошибок: 0" in val.stdout and "предупреждений: 0" in val.stdout,
                        f"S01 {label} validate: {val.stdout}")
                require("ошибок: 0" in conf.stdout and "предупреждений: 0" in conf.stdout,
                        f"S01 {label} conflicts: {conf.stdout}")
                results[label] = (val, conf, check)
            require(results["go"][0].stdout == results["python"][0].stdout,
                    "S01: validate Go и Python различаются")
            require(results["go"][1].stdout == results["python"][1].stdout,
                    "S01: conflicts Go и Python различаются")
            require(normalized_output(results["go"][2].stdout) == normalized_output(results["python"][2].stdout),
                    "S01: check Go и Python различаются")
            review_count = sum(1 for line in results["go"][1].stdout.splitlines() if line.startswith("REVIEW "))
            details.append(f"{count}: triggers={triggers}, not_for={not_for}, regressions={len(rows)}, REVIEW={review_count}")
    return "; ".join(details)


def scenario_s02(go_binary):
    with synthetic_project(2) as project:
        data1, _ = load_frontmatter(project.skills_dir / "synthetic-skill-001" / "SKILL.md")
        data2, _ = load_frontmatter(project.skills_dir / "synthetic-skill-002" / "SKILL.md")
        common = data1["triggers"][0]
        set_list_field(project, "synthetic-skill-002", "triggers", [common] + data2["triggers"][1:])
        for label, impl in both_impls(project, go_binary).items():
            for command in ("conflicts", "validate"):
                proc = run_rc(impl, command, 1, *(() if command == "conflicts" else ("--strict",)))
                errors = [line for line in proc.stdout.splitlines() if "общий триггер" in line]
                require(len(errors) == 1, f"S02 {label} {command}: {proc.stdout}")
                require("synthetic-skill-001" in errors[0] and "synthetic-skill-002" in errors[0],
                        f"S02 {label} {command}: нет имён скиллов: {errors[0]}")
                require(common in errors[0], f"S02 {label} {command}: нет фразы: {errors[0]}")
            check = run_rc(impl, "check", 1)
            require(common in check.stdout and "synthetic-skill-001" in check.stdout,
                    f"S02 {label} check: {check.stdout}")
        go = both_impls(project, go_binary)["go"]
        py = both_impls(project, go_binary)["python"]
        for command in ("conflicts", "validate"):
            args = () if command == "conflicts" else ("--strict",)
            require(go.run(command, *args).stdout == py.run(command, *args).stdout,
                    f"S02: вывод {command} Go и Python различается")
    return "точный конфликт: ERROR, код 1, указаны оба скилла"


def scenario_s03(go_binary):
    with synthetic_project(100) as project:
        common = "общий синтетический триггер"
        names = []
        for directory in sorted(p for p in project.skills_dir.iterdir() if p.is_dir()):
            data, _ = load_frontmatter(directory / "SKILL.md")
            set_list_field(project, directory.name, "triggers", [common] + data["triggers"])
            names.append(directory.name)
        impls = both_impls(project, go_binary)
        outputs = {}
        for label, impl in impls.items():
            for command in ("conflicts", "validate"):
                args = () if command == "conflicts" else ("--strict",)
                proc = run_rc(impl, command, 1, *args)
                error_lines = [line for line in proc.stdout.splitlines() if line.startswith("ERROR ")]
                require(len(error_lines) == 1,
                        f"S03 {label} {command}: ожидалась одна ошибка, получено {len(error_lines)}")
                line = error_lines[0]
                require(common in line and "общий триггер" in line, f"S03 {label}: {line}")
                for name in names:
                    require(name in line, f"S03 {label}: в ошибке нет {name}")
                require("ошибок: 1" in proc.stdout, f"S03 {label} {command}: {proc.stdout.splitlines()[-1]}")
                outputs[(label, command)] = proc.stdout
            check = run_rc(impl, "check", 1)
            require(common in check.stdout and "общий триггер" in check.stdout,
                    f"S03 {label} check: {check.stdout[:500]}")
        for command in ("conflicts", "validate"):
            require(outputs[("go", command)] == outputs[("python", command)],
                    f"S03: вывод {command} Go и Python различается")
    return "100 скиллов с общим триггером: одна сгруппированная ошибка, код 1"


def scenario_s04(go_binary):
    with synthetic_project(2) as project:
        set_list_field(project, "synthetic-skill-001", "triggers", ["покажи логи пода"])
        set_list_field(project, "synthetic-skill-002", "triggers", ["выведи логи контейнера"])
        expected = ("похожие триггеры (75%) — synthetic-skill-001 «покажи логи пода», "
                    "synthetic-skill-002 «выведи логи контейнера»")
        impls = both_impls(project, go_binary)
        outputs = {}
        for label, impl in impls.items():
            for command in ("validate", "conflicts"):
                args = ("--strict",) if command == "validate" else ()
                proc = run_ok(impl, command, *args)
                require(proc.stdout.count("REVIEW ") == 1, f"S04 {label} {command}: {proc.stdout}")
                require(expected in proc.stdout, f"S04 {label} {command}: нет ожидаемого REVIEW")
                require("на ревью: 1" in proc.stdout, f"S04 {label} {command}: нет счётчика")
                outputs[(label, command)] = proc.stdout
            check = run_ok(impl, "check")
            require(check.stdout.count("REVIEW ") == 1 and expected in check.stdout,
                    f"S04 {label} check: {check.stdout}")
        for command in ("validate", "conflicts"):
            require(outputs[("go", command)] == outputs[("python", command)],
                    f"S04: вывод {command} Go и Python различается")
    return "похожие триггеры: REVIEW 75%, код 0, strict/check не блокируются"


def scenario_s05(go_binary):
    with synthetic_project(2) as project:
        set_list_field(project, "synthetic-skill-001", "triggers", ["покажи логи пода"])
        set_list_field(project, "synthetic-skill-001", "not_for", ["удали под"])
        set_list_field(project, "synthetic-skill-002", "triggers", ["выведи логи контейнера"])
        set_list_field(project, "synthetic-skill-002", "not_for", ["покажи логи пода"])
        impls = both_impls(project, go_binary)
        outputs = {}
        for label, impl in impls.items():
            for command, args in (("validate", ("--strict",)), ("conflicts", ())):
                proc = run_ok(impl, command, *args)
                require("REVIEW " not in proc.stdout, f"S05 {label} {command}: {proc.stdout}")
                require("ERROR " not in proc.stdout, f"S05 {label} {command}: {proc.stdout}")
                outputs[(label, command)] = proc.stdout
        for command in ("validate", "conflicts"):
            require(outputs[("go", command)] == outputs[("python", command)],
                    f"S05: вывод {command} Go и Python различается")
    return "явное разграничение через not_for: конфликта нет"


def scenario_s06(go_binary):
    with synthetic_project(100) as project:
        remove_field(project, "synthetic-skill-042", "stop_conditions")
        outputs = {}
        for label, impl in both_impls(project, go_binary).items():
            proc = run_rc(impl, "validate", 1, "--strict")
            error_lines = [line for line in proc.stdout.splitlines() if line.startswith("ERROR ")]
            require(len(error_lines) == 1, f"S06 {label}: ожидалась одна ошибка: {proc.stdout}")
            line = error_lines[0]
            require("synthetic-skill-042" in line and "stop_conditions" in line,
                    f"S06 {label}: {line}")
            for directory in project.skills_dir.iterdir():
                if directory.name != "synthetic-skill-042":
                    require(directory.name not in line, f"S06 {label}: ложная ошибка у {directory.name}")
            outputs[label] = proc.stdout
        require(outputs["go"] == outputs["python"], "S06: вывод Go и Python различается")
    return "отсутствует stop_conditions у одного из 100: одна ошибка, остальные чисты"


def scenario_s07(go_binary):
    with synthetic_project(100) as project:
        target = "synthetic-skill-050"
        lines = regress_lines(project)
        kept = []
        removed = 0
        for line in lines:
            if line.strip().startswith("| R-"):
                cells = regress_cells(line)
                if cells[1] == target and cells[7] == "успех":
                    removed += 1
                    continue
            kept.append(line)
        require(removed == 1, f"S07: удалено строк {removed}")
        project.regress_path.write_text("\n".join(kept) + "\n", encoding="utf-8")
        outputs = {}
        for label, impl in both_impls(project, go_binary).items():
            proc = run_rc(impl, "validate", 1, "--strict")
            require(f"{target}: нет активных случаев — успех" in proc.stdout,
                    f"S07 {label}: {proc.stdout}")
            error_lines = [line for line in proc.stdout.splitlines() if line.startswith("ERROR ")]
            require(len(error_lines) == 1, f"S07 {label}: {error_lines}")
            outputs[label] = proc.stdout
        require(outputs["go"] == outputs["python"], "S07: вывод Go и Python различается")
    return "отсутствует вид успех у synthetic-skill-050: ошибка валидации"


def scenario_s08(go_binary):
    with synthetic_project(100) as project:
        row = "| R-901 | missing-skill | Запрос | Ожидание | синтетика | 2026-12-31 | активен | успех | вручную |"
        project.regress_path.write_text(
            project.regress_path.read_text(encoding="utf-8").rstrip() + "\n" + row + "\n",
            encoding="utf-8",
        )
        outputs = {}
        for label, impl in both_impls(project, go_binary).items():
            proc = run_rc(impl, "validate", 1, "--strict")
            require("скилла «missing-skill» нет в каталоге скиллов" in proc.stdout,
                    f"S08 {label}: {proc.stdout}")
            require(any("missing-skill" in line and line.startswith("ERROR ")
                        for line in proc.stdout.splitlines()), f"S08 {label}: {proc.stdout}")
            outputs[label] = proc.stdout
        require(outputs["go"] == outputs["python"], "S08: вывод Go и Python различается")
    return "неизвестный скилл в REGRESS.md: ошибка валидации"


def scenario_s09(go_binary):
    with synthetic_project(100) as project:
        target_id = None
        lines = regress_lines(project)
        updated = []
        missing_test = "test_missing_module.MissingTests.test_absent"
        for line in lines:
            if line.strip().startswith("| R-"):
                cells = regress_cells(line)
                if cells[1] == "synthetic-skill-010" and target_id is None:
                    target_id = cells[0]
                    cells[8] = missing_test
                    updated.append("| " + " | ".join(cells) + " |")
                    continue
            updated.append(line)
        require(target_id is not None, "S09: не найдена строка")
        project.regress_path.write_text("\n".join(updated) + "\n", encoding="utf-8")
        outputs = {}
        for label, impl in both_impls(project, go_binary).items():
            proc = run_rc(impl, "check", 1)
            require(f"ERROR {target_id}: нет успешно выполненного теста {missing_test}" in proc.stdout,
                    f"S09 {label}: {proc.stdout[-1000:]}")
            outputs[label] = normalized_output(proc.stdout)
        require(outputs["go"] == outputs["python"], "S09: вывод Go и Python различается")
    return f"несуществующий тест {missing_test}: ошибка check, код 1"


def scenario_s10(go_binary):
    with synthetic_project(100, journal=True) as project:
        journal_rows = []
        for number, line in enumerate(project.journal_path.read_text(encoding="utf-8").splitlines(), start=1):
            if line.strip():
                journal_rows.append((number, json.loads(line)))
        targets = ("synthetic-skill-001", "synthetic-skill-050", "synthetic-skill-100")
        impls = both_impls(project, go_binary)
        for target in targets:
            expected_cases = active_cases_for(project, target)
            require(len(expected_cases) == 5, f"S10: у {target} не 5 случаев")
            real_v1 = [
                (number, row) for number, row in journal_rows
                if row["skill"] == target and row["version"] == 1 and row["run_kind"] == "real"
            ]
            require(len(real_v1) == 2, f"S10: у {target} не 2 рабочих прогона версии 1")
            rejected_line = next(number for number, row in real_v1 if row["verdict"] == "rejected")
            outputs = {}
            for label, impl in impls.items():
                proc = run_ok(impl, "brief", "--skill", target)
                text = proc.stdout
                require(f"# Пересмотр {target} v1" in text, f"S10 {label}: заголовок")
                require("Рабочих прогонов этой версии — 2." in text, f"S10 {label}: число прогонов")
                require("- ok x 1" in text and "- rejected x 1" in text, f"S10 {label}: оценки")
                require(f"- Строка {rejected_line}, причина skill, попыток 2." in text,
                        f"S10 {label}: строка отклонения")
                actual_cases = re.findall(r"(?m)^- (R-\d+) \(([^,]+), ([^)]+)\)$", text)
                require(actual_cases == expected_cases,
                        f"S10 {label}: случаи {actual_cases} != {expected_cases}")
                for other in targets:
                    if other != target:
                        require(other not in text, f"S10 {label}: в выводе чужой скилл {other}")
                require("синтетический запрос" not in text and "скрытая заметка" not in text,
                        f"S10 {label}: утечка текста запроса или заметки")
                require("v2 " not in text and "v2." not in text, f"S10 {label}: учтена другая версия")
                outputs[label] = text
            require(outputs["go"] == outputs["python"], f"S10: brief для {target} различается")
    return "brief для 001/050/100: версия, фильтры, регрессии, отсутствие утечек"


def parse_ts(value):
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def expected_report(project, journal, run_kind, window=5, threshold=0.6):
    rows = [row for _, row in journal if row["run_kind"] == run_kind]
    groups = {}
    for row in rows:
        groups.setdefault(row["skill"], {}).setdefault(row["version"], []).append(row)
    versions = {}
    skills = {}
    for name in sorted(groups):
        versions[name] = {}
        for version in sorted(groups[name]):
            ordered = sorted(groups[name][version], key=lambda row: parse_ts(row["ts"]))
            verdicts = Counter(row["verdict"] for row in ordered)
            evaluated = [row for row in ordered if row["verdict"] in ("ok", "rejected")]
            first = sum(row["verdict"] == "ok" and row["iterations"] == 1 for row in evaluated)
            recent = evaluated[-window:]
            rate = sum(row["verdict"] == "ok" for row in recent) / len(recent) if recent else None
            summary = {
                "version": version,
                "runs": len(ordered),
                "evaluated": len(evaluated),
                "ok": verdicts["ok"],
                "rejected": verdicts["rejected"],
                "needs-data": verdicts["needs-data"],
                "aborted": verdicts["aborted"],
                "first_try": first,
                "first_try_rate": round(first / len(evaluated), 3) if evaluated else None,
                "overrides": sum(bool(row.get("human_override", False)) for row in ordered),
                "last": parse_ts(ordered[-1]["ts"]).date().isoformat(),
                "recent_ok_rate": round(rate, 3) if recent else None,
                "degrading": len(recent) == window and rate < threshold,
                "failure_classes": dict(Counter(
                    row.get("failure_class", "unknown") for row in ordered if row["verdict"] == "rejected"
                )),
            }
            versions[name][str(version)] = summary
            current = skills.get(name)
            if current is None or version > current["version"]:
                skills[name] = summary
    known = set(project.skill_names())
    used = set(groups)
    return {
        "journal": str(project.journal_path),
        "run_kind": run_kind,
        "records": len(rows),
        "invalid": [],
        "versions": versions,
        "skills": skills,
        "unused": sorted(known - used),
        "unknown": sorted(used - known),
    }


def scenario_s11(go_binary):
    with synthetic_project(100, journal=True) as project:
        journal = [
            (number, json.loads(line))
            for number, line in enumerate(project.journal_path.read_text(encoding="utf-8").splitlines(), start=1)
            if line.strip()
        ]
        require(len(journal) >= 1000, f"S11: записей {len(journal)}, нужно минимум 1000")
        impls = both_impls(project, go_binary)
        json_outputs = {}
        for kind in ("real", "regression", "consistency"):
            expected = expected_report(project, journal, kind)
            for label, impl in impls.items():
                proc = run_ok(impl, "report", "--json", "--run-kind", kind)
                payload = json.loads(proc.stdout)
                require(payload == expected, f"S11 {label} {kind}: JSON не совпал с ожидаемым")
                json_outputs[(label, kind)] = payload
            require(json_outputs[("go", kind)] == json_outputs[("python", kind)],
                    f"S11: JSON {kind} Go и Python различается")
        text_outputs = {}
        expected_real = expected_report(project, journal, "real")
        for label, impl in impls.items():
            proc = run_ok(impl, "report")
            text = proc.stdout
            require("Тип: real. Записей: 900, недействительных: 0" in text, f"S11 {label}: заголовок")
            require(text.count("  деградирует —") == 100, f"S11 {label}: деградация")
            require(text.count("  недостаточно данных") == 100, f"S11 {label}: окно")
            require(text.count("synthetic-skill-") == 200, f"S11 {label}: строки скиллов")
            summary_v2 = expected_real["versions"]["synthetic-skill-100"]["2"]
            require(summary_v2["degrading"] and summary_v2["recent_ok_rate"] == 0.4
                    and summary_v2["first_try_rate"] == 0.2,
                    f"S11: независимый расчёт v2 неверен: {summary_v2}")
            text_outputs[label] = text
        require(text_outputs["go"] == text_outputs["python"], "S11: текстовый отчёт различается")
    return f"журнал {len(journal)} записей: report/--json, версии, доли, деградация, run-kind"


def rewrite_journal(project, mutate):
    rows = [json.loads(line) for line in project.journal_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    rows = mutate(rows)
    project.journal_path.write_text(
        "\n".join(json.dumps(row, ensure_ascii=False) for row in rows) + "\n", encoding="utf-8"
    )


def scenario_s12(go_binary):
    # Повреждённая строка JSONL.
    with synthetic_project(10, journal=True) as project:
        invalid_line = len(project.journal_path.read_text(encoding="utf-8").splitlines()) + 1
        with project.journal_path.open("a", encoding="utf-8") as handle:
            handle.write("{broken json\n")
        outputs = {}
        for label, impl in both_impls(project, go_binary).items():
            proc = run_rc(impl, "report", 1, "--json")
            payload = json.loads(proc.stdout)
            require(payload["records"] == 90 and len(payload["invalid"]) == 1, f"S12 {label}: {payload}")
            require(payload["invalid"][0]["line"] == invalid_line, f"S12 {label}: строка invalid")
            outputs[label] = payload
        # Текст ошибки разбора JSON у Python содержит сообщение json-декодера,
        # у Go — «неверный JSON»; это существующее различие, проверяем строку и факт ошибки.
        for label in ("go", "python"):
            require(outputs[label]["invalid"][0]["error"], f"S12 {label}: пустая ошибка JSONL")
            outputs[label]["invalid"][0]["error"] = "<error>"
        require(outputs["go"] == outputs["python"], "S12: report JSON Go и Python различается")
        for label, impl in both_impls(project, go_binary).items():
            proc = run_rc(impl, "brief", 1, "--skill", "synthetic-skill-001")
            require(f"ERROR: строка журнала {invalid_line} недействительна" in proc.stderr,
                    f"S12 {label}: brief не отклонил журнал: {proc.stderr}")

    # Повторяющийся ID регрессии.
    with synthetic_project(10) as project:
        row = ("| R-001 | synthetic-skill-001 | Запрос | Ожидание | синтетика | "
               "2026-12-31 | активен | успех | вручную |")
        project.regress_path.write_text(
            project.regress_path.read_text(encoding="utf-8").rstrip() + "\n" + row + "\n",
            encoding="utf-8",
        )
        outputs = {}
        for label, impl in both_impls(project, go_binary).items():
            proc = run_rc(impl, "validate", 1, "--strict")
            require("идентификатор R-001 уже есть в строке" in proc.stdout,
                    f"S12 {label}: дубль ID: {proc.stdout}")
            outputs[label] = proc.stdout
        require(outputs["go"] == outputs["python"], "S12: дубль ID Go и Python различается")

    # Некорректная версия в журнале (нижняя граница и переполнение).
    version_error = "поле version: нужно целое число от 1 до 9223372036854775807"
    for bad_version in (0, 9223372036854775808):
        with synthetic_project(10, journal=True) as project:
            def set_bad_version(rows, value=bad_version):
                rows[0]["version"] = value
                return rows
            rewrite_journal(project, set_bad_version)
            outputs = {}
            for label, impl in both_impls(project, go_binary).items():
                proc = run_rc(impl, "report", 1, "--json")
                payload = json.loads(proc.stdout)
                require(len(payload["invalid"]) == 1 and payload["invalid"][0]["line"] == 1,
                        f"S12 {label}: журнал с version {bad_version}: {payload['invalid']}")
                require(payload["invalid"][0]["error"] == version_error,
                        f"S12 {label}: сообщение о version {bad_version}: {payload['invalid'][0]}")
                outputs[label] = payload
            require(outputs["go"] == outputs["python"],
                    f"S12: version {bad_version} журнала Go и Python различается")

    # Некорректная версия скилла (нижняя граница и переполнение).
    for bad_version in (0, 9223372036854775808):
        with synthetic_project(10) as project:
            path = project.skills_dir / "synthetic-skill-001" / "SKILL.md"
            text = path.read_text(encoding="utf-8")
            new = text.replace("version: 1", f"version: {bad_version}", 1)
            require(new != text, "S12: не заменена версия скилла")
            path.write_text(new, encoding="utf-8")
            outputs = {}
            for label, impl in both_impls(project, go_binary).items():
                proc = run_rc(impl, "validate", 1, "--strict")
                require(version_error in proc.stdout,
                        f"S12 {label}: версия скилла {bad_version}: {proc.stdout}")
                outputs[label] = proc.stdout
            require(outputs["go"] == outputs["python"],
                    f"S12: версия скилла {bad_version} Go и Python различается")

    # Пустые triggers и not_for.
    for field, commands in (("triggers", ("conflicts", "validate")), ("not_for", ("conflicts", "validate"))):
        with synthetic_project(10) as project:
            set_list_field(project, "synthetic-skill-001", field, [])
            outputs = {}
            for label, impl in both_impls(project, go_binary).items():
                for command in commands:
                    args = ("--strict",) if command == "validate" else ()
                    proc = run_rc(impl, command, 1, *args)
                    require(f"поле {field}: нужен непустой список" in proc.stdout,
                            f"S12 {label} {command} пустой {field}: {proc.stdout}")
                    outputs[(label, command)] = proc.stdout
            for command in commands:
                require(outputs[("go", command)] == outputs[("python", command)],
                        f"S12: пустой {field} {command} Go и Python различается")
    return "повреждённый JSONL, дубль ID, version, пустые triggers/not_for: ошибки сохранены"


SCENARIOS = (
    ("S01", scenario_s01),
    ("S02", scenario_s02),
    ("S03", scenario_s03),
    ("S04", scenario_s04),
    ("S05", scenario_s05),
    ("S06", scenario_s06),
    ("S07", scenario_s07),
    ("S08", scenario_s08),
    ("S09", scenario_s09),
    ("S10", scenario_s10),
    ("S11", scenario_s11),
    ("S12", scenario_s12),
)


def run_tests(go_binary):
    failures = 0
    for code, function in SCENARIOS:
        try:
            detail = function(go_binary)
        except Exception as exc:
            failures += 1
            print(f"{code}: FAIL — {exc}")
        else:
            print(f"{code}: Go=OK Python=OK — {detail}")
    if failures:
        print(f"Провалено сценариев: {failures}")
        return 1
    print(f"Масштабных сценариев пройдено: {len(SCENARIOS)} (Go и Python)")
    return 0


# ---------------------------------------------------------------------------
# Замеры производительности


def bench_commands(impl, project, skill):
    return (
        ("validate --strict", lambda: impl.run("validate", "--strict")),
        ("conflicts", lambda: impl.run("conflicts")),
        ("brief", lambda: impl.run("brief", "--skill", skill)),
        ("report --json", lambda: impl.run("report", "--json")),
    )


def go_version():
    executable = shutil.which("go")
    if not executable:
        return "неизвестно (go не найден в PATH)"
    proc = subprocess.run([executable, "version"], text=True, encoding="utf-8",
                          errors="replace", capture_output=True, timeout=30)
    return proc.stdout.strip() if proc.returncode == 0 else "неизвестно"


def run_benchmark(go_binary, runs=5):
    print(f"Go: {go_version()}")
    print(f"Python: {sys.version.split()[0]}")
    print(f"Замеров на команду: {runs} (плюс прогревочный запуск на команду; "
          "conflicts дополнительно прогревается для подсчёта REVIEW), время в миллисекундах")
    print()
    header = ("| Реализация | Скиллов | Триггеров | Регрессий | Журнал | REVIEW | "
              "Команда | Медиана, мс | Максимум, мс |")
    print(header)
    print("|---|---:|---:|---:|---:|---:|---|---:|---:|")
    for count in SUPPORTED_SIZES:
        with synthetic_project(count, journal=True) as project:
            skill = skill_name((count + 1) // 2)
            triggers = skill_trigger_count(project)
            regress = len(regress_rows(project))
            journal_size = len(project.journal_path.read_text(encoding="utf-8").splitlines())
            for label, impl in both_impls(project, go_binary).items():
                commands = bench_commands(impl, project, skill)
                warmup_review = run_ok(impl, "conflicts")
                review_count = sum(1 for line in warmup_review.stdout.splitlines()
                                   if line.startswith("REVIEW "))
                for command_name, command in commands:
                    sample = command()
                    require(sample.returncode == 0,
                            f"benchmark {label} {count} {command_name}: код {sample.returncode}\n{sample.stderr}")
                    timings = []
                    for _ in range(runs):
                        start = time.perf_counter()
                        proc = command()
                        elapsed = (time.perf_counter() - start) * 1000
                        require(proc.returncode == 0,
                                f"benchmark {label} {count} {command_name}: код {proc.returncode}")
                        timings.append(elapsed)
                    median = statistics.median(timings)
                    maximum = max(timings)
                    print(f"| {label} | {count} | {triggers} | {regress} | {journal_size} | "
                          f"{review_count} | {command_name} | {median:.1f} | {maximum:.1f} |")
    print()
    print("Генерация данных и компиляция Go в замеры не входят; жёстких порогов времени нет.")
    return 0


def resolve_binary(value):
    path = Path(value)
    if not path.is_absolute():
        path = Path.cwd() / path
    path = path.resolve()
    if not path.is_file() or not os.access(path, os.X_OK):
        raise FileNotFoundError(f"Go CLI не найден или не исполняется: {path}")
    return path


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--go-binary", default="bin/skill-harness", help="путь к собранному Go CLI")
    subparsers.add_parser("test", parents=[common], help="масштабные функциональные проверки")
    bench_parser = subparsers.add_parser("benchmark", parents=[common], help="замеры производительности")
    bench_parser.add_argument("--runs", type=int, default=5, help="число измеряемых запусков (по умолчанию 5)")
    args = parser.parse_args(argv)
    if getattr(args, "runs", 5) < 5:
        parser.error("--runs должен быть не меньше 5")
    try:
        binary = resolve_binary(args.go_binary)
    except OSError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    if args.command == "test":
        return run_tests(binary)
    return run_benchmark(binary, args.runs)


if __name__ == "__main__":
    sys.exit(main())
