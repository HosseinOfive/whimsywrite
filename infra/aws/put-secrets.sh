#!/usr/bin/env bash
# Write the production configuration into SSM Parameter Store under /sf2/prod/.
#
#   ./infra/aws/put-secrets.sh --dry-run    print what it would do, write nothing
#   ./infra/aws/put-secrets.sh              prompt for each, then write
#   ./infra/aws/put-secrets.sh --only NAME  one parameter (how a rotation is done)
#   ./infra/aws/put-secrets.sh --list       what exists now, NAMES AND DATES ONLY
#
# Idempotent in the only sense that matters here: re-running it with the same
# answers leaves the same values, and --overwrite means an existing parameter is
# updated in place rather than erroring. Parameter Store keeps the old value as
# a previous VERSION, so a rotation is reversible.
#
# ── WHY THE PROMPT IS SILENT, AND WHY THERE IS NO --value FLAG ──────────────
# A secret passed as an argument is readable by every user on the machine for as
# long as the process lives (`ps auxww`), is written verbatim into the shell's
# history file, and ends up in `set -x` output and in any CI log that echoes the
# command. `read -rs` keeps the value in a shell variable only: it is never a
# process argument, never echoed, and never in history. That is also why the
# value reaches the AWS CLI through a FILE in a 0700 temp directory
# (`--value file://...`) rather than on the command line -- the CLI's own
# argument list is as public as any other.
#
# The one hole this leaves: the value is in the AWS CLI's memory and in the
# temp file for the moment the call takes. The file is created with a umask of
# 077 in a directory this script made with mode 700, and is removed on exit
# including on failure. A root-level compromise of the admin's laptop defeats
# this, and nothing short of that does.
#
# NOTHING IS EVER ECHOED. Not on write, not on --list, not in an error. The
# confirmation is a name, a type and a version number, which is enough to tell
# whether the write happened and nothing about what was written. If you need to
# verify a value, read it back yourself with a deliberate command; a script that
# prints secrets as a convenience is a script someone will run with a colleague
# looking at the screen.
#
# WHY SOME ARE GENERATED AND TWO ARE DERIVED. See infra/aws/params.sh: the four
# random credentials are generated here with openssl (hex for the two that get
# embedded in a DSN, because base64's `+` and `/` corrupt a URL), and
# DATABASE_URL and REDIS_URL are BUILT from the passwords rather than typed, so
# the DSN and the password it contains cannot disagree -- a mismatch .env.example
# warns about and that nothing else checks.
set -euo pipefail
umask 077

REGION="us-east-1"
KEY_ALIAS="alias/aws/ssm"

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "${HERE}/../.." && pwd)"
CHECKER="${HERE}/check_params.py"
BUNDLE="${ROOT}/deploy/docker-compose.yml"

# shellcheck source=infra/aws/params.sh
source "${HERE}/params.sh"
# What a VALUE has to look like, as opposed to which names exist. Separate file
# because deploy.sh re-uses it on the instance: the same rules run at the prompt
# and again before the running stack is touched, from ONE copy rather than two
# that drift.
# shellcheck source=infra/aws/validate-params.sh
source "${HERE}/validate-params.sh"

DRY_RUN="no"
MODE="write"
ONLY=""
while [[ $# -gt 0 ]]; do
    case "$1" in
        --dry-run) DRY_RUN="yes" ;;
        --list) MODE="list" ;;
        --only)
            shift
            ONLY="${1:-}"
            [[ -n "${ONLY}" ]] || { echo "--only takes a parameter name" >&2; exit 2; }
            ;;
        -h|--help) sed -n '2,46p' "${BASH_SOURCE[0]}"; exit 0 ;;
        *) echo "unknown argument: $1 (try --help)" >&2; exit 2 ;;
    esac
    shift
done

if [[ -n "${ONLY}" ]]; then
    found="no"
    for n in "${PARAM_NAMES[@]}"; do [[ "${n}" == "${ONLY}" ]] && found="yes"; done
    if [[ "${found}" == "no" ]]; then
        echo "REFUSING: ${ONLY} is not one of this deployment's parameters." >&2
        printf '  known: %s\n' "${PARAM_NAMES[*]}" >&2
        exit 2
    fi
fi

# ── the gate, before anything else ───────────────────────────────────────────
# The list this script writes has to be the list the bundle reads. If they
# disagree the failure is a container that starts with an empty value, which is
# either an import-time crash (JWT_EXPIRY_HOURS) or a service that looks healthy
# and fails on first use (PINECONE_HOST). Checked here, so it is impossible to
# populate Parameter Store from a stale list.
if [[ -f "${BUNDLE}" ]]; then
    echo
    echo "  checking the parameter list against .env.example and the rendered bundle:"
    if ! python3 -I "${CHECKER}" "${BUNDLE}"; then
        echo "REFUSING: the parameter list disagrees with what production reads." >&2
        exit 1
    fi
else
    echo
    echo "  NOTE: ${BUNDLE} is absent, so the three-way check was skipped."
    echo "        Run ./scripts/render_deploy_compose.sh and re-run to include it."
fi

echo
echo "  region  ${REGION}"
echo "  path    ${PARAM_PREFIX}/"
echo "  key     ${KEY_ALIAS}  (AWS-managed, free; the instance may use it only via SSM)"
[[ "${DRY_RUN}" == "yes" ]] && echo "  MODE    dry run -- nothing is written"
echo

show() { printf '      aws'; printf ' %q' "$@"; printf '\n'; }

# ── --list: names, types and versions. Never values. ────────────────────────
if [[ "${MODE}" == "list" ]]; then
    echo "  what exists under ${PARAM_PREFIX}/ (no values, by construction):"
    echo
    if [[ "${DRY_RUN}" == "yes" ]]; then
        show ssm get-parameters-by-path --path "${PARAM_PREFIX}" --region "${REGION}" \
            --query 'Parameters[].[Name,Type,Version,LastModifiedDate]' --output table
        echo
        echo "      # note: NO --with-decryption. Listing does not need values, so"
        echo "      #       it does not ask for them."
        exit 0
    fi
    aws ssm get-parameters-by-path --path "${PARAM_PREFIX}" --region "${REGION}" \
        --query 'sort_by(Parameters, &Name)[].[Name,Type,Version,LastModifiedDate]' \
        --output table
    exit 0
fi

# ── the working directory for values in flight ──────────────────────────────
WORK="$(mktemp -d)"
chmod 700 "${WORK}"
# shred, not rm: the value spent a moment in a file, and on a laptop with an
# SSD and no full-disk encryption `rm` only unlinks it. shred is best-effort on
# a journalling filesystem -- it is not a guarantee, it is the cheapest thing
# better than nothing. The real protection is mode 600 in a 700 directory for
# the few seconds the file exists.
cleanup() {
    if [[ -d "${WORK}" ]]; then
        find "${WORK}" -type f -exec shred -u {} + 2>/dev/null || true
        rm -rf "${WORK}"
    fi
}
trap cleanup EXIT INT TERM

declare -a WRITTEN=()
declare -a SKIPPED=()
declare -A VALUES=()

# Ask for one value. Never echoes it; prints only what kind of answer it got.
prompt_value() {
    local name="$1" kind="$2" suggested="${3:-}" generator="${4:-}"
    local value="" again=""

    if [[ -n "${generator}" ]]; then
        read -r -p "    ${name}: [g]enerate, [t]ype it, or [s]kip? " choice
        case "${choice}" in
            g|G|"")
                # Generated here rather than typed: a human-chosen password for
                # a database nobody logs into by hand is strictly worse than 256
                # random bits, and the generator is recorded in params.sh so the
                # method is reviewable.
                value="$(eval "${generator}")"
                echo "      generated with: ${generator}  (${#value} characters, not shown)"
                # Checked like any other value. If a generator ever produces
                # something the rules reject -- base64 for a DSN-embedded
                # password, say -- that is a bug in params.sh and it should
                # surface here rather than in production.
                if ! validate_param "${name}" "${value}"; then
                    echo "REFUSING: the generator in params.sh produced a value" >&2
                    echo "          that fails validation. This is a bug in the" >&2
                    echo "          generator, not in what you typed." >&2
                    exit 1
                fi
                ;;
            s|S) SKIPPED+=("${name}"); return 1 ;;
            *) ;;
        esac
    fi

    if [[ -z "${value}" ]]; then
        while true; do
            if [[ -n "${suggested}" ]]; then
                read -rs -p "    ${name} [${suggested}]: " value; echo
                [[ -z "${value}" ]] && value="${suggested}"
            else
                read -rs -p "    ${name}: " value; echo
            fi
            if [[ -z "${value}" ]]; then
                echo "      empty. A parameter that exists and is empty is worse than one"
                echo "      that is absent: deploy.sh's presence check would pass and the"
                echo "      container would start blank. Type a value, or Ctrl-C."
                continue
            fi
            # Confidential values are typed blind, so they are typed twice. A
            # non-secret shown as a default does not need this.
            if [[ "${kind}" == "SecureString" && -z "${suggested}" ]]; then
                read -rs -p "    ${name} (again): " again; echo
                if [[ "${value}" != "${again}" ]]; then
                    echo "      they differ. Again."
                    continue
                fi
            fi
            # Validate at the PROMPT, not at the end. Typing the value again is
            # cheap here; discovering it after fourteen writes means a rotation,
            # and discovering it on the instance means a rolled-back deploy.
            if ! validate_param "${name}" "${value}"; then
                echo
                continue
            fi
            break
        done
    fi

    VALUES["${name}"]="${value}"
    return 0
}

echo "  Values are read with a silent prompt: nothing you type is echoed, stored"
echo "  in shell history, or visible in \`ps\`. Confidential values are asked for"
echo "  twice. Press Ctrl-C at any point; nothing is written until you answer."
echo

# ── collect ─────────────────────────────────────────────────────────────────
for name in "${PARAM_NAMES[@]}"; do
    [[ -n "${ONLY}" && "${name}" != "${ONLY}" ]] && continue
    # A derived value is built after its source is known, not asked for.
    [[ -n "${PARAM_DERIVED_FROM[${name}]:-}" ]] && continue
    prompt_value "${name}" "${PARAM_TYPE[${name}]}" \
        "${PARAM_SUGGESTED[${name}]:-}" "${PARAM_GENERATOR[${name}]:-}" || true
done

for name in "${PARAM_NAMES[@]}"; do
    source_name="${PARAM_DERIVED_FROM[${name}]:-}"
    [[ -z "${source_name}" ]] && continue
    [[ -n "${ONLY}" && "${name}" != "${ONLY}" && "${source_name}" != "${ONLY}" ]] && continue
    if [[ -z "${VALUES[${source_name}]:-}" ]]; then
        # Rotating one half alone would leave the DSN pointing at the old
        # password. Refuse rather than write half a change.
        if [[ -n "${ONLY}" ]]; then
            echo
            echo "REFUSING: ${name} is derived from ${source_name}, which was not set in" >&2
            echo "          this run. Rotate them together:" >&2
            echo "              ./infra/aws/put-secrets.sh --only ${source_name}" >&2
            echo "          which rewrites ${name} from the new value as well." >&2
            exit 1
        fi
        SKIPPED+=("${name} (its source ${source_name} was skipped)")
        continue
    fi
    # shellcheck disable=SC2059  # the template is ours, from params.sh
    VALUES["${name}"]="$(printf "${PARAM_DERIVED_TEMPLATE[${name}]}" "${VALUES[${source_name}]}")"
    if ! validate_param "${name}" "${VALUES[${name}]}"; then
        echo "REFUSING: the DSN built from ${source_name} fails validation." >&2
        echo "          This is a bug in PARAM_DERIVED_TEMPLATE, not in what" >&2
        echo "          you typed." >&2
        exit 1
    fi
    echo "    ${name}: built from ${source_name} (not shown)"
done

if [[ "${#VALUES[@]}" -eq 0 ]]; then
    echo
    echo "  Nothing to write."
    exit 0
fi

# ── validate everything once more, as a set, before the first write ─────────
# The per-prompt check already ran. This is the same rules over the final map,
# and it exists because the two paths that BYPASS the prompt -- a generated
# value and a derived DSN -- are the ones whose failure would be a bug rather
# than a typo, and because nothing should reach AWS without the gate having run
# over exactly what is about to be sent.
for name in "${PARAM_NAMES[@]}"; do
    [[ -z "${VALUES[${name}]:-}" ]] && continue
    if ! validate_param "${name}" "${VALUES[${name}]}"; then
        echo >&2
        echo "REFUSING: nothing was written." >&2
        exit 1
    fi
done

# ── write ───────────────────────────────────────────────────────────────────
echo
echo "  writing ${#VALUES[@]} parameter(s):"
echo
for name in "${PARAM_NAMES[@]}"; do
    value="${VALUES[${name}]:-}"
    [[ -z "${value}" ]] && continue
    kind="${PARAM_TYPE[${name}]}"
    full="${PARAM_PREFIX}/${name}"
    file="${WORK}/${name}"
    printf '%s' "${value}" > "${file}"

    if [[ "${DRY_RUN}" == "yes" ]]; then
        printf '    %-22s %s\n' "${name}" "${kind}"
        if [[ "${kind}" == "SecureString" ]]; then
            show ssm put-parameter --name "${full}" --type SecureString \
                --key-id "${KEY_ALIAS}" --overwrite --region "${REGION}" \
                --value "file://<a 0600 file in a 0700 tmpdir>"
        else
            show ssm put-parameter --name "${full}" --type String \
                --overwrite --region "${REGION}" \
                --value "file://<a 0600 file in a 0700 tmpdir>"
        fi
        WRITTEN+=("${name}")
        continue
    fi

    if [[ "${kind}" == "SecureString" ]]; then
        version="$(aws ssm put-parameter --name "${full}" --type SecureString \
            --key-id "${KEY_ALIAS}" --overwrite --region "${REGION}" \
            --value "file://${file}" --query Version --output text)"
    else
        version="$(aws ssm put-parameter --name "${full}" --type String \
            --overwrite --region "${REGION}" \
            --value "file://${file}" --query Version --output text)"
    fi
    printf '    %-22s %-12s version %s\n' "${name}" "${kind}" "${version}"
    WRITTEN+=("${name}")
done

echo
echo "  --------------------------------------------------------------------------"
echo "  WROTE (names only): ${WRITTEN[*]}"
if [[ "${#SKIPPED[@]}" -gt 0 ]]; then
    echo
    echo "  SKIPPED: ${SKIPPED[*]}"
    echo "  A skipped parameter is ABSENT, not empty. deploy.sh refuses to touch the"
    echo "  running stack while any required name is missing, so an incomplete run"
    echo "  blocks the deploy rather than half-configuring it."
fi
echo
echo "  No value was printed by this script, and none is in your shell history."
echo
echo "  To confirm what exists:   ./infra/aws/put-secrets.sh --list"
echo "  To rotate one:            ./infra/aws/put-secrets.sh --only JWT_SECRET"
echo "                            then redeploy -- the instance reads these at"
echo "                            deploy time, not continuously, so a rotation"
echo "                            takes effect on the next release and the old"
echo "                            value stays live until then."
echo "  --------------------------------------------------------------------------"
echo
