#!/usr/bin/env bash
# Let GitHub Actions reach AWS with no stored AWS credential. Two roles.
#
#   ./infra/aws/github-oidc.sh --dry-run    print every AWS command, run none
#   ./infra/aws/github-oidc.sh              create or re-apply, then print the ARNs
#
# Idempotent: an existing provider is left alone, an existing role has its trust
# policy and inline policy re-applied.
#
# ── WHY TWO ROLES, AND WHY THAT IS NOT A STYLE CHOICE ───────────────────────
# A job with `environment: production` gets a DIFFERENT subject claim from
# GitHub. Not an extra claim -- a different `sub`:
#
#   a push to the branch      repo:<o>@<id>/<r>@<id>:ref:refs/heads/deploy/aws-ec2
#   a job in the environment  repo:<o>@<id>/<r>@<id>:environment:production
#
# So one role cannot serve both without trusting both strings, and a role that
# trusts both is assumable from a PLAIN BRANCH PUSH -- which skips the manual
# approval the environment exists to require. The approval gate would still
# appear in the GitHub UI and would protect nothing.
#
#   sf2-github-actions-ecr     branch-scoped. Pushes images. Runs on every push
#                              to the deploy branch, unattended.
#   sf2-github-actions-deploy  environment-scoped. Uploads the bundle and runs
#                              deploy.sh through SSM. Cannot start until Hossein
#                              approves the deployment.
#
# The split is also least privilege in the ordinary sense: the push role cannot
# touch S3 or SSM, and the deploy role cannot push an image. An image is built
# and scanned before anyone decides to deploy it, and those are different
# authorities.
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
DEPLOY_ROLE_NAME="sf2-github-actions-deploy"
DEPLOY_INLINE_POLICY_NAME="sf2-deploy"
DEPLOY_BRANCH="deploy/aws-ec2"
ENVIRONMENT="production"

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TRUST_TEMPLATE="${HERE}/gha-trust-policy.json"
PUSH_TEMPLATE="${HERE}/gha-ecr-push-policy.json"
DEPLOY_TRUST_TEMPLATE="${HERE}/gha-deploy-trust-policy.json"
DEPLOY_POLICY_TEMPLATE="${HERE}/gha-deploy-policy.json"
CHECKER="${HERE}/check_trust_policy.py"
POLICY_CHECKER="${HERE}/check_iam_policies.py"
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

for f in "${TRUST_TEMPLATE}" "${PUSH_TEMPLATE}" "${DEPLOY_TRUST_TEMPLATE}" \
         "${DEPLOY_POLICY_TEMPLATE}" "${CHECKER}" "${POLICY_CHECKER}" \
         "${SUBJECT_LIB}"; do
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
DEPLOY_SUBJECT="$(gh_subject "environment:${ENVIRONMENT}")"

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
DEPLOY_ROLE_ARN="arn:aws:iam::${ACCOUNT_ID}:role/${DEPLOY_ROLE_NAME}"

echo
echo "  account     ${ACCOUNT_ID}"
echo "  region      ${REGION}"
echo "  repository  ${GITHUB_OWNER}/${GITHUB_REPO}"
echo "  owner id    ${GITHUB_OWNER_ID}   (from the GitHub API; permanent, survives a rename)"
echo "  repo id     ${GITHUB_REPO_ID}   (likewise)"
echo "  branch      ${DEPLOY_BRANCH}  (the ONLY ref the push role will trust)"
echo "  environment ${ENVIRONMENT}  (the ONLY environment the deploy role will trust)"
echo
echo "  push role   ${ROLE_NAME}"
echo "    subject   ${GITHUB_SUBJECT}"
echo "  deploy role ${DEPLOY_ROLE_NAME}"
echo "    subject   ${DEPLOY_SUBJECT}"
echo
echo "              ^ the ID-qualified form GitHub actually presents. The first"
echo "                run failed because the policy asked for the name-only one."
echo "                The two subjects differ ONLY in the suffix, and that"
echo "                difference is the approval gate: a branch push cannot"
echo "                present the environment subject."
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
render "${DEPLOY_TRUST_TEMPLATE}" "${WORK}/deploy-trust.json"
render "${DEPLOY_POLICY_TEMPLATE}" "${WORK}/deploy.json"

for f in "${WORK}/trust.json" "${WORK}/push.json" \
         "${WORK}/deploy-trust.json" "${WORK}/deploy.json"; do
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
echo "  checking both rendered trust policies before sending them to AWS:"
if ! python3 -I "${CHECKER}" --kind push \
        --expect-sub "${GITHUB_SUBJECT}" "${WORK}/trust.json"; then
    echo "REFUSING: the rendered PUSH trust policy is wider than one branch, or" >&2
    echo "          does not name the subject GitHub presents." >&2
    exit 1
fi
# --kind deploy, so a document carrying the BRANCH subject fails here rather
# than quietly creating an environment-scoped role that a plain push can
# assume. The two documents are never checked under the same expectation.
if ! python3 -I "${CHECKER}" --kind deploy \
        --expect-sub "${DEPLOY_SUBJECT}" "${WORK}/deploy-trust.json"; then
    echo "REFUSING: the rendered DEPLOY trust policy does not admit exactly the" >&2
    echo "          ${ENVIRONMENT} environment of this repository." >&2
    exit 1
fi
echo
echo "  checking both rendered inline policies for least privilege:"
if ! python3 -I "${POLICY_CHECKER}" "${WORK}/push.json" "${WORK}/deploy.json"; then
    echo "REFUSING: an inline policy grants more than this deployment needs." >&2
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

# ── 4. the deploy role ───────────────────────────────────────────────────────
# Separate role, separate trust policy, separate grants. --max-session-duration
# is the default 3600: a deploy takes minutes, and a credential that outlives
# the job it was minted for is a credential someone can use later.
echo "  4. role ${DEPLOY_ROLE_NAME}  (environment:${ENVIRONMENT} only)"
if [[ "${DRY_RUN}" == "yes" ]]; then
    show iam get-role --role-name "${DEPLOY_ROLE_NAME}"
    echo "      # if absent:"
    show iam create-role --role-name "${DEPLOY_ROLE_NAME}" \
        --description "Upload the bundle and run deploy.sh, from the ${ENVIRONMENT} environment only" \
        --max-session-duration 3600 \
        --assume-role-policy-document "file://<rendered>/deploy-trust.json"
    echo "      # if present (re-applied):"
    show iam update-assume-role-policy --role-name "${DEPLOY_ROLE_NAME}" \
        --policy-document "file://<rendered>/deploy-trust.json"
else
    if aws iam get-role --role-name "${DEPLOY_ROLE_NAME}" > /dev/null 2>&1; then
        aws iam update-assume-role-policy --role-name "${DEPLOY_ROLE_NAME}" \
            --policy-document "file://${WORK}/deploy-trust.json" > /dev/null
        echo "     existed; trust policy re-applied"
    else
        aws iam create-role --role-name "${DEPLOY_ROLE_NAME}" \
            --description "Upload the bundle and run deploy.sh, from the ${ENVIRONMENT} environment only" \
            --max-session-duration 3600 \
            --assume-role-policy-document "file://${WORK}/deploy-trust.json" > /dev/null
        echo "     created"
    fi
fi
echo

# ── 5. the deploy role's inline policy ───────────────────────────────────────
echo "  5. inline policy ${DEPLOY_INLINE_POLICY_NAME} (upload bundle, SendCommand to Project=sf2)"
if [[ "${DRY_RUN}" == "yes" ]]; then
    show iam put-role-policy --role-name "${DEPLOY_ROLE_NAME}" \
        --policy-name "${DEPLOY_INLINE_POLICY_NAME}" \
        --policy-document "file://<rendered>/deploy.json"
    echo "      # the rendered document:"
    sed 's/^/      /' "${WORK}/deploy.json"
else
    aws iam put-role-policy --role-name "${DEPLOY_ROLE_NAME}" \
        --policy-name "${DEPLOY_INLINE_POLICY_NAME}" \
        --policy-document "file://${WORK}/deploy.json" > /dev/null
    echo "     applied"
fi
echo

# ── what to do with them ─────────────────────────────────────────────────────
echo "  --------------------------------------------------------------------------"
echo "  PUSH ROLE ARN:    ${ROLE_ARN}"
echo "  DEPLOY ROLE ARN:  ${DEPLOY_ROLE_ARN}"
echo
echo "  Store both as GitHub repository VARIABLES, not secrets -- they are"
echo "  identifiers, and hiding them would only make the workflow harder to read:"
echo
echo "      gh variable set AWS_ROLE_ARN        --body '${ROLE_ARN}'"
echo "      gh variable set AWS_DEPLOY_ROLE_ARN --body '${DEPLOY_ROLE_ARN}'"
echo
echo "  or Settings -> Secrets and variables -> Actions -> Variables -> New."
echo
echo "  THE DEPLOY ROLE DOES NOTHING UNTIL THE ENVIRONMENT EXISTS. Its trust"
echo "  policy names environment:${ENVIRONMENT}, and GitHub mints that subject only for a"
echo "  job declaring \`environment: ${ENVIRONMENT}\`. Create it with Hossein as a"
echo "  required reviewer and \`${DEPLOY_BRANCH}\` as the only permitted"
echo "  deployment branch:"
echo
echo "      Settings -> Environments -> New environment -> ${ENVIRONMENT}"
echo "        [x] Required reviewers        -> Hossein"
echo "        Deployment branches           -> Selected branches -> ${DEPLOY_BRANCH}"
echo
echo "  Both halves matter. The reviewer is the approval; the branch rule is what"
echo "  stops a job on another branch from requesting the environment at all --"
echo "  without it, any branch could ask for approval, and an approver glancing"
echo "  at a familiar-looking run is the weak link."
echo "  --------------------------------------------------------------------------"
echo
