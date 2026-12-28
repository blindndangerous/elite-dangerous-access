"""Internal-only offline auditor scanning harvested Scaleform *.abc.json contracts.

Checks 5 recurring UI accessibility risk classes against `native/hubs/scaleform/` handlers:
1. locked_steppers: locked/non-focused stepper or slider confirmation scopes
2. visibility_tooltips: visibility-toggled tooltips (tabToolTip, filterTooltip, etc.)
3. deep_bg_renderers: item renderers placing decorative *BG/*Image layers in slots
4. datastore_controls: DataStore-bound buttons/renderers (getDSValue / _data)
5. async_wait_states: loading/wait flags or spinner indicators
"""
from __future__ import annotations

import argparse
import ast
import json
from pathlib import Path
import sys
from typing import Any


_DECORATIVE_SLOT_TOKENS = ('BG', 'Background', 'background', 'Image', 'Blueprint', 'Watermark', 'IconBG')
_TOOLTIP_SLOT_TOKENS = ('tabToolTip', 'filterTooltip', 'buttonToolTip', 'groupMenuItemTooltip', 'ToolTip', 'Tooltip')
_WAIT_TOKENS = ('_inWaitState', '_shipLocationWaitState', 'intermediateIndicator', 'loading', 'spinner')
_STEPPER_CLASS_TOKENS = ('Stepper', 'Slider', 'ConfirmationDataDisplay', 'ConfirmationStepperButton')
_STEPPER_METHOD_TOKENS = ('handleStepperInput', 'lockFocus', 'externalIncreaseValue', 'externalDecreaseValue')
_RENDERER_HINTS = ('ItemRenderer', 'MenuItem', 'ShipButton', 'PurchaseItem', 'CategoryTab')


def _docstring_node_ids(tree: ast.AST) -> set[int]:
    ids: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and node.body:
            first = node.body[0]
            if (
                isinstance(first, ast.Expr)
                and isinstance(first.value, ast.Constant)
                and isinstance(first.value.value, str)
            ):
                ids.add(id(first.value))
    return ids


def _collect_handler_tokens(scaleform_dir: Path) -> frozenset[str]:
    """Collect exact identifier and non-docstring string-literal tokens from handlers."""
    tokens: set[str] = set()
    if not scaleform_dir.exists():
        return frozenset()
    for py_path in sorted(scaleform_dir.rglob('*.py')):
        if py_path.name.startswith('test_'):
            continue
        try:
            source = py_path.read_text(encoding='utf-8')
            tree = ast.parse(source, filename=str(py_path))
        except (OSError, SyntaxError):
            continue
        doc_ids = _docstring_node_ids(tree)
        for node in ast.walk(tree):
            if isinstance(node, ast.Name):
                tokens.add(node.id)
            elif isinstance(node, ast.Attribute):
                tokens.add(node.attr)
            elif isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
                tokens.add(node.name)
            elif isinstance(node, ast.arg):
                tokens.add(node.arg)
            elif isinstance(node, ast.alias):
                tokens.add(node.name)
                if node.asname:
                    tokens.add(node.asname)
            elif isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in doc_ids:
                val = node.value.strip()
                if val:
                    tokens.add(val)
                    if '::' in val:
                        tokens.add(val.rsplit('::', 1)[-1])
                    if '.' in val:
                        tokens.add(val.rsplit('.', 1)[-1])
    return frozenset(tokens)


def _trait_names(cls_obj: dict[str, Any]) -> list[str]:
    names: list[str] = []
    for key in ('instance_traits', 'static_traits'):
        for tr in cls_obj.get(key) or ():
            nm = tr.get('name')
            if isinstance(nm, str) and nm:
                names.append(nm)
    return names


def _summary_names(cls_obj: dict[str, Any]) -> list[str]:
    summary = cls_obj.get('summary') or {}
    out: list[str] = []
    for key in ('fields', 'getters', 'setters', 'methods'):
        for val in summary.get(key) or ():
            if isinstance(val, str) and val:
                out.append(val)
    return out


def audit_abc_dir(abc_dir: Path, scaleform_dir: Path) -> dict[str, Any]:
    """Audit all *.abc.json files in abc_dir against handler references in scaleform_dir."""
    tokens = _collect_handler_tokens(scaleform_dir)
    files = sorted(abc_dir.glob('*.abc.json'))
    categories: dict[str, list[dict[str, Any]]] = {
        'locked_steppers': [],
        'visibility_tooltips': [],
        'deep_bg_renderers': [],
        'datastore_controls': [],
        'async_wait_states': [],
    }
    managers = {
        'FocusManager': 0,
        'InvalidationManager': 0,
        'PopUpManager': 0,
        'DataStore': 0,
    }
    total_apps = 0

    for jf in files:
        total_apps += 1
        data = json.loads(jf.read_text(encoding='utf-8'))
        app_name = jf.name.split('_', 1)[-1].removesuffix('.abc.json')
        strings = set(data.get('strings') or ())
        has_ds_str = ('getDSValue' in strings) or any('DataStore' in s for s in strings if isinstance(s, str))
        if has_ds_str:
            managers['DataStore'] += 1

        seen_mgrs: set[str] = set()
        for cls_obj in data.get('classes') or ():
            qname = cls_obj.get('qualified_name') or ''
            short_cls = qname.rsplit('::', 1)[-1]
            if not short_cls:
                continue
            for mgr in ('FocusManager', 'InvalidationManager', 'PopUpManager'):
                if short_cls == mgr and mgr not in seen_mgrs:
                    seen_mgrs.add(mgr)
                    managers[mgr] += 1

            traits = _trait_names(cls_obj)
            summary = _summary_names(cls_obj)
            all_members = set(traits) | set(summary)
            covered = short_cls in tokens

            interfaces = cls_obj.get('interfaces') or ()
            is_renderer = (
                any(h in qname for h in _RENDERER_HINTS)
                or any(isinstance(i, str) and 'IItemRenderer' in i for i in interfaces)
            )

            # 1. Locked / non-focused stepper or slider confirmation scopes
            if (
                any(tok in short_cls for tok in _STEPPER_CLASS_TOKENS)
                or any(m in _STEPPER_METHOD_TOKENS for m in summary)
                or 'additionalItemAsComp' in all_members
            ):
                categories['locked_steppers'].append({
                    'app': app_name, 'class': qname, 'short': short_cls, 'covered': covered,
                })

            # 2. Visibility-toggled tooltips
            tt_hits = sorted(m for m in all_members if any(tok in m for tok in _TOOLTIP_SLOT_TOKENS))
            if tt_hits:
                categories['visibility_tooltips'].append({
                    'app': app_name, 'class': qname, 'short': short_cls,
                    'slots': tt_hits[:6], 'covered': covered or any(s in tokens for s in tt_hits),
                })

            # 3. Deep *BG / *Image item renderers
            if is_renderer:
                dec_hits = sorted(m for m in all_members if any(tok in m for tok in _DECORATIVE_SLOT_TOKENS))
                if len(dec_hits) >= 2:
                    categories['deep_bg_renderers'].append({
                        'app': app_name, 'class': qname, 'short': short_cls,
                        'decorative_count': len(dec_hits), 'covered': covered,
                    })

            # 4. DataStore-bound buttons/renderers
            if (is_renderer or 'Button' in short_cls) and ('_data' in all_members or 'data' in all_members) and has_ds_str:
                categories['datastore_controls'].append({
                    'app': app_name, 'class': qname, 'short': short_cls, 'covered': covered,
                })

            # 5. Async wait / loading states
            wait_hits = sorted(m for m in all_members if any(tok in m for tok in _WAIT_TOKENS))
            if wait_hits:
                categories['async_wait_states'].append({
                    'app': app_name, 'class': qname, 'short': short_cls,
                    'slots': wait_hits[:6], 'covered': covered or any(s in tokens for s in wait_hits),
                })

    summary_counts = {
        cat: {
            'total': len(rows),
            'covered': sum(1 for r in rows if r['covered']),
            'uncovered': sum(1 for r in rows if not r['covered']),
        }
        for cat, rows in categories.items()
    }
    return {
        'total_apps': total_apps,
        'managers': managers,
        'summary': summary_counts,
        'categories': categories,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description='Audit harvested Scaleform ABC JSON contracts against native/hubs/scaleform/.')
    parser.add_argument('--abc-dir', type=Path, required=True, help='Directory containing *.abc.json files.')
    parser.add_argument(
        '--scaleform-dir',
        type=Path,
        default=Path(__file__).resolve().parents[1] / 'native' / 'hubs' / 'scaleform',
        help='Path to native/hubs/scaleform/ source directory.',
    )
    parser.add_argument('--json', action='store_true', help='Emit full JSON report.')
    parser.add_argument('--baseline', type=Path, default=None, help='Optional baseline JSON summary to compare against.')
    parser.add_argument('--fail-on-regression', action='store_true', help='Exit non-zero if uncovered counts regress.')
    args = parser.parse_args(argv)

    if not args.abc_dir.is_dir():
        print(f'ERROR: ABC directory not found: {args.abc_dir}', file=sys.stderr)
        return 2
    if not args.scaleform_dir.is_dir():
        print(f'ERROR: Scaleform directory not found: {args.scaleform_dir}', file=sys.stderr)
        return 2
    if args.baseline is not None and not args.baseline.is_file():
        print(f'ERROR: Baseline file not found: {args.baseline}', file=sys.stderr)
        return 2

    report = audit_abc_dir(args.abc_dir, args.scaleform_dir)
    if args.json:
        print(json.dumps(report, indent=2, sort_keys=True))
    else:
        print(f"Apps audited: {report['total_apps']}")
        print(f"Managers: {report['managers']}")
        for cat, counts in report['summary'].items():
            print(f"  {cat}: total={counts['total']} covered={counts['covered']} uncovered={counts['uncovered']}")

    if args.fail_on_regression:
        if args.baseline is not None:
            base = json.loads(args.baseline.read_text(encoding='utf-8'))
            base_sum = base.get('summary') or {}
            regressed = [
                cat for cat, counts in report['summary'].items()
                if counts['uncovered'] > int((base_sum.get(cat) or {}).get('uncovered', 0))
            ]
            if regressed:
                print(f'REGRESSION: uncovered count increased in {regressed}', file=sys.stderr)
                return 1
        elif any(c['uncovered'] > 0 for c in report['summary'].values()):
            print('REGRESSION: uncovered risk classes detected without baseline', file=sys.stderr)
            return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
