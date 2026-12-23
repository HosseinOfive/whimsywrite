"""Refuse a GitHub OIDC trust policy that is wider than one branch.

    python3 -I infra/aws/check_trust_policy.py --kind push   infra/aws/gha-trust-policy.json
    python3 -I infra/aws/check_trust_policy.py --kind deploy infra/aws/gha-deploy-trust-policy.json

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

THE SUBJECT IS ID-QUALIFIED, and that is not cosmetic. The first real workflow
run failed at the credential exchange, and CloudTrail showed the `sub` GitHub
had actually presented:

    repo:HosseinOfive@187822889/whimsywrite@1249674816:ref:refs/heads/deploy/aws-ec2

Both halves carry their numeric database id. Pinning that form is strictly
better than pinning names: a login or a repository name can be renamed and the
old name re-registered by somebody else, who would then inherit a trust policy
that still names it. An id is permanent and cannot be re-registered. So a
policy whose sub lacks `@<digits>` is now a FAILURE rather than an alternative
spelling -- it is the shape that did not work AND the shape that could one day
work for the wrong person.

TWO MODES, because this file is run on two different things:

  * the committed TEMPLATE, by CI, where owner, repo and both ids are still
    placeholders. Shape only.
  * the RENDERED document, by github-oidc.sh, moments before AWS receives it.
    There the ids must be digits, and with --expect-sub the whole subject must
    equal the one derived from the live GitHub API -- which is what catches an
    id that is well-formed but simply wrong.

A rendered document is told apart from a template by the presence of `__`, so a
half-rendered policy cannot slip through the looser check.

TWO ROLES, AND --kind IS MANDATORY. Step 4 adds a second role, because a job
with `environment: production` gets a DIFFERENT subject from GitHub:

    push role    repo:<o>@<id>/<r>@<id>:ref:refs/heads/deploy/aws-ec2
    deploy role  repo:<o>@<id>/<r>@<id>:environment:production

That is not a detail -- it is the reason there are two roles at all. A single
role trusting both would be assumable from a plain branch push, which skips the
manual approval the environment exists to require; and the branch-scoped push
role cannot be used by an environment job even if someone tries.

So the suffix is supplied by --kind, never inferred from the document. Inferring
it would defeat the check whose whole job is to catch a CROSS-WIRED policy: a
deploy role that trusts a branch ref would simply be "inferred" as a push policy
and pass. With --kind, the caller states which role the file is for and the
document has to agree.
"""
import json
import re
import sys
from pathlib import Path

PROVIDER = "token.actions.githubusercontent.com"
DEPLOY_BRANCH = "deploy/aws-ec2"
ENVIRONMENT = "production"
EXPECTED_AUD = "sts.amazonaws.com"

# The one acceptable shape, in two strictnesses.
#
# Owner and repo are matched loosely in both -- loosely meaning "no colon, no
# asterisk, no @", not "anything": a `*` smuggled into the owner would otherwise
# pass a check whose entire purpose is to reject one, and allowing `@` there
# would let `owner@1/repo@2` be read as a name rather than as an id.
_NAME = r"[A-Za-z0-9._\-]+"

# What each role's subject ends with. The push role is scoped to a BRANCH; the
# deploy role to a GitHub ENVIRONMENT, which is what carries the manual
# approval. These are the literal claim suffixes GitHub mints.
SUFFIX = {
    "push": "ref:refs/heads/" + DEPLOY_BRANCH,
    "deploy": "environment:" + ENVIRONMENT,
}

# The two directions of being cross-wired, named so the diagnosis can say which
# one happened rather than just "does not match".
WRONG_KIND = {"push": "deploy", "deploy": "push"}


def _sub_re(kind: str) -> re.Pattern[str]:
    """Rendered: the ids must be digits. This is what AWS receives."""
    tail = ":" + re.escape(SUFFIX[kind]) + r"$"
    return re.compile(r"^repo:" + _NAME + r"@[0-9]+/" + _NAME + r"@[0-9]+" + tail)


def _sub_template_re(kind: str) -> re.Pattern[str]:
    """Template: the ids may be the two exact placeholder tokens, and nothing else.

    Spelling them out rather than accepting "anything with underscores" keeps a
    typo'd placeholder -- which `render()` would leave in the document verbatim
    -- a failure here rather than an "Not authorized" in CI a day later.
    """
    tail = ":" + re.escape(SUFFIX[kind]) + r"$"
    return re.compile(
        r"^repo:" + _NAME + r"@__GITHUB_OWNER_ID__/" + _NAME
        + r"@__GITHUB_REPO_ID__" + tail
    )

# Any condition operator that performs pattern matching. StringEquals is exact;
# everything here is not, and a policy that uses one has to justify itself
# somewhere other than this repository.
FUZZY_OPERATORS = (
    "StringLike", "StringNotLike", "ArnLike", "StringEqualsIgnoreCase",
    "ForAnyValue:StringLike", "ForAllValues:StringLike",
)


def check(doc: dict, kind: str, expect_sub: str | None = None) -> list[str]:
    fails: list[str] = []
    sub_re, sub_template_re = _sub_re(kind), _sub_template_re(kind)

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
        else:
            # A template still holds placeholders; anything else is what AWS
            # will receive and is held to the digits.
            is_template = "__" in sub
            pattern = sub_template_re if is_template else sub_re
            if not pattern.match(sub):
                reason = f"does not end with :{SUFFIX[kind]}"
                # The cross-wiring cases first, because they are the ones a
                # generic "does not match" would describe uselessly. A deploy
                # role trusting a branch ref is assumable from a plain push,
                # which bypasses the environment's manual approval entirely --
                # the role would work, and the gate would be gone.
                if sub.endswith(":" + SUFFIX[WRONG_KIND[kind]]):
                    other = WRONG_KIND[kind]
                    reason = (
                        f"is the {other.upper()} role's subject on the {kind.upper()} "
                        f"role's policy. "
                        + (
                            "An environment-scoped role that trusts a branch ref "
                            "can be assumed by any push to that branch, with no "
                            "manual approval -- the deployment gate would still "
                            "appear in the UI and mean nothing"
                            if kind == "deploy" else
                            "A branch-scoped role that trusts the environment "
                            "widens the image-push grant to every approved "
                            "deployment job"
                        )
                    )
                elif "*" in sub or "?" in sub:
                    reason = "contains a wildcard"
                elif "refs/heads/main" in sub:
                    reason = "names main, which is the reference implementation and "\
                             "must never be able to deploy"
                elif ":pull_request" in sub or "refs/tags/" in sub:
                    reason = "names something other than a branch ref"
                elif "@" not in sub:
                    reason = ("is the name-only form; GitHub presents the "
                              "ID-qualified subject, so this matches nothing -- "
                              "and a bare name can be renamed and re-registered "
                              "by someone else")
                elif re.match(r"^repo:" + _NAME + r"/", sub):
                    reason = ("qualifies the repository but not the owner; both "
                              "halves carry an id")
                elif not is_template and re.search(r"@(?![0-9]+[/:])", sub):
                    reason = "has an id that is not a run of digits"
                fails.append(
                    f"{where}: sub is {sub!r}, which {reason}; expected exactly "
                    f"repo:<owner>@<id>/<repo>@<id>:{SUFFIX[kind]}"
                )

            # The shape can be perfect and the ids still wrong. Only the live
            # GitHub API knows them, so github-oidc.sh passes what it derived.
            if expect_sub is not None and sub != expect_sub:
                fails.append(
                    f"{where}: sub is {sub!r} but GitHub reports this repository's "
                    f"subject as {expect_sub!r}; an id that is well-formed and "
                    f"wrong fails exactly like one that is malformed, except at "
                    f"the credential exchange in CI rather than here"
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
    args = sys.argv[1:]
    kind: str | None = None
    if "--kind" in args:
        i = args.index("--kind")
        if i + 1 >= len(args):
            sys.exit("--kind needs a value: push or deploy")
        kind = args[i + 1]
        del args[i:i + 2]
    if kind not in SUFFIX:
        sys.exit(
            f"--kind is required and must be one of {sorted(SUFFIX)}; it is not "
            f"inferred from the document, because inferring it would let a "
            f"cross-wired policy be read as the kind it accidentally is"
        )
    expect_sub: str | None = None
    if "--expect-sub" in args:
        i = args.index("--expect-sub")
        if i + 1 >= len(args):
            sys.exit("--expect-sub needs the subject it should equal")
        expect_sub = args[i + 1]
        del args[i:i + 2]
    if len(args) != 1:
        print(__doc__)
        return 2
    path = Path(args[0])
    if not path.is_file():
        sys.exit(f"no such file: {path}")

    try:
        doc = json.loads(path.read_text())
    except json.JSONDecodeError as exc:
        sys.exit(f"{path} is not valid JSON: {exc}")

    fails = check(doc, kind, expect_sub)
    if fails:
        print(f"\n  {path}: {len(fails)} problem(s)\n")
        for f in fails:
            print(f"  FAIL  {f}")
        print()
        return 1
    mode = "template" if "__" in path.read_text() else "rendered"
    extra = ", matching the subject GitHub reports" if expect_sub else ""
    scope = (
        f"the {ENVIRONMENT} environment" if kind == "deploy"
        else f"the {DEPLOY_BRANCH} branch"
    )
    print(
        f"  {path}: the {kind} role's trust policy admits {scope} of one "
        f"repository only ({mode}, ID-qualified{extra})"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
