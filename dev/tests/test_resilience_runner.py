import io
import json
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from dev.tests import run_resilience


class ResilienceRunnerTest(unittest.TestCase):
    def test_skipped_scenarios_fail_acceptance_and_keep_their_ids(self):
        class Cases(unittest.TestCase):
            def test_cases(self):
                for case in ("first", "second"):
                    with self.subTest(case=case):
                        self.skipTest("fixture unavailable")

        with TemporaryDirectory(dir=run_resilience.HERE) as directory:
            target = Path(directory) / "report.json"
            suite = unittest.defaultTestLoader.loadTestsFromTestCase(Cases)
            with (patch.object(unittest.defaultTestLoader, "discover", return_value=suite),
                  redirect_stdout(io.StringIO())):
                status = run_resilience.main(["--output", str(target)])
            report = json.loads(target.read_text(encoding="utf-8"))

        self.assertEqual(status, 1)
        self.assertEqual(report["cases"], 2)
        self.assertEqual(report["outcomes"], {"skipped": 2})
