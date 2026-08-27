#!/usr/bin/env bash
#
# Spec rule 4: no source file over 400 lines. Splitting a module is cheap while
# it is 401 lines and expensive at 1200, so this is enforced rather than asked.
#
# Spec rule 9: no audio fixture over 1 MB.
#
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_ROOT"

MAX_LINES=400
MAX_FIXTURE_BYTES=$((1024 * 1024))
status=0

# Note: --others --exclude-standard includes files that are new and not yet
# staged. Without it a contributor adding a file and running this before
# `git add` gets a pass that means nothing.

# Only files git tracks -- generated code and vendored deps are not ours.
while IFS= read -r file; do
  # Tracked but absent: a deletion that is not staged yet. Not this check's
  # business to complain about.
  [ -f "$file" ] || continue
  case "$file" in
    *.py|*.rs|*.ts|*.tsx|*.js|*.jsx|*.css) ;;
    *) continue ;;
  esac
  lines=$(wc -l < "$file" | tr -d ' ')
  if [ "$lines" -gt "$MAX_LINES" ]; then
    printf 'FAIL  %s: %s lines (limit %s)\n' "$file" "$lines" "$MAX_LINES"
    status=1
  fi
done < <(git ls-files --cached --others --exclude-standard)

while IFS= read -r file; do
  [ -f "$file" ] || continue
  bytes=$(wc -c < "$file" | tr -d ' ')
  if [ "$bytes" -gt "$MAX_FIXTURE_BYTES" ]; then
    printf 'FAIL  %s: %s bytes (fixture limit %s)\n' "$file" "$bytes" "$MAX_FIXTURE_BYTES"
    status=1
  fi
done < <(git ls-files --cached --others --exclude-standard 'tests/fixtures/*')

if [ "$status" -eq 0 ]; then
  echo "file-size check passed (limit ${MAX_LINES} lines, fixtures ${MAX_FIXTURE_BYTES} bytes)"
fi
exit "$status"
