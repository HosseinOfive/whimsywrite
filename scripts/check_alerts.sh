#!/usr/bin/env bash
# Run promtool's unit tests over monitoring/alerts.yml, and assert that every
# alert is covered by at least one test in which it FIRES.
#
#   ./scripts/check_alerts.sh
#
# ── WHY THE COVERAGE CHECK IS HALF THE SCRIPT ───────────────────────────────
# A rule that can never fire passes every test that only asserts "these alerts
# fired". The test file says what SHOULD happen; nothing in promtool says
# anything about a rule the test file forgot. So the alert names are read out of
# both files and compared: a rule with no test in which it fires is a failure
# here, which is the only place it would ever be noticed.
#
# `up == 0` is the reason this is not paranoia. It is one of the few rules whose
# expression is valid against a completely empty database, so a typo in the
# metric name of any of the other eight produces a rule that parses, loads,
# evaluates to nothing forever, and looks precisely like a quiet system.
#
# ── NO PROMTOOL ON THE PATH IS THE NORMAL CASE ──────────────────────────────
# Nobody installs Prometheus on a laptop to edit a YAML file, and CI installs
# nothing. So the fallback runs promtool out of THE PINNED IMAGE -- the same
# digest monitoring/prometheus/Dockerfile builds from, read from that file
# rather than written here, so the tests cannot be run against a different
# Prometheus from the one that will evaluate the rules.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
RULES="${HERE}/monitoring/alerts.yml"
TESTS="${HERE}/monitoring/alerts.test.yml"
DOCKERFILE="${HERE}/monitoring/prometheus/Dockerfile"

say()  { printf '%s\n' "$*"; }
die()  { printf 'check_alerts: %s\n' "$*" >&2; exit 1; }

for f in "${RULES}" "${TESTS}" "${DOCKERFILE}"; do
    [[ -f "${f}" ]] || die "no such file: ${f}"
done

# ── 1. how promtool will be run ──────────────────────────────────────────────
if command -v promtool > /dev/null 2>&1; then
    say "promtool: $(promtool --version 2>&1 | head -1)"
    promtool_run() { ( cd "${HERE}/monitoring" && promtool "$@" ); }
else
    IMAGE="$(grep -m1 -oE 'prom/prometheus:[^ ]+@sha256:[0-9a-f]{64}' "${DOCKERFILE}")" \
        || die "could not read the pinned Prometheus image from ${DOCKERFILE}"
    [[ -n "${IMAGE}" ]] || die "the FROM line in ${DOCKERFILE} named no digest"
    say "promtool: from ${IMAGE%@*} (pinned digest, no promtool on PATH)"
    promtool_run() {
        docker run --rm -v "${HERE}/monitoring:/m:ro" -w /m \
            --entrypoint /bin/promtool "${IMAGE}" "$@"
    }
fi

# ── 2. the rules parse ───────────────────────────────────────────────────────
say
say "=== promtool check rules ==="
promtool_run check rules alerts.yml
say "  exit 0"

# ── 3. the unit tests ────────────────────────────────────────────────────────
say
say "=== promtool test rules ==="
promtool_run test rules alerts.test.yml
say "  exit 0"

# ── 4. every alert fires somewhere ───────────────────────────────────────────
# The names in the rules, and the names the tests expect to see FIRING. The
# second list comes from exp_samples, which is the only place an alertname
# appears in the test file, so an alert that is merely mentioned in a comment
# does not count as covered.
say
say "=== coverage ==="
mapfile -t declared < <(grep -oE '^[[:space:]]+- alert: [A-Za-z]+' "${RULES}" \
    | awk '{print $3}' | sort -u)
mapfile -t covered < <(grep -oE 'alertname="[A-Za-z]+"' "${TESTS}" \
    | sed 's/alertname="//; s/"//' | sort -u)

(( ${#declared[@]} > 0 )) || die "no alerts found in ${RULES}"

missing=()
for name in "${declared[@]}"; do
    found="no"
    for seen in "${covered[@]}"; do
        [[ "${name}" == "${seen}" ]] && { found="yes"; break; }
    done
    [[ "${found}" == "yes" ]] || missing+=("${name}")
done

printf '  %d alerts declared, %d named in a test as firing\n' \
    "${#declared[@]}" "${#covered[@]}"
if (( ${#missing[@]} > 0 )); then
    say "  NOT COVERED: ${missing[*]}"
    die "each of those rules can be deleted, or its metric renamed, with every
     test still passing. Add a case in which it fires."
fi

# And the other direction: a test naming an alert that no longer exists is a
# test asserting something about nothing, which passes once the rule is gone.
stale=()
for seen in "${covered[@]}"; do
    found="no"
    for name in "${declared[@]}"; do
        [[ "${name}" == "${seen}" ]] && { found="yes"; break; }
    done
    [[ "${found}" == "yes" ]] || stale+=("${seen}")
done
if (( ${#stale[@]} > 0 )); then
    say "  NOT DECLARED: ${stale[*]}"
    die "the tests name alerts that are not in ${RULES}."
fi

say "  every alert fires in at least one test"
say
say "=== alerts: rules parse, ${#declared[@]} covered, tests pass ==="
