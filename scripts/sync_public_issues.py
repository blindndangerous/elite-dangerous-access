"""One-way GitHub issue mirror from the public repository into the internal repository.

Stdlib-only script designed to run on ``ubuntu-latest`` inside the internal
repository's scheduled GitHub Actions workflow. Never touches the public repo
beyond read-only GET requests, and never interpolates untrusted issue titles
or bodies into shell commands.
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass
from datetime import datetime, timezone
import json
import os
import re
import sys
from typing import Any
import urllib.error
import urllib.parse
import urllib.request

DEFAULT_PUBLIC_REPO = 'sheldon-im/elite-dangerous-access'
DEFAULT_INTERNAL_REPO = 'sheldon-im/EliteDangerousAccess'
DEFAULT_MIRROR_LABEL = 'public-mirror'
DEFAULT_MIRROR_LABEL_COLOR = '1d76db'
MAX_TITLE_LEN = 256
MAX_ORIGINAL_BODY_LEN = 60_000
AUTO_CLOSE_BEFORE_SECONDS = 180
AUTO_CLOSE_AFTER_SECONDS = 60
API_BASE = 'https://api.github.com'
_NEXT_LINK_RE = re.compile(r'<([^>]+)>\s*;\s*rel="next"')


@dataclass
class SyncSummary:
    created: int = 0
    closed: int = 0
    reopened: int = 0
    skipped_existing: int = 0
    dry_run: bool = False


def build_mirror_marker(public_repo: str, pub_number: int) -> str:
    return f'<!-- public-issue-mirror: {public_repo}#{pub_number} -->'


def build_auto_close_marker(public_repo: str, pub_number: int, closed_at: str) -> str:
    return f'<!-- public-issue-mirror-auto-closed: {public_repo}#{pub_number} closed_at={closed_at} -->'


def extract_mirrored_public_number(body: str | None, public_repo: str) -> int | None:
    if not body:
        return None
    pattern = re.compile(
        rf'<!--\s*public-issue-mirror:\s*{re.escape(public_repo)}#(\d+)\s*-->',
        re.IGNORECASE,
    )
    matches = list(pattern.finditer(body))
    if not matches:
        return None
    return int(matches[-1].group(1))


def _sanitize_untrusted_mirror_markers(text: str) -> str:
    return re.sub(
        r'<!--(\s*public-issue-mirror(?:-auto-closed)?\b)',
        r'&lt;!--\1',
        text,
        flags=re.IGNORECASE,
    )


def format_mirror_title(pub_number: int, title: str) -> str:
    clean_title = (title or '').strip()
    prefix = f'[Public #{pub_number}]'
    if clean_title.startswith(prefix):
        full = clean_title
    elif clean_title:
        full = f'{prefix} {clean_title}'
    else:
        full = prefix
    if len(full) <= MAX_TITLE_LEN:
        return full
    return full[: MAX_TITLE_LEN - 3].rstrip() + '...'


def format_mirror_body(pub_issue: dict[str, Any], public_repo: str) -> str:
    pub_number = int(pub_issue['number'])
    html_url = pub_issue.get('html_url') or f'https://github.com/{public_repo}/issues/{pub_number}'
    user_info = pub_issue.get('user') or {}
    author_login = str(user_info.get('login') or 'unknown')
    created_at = str(pub_issue.get('created_at') or 'unknown')
    raw_labels = [
        str(label.get('name') or '').strip()
        for label in (pub_issue.get('labels') or [])
        if isinstance(label, dict) and str(label.get('name') or '').strip()
    ]
    labels_text = ', '.join(raw_labels) if raw_labels else 'None'

    orig_body = _sanitize_untrusted_mirror_markers((pub_issue.get('body') or '').strip())
    if not orig_body:
        orig_body = '_No description provided._'
    elif len(orig_body) > MAX_ORIGINAL_BODY_LEN:
        orig_body = (
            orig_body[:MAX_ORIGINAL_BODY_LEN].rstrip()
            + f'\n\n_Body truncated to stay within GitHub limits. Read the full issue at {html_url}._'
        )

    marker = build_mirror_marker(public_repo, pub_number)
    header = (
        f'Mirrored from public issue: {html_url}\n'
        f'Author: `@{author_login}`\n'
        f'Created (UTC): {created_at}\n'
        f'Public labels: {labels_text}\n'
    )
    return f'{header}\n---\n\n{orig_body}\n\n{marker}\n'


def _parse_iso_utc(value: str | None) -> datetime | None:
    if not value:
        return None
    text = value.strip()
    if text.endswith('Z'):
        text = text[:-1] + '+00:00'
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def is_most_recent_close_from_sync(
    comments: list[dict[str, Any]],
    *,
    public_repo: str,
    pub_number: int,
    closed_at: str | None,
) -> bool:
    closed_dt = _parse_iso_utc(closed_at)
    if closed_dt is None:
        return False
    marker_re = re.compile(
        rf'<!--\s*public-issue-mirror-auto-closed:\s*{re.escape(public_repo)}#{pub_number}\b',
        re.IGNORECASE,
    )
    matching_times: list[datetime] = []
    for comment in comments:
        body = str(comment.get('body') or '')
        if not marker_re.search(body):
            continue
        created_dt = _parse_iso_utc(str(comment.get('created_at') or ''))
        if created_dt is not None:
            matching_times.append(created_dt)
    if not matching_times:
        return False
    latest_comment_dt = max(matching_times)
    delta_seconds = (latest_comment_dt - closed_dt).total_seconds()
    return -AUTO_CLOSE_BEFORE_SECONDS <= delta_seconds <= AUTO_CLOSE_AFTER_SECONDS


def filter_existing_labels(
    public_labels: list[dict[str, Any]],
    internal_label_map: dict[str, str],
    mirror_label: str,
) -> list[str]:
    result: list[str] = [mirror_label]
    seen_lower: set[str] = {mirror_label.lower()}
    for item in public_labels:
        if not isinstance(item, dict):
            continue
        name = str(item.get('name') or '').strip()
        if not name:
            continue
        canonical = internal_label_map.get(name.lower())
        if canonical and canonical.lower() not in seen_lower:
            result.append(canonical)
            seen_lower.add(canonical.lower())
    return result


class GitHubAPIError(RuntimeError):
    def __init__(self, status: int, url: str, detail: str) -> None:
        super().__init__(f'GitHub API HTTP {status} for {url}: {detail}')
        self.status = status
        self.url = url
        self.detail = detail


class GitHubClient:
    def __init__(
        self,
        *,
        github_token: str | None = None,
        public_read_token: str | None = None,
        timeout: int = 30,
    ) -> None:
        self._github_token = (github_token or '').strip() or None
        self._public_read_token = (public_read_token or '').strip() or None
        self._timeout = timeout
        self._public_anon_only = False

    def _raw_request(
        self,
        method: str,
        url: str,
        *,
        token: str | None,
        payload: dict[str, Any] | None = None,
    ) -> tuple[Any, str | None]:
        headers = {
            'Accept': 'application/vnd.github+json',
            'X-GitHub-Api-Version': '2022-11-28',
            'User-Agent': 'eda-public-issue-sync',
        }
        data: bytes | None = None
        if token:
            headers['Authorization'] = f'Bearer {token}'
        if payload is not None:
            data = json.dumps(payload).encode('utf-8')
            headers['Content-Type'] = 'application/json; charset=utf-8'
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=self._timeout) as resp:
                raw_body = resp.read().decode('utf-8')
                link_header = resp.headers.get('Link')
                parsed = json.loads(raw_body) if raw_body.strip() else None
                return parsed, link_header
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode('utf-8', errors='replace').strip()
            raise GitHubAPIError(exc.code, url, detail[:500]) from exc

    def _next_url(self, link_header: str | None) -> str | None:
        if not link_header:
            return None
        match = _NEXT_LINK_RE.search(link_header)
        return match.group(1) if match else None

    def public_get(self, path_or_url: str) -> tuple[Any, str | None]:
        url = path_or_url if path_or_url.startswith('https://') else f'{API_BASE}{path_or_url}'
        if not self._public_anon_only:
            token = self._public_read_token or self._github_token
            if token:
                try:
                    data, link = self._raw_request('GET', url, token=token)
                    return data, link
                except GitHubAPIError as exc:
                    if exc.status in (401, 403):
                        print(
                            f'Public read with token returned HTTP {exc.status}; '
                            'retrying anonymously without Authorization header.',
                            flush=True,
                        )
                        self._public_anon_only = True
                    else:
                        raise
        return self._raw_request('GET', url, token=None)

    def public_get_paginated(self, path: str) -> list[dict[str, Any]]:
        results: list[dict[str, Any]] = []
        next_url: str | None = path
        while next_url:
            page, link = self.public_get(next_url)
            if isinstance(page, list):
                results.extend(item for item in page if isinstance(item, dict))
            next_url = self._next_url(link)
        return results

    def internal_request(
        self,
        method: str,
        path_or_url: str,
        *,
        payload: dict[str, Any] | None = None,
    ) -> tuple[Any, str | None]:
        if not self._github_token:
            raise RuntimeError('GITHUB_TOKEN is required for internal repository API calls.')
        url = path_or_url if path_or_url.startswith('https://') else f'{API_BASE}{path_or_url}'
        return self._raw_request(method, url, token=self._github_token, payload=payload)

    def internal_get_paginated(self, path: str) -> list[dict[str, Any]]:
        results: list[dict[str, Any]] = []
        next_url: str | None = path
        while next_url:
            page, link = self.internal_request('GET', next_url)
            if isinstance(page, list):
                results.extend(item for item in page if isinstance(item, dict))
            next_url = self._next_url(link)
        return results


def _ensure_mirror_label(
    client: GitHubClient,
    internal_repo: str,
    public_repo: str,
    mirror_label: str,
    *,
    dry_run: bool,
) -> None:
    encoded = urllib.parse.quote(mirror_label, safe='')
    try:
        client.internal_request('GET', f'/repos/{internal_repo}/labels/{encoded}')
        return
    except GitHubAPIError as exc:
        if exc.status != 404:
            raise
    if dry_run:
        print(f'[dry-run] Would create missing label {mirror_label!r} in {internal_repo}.', flush=True)
        return
    client.internal_request(
        'POST',
        f'/repos/{internal_repo}/labels',
        payload={
            'name': mirror_label,
            'color': DEFAULT_MIRROR_LABEL_COLOR,
            'description': f'Mirrored from public repository {public_repo}',
        },
    )
    print(f'Created label {mirror_label!r} in {internal_repo}.', flush=True)


def _select_canonical_mirror(mirrors: list[dict[str, Any]]) -> dict[str, Any]:
    ordered = sorted(mirrors, key=lambda item: int(item['number']))
    open_mirrors = [item for item in ordered if item.get('state') == 'open']
    if open_mirrors:
        return open_mirrors[-1]
    return ordered[-1]


def sync_issues(
    client: GitHubClient,
    public_repo: str = DEFAULT_PUBLIC_REPO,
    internal_repo: str = DEFAULT_INTERNAL_REPO,
    mirror_label: str = DEFAULT_MIRROR_LABEL,
    *,
    dry_run: bool = False,
) -> SyncSummary:
    summary = SyncSummary(dry_run=dry_run)

    # 1. Fetch open public issues (excluding PRs).
    public_open_items = client.public_get_paginated(
        f'/repos/{public_repo}/issues?state=open&per_page=100'
    )
    open_public_by_num: dict[int, dict[str, Any]] = {
        int(item['number']): item
        for item in public_open_items
        if 'pull_request' not in item
    }

    # 2. Fetch internal mirror candidates (all labeled + all open in case label was removed).
    encoded_label = urllib.parse.quote(mirror_label, safe='')
    labeled_items = client.internal_get_paginated(
        f'/repos/{internal_repo}/issues?state=all&labels={encoded_label}&per_page=100'
    )
    open_internal_items = client.internal_get_paginated(
        f'/repos/{internal_repo}/issues?state=open&per_page=100'
    )
    internal_by_num: dict[int, dict[str, Any]] = {}
    for item in labeled_items + open_internal_items:
        if 'pull_request' in item:
            continue
        internal_by_num[int(item['number'])] = item

    mirrors_by_pub_num: dict[int, list[dict[str, Any]]] = {}
    for item in internal_by_num.values():
        pub_num = extract_mirrored_public_number(item.get('body'), public_repo)
        if pub_num is not None:
            mirrors_by_pub_num.setdefault(pub_num, []).append(item)

    # Ensure mirror label exists when creating or when validating live setup.
    _ensure_mirror_label(client, internal_repo, public_repo, mirror_label, dry_run=dry_run)

    # Action A: Create mirrors for unmirrored open public issues.
    to_create = [
        pub_num for pub_num in sorted(open_public_by_num.keys()) if pub_num not in mirrors_by_pub_num
    ]
    internal_label_map: dict[str, str] | None = None
    if to_create:
        labels_list = client.internal_get_paginated(f'/repos/{internal_repo}/labels?per_page=100')
        internal_label_map = {
            str(lbl['name']).lower(): str(lbl['name'])
            for lbl in labels_list
            if lbl.get('name')
        }

    for pub_num in sorted(open_public_by_num.keys()):
        if pub_num in mirrors_by_pub_num:
            summary.skipped_existing += 1
            continue
        pub_issue = open_public_by_num[pub_num]
        title = format_mirror_title(pub_num, str(pub_issue.get('title') or ''))
        body = format_mirror_body(pub_issue, public_repo)
        labels = filter_existing_labels(
            pub_issue.get('labels') or [],
            internal_label_map or {},
            mirror_label,
        )
        if dry_run:
            print(
                f'[dry-run] Would create mirror for {public_repo}#{pub_num}: '
                f'{title!r} labels={labels}',
                flush=True,
            )
            summary.created += 1
            continue
        created_obj, _ = client.internal_request(
            'POST',
            f'/repos/{internal_repo}/issues',
            payload={'title': title, 'body': body, 'labels': labels},
        )
        created_num = created_obj.get('number') if isinstance(created_obj, dict) else '?'
        print(
            f'Created internal #{created_num} mirroring {public_repo}#{pub_num} labels={labels}',
            flush=True,
        )
        summary.created += 1

    # Action B: Close open mirrors whose public issue closed.
    for pub_num in sorted(mirrors_by_pub_num.keys()):
        mirror = _select_canonical_mirror(mirrors_by_pub_num[pub_num])
        mirror_num = int(mirror['number'])
        if mirror.get('state') != 'open' or pub_num in open_public_by_num:
            continue
        try:
            pub_detail, _ = client.public_get(f'/repos/{public_repo}/issues/{pub_num}')
        except GitHubAPIError as exc:
            if exc.status in (404, 410):
                print(
                    f'Warning: Skipping close check for internal #{mirror_num}; '
                    f'{public_repo}#{pub_num} returned HTTP {exc.status}.',
                    flush=True,
                )
                continue
            raise
        if not isinstance(pub_detail, dict) or 'pull_request' in pub_detail:
            print(
                f'Warning: Skipping close check for internal #{mirror_num}; '
                f'{public_repo}#{pub_num} is missing or a pull request.',
                flush=True,
            )
            continue
        if pub_detail.get('state') != 'closed':
            print(
                f'Skipping close for internal #{mirror_num}; '
                f'{public_repo}#{pub_num} is currently {pub_detail.get("state")!r}.',
                flush=True,
            )
            continue
        raw_reason = pub_detail.get('state_reason')
        state_reason = raw_reason if raw_reason in ('completed', 'not_planned') else 'completed'
        closed_at = str(pub_detail.get('closed_at') or datetime.now(timezone.utc).isoformat())
        html_url = pub_detail.get('html_url') or f'https://github.com/{public_repo}/issues/{pub_num}'
        if dry_run:
            print(
                f'[dry-run] Would close internal #{mirror_num} ({state_reason}) '
                f'because {public_repo}#{pub_num} closed at {closed_at}.',
                flush=True,
            )
            summary.closed += 1
            continue
        comment_body = (
            f'Closing mirrored internal issue because public issue {html_url} '
            f'was closed (`{state_reason}`).\n\n'
            f'{build_auto_close_marker(public_repo, pub_num, closed_at)}\n'
        )
        client.internal_request(
            'POST',
            f'/repos/{internal_repo}/issues/{mirror_num}/comments',
            payload={'body': comment_body},
        )
        client.internal_request(
            'PATCH',
            f'/repos/{internal_repo}/issues/{mirror_num}',
            payload={'state': 'closed', 'state_reason': state_reason},
        )
        print(
            f'Closed internal #{mirror_num} ({state_reason}) for closed {public_repo}#{pub_num}.',
            flush=True,
        )
        summary.closed += 1

    # Action C: Reopen auto-closed mirrors if public issue was reopened.
    for pub_num in sorted(mirrors_by_pub_num.keys()):
        mirror = _select_canonical_mirror(mirrors_by_pub_num[pub_num])
        mirror_num = int(mirror['number'])
        if mirror.get('state') != 'closed' or pub_num not in open_public_by_num:
            continue
        comments = client.internal_get_paginated(
            f'/repos/{internal_repo}/issues/{mirror_num}/comments?per_page=100'
        )
        if not is_most_recent_close_from_sync(
            comments,
            public_repo=public_repo,
            pub_number=pub_num,
            closed_at=mirror.get('closed_at'),
        ):
            print(
                f'Leaving manually closed internal #{mirror_num} closed '
                f'(public {public_repo}#{pub_num} is open).',
                flush=True,
            )
            continue
        pub_issue = open_public_by_num[pub_num]
        html_url = pub_issue.get('html_url') or f'https://github.com/{public_repo}/issues/{pub_num}'
        if dry_run:
            print(
                f'[dry-run] Would reopen internal #{mirror_num} '
                f'because {public_repo}#{pub_num} was reopened.',
                flush=True,
            )
            summary.reopened += 1
            continue
        client.internal_request(
            'PATCH',
            f'/repos/{internal_repo}/issues/{mirror_num}',
            payload={'state': 'open', 'state_reason': 'reopened'},
        )
        client.internal_request(
            'POST',
            f'/repos/{internal_repo}/issues/{mirror_num}/comments',
            payload={
                'body': (
                    f'Reopening mirrored internal issue because public issue {html_url} '
                    'was reopened.\n'
                )
            },
        )
        print(
            f'Reopened internal #{mirror_num} for reopened {public_repo}#{pub_num}.',
            flush=True,
        )
        summary.reopened += 1

    print(
        f'SYNC_SUMMARY created={summary.created} closed={summary.closed} '
        f'reopened={summary.reopened} skipped_existing={summary.skipped_existing} '
        f'dry_run={str(summary.dry_run).lower()}',
        flush=True,
    )
    return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description='Mirror open public GitHub issues into the internal repository.'
    )
    parser.add_argument('--public-repo', default=DEFAULT_PUBLIC_REPO)
    parser.add_argument('--internal-repo', default=DEFAULT_INTERNAL_REPO)
    parser.add_argument('--mirror-label', default=DEFAULT_MIRROR_LABEL)
    parser.add_argument('--dry-run', action='store_true')
    args = parser.parse_args(argv)

    client = GitHubClient(
        github_token=os.environ.get('GITHUB_TOKEN'),
        public_read_token=os.environ.get('PUBLIC_READ_TOKEN'),
    )
    sync_issues(
        client,
        public_repo=args.public_repo,
        internal_repo=args.internal_repo,
        mirror_label=args.mirror_label,
        dry_run=args.dry_run,
    )
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
