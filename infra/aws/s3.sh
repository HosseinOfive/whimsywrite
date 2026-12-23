#!/usr/bin/env bash
# One bucket, two prefixes: deploy bundles and nightly database backups.
#
#   ./infra/aws/s3.sh --dry-run                 print every AWS command, run none
#   ./infra/aws/s3.sh --dry-run --account-id N  ... with a realistic bucket name
#   ./infra/aws/s3.sh                           create or re-apply
#
# Idempotent: an existing bucket is left in place and every setting below is
# re-applied, because a bucket that exists is not the same as a bucket that is
# still configured the way this script configures it. Someone can turn off
# versioning in the console in four clicks.
#
# WHY ONE BUCKET WITH TWO PREFIXES rather than two buckets. The two things
# stored here have different lifetimes (90 days and 30) and different writers
# (GitHub Actions and the instance), which argues for separation -- but every
# meaningful boundary here is drawn by IAM, not by the bucket. The deploy role
# can write ONLY deploy/*; the instance can read deploy/*, write backups/* and
# list nothing else. Two buckets would give the same isolation plus a second set
# of Block Public Access, encryption, versioning and TLS settings to keep in
# step, and the day they drift is the day the second one is the public one. The
# prefixes are enforced in instance-policy.json and gha-deploy-policy.json, and
# check_iam_policies.py fails if either grant widens to `bucket/*`.
#
# WHY SSE-S3 AND NOT SSE-KMS. Nothing here is a secret. The bundle is a compose
# file whose only substitutions are the registry and the image tag -- B2 in
# check_deploy_compose.py asserts it carries no secret REFERENCE, let alone a
# value -- and a pg_dump of this database contains story text and bcrypt hashes.
# SSE-KMS would add a per-request KMS charge and a key policy to maintain for an
# encryption guarantee that is, against the threat of a stolen S3 object, the
# same one. The secrets live in Parameter Store, where SecureString and
# alias/aws/ssm are the right answer; that is a different decision made for
# different data, and put-secrets.sh makes it.
set -euo pipefail

REGION="us-east-1"

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
LIFECYCLE_TEMPLATE="${HERE}/s3-lifecycle.json"
BUCKET_POLICY_TEMPLATE="${HERE}/s3-bucket-policy.json"
LIFECYCLE_CHECKER="${HERE}/check_s3_lifecycle.sh"

DRY_RUN="no"
ACCOUNT_ID_ARG=""
while [[ $# -gt 0 ]]; do
    case "$1" in
        --dry-run) DRY_RUN="yes" ;;
        --account-id)
            shift
            ACCOUNT_ID_ARG="${1:-}"
            [[ "${ACCOUNT_ID_ARG}" =~ ^[0-9]{12}$ ]] || {
                echo "--account-id takes a 12-digit AWS account id" >&2; exit 2; }
            ;;
        -h|--help) sed -n '2,31p' "${BASH_SOURCE[0]}"; exit 0 ;;
        *) echo "unknown argument: $1 (try --dry-run)" >&2; exit 2 ;;
    esac
    shift
done

for f in "${LIFECYCLE_TEMPLATE}" "${BUCKET_POLICY_TEMPLATE}" "${LIFECYCLE_CHECKER}"; do
    [[ -f "${f}" ]] || { echo "REFUSING: ${f} is missing." >&2; exit 1; }
done

# ── the gate, BEFORE any AWS call, --dry-run included ────────────────────────
# This is step 3's lesson applied: ecr.sh's dry run validated shape, the real
# run died on a limit AWS enforces on receipt, and because the script is a loop
# it died halfway, leaving the account half-configured. A lifecycle
# configuration is also the one document here that DELETES data, so the checker
# asserts the retentions as well as the limits.
echo
echo "  checking the lifecycle configuration before any AWS call:"
if ! "${LIFECYCLE_CHECKER}" "${LIFECYCLE_TEMPLATE}"; then
    echo "REFUSING: the lifecycle configuration would be rejected by S3, or would" >&2
    echo "          not retain what this deployment needs." >&2
    exit 1
fi

# ── the account, and therefore the bucket name ───────────────────────────────
# --dry-run runs NOTHING, this included; pass --account-id for a realistic name.
ACCOUNT_ID="${ACCOUNT_ID_ARG}"
if [[ -z "${ACCOUNT_ID}" ]]; then
    if [[ "${DRY_RUN}" == "yes" ]]; then
        echo
        echo "      aws sts get-caller-identity --query Account --output text"
        ACCOUNT_ID="<ACCOUNT_ID>"
    elif ! ACCOUNT_ID="$(aws sts get-caller-identity --query Account --output text 2>/dev/null)"; then
        echo "REFUSING: aws sts get-caller-identity failed. Configure credentials first." >&2
        exit 1
    fi
fi

# The account id is in the name because S3 bucket names are GLOBAL: `sf2-us-east-1`
# would be a name anyone could have taken, and a create-bucket that fails with
# BucketAlreadyExists tells you nothing about who holds it. The account id makes
# the name ours by construction.
BUCKET="sf2-${ACCOUNT_ID}-${REGION}"

echo
echo "  account   ${ACCOUNT_ID}"
echo "  region    ${REGION}"
echo "  bucket    ${BUCKET}"
echo "  prefixes  deploy/   bundle + deploy.sh per release, expire after 90 days"
echo "            backups/  nightly pg_dump, expire after 30 days"
[[ "${DRY_RUN}" == "yes" ]] && echo "  MODE      dry run -- nothing below is executed"
echo

WORK="$(mktemp -d)"
trap 'rm -rf "${WORK}"' EXIT
chmod 700 "${WORK}"

sed "s|__AWS_ACCOUNT_ID__|${ACCOUNT_ID}|g" \
    "${BUCKET_POLICY_TEMPLATE}" > "${WORK}/bucket-policy.json"
jq -e . "${WORK}/bucket-policy.json" > /dev/null || {
    echo "REFUSING: the rendered bucket policy is not valid JSON." >&2; exit 1; }

show() { printf '      aws'; printf ' %q' "$@"; printf '\n'; }
run_aws() {
    if [[ "${DRY_RUN}" == "yes" ]]; then show "$@"; return 0; fi
    aws "$@" > /dev/null
}

# ── 1. the bucket ────────────────────────────────────────────────────────────
# NO --create-bucket-configuration. us-east-1 is S3's original region and the
# API rejects a LocationConstraint naming it ("InvalidLocationConstraint"),
# while every OTHER region requires one. So the correct call here is the one
# that looks like it forgot the region, and a future move to another region
# needs the flag added rather than the value changed.
echo "  1. bucket ${BUCKET}"
if [[ "${DRY_RUN}" == "yes" ]]; then
    show s3api head-bucket --bucket "${BUCKET}"
    echo "      # if absent:"
    show s3api create-bucket --bucket "${BUCKET}" --region "${REGION}"
    echo "      # (no --create-bucket-configuration: us-east-1 rejects a"
    echo "      #  LocationConstraint naming itself)"
else
    if aws s3api head-bucket --bucket "${BUCKET}" 2>/dev/null; then
        echo "     exists already"
    else
        aws s3api create-bucket --bucket "${BUCKET}" --region "${REGION}" > /dev/null
        echo "     created"
    fi
fi
echo

# ── 2. Block Public Access, all four ─────────────────────────────────────────
# First, because every later setting is a refinement and this is the one whose
# absence is a headline. All four flags: the two "...Acls" keys stop ACL-based
# exposure and the two "...Policy" keys stop policy-based exposure, and an
# object can be made public through either.
echo "  2. Block Public Access (all four)"
run_aws s3api put-public-access-block --bucket "${BUCKET}" \
    --public-access-block-configuration \
    "BlockPublicAcls=true,IgnorePublicAcls=true,BlockPublicPolicy=true,RestrictPublicBuckets=true"
[[ "${DRY_RUN}" == "yes" ]] || echo "     applied"
echo

# ── 3. versioning ────────────────────────────────────────────────────────────
# For the backups, not the bundles. A pg_dump overwritten by a later bad dump is
# otherwise unrecoverable, and the nightly timer writes `backups/<UTC date>.dump`
# -- one key per day, so a second run on the same day replaces the first. With
# versioning the replaced copy is still there. The lifecycle rules expire
# noncurrent versions after 7 days so this does not become a storage bill;
# check_s3_lifecycle.sh fails if that clause is ever dropped, because on a
# versioned bucket an expiry WITHOUT it reclaims nothing at all.
echo "  3. versioning"
run_aws s3api put-bucket-versioning --bucket "${BUCKET}" \
    --versioning-configuration "Status=Enabled"
[[ "${DRY_RUN}" == "yes" ]] || echo "     enabled"
echo

# ── 4. encryption at rest ────────────────────────────────────────────────────
# BucketKeyEnabled is harmless with AES256 and is set so that a later switch to
# SSE-KMS does not multiply KMS request charges by the number of objects.
echo "  4. default encryption (SSE-S3 / AES256)"
run_aws s3api put-bucket-encryption --bucket "${BUCKET}" \
    --server-side-encryption-configuration \
    '{"Rules":[{"ApplyServerSideEncryptionByDefault":{"SSEAlgorithm":"AES256"},"BucketKeyEnabled":true}]}'
[[ "${DRY_RUN}" == "yes" ]] || echo "     applied"
echo

# ── 5. deny every request that is not over TLS ───────────────────────────────
# Block Public Access stops anonymous reads; it says nothing about an
# authenticated request arriving over plain HTTP, where the Authorization header
# and the object body cross the network in the clear. aws:SecureTransport is
# false for exactly those, and the statement is a DENY so it cannot be overridden
# by an identity policy -- an explicit deny wins over every allow in IAM.
echo "  5. bucket policy: deny aws:SecureTransport = false"
if [[ "${DRY_RUN}" == "yes" ]]; then
    show s3api put-bucket-policy --bucket "${BUCKET}" \
        --policy "file://<rendered>/bucket-policy.json"
    echo "      # the rendered document:"
    sed 's/^/      /' "${WORK}/bucket-policy.json"
else
    aws s3api put-bucket-policy --bucket "${BUCKET}" \
        --policy "file://${WORK}/bucket-policy.json" > /dev/null
    echo "     applied"
fi
echo

# ── 6. lifecycle ─────────────────────────────────────────────────────────────
echo "  6. lifecycle (deploy/ 90d, backups/ 30d, noncurrent 7d)"
if [[ "${DRY_RUN}" == "yes" ]]; then
    show s3api put-bucket-lifecycle-configuration --bucket "${BUCKET}" \
        --lifecycle-configuration "file://${LIFECYCLE_TEMPLATE}"
else
    aws s3api put-bucket-lifecycle-configuration --bucket "${BUCKET}" \
        --lifecycle-configuration "file://${LIFECYCLE_TEMPLATE}" > /dev/null
    echo "     applied"
fi
echo

echo "  --------------------------------------------------------------------------"
echo "  BUCKET:  ${BUCKET}"
echo
echo "  Nothing else writes here. The deploy role may PutObject under deploy/*"
echo "  and the instance may GetObject there; the instance may Put, Get and List"
echo "  under backups/*. Neither may delete, so an expiry is the only way an"
echo "  object leaves -- which is why check_s3_lifecycle.sh asserts the"
echo "  retentions and not just the limits."
echo "  --------------------------------------------------------------------------"
echo
