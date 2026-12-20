#!/usr/bin/env bash
# The spend-cap module is duplicated across two Docker build contexts that have
# no shared parent (./gateway and ./mcp_servers/audio_tools), so it cannot be
# imported from one place. This asserts the copies have not drifted.
#
# Only the metrics import may differ: the gateway imports from `gateway.metrics`
# (a package), audio-tools from `metrics` (a flat module in its own context).
# Everything else -- the Lua script, the key format, the TTL, the day boundary,
# the fail-closed behaviour -- must be identical, because two services that
# disagree about what "today" means would silently keep two different counters.
set -uo pipefail

A=gateway/services/spend_caps.py
B=mcp_servers/audio_tools/spend_caps.py
ALLOWED_DIFFS=1   # exactly the metrics import line

norm() { grep -vE '^from (gateway\.)?metrics import ' "$1"; }

if ! diff -q <(norm "$A") <(norm "$B") > /dev/null; then
    echo "FAIL  $A and $B have drifted:"
    diff <(norm "$A") <(norm "$B") | sed 's/^/      /'
    exit 1
fi

# The one permitted difference must actually BE the metrics import, not a line
# that happens to be missing from one file.
for f in "$A" "$B"; do
    if [[ $(grep -cE '^from (gateway\.)?metrics import CAP_REFUSALS, CAP_USED$' "$f") -ne $ALLOWED_DIFFS ]]; then
        echo "FAIL  $f does not import CAP_REFUSALS and CAP_USED exactly once"
        exit 1
    fi
done

echo "PASS  spend_caps.py twins are identical apart from the metrics import"
