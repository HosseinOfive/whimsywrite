#!/usr/bin/env bash
# Let GitHub Actions push to ECR with no stored AWS credential.
#
#   ./infra/aws/github-oidc.sh --dry-run    print every AWS command, run none
#   ./infra/aws/github-oidc.sh              create or re-apply, then print the ARN
#
# Idempotent: an existing provider is left alone, an existing role has its trust
# policy and inline policy re-applied.
#
# WHY OIDC AND NOT AN ACCESS KEY. An AWS_ACCESS_KEY_ID / AWS_SECRET_ACCESS_KEY
# pair in GitHub secrets is a long-lived credential sitting in a third party's
# database. It cannot be rotated without a human remembering to, it is readable
# by any workflow in the repository including one a pull request adds, and it
# survives every compromise of the CI provider until someone notices. OIDC
# replaces it with a token GitHub mints per job, which AWS exchanges for
# credentials that expire in an hour and which NO ONE can mint for another
# branch. There is nothing to steal from the repository because there is
# nothing stored in it: the only configuration is a role ARN, which is not a
# secret and is stored as a repository VARIABLE to make that explicit.
#
# THE TRUST POLICY IS THE WHOLE SECURITY BOUNDARY, and getting it wrong does not
# break anything -- it just widens who can push an image the instance will run.
# So this script runs check_trust_policy.py on the RENDERED document before
# sending it to AWS, and refuses if it does not admit exactly one branch of one
# repository. See that file for the four one-character mistakes it exists to
# catch.
#
# NO --thumbprint-list. IAM's docs: "If you are creating the IAM OIDC identity
# provider with the AWS CLI [...] providing a thumbprint is optional. If you
# choose not to include a thumbprint during creation, IAM will retrieve the top
# intermediate CA thumbprint of the OIDC IdP server certificate." AWS also keeps
# a library of trusted root CAs and falls back to thumbprints only when the
# certificate is not signed by one. A thumbprint pinned here would be a
# maintenance liability with a sharp edge: when GitHub last rotated its
# intermediate CA, every pipeline with a hard-coded thumbprint stopped
# authenticating, and the error pointed at AWS rather than at the pin.
set -euo pipefail

REGION="us-east-1"
PROVIDER_HOST="token.actions.githubusercontent.com"
PROVIDER_URL="https://${PROVIDER_HOST}"
AUDIENCE="sts.amazonaws.com"
ROLE_NAME="sf2-github-actions-ecr"
INLINE_POLICY_NAME="sf2-ecr-push"
DEPLOY_BRANCH="deploy/aws-ec2"

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TRUST_TEMPLATE="${HERE}/gha-trust-policy.json"
PUSH_TEMPLATE="${HERE}/gha-ecr-push-policy.json"
CHECKER="${HERE}/check_trust_policy.py"
SUBJECT_LIB="${HERE}/github-subject.sh"

# The subject derivation is shared with step 4's deploy role, which matches
# `environment:production` on the same repository. One function, so the two
# roles cannot drift into naming different repositories.
# shellcheck source=infra/aws/github-subject.sh
source "${SUBJECT_LIB}"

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
        -h|--help) sed -n '2,45p' "${BASH_SOURCE[0]}"; exit 0 ;;
        *) echo "unknown argument: ${arg} (try --dry-run)" >&2; exit 2 ;;
    esac
    shift
done

for f in "${TRUST_TEMPLATE}" "${PUSH_TEMPLATE}" "${CHECKER}" "${SUBJECT_LIB}"; do
    [[ -f "${f}" ]] || { echo "REFUSING: ${f} is missing." >&2; exit 1; }
done

# ── who, and which repository ────────────────────────────────────────────────
# Owner and repo from the git remote; both numeric ids from the GitHub API.
#
# This call reaches GitHub and IS executed, dry run included -- it has to be,
# because the subject it produces is the whole point of the dry run, and there
# is no name-only form to print instead. It is read-only, it is not AWS, and
# the dry-run contract ("no AWS command runs") is unaffected. It is announced
# below so a reviewer is never left guessing which lines already happened.
echo
echo "  reading the repository's numeric ids:"
echo "      gh api repos/<owner>/<repo> --jq '\"\(.owner.id) \(.id)\"'   # GitHub, read-only, RUNS"
if ! gh_identity; then
    exit 1
fi
GITHUB_SUBJECT="$(gh_subject "ref:refs/heads/${DEPLOY_BRANCH}")"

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

PROVIDER_ARN="arn:aws:iam::${ACCOUNT_ID}:oidc-provider/${PROVIDER_HOST}"
ROLE_ARN="arn:aws:iam::${ACCOUNT_ID}:role/${ROLE_NAME}"

echo
echo "  account     ${ACCOUNT_ID}"
echo "  region      ${REGION}"
echo "  repository  ${GITHUB_OWNER}/${GITHUB_REPO}"
echo "  owner id    ${GITHUB_OWNER_ID}   (from the GitHub API; permanent, survives a rename)"
echo "  repo id     ${GITHUB_REPO_ID}   (likewise)"
echo "  branch      ${DEPLOY_BRANCH}  (the ONLY ref this role will trust)"
echo "  role        ${ROLE_NAME}"
echo
echo "  subject     ${GITHUB_SUBJECT}"
echo "              ^ the ID-qualified form GitHub actually presents. The first"
echo "                run failed because the policy asked for the name-only one."
[[ "${DRY_RUN}" == "yes" ]] && echo "  MODE        dry run -- nothing below is executed"
echo

# ── render the policies ──────────────────────────────────────────────────────
# Rendered into a private temp directory, never back into the repository: the
# committed templates stay placeholder-only so the account id is not in git.
WORK="$(mktemp -d)"
trap 'rm -rf "${WORK}"' EXIT
chmod 700 "${WORK}"

render() {
    # The _ID_ substitutions come FIRST. __GITHUB_OWNER__ is a prefix of
    # __GITHUB_OWNER_ID__, so replacing the short one first would turn
    # `__GITHUB_OWNER_ID__` into `HosseinOfive_ID__` and the policy would be
    # quietly wrong in a way only CloudTrail could explain.
    sed -e "s|__AWS_ACCOUNT_ID__|${ACCOUNT_ID}|g" \
        -e "s|__GITHUB_OWNER_ID__|${GITHUB_OWNER_ID}|g" \
        -e "s|__GITHUB_REPO_ID__|${GITHUB_REPO_ID}|g" \
        -e "s|__GITHUB_OWNER__|${GITHUB_OWNER}|g" \
        -e "s|__GITHUB_REPO__|${GITHUB_REPO}|g" \
        "$1" > "$2"
}

render "${TRUST_TEMPLATE}" "${WORK}/trust.json"
render "${PUSH_TEMPLATE}" "${WORK}/push.json"

for f in "${WORK}/trust.json" "${WORK}/push.json"; do
    jq -e . "${f}" > /dev/null || { echo "REFUSING: ${f} is not valid JSON after rendering." >&2; exit 1; }
done

# The gate. Checked on the RENDERED document, because that is what AWS receives
# -- a template that passes and a render that does not would be the worst of
# both. Also checked on the template by CI, so a widening edit never lands.
# --expect-sub turns a shape check into an identity check: the rendered subject
# must equal the one derived from the live API, character for character. A
# well-formed id that is simply WRONG fails exactly like a malformed one --
# except that without this it would fail at the credential exchange, in CI, a
# day later, with "Not authorized" and no mention of which claim mismatched.
echo "  checking the rendered trust policy before sending it to AWS:"
if ! python3 -I "${CHECKER}" --expect-sub "${GITHUB_SUBJECT}" "${WORK}/trust.json"; then
    echo "REFUSING: the rendered trust policy is wider than one branch, or does" >&2
    echo "          not name the subject GitHub presents." >&2
    exit 1
fi
echo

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

# ── 1. the OIDC provider ─────────────────────────────────────────────────────
echo "  1. OIDC provider ${PROVIDER_HOST}"
if [[ "${DRY_RUN}" == "yes" ]]; then
    show iam list-open-id-connect-providers
    echo "      # if absent:"
    show iam create-open-id-connect-provider \
        --url "${PROVIDER_URL}" --client-id-list "${AUDIENCE}"
    echo "      # if present: nothing. One provider per account per issuer, and"
    echo "      #             its only settings are the url and the audience."
else
    if aws iam get-open-id-connect-provider --open-id-connect-provider-arn "${PROVIDER_ARN}" > /dev/null 2>&1; then
        echo "     exists already: ${PROVIDER_ARN}"
    else
        aws iam create-open-id-connect-provider \
            --url "${PROVIDER_URL}" --client-id-list "${AUDIENCE}" > /dev/null
        echo "     created: ${PROVIDER_ARN}"
    fi
fi
echo

# ── 2. the role ──────────────────────────────────────────────────────────────
echo "  2. role ${ROLE_NAME}"
if [[ "${DRY_RUN}" == "yes" ]]; then
    show iam get-role --role-name "${ROLE_NAME}"
    echo "      # if absent:"
    show iam create-role --role-name "${ROLE_NAME}" \
        --description "Push sf2-* images to ECR from the ${DEPLOY_BRANCH} branch only" \
        --max-session-duration 3600 \
        --assume-role-policy-document "file://<rendered>/trust.json"
    echo "      # if present (re-applied, because an existing role may carry an"
    echo "      #             older and wider trust policy):"
    show iam update-assume-role-policy --role-name "${ROLE_NAME}" \
        --policy-document "file://<rendered>/trust.json"
else
    if aws iam get-role --role-name "${ROLE_NAME}" > /dev/null 2>&1; then
        aws iam update-assume-role-policy --role-name "${ROLE_NAME}" \
            --policy-document "file://${WORK}/trust.json" > /dev/null
        echo "     existed; trust policy re-applied"
    else
        aws iam create-role --role-name "${ROLE_NAME}" \
            --description "Push sf2-* images to ECR from the ${DEPLOY_BRANCH} branch only" \
            --max-session-duration 3600 \
            --assume-role-policy-document "file://${WORK}/trust.json" > /dev/null
        echo "     created"
    fi
fi
echo

# ── 3. the inline policy ─────────────────────────────────────────────────────
# INLINE, not managed: this policy exists to serve exactly one role and has no
# meaning without it. A managed policy would outlive the role, be attachable to
# anything, and show up in the console as a thing to reuse -- which is the
# opposite of what a single-purpose push grant should look like.
echo "  3. inline policy ${INLINE_POLICY_NAME} (ECR push, sf2-* only)"
if [[ "${DRY_RUN}" == "yes" ]]; then
    show iam put-role-policy --role-name "${ROLE_NAME}" \
        --policy-name "${INLINE_POLICY_NAME}" \
        --policy-document "file://<rendered>/push.json"
else
    aws iam put-role-policy --role-name "${ROLE_NAME}" \
        --policy-name "${INLINE_POLICY_NAME}" \
        --policy-document "file://${WORK}/push.json" > /dev/null
    echo "     applied"
fi
echo

# ── what to do with it ───────────────────────────────────────────────────────
echo "  --------------------------------------------------------------------------"
echo "  ROLE ARN:  ${ROLE_ARN}"
echo
echo "  Store it as a GitHub repository VARIABLE, not a secret -- it is an"
echo "  identifier, and hiding it would only make the workflow harder to read:"
echo
echo "      gh variable set AWS_ROLE_ARN --body '${ROLE_ARN}'"
echo
echo "  or Settings -> Secrets and variables -> Actions -> Variables -> New."
echo "  --------------------------------------------------------------------------"
echo
