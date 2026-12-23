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

./infra/aws/github-oidc.sh --dry-run        # both roles: push + deploy
./infra/aws/github-oidc.sh

# step 4, in this order -- the instance profile must exist before ec2.sh,
# and the bucket before anything writes to it
./infra/aws/s3.sh --dry-run
./infra/aws/s3.sh
./infra/aws/instance-role.sh --dry-run
./infra/aws/instance-role.sh
./infra/aws/put-secrets.sh --dry-run        # prompts, writes nothing
./infra/aws/put-secrets.sh
./infra/aws/put-secrets.sh --list           # names, types, versions. No values.
```

`--account-id <12 digits>` makes a dry run render real ARNs and the real bucket
name without calling `sts get-caller-identity`.

## The two GitHub roles, and why the environment forces a second one

A job with `environment: production` gets a **different `sub`** from GitHub —
not an extra claim, a different one:

| role | subject suffix | when it runs |
|---|---|---|
| `sf2-github-actions-ecr` | `ref:refs/heads/deploy/aws-ec2` | every push to the branch, unattended |
| `sf2-github-actions-deploy` | `environment:production` | only after Hossein approves |

So one role cannot serve both without trusting both strings — and a role that
trusts both **is assumable from a plain branch push**, which skips the approval
the environment exists to require. The gate would still appear in the GitHub UI
and protect nothing. `check_trust_policy.py --kind {push,deploy}` asserts each
document against its own suffix, and `--kind` is never inferred from the
document, because inferring it is exactly how a cross-wired policy would be read
as the kind it accidentally is.

The environment itself is not created by these scripts — it is a GitHub setting,
and `github-oidc.sh` prints the two things it needs (Hossein as required
reviewer, `deploy/aws-ec2` as the only deployment branch). Until it exists, the
deploy role is inert: nothing can present a subject GitHub does not mint.

## Least privilege, asserted rather than intended

`check_trust_policy.py` answers *who may assume this role*.
`check_iam_policies.py` answers *and what may they then do* — the half with no
symptom when it is wrong, since a policy that is too wide deploys perfectly and
shows up only in an incident. It runs on all three inline policies in CI and on
the rendered documents before AWS receives them.

The sharpest grant here is `ssm:SendCommand`, which is **root-equivalent command
execution on every instance it can reach**. It is confined by
`ssm:resourceTag/Project = sf2`, and dropping that condition is the natural thing
to write when a first attempt fails — so it has its own assertion and its own
proven mutant.

`Resource: "*"` is allowed only where AWS leaves no choice, and each case is
named in the checker with its reason rather than waved through:
`ecr:GetAuthorizationToken` (account-wide by design),
`ssm:GetCommandInvocation`/`ListCommandInvocations` (the command id is not
knowable when the policy is written, and only commands `SendCommand` was already
authorized to create exist), and `kms:Decrypt` — which is allowed on `*` **only
while a condition narrows it**.

### Why `kms:Decrypt` is on `*` with `kms:ViaService`

Two alternatives were considered and rejected:

- **Name the key by alias.** An alias is not valid in a `Resource` for a
  cryptographic operation — on decrypt the key is identified by the ciphertext,
  not by name.
- **Name the key's ARN.** The AWS-managed `aws/ssm` key is created *lazily*, on
  the first SecureString in the account. Naming its ARN would make this script's
  correctness depend on `put-secrets.sh` having run first, and the failure would
  be an ordering bug that works on a second attempt — the worst kind to debug.

`kms:ViaService = ssm.us-east-1.amazonaws.com` is what makes the grant
meaningful: decrypt, but only when Systems Manager is the caller on our behalf,
which is exactly the SecureString read path. Note that the `aws/ssm` key's own
key policy already permits every principal in the account to use it via SSM, so
**the identity grant is the gate**, not the key policy.

A tighter form exists and was deliberately not shipped:
`kms:EncryptionContext:PARAMETER_ARN` matching `…:parameter/sf2/prod/*`.
Parameter Store does pass `PARAMETER_ARN` as its encryption context, but the
condition was not verified against this path, and an unverified condition that
fails **closed** on the first production deploy costs more than the tightening
buys. Worth adding once there is a deploy to test it against.

## The bucket: one bucket, two prefixes

`sf2-<account>-us-east-1`. The account id is in the name because S3 names are
global: `sf2-us-east-1` is a name anyone could hold, and `BucketAlreadyExists`
tells you nothing about who holds it.

| prefix | holds | expires | written by |
|---|---|---|---|
| `deploy/<sha>/` | the bundle and `deploy.sh` | 90 days | the deploy role |
| `backups/` | nightly `pg_dump` | 30 days | the instance |

Every boundary here is drawn by **IAM, not by the bucket**: the deploy role can
write only `deploy/*`; the instance can read `deploy/*`, write and read
`backups/*`, and list nothing else. Two buckets would give the same isolation
plus a second set of Block Public Access, encryption, versioning and TLS
settings to keep in step — and the day they drift is the day the second one is
the public one.

**Neither principal may delete.** An expiry is the only way an object leaves,
which is why `check_s3_lifecycle.sh` asserts the *retentions* as well as the
limits: a lifecycle rule is a standing instruction to delete data, and the only
thing between "expire backups after 30 days" and "after 0 days" is a digit.

Two edges worth knowing:

- **`us-east-1` rejects a `LocationConstraint` naming itself**, while every
  other region requires one. The correct `create-bucket` here is the one that
  looks like it forgot the region.
- **On a versioned bucket, an expiry without `NoncurrentVersionExpiration`
  reclaims nothing** — the current version becomes a delete marker and every old
  version is kept and billed forever. The checker fails if that clause is
  dropped.

**SSE-S3, not SSE-KMS**, because nothing in this bucket is a secret: the bundle
carries no secret reference (asserted by `check_deploy_compose.py` B2) and a
`pg_dump` holds story text and bcrypt hashes. The secrets live in Parameter
Store, where SecureString is the right answer — a different decision for
different data.

## Secrets: Parameter Store, and how a rotation works

`put-secrets.sh` writes `/sf2/prod/*`. Values are read with `read -rs`, so
nothing typed is echoed, written to shell history, or visible in `ps`; the value
reaches the CLI through a mode-600 file in a mode-700 temp directory rather than
as an argument, because the CLI's own argument list is as public as any other.
**No value is ever printed** — not on write, not on `--list`, not in an error.

`infra/aws/params.sh` is the single list, and `check_params.py` holds it to a
three-way agreement with `.env.example` and the **rendered bundle**. Two details
there are not obvious and are documented at length in `params.sh`:

- `JWT_EXPIRY_HOURS` is marked `[dev default ok]` and is nevertheless
  **mandatory** on the instance. The bundle references it bare, so an absent
  value is substituted as *empty* rather than unset, and the gateway's
  `int(os.getenv("JWT_EXPIRY_HOURS", "24"))` raises `ValueError` on `""` at
  import. The container would refuse to start, naming an optional variable.
- `APP_ENV` and `COOKIE_SECURE` are **not** stored, even though `.env.example`
  marks them required in production. The instance runs the already-merged
  bundle, where both are literals. `.env.example`'s warning about nine "required
  variable APP_ENV is missing" errors is about running the two files together.

`POSTGRES_PASSWORD` and `REDIS_PASSWORD` are generated as **hex, not base64**,
because they are embedded in a DSN and base64's `+`, `/` and `=` corrupt one —
measured: `postgresql://postgres:<base64>@db:5432/storyforge` parses with
`hostname='postgres'` and `password=None`, which authenticates against nothing
while looking correct in the console. `DATABASE_URL` and `REDIS_URL` are then
*derived* from those passwords rather than typed, so the DSN and the password it
contains cannot disagree — a mismatch `.env.example` warns about and nothing
else checks.

To rotate one:

```fish
./infra/aws/put-secrets.sh --only JWT_SECRET    # then redeploy
```

The instance reads parameters **at deploy time, not continuously**, so a
rotation takes effect on the next release and the old value stays live until
then. Rotating a password whose DSN is derived from it rewrites both, and
`--only POSTGRES_PASSWORD` refuses rather than writing half the change.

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
