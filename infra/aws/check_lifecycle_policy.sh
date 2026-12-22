#!/usr/bin/env bash
# Refuse an ECR lifecycle policy that AWS would refuse.
#
#   ./infra/aws/check_lifecycle_policy.sh [path]   default: ecr-lifecycle.json
#
# WHY THIS EXISTS. ecr.sh --dry-run printed every AWS command and validated the
# policy as JSON, and that was not enough: the first real run died on the first
# repository with
#
#   Lifecycle policy validation failure: string "Keep the 15 newest images.
#   Rollback is a tag change..." is too long (length: 273, maximum allowed: 255)
#
# The dry run checked SHAPE. AWS checks shape plus a set of limits it applies
# when the request arrives, and nothing local knew about them. The failure mode
# is the expensive kind for an idempotent script: the loop had already created
# sf2-api before it aborted, so the account was left with one repository
# configured, twelve absent, and no lifecycle policy anywhere.
#
# So these assertions mirror the service's own, and ecr.sh runs this BEFORE its
# first AWS call -- in --dry-run too, because a dry run whose only job is to be
# read should be able to tell you the real run will fail.
#
# The reasoning the descriptions used to carry -- why 15, why tagStatus any, why
# untagged expire after a day -- now lives in infra/aws/README.md. A policy
# document cannot hold comments, and a 273-character description was the
# workaround that broke.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
POLICY="${1:-${HERE}/ecr-lifecycle.json}"

# ECR's documented limits. Each is enforced server-side and reported only as a
# validation failure on an otherwise-correct request.
MAX_DESCRIPTION=255
MAX_RULES=50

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

# 1. Every description is within the limit. THE ONE THAT BIT US.
while IFS=$'\t' read -r priority length; do
    if [[ "${length}" -gt "${MAX_DESCRIPTION}" ]]; then
        fail "rule ${priority}: description is ${length} characters, over ECR's ${MAX_DESCRIPTION}"
    fi
done < <(jq -r '.rules[] | [.rulePriority, (.description // "" | length)] | @tsv' "${POLICY}")

# 2. At most 50 rules.
RULE_COUNT="$(jq -r '.rules | length' "${POLICY}")"
if [[ "${RULE_COUNT}" -eq 0 ]]; then
    fail "the policy has no rules at all"
elif [[ "${RULE_COUNT}" -gt "${MAX_RULES}" ]]; then
    fail "the policy has ${RULE_COUNT} rules, over ECR's ${MAX_RULES}"
fi

# Checks 3 and 4 both index into the priority list, so with no rules there is
# nothing to say that check 2 has not already said. Without this guard an empty
# array expands to one empty string and the policy is reported as having
# non-unique priorities, which is true of nothing and confusing about everything.
if [[ "${RULE_COUNT}" -eq 0 ]]; then
    echo
    echo "  ${POLICY}: ${#FAILURES[@]} problem(s)"
    echo
    for f in "${FAILURES[@]}"; do
        echo "  FAIL  ${f}"
    done
    echo
    exit 1
fi

# 3. Priorities are unique. ECR rejects duplicates, and a duplicate is the
#    natural result of copy-pasting a rule to add one.
mapfile -t PRIORITIES < <(jq -r '.rules[].rulePriority' "${POLICY}")
mapfile -t UNIQUE_PRIORITIES < <(printf '%s\n' "${PRIORITIES[@]}" | sort -n -u)
if [[ "${#PRIORITIES[@]}" -ne "${#UNIQUE_PRIORITIES[@]}" ]]; then
    fail "rulePriority values are not unique: ${PRIORITIES[*]}"
fi

# 4. A `tagStatus: any` rule must be the LAST one by priority. ECR enforces this
#    because such a rule matches everything, so anything after it is dead. Our
#    policy depends on it: rule 2 is `any` precisely because the tags are 40-hex
#    commit SHAs with no common prefix, which a `tagged` rule cannot select
#    without a tagPrefixList.
HIGHEST="${UNIQUE_PRIORITIES[-1]}"
while IFS=$'\t' read -r priority status; do
    if [[ "${status}" == "any" && "${priority}" != "${HIGHEST}" ]]; then
        fail "rule ${priority} uses tagStatus any but is not the last rule (${HIGHEST} is); ECR requires an any rule to be last"
    fi
done < <(jq -r '.rules[] | [.rulePriority, .selection.tagStatus] | @tsv' "${POLICY}")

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

echo "  ${POLICY}: ${RULE_COUNT} rule(s), within every limit ECR enforces on receipt"
