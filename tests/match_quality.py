#!/usr/bin/env python3
"""Измерить качество match на синтетическом наборе и проверить baseline.

Набор синтетический: проценты показывают только поведение на этих 1000 запросах
и не являются точностью на реальных задачах пользователя.
"""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / "tests"))

import match_skills
import validate_skills
import match_quality_fixture as fixture

BASELINE_PATH = ROOT / "tests" / "data" / "match_quality_baseline.json"
BASELINE_SCHEMA = 1
BASELINE_COMMIT = "bf92d2b9ba0cb38cddbd0cb6f7fdcc3f1badf82a"
BASELINE_CLI_VERSION = "0.5.0"
MAX_ERROR_LINES = 20

DECREASE_FIELDS = (
    "positive_top1",
    "positive_top3",
    "positive_matched",
    "ambiguous_correct",
    "exact_top1",
    "exact_top3",
    "paraphrase_top1",
    "paraphrase_top3",
    "natural_top1",
    "natural_top3",
    "inexact_top1",
    "inexact_top3",
)
INCREASE_FIELDS = (
    "positive_miss",
    "positive_wrong",
    "negative_false_match",
    "ambiguous_false_confidence",
)
DENOMINATOR_FIELDS = (
    "positive_total",
    "negative_total",
    "ambiguous_total",
    "exact_total",
    "paraphrase_total",
    "natural_total",
    "inexact_total",
)
METRIC_FIELDS = (
    "positive_total",
    "positive_top1",
    "positive_top3",
    "positive_matched",
    "positive_miss",
    "positive_wrong",
    "negative_total",
    "negative_false_match",
    "ambiguous_total",
    "ambiguous_correct",
    "ambiguous_false_confidence",
    "exact_total",
    "exact_top1",
    "exact_top3",
    "paraphrase_total",
    "paraphrase_top1",
    "paraphrase_top3",
    "natural_total",
    "natural_top1",
    "natural_top3",
    "inexact_total",
    "inexact_top1",
    "inexact_top3",
)
POSITIVE_GUARANTEE_CODES = ("010", "110", "111")
INCREASE_METRIC_EXAMPLES = {
    "positive_wrong": ("positive", "wrong"),
    "positive_miss": ("positive", "miss"),
    "negative_false_match": ("negative", "false_match"),
    "ambiguous_false_confidence": ("ambiguous", "false_confidence"),
}


class QualityError(Exception):
    pass


def case_counts(cases):
    result = {
        "total": len(cases),
        "by_lang": {"ru": 0, "en": 0},
        "by_group": {group: 0 for group in fixture.GROUPS},
        "by_kind": {},
    }
    for case in cases:
        result["by_lang"][case["lang"]] += 1
        group = fixture.group_of(case["kind"])
        result["by_group"][group] += 1
        result["by_kind"][case["kind"]] = result["by_kind"].get(case["kind"], 0) + 1
    return result


def evaluate_case(case, result):
    group = fixture.group_of(case["kind"])
    expected = case["expected"]
    matches = result.get("matches", [])
    names = [item["name"] for item in matches]
    status = result.get("status")
    if group == "positive":
        target = expected[0]
        top1 = bool(names) and names[0] == target
        return {
            "group": group,
            "top1": top1,
            "top3": target in names[:3],
            "correct_matched": status == "matched" and top1,
            "miss": status == "no_match",
            "wrong": status == "matched" and not top1,
        }
    if group == "negative":
        return {
            "group": group,
            "false_match": bool(names),
            "correct_empty": status == "no_match" and not names and result.get("total") == 0,
        }
    pair = (
        status == "ambiguous"
        and len(names) >= 2
        and set(names[:2]) == set(expected)
        and len(set(expected)) == 2
    )
    return {
        "group": group,
        "correct_ambiguous": pair,
        "false_confidence": status == "matched",
    }


def evaluate_cases(cases, results):
    outcomes = {
        case["id"]: evaluate_case(case, results[case["id"]])
        for case in cases
    }
    metrics = {}
    scopes = {
        "total": cases,
        "ru": [case for case in cases if case["lang"] == "ru"],
        "en": [case for case in cases if case["lang"] == "en"],
    }
    for name, subset in scopes.items():
        counts = {
            "positive_total": 0,
            "positive_top1": 0,
            "positive_top3": 0,
            "positive_matched": 0,
            "positive_miss": 0,
            "positive_wrong": 0,
            "negative_total": 0,
            "negative_false_match": 0,
            "ambiguous_total": 0,
            "ambiguous_correct": 0,
            "ambiguous_false_confidence": 0,
            "exact_total": 0,
            "exact_top1": 0,
            "exact_top3": 0,
            "paraphrase_total": 0,
            "paraphrase_top1": 0,
            "paraphrase_top3": 0,
            "natural_total": 0,
            "natural_top1": 0,
            "natural_top3": 0,
            "inexact_total": 0,
            "inexact_top1": 0,
            "inexact_top3": 0,
        }
        for case in subset:
            outcome = outcomes[case["id"]]
            group = outcome["group"]
            if group == "positive":
                counts["positive_total"] += 1
                for field in ("top1", "top3"):
                    if outcome[field]:
                        counts["positive_" + field] += 1
                for field in ("correct_matched", "miss", "wrong"):
                    if outcome[field]:
                        counts["positive_" + ("matched" if field == "correct_matched" else field)] += 1
                subtype = case["kind"].removeprefix("positive_")
                counts[subtype + "_total"] += 1
                for field in ("top1", "top3"):
                    if outcome[field]:
                        counts[subtype + "_" + field] += 1
                if subtype in ("paraphrase", "natural"):
                    counts["inexact_total"] += 1
                    for field in ("top1", "top3"):
                        if outcome[field]:
                            counts["inexact_" + field] += 1
            elif group == "negative":
                counts["negative_total"] += 1
                if outcome["false_match"]:
                    counts["negative_false_match"] += 1
            else:
                counts["ambiguous_total"] += 1
                if outcome["correct_ambiguous"]:
                    counts["ambiguous_correct"] += 1
                if outcome["false_confidence"]:
                    counts["ambiguous_false_confidence"] += 1
        metrics[name] = counts
    return metrics, outcomes


def describe_result(result):
    if result is None:
        return "<нет результата>"
    names = [
        f"{item['name']}:{item['score']}:{item['reason']}"
        for item in result.get("matches", [])
    ]
    return (
        f"status={result.get('status')} total={result.get('total')} "
        f"matches=[{', '.join(names)}]"
    )


def format_failures(failures, limit=MAX_ERROR_LINES):
    shown = failures[:limit]
    lines = list(shown)
    if len(failures) > limit:
        lines.append(f"... ещё {len(failures) - limit}")
    return "\n".join(lines)


def validate_fixture_clis(root, go_binary):
    python_proc = subprocess.run(
        [
            sys.executable, "-B", str(ROOT / "tools" / "validate_skills.py"),
            "--no-regress", "--skills-dir", str(root / "skills"),
        ],
        capture_output=True, text=True, timeout=120,
    )
    if python_proc.returncode != 0 or "ошибок: 0" not in python_proc.stdout:
        raise QualityError(
            "Python validate --no-regress не прошёл:\n"
            + (python_proc.stdout + python_proc.stderr)[-1200:]
        )
    go_proc = subprocess.run(
        [
            str(go_binary), "validate", "--no-regress", "--root", str(root),
        ],
        capture_output=True, text=True, timeout=120,
    )
    if go_proc.returncode != 0 or "ошибок: 0" not in go_proc.stdout:
        raise QualityError(
            "Go validate --no-regress не прошёл:\n"
            + (go_proc.stdout + go_proc.stderr)[-1200:]
        )


def python_batch(root, cases):
    skills = match_skills.load_collection(str(root / "skills"))
    return {
        case["id"]: match_skills.match_skills(skills, case["query"], fixture.TOP)
        for case in cases
    }


def go_batch(root, cases):
    go_command = os.environ.get("GO", "go")
    with tempfile.TemporaryDirectory(prefix="match-quality-go-") as tmp:
        directory = Path(tmp)
        binary = directory / "match_quality.test"
        build = subprocess.run(
            [go_command, "test", "-c", "-o", str(binary), "."],
            cwd=ROOT, capture_output=True, text=True, timeout=180,
        )
        if build.returncode != 0:
            raise QualityError(
                "сборка Go-помощника match_quality_test.go не удалась:\n"
                + (build.stdout + build.stderr)[-1200:]
            )
        queries = [{"id": case["id"], "query": case["query"]} for case in cases]
        input_path = directory / "queries.json"
        output_path = directory / "results.json"
        input_path.write_text(
            json.dumps(queries, ensure_ascii=False), encoding="utf-8"
        )
        env = dict(os.environ)
        env.update({
            "MATCH_QUALITY_ROOT": str(root),
            "MATCH_QUALITY_INPUT": str(input_path),
            "MATCH_QUALITY_OUTPUT": str(output_path),
        })
        run = subprocess.run(
            [str(binary), "-test.run", "^TestMatchQualityBatch$"],
            cwd=ROOT, env=env, capture_output=True, text=True, timeout=180,
        )
        if run.returncode != 0:
            raise QualityError(
                "Go-помощник match_quality_test.go завершился с ошибкой:\n"
                + (run.stdout + run.stderr)[-1200:]
            )
        rows = json.loads(output_path.read_text(encoding="utf-8"))
    results = {}
    for row in rows:
        if set(row) != {"id", "result"}:
            raise QualityError("Go вернул неожиданную строку результата")
        results[row["id"]] = row["result"]
    expected_ids = {case["id"] for case in cases}
    if set(results) != expected_ids:
        raise QualityError("Go вернул не тот набор id")
    return results


def compare_batches(cases, python_results, go_results):
    failures = []
    for case in cases:
        case_id = case["id"]
        if python_results.get(case_id) != go_results.get(case_id):
            failures.append(
                f"расхождение Go/Python {case_id}: "
                f"Python={describe_result(python_results.get(case_id))}; "
                f"Go={describe_result(go_results.get(case_id))}"
            )
    if failures:
        raise QualityError(format_failures(failures))


def spot_check_cli(root, cases, batch_results, go_binary):
    selected = []
    for lang in ("ru", "en"):
        for kind in (
            "positive_exact",
            "positive_paraphrase",
            "positive_natural",
            "negative_staging",
            "negative_action",
            "ambiguous",
        ):
            matches = sorted(
                (case for case in cases if case["lang"] == lang and case["kind"] == kind),
                key=lambda item: item["id"],
            )
            if not matches:
                raise QualityError(f"нет случая для CLI-проверки: {lang}/{kind}")
            selected.append(matches[0])
    commands = {
        "python": [sys.executable, "-B", str(ROOT / "tools" / "match_skills.py")],
        "go": [str(go_binary), "match"],
    }
    failures = []
    for case in selected:
        expected = batch_results[case["id"]]
        expected_text = match_skills.render_text(expected)
        for label, prefix in commands.items():
            proc = subprocess.run(
                [*prefix, "--root", str(root), "--json", case["query"]],
                capture_output=True, text=True, timeout=60,
            )
            if proc.returncode != 0 or proc.stderr:
                failures.append(
                    f"CLI {label} {case['id']} json-аргумент: код {proc.returncode}, "
                    f"stderr={proc.stderr[:120]!r}"
                )
                continue
            try:
                payload = json.loads(proc.stdout)
            except json.JSONDecodeError:
                failures.append(f"CLI {label} {case['id']}: не JSON")
                continue
            if payload != expected:
                failures.append(
                    f"CLI {label} {case['id']} json-аргумент: ожидалось "
                    f"{describe_result(expected)}; получено {describe_result(payload)}"
                )
            text_proc = subprocess.run(
                [*prefix, "--root", str(root), "--", "-"],
                input=case["query"], capture_output=True, text=True, timeout=60,
            )
            if (
                text_proc.returncode != 0
                or text_proc.stderr
                or text_proc.stdout != expected_text
            ):
                failures.append(
                    f"CLI {label} {case['id']} text-stdin: код {text_proc.returncode}, "
                    f"stderr={text_proc.stderr[:120]!r}, вывод={text_proc.stdout[:160]!r}"
                )
        if case["kind"] == "ambiguous":
            truncated = dict(expected)
            truncated["matches"] = expected["matches"][:1]
            for label, prefix in commands.items():
                proc = subprocess.run(
                    [
                        *prefix, "--root", str(root), "--top", "1", "--json",
                        case["query"],
                    ],
                    capture_output=True, text=True, timeout=60,
                )
                if proc.returncode != 0 or proc.stderr:
                    failures.append(
                        f"CLI {label} {case['id']} --top 1: код {proc.returncode}, "
                        f"stderr={proc.stderr[:120]!r}"
                    )
                    continue
                payload = json.loads(proc.stdout)
                if payload != truncated:
                    failures.append(
                        f"CLI {label} {case['id']} --top 1: ожидалось "
                        f"{describe_result(truncated)}; получено {describe_result(payload)}"
                    )
    if failures:
        raise QualityError(format_failures(failures))


def baseline_expected_denominators(cases_by_id):
    scopes = {
        "total": list(cases_by_id.values()),
        "ru": [case for case in cases_by_id.values() if case["lang"] == "ru"],
        "en": [case for case in cases_by_id.values() if case["lang"] == "en"],
    }
    expected = {}
    for scope, subset in scopes.items():
        counts = {field: 0 for field in DENOMINATOR_FIELDS}
        for case in subset:
            group = fixture.group_of(case["kind"])
            counts[group + "_total"] += 1
            if group == "positive":
                subtype = case["kind"].removeprefix("positive_")
                counts[subtype + "_total"] += 1
                if subtype in ("paraphrase", "natural"):
                    counts["inexact_total"] += 1
        expected[scope] = counts
    return expected


def validate_baseline_consistency(baseline, cases_by_id):
    failures = []
    if not isinstance(baseline, dict):
        return ["baseline повреждён: ожидался объект"]
    if baseline.get("source_commit") != BASELINE_COMMIT:
        failures.append(
            f"baseline несовместим: source_commit должен быть {BASELINE_COMMIT}"
        )
    if baseline.get("cli_version") != BASELINE_CLI_VERSION:
        failures.append(
            f"baseline несовместим: cli_version должен быть {BASELINE_CLI_VERSION}"
        )
    expected_denominators = baseline_expected_denominators(cases_by_id)
    metrics = baseline.get("metrics")
    parsed = {}
    if not isinstance(metrics, dict):
        failures.append("baseline повреждён: нет метрик total/ru/en")
    else:
        for scope in ("total", "ru", "en"):
            scope_data = metrics.get(scope)
            if not isinstance(scope_data, dict):
                failures.append(f"baseline повреждён: нет метрик {scope}")
                continue
            for field in METRIC_FIELDS:
                if field not in scope_data:
                    failures.append(
                        f"baseline повреждён: metrics.{scope}.{field} отсутствует"
                    )
                    continue
                value = scope_data[field]
                if not isinstance(value, int) or isinstance(value, bool):
                    failures.append(
                        f"baseline повреждён: metrics.{scope}.{field} "
                        "должен быть целым числом без bool"
                    )
                    continue
                if value < 0:
                    failures.append(
                        f"baseline повреждён: metrics.{scope}.{field} "
                        f"отрицательный ({value})"
                    )
                    continue
                if field in DENOMINATOR_FIELDS:
                    expected = expected_denominators[scope][field]
                    if value != expected:
                        failures.append(
                            f"baseline повреждён: metrics.{scope}.{field} "
                            f"знаменатель {value} != {expected}"
                        )
                parsed[(scope, field)] = value
            for field in sorted(set(scope_data) - set(METRIC_FIELDS)):
                failures.append(
                    f"baseline повреждён: metrics.{scope}.{field} лишнее поле"
                )
        ranges = (
            ("positive_top1", "positive_total"),
            ("positive_top3", "positive_total"),
            ("positive_matched", "positive_total"),
            ("positive_miss", "positive_total"),
            ("positive_wrong", "positive_total"),
            ("negative_false_match", "negative_total"),
            ("ambiguous_correct", "ambiguous_total"),
            ("ambiguous_false_confidence", "ambiguous_total"),
            ("exact_top1", "exact_total"),
            ("exact_top3", "exact_total"),
            ("paraphrase_top1", "paraphrase_total"),
            ("paraphrase_top3", "paraphrase_total"),
            ("natural_top1", "natural_total"),
            ("natural_top3", "natural_total"),
            ("inexact_top1", "inexact_total"),
            ("inexact_top3", "inexact_total"),
        )
        ordering = (
            ("positive_matched", "positive_top1"),
            ("positive_top1", "positive_top3"),
            ("exact_top1", "exact_top3"),
            ("paraphrase_top1", "paraphrase_top3"),
            ("natural_top1", "natural_top3"),
            ("inexact_top1", "inexact_top3"),
        )
        for scope in ("total", "ru", "en"):
            for field, denominator in ranges:
                value = parsed.get((scope, field))
                limit = parsed.get((scope, denominator))
                if value is not None and limit is not None and value > limit:
                    failures.append(
                        f"baseline повреждён: metrics.{scope}.{field}={value} "
                        f"вне диапазона 0..{denominator}={limit}"
                    )
            for small, big in ordering:
                left = parsed.get((scope, small))
                right = parsed.get((scope, big))
                if left is not None and right is not None and left > right:
                    failures.append(
                        f"baseline повреждён: metrics.{scope}.{small}={left} "
                        f"больше {big}={right}"
                    )
            # positive_matched + positive_miss + positive_wrong <= positive_total
            # follows from positive_matched <= positive_top1 and the next check.
            for fields, denominator in (
                (("positive_top3", "positive_miss"), "positive_total"),
                (
                    ("positive_top1", "positive_miss", "positive_wrong"),
                    "positive_total",
                ),
                (
                    ("ambiguous_correct", "ambiguous_false_confidence"),
                    "ambiguous_total",
                ),
            ):
                values = [parsed.get((scope, field)) for field in fields]
                limit = parsed.get((scope, denominator))
                if all(value is not None for value in values) and limit is not None:
                    if sum(values) > limit:
                        failures.append(
                            f"baseline повреждён: metrics.{scope} "
                            f"{' + '.join(fields)} = {sum(values)} > "
                            f"{denominator} = {limit}"
                        )
        for field in METRIC_FIELDS:
            values = [
                parsed.get((scope, field))
                for scope in ("total", "ru", "en")
            ]
            if all(value is not None for value in values):
                total, ru, en = values
                if total != ru + en:
                    failures.append(
                        f"baseline повреждён: metrics.total.{field}={total} "
                        f"!= ru+en ({ru}+{en})"
                    )
    guarantees = baseline.get("guarantees")
    if not isinstance(guarantees, dict):
        failures.append("baseline повреждён: нет данных гарантий по id")
        return failures
    derived_fields = (
        "positive_top1",
        "positive_top3",
        "positive_matched",
        "exact_top1",
        "exact_top3",
        "paraphrase_top1",
        "paraphrase_top3",
        "natural_top1",
        "natural_top3",
        "inexact_top1",
        "inexact_top3",
        "negative_empty",
        "ambiguous_correct",
    )
    derived = {
        scope: {field: 0 for field in derived_fields}
        for scope in ("total", "ru", "en")
    }
    for case_id, code in guarantees.items():
        case = cases_by_id.get(case_id)
        if case is None:
            failures.append(
                f"baseline несовместим: guarantees содержит неизвестный id {case_id}"
            )
            continue
        group = fixture.group_of(case["kind"])
        if group == "positive":
            if not isinstance(code, str) or code not in POSITIVE_GUARANTEE_CODES:
                failures.append(
                    f"baseline повреждён: guarantees[{case_id}] код {code!r} "
                    "недопустим для positive"
                )
                continue
            subtype = case["kind"].removeprefix("positive_")
            for scope in ("total", case["lang"]):
                bucket = derived[scope]
                if code[0] == "1":
                    bucket["positive_top1"] += 1
                    if subtype in ("exact", "paraphrase", "natural"):
                        bucket[subtype + "_top1"] += 1
                    if subtype in ("paraphrase", "natural"):
                        bucket["inexact_top1"] += 1
                if code[1] == "1":
                    bucket["positive_top3"] += 1
                    if subtype in ("exact", "paraphrase", "natural"):
                        bucket[subtype + "_top3"] += 1
                    if subtype in ("paraphrase", "natural"):
                        bucket["inexact_top3"] += 1
                if code[2] == "1":
                    bucket["positive_matched"] += 1
        elif group == "negative":
            if code != "e":
                failures.append(
                    f"baseline повреждён: guarantees[{case_id}] код {code!r} "
                    "недопустим для negative"
                )
                continue
            for scope in ("total", case["lang"]):
                derived[scope]["negative_empty"] += 1
        else:
            if code != "a":
                failures.append(
                    f"baseline повреждён: guarantees[{case_id}] код {code!r} "
                    "недопустим для ambiguous"
                )
                continue
            for scope in ("total", case["lang"]):
                derived[scope]["ambiguous_correct"] += 1
    for scope in ("total", "ru", "en"):
        for field in derived_fields[:-2]:
            baseline_value = parsed.get((scope, field))
            if (
                baseline_value is not None
                and baseline_value != derived[scope][field]
            ):
                failures.append(
                    f"baseline повреждён: metrics.{scope}.{field}="
                    f"{baseline_value} не согласован с guarantees "
                    f"({derived[scope][field]})"
                )
        negative_total = parsed.get((scope, "negative_total"))
        negative_false = parsed.get((scope, "negative_false_match"))
        if negative_total is not None and negative_false is not None:
            expected = negative_total - negative_false
            if derived[scope]["negative_empty"] != expected:
                failures.append(
                    f"baseline повреждён: guarantees.negative_empty {scope}="
                    f"{derived[scope]['negative_empty']} != negative_total - "
                    f"negative_false_match = {expected}"
                )
        ambiguous_correct = parsed.get((scope, "ambiguous_correct"))
        if (
            ambiguous_correct is not None
            and derived[scope]["ambiguous_correct"] != ambiguous_correct
        ):
            failures.append(
                f"baseline повреждён: guarantees.ambiguous_correct {scope}="
                f"{derived[scope]['ambiguous_correct']} != "
                f"ambiguous_correct={ambiguous_correct}"
            )
    return failures


def make_baseline(metrics, outcomes, fixture_hash, counts):
    guarantees = {}
    for case_id, outcome in sorted(outcomes.items()):
        group = outcome["group"]
        if group == "positive":
            code = "".join(
                "1" if outcome[key] else "0"
                for key in ("top1", "top3", "correct_matched")
            )
            if code != "000":
                guarantees[case_id] = code
        elif group == "negative" and outcome["correct_empty"]:
            guarantees[case_id] = "e"
        elif group == "ambiguous" and outcome["correct_ambiguous"]:
            guarantees[case_id] = "a"
    return {
        "schema": BASELINE_SCHEMA,
        "fixture_version": fixture.FIXTURE_VERSION,
        "source_commit": BASELINE_COMMIT,
        "cli_version": BASELINE_CLI_VERSION,
        "fixture_sha256": fixture_hash,
        "counts": counts,
        "metrics": metrics,
        "guarantees": guarantees,
    }


def load_baseline(path, fixture_hash, counts, cases):
    path = Path(path)
    if not path.exists():
        raise QualityError(
            f"baseline не найден: {path}. Пересмотр выполняет только явная "
            "команда python tests/match_quality.py --revise-baseline после ревью."
        )
    try:
        baseline = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise QualityError(f"baseline повреждён: {exc}") from exc
    if not isinstance(baseline, dict):
        raise QualityError("baseline повреждён: ожидался объект")
    if baseline.get("schema") != BASELINE_SCHEMA:
        raise QualityError("baseline несовместим: другой schema")
    if baseline.get("fixture_version") != fixture.FIXTURE_VERSION:
        raise QualityError("baseline несовместим: другая версия фикстуры")
    if baseline.get("fixture_sha256") != fixture_hash:
        raise QualityError(
            "baseline несовместим: состав набора или контрактов изменился "
            f"(baseline {baseline.get('fixture_sha256')}, сейчас {fixture_hash})"
        )
    if baseline.get("counts") != counts:
        raise QualityError("baseline несовместим: количества по группам/языкам изменились")
    metrics = baseline.get("metrics")
    if not isinstance(metrics, dict) or any(
        scope not in metrics for scope in ("total", "ru", "en")
    ):
        raise QualityError("baseline повреждён: нет метрик total/ru/en")
    guarantees = baseline.get("guarantees")
    if not isinstance(guarantees, dict):
        raise QualityError("baseline повреждён: нет данных гарантий по id")
    integrity = validate_baseline_consistency(
        baseline, {case["id"]: case for case in cases}
    )
    if integrity:
        raise QualityError(format_failures(integrity))
    return baseline


def detect_regressions(baseline, metrics, outcomes, results_by_id, cases_by_id):
    integrity = validate_baseline_consistency(baseline, cases_by_id)
    if integrity:
        return integrity
    damage_failures = []
    denominator_failures = []
    decrease_failures = []
    metric_increases = []
    for scope in ("total", "ru", "en"):
        base = baseline.get("metrics", {}).get(scope)
        current = metrics.get(scope, {})
        if not isinstance(base, dict):
            damage_failures.append(f"baseline повреждён: нет метрик {scope}")
            continue
        for field in DENOMINATOR_FIELDS:
            if not isinstance(base.get(field), int) or base[field] != current.get(field):
                denominator_failures.append(
                    f"baseline несовместим: знаменатель {scope}.{field} "
                    f"{base.get(field)} != {current.get(field)}"
                )
        for field in DECREASE_FIELDS:
            before = base.get(field)
            after = current.get(field, 0)
            if not isinstance(before, int):
                damage_failures.append(
                    f"baseline повреждён: нет счётчика {scope}.{field}"
                )
            elif after < before:
                decrease_failures.append(
                    f"деградация {scope}.{field}: {before} -> {after}"
                )
        for field in INCREASE_FIELDS:
            before = base.get(field)
            after = current.get(field, 0)
            if not isinstance(before, int):
                damage_failures.append(
                    f"baseline повреждён: нет счётчика {scope}.{field}"
                )
            elif after > before:
                metric_increases.append((scope, field, before, after))
    used_examples = set()
    diagnostic_failures = []
    for scope, field, before, after in metric_increases:
        group, outcome_key = INCREASE_METRIC_EXAMPLES[field]
        candidates = sorted(
            case_id
            for case_id, case in cases_by_id.items()
            if fixture.group_of(case["kind"]) == group
            and (scope == "total" or case["lang"] == scope)
            and (outcomes.get(case_id) or {}).get(outcome_key)
        )
        chosen = next(
            (case_id for case_id in candidates if case_id not in used_examples),
            candidates[0] if candidates else None,
        )
        message = f"деградация {scope}.{field}: {before} -> {after}"
        if chosen is not None:
            used_examples.add(chosen)
            case = cases_by_id[chosen]
            message += (
                f"; пример текущей ошибки по метрике {field}: "
                f"группа={group} id={chosen} "
                f"ожидание={case['expected']!r} "
                f"получено={describe_result(results_by_id.get(chosen))}"
            )
        diagnostic_failures.append(message)
    guarantee_failures = []
    guarantees = baseline.get("guarantees")
    if not isinstance(guarantees, dict):
        guarantee_failures.append("baseline повреждён: нет данных гарантий по id")
        return (
            diagnostic_failures + guarantee_failures + damage_failures
            + decrease_failures + denominator_failures
        )
    for case_id, code in guarantees.items():
        case = cases_by_id.get(case_id)
        if case is None:
            guarantee_failures.append(
                f"baseline несовместим: неизвестный id {case_id}"
            )
            continue
        group = fixture.group_of(case["kind"])
        outcome = outcomes.get(case_id)
        if group == "positive":
            if not isinstance(code, str) or len(code) != 3 or set(code) - {"0", "1"}:
                guarantee_failures.append(f"baseline повреждён: неверный код {case_id}")
                continue
            required = (
                ("top1", code[0] == "1"),
                ("top3", code[1] == "1"),
                ("correct_matched", code[2] == "1"),
            )
        elif group == "negative":
            if code != "e":
                guarantee_failures.append(f"baseline повреждён: неверный код {case_id}")
                continue
            required = (("correct_empty", True),)
        else:
            if code != "a":
                guarantee_failures.append(f"baseline повреждён: неверный код {case_id}")
                continue
            required = (("correct_ambiguous", True),)
        for outcome_key, must_be_true in required:
            if must_be_true and (outcome is None or not outcome.get(outcome_key)):
                guarantee_failures.append(
                    f"деградация {group} {case_id}: потеряно {outcome_key}; "
                    f"ожидание={case['expected']}; "
                    f"получено={describe_result(results_by_id.get(case_id))}"
                )
    return (
        diagnostic_failures + guarantee_failures + damage_failures
        + decrease_failures + denominator_failures
    )


def check_v1_targets(cases, outcomes, results_by_id):
    failures = []
    for case in sorted(cases, key=lambda item: item["id"]):
        case_id = case["id"]
        group = fixture.group_of(case["kind"])
        outcome = outcomes.get(case_id) or {}
        if group == "positive":
            ok = outcome.get("correct_matched")
        elif group == "negative":
            ok = outcome.get("correct_empty")
        else:
            ok = outcome.get("correct_ambiguous")
        if not ok:
            failures.append(
                f"цель fixture v1 {group} {case_id}: "
                f"ожидание={case['expected']!r} "
                f"получено={describe_result(results_by_id.get(case_id))}"
            )
    return failures


def render_metrics(metrics):
    labels = (
        ("Top-1", "positive_top1", "positive_total"),
        ("Top-3", "positive_top3", "positive_total"),
        ("верный однозначный выбор", "positive_matched", "positive_total"),
        ("пропуск", "positive_miss", "positive_total"),
        ("ошибочный выбор", "positive_wrong", "positive_total"),
        ("ложное совпадение", "negative_false_match", "negative_total"),
        ("верное уточнение", "ambiguous_correct", "ambiguous_total"),
        ("ложная уверенность", "ambiguous_false_confidence", "ambiguous_total"),
        ("перефразировки Top-1", "paraphrase_top1", "paraphrase_total"),
        ("перефразировки Top-3", "paraphrase_top3", "paraphrase_total"),
        ("естественные вопросы Top-1", "natural_top1", "natural_total"),
        ("естественные вопросы Top-3", "natural_top3", "natural_total"),
        ("неточные positive Top-1", "inexact_top1", "inexact_total"),
        ("неточные positive Top-3", "inexact_top3", "inexact_total"),
        ("точные positive Top-1", "exact_top1", "exact_total"),
        ("точные positive Top-3", "exact_top3", "exact_total"),
    )
    lines = []
    for scope, title in (("total", "всего"), ("ru", "ru"), ("en", "en")):
        counts = metrics[scope]
        lines.append(f"[{title}]")
        for label, numerator, denominator in labels:
            top = counts[numerator]
            bottom = counts[denominator]
            percent = 100.0 * top / bottom if bottom else 0.0
            lines.append(
                f"  {label}: {top}/{bottom} ({percent:.1f}%)"
            )
    return "\n".join(lines)


def run_quality(go_binary, baseline_path=BASELINE_PATH, revise_baseline=False):
    started = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="match-quality-fixture-") as tmp:
        root = Path(tmp) / "project"
        fixture.build_project(root)
        cases = fixture.build_cases()
        fixture.validate_cases(cases)
        counts = case_counts(cases)
        fixture_hash = fixture.fixture_digest(root, cases)
        if not Path(go_binary).is_file():
            raise QualityError(f"Go CLI не найден: {go_binary}")
        validate_fixture_clis(root, go_binary)
        python_results = python_batch(root, cases)
        go_results = go_batch(root, cases)
        compare_batches(cases, python_results, go_results)
        spot_check_cli(root, cases, python_results, go_binary)
        metrics, outcomes = evaluate_cases(cases, python_results)
        if revise_baseline:
            payload = make_baseline(metrics, outcomes, fixture_hash, counts)
            path = Path(baseline_path)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(
                json.dumps(
                    payload, ensure_ascii=False, sort_keys=True,
                    separators=(",", ":"),
                ) + "\n",
                encoding="utf-8",
            )
            lines = [f"baseline пересмотрен: {path}"]
        else:
            baseline = load_baseline(baseline_path, fixture_hash, counts, cases)
            cases_by_id = {case["id"]: case for case in cases}
            failures = detect_regressions(
                baseline,
                metrics,
                outcomes,
                python_results,
                cases_by_id,
            )
            target_line = None
            if fixture.FIXTURE_VERSION == 1:
                failures = failures + check_v1_targets(
                    cases, outcomes, python_results
                )
                target_line = "fixture v1 targets: OK"
            if failures:
                raise QualityError(format_failures(failures))
            lines = [
                "baseline: OK "
                f"(source={baseline.get('source_commit')}, fixture_sha256={fixture_hash})",
            ]
            if target_line is not None:
                lines.append(target_line)
    report_lines = [
        f"match quality: fixture v{fixture.FIXTURE_VERSION}, 100 synthetic skills, "
        f"{len(cases)} cases",
        f"fixture sha256: {fixture_hash}",
        "parity Go/Python: 1000/1000 OK",
        "spot checks CLI: 12 cases (JSON/text/stdin) + ambiguous --top 1 OK",
        "fixture validation: Python OK, Go OK",
        "",
        render_metrics(metrics),
        "",
        *lines,
    ]
    duration = time.monotonic() - started
    return "\n".join(report_lines), duration


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--go-binary",
        type=Path,
        default=ROOT / "bin" / "skill-harness",
        help="путь к собранному Go CLI",
    )
    parser.add_argument(
        "--baseline",
        type=Path,
        default=BASELINE_PATH,
        help="путь к baseline JSON (для проверок и явного пересмотра)",
    )
    parser.add_argument(
        "--revise-baseline",
        action="store_true",
        help="явно пересмотреть baseline после ревью; CI так не делает",
    )
    args = parser.parse_args(argv)
    try:
        report, duration = run_quality(
            args.go_binary, args.baseline, args.revise_baseline
        )
    except QualityError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    print(report)
    print(f"длительность: {duration:.3f}s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
