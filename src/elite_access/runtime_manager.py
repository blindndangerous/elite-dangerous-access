"""Product-mode session IPC, atomic state files, and process launch coordination."""
from __future__ import annotations

from datetime import datetime, timezone
import math
import os
from pathlib import Path
import subprocess
import sys
import time
import uuid

from .environment import sha256
from .process_control import process_ancestry
from .runtime_common import (
    ATOMIC_REPLACE_MAX_ATTEMPTS,
    ATOMIC_REPLACE_TIMEOUT,
    STATE_READ_MAX_ATTEMPTS,
    STATE_READ_TIMEOUT,
    atomic_json as _common_atomic_json,
    game_launch_provenance as _common_game_launch_provenance,
    now,
    read_json as _common_read_json,
    verify_executable as _common_verify_executable,
)
from .trace import FileLease
from .windows import process_identity, same_process


def verify_executable(path: Path, build_id: str, expected: dict | None = None) -> dict:
    return _common_verify_executable(path, build_id, expected, digest_fn=sha256)


def game_launch_provenance(game: dict, launch: dict, executable: str) -> dict:
    return _common_game_launch_provenance(
        game, launch, executable,
        ancestry_fn=process_ancestry, same_process_fn=same_process,
    )


def atomic_json(path: Path, value: dict, *, replace_existing: bool = True):
    return _common_atomic_json(
        path, value, replace_existing=replace_existing,
        timeout=ATOMIC_REPLACE_TIMEOUT, max_attempts=ATOMIC_REPLACE_MAX_ATTEMPTS,
    )


def read_json(path: Path, *, encoding: str = 'utf-8') -> dict:
    return _common_read_json(
        path, encoding=encoding,
        timeout=STATE_READ_TIMEOUT, max_attempts=STATE_READ_MAX_ATTEMPTS,
    )


def read_state(project: Path) -> dict:
    path = project / 'runtime' / 'active.json'
    try:
        state = read_json(path, encoding='utf-8-sig')
    except FileNotFoundError:
        return {'phase': 'idle', 'running': False}
    state['running'] = bool(state.get('runner') and same_process(state['runner']))
    if not state['running'] and state['phase'] not in ('closed', 'failed'):
        state['phase'] = 'interrupted'
    return state


def send_command(project: Path, command: dict, *, mode: str = 'research') -> dict:
    state = read_state(project)
    if not state['running']:
        raise RuntimeError('실행 중인 해당 실행기가 없습니다.')
    if mode != 'product' or state.get('mode') != 'product':
        raise RuntimeError('연구 실행기와 제품 실행기의 명령 채널이 다릅니다.')
    session = Path(state['session_directory'])
    from .runtime import validate_product_command
    command = {
        **command,
        'mode': mode,
        'session_id': state['session_id'],
        'generation': state.get('generation'),
        'created_at': now(),
    }
    validate_product_command(command, state)
    saved = read_json(session / 'state.json')
    if (saved.get('mode') != 'product' or saved.get('session_id') != state['session_id']
            or saved.get('generation') != state.get('generation')
            or saved.get('phase') != state.get('phase')):
        raise RuntimeError('제품 실행기의 현재 관측 세대가 바뀌었습니다.')
    command = {
        **command,
        'mode': mode,
        'id': uuid.uuid4().hex,
        'session_id': state['session_id'],
        'created_at': now(),
    }
    directory = session / 'commands'
    atomic_json(directory / (command['id'] + '.json'), command)
    if command.get('kind') == 'stop':
        atomic_json(session / 'stop.json', command)
    return {
        'queued': command['id'],
        'session_id': state['session_id'],
        'acknowledgement': 'queued_only',
        'game_response_verified': False,
    }


def start(
    project: Path,
    *,
    install_root: str | None = None,
    observe_existing: bool = False,
    nvda_dll: str | None = None,
    duration: float | None = None,
    foreground: bool = False,
    mode: str = 'product',
) -> dict:
    project = project.resolve()
    if mode != 'product':
        raise ValueError('지원하지 않는 실행 모드입니다.')
    if observe_existing or duration is not None:
        raise ValueError('제품은 기존 보유 관리자를 통해서만 재개하며 연구 시간제한을 사용하지 않습니다.')
    if duration is not None and (not math.isfinite(duration) or duration <= 0):
        raise ValueError('duration은 유한한 양수여야 합니다.')
    runtime = project / 'runtime'
    runtime.mkdir(parents=True, exist_ok=True)
    with FileLease(runtime / 'start.lock'):
        current = read_state(project)
        terminal_idle = (
            current.get('phase') in {'closed', 'failed'}
            and not current.get('product_running')
            and not current.get('owned_game_handle_retained')
        )
        if current.get('running') and not terminal_idle:
            if current.get('mode') == 'product':
                if current.get('phase') == 'product_stopped':
                    return send_command(project, {'kind': 'resume'}, mode='product')
                if current.get('phase') in {
                    'preflight', 'launching', 'waiting_for_game', 'product_starting', 'product_observing',
                }:
                    return {**current, 'already_started': True}
                raise RuntimeError('제품 보유 관리자가 정리 중이거나 복구 확인이 필요합니다.')
            raise RuntimeError('다른 연구 또는 제품 실행기가 이미 실행 중입니다.')
        # A stopped product retains this lease together with its game handle.
        # An uncertain/missing active.json cannot bypass the living owner.
        with FileLease(runtime / 'coordinator.lock'):
            pass
        session_id = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ-') + uuid.uuid4().hex[:8]
        session = runtime / 'sessions' / session_id
        session.mkdir(parents=True)
        config = {
            'session_id': session_id,
            'project': str(project.resolve()),
            'install_root': install_root,
            'observe_existing': False,
            'nvda_dll': nvda_dll,
            'duration': None,
            'launch_token': uuid.uuid4().hex,
            'background': not foreground,
            'mode': 'product',
        }
        from .launcher_settings import load_launcher_settings
        saved_settings = load_launcher_settings(project)
        config['attach_existing'] = True
        config['auto_launch'] = True
        config['exit_on_stop'] = True
        config['settings'] = saved_settings.to_dict()
        if not config.get('install_root') and saved_settings.install_root:
            config['install_root'] = saved_settings.install_root
        atomic_json(session / 'config.json', config)
        if foreground:
            run_worker(config)
            return read_state(project)
        log = (session / 'worker.log').open('ab', buffering=0)
        try:
            argv = [sys.executable, '-m', 'elite_access._product_worker', str(session / 'config.json')]
            child_env = dict(os.environ)
            src_dir = str((project / 'src').resolve())
            existing_pp = child_env.get('PYTHONPATH', '')
            if src_dir not in existing_pp.split(os.pathsep):
                child_env['PYTHONPATH'] = f'{src_dir}{os.pathsep}{existing_pp}' if existing_pp else src_dir
            child = subprocess.Popen(
                argv,
                cwd=str(project),
                env=child_env,
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=log,
                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
            )
        finally:
            log.close()
        runner = process_identity(child.pid)
        if runner:
            atomic_json(session / 'launch.json', {
                'schema': 1,
                'session_id': session_id,
                'project': str(project.resolve()),
                'launch_token': config['launch_token'],
                'runner': runner,
                'parent': process_identity(os.getpid()),
                'argv': argv,
                'launched_at': now(),
                'config_sha256': sha256(session / 'config.json'),
            })
        # The worker owns the active state; do not replace a newer worker's state.
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            state = read_state(project)
            if state.get('session_id') == session_id:
                return state
            if child.poll() is not None:
                raise RuntimeError(f'실행기가 시작되지 않았습니다: {session / "worker.log"}')
            time.sleep(0.1)
        raise RuntimeError(f'실행기 시작 확인 시간 초과: {session / "worker.log"}')


def run_worker(config: dict):
    if config.get('mode') != 'product':
        raise ValueError('지원하지 않는 실행 모드입니다.')
    from .runtime import run_product_worker
    return run_product_worker(config)
