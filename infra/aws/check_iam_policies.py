"""Refuse an inline IAM policy that grants more than this deployment needs.

    python3 -I infra/aws/check_iam_policies.py            # all three, by name
    python3 -I infra/aws/check_iam_policies.py a.json b.json

Run with -I so nothing on the host's PYTHONPATH can shadow an import.

WHY THIS FILE EXISTS. check_trust_policy.py answers "who may assume this role".
This one answers the other half, "and what may they then do" -- and that half has
no symptom when it is wrong. A policy that is too wide deploys perfectly, passes
every test, and shows up only in an incident. The specific widenings this
catches are all one-token edits that look like tidying:

    "Action": "ssm:*"                      every Systems Manager API
    "Action": "s3:*"                       including DeleteObject on the backups
    "Resource": "*"  on s3:PutObject       write anywhere in the account
    dropping the Project=sf2 condition     SendCommand to ANY instance, which
                                           means running a shell command as root
                                           on anything with an SSM agent

The last one is the sharpest: ssm:SendCommand on `*` is remote code execution
across every managed instance in the account, and it is the natural thing to
write when a tag condition makes a first attempt fail.

RESOURCE "*" IS ALLOWED ONLY WHERE AWS LEAVES NO CHOICE, and each case is named
below with the reason rather than waved through by a blanket rule. If AWS adds
resource support for one of them, the entry should be deleted and the policy
tightened -- an allowlist entry that is no longer necessary is itself a finding.
"""
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent

# The three inline policies this deployment attaches, and which role each is
# for. Checked together by default so a new one cannot be added without either
# appearing here or failing the "unknown file" check in CI.
POLICIES = {
    "gha-ecr-push-policy.json": "sf2-github-actions-ecr (push images)",
    "gha-deploy-policy.json": "sf2-github-actions-deploy (upload bundle, run deploy)",
    "instance-policy.json": "sf2-ec2-instance (pull images, read params, back up)",
}

# Actions AWS genuinely cannot scope to a resource. Verified, not assumed:
#
#   ecr:GetAuthorizationToken   returns an account-wide registry token; the ECR
#                               docs list its resource type as "none". The pull
#                               and push grants beside it are what scope access.
#   ssm:GetCommandInvocation    reads the RESULT of a command. The command id is
#   ssm:ListCommandInvocations  not known when the policy is written, and the
#                               only commands that exist are ones SendCommand
#                               was already authorized to create -- so this
#                               grants reading the output of work already
#                               permitted, not new reach.
UNSCOPEABLE = {
    "ecr:GetAuthorizationToken",
    "ssm:GetCommandInvocation",
    "ssm:ListCommandInvocations",
}

# Actions that may use Resource "*" ONLY while carrying a Condition that
# narrows them. kms:Decrypt is the case here: an alias is not valid in a
# Resource for a cryptographic operation (the key is identified by the
# ciphertext, not by name), and the AWS-managed aws/ssm key is created lazily --
# so naming its ARN would make this script's correctness depend on
# put-secrets.sh having run first. kms:ViaService is the condition that makes
# the grant meaningful: decrypt, but only when Systems Manager is the caller on
# our behalf, which is exactly the SecureString read path and nothing else.
# cloudwatch:PutMetricData is the second: CloudWatch has NO resource type for
# it at all -- a metric does not exist until it is written, so there is nothing
# to name in a Resource -- and the only lever AWS provides is the
# cloudwatch:namespace condition key. Without it this is "write any metric into
# any namespace in the account", which is how a compromised host poisons the
# alarms watching it. Rule 9 below checks the key and the value, not merely
# that a condition exists.
NEEDS_CONDITION = {"kms:Decrypt", "cloudwatch:PutMetricData"}

# The alert relay publishes to exactly one topic, named in full. A wildcard here
# would be the most useful thing on the host to an attacker who found it: SNS
# topics are how this account notifies a human, so publishing to any of them is
# the ability to send a convincing message AS the infrastructure -- "backup
# restored successfully", say, on the morning it did not.
ALERT_TOPIC = "sf2-alarms"

# The relay writes one metric, AlertRelayHeartbeat, and the namespace is the
# only scope CloudWatch offers. "sf2" exactly: not a prefix, not a pattern.
METRIC_NAMESPACE = "sf2"

# s3:prefix is a pattern match by nature -- "backups/*" cannot be expressed with
# StringEquals -- so StringLike is correct there and nowhere else in these
# files. Anywhere else it is the operator that turns a typo into a wildcard.
STRINGLIKE_OK_KEYS = {"s3:prefix"}

# Every S3 object grant must stay inside one of the two prefixes the bucket is
# organised around. `bucket/*` would pass a naive "is it scoped" test while
# granting the whole bucket.
S3_OBJECT_PREFIXES = ("deploy/", "backups/")


def as_list(value) -> list:
    if value is None:
        return []
    return value if isinstance(value, list) else [value]


def check(path: Path) -> list[str]:
    fails: list[str] = []
    try:
        doc = json.loads(path.read_text())
    except json.JSONDecodeError as exc:
        return [f"{path.name}: not valid JSON: {exc}"]

    statements = doc.get("Statement")
    if not isinstance(statements, list) or not statements:
        return [f"{path.name}: no Statement list"]

    for n, st in enumerate(statements, 1):
        sid = st.get("Sid") or f"statement {n}"
        where = f"{path.name} [{sid}]"

        if not st.get("Sid"):
            fails.append(
                f"{where}: no Sid. Every statement here is a deliberate grant, "
                f"and the Sid is where the reason is written; an unnamed one is "
                f"a grant nobody has to justify"
            )

        if st.get("Effect") != "Allow":
            fails.append(f"{where}: Effect is {st.get('Effect')!r}, expected 'Allow'")

        actions = as_list(st.get("Action"))
        if not actions:
            fails.append(f"{where}: no Action")
        for action in actions:
            if not isinstance(action, str):
                fails.append(f"{where}: Action {action!r} is not a string")
                continue
            # 1. No service-wide or global wildcards, ever.
            if action == "*" or action.endswith(":*"):
                fails.append(
                    f"{where}: Action {action!r} is a whole service. Name the "
                    f"calls this deployment makes; the list is short and the "
                    f"wildcard silently includes Delete* and Put*Policy"
                )
            elif "*" in action:
                fails.append(
                    f"{where}: Action {action!r} contains a wildcard; IAM action "
                    f"names are a closed set, so there is never a reason to "
                    f"pattern-match one"
                )

        resources = as_list(st.get("Resource"))
        if not resources:
            fails.append(f"{where}: no Resource")
        cond = st.get("Condition") or {}

        for resource in resources:
            if resource == "*":
                # 2. Resource "*" needs a justification: either the action
                #    cannot be scoped at all, or a condition narrows it.
                unscopeable = [a for a in actions if a in UNSCOPEABLE]
                conditional = [a for a in actions if a in NEEDS_CONDITION]
                if conditional and not cond:
                    fails.append(
                        f"{where}: Resource \"*\" for {conditional} with NO "
                        f"Condition. This action is only acceptable on \"*\" "
                        f"while a condition narrows it (see NEEDS_CONDITION)"
                    )
                elif not unscopeable and not conditional:
                    fails.append(
                        f"{where}: Resource \"*\" for {actions}, which are not in "
                        f"the unscopeable allowlist and carry no narrowing "
                        f"condition -- this grants the action account-wide"
                    )
                continue

            if not isinstance(resource, str):
                fails.append(f"{where}: Resource {resource!r} is not a string")
                continue

            # 3. An S3 object grant must name a prefix, not the whole bucket.
            if resource.startswith("arn:aws:s3:::") and "/" in resource:
                key = resource.split("/", 1)[1]
                if not key.startswith(S3_OBJECT_PREFIXES):
                    fails.append(
                        f"{where}: S3 resource {resource!r} is not confined to "
                        f"one of {S3_OBJECT_PREFIXES}; `bucket/*` looks scoped "
                        f"and is the entire bucket, backups included"
                    )

            # 4. An ECR grant must name the sf2-* repositories.
            if ":ecr:" in resource and "repository/" in resource:
                repo = resource.split("repository/", 1)[1]
                if not repo.startswith("sf2-"):
                    fails.append(
                        f"{where}: ECR resource {resource!r} is not confined to "
                        f"repository/sf2-*"
                    )

            # 5. An SSM parameter grant must stay under this deployment's path.
            if ":ssm:" in resource and "parameter/" in resource:
                param = resource.split("parameter/", 1)[1]
                if not param.startswith("sf2/prod"):
                    fails.append(
                        f"{where}: parameter resource {resource!r} reaches "
                        f"outside /sf2/prod"
                    )

        # 6. SendCommand must be confined to this project's instances. Without
        #    the tag condition it is root-equivalent command execution on every
        #    SSM-managed instance in the account.
        if "ssm:SendCommand" in actions:
            targets_instances = any(":instance/" in r for r in resources if isinstance(r, str))
            if targets_instances:
                tag = (cond.get("StringEquals") or {}).get("ssm:resourceTag/Project")
                if tag != "sf2":
                    fails.append(
                        f"{where}: ssm:SendCommand targets instances with "
                        f"ssm:resourceTag/Project = {tag!r}, expected 'sf2'. "
                        f"Without that condition this is remote command "
                        f"execution as root on every managed instance in the "
                        f"account"
                    )

        # 8. sns:Publish names ONE topic in full. A wildcard in the topic
        #    name, or Resource "*", is the ability to send a message as this
        #    infrastructure to whoever is subscribed -- which, for an alerting
        #    topic, means a convincing lie at the moment it is most believed.
        if "sns:Publish" in actions:
            bad = [r for r in resources
                   if not (isinstance(r, str)
                           and r.startswith("arn:aws:sns:")
                           and r.endswith(":" + ALERT_TOPIC)
                           and "*" not in r)]
            if bad or not resources:
                fails.append(
                    f"{where}: sns:Publish on {bad or resources}, expected one "
                    f"ARN ending in ':{ALERT_TOPIC}' with no wildcard. Any "
                    f"other topic is a channel this deployment does not own, "
                    f"and a wildcard is all of them"
                )

        # 9. cloudwatch:PutMetricData carries the namespace condition, with the
        #    EXACT key and value. NEEDS_CONDITION above only asserts that SOME
        #    condition exists, which a condition on an unrelated key would
        #    satisfy while narrowing nothing -- and the symptom would be none:
        #    the heartbeat would keep working.
        if "cloudwatch:PutMetricData" in actions:
            ns = (cond.get("StringEquals") or {}).get("cloudwatch:namespace")
            if ns != METRIC_NAMESPACE:
                fails.append(
                    f"{where}: cloudwatch:PutMetricData with "
                    f"StringEquals cloudwatch:namespace = {ns!r}, expected "
                    f"{METRIC_NAMESPACE!r}. CloudWatch has no resource type for "
                    f"this call, so the namespace condition is the ONLY scope "
                    f"there is: without it the host can write any metric into "
                    f"any namespace, including the ones its own alarms read"
                )

        # 10. StringLike only where a pattern is unavoidable.
        for op, pairs in cond.items():
            if "Like" not in op or not isinstance(pairs, dict):
                continue
            for key in pairs:
                if key not in STRINGLIKE_OK_KEYS:
                    fails.append(
                        f"{where}: {op} on {key!r}. Pattern matching in a "
                        f"condition is how a narrow grant becomes a wide one; "
                        f"only {sorted(STRINGLIKE_OK_KEYS)} needs it"
                    )

    return fails


def main() -> int:
    args = sys.argv[1:]
    if args:
        paths = [Path(a) for a in args]
    else:
        paths = [HERE / name for name in sorted(POLICIES)]
        missing = [p.name for p in paths if not p.is_file()]
        if missing:
            sys.exit(f"missing policy file(s): {', '.join(missing)}")

    all_fails: list[str] = []
    for path in paths:
        if not path.is_file():
            sys.exit(f"no such file: {path}")
        all_fails += check(path)

    if all_fails:
        print(f"\n  {len(all_fails)} problem(s)\n")
        for f in all_fails:
            print(f"  FAIL  {f}")
        print()
        return 1

    for path in paths:
        role = POLICIES.get(path.name, "")
        n = len(json.loads(path.read_text())["Statement"])
        print(f"  {path.name}: {n} statements, least privilege   {role}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
