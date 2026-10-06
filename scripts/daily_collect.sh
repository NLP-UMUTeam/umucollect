#!/usr/bin/env bash
# Run a UMUCollect project (collect -> media -> normalize -> index) and keep a dated log.
#
# Usage:
#   scripts/daily_collect.sh <project.yaml>
#
# Example crontab line (every day at 06:00):
#   0 6 * * * /path/to/umucollect/scripts/daily_collect.sh /path/to/umucollect/projects/bbklive.yaml
#
# - Uses the virtual environment in <repo>/.venv (or $UMUCOLLECT_VENV) and the .env of the repo.
# - The log goes to <paths.base>/logs/daily_collect_<date>.log of the project.
# - Two runs of the same project never overlap: if one is still running, the new one exits.
# - The exit code is the one of `umucollect run` (1 if any source failed), so cron can report it.

set -euo pipefail

if [[ $# -ne 1 ]]; then
  echo "Usage: $0 <project.yaml>" >&2
  exit 2
fi

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
CONFIG="$(realpath "$1")"
VENV="${UMUCOLLECT_VENV:-$REPO_DIR/.venv}"

# Run from the repo so that `umucollect` finds the .env file with the credentials.
cd "$REPO_DIR"

BASE="$("$VENV/bin/python" -c '
import sys
from umucollect.config.loader import load_project_config
print(load_project_config(sys.argv[1]).paths.base)
' "$CONFIG")"

LOG_DIR="$BASE/logs"
mkdir -p "$LOG_DIR"
LOG_FILE="$LOG_DIR/daily_collect_$(date +%Y%m%d_%H%M%S).log"

exec 9>"$LOG_DIR/.daily_collect.lock"
if ! flock -n 9; then
  echo "$(date -Iseconds) another run of $CONFIG is still in progress; skipping" >> "$LOG_FILE"
  exit 0
fi

status=0
{
  echo "=== UMUCollect daily run ==="
  echo "started_at=$(date -Iseconds)"
  echo "config=$CONFIG"
  echo "base=$BASE"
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
    "
    echo
  fi

  echo "exit_code=$status"
  echo "finished_at=$(date -Iseconds)"
} >> "$LOG_FILE" 2>&1

exit "$status"
