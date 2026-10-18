#!/usr/bin/env bash
# The project's checks, run locally (GitHub Actions is off, owner's call
# 2026-10-18). The same commands the CI workflow ran, per area:
#
#   bash infra/check.sh                 areas changed since origin/develop, full
#   bash infra/check.sh --quick         lint and format only (the pre-commit hook)
#   bash infra/check.sh --all           every area, full
#   bash infra/check.sh backend gateway the named areas, full
#
# Areas: backend, pipeline (with shared/routes), gateway, frontend.
# The hooks in .githooks/ call it; turn them on once per clone:
#   git config core.hooksPath .githooks

set -uo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO"

mode=full
areas=()
for arg in "$@"; do
  case "$arg" in
    --quick) mode=quick ;;
    --all) areas=(backend pipeline gateway frontend) ;;
    --files-from=*) files_from="${arg#--files-from=}" ;;
    backend | pipeline | gateway | frontend) areas+=("$arg") ;;
    *) echo "check: unknown argument $arg" >&2; exit 2 ;;
  esac
done

# Which areas a list of paths touches.
areas_of() {
  local touched=""
  while IFS= read -r path; do
    case "$path" in
      backend/*) touched+=" backend" ;;
      pipeline/* | shared/*) touched+=" pipeline" ;;
      gateway/*) touched+=" gateway" ;;
      frontend/*) touched+=" frontend" ;;
    esac
  done
  [ -n "$touched" ] && printf '%s\n' $touched | sort -u
}

if [ ${#areas[@]} -eq 0 ]; then
  if [ -n "${files_from:-}" ]; then
    changed="$(cat "$files_from")"
  else
    base="$(git merge-base HEAD origin/develop 2>/dev/null || echo HEAD)"
    changed="$( { git diff --name-only "$base"; git ls-files --others --exclude-standard; } )"
  fi
  # shared/routes is also the backend's path dependency.
  if printf '%s\n' "$changed" | grep -q '^shared/'; then
    changed+=$'\nbackend/'
  fi
  mapfile -t areas < <(printf '%s\n' "$changed" | areas_of)
fi

if [ ${#areas[@]} -eq 0 ]; then
  echo "check: no backend, pipeline, gateway or frontend changes"
  exit 0
fi

failed=()
run() {
  local area="$1"; shift
  echo "--- $area: $*"
  if ! (cd "$REPO/$area" && "$@"); then
    failed+=("$area: $*")
  fi
}

for area in "${areas[@]}"; do
  case "$area" in
    backend)
      run backend uv run ruff check .
      run backend uv run black --check -q .
      [ "$mode" = full ] && run backend uv run pytest tests/ -q
      ;;
    pipeline)
      run pipeline uv run ruff check . ../shared/routes
      run pipeline uv run black --check -q . ../shared/routes
      if [ "$mode" = full ]; then
        run pipeline uv run pytest tests/ -q
        run pipeline uv run pytest ../shared/routes/tests -q
      fi
      ;;
    gateway)
      run gateway npm run -s lint
      run gateway npm run -s typecheck
      [ "$mode" = full ] && run gateway npm test --silent
      ;;
    frontend)
      run frontend npm run -s typecheck
      if [ "$mode" = full ]; then
        run frontend npm test --silent
        # next build type-checks the whole app and is what Pages runs.
        run frontend npm run -s build
      fi
      ;;
  esac
done

if [ ${#failed[@]} -gt 0 ]; then
  echo
  echo "check: FAILED"
  printf '  %s\n' "${failed[@]}"
  exit 1
fi
echo
echo "check: OK (${areas[*]}, $mode)"
