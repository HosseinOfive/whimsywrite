#!/usr/bin/env bash
# The parameters the production host needs, in one place.
#
# Sourced, never executed:
#
#     source "${HERE}/params.sh"
#     for name in "${PARAM_NAMES[@]}"; do ... done
#     echo "${PARAM_TYPE[JWT_SECRET]}"      # SecureString
#
# WHERE THIS LIST COMES FROM, and why it is not a judgement call. It is the set
# of ${VAR} references that SURVIVE into the rendered production bundle, minus
# IMAGE_TAG. Everything else in .env.example is either overridden by
# docker-compose.prod.yml with a literal or is a development-only convenience, so
# the instance does not need it. `check_params.py` asserts the three-way
# agreement (this list / .env.example / the rendered bundle) on every CI run, so
# the list cannot drift from the thing it describes.
#
# IMAGE_TAG IS DELIBERATELY ABSENT. deploy.sh sets it from its own <sha>
# argument. A stored IMAGE_TAG would be a second opinion about which release is
# running, and the one in Parameter Store would be the stale one.
#
# APP_ENV AND COOKIE_SECURE ARE DELIBERATELY ABSENT TOO, and this is the one
# entry here that contradicts a paragraph in .env.example -- so read both.
# .env.example warns that an env file without APP_ENV makes compose refuse with
# nine "required variable APP_ENV is missing a value" errors. That is true when
# you run TWO files (`-f docker-compose.yml -f docker-compose.prod.yml`), because
# compose interpolates the base file's ${APP_ENV:?...} before the override
# replaces it. The instance runs the ALREADY-MERGED bundle, a single file in
# which APP_ENV is the literal `production` and no ${APP_ENV} reference remains.
# Same for COOKIE_SECURE, a literal `true`. Storing them would not be harmful,
# but it would imply the container reads them from here, and it does not: the
# bundle is what decides, which is exactly the property step 1 wanted.
#
# JWT_EXPIRY_HOURS IS HERE EVEN THOUGH .env.example MARKS IT "[dev default ok]",
# and that is not an inconsistency -- it is a landmine, measured:
#
#   the bundle says         - JWT_EXPIRY_HOURS=${JWT_EXPIRY_HOURS}
#   the gateway says        JWT_EXPIRY_HOURS = int(os.getenv("JWT_EXPIRY_HOURS", "24"))
#
# With the variable absent from the env file, compose substitutes EMPTY rather
# than leaving it unset, the container receives `JWT_EXPIRY_HOURS=`, os.getenv
# returns "" (not the default, because the variable IS set), and int("") raises
#
#   ValueError: invalid literal for int() with base 10: ''
#
# at import. The gateway would refuse to start on the first production deploy,
# naming an optional variable, and it would read like a bug in the image. The
# real fix is tolerant parsing in the gateway; that is on the backlog. Until
# then the deploy supplies it explicitly.

# shellcheck disable=SC2034
# ^ FILE-WIDE, and it must sit before the first command to be read that way --
#   placed mid-file it applies to the next command only, which is a quiet way to
#   think a directive is working. Everything defined here is consumed by the
#   scripts that SOURCE this file (put-secrets.sh today, deploy-time tooling
#   later) and by check_params.py, which parses rather than sources it.
#   The linter analyses one file at a time and can see neither, so every
#   definition reads as unused. (This sentence avoids opening with the tool's
#   own name: a comment whose first word is that name is itself parsed as a
#   directive, and an unparseable one disables the checks that follow.)

if [[ "${BASH_SOURCE[0]}" == "${0}" ]]; then
    echo "params.sh is a library; source it, do not run it." >&2
    exit 2
fi

PARAM_PREFIX="/sf2/prod"

# Sorted, so every listing and diff is stable.
PARAM_NAMES=(
    DAILY_NARRATION_CAP
    DAILY_TURN_CAP
    DATABASE_URL
    ECR_REGISTRY
    GRAFANA_PASSWORD
    JWT_EXPIRY_HOURS
    JWT_SECRET
    OPENAI_API_KEY
    PINECONE_API_KEY
    PINECONE_HOST
    POSTGRES_PASSWORD
    REDIS_PASSWORD
    REDIS_URL
    SITE_DOMAIN
)

# SecureString vs String, decided per parameter rather than applied in bulk.
#
# Marking `APP_ENV=production` or `DAILY_TURN_CAP=50` SecureString would cost a
# KMS decrypt and, worse, would make "which of these actually matters" unreadable
# at a glance in the console. A reader should be able to see that four passwords,
# two API keys and two DSNs are the confidential set. The DSNs are SecureString
# because they EMBED a password, which is easy to forget when skim-reading a
# connection string.
declare -A PARAM_TYPE=(
    [DAILY_NARRATION_CAP]=String
    [DAILY_TURN_CAP]=String
    [DATABASE_URL]=SecureString
    [ECR_REGISTRY]=String
    [GRAFANA_PASSWORD]=SecureString
    [JWT_EXPIRY_HOURS]=String
    [JWT_SECRET]=SecureString
    [OPENAI_API_KEY]=SecureString
    [PINECONE_API_KEY]=SecureString
    [PINECONE_HOST]=String
    [POSTGRES_PASSWORD]=SecureString
    [REDIS_PASSWORD]=SecureString
    [REDIS_URL]=SecureString
    [SITE_DOMAIN]=String
)

# Which parameters put-secrets.sh can generate rather than prompt for, and how.
#
# HEX, NOT BASE64, for the two passwords that get EMBEDDED IN A DSN.
# `openssl rand -base64` emits the base64 alphabet, which includes `+`, `/` and
# `=` -- all legal in an env file and all wrong inside
# `postgresql://postgres:<pw>@db:5432/storyforge`, where `/` ends the authority
# section and `+` and `=` are reserved. The failure is not a clean rejection: the
# DSN parses into something that simply does not authenticate, and the symptom is
# the gateway looping on a password that looks correct in the console. Hex has
# none of those characters and 32 bytes of it is 256 bits.
#
# JWT_SECRET and GRAFANA_PASSWORD never appear in a URL, so base64 is fine there
# and gives more entropy per character. JWT_SECRET must be >= 32 characters
# (gateway/env.py enforces it); 48 bytes of base64 is 64.
declare -A PARAM_GENERATOR=(
    [JWT_SECRET]="openssl rand -base64 48"
    [POSTGRES_PASSWORD]="openssl rand -hex 32"
    [REDIS_PASSWORD]="openssl rand -hex 32"
    [GRAFANA_PASSWORD]="openssl rand -base64 24"
)

# Parameters DERIVED from others, so the two can never disagree.
#
# .env.example says of POSTGRES_PASSWORD: "It must match the password inside
# DATABASE_URL above; nothing checks that for you, and the symptom is the gateway
# failing authentication at startup." Deriving the DSN from the password removes
# that class of error rather than documenting it -- there is no second copy to
# get wrong. The templates use %s for the password.
declare -A PARAM_DERIVED_FROM=(
    [DATABASE_URL]=POSTGRES_PASSWORD
    [REDIS_URL]=REDIS_PASSWORD
)
declare -A PARAM_DERIVED_TEMPLATE=(
    [DATABASE_URL]='postgresql://postgres:%s@db:5432/storyforge'
    [REDIS_URL]='redis://:%s@redis:6379/0'
)

# Values that are configuration rather than secrets, and that this deployment has
# already decided. put-secrets.sh offers these as the default so a human is not
# retyping `production` from memory, but still lets them be overridden.
declare -A PARAM_SUGGESTED=(
    [DAILY_NARRATION_CAP]=10
    [DAILY_TURN_CAP]=50
    [JWT_EXPIRY_HOURS]=24
    [SITE_DOMAIN]=whimsywrite.hpnejatian.com
)
