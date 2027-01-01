#!/usr/bin/env python3
"""Найти подходящие локальные скиллы по текстовому запросу.

Балл — сходство текста по правилам словаря, не вероятность успеха.
Команда ничего не запускает и требует решения человека или агента.
"""
import json
import os
import stat
import sys
import unicodedata
from pathlib import Path

import validate_skills
from trigger_similarity import ACTIONS, ALIASES, features, similarity

MAX_TOP = 100
MAX_QUERY_RUNES = 4096
MAX_STDIN_BYTES = 16384
ENV_TERMS = {"prod", "dev", "staging"}
SUBJECT_TERMS = frozenset(
    value
    for value in ALIASES.values()
    if value and value not in ACTIONS and value != "not" and value not in ENV_TERMS
)
USAGE = """Использование: skill-harness match [--root DIR] [--skills-dir DIR] [--top N] [--json] [--] ЗАПРОС

Найти кандидатов среди локальных скиллов по текстовому запросу.
  --root DIR        корень проекта
  --skills-dir DIR  каталог скиллов относительно корня, по умолчанию skills
  --top N           показать не больше N кандидатов, от 1 до 100, по умолчанию 3
  --json            вывести машинный отчёт
  --                завершить разбор флагов перед запросом
  -                 прочитать запрос из стандартного ввода до EOF

Запрос — один позиционный аргумент до 4096 кодовых точек. Для чувствительных
запросов используйте `-`, чтобы не передавать текст в аргументах процесса.
"""


class MatchError(Exception):
    def __init__(self, message, code=2):
        super().__init__(message)
        self.message = message
        self.code = code


def parse_bool(value):
    if value in ("1", "t", "T", "TRUE", "true", "True"):
        return True
    if value in ("0", "f", "F", "FALSE", "false", "False"):
        return False
    raise MatchError("неверные аргументы")


def parse_top(value):
    if value == "" or not all("0" <= char <= "9" for char in value):
        raise MatchError("неверные аргументы")
    significant = value.lstrip("0")
    if significant == "" or len(significant) > 3:
        raise MatchError("неверные аргументы")
    number = int(significant)
    if not 1 <= number <= MAX_TOP:
        raise MatchError("неверные аргументы")
    return number


def parse_args(argv):
    options = {
        "root": os.environ.get("SKILL_HARNESS_ROOT") or ".",
        "skills": "skills",
        "top": 3,
        "json": False,
        "help": False,
        "query": None,
    }
    values = {"root": "root", "skills-dir": "skills", "top": "top", "json": "json"}
    positional = []
    options_ended = False
    index = 0
    while index < len(argv):
        arg = argv[index]
        index += 1
        if not options_ended and arg == "--":
            options_ended = True
            continue
        if not options_ended and arg == "-":
            positional.append(arg)
            continue
        if not options_ended and arg in ("-h", "--help", "-help"):
            options["help"] = True
            return options
        if not options_ended and arg.startswith("-") and arg != "":
            raw = arg[2:] if arg.startswith("--") else arg[1:]
            if raw == "":
                raise MatchError("неверные аргументы")
            name, separator, value = raw.partition("=")
            if name not in values:
                raise MatchError("неверные аргументы")
            if name == "json":
                if separator:
                    options["json"] = parse_bool(value)
                else:
                    options["json"] = True
                continue
            if not separator:
                if index >= len(argv):
                    raise MatchError("неверные аргументы")
                value = argv[index]
                index += 1
            if name == "top":
                options["top"] = parse_top(value)
            else:
                options[values[name]] = value
            continue
        positional.append(arg)
    if not positional:
        raise MatchError("нужен запрос")
    if len(positional) > 1:
        raise MatchError("лишние аргументы")
    options["query"] = positional[0]
    return options


def read_query(raw_argument):
    if raw_argument == "-":
        data = sys.stdin.buffer.read(MAX_STDIN_BYTES + 1)
        if len(data) > MAX_STDIN_BYTES:
            raise MatchError("недопустимый запрос")
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            raise MatchError("недопустимый запрос")
    else:
        try:
            raw_argument.encode("utf-8")
        except UnicodeEncodeError:
            raise MatchError("недопустимый запрос")
        text = raw_argument
    if len(text) > MAX_QUERY_RUNES or "\x00" in text:
        raise MatchError("недопустимый запрос")
    if not any(unicodedata.category(char)[0] in ("L", "N") for char in text):
        raise MatchError("недопустимый запрос")
    return text


def valid_entry_name(name):
    return (
        len(name) <= validate_skills.MAX_NAME
        and validate_skills.NAME_RE.fullmatch(name) is not None
    )


def collection_error(name=None):
    if name is not None and valid_entry_name(name):
        return MatchError(f"повреждённая коллекция скиллов: {name}", 1)
    return MatchError("повреждённая коллекция скиллов", 1)


def load_collection(skills_dir):
    try:
        info = os.lstat(skills_dir)
    except FileNotFoundError:
        raise MatchError("каталог скиллов не найден")
    except OSError:
        raise MatchError("каталог скиллов недоступен")
    if stat.S_ISLNK(info.st_mode):
        raise collection_error(os.path.basename(os.path.normpath(skills_dir)))
    if not stat.S_ISDIR(info.st_mode):
        raise MatchError("каталог скиллов недоступен")
    try:
        entries = list(os.scandir(skills_dir))
    except OSError:
        raise MatchError("каталог скиллов недоступен")
    visible = [
        entry for entry in entries
        if not entry.name.startswith(".") and not entry.name.startswith("_")
    ]
    try:
        visible.sort(key=lambda entry: os.fsencode(entry.name))
    except (OSError, UnicodeEncodeError):
        visible.sort(key=lambda entry: entry.name)
    names = []
    for entry in visible:
        name = entry.name
        try:
            entry_info = entry.stat(follow_symlinks=False)
        except OSError:
            raise MatchError("каталог скиллов недоступен")
        if stat.S_ISLNK(entry_info.st_mode):
            raise collection_error(name)
        if stat.S_ISDIR(entry_info.st_mode):
            names.append(name)
    if not names:
        raise MatchError("каталог скиллов пуст")
    skills = []
    for name in names:
        if not valid_entry_name(name):
            raise collection_error(name)
        skill_dir = os.path.join(skills_dir, name)
        try:
            dir_info = os.lstat(skill_dir)
        except OSError:
            raise MatchError("каталог скиллов недоступен")
        if stat.S_ISLNK(dir_info.st_mode):
            raise collection_error(name)
        if not stat.S_ISDIR(dir_info.st_mode):
            raise MatchError("каталог скиллов недоступен")
        skill_file = os.path.join(skill_dir, "SKILL.md")
        try:
            file_info = os.lstat(skill_file)
        except FileNotFoundError:
            raise collection_error(name)
        except OSError:
            raise MatchError("ошибка чтения скилла")
        if stat.S_ISLNK(file_info.st_mode):
            raise collection_error(name)
        if not stat.S_ISREG(file_info.st_mode):
            raise collection_error(name)
        try:
            with open(skill_file, "rb") as handle:
                raw = handle.read()
        except OSError:
            raise MatchError("ошибка чтения скилла")
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            raise collection_error(name)
        data, _body, error = validate_skills.parse_front_matter(text)
        if error:
            raise collection_error(name)
        problems = validate_skills.Problems()
        validate_skills.check_contract(
            data, Path(name), problems, name, check_files=False,
            normalize=normalize_phrase,
        )
        if any(level == "ERROR" for level, _path, _message in problems.items):
            raise collection_error(name)
        skills.append({
            "name": name,
            "version": data["version"],
            "effects": data["effects"],
            "description": data["description"],
            "triggers": list(data["triggers"]),
            "not_for": list(data["not_for"]),
        })
    return skills


def match_space(char):
    return (
        char in "\t\n\v\f\r\x85"
        or unicodedata.category(char) in ("Zs", "Zl", "Zp")
    )


def normalize_phrase(phrase):
    words = []
    current = []
    for char in phrase:
        if match_space(char):
            if current:
                words.append("".join(current))
                current = []
        else:
            current.append(char)
    if current:
        words.append("".join(current))
    return " ".join(words).casefold()


def profile_env_terms(profile):
    return profile[0] & ENV_TERMS


def env_conflict(query_profile, phrase_profile):
    left = profile_env_terms(query_profile)
    right = profile_env_terms(phrase_profile)
    return bool(left and right and left.isdisjoint(right))


def topic_mismatch(query_profile, phrase_profile):
    query_subject = query_profile[0] & SUBJECT_TERMS
    phrase_subject = phrase_profile[0] & SUBJECT_TERMS
    if not query_subject or not phrase_subject:
        return False
    query_without_status = query_subject - {"status"}
    phrase_without_status = phrase_subject - {"status"}
    if query_without_status and phrase_without_status:
        left, right = query_without_status, phrase_without_status
    else:
        left, right = query_subject, phrase_subject
    if not left.isdisjoint(right):
        return False
    if (
        ("database" in left and "postgres" in right)
        or ("postgres" in left and "database" in right)
    ):
        return False
    return True


def phrase_score(query_normalized, query_profile, raw_phrase, *, check_topic=True):
    phrase_normalized = normalize_phrase(raw_phrase)
    phrase_profile = features(phrase_normalized)
    if env_conflict(query_profile, phrase_profile):
        return 0, True
    if phrase_normalized == query_normalized:
        return 100, False
    if check_topic and topic_mismatch(query_profile, phrase_profile):
        return 0, False
    return min(99, similarity(query_profile, phrase_profile)), False


def match_skills(skills, query, top):
    query_normalized = normalize_phrase(query)
    query_profile = features(query_normalized)
    candidates = []
    for skill in skills:
        trigger_best = 0
        trigger_count = len(skill["triggers"])
        all_triggers_conflict = trigger_count > 0
        for phrase in skill["triggers"]:
            score, conflict = phrase_score(query_normalized, query_profile, phrase)
            if not conflict:
                all_triggers_conflict = False
            if score > trigger_best:
                trigger_best = score
        exclude_best = 0
        for phrase in skill["not_for"]:
            score, _conflict = phrase_score(
                query_normalized, query_profile, phrase, check_topic=False
            )
            if score > exclude_best:
                exclude_best = score
        description_profile = features(normalize_phrase(skill["description"]))
        description_score = 0
        if (
            not all_triggers_conflict
            and not env_conflict(query_profile, description_profile)
            and not topic_mismatch(query_profile, description_profile)
        ):
            description_score = 80 * similarity(query_profile, description_profile) // 100
        total_score = max(trigger_best, description_score)
        if trigger_best == 100:
            reason = "exact_trigger"
        elif trigger_best >= description_score:
            reason = "similar_trigger"
        else:
            reason = "description"
        if exclude_best == 100 or (exclude_best >= 75 and exclude_best >= total_score):
            continue
        if total_score < 60:
            continue
        candidates.append({
            "name": skill["name"],
            "version": skill["version"],
            "effects": skill["effects"],
            "score": total_score,
            "reason": reason,
        })
    candidates.sort(key=lambda item: (-item["score"], item["name"]))
    total = len(candidates)
    if total == 0:
        status = "no_match"
    elif total == 1:
        status = "matched"
    elif candidates[0]["score"] == 100:
        status = "matched" if candidates[1]["score"] < 100 else "ambiguous"
    elif candidates[0]["score"] - candidates[1]["score"] <= 5:
        status = "ambiguous"
    else:
        status = "matched"
    return {
        "schema_version": 1,
        "status": status,
        "total": total,
        "matches": candidates[:min(top, total)],
    }


def render_json(result):
    return json.dumps(result, ensure_ascii=False, indent=2) + "\n"


def render_text(result):
    if result["status"] == "no_match":
        return "no_match (0/0)\n"
    lines = [f"{result['status']} ({len(result['matches'])}/{result['total']})"]
    for index, item in enumerate(result["matches"], start=1):
        lines.append(
            f"{index}. {item['name']} [{item['score']}%] "
            f"{item['reason']} v{item['version']} effects={item['effects']}"
        )
    return "\n".join(lines) + "\n"


def silence_stdout():
    stream = sys.stdout
    if stream is None:
        return
    try:
        fd = stream.fileno()
    except (AttributeError, OSError, ValueError):
        return
    try:
        devnull = os.open(os.devnull, os.O_WRONLY)
        try:
            os.dup2(devnull, fd)
        finally:
            os.close(devnull)
    except OSError:
        pass


def write_output(text):
    data = text.encode("utf-8")
    try:
        stream = sys.stdout
        if stream is None:
            raise OSError("stdout недоступен")
        binary = getattr(stream, "buffer", None)
        if binary is not None:
            binary.write(data)
            binary.flush()
        else:
            stream.write(text)
            stream.flush()
        return 0
    except (AttributeError, OSError, ValueError):
        silence_stdout()
        try:
            error_stream = sys.stderr
            if error_stream is not None:
                error_stream.write("ERROR: ошибка записи результата\n")
                error_stream.flush()
        except (AttributeError, OSError, ValueError):
            pass
        return 2


def main(argv=None):
    try:
        options = parse_args(sys.argv[1:] if argv is None else argv)
        if options["help"]:
            return write_output(USAGE)
        if validate_skills.yaml is None:
            raise MatchError("нужен PyYAML (pip install -r requirements.txt)")
        query = read_query(options["query"])
        root = os.path.abspath(options["root"])
        skills_dir = options["skills"]
        if os.path.isabs(skills_dir):
            skills_dir = os.path.normpath(skills_dir)
        else:
            skills_dir = os.path.normpath(os.path.join(root, skills_dir))
        skills = load_collection(skills_dir)
        result = match_skills(skills, query, options["top"])
    except MatchError as exc:
        print(f"ERROR: {exc.message}", file=sys.stderr)
        return exc.code
    except Exception:
        print("ERROR: внутренняя ошибка", file=sys.stderr)
        return 2
    output = render_json(result) if options["json"] else render_text(result)
    return write_output(output)


if __name__ == "__main__":
    sys.exit(main())
