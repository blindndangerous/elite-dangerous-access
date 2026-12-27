"""Offline unit tests for scripts/sync_public_issues.py and its workflow."""
from __future__ import annotations

from pathlib import Path
import sys
from typing import Any
import unittest
from unittest.mock import patch

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / 'scripts'
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import sync_public_issues as spi  # noqa: E402


class FakeGitHubClient:
    def __init__(
        self,
        *,
        public_issues: list[dict[str, Any]] | None = None,
        internal_issues: list[dict[str, Any]] | None = None,
        internal_labels: list[dict[str, Any]] | None = None,
        internal_comments: dict[int, list[dict[str, Any]]] | None = None,
    ) -> None:
        self.public_issues = list(public_issues or [])
        self.internal_issues = list(internal_issues or [])
        self.internal_labels = list(internal_labels or [])
        self.internal_comments = {
            k: list(v) for k, v in (internal_comments or {}).items()
        }
        self.writes: list[tuple[str, str, dict[str, Any] | None]] = []
        self._next_internal_num = max(
            (int(i['number']) for i in self.internal_issues),
            default=200,
        ) + 1

    def public_get(self, path_or_url: str) -> tuple[Any, str | None]:
        pub_num = int(path_or_url.rstrip('/').split('/')[-1])
        for item in self.public_issues:
            if int(item['number']) == pub_num:
                return dict(item), None
        raise spi.GitHubAPIError(404, path_or_url, 'not found')

    def public_get_paginated(self, path: str) -> list[dict[str, Any]]:
        if 'state=open' in path:
            return [dict(i) for i in self.public_issues if i.get('state') == 'open']
        return [dict(i) for i in self.public_issues]

    def internal_get_paginated(self, path: str) -> list[dict[str, Any]]:
        if '/labels?' in path:
            return [dict(lbl) for lbl in self.internal_labels]
        if '/comments?' in path:
            parts = path.split('/')
            issue_num = int(parts[parts.index('issues') + 1])
            return [dict(c) for c in self.internal_comments.get(issue_num, [])]
        if 'labels=' in path:
            wanted = path.split('labels=')[1].split('&')[0].lower()
            out = []
            for item in self.internal_issues:
                names = {lbl['name'].lower() for lbl in item.get('labels') or []}
                if wanted in names:
                    out.append(dict(item))
            return out
        if 'state=open' in path:
            return [dict(i) for i in self.internal_issues if i.get('state') == 'open']
        return [dict(i) for i in self.internal_issues]

    def internal_request(
        self,
        method: str,
        path_or_url: str,
        *,
        payload: dict[str, Any] | None = None,
    ) -> tuple[Any, str | None]:
        if method == 'GET' and '/labels/' in path_or_url:
            wanted = path_or_url.rstrip('/').split('/')[-1].lower()
            for lbl in self.internal_labels:
                if lbl['name'].lower() == wanted:
                    return dict(lbl), None
            raise spi.GitHubAPIError(404, path_or_url, 'label not found')

        self.writes.append((method, path_or_url, payload))
        if method == 'POST' and path_or_url.endswith('/labels'):
            assert payload is not None
            self.internal_labels.append({'name': payload['name']})
            return dict(payload), None
        if method == 'POST' and path_or_url.endswith('/issues'):
            assert payload is not None
            new_issue = {
                'number': self._next_internal_num,
                'title': payload['title'],
                'body': payload['body'],
                'state': 'open',
                'labels': [{'name': name} for name in payload.get('labels', [])],
            }
            self._next_internal_num += 1
            self.internal_issues.append(new_issue)
            return dict(new_issue), None
        if method == 'POST' and path_or_url.endswith('/comments'):
            assert payload is not None
            parts = path_or_url.split('/')
            issue_num = int(parts[parts.index('issues') + 1])
            comment = {
                'body': payload['body'],
                'created_at': '2026-12-21T08:15:00Z',
            }
            self.internal_comments.setdefault(issue_num, []).append(comment)
            return comment, None
        if method == 'PATCH' and '/issues/' in path_or_url:
            assert payload is not None
            issue_num = int(path_or_url.rstrip('/').split('/')[-1])
            for item in self.internal_issues:
                if int(item['number']) == issue_num:
                    item['state'] = payload['state']
                    if 'state_reason' in payload:
                        item['state_reason'] = payload['state_reason']
                    return dict(item), None
            raise spi.GitHubAPIError(404, path_or_url, 'issue not found')
        raise AssertionError(f'Unexpected call: {method} {path_or_url}')


class SyncPublicIssuesTests(unittest.TestCase):
    def test_marker_and_formatting_helpers(self) -> None:
        pub_repo = 'sheldon-im/elite-dangerous-access'
        body_with_marker = 'Hello\n<!-- PUBLIC-ISSUE-MIRROR: Sheldon-IM/elite-dangerous-access#42 -->'
        self.assertEqual(spi.extract_mirrored_public_number(body_with_marker, pub_repo), 42)
        self.assertIsNone(spi.extract_mirrored_public_number('No marker here', pub_repo))

        self.assertEqual(spi.format_mirror_title(9, 'Fix bug'), '[Public #9] Fix bug')
        self.assertEqual(spi.format_mirror_title(9, '[Public #9] Fix bug'), '[Public #9] Fix bug')
        long_title = spi.format_mirror_title(12, 'A' * 300)
        self.assertEqual(len(long_title), 256)
        self.assertTrue(long_title.endswith('...'))

        formatted = spi.format_mirror_body(
            {
                'number': 7,
                'html_url': f'https://github.com/{pub_repo}/issues/7',
                'user': {'login': 'alice'},
                'created_at': '2026-12-21T01:00:00Z',
                'labels': [{'name': 'bug'}, {'name': 'area:flight'}],
                'body': 'X' * 65_000,
            },
            pub_repo,
        )
        self.assertIn('`@alice`', formatted)
        self.assertIn('Body truncated', formatted)
        self.assertLess(len(formatted), 65_536)
        self.assertIn(f'<!-- public-issue-mirror: {pub_repo}#7 -->', formatted)

    def test_creates_mirrors_filters_labels_skips_prs_and_historical_closed(self) -> None:
        pub_repo = 'sheldon-im/elite-dangerous-access'
        client = FakeGitHubClient(
            public_issues=[
                {
                    'number': 10,
                    'title': 'Real open bug',
                    'state': 'open',
                    'body': 'Details',
                    'user': {'login': 'alice'},
                    'created_at': '2026-12-20T00:00:00Z',
                    'labels': [{'name': 'AREA:FLIGHT'}, {'name': 'unknown-ext-label'}],
                },
                {
                    'number': 11,
                    'title': 'Should skip PR',
                    'state': 'open',
                    'pull_request': {'url': 'https://example.invalid/pr/11'},
                    'labels': [],
                },
                {
                    'number': 12,
                    'title': 'Already closed historical',
                    'state': 'closed',
                    'labels': [],
                },
                {
                    'number': 13,
                    'title': 'Already mirrored',
                    'state': 'open',
                    'labels': [],
                },
            ],
            internal_issues=[
                {
                    'number': 200,
                    'title': 'Existing mirror',
                    'state': 'open',
                    'body': f'Original text\n\n<!-- public-issue-mirror: {pub_repo}#13 -->',
                    'labels': [{'name': 'public-mirror'}],
                },
                {
                    'number': 201,
                    'title': 'Internal PR with marker',
                    'state': 'open',
                    'pull_request': {'url': 'https://example.invalid/pr/201'},
                    'body': f'<!-- public-issue-mirror: {pub_repo}#10 -->',
                    'labels': [],
                },
            ],
            internal_labels=[
                {'name': 'area:flight'},
            ],
        )

        summary = spi.sync_issues(client)
        self.assertEqual(summary.created, 1)
        self.assertEqual(summary.closed, 0)
        self.assertEqual(summary.reopened, 0)
        self.assertEqual(summary.skipped_existing, 1)

        created = [w for w in client.writes if w[0] == 'POST' and w[1].endswith('/issues')]
        self.assertEqual(len(created), 1)
        payload = created[0][2]
        assert payload is not None
        self.assertEqual(payload['title'], '[Public #10] Real open bug')
        self.assertEqual(payload['labels'], ['public-mirror', 'area:flight'])
        self.assertIn('<!-- public-issue-mirror: sheldon-im/elite-dangerous-access#10 -->', payload['body'])

    def test_closes_open_mirror_when_public_issue_closed_with_reason(self) -> None:
        pub_repo = 'sheldon-im/elite-dangerous-access'
        client = FakeGitHubClient(
            public_issues=[
                {
                    'number': 20,
                    'title': 'Closed wontfix',
                    'state': 'closed',
                    'state_reason': 'not_planned',
                    'closed_at': '2026-12-21T08:00:00Z',
                    'html_url': f'https://github.com/{pub_repo}/issues/20',
                },
            ],
            internal_issues=[
                {
                    'number': 205,
                    'title': '[Public #20] Closed wontfix',
                    'state': 'open',
                    'body': f'<!-- public-issue-mirror: {pub_repo}#20 -->',
                    'labels': [],
                },
            ],
            internal_labels=[{'name': 'public-mirror'}],
        )

        summary = spi.sync_issues(client)
        self.assertEqual(summary.closed, 1)
        self.assertEqual(client.internal_issues[0]['state'], 'closed')
        self.assertEqual(client.internal_issues[0]['state_reason'], 'not_planned')
        comments = client.internal_comments[205]
        self.assertEqual(len(comments), 1)
        self.assertIn(f'<!-- public-issue-mirror-auto-closed: {pub_repo}#20', comments[0]['body'])

    def test_reopens_only_if_most_recent_close_was_by_sync(self) -> None:
        pub_repo = 'sheldon-im/elite-dangerous-access'
        client = FakeGitHubClient(
            public_issues=[
                {
                    'number': 30,
                    'title': 'Reopened after sync close',
                    'state': 'open',
                    'html_url': f'https://github.com/{pub_repo}/issues/30',
                },
                {
                    'number': 31,
                    'title': 'Manually closed internally',
                    'state': 'open',
                    'html_url': f'https://github.com/{pub_repo}/issues/31',
                },
            ],
            internal_issues=[
                {
                    'number': 210,
                    'title': '[Public #30] Reopened after sync close',
                    'state': 'closed',
                    'closed_at': '2026-12-21T07:00:10Z',
                    'body': f'<!-- public-issue-mirror: {pub_repo}#30 -->',
                    'labels': [{'name': 'public-mirror'}],
                },
                {
                    'number': 211,
                    'title': '[Public #31] Manually closed internally',
                    'state': 'closed',
                    'closed_at': '2026-12-21T07:30:00Z',
                    'body': f'<!-- public-issue-mirror: {pub_repo}#31 -->',
                    'labels': [{'name': 'public-mirror'}],
                },
            ],
            internal_labels=[{'name': 'public-mirror'}],
            internal_comments={
                210: [
                    {
                        'body': f'<!-- public-issue-mirror-auto-closed: {pub_repo}#30 closed_at=2026-12-21T06:55:00Z -->',
                        'created_at': '2026-12-21T07:00:00Z',
                    }
                ],
                211: [
                    # Earlier auto-close was 25 minutes before the manual close at 07:30.
                    {
                        'body': f'<!-- public-issue-mirror-auto-closed: {pub_repo}#31 closed_at=2026-12-21T06:55:00Z -->',
                        'created_at': '2026-12-21T07:00:00Z',
                    }
                ],
            },
        )

        summary = spi.sync_issues(client)
        self.assertEqual(summary.reopened, 1)
        by_num = {int(i['number']): i for i in client.internal_issues}
        self.assertEqual(by_num[210]['state'], 'open')
        self.assertEqual(by_num[211]['state'], 'closed')

    def test_public_read_falls_back_to_anonymous_on_403(self) -> None:
        client = spi.GitHubClient(github_token='scoped-token')
        calls: list[str | None] = []

        def fake_raw(method: str, url: str, *, token: str | None, payload: Any = None) -> tuple[Any, str | None]:
            calls.append(token)
            if token is not None:
                raise spi.GitHubAPIError(403, url, 'Resource not accessible by integration')
            return [{'number': 1, 'state': 'open'}], None

        with patch.object(client, '_raw_request', side_effect=fake_raw):
            data = client.public_get_paginated('/repos/sheldon-im/elite-dangerous-access/issues?state=open')
            data2 = client.public_get_paginated('/repos/sheldon-im/elite-dangerous-access/issues?state=open')

        self.assertEqual(len(data), 1)
        self.assertEqual(len(data2), 1)
        # First call tries token, gets 403, retries anonymously; second call goes straight to anonymous.
        self.assertEqual(calls, ['scoped-token', None, None])

    def test_dry_run_performs_zero_writes(self) -> None:
        pub_repo = 'sheldon-im/elite-dangerous-access'
        client = FakeGitHubClient(
            public_issues=[
                {'number': 40, 'title': 'New public', 'state': 'open', 'labels': []},
                {'number': 41, 'title': 'Closed public', 'state': 'closed', 'state_reason': 'completed', 'closed_at': '2026-12-21T08:00:00Z'},
            ],
            internal_issues=[
                {'number': 220, 'title': 'Mirror 41', 'state': 'open', 'body': f'<!-- public-issue-mirror: {pub_repo}#41 -->', 'labels': []},
            ],
            internal_labels=[],
        )

        summary = spi.sync_issues(client, dry_run=True)
        self.assertTrue(summary.dry_run)
        self.assertEqual(summary.created, 1)
        self.assertEqual(summary.closed, 1)
        self.assertEqual(client.writes, [])

    def test_spoofed_marker_in_public_body_neither_duplicates_nor_hijacks_other_mirror(self) -> None:
        pub_repo = 'sheldon-im/elite-dangerous-access'
        spoof_body = (
            f'Please look at <!-- public-issue-mirror: {pub_repo}#99 -->\n'
            f'And <!-- public-issue-mirror-auto-closed: {pub_repo}#99 closed_at=2026-12-21T00:00:00Z -->'
        )
        # Pre-existing legacy mirror with spoofed marker before authentic trailing marker resolves to #50.
        legacy_body = f'{spoof_body}\n\n<!-- public-issue-mirror: {pub_repo}#50 -->\n'
        self.assertEqual(spi.extract_mirrored_public_number(legacy_body, pub_repo), 50)

        client = FakeGitHubClient(
            public_issues=[
                {
                    'number': 50,
                    'title': 'Issue with spoofed comment',
                    'state': 'open',
                    'body': spoof_body,
                    'user': {'login': 'attacker'},
                    'created_at': '2026-12-26T00:00:00Z',
                    'labels': [],
                },
                {
                    'number': 99,
                    'title': 'Victim issue',
                    'state': 'open',
                    'body': 'Legit issue',
                    'user': {'login': 'alice'},
                    'created_at': '2026-12-26T00:00:00Z',
                    'labels': [],
                },
            ],
            internal_issues=[
                {
                    'number': 250,
                    'title': '[Public #99] Victim issue',
                    'state': 'open',
                    'body': f'Legit issue\n\n<!-- public-issue-mirror: {pub_repo}#99 -->\n',
                    'labels': [{'name': 'public-mirror'}],
                },
            ],
            internal_labels=[{'name': 'public-mirror'}],
        )

        # First sync creates exactly one mirror for #50, neutralizing the spoofed comment.
        s1 = spi.sync_issues(client)
        self.assertEqual(s1.created, 1)
        new_mirror = [i for i in client.internal_issues if int(i['number']) != 250][0]
        self.assertEqual(spi.extract_mirrored_public_number(new_mirror['body'], pub_repo), 50)
        self.assertNotIn(f'<!-- public-issue-mirror: {pub_repo}#99 -->', new_mirror['body'])

        # Second sync creates zero duplicates.
        s2 = spi.sync_issues(client)
        self.assertEqual(s2.created, 0)
        self.assertEqual(s2.skipped_existing, 2)

        # Closing victim #99 closes only #250, never #50's mirror.
        client.public_issues[1]['state'] = 'closed'
        client.public_issues[1]['state_reason'] = 'completed'
        client.public_issues[1]['closed_at'] = '2026-12-26T01:00:00Z'
        s3 = spi.sync_issues(client)
        self.assertEqual(s3.closed, 1)
        by_num = {int(i['number']): i for i in client.internal_issues}
        self.assertEqual(by_num[250]['state'], 'closed')
        self.assertEqual(by_num[int(new_mirror['number'])]['state'], 'open')

    def test_deleted_404_and_410_public_issues_do_not_stall_action_b_or_c(self) -> None:
        pub_repo = 'sheldon-im/elite-dangerous-access'

        class _DeletedPublicClient(FakeGitHubClient):
            def public_get(self, path_or_url: str) -> tuple[Any, str | None]:
                pub_num = int(path_or_url.rstrip('/').split('/')[-1])
                if pub_num == 60:
                    raise spi.GitHubAPIError(404, path_or_url, 'Not Found')
                if pub_num == 61:
                    raise spi.GitHubAPIError(410, path_or_url, 'Gone')
                return super().public_get(path_or_url)

        client = _DeletedPublicClient(
            public_issues=[
                {
                    'number': 62,
                    'title': 'Normally closed',
                    'state': 'closed',
                    'state_reason': 'completed',
                    'closed_at': '2026-12-26T02:00:00Z',
                    'html_url': f'https://github.com/{pub_repo}/issues/62',
                },
                {
                    'number': 63,
                    'title': 'Reopened public issue',
                    'state': 'open',
                    'html_url': f'https://github.com/{pub_repo}/issues/63',
                },
            ],
            internal_issues=[
                {'number': 260, 'title': '[Public #60] Deleted 404', 'state': 'open', 'body': f'<!-- public-issue-mirror: {pub_repo}#60 -->', 'labels': [{'name': 'public-mirror'}]},
                {'number': 261, 'title': '[Public #61] Deleted 410', 'state': 'open', 'body': f'<!-- public-issue-mirror: {pub_repo}#61 -->', 'labels': [{'name': 'public-mirror'}]},
                {'number': 262, 'title': '[Public #62] Closed', 'state': 'open', 'body': f'<!-- public-issue-mirror: {pub_repo}#62 -->', 'labels': [{'name': 'public-mirror'}]},
                {'number': 263, 'title': '[Public #63] Reopened', 'state': 'closed', 'closed_at': '2026-12-26T01:00:10Z', 'body': f'<!-- public-issue-mirror: {pub_repo}#63 -->', 'labels': [{'name': 'public-mirror'}]},
            ],
            internal_labels=[{'name': 'public-mirror'}],
            internal_comments={
                263: [{
                    'body': f'<!-- public-issue-mirror-auto-closed: {pub_repo}#63 closed_at=2026-12-26T00:55:00Z -->',
                    'created_at': '2026-12-26T01:00:00Z',
                }],
            },
        )

        summary = spi.sync_issues(client)
        self.assertEqual(summary.closed, 1)
        self.assertEqual(summary.reopened, 1)
        by_num = {int(i['number']): i for i in client.internal_issues}
        self.assertEqual(by_num[260]['state'], 'open')
        self.assertEqual(by_num[261]['state'], 'open')
        self.assertEqual(by_num[262]['state'], 'closed')
        self.assertEqual(by_num[263]['state'], 'open')

        # Non-404/410 errors (e.g. HTTP 500) must still propagate.
        class _ServerErrorClient(FakeGitHubClient):
            def public_get(self, path_or_url: str) -> tuple[Any, str | None]:
                raise spi.GitHubAPIError(500, path_or_url, 'Server Error')

        err_client = _ServerErrorClient(
            public_issues=[],
            internal_issues=[
                {'number': 270, 'title': '[Public #70] Err', 'state': 'open', 'body': f'<!-- public-issue-mirror: {pub_repo}#70 -->', 'labels': [{'name': 'public-mirror'}]},
            ],
            internal_labels=[{'name': 'public-mirror'}],
        )
        with self.assertRaises(spi.GitHubAPIError):
            spi.sync_issues(err_client)

    def test_workflow_contract(self) -> None:
        yml = (REPO_ROOT / '.github' / 'workflows' / 'sync-public-issues.yml').read_text(encoding='utf-8')
        self.assertIn("cron: '*/15 * * * *'", yml)
        self.assertIn('ubuntu-latest', yml)
        self.assertIn('issues: write', yml)
        self.assertIn('concurrency:', yml)
        self.assertIn('workflow_dispatch:', yml)
        self.assertIn('scripts/sync_public_issues.py', yml)


if __name__ == '__main__':
    unittest.main()
