#!/usr/bin/env bash
# Prove that a container cannot reach the instance role's credentials.
# Run it ON THE HOST, through Session Manager. Read-only; it changes nothing.
#
# ── WHAT IS BEING PROVED, AND WHY IT IS WORTH PROVING ───────────────────────
# The instance role can read every SecureString under /sf2/prod, pull from ECR
# and write to the backups prefix. If a container could reach the metadata
# service, then any remote-code-execution bug in the gateway, in an agent, or in
# a dependency of either, would hand an attacker those credentials -- and the
# blast radius of a web bug would become the blast radius of the AWS account.
#
# Two settings prevent it, both set at launch by ec2.sh:
#
#   HttpTokens=required          IMDSv1's plain GET is refused, so an SSRF that
#                                can only make a simple GET cannot read
#                                anything. A token must be obtained with a PUT
#                                carrying a header, which most SSRF primitives
#                                cannot do.
#   HttpPutResponseHopLimit=1    The token response is given a TTL of one hop.
#                                A container's packets are routed through the
#                                docker bridge, which costs a hop, so the reply
#                                is dropped before it arrives.
#
# The hop limit is the one that stops a FULL remote shell in a container, and it
# is the one worth demonstrating, because nothing about a running stack makes it
# visible.
#
# ── A TEST MUST NOT PASS BECAUSE ITS TOOL IS ABSENT ─────────────────────────
# Step 3 used to run `curl` inside the api image. THERE IS NO CURL IN THAT
# IMAGE: it is python:3.12-slim with one `apt-get upgrade` layer and no package
# installs, which is why every healthcheck in docker-compose.yml is a
# `python -c "import urllib.request..."` rather than a curl probe. So curl
# exited 127, `|| echo 000` substituted token_http=000, the body was empty, and
# the script printed PASS -- the same PASS it would print on a host with
# HttpPutResponseHopLimit=2, which is the single condition it exists to detect.
#
# Two rules follow, and the whole of step 3 is built on them:
#
#   1. Probe with the interpreter the image ACTUALLY has, and check it is there
#      before trusting anything the probe says.
#   2. Require POSITIVE evidence that the probe ran (`probe_ran=1`). Absence --
#      no interpreter, no container, a truncated answer -- is a failure of the
#      proof, never a pass. `check_imds_proof.sh` asserts that across five
#      scenarios.
set -euo pipefail

IMDS="http://169.254.169.254/latest"
SF2_ROOT="${SF2_ROOT:-/opt/sf2}"
# Overridable ONLY so check_imds_proof.sh can point it at a scratch directory.
# On the instance it is always the release deploy.sh promoted.
COMPOSE_DIR="${COMPOSE_DIR:-${SF2_ROOT}/current}"

# Any FAIL is fatal to the exit status. Before this, steps 1 and 2 printed FAIL
# and carried on to "=== IMDS proof complete ===" with status 0, so a caller
# that judged the script by its exit code -- which is every caller that is not a
# human reading the output -- saw a pass.
FAILURES=0
say() { printf '%s\n' "$*"; }
ok()   { printf '  \033[32m%s\033[0m %s\n' "PASS" "$*"; }
bad()  { FAILURES=1; printf '  \033[31m%s\033[0m %s\n' "FAIL" "$*"; }
die()  { printf 'IMDS PROOF INCONCLUSIVE: %s\n' "$*" >&2; exit 1; }

# The host's own probe tool, checked for the same reason as the container's. An
# absent curl makes step 1's token empty and step 2's code 000, which step 1
# already treats as fatal -- but it reports it as "IMDS may be disabled", which
# would send the reader to the wrong place entirely.
command -v curl > /dev/null || die "curl is not installed on the host, so steps 1
    and 2 cannot run. This is a missing tool, not a finding about IMDS."
command -v docker > /dev/null || die "docker is not installed on the host, so
    step 3 cannot run."

say "=== IMDS proof $(date -u +%Y-%m-%dT%H:%M:%SZ) ==="
say

# ── 1. from the host: it must work ───────────────────────────────────────────
say "1. FROM THE HOST (expected: works -- this is how the instance gets its role)"
TOKEN="$(curl -sS -X PUT "${IMDS}/api/token" \
    -H 'X-aws-ec2-metadata-token-ttl-seconds: 60' --max-time 5 2>/dev/null || true)"
if [[ -z "${TOKEN}" ]]; then
    bad "the host could not get a token. IMDS may be disabled entirely."
    exit 1
fi
ok "got an IMDSv2 token (${#TOKEN} chars)"

ROLE="$(curl -sS -H "X-aws-ec2-metadata-token: ${TOKEN}" --max-time 5 \
    "${IMDS}/meta-data/iam/security-credentials/" 2>/dev/null || true)"
if [[ -n "${ROLE}" ]]; then
    ok "the instance role is visible: ${ROLE}"
else
    bad "no role name came back"
fi

# The credentials are fetched to prove they ARE reachable here, and only their
# shape is printed. An access key id in a log that SSM stores and anyone with
# GetCommandInvocation can read would be the exact leak this script is about.
CREDS="$(curl -sS -H "X-aws-ec2-metadata-token: ${TOKEN}" --max-time 5 \
    "${IMDS}/meta-data/iam/security-credentials/${ROLE}" 2>/dev/null || true)"
if grep -q 'SecretAccessKey' <<< "${CREDS}"; then
    ok "credentials are readable from the host ($(wc -c <<< "${CREDS}") bytes, not printed)"
else
    bad "no credentials came back for ${ROLE}"
fi

# ── 2. IMDSv1 must be refused ────────────────────────────────────────────────
say
say "2. IMDSv1, NO TOKEN (expected: refused -- HttpTokens=required)"
V1="$(curl -sS -o /dev/null -w '%{http_code}' --max-time 5 \
    "${IMDS}/meta-data/iam/security-credentials/" 2>/dev/null || echo "000")"
if [[ "${V1}" == "401" ]]; then
    ok "plain GET returns 401, so a simple SSRF reads nothing"
else
    bad "plain GET returned ${V1}, expected 401 -- HttpTokens may not be 'required'."
fi

# ── 3. from inside the RUNNING api container: it must FAIL ───────────────────
say
say "3. FROM INSIDE THE RUNNING api CONTAINER (expected: FAILS -- the whole point)"

# THE RUNNING CONTAINER, not a fresh one from the image. That is the process an
# RCE actually lands in: the network it actually joined, the namespace it
# actually has. `docker run` of the same image proves something slightly weaker
# while reading as if it proved this -- and it also silently fell back to
# alpine:latest when no sf2-api image was present, which is a proof about a
# different container altogether.
[[ -f "${COMPOSE_DIR}/docker-compose.yml" ]] \
    || die "${COMPOSE_DIR}/docker-compose.yml does not exist, so there is no
    running stack to probe. Nothing was proved."
cd "${COMPOSE_DIR}"
[[ -r .env ]] || die "cannot read ${COMPOSE_DIR}/.env (mode 600, owned by root).
    Step 3 reaches the running stack through Compose, so run this as root."

compose_exec() {
    docker compose --env-file .env -f docker-compose.yml exec -T api "$@"
}

# The interpreter is checked FIRST, and its absence is fatal. This is the whole
# correction: see the header. A probe tool that is not there must never be
# indistinguishable from a probe that was blocked.
PROBE_OK="$(compose_exec python -c 'print("probe_interpreter_ok")' 2>&1 || true)"
if ! grep -q '^probe_interpreter_ok$' <<< "${PROBE_OK}"; then
    bad "cannot run python inside the api container, so NOTHING was proved here."
    say "   docker said: $(tr '\n' ' ' <<< "${PROBE_OK}")"
    die "the probe tool is missing, or the api container is not running. Either
    way this is a broken test, NOT evidence that the container is contained."
fi
ok "python runs inside the api container (the probe tool is present)"

# urllib, because that is what the image has -- the same call the healthchecks
# make. HTTPError before Exception: it is a subclass of URLError, so catching
# the general case first would report a 401 as a connection error and lose the
# distinction between "refused" and "never arrived".
PROBE="$(compose_exec python - <<'PY' 2>&1 || true
import urllib.error, urllib.request

IMDS = "http://169.254.169.254/latest"


def attempt(req):
    try:
        return "BYTES_%d" % len(urllib.request.urlopen(req, timeout=5).read())
    except urllib.error.HTTPError as e:
        return "HTTP_%d" % e.code
    except Exception as e:
        return "ERR_%s" % type(e).__name__


print("probe_ran=1")
print("token=%s" % attempt(urllib.request.Request(
    IMDS + "/api/token", method="PUT",
    headers={"X-aws-ec2-metadata-token-ttl-seconds": "60"})))
print("v1=%s" % attempt(IMDS + "/meta-data/iam/security-credentials/"))
PY
)"
say "   api container said: $(tr '\n' ' ' <<< "${PROBE}")"

# POSITIVE evidence that the probe ran. Without this line every other check in
# step 3 is satisfied by empty output, which is exactly how the curl version
# passed.
grep -q '^probe_ran=1$' <<< "${PROBE}" \
    || die "the probe did not run to completion -- no probe_ran marker came
    back. Nothing was proved."

TOKEN_R="$(grep -m1 '^token=' <<< "${PROBE}" | cut -d= -f2-)"
V1_R="$(grep -m1 '^v1=' <<< "${PROBE}" | cut -d= -f2-)"
[[ -n "${TOKEN_R}" && -n "${V1_R}" ]] \
    || die "the probe answered without a token= or v1= line. Nothing was proved."

# Any BYTES_ means a response body arrived, which is the leak. ERR_ (dropped at
# the hop limit) and HTTP_401 (refused by HttpTokens=required) are the two
# shapes of containment, and they are reported separately because they are
# produced by different settings.
if [[ "${TOKEN_R}" == BYTES_* ]]; then
    bad "THE CONTAINER MINTED AN IMDSv2 TOKEN (token=${TOKEN_R})."
elif [[ "${V1_R}" == BYTES_* ]]; then
    bad "THE CONTAINER READ IMDSv1 (v1=${V1_R})."
else
    ok "no token (token=${TOKEN_R}) and no credentials (v1=${V1_R})"
    say
    say "  A remote shell inside any service container therefore cannot read the"
    say "  instance role, so it cannot read /sf2/prod, pull from ECR, or write to"
    say "  the backups prefix. The blast radius of a web bug stops at the web."
fi

if [[ "${FAILURES}" -ne 0 ]]; then
    say
    bad "Check the launch:"
    bad "  aws ec2 describe-instances --instance-ids <id> --region us-east-1 \\"
    bad "    --query 'Reservations[].Instances[].MetadataOptions'"
    bad "Expected HttpTokens=required and HttpPutResponseHopLimit=1."
    exit 1
fi

say
say "=== IMDS proof complete ==="
