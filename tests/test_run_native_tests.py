"""Offline unit tests for scripts/run_native_tests.py auto-discovery."""
from __future__ import annotations

from pathlib import Path
import sys
import tempfile
import unittest

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / 'scripts'
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import run_native_tests  # noqa: E402


class RunNativeTestsDiscoveryTests(unittest.TestCase):
    def test_discovers_expected_runtime_and_internal_suites(self) -> None:
        modules = run_native_tests.discover_native_test_modules()
        self.assertGreaterEqual(len(modules), 21)
        for excluded in (
            'native.tests.test_collector',
            'native.tests.test_collector_format',
            'native.tests.test_collector_batch',
            'native.tests.fixtures_scaleform',
            'native.tests.test_fixtures_scaleform',
        ):
            self.assertNotIn(excluded, modules)
        self.assertIn('native.tests.test_architecture_invariants', modules)
        self.assertIn('native.tests.test_ship_state_hub', modules)

        re_recipes = REPO_ROOT / 'native' / 'tests' / 'test_re_native_recipes.py'
        if re_recipes.is_file():
            self.assertIn('native.tests.test_re_native_recipes', modules)

        with_batch = run_native_tests.discover_native_test_modules(include_batch=True)
        self.assertIn('native.tests.test_collector_batch', with_batch)

    def test_fails_closed_when_too_few_modules_discovered(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(RuntimeError):
                run_native_tests.discover_native_test_modules(tests_dir=Path(tmp))


if __name__ == '__main__':
    unittest.main()
