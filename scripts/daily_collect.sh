#!/usr/bin/env bash
# Run a UMUCollect project and keep a dated log.
#
# Usage:
#   scripts/daily_collect.sh <project.yaml>
#
# Example crontab line, every day at 06:00:
#   0 6 * * * /path/to/umucollect/scripts/daily_collect.sh /path/to/umucollect/projects/project.yaml
#
# Notes:
# - Uses the virtual environment in <repo>/.venv, unless UMUCOLLECT_VENV is set.
# - Runs from the repository root so the project .env file can be loaded.
# - Logs are written to <paths.base>/logs/ for the selected project.
# - A lock file prevents overlapping runs for the same project.
# - The script exits with the same status code as `umucollect run`.

set -euo pipefail

if [[ $# -ne 1 ]]; then
  echo "Usage: $0 <project.yaml>" >&2
  exit 2
fi

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
CONFIG="$(realpath "$1")"
VENV="${UMUCOLLECT_VENV:-$REPO_DIR/.venv}"

if [[ ! -f "$CONFIG" ]]; then
  echo "Project config not found: $CONFIG" >&2
  exit 2
fi

if [[ ! -x "$VENV/bin/python" || ! -x "$VENV/bin/umucollect" ]]; then
  echo "Virtual environment not found or incomplete: $VENV" >&2
  echo "Expected: $VENV/bin/python and $VENV/bin/umucollect" >&2
  exit 2
fi

# Run from the repository root so relative paths and .env resolution are stable.
cd "$REPO_DIR"

BASE="$("$VENV/bin/python" -c '
import sys
from umucollect.config.loader import load_project_config

config = load_project_config(sys.argv[1])
print(config.paths.base)
' "$CONFIG")"

LOG_DIR="$BASE/logs"
mkdir -p "$LOG_DIR"

LOG_FILE="$LOG_DIR/daily_collect_$(date +%Y%m%d_%H%M%S).log"

exec 9>"$LOG_DIR/.daily_collect.lock"
if ! flock -n 9; then
  echo "$(date -Iseconds) another run is still in progress; skipping" >> "$LOG_FILE"
  exit 0
fi

status=0

{
  echo "=== UMUCollect daily run ==="
  echo "started_at=$(date -Iseconds)"
  echo "repo=$REPO_DIR"
  echo "config=$CONFIG"
  echo "base=$BASE"
  echo "venv=$VENV"
  echo "python=$("$VENV/bin/python" --version)"
  echo

  "$VENV/bin/umucollect" run "$CONFIG" || status=$?

  echo

  if command -v sqlite3 >/dev/null && [[ -f "$BASE/db.sqlite" ]]; then
    sqlite3 -header -column "$BASE/db.sqlite" "
      SELECT platform,
             (SELECT COUNT(*) FROM accounts a WHERE a.platform = p.platform) AS accounts,
             COUNT(*) AS posts,
             (SELECT COUNT(*) FROM comments c WHERE c.platform = p.platform) AS comments,
             (SELECT COUNT(*) FROM media m WHERE m.platform = p.platform AND m.status = 'ok') AS files
      FROM posts p
      GROUP BY platform
      ORDER BY platform;
    " || echo "warning: could not generate SQLite summary"

    echo
  fi

  echo "exit_code=$status"
  echo "finished_at=$(date -Iseconds)"
} >> "$LOG_FILE" 2>&1

exit "$status"