#!/usr/bin/env bash
# Refuse an S3 lifecycle configuration that AWS would refuse, or that would
# delete something this deployment needs.
#
#   ./infra/aws/check_s3_lifecycle.sh [path]   default: s3-lifecycle.json
#
# WHY THIS EXISTS, AND WHY IT IS A SEPARATE FILE FROM check_lifecycle_policy.sh.
# Step 3's lesson was that a dry run checking SHAPE cannot tell you the real run
# will fail: ecr.sh died mid-loop on a 273-character rule description against a
# limit of 255, leaving one repository configured and twelve absent. The lesson
# transfers; the limits do not. ECR rules carry a `description` and a
# `rulePriority`; S3 rules carry an `ID` and a `Filter`, and the two services
# validate entirely different documents. One script pretending to check both
# would have to branch on which it was given, and the branch nobody runs is the
# branch that is wrong.
#
# THE SECOND HALF IS NOT ABOUT AWS'S LIMITS AT ALL. An S3 lifecycle rule is a
# standing instruction to delete data, and the only thing standing between
# "expire backups after 30 days" and "expire backups after 0 days" is a digit.
# So this also asserts what the rules are FOR: that each of the two prefixes is
# covered exactly once, that neither retention is shorter than the window it is
# supposed to provide, and that no rule applies to the whole bucket -- a rule
# with no Filter matches everything, so a copy-paste that drops the Filter would
# apply the 30-day backup expiry to the deploy bundles and vice versa.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
POLICY="${1:-${HERE}/s3-lifecycle.json}"

# S3's documented limits, enforced server-side on receipt.
MAX_ID=255
MAX_RULES=1000

# What this deployment's two prefixes are for, and the minimum retention each
# needs to serve that purpose. These are the numbers decided in the step 4
# brief; the check is that the document still says them.
MIN_DEPLOY_DAYS=90
MIN_BACKUP_DAYS=30

declare -a FAILURES=()
fail() { FAILURES+=("$1"); }

if [[ ! -f "${POLICY}" ]]; then
    echo "REFUSING: no such file: ${POLICY}" >&2
    exit 1
fi
if ! jq -e . "${POLICY}" > /dev/null 2>&1; then
    echo "REFUSING: ${POLICY} is not valid JSON." >&2
    exit 1
fi

RULE_COUNT="$(jq '.Rules | length' "${POLICY}")"
if [[ "${RULE_COUNT}" -eq 0 ]]; then
    echo "REFUSING: ${POLICY} declares no rules." >&2
    exit 1
fi
if [[ "${RULE_COUNT}" -gt "${MAX_RULES}" ]]; then
    fail "${RULE_COUNT} rules; S3 allows at most ${MAX_RULES}"
fi

# ── the limits AWS applies when the request arrives ──────────────────────────
while IFS=$'\t' read -r id len; do
    if [[ "${len}" -gt "${MAX_ID}" ]]; then
        fail "rule ID is ${len} characters, over S3's ${MAX_ID}: ${id:0:60}..."
    fi
    if [[ -z "${id}" ]]; then
        fail "a rule has an empty ID; S3 assigns one, and then no script can" \
             "find the rule again to update it"
    fi
done < <(jq -r '.Rules[] | [(.ID // ""), ((.ID // "") | length)] | @tsv' "${POLICY}")

# IDs must be unique: S3 matches rules by ID on update, and two rules sharing
# one means a later put silently replaces the wrong half.
DUPES="$(jq -r '[.Rules[].ID] | group_by(.) | map(select(length > 1) | .[0]) | .[]' "${POLICY}")"
if [[ -n "${DUPES}" ]]; then
    fail "duplicate rule ID(s): $(tr '\n' ' ' <<< "${DUPES}")"
fi

# Status must be Enabled -- a Disabled rule is a retention policy that is not
# running, which looks identical in the console to one that is.
while read -r id status; do
    [[ "${status}" == "Enabled" ]] || fail "rule ${id}: Status is ${status}, not Enabled"
done < <(jq -r '.Rules[] | "\(.ID) \(.Status)"' "${POLICY}")

# ── what the rules are FOR ───────────────────────────────────────────────────
# Every rule must be scoped to a prefix. A rule without a Filter applies to the
# entire bucket, which would expire backups on the bundle schedule or the
# reverse, depending on which rule won.
NO_FILTER="$(jq -r '.Rules[] | select((.Filter.Prefix // "") == "") | .ID' "${POLICY}")"
if [[ -n "${NO_FILTER}" ]]; then
    fail "rule(s) with no Filter.Prefix, which match the WHOLE bucket: $(tr '\n' ' ' <<< "${NO_FILTER}")"
fi

check_prefix() {
    local prefix="$1" min_days="$2" purpose="$3"
    local matching days
    matching="$(jq -r --arg p "${prefix}" '[.Rules[] | select(.Filter.Prefix == $p)] | length' "${POLICY}")"
    if [[ "${matching}" -eq 0 ]]; then
        fail "no rule covers the ${prefix} prefix (${purpose}), so objects there accumulate forever"
        return
    fi
    if [[ "${matching}" -gt 1 ]]; then
        fail "${matching} rules cover ${prefix}; which expiry wins is not worth reasoning about"
        return
    fi
    days="$(jq -r --arg p "${prefix}" '.Rules[] | select(.Filter.Prefix == $p) | .Expiration.Days // "none"' "${POLICY}")"
    if [[ "${days}" == "none" ]]; then
        fail "rule for ${prefix} has no Expiration.Days"
    elif [[ "${days}" -lt "${min_days}" ]]; then
        fail "rule for ${prefix} expires after ${days} days, under the ${min_days} this deployment needs (${purpose})"
    fi
}

check_prefix "deploy/" "${MIN_DEPLOY_DAYS}" "a bundle must outlive the release it deployed, for rollback"
check_prefix "backups/" "${MIN_BACKUP_DAYS}" "the point of a backup is the window it covers"

# Versioning is on for this bucket, so an expiry that does not also expire
# NONCURRENT versions deletes nothing: the current version becomes a delete
# marker and every old version is kept and billed forever.
MISSING_NONCURRENT="$(jq -r '.Rules[] | select(.NoncurrentVersionExpiration == null) | .ID' "${POLICY}")"
if [[ -n "${MISSING_NONCURRENT}" ]]; then
    fail "rule(s) with no NoncurrentVersionExpiration on a VERSIONED bucket, so nothing is actually reclaimed: $(tr '\n' ' ' <<< "${MISSING_NONCURRENT}")"
fi

if [[ "${#FAILURES[@]}" -gt 0 ]]; then
    echo
    echo "  ${POLICY}: ${#FAILURES[@]} problem(s)"
    echo
    for f in "${FAILURES[@]}"; do
        echo "  FAIL  ${f}"
    done
    echo
    exit 1
fi

echo "  ${POLICY}: ${RULE_COUNT} rule(s), within every limit S3 enforces on receipt,"
echo "  both prefixes covered once, retentions at or above what the deployment needs"
