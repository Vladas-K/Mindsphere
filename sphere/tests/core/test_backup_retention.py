"""Backup cleanup may delete only recognized, obsolete deployment folders."""

import fcntl
import os
import runpy
import sqlite3
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

SCRIPT = Path(__file__).resolve().parents[3] / 'scripts' / 'prune_backups.py'
PRUNE = runpy.run_path(str(SCRIPT))['prune_backups']
TARGET = 'a' * 40


@pytest.fixture
def backups(tmp_path):
    root = tmp_path / 'mindsphere_backups'
    root.mkdir()

    def create(day, target=TARGET, run=None):
        run = run or f'{day}-1'
        directory = root / f'202612{day:02d}T120000Z-{run}.Ab12zQ'
        directory.mkdir()
        (directory / 'previous-commit.txt').write_text('b' * 40 + '\n')
        (directory / 'target-commit.txt').write_text(target + '\n')
        with sqlite3.connect(directory / 'db.sqlite3') as database:
            database.execute('CREATE TABLE example (value TEXT)')
        return directory

    return SimpleNamespace(home=tmp_path, root=root, create=create)


def test_keeps_latest_five_by_timestamp_and_current_backup(backups):
    folders = [backups.create(day) for day in range(1, 9)]
    # Filesystem timestamps are not the deployment order.
    os.utime(folders[0], (2_000_000_000, 2_000_000_000))
    PRUNE(backups.root, TARGET, '8-1')
    assert set(backups.root.iterdir()) == set(folders[-5:])
    with sqlite3.connect(folders[-1] / 'db.sqlite3') as database:
        assert database.execute('PRAGMA quick_check').fetchone() == ('ok',)


@pytest.mark.parametrize('count', [1, 5])
def test_does_not_remove_backups_within_limit(backups, count):
    folders = [backups.create(day) for day in range(1, count + 1)]
    PRUNE(backups.root, TARGET, f'{count}-1')
    assert set(backups.root.iterdir()) == set(folders)


@pytest.mark.parametrize(
    'kind', ['manual', 'extra-file', 'missing-file', 'bad-sha', 'bad-database',
             'directory-link', 'database-link', 'bad-date'],
)
def test_skips_unrecognized_or_linked_archives(backups, kind):
    folders = [backups.create(day) for day in range(2, 9)]
    archive = backups.create(1)
    if kind == 'manual':
        archive = archive.rename(backups.root / '20261201-120000')
    elif kind == 'extra-file':
        (archive / 'manual-note.txt').write_text('keep this archive')
    elif kind == 'missing-file':
        (archive / 'previous-commit.txt').unlink()
    elif kind == 'bad-sha':
        (archive / 'target-commit.txt').write_text('not a commit')
    elif kind == 'bad-database':
        (archive / 'db.sqlite3').write_bytes(b'incomplete backup')
    elif kind == 'directory-link':
        outside = archive.rename(backups.home / 'outside')
        archive.symlink_to(outside, target_is_directory=True)
    elif kind == 'database-link':
        outside = archive / 'db.sqlite3'
        destination = backups.home / 'outside.sqlite3'
        outside.rename(destination)
        outside.symlink_to(destination)
    else:
        archive = archive.rename(
            backups.root / '20261301T120000Z-1-1.Ab12zQ'
        )
    PRUNE(backups.root, TARGET, '8-1')
    assert archive.exists()
    assert set(backups.root.iterdir()) == {archive, *folders[-5:]}
    if kind == 'directory-link':
        assert (backups.home / 'outside/db.sqlite3').is_file()
    if kind == 'database-link':
        assert (backups.home / 'outside.sqlite3').is_file()


@pytest.mark.parametrize('reason', ['missing', 'wrong-target', 'duplicate'])
def test_requires_unambiguous_current_backup_before_deleting(backups, reason):
    for day in range(1, 8):
        backups.create(day)
    if reason == 'wrong-target':
        backups.create(8, target='c' * 40)
    elif reason == 'duplicate':
        backups.create(8)
        backups.create(9, run='8-1')
    before = set(backups.root.iterdir())
    with pytest.raises(RuntimeError, match='exactly one backup'):
        PRUNE(backups.root, TARGET, '8-1')
    assert set(backups.root.iterdir()) == before


def test_keeps_current_backup_if_clock_moved_backwards(backups):
    folders = [backups.create(day) for day in range(1, 9)]
    PRUNE(backups.root, TARGET, '1-1')
    assert set(backups.root.iterdir()) == {folders[0], *folders[-4:]}


def test_refuses_linked_backup_root(backups):
    folder = backups.create(1)
    link = backups.home / 'linked-backups'
    link.symlink_to(backups.root, target_is_directory=True)
    with pytest.raises(RuntimeError, match='regular directory'):
        PRUNE(link, TARGET, '1-1')
    assert folder.exists()


@pytest.mark.parametrize('state', ['success', 'changed-commit', 'locked'])
def test_streamed_script_checks_server_commit_and_lock(backups, state):
    project = backups.home / 'mindsphere_new'
    project.mkdir()
    subprocess.run(['git', 'init', '-b', 'main', str(project)], check=True)
    subprocess.run(
        ['git', '-C', str(project), '-c', 'user.name=Test',
         '-c', 'user.email=test@example.invalid', 'commit', '--allow-empty',
         '-m', 'Production'],
        check=True,
    )
    target = subprocess.check_output(
        ['git', '-C', str(project), 'rev-parse', 'HEAD'], text=True,
    ).strip()
    if state == 'changed-commit':
        target = TARGET
    folders = [backups.create(day, target=target) for day in range(1, 9)]
    with (backups.home / '.mindsphere-deploy.lock').open('a') as lock:
        if state == 'locked':
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        result = subprocess.run(
            [sys.executable, '-', target, '8-1'],
            input=SCRIPT.read_text(),
            env=dict(os.environ, HOME=str(backups.home)),
            capture_output=True,
            text=True,
        )
    if state == 'success':
        assert result.returncode == 0, result.stderr
        assert set(backups.root.iterdir()) == set(folders[-5:])
    else:
        assert result.returncode != 0
        assert set(backups.root.iterdir()) == set(folders)
