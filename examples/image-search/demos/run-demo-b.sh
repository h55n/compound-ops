#!/bin/sh
# Demo B — evidence-driven diagnosis of a fabricated fault.
# Fault: vector-search stopped + port-conflict error in its log.
# Loop shown: deploy -> fabricate fault -> diagnose (evidence bundle) ->
# report with log-tail evidence; exit code 1 = failing signals found.
set -e
cd "$(dirname "$0")/.."
. demos/lib.sh

step() { printf '\n=== %s ===\n' "$1"; }
cops() { $COPS "$@"; }
run() { printf '$ compoundops %s\n' "$*"; cops "$@"; }
expect_fail() {
  printf '$ compoundops %s\n' "$*"
  if cops "$@"; then echo "UNEXPECTED: expected failing signals"; return 1
  else echo "(exit $? as expected: failing signals found)"; fi
}

step "0. healthy deployment"
./scripts/reset.sh
./scripts/provision.sh
run deploy --env test --mode apply

step "1. fabricate the fault: vector-search stopped, port conflict logged"
rm state/services/vector-search.up
echo "$(date '+%F %T') ERROR vector-search: cannot bind port 8443: address already in use" >> logs/vector-search.log
echo "fault injected"

step "2. diagnose from evidence (read-only)"
expect_fail diagnose --env test --service vector-search --symptom "vector-search not responding"

step "3. evidence report (what the agent reasons over)"
LATEST=$(ls -t .ops/runs | head -1)
sed -n '1,45p' ".ops/runs/$LATEST/evidence/diagnose-report.md"

printf '\nDemo B complete. The report carries the failing probe AND the\n'
printf 'port-conflict log line as evidence — hypothesis work is the agent job.\n'
