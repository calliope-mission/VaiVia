#!/usr/bin/env bash
# The laptop stage's nightly backup (docs/plans/deploy.md L3): infra/backup.sh
# with the laptop overlay and the two env files in the repo root, logged to
# $BACKUP_DIR/backup.log. Windows Task Scheduler runs it through Git Bash
# (docs/deploy.md section 2, "Backups"); by hand from anywhere:
#
#   bash infra/laptop-backup.sh
#
# Docker Desktop and the local Supabase must be up, as for the site itself.

set -euo pipefail
# rclone.exe lives in ~/bin; Task Scheduler's bash does not always put it on PATH.
export PATH="$HOME/bin:$PATH"

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO"

log_dir="$(grep -E '^BACKUP_DIR=' prod.env | tail -n1 | cut -d= -f2- | tr -d '\r')"
log_dir="${log_dir:-$REPO/backups}"
mkdir -p "$log_dir"

{
  echo "== $(date -u +%Y-%m-%dT%H:%M:%SZ) backup start"
  VAIVIA_HOME="$REPO" COMPOSE_DIR=infra COMPOSE_OVERLAY=infra/compose.laptop.yml \
    VAIVIA_ENV_FILE="$REPO/prod.env" \
    BACKUP_ENV_FILE="$([ -f "$REPO/backup.env" ] && echo "$REPO/backup.env")" \
    bash infra/backup.sh
  echo "== $(date -u +%Y-%m-%dT%H:%M:%SZ) backup done"
} >> "$log_dir/backup.log" 2>&1
