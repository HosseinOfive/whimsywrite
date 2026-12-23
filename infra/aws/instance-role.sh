#!/usr/bin/env bash
# The instance's identity: role + instance profile `sf2-ec2-instance`.
#
#   ./infra/aws/instance-role.sh --dry-run                 print, run nothing
#   ./infra/aws/instance-role.sh --dry-run --account-id N  ... with real ARNs
#   ./infra/aws/instance-role.sh                           create or re-apply
#
# Idempotent: existing role, profile and attachment are left in place, and the
# trust policy and inline policy are re-applied -- an existing role may carry an
# older and wider one.
#
# WHY AN INSTANCE ROLE AND NOT A KEY ON THE BOX. The alternative is an access
# key in /opt/sf2/.env, which would be: readable by every process on the host,
# copied into any backup or AMI taken of it, impossible to rotate without a
# redeploy, and still valid after the instance is terminated. The instance role
# gives the host credentials that the metadata service mints on demand, rotates
# automatically, and that stop existing when the instance does. There is nothing
# to leak because there is nothing stored.
#
# AND THE HOP LIMIT IS WHAT KEEPS IT OUT OF THE CONTAINERS. An instance role is
# only as narrow as the set of things that can reach the metadata service, and
# by default that includes every container on the default bridge network --
# which would hand this role to anything that achieves code execution in the
# gateway. ec2.sh sets `--metadata-options HttpTokens=required,HttpPutResponseHopLimit=1`,
# so the IMDS response TTL expires before it can be routed back into a container.
# The role below is scoped as if that were not true -- pull, read our
# parameters, write our backups, nothing else -- because defence in depth means
# both, and commit 4 proves the hop limit empirically rather than asserting it.
#
# WHY AmazonSSMManagedInstanceCore IS A MANAGED POLICY, when the step-3 note on
# the push role argued for inline. The distinction is authorship. That policy is
# AWS's definition of what their SSM agent needs; it changes when the agent
# does, and AWS updates it. A hand-copied inline version would be a snapshot
# that silently stops matching the agent, and the symptom is an instance that
# drops out of Session Manager -- the one tool for reaching a host with no SSH
# port. Our OWN grants stay inline, where they belong to exactly one role.
set -euo pipefail

REGION="us-east-1"
ROLE_NAME="sf2-ec2-instance"
PROFILE_NAME="sf2-ec2-instance"
INLINE_POLICY_NAME="sf2-instance-runtime"
SSM_MANAGED_POLICY="arn:aws:iam::aws:policy/AmazonSSMManagedInstanceCore"

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TRUST_TEMPLATE="${HERE}/ec2-trust-policy.json"
INLINE_TEMPLATE="${HERE}/instance-policy.json"
POLICY_CHECKER="${HERE}/check_iam_policies.py"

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
        -h|--help) sed -n '2,40p' "${BASH_SOURCE[0]}"; exit 0 ;;
        *) echo "unknown argument: $1 (try --dry-run)" >&2; exit 2 ;;
    esac
    shift
done

for f in "${TRUST_TEMPLATE}" "${INLINE_TEMPLATE}" "${POLICY_CHECKER}"; do
    [[ -f "${f}" ]] || { echo "REFUSING: ${f} is missing." >&2; exit 1; }
done

# ── the gate, before any AWS call ────────────────────────────────────────────
# check_trust_policy.py answers "who may assume this"; this answers "and what
# may they then do". A widened grant here has no symptom -- it deploys, it
# passes, and it shows up in an incident -- so the assertion runs on the
# document every time, dry run included.
echo
echo "  checking the inline policy before any AWS call:"
if ! python3 -I "${POLICY_CHECKER}" "${INLINE_TEMPLATE}"; then
    echo "REFUSING: ${INLINE_TEMPLATE} grants more than this deployment needs." >&2
    exit 1
fi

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

BUCKET="sf2-${ACCOUNT_ID}-${REGION}"

echo
echo "  account   ${ACCOUNT_ID}"
echo "  region    ${REGION}"
echo "  role      ${ROLE_NAME}"
echo "  profile   ${PROFILE_NAME}  (what ec2.sh attaches to the instance)"
echo "  grants    ecr  pull sf2-* only (+ the account-wide login token)"
echo "            ssm  read /sf2/prod/* and decrypt via ssm only"
echo "            s3   get ${BUCKET}/deploy/*"
echo "                 put+get ${BUCKET}/backups/*, list that prefix only"
[[ "${DRY_RUN}" == "yes" ]] && echo "  MODE      dry run -- nothing below is executed"
echo

WORK="$(mktemp -d)"
trap 'rm -rf "${WORK}"' EXIT
chmod 700 "${WORK}"

sed "s|__AWS_ACCOUNT_ID__|${ACCOUNT_ID}|g" "${INLINE_TEMPLATE}" > "${WORK}/inline.json"
cp "${TRUST_TEMPLATE}" "${WORK}/trust.json"
for f in "${WORK}/inline.json" "${WORK}/trust.json"; do
    jq -e . "${f}" > /dev/null || {
        echo "REFUSING: ${f} is not valid JSON after rendering." >&2; exit 1; }
done

# The rendered document is checked too, not just the template. A placeholder
# that failed to substitute leaves `__AWS_ACCOUNT_ID__` inside the ARN, which is
# not a valid account id -- IAM would accept the policy and no grant in it would
# ever match, giving a host that cannot pull its own images and an error that
# names ECR rather than this script.
if ! python3 -I "${POLICY_CHECKER}" "${WORK}/inline.json" > /dev/null; then
    echo "REFUSING: the RENDERED inline policy failed the least-privilege check." >&2
    exit 1
fi
if grep -q '__[A-Z_]*__' "${WORK}/inline.json"; then
    echo "REFUSING: the rendered policy still contains a placeholder:" >&2
    grep -o '__[A-Z_]*__' "${WORK}/inline.json" | sort -u >&2
    exit 1
fi

show() { printf '      aws'; printf ' %q' "$@"; printf '\n'; }

# ── 1. the role ──────────────────────────────────────────────────────────────
echo "  1. role ${ROLE_NAME}"
if [[ "${DRY_RUN}" == "yes" ]]; then
    show iam get-role --role-name "${ROLE_NAME}"
    echo "      # if absent:"
    show iam create-role --role-name "${ROLE_NAME}" \
        --description "The sf2 production host: pull images, read its parameters, write its backups" \
        --assume-role-policy-document "file://<rendered>/trust.json"
    echo "      # if present (re-applied):"
    show iam update-assume-role-policy --role-name "${ROLE_NAME}" \
        --policy-document "file://<rendered>/trust.json"
else
    if aws iam get-role --role-name "${ROLE_NAME}" > /dev/null 2>&1; then
        aws iam update-assume-role-policy --role-name "${ROLE_NAME}" \
            --policy-document "file://${WORK}/trust.json" > /dev/null
        echo "     existed; trust policy re-applied"
    else
        aws iam create-role --role-name "${ROLE_NAME}" \
            --description "The sf2 production host: pull images, read its parameters, write its backups" \
            --assume-role-policy-document "file://${WORK}/trust.json" > /dev/null
        echo "     created"
    fi
fi
echo

# ── 2. the AWS-managed SSM policy ────────────────────────────────────────────
# attach-role-policy is idempotent by nature: attaching an already-attached
# policy is a no-op that returns success, so there is nothing to check first.
echo "  2. attach ${SSM_MANAGED_POLICY##*/}"
if [[ "${DRY_RUN}" == "yes" ]]; then
    show iam attach-role-policy --role-name "${ROLE_NAME}" \
        --policy-arn "${SSM_MANAGED_POLICY}"
    echo "      # idempotent: re-attaching an attached policy is a successful no-op"
else
    aws iam attach-role-policy --role-name "${ROLE_NAME}" \
        --policy-arn "${SSM_MANAGED_POLICY}" > /dev/null
    echo "     attached"
fi
echo

# ── 3. our own grants, inline ────────────────────────────────────────────────
echo "  3. inline policy ${INLINE_POLICY_NAME}"
if [[ "${DRY_RUN}" == "yes" ]]; then
    show iam put-role-policy --role-name "${ROLE_NAME}" \
        --policy-name "${INLINE_POLICY_NAME}" \
        --policy-document "file://<rendered>/inline.json"
    echo "      # the rendered document:"
    sed 's/^/      /' "${WORK}/inline.json"
else
    aws iam put-role-policy --role-name "${ROLE_NAME}" \
        --policy-name "${INLINE_POLICY_NAME}" \
        --policy-document "file://${WORK}/inline.json" > /dev/null
    echo "     applied"
fi
echo

# ── 4. the instance profile ──────────────────────────────────────────────────
# A role is not attachable to an instance; an instance PROFILE is, and it is a
# separate object that happens to share the name by convention. The console
# creates one silently when you pick a role, which is why this step is easy to
# forget when scripting: `run-instances --iam-instance-profile Name=sf2-ec2-instance`
# fails with "Invalid IAM Instance Profile name" and says nothing about roles.
#
# A role may belong to at most one instance profile, so adding it twice fails
# with LimitExceeded rather than being a no-op -- hence the membership check
# rather than an unconditional add.
echo "  4. instance profile ${PROFILE_NAME}"
if [[ "${DRY_RUN}" == "yes" ]]; then
    show iam get-instance-profile --instance-profile-name "${PROFILE_NAME}"
    echo "      # if absent:"
    show iam create-instance-profile --instance-profile-name "${PROFILE_NAME}"
    echo "      # then, only if the role is not already in it (a role may belong"
    echo "      # to one profile only; a second add fails with LimitExceeded):"
    show iam add-role-to-instance-profile \
        --instance-profile-name "${PROFILE_NAME}" --role-name "${ROLE_NAME}"
else
    if ! aws iam get-instance-profile --instance-profile-name "${PROFILE_NAME}" > /dev/null 2>&1; then
        aws iam create-instance-profile --instance-profile-name "${PROFILE_NAME}" > /dev/null
        echo "     created"
    else
        echo "     exists already"
    fi
    ATTACHED="$(aws iam get-instance-profile --instance-profile-name "${PROFILE_NAME}" \
        --query "InstanceProfile.Roles[?RoleName=='${ROLE_NAME}'] | length(@)" --output text)"
    if [[ "${ATTACHED}" == "0" ]]; then
        aws iam add-role-to-instance-profile \
            --instance-profile-name "${PROFILE_NAME}" --role-name "${ROLE_NAME}" > /dev/null
        echo "     role added"
    else
        echo "     role already in it"
    fi
fi
echo

echo "  --------------------------------------------------------------------------"
echo "  INSTANCE PROFILE:  ${PROFILE_NAME}"
echo
echo "  ec2.sh passes this as --iam-instance-profile Name=${PROFILE_NAME}."
echo
echo "  A newly created instance profile takes a few seconds to propagate. If"
echo "  run-instances reports an invalid profile immediately after this script,"
echo "  wait and re-run ec2.sh -- it is idempotent, so a retry costs nothing."
echo "  --------------------------------------------------------------------------"
echo
