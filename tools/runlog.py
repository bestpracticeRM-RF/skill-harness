#!/usr/bin/env python3
"""Схема журнала прогонов: проверка записи, чтение и доведение до отчёта.

Журнал — это JSON Lines: одна запись на строку, файл только дополняется.
"""
import json
import os
import re
from datetime import datetime

VERDICTS = ("ok", "rejected", "needs-data", "aborted")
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
)
LIMITS = {"skill": 64, "request": 300, "branch": 100, "reviewer": 100, "notes": 500}

SECRET_RE = re.compile(
    r"(?i)(парол|token|токен|password|passwd|secret|секрет|api[-_ ]?key|apikey|authorization|bearer|private[-_ ]?key)"
)
EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
BLOB_RE = re.compile(r"[A-Za-z0-9+/=_-]{40,}")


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
    if SECRET_RE.search(value) or EMAIL_RE.search(value) or looks_like_blob(value):
        raise ValueError(
            f"поле {name}: похоже на секрет или персональные данные, запись отклонена. "
            "Переформулируй без значений, названий секретов и адресов"
        )
    return value


def check_timestamp(value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError("поле ts обязательно")
    try:
        parsed = datetime.fromisoformat(value.strip())
    except ValueError as exc:
        raise ValueError("поле ts: нужен формат ISO 8601, например 2026-12-27T10:15:00+03:00") from exc
    if parsed.tzinfo is None:
        raise ValueError("поле ts: нужен часовой пояс")
    return value.strip()


def validate_record(record):
    """Проверяет запись и возвращает её в каноническом виде."""
    if not isinstance(record, dict):
        raise ValueError("запись должна быть объектом JSON")
    unknown = set(record) - set(FIELDS)
    if unknown:
        raise ValueError(f"неизвестные поля: {', '.join(sorted(unknown))}")

    out = {}
    out["ts"] = check_timestamp(record.get("ts"))
    out["skill"] = check_text("skill", record.get("skill"), required=True)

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
    line = json.dumps(record, ensure_ascii=False) + "\n"
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND)
    try:
        os.write(descriptor, line.encode("utf-8"))
    finally:
        os.close(descriptor)


def read_journal(path):
    """Возвращает список кортежей (номер строки, запись или None, ошибка или None)."""
    result = []
    with open(path, "r", encoding="utf-8") as handle:
        for number, line in enumerate(handle, start=1):
            if not line.strip():
                continue
            try:
                record = validate_record(json.loads(line))
            except ValueError as exc:
                result.append((number, None, str(exc)))
                continue
            result.append((number, record, None))
    return result
