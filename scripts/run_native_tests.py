"""Auto-discover and run all Python unittest suites under ``native/tests/``.

C++ build-harness scripts already executed in the dedicated native build step
(``test_collector.py``, ``test_collector_format.py``, and ``test_collector_batch.py``)
are excluded by default so CI workflows never duplicate or drift from the tree.
"""
from __future__ import annotations

import argparse
from pathlib import Path
import sys
import unittest

REPO_ROOT = Path(__file__).resolve().parents[1]
NATIVE_TESTS_DIR = REPO_ROOT / 'native' / 'tests'
DEFAULT_EXCLUDED_FILES: frozenset[str] = frozenset({
    'test_collector.py',
    'test_collector_format.py',
    'test_collector_batch.py',
})
MIN_EXPECTED_MODULES = 20


def discover_native_test_modules(
    *,
    tests_dir: Path = NATIVE_TESTS_DIR,
    include_batch: bool = False,
) -> list[str]:
    """Return sorted dotted module names for ``native/tests/test_*.py``."""
    excluded = set(DEFAULT_EXCLUDED_FILES)
    if include_batch:
        excluded.discard('test_collector_batch.py')
    modules = [
        f'native.tests.{path.stem}'
        for path in sorted(tests_dir.glob('test_*.py'))
        if path.name not in excluded
    ]
    if len(modules) < MIN_EXPECTED_MODULES:
        raise RuntimeError(
            f'Expected at least {MIN_EXPECTED_MODULES} native test modules in {tests_dir}, '
            f'found {len(modules)}: {modules}'
        )
    return modules


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description='Run all auto-discovered native/tests suites.')
    verbosity = parser.add_mutually_exclusive_group()
    verbosity.add_argument('-q', '--quiet', action='store_true', help='Minimal test runner output')
    verbosity.add_argument('-v', '--verbose', action='store_true', help='Verbose test runner output')
    parser.add_argument(
        '--include-batch',
        action='store_true',
        help='Include native/tests/test_collector_batch.py in the run',
    )
    args = parser.parse_args(argv)

    root_str = str(REPO_ROOT)
    src_str = str(REPO_ROOT / 'src')
    for path_entry in (src_str, root_str):
        if path_entry not in sys.path:
            sys.path.insert(0, path_entry)

    modules = discover_native_test_modules(include_batch=args.include_batch)
    print(f'Discovered {len(modules)} native test module(s).')
    loader = unittest.TestLoader()
    suite = unittest.TestSuite(loader.loadTestsFromName(name) for name in modules)
    runner_verbosity = 0 if args.quiet else (2 if args.verbose else 1)
    result = unittest.TextTestRunner(verbosity=runner_verbosity).run(suite)
    return 0 if result.wasSuccessful() else 1


if __name__ == '__main__':
    raise SystemExit(main())
