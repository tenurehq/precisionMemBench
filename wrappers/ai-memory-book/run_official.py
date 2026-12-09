"""Run both unchanged official suites and distinguish scores from completeness.

This orchestration reads fixture identities/counts for coverage verification.
Neither it nor the fixture files are imported by the provider service.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys


ROOT = Path(__file__).resolve().parent
BENCHMARK_COMMIT = "61a712a1754e7d27b6dee42da32a2c214b003ece"
PROVIDER_COMMIT = "38c4b88d9efb908f879e18f7a097aa8bbe15e8a9"
SERVICE_SHA256 = "667ad0851a83196578e62fad3de80da071565f6c49834a73b97995cd7f217307"
PROVIDER = "ai-memory-book"
SUITES = (
    ("single-turn", "src/retrieval.external.eval.test.ts", "retrieval-report-ai-memory-book.json"),
    ("session", "src/session-retrieval.external.eval.test.ts", "session-retrieval-report-ai-memory-book.json"),
)


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write_json(path: Path, value) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2, sort_keys=True, allow_nan=False) + "\n", encoding="utf-8")


def read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def git(upstream: Path, *args) -> str:
    return subprocess.check_output(["git", *args], cwd=upstream, text=True).strip()


def verify_bundle(directory: Path = ROOT) -> dict:
    manifest = read_json(directory / "bundle-manifest.json")
    actual = {p.relative_to(directory).as_posix(): sha(p) for p in directory.rglob("*")
              if p.is_file() and "__pycache__" not in p.parts
              and p.name != "bundle-manifest.json"}
    if manifest["files"] != actual:
        raise ValueError("submission bundle differs from its frozen manifest")
    if actual.get("ai_memory_book_service.py") != SERVICE_SHA256:
        raise ValueError("service differs from its pre-evaluation freeze")
    runtime = read_json(directory / "runtime-lock.json")
    if (runtime["provider_commit"] != PROVIDER_COMMIT
            or runtime["benchmark_commit"] != BENCHMARK_COMMIT
            or runtime["service_sha256"] != SERVICE_SHA256):
        raise ValueError("runtime source pins changed")
    return {"files": len(actual), "manifest_sha256": sha(directory / "bundle-manifest.json"),
            "service_sha256": SERVICE_SHA256, "provider_commit": PROVIDER_COMMIT}


def protocol_snapshot(upstream: Path) -> dict:
    if git(upstream, "rev-parse", "HEAD") != BENCHMARK_COMMIT:
        raise ValueError("benchmark checkout does not match the official pinned commit")
    tracked = git(upstream, "ls-tree", "-r", "--name-only", "HEAD").splitlines()
    selected = [name for name in tracked if name.startswith(("src/", "fixtures/"))
                or name in {"package.json", "package-lock.json", "tsconfig.json", "SUBMITTING.md"}]
    hashes = {}
    for name in selected:
        original = subprocess.check_output(["git", "show", f"HEAD:{name}"], cwd=upstream)
        expected = hashlib.sha256(original).hexdigest()
        if sha(upstream / name) != expected:
            raise ValueError(f"official protocol was modified: {name}")
        hashes[name] = expected
    expected_config = json.loads(git(upstream, "show", "HEAD:providers.config.json"))
    expected_config.update(read_json(ROOT / "providers_config.json"))
    if read_json(upstream / "providers.config.json") != expected_config:
        raise ValueError("provider registration changed existing upstream entries")
    return {"benchmark_commit": BENCHMARK_COMMIT, "files": hashes,
            "registered_providers_sha256": sha(upstream / "providers.config.json")}


def expected_coverage(upstream: Path) -> dict:
    single = read_json(upstream / "fixtures/retrieval.cases.json")
    sessions = read_json(upstream / "fixtures/session-retrieval.cases.json")
    beliefs = read_json(upstream / "fixtures/beliefs.seed.json")
    single_ids = [row["caseId"] for row in single]
    session_ids = [row["caseId"] for row in sessions]
    turn_ids = [(case["caseId"], turn["turnIndex"]) for case in sessions for turn in case["turns"]]
    belief_ids = [row["_id"] for row in beliefs]
    for values in (single_ids, session_ids, turn_ids, belief_ids):
        if not values or len(values) != len(set(values)):
            raise ValueError("official fixture identity coverage is empty or duplicated")
    return {"single_ids": single_ids, "session_ids": session_ids,
            "turn_ids": turn_ids, "belief_ids": belief_ids}


def _finite(value, label: str, *, nonnegative: bool = False) -> None:
    if type(value) not in (int, float) or not math.isfinite(value) or (nonnegative and value < 0):
        raise ValueError(f"invalid numeric field: {label}")


def validate_report(report: dict, suite: str, coverage: dict) -> dict:
    if report.get("provider") != PROVIDER:
        raise ValueError("report provider is incorrect")
    provenance = report.get("provenance", {})
    if (provenance.get("benchmarkCommit") != BENCHMARK_COMMIT
            or provenance.get("provider") != PROVIDER):
        raise ValueError("report provenance does not match the pinned official runner")
    rows = report.get("cases")
    if not isinstance(rows, list):
        raise ValueError("report cases are missing")
    if suite == "single-turn":
        expected = coverage["single_ids"]
        observed = [row.get("caseId") for row in rows]
        case_count = len(expected)
    elif suite == "session":
        expected = [tuple(pair) for pair in coverage["turn_ids"]]
        observed = [(row.get("caseId"), row.get("turnIndex")) for row in rows]
        case_count = len(coverage["session_ids"])
    else:
        raise ValueError("unknown suite")
    if observed != expected or len(observed) != len(set(observed)):
        raise ValueError("report does not cover every official case/turn exactly once in order")
    for row in rows:
        failures = row.get("failures")
        if (type(row.get("passed")) is not bool or not isinstance(failures, list)
                or not all(isinstance(f, str) for f in failures)
                or row["passed"] != (not failures)):
            raise ValueError("report assertion status is inconsistent")
        _finite(row.get("retrievalLatencyMs"), "retrievalLatencyMs", nonnegative=True)
        for field in ("retrievalPrecision", "retrievalRecall"):
            if row.get(field) is not None:
                _finite(row[field], field)
        if suite == "session":
            _finite(row.get("driftScore"), "driftScore")
    summary = report.get("retrieval", {})
    passed = sum(row["passed"] for row in rows)
    if (summary.get("caseCount") != case_count or summary.get("totalCases") != len(rows)
            or summary.get("totalPassed") != passed):
        raise ValueError("report summary denominator or pass count is inconsistent")
    if suite == "session" and summary.get("turnCount") != len(rows):
        raise ValueError("session turn denominator is inconsistent")
    rate = summary.get("passRate")
    _finite(rate, "passRate")
    if not math.isclose(rate, passed / len(rows), rel_tol=0, abs_tol=0.000050001):
        raise ValueError("rounded pass rate is inconsistent")
    ingestion = report.get("ingestion", {})
    seeded = ingestion.get("perBelief", [])
    if (ingestion.get("beliefCount") != len(coverage["belief_ids"])
            or [row.get("beliefId") for row in seeded] != coverage["belief_ids"]):
        raise ValueError("run did not report complete fresh ingestion")
    for row in seeded:
        _finite(row.get("latencyMs"), "ingestion latency", nonnegative=True)
    failed_tests = (len(rows) - passed if suite == "single-turn" else
                    sum(any(row["caseId"] == case and not row["passed"] for row in rows)
                        for case in coverage["session_ids"]))
    return {"complete": True, "scored_cases_or_turns": len(rows), "passed": passed,
            "failed": len(rows) - passed, "ava_tests": case_count,
            "ava_failed_tests": failed_tests, "official_leaderboard_accepted": False}


def validate_tap(log: str, expected_tests: int, failed_tests: int, exit_code: int) -> None:
    plans = re.findall(r"(?m)^1\.\.(\d+)\s*$", log)
    results = re.findall(r"(?m)^(not ok|ok) (\d+)([^\n]*)$", log)
    if plans != [str(expected_tests)] or [int(row[1]) for row in results] != list(range(1, expected_tests + 1)):
        raise ValueError("AVA TAP plan/results are incomplete or include an unexpected hook/error")
    if any(re.search(r"#\s*(?:skip|todo)\b", row[2], re.I) for row in results):
        raise ValueError("AVA skipped or deferred a required test")
    if sum(row[0] == "not ok" for row in results) != failed_tests:
        raise ValueError("AVA failures do not match the complete official report")
    if re.search(r"(?im)^(?:Bail out!|#\s*(?:uncaught exception|unhandled rejection|internal error))", log):
        raise ValueError("AVA reported a runtime failure")
    if exit_code != (1 if failed_tests else 0):
        raise ValueError("AVA exit code does not correspond to its recorded assertions")


def audit_service_log(log: str, expected_seed_count: int) -> dict:
    calls = re.findall(r'"(POST|DELETE|GET) /(add|search|reset|openapi\.json)[^"\n]*" (\d{3})\b', log)
    if any(status != "200" for _, _, status in calls):
        raise ValueError("provider HTTP contract returned a non-200 response")
    if "Traceback (most recent call last):" in log or re.search(r"(?m)\bERROR:\s", log):
        raise ValueError("provider logged a runtime exception")
    counts = {path: sum(item[1] == path for item in calls) for path in ("add", "search", "reset")}
    if counts["add"] < 2 * expected_seed_count or counts["reset"] < 2 or not counts["search"]:
        raise ValueError("service access log does not cover both freshly seeded suites")
    return counts


def scoring_rows(report: dict) -> dict:
    """Canonical scoring evidence only; transport/ingestion times are excluded."""
    rows = {}
    for row in report["cases"]:
        key = (row["caseId"], row.get("turnIndex"))
        if key in rows:
            raise ValueError("duplicate scoring identity")
        rows[key] = {name: value for name, value in row.items() if name != "retrievalLatencyMs"}
    return rows


def compare_scores(baseline: Path, output: Path) -> None:
    comparisons = []
    for suite, _, name in SUITES:
        source, measured = baseline / name, output / name
        left, right = scoring_rows(read_json(source)), scoring_rows(read_json(measured))
        changed = [list(key) for key in sorted(left.keys() | right.keys(), key=str)
                   if left.get(key) != right.get(key)]
        comparisons.append({"suite": suite, "baseline_sha256": sha(source),
                            "measured_sha256": sha(measured), "cases_or_turns": len(right),
                            "scoring_equal": not changed, "changed_identities": changed})
    write_json(output / "local-container-comparison.json", comparisons)
    if any(not row["scoring_equal"] for row in comparisons):
        raise ValueError("container scoring evidence differs from the frozen local reproduction")


def prepare(upstream: Path, output: Path) -> None:
    bundle = verify_bundle()
    if git(upstream, "rev-parse", "HEAD") != BENCHMARK_COMMIT:
        raise ValueError("wrong benchmark checkout")
    original = json.loads(git(upstream, "show", "HEAD:providers.config.json"))
    entry = read_json(ROOT / "providers_config.json")
    if PROVIDER in original:
        raise ValueError("pinned benchmark already defines this provider")
    original.update(entry)
    write_json(upstream / "providers.config.json", original)
    destination = upstream / "wrappers" / PROVIDER
    shutil.copytree(ROOT, destination, ignore=shutil.ignore_patterns("__pycache__"))
    snapshot = protocol_snapshot(upstream)
    coverage = expected_coverage(upstream)
    output.mkdir(parents=True, exist_ok=True)
    write_json(output / "protocol-snapshot.json", snapshot)
    write_json(output / "coverage.json", coverage)
    write_json(output / "bundle-verification.json", bundle)
    shutil.copytree(ROOT, output / "submission-bundle", ignore=shutil.ignore_patterns("__pycache__"))


def run(upstream: Path, output: Path) -> bool:
    verify_bundle()
    before = read_json(output / "protocol-snapshot.json")
    if protocol_snapshot(upstream) != before:
        raise ValueError("official inputs differ from their pre-run snapshot")
    coverage = expected_coverage(upstream)
    if json.loads(json.dumps(coverage)) != read_json(output / "coverage.json"):
        raise ValueError("fixture denominator changed")
    matrix = []
    env = {**os.environ, "MEMORY_PROVIDER": PROVIDER, "RESEED": "true",
           "AI_MEMORY_BOOK_URL": "http://127.0.0.1:8080", "FORCE_COLOR": "0"}
    for suite, test_file, report_name in SUITES:
        source_report = upstream / "test-results" / report_name
        source_report.unlink(missing_ok=True)
        command = ["node", "node_modules/ava/entrypoints/cli.js", "--tap", "--timeout", "10m", test_file]
        record = {"suite": suite, "command": command, "status": "running",
                  "started_at": datetime.now(timezone.utc).isoformat()}
        matrix.append(record)
        write_json(output / "matrix.json", matrix)
        log_path = output / f"{suite}.tap"
        try:
            with log_path.open("w", encoding="utf-8") as stream:
                result = subprocess.run(command, cwd=upstream, env=env, stdout=stream,
                                        stderr=subprocess.STDOUT, timeout=900, check=False)
            record["exit_code"] = result.returncode
            if not source_report.is_file():
                raise ValueError("official runner did not produce its report")
            shutil.copyfile(source_report, output / report_name)
            report = read_json(source_report)
            measured = validate_report(report, suite, coverage)
            validate_tap(log_path.read_text(encoding="utf-8"), measured["ava_tests"],
                         measured["ava_failed_tests"], result.returncode)
            if protocol_snapshot(upstream) != before:
                raise ValueError("official source or fixtures changed during evaluation")
            record.update(measured)
            record.update(status="complete", report=report_name, report_sha256=sha(source_report))
        except Exception as exc:
            record.update(status="incomplete", error=f"{type(exc).__name__}: {exc}")
            # Preserve partial reports without implying completion.
            if source_report.is_file():
                shutil.copyfile(source_report, output / report_name)
        finally:
            record["finished_at"] = datetime.now(timezone.utc).isoformat()
            if log_path.is_file():
                record["log_sha256"] = sha(log_path)
            write_json(output / "matrix.json", matrix)
            print(json.dumps(record, sort_keys=True), flush=True)
        # Every suite is attempted, including after score failures, timeouts,
        # missing reports, or runtime errors from the preceding suite.
    return len(matrix) == 2 and all(item["status"] == "complete" for item in matrix)


def verify_output(upstream: Path, output: Path, service_log: Path) -> None:
    if protocol_snapshot(upstream) != read_json(output / "protocol-snapshot.json"):
        raise ValueError("protocol changed after the run")
    coverage = expected_coverage(upstream)
    matrix = read_json(output / "matrix.json")
    if [r["suite"] for r in matrix] != [suite for suite, _, _ in SUITES]:
        raise ValueError("both official suites are required")
    verified = []
    for record, (suite, _, name) in zip(matrix, SUITES):
        report = output / name
        log = output / f"{suite}.tap"
        if (record["status"] != "complete" or sha(report) != record["report_sha256"]
                or sha(log) != record["log_sha256"]):
            raise ValueError("run is incomplete or its evidence changed")
        measured = validate_report(read_json(report), suite, coverage)
        validate_tap(log.read_text(encoding="utf-8"), measured["ava_tests"],
                     measured["ava_failed_tests"], record["exit_code"])
        verified.append({"suite": suite, **measured})
    access = audit_service_log(service_log.read_text(encoding="utf-8"), len(coverage["belief_ids"]))
    write_json(output / "completion.json", {"complete": True, "runs": verified,
               "http_requests": access, "provider_commit": PROVIDER_COMMIT,
               "service_sha256": SERVICE_SHA256, "benchmark_commit": BENCHMARK_COMMIT,
               "official_leaderboard_accepted": False,
               "status": "locally reproduced official harness; maintainer acceptance is separate"})


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("check-bundle", "prepare", "run", "verify", "compare"))
    parser.add_argument("--upstream", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--service-log", type=Path)
    parser.add_argument("--baseline", type=Path)
    args = parser.parse_args()
    if args.mode == "check-bundle":
        print(json.dumps(verify_bundle(), sort_keys=True))
        return
    if args.mode == "compare":
        if args.baseline is None or args.output is None:
            parser.error("compare requires --baseline and --output")
        compare_scores(args.baseline, args.output)
        return
    if args.upstream is None or args.output is None:
        parser.error("--upstream and --output are required")
    upstream, output = args.upstream.resolve(), args.output.resolve()
    if args.mode == "prepare":
        prepare(upstream, output)
    elif args.mode == "run":
        if not run(upstream, output):
            raise SystemExit("one or more official suites did not complete; partial evidence retained")
    else:
        if args.service_log is None:
            parser.error("verify requires --service-log")
        verify_output(upstream, output, args.service_log.resolve())


if __name__ == "__main__":
    main()
