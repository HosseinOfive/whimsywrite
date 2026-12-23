#!/usr/bin/env bash
# The release file list exists in TWO places, and they must agree.
#
#   ./infra/deploy/check_release_files.sh
#
# The `deploy` job uploads a fixed list of files to s3://<bucket>/deploy/<sha>/,
# and deploy.sh fetches a fixed list from the same prefix. They are necessarily
# separate -- one is YAML in a workflow, the other a bash array on the host --
# and nothing connects them.
#
# THE TWO FAILURES ARE NOT SYMMETRIC, which is why both directions are checked:
#
#   in RELEASE_FILES, not uploaded   every deploy dies at step 2 with a 404 from
#                                    `aws s3 cp`. Loud, immediate, obvious.
#   uploaded, not in RELEASE_FILES   the deploy SUCCEEDS. The file is simply
#                                    never fetched, so the unit is never
#                                    installed and the timer never runs. The
#                                    symptom is that the thing it was supposed
#                                    to do silently does not happen -- which,
#                                    for a file called sf2-alerts.timer, means
#                                    the monitoring is off and the only evidence
#                                    is the absence of email.
#
# The second is the one this script is for.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
DEPLOY="${HERE}/infra/deploy/deploy.sh"
WORKFLOW="${HERE}/.github/workflows/images.yml"

say() { printf '%s\n' "$*"; }
die() { printf 'check_release_files: %s\n' "$*" >&2; exit 1; }

for f in "${DEPLOY}" "${WORKFLOW}"; do
    [[ -f "${f}" ]] || die "no such file: ${f}"
done

# ── 1. what deploy.sh fetches ────────────────────────────────────────────────
# Sourced rather than grepped: the arrays are composed (RELEASE_FILES is built
# from EXEC_FILES and UNIT_FILES), so reading them as text would mean
# reimplementing bash's expansion and getting it subtly wrong. Only the
# assignments are taken, by stopping at the first line after them.
#
# `declare -p` through a subshell, so nothing from deploy.sh survives into this
# script's environment.
WANTED="$(
    set -euo pipefail
    # shellcheck disable=SC2016
    # The parameter expansions here belong to deploy.sh, not to this script.
    eval "$(sed -n '/^EXEC_FILES=/,/^RELEASE_FILES=/p' "${DEPLOY}")"
    printf '%s\n' "${RELEASE_FILES[@]}" "${COMPOSE_FILE:-docker-compose.yml}"
    # VALIDATOR is fetched by the same loop in deploy.sh, from its own variable.
    sed -n 's/^VALIDATOR="\{0,1\}\([a-z-]*\.sh\).*/\1/p' "${DEPLOY}"
)" || die "could not read the file arrays out of deploy.sh"

mapfile -t wanted < <(printf '%s\n' "${WANTED}" | sed '/^$/d' | sort -u)
(( ${#wanted[@]} > 0 )) || die "deploy.sh fetches nothing, which cannot be right"

# ── 2. what the workflow uploads ─────────────────────────────────────────────
# basename, because the workflow uploads to deploy/<sha>/$(basename f) and
# deploy.sh fetches by bare name. The paths are what differ legitimately.
mapfile -t uploaded < <(
    sed -n '/^          for f in /,/; do$/p' "${WORKFLOW}" \
        | grep -oE '[A-Za-z0-9_./-]+\.(sh|py|yml|yaml|service|timer)' \
        | xargs -n1 basename | sort -u
)
(( ${#uploaded[@]} > 0 )) || die "found no upload list in ${WORKFLOW}.
     The 'for f in ...' loop in the 'Upload the release' step is what this
     reads; if it was reformatted, fix this script with it."

say "deploy.sh fetches ${#wanted[@]} files; the workflow uploads ${#uploaded[@]}"

# ── 3. both directions ───────────────────────────────────────────────────────
# `grep -q` reads from a HERE-STRING, never a pipe: in pipefail mode grep exits
# at the first match and the writer takes a SIGPIPE, so `printf | grep -q` can
# report FAILURE on a successful match. Phase 9 found five live instances of
# that; this is not a lint.
fails=0
for f in "${wanted[@]}"; do
    if ! grep -qxF "${f}" <<< "$(printf '%s\n' "${uploaded[@]}")"; then
        say "  FETCHED BUT NEVER UPLOADED: ${f}"
        say "    every deploy would fail at step 2 with a 404 from aws s3 cp."
        fails=$((fails + 1))
    fi
done
# deploy.sh is the one legitimate exception, and naming it here rather than
# filtering it out silently is the point: it is uploaded by the same loop, but
# it is fetched by the SSM COMMAND, not by itself -- the script that deploys a
# commit is the script from that commit, so it cannot be in its own fetch list.
EXEMPT=(deploy.sh)
for f in "${uploaded[@]}"; do
    if grep -qxF "${f}" <<< "$(printf '%s\n' "${EXEMPT[@]}")"; then
        continue
    fi
    if ! grep -qxF "${f}" <<< "$(printf '%s\n' "${wanted[@]}")"; then
        say "  UPLOADED BUT NEVER FETCHED: ${f}"
        say "    the deploy would SUCCEED and this file would never reach the"
        say "    release directory. Add it to EXEC_FILES or UNIT_FILES."
        fails=$((fails + 1))
    fi
done

# ── 4. and each one exists in the repository ─────────────────────────────────
# A name in both lists that matches no file is a deploy that fails in CI's
# upload step, which is cheap -- but it is also the typo most likely to be made
# while adding a file to both lists at once.
for f in "${wanted[@]}"; do
    [[ "${f}" == "docker-compose.yml" ]] && continue   # produced by the bundle job
    found="$(find "${HERE}/infra" -name "${f}" -type f -print -quit)"
    if [[ -z "${found}" ]]; then
        say "  NO SUCH FILE IN infra/: ${f}"
        fails=$((fails + 1))
    fi
done

(( fails == 0 )) || die "${fails} disagreement(s) between deploy.sh and the workflow."
say "=== the release file lists agree, and every file exists ==="
