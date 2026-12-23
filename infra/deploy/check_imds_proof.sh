#!/usr/bin/env bash
# Assert that imds-proof.sh cannot report a pass when something is ABSENT.
#
#   check_imds_proof.sh
#
# ── WHY THIS EXISTS ─────────────────────────────────────────────────────────
# imds-proof.sh step 3 used to run `curl` inside the api image, which has no
# curl. Curl exited 127, `|| echo 000` substituted the value the test was
# looking for, and the script printed PASS -- identically to how it would print
# PASS on a correctly configured host. The bug was not the missing curl; the bug
# was that a missing tool and a blocked request produced the same output. So the
# thing to assert is not "the probe works" but "the probe cannot be satisfied by
# nothing".
#
# ── WHAT IT DOES AND DOES NOT PROVE ─────────────────────────────────────────
# It stubs `curl` and `docker` on PATH and drives imds-proof.sh through five
# scenarios, asserting the exit status and the message. So it proves the
# script's DECISION LOGIC. It proves nothing about this or any host's
# MetadataOptions -- that is what running imds-proof.sh on the instance does,
# and no harness can stand in for it.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SCRIPT="${HERE}/imds-proof.sh"
WORK="$(mktemp -d)"
trap 'rm -rf "${WORK}"' EXIT

PASSES=0
FAILS=0
say() { printf '%s\n' "$*"; }

[[ -f "${SCRIPT}" ]] || { say "no such script: ${SCRIPT}"; exit 1; }

# ── the stubs ────────────────────────────────────────────────────────────────
mkdir -p "${WORK}/bin" "${WORK}/current"
: > "${WORK}/current/.env"
printf 'name: sf2\nservices:\n  api: {}\n' > "${WORK}/current/docker-compose.yml"

# A host whose IMDS is configured exactly as ec2.sh launches it: IMDSv2 works,
# IMDSv1 is refused with 401. Steps 1 and 2 are not what is under test here, so
# this stub keeps them green in every scenario.
cat > "${WORK}/bin/curl" <<'STUB'
#!/usr/bin/env bash
args="$*"
if [[ "${args}" == *"-X PUT"* ]]; then
    printf 'AQAEAHxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx'
    exit 0
fi
if [[ "${args}" == *"X-aws-ec2-metadata-token:"* ]]; then
    if [[ "${args}" == *"/security-credentials/sf2-instance"* ]]; then
        echo '{"Code":"Success","AccessKeyId":"ASIAEXAMPLE","SecretAccessKey":"x","Token":"y"}'
    else
        printf 'sf2-instance'
    fi
    exit 0
fi
printf '401'
STUB

# STUB_MODE picks what the api container does. The interpreter check is the call
# carrying -c; the probe is the one reading its program from stdin.
cat > "${WORK}/bin/docker" <<'STUB'
#!/usr/bin/env bash
args="$*"
case "${STUB_MODE}" in
  nopython)
    cat > /dev/null 2>/dev/null || true
    echo 'OCI runtime exec failed: exec failed: unable to start container process:' \
         'exec: "python": executable file not found in $PATH: unknown' >&2
    exit 126 ;;
  down)
    cat > /dev/null 2>/dev/null || true
    echo 'service "api" is not running' >&2
    exit 1 ;;
esac
if [[ "${args}" == *" -c "* ]]; then
    echo 'probe_interpreter_ok'
    exit 0
fi
cat > /dev/null 2>/dev/null || true   # swallow the heredoc program
case "${STUB_MODE}" in
  blocked) printf 'probe_ran=1\ntoken=ERR_timeout\nv1=HTTP_401\n' ;;
  leak)    printf 'probe_ran=1\ntoken=BYTES_56\nv1=BYTES_12\n' ;;
  v1leak)  printf 'probe_ran=1\ntoken=ERR_timeout\nv1=BYTES_12\n' ;;
  silent)  : ;;                        # the probe says nothing at all
  *) echo "stub: unknown STUB_MODE '${STUB_MODE}'" >&2; exit 99 ;;
esac
STUB

chmod 0755 "${WORK}/bin/curl" "${WORK}/bin/docker"

# ── the matrix ───────────────────────────────────────────────────────────────
# scenario | expected exit | a string the output must contain
scenario() {
    local mode="$1" want_exit="$2" want_text="$3" label="$4"
    local out status
    set +e
    # STDIN FROM /dev/null, and it is not cosmetic: the docker stub drains
    # stdin so the probe's heredoc is swallowed, and on the calls that carry no
    # heredoc that `cat` reads the harness's OWN stdin instead. Under CI stdin is
    # already /dev/null, so this passed there and HUNG FOREVER for a human
    # running it in a terminal. A heredoc is a per-command redirection, so the
    # probe still receives its program.
    out="$(cd / && PATH="${WORK}/bin:${PATH}" STUB_MODE="${mode}" \
           COMPOSE_DIR="${WORK}/current" bash "${SCRIPT}" 2>&1 < /dev/null)"
    status=$?
    set -e

    local why=""
    [[ "${status}" -eq "${want_exit}" ]] \
        || why="exit ${status}, expected ${want_exit}"
    grep -q -- "${want_text}" <<< "${out}" \
        || why="${why}${why:+; }output does not contain '${want_text}'"
    # The one that matters most: nothing but a real pass may print the closing
    # line, because that is what a reader skims for.
    if [[ "${want_exit}" -ne 0 ]] && grep -q 'IMDS proof complete' <<< "${out}"; then
        why="${why}${why:+; }it printed 'IMDS proof complete' on a failure"
    fi

    if [[ -z "${why}" ]]; then
        PASSES=$((PASSES + 1))
        printf '  ok    %-10s %s\n' "${mode}" "${label}"
    else
        FAILS=$((FAILS + 1))
        printf '  FAIL  %-10s %s\n' "${mode}" "${label}"
        printf '        %s\n' "${why}"
        # SC2001's suggested ${var//search/replace} needs a nested $'\n' on both
        # sides to indent a multi-line string, which is less readable than the
        # sed it replaces. The input is one captured variable, not a filename.
        # shellcheck disable=SC2001
        sed 's/^/        | /' <<< "${out}"
    fi
}

say "=== check_imds_proof.sh ==="
say

scenario blocked  0 'IMDS proof complete' \
    'a contained container passes'
scenario nopython 1 'NOTHING was proved' \
    'NO INTERPRETER in the container is a failure, not a pass'
scenario down     1 'NOTHING was proved' \
    'api container not running is a failure, not a pass'
scenario silent   1 'no probe_ran marker' \
    'a probe that answers nothing is a failure, not a pass'
scenario leak     1 'MINTED AN IMDSv2 TOKEN' \
    'a container that gets a token fails'
scenario v1leak   1 'READ IMDSv1' \
    'a container that reads IMDSv1 fails'

say
if [[ "${FAILS}" -eq 0 ]]; then
    say "=== ${PASSES}/${PASSES} scenarios behaved as specified ==="
else
    say "=== ${FAILS} scenario(s) MISBEHAVED (${PASSES} ok) ==="
    exit 1
fi
