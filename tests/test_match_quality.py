from contextlib import ExitStack
import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock

import match_quality as quality
import match_quality_fixture as fixture


def standard_target_result(case):
    group = fixture.group_of(case["kind"])
    if group == "positive":
        return {
            "schema_version": 1,
            "status": "matched",
            "total": 1,
            "matches": [{
                "name": case["expected"][0],
                "version": 1,
                "effects": "none",
                "score": 100,
                "reason": "exact_trigger",
            }],
        }
    if group == "negative":
        return make_result("no_match", [])
    return {
        "schema_version": 1,
        "status": "ambiguous",
        "total": 2,
        "matches": [
            {
                "name": name,
                "version": 1,
                "effects": "none",
                "score": 60,
                "reason": "similar_trigger",
            }
            for name in case["expected"]
        ],
    }


def make_result(status, names):
    matches = [
        {
            "name": name,
            "version": 1,
            "effects": "none",
            "score": 100 - index,
            "reason": "exact_trigger",
        }
        for index, name in enumerate(names)
    ]
    total = len(names)
    return {
        "schema_version": 1,
        "status": status,
        "total": total,
        "matches": matches,
    }


def make_case(case_id, lang, kind, expected):
    return {
        "id": case_id,
        "lang": lang,
        "kind": kind,
        "query": f"query {case_id}",
        "expected": list(expected),
    }


def baseline_for(cases, results):
    metrics, outcomes = quality.evaluate_cases(cases, results)
    return quality.make_baseline(
        metrics, outcomes, "test-hash", quality.case_counts(cases)
    )


class MatchQualityFixtureTests(unittest.TestCase):
    def test_fixture_shape_determinism_and_validation(self):
        cases = fixture.build_cases()
        counts = fixture.validate_cases(cases)
        self.assertEqual(len(cases), 1000)
        self.assertEqual(counts[("lang", "ru")], 500)
        self.assertEqual(counts[("lang", "en")], 500)
        self.assertEqual(counts[("group", "positive")], 600)
        self.assertEqual(counts[("group", "negative")], 200)
        self.assertEqual(counts[("group", "ambiguous")], 200)
        self.assertEqual(
            sum(1 for case in cases if case["kind"] == "positive_exact"), 200
        )
        skills = list(fixture.iter_skills())
        self.assertEqual(len(skills), 100)
        self.assertEqual(len({skill["name"] for skill in skills}), 100)
        for service in fixture.SERVICES:
            self.assertEqual(
                sum(1 for skill in skills if skill["service"] == service), 10
            )
            for task in fixture.TASKS:
                pair = [
                    skill["name"] for skill in skills
                    if skill["service"] == service and skill["task"] == task["slug"]
                ]
                self.assertEqual(len(pair), 2)
                self.assertEqual(
                    {name.rsplit("-", 1)[1] for name in pair}, {"prod", "dev"}
                )
        target = next(
            case for case in cases
            if case["id"] == "pos-ru-zephyrion-pod-logs-prod-exact"
        )
        self.assertEqual(target["expected"], ["zephyrion-pod-logs-prod"])
        self.assertEqual(target["kind"], "positive_exact")

        with tempfile.TemporaryDirectory() as tmp:
            first = Path(tmp) / "first"
            second = Path(tmp) / "second"
            fixture.build_project(first)
            fixture.build_project(second)
            self.assertEqual(len(list((first / "skills").glob("*/SKILL.md"))), 100)
            digest = fixture.fixture_digest(first, cases)
            self.assertEqual(len(digest), 64)
            self.assertEqual(digest, fixture.fixture_digest(second, cases))

        broken = [dict(case, expected=list(case["expected"])) for case in cases]
        broken[1]["id"] = broken[0]["id"]
        with self.assertRaises(fixture.FixtureError):
            fixture.validate_cases(broken)

        broken = [dict(case, expected=list(case["expected"])) for case in cases]
        broken[1]["query"] = f"  {broken[0]['query'].upper()}  "
        with self.assertRaises(fixture.FixtureError):
            fixture.validate_cases(broken)

        broken = [dict(case, expected=list(case["expected"])) for case in cases]
        positive = next(case for case in broken if case["expected"])
        positive["expected"] = ["missing-skill"]
        with self.assertRaises(fixture.FixtureError):
            fixture.validate_cases(broken)

        broken = [dict(case, expected=list(case["expected"])) for case in cases]
        broken[0]["query"] = "   "
        with self.assertRaises(fixture.FixtureError):
            fixture.validate_cases(broken)

    def test_ambiguous_pair_validation(self):
        cases = fixture.build_cases()
        case_id = "amb-en-brimwold-cert-check-1"
        original = next(case for case in cases if case["id"] == case_id)
        self.assertEqual(
            original["expected"],
            ["brimwold-cert-check-prod", "brimwold-cert-check-dev"],
        )

        for label, pair in (
            (
                "different-task",
                ["brimwold-cert-check-prod", "brimwold-pod-logs-dev"],
            ),
            (
                "different-service",
                ["brimwold-cert-check-prod", "draxon-cert-check-dev"],
            ),
            (
                "repeated-env",
                ["brimwold-cert-check-prod", "brimwold-cert-check-prod"],
            ),
        ):
            with self.subTest(case=label):
                broken = [
                    dict(case, expected=list(case["expected"]))
                    for case in cases
                ]
                target = next(
                    case for case in broken if case["id"] == case_id
                )
                target["expected"] = list(pair)
                with self.assertRaises(fixture.FixtureError) as context:
                    fixture.validate_cases(broken)
                self.assertIn(case_id, str(context.exception))

        reversed_cases = [
            dict(case, expected=list(case["expected"])) for case in cases
        ]
        target = next(
            case for case in reversed_cases if case["id"] == case_id
        )
        target["expected"] = [
            "brimwold-cert-check-dev", "brimwold-cert-check-prod",
        ]
        counts = fixture.validate_cases(reversed_cases)
        self.assertEqual(counts[("group", "ambiguous")], 200)


class MatchQualityMetricsTests(unittest.TestCase):
    def test_hand_labeled_metrics_include_second_candidate_and_false_answers(self):
        cases = [
            make_case("p1", "ru", "positive_exact", ["a"]),
            make_case("p2", "ru", "positive_exact", ["b"]),
            make_case("p3", "en", "positive_natural", ["c"]),
            make_case("p4", "en", "positive_paraphrase", ["d"]),
            make_case("n1", "ru", "negative_staging", []),
            make_case("n2", "en", "negative_action", []),
            make_case("a1", "ru", "ambiguous", ["a", "b"]),
            make_case("a2", "en", "ambiguous", ["a", "b"]),
            make_case("a3", "ru", "ambiguous", ["a", "b"]),
        ]
        results = {
            "p1": make_result("ambiguous", ["b", "a"]),
            "p2": make_result("no_match", []),
            "p3": make_result("matched", ["d"]),
            "p4": make_result("matched", ["d"]),
            "n1": make_result("matched", ["a"]),
            "n2": make_result("no_match", []),
            "a1": make_result("ambiguous", ["b", "c"]),
            "a2": make_result("ambiguous", ["b", "a"]),
            "a3": make_result("matched", ["a"]),
        }
        metrics, outcomes = quality.evaluate_cases(cases, results)
        self.assertTrue(outcomes["p1"]["top3"])
        self.assertFalse(outcomes["p1"]["top1"])
        self.assertFalse(outcomes["p1"]["correct_matched"])
        self.assertTrue(outcomes["p2"]["miss"])
        self.assertTrue(outcomes["p3"]["wrong"])
        self.assertTrue(outcomes["n1"]["false_match"])
        self.assertTrue(outcomes["n2"]["correct_empty"])
        self.assertFalse(outcomes["a1"]["correct_ambiguous"])
        self.assertTrue(outcomes["a2"]["correct_ambiguous"])
        self.assertTrue(outcomes["a3"]["false_confidence"])
        total = metrics["total"]
        self.assertEqual(total["positive_total"], 4)
        self.assertEqual(total["positive_top1"], 1)
        self.assertEqual(total["positive_top3"], 2)
        self.assertEqual(total["positive_matched"], 1)
        self.assertEqual(total["positive_miss"], 1)
        self.assertEqual(total["positive_wrong"], 1)
        self.assertEqual(total["negative_total"], 2)
        self.assertEqual(total["negative_false_match"], 1)
        self.assertEqual(total["ambiguous_total"], 3)
        self.assertEqual(total["ambiguous_correct"], 1)
        self.assertEqual(total["ambiguous_false_confidence"], 1)
        self.assertEqual(total["exact_total"], 2)
        self.assertEqual(total["exact_top3"], 1)
        self.assertEqual(total["paraphrase_top1"], 1)
        self.assertEqual(total["natural_top1"], 0)
        self.assertEqual(total["inexact_total"], 2)
        self.assertEqual(total["inexact_top1"], 1)
        self.assertEqual(total["inexact_top3"], 1)
        self.assertEqual(metrics["ru"]["positive_top3"], 1)
        self.assertEqual(metrics["en"]["positive_top1"], 1)
        rendered = quality.render_metrics(metrics)
        self.assertIn("[всего]", rendered)
        self.assertIn("[ru]", rendered)
        self.assertIn("[en]", rendered)
        self.assertIn("Top-1: 1/4 (25.0%)", rendered)
        self.assertIn("ложное совпадение: 1/2 (50.0%)", rendered)

    def test_normal_pass_and_improvement(self):
        cases = [make_case("p1", "ru", "positive_exact", ["a"])]
        results = {"p1": make_result("matched", ["a"])}
        baseline = baseline_for(cases, results)
        self.assertEqual(
            quality.detect_regressions(
                baseline, *self.current(cases, results), {case["id"]: case for case in cases}
            ),
            [],
        )
        improved = {"p1": make_result("matched", ["a"])}
        baseline_improved = baseline_for(
            cases, {"p1": make_result("no_match", [])}
        )
        self.assertEqual(
            quality.detect_regressions(
                baseline_improved, *self.current(cases, improved),
                {case["id"]: case for case in cases},
            ),
            [],
        )

    def test_loss_is_detected_even_when_another_case_improves(self):
        cases = [
            make_case("p1", "ru", "positive_exact", ["a"]),
            make_case("p2", "ru", "positive_exact", ["b"]),
            make_case("p3", "ru", "positive_exact", ["c"]),
        ]
        before = {
            "p1": make_result("matched", ["a"]),
            "p2": make_result("matched", ["b"]),
            "p3": make_result("no_match", []),
        }
        after = {
            "p1": make_result("matched", ["a"]),
            "p2": make_result("no_match", []),
            "p3": make_result("matched", ["c"]),
        }
        baseline = baseline_for(cases, before)
        metrics, outcomes = quality.evaluate_cases(cases, after)
        self.assertEqual(metrics["total"]["positive_top1"], 2)
        self.assertEqual(
            baseline["metrics"]["total"]["positive_top1"], 2
        )
        failures = quality.detect_regressions(
            baseline, metrics, outcomes, after,
            {case["id"]: case for case in cases},
        )
        self.assertTrue(any("positive p2" in line for line in failures), failures)
        self.assertTrue(any("top1" in line for line in failures), failures)

        truncated = json.loads(json.dumps(baseline))
        del truncated["guarantees"]["p2"]
        integrity = quality.detect_regressions(
            truncated, metrics, outcomes, after,
            {case["id"]: case for case in cases},
        )
        self.assertTrue(integrity)
        self.assertTrue(
            any("positive_top1" in line or "p2" in line for line in integrity),
            integrity,
        )
        self.assert_invalid_baseline(truncated, cases, "test-hash", "positive_top1")

    def test_required_degradation_kinds(self):
        scenarios = (
            (
                "positive_exact", ["a"],
                ("ambiguous", ["x", "a"]), ("no_match", []),
                "top3",
            ),
            (
                "positive_exact", ["a"],
                ("matched", ["a"]), ("ambiguous", ["a", "b"]),
                "correct_matched",
            ),
            (
                "positive_exact", ["a"],
                ("matched", ["a"]), ("no_match", []),
                "positive_miss",
            ),
            (
                "positive_exact", ["a"],
                ("matched", ["a"]), ("matched", ["b"]),
                "positive_wrong",
            ),
            (
                "negative_staging", [],
                ("no_match", []), ("matched", ["a"]),
                "negative_false_match",
            ),
            (
                "ambiguous", ["a", "b"],
                ("ambiguous", ["a", "b"]), ("matched", ["a"]),
                "ambiguous_false_confidence",
            ),
            (
                "ambiguous", ["a", "b"],
                ("ambiguous", ["b", "a"]), ("ambiguous", ["b", "c"]),
                "correct_ambiguous",
            ),
        )
        for kind, expected, before_spec, after_spec, fragment in scenarios:
            with self.subTest(kind=kind, fragment=fragment):
                cases = [make_case("c1", "ru", kind, expected)]
                before = {"c1": make_result(*before_spec)}
                after = {"c1": make_result(*after_spec)}
                baseline = baseline_for(cases, before)
                metrics, outcomes = quality.evaluate_cases(cases, after)
                failures = quality.detect_regressions(
                    baseline, metrics, outcomes, after,
                    {"c1": cases[0]},
                )
                self.assertTrue(failures, (kind, fragment))
                self.assertTrue(
                    any(fragment in line for line in failures), failures
                )
                self.assertTrue(any("c1" in line for line in failures), failures)

    def assert_invalid_baseline(self, payload, cases, fixture_hash, fragment):
        counts = quality.case_counts(cases)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "baseline.json"
            path.write_text(
                json.dumps(payload, ensure_ascii=False), encoding="utf-8"
            )
            with self.assertRaises(quality.QualityError) as context:
                quality.load_baseline(path, fixture_hash, counts, cases)
        message = str(context.exception)
        self.assertIn(fragment, message)
        return message

    def test_regression_diagnostic_shows_current_error_example(self):
        case_id = "pos-ru-brimwold-k8s-events-dev-natural"
        case = make_case(
            case_id, "ru", "positive_natural", ["brimwold-k8s-events-dev"]
        )
        case["query"] = "SECRET_QUERY_MUST_NOT_APPEAR"
        baseline_results = {case_id: make_result("no_match", [])}
        baseline = baseline_for([case], baseline_results)
        self.assertEqual(baseline["guarantees"], {})
        foreign = {
            "schema_version": 1,
            "status": "matched",
            "total": 1,
            "matches": [{
                "name": "brimwold-cert-check-dev",
                "version": 1,
                "effects": "none",
                "score": 66,
                "reason": "similar_trigger",
            }],
        }
        current_results = {case_id: foreign}
        metrics, outcomes = quality.evaluate_cases([case], current_results)
        failures = quality.detect_regressions(
            baseline, metrics, outcomes, current_results,
            {case_id: case},
        )
        rendered = quality.format_failures(failures)
        self.assertIn("деградация total.positive_wrong: 0 -> 1", rendered)
        self.assertIn("деградация ru.positive_wrong: 0 -> 1", rendered)
        self.assertIn("пример текущей ошибки по метрике positive_wrong", rendered)
        self.assertIn("группа=positive", rendered)
        self.assertIn(f"id={case_id}", rendered)
        self.assertIn("ожидание=['brimwold-k8s-events-dev']", rendered)
        self.assertIn("status=matched", rendered)
        self.assertIn("brimwold-cert-check-dev:66:similar_trigger", rendered)
        self.assertNotIn("SECRET_QUERY_MUST_NOT_APPEAR", rendered)

    def test_regression_diagnostics_use_language_examples_without_repeats(self):
        cases = [
            make_case("ru-wrong-1", "ru", "positive_exact", ["expected-ru-1"]),
            make_case("ru-wrong-2", "ru", "positive_natural", ["expected-ru-2"]),
            make_case("en-wrong-1", "en", "positive_exact", ["expected-en-1"]),
            make_case("en-wrong-2", "en", "positive_natural", ["expected-en-2"]),
        ]
        baseline_results = {
            case["id"]: make_result("no_match", []) for case in cases
        }
        baseline = baseline_for(cases, baseline_results)
        current_results = {
            case["id"]: make_result("matched", [f"foreign-{case['id']}"])
            for case in cases
        }
        metrics, outcomes = quality.evaluate_cases(cases, current_results)
        failures = quality.detect_regressions(
            baseline, metrics, outcomes, current_results,
            {case["id"]: case for case in cases},
        )
        total_line = next(
            line for line in failures
            if line.startswith("деградация total.positive_wrong:")
        )
        ru_line = next(
            line for line in failures
            if line.startswith("деградация ru.positive_wrong:")
        )
        en_line = next(
            line for line in failures
            if line.startswith("деградация en.positive_wrong:")
        )
        self.assertIn("id=en-wrong-1", total_line)
        self.assertIn("id=ru-wrong-1", ru_line)
        self.assertIn("ожидание=['expected-ru-1']", ru_line)
        self.assertIn("id=en-wrong-2", en_line)
        self.assertIn("ожидание=['expected-en-2']", en_line)
        selected = {
            line.split("id=", 1)[1].split(" ", 1)[0]
            for line in (total_line, ru_line, en_line)
        }
        self.assertEqual(len(selected), 3)

    def test_regression_diagnostics_keep_id_under_output_limit(self):
        cases = [
            make_case(f"limit-{index:02d}", "ru", "positive_exact", [f"target-{index:02d}"])
            for index in range(30)
        ]
        baseline_results = {
            case["id"]: make_result("matched", [case["expected"][0]])
            for case in cases
        }
        baseline = baseline_for(cases, baseline_results)
        current_results = {
            case["id"]: make_result("no_match", []) for case in cases
        }
        metrics, outcomes = quality.evaluate_cases(cases, current_results)
        failures = quality.detect_regressions(
            baseline, metrics, outcomes, current_results,
            {case["id"]: case for case in cases},
        )
        self.assertGreater(len(failures), quality.MAX_ERROR_LINES)
        rendered = quality.format_failures(failures)
        self.assertLessEqual(
            len(rendered.splitlines()), quality.MAX_ERROR_LINES + 1
        )
        self.assertIn("деградация total.positive_miss: 0 -> 30", rendered)
        self.assertIn("id=limit-00", rendered)
        self.assertIn("пример текущей ошибки", rendered)
        self.assertIn("... ещё", rendered)

    def test_baseline_file_health(self):
        cases = [make_case("p1", "ru", "positive_exact", ["a"])]
        results = {"p1": make_result("matched", ["a"])}
        payload = baseline_for(cases, results)
        counts = quality.case_counts(cases)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "baseline.json"
            path.write_text(
                json.dumps(payload, ensure_ascii=False), encoding="utf-8"
            )
            self.assertEqual(
                quality.load_baseline(path, "test-hash", counts, cases), payload
            )

            missing = Path(tmp) / "missing.json"
            with self.assertRaisesRegex(quality.QualityError, "не найден"):
                quality.load_baseline(missing, "test-hash", counts, cases)

            broken = Path(tmp) / "broken.json"
            broken.write_text("{not json", encoding="utf-8")
            with self.assertRaisesRegex(quality.QualityError, "повреждён"):
                quality.load_baseline(broken, "test-hash", counts, cases)

            for mutate, fragment in (
                (lambda item: item.update(schema=2), "schema"),
                (lambda item: item.update(fixture_version=999), "версия"),
                (lambda item: item.update(fixture_sha256="other"), "состав"),
                (lambda item: item.update(counts={"total": 1}), "количества"),
                (lambda item: item.update(guarantees=None), "гарантий"),
                (lambda item: item["metrics"].pop("en"), "метрик"),
            ):
                data = json.loads(json.dumps(payload))
                mutate(data)
                target = Path(tmp) / "mutated.json"
                target.write_text(
                    json.dumps(data, ensure_ascii=False), encoding="utf-8"
                )
                with self.assertRaisesRegex(quality.QualityError, fragment):
                    quality.load_baseline(target, "test-hash", counts, cases)

            metrics, outcomes = quality.evaluate_cases(cases, results)
            for guarantees in (
                {"p1": "111", "unknown-id": "111"},
                {"p1": "bad"},
            ):
                corrupted = json.loads(json.dumps(payload))
                corrupted["guarantees"] = guarantees
                failures = quality.detect_regressions(
                    corrupted, metrics, outcomes, results,
                    {case["id"]: case for case in cases},
                )
                self.assertTrue(failures)

    def test_baseline_internal_consistency_is_validated(self):
        cases = [
            make_case("p1", "ru", "positive_exact", ["a"]),
            make_case("p2", "en", "positive_exact", ["b"]),
            make_case("n1", "ru", "negative_staging", []),
            make_case("a1", "ru", "ambiguous", ["a", "b"]),
        ]
        results = {
            "p1": make_result("matched", ["a"]),
            "p2": make_result("matched", ["b"]),
            "n1": make_result("no_match", []),
            "a1": make_result("ambiguous", ["a", "b"]),
        }
        payload = baseline_for(cases, results)
        self.assertEqual(payload["guarantees"], {
            "a1": "a", "n1": "e", "p1": "111", "p2": "111",
        })
        for label, mutate, fragment in (
            ("no-source", lambda d: d.pop("source_commit"), "source_commit"),
            (
                "wrong-source",
                lambda d: d.update(source_commit="0" * 40),
                "source_commit",
            ),
            ("no-cli", lambda d: d.pop("cli_version"), "cli_version"),
            (
                "wrong-cli",
                lambda d: d.update(cli_version="0.5.0-other"),
                "cli_version",
            ),
            (
                "bool-metric",
                lambda d: d["metrics"]["total"].update(positive_top1=True),
                "metrics.total.positive_top1",
            ),
            (
                "negative-metric",
                lambda d: d["metrics"]["ru"].update(positive_top1=-1),
                "metrics.ru.positive_top1",
            ),
            (
                "range-metric",
                lambda d: d["metrics"]["total"].update(positive_miss=999),
                "metrics.total.positive_miss",
            ),
            (
                "denominator",
                lambda d: d["metrics"]["en"].update(exact_total=5),
                "exact_total",
            ),
            (
                "missing-metric",
                lambda d: d["metrics"]["ru"].pop("positive_top3"),
                "positive_top3",
            ),
            (
                "total-sum",
                lambda d: d["metrics"]["total"].update(positive_top1=1),
                "positive_top1",
            ),
            (
                "missing-guarantee",
                lambda d: d["guarantees"].pop("p1"),
                "positive_top1",
            ),
            (
                "empty-guarantees",
                lambda d: d.update(guarantees={}),
                "positive_top3",
            ),
            (
                "impossible-code",
                lambda d: d["guarantees"].update(p1="100"),
                "p1",
            ),
            (
                "zero-code",
                lambda d: d["guarantees"].update(p1="000"),
                "p1",
            ),
            (
                "wrong-group-code",
                lambda d: d["guarantees"].update(n1="111"),
                "n1",
            ),
            (
                "unknown-id",
                lambda d: d["guarantees"].update(no_such_id="111"),
                "no_such_id",
            ),
            (
                "negative-empty-count",
                lambda d: d["guarantees"].pop("n1"),
                "negative",
            ),
            (
                "ambiguous-count",
                lambda d: d["guarantees"].pop("a1"),
                "ambiguous_correct",
            ),
        ):
            with self.subTest(case=label):
                data = json.loads(json.dumps(payload))
                mutate(data)
                self.assert_invalid_baseline(
                    data, cases, "test-hash", fragment
                )

    def test_real_baseline_copy_rejects_one_removed_guarantee(self):
        baseline = json.loads(
            quality.BASELINE_PATH.read_text(encoding="utf-8")
        )
        cases = fixture.build_cases()
        counts = quality.case_counts(cases)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "baseline.json"
            path.write_text(
                json.dumps(baseline, ensure_ascii=False), encoding="utf-8"
            )
            self.assertEqual(
                quality.load_baseline(
                    path, baseline["fixture_sha256"], counts, cases
                ),
                baseline,
            )
            removed = json.loads(json.dumps(baseline))
            removed["guarantees"].pop(
                "pos-ru-brimwold-cert-check-dev-natural"
            )
            path.write_text(
                json.dumps(removed, ensure_ascii=False), encoding="utf-8"
            )
            with self.assertRaises(quality.QualityError) as context:
                quality.load_baseline(
                    path, baseline["fixture_sha256"], counts, cases
                )
        self.assertIn("positive_top1", str(context.exception))

    def test_real_baseline_copy_rejects_positive_counter_contradiction(self):
        baseline = json.loads(
            quality.BASELINE_PATH.read_text(encoding="utf-8")
        )
        cases = fixture.build_cases()
        counts = quality.case_counts(cases)
        baseline["metrics"]["ru"]["positive_wrong"] = 1
        baseline["metrics"]["total"]["positive_wrong"] = 1
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "baseline.json"
            path.write_text(
                json.dumps(baseline, ensure_ascii=False), encoding="utf-8"
            )
            with self.assertRaises(quality.QualityError) as context:
                quality.load_baseline(
                    path, baseline["fixture_sha256"], counts, cases
                )
        message = str(context.exception)
        self.assertIn("ru", message)
        self.assertIn("positive_wrong", message)
        self.assertIn("positive_total", message)

    def test_positive_counter_constraints_are_independent(self):
        # Верный второй кандидат в ambiguous: Top-3 есть, Top-1 и matched нет.
        cases_top3 = [make_case("p1", "ru", "positive_exact", ["a"])]
        results_top3 = {"p1": make_result("ambiguous", ["x", "a"])}
        payload_top3 = baseline_for(cases_top3, results_top3)
        self.assertEqual(payload_top3["guarantees"], {"p1": "010"})
        data = json.loads(json.dumps(payload_top3))
        for scope in ("total", "ru"):
            data["metrics"][scope]["positive_miss"] = 1
        message = self.assert_invalid_baseline(
            data, cases_top3, "test-hash", "positive_top3"
        )
        self.assertIn("total", message)
        self.assertIn("ru", message)
        self.assertIn("positive_miss", message)
        self.assertIn("positive_total", message)

        # Верный первый кандидат в ambiguous: Top-1 есть, matched нет.
        cases_top1 = [make_case("p1", "ru", "positive_exact", ["a"])]
        results_top1 = {"p1": make_result("ambiguous", ["a", "x"])}
        payload_top1 = baseline_for(cases_top1, results_top1)
        self.assertEqual(payload_top1["guarantees"], {"p1": "110"})
        data = json.loads(json.dumps(payload_top1))
        for scope in ("total", "ru"):
            data["metrics"][scope]["positive_wrong"] = 1
        message = self.assert_invalid_baseline(
            data, cases_top1, "test-hash", "positive_top1"
        )
        self.assertIn("total", message)
        self.assertIn("ru", message)
        self.assertIn("positive_wrong", message)
        self.assertIn("positive_total", message)

    def test_positive_counter_boundaries_and_full_success_are_allowed(self):
        cases = [
            make_case("p_wrong_second", "ru", "positive_exact", ["a"]),
            make_case("p_ambiguous_first", "ru", "positive_exact", ["b"]),
            make_case("p_full", "ru", "positive_exact", ["c"]),
            make_case("n1", "ru", "negative_staging", []),
            make_case("a1", "ru", "ambiguous", ["a", "b"]),
        ]
        results = {
            "p_wrong_second": make_result("matched", ["foreign", "a"]),
            "p_ambiguous_first": make_result("ambiguous", ["b", "foreign"]),
            "p_full": make_result("matched", ["c"]),
            "n1": make_result("no_match", []),
            "a1": make_result("ambiguous", ["b", "a"]),
        }
        payload = baseline_for(cases, results)
        self.assertEqual(payload["guarantees"], {
            "a1": "a", "n1": "e", "p_ambiguous_first": "110",
            "p_full": "111", "p_wrong_second": "010",
        })
        counts = quality.case_counts(cases)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "baseline.json"
            path.write_text(
                json.dumps(payload, ensure_ascii=False), encoding="utf-8"
            )
            self.assertEqual(
                quality.load_baseline(path, "test-hash", counts, cases),
                payload,
            )
        metrics, outcomes = quality.evaluate_cases(cases, results)
        self.assertEqual(
            quality.detect_regressions(
                payload, metrics, outcomes, results,
                {case["id"]: case for case in cases},
            ),
            [],
        )

        success_cases = [
            make_case("p1", "ru", "positive_exact", ["a"]),
            make_case("p2", "en", "positive_paraphrase", ["b"]),
            make_case("n1", "ru", "negative_staging", []),
            make_case("n2", "en", "negative_action", []),
            make_case("a1", "ru", "ambiguous", ["a", "b"]),
            make_case("a2", "en", "ambiguous", ["a", "b"]),
        ]
        success_results = {
            "p1": make_result("matched", ["a"]),
            "p2": make_result("matched", ["b"]),
            "n1": make_result("no_match", []),
            "n2": make_result("no_match", []),
            "a1": make_result("ambiguous", ["a", "b"]),
            "a2": make_result("ambiguous", ["b", "a"]),
        }
        success_payload = baseline_for(success_cases, success_results)
        success_counts = quality.case_counts(success_cases)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "success.json"
            path.write_text(
                json.dumps(success_payload, ensure_ascii=False),
                encoding="utf-8",
            )
            self.assertEqual(
                quality.load_baseline(
                    path, "test-hash", success_counts, success_cases
                ),
                success_payload,
            )

    def test_empty_guarantees_and_improvement_are_allowed(self):
        cases = [
            make_case("p1", "ru", "positive_exact", ["a"]),
            make_case("n1", "ru", "negative_staging", []),
            make_case("a1", "ru", "ambiguous", ["a", "b"]),
        ]
        results = {
            "p1": make_result("no_match", []),
            "n1": make_result("matched", ["a"]),
            "a1": make_result("matched", ["a"]),
        }
        payload = baseline_for(cases, results)
        self.assertEqual(payload["guarantees"], {})
        counts = quality.case_counts(cases)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "baseline.json"
            path.write_text(
                json.dumps(payload, ensure_ascii=False), encoding="utf-8"
            )
            self.assertEqual(
                quality.load_baseline(path, "test-hash", counts, cases),
                payload,
            )
        metrics, outcomes = quality.evaluate_cases(cases, results)
        cases_by_id = {case["id"]: case for case in cases}
        self.assertEqual(
            quality.detect_regressions(
                payload, metrics, outcomes, results, cases_by_id
            ),
            [],
        )
        improved = {
            "p1": make_result("matched", ["a"]),
            "n1": make_result("no_match", []),
            "a1": make_result("ambiguous", ["a", "b"]),
        }
        improved_metrics, improved_outcomes = quality.evaluate_cases(
            cases, improved
        )
        self.assertEqual(
            quality.detect_regressions(
                payload, improved_metrics, improved_outcomes, improved,
                cases_by_id,
            ),
            [],
        )

    def test_sparse_baseline_is_valid_and_improvement_is_allowed(self):
        cases = [
            make_case("p1", "ru", "positive_exact", ["a"]),
            make_case("p2", "ru", "positive_paraphrase", ["b"]),
            make_case("p3", "ru", "positive_natural", ["c"]),
            make_case("p4", "ru", "positive_natural", ["d"]),
            make_case("n1", "ru", "negative_staging", []),
            make_case("n2", "ru", "negative_action", []),
            make_case("a1", "ru", "ambiguous", ["a", "b"]),
            make_case("a2", "ru", "ambiguous", ["a", "b"]),
        ]
        results = {
            "p1": make_result("matched", ["a"]),
            "p2": make_result("ambiguous", ["b", "x"]),
            "p3": make_result("ambiguous", ["x", "c"]),
            "p4": make_result("no_match", []),
            "n1": make_result("no_match", []),
            "n2": make_result("matched", ["a"]),
            "a1": make_result("ambiguous", ["b", "a"]),
            "a2": make_result("matched", ["a"]),
        }
        payload = baseline_for(cases, results)
        self.assertEqual(payload["guarantees"], {
            "a1": "a", "n1": "e", "p1": "111", "p2": "110", "p3": "010",
        })
        counts = quality.case_counts(cases)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "baseline.json"
            path.write_text(
                json.dumps(payload, ensure_ascii=False), encoding="utf-8"
            )
            self.assertEqual(
                quality.load_baseline(path, "test-hash", counts, cases),
                payload,
            )
        metrics, outcomes = quality.evaluate_cases(cases, results)
        cases_by_id = {case["id"]: case for case in cases}
        self.assertEqual(
            quality.detect_regressions(
                payload, metrics, outcomes, results, cases_by_id
            ),
            [],
        )
        improved = dict(results)
        improved["p4"] = make_result("matched", ["d"])
        improved["n2"] = make_result("no_match", [])
        improved["a2"] = make_result("ambiguous", ["a", "b"])
        improved_metrics, improved_outcomes = quality.evaluate_cases(
            cases, improved
        )
        self.assertEqual(
            quality.detect_regressions(
                payload, improved_metrics, improved_outcomes, improved,
                cases_by_id,
            ),
            [],
        )

    def test_standard_fixture_v1_targets_guard_in_memory(self):
        baseline = json.loads(
            quality.BASELINE_PATH.read_text(encoding="utf-8")
        )
        cases = fixture.build_cases()
        cases_by_id = {case["id"]: case for case in cases}

        def target_result(case):
            group = fixture.group_of(case["kind"])
            if group == "positive":
                return {
                    "schema_version": 1,
                    "status": "matched",
                    "total": 1,
                    "matches": [{
                        "name": case["expected"][0],
                        "version": 1,
                        "effects": "none",
                        "score": 100,
                        "reason": "exact_trigger",
                    }],
                }
            if group == "negative":
                return make_result("no_match", [])
            return {
                "schema_version": 1,
                "status": "ambiguous",
                "total": 2,
                "matches": [
                    {
                        "name": name,
                        "version": 1,
                        "effects": "none",
                        "score": 60,
                        "reason": "similar_trigger",
                    }
                    for name in case["expected"]
                ],
            }

        results = {
            case["id"]: target_result(case) for case in cases
        }
        metrics, outcomes = quality.evaluate_cases(cases, results)
        self.assertEqual(
            quality.check_v1_targets(cases, outcomes, results), []
        )
        self.assertEqual(
            quality.detect_regressions(
                baseline, metrics, outcomes, results, cases_by_id
            ),
            [],
        )

        old_miss = next(
            case for case in cases
            if fixture.group_of(case["kind"]) == "positive"
            and case["id"] not in baseline["guarantees"]
        )
        old_false = next(
            case for case in cases
            if fixture.group_of(case["kind"]) == "negative"
            and case["id"] not in baseline["guarantees"]
        )
        regressed = dict(results)
        regressed[old_miss["id"]] = make_result("no_match", [])
        regressed[old_false["id"]] = {
            "schema_version": 1,
            "status": "matched",
            "total": 1,
            "matches": [{
                "name": "foreign-candidate",
                "version": 1,
                "effects": "none",
                "score": 60,
                "reason": "similar_trigger",
            }],
        }
        regressed_metrics, regressed_outcomes = quality.evaluate_cases(
            cases, regressed
        )
        self.assertEqual(
            quality.detect_regressions(
                baseline, regressed_metrics, regressed_outcomes,
                regressed, cases_by_id,
            ),
            [],
        )
        failures = quality.check_v1_targets(
            cases, regressed_outcomes, regressed
        )
        self.assertEqual(len(failures), 2)
        rendered = quality.format_failures(failures)
        self.assertIn(old_miss["id"], rendered)
        self.assertIn(old_false["id"], rendered)
        self.assertIn("positive", rendered)
        self.assertIn("negative", rendered)
        self.assertIn(old_miss["expected"][0], rendered)
        self.assertIn("foreign-candidate", rendered)
        self.assertNotIn(old_miss["query"], rendered)
        self.assertNotIn(old_false["query"], rendered)

    def test_run_quality_v1_success_and_target_failure(self):
        baseline = json.loads(
            quality.BASELINE_PATH.read_text(encoding="utf-8")
        )
        cases = fixture.build_cases()
        results = {
            case["id"]: standard_target_result(case) for case in cases
        }

        def run_with(current_results):
            with ExitStack() as stack:
                stack.enter_context(mock.patch.object(
                    quality, "validate_fixture_clis"
                ))
                stack.enter_context(mock.patch.object(
                    quality, "python_batch", return_value=current_results
                ))
                stack.enter_context(mock.patch.object(
                    quality, "go_batch", return_value=current_results
                ))
                stack.enter_context(mock.patch.object(
                    quality, "compare_batches"
                ))
                stack.enter_context(mock.patch.object(
                    quality, "spot_check_cli"
                ))
                return quality.run_quality(
                    quality.ROOT / "tests" / "match_quality.py"
                )

        report, duration = run_with(results)
        self.assertEqual(report.count("fixture v1 targets: OK"), 1)
        self.assertEqual(report.count("baseline: OK"), 1)
        self.assertIn("Top-1: 600/600", report)
        self.assertGreaterEqual(duration, 0)

        old_miss = next(
            case for case in cases
            if fixture.group_of(case["kind"]) == "positive"
            and case["id"] not in baseline["guarantees"]
        )
        regressed = dict(results)
        regressed[old_miss["id"]] = make_result("no_match", [])
        with self.assertRaises(quality.QualityError) as context:
            run_with(regressed)
        message = str(context.exception)
        self.assertIn("цель fixture v1 positive", message)
        self.assertIn(old_miss["id"], message)
        self.assertNotIn("fixture v1 targets: OK", message)

    def test_run_quality_future_fixture_version_skips_v1_success(self):
        baseline = json.loads(
            quality.BASELINE_PATH.read_text(encoding="utf-8")
        )
        cases = fixture.build_cases()
        counts = quality.case_counts(cases)
        results = {
            case["id"]: standard_target_result(case) for case in cases
        }
        future = json.loads(json.dumps(baseline))
        future["fixture_version"] = 2
        future["fixture_sha256"] = "future-hash"
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "baseline-v2.json"
            path.write_text(
                json.dumps(future, ensure_ascii=False), encoding="utf-8"
            )
            with ExitStack() as stack:
                stack.enter_context(mock.patch.object(
                    fixture, "FIXTURE_VERSION", 2
                ))
                stack.enter_context(mock.patch.object(
                    fixture, "build_project"
                ))
                stack.enter_context(mock.patch.object(
                    fixture, "fixture_digest", return_value="future-hash"
                ))
                stack.enter_context(mock.patch.object(
                    quality, "validate_fixture_clis"
                ))
                stack.enter_context(mock.patch.object(
                    quality, "python_batch", return_value=results
                ))
                stack.enter_context(mock.patch.object(
                    quality, "go_batch", return_value=results
                ))
                stack.enter_context(mock.patch.object(
                    quality, "compare_batches"
                ))
                stack.enter_context(mock.patch.object(
                    quality, "spot_check_cli"
                ))
                v1_check = stack.enter_context(mock.patch.object(
                    quality, "check_v1_targets",
                    wraps=quality.check_v1_targets,
                ))
                report, duration = quality.run_quality(
                    quality.ROOT / "tests" / "match_quality.py",
                    baseline_path=path,
                )
        self.assertEqual(v1_check.call_count, 0)
        self.assertNotIn("fixture v1 targets", report)
        self.assertEqual(report.count("baseline: OK"), 1)
        self.assertIn("fixture v2, 100 synthetic skills", report)
        self.assertIn("Top-1: 600/600", report)
        self.assertGreaterEqual(duration, 0)
        self.assertEqual(counts["total"], 1000)

    def test_makefile_target_wiring(self):
        text = (quality.ROOT / "Makefile").read_text(encoding="utf-8")
        lines = text.splitlines()
        phony = []
        collecting = False
        for line in lines:
            if line.startswith(".PHONY:"):
                collecting = True
            elif collecting and not line.startswith("\t"):
                break
            if collecting:
                phony.extend(line.replace(".PHONY:", "", 1).split())
        self.assertIn("test-match-quality", phony)
        target_lines = [
            line for line in lines if line.startswith("test-match-quality:")
        ]
        self.assertEqual(len(target_lines), 1)
        self.assertIn("##", target_lines[0])
        for aggregate in ("ci:", "ci-go:"):
            matching = [line for line in lines if line.startswith(aggregate)]
            self.assertEqual(len(matching), 1, aggregate)
            parts = matching[0].split()
            self.assertEqual(parts.count("test-match-quality"), 1, aggregate)
        self.assertNotIn("test-match-quality", next(
            line for line in lines if line.startswith("python-check:")
        ))

    @staticmethod
    def current(cases, results):
        metrics, outcomes = quality.evaluate_cases(cases, results)
        return metrics, outcomes, results


if __name__ == "__main__":
    unittest.main()
