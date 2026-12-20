import json
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory


HERE = Path(__file__).resolve().parent
ENTRYPOINT = HERE.parents[1] / "main.py"


class FailureStartupTest(unittest.TestCase):
    def main(self, config_path, *flags):
        return subprocess.run(
            [sys.executable, str(ENTRYPOINT), "--config", str(config_path),
             "--host", "127.0.0.1", "--stopped", *flags],
            cwd=config_path.parent if config_path.parent.exists() else HERE,
            capture_output=True, text=True, encoding="utf-8", timeout=5,
        )

    def test_unavailable_configuration_file_exits_with_diagnostic(self):
        with TemporaryDirectory(dir=HERE) as directory:
            root = Path(directory)
            for path in (root, root / "missing" / "config.json"):
                with self.subTest(case="directory" if path == root else "missing_parent"):
                    result = self.main(path)
                    self.assertEqual(result.returncode, 1)
                    self.assertIn("настройки", result.stderr.lower())
                    self.assertNotIn("Traceback", result.stderr)

    def test_unavailable_accounts_location_exits_with_diagnostic(self):
        with TemporaryDirectory(dir=HERE) as directory:
            root = Path(directory)
            config = root / "config.json"
            config.write_text(json.dumps({"accounts": str(root / "missing" / "accounts.txt")}),
                              encoding="utf-8")
            result = self.main(config)

        self.assertEqual(result.returncode, 1)
        self.assertIn("список аккаунтов", result.stderr.lower())
        self.assertNotIn("Traceback", result.stderr)

    def test_invalid_start_flags_do_not_create_accounts_file(self):
        with TemporaryDirectory(dir=HERE) as directory:
            root = Path(directory)
            config = root / "config.json"
            account_path = root / "test-accounts.txt"
            config.write_text(json.dumps({"accounts": str(account_path)}), encoding="utf-8")
            result = self.main(config, "--minutes", "-1")

            self.assertEqual(result.returncode, 1)
            self.assertIn("настройки", result.stderr.lower())
            self.assertFalse(account_path.exists())
