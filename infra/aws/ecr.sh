#!/usr/bin/env bash
# Create (or re-settle) one ECR repository per image this stack builds.
#
#   ./infra/aws/ecr.sh --dry-run     print every AWS command, run none
#   ./infra/aws/ecr.sh               create or re-apply, then summarise
#
# Idempotent: an existing repository is reported and its settings re-applied,
# so running this twice is the same as running it once, and running it after
# adding a service creates only the new one.
#
# THE REPOSITORY NAMES ARE DERIVED, NOT TYPED. They come out of
# docker-compose.prod.yml's `image: ${ECR_REGISTRY}/<name>:${IMAGE_TAG}` lines,
# because a hand-maintained list here would be a second place to forget a
# service -- and the symptom of forgetting is a deploy that pulls an image that
# was never pushed, hours after CI reported success. `caddy` is in this list
# today only because the compose file gained it; nobody had to remember.
#
# Three settings, each chosen against a specific failure:
#
#   IMMUTABLE tags    A tag is a commit SHA, and "what runs is what CI tested"
#                     is only true if a SHA cannot be made to mean a different
#                     image afterwards. With mutable tags, re-running a workflow
#                     on the same commit would silently replace the artefact
#                     under a running instance.
#   scanOnPush        Findings are free to collect and impossible to collect
#                     retroactively for an image you have already deleted.
# It refuses before its first AWS call if the lifecycle policy would be rejected
# on arrival -- see check_lifecycle_policy.sh for what that cost to learn.
#
#   AES256            Encryption at rest with an AWS-owned key. KMS would cost
#                     per request for no benefit here: the threat it addresses
#                     is key custody, and nothing in this project needs it.
#                     NOTE: encryption CANNOT be changed after creation, so this
#                     script cannot re-apply it to an existing repository -- it
#                     reports what it finds instead.
set -euo pipefail

REGION="us-east-1"
LIFECYCLE_FILE="ecr-lifecycle.json"

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "${HERE}/../.." && pwd)"
COMPOSE_PROD="${ROOT}/docker-compose.prod.yml"

DRY_RUN="no"
ACCOUNT_ID_ARG=""
while [[ $# -gt 0 ]]; do
    arg="$1"
    case "${arg}" in
        --dry-run) DRY_RUN="yes" ;;
        --account-id)
            shift
            ACCOUNT_ID_ARG="${1:-}"
            [[ "${ACCOUNT_ID_ARG}" =~ ^[0-9]{12}$ ]] || {
                echo "--account-id takes a 12-digit AWS account id" >&2; exit 2; }
            ;;
        -h|--help) sed -n '2,40p' "${BASH_SOURCE[0]}"; exit 0 ;;
        *) echo "unknown argument: ${arg} (try --dry-run)" >&2; exit 2 ;;
    esac
    shift
done

# ── pre-flight: the lifecycle policy must satisfy the limits AWS ENFORCES ────
#
# Before anything is derived, printed or called -- in --dry-run too. This is the
# gap the first dry run had: it validated the policy as JSON and printed the
# put-lifecycle-policy command, and the real run then died on the FIRST
# repository because a description was 273 characters against a server-side
# limit of 255. The loop had already created sf2-api by then, so the account
# was left half-configured by a script whose whole promise is idempotence.
#
# A dry run that cannot tell you the real run will fail is a dry run that only
# checks spelling.
echo "  checking the lifecycle policy against ECR's own limits:"
if ! "${HERE}/check_lifecycle_policy.sh" "${HERE}/${LIFECYCLE_FILE}"; then
    echo "REFUSING: ECR would reject this lifecycle policy." >&2
    exit 1
fi
echo

# ── the repositories ─────────────────────────────────────────────────────────
mapfile -t REPOS < <(
    grep -oE '\$\{ECR_REGISTRY\}/[a-z0-9-]+:' "${COMPOSE_PROD}" \
        | sed -E 's|^\$\{ECR_REGISTRY\}/||; s|:$||' \
        | sort -u
)

# `sort -u` would hide a duplicated service name, and a missed one would simply
# shorten the list. Cross-check against the raw count so neither is silent.
DECLARED="$(grep -cE '^[[:space:]]+image: \$\{ECR_REGISTRY\}/' "${COMPOSE_PROD}")"
if [[ "${#REPOS[@]}" -ne "${DECLARED}" ]]; then
    echo "REFUSING: ${COMPOSE_PROD} declares ${DECLARED} ECR images but ${#REPOS[@]} unique names." >&2
    echo "          Either a name is duplicated or the parse above missed one." >&2
    exit 1
fi
if [[ "${#REPOS[@]}" -eq 0 ]]; then
    echo "REFUSING: no ECR image references found in ${COMPOSE_PROD}." >&2
    exit 1
fi

# The IAM policy scopes ECR to arn:...:repository/sf2-*, so a repository outside
# that prefix would be created here and then be unpushable, with the failure
# appearing in CI rather than in this script.
for repo in "${REPOS[@]}"; do
    if [[ "${repo}" != sf2-* ]]; then
        echo "REFUSING: ${repo} does not start with sf2-, which is the only prefix" >&2
        echo "          infra/aws/gha-ecr-push-policy.json grants push on." >&2
        exit 1
    fi
done

# ── the account ──────────────────────────────────────────────────────────────
# --dry-run runs NOTHING, including this. `sts get-caller-identity` is read-only
# and harmless, but "prints every AWS command without running it" has to mean
# every one or it means nothing -- and a reviewer reading a dry run should not
# have to wonder which lines already happened. Pass --account-id to render a
# realistic ARN without a call.
ACCOUNT_ID="${ACCOUNT_ID_ARG}"
if [[ -z "${ACCOUNT_ID}" ]]; then
    if [[ "${DRY_RUN}" == "yes" ]]; then
        echo "      aws sts get-caller-identity --query Account --output text"
        ACCOUNT_ID="<ACCOUNT_ID>"
    elif ! ACCOUNT_ID="$(aws sts get-caller-identity --query Account --output text 2>/dev/null)"; then
        echo "REFUSING: aws sts get-caller-identity failed. Configure credentials first." >&2
        exit 1
    fi
fi

REGISTRY="${ACCOUNT_ID}.dkr.ecr.${REGION}.amazonaws.com"

echo
echo "  account    ${ACCOUNT_ID}"
echo "  region     ${REGION}"
echo "  registry   ${REGISTRY}"
echo "  images     ${#REPOS[@]}, derived from docker-compose.prod.yml"
[[ "${DRY_RUN}" == "yes" ]] && echo "  MODE       dry run -- nothing below is executed"
echo

# ── helpers ──────────────────────────────────────────────────────────────────
# Print an aws invocation exactly as it would run. %q quotes anything a shell
# would otherwise re-interpret, so the printed line is copy-pasteable.
show() {
    printf '      aws'
    printf ' %q' "$@"
    printf '\n'
}

run_aws() {
    if [[ "${DRY_RUN}" == "yes" ]]; then
        show "$@"
        return 0
    fi
    aws "$@" > /dev/null
}

# Collected for the summary table; parallel arrays, one entry per repository.
declare -a RESULT_NAME=()
declare -a RESULT_STATE=()
declare -a RESULT_NOTE=()

ensure_repository() {
    local repo="$1"
    local state note existing_encryption

    if [[ "${DRY_RUN}" == "yes" ]]; then
        echo "  ${repo}"
        show ecr describe-repositories --region "${REGION}" --repository-names "${repo}"
        echo "      # if absent:"
        show ecr create-repository \
            --region "${REGION}" \
            --repository-name "${repo}" \
            --image-tag-mutability IMMUTABLE \
            --image-scanning-configuration scanOnPush=true \
            --encryption-configuration encryptionType=AES256
        echo "      # if present (re-apply; encryption is immutable and cannot be):"
        show ecr put-image-tag-mutability --region "${REGION}" \
            --repository-name "${repo}" --image-tag-mutability IMMUTABLE
        show ecr put-image-scanning-configuration --region "${REGION}" \
            --repository-name "${repo}" --image-scanning-configuration scanOnPush=true
        echo "      # always:"
        show ecr put-lifecycle-policy --region "${REGION}" \
            --repository-name "${repo}" \
            --lifecycle-policy-text "file://${HERE}/${LIFECYCLE_FILE}"
        echo
        RESULT_NAME+=("${repo}")
        RESULT_STATE+=("would ensure")
        RESULT_NOTE+=("dry run")
        return 0
    fi

    if existing_encryption="$(aws ecr describe-repositories \
            --region "${REGION}" --repository-names "${repo}" \
            --query 'repositories[0].encryptionConfiguration.encryptionType' \
            --output text 2>/dev/null)"; then
        state="existed"
        note="encryption ${existing_encryption}"
        # Re-applied rather than assumed: a repository created by hand, or by an
        # earlier version of this script, may be MUTABLE or unscanned, and
        # "it already exists" is not the same as "it is configured correctly".
        run_aws ecr put-image-tag-mutability --region "${REGION}" \
            --repository-name "${repo}" --image-tag-mutability IMMUTABLE
        run_aws ecr put-image-scanning-configuration --region "${REGION}" \
            --repository-name "${repo}" --image-scanning-configuration scanOnPush=true
        if [[ "${existing_encryption}" != "AES256" ]]; then
            note="encryption ${existing_encryption} -- NOT changeable, recreate to fix"
        fi
    else
        state="created"
        note="encryption AES256"
        run_aws ecr create-repository \
            --region "${REGION}" \
            --repository-name "${repo}" \
            --image-tag-mutability IMMUTABLE \
            --image-scanning-configuration scanOnPush=true \
            --encryption-configuration encryptionType=AES256
    fi

    run_aws ecr put-lifecycle-policy --region "${REGION}" \
        --repository-name "${repo}" \
        --lifecycle-policy-text "file://${HERE}/${LIFECYCLE_FILE}"

    RESULT_NAME+=("${repo}")
    RESULT_STATE+=("${state}")
    RESULT_NOTE+=("${note}")
    printf '  %-26s %s\n' "${repo}" "${state}"
}

for repo in "${REPOS[@]}"; do
    ensure_repository "${repo}"
done

# ── summary ──────────────────────────────────────────────────────────────────
echo
printf '  %-26s %-14s %s\n' "REPOSITORY" "STATE" "NOTE"
printf '  %-26s %-14s %s\n' "--------------------------" "--------------" "----------------------------"
for i in "${!RESULT_NAME[@]}"; do
    printf '  %-26s %-14s %s\n' "${RESULT_NAME[$i]}" "${RESULT_STATE[$i]}" "${RESULT_NOTE[$i]}"
done
echo
echo "  All repositories: IMMUTABLE tags, scanOnPush=true, lifecycle = keep 15 newest,"
echo "  untagged expire after 1 day."
echo
echo "  ECR_REGISTRY for the instance's env file:"
echo "      ECR_REGISTRY=${REGISTRY}"
echo
