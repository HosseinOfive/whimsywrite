#!/usr/bin/env bash
# Assert that a faked end-to-end run bought nothing -- and that it ran.
#
#   ./scripts/check_no_real_spend.sh
#
# Scrapes the three MCP tool servers, which are the only layer that can hold an
# OpenAI key (check_deploy_compose.py rule 8 enforces that), and asserts:
#
#   1. every sf2_llm_cost_usd_total series is 0
#   2. sf2_fake_llm_calls_total is NON-ZERO somewhere
#
# The second assertion is the important one, and it is here because of what
# Phase 9 step 1 got wrong. That step reported "0 cost on the faked one", which
# was never measured, only assumed -- while narrative-director's lore planner
# bought gpt-4o-mini completions from a layer above the metrics. "Cost is zero"
# is trivially true of a scrape that failed, of a service that was never
# started, and of a suite that never played a turn. Only "cost is zero AND the
# fake was exercised" says anything.
#
# audio-tools deliberately has no sf2_llm_cost_usd_total series: its spend is
# sf2_tts_cost_usd_estimated_total, because the speech API returns no usage
# object and the figure is derived from character count. Its absence here is
# correct, which is why each endpoint is checked for ANY sf2_ metric first --
# an empty scrape must not read as a clean one.
set -uo pipefail

declare -A ENDPOINTS=(
    [story-tools]="http://localhost:9001/metrics"
    [knowledge-tools]="http://localhost:9002/metrics"
    [audio-tools]="http://localhost:9004/metrics"
)

COST_METRIC="sf2_llm_cost_usd_total"
FAKE_METRIC="sf2_fake_llm_calls_total"

declare -a FAILURES=()
FAKE_CALLS_TOTAL=0
COST_SERIES_SEEN=0

for name in "${!ENDPOINTS[@]}"; do
    url="${ENDPOINTS[$name]}"
    body="$(curl -sf --max-time 10 "${url}" 2>/dev/null)" || {
        FAILURES+=("${name}: ${url} did not answer")
        continue
    }
    if ! grep -q '^sf2_' <<<"${body}"; then
        FAILURES+=("${name}: answered, but exposes no sf2_ metrics at all -- a scrape this empty must not read as 'no spend'")
        continue
    fi

    # 1. No cost, anywhere, under any label.
    while IFS= read -r line; do
        COST_SERIES_SEEN=$((COST_SERIES_SEEN + 1))
        value="${line##* }"
        # Prometheus writes floats; compare numerically rather than as strings,
        # so "0.0", "0" and "0.000000" all count as zero and 1e-07 does not.
        if ! awk -v v="${value}" 'BEGIN { exit (v + 0 == 0) ? 0 : 1 }'; then
            FAILURES+=("${name}: ${line}  -- REAL SPEND on a run advertised as free")
        fi
    done < <(grep "^${COST_METRIC}{" <<<"${body}" || true)

    # 2. Count the fake.
    while IFS= read -r line; do
        value="${line##* }"
        FAKE_CALLS_TOTAL="$(awk -v a="${FAKE_CALLS_TOTAL}" -v b="${value}" 'BEGIN { print a + b }')"
    done < <(grep "^${FAKE_METRIC}{" <<<"${body}" || true)
done

if [[ "${COST_SERIES_SEEN}" -eq 0 ]]; then
    FAILURES+=("no ${COST_METRIC} series found on any tool server; the metric may have been renamed, in which case this check has been asserting nothing")
fi

if awk -v v="${FAKE_CALLS_TOTAL}" 'BEGIN { exit (v + 0 == 0) ? 0 : 1 }'; then
    FAILURES+=("${FAKE_METRIC} is 0 across all three servers: the suite never reached the faked layer, so '0 cost' here means 'nothing happened', not 'nothing was bought'")
fi

if [[ "${#FAILURES[@]}" -gt 0 ]]; then
    echo
    echo "  ${#FAILURES[@]} problem(s)"
    echo
    for f in "${FAILURES[@]}"; do
        echo "  FAIL  ${f}"
    done
    echo
    exit 1
fi

printf '  PASS  %s series: %s, all zero. %s: %s fake calls.\n' \
    "${COST_METRIC}" "${COST_SERIES_SEEN}" "${FAKE_METRIC}" "${FAKE_CALLS_TOTAL}"
