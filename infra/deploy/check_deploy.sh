#!/usr/bin/env bash
# The local proof for deploy.sh: drive it end to end against stubbed aws,
# docker, curl and systemctl, and assert what it did to the filesystem.
#
#   infra/deploy/check_deploy.sh
#
# ── WHY THIS IS A FILE AND NOT A PARAGRAPH ──────────────────────────────────
# Commit 5847e70's message lists five scenarios -- first deploy, second deploy,
# smoke failure, first-deploy failure, unhealthy container -- as PROVEN. The
# harness that proved them was never committed, so the claim could not be
# re-run, and the next edit to deploy.sh had nothing to check it against. The
# first such edit is the one this file accompanies.
#
# ── WHAT IT PROVES, AND WHAT IT CANNOT ──────────────────────────────────────
# It proves deploy.sh's DECISION LOGIC and the STATE IT LEAVES ON DISK: which
# symlink moves, which files are written, with which owner and which mode, and
# which of those are skipped when the release does not come up. It proves
# nothing about AWS, about ECR, about whether the stack actually serves, or
# about this or any host -- a real deploy is the only thing that does that.
#
# ── IT NEEDS TO BE ROOT, AND IT TAKES THAT ITSELF ───────────────────────────
# deploy.sh refuses to run as anyone but root, because it writes a mode-600
# .env owned by root and talks to the Docker socket. That refusal is a guard
# worth keeping, so this harness re-executes itself inside an unprivileged user
# namespace (`unshare -r`), where it is root over its own files and nothing
# else. If that is unavailable it REFUSES rather than skipping: a proof that
# quietly did not run is the failure mode check_imds_proof.sh exists to talk
# about.
#
# NOT in the `verify` job, for the same reason check_fake_guards.sh is not:
# it needs a facility of the host rather than just the repository. Run it after
# touching deploy.sh.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

if [[ "${EUID}" -ne 0 ]]; then
    if [[ -n "${SF2_PROOF_REEXEC:-}" ]]; then
        echo "re-exec under unshare did not produce uid 0 (got ${EUID})." >&2
        exit 1
    fi
    command -v unshare > /dev/null || {
        echo "this harness must be root-equivalent and unshare(1) is not" >&2
        echo "installed. Either install util-linux or run it as root." >&2
        exit 1; }
    unshare -r true 2>/dev/null || {
        echo "unshare -r failed: unprivileged user namespaces are not available" >&2
        echo "here. Run this harness as root instead (it writes only into a" >&2
        echo "mktemp -d), or on a host where they are enabled." >&2
        exit 1; }
    exec unshare -r env SF2_PROOF_REEXEC=1 bash "${BASH_SOURCE[0]}" "$@"
fi

SCRIPT="${HERE}/deploy.sh"
[[ -f "${SCRIPT}" ]] || { echo "no such script: ${SCRIPT}"; exit 1; }

WORK="$(mktemp -d)"
trap 'rm -rf "${WORK}"' EXIT

SHA_A="1111111111111111111111111111111111111111"
SHA_B="2222222222222222222222222222222222222222"
ACCOUNT="123456789012"
REGISTRY="${ACCOUNT}.dkr.ecr.us-east-1.amazonaws.com"

PASSES=0
FAILS=0
say()  { printf '%s\n' "$*"; }
ok()   { PASSES=$((PASSES + 1)); printf '    ok    %s\n' "$*"; }
bad()  { FAILS=$((FAILS + 1));   printf '    FAIL  %s\n' "$*"; }

# ── assertions ───────────────────────────────────────────────────────────────
# Written as if/else rather than `A && ok || bad`: with the short form, an
# assertion whose `ok` ever returned non-zero would ALSO report a failure, and
# the one thing a test harness may not do is report both.
is() {
    if [[ "$2" == "$3" ]]; then ok "$1"; else bad "$1 (got '$2', want '$3')"; fi
}
exists() {
    if [[ -e "$2" ]]; then ok "$1"; else bad "$1 ($2 does not exist)"; fi
}
absent() {
    if [[ ! -e "$2" ]]; then ok "$1"; else bad "$1 ($2 exists and should not)"; fi
}
said() {
    if grep -q -- "$2" <<< "${LAST_OUT}"; then ok "$1"; else bad "$1 (not in the output)"; fi
}
# What deploy.sh asked systemd to do, from the stub's log rather than from its
# own output: a `say` line is what the script CLAIMS, and these three assertions
# are about what it actually invoked.
ran() {
    if grep -qF -- "$2" "${WORK}/systemctl.log" 2>/dev/null; then
        ok "$1"
    else
        bad "$1 (systemctl was never called with: $2)"
    fi
}
never_ran() {
    if grep -qF -- "$2" "${WORK}/systemctl.log" 2>/dev/null; then
        bad "$1 (systemctl WAS called with: $2)"
    else
        ok "$1"
    fi
}
mode()  { is "$1" "$(stat -c %a   "$2" 2>/dev/null || echo missing)" "$3"; }
owner() { is "$1" "$(stat -c %U:%G "$2" 2>/dev/null || echo missing)" "$3"; }
# -x is the question that matters -- "can this be run as ./name" -- and it is
# not the same question as a mode string: a file can be 0755 on a filesystem
# mounted noexec. Asserted alongside the mode rather than instead of it.
runnable() {
    if [[ -x "$2" ]]; then
        ok "$1"
    else
        bad "$1 ($2 is not executable: mode $(stat -c %a "$2" 2>/dev/null || echo missing))"
    fi
}

# ── the fake bucket ──────────────────────────────────────────────────────────
# Written once; both SHAs read the same bytes with the tag substituted, which is
# what CI's envsubst produces.
# The files deploy.sh fetches, taken from its own arrays rather than restated.
# Only the assignments are evaluated, in a subshell, so nothing leaks into the
# harness.
#
# EACH ONE REFUSES TO RETURN AN EMPTY LIST, and that guard is not decoration.
# The first version's sed range stopped at `UNIT_FILES=`, which is now a
# TWO-LINE assignment, so the eval saw an unterminated array, failed, and
# returned nothing -- and `for f in $(exec_files)` with an empty list is not an
# error, it is a loop that runs zero times. The harness went from 72 assertions
# to 56 and reported SUCCESS. That is the same failure check_imds_proof.sh
# exists to prevent: a test that passes because something is absent.
_arrays() {
    sed -n '/^EXEC_FILES=/,/^RELEASE_FILES=/p' "${HERE}/deploy.sh"
}

_array() {
    local name="$1" out
    out="$(
        set -euo pipefail
        # shellcheck disable=SC1090
        # Only the array assignments at the top of deploy.sh are evaluated.
        eval "$(_arrays)"
        eval "printf '%s\\n' \"\${${name}[@]}\""
    )" || { printf 'HARNESS BROKEN: could not read %s from deploy.sh\n' "${name}" >&2; exit 1; }
    [[ -n "${out}" ]] || {
        printf 'HARNESS BROKEN: %s came back EMPTY. Every assertion using it\n' "${name}" >&2
        printf '  would silently be skipped, and this harness would pass.\n' >&2
        exit 1
    }
    printf '%s\n' "${out}"
}

release_files() { _array RELEASE_FILES; }
exec_files()    { _array EXEC_FILES; }
unit_files()    { _array UNIT_FILES; }

make_release() {
    local sha="$1" dir="${WORK}/bucket/deploy/$1"
    mkdir -p "${dir}"
    cat > "${dir}/docker-compose.yml" <<EOF
name: sf2
services:
  api:
    image: ${REGISTRY}/sf2-api:${sha}
  web:
    image: ${REGISTRY}/sf2-web:${sha}
EOF
    # Copied from the repository, so the harness proves what the release
    # actually ships rather than a stand-in -- and so a renamed script breaks
    # this instead of being silently untested.
    # THE LIST IS READ OUT OF deploy.sh, not written here. A hand-written copy
    # went stale the first time a file was added: every scenario failed at step
    # 2 with `install: cannot stat .../alert-relay.py`, 48 assertions down, for
    # a reason that had nothing to do with any of them. Sourcing the arrays
    # means the fixture is whatever the script under test fetches.
    local f
    for f in $(release_files); do
        cp "${HERE}/${f}" "${dir}/${f}"
    done
    cp "${HERE}/../aws/validate-params.sh" "${dir}/validate-params.sh"
    # EVERYTHING IN THE BUCKET IS 0644, which is the point of the modes
    # assertion below rather than an arbitrary choice: S3 stores no file mode,
    # so `aws s3 cp` writes with the process umask however the file was
    # committed. This emulates that faithfully, and a harness that copied the
    # repository's own 0755 would prove the opposite of what it claims.
    chmod 0644 "${dir}"/*
}

# ── the stubs ────────────────────────────────────────────────────────────────
mkdir -p "${WORK}/bin"

cat > "${WORK}/bin/aws" <<'STUB'
#!/usr/bin/env bash
set -euo pipefail
case "$1 $2" in
"sts get-caller-identity") echo "${STUB_ACCOUNT}" ;;
"s3 cp")
    # s3://<bucket>/deploy/<sha>/<file> -> deploy/<sha>/<file>. The bucket name
    # is derived by deploy.sh from the account id, so the stub drops whatever it
    # was rather than matching a literal.
    key="${3#s3://}"; key="${key#*/}"
    # install -m 0644, not cp -p: S3 has no mode to preserve.
    install -m 0644 "${STUB_BUCKET}/${key}" "$4" ;;
"ssm get-parameters-by-path") cat "${STUB_PARAMS}" ;;
"ecr get-login-password") printf 'not-a-real-password' ;;
*) echo "stub aws: unhandled '$*'" >&2; exit 97 ;;
esac
STUB

cat > "${WORK}/bin/docker" <<'STUB'
#!/usr/bin/env bash
set -uo pipefail
args="$*"
case "${args}" in
"compose version")
    echo "Docker Compose version v5.8.1" ;;
"login "*)
    # DRAINS STDIN, because real `docker login --password-stdin` does. A stub
    # that exited without reading gave the producer a SIGPIPE, which pipefail
    # turned into a failed deploy -- an intermittent exit 141 in step 4 that
    # looked exactly like a deploy bug and was a bug in the test.
    cat > /dev/null 2>/dev/null || true ;;
*" pull "*|*" pull")
    [[ "${STUB_MODE}" == "pullfail" ]] && { echo "manifest unknown" >&2; exit 1; }
    : ;;
*" up "*)
    [[ "${STUB_MODE}" == "upfail" ]] && { echo "no such image" >&2; exit 1; }
    : ;;
*" ps -aq")
    # `nocontainers` is `up` having created nothing. The old health wait read
    # an empty list as "everything is fine".
    [[ "${STUB_MODE}" == "nocontainers" ]] && exit 0
    printf 'c-api\nc-web\nc-migrate\n' ;;
"inspect "*)
    # Five fields now: name, status, health, exit code, RestartCount.
    case "$2" in
    c-migrate) echo "/sf2-migrate exited none 0 0" ;;
    c-web)
        if [[ "${STUB_MODE}" == "unhealthy" ]]; then
            echo "/sf2-web running starting 0 0"
        else
            echo "/sf2-web running healthy 0 0"
        fi ;;
    *)
        if [[ "${STUB_MODE}" == "crashloop" ]]; then
            # ALWAYS `running healthy`, with RestartCount climbing. This is the
            # case a status-only check cannot see and a single poll cannot
            # see either: between two polls the container crashed and came back,
            # and the only evidence is the counter.
            n="$(cat "${STUB_RESTARTS}" 2>/dev/null || echo 0)"
            echo $(( n + 1 )) > "${STUB_RESTARTS}"
            echo "/sf2-api running healthy 0 ${n}"
        else
            echo "/sf2-api running healthy 0 0"
        fi ;;
    esac ;;
*) echo "stub docker: unhandled '${args}'" >&2; exit 97 ;;
esac
STUB

cat > "${WORK}/bin/curl" <<'STUB'
#!/usr/bin/env bash
set -uo pipefail
args="$*"
if [[ "${args}" == *"-fsSI"* ]]; then
    printf 'HTTP/2 200\r\n'
    [[ "${STUB_MODE}" == "nohsts" ]] \
        || printf 'strict-transport-security: max-age=31536000\r\n'
    exit 0
fi
case "${args}" in
*"/api/health"*)
    [[ "${STUB_MODE}" == "smokefail" ]] && { echo '{"status":"degraded"}'; exit 0; }
    echo '{"status":"ok"}' ;;
*"/api/db-test"*)
    [[ "${STUB_MODE}" == "nodb" ]] && { echo '{"database":"unreachable"}'; exit 0; }
    echo '{"database":"connected"}' ;;
*) printf '200' ;;                      # GET / with -w '%{http_code}'
esac
STUB

# systemd is not under test and must not be touched: `systemctl enable` on the
# machine running this would reconfigure it. SYSTEMD_DIR already points at a
# scratch directory, and this makes the daemon side inert too.
cat > "${WORK}/bin/systemctl" <<'STUB'
#!/usr/bin/env bash
# Records every invocation, because two of deploy.sh's decisions are only
# visible as a systemctl call: which timers get enabled, and whether a first
# backup is started on a host with no proven backup yet. The file is the only
# evidence either happened.
[[ -n "${STUB_SYSTEMCTL_LOG:-}" ]] && printf '%s\n' "$*" >> "${STUB_SYSTEMCTL_LOG}"
[[ "${1:-}" == "show" ]] && echo "Thu 2026-12-24 03:17:00 UTC"
exit 0
STUB

chmod 0755 "${WORK}/bin"/*

# ── the parameters SSM would return ──────────────────────────────────────────
# All 14, with values that pass validate-params.sh, because deploy.sh sources
# the real validator and a value that failed it would abort every scenario for
# the wrong reason.
cat > "${WORK}/params.tsv" <<EOF
/sf2/prod/DATABASE_URL	postgresql://postgres:$(printf 'a%.0s' {1..32})@db:5432/storyforge
/sf2/prod/REDIS_URL	redis://:$(printf 'b%.0s' {1..32})@redis:6379/0
/sf2/prod/POSTGRES_PASSWORD	$(printf 'a%.0s' {1..32})
/sf2/prod/REDIS_PASSWORD	$(printf 'b%.0s' {1..32})
/sf2/prod/JWT_SECRET	$(printf 'c%.0s' {1..48})
/sf2/prod/JWT_EXPIRY_HOURS	24
/sf2/prod/OPENAI_API_KEY	sk-proof-not-a-real-key
/sf2/prod/PINECONE_API_KEY	pc-proof-not-a-real-key
/sf2/prod/PINECONE_HOST	sf2-lore-prod-abc.svc.aped-1.pinecone.io
/sf2/prod/GRAFANA_PASSWORD	$(printf 'd%.0s' {1..24})
/sf2/prod/SITE_DOMAIN	whimsywrite.example.com
/sf2/prod/ECR_REGISTRY	${REGISTRY}
/sf2/prod/DAILY_TURN_CAP	50
/sf2/prod/DAILY_NARRATION_CAP	10
EOF

# ── running one scenario ─────────────────────────────────────────────────────
# Each gets its own SF2_ROOT and its own SYSTEMD_DIR, so nothing carries over
# except where a scenario deliberately builds on a previous release.
run_deploy() {
    local sha="$1" mode="$2" root="$3" systemd="$4"
    shift 4
    : > "${WORK}/systemctl.log"
    set +e
    PATH="${WORK}/bin:${PATH}" \
    STUB_MODE="${mode}" STUB_ACCOUNT="${ACCOUNT}" \
    STUB_BUCKET="${WORK}/bucket" STUB_PARAMS="${WORK}/params.tsv" \
    STUB_RESTARTS="${WORK}/restarts" \
    STUB_SYSTEMCTL_LOG="${WORK}/systemctl.log" \
    SF2_ROOT="${root}" SYSTEMD_DIR="${systemd}" \
    AWS_DEFAULT_REGION=us-east-1 \
    HEALTH_INTERVAL="${HEALTH_INTERVAL:-0}" \
        bash "${SCRIPT}" "${sha}" "$@" > "${WORK}/out.txt" 2>&1 < /dev/null
    LAST_STATUS=$?
    set -e
    LAST_OUT="$(cat "${WORK}/out.txt")"
    # VERBOSE=1 prints what deploy.sh said. Worth having: when an assertion
    # fails the useful information is almost always a line of its output, and
    # re-running by hand means rebuilding the whole fixture.
    [[ -n "${VERBOSE:-}" ]] && sed 's/^/      | /' "${WORK}/out.txt"
    return 0
}

# The modes assertion, which is why this harness exists in its current form.
# Asserted in BOTH places a script lands, because they are set by two different
# lines for two different reasons: the release directory copy by a chmod after
# the fetch (S3 carries no mode), the ${SF2_ROOT}/bin copy by `install -m`.
assert_modes() {
    local root="$1" systemd="$2" rel="$3" f
    say "    -- file modes"
    for f in $(exec_files); do
        mode     "release ${f} is 0700"      "${rel}/${f}"      700
        runnable "release ${f} runs as ./${f}" "${rel}/${f}"
        mode     "bin/${f} is 0755"          "${root}/bin/${f}" 755
        runnable "bin/${f} runs as ./${f}"   "${root}/bin/${f}"
    done
    # Sourced, never executed. An execute bit would imply a way of running it
    # that nothing uses.
    mode "release validate-params.sh stays 0644" "${rel}/validate-params.sh" 644
    for f in $(unit_files); do
        mode   "${f} is 0644"                  "${systemd}/${f}" 644
        absent "${f} is not in bin"            "${root}/bin/${f}"
    done
    mode  ".env is 0600"      "${rel}/.env" 600
    owner ".env is root:root" "${rel}/.env" root:root
}

say "=== check_deploy.sh ==="
make_release "${SHA_A}"
make_release "${SHA_B}"

# ── S1. the first deploy ─────────────────────────────────────────────────────
say
say "  S1  first deploy, nothing to roll back to"
ROOT="${WORK}/s1"; SYS="${WORK}/s1-systemd"
mkdir -p "${ROOT}/releases" "${SYS}"
run_deploy "${SHA_A}" ok "${ROOT}" "${SYS}"
is      "exit 0"                     "${LAST_STATUS}" 0
is      "current -> ${SHA_A:0:8}"    "$(readlink "${ROOT}/current")" "${ROOT}/releases/${SHA_A}"
is      ".env holds 14 variables"    "$(grep -c '^[A-Z]' "${ROOT}/releases/${SHA_A}/.env")" 14
assert_modes "${ROOT}" "${SYS}" "${ROOT}/releases/${SHA_A}"
# BOTH timers, enabled by name. A timer file installed but never enabled is a
# unit systemd knows about and never runs, and `systemctl list-timers` does not
# show it at all -- so the only symptom of forgetting this is that the thing it
# was meant to do silently does not happen.
ran    "the backup timer was enabled"  "enable --now sf2-backup.timer"
ran    "the alert timer was enabled"   "enable --now sf2-alerts.timer"
# AND THE FIRST BACKUP IS STARTED, because the relay deliberately says nothing
# when the marker is ABSENT -- an alert for "no backup yet" would fire on every
# new instance until 03:17 the next morning. That silence is only acceptable
# because this closes it.
ran    "a first backup was started"    "start --no-block sf2-backup.service"

# ── S2. a second deploy promotes over the first ──────────────────────────────
say
say "  S2  second deploy over a live release"
# The marker S1's (stubbed) backup would have left. The negative half of the
# first-backup rule: on a host that has already proven one, a deploy must NOT
# kick off another -- that is the nightly timer's job, and a pg_dump on every
# deploy is real I/O on a burstable instance for no new information.
install -d -m 0700 "${ROOT}/backups"
touch "${ROOT}/backups/.last-success"
run_deploy "${SHA_B}" ok "${ROOT}" "${SYS}"
never_ran "no second backup once one is proven" "start --no-block sf2-backup.service"
is "exit 0"                      "${LAST_STATUS}" 0
is "current moved to ${SHA_B:0:8}" "$(readlink "${ROOT}/current")" "${ROOT}/releases/${SHA_B}"
exists "the previous release is still on disk" "${ROOT}/releases/${SHA_A}/docker-compose.yml"
assert_modes "${ROOT}" "${SYS}" "${ROOT}/releases/${SHA_B}"

# ── S3. the smoke test fails: roll back ──────────────────────────────────────
say
say "  S3  smoke test fails -> rollback, and nothing is promoted"
ROOT="${WORK}/s3"; SYS="${WORK}/s3-systemd"
mkdir -p "${ROOT}/releases" "${SYS}"
run_deploy "${SHA_A}" ok "${ROOT}" "${SYS}"            # a live release to fall back to
run_deploy "${SHA_B}" smokefail "${ROOT}" "${SYS}"
is      "exit 1"                      "${LAST_STATUS}" 1
is      "current still points at ${SHA_A:0:8}" "$(readlink "${ROOT}/current")" "${ROOT}/releases/${SHA_A}"
exists  "the failed release is on disk" "${ROOT}/releases/${SHA_B}/docker-compose.yml"
said   "it says it rolled back"          "rolling back"
# The promotion block is skipped as a whole, so the operator scripts still
# belong to the release that is actually running. Asserted by content, since
# the paths exist from S1.
is "bin/backup.sh is still the previous release's" \
   "$(cmp -s "${ROOT}/bin/backup.sh" "${ROOT}/releases/${SHA_A}/backup.sh" && echo same || echo differs)" same

# ── S4. the FIRST deploy fails: nothing to roll back to ──────────────────────
say
say "  S4  first deploy fails -> no rollback target, current NOT created"
ROOT="${WORK}/s4"; SYS="${WORK}/s4-systemd"
mkdir -p "${ROOT}/releases" "${SYS}"
run_deploy "${SHA_A}" smokefail "${ROOT}" "${SYS}"
is     "exit 1"                      "${LAST_STATUS}" 1
absent "current was not created"     "${ROOT}/current"
absent "no operator scripts were installed" "${ROOT}/bin/backup.sh"
absent "the timer was not installed" "${SYS}/sf2-backup.timer"
said   "it says the stack was left up for diagnosis" "THIS WAS THE FIRST DEPLOY"

# ── S5. a container never becomes healthy ────────────────────────────────────
say
say "  S5  a container stays unhealthy -> smoke test skipped, rollback"
ROOT="${WORK}/s5"; SYS="${WORK}/s5-systemd"
mkdir -p "${ROOT}/releases" "${SYS}"
run_deploy "${SHA_A}" ok "${ROOT}" "${SYS}"
HEALTH_TIMEOUT=0 run_deploy "${SHA_B}" unhealthy "${ROOT}" "${SYS}"
is "exit 1"                          "${LAST_STATUS}" 1
is "current still points at ${SHA_A:0:8}" "$(readlink "${ROOT}/current")" "${ROOT}/releases/${SHA_A}"
said "the smoke test was skipped, not run" "SKIPPED"

# ── S6. --dry-run mutates nothing ────────────────────────────────────────────
say
say "  S6  --dry-run changes nothing on disk"
ROOT="${WORK}/s6"; SYS="${WORK}/s6-systemd"
mkdir -p "${ROOT}/releases" "${SYS}"
run_deploy "${SHA_A}" ok "${ROOT}" "${SYS}" --dry-run
is     "exit 0"                        "${LAST_STATUS}" 0
absent "no release directory"          "${ROOT}/releases/${SHA_A}"
absent "no current symlink"            "${ROOT}/current"
absent "no bin"                        "${ROOT}/bin"
# `find`, not `ls -A | wc -l`: a filename with a newline in it would make
# `wc -l` count more entries than exist, which is the wrong way for an
# emptiness assertion to be wrong.
is     "systemd directory untouched"   "$(find "${SYS}" -mindepth 1 | wc -l)" 0

# ── S7. a bundle built for another commit ────────────────────────────────────
# Rule 2 of step 2: the images in the bundle must carry THIS sha. Proven by
# handing it a release whose compose file was built for the other one.
say
say "  S7  a bundle pinning another commit's images is refused"
ROOT="${WORK}/s7"; SYS="${WORK}/s7-systemd"
mkdir -p "${ROOT}/releases" "${SYS}"
sed -i "s/${SHA_A}/${SHA_B}/g" "${WORK}/bucket/deploy/${SHA_A}/docker-compose.yml"
run_deploy "${SHA_A}" ok "${ROOT}" "${SYS}"
is     "exit 1"                        "${LAST_STATUS}" 1
absent "nothing was promoted"          "${ROOT}/current"
said   "it names the mismatch"         "another commit"
# Put the fixture back: that sed poisoned SHA_A's release for every scenario
# after it, and the first symptom was S8's setup deploy failing for S7's reason.
make_release "${SHA_A}"

# ── S8. a crash loop that reports `running healthy` at every poll ────────────
# The one the restart policy created, and the one a status-only check cannot
# see. The stub answers `running healthy` every single time and only moves
# RestartCount, so the streak is satisfied and the counter is the sole evidence.
# HEALTH_TIMEOUT is two seconds with no sleep between polls, which is dozens of
# polls -- far more than HEALTH_STREAK -- so a pass here would mean the counter
# is not being compared at all.
say
say '  S8  a container crash-looping behind running/healthy -> rollback'
ROOT="${WORK}/s8"; SYS="${WORK}/s8-systemd"
mkdir -p "${ROOT}/releases" "${SYS}"
: > "${WORK}/restarts"
run_deploy "${SHA_A}" ok "${ROOT}" "${SYS}"
HEALTH_TIMEOUT=2 run_deploy "${SHA_B}" crashloop "${ROOT}" "${SYS}"
is   "exit 1"                            "${LAST_STATUS}" 1
is   "current still points at ${SHA_A:0:8}" "$(readlink "${ROOT}/current")" "${ROOT}/releases/${SHA_A}"
said "it names the restart between polls" "restarted between polls"
said "the smoke test was never reached"   "SKIPPED"

# ── S9. `up` created nothing at all ─────────────────────────────────────────
# `ps -aq` printing nothing used to satisfy the health wait, because an empty
# loop appends nothing to `bad`. Every check after that point is then vacuous
# rather than wrong, which is the worst way for a deploy to succeed.
say
say "  S9  no containers exist -> failure, not 'all healthy'"
ROOT="${WORK}/s9"; SYS="${WORK}/s9-systemd"
mkdir -p "${ROOT}/releases" "${SYS}"
# Two seconds with no sleep, NOT HEALTH_TIMEOUT=0, and the difference decides
# whether this scenario tests anything. At 0 the deadline expires after one poll
# and the streak alone fails the deploy, so the assertion passes even with the
# empty-list check deleted. With time for the streak to complete, only the
# `seen == 0` test can refuse -- measured both ways.
HEALTH_TIMEOUT=2 run_deploy "${SHA_A}" nocontainers "${ROOT}" "${SYS}"
is     "exit 1"                      "${LAST_STATUS}" 1
absent "current was not created"     "${ROOT}/current"
said   "it says no containers exist" "no containers exist"

say
if [[ "${FAILS}" -eq 0 ]]; then
    say "=== ${PASSES}/${PASSES} assertions held ==="
else
    say "=== ${FAILS} assertion(s) FAILED (${PASSES} ok) ==="
    exit 1
fi
