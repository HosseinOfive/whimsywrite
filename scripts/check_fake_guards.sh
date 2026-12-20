#!/usr/bin/env bash
# Exercise the fail-closed guards by actually booting the images.
#
# The guards are import-time, so the only honest test is to start the container
# and see whether it refuses. Asserting on the source, or on a unit-tested
# helper, would not have caught the bug this script exists because of: the
# guards were correct Python that protected nothing, because the variable they
# compared was never passed to the container at all.
#
# The discriminator is the guard's own "refusing to start" message, not merely
# "did the process die" -- a container can fail to boot for a dozen unrelated
# reasons, and a test that counts those as a pass is worse than no test.
#
#   ./scripts/check_fake_guards.sh
#
# Requires the images to exist: docker compose build
set -uo pipefail

PASS=0
FAIL=0
BOOT_TIMEOUT=25

# A key so the real client can be constructed in the no-fake cases. It is never
# used to call anything: the container is killed as soon as it boots.
DUMMY_KEY="sk-not-a-real-key-guard-test"

# run_case <expect:refuse|allow> <image> <label> [-e VAR=VAL ...]
run_case() {
  local expect="$1" image="$2" label="$3"
  shift 3

  local out
  out="$(timeout "${BOOT_TIMEOUT}" docker run --rm \
      -e "OPENAI_API_KEY=${DUMMY_KEY}" \
      "$@" "${image}" 2>&1)" || true

  local refused="no"
  if grep -q "refusing to start" <<<"${out}"; then refused="yes"; fi

  local want="no"
  if [[ "${expect}" == "refuse" ]]; then want="yes"; fi

  if [[ "${refused}" == "${want}" ]]; then
    printf '  \033[32mPASS\033[0m  %-58s (%s)\n' "${label}" "${expect}"
    PASS=$((PASS + 1))
  else
    printf '  \033[31mFAIL\033[0m  %-58s (wanted %s)\n' "${label}" "${expect}"
    printf '        last lines:\n'
    tail -4 <<<"${out}" | sed 's/^/        | /'
    FAIL=$((FAIL + 1))
  fi
}

echo
# Declared here, not in the gateway-config section below, because the FAKE_LLM
# loop uses it first: audio-tools now has a fail-closed cap of its own.
GOOD_CAP="50"                                  # the production turn cap

echo "FAKE_LLM guard - the three MCP tool servers"
echo "--------------------------------------------------------------------------------"
for svc in story knowledge audio; do
  img="sf2_prototype-${svc}-tools"
  echo "${svc}-tools:"

  # The case this script was added for: a host that simply never sets APP_ENV.
  # Elastic Beanstalk, a fresh ECS task definition, an unfinished k8s manifest.
  run_case refuse "${img}" "FAKE_LLM=1, APP_ENV unset"            -e FAKE_LLM=1
  run_case refuse "${img}" "FAKE_LLM=1, APP_ENV=production"       -e FAKE_LLM=1 -e APP_ENV=production
  run_case refuse "${img}" "FAKE_LLM=1, APP_ENV=staging"          -e FAKE_LLM=1 -e APP_ENV=staging
  run_case refuse "${img}" "FAKE_LLM=1, APP_ENV='' (empty)"       -e FAKE_LLM=1 -e APP_ENV=
  run_case refuse "${img}" "FAKE_LLM=1, APP_ENV=Development"      -e FAKE_LLM=1 -e APP_ENV=Development

  run_case allow  "${img}" "FAKE_LLM=1, APP_ENV=test"             -e FAKE_LLM=1 -e APP_ENV=test
  run_case allow  "${img}" "FAKE_LLM=1, APP_ENV=development"      -e FAKE_LLM=1 -e APP_ENV=development

  # Fail-closed must not make a normal deploy fail. No fake asked for, no
  # APP_ENV set: the FAKE_LLM guard has no opinion and the server boots.
  #
  # audio-tools additionally needs DAILY_NARRATION_CAP in these two cases, since
  # it has its own fail-closed variable and both of these say APP_ENV is not dev.
  # Passing it is not weakening the case: this section tests the FAKE_LLM guard,
  # and leaving the cap unset would make these two cases pass or fail on the
  # narration cap instead -- the usual way a test quietly stops testing the thing
  # it is named after. The cap has its own section below.
  extra=()
  [[ "${svc}" == "audio" ]] && extra=(-e "DAILY_NARRATION_CAP=${GOOD_CAP}")
  run_case allow  "${img}" "no FAKE_LLM, APP_ENV unset"                            "${extra[@]}"
  run_case allow  "${img}" "no FAKE_LLM, APP_ENV=production"      -e APP_ENV=production "${extra[@]}"
done

echo
echo "MAX_TURNS_FREE guard - ending-evaluator"
echo "--------------------------------------------------------------------------------"
img="sf2_prototype-ending-evaluator"
run_case refuse "${img}" "MAX_TURNS_FREE=2, APP_ENV unset"        -e MAX_TURNS_FREE=2
run_case refuse "${img}" "MAX_TURNS_FREE=2, APP_ENV=production"   -e MAX_TURNS_FREE=2 -e APP_ENV=production
run_case refuse "${img}" "MAX_TURNS_FREE=2, APP_ENV=staging"      -e MAX_TURNS_FREE=2 -e APP_ENV=staging
run_case allow  "${img}" "MAX_TURNS_FREE=2, APP_ENV=test"         -e MAX_TURNS_FREE=2 -e APP_ENV=test
run_case allow  "${img}" "no MAX_TURNS_FREE, APP_ENV unset"
run_case allow  "${img}" "no MAX_TURNS_FREE, APP_ENV=production"  -e APP_ENV=production

echo
echo "Gateway configuration guards - fail-closed secrets"
echo "--------------------------------------------------------------------------------"
#
# These cases import gateway.config, which is where the guard lives (it resolves
# the whole environment at import time and raises before the app object exists).
# They do NOT run uvicorn: the gateway's lifespan opens a Postgres pool, so a
# full boot needs the stack up, and a case that failed for want of a database
# would be the "the container died" test this script exists to avoid.
#
# Each case therefore discriminates on a substring of the guard's OWN message
# that names the variable and the specific rule broken -- not on "refusing to
# start", and not on the exit code alone.
#
# `python -I` so no inherited PYTHONPATH or user site dir can influence the
# import. -I also implies -P (cwd is NOT prepended to sys.path), so /app is added
# back explicitly -- without that every case fails with ModuleNotFoundError
# instead of the guard, and the two OK_BOOTS cases would report a false failure.
GOOD_DSN="postgresql://postgres:pw@db:5432/storyforge"
GOOD_REDIS="redis://:pw@redis:6379/0"
GOOD_JWT="0123456789abcdef0123456789abcdef"   # exactly 32 chars: the floor, not a real secret
SHORT_JWT="tooshort"

# config_case <expect-substring> <label> [-e VAR=VAL ...]
#   expect-substring: text that MUST appear in the output.
#     Use OK_BOOTS to assert the opposite -- that config resolved cleanly --
#     or OK_BOOTS_SECURE to also assert the resolved COOKIE_SECURE is True.
config_case() {
  local expect="$1" label="$2"
  shift 2

  local out rc
  out="$(timeout "${BOOT_TIMEOUT}" docker run --rm "$@" sf2_prototype-api \
      python -I -c 'import sys; sys.path.insert(0, "/app")
from gateway.config import settings
print("CONFIG_OK", settings.COOKIE_SECURE)' 2>&1)"
  rc=$?

  local ok="no"
  if [[ "${expect}" == "OK_BOOTS" ]]; then
    # A clean resolve: the marker printed AND the process exited 0.
    if [[ "${rc}" -eq 0 ]] && grep -q "CONFIG_OK" <<<"${out}"; then ok="yes"; fi
  elif [[ "${expect}" == "OK_BOOTS_SECURE" ]]; then
    # A clean resolve AND the right VALUE. Every other case here asserts on a
    # refusal, so none of them can see what a default actually resolves to --
    # and COOKIE_SECURE's production default is the whole protection when the
    # variable is simply absent, which is the common case on a real host.
    if [[ "${rc}" -eq 0 ]] && grep -q "CONFIG_OK True" <<<"${out}"; then ok="yes"; fi
  else
    # A refusal: the guard's own wording, AND a non-zero exit, AND no marker.
    if [[ "${rc}" -ne 0 ]] && grep -qF -- "${expect}" <<<"${out}" \
       && ! grep -q "CONFIG_OK" <<<"${out}"; then ok="yes"; fi
  fi

  if [[ "${ok}" == "yes" ]]; then
    printf '  \033[32mPASS\033[0m  %-58s (rc=%s)\n' "${label}" "${rc}"
    PASS=$((PASS + 1))
  else
    printf '  \033[31mFAIL\033[0m  %-58s (rc=%s, wanted %s)\n' "${label}" "${rc}" "${expect}"
    printf '        last lines:\n'
    tail -4 <<<"${out}" | sed 's/^/        | /'
    FAIL=$((FAIL + 1))
  fi
}

# Everything a production gateway needs, so each case below removes exactly one
# thing and the failure can only be attributed to that one thing.
PROD_ENV=(-e APP_ENV=production -e "DATABASE_URL=${GOOD_DSN}" -e "REDIS_URL=${GOOD_REDIS}" \
          -e "DAILY_TURN_CAP=${GOOD_CAP}")

config_case "JWT_SECRET is not set"      "prod, JWT_SECRET unset" \
    "${PROD_ENV[@]}"
config_case "shorter than the required 32 characters" "prod, JWT_SECRET too short" \
    "${PROD_ENV[@]}" -e "JWT_SECRET=${SHORT_JWT}"
config_case "COOKIE_SECURE=false is not permitted"    "prod, COOKIE_SECURE=false" \
    "${PROD_ENV[@]}" -e "JWT_SECRET=${GOOD_JWT}" -e COOKIE_SECURE=false
config_case "COOKIE_SECURE='yes' is not 'true' or 'false'" "prod, COOKIE_SECURE=yes (strict parse)" \
    "${PROD_ENV[@]}" -e "JWT_SECRET=${GOOD_JWT}" -e COOKIE_SECURE=yes
config_case "DATABASE_URL is not set"    "prod, DATABASE_URL unset" \
    -e APP_ENV=production -e "REDIS_URL=${GOOD_REDIS}" -e "JWT_SECRET=${GOOD_JWT}"
config_case "REDIS_URL is not set"       "prod, REDIS_URL unset" \
    -e APP_ENV=production -e "DATABASE_URL=${GOOD_DSN}" -e "JWT_SECRET=${GOOD_JWT}"

# The daily turn cap. Four ways to get it wrong, each refused BY NAME: unset,
# zero, negative, and unparseable. Zero and negative are listed separately from
# "abc" because they are the plausible mistakes -- someone typing 0 to mean
# "unlimited" is a different error from a typo, and both must stop the boot.
config_case "DAILY_TURN_CAP is not set"  "prod, DAILY_TURN_CAP unset" \
    -e APP_ENV=production -e "DATABASE_URL=${GOOD_DSN}" -e "REDIS_URL=${GOOD_REDIS}" \
    -e "JWT_SECRET=${GOOD_JWT}"
config_case "DAILY_TURN_CAP=0 is below the minimum of 1" "prod, DAILY_TURN_CAP=0" \
    -e APP_ENV=production -e "DATABASE_URL=${GOOD_DSN}" -e "REDIS_URL=${GOOD_REDIS}" \
    -e "JWT_SECRET=${GOOD_JWT}" -e DAILY_TURN_CAP=0
config_case "DAILY_TURN_CAP=-1 is below the minimum of 1" "prod, DAILY_TURN_CAP=-1" \
    -e APP_ENV=production -e "DATABASE_URL=${GOOD_DSN}" -e "REDIS_URL=${GOOD_REDIS}" \
    -e "JWT_SECRET=${GOOD_JWT}" -e DAILY_TURN_CAP=-1
config_case "DAILY_TURN_CAP='abc' is not an integer" "prod, DAILY_TURN_CAP=abc" \
    -e APP_ENV=production -e "DATABASE_URL=${GOOD_DSN}" -e "REDIS_URL=${GOOD_REDIS}" \
    -e "JWT_SECRET=${GOOD_JWT}" -e DAILY_TURN_CAP=abc
config_case "DAILY_TURN_CAP is not set"  "APP_ENV unset, DAILY_TURN_CAP unset" \
    -e "DATABASE_URL=${GOOD_DSN}" -e "REDIS_URL=${GOOD_REDIS}" -e "JWT_SECRET=${GOOD_JWT}"

# An unset APP_ENV is production. Same expectation, different route to it.
config_case "JWT_SECRET is not set"      "APP_ENV unset, JWT_SECRET unset" \
    -e "DATABASE_URL=${GOOD_DSN}" -e "REDIS_URL=${GOOD_REDIS}"

# Fail-closed must not break a normal start. These two are the regression test
# for the guards themselves.
config_case OK_BOOTS "prod, everything set"  \
    "${PROD_ENV[@]}" -e "JWT_SECRET=${GOOD_JWT}"
config_case OK_BOOTS "dev, nothing set (defaults)" \
    -e APP_ENV=development

# The DEFAULT, which no refusal case above can observe: COOKIE_SECURE absent
# under production must boot AND resolve to True. A guard that only ever
# rejects wrong values says nothing about what happens when there is no value,
# and "no value" is what a host that was never told about this flag provides.
config_case OK_BOOTS_SECURE "prod, COOKIE_SECURE unset -> True" \
    "${PROD_ENV[@]}" -e "JWT_SECRET=${GOOD_JWT}"
config_case OK_BOOTS_SECURE "APP_ENV unset, COOKIE_SECURE unset -> True" \
    -e "DATABASE_URL=${GOOD_DSN}" -e "REDIS_URL=${GOOD_REDIS}" -e "JWT_SECRET=${GOOD_JWT}" \
    -e "DAILY_TURN_CAP=${GOOD_CAP}"

echo
echo "DAILY_NARRATION_CAP - audio-tools parses its own, with the same strictness"
echo "--------------------------------------------------------------------------------"
#
# audio-tools has no gateway/config.py to lean on: it is a separate build context
# and parses this variable itself. That duplication is exactly why it needs its
# own cases -- the gateway's required_int passing says nothing about audio-tools'
# copy, and a cap that is strict in one service and lax in the other is a cap
# with a hole in it.
#
# The cap resolves at import BEFORE the OpenAI client is constructed, so the
# refusal cases need no API key: a bad cap must stop the boot on its own terms,
# not get masked by a missing credential.

# narration_cap_case <expect-substring> <label> [-e VAR=VAL ...]
#   expect = OK_BOOTS to assert a clean import, otherwise the refusal's wording.
narration_cap_case() {
  local expect="$1" label="$2"
  shift 2

  local out rc
  out="$(timeout "${BOOT_TIMEOUT}" docker run --rm "$@" sf2_prototype-audio-tools \
      python -I -c 'import sys; sys.path.insert(0, "/app")
import main
print("CAP_OK", main.DAILY_NARRATION_CAP)' 2>&1)"
  rc=$?

  local ok="no"
  if [[ "${expect}" == "OK_BOOTS" ]]; then
    if [[ "${rc}" -eq 0 ]] && grep -q "CAP_OK" <<<"${out}"; then ok="yes"; fi
  else
    if [[ "${rc}" -ne 0 ]] && grep -qF -- "${expect}" <<<"${out}" \
       && ! grep -q "CAP_OK" <<<"${out}"; then ok="yes"; fi
  fi

  if [[ "${ok}" == "yes" ]]; then
    printf '  \033[32mPASS\033[0m  %-58s (rc=%s)\n' "${label}" "${rc}"
    PASS=$((PASS + 1))
  else
    printf '  \033[31mFAIL\033[0m  %-58s (rc=%s)\n' "${label}" "${rc}"
    printf '        %s\n' "${out}" | head -6
    FAIL=$((FAIL + 1))
  fi
}

narration_cap_case "DAILY_NARRATION_CAP is not set" "prod, DAILY_NARRATION_CAP unset" \
    -e APP_ENV=production
narration_cap_case "DAILY_NARRATION_CAP=0 is below the minimum of 1" "prod, DAILY_NARRATION_CAP=0" \
    -e APP_ENV=production -e DAILY_NARRATION_CAP=0
narration_cap_case "DAILY_NARRATION_CAP=-1 is below the minimum of 1" "prod, DAILY_NARRATION_CAP=-1" \
    -e APP_ENV=production -e DAILY_NARRATION_CAP=-1
narration_cap_case "DAILY_NARRATION_CAP='abc' is not an integer" "prod, DAILY_NARRATION_CAP=abc" \
    -e APP_ENV=production -e DAILY_NARRATION_CAP=abc
narration_cap_case "DAILY_NARRATION_CAP is not set" "APP_ENV unset, DAILY_NARRATION_CAP unset"
narration_cap_case OK_BOOTS "prod, DAILY_NARRATION_CAP=10 (valid)" \
    -e APP_ENV=production -e DAILY_NARRATION_CAP=10 -e OPENAI_API_KEY=sk-dummy-not-used
narration_cap_case OK_BOOTS "dev, nothing set (default)" \
    -e APP_ENV=development -e OPENAI_API_KEY=sk-dummy-not-used

echo
echo "APP_ENV reaches the container - through COMPOSE, not docker run"
echo "--------------------------------------------------------------------------------"
#
# The case every section above STILL cannot see. Those run `docker run`, which
# passes exactly the variables named on its command line -- so "APP_ENV unset"
# there means what it says. A deployment does not use `docker run`. It uses
# Compose, and `APP_ENV=${APP_ENV:-development}` meant Compose substituted a
# PERMITTED value before the container ever started. Every guard above would
# have passed, on an image that was about to serve canned fiction in production.
#
# So this section asserts on Compose's own refusal, with an env file that lacks
# APP_ENV. Nothing is started: `config` interpolates and renders, which is where
# the substitution either happens or is refused.
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
TMP_ENV="$(mktemp)"
trap 'rm -f "${TMP_ENV}"' EXIT

# compose_case <expect:refuse|allow> <label> <env-file-contents> [extra compose args...]
compose_case() {
  local expect="$1" label="$2" contents="$3"
  shift 3
  # %b, not %s: with %s the `\n` in a case's contents stays two literal
  # characters, so "APP_ENV=" (empty) became APP_ENV='\n' -- a NON-empty value
  # that sailed past :? and reported a false failure. Compose does refuse an
  # empty value; the test was what was broken.
  printf '%b' "${contents}" > "${TMP_ENV}"

  local out rc
  out="$(cd "${REPO_ROOT}" && docker compose --env-file "${TMP_ENV}" \
      -f docker-compose.yml "$@" config -q 2>&1)"
  rc=$?

  # Discriminate on OUR message, which we put in the :? ourselves -- not on
  # "compose exited non-zero", which it also does for a typo in this file.
  local refused="no"
  if [[ "${rc}" -ne 0 ]] \
     && grep -qF "required variable APP_ENV is missing a value" <<<"${out}" \
     && grep -qF "APP_ENV must be set (development, test or production)" <<<"${out}"
  then refused="yes"; fi

  local want="no"
  if [[ "${expect}" == "refuse" ]]; then want="yes"; fi

  if [[ "${refused}" == "${want}" ]]; then
    printf '  \033[32mPASS\033[0m  %-58s (%s, rc=%s)\n' "${label}" "${expect}" "${rc}"
    PASS=$((PASS + 1))
  else
    printf '  \033[31mFAIL\033[0m  %-58s (wanted %s, rc=%s)\n' "${label}" "${expect}" "${rc}"
    printf '        last lines:\n'
    tail -4 <<<"${out}" | sed 's/^/        | /'
    FAIL=$((FAIL + 1))
  fi
}

# The deployment that forgets the variable entirely: EB environment properties
# not yet filled in, a fresh ECS task definition, an unfinished k8s manifest.
compose_case refuse "env file with no APP_ENV at all" ""
# Present but empty -- `:?` must treat that as missing, not as a value.
compose_case refuse "APP_ENV= (declared, empty)"      "APP_ENV=\n"
# A near miss. The allowlist is exact; this must not be waved through here
# either, though it is the Python guards that decide it is not development.
compose_case allow  "APP_ENV=staging (compose renders; Python refuses)" "APP_ENV=staging\n"
compose_case allow  "APP_ENV=development"             "APP_ENV=development\n"
# The e2e override must still pin test on the faked services, with the base
# file's :? satisfied from the environment like any other value.
compose_case allow  "APP_ENV=test + e2e override"     "APP_ENV=test\n" -f docker-compose.e2e.yml

echo
echo "--------------------------------------------------------------------------------"
printf '  %d passed, %d failed\n\n' "${PASS}" "${FAIL}"
[[ "${FAIL}" -eq 0 ]]
