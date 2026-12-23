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
set -euo pipefail

IMDS="http://169.254.169.254/latest"
say() { printf '%s\n' "$*"; }
ok()   { printf '  \033[32m%s\033[0m %s\n' "PASS" "$*"; }
bad()  { printf '  \033[31m%s\033[0m %s\n' "FAIL" "$*"; }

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

# ── 3. from inside a container: it must FAIL ─────────────────────────────────
say
say "3. FROM INSIDE A CONTAINER (expected: FAILS -- this is the whole point)"
IMG="$(docker images --format '{{.Repository}}:{{.Tag}}' | grep -m1 'sf2-api' || true)"
[[ -n "${IMG}" ]] || IMG="public.ecr.aws/docker/library/alpine:latest"
say "   using ${IMG}"

# --network: the stack's own network, not host networking, so this is the same
# path a compromised service container would have.
NET="$(docker network ls --format '{{.Name}}' | grep -m1 'backend' || echo bridge)"
CONTAINER_OUT="$(docker run --rm --network "${NET}" --entrypoint sh "${IMG}" -c "
    code=\$(curl -sS -o /dev/null -w '%{http_code}' -X PUT \
        '${IMDS}/api/token' -H 'X-aws-ec2-metadata-token-ttl-seconds: 60' \
        --max-time 5 2>/dev/null || echo 000)
    echo \"token_http=\${code}\"
    body=\$(curl -sS --max-time 5 \
        '${IMDS}/meta-data/iam/security-credentials/' 2>/dev/null || true)
    echo \"v1_body_bytes=\$(printf '%s' \"\${body}\" | wc -c)\"
" 2>&1 || true)"
say "   container said: $(tr '\n' ' ' <<< "${CONTAINER_OUT}")"

if grep -qE 'token_http=(000|401)' <<< "${CONTAINER_OUT}" \
   && grep -q 'v1_body_bytes=0' <<< "${CONTAINER_OUT}"; then
    ok "the container got NO token and NO credentials"
    say
    say "  A remote shell inside any service container therefore cannot read the"
    say "  instance role, so it cannot read /sf2/prod, pull from ECR, or write to"
    say "  the backups prefix. The blast radius of a web bug stops at the web."
else
    bad "THE CONTAINER REACHED IMDS. Check the launch:"
    bad "  aws ec2 describe-instances --instance-ids <id> --region us-east-1 \\"
    bad "    --query 'Reservations[].Instances[].MetadataOptions'"
    bad "Expected HttpTokens=required and HttpPutResponseHopLimit=1."
    exit 1
fi

say
say "=== IMDS proof complete ==="
