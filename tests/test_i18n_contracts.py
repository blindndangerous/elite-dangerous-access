"""Global AST contract tests for bilingual KO/EN ``i18n.t()`` and ``i18n.pick()`` calls."""
from __future__ import annotations

import ast
from pathlib import Path
import re
import string
import unittest

REPO_ROOT = Path(__file__).resolve().parents[1]
HANGUL_RE = re.compile(r'[\uac00-\ud7a3]')
MIN_EXPECTED_LITERAL_CALLS = 800
_FORMATTER = string.Formatter()
_I18N_RESERVED_KWARGS: frozenset[str] = frozenset({'lang'})


def _extract_placeholders(template: str) -> set[str]:
    fields: set[str] = set()
    for _, field_name, _, _ in _FORMATTER.parse(template):
        if field_name is None:
            continue
        base = re.split(r'[.\[]', field_name, maxsplit=1)[0]
        if base:
            fields.add(base)
    return fields


def _imports_i18n(tree: ast.AST) -> bool:
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module and 'i18n' in node.module:
            return True
        if isinstance(node, ast.Import) and any('i18n' in alias.name for alias in node.names):
            return True
    return False


def _audit_tree_i18n_calls(tree: ast.AST, rel: str) -> tuple[int, list[str], list[str], list[str], list[str], list[str]]:
    total_calls = 0
    parse_errors: list[str] = []
    empty_mismatches: list[str] = []
    hangul_in_english: list[str] = []
    missing_kwargs: list[str] = []
    unused_kwargs: list[str] = []

    if not _imports_i18n(tree):
        return (total_calls, parse_errors, empty_mismatches, hangul_in_english, missing_kwargs, unused_kwargs)

    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or len(node.args) < 2:
            continue
        fn = node.func
        call_name: str | None = None
        if isinstance(fn, ast.Name) and fn.id in ('t', 'pick'):
            call_name = fn.id
        elif (
            isinstance(fn, ast.Attribute)
            and fn.attr in ('t', 'pick')
            and isinstance(fn.value, ast.Name)
            and 'i18n' in fn.value.id
        ):
            call_name = fn.attr
        if call_name is None:
            continue
        a0, a1 = node.args[0], node.args[1]
        if not (
            isinstance(a0, ast.Constant)
            and isinstance(a0.value, str)
            and isinstance(a1, ast.Constant)
            and isinstance(a1.value, str)
        ):
            continue
        total_calls += 1
        ko, en = a0.value, a1.value
        loc = f'{rel}:{node.lineno}'

        if bool(ko.strip()) != bool(en.strip()):
            empty_mismatches.append(f'{loc}: ko={ko!r} en={en!r}')
        if HANGUL_RE.search(en):
            hangul_in_english.append(f'{loc}: en={en!r}')

        if call_name == 't':
            try:
                ko_fields = _extract_placeholders(ko)
                en_fields = _extract_placeholders(en)
            except ValueError as exc:
                parse_errors.append(f'{loc}: {exc}')
                continue
            has_star_kwargs = any(kw.arg is None for kw in node.keywords)
            if not has_star_kwargs:
                # Exclude keyword-only i18n.t() parameters (currently ``lang``) from format-kwarg checks.
                format_kwargs = {
                    kw.arg for kw in node.keywords
                    if kw.arg is not None and kw.arg not in _I18N_RESERVED_KWARGS
                }
                needed = ko_fields | en_fields
                missing = sorted(needed - format_kwargs)
                unused = sorted(format_kwargs - needed)
                if missing:
                    missing_kwargs.append(f'{loc}: missing={missing} provided={sorted(format_kwargs)}')
                if unused:
                    unused_kwargs.append(f'{loc}: unused={unused} needed={sorted(needed)}')

    return (total_calls, parse_errors, empty_mismatches, hangul_in_english, missing_kwargs, unused_kwargs)


class I18nAstContractTests(unittest.TestCase):
    def test_lang_kwarg_is_excluded_while_real_unused_kwarg_is_flagged(self) -> None:
        ok_src = "from elite_access.i18n import t\nt('안녕 {n}', 'Hello {n}', n=1, lang='en')\n"
        count, parse_err, empty_err, hangul_err, missing_err, unused_err = _audit_tree_i18n_calls(
            ast.parse(ok_src), 'synthetic_ok.py',
        )
        self.assertEqual((count, parse_err, empty_err, hangul_err, missing_err, unused_err), (1, [], [], [], [], []))

        bad_src = "from elite_access.i18n import t\nt('안녕 {n}', 'Hello {n}', n=1, lang='en', typo=2)\n"
        _, _, _, _, _, unused_bad = _audit_tree_i18n_calls(ast.parse(bad_src), 'synthetic_bad.py')
        self.assertEqual(len(unused_bad), 1)
        self.assertIn("unused=['typo']", unused_bad[0])

    def test_all_literal_i18n_calls_are_valid_and_bilingual(self) -> None:
        total_calls = 0
        parse_errors: list[str] = []
        empty_mismatches: list[str] = []
        hangul_in_english: list[str] = []
        missing_kwargs: list[str] = []
        unused_kwargs: list[str] = []

        for base_dir in (REPO_ROOT / 'src' / 'elite_access', REPO_ROOT / 'native'):
            if not base_dir.is_dir():
                continue
            for py_file in sorted(base_dir.rglob('*.py')):
                if any(part in ('__pycache__', 'tests', 'tools') for part in py_file.parts):
                    continue
                rel = py_file.relative_to(REPO_ROOT).as_posix()
                tree = ast.parse(py_file.read_text(encoding='utf-8'), filename=rel)
                n, p_err, e_err, h_err, m_err, u_err = _audit_tree_i18n_calls(tree, rel)
                total_calls += n
                parse_errors.extend(p_err)
                empty_mismatches.extend(e_err)
                hangul_in_english.extend(h_err)
                missing_kwargs.extend(m_err)
                unused_kwargs.extend(u_err)

        self.assertGreaterEqual(total_calls, MIN_EXPECTED_LITERAL_CALLS)
        self.assertEqual(parse_errors, [], 'Invalid format strings:\n' + '\n'.join(parse_errors))
        self.assertEqual(empty_mismatches, [], 'Asymmetric empty i18n strings:\n' + '\n'.join(empty_mismatches))
        self.assertEqual(hangul_in_english, [], 'Hangul found in English strings:\n' + '\n'.join(hangul_in_english))
        self.assertEqual(missing_kwargs, [], 'Missing kwargs in i18n.t() calls:\n' + '\n'.join(missing_kwargs))
        self.assertEqual(unused_kwargs, [], 'Unused kwargs in i18n.t() calls:\n' + '\n'.join(unused_kwargs))


if __name__ == '__main__':
    unittest.main()
