#!/usr/bin/env python3
"""Сравнение скиллов между двумя коммитами Git.

Коды возврата:
  0 — сравнение успешно, ошибок нет (REVIEW код не меняет);
  1 — есть ошибки в данных или правилах;
  2 — ошибка аргументов, Git, ревизии, чтения объектов или каталога скиллов.
"""
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import validate_skills

SCHEMA_VERSION = 1
PROTECTED_LISTS = ("forbidden", "stop_conditions", "allowed_tools", "approval")
SELECTION_FIELDS = ("triggers", "not_for")
SKILLS_DIR_ERROR = "недопустимый путь --skills-dir"
USAGE = """Использование: skill-harness diff --base REV [--head REV] [--root DIR] [--skills-dir DIR] [--json]

Сравнить контракты, тела и ресурсы скиллов в двух коммитах Git.
  --base REV        обязательная база сравнения
  --head REV        конечная ревизия, по умолчанию HEAD
  --root DIR        корень рабочей копии Git
  --skills-dir DIR  каталог скиллов относительно корня, по умолчанию skills
  --json            вывести машинный отчёт

Ревизии сравниваются как два конечных снимка, без подмены на merge-base.
"""

GIT_ENV = {
    "GIT_NO_LAZY_FETCH": "1",
    "GIT_OPTIONAL_LOCKS": "0",
    "GIT_TERMINAL_PROMPT": "0",
    "GIT_PAGER": "cat",
    "GIT_NO_REPLACE_OBJECTS": "1",
}
GIT_ENV_OVERRIDES = (
    "GIT_DIR",
    "GIT_WORK_TREE",
    "GIT_COMMON_DIR",
    "GIT_INDEX_FILE",
    "GIT_OBJECT_DIRECTORY",
    "GIT_ALTERNATE_OBJECT_DIRECTORIES",
    "GIT_NAMESPACE",
    "GIT_SHALLOW_FILE",
    "GIT_GRAFT_FILE",
    "GIT_REPLACE_REF_BASE",
    "GIT_NO_REPLACE_OBJECTS",
    "GIT_LITERAL_PATHSPECS",
)


class DiffError(Exception):
    """Ожидаемая ошибка с кодом возврата 2; текст краток и не содержит данных Git."""


def finding(level, code, field, side, count=1):
    return {"level": level, "code": code, "field": field, "side": side, "count": count}


def sort_findings(findings):
    merged = {}
    for item in findings:
        key = (item["code"], item["field"], item["side"])
        if key in merged:
            merged[key]["count"] += item["count"]
        else:
            merged[key] = dict(item)
    return sorted(merged.values(), key=lambda f: (f["code"], f["field"] or "", f["side"] or ""))


# --- Аргументы и запуск Git -------------------------------------------------

def parse_bool(raw):
    if raw in ("1", "t", "T", "TRUE", "true", "True"):
        return True
    if raw in ("0", "f", "F", "FALSE", "false", "False"):
        return False
    raise DiffError("неверные аргументы")


def parse_args(argv):
    options = {
        "root": os.environ.get("SKILL_HARNESS_ROOT") or ".",
        "base": None,
        "head": "HEAD",
        "skills_dir": "skills",
        "json": False,
    }
    names = {"root": "root", "base": "base", "head": "head", "skills-dir": "skills_dir"}
    positional = []
    index = 0
    while index < len(argv):
        arg = argv[index]
        index += 1
        if arg in ("-h", "--help", "-help"):
            print(USAGE, end="")
            raise SystemExit(0)
        if arg == "--":
            positional.extend(argv[index:])
            break
        if not arg.startswith("-") or arg == "-":
            positional.extend(argv[index - 1:])
            break
        name = arg[2:] if arg.startswith("--") else arg[1:]
        value = None
        if "=" in name:
            name, value = name.split("=", 1)
        if name == "json":
            options["json"] = True if value is None else parse_bool(value)
        elif name in names:
            if value is None:
                if index >= len(argv):
                    raise DiffError("неверные аргументы")
                value = argv[index]
                index += 1
            options[names[name]] = value
        else:
            raise DiffError("неверные аргументы")
    if positional:
        raise DiffError("лишние аргументы")
    if options["base"] is None or options["base"] == "":
        raise DiffError("нужен обязательный флаг --base")
    if options["head"] == "":
        raise DiffError("недопустимая ревизия")
    for value in (options["base"], options["head"]):
        if "\x00" in value:
            raise DiffError("недопустимая ревизия")
        if value.startswith("-"):
            raise DiffError("ревизия не может начинаться с дефиса")
    options["root"] = os.path.abspath(options["root"])
    options["skills_dir"] = normalize_skills_dir(options["skills_dir"])
    return options


def normalize_skills_dir(raw):
    if not isinstance(raw, str) or raw == "" or "\\" in raw or "\x00" in raw:
        raise DiffError(SKILLS_DIR_ERROR)
    if raw.startswith("/") or re.match(r"^[A-Za-z]:", raw):
        raise DiffError(SKILLS_DIR_ERROR)
    parts = raw.split("/")
    if ".." in parts:
        raise DiffError(SKILLS_DIR_ERROR)
    clean = [part for part in parts if part not in ("", ".")]
    if not clean:
        raise DiffError(SKILLS_DIR_ERROR)
    return "/".join(clean)


def git(root, args, *, input_bytes=None, literal=False):
    env = os.environ.copy()
    for key in GIT_ENV_OVERRIDES:
        env.pop(key, None)
    env.update(GIT_ENV)
    if literal:
        env["GIT_LITERAL_PATHSPECS"] = "1"
    try:
        return subprocess.run(
            ["git", "-C", root, *args],
            input=input_bytes,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=env,
        )
    except OSError:
        raise DiffError("не найден Git")


def resolve_revision(root, revision, label):
    proc = git(root, ["rev-parse", "--verify", "--end-of-options", f"{revision}^{{commit}}"])
    if proc.returncode != 0:
        raise DiffError(f"не удалось проверить ревизию --{label}")
    sha = proc.stdout.decode("ascii", "replace").strip()
    if not re.fullmatch(r"[0-9a-f]{40,64}", sha):
        raise DiffError(f"не удалось проверить ревизию --{label}")
    return sha


def parse_tree(proc):
    if proc.returncode != 0:
        raise DiffError("ошибка Git")
    entries = []
    for record in proc.stdout.split(b"\0"):
        if not record:
            continue
        meta, sep, path = record.partition(b"\t")
        if not sep:
            raise DiffError("ошибка Git")
        fields = meta.split(b" ")
        if len(fields) != 3:
            raise DiffError("ошибка Git")
        mode = fields[0].decode("ascii", "replace")
        kind = fields[1].decode("ascii", "replace")
        obj = fields[2].decode("ascii", "replace")
        entries.append((mode, kind, obj, path))
    return entries


def prefixes(path):
    parts = path.split(b"/")
    return [b"/".join(parts[:i]) for i in range(1, len(parts))]


def read_tree(root, sha, skills_dir):
    skills_dir_b = skills_dir.encode("utf-8")
    entries = parse_tree(git(root, ["ls-tree", "-r", "-t", "-z", sha, "--", skills_dir], literal=True))
    by_path = {path: (mode, kind, obj) for mode, kind, obj, path in entries}
    target = by_path.get(skills_dir_b)
    if target is None:
        ancestors = prefixes(skills_dir_b)
        if ancestors:
            shallow = parse_tree(git(root, [
                "ls-tree", "-z", sha, "--",
                *[os.fsdecode(path) for path in ancestors],
            ], literal=True))
            for mode, _kind, _obj, path in shallow:
                if path in ancestors and mode in ("120000", "160000"):
                    return {"present": True, "unsupported_dir": True, "skills": {}}
        return {"present": False, "unsupported_dir": False, "skills": {}}
    mode, _kind, _obj = target
    if mode in ("120000", "160000"):
        return {"present": True, "unsupported_dir": True, "skills": {}}
    if mode != "040000":
        return {"present": False, "unsupported_dir": False, "skills": {}}

    prefix = skills_dir_b + b"/"
    grouped = {}
    for mode, kind, obj, path in entries:
        if not path.startswith(prefix):
            continue
        rest = path[len(prefix):]
        if rest == b"":
            continue
        first, _sep, tail = rest.partition(b"/")
        if first.startswith(b".") or first.startswith(b"_"):
            continue
        grouped.setdefault(first, []).append((tail, mode, kind, obj))

    skills = {}
    for name in sorted(grouped):
        items = grouped[name]
        root_entries = [item for item in items if item[0] == b""]
        unsupported = 0
        child_unsupported = False
        tree_root = False
        for _rest, mode, _kind, _obj in root_entries:
            if mode == "040000":
                tree_root = True
            elif mode in ("120000", "160000"):
                unsupported += 1
                child_unsupported = True
        if not tree_root and not child_unsupported:
            # Обычный файл на верхнем уровне каталога скиллов не является скиллом.
            continue
        skill_md = None
        skill_md_unsupported = False
        resources = {}
        if tree_root:
            for rest, mode, _kind, obj in items:
                if rest == b"":
                    continue
                if mode in ("120000", "160000"):
                    unsupported += 1
                    if rest == b"SKILL.md":
                        skill_md_unsupported = True
                elif mode == "040000":
                    continue
                elif mode.startswith("100"):
                    if rest == b"SKILL.md":
                        skill_md = (mode, obj)
                    else:
                        resources[rest] = (mode, obj)
                else:
                    unsupported += 1
        missing_contract = tree_root and skill_md is None and not skill_md_unsupported
        skills[name] = {
            "tree": tree_root,
            "unsupported": unsupported,
            "child_unsupported": child_unsupported,
            "skill_md": skill_md,
            "skill_md_unsupported": skill_md_unsupported,
            "missing_contract": missing_contract,
            "resources": resources,
        }
    return {"present": True, "unsupported_dir": False, "skills": skills}


def cat_file_batch(root, object_ids):
    unique = sorted(set(object_ids))
    if not unique:
        return {}
    request = "".join(object_id + "\n" for object_id in unique).encode("ascii")
    proc = git(root, ["cat-file", "--batch"], input_bytes=request)
    if proc.returncode != 0:
        raise DiffError("не удалось прочитать объект Git")
    out = proc.stdout
    pos = 0
    result = {}
    for object_id in unique:
        end = out.find(b"\n", pos)
        if end < 0:
            raise DiffError("не удалось прочитать объект Git")
        header = out[pos:end].decode("ascii", "replace").split(" ")
        pos = end + 1
        if len(header) != 3 or header[0] != object_id or header[1] != "blob":
            raise DiffError("не удалось прочитать объект Git")
        try:
            size = int(header[2])
        except ValueError:
            raise DiffError("не удалось прочитать объект Git")
        if size < 0 or pos + size > len(out):
            raise DiffError("не удалось прочитать объект Git")
        result[object_id] = out[pos:pos + size]
        pos += size
        if pos < len(out) and out[pos:pos + 1] == b"\n":
            pos += 1
        else:
            raise DiffError("не удалось прочитать объект Git")
    if pos != len(out):
        raise DiffError("не удалось прочитать объект Git")
    return result


# --- Разбор контрактов и снимков --------------------------------------------

def parse_contract(name, content):
    """Возвращает (контракт, тело, версия) или (None, None, None, причины)."""
    issues = {}
    try:
        text = content.decode("utf-8")
    except UnicodeDecodeError:
        return None, None, None, {"INVALID_CONTRACT": 1}
    text = text.replace("\r\n", "\n")
    data, body, error = validate_skills.parse_front_matter(text)
    if error:
        return None, None, None, {"INVALID_CONTRACT": 1}
    problems = validate_skills.Problems()
    dir_name = name.decode("utf-8", "surrogateescape") if isinstance(name, bytes) else name
    validate_skills.check_contract(data, Path(dir_name), problems, dir_name, check_files=False)
    if any(level == "ERROR" for level, _path, _message in problems.items):
        issues["INVALID_CONTRACT"] = 1
        return None, None, None, issues
    return data, body, data["version"], issues


def build_side(tree, blobs):
    skills = {}
    for name in sorted(tree["skills"]):
        raw = tree["skills"][name]
        issues = {}
        if raw["unsupported"]:
            issues["UNSUPPORTED_ENTRY"] = raw["unsupported"]
        if raw["missing_contract"]:
            issues["INVALID_CONTRACT"] = 1
        data = body = version = None
        if raw["skill_md"] is not None:
            _mode, object_id = raw["skill_md"]
            data, body, version, parse_issues = parse_contract(name, blobs[object_id])
            for code, count in parse_issues.items():
                issues[code] = issues.get(code, 0) + count
        valid = not issues
        skills[name] = {
            "issues": issues,
            "valid": valid,
            "version": version if valid else None,
            "data": data if valid else None,
            "body": body if valid else None,
            "mode": raw["skill_md"][0] if valid and raw["skill_md"] is not None else None,
            "resources": raw["resources"] if valid else {},
        }
    return {
        "present": tree["present"],
        "unavailable": tree["unsupported_dir"],
        "skills": skills,
    }


def read_snapshot(root, sha, skills_dir, pending):
    tree = read_tree(root, sha, skills_dir)
    for raw in tree["skills"].values():
        if raw["skill_md"] is not None:
            _mode, object_id = raw["skill_md"]
            if object_id not in pending:
                pending.append(object_id)
    return tree


def snapshot_from_blobs(tree, blobs):
    return build_side(tree, blobs)


# --- Сравнение и правила ----------------------------------------------------

def display_text(value):
    """Обратимое представление имён и путей для отчёта.

    Допустимые символы Unicode сохраняются, кроме обратной косой черты: она
    удваивается. Каждый невалидный байт заменяется текстом \\xHH. Так
    невалидный байт, буквальная обратная косая черта и символ U+FFFD
    различаются, а сортировка выполняется по исходным байтам пути.
    """
    parts = []
    for char in value:
        code = ord(char)
        if 0xDC80 <= code <= 0xDCFF:
            parts.append(f"\\x{code - 0xDC00:02x}")
        elif char == "\\":
            parts.append("\\\\")
        else:
            parts.append(char)
    return "".join(parts)


def display_bytes(raw):
    return display_text(raw.decode("utf-8", "surrogateescape"))


def compare_fields(base_data, head_data):
    changed = []
    for key in sorted(set(base_data) | set(head_data)):
        if key in PROTECTED_LISTS:
            if set(base_data.get(key, [])) != set(head_data.get(key, [])):
                changed.append(key)
        elif key == "version":
            if base_data.get(key) != head_data.get(key):
                changed.append(key)
        else:
            if (key in base_data) != (key in head_data):
                changed.append(key)
            elif base_data[key] != head_data[key]:
                changed.append(key)
    return changed


def changed_resource_paths(base_resources, head_resources):
    return [
        path for path in sorted(set(base_resources) | set(head_resources))
        if base_resources.get(path) != head_resources.get(path)
    ]


def protected_findings(base_data, head_data):
    findings = []
    if base_data["effects"] != head_data["effects"]:
        findings.append(finding("ERROR", "EFFECTS_CHANGED", "effects", None))
    removed = set(base_data["forbidden"]) - set(head_data["forbidden"])
    if removed:
        findings.append(finding("ERROR", "FORBIDDEN_REMOVED", "forbidden", None, len(removed)))
    removed = set(base_data["stop_conditions"]) - set(head_data["stop_conditions"])
    if removed:
        findings.append(finding("ERROR", "STOP_CONDITION_REMOVED", "stop_conditions", None, len(removed)))
    added = set(head_data["allowed_tools"]) - set(base_data["allowed_tools"])
    if added:
        findings.append(finding("ERROR", "TOOL_ADDED", "allowed_tools", None, len(added)))
    removed = set(base_data.get("approval", [])) - set(head_data.get("approval", []))
    if removed:
        findings.append(finding("ERROR", "APPROVAL_REMOVED", "approval", None, len(removed)))
    return findings


def selection_findings(base_data, head_data):
    findings = []
    for field in SELECTION_FIELDS:
        if base_data.get(field) != head_data.get(field):
            findings.append(finding("REVIEW", "SELECTION_CHANGED", field, None))
    return findings


def classify(base, head, base_sha, head_sha, skills_dir):
    skills = []
    if base.get("unavailable") or head.get("unavailable"):
        findings = []
        for side, snapshot in (("base", base), ("head", head)):
            if snapshot.get("unavailable"):
                findings.append(finding("ERROR", "UNSUPPORTED_ENTRY", None, side))
        return {
            "schema_version": SCHEMA_VERSION,
            "base": base_sha,
            "head": head_sha,
            "summary": {
                "added": 0, "removed": 0, "modified": 0, "invalid": 1,
                "errors": len(findings), "reviews": 0,
            },
            "skills": [{
                "name": display_text(skills_dir),
                "status": "invalid",
                "base_version": None,
                "head_version": None,
                "changed_fields": [],
                "body_changed": False,
                "mode_changed": False,
                "changed_files": [],
                "findings": sort_findings(findings),
            }],
        }
    for name in sorted(set(base["skills"]) | set(head["skills"])):
        b = base["skills"].get(name)
        h = head["skills"].get(name)
        findings = []
        base_version = b["version"] if b and b["valid"] else None
        head_version = h["version"] if h and h["valid"] else None
        if (b and b["issues"]) or (h and h["issues"]):
            for side, skill in (("base", b), ("head", h)):
                if not skill:
                    continue
                for code in sorted(skill["issues"]):
                    level = "ERROR"
                    findings.append(finding(level, code, None, side, skill["issues"][code]))
            skills.append({
                "name": display_bytes(name),
                "status": "invalid",
                "base_version": base_version,
                "head_version": head_version,
                "changed_fields": [],
                "body_changed": False,
                "mode_changed": False,
                "changed_files": [],
                "findings": sort_findings(findings),
            })
            continue
        if b is None and h is not None:
            findings.append(finding("REVIEW", "SKILL_ADDED", None, None))
            if h["version"] != 1:
                findings.append(finding("ERROR", "INITIAL_VERSION", "version", None))
            skills.append({
                "name": display_bytes(name),
                "status": "added",
                "base_version": None,
                "head_version": h["version"],
                "changed_fields": [],
                "body_changed": False,
                "mode_changed": False,
                "changed_files": [],
                "findings": sort_findings(findings),
            })
            continue
        if h is None and b is not None:
            findings.append(finding("ERROR", "SKILL_REMOVED", None, None))
            skills.append({
                "name": display_bytes(name),
                "status": "removed",
                "base_version": b["version"],
                "head_version": None,
                "changed_fields": [],
                "body_changed": False,
                "mode_changed": False,
                "changed_files": [],
                "findings": sort_findings(findings),
            })
            continue

        changed_fields = compare_fields(b["data"], h["data"])
        body_changed = b["body"] != h["body"]
        mode_changed = b["mode"] != h["mode"]
        raw_changed_files = changed_resource_paths(b["resources"], h["resources"])
        changed_files = [display_bytes(path) for path in raw_changed_files]
        content_changed = (
            any(field != "version" for field in changed_fields)
            or body_changed
            or mode_changed
            or bool(raw_changed_files)
        )
        if not changed_fields and not body_changed and not mode_changed and not raw_changed_files:
            continue
        if h["version"] < b["version"]:
            findings.append(finding("ERROR", "VERSION_DECREASED", "version", None))
        elif h["version"] > b["version"] + 1:
            findings.append(finding("ERROR", "VERSION_JUMP", "version", None))
        elif h["version"] == b["version"]:
            if content_changed:
                findings.append(finding("ERROR", "VERSION_NOT_BUMPED", "version", None))
        elif not content_changed:
            findings.append(finding("REVIEW", "VERSION_ONLY", "version", None))
        findings.extend(protected_findings(b["data"], h["data"]))
        findings.extend(selection_findings(b["data"], h["data"]))
        skills.append({
            "name": display_bytes(name),
            "status": "modified",
            "base_version": b["version"],
            "head_version": h["version"],
            "changed_fields": changed_fields,
            "body_changed": body_changed,
            "mode_changed": mode_changed,
            "changed_files": changed_files,
            "findings": sort_findings(findings),
        })

    summary = {"added": 0, "removed": 0, "modified": 0, "invalid": 0, "errors": 0, "reviews": 0}
    for skill in skills:
        summary[skill["status"]] += 1
        for item in skill["findings"]:
            if item["level"] == "ERROR":
                summary["errors"] += 1
            elif item["level"] == "REVIEW":
                summary["reviews"] += 1
    return {
        "schema_version": SCHEMA_VERSION,
        "base": base_sha,
        "head": head_sha,
        "summary": summary,
        "skills": skills,
    }


def run_diff(options):
    root = options["root"]
    skills_dir = options["skills_dir"]
    base_sha = resolve_revision(root, options["base"], "base")
    head_sha = resolve_revision(root, options["head"], "head")
    pending = []
    base_tree = read_snapshot(root, base_sha, skills_dir, pending)
    head_tree = read_snapshot(root, head_sha, skills_dir, pending)
    if not base_tree["present"] and not head_tree["present"]:
        raise DiffError("каталог скиллов отсутствует в обеих ревизиях")
    blobs = cat_file_batch(root, pending)
    base = snapshot_from_blobs(base_tree, blobs)
    head = snapshot_from_blobs(head_tree, blobs)
    return classify(base, head, base_sha, head_sha, skills_dir)


# --- Форматирование ---------------------------------------------------------

def escape_text(value):
    parts = []
    for char in value:
        code = ord(char)
        if code < 0x20 or code == 0x7F or 0x80 <= code <= 0x9F:
            parts.append(f"\\x{code:02x}")
        else:
            parts.append(char)
    return "".join(parts)


def version_text(version):
    return "—" if version is None else str(version)


def list_text(items):
    return ", ".join(escape_text(item) for item in items) if items else "нет"


def render_text(report, skills_dir):
    summary = report["summary"]
    lines = [
        f"Сравнение {escape_text(display_text(skills_dir))}: {report['base']}..{report['head']}",
        "Скиллов: добавлено {added}, удалено {removed}, изменено {modified}, "
        "некорректно {invalid}; ошибок: {errors}, на ревью: {reviews}".format(**summary),
    ]
    marks = {"added": "+", "removed": "-", "modified": "~", "invalid": "!"}
    for skill in report["skills"]:
        lines.append(
            "{mark} {name}: v{base} -> v{head} | поля: {fields} | тело: {body} | "
            "режим: {mode} | файлы: {files}".format(
                mark=marks[skill["status"]],
                name=escape_text(skill["name"]),
                base=version_text(skill["base_version"]),
                head=version_text(skill["head_version"]),
                fields=list_text(skill["changed_fields"]),
                body="да" if skill["body_changed"] else "нет",
                mode="да" if skill["mode_changed"] else "нет",
                files=list_text(skill["changed_files"]),
            )
        )
        for item in skill["findings"]:
            parts = [f"{item['level']} {item['code']}"]
            if item["field"] is not None:
                parts.append(f"поле={escape_text(item['field'])}")
            if item["side"] is not None:
                parts.append(f"сторона={escape_text(item['side'])}")
            parts.append(f"количество={item['count']}")
            lines.append("  " + " ".join(parts))
    return "\n".join(lines) + "\n"


def escape_json_controls(text):
    parts = []
    for char in text:
        code = ord(char)
        if code == 0x7F or 0x80 <= code <= 0x9F:
            parts.append(f"\\u{code:04x}")
        else:
            parts.append(char)
    return "".join(parts)


def render_json(report):
    return escape_json_controls(json.dumps(report, ensure_ascii=False, indent=2)) + "\n"


def main(argv=None):
    try:
        options = parse_args(sys.argv[1:] if argv is None else argv)
        if validate_skills.yaml is None:
            raise DiffError("нужен PyYAML (pip install -r requirements.txt)")
        report = run_diff(options)
    except SystemExit as exc:
        return exc.code if isinstance(exc.code, int) else 0
    except DiffError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    except Exception:
        print("ERROR: внутренняя ошибка", file=sys.stderr)
        return 2
    if options["json"]:
        sys.stdout.write(render_json(report))
    else:
        sys.stdout.write(render_text(report, options["skills_dir"]))
    return 1 if report["summary"]["errors"] else 0


if __name__ == "__main__":
    sys.exit(main())
