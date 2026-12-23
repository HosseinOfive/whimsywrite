#!/usr/bin/env bash
# Deploy one release of sf2. RUNS ON THE INSTANCE, as root, invoked by SSM Run
# Command from CI -- or by hand through a Session Manager shell, which is the
# same path with a human typing the SHA.
#
#   deploy.sh <40-hex-commit-sha> [--dry-run]
#
# ── WHY THE INSTANCE PULLS RATHER THAN CI PUSHING ───────────────────────────
# CI never opens a connection to this host. It uploads the release to S3 and
# asks SSM to run this script; the instance fetches what it needs using its own
# instance role. That is why the security group has no port 22 and no CI
# address range in it, and why a compromised workflow cannot reach the host
# except through one document (AWS-RunShellScript) on one tagged instance.
#
# ── WHAT THIS SCRIPT IS CAREFUL ABOUT ───────────────────────────────────────
# Secrets reach the disk in exactly one place, /opt/sf2/releases/<sha>/.env,
# mode 600 and owned by root, written with `umask 077` so it is never briefly
# readable. They are never passed as command-line arguments (argv is world
# readable through /proc), never echoed, and never written to the log this
# script produces -- SSM stores that log and anyone with ssm:GetCommandInvocation
# can read it.
set -euo pipefail

SF2_ROOT="${SF2_ROOT:-/opt/sf2}"
RELEASES="${SF2_ROOT}/releases"
CURRENT="${SF2_ROOT}/current"
REGION="${AWS_DEFAULT_REGION:-us-east-1}"
PARAM_PREFIX="/sf2/prod"
COMPOSE_FILE="docker-compose.yml"
ENV_FILE=".env"
VALIDATOR="validate-params.sh"
# Overridable ONLY so the scenario harness can point it at a scratch directory.
# On the instance it is always /etc/systemd/system; a test that wrote units to
# the real one would be a test that reconfigures the machine running it.
SYSTEMD_DIR="${SYSTEMD_DIR:-/etc/systemd/system}"
# Shipped with the release and installed on promotion. They are versioned with
# the commit for the same reason deploy.sh is: a rollback should run the backup
# and drill scripts that belong to the release it rolled back to.
#
# SPLIT BY WHAT THEY ARE, because the two kinds want different modes and the
# single list could only give them one. The scripts are executed; the units are
# read by systemd, which neither needs nor wants an execute bit. The old list
# installed all five at 0700 into ${SF2_ROOT}/bin -- harmless for the units, but
# it put two systemd units in a directory of operator commands.
EXEC_FILES=(backup.sh restore-drill.sh imds-proof.sh alert-relay.py)
UNIT_FILES=(sf2-backup.service sf2-backup.timer
            sf2-alerts.service sf2-alerts.timer)
RELEASE_FILES=("${EXEC_FILES[@]}" "${UNIT_FILES[@]}")
HEALTH_TIMEOUT="${HEALTH_TIMEOUT:-180}"
SMOKE_TIMEOUT="${SMOKE_TIMEOUT:-120}"
# How many CONSECUTIVE good polls step 7 needs, and how far apart. Four at five
# seconds is fifteen seconds of continuous good news; see wait_for_containers
# for why one poll stopped being enough the moment the services got a restart
# policy. Overridable so the scenario harness does not have to wait.
HEALTH_STREAK="${HEALTH_STREAK:-4}"
HEALTH_INTERVAL="${HEALTH_INTERVAL:-5}"
DRY_RUN="no"
SHA=""

# The names this deployment cannot run without. Kept here as well as in
# infra/aws/params.sh because the instance has no copy of that file and must be
# able to refuse a half-populated Parameter Store on its own. check_params.py
# asserts the two lists agree, so they cannot drift silently.
REQUIRED_PARAMS=(
    DATABASE_URL REDIS_URL POSTGRES_PASSWORD REDIS_PASSWORD
    JWT_SECRET JWT_EXPIRY_HOURS
    OPENAI_API_KEY PINECONE_API_KEY PINECONE_HOST
    GRAFANA_PASSWORD SITE_DOMAIN ECR_REGISTRY
    DAILY_TURN_CAP DAILY_NARRATION_CAP
)
# NOT here, and the checker is what established both:
#   PINECONE_INDEX   used only by scripts/create_index.py and embed_lore.py,
#                    which are developer tooling run by hand against the dev
#                    index. No runtime service reads it, so it is not stored and
#                    must not be required -- requiring it would refuse every
#                    deploy, including the rollback.
#   APP_ENV,
#   COOKIE_SECURE    literals in docker-compose.prod.yml, deliberately not
#                    variables: an environment that can be set wrongly will be,
#                    and these two decide whether dev defaults are permitted and
#                    whether the session cookie may travel in clear.

while [[ $# -gt 0 ]]; do
    case "$1" in
        --dry-run) DRY_RUN="yes"; shift ;;
        -h|--help) sed -n '2,20p' "$0"; exit 0 ;;
        -*) echo "unknown option: $1" >&2; exit 2 ;;
        *)  SHA="$1"; shift ;;
    esac
done

say()  { printf '%s\n' "$*"; }
step() { printf '\n=== %s ===\n' "$*"; }
die()  { printf 'DEPLOY FAILED: %s\n' "$*" >&2; exit 1; }
# Announced and skipped under --dry-run. Mutating commands go through this; the
# read-only ones that only DESCRIBE state run either way, because a dry run that
# cannot tell you what it would replace is not worth running.
run()  {
    if [[ "${DRY_RUN}" == "yes" ]]; then
        printf '    would run: %s\n' "$*"
    else
        "$@"
    fi
}

# ── 1. preflight ─────────────────────────────────────────────────────────────
step "1. preflight"

[[ -n "${SHA}" ]] || die "no commit SHA given. Usage: deploy.sh <40-hex-sha>"
# The SHA decides which S3 prefix is read and which image tag is pulled, so it
# is validated before it is interpolated anywhere. 40 lowercase hex and nothing
# else: `../` or a tag name must not become part of an S3 key or a path.
[[ "${SHA}" =~ ^[0-9a-f]{40}$ ]] \
    || die "'${SHA}' is not a 40-character lowercase hex commit SHA. Images are
        tagged only by full SHA -- there is no 'latest' to fall back to."

if [[ "${EUID}" -ne 0 ]]; then
    die "must run as root: it writes ${ENV_FILE} mode 600 owned by root and
        talks to the Docker socket."
fi

for cmd in aws docker curl; do
    command -v "${cmd}" > /dev/null || die "${cmd} is not installed."
done
docker compose version > /dev/null 2>&1 \
    || die "the Compose plugin is missing. Check /opt/sf2/.user-data-status --
        it records which install path first boot took."

say "  sha:     ${SHA}"
say "  region:  ${REGION}"
say "  dry run: ${DRY_RUN}"

# GetCallerIdentity needs no IAM permission, so this works with the instance
# role as it stands and tells us the bucket without hard-coding an account id
# in a file that lives in a public repository.
ACCOUNT_ID="$(aws sts get-caller-identity --query Account --output text)"
[[ "${ACCOUNT_ID}" =~ ^[0-9]{12}$ ]] || die "could not determine the AWS account id."
BUCKET="sf2-${ACCOUNT_ID}-${REGION}"
REGISTRY="${ACCOUNT_ID}.dkr.ecr.${REGION}.amazonaws.com"
say "  bucket:  ${BUCKET}"

RELEASE_DIR="${RELEASES}/${SHA}"
# Recorded BEFORE anything changes, because it is the rollback target. A
# dangling symlink counts as no previous release: rolling back into a directory
# that is not there would replace a broken stack with no stack.
PREVIOUS=""
if [[ -L "${CURRENT}" ]] && [[ -d "$(readlink -f "${CURRENT}")" ]]; then
    PREVIOUS="$(readlink -f "${CURRENT}")"
    say "  current: ${PREVIOUS##*/}"
else
    say "  current: none -- THIS IS THE FIRST DEPLOY, so there is nothing to"
    say "           roll back to if it fails. See step 9."
fi

# ── 2. fetch the release ─────────────────────────────────────────────────────
step "2. fetching the release from s3://${BUCKET}/deploy/${SHA}/"

run install -d -m 0700 "${RELEASE_DIR}"
for f in "${COMPOSE_FILE}" "${VALIDATOR}" "${RELEASE_FILES[@]}"; do
    run aws s3 cp "s3://${BUCKET}/deploy/${SHA}/${f}" "${RELEASE_DIR}/${f}" \
        --region "${REGION}" --only-show-errors
done

# S3 CARRIES NO FILE MODE. `aws s3 cp` writes with the process umask, so every
# fetched file lands 0644 however it was committed -- which is why the operator
# scripts in a release directory on the live host could not be run as
# `./imds-proof.sh` and had to be invoked as `bash imds-proof.sh`. The installed
# copies under ${SF2_ROOT}/bin were never the problem: they were 0700, which is
# executable by root. These are the ones nobody set.
#
# 0700, not 0755, and matching the DIRECTORY rather than ${SF2_ROOT}/bin's
# convention. ${RELEASE_DIR} is already 0700 root-owned, so group and other
# cannot reach these files whatever the bits say -- but a release directory
# holds the .env beside them, and "everything in here is root-only" is a rule
# worth being able to state about a directory without exceptions in it.
#
# It covers .sh AND .py: alert-relay.py is an operator script that gets run by
# hand (`--test`, `--status`) exactly as backup.sh does, and the extension says
# nothing about that.
#
# Done here rather than only at install, because the release directory is
# where a human lands when a deploy has just failed -- `current` has not moved,
# ${SF2_ROOT}/bin still holds the PREVIOUS release's scripts, and the scripts
# belonging to the release being diagnosed are only in this directory.
#
# validate-params.sh is deliberately NOT in this list. It is sourced, never
# executed, so an execute bit on it would be decoration that implies a way of
# running it that nothing uses.
for f in "${EXEC_FILES[@]}"; do
    run chmod 0700 "${RELEASE_DIR}/${f}"
done

if [[ "${DRY_RUN}" == "no" ]]; then
    [[ -s "${RELEASE_DIR}/${COMPOSE_FILE}" ]] \
        || die "the compose file for ${SHA} is missing or empty. CI uploads it in
        the bundle job; check that the run for this SHA reached that job."
    # The images in the bundle must be the ones built for THIS commit. CI
    # substitutes IMAGE_TAG, so a bundle carrying another SHA means the upload
    # and the Run Command disagree about which release this is -- which is how
    # you deploy yesterday's images under today's SHA and see nothing wrong.
    if grep -qE ':\$\{IMAGE_TAG\}' "${RELEASE_DIR}/${COMPOSE_FILE}"; then
        die "the bundle still contains \${IMAGE_TAG}: it was never substituted,
        so the pull would look for an image literally tagged
        '\${IMAGE_TAG}'."
    fi
    WRONG="$(grep -oE "${REGISTRY//./\\.}/sf2-[a-z-]+:[0-9a-f]{40}" "${RELEASE_DIR}/${COMPOSE_FILE}" \
             | grep -v ":${SHA}\$" | head -3 || true)"
    [[ -z "${WRONG}" ]] || die "the bundle pins images from another commit:
        ${WRONG}"
    say "  compose file: $(wc -l < "${RELEASE_DIR}/${COMPOSE_FILE}") lines, all images tagged ${SHA:0:12}"
fi

# ── 3. the env file, from Parameter Store ────────────────────────────────────
step "3. writing ${ENV_FILE} from ${PARAM_PREFIX}"

# ONE derivation of what a parameter VALUE must look like, fetched with the
# release rather than copied into this script. put-secrets.sh validates at the
# prompt; this validates what actually came back, which is not the same event --
# a parameter can be overwritten by hand between the two.
if [[ "${DRY_RUN}" == "no" ]]; then
    [[ -s "${RELEASE_DIR}/${VALIDATOR}" ]] \
        || die "${VALIDATOR} was not uploaded with this release, so the values
        could not be checked. Refusing rather than deploying unvalidated
        configuration."
    # shellcheck source=/dev/null
    source "${RELEASE_DIR}/${VALIDATOR}"
fi

if [[ "${DRY_RUN}" == "yes" ]]; then
    say "    would run: aws ssm get-parameters-by-path --path ${PARAM_PREFIX}"
    say "               --recursive --with-decryption  (14 parameters)"
    say "    would write ${RELEASE_DIR}/${ENV_FILE} mode 600, root:root"
else
    # --with-decryption is what needs kms:Decrypt; the 8 SecureString values
    # come back in clear and are never printed. --output text with a tab
    # separator rather than JSON so no value passes through a shell variable
    # that might be logged by `set -x` in a future edit.
    PARAMS_TSV="$(umask 077; mktemp)"
    # shellcheck disable=SC2064
    trap "rm -f '${PARAMS_TSV}'" EXIT
    aws ssm get-parameters-by-path \
        --path "${PARAM_PREFIX}" --recursive --with-decryption \
        --region "${REGION}" \
        --query 'Parameters[].[Name,Value]' --output text > "${PARAMS_TSV}"

    # THE COUNT IS CHECKED, not assumed. get-parameters-by-path pages, and the
    # CLI's automatic pagination is a convenience rather than a guarantee: a
    # short read would write a .env missing a variable, and the first symptom
    # would be a container refusing to start with a message about APP_ENV.
    MISSING=()
    for name in "${REQUIRED_PARAMS[@]}"; do
        grep -qP "^${PARAM_PREFIX}/${name}\t" "${PARAMS_TSV}" || MISSING+=("${name}")
    done
    if [[ "${#MISSING[@]}" -gt 0 ]]; then
        die "Parameter Store is missing $(printf '%s ' "${MISSING[@]}")
        under ${PARAM_PREFIX}. Run infra/aws/put-secrets.sh --list to see what
        is stored, then put-secrets.sh --only <NAME> for each."
    fi

    ( umask 077
      : > "${RELEASE_DIR}/${ENV_FILE}"
      printf '# Written by deploy.sh for %s. DO NOT EDIT: the next deploy\n' "${SHA}" \
          >> "${RELEASE_DIR}/${ENV_FILE}"
      printf '# overwrites it from %s.\n' "${PARAM_PREFIX}" >> "${RELEASE_DIR}/${ENV_FILE}"
      while IFS=$'\t' read -r name value; do
          [[ -n "${name}" ]] || continue
          printf '%s=%s\n' "${name##*/}" "${value}" >> "${RELEASE_DIR}/${ENV_FILE}"
      done < "${PARAMS_TSV}" )
    chown root:root "${RELEASE_DIR}/${ENV_FILE}"
    chmod 600 "${RELEASE_DIR}/${ENV_FILE}"

    # Validated AFTER writing, from the file, so what is checked is what Compose
    # will read -- not what we believe we wrote.
    BAD=0
    while IFS='=' read -r name value; do
        [[ "${name}" == \#* || -z "${name}" ]] && continue
        validate_param "${name}" "${value}" || BAD=1
    done < "${RELEASE_DIR}/${ENV_FILE}"
    [[ "${BAD}" -eq 0 ]] || die "one or more parameter values failed validation
        (above). Fix them with put-secrets.sh --only <NAME> and redeploy; this
        host has NOT been changed."

    say "  wrote $(grep -c '^[A-Z]' "${RELEASE_DIR}/${ENV_FILE}") variables, mode $(stat -c %a "${RELEASE_DIR}/${ENV_FILE}"), owner $(stat -c %U "${RELEASE_DIR}/${ENV_FILE}")"
    rm -f "${PARAMS_TSV}"
    trap - EXIT
fi

# ── 4. ECR ───────────────────────────────────────────────────────────────────
step "4. authenticating to ECR"
if [[ "${DRY_RUN}" == "yes" ]]; then
    say "    would run: aws ecr get-login-password | docker login --password-stdin ${REGISTRY}"
else
    # The password goes through a pipe, never through argv: a command line is
    # readable by any process on the host for as long as it runs.
    aws ecr get-login-password --region "${REGION}" \
        | docker login --username AWS --password-stdin "${REGISTRY}" > /dev/null
    say "  logged in to ${REGISTRY}"
fi

# ── 5-6. pull, then start ────────────────────────────────────────────────────
# Compose is always invoked from the release directory with an explicit
# --env-file. The project name comes from `name: sf2` inside the bundle, which
# is why `up` from a new directory REPLACES the running stack instead of
# starting a second one beside it.
compose() { run docker compose --env-file "${ENV_FILE}" -f "${COMPOSE_FILE}" "$@"; }

step "5. pulling images for ${SHA:0:12}"
cd "${RELEASE_DIR}" 2>/dev/null || { [[ "${DRY_RUN}" == "yes" ]] || die "no ${RELEASE_DIR}"; }
# Pulling before `up` so a registry problem fails while the previous release is
# still serving, rather than half way through replacing it.
compose pull --quiet

step "6. starting the stack"
compose up -d --remove-orphans

# ── 7. health ────────────────────────────────────────────────────────────────
step "7. waiting for containers"
# ONE GOOD POLL IS NOT ENOUGH, since Phase 10 gave every service
# `restart: unless-stopped`. A container that crashes on startup and is restarted
# by Docker spends most of its life in `restarting` -- but it passes through
# `running` on the way, and with a healthcheck it reports `starting` rather than
# `unhealthy` for the first interval of each attempt. So a single poll landing in
# that window sees a crash-looping stack as a healthy one, promotes the release,
# and the smoke test then succeeds or fails depending on which container it was.
# The restart policy is still right; it just moved the cost here.
#
# Two things answer it, and they catch different failures:
#
#   * a STREAK of good polls, so a momentary `running` is not a verdict;
#   * RestartCount, UNCHANGED across the whole streak. A container can crash and
#     be restarted entirely between two polls five seconds apart and look
#     `running` in both -- the streak alone would be satisfied, and only the
#     counter moving reveals it.
#
# And "no containers at all" is now a failure. `ps -aq` printing nothing made
# the old loop report "all containers healthy or completed" and promote a
# release in which `up` had created nothing, which is the one state where
# every subsequent check is vacuous rather than wrong.
wait_for_containers() {
    local deadline=$(( SECONDS + HEALTH_TIMEOUT ))
    local bad streak=0 seen counts prev_counts="" reason=""
    while :; do
        bad=""
        counts=""
        seen=0
        # Containers that declare a healthcheck must report healthy. Those that
        # do not are judged on exit: `migrate` is a one-shot that exits 0 and
        # must NOT be read as a failure, while anything that exited non-zero is
        # one.
        while read -r cid; do
            [[ -n "${cid}" ]] || continue
            seen=$(( seen + 1 ))
            read -r name status health code restarts < <(docker inspect "${cid}" --format \
                '{{.Name}} {{.State.Status}} {{if .State.Health}}{{.State.Health.Status}}{{else}}none{{end}} {{.State.ExitCode}} {{.RestartCount}}')
            counts+=" ${name}=${restarts}"
            case "${status}:${health}" in
                running:healthy|running:none) ;;
                running:starting)  bad+=" ${name}(starting)" ;;
                exited:*)          [[ "${code}" == "0" ]] || bad+=" ${name}(exit ${code})" ;;
                *)                 bad+=" ${name}(${status}/${health})" ;;
            esac
        done < <(docker compose --env-file "${ENV_FILE}" -f "${COMPOSE_FILE}" ps -aq)

        if (( seen == 0 )); then
            bad=" no containers exist for this project"
        fi

        if [[ -n "${bad}" ]]; then
            streak=0
            reason="${bad}"
        elif [[ -n "${prev_counts}" && "${counts}" != "${prev_counts}" ]]; then
            # Good right now, and something restarted since the last look. The
            # polls before this one described a different set of processes, so
            # the streak starts again from this one.
            streak=1
            reason=" a container restarted between polls:${counts}"
        else
            streak=$(( streak + 1 ))
            reason=""
        fi
        prev_counts="${counts}"

        if (( streak >= HEALTH_STREAK )); then
            say "  all containers healthy or completed (${streak} consecutive polls, no restarts)"
            return 0
        fi
        (( SECONDS < deadline )) || {
            say "  STILL NOT READY after ${HEALTH_TIMEOUT}s (${streak}/${HEALTH_STREAK} good polls):${reason:-${bad}}"
            return 1; }
        sleep "${HEALTH_INTERVAL}"
    done
}

# ── 8. smoke test, through Caddy, over TLS ───────────────────────────────────
# THROUGH THE EDGE, not against a container port. The things most likely to be
# broken by a deploy are the ones only the full path exercises: the certificate,
# Caddy's routing to web, web's /api rewrite to the gateway, and the gateway
# reaching Postgres. A curl to 127.0.0.1:3002 would pass with all four broken.
smoke_test() {
    local domain="$1" deadline=$(( SECONDS + SMOKE_TIMEOUT )) body code
    say "  waiting for https://${domain} (certificate included -- no -k)"
    while :; do
        code="$(curl -fsS -o /dev/null -w '%{http_code}' --max-time 10 \
                "https://${domain}/" 2>/dev/null || true)"
        [[ "${code}" == "200" ]] && break
        (( SECONDS < deadline )) || { say "  the landing page never answered 200 (last: ${code:-no response})"; return 1; }
        sleep 5
    done
    say "    GET /                 200"

    body="$(curl -fsS --max-time 10 "https://${domain}/api/health" 2>/dev/null || true)"
    grep -q '"status":"ok"' <<< "${body}" \
        || { say "    GET /api/health       FAILED: ${body:-no response}"; return 1; }
    say "    GET /api/health       ok  (Caddy -> web -> gateway)"

    # The database is reached only through this route, so a gateway that is up
    # but cannot see Postgres is caught here rather than by the first visitor.
    body="$(curl -fsS --max-time 10 "https://${domain}/api/db-test" 2>/dev/null || true)"
    grep -q '"database":"connected"' <<< "${body}" \
        || { say "    GET /api/db-test      FAILED: ${body:-no response}"; return 1; }
    say "    GET /api/db-test      connected"

    # Asserted, because it is a step-4 acceptance criterion and because its
    # absence is invisible in a browser.
    # The headers are captured first rather than piped into `grep -qi`: grep
    # would exit on the match, curl would take a SIGPIPE, and pipefail would
    # report 141 -- so a response that DOES carry HSTS could fail this check and
    # roll the release back. `|| true` because a non-200 here is already covered
    # by the GET above, and an empty capture fails the grep on its own.
    local headers
    headers="$(curl -fsSI --max-time 10 "https://${domain}/" 2>/dev/null || true)"
    if grep -qi '^strict-transport-security:' <<< "${headers}"; then
        say "    HSTS header           present"
    else
        say "    HSTS header           MISSING"
        return 1
    fi
    return 0
}

OK="yes"
if [[ "${DRY_RUN}" == "yes" ]]; then
    say "    would wait for container health, then smoke-test https://<SITE_DOMAIN>/"
else
    wait_for_containers || OK="no"
    if [[ "${OK}" == "yes" ]]; then
        step "8. smoke test"
        SITE_DOMAIN="$(grep -m1 '^SITE_DOMAIN=' "${ENV_FILE}" | cut -d= -f2-)"
        [[ -n "${SITE_DOMAIN}" ]] || die "SITE_DOMAIN is not in ${ENV_FILE}"
        smoke_test "${SITE_DOMAIN}" || OK="no"
    else
        step "8. smoke test -- SKIPPED, containers are not ready"
    fi
fi

# ── 9. promote, or roll back ─────────────────────────────────────────────────
step "9. $( [[ "${OK}" == "yes" ]] && echo promote || echo "ROLL BACK" )"

if [[ "${OK}" == "yes" ]]; then
    # Replaced atomically: ln -sfn writes a new symlink and renames it over the
    # old one, so `current` is never briefly absent for anything reading it.
    run ln -sfn "${RELEASE_DIR}" "${CURRENT}"
    say "  current -> ${SHA}"

    # ── the operator scripts and the backup timer ────────────────────────────
    # Installed HERE, on success only, and not in user data. User data runs once
    # ever, so a mistake in a timer installed there could only be fixed by
    # replacing the host; installed on every successful release, a mistake is
    # fixed by deploying. On failure this is skipped, so a rolled-back release
    # does not leave its scripts behind pointing at a stack it is not running.
    #
    # 0755, and the containment is the DIRECTORY rather than the file bits:
    # ${SF2_ROOT}/bin is 0700 and owned by root, so group and other cannot reach
    # anything inside it whatever the files say. Given that, 0755 is the mode
    # worth writing -- it is what the SSM step already chmods deploy-<sha>.sh to,
    # and one convention for "an operator script on this host" is worth more than
    # a redundant bit in a second one.
    run install -d -m 0700 "${SF2_ROOT}/bin"
    for f in "${EXEC_FILES[@]}"; do
        run install -m 0755 "${RELEASE_DIR}/${f}" "${SF2_ROOT}/bin/${f}"
    done

    # The units are installed from the release rather than generated here, so
    # the ExecStart path and the directory deploy.sh installs backup.sh into are
    # reviewed together in one diff -- a unit that disagreed with the install
    # path would be a timer that silently never runs, and systemd would report
    # it as a unit that simply failed.
    if [[ "${DRY_RUN}" == "yes" ]]; then
        say "    would install ${#UNIT_FILES[@]} unit files and enable both timers"
    else
        install -d -m 0755 "${SYSTEMD_DIR}"
        # 0644: systemd reads these, it does not execute them. An execute bit
        # here would say something untrue about what the file is.
        for f in "${UNIT_FILES[@]}"; do
            install -m 0644 "${RELEASE_DIR}/${f}" "${SYSTEMD_DIR}/${f}"
        done
        systemctl daemon-reload
        # `enable --now` is idempotent: already-enabled is not an error, and the
        # timer is re-armed from the unit file in case the schedule changed.
        for t in sf2-backup.timer sf2-alerts.timer; do
            systemctl enable --now "${t}" > /dev/null 2>&1
            NEXT="$(systemctl show "${t}" -p NextElapseUSecRealtime --value 2>/dev/null || true)"
            say "  ${t} armed${NEXT:+, next run ${NEXT}}"
        done

        # THE FIRST BACKUP, ONCE, ON A HOST THAT HAS NEVER PROVEN ONE.
        #
        # alert-relay.py alerts when the marker is over 26 hours old, and says
        # nothing at all when it is ABSENT -- because on a fresh host the only
        # honest answer is "no backup has happened yet", and an alert for that
        # would fire on every new instance until 03:17 the next morning.
        #
        # That silence is only acceptable if something closes it. So the first
        # successful deploy to a host with no marker starts one backup. In the
        # BACKGROUND, via systemd rather than from this script: a pg_dump of a
        # growing database can take minutes and SSM's Run Command has a timeout,
        # so blocking here would eventually make the deploy fail for a backup
        # that was itself working.
        if [[ ! -e "${SF2_ROOT}/backups/.last-success" ]]; then
            say "  no proven backup on this host yet: starting one in the"
            say "  background (journalctl -u sf2-backup.service)"
            systemctl start --no-block sf2-backup.service || true
        fi
    fi

    [[ "${DRY_RUN}" == "yes" ]] || say "  deployed ${SHA}"
else
    if [[ -z "${PREVIOUS}" ]]; then
        # NOTHING TO ROLL BACK TO, and the stack is left exactly as it is.
        # Tearing it down would destroy the only evidence -- the container logs
        # -- and there is no previous version serving anyone to protect. The
        # symlink is deliberately NOT created, so the next deploy still sees
        # "first deploy" and this one cannot be mistaken for the running state.
        say "  THIS WAS THE FIRST DEPLOY. There is no previous release, so there"
        say "  is nothing to roll back to and the stack has been left up for"
        say "  diagnosis. ${CURRENT} was NOT created."
        say
        say "  Look at:"
        say "    docker compose --env-file ${RELEASE_DIR}/${ENV_FILE} \\"
        say "      -f ${RELEASE_DIR}/${COMPOSE_FILE} ps -a"
        say "    docker compose ... logs --tail 100 api web caddy"
        die "first deploy of ${SHA} did not come up."
    fi
    say "  rolling back to ${PREVIOUS##*/}"
    # The previous release directory still holds its own compose file and its
    # own .env, so the rollback needs no network, no S3 and no Parameter Store
    # -- which matters, because the failure being recovered from may be any of
    # those. The images are still in the local Docker cache for the same reason.
    if ( cd "${PREVIOUS}" && docker compose --env-file "${ENV_FILE}" \
            -f "${COMPOSE_FILE}" up -d --remove-orphans ); then
        say "  rolled back: ${PREVIOUS##*/} is running again"
        say "  ${CURRENT} still points at it; ${SHA} is on disk but not live."
    else
        say "  THE ROLLBACK ALSO FAILED. The host is serving nothing."
        say "  docker compose -f ${PREVIOUS}/${COMPOSE_FILE} --env-file ${PREVIOUS}/${ENV_FILE} ps -a"
    fi
    die "${SHA} did not come up; see the output above."
fi
