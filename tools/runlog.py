#!/usr/bin/env python3
"""Схема журнала прогонов: проверка записи, чтение и доведение до отчёта.

Журнал — это JSON Lines: одна запись на строку, файл только дополняется.
"""
import json
import os
import re
from datetime import datetime

VERDICTS = ("ok", "rejected", "needs-data", "aborted")
RUN_KINDS = ("real", "regression", "consistency")
FAILURE_CLASSES = ("skill", "selection", "executor", "spec", "environment", "reviewer", "human", "unknown")
SKILL_RE = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
FIELDS = (
    "ts",
    "skill",
    "version",
    "request",
    "branch",
    "exit_code",
    "verdict",
    "reviewer",
    "iterations",
    "human_override",
    "notes",
    "run_kind",
    "failure_class",
)
LIMITS = {"skill": 64, "request": 300, "branch": 100, "reviewer": 100, "notes": 500}

SECRET_RE = re.compile(
    r"""(?ix)
    -----BEGIN [A-Z0-9 ]*PRIVATE \s KEY-----
    | \b(?:bearer|basic)\s+[a-z0-9+/_.=-]+
    | \b[a-z][a-z0-9+.-]*://[^\s/@]+:[^\s/@]+@
    """
)
CREDENTIAL_RE = re.compile(
    r"""(?ix)
    (?:парол[а-яё]*|токен[а-яё]*|секрет[а-яё]*|token s?|password s?|passwd s?|secret s?|
       api[-_ ]?key s?|authorization s?|private[-_ ]?key s?)
    ["']?\s*
    (?P<sep>[:=])?
    \s*
    """
)
SAFE_VALUES = {
    "check", "ok", "yes", "no", "verify", "valid",
    "да", "нет", "есть", "ли", "действителен", "действительна", "действительно",
}
ASCII_TOKEN_RE = re.compile(r"[A-Za-z0-9+/_.@-]+")
EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
BLOB_RE = re.compile(r"[A-Za-z0-9+/=_-]{40,}")


def has_credential_value(value):
    """Ищет секрет после ключевого слова, не отклоняя обычные фразы после двоеточия.

    Явное присваивание через «:» или «=» отклоняется, если значение в кавычках
    или состоит из одного слова (кроме служебных вроде «check»). Без разделителя
    значение считается секретом, только если похоже на токен.
    """
    for match in CREDENTIAL_RE.finditer(value):
        sep = match.group("sep")
        rest = value[match.end():]
        if not rest:
            continue
        if sep in (":", "="):
            if rest[0] in "\"'":
                return True
            words = rest.split()
            if len(words) > 1:
                continue
            token = words[0].strip("\"'`.,;:!?()[]{}")
            if token and token.casefold() not in SAFE_VALUES:
                return True
            continue
        if rest[0] in "\"'":
            return True
        token = rest.split(None, 1)[0].strip("\"'`.,;:!?()[]{}")
        if not token or not ASCII_TOKEN_RE.fullmatch(token):
            continue
        if (len(token) >= 8 or any(char.isdigit() for char in token)
                or any(char in "_+/=@" for char in token)):
            return True
    return False


def looks_like_blob(value):
    """Длинная строка из букв разного регистра и цифр похожа на ключ или токен."""
    for match in BLOB_RE.finditer(value):
        chunk = match.group(0)
        if (
            any(char.isdigit() for char in chunk)
            and any(char.isupper() for char in chunk)
            and any(char.islower() for char in chunk)
        ):
            return True
    return False


def check_text(name, value, required=False):
    """Возвращает очищенный текст или бросает ValueError."""
    if value is None:
        if required:
            raise ValueError(f"поле {name} обязательно")
        return None
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"поле {name}: нужна непустая строка")
    value = value.strip()
    limit = LIMITS.get(name)
    if limit is not None and len(value) > limit:
        raise ValueError(f"поле {name}: длиннее {limit} символов")
    if SECRET_RE.search(value) or has_credential_value(value) or EMAIL_RE.search(value) or looks_like_blob(value):
        raise ValueError(
            f"поле {name}: похоже на секрет или персональные данные, запись отклонена. "
            "Переформулируй без значений и адресов"
        )
    return value


def check_timestamp(value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError("поле ts обязательно")
    try:
        text = value.strip()
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        parsed = datetime.fromisoformat(text)
    except ValueError as exc:
        raise ValueError("поле ts: нужен формат ISO 8601, например 2026-12-27T10:15:00+03:00") from exc
    if parsed.tzinfo is None:
        raise ValueError("поле ts: нужен часовой пояс")
    return parsed.isoformat()


def validate_record(record):
    """Проверяет запись и возвращает её в каноническом виде."""
    if not isinstance(record, dict):
        raise ValueError("запись должна быть объектом JSON")
    unknown = set(record) - set(FIELDS)
    if unknown:
        raise ValueError("неизвестные поля записи")

    out = {}
    out["ts"] = check_timestamp(record.get("ts"))
    out["skill"] = check_text("skill", record.get("skill"), required=True)
    if not SKILL_RE.fullmatch(out["skill"]):
        raise ValueError("поле skill: требуется имя скилла без пути")

    version = record.get("version")
    if type(version) is not int or version < 1:
        raise ValueError("поле version: нужно целое число не меньше 1")
    out["version"] = version

    out["request"] = check_text("request", record.get("request"), required=True)
    out["branch"] = check_text("branch", record.get("branch"))

    exit_code = record.get("exit_code")
    if exit_code is not None and type(exit_code) is not int:
        raise ValueError("поле exit_code: нужно целое число или null")
    out["exit_code"] = exit_code

    verdict = record.get("verdict")
    if verdict not in VERDICTS:
        raise ValueError(f"поле verdict: допустимы {', '.join(VERDICTS)}")
    out["verdict"] = verdict
    kind = record.get("run_kind", "real")
    if kind not in RUN_KINDS:
        raise ValueError("неизвестный тип прогона")
    out["run_kind"] = kind
    cause = record.get("failure_class")
    if cause is not None and (cause not in FAILURE_CLASSES or verdict != "rejected"):
        raise ValueError("failure_class допустим только для rejected и должен быть известным кодом")
    out["failure_class"] = cause or ("unknown" if verdict == "rejected" else None)

    out["reviewer"] = check_text("reviewer", record.get("reviewer"))

    iterations = record.get("iterations", 1)
    if type(iterations) is not int or iterations < 1:
        raise ValueError("поле iterations: нужно целое число не меньше 1")
    out["iterations"] = iterations

    override = record.get("human_override", False)
    if not isinstance(override, bool):
        raise ValueError("поле human_override: нужно true или false")
    out["human_override"] = override

    out["notes"] = check_text("notes", record.get("notes"))
    return out


def append_record(path, record):
    """Дописывает одну строку в конец файла, не изменяя прежние записи."""
    line = json.dumps(validate_record(record), ensure_ascii=False) + "\n"
    path.parent.mkdir(parents=True, exist_ok=True)

    def private_file(name, flags):
        return os.open(name, flags, 0o600)

    with open(path, "a+b", opener=private_file) as handle:
        if handle.seek(0, os.SEEK_END):
            handle.seek(-1, os.SEEK_END)
            if handle.read(1) != b"\n":
                line = "\n" + line
        handle.write(line.encode("utf-8"))


def unique_fields(pairs):
    record = dict(pairs)
    if len(record) != len(pairs):
        raise ValueError("повтор поля JSON")
    return record


def read_journal(path):
    """Возвращает список кортежей (номер строки, запись или None, ошибка или None)."""
    result = []
    with open(path, "r", encoding="utf-8") as handle:
        for number, line in enumerate(handle, start=1):
            if not line.strip():
                continue
            try:
                record = validate_record(json.loads(line, object_pairs_hook=unique_fields))
            except ValueError as exc:
                result.append((number, None, str(exc)))
                continue
            result.append((number, record, None))
    return result
