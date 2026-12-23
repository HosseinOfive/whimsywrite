#!/usr/bin/env bash
# What a production parameter's VALUE has to look like.
#
# Sourced, never executed:
#
#     source "${HERE}/validate-params.sh"
#     validate_param PINECONE_HOST "$value" || exit 1      # names the problem
#     validate_all                                          # over a NAME=value map
#
# ── WHY THIS EXISTS, AND WHAT IT COST TO LEARN ──────────────────────────────
# params.sh answers "which parameters exist" and check_params.py answers
# "does that list match what production reads". Neither looks at a VALUE, and
# on the first real run of put-secrets.sh PINECONE_HOST was entered wrong
# twice:
#
#   1. as the dev index's NAME   (storyforge-lore)
#   2. as the dev index's HOST   (storyforge-lore-....svc....pinecone.io)
#
# Those are two different mistakes and they need two different rules, which is
# the whole shape of this file. A name is not a host, so the SHAPE rule catches
# the first: no dots, no `.pinecone.io`, nothing that could address anything.
# But the second is a perfectly well-formed Pinecone host -- it would pass every
# shape rule ever written, connect successfully, and serve the DEVELOPMENT
# index to production readers. Only an explicit "this is the wrong index" rule
# catches it.
#
# That is the same lesson as step 3's trust policy, in a different place: shape
# alone cannot catch a value that is well-formed and wrong. There the fix was
# --expect-sub against the live API; here there is no API to ask, so the rule is
# a deny-list of markers that identify the dev resources by name.
#
# A WRONG PINECONE_HOST FAILS SILENTLY, which is why it is worth a guard at all.
# knowledge-tools starts cleanly, the site works, stories generate -- and lore
# search either returns nothing or returns somebody else's corpus. There is no
# crash, no 500 and no metric that moves. Compare POSTGRES_PASSWORD, which fails
# loudly on the first connection and cannot be deployed by accident.
#
# ── FAIL CLOSED, AND WHY THAT IS SAFE HERE ──────────────────────────────────
# Every rule below REFUSES rather than warns. The usual argument against strict
# value validation is that it blocks a legitimate value the author did not
# foresee -- a vendor changing a key prefix, say. So the rules are deliberately
# split:
#
#   * STRUCTURAL rules (a hostname is a hostname, 12 digits are 12 digits, an
#     integer is an integer) assert things that cannot change without the
#     consuming code changing too.
#   * PLACEHOLDER rules reject the literal strings .env.example ships. Those can
#     never be a real value by construction.
#   * DEV-MARKER rules name this project's own development resources. They
#     change only when we rename something, and then this file is part of that
#     rename.
#
# What is NOT asserted: the internal format of an OpenAI or Pinecone API key. A
# vendor can change that without telling us, and a guard that blocks a valid new
# key would stop a deploy for something nobody can act on. Those get the
# placeholder and whitespace checks only.

if [[ "${BASH_SOURCE[0]}" == "${0}" ]]; then
    echo "validate-params.sh is a library; source it, do not run it." >&2
    exit 2
fi

# A DNS hostname: labels of alphanumerics and hyphens, dot-separated, no leading
# or trailing hyphen in a label, at least two labels, 1-253 characters overall.
# Deliberately NOT a URL: SITE_DOMAIN is interpolated into a Caddy site address
# and into Grafana's root URL, both of which add their own scheme.
_RE_HOSTNAME='^[A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?(\.[A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?)+$'

# <12 digits>.dkr.ecr.<region>.amazonaws.com -- the only form that can be an ECR
# registry. The region is matched as a real region shape rather than `.*`, so a
# transposed registry (an account id in the region slot, say) is caught.
_RE_ECR='^[0-9]{12}\.dkr\.ecr\.[a-z]{2}(-[a-z]+)+-[0-9]\.amazonaws\.com$'

# A Pinecone data-plane host, with an optional scheme. Pinecone's console shows
# it both ways, so both are accepted; the gateway's client takes either.
_RE_PINECONE='^(https://)?[A-Za-z0-9][A-Za-z0-9.-]*\.pinecone\.io/?$'

# Literal strings .env.example ships. None can ever be a real value.
_PLACEHOLDERS=(
    "replace-me" "replace_me" "change_me" "change-me" "xxxxxxx"
    "FAKE-NOT-A-REAL-KEY" "at_least_32_characters_long"
)

# This project's DEVELOPMENT resources, named. A value containing one of these
# is pointing production at development, and no structural rule can tell.
_DEV_MARKERS=(
    "storyforge-lore"   # the dev Pinecone index, entered twice by mistake
    "sf2-lore-dev"      # .env.example's PINECONE_INDEX
)

_vp_fail() {
    echo "REFUSING: ${1}" >&2
    return 1
}

# Shared checks every value gets, whatever its name.
_vp_common() {
    local name="$1" value="$2"

    if [[ -z "${value}" ]]; then
        _vp_fail "${name} is empty. A parameter that exists and is empty is worse
          than one that is absent: a presence check passes and the container
          starts blank." || return 1
    fi
    if [[ "${value}" =~ [[:space:]] ]]; then
        _vp_fail "${name} contains whitespace. Almost always a copy-paste that
          took a trailing newline or a wrapped line with it; nothing this
          deployment stores legitimately has a space in it." || return 1
    fi
    local marker
    for marker in "${_PLACEHOLDERS[@]}"; do
        if [[ "${value}" == *"${marker}"* ]]; then
            _vp_fail "${name} contains the placeholder '${marker}', which is a
          literal from .env.example. It was copied rather than replaced." || return 1
        fi
    done
    return 0
}

# Per-parameter rules. Each names the problem AND what a correct value looks
# like, because a refusal that only says "invalid" sends someone to read this
# file to find out what it wanted.
validate_param() {
    local name="$1" value="$2" marker

    _vp_common "${name}" "${value}" || return 1

    case "${name}" in
    PINECONE_HOST)
        if [[ ! "${value}" =~ ${_RE_PINECONE} ]]; then
            local hint="it must be the index's HOST, not its name"
            [[ "${value}" != *.* ]] && hint="${hint} -- this value has no dots at
          all, so it looks like an index NAME (the console shows the host
          separately, as <index>-<project>.svc.<region>.pinecone.io)"
            _vp_fail "PINECONE_HOST is '${value}', which is not a Pinecone host:
          ${hint}. Expected [https://]<something>.pinecone.io" || return 1
        fi
        # The shape can be perfect and the INDEX still be the wrong one. This is
        # the only rule that catches the dev index's real host, which is
        # well-formed, reachable, and serves development lore to production.
        for marker in "${_DEV_MARKERS[@]}"; do
            if [[ "${value}" == *"${marker}"* ]]; then
                _vp_fail "PINECONE_HOST names '${marker}', which is a DEVELOPMENT
          index. The value is a valid Pinecone host, so nothing downstream would
          complain: knowledge-tools would start cleanly, connect, and serve
          development lore to production readers, with no error and no metric
          that moves. Production uses a separate index -- see .env.example." || return 1
            fi
        done
        ;;
    SITE_DOMAIN)
        if [[ "${value}" == *"://"* || "${value}" == */* ]]; then
            _vp_fail "SITE_DOMAIN is '${value}', which carries a scheme or a path.
          It is a bare HOSTNAME: Caddy uses it as a site address and
          docker-compose.prod.yml builds https://\${SITE_DOMAIN}/... from it, so a
          scheme here produces https://https://..." || return 1
        fi
        # `localhost` is the local rehearsal's value and is correct there. On a
        # parameter destined for the production host it is not: Caddy would issue
        # from its internal CA and every visitor would see a certificate error.
        #
        # CHECKED BEFORE THE HOSTNAME RULE, deliberately. _RE_HOSTNAME requires
        # at least two labels, so bare `localhost` fails it and this branch would
        # never be reached -- the refusal would say "is not a hostname", which is
        # true of the regex and useless to the reader. The verdict was already
        # right; the ORDER is what makes the message name the actual problem.
        if [[ "${value}" == "localhost" || "${value}" == *".localhost" ]]; then
            _vp_fail "SITE_DOMAIN is '${value}'. That is the LOCAL REHEARSAL value,
          where Caddy issues from its own internal CA on purpose. In production it
          would serve a certificate no browser trusts. Production is a real
          public hostname -- see .env.example." || return 1
        fi
        if [[ ! "${value}" =~ ${_RE_HOSTNAME} ]]; then
            _vp_fail "SITE_DOMAIN is '${value}', which is not a hostname. Caddy
          would try to get a certificate for it and fail at Let's Encrypt, after
          the deploy has already replaced the running stack. Expected something
          like whimsywrite.hpnejatian.com" || return 1
        fi
        ;;
    ECR_REGISTRY)
        if [[ ! "${value}" =~ ${_RE_ECR} ]]; then
            _vp_fail "ECR_REGISTRY is '${value}', which is not an ECR registry.
          Expected <12 digits>.dkr.ecr.<region>.amazonaws.com -- the account id
          is 12 digits with no dashes, and the region is the one the repositories
          live in (us-east-1). A wrong value here makes every image pull fail
          with an authentication error that names the registry, not this." || return 1
        fi
        ;;
    JWT_SECRET)
        # gateway/env.py refuses under 32 characters at import. Catching it here
        # is the same verdict, reached before the stack is touched rather than
        # after nine containers have been replaced.
        if [[ "${#value}" -lt 32 ]]; then
            _vp_fail "JWT_SECRET is ${#value} characters; the gateway refuses to
          start under 32. Generate one: openssl rand -base64 48" || return 1
        fi
        ;;
    DATABASE_URL)
        if [[ ! "${value}" =~ ^postgresql://[^[:space:]]+@[^[:space:]]+/[^[:space:]]+$ ]]; then
            _vp_fail "DATABASE_URL is not a postgresql:// DSN with a host and a
          database. Expected postgresql://postgres:<pw>@db:5432/storyforge" || return 1
        fi
        # The reason put-secrets.sh DERIVES this from POSTGRES_PASSWORD: base64's
        # `/` ends the authority section, and the DSN then parses with
        # hostname='postgres' and password=None -- authenticating against nothing
        # while looking correct in the console.
        if [[ "${value#postgresql://}" != *@* ]]; then
            _vp_fail "DATABASE_URL has no credentials before its host." || return 1
        fi
        ;;
    REDIS_URL)
        if [[ ! "${value}" =~ ^rediss?://[^[:space:]]*@[^[:space:]]+$ ]]; then
            _vp_fail "REDIS_URL is not a redis:// or rediss:// DSN with
          credentials. Expected redis://:<pw>@redis:6379/0" || return 1
        fi
        ;;
    POSTGRES_PASSWORD|REDIS_PASSWORD)
        # These are embedded in a DSN by put-secrets.sh. A character that is
        # reserved in a URL authority corrupts it silently rather than visibly.
        #
        # Measured, one character at a time, through
        # urllib.parse on postgresql://postgres:abc<ch>def@db:5432/storyforge:
        #
        #   /  password None, host 'postgres'   <- BREAKS, silently
        #   ?  password None, host 'postgres'   <- BREAKS, silently
        #   #  password None, host 'postgres'   <- BREAKS, silently
        #   +  round-trips correctly            <- allowed
        #   =  round-trips correctly            <- allowed
        #   @  round-trips correctly            <- rejected anyway, see below
        #   :  round-trips correctly            <- rejected anyway, see below
        #
        # The first three are the real bug: the DSN still parses, into something
        # that authenticates against nothing while looking correct in the
        # console. `+` and `=` are genuinely fine and are NOT rejected -- a rule
        # that banned them would reject a legitimate base64 secret for no reason.
        #
        # `@` and `:` are rejected even though urllib handles them, because
        # urllib is not the parser that matters: asyncpg ships its own DSN
        # parser, and whether it splits on the first or the last `@` is its
        # business and could change. Our generator emits hex, so nothing
        # legitimate is ever refused by this; it costs nothing and removes a
        # dependency on another library's disambiguation rule.
        if [[ "${value}" == *[/@:?#\[\]]* ]]; then
            _vp_fail "${name} contains a character that is reserved in a URL
          authority (one of / @ : ? # [ ]). It is embedded in a DSN, where such a
          character does not fail cleanly -- the DSN parses into something that
          never authenticates. Generate one: openssl rand -hex 32" || return 1
        fi
        if [[ "${#value}" -lt 16 ]]; then
            _vp_fail "${name} is ${#value} characters. This is a real credential
          on a real database since step 3; use openssl rand -hex 32." || return 1
        fi
        ;;
    DAILY_TURN_CAP|DAILY_NARRATION_CAP|JWT_EXPIRY_HOURS)
        # Same verdict the services reach, reached earlier. `0` is refused
        # rather than read as unlimited, which is the rule the spend caps already
        # enforce -- guessing is the one thing a spend guard may not do.
        if [[ ! "${value}" =~ ^[0-9]+$ ]]; then
            _vp_fail "${name} is '${value}', not an integer. The service parses it
          strictly and refuses to start on anything else." || return 1
        fi
        if [[ "${value}" -lt 1 ]]; then
            _vp_fail "${name} is ${value}. It must be at least 1; 0 is refused
          rather than read as 'unlimited', because that is almost certainly what
          whoever typed it meant and a spend guard may not guess." || return 1
        fi
        ;;
    esac
    return 0
}

# Validate a whole set. Reports EVERY problem rather than stopping at the first,
# so one run tells you everything to fix -- a deploy that fails four times in a
# row, each on the next parameter, is four approvals and four rollbacks.
#
# Reads NAME=value lines on stdin. Values are never echoed: a failure names the
# parameter and the rule, and quotes the value only for the non-secret
# structural parameters, where seeing it is the whole point.
validate_stream() {
    local failures=0 line name value
    while IFS= read -r line; do
        [[ -z "${line}" || "${line}" == \#* ]] && continue
        name="${line%%=*}"
        value="${line#*=}"
        validate_param "${name}" "${value}" || failures=$((failures + 1))
    done
    if [[ "${failures}" -gt 0 ]]; then
        echo >&2
        echo "REFUSING: ${failures} parameter value(s) failed validation." >&2
        return 1
    fi
    return 0
}
