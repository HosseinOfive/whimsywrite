# Security: container image findings

What ECR's scanner reports about the images this project deploys, what was
fixed, and what remains with the reason it is not being treated as urgent.

**Scope.** This file is about **OS packages in container base images**. It is not
a vulnerability-disclosure policy, and it is not a statement about the
application's own dependencies — see *The dependency gap* below, which is the
larger of the two blind spots.

**Last reconciled:** 2026-12-23, against the images built from commit
`2e004c48024d092a6c5aab43d176b5c784bb57ff`. **The CVE column is not yet filled
in** — see *Filling this in* at the end.

---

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

## What remains, and why it is not urgent

**None of the flagged packages is on a request path.** That is the whole of the
argument, and it is an argument about reachability, not about severity.

| Package | Where | CVEs | Why it is not reachable here |
|---|---|---|---|
| `perl` | 10 Python images (Debian 13) | *(fill from re-scan)* | Not invoked by any service. The Python processes run `uvicorn`/`python main.py`; nothing shells out, and no request path reaches an interpreter other than CPython. |
| `util-linux` | 10 Python images (Debian 13) | *(fill from re-scan)* | Same. The flagged binaries are administrative tools no service calls. |
| `openssl` | caddy, grafana (Alpine 3.24.4) | *(fill from re-scan)* | **Caddy and Grafana are static Go programs.** Go's crypto/tls is used for TLS, not Alpine's libssl; the package is present but not linked by the running binary. |
| `zlib` | caddy, grafana (Alpine 3.24.4) | *(fill from re-scan)* | Same — Go's `compress/flate` is used, not Alpine's zlib. |
| `busybox` | prometheus (busybox base) | *(fill from re-scan)* | Prometheus never invokes a shell. It is also reachable only over the `monitoring` network — from `api` and `grafana` — and **never from a browser**: Phase 9 step 1 removed its published port, and Grafana is reachable only through the admin-gated gateway proxy. |
| `busybox` | web (Alpine 3.25.1) | *(fill from re-scan)* | The Next server is `node server.js`. There is no shell in the request path at all. HIGH only; no CRITICAL. |

**Prometheus cannot be patched from here, and that is a property of the base.**
`prom/prometheus` is built on busybox: it has `/bin/busybox` and **no package
manager at all** — no `apk`, no `apt-get`, not even an `/etc/os-release` — and
runs as uid 65534. Verified by running a shell in it. The only lever would be a
Prometheus release whose own base busybox is newer, and **v3.17.0 is already the
newest release** (2026-12-10): there is no 3.17.x patch, and the only newer tags
are on the 3.13 maintenance line, which would be a downgrade of the feature
release. The alternative — building Prometheus onto a base we control — means
owning the build of a component we currently get upstream, which is not worth it
for findings in a binary nothing invokes.

**Re-check on the next scan.** Everything in the table above should be re-read
after each deploy, because "no upstream fix as of today" is a statement with a
date on it. The `apt-get upgrade` and `apk upgrade` steps mean some of these
rows should simply disappear; the ones that remain are findings the
distributions have not fixed yet.

## What the scanner does not tell us

Two gaps, both of which matter more than any individual row above.

**ECR basic scanning has no fixed-in data.** The repositories are configured
with `scanOnPush=true`, which is **basic** scanning. Its findings carry the CVE,
the package and the installed version, and say nothing about remediation. Only
**enhanced** scanning (Amazon Inspector, a registry-level setting, and not free)
returns `fixedInVersion`. So `scan_report.sh --detail` prints `n/a (basic)`
rather than "no fix" — "no fix" is a claim about upstream, and reporting it for
every row when the scanner never said would be the most useful-looking lie the
tool could tell. Fixed-in versions in this file come from the Debian and Alpine
security trackers, read by hand.

**The dependency gap.** Basic scanning compares installed **OS packages** against
the Clair CVE database for the base image's distribution and stops there. It
does not read `requirements.txt` or `package-lock.json`. So every finding above
is a Debian or Alpine package, and a completely clean report would say the base
images are current while telling us nothing about `fastapi`, `langgraph`,
`a2a-sdk`, `next`, or anything else this project actually chose. **A clean scan
is not a clean application.** Adding `pip-audit` / `npm audit` (or `osv-scanner`,
which covers both ecosystems in one pass) is on the backlog in `CLAUDE.md`,
along with the note that the *gate* is a separate decision from the *report*.

## Filling this in

The CVE columns are empty because ECR basic scanning does not report them in a
form this repository has captured yet, and inventing plausible CVE numbers would
be worse than leaving the cells blank. After the next push and re-scan:

```fish
./infra/aws/scan_report.sh --detail sf2-api        <new-sha>
./infra/aws/scan_report.sh --detail sf2-caddy      <new-sha>
./infra/aws/scan_report.sh --detail sf2-grafana    <new-sha>
./infra/aws/scan_report.sh --detail sf2-prometheus <new-sha>
./infra/aws/scan_report.sh --detail sf2-web        <new-sha>
```

Paste each CVE into the matching row, drop any row whose finding the upgrade
cleared, and update *Last reconciled*. If a row's package is no longer flagged,
delete the row — this file should list what is true now, not a history.
