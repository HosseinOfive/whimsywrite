#!/usr/bin/env bash
# Prove a backup can actually be restored. Reads the newest object under
# backups/ (or a path given as an argument), restores it into a THROWAWAY
# Postgres container, checks the result, and destroys the container.
#
#   restore-drill.sh [path-to-a-.sql.gz]
#
# ── A BACKUP NOBODY HAS RESTORED IS NOT A BACKUP ────────────────────────────
# Every failure mode of this pipeline is silent. A dump of a stopped container
# is a valid empty gzip. A dump taken with the wrong credentials is a valid
# dump of nothing. A schema change can make an old dump unrestorable. None of
# that is visible in the backup log, in S3, or on a dashboard -- it is visible
# the first time somebody needs the data, which is the worst possible moment to
# find out. So this runs the restore, and it runs it to completion.
#
# ── IT CANNOT TOUCH PRODUCTION ──────────────────────────────────────────────
# The restore target is a container this script creates, with its own name, its
# own volume and NO network in common with the stack. It never connects to the
# running db container, and it refuses to start if the name it wants is already
# taken. The production database is not reachable from anything here.
set -euo pipefail

REGION="${AWS_DEFAULT_REGION:-us-east-1}"
SF2_ROOT="${SF2_ROOT:-/opt/sf2}"
DRILL_NAME="sf2-restore-drill"
DRILL_PASS="drill-$(head -c 12 /dev/urandom | base64 | tr -dc 'a-zA-Z0-9')"
# Pinned to the same major version the stack runs. A dump restores into its own
# major version or newer, never older, so this is read from the compose file
# rather than guessed.
PG_IMAGE="${PG_IMAGE:-}"
WORK=""

die() { printf 'RESTORE DRILL FAILED: %s\n' "$*" >&2; exit 1; }
say() { printf '%s\n' "$*"; }

cleanup() {
    docker rm -f "${DRILL_NAME}" > /dev/null 2>&1 || true
    [[ -n "${WORK}" ]] && rm -rf "${WORK}"
}
trap cleanup EXIT

say "=== sf2 restore drill $(date -u +%Y-%m-%dT%H:%M:%SZ) ==="

command -v docker > /dev/null || die "docker is not installed."
# Refused rather than removed: a container with this name means a previous
# drill was interrupted, and its logs may be the only record of why. Removing
# it automatically would destroy that to save one command.
docker inspect "${DRILL_NAME}" > /dev/null 2>&1 \
    && die "a container named ${DRILL_NAME} already exists, so a previous drill
    was interrupted. Read it, then remove it:
        docker logs ${DRILL_NAME} | tail -30
        docker rm -f ${DRILL_NAME}"

WORK="$(umask 077; mktemp -d)"

# ── 1. the dump ──────────────────────────────────────────────────────────────
if [[ -n "${1:-}" ]]; then
    DUMP="$1"
    [[ -f "${DUMP}" ]] || die "no such file: ${DUMP}"
    say "  using ${DUMP}"
else
    ACCOUNT_ID="$(aws sts get-caller-identity --query Account --output text)"
    BUCKET="sf2-${ACCOUNT_ID}-${REGION}"
    # Newest by LastModified, not by name. The names sort correctly today
    # because they are UTC timestamps, but the ordering the drill depends on
    # should be the one S3 records rather than one our naming happens to give.
    KEY="$(aws s3api list-objects-v2 --bucket "${BUCKET}" --prefix backups/ \
        --region "${REGION}" \
        --query 'sort_by(Contents,&LastModified)[-1].Key' --output text)"
    [[ -n "${KEY}" && "${KEY}" != "None" ]] \
        || die "there are no objects under s3://${BUCKET}/backups/. Run
    ${SF2_ROOT}/bin/backup.sh first, or wait for tonight's timer."
    say "  newest backup: s3://${BUCKET}/${KEY}"
    DUMP="${WORK}/dump.sql.gz"
    aws s3 cp "s3://${BUCKET}/${KEY}" "${DUMP}" --region "${REGION}" --only-show-errors
fi

gzip -t "${DUMP}" 2>/dev/null || die "${DUMP} is not a valid gzip stream."
say "  $(stat -c %s "${DUMP}") bytes, gzip intact"

# ── 2. which Postgres ────────────────────────────────────────────────────────
if [[ -z "${PG_IMAGE}" ]]; then
    COMPOSE="${SF2_ROOT}/current/docker-compose.yml"
    if [[ -f "${COMPOSE}" ]]; then
        PG_IMAGE="$(grep -oE 'image:[[:space:]]*(postgres|.*/sf2-db)[^[:space:]]*' "${COMPOSE}" \
                    | head -1 | awk '{print $2}')"
    fi
fi
[[ -n "${PG_IMAGE}" ]] || die "could not work out which Postgres image the stack
    runs. Pass it: PG_IMAGE=postgres:17-alpine ${0##*/}"
say "  restoring into a throwaway ${PG_IMAGE}"

# ── 3. the throwaway ─────────────────────────────────────────────────────────
# NO --network: it joins the default bridge and shares nothing with the stack.
# NO published port: nothing outside this host can reach it. Its password is
# random and lives only in this process.
#
# AND NO VOLUME. It writes to the container's own layer, which `docker rm`
# takes with it. A named volume was the first version and it was wrong twice
# over: `docker volume rm` immediately after `docker rm` can lose a race with
# the daemon still releasing it, and the leftover then holds a half-initialised
# cluster from the FAILED run -- which the next drill mounts, Postgres refuses
# to start on, and the drill reports as "never came up" on a backup that is
# perfectly fine. A drill that fails because of the previous drill is worse than
# no drill, because it trains you to ignore it. Nothing here needs to outlive
# the container; that is what "throwaway" means.
docker run -d --name "${DRILL_NAME}" \
    -e POSTGRES_PASSWORD="${DRILL_PASS}" \
    -e POSTGRES_DB=storyforge \
    "${PG_IMAGE}" > /dev/null

# -h 127.0.0.1, AND THAT IS THE WHOLE POINT OF THIS LOOP.
#
# The official Postgres entrypoint runs initdb and then starts a TEMPORARY
# server to apply initialisation, and that temporary server listens ONLY on the
# unix socket. A plain `pg_isready -U postgres` connects over the socket, so it
# succeeds against the temporary server -- which is then shut down and replaced
# by the real one. The drill broke out of this loop in that window and began
# restoring into a server that was going away, failing with
#
#     FATAL:  the database system is shutting down
#
# and reporting a perfectly good backup as NOT RESTORABLE. Checking over TCP
# cannot be fooled by it, because the temporary server is not listening there.
# Found by running the drill three times in a row; the first failed and the
# other two passed, which is exactly what a readiness race looks like.
say "  waiting for it to accept TCP connections (not the initdb temp server)"
for _ in $(seq 1 60); do
    docker exec "${DRILL_NAME}" pg_isready -h 127.0.0.1 -U postgres -q 2>/dev/null && break
    sleep 1
done
if ! docker exec "${DRILL_NAME}" pg_isready -h 127.0.0.1 -U postgres -q 2>/dev/null; then
    # Printed HERE, not referred to. The cleanup trap removes this container on
    # the way out, so telling the reader to run `docker logs` on it would name a
    # container that no longer exists by the time they read the message.
    say "  --- the last 15 lines of its log ---"
    docker logs "${DRILL_NAME}" 2>&1 | tail -15 | sed 's/^/    /'
    die "the throwaway Postgres never came up (log above)."
fi

# ── 4. restore ───────────────────────────────────────────────────────────────
# ON_ERROR_STOP=1 so a broken dump fails here rather than leaving a half
# restored database that then passes a row count by accident.
say "  restoring"
if ! gzip -dc "${DUMP}" \
     | docker exec -i -e PGPASSWORD="${DRILL_PASS}" "${DRILL_NAME}" \
         psql -U postgres -d storyforge -v ON_ERROR_STOP=1 -q > "${WORK}/restore.log" 2>&1; then
    say "  --- the last 20 lines of the restore ---"
    tail -20 "${WORK}/restore.log" | sed 's/^/    /'
    die "psql refused the dump. The backup is NOT restorable."
fi
say "  restored with no errors"

# ── 5. check what arrived ────────────────────────────────────────────────────
# The schema has five tables as of Phase 9 (audio_cache is deliberately not
# migrated -- see CLAUDE.md). The drill asserts the ones the application cannot
# run without rather than a count, so adding a table does not fail the drill
# while a MISSING table still does.
EXPECTED=(users games turns)
MISSING=()
for tbl in "${EXPECTED[@]}"; do
    # `<<<` rather than a pipe: `grep -q` exits on the match, the producer
    # takes a SIGPIPE, and pipefail turns that into a non-zero pipeline -- so a
    # table that IS present can be reported missing.
    grep -q "^${tbl}$" <<< "$(docker exec -e PGPASSWORD="${DRILL_PASS}" "${DRILL_NAME}" \
        psql -U postgres -d storyforge -tAc "SELECT to_regclass('public.${tbl}')" \
        2>/dev/null)" || MISSING+=("${tbl}")
done
[[ "${#MISSING[@]}" -eq 0 ]] \
    || die "restored, but these tables are absent: ${MISSING[*]}"

say
say "  table                rows"
for tbl in "${EXPECTED[@]}" genres; do
    n="$(docker exec -e PGPASSWORD="${DRILL_PASS}" "${DRILL_NAME}" \
        psql -U postgres -d storyforge -tAc "SELECT count(*) FROM ${tbl}" 2>/dev/null || echo '-')"
    printf '  %-20s %s\n' "${tbl}" "${n}"
done

# Genres are seeded by the migration, so an empty genres table means the dump
# predates a working migrate step -- restorable, but not a database the app
# could serve from.
GENRES="$(docker exec -e PGPASSWORD="${DRILL_PASS}" "${DRILL_NAME}" \
    psql -U postgres -d storyforge -tAc "SELECT count(*) FROM genres" 2>/dev/null || echo 0)"
[[ "${GENRES}" -ge 1 ]] \
    || die "the restore has no genres. The application cannot serve from this."

say
say "=== RESTORE DRILL PASSED ==="
say "  The throwaway container and its volume are being removed now."
