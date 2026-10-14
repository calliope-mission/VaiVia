#!/usr/bin/env bash
# Nightly backup of what cannot be regenerated (docs/plan.md, "Backups"):
#   - PostGIS: the network, places, curated routes — everything the pipeline
#     and the agent improve. The value of the product.
#   - Supabase `public`: conversations, ledger, quotas, favorites, feedback.
#     Plus `auth` when Supabase is the LOCAL stack (the laptop stage): there the
#     accounts are ours, not a hosted project's.
#   - Saved routes' documents (users kept them).
#   - Neo4j, when BACKUP_NEO4J=true (the laptop stage, owner's call
#     2026-10-13). It is rebuildable from PostGIS, but a dump restores in
#     minutes. Community can only dump a STOPPED database, so Neo4j is down for
#     the dump and chat answers fail for that minute.
# The packs are rebuilt from PostGIS, so they are not here.
#
#   backup.sh                     cron on the server, nightly (D5)
#   laptop: Task Scheduler, docs/deploy.md section 2 ("Backups")
#
# Writes to $BACKUP_DIR/<UTC stamp>/ (default $VAIVIA_HOME/backups), keeps the
# newest $KEEP, and — when RCLONE_REMOTE is set (an rclone remote pointing at
# R2, e.g. r2:vaivia-backups) — copies the new set off the box and deletes
# remote sets older than $REMOTE_KEEP_DAYS (default 14). BACKUP_ENV_FILE, when set, is
# loaded first: the rclone R2 credentials live there, not in the env file the
# services read.

set -euo pipefail
# Git Bash on Windows rewrites arguments that look like paths (/backups);
# docker must receive them as written.
export MSYS_NO_PATHCONV=1

HOME_DIR="${VAIVIA_HOME:-/srv/vaivia}"
ENV_FILE="${VAIVIA_ENV_FILE:-$HOME_DIR/.env}"
COMPOSE_DIR="${COMPOSE_DIR:-$HOME_DIR}"
KEEP="${KEEP:-14}"

if [ -n "${BACKUP_ENV_FILE:-}" ]; then
  set -a
  # shellcheck disable=SC1090
  . "$BACKUP_ENV_FILE"
  set +a
fi

value() {
  grep -E "^$1=" "$ENV_FILE" | tail -n1 | cut -d= -f2- | sed -e 's/[[:space:]]#.*$//' -e 's/^"//' -e 's/"$//' -e 's/\r$//' || true
}

# A host path docker can bind-mount (Windows needs C:\..., not /c/...).
host_path() {
  if command -v cygpath >/dev/null 2>&1; then cygpath -w "$1"; else printf '%s' "$1"; fi
}

BASE="${BACKUP_DIR:-$(value BACKUP_DIR)}"; BASE="${BASE:-$HOME_DIR/backups}"
STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
# Written under a dot-name and renamed only when every dump is in: a failed
# run leaves no half set that would count among the $KEEP (and the glob
# below skips dot-names, so leftovers from a crash are never "a set").
FINAL="$BASE/$STAMP"
OUT="$BASE/.$STAMP.partial"
mkdir -p "$OUT"

# COMPOSE_OVERLAY: one more compose file on top (infra/compose.laptop.yml).
# Paths through host_path: with MSYS_NO_PATHCONV set, docker would otherwise
# get /c/... on Windows.
compose() {
  docker compose \
    -f "$(host_path "$COMPOSE_DIR/docker-compose.yml")" \
    -f "$(host_path "$COMPOSE_DIR/compose.prod.yml")" \
    ${COMPOSE_OVERLAY:+-f "$(host_path "$COMPOSE_OVERLAY")"} \
    --env-file "$(host_path "$ENV_FILE")" "$@"
}

# PostGIS, from inside its own container: no client on the host, no port.
user="$(value POSTGIS_USER)"; user="${user:-vaivia}"
db="$(value POSTGIS_DB)"; db="${db:-vaivia_geo}"
compose exec -T postgis pg_dump -U "$user" -d "$db" -Fc > "$OUT/postgis.dump"

# Supabase, with a client matching its server (17). Hosted: through the
# pooler, schema `public` only (auth.users is Supabase's, docs/plan.md,
# Backups). Local stack: on its Docker network, `public` AND `auth`.
network="$(value SUPABASE_DOCKER_NETWORK)"
if [ -n "$network" ]; then
  docker run --rm --network "$network" -e PGURL="$(value DATABASE_URL)" postgres:17-alpine \
    sh -c 'pg_dump "$PGURL" --schema=public --schema=auth --no-owner -Fc' > "$OUT/supabase.dump"
else
  docker run --rm -e PGURL="$(value DATABASE_URL)" postgres:17-alpine \
    sh -c 'pg_dump "$PGURL" --schema=public --no-owner -Fc' > "$OUT/supabase-public.dump"
fi

docs="$(value DOCUMENTS_HOST_DIR)"; docs="${docs:-$HOME_DIR/data/documents}"
if [ -d "$docs" ]; then
  # To stdout: GNU tar reads "host:path" as remote, which a Windows path looks like.
  tar -czf - -C "$docs" . > "$OUT/documents.tar.gz"
fi

# Neo4j last: everything above is taken while it still serves. The trap starts
# it again whatever happens to the dump.
if [ "${BACKUP_NEO4J:-$(value BACKUP_NEO4J)}" = true ]; then
  trap 'compose start neo4j >/dev/null 2>&1 || true' EXIT
  compose stop neo4j
  # As the image's neo4j user (7474), so nothing in /data becomes root's; no
  # entrypoint, so the plugin setup does not run for a one-off command.
  compose run --rm --no-deps --user 7474:7474 --entrypoint neo4j-admin \
    -v "$(host_path "$OUT"):/backups" \
    neo4j database dump neo4j --to-path=/backups
  compose start neo4j
  trap - EXIT
fi

# A dump that wrote nothing is a failed backup, not an empty database.
for f in "$OUT"/*.dump; do
  [ -s "$f" ] || { echo "backup: $f is empty" >&2; exit 1; }
done
mv "$OUT" "$FINAL"
OUT="$FINAL"
ls -l "$OUT"
# Partial sets from earlier failed runs.
rm -rf "$BASE"/.*.partial

# Keep the newest $KEEP sets.
ls -1d "$BASE"/*/ 2>/dev/null | sort | head -n -"$KEEP" | xargs -r rm -rf

remote="${RCLONE_REMOTE:-$(value RCLONE_REMOTE)}"
if [ -n "$remote" ]; then
  rclone copy "$OUT" "$remote/$STAMP"
  echo "copied off the box to $remote/$STAMP"
  # ~300 MB a set on the laptop: 14 days stay inside R2's free 10 GB.
  keep_days="${REMOTE_KEEP_DAYS:-$(value REMOTE_KEEP_DAYS)}"
  rclone delete --min-age "${keep_days:-14}d" "$remote"
  rclone rmdirs --leave-root "$remote" 2>/dev/null || true
fi
