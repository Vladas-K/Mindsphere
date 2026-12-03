"""Keep five deployment backups; run only after successful deployment and HTTPS."""

import fcntl
import os
import re
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path

KEEP = 5
SHA = re.compile(r'[0-9a-f]{40}')
RUN = re.compile(r'[0-9]+-[0-9]+')
BACKUP_NAME = re.compile(
    r'(?P<date>[0-9]{8}T[0-9]{6}Z)-(?P<run>[0-9]+-[0-9]+)\.[A-Za-z0-9]{6}'
)
BACKUP_FILES = {'db.sqlite3', 'previous-commit.txt', 'target-commit.txt'}


def backup_metadata(directory):
    """Recognize only plain deployment folders containing the expected files."""
    match = BACKUP_NAME.fullmatch(directory.name)
    if not match or directory.is_symlink() or not directory.is_dir():
        return None
    try:
        timestamp = datetime.strptime(match['date'], '%Y%m%dT%H%M%SZ')
        if {path.name for path in directory.iterdir()} != BACKUP_FILES:
            return None
        for name in BACKUP_FILES:
            path = directory / name
            if path.is_symlink() or not path.is_file():
                return None
        for name in ('previous-commit.txt', 'target-commit.txt'):
            path = directory / name
            if path.stat().st_size not in (40, 41):
                return None
            if not SHA.fullmatch(path.read_text(encoding='ascii').strip()):
                return None
        with (directory / 'db.sqlite3').open('rb') as database:
            if database.read(16) != b'SQLite format 3\x00':
                return None
    except (ValueError, UnicodeError):
        return None
    target = (directory / 'target-commit.txt').read_text(encoding='ascii').strip()
    return timestamp, match['run'], target


def prune_backups(root, target, run):
    """Validate the entire deletion plan before removing any backup folders."""
    if root.is_symlink() or not root.is_dir():
        raise RuntimeError('Backup root must be an existing regular directory.')
    recognized = []
    for path in root.iterdir():
        metadata = backup_metadata(path)
        if metadata is not None:
            recognized.append((metadata[0], path.name, path, metadata[1:]))
        else:
            print(f'Skipped unrecognized backup: {path.name}')
    recognized.sort(reverse=True)
    current = [item[2] for item in recognized if item[3] == (run, target)]
    if len(current) != 1:
        raise RuntimeError('Expected exactly one backup for this deployment.')
    # Keep this deployment's backup even if the server clock moved backwards.
    newest_others = [item[2] for item in recognized if item[2] != current[0]]
    keep = {current[0], *newest_others[:KEEP - 1]}
    obsolete = [item[2] for item in recognized if item[2] not in keep]
    for path in obsolete:
        shutil.rmtree(path)
        print(f'Removed old CI/CD backup: {path.name}')
    print(f'CI/CD backups retained: {len(keep)}; removed: {len(obsolete)}.')


def main():
    target, run = sys.argv[1:]
    if not SHA.fullmatch(target) or not RUN.fullmatch(run):
        raise ValueError('Expected a full commit SHA and workflow run ID/attempt.')
    os.umask(0o077)
    home = Path.home()
    with (home / '.mindsphere-deploy.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        actual = subprocess.check_output(
            ['git', '-C', str(home / 'mindsphere_new'), 'rev-parse', 'HEAD'],
            text=True,
        ).strip()
        if actual != target:
            raise RuntimeError('Production commit changed; no backups removed.')
        prune_backups(home / 'mindsphere_backups', target, run)


if __name__ == '__main__':
    main()
