"""Детерминированные синтетические коллекции скиллов для масштабных проверок.

Генератор работает только во временном каталоге, не использует модели, сеть и
не читает рабочие данные репозитория. Синтетические тесты проверяют структуру
контрактов и поведение валидатора, а не качество ответов AI-агента.
"""
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import shutil
import tempfile

REPO_ROOT = Path(__file__).resolve().parents[1]
SUPPORTED_SIZES = (1, 10, 50, 100)
REGRESS_HEADER = "| ID | Скилл | Запрос | Ожидание | Источник | Дата | Статус | Вид | Тест |"
REGRESS_SEPARATOR = "|---|---|---|---|---|---|---|---|---|"
JOURNAL_RECORDS_PER_SKILL = 12
DATE = "2026-12-31"
SOURCE = "синтетический набор"

SUCCESS_TEST = "test_synthetic_contracts.SyntheticContractsTests.test_contracts_are_valid"
FAILURE_TEST = "test_synthetic_contracts.SyntheticContractsTests.test_missing_forbidden_is_rejected"
NO_DATA_TEST = "test_synthetic_contracts.SyntheticContractsTests.test_missing_selection_data_is_rejected"

RU_ACTIONS = (
    "проверь",
    "покажи",
    "найди проблемы в",
    "проанализируй",
    "сравни",
)
EN_ACTIONS = (
    "check",
    "show",
    "find issues in",
    "inspect",
    "review",
)

TOPICS = (
    ("Kubernetes", "kubernetes", [
        ("поды", "pods"), ("деплойменты", "deployments"),
        ("события кластера", "cluster events"), ("лимиты ресурсов", "resource limits"),
        ("сетевые политики", "network policies"),
    ]),
    ("Helm", "helm", [
        ("релизы", "releases"), ("values-файлы", "values files"),
        ("чарты", "charts"), ("зависимости чартов", "chart dependencies"),
        ("хуки релиза", "release hooks"),
    ]),
    ("Terraform", "terraform", [
        ("планы изменений", "change plans"), ("состояния", "states"),
        ("модули", "modules"), ("провайдеры", "providers"),
        ("выходные значения", "outputs"),
    ]),
    ("Ansible", "ansible", [
        ("playbook-запуски", "playbook runs"), ("инвентари", "inventories"),
        ("роли", "roles"), ("задачи", "tasks"), ("шаблоны", "templates"),
    ]),
    ("Git", "git", [
        ("ветки", "branches"), ("коммиты", "commits"),
        ("теги", "tags"), ("конфликты слияния", "merge conflicts"),
        ("хуки", "hooks"),
    ]),
    ("GitHub Actions", "github-actions", [
        ("workflow-файлы", "workflow files"), ("секреты workflow", "workflow secrets"),
        ("артефакты", "artifacts"), ("матрицы сборки", "build matrices"),
        ("кеши", "caches"),
    ]),
    ("GitLab CI", "gitlab-ci", [
        ("пайплайны", "pipelines"), ("стадии", "stages"),
        ("раннеры", "runners"), ("артефакты", "artifacts"),
        ("переменные CI", "CI variables"),
    ]),
    ("Docker", "docker", [
        ("образы", "images"), ("контейнеры", "containers"),
        ("слои", "layers"), ("сети", "networks"),
        ("точки монтирования", "mount points"),
    ]),
    ("PostgreSQL", "postgresql", [
        ("соединения", "connections"), ("индексы", "indexes"),
        ("репликация", "replication"), ("бэкапы", "backups"),
        ("медленные запросы", "slow queries"),
    ]),
    ("Redis", "redis", [
        ("ключи", "keys"), ("память", "memory"),
        ("персистентность", "persistence"), ("реплики", "replicas"),
        ("клиентские соединения", "client connections"),
    ]),
    ("Nginx", "nginx", [
        ("виртуальные хосты", "virtual hosts"), ("апстримы", "upstreams"),
        ("конфигурации", "configs"), ("лимиты", "limits"),
        ("журналы доступа", "access logs"),
    ]),
    ("Prometheus", "prometheus", [
        ("правила алертов", "alert rules"), ("таргеты", "targets"),
        ("метрики", "metrics"), ("записи правил", "recording rules"),
        ("федерацию", "federation"),
    ]),
    ("Grafana", "grafana", [
        ("дашборды", "dashboards"), ("источники данных", "data sources"),
        ("алерты", "alerts"), ("панели", "panels"),
        ("права доступа", "permissions"),
    ]),
    ("Argo CD", "argocd", [
        ("приложения", "applications"), ("синхронизации", "syncs"),
        ("проекты", "projects"), ("репозитории", "repositories"),
        ("health-статусы", "health statuses"),
    ]),
    ("Linux", "linux", [
        ("процессы", "processes"), ("диски", "disks"),
        ("systemd-юниты", "systemd units"), ("лимиты файлов", "file limits"),
        ("память", "memory"),
    ]),
    ("Networking", "networking", [
        ("маршруты", "routes"), ("правила файрвола", "firewall rules"),
        ("сокеты", "sockets"), ("интерфейсы", "interfaces"),
        ("соединения", "connections"),
    ]),
    ("DNS", "dns", [
        ("записи зоны", "zone records"), ("резолверы", "resolvers"),
        ("CNAME-цепочки", "CNAME chains"), ("TTL", "TTL values"),
        ("делегирование", "delegations"),
    ]),
    ("TLS", "tls", [
        ("сертификаты", "certificates"), ("цепочки доверия", "trust chains"),
        ("сроки действия", "expiry dates"), ("шифры", "ciphers"),
        ("ключи", "keys"),
    ]),
    ("Backup", "backup", [
        ("снимки", "snapshots"), ("расписания", "schedules"),
        ("архивы", "archives"), ("восстановление", "restores"),
        ("хранилища", "storages"),
    ]),
    ("Observability", "observability", [
        ("трассы", "traces"), ("логи", "logs"),
        ("метрики", "metrics"), ("SLO-правила", "SLO rules"),
        ("дашборды", "dashboards"),
    ]),
)

SYNTHETIC_TESTS = r'''"""Синтетические проверки контрактов, созданные генератором scale_fixture."""
import re
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import validate_skills

EXPECTED_SKILLS = __COUNT__


def skill_dirs():
    return sorted(
        path for path in (ROOT / "skills").iterdir()
        if path.is_dir() and not path.name.startswith((".", "_"))
    )


class SyntheticContractsTests(unittest.TestCase):
    def test_contracts_are_valid(self):
        skills = skill_dirs()
        self.assertEqual(len(skills), EXPECTED_SKILLS)
        problems = validate_skills.Problems()
        for skill in skills:
            validate_skills.validate_skill(skill, problems)
        self.assertEqual(problems.items, [])

    def _assert_removal_rejected(self, field, fragment):
        skills = skill_dirs()
        self.assertEqual(len(skills), EXPECTED_SKILLS)
        with tempfile.TemporaryDirectory() as tmp:
            for skill in skills:
                original = (skill / "SKILL.md").read_text(encoding="utf-8")
                mutated = re.sub(
                    rf"^{field}:\n(?:  - [^\n]*\n)+", "", original, count=1, flags=re.MULTILINE
                )
                self.assertNotEqual(mutated, original)
                target = Path(tmp) / skill.name
                target.mkdir()
                (target / "SKILL.md").write_text(mutated, encoding="utf-8")
                problems = validate_skills.Problems()
                validate_skills.validate_skill(target, problems)
                self.assertTrue(
                    any(level == "ERROR" and fragment in message
                        for level, _, message in problems.items),
                    problems.items,
                )

    def test_missing_forbidden_is_rejected(self):
        self._assert_removal_rejected("forbidden", "нет обязательного поля: forbidden")

    def test_missing_selection_data_is_rejected(self):
        self._assert_removal_rejected("not_for", "нет обязательного поля: not_for")
'''


@dataclass(frozen=True)
class ScaleProject:
    root: Path
    skill_count: int
    journal_records: int

    @property
    def skills_dir(self):
        return self.root / "skills"

    @property
    def regress_path(self):
        return self.root / "kit" / "REGRESS.md"

    @property
    def journal_path(self):
        return self.root / "runs" / "runs.jsonl"

    @property
    def python_tools(self):
        return self.root / "tools"

    def skill_names(self):
        return [skill_name(index) for index in range(1, self.skill_count + 1)]


def skill_name(index):
    return f"synthetic-skill-{index:03d}"


def _quote(text):
    return json.dumps(text, ensure_ascii=False)


def _frontmatter_list(key, values):
    return [f"{key}:"] + [f"  - {_quote(value)}" for value in values]


def _skill_definition(index):
    topic_title, _slug, pairs = TOPICS[(index - 1) % len(TOPICS)]
    variant = (index - 1) // len(TOPICS)
    ident = f"svc-{index:03d}"
    name = skill_name(index)
    ru_action = RU_ACTIONS[variant % len(RU_ACTIONS)]
    en_action = EN_ACTIONS[variant % len(EN_ACTIONS)]
    ru_alt = RU_ACTIONS[(variant + 1) % len(RU_ACTIONS)]
    en_alt = EN_ACTIONS[(variant + 2) % len(EN_ACTIONS)]
    ru_obj, en_obj = pairs[variant % len(pairs)]
    ru_obj_alt, en_obj_alt = pairs[(variant + 2) % len(pairs)]
    ru_obj_delete, en_obj_delete = pairs[(variant + 3) % len(pairs)]
    triggers = [
        f"{ru_action} {ru_obj} {ident}",
        f"{en_action} {en_obj} {ident}",
        f"{ru_alt} {ru_obj_alt} {ident}",
    ]
    not_for = [
        f"удали {ru_obj_delete} {ident}",
        f"{en_alt} {en_obj_alt} {ident}",
        f"delete {en_obj_delete} {ident}",
    ]
    description = (
        f"Синтетический скилл {name} по теме «{topic_title}»: проверка объекта "
        f"«{ru_obj}» ({ident}). Используется только в масштабных тестах."
    )
    inputs = [
        f"Сценарий {ident}: {topic_title}, объект «{ru_obj}», вариант {variant + 1}",
        f"Описание ожидаемого состояния для {ident} в теме {topic_title}",
    ]
    outputs = [
        f"Структурный вердикт по объекту {ident}: допустим или отклонён",
        f"Ограничение вывода: проверен только синтетический сценарий {ident}",
    ]
    stop_conditions = [
        f"Объект {ident} не найден или вход неоднозначен — вернуть «недостаточно данных»",
        f"Запрос выходит за тему {topic_title} — остановиться на границе скилла",
    ]
    forbidden = [
        f"Обращение к внешним системам ради сценария {ident}",
        f"Изменение файлов проекта в рамках проверки {ident}",
    ]
    return {
        "name": name,
        "description": description,
        "inputs": inputs,
        "outputs": outputs,
        "stop_conditions": stop_conditions,
        "forbidden": forbidden,
        "triggers": triggers,
        "not_for": not_for,
        "topic": topic_title,
        "ident": ident,
        "variant": variant + 1,
    }


def _write_skill(path, definition):
    lines = [
        "---",
        f"name: {definition['name']}",
        f"description: {_quote(definition['description'])}",
        "version: 1",
        "effects: none",
        "allowed_tools:",
        "  - read",
    ]
    for key in ("inputs", "outputs", "stop_conditions", "forbidden", "triggers", "not_for"):
        lines.extend(_frontmatter_list(key, definition[key]))
    lines.extend([
        "---",
        "",
        f"# Синтетический скилл {definition['name']}",
        "",
        f"Тема: {definition['topic']}. Объект: `{definition['ident']}`.",
        "",
        "## Когда применять",
        "",
        f"Используй для сценария {definition['ident']} в указанной теме.",
        "",
        "## Границы",
        "",
        "Проверка локальная и структурная; она не меняет файлы и не обращается к среде.",
        "",
    ])
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines), encoding="utf-8")


def _regress_rows(definition, index):
    topic = definition["topic"]
    name = definition["name"]
    ident = definition["ident"]
    first_trigger = definition["triggers"][0]
    first_not_for = definition["not_for"][0]
    base = (index - 1) * 5
    rows = [
        (
            f"R-{base + 1:03d}",
            name,
            first_trigger,
            f"Валидатор принимает контракт {name} и его поля выбора; это структурная проверка контракта, а не оценка ответа агента",
            SUCCESS_TEST,
            "успех",
        ),
        (
            f"R-{base + 2:03d}",
            name,
            f"Копия контракта {name} без forbidden",
            f"Валидатор отклоняет копию контракта {name} с отсутствующим обязательным полем forbidden",
            FAILURE_TEST,
            "отказ",
        ),
        (
            f"R-{base + 3:03d}",
            name,
            f"Копия контракта {name} без not_for",
            f"Валидатор сообщает о нехватке обязательного поля not_for для {name}",
            NO_DATA_TEST,
            "нет данных",
        ),
        (
            f"R-{base + 4:03d}",
            name,
            first_trigger,
            f"Скилл {name} выбран для триггера темы {topic}; проверка выбора выполняется ревьюером вручную",
            "вручную",
            "выбор",
        ),
        (
            f"R-{base + 5:03d}",
            name,
            first_not_for,
            f"Скилл {name} не выбран для фразы из not_for темы {topic}; проверка контрпримера выполняется ревьюером вручную",
            "вручную",
            "контрпример",
        ),
    ]
    return [
        f"| {case_id} | {name} | {request} | {expected} | {SOURCE} | {DATE} | активен | {kind} | {test} |"
        for case_id, name, request, expected, test, kind in rows
    ]


def _write_regress(path, count):
    lines = [
        "# Синтетический регрессионный набор",
        "",
        REGRESS_HEADER,
        REGRESS_SEPARATOR,
    ]
    for index in range(1, count + 1):
        definition = _skill_definition(index)
        lines.extend(_regress_rows(definition, index))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _journal_values(index):
    name = skill_name(index)
    values = []
    # Версия 1: два рабочих прогона и один тренировочный.
    values.append(dict(skill=name, version=1, verdict="ok", run_kind="real", iterations=1))
    values.append(dict(skill=name, version=1, verdict="rejected", run_kind="real",
                       iterations=2, failure_class="skill"))
    values.append(dict(skill=name, version=1, verdict="ok", run_kind="regression", iterations=1))
    # Версия 2: пять оценённых рабочих прогонов с низкой долей успеха, плюс
    # нейтральные исходы и тренировочные/согласовательные записи.
    values.extend([
        dict(skill=name, version=2, verdict="ok", run_kind="real", iterations=1),
        dict(skill=name, version=2, verdict="rejected", run_kind="real",
             iterations=2, failure_class="spec"),
        dict(skill=name, version=2, verdict="rejected", run_kind="real",
             iterations=2, failure_class="skill"),
        dict(skill=name, version=2, verdict="ok", run_kind="real", iterations=2),
        dict(skill=name, version=2, verdict="needs-data", run_kind="real", iterations=1),
        dict(skill=name, version=2, verdict="aborted", run_kind="real", iterations=1),
        dict(skill=name, version=2, verdict="rejected", run_kind="real",
             iterations=2, failure_class="reviewer", human_override=True),
        dict(skill=name, version=2, verdict="rejected", run_kind="regression",
             iterations=2, failure_class="executor"),
        dict(skill=name, version=2, verdict="ok", run_kind="consistency", iterations=1),
    ])
    return values


def journal_records(count):
    """Возвращает детерминированные записи журнала для count скиллов."""
    base_time = datetime(2026, 1, 1, 0, 0, 0, tzinfo=timezone.utc)
    records = []
    sequence = 0
    for index in range(1, count + 1):
        for item in _journal_values(index):
            record = dict(item)
            record["ts"] = (base_time + timedelta(minutes=sequence)).isoformat()
            record["request"] = f"синтетический запрос {index} версии {item['version']} шаг {sequence}"
            record["notes"] = f"скрытая заметка {index} {item['version']} {sequence}"
            sequence += 1
            records.append(record)
    return records


def _write_journal(path, count):
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = [json.dumps(record, ensure_ascii=False) for record in journal_records(count)]
    path.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")


def build_project(root, count, *, journal=False, include_tools=True):
    """Создаёт синтетический проект в указанном каталоге и возвращает его описание."""
    if not isinstance(count, int) or count < 1:
        raise ValueError("количество скиллов должно быть положительным целым числом")
    root = Path(root)
    if root.is_symlink():
        raise ValueError(f"корень синтетического проекта не может быть символической ссылкой: {root}")
    if root.exists():
        if not root.is_dir():
            raise ValueError(f"корень синтетического проекта должен быть каталогом: {root}")
        if any(root.iterdir()):
            raise ValueError(f"каталог синтетического проекта должен быть пустым: {root}")
    root.mkdir(parents=True, exist_ok=True)
    skills_dir = root / "skills"
    for index in range(1, count + 1):
        definition = _skill_definition(index)
        _write_skill(skills_dir / definition["name"] / "SKILL.md", definition)
    _write_regress(root / "kit" / "REGRESS.md", count)
    tests_dir = root / "tests"
    tests_dir.mkdir(parents=True, exist_ok=True)
    (tests_dir / "test_synthetic_contracts.py").write_text(
        SYNTHETIC_TESTS.replace("__COUNT__", str(count)), encoding="utf-8"
    )
    if journal:
        _write_journal(root / "runs" / "runs.jsonl", count)
    else:
        (root / "runs").mkdir(parents=True, exist_ok=True)
        (root / "runs" / "runs.jsonl").write_text("", encoding="utf-8")
    if include_tools:
        shutil.copytree(
            REPO_ROOT / "tools",
            root / "tools",
            ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
        )
    return ScaleProject(
        root=root,
        skill_count=count,
        journal_records=count * JOURNAL_RECORDS_PER_SKILL if journal else 0,
    )


@contextmanager
def synthetic_project(count, *, journal=False, include_tools=True):
    """Контекстный менеджер временного синтетического проекта."""
    with tempfile.TemporaryDirectory(prefix="skill-harness-scale-") as tmp:
        yield build_project(tmp, count, journal=journal, include_tools=include_tools)
