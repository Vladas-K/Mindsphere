#!/usr/bin/env bash
# Streamed over SSH from the same commit that passed the CI job.
set -Eeuo pipefail
umask 077

target=${1:?Expected a full commit SHA}
run=${2:?Expected a workflow run ID and attempt}
[[ "$target" =~ ^[0-9a-f]{40}$ ]]
[[ "$run" =~ ^[0-9]+-[0-9]+$ ]]

phase=preflight
previous=unknown
backup_dir=not-created
trap 'status=$?; printf "Deployment failed during %s (exit %s). Previous commit: %s. Backup: %s. No automatic rollback performed.\n" "$phase" "$status" "$previous" "$backup_dir" >&2; exit "$status"' ERR

cd "$HOME/mindsphere_new"
exec 9> "$HOME/.mindsphere-deploy.lock"
flock -n 9 || { echo 'Another deployment holds the server lock.' >&2; exit 1; }

test "$(git branch --show-current)" = main
test -z "$(git status --porcelain --untracked-files=no)"
test -f sphere/db.sqlite3
test -d sphere/media
test -d tmp
test -x venv/bin/python3.12
previous=$(git rev-parse HEAD)
printf 'Previous commit: %s\nTarget commit: %s\n' "$previous" "$target"

phase=fetch
git fetch --no-tags https://github.com/Vladas-K/Mindsphere.git refs/heads/main
git cat-file -e "$target^{commit}"
# Only allow commits from main and forward updates of the existing server.
git merge-base --is-ancestor "$target" FETCH_HEAD
git merge-base --is-ancestor "$previous" "$target"

# A future commit must never start tracking server-owned data or runtime files.
while IFS= read -r path; do
    case "$path" in
        .env|.env/*|venv|venv/*|public|public/*|public_html|public_html/*|tmp|tmp/*|sphere/db.sqlite3|sphere/db.sqlite3-*|sphere/media|sphere/media/*|DEVELOPMENT.md)
            printf 'Refusing to overwrite server-owned path: %s\n' "$path" >&2
            exit 1
            ;;
    esac
done < <(git ls-tree -r --name-only "$target")

phase=backup
backup_root="$HOME/mindsphere_backups"
test ! -L "$backup_root"
mkdir -p "$backup_root"
chmod 700 "$backup_root"
backup_dir=$(mktemp -d "$backup_root/$(date -u +%Y%m%dT%H%M%SZ)-$run.XXXXXX")
printf '%s\n' "$previous" > "$backup_dir/previous-commit.txt"
printf '%s\n' "$target" > "$backup_dir/target-commit.txt"
venv/bin/python3.12 - "$PWD/sphere/db.sqlite3" "$backup_dir/db.sqlite3" <<'PY'
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

source = Path(sys.argv[1]).resolve().as_uri() + '?mode=ro'
with closing(sqlite3.connect(source, uri=True, timeout=30)) as database:
    with closing(sqlite3.connect(sys.argv[2])) as backup:
        database.backup(backup)
        result = backup.execute('PRAGMA quick_check').fetchall()
        if result != [('ok',)]:
            raise RuntimeError(f'Backup integrity check failed: {result}')
print('SQLite backup created and checked.')
PY
printf 'Backup directory: %s\n' "$backup_dir"

phase=update-code
git merge --ff-only "$target"
test "$(git rev-parse HEAD)" = "$target"

phase=dependencies
# A retry may find code already updated but dependencies only partly installed.
if [[ "$previous" == "$target" ]] || ! git diff --quiet "$previous" "$target" -- requirements.txt; then
    venv/bin/python3.12 -m pip install -r requirements.txt
fi
venv/bin/python3.12 -m pip check

phase=django-checks
venv/bin/python3.12 sphere/manage.py check --settings=config.production
venv/bin/python3.12 sphere/manage.py makemigrations --check --dry-run --settings=config.production

phase=migrations
venv/bin/python3.12 sphere/manage.py migrate --noinput --settings=config.production

phase=static
venv/bin/python3.12 sphere/manage.py collectstatic --noinput --settings=config.production

phase=restart
touch tmp/restart.txt
printf 'Deployed commit: %s\nBackup retained at: %s\n' "$target" "$backup_dir"
