#!/usr/bin/env bash
# The alarm that watches the thing that watches everything else.
#
#   ./infra/aws/heartbeat-alarm.sh --dry-run              print it, run nothing
#   ./infra/aws/heartbeat-alarm.sh --dry-run --account-id 123456789012
#   ./infra/aws/heartbeat-alarm.sh                        create or re-apply
#
# ── WHY THIS ALARM IS DIFFERENT FROM EVERY OTHER ONE ────────────────────────
# Every alert this deployment produces is delivered by /opt/sf2/bin/alert-relay.py.
# If that script stops running -- a masked timer, a unit that fails to start, a
# host too wedged to run a one-shot -- the result is PERFECT SILENCE, which is
# also exactly what a healthy site looks like. No alert can report its own
# absence.
#
# The only way out of that is a signal whose ABSENCE is the alarm. The relay
# writes one CloudWatch data point (sf2/AlertRelayHeartbeat) roughly every four
# minutes after a successful pass, and this alarm fires when three consecutive
# five-minute periods arrive with no data at all. `--treat-missing-data
# breaching` is the whole mechanism: by default CloudWatch treats missing data
# as `missing` and the alarm sits in INSUFFICIENT_DATA forever, notifying
# nobody -- which is the failure this alarm exists to prevent, reproduced inside
# the alarm itself.
#
# Three periods, not one: the relay skips its heartbeat deliberately when a pass
# cannot publish, and a single network blip must not page.
#
# ── WHY IT REFUSES BEFORE THE FIRST HEARTBEAT ───────────────────────────────
# A CloudWatch alarm on a metric that has NEVER been written goes to ALARM
# immediately under `breaching` and sends an email saying the monitoring is
# down, on a deployment where it was simply never switched on. Worse, there is
# nothing to distinguish that from the real thing, so the first genuine
# occurrence is the second identical email.
#
# So: no heartbeat in the last hour, no alarm. Run the relay once first
# (`sudo /opt/sf2/bin/alert-relay.py` on the host, or let the timer do it), then
# run this. Ordering an alarm after the signal it watches is not a nicety; it is
# the difference between an alarm that means something and one that is muted on
# the day it is created.
set -euo pipefail

REGION="us-east-1"
NAMESPACE="sf2"
METRIC="AlertRelayHeartbeat"
TOPIC_NAME="sf2-alarms"
ALARM_NAME="sf2-alert-relay-silent"
PERIOD=300            # 5 minutes
PERIODS=3             # three of them: 15 minutes of silence
LOOKBACK=3600         # how far back to look for proof of life

DRY_RUN="no"
ACCOUNT_ID_ARG=""
while [[ $# -gt 0 ]]; do
    case "$1" in
        --dry-run) DRY_RUN="yes" ;;
        --account-id)
            shift
            ACCOUNT_ID_ARG="${1:-}"
            [[ "${ACCOUNT_ID_ARG}" =~ ^[0-9]{12}$ ]] || {
                echo "--account-id takes a 12-digit AWS account id" >&2; exit 2; }
            ;;
        -h|--help) sed -n '2,36p' "${BASH_SOURCE[0]}"; exit 0 ;;
        *) echo "unknown argument: $1 (try --dry-run)" >&2; exit 2 ;;
    esac
    shift
done

say() { printf '%s\n' "$*"; }
die() { printf 'REFUSING: %s\n' "$*" >&2; exit 1; }

say
say "=== sf2 alert-relay heartbeat alarm ==="

# ── the account, and therefore the topic ARN ─────────────────────────────────
# --dry-run runs NOTHING, this included.
ACCOUNT_ID="${ACCOUNT_ID_ARG}"
if [[ -z "${ACCOUNT_ID}" ]]; then
    if [[ "${DRY_RUN}" == "yes" ]]; then
        say
        say "      aws sts get-caller-identity --query Account --output text"
        ACCOUNT_ID="<ACCOUNT_ID>"
    elif ! ACCOUNT_ID="$(aws sts get-caller-identity --query Account --output text 2>/dev/null)"; then
        die "aws sts get-caller-identity failed. Configure credentials first."
    fi
fi
TOPIC_ARN="arn:aws:sns:${REGION}:${ACCOUNT_ID}:${TOPIC_NAME}"

say
say "  alarm      ${ALARM_NAME}"
say "  metric     ${NAMESPACE}/${METRIC}"
say "  fires      after ${PERIODS} x ${PERIOD}s ($((PERIODS * PERIOD / 60)) minutes) with NO data"
say "  missing    breaching -- the absence IS the signal"
say "  notifies   ${TOPIC_ARN}"
[[ "${DRY_RUN}" == "yes" ]] && say "  MODE       dry run -- nothing below is executed"
say

START="$(date -u -d "-${LOOKBACK} seconds" +%Y-%m-%dT%H:%M:%SZ 2>/dev/null \
         || date -u -v-"${LOOKBACK}"S +%Y-%m-%dT%H:%M:%SZ)"
END="$(date -u +%Y-%m-%dT%H:%M:%SZ)"

# ── 1. has the relay ever been heard from? ───────────────────────────────────
say "  1. looking for a heartbeat since ${START}"
if [[ "${DRY_RUN}" == "yes" ]]; then
    say "      aws cloudwatch get-metric-statistics \\"
    say "          --namespace ${NAMESPACE} --metric-name ${METRIC} \\"
    say "          --start-time ${START} --end-time ${END} \\"
    say "          --period ${PERIOD} --statistics Sum \\"
    say "          --region ${REGION} --query 'length(Datapoints)' --output text"
    say "      -> 0 would REFUSE here; see the header for why"
    POINTS="(not checked in a dry run)"
else
    POINTS="$(aws cloudwatch get-metric-statistics \
        --namespace "${NAMESPACE}" --metric-name "${METRIC}" \
        --start-time "${START}" --end-time "${END}" \
        --period "${PERIOD}" --statistics Sum \
        --region "${REGION}" --query 'length(Datapoints)' --output text 2>/dev/null \
        || echo "ERROR")"
    [[ "${POINTS}" != "ERROR" ]] \
        || die "could not read ${NAMESPACE}/${METRIC}. Check credentials and region."
    if [[ "${POINTS}" == "0" || "${POINTS}" == "None" ]]; then
        die "no ${NAMESPACE}/${METRIC} data point in the last $((LOOKBACK / 60))
    minutes, so this alarm would go straight to ALARM and email that the
    monitoring is down on a deployment where it was never switched on -- and
    that email is indistinguishable from the real thing.

    Run the relay once first:
        aws ssm start-session --target <instance-id> --region ${REGION}
        sudo /opt/sf2/bin/alert-relay.py
    then re-run this script. The timer does it within a minute anyway, so if
    this still fails after a deploy, the relay itself is the problem -- which is
    worth knowing BEFORE an alarm is pointed at it."
    fi
    say "     found ${POINTS} data point(s): the relay is alive"
fi

# ── 2. create or re-apply ────────────────────────────────────────────────────
# put-metric-alarm is idempotent by name: an existing alarm is overwritten with
# exactly these settings, which is what makes re-running this safe and what
# makes it a repair as well as a creation. Someone can disable an alarm action
# in the console in two clicks.
say
say "  2. creating or re-applying the alarm"
CMD=(aws cloudwatch put-metric-alarm
     --alarm-name "${ALARM_NAME}"
     --alarm-description "The sf2 alert relay has written no heartbeat for $((PERIODS * PERIOD / 60)) minutes. Every application alert on this host is delivered by that script, so while this is firing the rest of the monitoring is silent rather than quiet. Check: systemctl list-timers sf2-alerts.timer; journalctl -u sf2-alerts.service -n 50"
     --namespace "${NAMESPACE}"
     --metric-name "${METRIC}"
     --statistic Sum
     --period "${PERIOD}"
     --evaluation-periods "${PERIODS}"
     --datapoints-to-alarm "${PERIODS}"
     --threshold 1
     --comparison-operator LessThanThreshold
     # THE ONE SETTING THAT MATTERS. Without it a metric that stops being
     # written leaves the alarm in INSUFFICIENT_DATA, which notifies nobody.
     --treat-missing-data breaching
     --alarm-actions "${TOPIC_ARN}"
     --ok-actions "${TOPIC_ARN}"
     --region "${REGION}")

if [[ "${DRY_RUN}" == "yes" ]]; then
    printf '      %s' "${CMD[0]}"
    printf ' %q' "${CMD[@]:1}"
    printf '\n'
    say
    say "=== dry run complete: nothing was created ==="
    exit 0
fi

"${CMD[@]}"
say "     ${ALARM_NAME} applied"

# ── 3. show what it reads ────────────────────────────────────────────────────
say
say "  3. current state"
aws cloudwatch describe-alarms --alarm-names "${ALARM_NAME}" --region "${REGION}" \
    --query 'MetricAlarms[].[StateValue,StateReason]' --output text

say
say "=== done. It will go to ALARM after $((PERIODS * PERIOD / 60)) minutes of silence. ==="
say "    To see it work: stop sf2-alerts.timer on the host, wait, start it again."
