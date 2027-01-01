"""Детерминированная коллекция и разметка для оценки качества match.

Данные синтетические: 10 вымышленных сервисов, 5 задач DevOps и 2 окружения.
Ожидания задаются таблицей «сервис, задача, окружение» до запуска алгоритма.
"""
from pathlib import Path
import hashlib
import json
import re

import diff_fixture as fx

FIXTURE_VERSION = 1
TOP = 3

SERVICES = (
    "zephyrion",
    "vorlune",
    "quibex",
    "tarnvik",
    "mirelune",
    "draxon",
    "solvane",
    "kestrix",
    "brimwold",
    "nyxara",
)

ENVS = (
    ("prod", "production"),
    ("dev", "development"),
)

TASKS = (
    {
        "slug": "pod-logs",
        "ru_core": "логи пода",
        "en_core": "pod logs",
        "ru_action": "посмотри",
        "en_action": "show",
        "ru_para_action": "выведи",
        "en_para_action": "read",
        "ru_paraphrase": "журнал пода",
        "en_paraphrase": "container logs",
        "ru_natural": "пропали логи пода, что случилось?",
        "en_natural": "the pod logs are missing, what happened?",
    },
    {
        "slug": "deployment-status",
        "ru_core": "статус deployment",
        "en_core": "deployment status",
        "ru_action": "проверь",
        "en_action": "check",
        "ru_para_action": "проверь",
        "en_para_action": "inspect",
        "ru_paraphrase": "состояние деплоймента",
        "en_paraphrase": "deployment state",
        "ru_natural": "deployment завис, какой у него статус?",
        "en_natural": "the deployment seems stuck, what is its status?",
    },
    {
        "slug": "k8s-events",
        "ru_core": "события kubernetes",
        "en_core": "kubernetes events",
        "ru_action": "покажи",
        "en_action": "show",
        "ru_para_action": "выведи",
        "en_para_action": "list",
        "ru_paraphrase": "события кластера",
        "en_paraphrase": "cluster events",
        "ru_natural": "что происходит с событиями kubernetes?",
        "en_natural": "what is going on with kubernetes events?",
    },
    {
        "slug": "cert-check",
        "ru_core": "проверка сертификата",
        "en_core": "certificate check",
        "ru_action": "проверь",
        "en_action": "verify",
        "ru_para_action": "проверь",
        "en_para_action": "validate",
        "ru_paraphrase": "срок сертификата",
        "en_paraphrase": "certificate expiry",
        "ru_natural": "сертификат истекает, проверь его срок",
        "en_natural": "the certificate is expiring, verify its expiry",
    },
    {
        "slug": "pipeline-errors",
        "ru_core": "ошибки pipeline",
        "en_core": "pipeline errors",
        "ru_action": "диагностируй",
        "en_action": "diagnose",
        "ru_para_action": "диагностируй",
        "en_para_action": "troubleshoot",
        "ru_paraphrase": "ошибки пайплайна",
        "en_paraphrase": "failing pipeline errors",
        "ru_natural": "пайплайн падает с ошибкой, диагностируй причину",
        "en_natural": "the pipeline is crashing with errors, diagnose it",
    },
)

GROUPS = ("positive", "negative", "ambiguous")
POSITIVE_KINDS = ("positive_exact", "positive_paraphrase", "positive_natural")


class FixtureError(ValueError):
    """Ошибка описания или разметки фикстуры."""


def skill_name(service, task, env):
    return f"{service}-{task['slug']}-{env}"


def skill_description(service, task, env, env_alias):
    return (
        f"Задача «{task['ru_core']}» / {task['en_core']} для сервиса {service} "
        f"в окружении {env} ({env_alias}). Проверка только для {env}."
    )


def skill_triggers(service, task, env):
    return (
        f"{task['ru_core']} {service} в {env}",
        f"{task['ru_action']} {task['ru_core']} {service} в {env}",
        f"{task['en_core']} {service} in {env}",
        f"{task['en_action']} {task['en_core']} for {service} in {env}",
    )


def skill_not_for(service, task, env):
    return (
        f"удали {task['ru_core']} {service} в {env}",
        f"измени {task['ru_core']} {service} в {env}",
        f"remove {task['en_core']} for {service} in {env}",
        f"update {task['en_core']} for {service} in {env}",
    )


def iter_skills():
    for service in SERVICES:
        for task in TASKS:
            for env, env_alias in ENVS:
                yield {
                    "name": skill_name(service, task, env),
                    "service": service,
                    "task": task["slug"],
                    "env": env,
                    "description": skill_description(service, task, env, env_alias),
                    "triggers": skill_triggers(service, task, env),
                    "not_for": skill_not_for(service, task, env),
                }


def skill_text(skill):
    return fx.make_skill(
        skill["name"],
        version=1,
        description=skill["description"],
        triggers=skill["triggers"],
        not_for=skill["not_for"],
    )


def build_project(root):
    root = Path(root)
    if root.is_symlink():
        raise FixtureError("корень фикстуры не может быть симлинком")
    if root.exists():
        if not root.is_dir():
            raise FixtureError("корень фикстуры должен быть каталогом")
        if any(root.iterdir()):
            raise FixtureError("каталог фикстуры должен быть пустым")
    root.mkdir(parents=True, exist_ok=True)
    skills = root / "skills"
    skills.mkdir()
    for skill in iter_skills():
        directory = skills / skill["name"]
        directory.mkdir()
        (directory / "SKILL.md").write_bytes(skill_text(skill).encode("utf-8"))
    return root


def build_cases():
    cases = []
    for service in SERVICES:
        for task in TASKS:
            prod = skill_name(service, task, "prod")
            dev = skill_name(service, task, "dev")
            for env, env_alias in ENVS:
                target = skill_name(service, task, env)
                common = f"{service}-{task['slug']}-{env}"
                for lang in ("ru", "en"):
                    if lang == "ru":
                        core = task["ru_core"]
                        exact_query = f"{core} {service} в {env}"
                        paraphrase_query = (
                            f"в {env_alias} {task['ru_para_action']} "
                            f"{task['ru_paraphrase']} у сервиса {service}"
                        )
                        natural_query = (
                            f"Сервис {service} в {env}: {task['ru_natural']}"
                        )
                    else:
                        core = task["en_core"]
                        exact_query = f"{core} {service} in {env}"
                        paraphrase_query = (
                            f"in {env_alias}, {task['en_para_action']} "
                            f"{task['en_paraphrase']} for {service}"
                        )
                        natural_query = (
                            f"{service} in {env}: {task['en_natural']}"
                        )
                    for kind, query in (
                        ("positive_exact", exact_query),
                        ("positive_paraphrase", paraphrase_query),
                        ("positive_natural", natural_query),
                    ):
                        cases.append({
                            "id": f"pos-{lang}-{common}-{kind.rsplit('_', 1)[1]}",
                            "lang": lang,
                            "kind": kind,
                            "query": query,
                            "expected": [target],
                        })

            for lang in ("ru", "en"):
                if lang == "ru":
                    core = task["ru_core"]
                    staging_query = f"{core} {service} в staging"
                    action_query = f"удалить {core} {service} в prod"
                    ambiguous_queries = (
                        f"{core} {service}",
                        f"{task['ru_para_action']} {core} {service}",
                    )
                else:
                    core = task["en_core"]
                    staging_query = f"{core} {service} in staging"
                    action_query = f"delete {core} for {service} in prod"
                    ambiguous_queries = (
                        f"{core} {service}",
                        f"{task['en_para_action']} {core} for {service}",
                    )
                base = f"{service}-{task['slug']}"
                cases.append({
                    "id": f"neg-{lang}-{base}-staging",
                    "lang": lang,
                    "kind": "negative_staging",
                    "query": staging_query,
                    "expected": [],
                })
                cases.append({
                    "id": f"neg-{lang}-{base}-action",
                    "lang": lang,
                    "kind": "negative_action",
                    "query": action_query,
                    "expected": [],
                })
                for index, query in enumerate(ambiguous_queries, start=1):
                    cases.append({
                        "id": f"amb-{lang}-{base}-{index}",
                        "lang": lang,
                        "kind": "ambiguous",
                        "query": query,
                        "expected": [prod, dev],
                    })
    cases.sort(key=lambda case: case["id"])
    return cases


def normalize_query(query):
    return re.sub(r"\s+", " ", query).strip().casefold()


def group_of(kind):
    if kind == "ambiguous":
        return "ambiguous"
    if kind.startswith("positive_"):
        return "positive"
    if kind.startswith("negative_"):
        return "negative"
    raise FixtureError(f"неизвестный вид случая: {kind}")


def validate_cases(cases):
    skills = list(iter_skills())
    skill_names = {skill["name"] for skill in skills}
    skill_meta = {skill["name"]: skill for skill in skills}
    triggers = {}
    for skill in skills:
        triggers[skill["name"]] = {
            normalize_query(phrase) for phrase in skill["triggers"]
        }
    all_triggers = set().union(*triggers.values())
    errors = []
    if len(cases) != 1000:
        errors.append(f"ожидалось 1000 запросов, получено {len(cases)}")
    ids = set()
    queries = {}
    counts = {
        ("total", "all"): len(cases),
        ("lang", "ru"): 0,
        ("lang", "en"): 0,
    }
    for case in cases:
        if set(case) != {"id", "lang", "kind", "query", "expected"}:
            errors.append(f"неверный набор полей у {case.get('id')!r}")
            continue
        case_id = case["id"]
        if not isinstance(case_id, str) or not case_id:
            errors.append("пустой id")
            continue
        if case_id in ids:
            errors.append(f"дубликат id: {case_id}")
        ids.add(case_id)
        if case["lang"] not in ("ru", "en"):
            errors.append(f"{case_id}: неверный язык {case['lang']!r}")
        else:
            counts[("lang", case["lang"])] = counts.get(("lang", case["lang"]), 0) + 1
        query = case["query"]
        if not isinstance(query, str) or not query.strip():
            errors.append(f"{case_id}: пустой запрос")
            continue
        normalized = normalize_query(query)
        if normalized in queries:
            errors.append(
                f"{case_id}: запрос совпадает с {queries[normalized]} после нормализации"
            )
        queries[normalized] = case_id
        try:
            group = group_of(case["kind"])
        except FixtureError as exc:
            errors.append(f"{case_id}: {exc}")
            continue
        key = ("group", group)
        counts[key] = counts.get(key, 0) + 1
        lang_key = ("group_lang", group, case["lang"])
        counts[lang_key] = counts.get(lang_key, 0) + 1
        kind_key = ("kind_lang", case["kind"], case["lang"])
        counts[kind_key] = counts.get(kind_key, 0) + 1
        expected = case["expected"]
        if not isinstance(expected, list) or not all(
            isinstance(name, str) and name in skill_names for name in expected
        ):
            errors.append(f"{case_id}: ожидание ссылается на неизвестный скилл")
            continue
        if len(set(expected)) != len(expected):
            errors.append(f"{case_id}: повторы в ожидании")
        if group == "positive":
            if len(expected) != 1:
                errors.append(f"{case_id}: positive должен ждать один скилл")
            else:
                target = expected[0]
                kind_key_skill = ("positive_skill_lang", target, case["lang"])
                counts[kind_key_skill] = counts.get(kind_key_skill, 0) + 1
                kind_skill = ("positive_kind_skill_lang", case["kind"], target, case["lang"])
                counts[kind_skill] = counts.get(kind_skill, 0) + 1
                if case["kind"] == "positive_exact":
                    if normalized not in triggers[target]:
                        errors.append(f"{case_id}: exact-запрос не совпадает с триггером")
                elif normalized in all_triggers:
                    errors.append(f"{case_id}: неточный positive дословно совпал с триггером")
        elif group == "negative":
            if expected:
                errors.append(f"{case_id}: negative должен ждать пустой список")
        else:
            if len(expected) != 2:
                errors.append(f"{case_id}: ambiguous должен ждать два скилла")
            elif all(name in skill_meta for name in expected):
                first = skill_meta[expected[0]]
                second = skill_meta[expected[1]]
                if (
                    first["service"] != second["service"]
                    or first["task"] != second["task"]
                    or {first["env"], second["env"]} != {"prod", "dev"}
                ):
                    errors.append(
                        f"{case_id}: ambiguous должен ждать пару prod/dev "
                        "одного сервиса и задачи"
                    )
    expected_counts = {
        ("total", "all"): 1000,
        ("lang", "ru"): 500,
        ("lang", "en"): 500,
        ("group", "positive"): 600,
        ("group", "negative"): 200,
        ("group", "ambiguous"): 200,
    }
    for lang in ("ru", "en"):
        expected_counts[("group_lang", "positive", lang)] = 300
        expected_counts[("group_lang", "negative", lang)] = 100
        expected_counts[("group_lang", "ambiguous", lang)] = 100
        expected_counts[("kind_lang", "positive_exact", lang)] = 100
        expected_counts[("kind_lang", "positive_paraphrase", lang)] = 100
        expected_counts[("kind_lang", "positive_natural", lang)] = 100
        expected_counts[("kind_lang", "negative_staging", lang)] = 50
        expected_counts[("kind_lang", "negative_action", lang)] = 50
    for key, value in expected_counts.items():
        if counts.get(key, 0) != value:
            errors.append(f"счётчик {key}: ожидалось {value}, получено {counts.get(key, 0)}")
    for skill in skills:
        for lang in ("ru", "en"):
            if counts.get(("positive_skill_lang", skill["name"], lang), 0) != 3:
                errors.append(f"{skill['name']}: не по 3 positive на язык {lang}")
            for kind in POSITIVE_KINDS:
                if counts.get(("positive_kind_skill_lang", kind, skill["name"], lang), 0) != 1:
                    errors.append(f"{skill['name']}: нет {kind} на язык {lang}")
    exact_count = sum(1 for case in cases if case.get("kind") == "positive_exact")
    if exact_count > 200:
        errors.append(f"слишком много exact positive: {exact_count}")
    triggers_list = [phrase for skill in skills for phrase in skill["triggers"]]
    normalized_triggers = [normalize_query(phrase) for phrase in triggers_list]
    if len(set(normalized_triggers)) != len(normalized_triggers):
        errors.append("точные триггеры синтетических скиллов пересекаются")
    for skill in skills:
        if not skill["triggers"] or not skill["not_for"]:
            errors.append(f"{skill['name']}: пустые triggers/not_for")
    if errors:
        raise FixtureError("; ".join(errors[:20]))
    return counts


def fixture_digest(project_root, cases):
    project_root = Path(project_root)
    contracts = []
    for path in sorted((project_root / "skills").glob("*/SKILL.md")):
        contracts.append({
            "name": path.parent.name,
            "text": path.read_text(encoding="utf-8"),
        })
    ordered_cases = [
        {key: case[key] for key in ("id", "lang", "kind", "query", "expected")}
        for case in sorted(cases, key=lambda item: item["id"])
    ]
    payload = {
        "fixture_version": FIXTURE_VERSION,
        "contracts": contracts,
        "cases": ordered_cases,
    }
    raw = json.dumps(
        payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()
