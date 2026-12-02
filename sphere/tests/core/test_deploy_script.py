"""Exercise deployment against disposable Git repositories and SQLite files."""

import os
import shlex
import sqlite3
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

SCRIPT = Path(__file__).resolve().parents[3] / 'scripts' / 'deploy.sh'


def git(directory, *arguments):
    result = subprocess.run(
        ['git', '-C', str(directory), *arguments],
        check=True,
        capture_output=True,
        text=True,
    )
    return result.stdout.strip()


@pytest.fixture
def deployment(tmp_path):
    source = tmp_path / 'source'
    source.mkdir()
    git(source, 'init', '-b', 'main')
    git(source, 'config', 'user.email', 'deploy-test@example.invalid')
    git(source, 'config', 'user.name', 'Deployment test')
    (source / '.gitignore').write_text(
        '.env\nvenv/\nsphere/db.sqlite3*\nsphere/media/\ntmp/\n'
    )
    (source / 'requirements.txt').write_text('# initial dependencies\n')
    (source / 'version.txt').write_text('before\n')
    git(source, 'add', '.')
    git(source, 'commit', '-m', 'Initial version')
    previous = git(source, 'rev-parse', 'HEAD')

    home = tmp_path / 'home'
    home.mkdir()
    project = home / 'mindsphere_new'
    git(home, 'clone', str(source), str(project))
    git(
        project, 'config', f'url.{source}.insteadOf',
        'https://github.com/Vladas-K/Mindsphere.git',
    )
    for path in ('sphere/media', 'tmp', 'venv/bin'):
        (project / path).mkdir(parents=True, exist_ok=True)
    (project / '.env').write_text('server-only-value\n')
    (project / 'sphere/media/upload.txt').write_text('employee upload\n')
    with sqlite3.connect(project / 'sphere/db.sqlite3') as database:
        database.execute('CREATE TABLE example (value TEXT)')
        database.execute("INSERT INTO example VALUES ('production data')")

    bindir = tmp_path / 'bin'
    bindir.mkdir()
    flock = bindir / 'flock'
    flock.write_text('#!/bin/sh\nexit "${DEPLOY_TEST_LOCK_BUSY:-0}"\n')
    flock.chmod(0o700)
    python = project / 'venv/bin/python3.12'
    python.write_text(
        '#!/bin/bash\nset -eu\n'
        f'if [[ "$1" == - ]]; then exec {shlex.quote(sys.executable)} "$@"; fi\n'
        'printf "%s\\n" "$*" >> "$DEPLOY_TEST_COMMAND_LOG"\n'
        'if [[ -n ${DEPLOY_TEST_FAIL_AT:-} '
        '&& "$*" == *"$DEPLOY_TEST_FAIL_AT"* ]]; then exit 42; fi\n'
    )
    python.chmod(0o700)
    log = tmp_path / 'commands.log'
    env = dict(
        os.environ,
        HOME=str(home),
        PATH=str(bindir) + os.pathsep + os.environ['PATH'],
        DEPLOY_TEST_COMMAND_LOG=str(log),
    )

    def commit(path='version.txt', content='after\n'):
        destination = source / path
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(content)
        git(source, 'add', '-f', path)
        git(source, 'commit', '-m', 'Next version')
        return git(source, 'rev-parse', 'HEAD')

    def run(target):
        return subprocess.run(
            ['bash', str(SCRIPT), target, '123-1'],
            env=env,
            capture_output=True,
            text=True,
        )

    return SimpleNamespace(
        source=source, home=home, project=project, previous=previous,
        log=log, env=env, commit=commit, run=run,
    )


@pytest.mark.parametrize('requirements_changed', [False, True])
def test_deploys_exact_commit_and_backs_up_live_database(
    deployment, requirements_changed,
):
    d = deployment
    if requirements_changed:
        d.commit('requirements.txt', '# updated dependencies\n')
    target = d.commit()
    d.commit('version.txt', 'newer, unchecked version\n')
    database = sqlite3.connect(d.project / 'sphere/db.sqlite3')
    try:
        database.execute('PRAGMA journal_mode=WAL')
        database.execute("INSERT INTO example VALUES ('latest committed write')")
        database.commit()
        result = d.run(target)
        assert result.returncode == 0, result.stderr
        backup_dir, = (d.home / 'mindsphere_backups').iterdir()
        with sqlite3.connect(backup_dir / 'db.sqlite3') as backup:
            assert backup.execute('SELECT value FROM example').fetchall() == [
                ('production data',), ('latest committed write',),
            ]
            assert backup.execute('PRAGMA quick_check').fetchone() == ('ok',)
    finally:
        database.close()
    assert git(d.project, 'rev-parse', 'HEAD') == target
    assert (d.project / 'version.txt').read_text() == 'after\n'
    assert (backup_dir / 'previous-commit.txt').read_text().strip() == d.previous
    assert (backup_dir / 'target-commit.txt').read_text().strip() == target
    assert backup_dir.stat().st_mode & 0o777 == 0o700
    assert (backup_dir / 'db.sqlite3').stat().st_mode & 0o777 == 0o600
    assert (d.project / '.env').read_text() == 'server-only-value\n'
    assert (d.project / 'sphere/media/upload.txt').read_text() == 'employee upload\n'
    assert (d.project / 'tmp/restart.txt').is_file()
    commands = d.log.read_text()
    assert ('pip install -r requirements.txt' in commands) == requirements_changed
    assert commands.index(' check --settings') < commands.index(' migrate --noinput')
    assert commands.index(' migrate --noinput') < commands.index(' collectstatic')


@pytest.mark.parametrize('reason', ['dirty', 'lock', 'protected-path', 'invalid-sha'])
def test_rejects_unsafe_deployment_before_changes(deployment, reason):
    d = deployment
    target = d.commit()
    if reason == 'dirty':
        (d.project / 'version.txt').write_text('local edit\n')
    elif reason == 'lock':
        d.env['DEPLOY_TEST_LOCK_BUSY'] = '1'
    elif reason == 'protected-path':
        target = d.commit('sphere/media/overwrite.txt', 'forbidden\n')
    else:
        target = 'main; echo injected'
    result = d.run(target)
    assert result.returncode != 0
    assert git(d.project, 'rev-parse', 'HEAD') == d.previous
    assert not (d.home / 'mindsphere_backups').exists(), result.stderr
    assert not (d.project / 'tmp/restart.txt').exists()
    assert not d.log.exists()


def test_backup_failure_prevents_code_update(deployment):
    d = deployment
    target = d.commit()
    (d.project / 'sphere/db.sqlite3').write_bytes(b'not a SQLite database')
    result = d.run(target)
    assert result.returncode != 0
    assert 'failed during backup' in result.stderr
    assert git(d.project, 'rev-parse', 'HEAD') == d.previous
    assert not d.log.exists()
    assert not (d.project / 'tmp/restart.txt').exists()


def test_refuses_to_deploy_an_older_commit(deployment):
    d = deployment
    target = d.commit()
    assert d.run(target).returncode == 0
    result = d.run(d.previous)
    assert result.returncode != 0
    assert 'failed during fetch' in result.stderr
    assert git(d.project, 'rev-parse', 'HEAD') == target
    assert len(list((d.home / 'mindsphere_backups').iterdir())) == 1


def test_migration_failure_keeps_backup_and_skips_restart(deployment):
    d = deployment
    target = d.commit()
    d.env['DEPLOY_TEST_FAIL_AT'] = 'migrate --noinput'
    result = d.run(target)
    assert result.returncode == 42
    assert 'failed during migrations' in result.stderr
    assert git(d.project, 'rev-parse', 'HEAD') == target
    backup_dir, = (d.home / 'mindsphere_backups').iterdir()
    assert (backup_dir / 'db.sqlite3').is_file()
    assert 'collectstatic' not in d.log.read_text()
    assert not (d.project / 'tmp/restart.txt').exists()


def test_retries_dependency_install_after_partial_deployment(deployment):
    d = deployment
    target = d.commit('requirements.txt', '# new dependencies\n')
    d.env['DEPLOY_TEST_FAIL_AT'] = 'pip install'
    result = d.run(target)
    assert result.returncode == 42
    assert git(d.project, 'rev-parse', 'HEAD') == target
    assert not (d.project / 'tmp/restart.txt').exists()
    del d.env['DEPLOY_TEST_FAIL_AT']
    d.log.unlink()
    result = d.run(target)
    assert result.returncode == 0, result.stderr
    assert 'pip install -r requirements.txt' in d.log.read_text()
    assert (d.project / 'tmp/restart.txt').is_file()
