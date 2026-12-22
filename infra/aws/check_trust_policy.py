"""Refuse a GitHub OIDC trust policy that is wider than one branch.

    python3 -I infra/aws/check_trust_policy.py infra/aws/gha-trust-policy.json

Run with -I so nothing on the host's PYTHONPATH can shadow an import. Python
rather than bash-plus-jq for the same reason check_deploy_compose.py is: these
are assertions about a JSON STRUCTURE, and `jq -e` chains express "this field
equals that" far less clearly than they express "this field exists". The
project's bash-with-arrays rule covers the scripts that drive processes --
check_fake_guards.sh, check_cap_twins.sh -- and this is not one.

WHY THIS FILE EXISTS. The trust policy is the only thing deciding which GitHub
workflow runs may mint AWS credentials. Every way of getting it wrong is a
one-character edit that still deploys perfectly:

    "...:sub": "repo:owner/repo:*"              any branch, any tag, any PR
    "StringLike" instead of "StringEquals"      makes the * above meaningful
    ".../ref:refs/heads/main"                   the branch that is NOT production
    a missing `aud` condition                   any audience, so any issuer's
                                                token shaped like GitHub's

None of those fails a deploy. They widen who can push an image that the
instance will then run as root-equivalent inside the stack. A policy nobody
has watched REFUSE a wildcard is a policy nobody has tested, so this script is
run on the real document by github-oidc.sh before it is ever sent to AWS, and
again by CI on every push.
"""
import json
import re
import sys
from pathlib import Path

PROVIDER = "token.actions.githubusercontent.com"
DEPLOY_BRANCH = "deploy/aws-ec2"
EXPECTED_AUD = "sts.amazonaws.com"

# The one acceptable shape. Owner and repo may still be the template's
# placeholders, so they are matched loosely -- but loosely means "no colon and
# no asterisk", not "anything": a `*` smuggled into the owner would otherwise
# pass a check whose entire purpose is to reject one.
SUB_RE = re.compile(
    r"^repo:[A-Za-z0-9._\-]+/[A-Za-z0-9._\-]+:ref:refs/heads/" + re.escape(DEPLOY_BRANCH) + r"$"
)

# Any condition operator that performs pattern matching. StringEquals is exact;
# everything here is not, and a policy that uses one has to justify itself
# somewhere other than this repository.
FUZZY_OPERATORS = (
    "StringLike", "StringNotLike", "ArnLike", "StringEqualsIgnoreCase",
    "ForAnyValue:StringLike", "ForAllValues:StringLike",
)


def check(doc: dict) -> list[str]:
    fails: list[str] = []

    statements = doc.get("Statement")
    if not isinstance(statements, list) or not statements:
        return ["the policy has no Statement list"]
    if len(statements) != 1:
        fails.append(
            f"the policy has {len(statements)} statements; one role, one way in "
            f"-- a second statement is a second answer to 'who may assume this'"
        )

    for n, st in enumerate(statements, 1):
        where = f"statement {n}"

        if st.get("Effect") != "Allow":
            fails.append(f"{where}: Effect is {st.get('Effect')!r}, expected 'Allow'")

        if st.get("Action") != "sts:AssumeRoleWithWebIdentity":
            fails.append(
                f"{where}: Action is {st.get('Action')!r}, expected the single "
                f"'sts:AssumeRoleWithWebIdentity'"
            )

        federated = (st.get("Principal") or {}).get("Federated")
        if not isinstance(federated, str) or not federated.endswith(f"oidc-provider/{PROVIDER}"):
            fails.append(
                f"{where}: Principal.Federated is {federated!r}; it must name the "
                f"{PROVIDER} OIDC provider and nothing else"
            )

        cond = st.get("Condition")
        if not isinstance(cond, dict) or not cond:
            fails.append(
                f"{where}: no Condition at all -- the role would be assumable by "
                f"ANY repository on GitHub"
            )
            continue

        # 1. StringEquals, and only StringEquals.
        for op in cond:
            if op in FUZZY_OPERATORS or "Like" in op:
                fails.append(
                    f"{where}: condition operator {op!r} performs pattern matching; "
                    f"only StringEquals is exact, and exactness is the point"
                )
        if "StringEquals" not in cond:
            fails.append(f"{where}: no StringEquals condition")
            continue
        exact = cond["StringEquals"]

        # 2. The audience is pinned.
        aud = exact.get(f"{PROVIDER}:aud")
        if aud != EXPECTED_AUD:
            fails.append(
                f"{where}: aud is {aud!r}, expected {EXPECTED_AUD!r} -- without it "
                f"a token minted for another audience would be accepted"
            )

        # 3. The subject is exactly one branch of one repository.
        sub = exact.get(f"{PROVIDER}:sub")
        if sub is None:
            fails.append(
                f"{where}: no `sub` condition, so any workflow in any repository "
                f"using this provider could assume the role"
            )
        elif isinstance(sub, list):
            fails.append(
                f"{where}: `sub` is a list of {len(sub)} values; a list is an OR, "
                f"and this role has exactly one caller"
            )
        elif not SUB_RE.match(sub):
            reason = "does not name the deploy branch"
            if "*" in sub or "?" in sub:
                reason = "contains a wildcard"
            elif "refs/heads/main" in sub:
                reason = "names main, which is the reference implementation and "\
                         "must never be able to deploy"
            elif ":pull_request" in sub or "refs/tags/" in sub:
                reason = "names something other than a branch ref"
            fails.append(
                f"{where}: sub is {sub!r}, which {reason}; expected exactly "
                f"repo:<owner>/<repo>:ref:refs/heads/{DEPLOY_BRANCH}"
            )

        # 4. Belt and braces: no wildcard anywhere in any condition value, under
        #    any operator. The checks above are shape-specific; this one would
        #    catch a wildcard in a condition key nobody thought to name.
        for op, pairs in cond.items():
            if not isinstance(pairs, dict):
                continue
            for key, value in pairs.items():
                for v in (value if isinstance(value, list) else [value]):
                    if isinstance(v, str) and "*" in v:
                        fails.append(
                            f"{where}: condition {op}.{key} contains a wildcard ({v!r})"
                        )

    return fails


def main() -> int:
    if len(sys.argv) != 2:
        print(__doc__)
        return 2
    path = Path(sys.argv[1])
    if not path.is_file():
        sys.exit(f"no such file: {path}")

    try:
        doc = json.loads(path.read_text())
    except json.JSONDecodeError as exc:
        sys.exit(f"{path} is not valid JSON: {exc}")

    fails = check(doc)
    if fails:
        print(f"\n  {path}: {len(fails)} problem(s)\n")
        for f in fails:
            print(f"  FAIL  {f}")
        print()
        return 1
    print(f"  {path}: the trust policy admits one branch of one repository only")
    return 0


if __name__ == "__main__":
    sys.exit(main())
