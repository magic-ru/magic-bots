"""Прогон игровых регрессий с подсчётом каждого параметризованного случая."""

import argparse
import json
import sys
import unittest
from collections import Counter
from pathlib import Path


HERE = Path(__file__).resolve().parent


class ScenarioResult(unittest.TextTestResult):
    def __init__(self, stream, descriptions, verbosity):
        super().__init__(stream, descriptions, verbosity)
        self.outcomes = {}
        self.parameterized = set()

    def addSuccess(self, test):
        if test.id() not in self.parameterized:
            self.outcomes[test.id()] = "passed"
        super().addSuccess(test)

    def addSubTest(self, test, subtest, err):
        self.parameterized.add(test.id())
        self.outcomes[subtest.id()] = "passed" if err is None else "failed"
        super().addSubTest(test, subtest, err)

    def addFailure(self, test, err):
        self.outcomes[test.id()] = "failed"
        super().addFailure(test, err)

    def addError(self, test, err):
        self.outcomes[test.id()] = "error"
        super().addError(test, err)

    def addSkip(self, test, reason):
        parent = getattr(test, "test_case", None)
        if parent is not None:
            self.parameterized.add(parent.id())
        self.outcomes[test.id()] = "skipped"
        super().addSkip(test, reason)

    def addExpectedFailure(self, test, err):
        self.outcomes[test.id()] = "expected_failure"
        super().addExpectedFailure(test, err)

    def addUnexpectedSuccess(self, test):
        self.outcomes[test.id()] = "unexpected_success"
        super().addUnexpectedSuccess(test)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=HERE / "results/resilience-scenarios.json")
    args = parser.parse_args(argv)
    suite = unittest.defaultTestLoader.discover(str(HERE), pattern="test_failure_*.py")
    result = unittest.TextTestRunner(
        stream=sys.stdout, verbosity=1, resultclass=ScenarioResult,
    ).run(suite)
    groups = {}
    for case, outcome in sorted(result.outcomes.items()):
        group = case.partition(".")[0].removeprefix("test_failure_")
        groups.setdefault(group, Counter())[outcome] += 1
    counts = Counter(result.outcomes.values())
    report = {"test_methods": result.testsRun,
              "cases": len(result.outcomes),
              "outcomes": dict(counts),
              "by_area": groups,
              "scenarios": [{"id": case, "result": outcome}
                            for case, outcome in sorted(result.outcomes.items())]}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Сценариев {report['cases']}, пройдено {counts['passed']}.")
    return int(not result.wasSuccessful() or not report["cases"] or counts["passed"] != report["cases"])


if __name__ == "__main__":
    raise SystemExit(main())
