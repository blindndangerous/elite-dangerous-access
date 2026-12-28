"""Offline contract tests for portable Windows release scripts and build reproducibility."""
from __future__ import annotations

from pathlib import Path
import re
import tomllib
import unittest


REPO_ROOT = Path(__file__).resolve().parents[1]


class PortableReleasePipelineTests(unittest.TestCase):
    def test_launcher_batch_prefers_portable_pythonw_before_venv(self):
        bat = (REPO_ROOT / 'EliteDangerousAccess.bat').read_text(encoding='utf-8')
        portable_idx = bat.find(r'%ROOT%python\pythonw.exe')
        venv_idx = bat.find(r'%ROOT%.venv\Scripts\access-gui.exe')
        self.assertGreaterEqual(portable_idx, 0)
        self.assertGreater(venv_idx, portable_idx)
        self.assertIn('set "PYTHONPATH="', bat)
        self.assertIn('PYTHONNOUSERSITE=1', bat)
        self.assertIn('PYTHONUTF8=1', bat)

    def test_cpp_build_scripts_support_static_crt_and_cl_in_path(self):
        native_ps1 = (REPO_ROOT / 'native' / 'build.ps1').read_text(encoding='utf-8')
        runner_ps1 = (REPO_ROOT / 'runner' / 'build.ps1').read_text(encoding='utf-8')
        for name, script in (('native/build.ps1', native_ps1), ('runner/build.ps1', runner_ps1)):
            with self.subTest(script=name):
                self.assertIn('/MT', script)
                self.assertIn('/guard:cf', script)
                self.assertIn('Get-Command cl.exe', script)
                self.assertIn('VSCMD_ARG_TGT_ARCH', script)
                self.assertIn('GetUnresolvedProviderPathFromPSPath', script)
                self.assertIn('BuildDirectory', script)

    def test_portable_builder_enforces_locked_deps_and_excludes_source_archives(self):
        ps1 = (REPO_ROOT / 'scripts' / 'build_portable.ps1').read_text(encoding='utf-8')
        self.assertIn('--managed-python', ps1)
        self.assertIn('--no-project', ps1)
        self.assertIn('.python-version', ps1)
        self.assertIn('uv export --frozen --no-dev --no-emit-project', ps1)
        self.assertNotIn('--no-hashes', ps1)
        self.assertIn("'--require-hashes'", ps1)
        self.assertIn('GetUnresolvedProviderPathFromPSPath', ps1)
        self.assertIn('^[0-9]+\\.[0-9]+\\.[0-9]+', ps1)
        self.assertIn('elite_access_portable.pth', ps1)
        for pkg in ('collector', 'core', 'hubs'):
            self.assertIn(f"'{pkg}'", ps1)
        self.assertIn('import native.collector', ps1)
        self.assertIn('import native.hubs.data_flow', ps1)
        self.assertIn('import native.hubs.universe', ps1)
        self.assertIn('import native.hubs.build_support', ps1)
        self.assertIn('from native.core.build_profiles import load_build_profile', ps1)
        self.assertIn('"core" / "profiles"', ps1)
        self.assertIn('.glob("*.json")', ps1)
        self.assertIn('prism.dll', ps1)
        self.assertNotIn('nvdaControllerClient.dll', ps1)
        self.assertIn('THIRD-PARTY-NOTICES.md', ps1)
        self.assertIn('THIRD-PARTY-NOTICES-kr.md', ps1)
        for excluded_tk in ('tcl86t.dll', 'tk86t.dll', '_tkinter.pyd'):
            self.assertIn(f"'{excluded_tk}'", ps1)
        for forbidden_legacy in (
            'src/elite_access/ui_events.py',
            'src/elite_access/nvda.py',
            'src/elite_access/speech_output.py',
            'vendor/nvda-controller',
            'native/research-contracts',
            'native/re',
            'native/tests',
            '"config"',
        ):
            self.assertIn(forbidden_legacy, ps1)
        self.assertNotIn("vendor\\nvda-controller", ps1)
        self.assertNotIn("Join-Path $repoRoot 'config'", ps1)
        self.assertIn('SHA256SUMS.txt', ps1)
        self.assertIn('RELEASE-MANIFEST.json', ps1)
        self.assertIn('content_sha256', ps1)
        self.assertIn('managed_entries', ps1)
        self.assertIn('compute_content_sha256', ps1)
        self.assertIn('SMOKE_OK', ps1)

    def test_release_workflow_gates_on_bilingual_offline_ci_and_creates_draft(self):
        yml = (REPO_ROOT / '.github' / 'workflows' / 'release.yml').read_text(encoding='utf-8')
        self.assertIn('ELITE_ACCESS_LANG: ko', yml)
        self.assertIn('ELITE_ACCESS_LANG: en', yml)
        self.assertIn('native/tests/test_collector_batch.py', yml)
        self.assertIn('./scripts/build_portable.ps1 -Version $env:RELEASE_VERSION', yml)
        self.assertIn('REF_TYPE: ${{ github.ref_type }}', yml)
        self.assertIn('REF_NAME: ${{ github.ref_name }}', yml)
        self.assertIn('INPUT_VERSION: ${{ inputs.version }}', yml)
        self.assertIn('^[0-9]+\\.[0-9]+\\.[0-9]+', yml)
        self.assertIn('gh release upload $tag $zip $sha $manifest --clobber', yml)
        self.assertIn('$ghArgs', yml)
        self.assertIn("$zip, $sha, $manifest, '--draft'", yml)
        self.assertNotIn('$args =', yml)
        self.assertNotIn("'${{ inputs.version }}'", yml)
        self.assertNotIn("'${{ github.ref_name }}'", yml)
        self.assertIn('--draft', yml)
        self.assertIn('SHA256SUMS.txt', yml)
        self.assertIn('RELEASE-MANIFEST.json', yml)

    def test_third_party_notices_cover_all_locked_dependencies_and_runtimes(self):
        lock = tomllib.loads((REPO_ROOT / 'uv.lock').read_text(encoding='utf-8'))
        locked_third_party = {
            pkg['name'].lower()
            for pkg in lock.get('package', [])
            if pkg.get('source') != {'editable': '.'}
            and pkg.get('name', '').lower() != 'elite-dangerous-access'
        }
        self.assertTrue(
            {'prismatoid', 'wxpython', 'synthizer', 'numpy', 'cffi', 'pycparser'}.issubset(locked_third_party),
            f'Unexpected locked package set: {sorted(locked_third_party)}',
        )
        required_tokens = (
            'GPL-3.0-or-later',
            'MPL-2.0',
            'https://github.com/ethindp/prism',
            'WxWindows-exception-3.1',
            'libcairo-2.dll',
            'WebView2Loader.dll',
            'OpenBLAS',
            'LAPACK',
            'PSF-2.0',
            'OpenSSL',
            'libffi',
            'SQLite',
            'ElevenLabs',
            'Prism',
            'https://github.com/sheldon-im/elite-dangerous-access',
        )
        user_path_re = re.compile(r'[A-Za-z]:\\Users\\(?!<user>|<name>|example|test)', re.IGNORECASE)
        for notice_name in ('THIRD-PARTY-NOTICES.md', 'THIRD-PARTY-NOTICES-kr.md'):
            with self.subTest(notice=notice_name):
                text = (REPO_ROOT / notice_name).read_text(encoding='utf-8')
                lower_text = text.lower()
                for pkg_name in sorted(locked_third_party):
                    self.assertIn(pkg_name, lower_text, f'{notice_name} missing package {pkg_name}')
                for token in required_tokens:
                    self.assertIn(token, text, f'{notice_name} missing required disclosure {token}')
                self.assertIsNone(user_path_re.search(text), f'{notice_name} contains a hardcoded user path')

    def test_legacy_nvda_vendor_directory_removed(self):
        self.assertFalse((REPO_ROOT / 'vendor' / 'nvda-controller').exists())

    def test_pr_hygiene_tracks_third_party_notices_pair(self):
        hygiene = (REPO_ROOT / 'scripts' / 'check_pr_hygiene.py').read_text(encoding='utf-8')
        self.assertIn("('THIRD-PARTY-NOTICES.md', 'THIRD-PARTY-NOTICES-kr.md')", hygiene)

    def test_python_version_pinned_to_exact_patch(self):
        pinned = (REPO_ROOT / '.python-version').read_text(encoding='utf-8').strip()
        self.assertRegex(pinned, r'^3\.11\.\d+$')


if __name__ == '__main__':
    unittest.main()
