# `infra/aws/` — the account-side setup

Idempotent AWS CLI scripts, run by hand. Terraform or CDK is a deliberate
backlog item rather than an oversight: there are two resources here, both
created once, and the thing that actually needs to be reviewable is *what the
trust policy permits* — which reads better as 20 lines of JSON with a checker
beside it than as HCL plus a state file nobody else can apply.

Everything runs in **us-east-1**.

```fish
# always read the dry run first; it executes nothing at all, not even
# `sts get-caller-identity`
./infra/aws/ecr.sh --dry-run
./infra/aws/ecr.sh

./infra/aws/github-oidc.sh --dry-run
./infra/aws/github-oidc.sh
```

Both are safe to re-run. `ecr.sh` re-applies settings to repositories that
already exist; `github-oidc.sh` re-applies the trust policy and the inline
policy to a role that already exists, which is how a widened policy gets
narrowed again. Pass `--account-id <12 digits>` to render a realistic ARN in a
dry run without making a call.

## The checkers

| Script | Asserts | Run by |
|---|---|---|
| `check_trust_policy.py` | the OIDC trust policy admits **one branch of one repository** | `github-oidc.sh`, before sending it to AWS; and CI |
| `check_lifecycle_policy.sh` | the ECR lifecycle policy is within the limits **AWS enforces on receipt** | `ecr.sh`, before its first AWS call, in `--dry-run` too; and CI |

`check_lifecycle_policy.sh` exists because of a specific failure. The first dry
run validated the policy as JSON, printed every command, and looked complete;
the real run then died on the first repository with

```
Lifecycle policy validation failure: string "Keep the 15 newest images. …"
is too long (length: 273, maximum allowed: 255)
```

The dry run had checked *shape*, not the constraints the service applies when
the request arrives. Because the loop creates as it goes, the account was left
with `sf2-api` created, twelve repositories absent, and no lifecycle policy
anywhere — a half-configured account from a script whose entire promise is
idempotence. The checker now mirrors ECR's limits (description ≤ 255, ≤ 50
rules, unique priorities, a `tagStatus: any` rule last) and runs first.

## Why the lifecycle policy says what it says

The policy document carries two short descriptions because **255 characters is
the limit and a policy document cannot hold comments**. The reasoning lives
here instead.

**Expire untagged images after 1 day.** An image loses its tag when a build is
abandoned, or when a manifest is replaced under a tag. Nothing refers to it
afterwards and ECR charges storage for it either way. One day rather than zero
so that a push interrupted midway has a window to be completed rather than
collected.

> This is also why the `images` job sets `provenance: false` and `sbom: false`.
> With either enabled, BuildKit pushes an **image index** whose children are
> untagged — the platform manifest plus an attestation manifest. The index
> carries the SHA tag, its children do not, and this rule would delete the
> pieces the index still points at, leaving a tag that resolves to nothing. The
> symptom appears a day after a successful deploy, on the next `docker compose
> pull`. One manifest per tag, and the rule is safe by construction.

**Keep the 15 newest images.** Rollback is a tag change, so this number is
literally how many commits back a rollback can reach. Fifteen is a few weeks of
this project's commit rate, and ECR storage is $0.10/GB-month.

**`tagStatus: any`, not `tagged`.** Tags here are 40-hex commit SHAs with no
common prefix, and a `tagged` rule requires a `tagPrefixList` to select
anything. ECR also requires an `any` rule to be the **last** rule by priority,
since it matches everything and anything behind it would be dead — which is
check 4 in the checker.

## Why the ECR settings are what they are

- **`IMMUTABLE` tags.** "What runs is what CI tested" is only true if a commit
  SHA cannot be made to mean a different image later. With mutable tags, re-running
  a workflow on the same commit would silently replace the artefact under a
  running instance.
- **`scanOnPush=true`.** Findings cost nothing to collect and cannot be
  collected retroactively for an image that has already been expired.
- **`AES256`.** Encryption at rest with an AWS-owned key. KMS bills per request
  to solve a key-custody problem this project does not have. **It cannot be
  changed after creation** — `ecr.sh` reports what it finds rather than
  pretending to re-apply it.

## Why OIDC and no stored key

An `AWS_ACCESS_KEY_ID` / `AWS_SECRET_ACCESS_KEY` pair in GitHub secrets is a
long-lived credential in a third party's database. It cannot be rotated without
a human remembering to, it is readable by any workflow in the repository, and it
survives a compromise of the CI provider until somebody notices.

OIDC replaces it with a token GitHub mints per job and AWS exchanges for
credentials that expire in an hour. The only thing stored in the repository is
the role ARN, as a repository **variable** rather than a secret, because an
identifier that the workflow file reads is not a secret and pretending otherwise
only makes the workflow harder to review.

The trust policy is the entire boundary, and every way of widening it is a
one-character edit that still deploys perfectly:

| Edit | Effect |
|---|---|
| `"…:sub": "repo:owner/repo:*"` | any branch, any tag, any pull request |
| `StringLike` for `StringEquals` | makes the `*` above mean something |
| `…:ref:refs/heads/main` | the branch that is explicitly **not** production |
| no `aud` condition | any audience, so any issuer's GitHub-shaped token |

None of those fails a deploy. `check_trust_policy.py` refuses all four, and
`github-oidc.sh` runs it on the **rendered** document — a template that passes
and a render that does not would be the worst of both.

## What is not in git

The policy documents are committed with `__AWS_ACCOUNT_ID__`,
`__GITHUB_OWNER__` and `__GITHUB_REPO__` placeholders. `github-oidc.sh` renders
them into a `mktemp -d` that is removed on exit, so the account id never enters
the repository.
