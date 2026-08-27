#!/usr/bin/env bash
#
# Two CSS disciplines that cannot be maintained by review alone.
#
# 1. RTL safety (spec §9). Component styles must use logical properties, so
#    that Arabic is a data change rather than a stylesheet fork. One
#    `margin-left` is enough to break a layout in a language the reviewer
#    cannot read.
#
# 2. Token layering (ADR-006). Components reference the semantic layer only.
#    A component reaching for --blue-500 instead of --accent has silently opted
#    out of theming, and it will look wrong in exactly one of the two themes.
#
# Deliberately a grep rather than stylelint: two rules do not justify twenty
# packages. If CSS linting needs grow past this, adopt stylelint and delete
# this file.
#
set -uo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_ROOT"

status=0

# Note: --others --exclude-standard includes files that are new and not yet
# staged. Without it a contributor adding a file and running this before
# `git add` gets a pass that means nothing.

# Physical properties with a logical equivalent. `right:`/`left:` are matched
# only as standalone properties so `inset-inline-start` is untouched.
PHYSICAL='(^|[[:space:];{])(margin-(left|right)|padding-(left|right)|border-(left|right)(-[a-z]+)*|(left|right)|width|height|min-width|min-height|max-width|max-height)[[:space:]]*:'

# Colour ramps from the primitive layer. Scale tokens (--space-*, --text-*,
# --radius-*, --dur-*) are consumed by components and are not matched.
PRIMITIVE_COLOR='var\(--(neutral|blue|red|green|amber)-[0-9]+\)'

while IFS= read -r file; do
  [ -f "$file" ] || continue

  # Strip comments so an explanatory comment does not trip the check.
  body="$(sed 's|/\*.*\*/||g' "$file")"

  if hits="$(printf '%s\n' "$body" | grep -nE "$PHYSICAL")"; then
    printf 'FAIL  %s: physical property; use the logical equivalent (spec §9)\n' "$file"
    printf '        %s\n' "$hits"
    status=1
  fi

  if hits="$(printf '%s\n' "$body" | grep -nE "$PRIMITIVE_COLOR")"; then
    printf 'FAIL  %s: primitive colour token; use the semantic layer (ADR-006)\n' "$file"
    printf '        %s\n' "$hits"
    status=1
  fi
done < <(git ls-files --cached --others --exclude-standard '*.module.css')

if [ "$status" -eq 0 ]; then
  count=$(git ls-files --cached --others --exclude-standard '*.module.css' | sort -u | wc -l | tr -d ' ')
  echo "css check passed (${count} module(s): logical properties, semantic tokens)"
fi
exit "$status"
