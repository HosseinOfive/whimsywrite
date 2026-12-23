#!/usr/bin/env bash
# The production host: security group, instance, Elastic IP, alarms.
#
#   ./infra/aws/ec2.sh --dry-run                 print every AWS command, run none
#   ./infra/aws/ec2.sh --dry-run --account-id N  ... with realistic ARNs
#   ./infra/aws/ec2.sh --email you@example.com   create or re-apply (alarms need it)
#
# Idempotent: an existing security group, instance, address or alarm is found by
# tag and left in place, with its settings re-applied where that is safe. It
# will NOT create a second instance tagged Project=sf2 -- see the guard below,
# which is the one place in this file where a bug costs real money.
set -euo pipefail

REGION="us-east-1"
PROJECT_TAG="sf2"
INSTANCE_NAME="sf2-prod"
INSTANCE_TYPE="t3.small"
PROFILE_NAME="sf2-ec2-instance"
SG_NAME="sf2-web"
TOPIC_NAME="sf2-alarms"
VOLUME_GB=30

# The AMI is never a hard-coded id. `resolve:ssm:` is run-instances' own
# indirection: EC2 resolves the public parameter at launch, so there is no
# second AWS call here, nothing to refresh, and no chance of pinning a stale
# image. The parameter is AWS-published and always names the current AL2023
# x86_64 kernel-default AMI for the region the call is made in.
AMI_SSM_PARAM="/aws/service/ami-amazon-linux-latest/al2023-ami-kernel-default-x86_64"
AMI_REF="resolve:ssm:${AMI_SSM_PARAM}"

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
USER_DATA="${HERE}/user-data.sh"
COMPOSE_SHA_FILE="${HERE}/compose.sha256"

DRY_RUN="no"
ACCOUNT_ID_ARG=""
ALARM_EMAIL=""
while [[ $# -gt 0 ]]; do
    case "$1" in
        --dry-run) DRY_RUN="yes" ;;
        --account-id)
            shift
            ACCOUNT_ID_ARG="${1:-}"
            [[ "${ACCOUNT_ID_ARG}" =~ ^[0-9]{12}$ ]] || {
                echo "--account-id takes a 12-digit AWS account id" >&2; exit 2; }
            ;;
        --email)
            shift
            ALARM_EMAIL="${1:-}"
            [[ "${ALARM_EMAIL}" == *@*.* ]] || {
                echo "--email takes an address for the alarm notifications" >&2; exit 2; }
            ;;
        -h|--help) sed -n '2,12p' "${BASH_SOURCE[0]}"; exit 0 ;;
        *) echo "unknown argument: $1 (try --dry-run)" >&2; exit 2 ;;
    esac
    shift
done

for f in "${USER_DATA}" "${COMPOSE_SHA_FILE}"; do
    [[ -f "${f}" ]] || { echo "REFUSING: ${f} is missing." >&2; exit 1; }
done

# ── the pinned Compose digest ────────────────────────────────────────────────
# Read from the committed file and substituted into the user data below, so the
# instance never fetches a checksum from the same place it fetches the binary.
# See infra/aws/compose.sha256 for why that distinction is the point.
#
# Validated here rather than on the host: a malformed digest would reach the
# instance as a checksum that can never match, and the boot log would read like
# a corrupted download instead of a broken pin.
COMPOSE_EXPECTED_ASSET="docker-compose-linux-x86_64"
COMPOSE_SHA_LINE="$(grep -v '^[[:space:]]*#' "${COMPOSE_SHA_FILE}" | grep -v '^[[:space:]]*$' || true)"
# Checked before the line count: a file of nothing but comments yields one EMPTY
# line, so `wc -l` is 1 and the count check passes. It would then be caught by
# the hex rule, which reports "does not hold a 64-character hex SHA-256, got:
# ''" -- true, and a worse description of "the digest is missing entirely" than
# this one.
if [[ -z "${COMPOSE_SHA_LINE}" ]]; then
    echo "REFUSING: ${COMPOSE_SHA_FILE} holds no checksum line at all, only" >&2
    echo "          comments or blanks. The pinned fallback cannot be verified." >&2
    exit 1
fi
if [[ "$(wc -l <<< "${COMPOSE_SHA_LINE}")" -ne 1 ]]; then
    echo "REFUSING: ${COMPOSE_SHA_FILE} must hold exactly one checksum line." >&2
    exit 1
fi
COMPOSE_SHA256="$(awk '{print $1}' <<< "${COMPOSE_SHA_LINE}")"
COMPOSE_SHA_ASSET="$(awk '{print $2}' <<< "${COMPOSE_SHA_LINE}")"
if [[ ! "${COMPOSE_SHA256}" =~ ^[0-9a-f]{64}$ ]]; then
    echo "REFUSING: ${COMPOSE_SHA_FILE} does not hold a 64-character hex SHA-256." >&2
    echo "          got: '${COMPOSE_SHA256}'" >&2
    exit 1
fi
if [[ "${COMPOSE_SHA_ASSET}" != "${COMPOSE_EXPECTED_ASSET}" ]]; then
    echo "REFUSING: ${COMPOSE_SHA_FILE} names asset '${COMPOSE_SHA_ASSET}', expected" >&2
    echo "          '${COMPOSE_EXPECTED_ASSET}'. A digest for the arm64 or macOS" >&2
    echo "          asset would be perfectly valid and would never match on this" >&2
    echo "          x86_64 host." >&2
    exit 1
fi
COMPOSE_PINNED_VERSION="$(grep -oE '^#[[:space:]]*version:[[:space:]]*v[0-9.]+' "${COMPOSE_SHA_FILE}" | grep -oE 'v[0-9.]+' || echo "<unstated>")"

# ── the gate, before any AWS call ────────────────────────────────────────────
# User data is readable by anything that can reach the metadata service and is
# preserved in the instance's attributes for its whole life. A secret that
# reaches it cannot be withdrawn by editing the file afterwards: the instance
# would have to be replaced. So the check is here, before the launch, rather
# than in a review comment.
# ── ONE RENDERED FILE, NAMED, KEPT, AND USED BY BOTH PATHS ───────────────────
# It used to be rendered into a mktemp directory a trap deleted on exit, and the
# dry run printed `--user-data "file://<rendered>/user-data.sh"` -- a path that
# never existed. Since Hossein runs every AWS command himself after reading the
# dry run, that placeholder path is a command he cannot run, and the obvious
# repair is to substitute the path that DOES exist: the template. So the dry run
# and the launch could diverge by design, and the divergence was silent.
#
# Now there is exactly one file, at a fixed path, and it is NOT deleted. The dry
# run prints its real path, `run-instances` reads that same file, and anyone
# hand-running the printed command gets the identical bytes.
#
# Keeping it in the repository directory is safe BECAUSE the credential scan
# below runs on this very file: user data carries no secret by construction, and
# that is asserted rather than assumed. It is gitignored so it is never
# committed, and written under `umask 077`.
RENDERED_USER_DATA="${HERE}/.user-data.rendered.sh"

# EXACTLY ONE MENTION OF THE PLACEHOLDER, and the substitution targets that one
# line rather than the whole file. The first boot of this host is what paid for
# both halves: a global `sed` also rewrote the comment that named the token AND
# the guard that tested for it, so the guard's pattern came to contain the
# digest, the digest matched its own pattern, and a correctly rendered script
# refused itself with "the pinned checksum was not substituted into this
# script". Anchoring the substitution means a stray mention can no longer be
# rewritten; refusing a second mention means it cannot go unnoticed either.
MENTIONS="$(grep -c '__COMPOSE_SHA256__' "${USER_DATA}" || true)"
if [[ "${MENTIONS}" -ne 1 ]]; then
    echo "REFUSING: ${USER_DATA} mentions the checksum placeholder on ${MENTIONS}" >&2
    echo "          lines. It must appear exactly once, on the COMPOSE_SHA256" >&2
    echo "          assignment. Any other mention -- in a comment, or in a test" >&2
    echo "          for the placeholder itself -- would also be substituted." >&2
    exit 1
fi
( umask 077
  sed "s|^COMPOSE_SHA256=\"__COMPOSE_SHA256__\"|COMPOSE_SHA256=\"${COMPOSE_SHA256}\"|" \
      "${USER_DATA}" > "${RENDERED_USER_DATA}" )

# ── THE PRE-LAUNCH ASSERTION ─────────────────────────────────────────────────
# Called immediately before run-instances in BOTH modes, against the exact file
# the launch names. Everything above is a reason to believe the render is
# correct; this is the check that it IS, on the bytes AWS will receive.
assert_rendered_user_data() {
    local file="$1" left in_file
    if [[ ! -f "${file}" ]]; then
        echo "REFUSING: ${file} does not exist, so there is nothing to launch." >&2
        exit 1
    fi
    # Any placeholder of any name, not just this one. A future marker added to
    # the template would otherwise reach the instance verbatim.
    left="$(grep -oE '__[A-Z][A-Z0-9_]*__' "${file}" | sort -u | tr '\n' ' ' || true)"
    if [[ -n "${left// /}" ]]; then
        echo "REFUSING: the rendered user data still holds placeholders: ${left}" >&2
        echo "          File: ${file}" >&2
        echo "          Launching it would boot a host that cannot verify its" >&2
        echo "          own Compose binary, and user data cannot be edited" >&2
        echo "          afterwards -- the instance would have to be replaced." >&2
        exit 1
    fi
    in_file="$(sed -n 's/^COMPOSE_SHA256="\([^"]*\)".*/\1/p' "${file}")"
    if [[ "${in_file}" != "${COMPOSE_SHA256}" ]]; then
        echo "REFUSING: the digest in the rendered user data does not match" >&2
        echo "          ${COMPOSE_SHA_FILE}." >&2
        echo "            in ${file}: '${in_file}'" >&2
        echo "            committed:  '${COMPOSE_SHA256}'" >&2
        echo "          The file may be a stale render from an earlier run." >&2
        exit 1
    fi
    echo "     user data asserted: no placeholders, digest matches ${COMPOSE_SHA_FILE##*/}"
    echo "       ${file}"
}

echo
echo "  checking the user data before any AWS call:"
BAD=()
while IFS= read -r pattern; do
    [[ -z "${pattern}" ]] && continue
    if grep -niE "${pattern}" "${RENDERED_USER_DATA}" > /dev/null; then
        BAD+=("${pattern}")
    fi
done <<'PATTERNS'
(^|[^A-Za-z_])(AWS_SECRET_ACCESS_KEY|AWS_ACCESS_KEY_ID)
sk-[A-Za-z0-9_-]{16,}
pcsk_[A-Za-z0-9_-]{16,}
(JWT_SECRET|POSTGRES_PASSWORD|REDIS_PASSWORD|GRAFANA_PASSWORD|OPENAI_API_KEY|PINECONE_API_KEY)[[:space:]]*=
BEGIN (RSA |OPENSSH )?PRIVATE KEY
PATTERNS
if [[ "${#BAD[@]}" -gt 0 ]]; then
    echo "REFUSING: the user data appears to contain a credential." >&2
    printf '          matched: %s\n' "${BAD[@]}" >&2
    echo "          User data cannot be un-leaked by editing it: it is readable" >&2
    echo "          from the metadata service and preserved for the instance's" >&2
    echo "          whole life. Replace the instance if this has already run." >&2
    exit 1
fi
echo "    no credential pattern found in $(basename "${USER_DATA}") (rendered)"

if ! bash -n "${RENDERED_USER_DATA}"; then
    echo "REFUSING: ${USER_DATA} is not valid bash. cloud-init would run it" >&2
    echo "          anyway and fail partway, leaving a half-configured host." >&2
    exit 1
fi
echo "    parses as bash"
echo "    Compose fallback pinned to ${COMPOSE_PINNED_VERSION}, sha256 ${COMPOSE_SHA256:0:16}..."

ACCOUNT_ID="${ACCOUNT_ID_ARG}"
if [[ -z "${ACCOUNT_ID}" ]]; then
    if [[ "${DRY_RUN}" == "yes" ]]; then
        echo
        echo "      aws sts get-caller-identity --query Account --output text"
        ACCOUNT_ID="<ACCOUNT_ID>"
    elif ! ACCOUNT_ID="$(aws sts get-caller-identity --query Account --output text 2>/dev/null)"; then
        echo "REFUSING: aws sts get-caller-identity failed." >&2
        exit 1
    fi
fi

TOPIC_ARN="arn:aws:sns:${REGION}:${ACCOUNT_ID}:${TOPIC_NAME}"
RECOVER_ARN="arn:aws:automate:${REGION}:ec2:recover"

if [[ "${DRY_RUN}" == "no" && -z "${ALARM_EMAIL}" ]]; then
    echo "REFUSING: --email is required for a real run. The alarms are the only" >&2
    echo "          thing watching a single host with no load balancer in front" >&2
    echo "          of it, and an alarm with no subscriber is a dashboard nobody" >&2
    echo "          opens." >&2
    exit 1
fi

echo
echo "  account    ${ACCOUNT_ID}"
echo "  region     ${REGION}"
echo "  instance   ${INSTANCE_NAME}  (${INSTANCE_TYPE}, tags Project=${PROJECT_TAG})"
echo "  AMI        ${AMI_REF}"
echo "             ^ resolved by EC2 at launch, never a hard-coded id"
echo "  root vol   ${VOLUME_GB} GB gp3, ENCRYPTED, delete-on-termination"
echo "  metadata   IMDSv2 required, hop limit 1"
echo "  credits    standard  (NOT unlimited)"
echo "  compose    package first; fallback pinned to ${COMPOSE_PINNED_VERSION},"
echo "             verified against infra/aws/compose.sha256 (committed, reviewed)"
echo "  ingress    80 and 443 only, IPv4 and IPv6. NO port 22."
echo "  alarms     StatusCheckFailed_System -> EC2 recover + SNS"
echo "             CPUCreditBalance low     -> SNS"
echo "  email      ${ALARM_EMAIL:-<none: dry run>}"
[[ "${DRY_RUN}" == "yes" ]] && echo "  MODE       dry run -- nothing below is executed"
echo

show() { printf '      aws'; printf ' %q' "$@"; printf '\n'; }

# ── 1. the security group ────────────────────────────────────────────────────
# NO PORT 22, and that is the whole access model rather than a hardening tweak.
# SSH would mean a key pair: a private key on a laptop that is the one
# credential nobody rotates, an authorized_keys file to manage, and port 22
# answering every scanner on the internet from the minute the Elastic IP is
# associated. Administration goes through SSM Session Manager, which needs no
# inbound port at all -- the agent dials OUT to Systems Manager, access is an IAM
# decision rather than a file on the host, and every session is logged in
# CloudTrail against a named principal. There is no key to lose because there is
# no key.
#
# EGRESS IS LEFT AT THE DEFAULT ALLOW-ALL, deliberately. The host must reach
# ECR, S3, Systems Manager, Let's Encrypt and OpenAI, all over TLS to endpoints
# whose addresses are not stable. Restricting egress on a single host without
# VPC endpoints would be a list of prefix-lists to maintain whose only effect
# would be a deploy that fails the day one of them changes.
echo "  1. security group ${SG_NAME}"
if [[ "${DRY_RUN}" == "yes" ]]; then
    show ec2 describe-security-groups --filters "Name=group-name,Values=${SG_NAME}" \
        --query 'SecurityGroups[0].GroupId' --output text --region "${REGION}"
    echo "      # if absent:"
    show ec2 create-security-group --group-name "${SG_NAME}" \
        --description "sf2: http and https from anywhere; no ssh (SSM only)" \
        --tag-specifications "ResourceType=security-group,Tags=[{Key=Project,Value=${PROJECT_TAG}}]" \
        --region "${REGION}"
    echo "      # then, for each of 80 and 443, IPv4 and IPv6 (idempotent: a"
    echo "      #   duplicate rule returns InvalidPermission.Duplicate, which"
    echo "      #   this script treats as success):"
    show ec2 authorize-security-group-ingress --group-id "<SG_ID>" \
        --ip-permissions \
        "IpProtocol=tcp,FromPort=80,ToPort=80,IpRanges=[{CidrIp=0.0.0.0/0,Description=http}],Ipv6Ranges=[{CidrIpv6=::/0,Description=http}]" \
        "IpProtocol=tcp,FromPort=443,ToPort=443,IpRanges=[{CidrIp=0.0.0.0/0,Description=https}],Ipv6Ranges=[{CidrIpv6=::/0,Description=https}]" \
        --region "${REGION}"
    SG_ID="<SG_ID>"
else
    SG_ID="$(aws ec2 describe-security-groups --region "${REGION}" \
        --filters "Name=group-name,Values=${SG_NAME}" \
        --query 'SecurityGroups[0].GroupId' --output text 2>/dev/null || echo "None")"
    if [[ "${SG_ID}" == "None" || -z "${SG_ID}" ]]; then
        SG_ID="$(aws ec2 create-security-group --group-name "${SG_NAME}" \
            --description "sf2: http and https from anywhere; no ssh (SSM only)" \
            --tag-specifications "ResourceType=security-group,Tags=[{Key=Project,Value=${PROJECT_TAG}}]" \
            --region "${REGION}" --query GroupId --output text)"
        echo "     created ${SG_ID}"
    else
        echo "     exists already: ${SG_ID}"
    fi
    # Re-applied every run. A duplicate rule is an error rather than a no-op, so
    # the duplicate case is caught and treated as the success it is.
    if aws ec2 authorize-security-group-ingress --group-id "${SG_ID}" \
        --ip-permissions \
        "IpProtocol=tcp,FromPort=80,ToPort=80,IpRanges=[{CidrIp=0.0.0.0/0,Description=http}],Ipv6Ranges=[{CidrIpv6=::/0,Description=http}]" \
        "IpProtocol=tcp,FromPort=443,ToPort=443,IpRanges=[{CidrIp=0.0.0.0/0,Description=https}],Ipv6Ranges=[{CidrIpv6=::/0,Description=https}]" \
        --region "${REGION}" > /dev/null 2>&1; then
        echo "     ingress rules applied"
    else
        echo "     ingress rules already present"
    fi
fi
echo

# ── 2. the instance ──────────────────────────────────────────────────────────
echo "  2. instance ${INSTANCE_NAME}"
echo
echo "     IMDSv2 REQUIRED, HOP LIMIT 1. This is the setting that keeps the"
echo "     instance role out of the containers. The metadata service answers over"
echo "     a link-local address with a TTL, and every container sits one network"
echo "     hop behind the host: with a hop limit of 1 the response TTL expires"
echo "     before it can be routed back into a container, so a process that"
echo "     achieves code execution in the gateway CANNOT read the credentials"
echo "     that let this host pull images, read its parameters and write its"
echo "     backups. HttpTokens=required additionally forces the PUT-then-GET"
echo "     exchange, so a server-side request forgery bug -- which can usually"
echo "     only make a GET -- cannot reach it either. Commit 4 proves both"
echo "     directions empirically rather than asserting them."
echo
echo "     CREDITS STANDARD, NOT UNLIMITED. On unlimited, a runaway process does"
echo "     not slow down -- it silently buys CPU, and the first signal is the"
echo "     bill. On standard the instance throttles to its baseline instead,"
echo "     which is visible, bounded, and exactly the failure this project wants"
echo "     for the same reason the spend caps fail closed: an unbounded charge is"
echo "     not recoverable the way a slow afternoon is. The CPUCreditBalance"
echo "     alarm below is what makes the throttling visible before it bites."
echo
if [[ "${DRY_RUN}" == "yes" ]]; then
    show ec2 describe-instances --region "${REGION}" \
        --filters "Name=tag:Project,Values=${PROJECT_TAG}" \
                  "Name=instance-state-name,Values=pending,running,stopping,stopped" \
        --query 'Reservations[].Instances[].InstanceId' --output text
    echo "      # if that returns nothing:"
    assert_rendered_user_data "${RENDERED_USER_DATA}"
    show ec2 run-instances \
        --image-id "${AMI_REF}" \
        --instance-type "${INSTANCE_TYPE}" \
        --security-group-ids "<SG_ID>" \
        --iam-instance-profile "Name=${PROFILE_NAME}" \
        --metadata-options "HttpTokens=required,HttpPutResponseHopLimit=1,HttpEndpoint=enabled" \
        --credit-specification "CpuCredits=standard" \
        --block-device-mappings "DeviceName=/dev/xvda,Ebs={VolumeSize=${VOLUME_GB},VolumeType=gp3,Encrypted=true,DeleteOnTermination=true}" \
        --tag-specifications \
            "ResourceType=instance,Tags=[{Key=Project,Value=${PROJECT_TAG}},{Key=Name,Value=${INSTANCE_NAME}}]" \
            "ResourceType=volume,Tags=[{Key=Project,Value=${PROJECT_TAG}},{Key=Name,Value=${INSTANCE_NAME}}]" \
        --user-data "file://${RENDERED_USER_DATA}" \
        --region "${REGION}"
    echo "      # NO --key-name: there is no SSH key, because there is no port 22."
    INSTANCE_ID="<INSTANCE_ID>"
else
    # THE GUARD THAT MATTERS. Every other step here is cheap to repeat; a second
    # run-instances is a second host, billed, serving nothing, holding no Elastic
    # IP and invisible until the bill. So an existing instance in any
    # non-terminated state stops the launch rather than being worked around.
    INSTANCE_ID="$(aws ec2 describe-instances --region "${REGION}" \
        --filters "Name=tag:Project,Values=${PROJECT_TAG}" \
                  "Name=instance-state-name,Values=pending,running,stopping,stopped" \
        --query 'Reservations[].Instances[].InstanceId' --output text)"
    if [[ -n "${INSTANCE_ID}" && "${INSTANCE_ID}" != "None" ]]; then
        COUNT="$(wc -w <<< "${INSTANCE_ID}")"
        if [[ "${COUNT}" -gt 1 ]]; then
            echo "REFUSING: ${COUNT} instances are tagged Project=${PROJECT_TAG}:" >&2
            echo "          ${INSTANCE_ID}" >&2
            echo "          Terminate the ones you do not want before re-running;" >&2
            echo "          this script will not guess which is production." >&2
            exit 1
        fi
        echo "     exists already: ${INSTANCE_ID}  (NOT re-launched)"
    else
        assert_rendered_user_data "${RENDERED_USER_DATA}"
        INSTANCE_ID="$(aws ec2 run-instances \
            --image-id "${AMI_REF}" \
            --instance-type "${INSTANCE_TYPE}" \
            --security-group-ids "${SG_ID}" \
            --iam-instance-profile "Name=${PROFILE_NAME}" \
            --metadata-options "HttpTokens=required,HttpPutResponseHopLimit=1,HttpEndpoint=enabled" \
            --credit-specification "CpuCredits=standard" \
            --block-device-mappings "DeviceName=/dev/xvda,Ebs={VolumeSize=${VOLUME_GB},VolumeType=gp3,Encrypted=true,DeleteOnTermination=true}" \
            --tag-specifications \
                "ResourceType=instance,Tags=[{Key=Project,Value=${PROJECT_TAG}},{Key=Name,Value=${INSTANCE_NAME}}]" \
                "ResourceType=volume,Tags=[{Key=Project,Value=${PROJECT_TAG}},{Key=Name,Value=${INSTANCE_NAME}}]" \
            --user-data "file://${RENDERED_USER_DATA}" \
            --region "${REGION}" \
            --query 'Instances[0].InstanceId' --output text)"
        echo "     launched ${INSTANCE_ID}"
        echo "     waiting for it to run..."
        aws ec2 wait instance-running --instance-ids "${INSTANCE_ID}" --region "${REGION}"
        echo "     running"
    fi
fi
echo

# ── 3. the Elastic IP ────────────────────────────────────────────────────────
# So the DNS record is written once and never again. Without it the public
# address changes on every stop/start -- and the recover action, which is the
# whole point of the status-check alarm, would otherwise move the host to new
# hardware behind a new address while Namecheap still pointed at the old one.
# An Elastic IP survives both, which is what makes the alarm's automatic
# recovery actually automatic.
#
# It is found by tag rather than created blindly: an unassociated Elastic IP is
# billed by the hour, so a script that allocates a fresh one on each run leaves a
# trail of small charges behind.
echo "  3. Elastic IP"
if [[ "${DRY_RUN}" == "yes" ]]; then
    show ec2 describe-addresses --region "${REGION}" \
        --filters "Name=tag:Project,Values=${PROJECT_TAG}" \
        --query 'Addresses[0].AllocationId' --output text
    echo "      # if absent:"
    show ec2 allocate-address --domain vpc --region "${REGION}" \
        --tag-specifications "ResourceType=elastic-ip,Tags=[{Key=Project,Value=${PROJECT_TAG}},{Key=Name,Value=${INSTANCE_NAME}}]"
    echo "      # then, if not already associated with this instance:"
    show ec2 associate-address --instance-id "<INSTANCE_ID>" \
        --allocation-id "<ALLOC_ID>" --allow-reassociation --region "${REGION}"
    PUBLIC_IP="<ELASTIC_IP>"
else
    ALLOC_ID="$(aws ec2 describe-addresses --region "${REGION}" \
        --filters "Name=tag:Project,Values=${PROJECT_TAG}" \
        --query 'Addresses[0].AllocationId' --output text 2>/dev/null || echo "None")"
    if [[ "${ALLOC_ID}" == "None" || -z "${ALLOC_ID}" ]]; then
        ALLOC_ID="$(aws ec2 allocate-address --domain vpc --region "${REGION}" \
            --tag-specifications "ResourceType=elastic-ip,Tags=[{Key=Project,Value=${PROJECT_TAG}},{Key=Name,Value=${INSTANCE_NAME}}]" \
            --query AllocationId --output text)"
        echo "     allocated ${ALLOC_ID}"
    else
        echo "     exists already: ${ALLOC_ID}"
    fi
    ASSOCIATED_TO="$(aws ec2 describe-addresses --allocation-ids "${ALLOC_ID}" \
        --region "${REGION}" --query 'Addresses[0].InstanceId' --output text)"
    if [[ "${ASSOCIATED_TO}" != "${INSTANCE_ID}" ]]; then
        # --allow-reassociation, because this is exactly the relaunch path: the
        # address is already allocated and may still be recorded against the
        # instance being replaced. Without the flag AWS refuses to move an
        # associated address, and the replacement host comes up on a different
        # public IP while DNS still points at this one.
        aws ec2 associate-address --instance-id "${INSTANCE_ID}" \
            --allocation-id "${ALLOC_ID}" --allow-reassociation \
            --region "${REGION}" > /dev/null
        echo "     associated with ${INSTANCE_ID}"
    else
        echo "     already associated with ${INSTANCE_ID}"
    fi
    PUBLIC_IP="$(aws ec2 describe-addresses --allocation-ids "${ALLOC_ID}" \
        --region "${REGION}" --query 'Addresses[0].PublicIp' --output text)"
fi
echo

# ── 4. the SNS topic ─────────────────────────────────────────────────────────
# create-topic is idempotent and returns the existing ARN for a name that
# already exists, so there is nothing to look up first.
echo "  4. SNS topic ${TOPIC_NAME}"
if [[ "${DRY_RUN}" == "yes" ]]; then
    show sns create-topic --name "${TOPIC_NAME}" --region "${REGION}"
    echo "      # (idempotent: returns the existing ARN for an existing name)"
    show sns subscribe --topic-arn "${TOPIC_ARN}" --protocol email \
        --notification-endpoint "<YOUR EMAIL>" --region "${REGION}"
    echo "      # AWS then emails a confirmation link. Until it is clicked the"
    echo "      # subscription is PendingConfirmation and delivers NOTHING --"
    echo "      # an alarm that fires into an unconfirmed subscription is silent."
else
    aws sns create-topic --name "${TOPIC_NAME}" --region "${REGION}" > /dev/null
    echo "     ensured ${TOPIC_ARN}"
    EXISTING="$(aws sns list-subscriptions-by-topic --topic-arn "${TOPIC_ARN}" \
        --region "${REGION}" --query "Subscriptions[?Endpoint=='${ALARM_EMAIL}'].SubscriptionArn" \
        --output text 2>/dev/null || true)"
    if [[ -z "${EXISTING}" ]]; then
        aws sns subscribe --topic-arn "${TOPIC_ARN}" --protocol email \
            --notification-endpoint "${ALARM_EMAIL}" --region "${REGION}" > /dev/null
        echo "     subscribed ${ALARM_EMAIL} -- CHECK YOUR EMAIL AND CONFIRM"
    else
        echo "     ${ALARM_EMAIL} is already subscribed: ${EXISTING}"
    fi
fi
echo

# ── 5. the alarms ────────────────────────────────────────────────────────────
# put-metric-alarm is an upsert, so both are simply re-applied.
#
# StatusCheckFailed_System is AWS's own check of the HARDWARE under the
# instance: a failed host, a lost network link, a hypervisor problem. The
# `recover` action migrates the instance to healthy hardware, keeping its
# instance id, its private address and -- because of step 3 above -- its Elastic
# IP, so DNS does not change and nothing has to be re-pointed. That is the one
# automatic remedy a single-host design can have, and it costs nothing to arm.
#
# DELIBERATELY NOT StatusCheckFailed_Instance. That one fails for reasons inside
# the guest -- a full disk, a kernel problem, a misconfiguration -- and recover
# does not fix any of them: it would reboot the host on a loop while the same
# condition recurred. The system check is the one where moving the instance is
# actually the answer.
echo "  5. alarm ${INSTANCE_NAME}-system-status  ->  recover + notify"
if [[ "${DRY_RUN}" == "yes" ]]; then
    show cloudwatch put-metric-alarm \
        --alarm-name "${INSTANCE_NAME}-system-status" \
        --alarm-description "EC2 system status check failed: the hardware under the instance. Recovers it onto healthy hardware, keeping the Elastic IP." \
        --namespace AWS/EC2 --metric-name StatusCheckFailed_System \
        --dimensions "Name=InstanceId,Value=<INSTANCE_ID>" \
        --statistic Maximum --period 60 --evaluation-periods 2 \
        --threshold 1 --comparison-operator GreaterThanOrEqualToThreshold \
        --treat-missing-data missing \
        --alarm-actions "${RECOVER_ARN}" "${TOPIC_ARN}" \
        --region "${REGION}"
else
    aws cloudwatch put-metric-alarm \
        --alarm-name "${INSTANCE_NAME}-system-status" \
        --alarm-description "EC2 system status check failed: the hardware under the instance. Recovers it onto healthy hardware, keeping the Elastic IP." \
        --namespace AWS/EC2 --metric-name StatusCheckFailed_System \
        --dimensions "Name=InstanceId,Value=${INSTANCE_ID}" \
        --statistic Maximum --period 60 --evaluation-periods 2 \
        --threshold 1 --comparison-operator GreaterThanOrEqualToThreshold \
        --treat-missing-data missing \
        --alarm-actions "${RECOVER_ARN}" "${TOPIC_ARN}" \
        --region "${REGION}"
    echo "     applied"
fi
echo

# A t3.small on STANDARD credits earns 24 CPU credits an hour and can bank 576.
# Below ~50 the instance is within roughly two hours of throttling to its 20%
# baseline, which on this stack means turns that take tens of seconds. The alarm
# is the early warning that makes `standard` a safe choice rather than a
# surprise: the trade for not buying CPU silently is being told before it slows.
#
# 6 periods of 5 minutes -- half an hour of sustained depletion -- because the
# balance dips during a deploy (fourteen images pulled and started) and a
# single-period alarm would cry wolf on every release.
echo "  6. alarm ${INSTANCE_NAME}-cpu-credits  ->  notify"
if [[ "${DRY_RUN}" == "yes" ]]; then
    show cloudwatch put-metric-alarm \
        --alarm-name "${INSTANCE_NAME}-cpu-credits" \
        --alarm-description "CPU credit balance is low. On standard credits the instance throttles to its baseline rather than buying CPU, so this is the warning before it slows." \
        --namespace AWS/EC2 --metric-name CPUCreditBalance \
        --dimensions "Name=InstanceId,Value=<INSTANCE_ID>" \
        --statistic Average --period 300 --evaluation-periods 6 \
        --threshold 50 --comparison-operator LessThanThreshold \
        --treat-missing-data notBreaching \
        --alarm-actions "${TOPIC_ARN}" \
        --region "${REGION}"
else
    aws cloudwatch put-metric-alarm \
        --alarm-name "${INSTANCE_NAME}-cpu-credits" \
        --alarm-description "CPU credit balance is low. On standard credits the instance throttles to its baseline rather than buying CPU, so this is the warning before it slows." \
        --namespace AWS/EC2 --metric-name CPUCreditBalance \
        --dimensions "Name=InstanceId,Value=${INSTANCE_ID}" \
        --statistic Average --period 300 --evaluation-periods 6 \
        --threshold 50 --comparison-operator LessThanThreshold \
        --treat-missing-data notBreaching \
        --alarm-actions "${TOPIC_ARN}" \
        --region "${REGION}"
    echo "     applied"
fi
echo

# ── what to do with it ───────────────────────────────────────────────────────
echo "  --------------------------------------------------------------------------"
echo "  INSTANCE:    ${INSTANCE_ID}"
echo "  ELASTIC IP:  ${PUBLIC_IP}"
echo
echo "  1. CONFIRM THE SNS SUBSCRIPTION. Until the link in that email is"
echo "     clicked, both alarms deliver nothing."
echo
echo "  2. DNS, at Namecheap. Advanced DNS on hpnejatian.com -> Add New Record:"
echo
echo "         Type   A Record"
echo "         Host   whimsywrite"
echo "         Value  ${PUBLIC_IP}"
echo "         TTL    1 min   (or the lowest offered)"
echo
echo "     Host is 'whimsywrite', NOT the full name: Namecheap appends the zone,"
echo "     so 'whimsywrite.hpnejatian.com' there would create"
echo "     whimsywrite.hpnejatian.com.hpnejatian.com."
echo
echo "     A low TTL now and raise it once it is settled. Let's Encrypt resolves"
echo "     this name to prove you control it, and a wrong record cached for an"
echo "     hour is an hour of failed validations against a rate limit."
echo
echo "     Check it before deploying:"
echo "         dig +short whimsywrite.hpnejatian.com     # expect ${PUBLIC_IP}"
echo
echo "     CADDY CANNOT GET A CERTIFICATE UNTIL THIS RESOLVES. The HTTP-01"
echo "     challenge needs Let's Encrypt to reach this host on port 80 by name,"
echo "     so deploying first means a stack that comes up and serves TLS errors."
echo
echo "  3. Check the host came up (no SSH key needed, and none exists):"
echo
echo "         aws ssm describe-instance-information --region ${REGION} \\"
echo "             --filters Key=InstanceIds,Values=${INSTANCE_ID} \\"
echo "             --query 'InstanceInformationList[].[PingStatus,PlatformName,AgentVersion]' \\"
echo "             --output table"
echo
echo "         aws ssm start-session --target ${INSTANCE_ID} --region ${REGION}"
echo "         # then, in the session:"
echo "         cat /opt/sf2/.user-data-status"
echo "         docker compose version"
echo
echo "     describe-instance-information reports PingStatus Online only once the"
echo "     SSM agent has registered, which takes a couple of minutes after the"
echo "     instance is 'running'. An empty list means wait, not broken."
echo "  --------------------------------------------------------------------------"
echo
