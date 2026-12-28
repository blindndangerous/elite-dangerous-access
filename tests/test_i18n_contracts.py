"""Global AST contract tests for bilingual KO/EN ``i18n.t()`` and ``i18n.pick()`` calls."""
from __future__ import annotations

import ast
from pathlib import Path
import re
import string
import unittest

REPO_ROOT = Path(__file__).resolve().parents[1]
HANGUL_RE = re.compile(r'[\uac00-\ud7a3]')
MIN_EXPECTED_LITERAL_CALLS = 1200
_FORMATTER = string.Formatter()
_I18N_RESERVED_KWARGS: frozenset[str] = frozenset({'lang'})


def _parse_placeholders(template: str) -> tuple[set[str], int, set[int]]:
    named: set[str] = set()
    auto_positional = 0
    explicit_positional: set[int] = set()
    for _, field_name, _, _ in _FORMATTER.parse(template):
        if field_name is None:
            continue
        base = re.split(r'[.\[]', field_name, maxsplit=1)[0]
        if base == '':
            auto_positional += 1
        elif base.isdigit():
            explicit_positional.add(int(base))
        else:
            named.add(base)
    return (named, auto_positional, explicit_positional)


def _collect_i18n_bindings(tree: ast.AST) -> tuple[set[str], set[str], set[str]]:
    t_names: set[str] = set()
    pick_names: set[str] = set()
    module_names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            module = node.module or ''
            if 'i18n' in module:
                for alias in node.names:
                    local = alias.asname or alias.name
                    if alias.name in ('t', '_t'):
                        t_names.add(local)
                    elif alias.name in ('pick', '_pick'):
                        pick_names.add(local)
            for alias in node.names:
                if 'i18n' in alias.name:
                    module_names.add(alias.asname or alias.name)
        elif isinstance(node, ast.Import):
            for alias in node.names:
                if 'i18n' in alias.name:
                    module_names.add(alias.asname or alias.name.split('.')[-1])
    return (t_names, pick_names, module_names)


def _audit_tree_i18n_calls(tree: ast.AST, rel: str) -> tuple[int, list[str], list[str], list[str], list[str], list[str]]:
    total_calls = 0
    parse_errors: list[str] = []
    empty_mismatches: list[str] = []
    hangul_in_english: list[str] = []
    missing_kwargs: list[str] = []
    unused_kwargs: list[str] = []

    t_names, pick_names, module_names = _collect_i18n_bindings(tree)
    if not (t_names or pick_names or module_names):
        return (total_calls, parse_errors, empty_mismatches, hangul_in_english, missing_kwargs, unused_kwargs)

    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or len(node.args) < 2:
            continue
        fn = node.func
        call_name: str | None = None
        if isinstance(fn, ast.Name):
            if fn.id in t_names:
                call_name = 't'
            elif fn.id in pick_names:
                call_name = 'pick'
        elif isinstance(fn, ast.Attribute) and fn.attr in ('t', '_t', 'pick', '_pick'):
            owner = (
                fn.value.id
                if isinstance(fn.value, ast.Name)
                else (fn.value.attr if isinstance(fn.value, ast.Attribute) else None)
            )
            if owner in module_names:
                call_name = 't' if fn.attr in ('t', '_t') else 'pick'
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
                ko_named, ko_auto, ko_explicit = _parse_placeholders(ko)
                en_named, en_auto, en_explicit = _parse_placeholders(en)
            except ValueError as exc:
                parse_errors.append(f'{loc}: {exc}')
                continue
            if (ko_auto and ko_explicit) or (en_auto and en_explicit):
                parse_errors.append(f'{loc}: mixed automatic and manual field numbering')
                continue
            has_star_args = any(isinstance(arg, ast.Starred) for arg in node.args[2:])
            if not has_star_args:
                pos_count = len(node.args) - 2
                needed_pos = max(
                    ko_auto,
                    en_auto,
                    (max(ko_explicit) + 1 if ko_explicit else 0),
                    (max(en_explicit) + 1 if en_explicit else 0),
                )
                if pos_count < needed_pos:
                    missing_kwargs.append(
                        f'{loc}: missing_positional={needed_pos - pos_count} provided={pos_count}',
                    )
            has_star_kwargs = any(kw.arg is None for kw in node.keywords)
            if not has_star_kwargs:
                # Exclude keyword-only i18n.t() parameters (currently ``lang``) from format-kwarg checks.
                format_kwargs = {
                    kw.arg for kw in node.keywords
                    if kw.arg is not None and kw.arg not in _I18N_RESERVED_KWARGS
                }
                needed = ko_named | en_named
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

    def test_relative_i18n_import_and_reserved_lang_placeholder_are_audited(self) -> None:
        bad_src = "from . import i18n\ni18n.t('언어 {lang}', 'Lang {lang}', lang='English')\n"
        count, parse_err, empty_err, hangul_err, missing_err, unused_err = _audit_tree_i18n_calls(
            ast.parse(bad_src), 'synthetic_rel_bad.py',
        )
        self.assertEqual((count, parse_err, empty_err, hangul_err, unused_err), (1, [], [], [], []))
        self.assertEqual(len(missing_err), 1)
        self.assertIn("missing=['lang']", missing_err[0])

        ok_src = "from .. import i18n\ni18n.t('언어 {language}', 'Lang {language}', language='English')\n"
        result = _audit_tree_i18n_calls(ast.parse(ok_src), 'synthetic_rel_ok.py')
        self.assertEqual(result, (1, [], [], [], [], []))

    def test_scaleform_aliased_helpers_and_positional_placeholders_are_audited(self) -> None:
        ok_src = (
            "from ._i18n import _t, _pick\n"
            "_t('{0} {1}', '{1} {0}', 'a', 'b')\n"
            "_pick('가', 'a')\n"
        )
        self.assertEqual(
            _audit_tree_i18n_calls(ast.parse(ok_src), 'synthetic_sf_ok.py'),
            (2, [], [], [], [], []),
        )

        bad_src = "from ._i18n import _t\n_t('{} {}', '{} {}', 'only_one')\n"
        count, parse_err, empty_err, hangul_err, missing_err, unused_err = _audit_tree_i18n_calls(
            ast.parse(bad_src), 'synthetic_sf_bad.py',
        )
        self.assertEqual((count, parse_err, empty_err, hangul_err, unused_err), (1, [], [], [], []))
        self.assertEqual(len(missing_err), 1)
        self.assertIn('missing_positional=1 provided=1', missing_err[0])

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
                rel_path = py_file.relative_to(REPO_ROOT)
                if any(part in ('__pycache__', 'tests', 'tools') for part in rel_path.parts):
                    continue
                rel = rel_path.as_posix()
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
