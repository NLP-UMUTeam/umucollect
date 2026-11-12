#!/usr/bin/env bash
# Run a UMUCollect project (as cron does) and keep a dated log.
#
# Usage:
#   scripts/umucollect-cronjob.sh <project.yaml> [--schedule <name>]
#
# The crontab lines are written by `umucollect cron install <project.yaml>` from `schedules:` in
# the YAML. By hand, e.g. every day at 06:00:
#   0 6 * * * /path/to/umucollect/scripts/umucollect-cronjob.sh /path/to/umucollect/projects/project.yaml
#
# Notes:
# - Uses the virtual environment in <repo>/.venv, unless UMUCOLLECT_VENV is set.
# - Runs from the repository root so the project .env file can be loaded.
# - Logs are written to <paths.base>/logs/umucollect-cronjob_<date>.log (older ones, from when
#   the script was daily_collect.sh, are daily_collect_<date>.log).
# - `--schedule <name>`: collect only the sources of that schedule (`schedules:` in the YAML);
#   this is how the lines written by `umucollect cron install` call it.
# - A lock file prevents overlapping runs for the same project: a run waits (up to 2 hours)
#   for the previous one to finish, e.g. when two schedules start at the same time.
# - After the run, `umucollect stats` writes a summary of the project to the log and to
#   <paths.rrss>/stats/ (stats.txt, stats.json, stats.csv; paths.rrss is paths.base unless the
#   YAML says otherwise), overwritten every run so a web page can link to it.
# - The script exits with the same status code as `umucollect run`.

set -euo pipefail

RUN_ARGS=()
if [[ $# -eq 3 && "$2" == "--schedule" ]]; then
  RUN_ARGS=(--schedule "$3")
elif [[ $# -ne 1 ]]; then
  echo "Usage: $0 <project.yaml> [--schedule <name>]" >&2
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

# paths.base (logs/ and the lock) and paths.rrss (stats/; the same folder unless the YAML says so).
PATHS="$("$VENV/bin/python" -c '
import sys
from umucollect.config.loader import load_project_config
from umucollect.config.paths import rrss_dir

config = load_project_config(sys.argv[1])
print(config.paths.base)
print(rrss_dir(config))
' "$CONFIG")"
BASE="${PATHS%%$'\n'*}"
RRSS="${PATHS#*$'\n'}"

LOG_DIR="$BASE/logs"
mkdir -p "$LOG_DIR"

LOG_FILE="$LOG_DIR/umucollect-cronjob_$(date +%Y%m%d_%H%M%S).log"

exec 9>"$LOG_DIR/.umucollect-cronjob.lock"
if ! flock -w 7200 9; then
  echo "$(date -Iseconds) another run has been in progress for 2 hours; skipping" >> "$LOG_FILE"
  exit 0
fi

STATS_DIR="$RRSS/stats"
mkdir -p "$STATS_DIR"

# Write `umucollect stats` in a format to a file, replacing it only if it succeeds, so a web page
# linked to <base>/stats/ never sees a half-written file.
write_stats() {
  local format="$1" target="$2"
  COLUMNS=160 "$VENV/bin/umucollect" stats "$CONFIG" --format "$format" > "$target.tmp" \
    && mv "$target.tmp" "$target" \
    || { rm -f "$target.tmp"; return 1; }
}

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

  "$VENV/bin/umucollect" run "$CONFIG" "${RUN_ARGS[@]}" || status=$?

  echo

  # Summary of the project after this run: totals, new items, coverage, cost and last run.
  # Written to the log and, overwritten every run, to <rrss>/stats/ (stats.txt, .json, .csv).
  if write_stats table "$STATS_DIR/stats.txt"; then
    cat "$STATS_DIR/stats.txt"
  else
    echo "warning: could not generate the stats summary"
  fi
  write_stats json "$STATS_DIR/stats.json" || echo "warning: could not write stats.json"
  write_stats csv "$STATS_DIR/stats.csv" || echo "warning: could not write stats.csv"
  echo

  echo "exit_code=$status"
  echo "finished_at=$(date -Iseconds)"
} >> "$LOG_FILE" 2>&1

exit "$status"