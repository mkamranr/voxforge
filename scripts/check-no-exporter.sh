#!/usr/bin/env bash
#
# ADR-017: no OTLP exporter ships.
#
# Spec §9 wants telemetry off until consent. An absent exporter is a stronger
# guarantee than a disabled one and much cheaper to keep true: a setting that
# could transmit has to be verified off on every release, whereas absent code
# has nothing to verify. This is what makes "absent" checkable rather than a
# claim in a document nobody re-reads.
#
# Adding an exporter is a deliberate decision with a consent prompt attached.
# When that day comes, this check is what forces the conversation.
set -euo pipefail

cd "$(dirname "$0")/.."

failed=0

# 1. No exporter package may be declared as a dependency or resolved into the
#    lockfile. The lockfile matters most: a transitive pull is exactly how a
#    transport arrives without anyone deciding to add one.
if grep -nE 'opentelemetry-exporter|opentelemetry\.exporter' \
       pyproject.toml uv.lock services/*/pyproject.toml 2>/dev/null; then
  echo "FAIL  an OpenTelemetry exporter is declared or locked (ADR-017)"
  failed=1
fi

# 2. No source file may import one or name a collector endpoint. Excludes this
#    script and the ADR, which both have to say the words to forbid them.
if grep -rnE 'OTLPSpanExporter|OTLPMetricExporter|OTEL_EXPORTER_OTLP' \
       --include='*.py' --include='*.ts' --include='*.tsx' --include='*.rs' \
       services apps cli 2>/dev/null; then
  echo "FAIL  source references an OTLP exporter (ADR-017)"
  failed=1
fi

if [ "$failed" -ne 0 ]; then
  echo
  echo "If shipping an exporter is genuinely intended, amend ADR-017 first:"
  echo "it records why there is none and what adding one would owe the user."
  exit 1
fi

echo "no-exporter check passed (ADR-017)"
