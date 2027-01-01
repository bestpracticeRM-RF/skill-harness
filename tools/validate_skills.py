#!/usr/bin/env python3
"""Валидатор скиллов: оформление, контракт во front-matter, ссылки и проверки.

Коды возврата:
  0 — ошибок нет, предупреждения допустимы;
  1 — есть ошибки (или предупреждения при --strict);
  2 — сбой окружения или запуска.
"""
import argparse
import ast
import re
import sys
from datetime import date as calendar_date
from pathlib import Path, PureWindowsPath
from urllib.parse import unquote

from trigger_similarity import review_overlaps
from version_limit import VERSION_ERROR, valid_version

try:
    import yaml
except ImportError:
    yaml = None

ROOT = Path(__file__).resolve().parent.parent

NAME_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
ID_RE = re.compile(r"^R-\d{3,}$")
HEADING_RE = re.compile(r"^#{1,6} ", re.MULTILINE)
LINK_RE = re.compile(r"\[[^\]]*\]\(([^)\s]+)\)")
PLACEHOLDER_RE = re.compile(r"\{\{|\}\}")

# Инструмент -> требует ли явного подтверждения человека.
TOOLS = {
    "read": False,
    "python": False,
    "helm-render": False,
    "git-read": False,
    "kubectl-read": True,
    "write": True,
    "shell": True,
    "git-write": True,
    "kubectl-write": True,
    "network": True,
}
LIST_FIELDS = ("inputs", "outputs", "stop_conditions", "forbidden", "allowed_tools")
SELECTION_FIELDS = ("triggers", "not_for")
OTHER_REQUIRED = (
    "name",
    "description",
    "version",
    "effects",
    "allowed_tools",
    "inputs",
    "outputs",
    "stop_conditions",
    "forbidden",
)
REQUIRED = OTHER_REQUIRED + SELECTION_FIELDS
OPTIONAL = ("approval", "checks")
EFFECTS = ("none", "local", "external")
MAX_NAME = 64
MAX_DESCRIPTION = 1024
MAX_ITEM = 300
LEGACY_HEADER = "| ID | Скилл | Запрос | Ожидание | Источник | Дата | Статус |"
REGRESS_HEADER = LEGACY_HEADER + " Вид | Тест |"
CASE_KINDS = {"успех", "отказ", "нет данных", "выбор", "контрпример"}
TEST_ID = re.compile(r"test_\w+\.\w+\.test_\w+")
REGRESS_STATUS = ("активен", "отменён")
EXTERNAL_LINK_PREFIXES = ("http://", "https://", "mailto:", "#")


if yaml is not None:
    class ContractLoader(yaml.SafeLoader):
        def construct_mapping(self, node, deep=False):
            data = super().construct_mapping(node, deep=deep)
            if len(data) != len(node.value):
                raise ValueError("повтор ключа YAML")
            return data
else:
    ContractLoader = None


class Problems:
    def __init__(self):
        self.items = []

    def error(self, path, message):
        self.items.append(("ERROR", path, message))

    def review(self, path, message):
        self.items.append(("REVIEW", path, message))

    def warn(self, path, message):
        self.items.append(("WARN", path, message))


def rel(path):
    try:
        return path.resolve().relative_to(ROOT).as_posix()
    except ValueError:
        return path.as_posix()


def parse_front_matter(text):
    """Возвращает (словарь, тело, ошибка или None)."""
    if yaml is None:
        return None, "", "нужен PyYAML (pip install -r requirements.txt)"
    lines = text.replace("\r\n", "\n").split("\n")
    if not lines or lines[0].strip() != "---":
        return None, "", "файл должен начинаться со строки ---"
    for index in range(1, len(lines)):
        if lines[index].rstrip(" \t") == "---":
            raw = "\n".join(lines[1:index])
            body = "\n".join(lines[index + 1:])
            try:
                data = yaml.load(raw, Loader=ContractLoader)
            except ValueError:
                return None, body, "front-matter содержит повтор ключа или неверное значение YAML"
            except Exception as exc:
                return None, body, f"front-matter не разбирается как YAML: {exc.__class__.__name__}"
            if not isinstance(data, dict):
                return None, body, "front-matter должен быть словарём"
            return data, body, None
    return None, "", "front-matter не закрыт строкой ---"


def read_text(path, problems):
    try:
        return path.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        problems.error(rel(path), "файл не в UTF-8")
    except OSError as exc:
        problems.error(rel(path), f"файл не читается: {exc.strerror}")
    return None


def check_string_list(data, field, problems, shown):
    value = data.get(field)
    if not isinstance(value, list) or not value:
        problems.error(shown, f"поле {field}: нужен непустой список")
        return
    seen = set()
    for item in value:
        if not isinstance(item, str) or not item.strip():
            problems.error(shown, f"поле {field}: элементы должны быть непустыми строками")
            return
        if len(item) > MAX_ITEM:
            problems.error(shown, f"поле {field}: элемент длиннее {MAX_ITEM} символов")
        if item in seen:
            problems.error(shown, f"поле {field}: дубликат «{item}»")
        seen.add(item)


def local_target(skill_dir, name):
    """Разрешаем переносимые относительные пути только внутри скилла."""
    if "\\" in name or PureWindowsPath(name).anchor or Path(name).is_absolute():
        return None
    try:
        target = (skill_dir / name).resolve()
        target.relative_to(skill_dir.resolve())
    except (OSError, ValueError, RuntimeError):
        return None
    return target


def check_contract(data, skill_dir, problems, shown, *, check_files=True, normalize=None):
    for key in data:
        if key not in REQUIRED + OPTIONAL:
            problems.error(shown, f"неизвестное поле контракта: {key}")

    for key in OTHER_REQUIRED:
        if key not in data:
            problems.error(shown, f"нет обязательного поля: {key}")
    selection = check_selection(data, problems, shown, normalize=normalize)

    if "name" in data:
        name = data["name"]
        if not isinstance(name, str):
            problems.error(shown, "поле name: нужна строка")
        else:
            if not NAME_RE.match(name) or len(name) > MAX_NAME:
                problems.error(
                    shown,
                    "поле name: допустимы строчные латинские буквы и цифры, "
                    "разделённые одиночными дефисами, до 64 символов",
                )
            if name != skill_dir.name:
                problems.error(shown, f"поле name ({name}) не совпадает с именем каталога ({skill_dir.name})")

    if "description" in data:
        description = data["description"]
        if not isinstance(description, str) or not description.strip():
            problems.error(shown, "поле description: нужна непустая строка")
        elif len(description) > MAX_DESCRIPTION:
            problems.error(shown, f"поле description: длиннее {MAX_DESCRIPTION} символов")
        elif "<" in description or ">" in description:
            problems.error(shown, "поле description: угловые скобки запрещены")

    if "version" in data:
        version = data["version"]
        if not valid_version(version):
            problems.error(shown, VERSION_ERROR)

    effects = data.get("effects")
    if "effects" in data and effects not in EFFECTS:
        problems.error(shown, f"поле effects: допустимы {', '.join(EFFECTS)}")

    for field in LIST_FIELDS:
        if field in data:
            check_string_list(data, field, problems, shown)

    needs_approval = effects == "external"
    tools = data.get("allowed_tools")
    if isinstance(tools, list):
        for tool in tools:
            if not isinstance(tool, str):
                continue
            if tool not in TOOLS:
                problems.error(shown, f"поле allowed_tools: неизвестный инструмент «{tool}»")
            elif TOOLS[tool]:
                needs_approval = True

    approval = data.get("approval")
    if needs_approval and not (isinstance(approval, list) and approval):
        problems.error(
            shown,
            "поле approval: обязательно для внешних эффектов и инструментов с подтверждением",
        )
    if "approval" in data:
        check_string_list(data, "approval", problems, shown)

    checks = data.get("checks")
    if "checks" in data:
        check_string_list(data, "checks", problems, shown)
        if not check_files or not isinstance(checks, list):
            return selection
        for item in checks:
            if not isinstance(item, str) or not item.strip():
                continue
            target = local_target(skill_dir, item)
            if target is None:
                problems.error(shown, f"поле checks: путь выходит за каталог скилла: {item}")
                continue
            if not target.is_file():
                problems.error(shown, f"поле checks: файл не найден: {item}")
            elif target.suffix == ".py":
                try:
                    ast.parse(target.read_text(encoding="utf-8"))
                except (SyntaxError, UnicodeDecodeError, OSError, RecursionError) as exc:
                    problems.error(rel(target), f"скрипт не разбирается: {exc.__class__.__name__}")
    return selection


def check_body(body, skill_dir, problems, shown):
    if not body.strip():
        problems.error(shown, "тело файла пустое")
        return
    if PLACEHOLDER_RE.search(body):
        problems.error(shown, "в теле остались шаблонные метки {{…}}")
    if not HEADING_RE.search(body):
        problems.error(shown, "в теле нет ни одного заголовка")

    linked = set()
    for target in LINK_RE.findall(body):
        if target.startswith(EXTERNAL_LINK_PREFIXES):
            continue
        clean = unquote(target.split("#", 1)[0].split("?", 1)[0])
        if not clean:
            continue
        local = local_target(skill_dir, clean)
        if local is None:
            problems.error(shown, f"ссылка выходит за каталог скилла: {target}")
        elif not local.exists():
            problems.error(shown, f"ссылка указывает на несуществующий файл: {target}")
        else:
            linked.add(local)

    for folder_name in ("references", "scripts", "assets"):
        folder = skill_dir / folder_name
        if folder.is_symlink() and local_target(skill_dir, folder_name) is None:
            problems.error(shown, f"папка {folder_name} выходит за каталог скилла")
            continue
        if not folder.is_dir():
            continue
        for item in folder.rglob("*"):
            if not item.is_file():
                continue
            if any(part.startswith(".") or part == "__pycache__" for part in item.relative_to(skill_dir).parts):
                continue
            if item.resolve() not in linked:
                problems.warn(rel(item), "ресурс не подключён ссылкой из SKILL.md")


def check_selection(data, problems, shown, *, normalize=None):
    normalize = normalize or (lambda phrase: " ".join(phrase.split()).casefold())
    phrases = {}
    for field in SELECTION_FIELDS:
        phrases[field] = set()
        if field not in data:
            problems.error(shown, f"нет обязательного поля: {field}")
            continue
        check_string_list(data, field, problems, shown)
        if isinstance(data[field], list):
            phrases[field] = {
                normalize(item)
                for item in data[field] if isinstance(item, str) and item.strip()
            }
    overlap = phrases["triggers"] & phrases["not_for"]
    if overlap:
        problems.error(shown, f"поля triggers и not_for пересекаются: «{min(overlap)}»")
    return phrases


def validate_skill(skill_dir, problems, *, conflicts_only=False):
    path = skill_dir / "SKILL.md"
    if skill_dir.is_symlink() or path.is_symlink():
        problems.error(skill_dir.as_posix(), "каталог скилла и SKILL.md не могут быть симлинками")
        return
    if not path.is_file():
        problems.error(rel(skill_dir), "нет файла SKILL.md")
        return
    text = read_text(path, problems)
    if text is None:
        return
    shown = rel(path)
    data, body, error = parse_front_matter(text)
    if error:
        problems.error(shown, error)
        return
    if conflicts_only:
        return check_selection(data, problems, shown)
    selection = check_contract(data, skill_dir, problems, shown)
    check_body(body, skill_dir, problems, shown)
    return selection


def validate_regress(path, skill_names, problems, cases=None):
    """Проверяет таблицу регрессионных случаев и возвращает скиллы с активными случаями."""
    active = set()
    if not path.is_file():
        problems.error(rel(path), "файл не найден")
        return active
    text = read_text(path, problems)
    if text is None:
        return active
    shown = rel(path)
    columns = None
    kinds = {}
    seen_ids = {}
    for number, line in enumerate(text.splitlines(), start=1):
        stripped = line.strip()
        if not stripped.startswith("|"):
            continue
        if stripped in (REGRESS_HEADER, LEGACY_HEADER):
            columns = 9 if stripped == REGRESS_HEADER else 7
            if columns == 7:
                problems.warn(shown, "устаревшая таблица, добавь колонки Вид и Тест")
            continue
        if set(stripped) <= set("|- "):
            continue
        if columns is None:
            problems.error(shown, f"строка {number}: нет заголовка таблицы перед случаем")
            continue
        cells = [cell.strip() for cell in stripped[1:].removesuffix("|").split("|")]
        if len(cells) != columns:
            problems.error(shown, f"строка {number}: ожидается {columns} колонок")
            continue
        case_id, skill, request, expected, source, date, status = cells[:7]
        kind, test = cells[7:] if columns == 9 else (None, "вручную")
        if not ID_RE.match(case_id):
            problems.error(shown, f"строка {number}: идентификатор «{case_id}» не подходит под шаблон R-000")
            continue
        if case_id in seen_ids:
            problems.error(shown, f"строка {number}: идентификатор {case_id} уже есть в строке {seen_ids[case_id]}")
        seen_ids[case_id] = number
        if status not in REGRESS_STATUS:
            problems.error(shown, f"строка {number}: статус должен быть «активен» или «отменён»")
        try:
            if not DATE_RE.fullmatch(date):
                raise ValueError
            calendar_date.fromisoformat(date)
        except ValueError:
            problems.error(shown, f"строка {number}: нужна календарная дата ГГГГ-ММ-ДД")
        if not request or not expected or not source:
            problems.error(shown, f"строка {number}: запрос, ожидание и источник не могут быть пустыми")
        if status == "активен":
            active.add(skill)
            if skill not in skill_names:
                problems.error(shown, f"строка {number}: скилла «{skill}» нет в каталоге скиллов")
            if columns == 9:
                if kind not in CASE_KINDS:
                    problems.error(shown, f"строка {number}: неизвестный вид случая")
                if test != "вручную" and not TEST_ID.fullmatch(test):
                    problems.error(shown, f"строка {number}: нужен ID теста unittest или «вручную»")
                kinds.setdefault(skill, set()).add(kind)
            if cases is not None:
                cases.append(dict(id=case_id, skill=skill, test=test, kind=kind))
    for skill, present in sorted(kinds.items()):
        missing = CASE_KINDS - present
        if missing:
            problems.error(shown, f"{skill}: нет активных случаев — {', '.join(sorted(missing))}")
    if not columns:
        problems.error(shown, "нет строки заголовка таблицы в точном виде")
    return active


def main(argv=None, *, cases=None, conflicts_only=False):
    if yaml is None:
        print("ERROR: нужен PyYAML (pip install -r requirements.txt)")
        return 2
    description = "Найти общие и похожие триггеры, проверить поля выбора" if conflicts_only else __doc__
    parser = argparse.ArgumentParser(description=description)
    parser.add_argument("--skills-dir", default=str(ROOT / "skills"))
    if not conflicts_only:
        parser.add_argument("--regress", default=str(ROOT / "kit" / "REGRESS.md"))
        parser.add_argument("--no-regress", action="store_true", help="не проверять регрессионный набор")
        parser.add_argument("--strict", action="store_true", help="считать предупреждения ошибками")
    args = parser.parse_args(argv)

    skills_dir = Path(args.skills_dir)
    if not skills_dir.is_dir():
        print(f"ERROR: каталог скиллов не найден: {skills_dir}")
        return 2
    skill_dirs = sorted(
        item for item in skills_dir.iterdir() if item.is_dir() and not item.name.startswith((".", "_"))
    )
    if not skill_dirs:
        print(f"ERROR: в каталоге {skills_dir} нет скиллов")
        return 2

    problems = Problems()
    names = {item.name for item in skill_dirs}
    owners = {}
    selections = {}
    for skill_dir in skill_dirs:
        fields = validate_skill(skill_dir, problems, conflicts_only=conflicts_only)
        if fields is None:
            continue
        selections[skill_dir.name] = fields
        for phrase in fields["triggers"]:
            owners.setdefault(phrase, []).append(skill_dir.name)
    for phrase, skills in sorted(owners.items()):
        if len(skills) > 1:
            problems.error(rel(skills_dir), f"общий триггер «{phrase}» — {', '.join(skills)}")

    for message in review_overlaps(selections):
        problems.review(rel(skills_dir), message)

    if not conflicts_only and not args.no_regress:
        active = validate_regress(Path(args.regress), names, problems, cases)
        for name in sorted(names - active):
            problems.warn(f"skills/{name}/SKILL.md", "нет ни одного активного регрессионного случая")

    errors = sum(1 for level, _, _ in problems.items if level == "ERROR")
    warnings = sum(1 for level, _, _ in problems.items if level == "WARN")
    reviews = sum(1 for level, _, _ in problems.items if level == "REVIEW")
    for level, path, message in problems.items:
        print(f"{level} {path}: {message}")
    summary = f"Скиллов: {len(skill_dirs)}, ошибок: {errors}, предупреждений: {warnings}"
    print(summary + (f", на ревью: {reviews}" if reviews else ""))
    if errors or (not conflicts_only and args.strict and warnings):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
