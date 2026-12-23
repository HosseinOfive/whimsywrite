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

# the host, last: it needs the instance profile to exist
./infra/aws/ec2.sh --dry-run
./infra/aws/ec2.sh --email you@example.com  # --email is required for a real run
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


## The host

One `t3.small` in `us-east-1`, `Project=sf2` / `Name=sf2-prod`, created by
`ec2.sh`. Everything below is a decision rather than a default.

| | | why |
|---|---|---|
| AMI | `resolve:ssm:/aws/service/ami-amazon-latest/al2023-…` | EC2 resolves the public parameter **at launch**, so there is no second AWS call, nothing to refresh, and no stale pin |
| root volume | 30 GB gp3, **encrypted** | |
| metadata | IMDSv2 **required**, **hop limit 1** | see below |
| credits | **standard**, not unlimited | see below |
| ingress | 80 and 443 only, v4 and v6 | **no port 22** |
| egress | default allow-all | ECR, S3, SSM, Let's Encrypt and OpenAI are TLS endpoints with unstable addresses; a prefix-list allowlist on one host would only break on the day one of them changed |

### Hop limit 1 is what keeps the instance role out of the containers

The metadata service answers over a link-local address with a TTL, and every
container sits **one network hop behind the host**. With a hop limit of 1 the
response TTL expires before it can be routed back into a container, so a process
that achieves code execution in the gateway **cannot read** the credentials that
let this host pull images, read `/sf2/prod/*` and write backups. `HttpTokens=required`
adds the PUT-then-GET exchange, so a server-side request forgery bug — which can
usually only make a GET — cannot reach it either. Commit 4 proves both
directions empirically rather than asserting them.

The inline policy is scoped as if this were not true. Defence in depth means
both.

### Credits `standard`, not `unlimited`

On `unlimited` a runaway process does not slow down — it silently **buys CPU**,
and the first signal is the bill. On `standard` the instance throttles to its
20% baseline instead: visible, bounded, and the same trade the spend caps make,
for the same reason. An unbounded charge is not recoverable the way a slow
afternoon is.

The `CPUCreditBalance` alarm is what makes that choice safe rather than a
surprise. A t3.small earns 24 credits an hour and banks up to 576; below ~50 it
is roughly two hours from throttling. The alarm needs **6 periods of 5 minutes**
because the balance dips during a deploy — fourteen images pulled and started —
and a single-period alarm would fire on every release.

### No port 22, and nothing to lose

SSH would mean a key pair: a private key on a laptop that nobody rotates, an
`authorized_keys` file to manage, and port 22 answering every scanner on the
internet from the moment the Elastic IP is associated. Administration goes
through **SSM Session Manager**, which needs no inbound port — the agent dials
*out*, access is an IAM decision rather than a file on the host, and every
session is logged in CloudTrail against a named principal.

```fish
aws ssm describe-instance-information --region us-east-1 \
    --filters Key=InstanceIds,Values=<id> \
    --query 'InstanceInformationList[].[PingStatus,PlatformName,AgentVersion]' --output table
aws ssm start-session --target <id> --region us-east-1
```

`PingStatus Online` appears only once the agent has registered, a couple of
minutes after the instance is `running`. An **empty list means wait, not
broken**.

### The Elastic IP is what makes automatic recovery automatic

`StatusCheckFailed_System` is AWS's check of the **hardware** under the
instance, and its `recover` action migrates the instance to healthy hardware,
keeping the instance id and the Elastic IP — so DNS never changes and nothing is
re-pointed. Without the address, recovery would move the host behind a new IP
while Namecheap still pointed at the old one.

Deliberately **not** `StatusCheckFailed_Instance`: that fails for reasons inside
the guest — a full disk, a kernel problem — and `recover` fixes none of them. It
would reboot in a loop while the condition recurred.

The alarms notify through an SNS topic. **Until the confirmation email is
clicked the subscription is `PendingConfirmation` and delivers nothing**, which
is why `ec2.sh` refuses a real run without `--email`: an alarm with no
subscriber is a dashboard nobody opens.

### DNS, at Namecheap

Advanced DNS on **`hpnejatian.com`** → Add New Record:

```
Type   A Record
Host   whimsywrite
Value  <the Elastic IP>
TTL    1 min
```

**`Host` is `whimsywrite`, not the full name** — Namecheap appends the zone, so
the full name there produces `whimsywrite.hpnejatian.com.hpnejatian.com`.

Low TTL first. Let's Encrypt resolves this name to prove control, and a wrong
record cached for an hour is an hour of failed validations against a rate limit.

```fish
dig +short whimsywrite.hpnejatian.com
```

**Caddy cannot get a certificate until this resolves.** The HTTP-01 challenge
needs Let's Encrypt to reach the host on port 80 *by name*, so deploying first
gives a stack that comes up and serves TLS errors.

### User data: what it does, and what it deliberately does not

`user-data.sh` installs Docker and the Compose plugin, makes a 2 GB swap file,
creates `/opt/sf2/{releases,backups,bin}` mode 700, enables Docker, then
**verifies all of it** and writes `/opt/sf2/.user-data-status`. A script that
half-worked is worse than one that failed, because the first deploy then fails
further in with an unrelated-looking error.

It contains **no secrets and cannot**: user data is readable by anything that
reaches the metadata service and is preserved in the instance's attributes for
its whole life. `ec2.sh` greps it for credential patterns and refuses before any
AWS call — a secret there cannot be un-leaked by editing the file, only by
replacing the instance.

**It does not install the backup timer**, though the brief lists it here. User
data runs exactly once, ever: a mistake in it is fixable only by replacing the
host, and an edit does not reach a host that already booted. `deploy.sh` runs on
every release, so commit 4 installs the backup script and its systemd units from
there, idempotently — a broken timer is then fixed by redeploying.

**The Compose plugin has two deterministic paths, and the host records which it
took.** Published guidance disagrees about whether `docker-compose-plugin` is in
AL2023's own repositories, and that cannot be settled from a laptop — so the
script tries, then *verifies*.

| | | |
|---|---|---|
| **A** | the distribution package | preferred: signed by Amazon's repo, keeps receiving dnf updates |
| **B** | pinned release binary, `v5.8.1` | checked against `infra/aws/compose.sha256`, installed to `/usr/local/lib/docker/cli-plugins/docker-compose` |

**Path B does not fetch the `.sha256` published beside the binary**, and that is
the point rather than a detail. That file sits in the same release, served by the
same host: whoever can replace the binary can replace the checksum next to it,
so comparing them verifies *transport integrity* and nothing about provenance.
The committed digest was verified once, by a human reading a diff, and every
install since is compared against that review — the same discipline as
`FROM …@sha256:` one layer out. What runs is what was reviewed.

The digest's provenance is recorded in `compose.sha256` itself: downloaded on
2026-12-23, hashed locally with `sha256sum`, cross-checked against docker/compose's
published checksum for the same release (both
`cf2713394ca63900da5d00e0be12045634cea93a504e1ab2f2ae24eed7f2d359`), and the file
confirmed to be a static x86-64 Go ELF reporting `Docker Compose version v5.8.1`.

**A mismatch refuses** — not retried, not re-downloaded, not worked around. The
two explanations are a corrupted transfer and a substituted binary, the host
cannot tell them apart, and the second would be a root-level container plugin on
the machine holding the production database. `ec2.sh` substitutes the digest at
launch and validates its shape first (64 lowercase hex, the x86_64 asset name,
exactly one line), because a malformed pin would otherwise reach the instance as
a checksum that can never match and read like a corrupted download.

**The render is one named file, and the launch asserts on it.** `ec2.sh` writes
`infra/aws/.user-data.rendered.sh` (gitignored, mode 600, *kept*), the dry run
prints that real path, and `run-instances` reads that same file. Immediately
before the launch, `assert_rendered_user_data` checks the bytes AWS will receive:
no `__…__` placeholder of any name survives, and the digest in the file equals
`compose.sha256`. It refuses otherwise.

This exists because the first boot failed. The placeholder was substituted
globally, so it was rewritten in all three places it appeared -- including in
the guard that tested *for* it. The guard's pattern came to contain the digest,
the digest matched its own pattern, and a correctly rendered script refused
itself with "the pinned checksum was not substituted into this script". Three
changes answer it: the substitution is anchored to the assignment line, a second
mention anywhere in the template is refused, and the on-host guard validates the
digest's *shape* (`^[0-9a-f]{64}$`) rather than comparing it with a token --
an expression holding nothing the substitution can rewrite.

The dry run also used to print `--user-data "file://<rendered>/user-data.sh"`, a
path that never existed, which made the printed command unrunnable and its
obvious repair -- the template's path -- silently wrong.

`/opt/sf2/.user-data-status` records `compose-install:` either way. Without it,
"is this host getting Compose updates through dnf, or frozen at a digest only a
commit can move" is a question with no answer after the fact.

Not chosen: Docker's CE repo, which *is* signed and would be a legitimate second
source — but adding it to AL2023 can shadow Amazon's `docker` package, and
choosing between two Docker distributions is a decision for a human rather than
a side effect of a boot script.

**Dependabot does not watch `compose.sha256`** — there is no ecosystem for "a
checksum in a text file", and `SECURITY.md` argues that a pin with nothing
proposing the bump stops receiving fixes silently. Tolerable here because this is
the *fallback* (the primary path does get updates), because the status file makes
the actual state visible, and because `docker compose` is a client talking to the
local daemon over a unix socket, parsing a file this repository wrote, with no
network exposure. Bumping it is: download, verify both ways, replace the digest,
commit.

Swap notes: `chmod 600` happens **before** `mkswap`, because swap holds whatever
was in memory including decrypted secrets, and `mkswap` only *warns* about loose
permissions. It is added to `/etc/fstab` because the recover action reboots the
host, and swap that lasts until the first reboot is absent exactly when the host
has just been disrupted. `vm.swappiness=10`, because the default 60 pages out
agents that are merely between turns.


## Deploying

```
push to deploy/aws-ec2
  -> verify, e2e            (no AWS credentials at all)
  -> images                 (push role: branch-scoped sub)
  -> bundle                 (no credentials; envsubst of two variables)
  -> deploy                 (deploy role: environment-scoped sub)
       |
       +- MANUAL APPROVAL, because `environment: production` names a reviewer
       +- upload bundle + deploy.sh + validate-params.sh to deploy/<sha>/
       +- ssm send-command, targeted by tag:Project=sf2
       +- the INSTANCE pulls, writes .env, and deploys itself
```

CI never connects to the host. It writes to S3 and asks SSM to run a command;
the instance fetches what it needs with its own role. That is why the security
group has no port 22 and no CI address range, and why a compromised workflow
reaches the host only through one document on one tagged instance.

**`deploy.sh` is uploaded per release, not installed on the host.** The script
that deploys a commit should be the script *from* that commit — otherwise a
rollback runs today's deploy logic against yesterday's bundle, on the one day
you are already having a bad day.

**The nine steps**, in order, with the two that decide correctness marked:

| | step | notes |
|---|---|---|
| 1 | preflight | root, 40-hex SHA, Compose present |
| 2 | fetch the release | **refuses a bundle whose images carry another SHA** |
| 3 | write `.env` | from Parameter Store, `umask 077`, mode 600 root:root, every value validated |
| 4 | ECR login | password through a pipe, never argv |
| 5 | pull | before `up`, so a registry fault fails while the old release still serves |
| 6 | `up -d` | from the new directory; **`name: sf2` is why this replaces rather than duplicates** |
| 7 | wait for containers | healthy, or exited 0 (`migrate` is a one-shot) |
| 8 | smoke test | through Caddy over TLS: `/`, `/api/health`, `/api/db-test`, HSTS |
| 9 | promote or roll back | `ln -sfn` is atomic; rollback needs no network |

**Rollback reads nothing from the network.** The previous release directory
still holds its own compose file and its own `.env`, and the images are still in
the local Docker cache — which matters, because the failure being recovered from
may be S3, Parameter Store or ECR.

**On the first deploy there is nothing to roll back to.** `deploy.sh` says so,
leaves the stack up for diagnosis rather than destroying the only evidence, and
deliberately does **not** create `current` — so the next attempt still sees a
first deploy and this one cannot be mistaken for the running state.

Run it by hand through Session Manager exactly as CI does:

```fish
sudo /opt/sf2/bin/deploy-<sha>.sh <sha>            # or --dry-run first
```


## Backups, and proving they restore

`backup.sh` runs nightly at **03:17 UTC** (`sf2-backup.timer`, `Persistent=true`,
five-minute jitter) and uploads a gzipped `pg_dump` to `backups/`. The bucket's
lifecycle rule expires those after 30 days, so retention lives in one place.

**`pg_dump`, not an EBS snapshot.** A snapshot of a running Postgres volume is
crash-consistent, not transaction-consistent: it restores like a server that
lost power — usually fine, sometimes not. A logical dump is consistent by
construction, restores into any Postgres of the same major version, can be
inspected, and survives the instance being replaced.

**Installed by `deploy.sh`, not by user data.** User data runs once, ever, so a
mistake in a timer installed there could only be fixed by replacing the host. On
every *successful* release the scripts and units are reinstalled; a failed deploy
skips it, so a rolled-back release leaves nothing behind.

**The backup is judged on the artefact, not on an exit code.** `pg_dump`'s status
is lost to the `| gzip` pipe, so the script checks the gzip decompresses, that it
is over 1000 bytes, and that it contains `CREATE TABLE` or `COPY`. That is what
catches the failure that actually matters: a dump taken while the `db` container
was down produces a perfectly valid, perfectly empty gzip.

```fish
sudo /opt/sf2/bin/backup.sh                 # or --dry-run
sudo /opt/sf2/bin/restore-drill.sh          # newest backup in S3
sudo /opt/sf2/bin/restore-drill.sh /path/to/a.sql.gz
```

**The drill restores into a throwaway container and cannot touch production.** No
shared network, no published port, a random password that lives only in that
process — and **no volume at all**, so `docker rm` takes the data with it. It
asserts `users`, `games` and `turns` exist, prints row counts, and requires at
least one seeded genre, because a dump that restores but has no genres is not a
database the application could serve from.

## Proving the container boundary

```fish
sudo /opt/sf2/bin/imds-proof.sh
```

Three checks: the host can get an IMDSv2 token and read the instance role;
a token-less IMDSv1 `GET` returns **401**; and a container on the stack's own
network gets **neither** a token nor any credentials. The second comes from
`HttpTokens=required`, the third from `HttpPutResponseHopLimit=1` — a container's
packets cross the Docker bridge, which costs the one hop the token response has.

It matters because the instance role can read every SecureString under
`/sf2/prod`. Without the hop limit, any RCE in the gateway, an agent, or a
dependency of either would turn the blast radius of a web bug into the blast
radius of the AWS account.
