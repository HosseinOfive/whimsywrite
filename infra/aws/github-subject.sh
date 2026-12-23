#!/usr/bin/env bash
# The OIDC subject claim GitHub actually presents, derived once.
#
# Sourced, never executed:
#
#     source "${HERE}/github-subject.sh"
#     gh_identity                                      # sets the four globals
#     SUBJECT="$(gh_subject "ref:refs/heads/deploy/aws-ec2")"
#     SUBJECT="$(gh_subject "environment:production")"
#
# WHY THIS FILE EXISTS. The first real workflow run failed at the credential
# exchange with
#
#     Not authorized to perform sts:AssumeRoleWithWebIdentity
#
# and CloudTrail showed the `sub` GitHub had presented:
#
#     repo:HosseinOfive@187822889/whimsywrite@1249674816:ref:refs/heads/deploy/aws-ec2
#
# not the plain `repo:<owner>/<repo>:ref:...` the trust policy required. GitHub
# qualifies both halves with their numeric database ids. That form is strictly
# BETTER to pin: a login and a repository name can be renamed, and the old name
# can then be registered by someone else, who would inherit a trust policy
# naming it. A numeric id is permanent and cannot be re-registered -- so the
# fix here is not a workaround, it is the identifier we should have been
# matching on.
#
# ONE FUNCTION, TWO ROLES. Step 3's push role matches a branch ref and step 4's
# deploy role will match `environment:production`. They differ only in the
# suffix, and if each script derived the prefix itself they would drift the
# first time one was edited -- producing a role that silently trusts nothing,
# which fails closed but costs an afternoon and a CloudTrail query to find.
# Hence a shared derivation that takes the suffix as its only argument.
#
# NO FALLBACK TO THE NAME-ONLY FORM, deliberately. If `gh` is unauthenticated or
# the API call fails, these functions refuse. A fallback would quietly emit a
# subject that cannot match, and the symptom would be the same opaque
# "Not authorized" at the credential exchange -- a day later, in CI, with the
# cause a week behind us.

# Guard against being executed rather than sourced: `set -e` in the caller does
# not propagate, so a mistake here would otherwise fail silently and late.
if [[ "${BASH_SOURCE[0]}" == "${0}" ]]; then
    echo "github-subject.sh is a library; source it, do not run it." >&2
    exit 2
fi

GITHUB_OWNER=""
GITHUB_REPO=""
GITHUB_OWNER_ID=""
GITHUB_REPO_ID=""

# Read owner/repo from the git remote, then the numeric ids from the GitHub API.
#
# The slug comes from the remote rather than from an argument for the same
# reason it always did: the trust policy names it, and a typo produces a role
# that trusts a repository someone else may one day own. The IDS come from the
# API because they are the only authority on them -- there is nowhere else to
# look them up, and hard-coding them in the repository would be a value that
# silently rots if the remote is ever repointed.
gh_identity() {
    local remote slug
    remote="$(git -C "${HERE:-.}" remote get-url origin 2>/dev/null || true)"
    if [[ -z "${remote}" ]]; then
        echo "REFUSING: no 'origin' remote; the trust policy needs the owner/repo." >&2
        return 1
    fi
    slug="$(sed -E 's#^(git@|ssh://git@|https://)github\.com[:/]##; s#\.git$##' <<<"${remote}")"
    if [[ ! "${slug}" =~ ^[A-Za-z0-9._-]+/[A-Za-z0-9._-]+$ ]]; then
        echo "REFUSING: could not read owner/repo from remote ${remote} (got '${slug}')." >&2
        return 1
    fi
    GITHUB_OWNER="${slug%%/*}"
    GITHUB_REPO="${slug##*/}"

    if ! command -v gh > /dev/null 2>&1; then
        echo "REFUSING: gh is not installed, so the owner and repository ids" >&2
        echo "          cannot be read. They are not guessable and there is no" >&2
        echo "          name-only form to fall back to: see the header." >&2
        return 1
    fi
    if ! gh auth status > /dev/null 2>&1; then
        echo "REFUSING: gh is not authenticated ('gh auth login'). The owner and" >&2
        echo "          repository ids come from the GitHub API and there is no" >&2
        echo "          name-only form to fall back to: see the header." >&2
        return 1
    fi

    # Two fields, one call. --jq keeps the parsing in gh rather than adding a
    # pipe whose exit status we would then have to be careful about.
    local ids
    if ! ids="$(gh api "repos/${GITHUB_OWNER}/${GITHUB_REPO}" \
                   --jq '"\(.owner.id) \(.id)"' 2>&1)"; then
        echo "REFUSING: gh api repos/${GITHUB_OWNER}/${GITHUB_REPO} failed:" >&2
        echo "          ${ids}" >&2
        return 1
    fi
    GITHUB_OWNER_ID="${ids%% *}"
    GITHUB_REPO_ID="${ids##* }"

    # The API answering is not the same as the API answering usefully: a
    # repository the token cannot see returns a body that --jq renders as
    # "null null" with exit 0.
    if [[ ! "${GITHUB_OWNER_ID}" =~ ^[0-9]+$ || ! "${GITHUB_REPO_ID}" =~ ^[0-9]+$ ]]; then
        echo "REFUSING: GitHub returned owner id '${GITHUB_OWNER_ID}' and repo id" >&2
        echo "          '${GITHUB_REPO_ID}' for ${GITHUB_OWNER}/${GITHUB_REPO};" >&2
        echo "          both must be numeric. Can the token see the repository?" >&2
        return 1
    fi
}

# The subject claim, for a given suffix:
#   gh_subject "ref:refs/heads/deploy/aws-ec2"   -> the step 3 push role
#   gh_subject "environment:production"          -> the step 4 deploy role
gh_subject() {
    local suffix="${1:-}"
    if [[ -z "${suffix}" ]]; then
        echo "gh_subject needs a suffix, e.g. ref:refs/heads/deploy/aws-ec2" >&2
        return 2
    fi
    if [[ -z "${GITHUB_OWNER_ID}" || -z "${GITHUB_REPO_ID}" ]]; then
        echo "gh_subject called before gh_identity succeeded." >&2
        return 2
    fi
    printf 'repo:%s@%s/%s@%s:%s\n' \
        "${GITHUB_OWNER}" "${GITHUB_OWNER_ID}" \
        "${GITHUB_REPO}" "${GITHUB_REPO_ID}" "${suffix}"
}
