"""Synthetic completeness checks; no official fixture answers are imported."""
from __future__ import annotations

from copy import deepcopy
import importlib.util
from pathlib import Path
import unittest


SPEC = importlib.util.spec_from_file_location("precisionmem_official_runner", Path(__file__).parents[1] / "run_official.py")
runner = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(runner)


def coverage():
    return {"single_ids": ["one", "two"], "session_ids": ["dialogue"],
            "turn_ids": [("dialogue", 0), ("dialogue", 1)], "belief_ids": ["source"]}


def report(suite="single-turn"):
    rows = [{"caseId": name, "category": "synthetic", "passed": passed,
             "failures": [] if passed else ["synthetic assertion failure"],
             "retrievalLatencyMs": 1.25, "retrievalPrecision": 1.0 if passed else 0.5,
             "retrievalRecall": 1.0}
            for name, passed in (("one", True), ("two", False))]
    summary = {"caseCount": 2, "totalCases": 2, "totalPassed": 1, "passRate": 0.5}
    if suite == "session":
        for index, row in enumerate(rows):
            row.update(caseId="dialogue", turnIndex=index, driftScore=0.0)
        summary.update(caseCount=1, turnCount=2)
    return {"provider": runner.PROVIDER, "cases": rows, "retrieval": summary,
            "provenance": {"provider": runner.PROVIDER, "benchmarkCommit": runner.BENCHMARK_COMMIT},
            "ingestion": {"beliefCount": 1, "perBelief": [{"beliefId": "source", "latencyMs": 2.0}]}}


class CompletenessTests(unittest.TestCase):
    def test_score_failure_is_a_complete_run(self):
        result = runner.validate_report(report(), "single-turn", coverage())
        self.assertTrue(result["complete"])
        self.assertEqual(result["failed"], 1)
        runner.validate_tap("TAP version 13\nok 1 - first\nnot ok 2 - second\n1..2\n", 2, 1, 1)

    def test_missing_or_duplicate_case_does_not_shrink_denominator(self):
        for mutate in (lambda x: x["cases"].pop(),
                       lambda x: x["cases"].append(x["cases"][0]),
                       lambda x: x["cases"].reverse()):
            candidate = report()
            mutate(candidate)
            with self.assertRaises(ValueError):
                runner.validate_report(candidate, "single-turn", coverage())

    def test_inconsistent_summary_or_assertion_status_is_rejected(self):
        mutations = (lambda x: x["retrieval"].update(totalCases=1),
                     lambda x: x["retrieval"].update(totalPassed=2),
                     lambda x: x["retrieval"].update(passRate=1.0),
                     lambda x: x["cases"][1].update(passed=True),
                     lambda x: x["cases"][0].update(retrievalLatencyMs=float("nan")))
        for mutate in mutations:
            candidate = report()
            mutate(candidate)
            with self.assertRaises(ValueError):
                runner.validate_report(candidate, "single-turn", coverage())

    def test_fresh_ingestion_and_correct_runner_provenance_are_required(self):
        for mutate in (lambda x: x.pop("ingestion"),
                       lambda x: x["ingestion"]["perBelief"].clear(),
                       lambda x: x["provenance"].update(benchmarkCommit="different")):
            candidate = report()
            mutate(candidate)
            with self.assertRaises(ValueError):
                runner.validate_report(candidate, "single-turn", coverage())

    def test_session_denominator_is_turns_with_separate_ava_case_count(self):
        result = runner.validate_report(report("session"), "session", coverage())
        self.assertEqual(result["scored_cases_or_turns"], 2)
        self.assertEqual(result["ava_tests"], 1)
        self.assertEqual(result["ava_failed_tests"], 1)
        candidate = report("session")
        candidate["cases"][1]["turnIndex"] = 0
        with self.assertRaises(ValueError):
            runner.validate_report(candidate, "session", coverage())

    def test_tap_skip_runtime_failure_and_unexpected_exit_fail_validation(self):
        for log, code in (("ok 1 - first\n1..2\n", 1),
                          ("ok 1 - first # SKIP\nnot ok 2 - second\n1..2\n", 1),
                          ("ok 1 - first\nnot ok 2 - second\n1..2\nBail out! error\n", 1),
                          ("ok 1 - first\nnot ok 2 - second\n1..2\n", 2)):
            with self.assertRaises(ValueError):
                runner.validate_tap(log, 2, 1, code)

    def test_http_errors_and_missing_second_seed_are_runtime_failures(self):
        good = ('INFO: 127.0.0.1 - "DELETE /reset HTTP/1.1" 200 OK\n'
                'INFO: 127.0.0.1 - "POST /add HTTP/1.1" 200 OK\n'
                'INFO: 127.0.0.1 - "POST /search HTTP/1.1" 200 OK\n') * 2
        self.assertEqual(runner.audit_service_log(good, 1)["reset"], 2)
        for invalid in (good.replace("200 OK", "422 Unprocessable", 1),
                        good.splitlines(keepends=True)[:3], good + "ERROR: process failed\n"):
            with self.assertRaises(ValueError):
                runner.audit_service_log("".join(invalid) if isinstance(invalid, list) else invalid, 1)

    def test_cross_environment_comparison_ignores_timing_and_provenance_only(self):
        left, right = report(), report()
        right["cases"].reverse()
        right["cases"][0]["retrievalLatencyMs"] = 99.0
        right["ingestion"]["perBelief"][0]["latencyMs"] = 99.0
        right["provenance"]["generatedAt"] = "different runtime"
        self.assertEqual(runner.scoring_rows(left), runner.scoring_rows(right))
        right["cases"][0]["retrievalPrecision"] = 0.25
        self.assertNotEqual(runner.scoring_rows(left), runner.scoring_rows(right))


if __name__ == "__main__":
    unittest.main()
