#!/usr/bin/env bash
set -euo pipefail

cd /home/pepe/umucollect

export PATH="/home/pepe/umucollect/.venv/bin:$PATH"

LOG_DIR="/data/pepe/umucollect/umu/logs"
mkdir -p "$LOG_DIR"

RUN_DATE="$(date -Iseconds)"
LOG_FILE="$LOG_DIR/daily_collect_$(date +%Y%m%d_%H%M%S).log"

{
  echo "=== UMUCollect daily run ==="
  echo "started_at=$RUN_DATE"
  echo "pwd=$(pwd)"
  echo "python=$(which python)"
  echo "umucollect=$(which umucollect)"
  echo

  umucollect collect examples/project.example.yaml
  echo

  umucollect normalize examples/project.example.yaml
  echo

  umucollect index examples/project.example.yaml
  echo

  sqlite3 -header -column /data/pepe/umucollect/umu/db.sqlite "
  SELECT platform, source_id, type, COUNT(*) AS n
  FROM items
  GROUP BY platform, source_id, type
  ORDER BY platform, source_id, type;
  "

  echo
  echo "finished_at=$(date -Iseconds)"
} >> "$LOG_FILE" 2>&1