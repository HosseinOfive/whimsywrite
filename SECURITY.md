# Security: container image findings

What ECR's scanner reports about the images this project deploys, what was
fixed, and what remains with the reason it is not being treated as urgent.

**Scope.** This file is about **OS packages in container base images**. It is not
a vulnerability-disclosure policy, and it is not a statement about the
application's own dependencies — see *The dependency gap* below, which is the
larger of the two blind spots.

**Last reconciled:** 2026-12-23, against the images built from commit
`1de89bae` (CI green). Every residual finding below is listed with its evidence.
**No image input has changed since** — no `Dockerfile`, no `requirements.txt`, no
`package-lock.json` — so the rows below still describe what the live release
`69d30e8` is running. Verify that claim rather than trusting it:

```fish
git log --oneline 1de89ba..HEAD --name-only -- '**/Dockerfile*' \
    '**/requirements.txt' web/package-lock.json      # empty = nothing to re-scan
```

**This file lists what is true now, not a history.** caddy, grafana and web have
no rows because they report nothing; if they start reporting again, they get rows
back. A row whose finding stops appearing is deleted, not struck through.

## How to reproduce the data

```fish
./infra/aws/scan_report.sh <40-hex-commit-sha>                 # counts, all 14 images
./infra/aws/scan_report.sh --detail sf2-api <sha>              # every CRITICAL and HIGH
```

Read the counts **by base image, not by image.** The first report came back as
23 critical and 86 high across 14 images, which sounds like fourteen problems
and is not: the counts are identical within each base-image family, because
every finding is in the base layer and nothing above it contributes.

| Family | Images | Base | critical / high |
|---|---|---|---|
| Python services | 10 — api, migrate, 4 agents, 4 MCP servers | `python:3.12-slim` → Debian 13 (trixie) | 2 / 5 |
| Caddy | 1 | `caddy:2.11.9-alpine` → Alpine 3.24.4 | 1 / 14 |
| Grafana | 1 | `grafana/grafana:13.4.0` → Alpine 3.24.4 | 1 / 14 |
| Prometheus | 1 | `prom/prometheus:v3.17.0` → busybox, **no package manager** | 1 / 5 |
| web | 1 | `node:22-alpine` → Alpine 3.25.1 | 0 / 3 |

Caddy and Grafana report identically because they carry the **same Alpine
release**, 3.24.4. web differs because `node:22-alpine` is on 3.25.1.

## What was done about it

Three things, in the commit that accompanies this file:

1. **Every `FROM` is pinned by digest**, with the tag in a comment. A floating
   tag means each build gets whatever it meant that morning and nothing records
   which — the opposite of the discipline one layer out, where our own images
   are tagged by immutable commit SHA so a deploy says what it runs. A digest
   makes a base bump a reviewable line in a diff.
2. **Security updates at build time** — `apt-get update && apt-get upgrade -y`
   in the ten Debian images, `apk upgrade --no-cache` in the Alpine-derived
   wrappers (caddy, grafana, and web's runner stage). This closes the window
   between a distribution shipping a fix and the upstream image rebuilding with
   it, which is days to weeks.
3. **`pull: true`** on `build-push-action`, and **Dependabot** for `docker` and
   `github-actions` targeting `deploy/aws-ec2`. A digest pin with nothing
   proposing the bump is just a way of never updating — strictly worse than a
   floating tag, because the image stops receiving upstream security rebuilds
   and nobody notices.

**The trade-off, stated plainly:** a build-time upgrade makes the build less
byte-reproducible. Two builds of the same commit on different days can install
different package versions, so the image is no longer a pure function of the
Dockerfile. What makes that acceptable is the layer above: the **pushed** image
is immutable, tagged by commit SHA, ECR tag mutability is `IMMUTABLE`, and the
instance pulls by that tag. A deploy is still exactly pinned to one set of
bytes. It is the *rebuild* that may differ, not the artefact.

## What was cleared, and what remains

**The build-time upgrade in `1de89bae` cleared every Alpine finding.** caddy,
grafana and web all went from their earlier counts to **0 CRITICAL / 0 HIGH** —
caddy and grafana from 1/14 each, web from 0/3. That is the `apk upgrade
--no-cache` step working exactly as intended: Alpine had already published the
fixed packages, and the upstream images had not yet rebuilt with them.

**The Debian and busybox findings are unchanged**, for two different reasons,
both evidenced below rather than inferred.

### Debian 13 (trixie) — the ten Python services

Still 2 CRITICAL / 5 HIGH, identically across all ten, because the finding is in
the shared base layer.

**Evidence that no fix exists, not that the upgrade is broken.** Run inside the
locally built image, after a fresh `apt-get update`:

```fish
docker run --rm --entrypoint sh sf2_prototype-api -c '
  apt-get update -qq && apt-cache policy perl perl-base util-linux'
```

```
perl:
  Installed: (none)
  Candidate: 5.40.1-6+deb13u1
perl-base:
  Installed: 5.40.1-6+deb13u1
  Candidate: 5.40.1-6+deb13u1
       500 http://deb.debian.org/debian trixie/main amd64 Packages
util-linux:
  Installed: 2.41.5-0+deb13u1
  Candidate: 2.41.5-0+deb13u1
       500 http://deb.debian.org/debian trixie/main amd64 Packages
       500 http://deb.debian.org/debian-security trixie-security/main amd64 Packages
```

**Installed equals Candidate for both installed packages.** There is nothing for
`apt-get upgrade` to install, so the upgrade line is working and had nothing to
apply — the opposite conclusion (a newer candidate sitting uninstalled) would
have meant the upgrade was broken, and it is not. For `util-linux` the evidence
is stronger still: apt can **see `trixie-security`** and that repository carries
no newer version either, so this is not a case of the security suite being
unreachable.

One correction to how the scanner names things: **`perl` is not installed at
all.** Only `perl-base` is. ECR reports findings against the Debian *source*
package (`perl`), whose installed binary package here is `perl-base`. The rows
below say which.

| CVE | Package | Installed | Evidence | Why it is not reachable here | |
|---|---|---|---|---|---|
| `CVE-2026-151128` | `perl-base` (src: `perl`) | `5.40.1-6+deb13u1` | Installed == Candidate, no fix in trixie/main as of **2026-12-23** | Nothing invokes Perl. The services run `uvicorn` / `python main.py`; no request path shells out, and no code path reaches an interpreter other than CPython. `perl` proper is absent; only `perl-base` is present, as a dependency of the base image's own tooling. | CRITICAL · re-check on next scan |
| `CVE-2026-151129` | `perl-base` (src: `perl`) | `5.40.1-6+deb13u1` | as above | as above | CRITICAL · re-check on next scan |
| `CVE-2026-148636` | `perl-base` (src: `perl`) | `5.40.1-6+deb13u1` | as above | as above | HIGH · re-check on next scan |
| `CVE-2026-76642` | `util-linux` | `2.41.5-0+deb13u1` | Installed == Candidate in **both** trixie/main and trixie-security, no fix as of **2026-12-23** | The flagged binaries are administrative tools (mount, login, scheduling utilities) that no service calls. Nothing in a request path executes them, and the containers run as a non-root user with no shell in the serving path. | HIGH · re-check on next scan |
| `CVE-2026-78408` | `util-linux` | `2.41.5-0+deb13u1` | as above | as above | HIGH · re-check on next scan |
| `CVE-2026-78409` | `util-linux` | `2.41.5-0+deb13u1` | as above | as above | HIGH · re-check on next scan |
| `CVE-2026-78410` | `util-linux` | `2.41.5-0+deb13u1` | as above | as above | HIGH · re-check on next scan |

### busybox — Prometheus

Still 1 CRITICAL / 5 HIGH. **Evidence is "upstream image", because there is no
package manager to query.** `prom/prometheus` is built on busybox: `/bin/busybox`
and nothing else — no `apk`, no `apt-get`, not even an `/etc/os-release` — running
as uid 65534. Verified by running a shell in it. So `apt-cache policy` has no
analogue here; the version is whatever the upstream image shipped.

**And there is nothing newer to move to.** `v3.17.0` is the newest Prometheus
release (2026-12-10); there is no `3.17.x` patch, and the only newer tags are on
the 3.13 maintenance line, which would be a downgrade of the feature release.

| CVE | Package | Installed | Evidence | Why it is not reachable here | |
|---|---|---|---|---|---|
| `CVE-2026-136411` | `busybox` | `1.38.0` (upstream image) | No package manager in the base; `prom/prometheus:v3.17.0` is the newest release as of **2026-12-23** | Prometheus never invokes a shell — its entrypoint is the single Go binary `/bin/prometheus`. It is also reachable **only over the `monitoring` network**, from `api` and `grafana`: step 1 removed its published port, and Grafana itself is reachable only through the admin-gated gateway proxy. Nothing a browser can send reaches it. | CRITICAL · re-check on next scan |
| `CVE-2026-157324` | `busybox` | `1.38.0` (upstream image) | as above | as above | HIGH · re-check on next scan |
| `CVE-2026-38752` | `busybox` | `1.38.0` (upstream image) | as above | as above | HIGH · re-check on next scan |
| `CVE-2026-38753` | `busybox` | `1.38.0` (upstream image) | as above | as above | HIGH · re-check on next scan |
| `CVE-2026-38754` | `busybox` | `1.38.0` (upstream image) | as above | as above | HIGH · re-check on next scan |
| `CVE-2026-38755` | `busybox` | `1.38.0` (upstream image) | as above | as above | HIGH · re-check on next scan |

### Totals, counted both ways

**13 distinct findings remain: 3 CRITICAL and 10 HIGH**, in two base images.

**As ECR counts them — per image, across fourteen — that is 21 CRITICAL and 55
HIGH**, down from 23 and 86. The gap between those two numbers is the whole
reason this file says to read a scan by base image: ten of the fourteen images
are the same `python:3.12-slim`, so its 2 CRITICAL and 5 HIGH are counted ten
times. Twenty of the twenty-one remaining criticals are two Perl CVEs.

| | distinct | as ECR reports |
|---|---|---|
| Debian 13 (×10 images) | 2 C / 5 H | 20 C / 50 H |
| busybox (×1 image) | 1 C / 5 H | 1 C / 5 H |
| **total** | **3 C / 10 H** | **21 C / 55 H** |

**"Re-check on next scan" is not a formality.** Every "no fix as of 2026-12-23"
above is a statement with a date on it, and the whole argument for not acting is
reachability plus the absence of an available fix. The moment Debian publishes a
`+deb13u2` for either package, the build-time upgrade picks it up on the next
build with no change to this repository — so the rows should be re-read after
every deploy and deleted once they stop appearing.

## The container boundary, proved rather than scanned

Every row above is argued partly on **reachability** — "nothing invokes Perl",
"Prometheus never spawns a shell" — and reachability is exactly what a scanner
cannot see. One reachability claim is load-bearing enough to be measured instead
of argued: **a container on this host cannot reach the instance role.**

It matters because that role can read every SecureString under `/sf2/prod`, pull
from ECR and write backups. Without the containment, a remote-code-execution bug
in the gateway, in an agent, or in any dependency of either, would turn the blast
radius of a web bug into the blast radius of the AWS account — and no CVE row
would mention it.

Two launch settings do the work: `HttpTokens=required` refuses IMDSv1's plain
GET, so a server-side request forgery that can only make a GET gets nothing; and
`HttpPutResponseHopLimit=1` gives the token response a TTL of one hop, which a
container's packets spend crossing the Docker bridge.

**Measured on the production host, 2026-12-23**, with
`sudo /opt/sf2/bin/imds-proof.sh`:

| | result |
|---|---|
| host: IMDSv2 `PUT` for a token, then read the role | **OK** — `sf2-instance` |
| host: token-less IMDSv1 `GET` | **HTTP 401** (`HttpTokens=required`) |
| inside the running `api` container: token `PUT` | **`ERR_TimeoutError`** — dropped at the hop limit |
| inside the running `api` container: IMDSv1 `GET` | **`HTTP_401`** |

The two container results are produced by *different* settings and the script
distinguishes them on purpose: `ERR_` means the response never arrived,
`HTTP_401` means it was refused. Collapsing them would let a host with
`HttpPutResponseHopLimit=2` look contained.

The proof prints only the **size** of any credential it fetches. An access key id
in output that SSM stores — readable by anyone holding
`ssm:GetCommandInvocation` — would be the exact leak the script exists to rule
out.

**A proof that can pass because a tool is absent is not a proof.** This one has
already failed that way once: step 3 ran `curl` inside the api image, which has
no curl, so curl exited 127, `|| echo 000` substituted the value the test was
looking for, and it printed PASS — identically to how it would print PASS on a
host with the hop limit set to 2. `infra/deploy/check_imds_proof.sh` now stubs
`curl` and `docker` and drives the script through six scenarios, asserting that a
missing interpreter, a stopped container and a silent probe are all **failures**.
It runs in CI, needs no AWS and no stack, and the pre-change script is kept as a
proven mutant.

## What the scanner does not tell us

Three gaps, all of which matter more than any individual row above.

**ECR basic scanning has no fixed-in data.** The repositories are configured
with `scanOnPush=true`, which is **basic** scanning. Its findings carry the CVE,
the package and the installed version, and say nothing about remediation. Only
**enhanced** scanning (Amazon Inspector, a registry-level setting, and not free)
returns `fixedInVersion`. So `scan_report.sh --detail` prints `n/a (basic)`
rather than "no fix" — "no fix" is a claim about upstream, and reporting it for
every row when the scanner never said would be the most useful-looking lie the
tool could tell. Fixed-in versions in this file come from the Debian and Alpine
security trackers, read by hand.

**The dependency gap, and it is no longer hypothetical.** Basic scanning
compares installed **OS packages** against the Clair CVE database for the base
image's distribution and stops there. It does not read `requirements.txt` or
`package-lock.json`. So every finding above is a Debian or Alpine package, and a
completely clean report would say the base images are current while telling us
nothing about `fastapi`, `langgraph`, `a2a-sdk`, `next`, or anything else this
project actually chose. **A clean scan is not a clean application.**

Phase 10 measured exactly how much that gap hid. `pip-audit` run inside the
built `sf2-api` image, against the pins it had been deploying with:

```
  Found 36 known vulnerabilities in 2 packages
    pyjwt      2.10.1    11 advisories    fixed in 2.13.0 - 2.15.0
    starlette  0.41.3    25 advisories    fixed in 0.47.2 - 1.3.1
```

Thirty-six, in the two packages that sit directly on the request path — the JWT
library that decides who a caller is, and the ASGI layer every request passes
through — and **ECR had never reported one of them**, because neither is an OS
package. They are fixed by the Phase 10 upgrade:

| package | from | to |
|---|---|---|
| `fastapi` | 0.115.6 | 0.168.4 |
| `starlette` | *unpinned* | 1.11.2 |
| `prometheus-fastapi-instrumentator` | 7.1.0 | 8.1.1 |
| `pyjwt` | 2.10.1 | 2.15.0 |

The four move together or not at all: instrumentator 8 requires Starlette 1.x,
and `fastapi` 0.168 accepts a range spanning the 0.x/1.x boundary. **Starlette
is now pinned explicitly** although nothing imports it directly — it arrived as
a transitive dependency, which made it the one package in that file that
floated, and it is where 25 of the 36 findings were. A requirements file that
pins twelve packages and lets the thirteenth drift is pinning nothing in
particular.

`pip-audit` against the new pins reports **no known vulnerabilities**. Its only
remaining finding anywhere is `pip` 25.0.1 itself, from `python:3.12-slim` — the
installer, not a runtime dependency; nothing imports it after the build.

A Starlette major is where dependency ordering, exception handlers and response
classes change, so the upgrade was checked on the paths most likely to break
*quietly*: the two spend-cap specs (a 503 raised from a dependency), the
admin-gated Grafana proxy, and narration. All three still refuse the right
callers — 403 for a free user, 401 with no cookie, 404 rather than 403 for a
turn the caller does not own. **A tier gate that stopped refusing would pass
every functional test in the suite.**

Adding `pip-audit` / `npm audit` (or `osv-scanner`, which covers both ecosystems
in one pass) to CI is still on the backlog in `CLAUDE.md`, along with the note
that the *gate* is a separate decision from the *report*. The difference now is
that we know what it would have caught.

**The configuration gap.** A scanner reads an image; it never sees how the image
is *run*. Nothing in any report above would change if the gateway ran as root, if
Grafana published a port, if the metadata hop limit were 2, or if the tool
servers sat on the `monitoring` network with an anonymous-Viewer Grafana. Those
are the controls this deployment actually rests on, and each has its own
assertion instead: `check_deploy_compose.py`'s 15 rules on the rendered compose
file, `check_iam_policies.py`'s 9 on every inline policy, and the IMDS proof
above. Phase 10 added one of each kind: rule 15 asserts every service carries
`restart: unless-stopped` and that `migrate` does not, and rules 8 and 9 confine
`sns:Publish` to one named topic and `cloudwatch:PutMetricData` to the `sf2`
namespace (rules 7 and 8) — the latter checking the condition's KEY AND VALUE, because a
condition on an unrelated key narrows nothing while looking entirely correct.
**A clean scan says the packages are current. It says nothing about whether the
system is contained.**

## Keeping this current

After each deploy, re-run the detail commands for the two families that still
report, and reconcile:

```fish
./infra/aws/scan_report.sh <new-sha>                            # counts, all 14
./infra/aws/scan_report.sh --detail sf2-api        <new-sha>    # Debian 13
./infra/aws/scan_report.sh --detail sf2-prometheus <new-sha>    # busybox
```

Delete any row whose finding no longer appears, add any new one with its
evidence and reachability argument, and update *Last reconciled* — including the
"no image input has changed since" claim at the top, which is a `git log` away
from being checked and is worthless if it is stale.

For a Debian row, the evidence is `apt-cache policy <pkg>` inside the built
image after a fresh `apt-get update` — installed versus candidate. If a candidate
is ever **newer** than what is installed, that is not a "no fix" row: it means the
`apt-get upgrade` step is not doing its job, and that is a bug to fix rather than
a finding to document.
