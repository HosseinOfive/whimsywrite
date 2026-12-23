#!/usr/bin/env bash
# One nightly backup of the production database. Installed by deploy.sh and run
# by sf2-backup.timer; safe to run by hand at any time.
#
#   backup.sh [--dry-run]
#
# ── WHY pg_dump AND NOT AN EBS SNAPSHOT ─────────────────────────────────────
# A snapshot of a running Postgres volume is crash-consistent, not
# transaction-consistent: it restores like a server that lost power, which
# usually works and sometimes does not. pg_dump produces a logical dump that is
# consistent by construction, restores into any Postgres of the same major
# version, and -- the part that matters for a portfolio project -- can be
# inspected. It also survives the instance being replaced, which a snapshot
# tied to a deleted volume does not.
#
# ── WHY IT IS NOT IN USER DATA ──────────────────────────────────────────────
# User data runs once, ever. A backup script installed there could never be
# fixed without replacing the host. deploy.sh installs this on every release,
# idempotently, so a mistake here is fixed by deploying.
set -euo pipefail

SF2_ROOT="${SF2_ROOT:-/opt/sf2}"
CURRENT="${SF2_ROOT}/current"
LOCAL_DIR="${SF2_ROOT}/backups"
REGION="${AWS_DEFAULT_REGION:-us-east-1}"
KEEP_LOCAL_DAYS="${KEEP_LOCAL_DAYS:-3}"
DRY_RUN="no"
[[ "${1:-}" == "--dry-run" ]] && DRY_RUN="yes"

die() { printf 'BACKUP FAILED: %s\n' "$*" >&2; exit 1; }
say() { printf '%s\n' "$*"; }

say "=== sf2 backup $(date -u +%Y-%m-%dT%H:%M:%SZ) ==="

[[ "${EUID}" -eq 0 ]] || die "must run as root (it reads .env, mode 600)."
[[ -d "${CURRENT}" ]] || die "${CURRENT} does not point at a release. Nothing has
    been deployed successfully yet, so there is no database to back up."

cd "$(readlink -f "${CURRENT}")"
[[ -f .env ]] || die "no .env in $(pwd)"

ACCOUNT_ID="$(aws sts get-caller-identity --query Account --output text)"
BUCKET="sf2-${ACCOUNT_ID}-${REGION}"
STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
NAME="sf2-${STAMP}.sql.gz"
OUT="${LOCAL_DIR}/${NAME}"

install -d -m 0700 "${LOCAL_DIR}"

if [[ "${DRY_RUN}" == "yes" ]]; then
    say "  would dump the db container to ${OUT}"
    say "  would upload to s3://${BUCKET}/backups/${NAME}"
    exit 0
fi

# -T: no TTY, so the stream is bytes rather than a terminal session. --clean
# --if-exists so the dump can be replayed into a database that already has the
# schema, which is what the restore drill does.
#
# umask 077 BEFORE the redirection: the file must never exist world-readable,
# not even for the instant between creation and a later chmod. A database dump
# is every user record this site holds.
( umask 077
  docker compose --env-file .env -f docker-compose.yml exec -T db \
      pg_dump -U postgres --clean --if-exists storyforge 2>/dev/null | gzip -9 > "${OUT}" )

# pg_dump's exit status is lost to the pipe, so the dump is judged on the
# artefact instead: a gzip that does not decompress, or one with no COPY/CREATE
# in it, is a failed backup no matter what any exit code said. This is the check
# that catches "the database container was not running" -- which produces a
# perfectly valid, perfectly empty gzip.
gzip -t "${OUT}" 2>/dev/null || die "${OUT} is not a valid gzip stream."
SIZE="$(stat -c %s "${OUT}")"
[[ "${SIZE}" -gt 1000 ]] || die "${OUT} is only ${SIZE} bytes. A dump of this
    schema is never that small -- the db container was probably not running."
# PROCESS SUBSTITUTION, NOT A PIPE, and this one is a live bug rather than a
# lint. `grep -q` stops at the first match -- which is near the top of a dump --
# and `gzip -dc` then takes a SIGPIPE and exits 141. Under `set -o pipefail` the
# pipeline's status is that 141, so a PERFECTLY GOOD backup is declared "not a
# schema dump", and the larger the dump the more reliably it happens. Whether
# the gzip decompresses is already answered by `gzip -t` above, so nothing is
# lost by taking gzip out of the status.
grep -qE '^(CREATE TABLE|COPY )' < <(gzip -dc "${OUT}") \
    || die "${OUT} contains no CREATE TABLE or COPY. It is not a schema dump."
TABLES="$(gzip -dc "${OUT}" | grep -c '^CREATE TABLE' || true)"
say "  dumped ${NAME}: ${SIZE} bytes, ${TABLES} tables"

# SSE-S3 is on by default on the bucket; naming it here would be a second place
# to get it wrong. The bucket policy already denies any non-TLS request.
aws s3 cp "${OUT}" "s3://${BUCKET}/backups/${NAME}" \
    --region "${REGION}" --only-show-errors
REMOTE_SIZE="$(aws s3api head-object --bucket "${BUCKET}" --key "backups/${NAME}" \
    --region "${REGION}" --query ContentLength --output text)"
[[ "${REMOTE_SIZE}" == "${SIZE}" ]] \
    || die "uploaded ${SIZE} bytes but S3 reports ${REMOTE_SIZE}."
say "  uploaded s3://${BUCKET}/backups/${NAME} (${REMOTE_SIZE} bytes, verified)"

# THE MARKER IS TOUCHED HERE AND NOWHERE ELSE: after the gzip was validated,
# after the size check, and after S3 confirmed the uploaded length. Its mtime
# therefore means "a backup was PROVEN at this time", not "a backup was
# attempted". alert-relay.py reads it, and that distinction is what makes the
# stale-backup alert worth having -- a run that uploaded a valid, perfectly
# empty gzip would satisfy systemd's Result=success and would not get here.
touch "${LOCAL_DIR}/.last-success"

# Local copies are a convenience for a fast restore; S3 is the backup. The
# bucket's lifecycle rule expires backups/ after 30 days, so retention lives in
# one place rather than being half here and half there.
find "${LOCAL_DIR}" -name 'sf2-*.sql.gz' -type f -mtime "+${KEEP_LOCAL_DAYS}" -print -delete \
    | sed 's/^/  pruned local /'
say "=== backup complete ==="
